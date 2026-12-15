"""Tests for notebook-style cells: POST /api/run executes code and streams its output."""

import asyncio
import json
import os
import shutil
import signal
import tempfile
import time
import types
from unittest import mock

import pytest
import tornado.simple_httpclient
import tornado.testing

from tests.test_web import FAKE_KEY, REPO_ROOT, TOKEN_COOKIE, _SiteCase
from web.lessons import parse_lesson
from web.server import RunHandler, _kill_group, shutdown_app

API_HEADERS = {"Content-Type": "application/json", "X-Requested-With": "claw-web"}
SESSION = "c" * 32
KEY_BODY = FAKE_KEY.removeprefix("nvapi-")

NOTEBOOK_TEXT = """---
title: Notebook
kernel: python
---

```python
answer = 42
```

```check
task: The answer was stored.
python: |
  assert answer == 42, "answer should be 42"
success: Stored.
```

```check
task: This check never finishes.
python: |
  import time
  time.sleep(60)
```
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _read(response) -> tuple[str, list[int]]:
    """The output and exit codes a run streamed back."""
    events = []
    if response.code == 200 and response.body:
        events = [json.loads(line) for line in response.body.decode().splitlines() if line]
    output = "".join(event.get("output", "") for event in events)
    return output, [event["exit"] for event in events if "exit" in event]


class _CellCase(_SiteCase):
    def run_cell(self, code, *, headers=None, **fetch_options):
        response = self.fetch(
            "/api/run",
            method="POST",
            headers=API_HEADERS if headers is None else headers,
            body=json.dumps({"code": code}),
            **fetch_options,
        )
        return response, *_read(response)

    def get_pid_file(self):
        handle, path = tempfile.mkstemp(suffix=".pid")
        os.close(handle)
        self.addCleanup(os.unlink, path)
        return path

    def wait_until_gone(self, pid, seconds=5):
        deadline = time.monotonic() + seconds
        while _alive(pid) and time.monotonic() < deadline:
            self.fetch("/learn/sample")  # let the server notice the closed connection
            time.sleep(0.1)
        return not _alive(pid)

    def no_run_is_left(self, seconds=5):
        """Whether every cell has ended and given its run slot back."""
        active = self._app.settings["active_runs"]
        deadline = time.monotonic() + seconds
        while active and time.monotonic() < deadline:
            self.fetch("/learn/sample")  # give the server a moment to end the run
            time.sleep(0.05)
        return not active


class TestCells(_CellCase):
    def test_cell_streams_stdout_stderr_and_the_exit_code(self):
        response, output, exits = self.run_cell("echo one; echo two >&2; exit 3")
        assert response.code == 200
        assert response.headers["Content-Type"] == "application/x-ndjson"
        assert output == "one\ntwo\n"
        assert exits == [3]

    def test_cell_runs_in_the_lab_folder_without_the_api_key(self):
        os.environ["NVIDIA_API_KEY"] = FAKE_KEY
        try:
            _, output, exits = self.run_cell(
                'echo "sandbox=$CLAW_SANDBOX key=${NVIDIA_API_KEY:-none}"; pwd'
            )
        finally:
            del os.environ["NVIDIA_API_KEY"]
        assert exits == [0]
        assert output.splitlines() == ["sandbox=agent key=none", str(REPO_ROOT)]

    def test_multiline_cells_and_heredocs_work(self):
        target = self.get_temp_file()
        code = f"cat > {target} <<'EOF'\nversion: 1\n  nested: true\nEOF\ncat {target}"
        _, output, exits = self.run_cell(code)
        assert exits == [0]
        assert output == "version: 1\n  nested: true\n"

    def get_temp_file(self):
        import tempfile

        handle, path = tempfile.mkstemp(suffix=".yaml")
        os.close(handle)
        self.addCleanup(os.unlink, path)
        return path

    def test_output_has_no_escape_codes_or_keys(self):
        _, output, _ = self.run_cell(f"printf '\\033[1;31mred\\033[0m {FAKE_KEY}\\rnext\\n'")
        assert output == "red nvapi-[redacted]\nnext\n"

    def test_a_key_cut_in_two_by_the_end_of_a_read_is_still_redacted(self):
        # One write that the server reads in two pieces: 4096 bytes, then the rest.
        _, output, _ = self.run_cell(f"printf '%4090s%s\\n' '' '{FAKE_KEY}'")
        assert output == " " * 4090 + "nvapi-[redacted]\n"
        # And a long run of keys, which the reads cut wherever they fall.
        _, output, _ = self.run_cell(f"yes '{FAKE_KEY}' | head -n 4000 | tr '\\n' ' '")
        assert output == "nvapi-[redacted] " * 4000

    def test_a_key_printed_in_two_parts_is_still_redacted(self):
        code = "\n".join(
            [
                f"printf 'one nvapi-'; sleep 0.3; printf '{KEY_BODY}\\n'",
                f"printf 'two nvapi-{KEY_BODY[:6]}'; sleep 0.3; printf '{KEY_BODY[6:]}\\n'",
                # Colour codes inside the key, the way `grep --color=always` prints a match.
                f"printf 'three nvapi\\033[m\\033[K'; sleep 0.3; printf '%s\\n' '-{KEY_BODY}'",
                f"printf 'four nvapi-{KEY_BODY[:4]}\\033['; sleep 0.3; "
                f"printf '0m{KEY_BODY[4:]}\\n'",
            ]
        )
        _, output, exits = self.run_cell(code)
        numbers = ("one", "two", "three", "four")
        assert output == "".join(f"{number} nvapi-[redacted]\n" for number in numbers)
        assert exits == [0]

    def test_cells_have_no_stdin(self):
        _, output, exits = self.run_cell('read -r -t 5 line; echo "read=$?"')
        assert output == "read=1\n"
        assert exits == [0]

    def test_output_arrives_while_the_cell_is_still_running(self):
        arrivals = []
        self.run_cell(
            "echo first; sleep 1.5; echo second",
            streaming_callback=lambda chunk: arrivals.append((time.monotonic(), chunk)),
        )
        first = next(at for at, chunk in arrivals if b"first" in chunk)
        second = next(at for at, chunk in arrivals if b"second" in chunk)
        assert second - first > 1.0

    def test_rejects_requests_that_are_not_from_the_page(self):
        plain = {"Content-Type": "application/json"}
        assert self.run_cell("echo hi", headers=plain)[0].code == 403
        cross_site = {**API_HEADERS, "Origin": "https://evil.example"}
        assert self.run_cell("echo hi", headers=cross_site)[0].code == 403

    def test_rejects_empty_and_oversized_cells(self):
        assert self.run_cell("   ")[0].code == 400
        assert self.run_cell("# " + "x" * 70000)[0].code == 413

    def test_leaving_the_page_stops_the_cell_and_its_children(self):
        pid_file = self.get_pid_file()
        # The client gives up after half a second, as a closed tab or Stop button would.
        with pytest.raises(tornado.simple_httpclient.HTTPTimeoutError):
            self.run_cell(f"echo $$ > {pid_file}; sleep 60", request_timeout=0.5)
        pid = int(open(pid_file, encoding="utf-8").read())

        deadline = time.monotonic() + 5
        while _alive(pid) and time.monotonic() < deadline:
            self.fetch("/learn/sample")  # let the server notice the closed connection
            time.sleep(0.1)
        assert not _alive(pid)

    def test_stop_also_ends_what_the_cell_left_running_in_the_background(self):
        pid_file = self.get_pid_file()
        # bash itself ends at once; the process it left behind keeps the output open.
        with pytest.raises(tornado.simple_httpclient.HTTPTimeoutError):
            self.run_cell(f"sleep 60 & echo $! > {pid_file}; echo started", request_timeout=0.5)
        pid = int(open(pid_file, encoding="utf-8").read())
        assert self.wait_until_gone(pid)
        assert self.no_run_is_left(), "the cell still holds a run slot"

    def test_a_finished_cell_leaves_a_quiet_background_process_alone(self):
        pid_file = self.get_pid_file()
        started = time.monotonic()
        _, output, exits = self.run_cell(
            f"sleep 60 > /dev/null 2>&1 & echo $! > {pid_file}; echo started"
        )
        pid = int(open(pid_file, encoding="utf-8").read())
        self.addCleanup(lambda: _alive(pid) and os.kill(pid, signal.SIGKILL))
        assert (output, exits) == ("started\n", [0])
        assert time.monotonic() - started < 5, "the cell waited for the background process"
        self.fetch("/learn/sample")
        time.sleep(0.3)
        assert _alive(pid)
        assert self.no_run_is_left()

    def test_stop_while_the_cell_is_starting_still_stops_it(self):
        started = []
        real_start = asyncio.create_subprocess_exec

        async def slow_start(*args, **options):
            await asyncio.sleep(0.6)  # the page leaves during this wait
            started.append(await real_start(*args, **options))
            return started[0]

        with mock.patch.object(asyncio, "create_subprocess_exec", slow_start):
            with pytest.raises(tornado.simple_httpclient.HTTPTimeoutError):
                self.run_cell("sleep 60", request_timeout=0.3)
            deadline = time.monotonic() + 5
            while (not started or _alive(started[0].pid)) and time.monotonic() < deadline:
                self.fetch("/learn/sample")
                time.sleep(0.1)
        assert started and not _alive(started[0].pid)

    @tornado.testing.gen_test(timeout=20)
    async def test_stopping_the_server_ends_what_a_cell_left_in_the_background(self):
        pid_file = self.get_pid_file()
        request = self.http_client.fetch(
            self.get_url("/api/run"),
            method="POST",
            headers=API_HEADERS,
            body=json.dumps({"code": f"sleep 60 & echo $! > {pid_file}"}),
        )
        while not os.path.getsize(pid_file):
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)  # bash itself has ended by now
        pid = int(open(pid_file, encoding="utf-8").read())

        await shutdown_app(self._app, self.term_manager)
        await request  # the output ends, so the run does too
        for _ in range(50):
            if not _alive(pid):
                break
            await asyncio.sleep(0.1)
        assert not _alive(pid)


class TestCellLimits(_CellCase):
    config_overrides = {"run_timeout": 1.0}

    def test_a_cell_that_runs_too_long_is_stopped(self):
        started = time.monotonic()
        _, output, exits = self.run_cell("echo started; sleep 60; echo finished")
        assert time.monotonic() - started < 10
        assert "started" in output and "finished" not in output
        assert "Stopped: the cell ran longer than 1 seconds." in output
        assert exits == [124]

    def test_the_time_limit_also_ends_what_the_cell_left_in_the_background(self):
        pid_file = self.get_pid_file()
        _, output, exits = self.run_cell(f"sleep 60 & echo $! > {pid_file}; echo started")
        assert output.startswith("started\n") and exits == [124]
        pid = int(open(pid_file, encoding="utf-8").read())
        assert self.wait_until_gone(pid)
        assert self.no_run_is_left()


class TestCellsWithToken(_CellCase):
    config_overrides = {"token": "s3cret-token"}

    def test_cells_need_the_token(self):
        assert self.run_cell("echo hi")[0].code == 403
        headers = {**API_HEADERS, "Cookie": f"{TOKEN_COOKIE}=s3cret-token"}
        _, output, exits = self.run_cell("echo hi", headers=headers)
        assert (output, exits) == ("hi\n", [0])


def test_one_request_asks_its_kernel_to_stop_only_once():
    kernel = mock.Mock()
    request = types.SimpleNamespace(kernel=kernel, stop_sent=False, _kill=lambda: None)
    RunHandler._stop(request)
    RunHandler._stop(request)  # a failed write and the closed connection both lead here
    kernel.interrupt.assert_called_once_with(request)


def test_killing_a_group_that_is_already_gone_is_harmless():
    # PermissionError is what macOS answers when all that is left of the group has ended.
    for error in (ProcessLookupError, PermissionError):
        with mock.patch("web.server.os.killpg", side_effect=error) as killpg:
            _kill_group(12345)
        killpg.assert_called_once()


class _PythonCellCase(_CellCase):
    config_overrides = {"lessons": (parse_lesson(NOTEBOOK_TEXT, "notebook"),)}

    def python_request(self, code, **fetch_options):
        """Start a Python cell without waiting for it. Await the result to get the response."""
        body = {"code": code, "kind": "python", "lesson": "notebook", "session": SESSION}
        return self.http_client.fetch(
            self.get_url("/api/run"),
            method="POST",
            headers=API_HEADERS,
            body=json.dumps(body),
            **fetch_options,
        )

    def run_python(self, code, **fetch_options):
        body = {"code": code, "kind": "python", "lesson": "notebook", "session": SESSION}
        response = self.fetch(
            "/api/run", method="POST", headers=API_HEADERS, body=json.dumps(body), **fetch_options
        )
        return _read(response)

    def check_request(self, check_id):
        body = {"lesson": "notebook", "id": check_id, "session": SESSION}
        return self.http_client.fetch(
            self.get_url("/api/check"), method="POST", headers=API_HEADERS, body=json.dumps(body)
        )

    def get_missing_path(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return os.path.join(folder, "marker")


class TestPythonCells(_PythonCellCase):
    def test_a_key_printed_in_two_parts_is_still_redacted(self):
        code = "\n".join(
            [
                "import sys, time",
                "def part(text):",
                "    sys.stdout.write(text)",
                "    sys.stdout.flush()",
                "    time.sleep(0.3)",
                f"part('one nvapi-'); print('{KEY_BODY}')",
                f"part('two nvapi-{KEY_BODY[:6]}'); print('{KEY_BODY[6:]}')",
                # Colour codes inside the key, the way `grep --color=always` prints a match.
                f"part('three nvapi\\x1b[m\\x1b[K'); print('-{KEY_BODY}')",
                f"part('four nvapi-{KEY_BODY[:4]}\\x1b['); print('0m{KEY_BODY[4:]}')",
            ]
        )
        output, exits = self.run_python(code)
        numbers = ("one", "two", "three", "four")
        assert output == "".join(f"{number} nvapi-[redacted]\n" for number in numbers)
        assert exits == [0]

    def test_a_key_cut_in_two_by_the_end_of_a_read_is_still_redacted(self):
        # More than the kernel hands over in one piece, so some key is cut in two.
        output, _ = self.run_python(f"print('{FAKE_KEY} ' * 12000)")
        assert output == "nvapi-[redacted] " * 12000 + "\n"
        # And from a program the cell starts, which may write it in two parts.
        code = (
            "import subprocess\n"
            f"subprocess.run(['printf', '%4090s%s\\\\n', '', '{FAKE_KEY}'])\nNone"
        )
        output, _ = self.run_python(code)
        assert output == " " * 4090 + "nvapi-[redacted]\n"

    @tornado.testing.gen_test(timeout=30)
    async def test_a_cell_whose_kernel_was_restarted_leaves_the_next_kernel_alone(self):
        pool = self._app.settings["kernels"]
        await self.python_request("import time")
        running = self.python_request("time.sleep(30)")
        kernel = pool.for_session(SESSION)["notebook"]
        while not kernel.busy:
            await asyncio.sleep(0.05)
        # The restart, and the kernel for the notebook's next cell, both before the
        # running cell's own request has seen its kernel end.
        _, fresh = await asyncio.gather(
            pool.restart(SESSION, "notebook"), pool.get(SESSION, "notebook", {})
        )
        assert fresh is not kernel
        stopped = ("\nThe kernel stopped. Its variables are gone; run the cells again.\n", [1])
        assert _read(await running) == stopped
        # That request retired its own kernel, not the one that took its place.
        assert pool.for_session(SESSION) == {"notebook": fresh}
        assert _read(await self.python_request("1 + 1")) == ("2\n", [0])
        assert pool.for_session(SESSION) == {"notebook": fresh}

    def test_stop_ends_a_running_python_cell_and_keeps_its_variables(self):
        self.run_python("import time\nkept = 'here'")
        with pytest.raises(tornado.simple_httpclient.HTTPTimeoutError):
            self.run_python("time.sleep(60)", request_timeout=0.5)
        started = time.monotonic()
        assert self.run_python("kept") == ("'here'\n", [0])
        assert time.monotonic() - started < 10

    @tornado.testing.gen_test(timeout=30)
    async def test_stop_on_a_waiting_cell_leaves_the_running_cell_alone(self):
        marker = self.get_missing_path()
        running = self.python_request("import time\ntime.sleep(2)\nprint('first finished')")
        await asyncio.sleep(0.5)
        # Stop on a second cell, which is still waiting its turn, closes its request.
        with pytest.raises(tornado.simple_httpclient.HTTPTimeoutError):
            await self.python_request(f"open({marker!r}, 'w').close()", request_timeout=0.5)

        assert _read(await running) == ("first finished\n", [0])
        # The stopped cell does not run afterwards either.
        after = await self.python_request(f"import os\nos.path.exists({marker!r})")
        assert _read(after) == ("False\n", [0])
        assert not os.path.exists(marker)

    @tornado.testing.gen_test(timeout=30)
    async def test_restart_ends_the_running_cell_and_the_one_waiting_behind_it(self):
        marker = self.get_missing_path()
        await self.python_request("import time\nkept = 1")
        running = self.python_request("time.sleep(30)")
        await asyncio.sleep(0.3)
        waiting = self.python_request(f"open({marker!r}, 'w').close()")
        await asyncio.sleep(0.3)
        restart = await self.http_client.fetch(
            self.get_url("/api/kernel"),
            method="POST",
            headers=API_HEADERS,
            body=json.dumps({"lesson": "notebook", "session": SESSION}),
        )
        assert json.loads(restart.body) == {"restarted": True}

        stopped = ("\nThe kernel stopped. Its variables are gone; run the cells again.\n", [1])
        assert _read(await running) == stopped
        assert _read(await waiting) == stopped
        # The next cell gets a new kernel, the only one the server has for this notebook.
        assert _read(await self.python_request("'kept' in dir()")) == ("False\n", [0])
        assert not os.path.exists(marker)
        assert len(self._app.settings["kernels"].for_session(SESSION)) == 1


class TestOutputHeldBackAtTheEnd(_PythonCellCase):
    """The start of an escape sequence is held back while it could still go on.

    When the cell ends it is shown, as cleaning the whole output at once would show it.
    """

    def test_bash_cell_that_ends_inside_an_escape_sequence(self):
        _, output, exits = self.run_cell("printf 'kept\\033]0;a title that never ends'")
        assert (output, exits) == ("kept\x1b]0;a title that never ends", [0])

    def test_python_cell_that_ends_inside_an_escape_sequence(self):
        code = "print('kept\\x1b]0;a title that never ends', end='')"
        assert self.run_python(code) == ("kept\x1b]0;a title that never ends", [0])


class TestOutputHeldBackAtTheTimeLimit(_PythonCellCase):
    config_overrides = {**_PythonCellCase.config_overrides, "run_timeout": 1.0}

    def test_bash_cell_shows_it_before_the_note(self):
        _, output, exits = self.run_cell("printf 'kept\\033[1'; sleep 60")
        assert output == "kept\x1b[1\nStopped: the cell ran longer than 1 seconds.\n"
        assert exits == [124]

    def test_python_cell_shows_it_before_the_note_and_gets_a_new_kernel(self):
        self.run_python("import time")
        output, exits = self.run_python("print('kept\\x1b[1', end='', flush=True)\ntime.sleep(60)")
        assert output == (
            "kept\x1b[1\nStopped: the cell ran longer than 1 seconds.\n"
            "The kernel was restarted; run the earlier cells again.\n"
        )
        assert exits == [124]
        assert self.run_python("'time' in dir()") == ("False\n", [0])


class TestPythonChecks(_PythonCellCase):
    config_overrides = {**_PythonCellCase.config_overrides, "check_timeout": 1.0}

    @tornado.testing.gen_test(timeout=30)
    async def test_a_check_pressed_while_a_cell_runs_does_not_stop_the_cell(self):
        running = self.python_request("import time\ntime.sleep(2.5)\nanswer = 42\nprint('done')")
        await asyncio.sleep(0.5)
        # The check answers at once. Waiting would use up its time limit behind the cell.
        verdict = json.loads((await self.check_request("check-1")).body)
        assert verdict == {
            "passed": False,
            "message": "Not yet.",
            "output": "A cell is still running. Wait for it to finish, then check again.",
        }
        assert _read(await running) == ("done\n", [0])
        verdict = json.loads((await self.check_request("check-1")).body)
        assert verdict == {"passed": True, "message": "Stored.", "output": ""}

    @tornado.testing.gen_test(timeout=30)
    async def test_a_check_that_runs_too_long_is_stopped_and_the_kernel_is_kept(self):
        assert _read(await self.python_request("kept = 7")) == ("", [0])
        started = time.monotonic()
        verdict = json.loads((await self.check_request("check-2")).body)
        assert verdict["passed"] is False
        assert verdict["output"] == "The check did not finish in time."
        # The check's own code was stopped, so the kernel is free again with its variables.
        assert _read(await self.python_request("kept")) == ("7\n", [0])
        assert time.monotonic() - started < 10
