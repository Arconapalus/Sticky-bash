"""Virtual terminal state with scrollback and alternate-screen support.

The live terminal state comes from pyte.  This subclass adds the two pieces a
scrollback UI needs:

* rows that scroll off the top of the normal screen are saved as compact span
  tuples, so old output can be redrawn without keeping every blank cell;
* the alternate screen (used by vim, less, top, and friends) is isolated from
  the normal screen and its scrollback.
"""

from __future__ import annotations

import copy
from collections import defaultdict, deque
from typing import Any

from pyte.screens import Cursor, Margins, Screen, StaticDefaultDict

# A saved span is (text, column_width, style).  ``style`` is a hashable tuple
# of the fields on pyte.screens.Char that affect appearance.
Span = tuple[str, int, tuple[Any, ...]]
SavedRow = tuple[Span, ...]

_ALT_SCREEN_MODES = frozenset((47, 1047, 1049))
_ALT_CLEAR_MODES = frozenset((1047, 1049))
_STYLE_FIELDS = (
    "fg",
    "bg",
    "bold",
    "italics",
    "underscore",
    "strikethrough",
    "reverse",
    "blink",
)


def style_key(char: Any) -> tuple[Any, ...]:
    """Return the appearance-related fields of a pyte Char."""

    return tuple(getattr(char, field) for field in _STYLE_FIELDS)


