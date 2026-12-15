"""The process behind a lesson's Python cells: one long-lived interpreter per notebook.

Started by ``web.kernel``. It reads one JSON request per line on stdin and
writes one JSON event per line on a private copy of stdout:

    -> {"id": "7", "code": "x = 1\\nx + 1"}
    <- {"id": "7", "output": "2\\n"}
    <- {"id": "7", "done": true, "ok": true}

    -> {"env": {"NAME": "value"}}        update os.environ, no reply

All cells run in one namespace, so a name defined in one cell is there in the
next, as in a notebook. If the last statement of a cell is an expression, its
value is shown. File descriptors 1 and 2 are replaced with a pipe, so output
from child processes is captured too, not just ``print``.
"""

import ast
import codecs
import json
import linecache
import os
import pprint
import signal
import sys
import threading
import traceback

SENTINEL = b"\x00claw-kernel-flush\x00"

# True only while a cell's own code is running. See _on_interrupt.
_cell_running = False


def _on_interrupt(signum: int, frame: object) -> None:
    """Handle SIGINT: stop the running cell, once. Between cells it does nothing.

    The server can send more than one interrupt for one Stop, and one can arrive
    after its cell has ended. Those must not end the kernel or reach the next cell.
    """
    global _cell_running
    if _cell_running:
        _cell_running = False
        raise KeyboardInterrupt


class _Channel:
    """Writes protocol events on the original stdout, one JSON object per line."""

    def __init__(self, fd: int) -> None:
        self._stream = os.fdopen(fd, "w", encoding="utf-8")
        self._lock = threading.Lock()

    def send(self, event: dict) -> None:
        with self._lock:
            self._stream.write(json.dumps(event) + "\n")
            self._stream.flush()


class _OutputPump(threading.Thread):
    """Forwards everything written to fds 1 and 2 as output events for the running cell."""

    def __init__(self, read_fd: int, channel: _Channel) -> None:
        super().__init__(daemon=True)
        self._read_fd = read_fd
        self._channel = channel
        self.current_id: str | None = None
        self._flushed = threading.Event()
        # A character cut in two by the end of a read is completed by the next read.
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def run(self) -> None:
        pending = b""
        while chunk := os.read(self._read_fd, 65536):
            pending += chunk
            while SENTINEL in pending:
                before, pending = pending.split(SENTINEL, 1)
                self._emit(before, final=True)  # the cell ends here
                self._flushed.set()
            # Hold back a tail that might be the start of a sentinel.
            keep = len(SENTINEL) - 1 if SENTINEL[:1] in pending[-len(SENTINEL) :] else 0
            ready, pending = (pending[:-keep], pending[-keep:]) if keep else (pending, b"")
            self._emit(ready)

    def _emit(self, data: bytes, final: bool = False) -> None:
        text = self._decoder.decode(data, final)
        if text and self.current_id is not None:
            self._channel.send({"id": self.current_id, "output": text})

    def drain(self) -> None:
        """Block until everything written so far has been forwarded."""
        self._flushed.clear()
        sys.stdout.flush()
        sys.stderr.flush()
        os.write(1, SENTINEL)
        self._flushed.wait(timeout=5)


def _show(value: object) -> None:
    if value is None:
        return
    if isinstance(value, (dict, list, tuple, set)):
        print(pprint.pformat(value, width=100, sort_dicts=False))
    else:
        print(repr(value))


def _run_cell(code: str, filename: str, namespace: dict) -> bool:
    """Execute one cell. Returns True when it finished without raising."""
    global _cell_running
    # Registering the source lets tracebacks quote the learner's own lines.
    linecache.cache[filename] = (len(code), None, code.splitlines(keepends=True), filename)
    try:
        _cell_running = True
        tree = ast.parse(code, filename, "exec")
        last = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = ast.Expression(tree.body.pop().value)
        exec(compile(tree, filename, "exec"), namespace)  # noqa: S102 - this is the kernel
        if last is not None:
            value = eval(compile(last, filename, "eval"), namespace)  # noqa: S307
            namespace["_"] = value
            _show(value)
    except KeyboardInterrupt:
        sys.stdout.flush()  # what the cell printed before it was stopped stays before this
        print("KeyboardInterrupt: the cell was stopped.", file=sys.stderr)
        return False
    except SystemExit as exc:
        sys.stdout.flush()
        print(f"SystemExit: {exc.code}", file=sys.stderr)
        return False
    except BaseException as exc:  # noqa: BLE001 - report every failure to the learner
        sys.stdout.flush()  # what the cell printed before the error stays before it
        # Drop this file's own frames so the traceback starts at the learner's code.
        trace = exc.__traceback__
        while trace is not None and trace.tb_frame.f_code.co_filename == __file__:
            trace = trace.tb_next
        if isinstance(exc, SyntaxError) and exc.filename == filename:
            trace = None  # the cell did not parse; the frames left are ast.parse's own
        traceback.print_exception(type(exc), exc, trace)
        return False
    finally:
        _cell_running = False
    return True


def main() -> None:
    signal.signal(signal.SIGINT, _on_interrupt)
    channel = _Channel(os.dup(1))
    read_fd, write_fd = os.pipe()
    os.dup2(write_fd, 1)
    os.dup2(write_fd, 2)
    os.close(write_fd)
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", buffering=1, closefd=False)
    sys.stderr = os.fdopen(2, "w", encoding="utf-8", buffering=1, closefd=False)

    pump = _OutputPump(read_fd, channel)
    pump.start()

    namespace: dict = {"__name__": "__main__", "__builtins__": __builtins__}
    count = 0
    # Neither a cell nor a process it starts may read the protocol stream: move it off
    # descriptor 0 and leave /dev/null there.
    stdin = os.fdopen(os.dup(0), "r", encoding="utf-8")
    sys.stdin = open(os.devnull, encoding="utf-8")  # noqa: SIM115 - lives as long as the kernel
    os.dup2(sys.stdin.fileno(), 0)

    while True:
        line = stdin.readline()
        if not line:
            return
        request = json.loads(line)

        if "env" in request:
            os.environ.update(request["env"])
            continue

        count += 1
        pump.current_id = request["id"]
        ok = False
        try:
            ok = _run_cell(request["code"], f"<cell {count}>", namespace)
        except KeyboardInterrupt:  # it arrived while the cell's own error was being reported
            print("KeyboardInterrupt: the cell was stopped.", file=sys.stderr)
        pump.drain()
        channel.send({"id": request["id"], "done": True, "ok": ok})
        pump.current_id = None


if __name__ == "__main__":
    main()
