"""Workshop web server: courses of lessons with runnable cells, checks, and a live shell.

Run from the repository root:

    uv run python -m web.server          # serve the courses
    uv run python -m web.server --dev    # also pick up edited lessons on refresh

Everything is one process on the course host. The page talks to it these ways:

* ``GET /``               the list of courses, from ``web/courses/*/course.yaml``
* ``GET /learn/<slug>``   one lesson, rendered from its Markdown file
* ``POST /api/run``       run one cell and stream its output back
* ``POST /api/check``     run one lesson check by id and report pass or fail
* ``POST /api/keys``      hold an API key in memory for this browser
* ``POST /api/kernel``    restart a lesson's Python kernel
* ``WS  /ws/term``        a terminal in the page, bridged to a real shell

Cells and the shell run code on the host, so access control is the deployment's
job. The server binds to loopback by default and refuses any other address
unless one of these holds:

* ``--behind-login``: the address is on a private network whose only way in
  already asks for a login. On Brev that is the instance's private mesh
  address, which Brev's HTTP links arrive on. Listening on every address is
  still refused, because an instance's port can also answer on its public
  address, where nothing asks for a login.
* ``CLAW_WEB_TOKEN``: visitors open a link that carries the token
  (``/?token=...``) or type it into the access page the site shows instead.
"""

import argparse
import asyncio
import codecs
import hmac
import ipaddress
import json
import os
import re
import signal
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

import tornado.iostream
import tornado.web
from terminado import TermSocket, UniqueTermManager
from tornado.log import access_log, app_log, gen_log

from web.kernel import Kernel, KernelDied, KernelPool
from web.lessons import Course, Lesson, LessonError, load_courses

WEB_ROOT = Path(__file__).resolve().parent
REPO_ROOT = WEB_ROOT.parent
TOKEN_COOKIE = "claw_web_token"
REQUEST_MARKER = "claw-web"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# The same, as a browser on this machine names them in a Host header.
LOCAL_HOST_NAMES = frozenset({"127.0.0.1", "localhost", "[::1]"})
# A token that guards a shell on a reachable address has to be hard to guess.
MIN_TOKEN_LENGTH = 12
# Wrong access codes allowed from one address before it has to wait.
ACCESS_ATTEMPTS = 10
ACCESS_WINDOW_SECONDS = 300
_SECRET_RE = re.compile(r"(nvapi|tvly)-[A-Za-z0-9_-]+")
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_SESSION_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")

# The API keys a lesson may ask for, and what a well-formed one looks like.
KEY_RULES = {
    "NVIDIA_API_KEY": re.compile(r"nvapi-[A-Za-z0-9_-]{16,}"),
    "TAVILY_API_KEY": re.compile(r"tvly-[A-Za-z0-9_-]{8,}"),
}

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' https://cdn.jsdelivr.net",
        # xterm.js injects a <style> element for its renderer.
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
        "connect-src 'self'",
        "img-src 'self' data:",
        "frame-ancestors 'none'",
    ]
)


@dataclass(frozen=True)
class Config:
    lessons: tuple[Lesson, ...]
    lab_env: dict[str, str | None]
    courses: tuple[Course, ...] = ()
    courses_dir: Path | None = None
    lab_cwd: Path = REPO_ROOT
    token: str = ""
    # Started with --behind-login: a login in front of the site decides who gets in.
    behind_login: bool = False
    # The addresses the server listens on (--host).
    listen_hosts: tuple[str, ...] = ()
    # Long enough for a check that asks NemoClaw to send a real model request.
    # Keep web.lab.INFERENCE_CHECK_TIMEOUT below this, so that helper can report a
    # slow model in its own words before the check is stopped.
    check_timeout: float = 90.0
    run_timeout: float = 1800.0
    max_runs: int = 8
    max_code_bytes: int = 65536
    max_terminals: int = 8
    max_kernels: int = 12
    shell_command: tuple[str, ...] = field(
        default=("bash", "--rcfile", str(WEB_ROOT / "labrc"), "-i")
    )

    def lesson(self, slug: str) -> Lesson | None:
        return next((lesson for lesson in self.lessons if lesson.slug == slug), None)

    def siblings(self, lesson: Lesson) -> list[Lesson]:
        """The lessons of the same course, in order."""
        return [other for other in self.lessons if other.course == lesson.course]

    def local_names(self) -> frozenset[str]:
        """The Host names answered when neither a token nor a login guards the site."""
        listening = {f"[{host}]" if ":" in host else host for host in self.listen_hosts}
        return LOCAL_HOST_NAMES | {name.lower() for name in listening}

    def process_env(self) -> dict[str, str]:
        """Environment for cells and checks: this process's, with the lab overrides applied."""
        env = os.environ.copy()
        for key, value in self.lab_env.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env


