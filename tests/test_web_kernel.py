"""Tests for the Python kernel behind notebook-style lessons."""

import asyncio
import os
import signal
import time
from pathlib import Path
from unittest import mock

import pytest

from web.kernel import Kernel, KernelDied, KernelPool

REPO_ROOT = Path(__file__).resolve().parent.parent


def _env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key != "NVIDIA_API_KEY"}


async def _run(kernel: Kernel, code: str) -> tuple[str, bool]:
    output, ok = "", None
    async for event in kernel.run(code):
        if "output" in event:
            output += event["output"]
        else:
            ok = event["ok"]
    return output, ok


def _kernel_test(coroutine_function):
    """Run an async test with a fresh kernel that is always shut down."""

    def wrapper(tmp_path):
        async def body():
            kernel = Kernel(cwd=tmp_path, env=_env())
            try:
                await asyncio.wait_for(coroutine_function(kernel, tmp_path), timeout=60)
            finally:
                await kernel.shutdown()

        asyncio.run(body())

    wrapper.__name__ = coroutine_function.__name__
    return wrapper


@_kernel_test
async def test_state_is_shared_between_cells(kernel, tmp_path):
    assert await _run(kernel, "history = ['hello']\ndef shout(text):\n    return text.upper()") == (
        "",
        True,
    )
    assert await _run(kernel, "history.append(shout('again'))\nhistory") == (
        "['hello', 'AGAIN']\n",
        True,
    )


@_kernel_test
async def test_last_expression_is_shown_like_a_notebook(kernel, tmp_path):
    assert await _run(kernel, "1 + 1") == ("2\n", True)
    assert await _run(kernel, "'text'") == ("'text'\n", True)
    assert await _run(kernel, "None") == ("", True)
    assert await _run(kernel, "x = 5") == ("", True)
    assert await _run(kernel, "print('a')\nx * 2") == ("a\n10\n", True)
    output, ok = await _run(kernel, "{'role': 'user', 'content': 'hi'}")
    assert ok and output == "{'role': 'user', 'content': 'hi'}\n"


@_kernel_test
async def test_errors_show_the_learners_own_line_and_keep_the_kernel(kernel, tmp_path):
    await _run(kernel, "kept = 42")
    output, ok = await _run(kernel, "def broken():\n    return missing_name\n\nbroken()")
    assert ok is False
    assert "NameError" in output and "missing_name" in output
    assert "return missing_name" in output
    assert "kernel_runner.py" not in output
    assert await _run(kernel, "kept") == ("42\n", True)


@_kernel_test
async def test_syntax_errors_are_reported(kernel, tmp_path):
    output, ok = await _run(kernel, "def broken(:\n    pass")
    assert ok is False and "SyntaxError" in output
    # Only the learner's own line: no frame from the interpreter's parser, no host path.
    assert "ast.py" not in output and "Traceback" not in output
    assert output.startswith('  File "<cell 1>", line 1\n    def broken(:\n')
    # A syntax error raised while the cell runs still says where it came from.
    output, ok = await _run(kernel, "def late():\n    return eval('1 +')\n\nlate()")
    assert ok is False and "SyntaxError" in output
    assert output.startswith("Traceback (most recent call last):") and "in late" in output


@_kernel_test
async def test_text_printed_before_an_error_stays_before_it(kernel, tmp_path):
    output, ok = await _run(kernel, "print('Thinking...', end='')\nraise ValueError('boom')")
    assert ok is False
    assert output.startswith("Thinking...Traceback (most recent call last):")
    assert output.endswith("ValueError: boom\n")
    output, _ = await _run(kernel, "import sys\nprint('bye', end='')\nsys.exit(3)")
    assert output == "byeSystemExit: 3\n"
    output, _ = await _run(kernel, "print('going', end='')\nraise KeyboardInterrupt")
    assert output == "goingKeyboardInterrupt: the cell was stopped.\n"


