"""A small outer terminal emulator used by the end-to-end tests."""

from __future__ import annotations

import fcntl
import os
import pty
import select
import signal
import struct
import termios
import time
from pathlib import Path
from typing import ClassVar

import pyte
from pyte.screens import Margins

ROOT = Path(__file__).resolve().parents[1]


class HarnessScreen(pyte.Screen):
    """pyte screen with the SU/SD scroll commands curses emits."""

    def scroll_up(self, count: int = 1) -> None:
        count = count or 1
        top, bottom = self.margins or Margins(0, self.lines - 1)
        for _ in range(count):
            for y in range(top, bottom):
                self.buffer[y] = self.buffer[y + 1]
            self.buffer.pop(bottom, None)
        self.dirty.update(range(self.lines))

    def scroll_down(self, count: int = 1) -> None:
        count = count or 1
        top, bottom = self.margins or Margins(0, self.lines - 1)
        for _ in range(count):
            for y in range(bottom, top, -1):
                self.buffer[y] = self.buffer[y - 1]
            self.buffer.pop(top, None)
        self.dirty.update(range(self.lines))


class HarnessStream(pyte.Stream):
    csi: ClassVar[dict[str, str]] = {
        **pyte.Stream.csi,
        "S": "scroll_up",
        "T": "scroll_down",
    }


def _set_size(fd: int, rows: int, cols: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class TerminalHarness:
    """Run sticky-bash under a PTY and inspect the rendered outer screen."""

    def __init__(
        self,
        argv: list[str],
        rows: int = 24,
        cols: int = 80,
        term: str = "xterm-256color",
        env: dict[str, str] | None = None,
    ) -> None:
        self.rows = rows
        self.cols = cols
        self.term = term
        self.master_fd, slave_fd = pty.openpty()
        _set_size(slave_fd, rows, cols)

        child_env = dict(os.environ)
        child_env["TERM"] = term
        child_env["LANG"] = "C.UTF-8"
        child_env["LC_ALL"] = ""
        if env:
            child_env.update(env)
        existing_pythonpath = child_env.get("PYTHONPATH", "")
        child_env["PYTHONPATH"] = (
            str(ROOT)
            if not existing_pythonpath
            else str(ROOT) + os.pathsep + existing_pythonpath
        )

        self.pid = os.fork()
        if self.pid == 0:  # pragma: no cover - child process
            try:
                os.close(self.master_fd)
                os.setsid()
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
                os.dup2(slave_fd, 0)
                os.dup2(slave_fd, 1)
                os.dup2(slave_fd, 2)
                if slave_fd > 2:
                    os.close(slave_fd)
                os.chdir(ROOT)
                os.execvpe(argv[0], argv, child_env)
            except BaseException:  # noqa: BLE001 - test child
                os._exit(127)

        os.close(slave_fd)
        os.set_blocking(self.master_fd, False)
        self.screen = HarnessScreen(cols, rows)
        self.stream = HarnessStream(self.screen)
        self.eof = False
        self.exit_status: int | None = None

    def pump(self, duration: float) -> None:
        deadline = time.monotonic() + duration
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([self.master_fd], [], [], remaining)
            if not ready:
                break
            try:
                data = os.read(self.master_fd, 65_536)
            except BlockingIOError:
                continue
            except OSError as exc:
                if exc.errno == 5:  # EIO: last slave closed
                    self.eof = True
                    break
                raise
            if not data:
                self.eof = True
                break
            self.stream.feed(data.decode("utf-8", "replace"))

    def wait_for(self, predicate, timeout: float = 8.0, what: str = "condition"):
        deadline = time.monotonic() + timeout
        while True:
            if predicate():
                return
            if time.monotonic() >= deadline:
                raise AssertionError(
                    f"timed out waiting for {what}\n--- outer screen ---\n"
                    + self.dump()
                )
            self.pump(0.05)

    def send(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            try:
                written = os.write(self.master_fd, view)
            except BlockingIOError:
                select.select([], [self.master_fd], [], 1.0)
                continue
            view = view[written:]

    def row_text(self, y: int) -> str:
        return self.screen.display[y].rstrip()

    def top_lines(self) -> list[str]:
        return [self.row_text(y) for y in range(self.rows - 1)]

    def top_text(self) -> str:
        return "\n".join(self.top_lines())

    def bottom(self) -> str:
        return self.row_text(self.rows - 1)

    def has_mode(self, mode: int) -> bool:
        """Whether the outer terminal currently has private mode enabled."""

        return (mode << 5) in self.screen.mode

    def dump(self) -> str:
        return "\n".join(
            f"{y:02d}|{self.row_text(y)}" for y in range(self.rows)
        )

    def wait_exit(self, timeout: float = 5.0) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.exit_status is None:
                try:
                    pid, status = os.waitpid(self.pid, os.WNOHANG)
                except ChildProcessError:
                    self.exit_status = 0
                else:
                    if pid:
                        self.exit_status = os.waitstatus_to_exitcode(status)
            if self.exit_status is not None:
                return self.exit_status
            self.pump(0.05)
        raise AssertionError("sticky-bash did not exit\n" + self.dump())

    def close(self) -> None:
        try:
            os.close(self.master_fd)
        except OSError:
            pass
        if self.exit_status is None:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                os.waitpid(self.pid, 0)
            except (ChildProcessError, InterruptedError):
                pass
            self.exit_status = -9