def redact(text: str) -> str:
    """Never echo an API key back to the page, whatever a command printed."""
    return _SECRET_RE.sub(lambda match: f"{match.group(1)}-[redacted]", text)


def clean_output(text: str) -> str:
    """Make command output safe to show under a cell: no escape codes, no keys."""
    text = _ANSI_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return redact(text)


# The end of a piece of output that may go on in the next piece: an escape sequence
# that has started, and, in the text without escape sequences, the start of a key.
_OPEN_ESCAPE_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*\x1b?)?\Z")
_KEY_START_RE = re.compile(r"(?:(?:nvapi|tvly)-?|nvap|nva|nv|n|tvl|tv|t)\Z")
_KEY_BODY_RE = re.compile(r"[A-Za-z0-9_-]*")
# An escape sequence that has not ended after this many characters is shown as it is,
# so output that merely looks like the start of one is not held back for ever.
_LONGEST_ESCAPE = 4096


class OutputCleaner:
    """``clean_output`` for output that arrives in pieces, as a running cell's does.

    The end of a read can cut a key, an escape sequence or a ``\\r\\n`` in two, and
    cleaning each piece on its own would let the rest of the key through. This keeps
    what it needs from one piece to the next, so that whatever the pieces are, the
    result is what ``clean_output`` makes of the whole text. Only an escape sequence
    that has not ended yet is held back; end with ``feed("", final=True)`` to get it.
    """

    def __init__(self) -> None:
        self._raw = ""  # held back: an escape sequence that has started but not ended
        self._after_cr = False  # the text so far ends with "\r", already shown as "\n"
        self._seen = ""  # the end of the text shown so far, if a key may start there
        self._in_key = False  # the text so far ends inside a key, already hidden

    def feed(self, piece: str, *, final: bool = False) -> str:
        """Return what can be shown now. ``final`` also returns what was held back."""
        raw = self._raw + piece
        # Escape sequences go first, so that colour codes inside a key cannot hide it.
        held = None if final else _OPEN_ESCAPE_RE.search(raw)
        cut = held.start() if held and len(raw) - held.start() <= _LONGEST_ESCAPE else len(raw)
        raw, self._raw = raw[:cut], raw[cut:]
        text = _ANSI_RE.sub("", raw)
        if not text:
            return ""

        if self._after_cr and text.startswith("\n"):
            text = text[1:]  # the "\n" of a "\r\n" whose "\r" was the end of the last piece
        self._after_cr = text.endswith("\r")
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        if self._in_key:
            # This key's start was replaced in an earlier piece: drop the rest of it.
            text = text[_KEY_BODY_RE.match(text).end() :]
            if not text:
                return ""
        # A key may have started in what is already on the page: "nvapi-" is shown as
        # it is, and only what follows it is replaced.
        seen, text = self._seen, self._seen + text
        ends_in_key = False

        def hide(match: re.Match) -> str:
            nonlocal ends_in_key
            ends_in_key = match.end() == len(text)
            return f"{match.group(1)}-[redacted]"

        clean = _SECRET_RE.sub(hide, text)
        self._in_key = ends_in_key
        start = None if ends_in_key else _KEY_START_RE.search(text, max(len(text) - 6, 0))
        self._seen = start.group() if start else ""
        return clean[len(seen) :]


def _kill_group(pid: int) -> None:
    """Kill the process group a cell or a check was started in, if it still exists."""
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        # No such group any more. macOS answers PermissionError when every process
        # left in the group has ended and is only waiting to be collected.
        pass


async def run_check(
    command: str, *, env: dict[str, str], cwd: Path, timeout: float, running: set | None = None
):
    """Run a grading command. Returns (passed, combined output).

    While the command runs its process is kept in ``running``, so that the server can
    stop it when the server itself stops.
    """
    process = await asyncio.create_subprocess_exec(
        "bash",
        "-c",
        command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        cwd=cwd,
        env=env,
        start_new_session=True,
    )
    if running is not None:
        running.add(process)
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError:
        # The command may have started children; end the whole group.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()
        return False, f"The check did not finish within {timeout:g} seconds."
    finally:
        if running is not None:
            running.discard(process)
    return process.returncode == 0, output.decode("utf-8", errors="replace")


def _request_summary(request) -> str:
    """A request for the log: its path, never its query string.

    A token link is ``/?token=...``, and Tornado's own log lines have the whole address,
    so a link that is refused would put the access code in the server log.
    """
    return f"{request.method} {request.path} ({request.remote_ip})"


def log_request(handler: tornado.web.RequestHandler) -> None:
    """Tornado's line for a finished request, at Tornado's levels, without the query string."""
    status = handler.get_status()
    if status < 400:
        log = access_log.info
    elif status < 500:
        log = access_log.warning
    else:
        log = access_log.error
    request = handler.request
    log("%d %s %.2fms", status, _request_summary(request), 1000.0 * request.request_time())