@_kernel_test
async def test_characters_cut_by_the_end_of_a_read_are_kept_whole(kernel, tmp_path):
    # More output than one read of the pipe holds, in two-byte characters.
    output, ok = await _run(kernel, "print('a' + 'é' * 100000)")
    assert ok and "\ufffd" not in output
    assert output == "a" + "é" * 100000 + "\n"


@_kernel_test
async def test_output_from_child_processes_and_stderr_is_captured(kernel, tmp_path):
    code = (
        "import subprocess, sys\n"
        "subprocess.run(['echo', 'from child'])\n"
        "print('err', file=sys.stderr)"
    )
    output, ok = await _run(kernel, code)
    assert ok and "from child" in output and "err" in output


@_kernel_test
async def test_cells_run_in_the_lab_folder_without_stdin(kernel, tmp_path):
    output, ok = await _run(kernel, "import os, sys\nprint(os.getcwd())\nsys.stdin.read()")
    assert ok and Path(output.splitlines()[0]).resolve() == tmp_path.resolve()
    assert output.splitlines()[1] == "''"


@_kernel_test
async def test_programs_a_cell_starts_do_not_read_what_the_server_sends_the_kernel(
    kernel, tmp_path
):
    code = (
        "import subprocess\n"
        "child = subprocess.Popen(['head', '-n', '1'], stdout=subprocess.PIPE, text=True)\n"
        "child.communicate(timeout=5)[0]"
    )
    reading = asyncio.create_task(_run(kernel, code))
    await asyncio.sleep(1.0)
    # What Save in the page does. A child reading the kernel's own input would take it.
    await kernel.set_env({"COURSE_KEY": "value-1"})
    assert await reading == ("''\n", True)
    assert await _run(kernel, "import os\nos.environ.get('COURSE_KEY')") == ("'value-1'\n", True)
    output, ok = await _run(kernel, "input()")
    assert ok is False and "EOFError" in output


@_kernel_test
async def test_environment_can_be_updated_while_running(kernel, tmp_path):
    assert await _run(kernel, "import os\nos.environ.get('COURSE_KEY')") == ("", True)
    await kernel.set_env({"COURSE_KEY": "value-1"})
    assert await _run(kernel, "os.environ.get('COURSE_KEY')") == ("'value-1'\n", True)


@_kernel_test
async def test_interrupt_stops_the_cell_but_keeps_variables(kernel, tmp_path):
    await _run(kernel, "import time\nkept = 'still here'")

    async def stop_soon():
        await asyncio.sleep(0.7)
        kernel.interrupt()

    stopper = asyncio.create_task(stop_soon())
    started = time.monotonic()
    output, ok = await _run(kernel, "print('started')\ntime.sleep(60)\nprint('finished')")
    await stopper

    assert time.monotonic() - started < 20
    assert ok is False
    assert "started" in output and "finished" not in output and "KeyboardInterrupt" in output
    assert await _run(kernel, "kept") == ("'still here'\n", True)


@_kernel_test
async def test_interrupts_close_together_stop_one_cell_and_keep_the_kernel(kernel, tmp_path):
    await _run(kernel, "import time\nkept = 'still here'")

    async def stop_several_times():
        await asyncio.sleep(0.03)
        for _ in range(4):  # the later ones arrive while the first is being reported
            kernel.interrupt()
            time.sleep(0.00002)

    # A late interrupt does harm only in a window a few microseconds wide, so try many times.
    for attempt in range(40):
        output, ok, stopper = "", None, None
        async for event in kernel.run("print('started')\ntime.sleep(30)"):
            if "output" in event:
                output += event["output"]
                if stopper is None:  # the cell is running now
                    stopper = asyncio.create_task(stop_several_times())
            else:
                ok = event["ok"]
        await stopper
        stopped = "started\nKeyboardInterrupt: the cell was stopped.\n"
        assert (output, ok) == (stopped, False), attempt
        # The next cell is not swallowed and nothing the notebook had is lost.
        assert await _run(kernel, "kept") == ("'still here'\n", True), attempt


