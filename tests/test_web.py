"""Tests for the workshop site: lesson rendering, graded checks, access control, the shell."""

import asyncio
import contextlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

import pytest
import tornado.httpclient
import tornado.testing
import tornado.websocket

from web import server
from web.lessons import LessonError, load_lessons, parse_lesson, slug_for
from web.server import (
    ACCESS_ATTEMPTS,
    TOKEN_COOKIE,
    Config,
    LessonHandler,
    OutputCleaner,
    _local_path,
    check_exposure,
    clean_output,
    make_app,
    redact,
    serve,
    shutdown_app,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FAKE_KEY = "nvapi-" + "a1B2c3D4e5F6g7H8"

LESSON_TEXT = """---
title: Sample Lesson
subtitle: A lesson for tests
minutes: 5
---

Intro with `inline code`.

```bash
echo hello
```

```yaml
not: runnable
```

```check
task: First check always passes.
command: "true"
success: Well done.
```

```check
task: Second check fails and prints a key.
command: echo FAKE_KEY_PLACEHOLDER; false
hint: This one always fails.
```

```check
task: Third check inspects the lab environment.
command: '[ -z "${NVIDIA_API_KEY:-}" ] && [ "$CLAW_SANDBOX" = agent ]'
```
""".replace("FAKE_KEY_PLACEHOLDER", FAKE_KEY)


def _config(**overrides) -> Config:
    settings = {
        "lessons": (parse_lesson(LESSON_TEXT, "sample"),),
        "lab_env": {"CLAW_SANDBOX": "agent", "NVIDIA_API_KEY": None},
        "lab_cwd": REPO_ROOT,
        "shell_command": ("bash", "--noprofile", "--norc"),
    }
    settings.update(overrides)
    return Config(**settings)


# ---- lessons ---------------------------------------------------------------


def test_lesson_renders_run_buttons_only_on_shell_blocks():
    lesson = parse_lesson(LESSON_TEXT, "sample")
    assert (lesson.title, lesson.subtitle, lesson.minutes) == (
        "Sample Lesson",
        "A lesson for tests",
        5,
    )
    assert lesson.html.count("btn-cell-run") == 1
    assert "not: runnable" in lesson.html


def test_each_cell_points_at_the_page_s_note_on_its_keys():
    lesson = parse_lesson(LESSON_TEXT, "sample")
    cells = re.findall(r"<textarea [^>]*>", lesson.html)
    # The note itself (how to leave a cell with the keyboard) is in the page template.
    assert len(cells) == 1 and 'aria-describedby="cell-keys"' in cells[0]


def test_check_commands_stay_on_the_server():
    lesson = parse_lesson(LESSON_TEXT, "sample")
    assert [check.id for check in lesson.checks] == ["check-1", "check-2", "check-3"]
    assert 'data-check-id="check-2"' in lesson.html
    assert "This one always fails." in lesson.html
    for check in lesson.checks:
        assert check.command not in lesson.html
    assert FAKE_KEY not in lesson.html


@pytest.mark.parametrize(
    "text",
    [
        "no front matter",
        "---\nsubtitle: missing title\n---\nbody",
        "---\ntitle: T\n---\n```check\ntask: no command\n```\n",
        "---\ntitle: T\n---\n```check\ntask: t\ncommand: c\nanswer: leaked\n```\n",
    ],
)
def test_malformed_lessons_are_rejected(text):
    with pytest.raises(LessonError):
        parse_lesson(text, "bad")


def test_lesson_html_escapes_raw_markup():
    lesson = parse_lesson("---\ntitle: T\n---\n<script>alert(1)</script>\n", "t")
    assert "<script>" not in lesson.html


def test_shipped_lessons_load_without_key_shaped_values():
    lessons = load_lessons(REPO_ROOT / "web" / "courses" / "02_claw")
    assert lessons, "the Claw course has no lessons"
    assert slug_for(Path("05_what_makes_an_agent.md")) == "what-makes-an-agent"
    for lesson in lessons:
        assert not re.search(r"nvapi-[A-Za-z0-9_-]{8,}", lesson.html)


def test_redact_removes_api_keys():
    assert redact(f"before {FAKE_KEY} after") == "before nvapi-[redacted] after"


def _cleaned_in_pieces(pieces: list[str]) -> str:
    cleaner = OutputCleaner()
    return "".join(cleaner.feed(piece) for piece in pieces) + cleaner.feed("", final=True)


@pytest.mark.parametrize(
    "text",
    [
        f"key {FAKE_KEY} end\n",
        FAKE_KEY,
        f"two keys {FAKE_KEY} {FAKE_KEY.replace('nvapi', 'tvly')}\n",
        f"one after another {FAKE_KEY}{FAKE_KEY}ntvnvapi\n",
        "a key made of the starts of keys: tvly-nvapi-tvly-n and tvly-tvly-t\n",
        # Colour codes inside the key, the way `grep --color=always` prints a match.
        "\x1b[01;31m\x1b[Knvapi\x1b[m\x1b[K-a1B2c3D4e5F6g7H8\x1b[m\x1b[K tail\n",
        f"\x1b[1;31mred\x1b[0m {FAKE_KEY}\rnext\r\nlast\r\x1b[0m\n",
        f"\x1b]0;window title\x07then {FAKE_KEY}\x1b]8;;http://example.com\x1b\\link\n",
        "not keys: nvapi- and tvly and n nv nva nvap nvapi t tv tvl tvly-\r\n",
        "an escape sequence that never ends \x1b[3",
        f"é{FAKE_KEY}ü\r",
    ],
)
def test_output_cleaned_in_pieces_is_the_same_as_cleaned_whole(text):
    whole = clean_output(text)
    assert "a1B2" not in whole, "the sample itself leaks"
    for size in range(1, len(text) + 1):
        pieces = [text[at : at + size] for at in range(0, len(text), size)]
        assert _cleaned_in_pieces(pieces) == whole, f"pieces of {size}"
    cuts = random.Random(len(text))
    for _ in range(200):
        marks = sorted(cuts.sample(range(len(text) + 1), k=min(4, len(text))))
        pieces = [text[a:b] for a, b in zip([0, *marks], [*marks, len(text)], strict=True)]
        assert _cleaned_in_pieces(pieces) == whole, pieces


def test_output_cleaned_in_random_pieces_is_the_same_as_cleaned_whole():
    parts = ["\x1b[", "\x1b]", "\x1b", "\x07", "\x1b\\", "\r\n", "\r", "\n", "0;31m", "m", "K"]
    parts += ["nvapi-", "tvly-", "nvapi", "tvly", "n", "v", "t", "-", "abc123", "_", " ", "é"]
    pick = random.Random(7)
    for _ in range(3000):
        text = "".join(pick.choice(parts) for _ in range(pick.randint(1, 25)))
        marks = sorted(pick.sample(range(len(text) + 1), k=min(5, len(text))))
        pieces = [text[a:b] for a, b in zip([0, *marks], [*marks, len(text)], strict=True)]
        assert _cleaned_in_pieces(pieces) == clean_output(text), pieces


def test_output_cleaner_shows_ordinary_output_at_once():
    cleaner = OutputCleaner()
    # Nothing waits for the next piece, not even an end that could become a key.
    assert cleaner.feed("Thinking about it") == "Thinking about it"
    assert cleaner.feed(" conten") == " conten"
    assert cleaner.feed("ts\r") == "ts\n"
    assert cleaner.feed("\nnvapi-") == "nvapi-"
    assert cleaner.feed("abc") == "[redacted]"
    assert cleaner.feed("def ") == " "
    # Only an escape sequence that has not ended yet is held back.
    assert cleaner.feed("\x1b[1;3") == ""
    assert cleaner.feed("1mred\x1b") == "red"
    assert cleaner.feed("", final=True) == "\x1b"


def test_output_cleaner_does_not_wait_for_ever_for_an_escape_sequence_to_end():
    cleaner = OutputCleaner()
    assert cleaner.feed("\x1b]0;" + "x" * 3000) == ""
    assert cleaner.feed("x" * 3000) == "\x1b]0;" + "x" * 6000
    assert cleaner.feed(f" {FAKE_KEY}\n") == " nvapi-[redacted]\n"


# ---- server ----------------------------------------------------------------


class _SiteCase(tornado.testing.AsyncHTTPTestCase):
    config_overrides: dict = {}

    def get_app(self):
        app, self.term_manager = make_app(_config(**self.config_overrides))
        return app

    def tearDown(self):
        self.io_loop.run_sync(lambda: shutdown_app(self._app, self.term_manager))
        super().tearDown()

    def post_check(self, check_id, *, lesson="sample", headers=None):
        base = {"Content-Type": "application/json", "X-Requested-With": "claw-web"}
        return self.fetch(
            "/api/check",
            method="POST",
            headers=base if headers is None else headers,
            body=json.dumps({"lesson": lesson, "id": check_id}),
        )


class TestSite(_SiteCase):
    def test_index_redirects_to_the_first_lesson(self):
        response = self.fetch("/", follow_redirects=False)
        assert response.code == 302
        assert response.headers["Location"] == "/learn/sample"

    def test_lesson_page_renders_with_security_headers(self):
        response = self.fetch("/learn/sample")
        body = response.body.decode()
        assert response.code == 200
        assert '<h1 id="lesson-title" tabindex="-1">Sample Lesson</h1>' in body
        assert "Lesson 1 of 1" in body
        assert 'id="terminal"' in body
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert "<script>" not in body, "inline scripts would violate the page's own CSP"

    def test_terminal_is_a_drawer_that_starts_closed_and_loads_nothing(self):
        body = self.fetch("/learn/sample").body.decode()
        assert 'class="no-shell has-terminal"' in body, "one column, with a drawer under it"
        toggle = re.search(r'<button[^>]*id="terminal-toggle"[^>]*>', body).group(0)
        assert 'aria-expanded="false"' in toggle and 'aria-controls="terminal-panel"' in toggle
        assert re.search(r'<div id="terminal-panel"[^>]*\shidden>', body), "the panel starts hidden"
        # xterm is fetched by app.js when the drawer is first opened, never with the page.
        assert not re.search(r"<(?:script|link)[^>]*xterm", body)
        for name in ("css", "js", "fit"):
            assert re.search(rf'data-xterm-{name}="https://cdn\.jsdelivr\.net/npm/@xterm/', body)
            # Beside each address is the hash the file must match.
            pinned = rf'data-xterm-{name}-integrity="sha384-[A-Za-z0-9+/]{{64}}"'
            assert re.search(pinned, body), name
        assert '<aside class="shell"' not in body, "no pane beside the lesson"
        # Each xterm file is asked for at one exact version, never at whatever is latest.
        assert len(re.findall(r'data-xterm-\w+="[^"]+@\d+\.\d+\.\d+/[^"]+"', body)) == 3
        # app.js names this paragraph as the description of the terminal's own text box.
        assert '<p id="terminal-keys" hidden>Shift+Escape leaves the terminal.</p>' in body

    def test_drawers_top_edge_is_a_handle_the_keyboard_can_reach(self):
        body = self.fetch("/learn/sample").body.decode()
        handle = re.search(r'<div id="terminal-resize"[^>]*>', body).group(0)
        assert 'role="separator"' in handle and 'aria-orientation="horizontal"' in handle
        assert 'tabindex="0"' in handle
        assert 'aria-label="Terminal height"' in handle
        assert 'aria-controls="terminal-panel"' in handle
        # The stylesheet shows it by this class, and only while the drawer is open.
        assert 'class="terminal-resize"' in handle
        # The only place the page says what the edge is for.
        assert re.search(r'\stitle="[^"]+"', handle)
        # It comes before the bar, so the keyboard reaches it in the order the eye does.
        assert body.index('id="terminal-resize"') < body.index('id="terminal-toggle"')

    def test_unknown_lesson_is_404(self):
        assert self.fetch("/learn/nope").code == 404

    def test_lesson_page_opens_with_the_progress_row(self):
        body = self.fetch("/learn/sample").body.decode()
        # Inside the lesson column, so it is as wide as the lesson's text.
        article = body.index('<article class="lesson">')
        assert article < body.index('<nav class="progress"') < body.index('class="eyebrow"')
        # The row names every lesson, so the top bar carries no list of them.
        top_bar = body[body.index('<header class="topbar">') : body.index("</header>")]
        assert "<select" not in top_bar and "<option" not in body

    def test_pages_link_a_tab_icon_and_the_site_serves_it(self):
        body = self.fetch("/learn/sample").body.decode()
        link = re.search(r'<link rel="icon" type="image/png" href="([^"]+)">', body)
        assert link, "the lesson page names no icon for the browser tab"
        icon = self.fetch(link.group(1))
        assert icon.code == 200 and icon.headers["Content-Type"] == "image/png"
        assert icon.body.startswith(b"\x89PNG\r\n\x1a\n")
        for page in ("lesson.html", "index.html", "access.html"):
            template = (REPO_ROOT / "web" / "templates" / page).read_text(encoding="utf-8")
            assert "static_url('favicon.png')" in template, page

    def test_passing_check(self):
        body = json.loads(self.post_check("check-1").body)
        assert body["passed"] is True
        assert body["message"] == "Well done."

    def test_failing_check_reports_redacted_output(self):
        body = json.loads(self.post_check("check-2").body)
        assert body["passed"] is False
        assert "nvapi-[redacted]" in body["output"]
        assert FAKE_KEY not in body["output"]

    def test_checks_run_with_the_lab_environment_and_without_the_key(self):
        os.environ["NVIDIA_API_KEY"] = FAKE_KEY
        try:
            body = json.loads(self.post_check("check-3").body)
        finally:
            del os.environ["NVIDIA_API_KEY"]
        assert body["passed"] is True

    def test_unknown_check_is_404(self):
        assert self.post_check("check-99").code == 404
        assert self.post_check("check-1", lesson="nope").code == 404

    def test_check_requires_the_same_origin_marker(self):
        assert self.post_check("check-1", headers={"Content-Type": "application/json"}).code == 403
        cross_site = {
            "Content-Type": "application/json",
            "X-Requested-With": "claw-web",
            "Origin": "https://evil.example",
        }
        assert self.post_check("check-1", headers=cross_site).code == 403

    def test_client_cannot_supply_its_own_command(self):
        response = self.fetch(
            "/api/check",
            method="POST",
            headers={"Content-Type": "application/json", "X-Requested-With": "claw-web"},
            body=json.dumps(
                {"lesson": "sample", "id": "check-2", "cmd": "true", "command": "true"}
            ),
        )
        assert json.loads(response.body)["passed"] is False

    def test_a_refused_api_request_says_why_in_json(self):
        unknown = self.post_check("check-99")
        assert unknown.code == 404
        assert unknown.headers["Content-Type"].startswith("application/json")
        assert json.loads(unknown.body) == {"message": "Unknown check."}

        api = {"Content-Type": "application/json", "X-Requested-With": "claw-web"}
        large = self.fetch(
            "/api/run", method="POST", headers=api, body=json.dumps({"code": "#" * 70000})
        )
        assert large.code == 413
        assert json.loads(large.body) == {"message": "The cell is too large."}

        # An error raised without words of its own carries the HTTP reason.
        unmarked = self.post_check("check-1", headers={"Content-Type": "application/json"})
        assert unmarked.code == 403 and json.loads(unmarked.body) == {"message": "Forbidden"}
        # A page that is not there is still answered as a page.
        assert self.fetch("/learn/nope").body.startswith(b"<html>")

    def test_a_crash_in_an_api_request_keeps_its_details_off_the_page(self):
        with mock.patch.object(server, "run_check", side_effect=RuntimeError("inner detail")):
            crashed = self.post_check("check-1")
        assert crashed.code == 500
        assert json.loads(crashed.body) == {"message": "Internal Server Error"}

    def rebound(self, name: str = "attacker.example") -> dict:
        """What a page sends once its own name has been re-pointed at this machine."""
        host = f"{name}:{self.get_http_port()}"
        return {
            "Host": host,
            "Origin": f"http://{host}",
            "Content-Type": "application/json",
            "X-Requested-With": "claw-web",
        }

    def test_without_a_token_a_rebound_host_name_is_refused(self):
        # To the browser such a page is this site: same origin, so it can set the marker.
        headers = self.rebound()
        assert self.fetch("/api/keys?session=" + "a" * 16, headers=headers).code == 403
        with tempfile.TemporaryDirectory() as folder:
            proof = Path(folder) / "ran"
            ran = self.fetch(
                "/api/run",
                method="POST",
                headers=headers,
                body=json.dumps({"code": f"touch {proof}"}),
            )
            assert ran.code == 403 and not proof.exists()
        refused = self.post_check("check-1", headers=headers)
        assert refused.code == 403 and "localhost" in json.loads(refused.body)["message"]
        assert self.fetch("/learn/sample", headers={"Host": "attacker.example"}).code == 403
        assert self.fetch("/", headers={"Host": "0.0.0.0:3000"}, follow_redirects=False).code == 403

    def test_without_a_token_local_host_names_are_answered_on_any_port(self):
        for host in ("localhost", "LOCALHOST:8080", "127.0.0.1:3000", "[::1]:3000", "[::1]"):
            assert self.fetch("/learn/sample", headers={"Host": host}).code == 200, host
        for name in ("localhost", "127.0.0.1", "[::1]"):
            body = json.loads(self.post_check("check-1", headers=self.rebound(name)).body)
            assert body["passed"] is True, name

    @tornado.testing.gen_test(timeout=20)
    async def test_terminal_refuses_a_rebound_host_name(self):
        host = f"attacker.example:{self.get_http_port()}"
        request = tornado.httpclient.HTTPRequest(
            f"ws://127.0.0.1:{self.get_http_port()}/ws/term",
            headers={"Host": host, "Origin": f"http://{host}"},
        )
        with pytest.raises(tornado.httpclient.HTTPClientError) as error:
            await tornado.websocket.websocket_connect(request)
        assert error.value.code == 403

    @tornado.testing.gen_test(timeout=20)
    async def test_terminal_runs_commands_in_a_real_shell(self):
        socket = await tornado.websocket.websocket_connect(
            f"ws://127.0.0.1:{self.get_http_port()}/ws/term"
        )
        await socket.write_message(json.dumps(["set_size", 24, 100]))
        await socket.write_message(
            json.dumps(["stdin", "echo claw-$((40+2))-${NVIDIA_API_KEY:-nokey}\r"])
        )
        seen = ""
        while "claw-42-nokey" not in seen:
            message = await socket.read_message()
            assert message is not None, f"terminal closed early; saw {seen!r}"
            kind, *rest = json.loads(message)
            if kind == "stdout":
                seen += rest[0]
        socket.close()

    def test_terminal_connection_is_kept_open_while_the_shell_is_quiet(self):
        # A program waiting at a question prints nothing, and a proxy in front of the site
        # may close a connection that has been quiet. So the site pings. A missed answer
        # closes nothing: a browser that slept for a while still has its shell.
        settings = self._app.settings
        assert settings["websocket_ping_interval"] == 30
        assert settings["websocket_ping_timeout"] == 0

    @tornado.testing.gen_test(timeout=20)
    async def test_terminal_rejects_other_origins(self):
        request = tornado.httpclient.HTTPRequest(
            f"ws://127.0.0.1:{self.get_http_port()}/ws/term",
            headers={"Origin": "https://evil.example"},
        )
        with pytest.raises(tornado.httpclient.HTTPClientError) as error:
            await tornado.websocket.websocket_connect(request)
        assert error.value.code == 403


class TestShutdown(_SiteCase):
    def get_app(self):
        handle, self.pid_file = tempfile.mkstemp(suffix=".pid")
        os.close(handle)
        self.addCleanup(os.unlink, self.pid_file)
        text = (
            "---\ntitle: Slow\n---\n"
            f"```check\ntask: Never finishes.\ncommand: echo $$ > {self.pid_file}; sleep 60\n```\n"
        )
        app, self.term_manager = make_app(_config(lessons=(parse_lesson(text, "slow"),)))
        return app

    @tornado.testing.gen_test(timeout=20)
    async def test_stopping_the_server_stops_a_check_that_is_still_running(self):
        request = self.http_client.fetch(
            self.get_url("/api/check"),
            method="POST",
            headers={"Content-Type": "application/json", "X-Requested-With": "claw-web"},
            body=json.dumps({"lesson": "slow", "id": "check-1"}),
        )
        while not os.path.getsize(self.pid_file):
            await asyncio.sleep(0.05)
        pid = int(Path(self.pid_file).read_text(encoding="utf-8"))

        await shutdown_app(self._app, self.term_manager)
        assert json.loads((await request).body)["passed"] is False
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert not self._app.settings["active_checks"]


class TestSiteOnItsListenAddresses(_SiteCase):
    config_overrides = {"listen_hosts": ("127.0.0.5", "fd00::5", "localhost")}

    def test_the_addresses_the_site_listens_on_are_answered_too(self):
        for host in ("127.0.0.5:3000", "[fd00::5]:3000", "[FD00::5]", "localhost:3000"):
            assert self.fetch("/learn/sample", headers={"Host": host}).code == 200, host
        for host in ("127.0.0.6:3000", "[fd00::6]:3000", "fd00::5.example"):
            assert self.fetch("/learn/sample", headers={"Host": host}).code == 403, host


class TestSiteBehindLogin(_SiteCase):
    config_overrides = {"behind_login": True, "listen_hosts": ("127.0.0.1", "100.64.1.2")}

    def test_behind_a_login_every_host_name_is_answered(self):
        # Nobody has seen which name the login's link sends, so none is turned away.
        host = "3000-abc123.gobrev.dev"
        assert self.fetch("/learn/sample", headers={"Host": host}).code == 200
        headers = {
            "Host": host,
            "Origin": f"https://{host}",
            "Content-Type": "application/json",
            "X-Requested-With": "claw-web",
        }
        assert json.loads(self.post_check("check-1", headers=headers).body)["passed"] is True


class TestSiteWithToken(_SiteCase):
    config_overrides = {"token": "s3cret-token"}

    def test_with_a_token_every_host_name_is_answered(self):
        authed = {"Cookie": f"{TOKEN_COOKIE}=s3cret-token", "Host": "workshop.example"}
        assert self.fetch("/learn/sample", headers=authed).code == 200
        assert self.fetch("/learn/sample", headers={"Host": "workshop.example"}).code == 403
        form = self.fetch("/learn/sample", headers={"Host": "workshop.example"}).body.decode()
        assert 'action="/access"' in form, "a visitor without the cookie still gets the form"

    def test_the_access_code_never_reaches_the_server_log(self):
        with self.assertLogs("tornado", level="INFO") as logs:
            assert self.fetch("/learn/sample?token=wrong-code-1").code == 403
            for _ in range(ACCESS_ATTEMPTS - 1):
                assert self.post_code("nope").code == 403
            # Locked out now: the right link is refused too, and is not written down.
            link = "/learn/sample?token=s3cret-token"
            assert self.fetch(link, follow_redirects=False).code == 429
            # Addresses that Tornado's own handlers answer, not this site's.
            assert self.fetch("/learn/Sample?token=s3cret-token").code == 404
            assert self.fetch("/static/nope.css?token=s3cret-token").code == 404
            authed = {"Cookie": f"{TOKEN_COOKIE}=s3cret-token"}
            assert self.fetch(link, headers=authed).code == 200
        written = "\n".join(logs.output)
        assert "s3cret-token" not in written and "wrong-code-1" not in written
        assert "token=" not in written and "?" not in written
        # What is left says what happened, at the level Tornado gives each status.
        assert "WARNING:tornado.access:403 GET /learn/sample (127.0.0.1) " in written
        assert "WARNING:tornado.access:429 GET /learn/sample (127.0.0.1) " in written
        assert "WARNING:tornado.access:404 GET /learn/Sample (127.0.0.1) " in written
        assert "WARNING:tornado.access:404 GET /static/nope.css (127.0.0.1) " in written
        assert "INFO:tornado.access:200 GET /learn/sample (127.0.0.1) " in written
        assert (
            "WARNING:tornado.general:429 GET /learn/sample (127.0.0.1): "
            "Too many wrong access codes. Try again later."
        ) in written
        assert re.search(r"access:200 GET /learn/sample \(127\.0\.0\.1\) \d+\.\d\dms", written)

    def test_a_refused_folder_of_public_files_does_not_log_the_code(self):
        with self.assertLogs("tornado", level="INFO") as logs:
            # Tornado's own file handler refuses a folder, and says why in the log.
            assert self.fetch("/static/?token=s3cret-token").code == 403
            assert self.fetch("/assets/?token=s3cret-token").code == 403
            assert self.fetch("/static/app.js?token=s3cret-token").code == 200
        written = "\n".join(logs.output)
        assert "s3cret-token" not in written and "token=" not in written
        assert "WARNING:tornado.general:403 GET /static/ (127.0.0.1): " in written
        assert "WARNING:tornado.general:403 GET /assets/ (127.0.0.1): " in written
        assert "INFO:tornado.access:200 GET /static/app.js (127.0.0.1) " in written

    def test_a_crash_on_a_token_link_does_not_log_the_code(self):
        authed = {"Cookie": f"{TOKEN_COOKIE}=s3cret-token"}
        crash = mock.patch.object(LessonHandler, "get", side_effect=RuntimeError("inner detail"))
        with crash, self.assertLogs("tornado", level="INFO") as logs:
            assert self.fetch("/learn/sample?token=s3cret-token", headers=authed).code == 500
        written = "\n".join(logs.output)
        assert "application:Uncaught exception GET /learn/sample (127.0.0.1)\n" in written
        assert "RuntimeError: inner detail" in written, "the traceback is still logged"
        assert "ERROR:tornado.access:500 GET /learn/sample (127.0.0.1) " in written
        assert "s3cret-token" not in written and "token=" not in written

    def test_pages_and_checks_need_the_token(self):
        assert self.fetch("/learn/sample").code == 403
        assert self.fetch("/learn/sample?token=wrong").code == 403
        assert self.post_check("check-1").code == 403

    def test_token_in_url_is_traded_for_a_cookie(self):
        response = self.fetch("/learn/sample?token=s3cret-token", follow_redirects=False)
        assert response.code == 302
        assert response.headers["Location"] == "/learn/sample"
        cookie = response.headers["Set-Cookie"]
        assert cookie.startswith(f"{TOKEN_COOKIE}=") and "HttpOnly" in cookie
        # Lax: a link clicked on another site (webmail, chat) must bring the cookie along
        # on the redirect that follows, or the visitor lands on the access form.
        assert "SameSite=Lax" in cookie

        authed = {"Cookie": f"{TOKEN_COOKIE}=s3cret-token"}
        assert self.fetch("/learn/sample", headers=authed).code == 200
        headers = {**authed, "Content-Type": "application/json", "X-Requested-With": "claw-web"}
        assert json.loads(self.post_check("check-1", headers=headers).body)["passed"] is True

    def test_a_page_without_the_token_shows_the_access_form(self):
        response = self.fetch("/learn/sample")
        assert response.code == 403
        body = response.body.decode()
        assert 'action="/access"' in body and 'name="code"' in body
        assert 'name="next" value="/learn/sample"' in body
        assert "Intro with" not in body and "s3cret-token" not in body
        # Endpoints the page's scripts call still answer with a bare error.
        assert b"<form" not in self.fetch("/api/keys?session=" + "a" * 16).body

    def post_code(self, code, following="/learn/sample", **headers):
        return self.fetch(
            "/access",
            method="POST",
            body=urlencode({"code": code, "next": following}),
            headers=headers,
            follow_redirects=False,
        )

    def test_access_form_trades_the_code_for_a_cookie(self):
        response = self.post_code(" s3cret-token ")
        assert response.code == 302
        assert response.headers["Location"] == "/learn/sample"
        cookie = response.headers["Set-Cookie"]
        assert cookie.startswith(f"{TOKEN_COOKIE}=") and "HttpOnly" in cookie
        assert "Secure" not in cookie and "SameSite=Lax" in cookie
        # Behind an HTTPS proxy the cookie is never sent over plain HTTP.
        proxied = self.post_code("s3cret-token", **{"X-Forwarded-Proto": "https"})
        assert "Secure" in proxied.headers["Set-Cookie"]

    def test_access_form_rejects_a_wrong_code_and_other_sites(self):
        wrong = self.post_code("nope")
        assert wrong.code == 403 and "Set-Cookie" not in wrong.headers
        assert "That code is not right" in wrong.body.decode()
        assert self.post_code("s3cret-token", Origin="https://evil.example").code == 403
        assert self.post_code("s3cret-token", Origin="null").code == 403

    def test_access_form_works_the_way_a_browser_posts_it(self):
        # The page must let the browser send its real origin with the form.
        page = self.fetch("/learn/sample")
        assert page.headers["Referrer-Policy"] == "same-origin"
        origin = f"http://127.0.0.1:{self.get_http_port()}"
        assert self.post_code("s3cret-token", Origin=origin).code == 302

    def test_access_form_only_sends_visitors_to_this_site(self):
        for following in ["//evil.example", "https://evil.example", "/\\evil", "learn/sample"]:
            assert self.post_code("s3cret-token", following).headers["Location"] == "/"
        # Browsers drop tabs and newlines from an address: "/<tab>/host" is "//host" to them.
        for gap in "\t\n\r\x0b\x0c\x00\x1f\x7f ":
            response = self.post_code("s3cret-token", f"/{gap}/evil.example")
            assert response.code == 302 and response.headers["Location"] == "/", repr(gap)

    def test_too_many_wrong_codes_lock_the_address_out(self):
        for _ in range(ACCESS_ATTEMPTS):
            assert self.post_code("nope").code == 403
        assert self.post_code("nope").code == 429
        # The right code is refused too, or guessing could simply carry on.
        assert self.post_code("s3cret-token").code == 429
        assert self.fetch("/learn/sample?token=s3cret-token", follow_redirects=False).code == 429
        # Someone already inside is not affected.
        authed = {"Cookie": f"{TOKEN_COOKIE}=s3cret-token"}
        assert self.fetch("/learn/sample", headers=authed).code == 200

    @tornado.testing.gen_test(timeout=20)
    async def test_terminal_needs_the_token(self):
        url = f"ws://127.0.0.1:{self.get_http_port()}/ws/term"
        with pytest.raises(tornado.httpclient.HTTPClientError) as error:
            await tornado.websocket.websocket_connect(url)
        assert error.value.code == 403

        request = tornado.httpclient.HTTPRequest(
            url, headers={"Cookie": f"{TOKEN_COOKIE}=s3cret-token"}
        )
        socket = await tornado.websocket.websocket_connect(request)
        socket.close()


def test_server_refuses_a_public_address_without_a_token():
    env = {key: value for key, value in os.environ.items() if key != "CLAW_WEB_TOKEN"}
    result = subprocess.run(
        [sys.executable, "-m", "web.server", "--host", "0.0.0.0", "--port", "0"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert "Refusing to serve a shell" in result.stderr


def test_server_refuses_a_public_address_with_a_short_token():
    result = subprocess.run(
        [sys.executable, "-m", "web.server", "--host", "0.0.0.0", "--port", "0"],
        cwd=REPO_ROOT,
        env={**os.environ, "CLAW_WEB_TOKEN": "short"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode != 0
    assert "at least 12 characters" in result.stderr


def test_paths_on_this_site_are_kept_as_they_are():
    for path in ("/", "/learn/sample", "/learn/a%20b", "/learn/sample?x=1#top"):
        assert _local_path(path) == path
    for path in ("", "/\t/evil.example", "/learn/sa mple", "/\\evil.example", "//evil.example"):
        assert _local_path(path) == "/", repr(path)


@pytest.mark.parametrize(
    "token",
    [
        "correct horse battery",
        "tab\tinside-the-code",
        " padded-code-123",
        "delete-\x7f-inside-the-code",
        "euro-€-inside-the-code",
        "arabic-مرحبا-in-the-code",
        "emoji-\U0001f600-inside-the-code",
        "no-break-space-at-the-end\xa0",
        "\x85next-line-at-the-start",
        "accent-\xe9-inside-the-code",
        "y-with-two-dots-at-the-end-\xff",
    ],
)
def test_an_access_code_outside_printable_ascii_is_refused_at_start(monkeypatch, token):
    monkeypatch.setenv("CLAW_WEB_TOKEN", token)
    monkeypatch.setattr(sys, "argv", ["web.server", "--host", "127.0.0.1", "--port", "0"])
    started = []
    monkeypatch.setattr(server, "build_config", lambda *args, **kwargs: started.append(args))
    monkeypatch.setattr(server, "serve", lambda *args, **kwargs: asyncio.sleep(0))

    with pytest.raises(SystemExit, match="must not contain spaces, tabs, or control characters"):
        server.main()
    assert started == [], "the server went on to start"


@pytest.mark.parametrize(
    ("arguments", "behind_login", "hosts"),
    [
        (
            ["--host", "127.0.0.1, 100.64.1.2", "--behind-login"],
            True,
            ("127.0.0.1", "100.64.1.2"),
        ),
        (["--host", "127.0.0.1"], False, ("127.0.0.1",)),
    ],
)
def test_the_site_is_told_how_it_was_started(monkeypatch, tmp_path, arguments, behind_login, hosts):
    """Which Host names are answered depends on --behind-login and --host reaching the site."""
    for name in ("CLAW_WEB_TOKEN", "CLAW_WEB_BEHIND_LOGIN", "CLAW_WEB_DEV"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAW_SANDBOX", "agent")  # so that no real sandbox is looked up
    # build_config() makes the lab folder, which a fresh checkout does not have yet.
    monkeypatch.setattr(server, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["web.server", *arguments, "--port", "0"])
    served = []

    async def serve(config, listen_on, port, **options):
        served.append((config, listen_on))

    monkeypatch.setattr(server, "serve", serve)
    server.main()

    ((config, listen_on),) = served
    assert listen_on == list(hosts)
    assert (config.behind_login, config.listen_hosts) == (behind_login, hosts)
    assert set(hosts) <= config.local_names()


class TestRequestSize(tornado.testing.AsyncTestCase):
    """The site as ``serve`` opens it, not as the other tests' own server does."""

    @tornado.testing.gen_test(timeout=30)
    async def test_a_request_larger_than_any_the_page_sends_is_refused_unread(self):
        sock, port = tornado.testing.bind_unused_port()
        sock.close()
        site = asyncio.ensure_future(serve(_config(), ["127.0.0.1"], port))
        try:
            await asyncio.sleep(0.05)  # serve() is listening once it first waits
            assert not site.done(), "the site did not start"

            # Only the headers are sent. A server that means to read two megabytes waits
            # for them; one that refuses the size answers now.
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(
                b"POST /api/run HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Content-Type: application/json\r\nX-Requested-With: claw-web\r\n"
                b"Content-Length: 2097152\r\n\r\n"
            )
            try:
                answer = await asyncio.wait_for(reader.read(), timeout=3)
            except TimeoutError:
                answer = b"(no answer: the server is waiting for the body)"
            writer.close()
            assert answer.startswith(b"HTTP/1.1 400 "), answer

            # The largest cell the page can send still runs: every byte of it escaped.
            cell = "#" + "\x01" * (_config().max_code_bytes - 1)
            body = json.dumps({"code": cell})
            assert len(body) > 390_000
            response = await tornado.httpclient.AsyncHTTPClient().fetch(
                f"http://127.0.0.1:{port}/api/run",
                method="POST",
                headers={"Content-Type": "application/json", "X-Requested-With": "claw-web"},
                body=body,
            )
            assert response.code == 200 and b'{"exit": 0}' in response.body
        finally:
            site.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await site


def test_loopback_and_token_and_login_fronted_addresses_may_serve():
    check_exposure(["127.0.0.1"], "", False)
    check_exposure(["0.0.0.0"], "a-long-enough-token", False)
    # Brev's private mesh address, which only Brev's login-protected links arrive on.
    check_exposure(["127.0.0.1", "100.64.1.2"], "", True)


@pytest.mark.parametrize(
    ("hosts", "behind_login"),
    [
        (["100.64.1.2"], False),  # private, but nobody said a login is in front
        (["0.0.0.0"], True),  # every address includes the public one
        (["127.0.0.1", "::"], True),
        (["127.0.0.1", ""], True),
        # Other ways to write "every address".
        (["::0"], True),
        (["0::"], True),
        (["0::0"], True),
        (["0:0:0:0:0:0:0:0"], True),
        (["::0.0.0.0"], True),
        (["54.166.149.44"], True),  # a public address
        (["example.com"], True),  # not an address this server can vouch for
    ],
)
def test_no_shell_is_served_without_a_token_where_anyone_could_reach_it(hosts, behind_login):
    with pytest.raises(SystemExit, match="Refusing to serve a shell"):
        check_exposure(hosts, "", behind_login)