class _AccessMixin:
    """Token gate, Host check, and log lines shared by page, API, and WebSocket handlers."""

    def log_exception(self, typ, value, tb) -> None:
        """Tornado's lines for a failed request, without the query string or the request."""
        summary = _request_summary(self.request)
        if isinstance(value, tornado.web.HTTPError):
            message = value.get_message()
            if message:
                gen_log.warning("%d %s: %s", value.status_code, summary, message)
        else:
            app_log.error("Uncaught exception %s", summary, exc_info=(typ, value, tb))

    def require_local_host(self) -> None:
        """With no token and no login in front, answer only to this machine's own names.

        A page on another site can re-point its own host name at 127.0.0.1 (DNS
        rebinding). To the browser that page then is this site: its requests are
        same-origin, so it can set the marker header, run cells, and open the terminal.
        They still carry the page's own name in the Host header, which is how they are
        told apart here. Allowed are localhost, 127.0.0.1, [::1] and the addresses the
        server listens on, each with any port.

        With a token nothing changes: the cookie already keeps such a page out. Under
        --behind-login nothing changes either, on purpose: the Host header that Brev's
        link delivers has never been observed on a real instance, and a wrong guess
        would lock every learner out.
        """
        config: Config = self.settings["config"]
        if config.token or config.behind_login:
            return
        if self.request.host_name not in config.local_names():
            raise tornado.web.HTTPError(
                403,
                "Host %r is not answered: without CLAW_WEB_TOKEN or --behind-login the site "
                "answers only to localhost, 127.0.0.1, [::1] and the addresses it listens on.",
                self.request.host,
            )

    def _token_ok(self, supplied: str | None) -> bool:
        token = self.settings["config"].token
        return hmac.compare_digest((supplied or "").encode(), token.encode())

    def _failures(self) -> list[float]:
        """Times of this address's recent wrong codes, oldest first."""
        attempts: dict[str, list[float]] = self.settings["access_failures"]
        cutoff = time.monotonic() - ACCESS_WINDOW_SECONDS
        recent = [moment for moment in attempts.get(self.request.remote_ip, []) if moment > cutoff]
        if recent:
            attempts[self.request.remote_ip] = recent
        else:
            attempts.pop(self.request.remote_ip, None)
        return recent

    def try_code(self, supplied: str | None) -> bool:
        """Check an access code a visitor typed or followed a link with.

        After too many wrong codes an address is turned away for a while, right
        code or not, so the code cannot be found by trying them all.
        """
        if len(self._failures()) >= ACCESS_ATTEMPTS:
            raise tornado.web.HTTPError(429, "Too many wrong access codes. Try again later.")
        if self._token_ok(supplied):
            return True
        attempts: dict[str, list[float]] = self.settings["access_failures"]
        if len(attempts) > 4096:  # a flood of addresses must not grow this without bound
            attempts.clear()
        attempts.setdefault(self.request.remote_ip, []).append(time.monotonic())
        return False

    def grant_access(self) -> None:
        self.set_cookie(
            TOKEN_COOKIE,
            self.settings["config"].token,
            httponly=True,
            # Lax, not Strict: browsers withhold a Strict cookie from the redirect that follows
            # a token link clicked on another site, which would show the access form instead.
            samesite="Lax",
            # Behind an HTTPS proxy, never send the cookie over plain HTTP.
            secure=self.request.headers.get("X-Forwarded-Proto") == "https",
        )

    def require_access(self) -> bool:
        """Return True when the request may proceed; otherwise finish it."""
        if not self.settings["config"].token:
            return True
        if self._token_ok(self.get_cookie(TOKEN_COOKIE)):
            return True
        # First visit with ?token=...: trade it for a cookie and drop it from the URL.
        supplied = self.get_query_argument("token", None)
        if self.request.method == "GET" and supplied is not None and self.try_code(supplied):
            self.grant_access()
            self.redirect(self.request.path)
            return False
        self.deny_access()
        return False

    def deny_access(self) -> None:
        raise tornado.web.HTTPError(403, "A valid access token is required.")


def reload_lessons(app: tornado.web.Application) -> None:
    """Dev mode: re-read the course files if any of them changed since the last request."""
    config: Config = app.settings["config"]
    if config.courses_dir is None:
        return
    files = [p for p in config.courses_dir.rglob("*") if p.suffix in {".md", ".yaml"}]
    stamp = (len(files), max((p.stat().st_mtime_ns for p in files), default=0))
    if stamp == app.settings.get("courses_stamp"):
        return
    first_look = "courses_stamp" not in app.settings
    app.settings["courses_stamp"] = stamp
    if first_look:
        return
    try:
        courses = tuple(load_courses(config.courses_dir))
    except LessonError as exc:
        # Keep serving the last version that parsed while the author fixes the file.
        print(f"Lessons not reloaded: {exc}", flush=True)
        return
    lessons = tuple(lesson for course in courses for lesson in course.lessons)
    app.settings["config"] = replace(config, courses=courses, lessons=lessons)
    print("Lessons reloaded.", flush=True)