async def _run_as(kernel: Kernel, code: str, **options) -> tuple[str, bool]:
    output, ok = "", None
    async for event in kernel.run(code, **options):
        if "output" in event:
            output += event["output"]
        else:
            ok = event["ok"]
    return output, ok


@_kernel_test
async def test_stopping_a_waiting_cell_leaves_the_running_cell_alone(kernel, tmp_path):
    await _run(kernel, "import time")
    first, second = object(), object()
    page_open = True
    running = asyncio.create_task(
        _run_as(kernel, "time.sleep(1.5)\nprint('first finished')", owner=first)
    )
    await asyncio.sleep(0.2)
    waiting = asyncio.create_task(
        _run_as(
            kernel,
            "open('second.txt', 'w').close()\nprint('second ran')",
            owner=second,
            wanted=lambda: page_open,
        )
    )
    await asyncio.sleep(0.3)
    # Stop on the second cell, which is still waiting its turn.
    page_open = False
    kernel.interrupt(second)

    assert await running == ("first finished\n", True)
    assert await waiting == ("", False)
    assert not (tmp_path / "second.txt").exists()
    assert not kernel.busy


@_kernel_test
async def test_a_request_can_stop_its_own_running_cell(kernel, tmp_path):
    await _run(kernel, "import time\nkept = 1")
    mine = object()

    async def stop_soon():
        await asyncio.sleep(0.7)
        kernel.interrupt(object())  # another request's Stop does nothing
        await asyncio.sleep(0.3)
        kernel.interrupt(mine)

    stopper = asyncio.create_task(stop_soon())
    started = time.monotonic()
    output, ok = await _run_as(kernel, "print('started')\ntime.sleep(60)", owner=mine)
    await stopper
    assert 0.9 < time.monotonic() - started < 20
    assert ok is False and output == "started\nKeyboardInterrupt: the cell was stopped.\n"
    assert await _run(kernel, "kept") == ("1\n", True)


def _end_unnoticed(kernel: Kernel) -> None:
    """Kill the kernel's process without giving the event loop a chance to see it end."""
    os.killpg(kernel._process.pid, signal.SIGKILL)
    time.sleep(0.3)


@_kernel_test
async def test_a_kernel_that_died_between_cells_is_reported_as_stopped(kernel, tmp_path):
    await _run(kernel, "kept = 1")
    _end_unnoticed(kernel)
    kernel.interrupt()  # signalling it now is harmless
    await kernel.set_env({"COURSE_KEY": "value-1"})
    try:
        output, ok = await _run(kernel, "kept")
    except KernelDied:
        pass
    else:  # or the loop saw the process end first, and this is a fresh kernel
        assert ok is False and "NameError" in output
    code = "import os\nos.environ.get('COURSE_KEY')"
    assert await _run(kernel, code) == ("'value-1'\n", True)


@_kernel_test
async def test_a_key_saved_while_the_kernel_is_dying_reaches_the_next_one(kernel, tmp_path):
    await _run(kernel, "kept = 1")
    _end_unnoticed(kernel)
    await kernel.set_env({"COURSE_KEY": "value-0"})
    await kernel.set_env({"COURSE_KEY": "value-1"})  # the pipe is known to be broken by now
    await asyncio.sleep(0.1)
    code = "import os\nos.environ.get('COURSE_KEY')"
    assert await _run(kernel, code) == ("'value-1'\n", True)


@_kernel_test
async def test_signalling_a_kernel_that_has_just_ended_is_harmless(kernel, tmp_path):
    await _run(kernel, "kept = 1")
    # What the system answers for a process that has ended and is not collected yet:
    # PermissionError on macOS, ProcessLookupError elsewhere.
    for error in (PermissionError, ProcessLookupError):
        with mock.patch("web.kernel.os.killpg", side_effect=error) as killpg:
            kernel.interrupt()
            kernel.kill()
        assert killpg.call_count == 2


