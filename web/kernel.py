"""Python kernels for notebook-style lessons.

A kernel is one long-lived Python process (``web/kernel_runner.py``) that runs
a lesson's Python cells in a shared namespace. The server keeps one kernel per
browser session and lesson, the way Jupyter keeps one per open notebook.
"""

import asyncio
import json
import os
import signal
import sys
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

RUNNER = Path(__file__).with_name("kernel_runner.py")
STOPPED = "The kernel stopped. Its variables are gone; run the cells again."


class KernelDied(RuntimeError):
    """The kernel process ended while a cell was running."""


class Kernel:
    """One Python process that executes cells one at a time, in order."""

    def __init__(self, *, cwd: Path, env: dict[str, str]) -> None:
        self._cwd = cwd
        self._env = env
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._counter = 0
        self._owner: object = None  # the request whose cell the process was given last
        self._retired = False
        self.last_used = time.monotonic()

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    async def start(self) -> None:
        self._process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            str(RUNNER),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            cwd=self._cwd,
            env=self._env,
            start_new_session=True,
            limit=16 * 1024 * 1024,  # a cell can print a long line
        )

    async def _write(self, message: dict) -> None:
        assert self._process is not None and self._process.stdin is not None
        self._process.stdin.write((json.dumps(message) + "\n").encode())
        await self._process.stdin.drain()

    async def set_env(self, values: dict[str, str]) -> None:
        """Make values visible as environment variables to cells run from now on."""
        self._env.update(values)
        if self.alive:
            try:
                await self._write({"env": values})
            except (BrokenPipeError, ConnectionResetError):
                pass  # the process has just ended; the next one starts with the values

    async def run(
        self,
        code: str,
        *,
        owner: object = None,
        wanted: Callable[[], bool] | None = None,
    ) -> AsyncIterator[dict]:
        """Run one cell. Yields ``{"output": text}`` events, then ``{"ok": bool}``.

        Cells wait their turn. ``owner`` names the request a cell belongs to, so that
        ``interrupt(owner)`` stops that cell and no other. ``wanted`` is asked when the
        cell's turn comes: if it answers False (the page has gone), the code is not run
        and the only event is ``{"ok": False}``.
        """
        async with self._lock:
            if self._retired:  # restarted or shut down while this cell waited its turn
                raise KernelDied(STOPPED)
            self.last_used = time.monotonic()
            if not self.alive:
                await self.start()
                if self._retired:  # shut down while it was starting
                    await self.shutdown()
                    raise KernelDied(STOPPED)
            if wanted is not None and not wanted():
                yield {"ok": False}
                return
            self._counter += 1
            request_id = str(self._counter)
            # Until its result arrives this is the owner's cell, also if the caller stops
            # listening first (a time limit) and interrupts it afterwards.
            self._owner = owner
            try:
                await self._write({"id": request_id, "code": code})
            except (BrokenPipeError, ConnectionResetError) as exc:
                raise KernelDied(STOPPED) from exc  # it ended since the last cell

            assert self._process is not None and self._process.stdout is not None
            while True:
                line = await self._process.stdout.readline()
                if not line:
                    raise KernelDied(STOPPED)
                event = json.loads(line)
                if event.get("id") != request_id:
                    continue  # leftover from an interrupted cell
                if "output" in event:
                    yield {"output": event["output"]}
                elif event.get("done"):
                    self._owner = None
                    self.last_used = time.monotonic()
                    yield {"ok": bool(event["ok"])}
                    return

    def interrupt(self, owner: object = None) -> None:
        """Stop the running cell but keep the kernel and its variables.

        With ``owner``, only if the running cell is that request's own: a request whose
        cell is still waiting its turn must not stop the cell ahead of it.
        """
        if owner is None or self._owner is owner:
            self._signal(signal.SIGINT)

    def kill(self) -> None:
        self._signal(signal.SIGKILL)

    def _signal(self, signum: int) -> None:
        if self.alive:
            try:
                os.killpg(self._process.pid, signum)
            except (ProcessLookupError, PermissionError):
                # Already gone. macOS answers PermissionError for a process that has
                # ended and that the event loop has not collected yet.
                pass

    async def shutdown(self) -> None:
        """End the process for good. A cell still waiting for this kernel is not run."""
        self._retired = True
        if self._process is None:
            return
        self.kill()
        await self._process.wait()


class KernelPool:
    """Kernels keyed by (session, lesson), capped so a host cannot fill up with them."""

    def __init__(self, *, cwd: Path, base_env: dict[str, str], max_kernels: int = 12) -> None:
        self._cwd = cwd
        self._base_env = base_env
        self._max = max_kernels
        self._kernels: dict[tuple[str, str], Kernel] = {}

    async def get(self, session: str, lesson: str, extra_env: dict[str, str]) -> Kernel:
        key = (session, lesson)
        kernel = self._kernels.get(key)
        if kernel is None:
            await self._make_room()
            kernel = Kernel(cwd=self._cwd, env={**self._base_env, **extra_env})
            self._kernels[key] = kernel
        return kernel

    async def _make_room(self) -> None:
        """Retire the least recently used idle kernel when the pool is full."""
        while len(self._kernels) >= self._max:
            idle = [(k.last_used, key) for key, k in self._kernels.items() if not k.busy]
            if not idle:
                raise RuntimeError("Too many notebooks are running cells. Try again shortly.")
            _, oldest = min(idle)
            await self._kernels.pop(oldest).shutdown()

    def for_session(self, session: str) -> dict[str, Kernel]:
        """That session's kernels, by lesson."""
        return {
            lesson: kernel for (owner, lesson), kernel in self._kernels.items() if owner == session
        }

    async def restart(self, session: str, lesson: str, kernel: Kernel | None = None) -> None:
        """Retire that notebook's kernel; its next cell starts a new one.

        A request whose own kernel stopped passes it as ``kernel``. The notebook's entry
        is then dropped only if it still is that kernel, so a new kernel that took its
        place in the meantime is left alone.
        """
        key = (session, lesson)
        current = self._kernels.get(key)
        if kernel is None or kernel is current:
            self._kernels.pop(key, None)
            kernel = current
        if kernel is not None:
            await kernel.shutdown()

    async def shutdown(self) -> None:
        kernels, self._kernels = list(self._kernels.values()), {}
        for kernel in kernels:
            await kernel.shutdown()