class _PageHandler(_AccessMixin, tornado.web.RequestHandler):
    def set_default_headers(self) -> None:
        self.set_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Referrer-Policy", "no-referrer")

    def prepare(self) -> None:
        self.require_local_host()
        self.require_access()
        if self.settings.get("dev"):
            reload_lessons(self.application)

    def deny_access(self) -> None:
        # Someone opening a page gets a place to type the code, not a bare error.
        if self.request.method == "GET":
            self.show_access_page(wrong="token" in self.request.query_arguments)
        else:
            super().deny_access()

    def show_access_page(self, *, wrong: bool, following: str | None = None) -> None:
        self.set_status(403)
        # A form post from a page with "no-referrer" carries "Origin: null", which
        # AccessHandler could not tell from another site's. Let this page name itself.
        self.set_header("Referrer-Policy", "same-origin")
        self.render("access.html", wrong=wrong, following=following or self.request.path)


def _local_path(value: str) -> str:
    """A path on this site to send a visitor to, never another site."""
    # Browsers drop tabs and newlines from a URL, which would turn "/\t/host" into "//host".
    if re.search(r"[\x00-\x20\x7f]", value):
        return "/"
    return value if value.startswith("/") and not value.startswith(("//", "/\\")) else "/"


class AccessHandler(_PageHandler):
    """The access page's form: trade the code for the cookie."""

    def prepare(self) -> None:  # reachable without access, by design
        pass

    def get(self) -> None:
        self.redirect("/")

    def post(self) -> None:
        if not self.settings["config"].token:
            self.redirect("/")
            return
        origin = self.request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.request.host:
            raise tornado.web.HTTPError(403)
        following = _local_path(self.get_body_argument("next", "/"))
        if self.try_code(self.get_body_argument("code", "").strip()):
            self.grant_access()
            self.redirect(following)
        else:
            self.show_access_page(wrong=True, following=following)


class IndexHandler(_PageHandler):
    def get(self) -> None:
        config: Config = self.settings["config"]
        if config.courses:
            self.render("index.html", courses=config.courses)
        else:
            self.redirect(f"/learn/{config.lessons[0].slug}")


class LessonHandler(_PageHandler):
    def get(self, slug: str) -> None:
        config: Config = self.settings["config"]
        lesson = config.lesson(slug)
        if lesson is None:
            raise tornado.web.HTTPError(404)
        lessons = config.siblings(lesson)
        index = lessons.index(lesson)
        course = next((c for c in config.courses if c.slug == lesson.course), None)
        self.render(
            "lesson.html",
            lesson=lesson,
            lessons=lessons,
            course=course,
            position=index + 1,
            total=len(lessons),
            previous=lessons[index - 1] if index > 0 else None,
            following=lessons[index + 1] if index + 1 < len(lessons) else None,
        )


class _ApiHandler(_PageHandler):
    """Base for endpoints that run something on the host or hold a secret."""

    def deny_access(self) -> None:
        raise tornado.web.HTTPError(403, "A valid access token is required.")

    def write_error(self, status_code: int, **kwargs) -> None:
        """Answer a refused request in JSON, so the page can say why: ``{"message": ...}``.

        The message is the one the ``HTTPError`` was raised with, or the HTTP reason
        when it has none. Any other failure is in the server log only.
        """
        error = kwargs["exc_info"][1] if "exc_info" in kwargs else None
        message = error.get_message() if isinstance(error, tornado.web.HTTPError) else None
        self.finish({"message": message or self._reason})

    def _same_origin(self) -> bool:
        # A cross-site page cannot set this header without a CORS preflight,
        # which this server never grants.
        if self.request.headers.get("X-Requested-With") != REQUEST_MARKER:
            return False
        origin = self.request.headers.get("Origin")
        return not origin or urlsplit(origin).netloc == self.request.host

    def json_body(self) -> dict:
        if not self._same_origin():
            raise tornado.web.HTTPError(403)
        try:
            body = json.loads(self.request.body or b"{}")
        except json.JSONDecodeError as exc:
            raise tornado.web.HTTPError(400, "Body must be JSON.") from exc
        if not isinstance(body, dict):
            raise tornado.web.HTTPError(400, "Body must be a JSON object.")
        return body

    def session(self, value: object) -> str:
        """The browser session a kernel and its keys belong to."""
        if not isinstance(value, str) or not _SESSION_RE.fullmatch(value):
            raise tornado.web.HTTPError(400, "A valid session id is required.")
        return value

    def kernel_lesson(self, slug: object) -> Lesson:
        lesson = self.settings["config"].lesson(str(slug))
        if lesson is None or lesson.kernel != "python":
            raise tornado.web.HTTPError(404, "This lesson has no Python kernel.")
        return lesson

    async def kernel_for(self, session: str, lesson: Lesson) -> Kernel:
        saved = self.settings["session_keys"].get(session, {})
        keys = {name: value for name, value in saved.items() if lesson.kernel_sees(name)}
        try:
            return await self.settings["kernels"].get(session, lesson.slug, keys)
        except RuntimeError as exc:
            raise tornado.web.HTTPError(429, str(exc)) from exc


