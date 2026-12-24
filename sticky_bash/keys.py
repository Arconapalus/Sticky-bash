"""Input stream tokenizer for the terminal wrapper.

Most bytes are passed straight through to the shell.  Only a small set of
scrollback controls are interpreted by the wrapper:

* PageUp / PageDown (with or without modifiers), in the normal screen;
* mouse wheel reports, when the child application has not requested the mouse;
* F6 or Ctrl+Shift+End, to jump back to the live view.

Recognized input is removed from the byte stream; everything else, including
bracketed-paste payloads and arbitrary UTF-8, is forwarded untouched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PASTE_START = b"\x1b[200~"
PASTE_END = b"\x1b[201~"
STALE_TIMEOUT = 0.03

_TOKEN_RE = re.compile(
    rb"\x1b\[200~"
    rb"|\x1b\[<\d+;\d+;\d+[Mm]"
    rb"|\x1b\[M.{3}"
    rb"|\x1b\[[56](?:;\d+)?~"
    rb"|\x1b\[17(?:;\d+)?~"
    rb"|\x1b\[1;6F",
    re.DOTALL,
)

_SGR_MOUSE_RE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
_TILDE_RE = re.compile(rb"\x1b\[(5|6|17)(?:;\d+)?~")
_SGR_PARTIAL_RE = re.compile(rb"<\d*(?:;\d*){0,2}")


@dataclass(frozen=True)
class InputEvent:
    """One action produced from terminal input."""

    kind: str  # "write", "scroll_up", "scroll_down", "live", or "mouse"
    raw: bytes = b""
    button: int | None = None
    wheel: str | None = None  # "up", "down", or None
    pressed: bool = True


def _wheel_direction(button: int) -> str | None:
    if not button & 64:
        return None
    low = button & 3
    if low == 0:
        return "up"
    if low == 1:
        return "down"
    return None


def _suffix_prefix_length(data: bytes, marker: bytes) -> int:
    """Length of the longest suffix of data that is a proper prefix of marker."""

    limit = min(len(data), len(marker) - 1)
    for size in range(limit, 0, -1):
        if data.endswith(marker[:size]):
            return size
    return 0


def _is_partial_sequence(candidate: bytes) -> bool:
    """Whether candidate could become one of our recognized tokens."""

    if candidate in (b"\x1b", b"\x1b["):
        return True
    if not candidate.startswith(b"\x1b["):
        return False
    if PASTE_START.startswith(candidate):
        return True
    if len(candidate) > 40:
        return False

    rest = candidate[2:]
    if rest.startswith(b"<"):
        return _SGR_PARTIAL_RE.fullmatch(rest) is not None
    if rest.startswith(b"M"):
        # ESC [ M plus three raw bytes.
        return len(rest) < 4
    if re.fullmatch(rb"(?:5|6|17)(?:;\d*)?", rest):
        return True
    # Prefixes of ESC [ 1 ; 6 F.
    return rest in (b"1", b"1;", b"1;6")


class KeyParser:
    """Incrementally split raw terminal input into wrapper and shell events."""

    def __init__(self) -> None:
        self._buffer = b""
        self._in_paste = False
        self.last_feed_time = 0.0

    def has_pending(self) -> bool:
        return bool(self._buffer)

    def pending_size(self) -> int:
        return len(self._buffer)

    @property
    def in_paste(self) -> bool:
        return self._in_paste

    def feed(self, data: bytes, now: float = 0.0) -> list[InputEvent]:
        self._buffer += data
        self.last_feed_time = now
        events: list[InputEvent] = []

        while self._buffer:
            if self._in_paste:
                end = self._buffer.find(PASTE_END)
                if end >= 0:
                    cut = end + len(PASTE_END)
                    events.append(InputEvent("write", self._buffer[:cut]))
                    self._buffer = self._buffer[cut:]
                    self._in_paste = False
                    continue
                hold = _suffix_prefix_length(self._buffer, PASTE_END)
                safe = len(self._buffer) - hold
                if safe:
                    events.append(InputEvent("write", self._buffer[:safe]))
                    self._buffer = self._buffer[safe:]
                break

            match = _TOKEN_RE.search(self._buffer)
            if match is not None:
                if match.start():
                    events.append(
                        InputEvent("write", self._buffer[: match.start()])
                    )
                raw = match.group(0)
                self._buffer = self._buffer[match.end() :]
                if raw == PASTE_START:
                    # Pass the marker through too: Bash/readline needs the
                    # pair to treat the text as a paste rather than typing.
                    self._in_paste = True
                    events.append(InputEvent("write", raw))
                else:
                    events.append(self._classify(raw))
                continue

            hold = 0
            esc = self._buffer.rfind(b"\x1b")
            if esc >= 0:
                candidate = self._buffer[esc:]
                if _is_partial_sequence(candidate):
                    hold = len(candidate)
            safe = len(self._buffer) - hold
            if safe:
                events.append(InputEvent("write", self._buffer[:safe]))
                self._buffer = self._buffer[safe:]
            break

        return events

    def flush_stale(self, now: float, timeout: float = STALE_TIMEOUT) -> list[InputEvent]:
        """Release held bytes that did not become a recognized sequence."""

        if not self._buffer or now - self.last_feed_time < timeout:
            return []
        raw = self._buffer
        self._buffer = b""
        if self._in_paste:
            # The paste is still open; the terminal may deliver its closing
            # marker in a later chunk.  The bytes themselves are ordinary
            # pasted content and can be forwarded now.
            return [InputEvent("write", raw)]
        return [InputEvent("write", raw)]

    def flush_all(self) -> list[InputEvent]:
        """Forward every buffered byte, regardless of timing (cleanup/tests)."""

        if not self._buffer:
            return []
        raw = self._buffer
        self._buffer = b""
        return [InputEvent("write", raw)]

    def _classify(self, raw: bytes) -> InputEvent:
        if raw.startswith(b"\x1b[<"):
            match = _SGR_MOUSE_RE.fullmatch(raw)
            assert match is not None
            button = int(match.group(1))
            pressed = match.group(4) == b"M"
            wheel = _wheel_direction(button) if pressed else None
            return InputEvent(
                "mouse",
                raw,
                button=button,
                wheel=wheel,
                pressed=pressed,
            )

        if raw.startswith(b"\x1b[M"):
            button = raw[3] - 32
            return InputEvent(
                "mouse",
                raw,
                button=button,
                wheel=_wheel_direction(button),
                pressed=True,
            )

        tilde = _TILDE_RE.fullmatch(raw)
        if tilde is not None:
            code = tilde.group(1)
            if code == b"5":
                return InputEvent("scroll_up", raw)
            if code == b"6":
                return InputEvent("scroll_down", raw)
            return InputEvent("live", raw)

        if raw == b"\x1b[1;6F":
            return InputEvent("live", raw)

        # The tokenizer only matches the forms above; keep a safe fallback.
        return InputEvent("write", raw)