def test_a_kernel_shut_down_while_it_starts_does_not_come_back(tmp_path):
    async def body():
        kernel = Kernel(cwd=tmp_path, env=_env())
        first_cell = asyncio.create_task(_run(kernel, "print('ran')"))
        await asyncio.sleep(0)  # the cell has the kernel and is starting its process
        await kernel.shutdown()
        with pytest.raises(KernelDied):
            await first_cell
        assert not kernel.alive
        with pytest.raises(KernelDied):
            await _run(kernel, "print('ran')")
        assert not kernel.alive

    asyncio.run(asyncio.wait_for(body(), timeout=60))


@_kernel_test
async def test_a_cell_that_exits_does_not_take_the_kernel_down(kernel, tmp_path):
    await _run(kernel, "kept = 1")
    output, ok = await _run(kernel, "import sys\nsys.exit(3)")
    assert ok is False and "SystemExit: 3" in output
    assert await _run(kernel, "kept") == ("1\n", True)


def test_pool_keeps_one_kernel_per_session_and_lesson(tmp_path):
    async def body():
        pool = KernelPool(cwd=tmp_path, base_env=_env(), max_kernels=2)
        try:
            first = await pool.get("session-a", "lesson-1", {})
            assert await pool.get("session-a", "lesson-1", {}) is first
            await _run(first, "x = 'a1'")

            other = await pool.get("session-b", "lesson-1", {"EXTRA": "yes"})
            assert other is not first
            output, ok = await _run(other, "import os\n'x' in dir(), os.environ['EXTRA']")
            assert ok and output == "(False, 'yes')\n"

            # A third notebook retires the least recently used idle kernel.
            await pool.get("session-c", "lesson-1", {})
            assert not first.alive
            assert pool.for_session("session-b") == {"lesson-1": other}

            await pool.restart("session-b", "lesson-1")
            assert not other.alive
        finally:
            await pool.shutdown()

    asyncio.run(asyncio.wait_for(body(), timeout=60))


def test_restart_with_a_cell_waiting_does_not_bring_the_old_kernel_back(tmp_path):
    async def body():
        pool = KernelPool(cwd=tmp_path, base_env=_env(), max_kernels=2)
        try:
            kernel = await pool.get("session-a", "lesson-1", {})
            await _run(kernel, "import time\nfrom pathlib import Path")
            running = asyncio.create_task(_run(kernel, "time.sleep(30)"))
            await asyncio.sleep(0.2)
            waiting = asyncio.create_task(_run(kernel, "Path('waited.txt').touch()"))
            await asyncio.sleep(0.3)

            await pool.restart("session-a", "lesson-1")
            for cell in (running, waiting):
                with pytest.raises(KernelDied):
                    await cell
            assert not kernel.alive and not (tmp_path / "waited.txt").exists()
            assert pool.for_session("session-a") == {}

            fresh = await pool.get("session-a", "lesson-1", {})
            assert fresh is not kernel
            assert await _run(fresh, "'time' in dir()") == ("False\n", True)
            # A request that still holds the old kernel cannot retire the new one.
            await pool.restart("session-a", "lesson-1", kernel)
            assert fresh.alive and pool.for_session("session-a") == {"lesson-1": fresh}
            await pool.restart("session-a", "lesson-1", fresh)
            assert not fresh.alive and pool.for_session("session-a") == {}
        finally:
            await pool.shutdown()
        assert not kernel.alive

    asyncio.run(asyncio.wait_for(body(), timeout=60))


def test_runner_is_plain_python_with_no_course_imports():
    source = (REPO_ROOT / "web" / "kernel_runner.py").read_text(encoding="utf-8")
    assert "import web" not in source and "from web" not in source