class CheckHandler(_ApiHandler):
    """Run one check by id. The grading code comes from the lesson, never the client."""

    async def post(self) -> None:
        body = self.json_body()
        config: Config = self.settings["config"]
        lesson = config.lesson(str(body.get("lesson", "")))
        check = lesson.check(str(body.get("id", ""))) if lesson else None
        if check is None:
            raise tornado.web.HTTPError(404, "Unknown check.")

        if check.python:
            passed, output = await self._check_in_kernel(lesson, check.python, body)
        else:
            passed, output = await run_check(
                check.command,
                env=config.process_env(),
                cwd=config.lab_cwd,
                timeout=config.check_timeout,
                running=self.settings["active_checks"],
            )
        message = (check.success or "Correct.") if passed else "Not yet."
        self.write({"passed": passed, "message": message, "output": clean_output(output)[-1500:]})

    async def _check_in_kernel(self, lesson: Lesson, code: str, body: dict) -> tuple[bool, str]:
        """Run grading code against the learner's own variables."""
        kernel = await self.kernel_for(self.session(body.get("session")), lesson)
        if kernel.busy:
            # Do not wait behind the learner's own cell: the time limit below would run
            # out during the wait, with nothing checked.
            return False, "A cell is still running. Wait for it to finish, then check again."
        output, passed = "", False
        try:
            async with asyncio.timeout(self.settings["config"].check_timeout):
                async for event in kernel.run(code, owner=self):
                    if "output" in event:
                        output += event["output"]
                    else:
                        passed = event["ok"]
        except TimeoutError:
            kernel.interrupt(self)  # stops this check's own code, never a learner's cell
            return False, "The check did not finish in time."
        except KernelDied as exc:
            return False, str(exc)
        if not passed and "Traceback (most recent call last)" in output:
            # Show the last line only: the assert message written for the learner, or
            # the error name (for example a variable they have not defined yet).
            output = output.strip().splitlines()[-1].removeprefix("AssertionError: ")
        return passed, output


