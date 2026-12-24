"""PTY process management for the sticky terminal."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import signal
import struct
import termios
import time
from collections.abc import Sequence


def _set_winsize(fd: int, rows: int, cols: int) -> None:
    packed = struct.pack("HHHH", max(1, rows), max(1, cols), 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, packed)


class PtySession:
    """A child shell attached to a pseudo-terminal."""

    def __init__(self, pid: int, master_fd: int) -> None:
        self.pid = pid
        self.master_fd = master_fd
        self._write_queue = bytearray()
        self.eof = False
        self._closed = False

    @classmethod
    def spawn(
        cls,
        argv: Sequence[str],
        rows: int,
        cols: int,
        env: dict[str, str] | None = None,
    ) -> PtySession:
        master_fd, slave_fd = pty.openpty()
        _set_winsize(slave_fd, rows, cols)
        child_env = dict(os.environ if env is None else env)
        pid = os.fork()
        if pid == 0:  # pragma: no cover - runs in the forked child
            try:
                os.close(master_fd)
                os.setsid()
                fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)
                os.dup2(slave_fd, 0)
                os.dup2(slave_fd, 1)
                os.dup2(slave_fd, 2)
                if slave_fd > 2:
                    os.close(slave_fd)
                os.execvpe(argv[0], list(argv), child_env)
            except BaseException:  # noqa: BLE001 - never unwind into parent code
                os._exit(127)

        os.close(slave_fd)
        os.set_blocking(master_fd, False)
        return cls(pid, master_fd)

    # ------------------------------------------------------------------
    # I/O
    # ------------------------------------------------------------------
    def queue_write(self, data: bytes) -> None:
        if data:
            self._write_queue.extend(data)

    @property
    def has_pending_writes(self) -> bool:
        return bool(self._write_queue)

    def flush_writes(self) -> None:
        """Write as much queued input as the PTY accepts without blocking."""

        while self._write_queue and not self._closed:
            try:
                written = os.write(self.master_fd, self._write_queue)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EPIPE, errno.EBADF):
                    self.eof = True
                    self._write_queue.clear()
                    return
                raise
            if written <= 0:
                return
            del self._write_queue[:written]

    def read_available(self) -> bytes:
        """Read all currently available output, or b'' at end of file."""

        chunks: list[bytes] = []
        while not self._closed:
            try:
                chunk = os.read(self.master_fd, 65_536)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    self.eof = True
                    break
                raise
            if not chunk:
                self.eof = True
                break
            chunks.append(chunk)
            if len(chunk) < 65_536:
                # Drain once more to catch a full buffer, then return to the
                # event loop so input and redraws stay responsive.
                continue
        return b"".join(chunks)

    def resize(self, rows: int, cols: int) -> None:
        if self._closed:
            return
        try:
            _set_winsize(self.master_fd, rows, cols)
        except OSError:
            return
        # TIOCSWINSZ updates the kernel state; explicitly wake the foreground
        # job so full-screen applications redraw at the new size.
        try:
            foreground = os.tcgetpgrp(self.master_fd)
        except OSError:
            foreground = self.pid
        try:
            os.killpg(foreground, signal.SIGWINCH)
        except OSError:
            try:
                os.killpg(self.pid, signal.SIGWINCH)
            except OSError:
                pass

    def foreground_pgrp(self) -> int:
        try:
            return os.tcgetpgrp(self.master_fd)
        except OSError:
            return self.pid

    # ------------------------------------------------------------------
    # Lifetime
    # ------------------------------------------------------------------
    def poll_exit(self) -> int | None:
        """Return the child's exit code if it has already exited."""

        try:
            pid, status = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            return 0
        if pid == 0:
            return None
        return os.waitstatus_to_exitcode(status)

    def wait(self) -> int:
        while True:
            try:
                _, status = os.waitpid(self.pid, 0)
            except ChildProcessError:
                return 0
            except InterruptedError:
                continue
            return os.waitstatus_to_exitcode(status)

    def close(self, terminate_child: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        if terminate_child:
            self._terminate_child()
        try:
            os.close(self.master_fd)
        except OSError:
            pass

    def _terminate_child(self) -> None:
        # Give an interactive shell the polite signal first, then escalate.
        try:
            os.killpg(self.pid, signal.SIGHUP)
        except OSError:
            pass
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            if self.poll_exit() is not None:
                return
            time.sleep(0.02)
        try:
            os.killpg(self.pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline:
            if self.poll_exit() is not None:
                return
            time.sleep(0.02)
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            os.waitpid(self.pid, 0)
        except (ChildProcessError, InterruptedError):
            pass