class StickyScreen(Screen):
    """A pyte screen with scrollback and an isolated alternate screen."""

    def __init__(self, columns: int, lines: int, history_lines: int = 10_000) -> None:
        # Screen.__init__ calls reset(), which has to tolerate not yet having
        # our attributes.
        self.alt_active = False
        self._main_state: dict[str, Any] | None = None
        super().__init__(columns, lines)
        self.scrollback: deque[SavedRow] = deque(maxlen=max(0, history_lines))
        self.archive_total = 0
        self._default_style = style_key(self.default_char)
        self._last_output_had_alt = False

    # ------------------------------------------------------------------
    # Scrollback capture
    # ------------------------------------------------------------------
    def _new_line(self) -> StaticDefaultDict:
        return StaticDefaultDict(self.default_char)

    def _copy_lines(self, lines: Any) -> dict[int, StaticDefaultDict]:
        copied: dict[int, StaticDefaultDict] = {}
        for y, line in lines.items():
            new_line = self._new_line()
            new_line.update(line)
            copied[y] = new_line
        return copied

    def _buffer_from_copy(self, lines: dict[int, StaticDefaultDict]) -> Any:
        buffer = defaultdict(self._new_line)
        buffer.update(lines)
        return buffer

    def _archive_line(self, line: Any, columns: int | None = None) -> None:
        """Append one row to scrollback as compact styled spans."""

        width = self.columns if columns is None else columns
        if width <= 0 or self.scrollback.maxlen == 0:
            return
        cells = [line[x] for x in range(width)]

        # Trim only visually blank trailing cells.  A colored background is
        # meaningful even when the character itself is a space.
        last = -1
        for x in range(width - 1, -1, -1):
            cell = cells[x]
            if not (cell.data == " " and style_key(cell) == self._default_style):
                last = x
                break
        if last < 0:
            row: SavedRow = ()
        else:
            spans: list[tuple[str, int, tuple[Any, ...]]] = []
            text_parts: list[str] = []
            run_style: tuple[Any, ...] | None = None
            run_width = 0
            for x in range(last + 1):
                cell = cells[x]
                cell_style = style_key(cell)
                if run_style is not None and cell_style != run_style:
                    spans.append(("".join(text_parts), run_width, run_style))
                    text_parts = []
                    run_width = 0
                run_style = cell_style
                run_width += 1
                # A wide character's second cell has data == "" and is only a
                # width placeholder.  Its column is still counted above.
                if cell.data:
                    text_parts.append(cell.data)
            if run_style is not None and run_width:
                spans.append(("".join(text_parts), run_width, run_style))
            row = tuple(spans)

        self.scrollback.append(row)
        self.archive_total += 1

    def row_spans(self, y: int) -> SavedRow:
        """Return a live screen row in the same compact form as scrollback."""

        return self._row_to_spans(self.buffer[y], self.columns)

    def _row_to_spans(self, line: Any, columns: int) -> SavedRow:
        cells = [line[x] for x in range(columns)]
        last = -1
        for x in range(columns - 1, -1, -1):
            cell = cells[x]
            if not (cell.data == " " and style_key(cell) == self._default_style):
                last = x
                break
        if last < 0:
            return ()

        spans: list[Span] = []
        text_parts: list[str] = []
        run_style: tuple[Any, ...] | None = None
        run_width = 0
        for x in range(last + 1):
            cell = cells[x]
            cell_style = style_key(cell)
            if run_style is not None and cell_style != run_style:
                spans.append(("".join(text_parts), run_width, run_style))
                text_parts = []
                run_width = 0
            run_style = cell_style
            run_width += 1
            if cell.data:
                text_parts.append(cell.data)
        if run_style is not None and run_width:
            spans.append(("".join(text_parts), run_width, run_style))
        return tuple(spans)

    def cells(self, y: int) -> list[Any]:
        """Return the cells of a live row, including default blanks."""

        line = self.buffer[y]
        return [line[x] for x in range(self.columns)]

    def row_is_blank(self, y: int) -> bool:
        """Whether a live row contains only default space cells."""

        line = self.buffer[y]
        return all(
            cell.data == " " and style_key(cell) == self._default_style
            for cell in (line[x] for x in range(self.columns))
        )

    def index(self) -> None:
        """Scroll down one line, archiving it when the normal screen scrolls."""

        top, bottom = self.margins or Margins(0, self.lines - 1)
        full_screen_region = top == 0 and bottom == self.lines - 1
        if (
            not self.alt_active
            and full_screen_region
            and self.cursor.y == bottom
        ):
            self._archive_line(self.buffer[top])
        super().index()

    def erase_in_display(self, how: int = 0, *args: Any, **kwargs: Any) -> None:
        super().erase_in_display(how, *args, **kwargs)
        # ED 3 explicitly clears saved lines, like xterm.
        if how == 3 and hasattr(self, "scrollback"):
            self.scrollback.clear()

    # ------------------------------------------------------------------
    # Alternate screen
    # ------------------------------------------------------------------
    def _snapshot_main(self) -> dict[str, Any]:
        return {
            "buffer": self._copy_lines(self.buffer),
            "cursor": copy.copy(self.cursor),
            "margins": copy.copy(self.margins),
            "mode": set(self.mode),
            "savepoints": copy.deepcopy(self.savepoints),
            "title": self.title,
            "icon_name": self.icon_name,
            "charset": self.charset,
            "g0_charset": self.g0_charset,
            "g1_charset": self.g1_charset,
            "tabstops": set(self.tabstops),
            "saved_columns": self.saved_columns,
        }

    def _enter_alt(self, clear: bool) -> None:
        self._main_state = self._snapshot_main()
        self.alt_active = True
        self.buffer = defaultdict(self._new_line)
        self.cursor = Cursor(0, 0)
        self.cursor.hidden = False
        self.margins = None
        self.savepoints = []
        if clear:
            self.erase_in_display(2)
        self.dirty.update(range(self.lines))
        self._last_output_had_alt = True

    def _leave_alt(self) -> None:
        state = self._main_state
        if state is None:
            self.alt_active = False
            return
        self.buffer = self._buffer_from_copy(state["buffer"])
        self.cursor = state["cursor"]
        self.margins = state["margins"]
        self.mode = state["mode"]
        self.savepoints = state["savepoints"]
        self.title = state["title"]
        self.icon_name = state["icon_name"]
        self.charset = state["charset"]
        self.g0_charset = state["g0_charset"]
        self.g1_charset = state["g1_charset"]
        self.tabstops = state["tabstops"]
        self.saved_columns = state["saved_columns"]
        self.alt_active = False
        self._main_state = None
        self.dirty.update(range(self.lines))

    def set_mode(self, *modes: int, **kwargs: Any) -> None:
        private = bool(kwargs.get("private"))
        if private:
            codes = set(modes)
            if codes & _ALT_SCREEN_MODES and not self.alt_active:
                self._enter_alt(clear=bool(codes & _ALT_CLEAR_MODES))
            if 1048 in codes:
                self.save_cursor()
        super().set_mode(*modes, **kwargs)

    def reset_mode(self, *modes: int, **kwargs: Any) -> None:
        private = bool(kwargs.get("private"))
        codes = set(modes)
        super().reset_mode(*modes, **kwargs)
        if private:
            if codes & _ALT_SCREEN_MODES and self.alt_active:
                self._leave_alt()
            if 1048 in codes:
                self.restore_cursor()

    def reset(self) -> None:
        # RIS returns to the normal screen before resetting terminal state.
        if getattr(self, "alt_active", False):
            self.alt_active = False
            self._main_state = None
        super().reset()
        if hasattr(self, "scrollback"):
            self.scrollback.clear()
        self._default_style = style_key(self.default_char)

    # ------------------------------------------------------------------
    # Resizing
    # ------------------------------------------------------------------
    def _resize_snapshot(
        self,
        state: dict[str, Any],
        old_lines: int,
        old_columns: int,
        new_lines: int,
        new_columns: int,
    ) -> None:
        drop = max(0, old_lines - new_lines)
        if drop:
            for y in range(drop):
                self._archive_line(state["buffer"][y], old_columns)

        rebuilt = defaultdict(self._new_line)
        for new_y in range(new_lines):
            old_y = new_y + drop
            if old_y not in state["buffer"]:
                continue
            old_line = state["buffer"][old_y]
            new_line = self._new_line()
            for x in range(new_columns):
                if x in old_line:
                    new_line[x] = old_line[x]
            if new_line:
                rebuilt[new_y] = new_line
        state["buffer"] = rebuilt

        cursor = state["cursor"]
        cursor.y = max(0, min(new_lines - 1, cursor.y - drop))
        cursor.x = max(0, min(new_columns, cursor.x))

        margins = state["margins"]
        if margins is not None:
            top = max(0, margins.top - drop)
            bottom = min(new_lines - 1, margins.bottom - drop)
            if bottom - top >= 1:
                state["margins"] = Margins(top, bottom)
            else:
                state["margins"] = None

    def resize(
        self,
        lines: int | None = None,
        columns: int | None = None,
    ) -> None:
        lines = lines or self.lines
        columns = columns or self.columns
        if lines == self.lines and columns == self.columns:
            return

        old_lines, old_columns = self.lines, self.columns
        if self.alt_active:
            if self._main_state is not None:
                self._resize_snapshot(
                    self._main_state,
                    old_lines,
                    old_columns,
                    lines,
                    columns,
                )
        elif lines < old_lines:
            # Rows pushed off the top by shrinking the window remain
            # reachable in scrollback.
            for y in range(old_lines - lines):
                self._archive_line(self.buffer[y], old_columns)

        super().resize(lines=lines, columns=columns)
        self._default_style = style_key(self.default_char)
        self.dirty.update(range(self.lines))

    # ------------------------------------------------------------------
    # Scrollback commands
    # ------------------------------------------------------------------
    def clear_scrollback(self) -> None:
        self.scrollback.clear()

    def scrollback_rows(self) -> list[SavedRow]:
        """Materialize scrollback for O(1) indexed access while drawing."""

        return list(self.scrollback)


def all_spans_text(row: SavedRow) -> str:
    """Join a saved row into plain text (handy in tests and debugging)."""

    return "".join(span[0] for span in row)