class RunHandler(_ApiHandler):
    """Run one cell and stream its output as newline-delimited JSON.

    Cells are editable, so the code comes from the page. That adds nothing to
    what the terminal WebSocket already lets the same visitor do, and it sits
    behind the same token gate and same-origin checks.

    A ``bash`` cell runs as its own ``bash -c`` in the lab folder with the lab
    environment and no stdin. A lesson that lists ``keys`` in its front matter
    also gets those keys there, once this browser session has saved them. A
    ``python`` cell runs in the lesson's kernel, so it shares variables with
    the cells before it.
    """

    process: asyncio.subprocess.Process | None = None
    kernel: Kernel | None = None
    connected = True
    output_ended = False  # a bash cell's output has reached its end
    stop_sent = False  # this request has asked its kernel to stop the cell

    async def post(self) -> None:
        body = self.json_body()
        config: Config = self.settings["config"]
        code = body.get("code")
        if not isinstance(code, str) or not code.strip():
            raise tornado.web.HTTPError(400, "Nothing to run.")
        if len(code.encode()) > config.max_code_bytes:
            raise tornado.web.HTTPError(413, "The cell is too large.")

        kind = body.get("kind", "bash")
        if kind == "python":
            lesson = self.kernel_lesson(body.get("lesson"))
            self.kernel = await self.kernel_for(self.session(body.get("session")), lesson)
        elif kind != "bash":
            raise tornado.web.HTTPError(400, "Unknown cell kind.")
        elif len(self.settings["active_runs"]) >= config.max_runs:
            raise tornado.web.HTTPError(429, "Too many cells are running. Stop one first.")

        self.set_header("Content-Type", "application/x-ndjson")
        self.set_header("Cache-Control", "no-store")
        self.set_header("X-Accel-Buffering", "no")  # ask proxies not to buffer the stream

        if kind == "python":
            await self._run_python(code, lesson, self.session(body.get("session")))
        else:
            await self._run_bash(code, self._lesson_keys(body))

    def _lesson_keys(self, body: dict) -> dict[str, str]:
        """The saved keys a bash cell on this lesson is allowed to see."""
        slug = body.get("lesson")
        lesson = self.settings["config"].lesson(slug) if isinstance(slug, str) else None
        if lesson is None or not lesson.keys:
            return {}
        saved = self.settings["session_keys"].get(self.session(body.get("session")), {})
        return {name: saved[name] for name in lesson.keys if name in saved}

    async def _run_bash(self, code: str, keys: dict[str, str]) -> None:
        config: Config = self.settings["config"]
        active: set = self.settings["active_runs"]
        self.process = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            code,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=config.lab_cwd,
            env={**config.process_env(), **keys},
            start_new_session=True,
        )
        active.add(self)
        if not self.connected:
            self._kill()  # Stop arrived while bash was being started
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        cleaner = OutputCleaner()
        try:
            async with asyncio.timeout(config.run_timeout):
                while chunk := await self.process.stdout.read(4096):
                    await self._send({"output": cleaner.feed(decoder.decode(chunk))})
                self.output_ended = True
                exit_code = await self.process.wait()
            await self._send({"output": cleaner.feed("", final=True)})
            await self._send({"exit": exit_code})
        except TimeoutError:
            self._kill()
            await self._send({"output": cleaner.feed("", final=True) + self._timeout_note()})
            await self._send({"exit": 124})
        finally:
            self._kill()
            await self.process.wait()
            active.discard(self)

    async def _run_python(self, code: str, lesson: Lesson, session: str) -> None:
        config: Config = self.settings["config"]
        cleaner = OutputCleaner()
        ok = False
        try:
            async with asyncio.timeout(config.run_timeout):
                # A cell whose page has gone by the time its turn comes is not run at all.
                cell = self.kernel.run(code, owner=self, wanted=lambda: self.connected)
                async for event in cell:
                    if "output" in event:
                        await self._send({"output": cleaner.feed(event["output"])})
                    else:
                        ok = event["ok"]
            await self._send({"output": cleaner.feed("", final=True)})
            await self._send({"exit": 0 if ok else 1})
        except TimeoutError:
            # The cell may be stuck where an interrupt cannot reach it, so start over.
            await self.settings["kernels"].restart(session, lesson.slug, self.kernel)
            note = self._timeout_note() + "The kernel was restarted; run the earlier cells again.\n"
            await self._send({"output": cleaner.feed("", final=True) + note})
            await self._send({"exit": 124})
        except KernelDied as exc:
            await self.settings["kernels"].restart(session, lesson.slug, self.kernel)
            await self._send({"output": cleaner.feed("", final=True) + f"\n{exc}\n"})
            await self._send({"exit": 1})

    def _timeout_note(self) -> str:
        seconds = self.settings["config"].run_timeout
        return f"\nStopped: the cell ran longer than {seconds:g} seconds.\n"

    async def _send(self, event: dict) -> None:
        """Send one event. Once the page is gone, keep running quietly to a clean stop."""
        if not self.connected or (event.get("output") == ""):
            return
        try:
            self.write(json.dumps(event) + "\n")
            await self.flush()
        except tornado.iostream.StreamClosedError:
            self.connected = False
            self._stop()

    def on_connection_close(self) -> None:
        # The learner pressed Stop or left the page.
        self.connected = False
        self._stop()

    def _stop(self) -> None:
        if self.kernel is not None and not self.stop_sent:
            # Once, and only this request's own cell: both callers above can get here for
            # one request, and a cell that is still waiting its turn must not stop the
            # cell running ahead of it. The kernel and its variables are kept.
            self.stop_sent = True
            self.kernel.interrupt(self)
        self._kill()

    def _kill(self) -> None:
        """End a bash cell's whole process group; it may have started children.

        A process the cell left in the background keeps the cell's output open after
        bash itself has ended, and is still in the group, so the group is signalled
        for as long as bash runs or the output is open. After that nothing is
        signalled: a cell that finished leaves a quiet background process alone, and
        the group's number may by then belong to something else.
        """
        if self.process is None:
            return
        if self.process.returncode is None or not self.output_ended:
            _kill_group(self.process.pid)


class KeysHandler(_ApiHandler):
    """Hold a learner's API keys in memory, for their browser, until the site restarts.

    A key is never written to disk, logged, or sent back. It is handed to that
    session's Python kernels as an environment variable, because the learner's
    own code is what calls the model, and to bash cells only on lessons that
    ask for it by name. A lesson whose front matter has a ``keys`` entry limits
    its kernel to those keys too, so ``keys: []`` keeps every key out.
    """

    def get(self) -> None:
        if not self._same_origin():
            raise tornado.web.HTTPError(403)
        session = self.session(self.get_query_argument("session", None))
        saved = self.settings["session_keys"].get(session, {})
        self.write({"keys": {name: name in saved for name in KEY_RULES}})

    async def post(self) -> None:
        body = self.json_body()
        session = self.session(body.get("session"))
        name, value = body.get("name"), body.get("value")
        rule = KEY_RULES.get(name) if isinstance(name, str) else None
        if rule is None:
            raise tornado.web.HTTPError(400, "Unknown key name.")
        if not isinstance(value, str) or not rule.fullmatch(value.strip()):
            self.set_status(422)
            self.write({"saved": False, "message": f"That does not look like a valid {name}."})
            return

        value = value.strip()
        self.settings["session_keys"].setdefault(session, {})[name] = value
        config: Config = self.settings["config"]
        for slug, kernel in self.settings["kernels"].for_session(session).items():
            lesson = config.lesson(slug)
            if lesson is not None and lesson.kernel_sees(name):
                await kernel.set_env({name: value})
        self.write({"saved": True})


class KernelHandler(_ApiHandler):
    """Restart a lesson's kernel: a clean interpreter with no variables."""

    async def post(self) -> None:
        body = self.json_body()
        lesson = self.kernel_lesson(body.get("lesson"))
        await self.settings["kernels"].restart(self.session(body.get("session")), lesson.slug)
        self.write({"restarted": True})


class TerminalHandler(_AccessMixin, TermSocket):
    """Terminal WebSocket. Tornado's default origin check already limits it to this site."""

    def prepare(self) -> None:
        self.require_local_host()
        self.require_access()


class _StaticFiles(_AccessMixin, tornado.web.StaticFileHandler):
    """Tornado's file handler, with this site's log lines: no query string."""


def make_app(
    config: Config, *, dev: bool = False
) -> tuple[tornado.web.Application, UniqueTermManager]:
    term_manager = UniqueTermManager(
        shell_command=list(config.shell_command),
        max_terminals=config.max_terminals,
        term_settings={"cwd": str(config.lab_cwd)},
        extra_env=dict(config.lab_env),
    )
    app = tornado.web.Application(
        [
            (r"/", IndexHandler),
            (r"/access", AccessHandler),
            (r"/learn/([a-z0-9-]+)", LessonHandler),
            (r"/api/check", CheckHandler),
            (r"/api/run", RunHandler),
            (r"/api/keys", KeysHandler),
            (r"/api/kernel", KernelHandler),
            (r"/ws/term", TerminalHandler, {"term_manager": term_manager}),
            # Diagrams referenced by lessons. Public repository content, so not token-gated.
            (r"/assets/(.*)", _StaticFiles, {"path": str(REPO_ROOT / "assets")}),
        ],
        template_path=str(WEB_ROOT / "templates"),
        static_path=str(WEB_ROOT / "static"),
        static_handler_class=_StaticFiles,
        config=config,
        log_function=log_request,
        # A shell that prints nothing sends nothing, and a proxy in front of the site may
        # close a connection that has been quiet for a minute or two, which ends the shell.
        # A ping every 30 seconds keeps it open. A missed answer closes nothing.
        websocket_ping_interval=30,
        websocket_ping_timeout=0,
        # Dev mode re-reads lessons, templates, and static files on every request.
        dev=dev,
        compiled_template_cache=not dev,
        static_hash_cache=not dev,
        active_runs=set(),
        active_checks=set(),
        session_keys={},
        access_failures={},
        kernels=KernelPool(
            cwd=config.lab_cwd, base_env=config.process_env(), max_kernels=config.max_kernels
        ),
    )
    return app, term_manager


async def shutdown_app(app: tornado.web.Application, term_manager: UniqueTermManager) -> None:
    """Stop everything the app started: running cells and checks, kernels, and shells."""
    for run in list(app.settings["active_runs"]):
        run._kill()
    for process in list(app.settings["active_checks"]):
        _kill_group(process.pid)
    await app.settings["kernels"].shutdown()
    await term_manager.kill_all()


def resolve_sandbox_name() -> str:
    """The course sandbox the lab shell should target."""
    if os.environ.get("CLAW_SANDBOX"):
        return os.environ["CLAW_SANDBOX"]
    try:
        from shared.utils.platform import resolve_course_sandbox_name

        return resolve_course_sandbox_name() or "agent"
    except Exception:  # noqa: BLE001 - no OpenShell on this host; the page still renders
        return "agent"


def build_config(token: str, *, hosts: tuple[str, ...] = (), behind_login: bool = False) -> Config:
    from shared.utils.platform import openclaw_workspace_path

    courses_dir = WEB_ROOT / "courses"
    courses = load_courses(courses_dir)
    if not courses:
        raise SystemExit("No courses found in web/courses.")

    # Learners write policy files and exercises here, not into the checkout itself.
    lab_cwd = REPO_ROOT / "lab"
    lab_cwd.mkdir(exist_ok=True)
    search_path = [str(WEB_ROOT / "bin"), str(Path.home() / ".local" / "bin")]
    return Config(
        lessons=tuple(lesson for course in courses for lesson in course.lessons),
        courses=tuple(courses),
        courses_dir=courses_dir,
        token=token,
        behind_login=behind_login,
        listen_hosts=tuple(hosts),
        lab_cwd=lab_cwd,
        lab_env={
            "PATH": os.pathsep.join([*search_path, os.environ.get("PATH", "")]),
            # `claw` (web/bin/claw) runs web/lab.py with this interpreter.
            "CLAW_PYTHON": sys.executable,
            "CLAW_SANDBOX": resolve_sandbox_name(),
            "CLAW_WORKSPACE": openclaw_workspace_path(),
            "CLAW_COURSE_DIR": str(REPO_ROOT),
            # macOS prints a "default shell is now zsh" notice for every bash otherwise.
            "BASH_SILENCE_DEPRECATION_WARNING": "1",
            # Keys reach a kernel only when its own learner enters them in the page.
            "NVIDIA_API_KEY": None,
            "TAVILY_API_KEY": None,
        },
    )


def check_exposure(hosts: list[str], token: str, behind_login: bool) -> None:
    """Refuse to serve a shell where someone could reach it without proving who they are."""
    exposed = [host for host in hosts if host not in LOOPBACK_HOSTS]
    if not exposed:
        return
    where = ", ".join(host or "every address" for host in exposed)
    if token:
        if len(token) < MIN_TOKEN_LENGTH:
            raise SystemExit(
                f"CLAW_WEB_TOKEN must be at least {MIN_TOKEN_LENGTH} characters to serve a "
                f"shell on {where}."
            )
        return
    if not behind_login:
        raise SystemExit(
            f"Refusing to serve a shell on {where} without access control. Set "
            "CLAW_WEB_TOKEN, or pass --behind-login with a private address that can only "
            "be reached through a login."
        )
    for host in exposed:
        try:
            address = ipaddress.ip_address(host)
            # "::0" and "0:0:0:0:0:0:0:0" are every address too, so ask the address itself.
            private = not address.is_unspecified and not address.is_global
        except ValueError:
            private = False
        if not private:
            raise SystemExit(
                f"Refusing to serve a shell on {host or 'every address'} without a token. "
                "--behind-login needs one specific private address, such as the "
                "instance's Brev mesh address."
            )


async def serve(config: Config, hosts: list[str], port: int, *, dev: bool = False) -> None:
    app, term_manager = make_app(config, dev=dev)
    # The largest request the page sends is one cell (Config.max_code_bytes) as JSON.
    servers = [app.listen(port, address=host, max_body_size=1024 * 1024) for host in hosts]
    for host in hosts:
        print(f"Agentic AI 101: http://{host}:{port}/", flush=True)
    if dev:
        print("Dev mode: edited lessons show up when you refresh the page.", flush=True)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    try:
        await stop.wait()
    finally:
        for server in servers:
            server.stop()
        await shutdown_app(app, term_manager)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--host",
        default=os.environ.get("CLAW_WEB_HOST", "127.0.0.1"),
        help="address to listen on; give several separated by commas",
    )
    parser.add_argument(
        "--behind-login",
        action="store_true",
        default=os.environ.get("CLAW_WEB_BEHIND_LOGIN") == "1",
        help="serve without a token on a private address that is only reachable through a login",
    )
    parser.add_argument("--port", type=int, default=int(os.environ.get("CLAW_WEB_PORT", "3000")))
    parser.add_argument(
        "--dev",
        action="store_true",
        default=os.environ.get("CLAW_WEB_DEV") == "1",
        help="re-read lessons, templates, and static files on each request",
    )
    args = parser.parse_args()

    # The token comes from the environment only, so it never shows up in `ps`.
    token = os.environ.get("CLAW_WEB_TOKEN", "")
    if re.search(r"[^\x21-\x7e]", token):
        # Printable ASCII only. A cookie cannot hold most other characters, and a link that
        # carries an accented code in another encoding is refused with part of it logged.
        raise SystemExit(
            "CLAW_WEB_TOKEN must not contain spaces, tabs, or control characters, or any "
            "character outside ASCII (an accented letter or an emoji, for example)."
        )
    hosts = [host.strip() for host in args.host.split(",")]
    check_exposure(hosts, token, args.behind_login)

    config = build_config(token, hosts=tuple(hosts), behind_login=args.behind_login)
    asyncio.run(serve(config, hosts, args.port, dev=args.dev))


if __name__ == "__main__":
    main()
