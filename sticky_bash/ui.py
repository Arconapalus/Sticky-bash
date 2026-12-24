"""Curses renderer for the sticky terminal.

Layout in normal mode (H rows total):

    rows 0 .. H-2   scrolling output / scrollback viewport
    row  H-1        pinned live row (tag + Bash's current bottom screen row)

The virtual terminal underneath still has H rows.  Its bottom row is displayed
in the pinned footer, while every other row appears above it.  Full-screen
programs on the alternate screen use all H rows.
"""

from __future__ import annotations

import curses
from dataclasses import dataclass

from pyte.graphics import FG_BG_256
from wcwidth import wcwidth

from .keys import InputEvent
from .locales import activate_utf8_locale
from .screen import SavedRow, StickyScreen, style_key

_NAMED_COLORS = {
    "black": 0,
    "red": 1,
    "green": 2,
    "brown": 3,
    "blue": 4,
    "magenta": 5,
    "cyan": 6,
    "white": 7,
    "brightblack": 8,
    "brightred": 9,
    "brightgreen": 10,
    "brightbrown": 11,
    "brightblue": 12,
    "brightmagenta": 13,
    "brightcyan": 14,
    "brightwhite": 15,
    # pyte 0.8.x contains this spelling for bright magenta backgrounds.
    "bfightmagenta": 13,
}

_BASE16_RGB = [
    (0, 0, 0),
    (205, 0, 0),
    (0, 205, 0),
    (205, 205, 0),
    (0, 0, 238),
    (205, 0, 205),
    (0, 205, 205),
    (229, 229, 229),
    (127, 127, 127),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (92, 92, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
]
_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)
_XTERM_RGB: list[tuple[int, int, int]] = list(_BASE16_RGB)
for _r in _CUBE_LEVELS:
    for _g in _CUBE_LEVELS:
        for _b in _CUBE_LEVELS:
            _XTERM_RGB.append((_r, _g, _b))
for _i in range(24):
    _level = 8 + _i * 10
    _XTERM_RGB.append((_level, _level, _level))

_HEX_TO_INDEX: dict[str, int] = {}
for _index, _color in enumerate(FG_BG_256):
    _HEX_TO_INDEX.setdefault(_color.lower(), _index)


def _nearest_rgb(rgb: tuple[int, int, int], count: int = 256) -> int:
    best = 0
    best_distance = 1 << 60
    for index, candidate in enumerate(_XTERM_RGB[:count]):
        distance = (
            (rgb[0] - candidate[0]) ** 2
            + (rgb[1] - candidate[1]) ** 2
            + (rgb[2] - candidate[2]) ** 2
        )
        if distance < best_distance:
            best_distance = distance
            best = index
    return best


def color_to_index(color: str) -> int:
    """Convert a pyte color value to an xterm 0..255 index, or -1."""

    if color == "default":
        return -1
    if color in _NAMED_COLORS:
        return _NAMED_COLORS[color]
    hex_color = color.lstrip("#").lower()
    if len(hex_color) == 6:
        try:
            rgb = (
                int(hex_color[0:2], 16),
                int(hex_color[2:4], 16),
                int(hex_color[4:6], 16),
            )
        except ValueError:
            return -1
        exact = _HEX_TO_INDEX.get(hex_color)
        if exact is not None:
            return exact
        return _nearest_rgb(rgb, 256)
    return -1


def _clip_to_columns(text: str, max_columns: int) -> str:
    if max_columns <= 0:
        return ""
    out: list[str] = []
    used = 0
    for char in text:
        width = wcwidth(char)
        if width < 0:
            char = " "
            width = 1
        if used + width > max_columns:
            break
        out.append(char)
        used += width
    return "".join(out)


@dataclass(frozen=True)
class RenderResult:
    scroll: int
    max_scroll: int
    cursor: tuple[int, int] | None


class TerminalUI:
    """Owns curses, colors, and the top-pane + pinned-footer drawing."""

    def __init__(self, rows: int, cols: int) -> None:
        activate_utf8_locale()

        self.rows = max(2, rows)
        self.cols = max(1, cols)
        self._stdscr = curses.initscr()
        curses.noecho()
        curses.raw()
        curses.nonl()
        try:
            curses.intrflush(self._stdscr)
        except curses.error:
            pass

        self._win = curses.newwin(self.rows, self.cols, 0, 0)
        self._cursor_visible: bool | None = None
        self._footer_hscroll = 0
        self._attr_cache: dict[tuple[object, ...], int] = {}
        self._pair_cache: dict[tuple[int, int], int] = {}
        self._init_colors()
        self._set_cursor_visibility(False)

    # ------------------------------------------------------------------
    # Color and attribute handling
    # ------------------------------------------------------------------
    def _init_colors(self) -> None:
        self.has_color = False
        self.colors = 0
        self.pair_limit = 0
        self.next_pair = 3
        self.can_default = False
        self._live_attr = curses.A_BOLD | curses.A_REVERSE
        self._scroll_attr = curses.A_BOLD | curses.A_REVERSE

        try:
            if not curses.has_colors():
                return
            curses.start_color()
            self.has_color = True
            self.colors = curses.COLORS
            self.pair_limit = curses.COLOR_PAIRS
            try:
                curses.use_default_colors()
                self.can_default = True
            except curses.error:
                self.can_default = False

            if self.colors >= 4 and self.pair_limit > 3:
                # Pair 1: LIVE tag (black on green)
                # Pair 2: SCROLL tag (black on yellow)
                curses.init_pair(1, 0, min(2, self.colors - 1))
                curses.init_pair(2, 0, min(3, self.colors - 1))
                self._live_attr = curses.color_pair(1) | curses.A_BOLD
                self._scroll_attr = curses.color_pair(2) | curses.A_BOLD
        except curses.error:
            self.has_color = False
            self.pair_limit = 0

    def _fit_color(self, index: int, background: bool = False) -> int:
        if index < 0:
            if self.can_default:
                return -1
            return 0 if background else min(7, self.colors - 1)
        if self.colors >= 256:
            return index
        if self.colors >= 16:
            return index if index < 16 else _nearest_rgb(
                _XTERM_RGB[index], 16
            )
        limit = max(1, min(8, self.colors))
        return index if index < limit else _nearest_rgb(_XTERM_RGB[index], limit)

    def _allocate_pair(self, fg: int, bg: int) -> int | None:
        key = (fg, bg)
        existing = self._pair_cache.get(key)
        if existing is not None:
            return existing
        if self.next_pair >= self.pair_limit:
            return None
        pair = self.next_pair
        try:
            curses.init_pair(pair, fg, bg)
        except curses.error:
            return None
        self.next_pair += 1
        self._pair_cache[key] = pair
        return pair

    def _pair_for(self, fg_index: int, bg_index: int) -> int:
        fg = self._fit_color(fg_index, background=False)
        bg = self._fit_color(bg_index, background=True)
        pair = self._allocate_pair(fg, bg)
        if pair is not None:
            return pair
        # Pair table exhausted on a small terminal: retry with base colors.
        if fg < 8:
            coarse_fg = fg
        else:
            coarse_fg = self._fit_color(_nearest_rgb(_XTERM_RGB[fg], 8))
        if bg < 8:
            coarse_bg = bg
        else:
            coarse_bg = self._fit_color(
                _nearest_rgb(_XTERM_RGB[bg], 8), background=True
            )
        pair = self._allocate_pair(coarse_fg, coarse_bg)
        return 0 if pair is None else pair

    def attr_for(self, style: tuple[object, ...]) -> int:
        cached = self._attr_cache.get(style)
        if cached is not None:
            return cached

        (
            fg_name,
            bg_name,
            bold,
            italics,
            underscore,
            strikethrough,
            reverse,
            blink,
        ) = style
        attr = 0
        if self.has_color:
            fg_index = color_to_index(str(fg_name))
            bg_index = color_to_index(str(bg_name))
            if fg_index >= 0 or bg_index >= 0:
                pair = self._pair_for(fg_index, bg_index)
                if pair:
                    attr |= curses.color_pair(pair)

        if bold:
            attr |= curses.A_BOLD
        if italics:
            attr |= getattr(curses, "A_ITALIC", 0)
        if underscore:
            attr |= curses.A_UNDERLINE
        if strikethrough:
            attr |= getattr(curses, "A_STRIKEOUT", 0)
        if reverse:
            attr |= curses.A_REVERSE
        if blink:
            attr |= curses.A_BLINK
        self._attr_cache[style] = attr
        return attr

    # ------------------------------------------------------------------
    # Window management
    # ------------------------------------------------------------------
    def resize(self, rows: int, cols: int) -> None:
        rows = max(2, rows)
        cols = max(1, cols)
        self.rows, self.cols = rows, cols
        try:
            curses.update_lines_cols()
        except curses.error:
            pass
        try:
            curses.resizeterm(rows, cols)
        except curses.error:
            pass
        old_window = self._win
        try:
            self._win = curses.newwin(rows, cols, 0, 0)
            if old_window is not self._stdscr and old_window is not self._win:
                try:
                    old_window.delwin()
                except curses.error:
                    pass
        except curses.error:
            # Last-resort fallback for terminals that cannot make a window
            # larger than the original curses screen.
            try:
                self._stdscr.resize(rows, cols)
            except curses.error:
                pass
            self._win = self._stdscr
        try:
            self._win.clearok(True)
        except curses.error:
            pass

    def _set_cursor_visibility(self, visible: bool) -> None:
        if self._cursor_visible == visible:
            return
        try:
            curses.curs_set(1 if visible else 0)
        except curses.error:
            pass
        self._cursor_visible = visible

    def finish(self) -> None:
        try:
            curses.endwin()
        except curses.error:
            pass

    # ------------------------------------------------------------------
    # Drawing primitives
    # ------------------------------------------------------------------
    def _put(
        self,
        y: int,
        x: int,
        text: str,
        columns: int,
        attr: int,
    ) -> None:
        if not text or columns <= 0 or x >= self.cols or x < 0:
            return
        clipped = _clip_to_columns(text, min(columns, self.cols - x))
        if not clipped:
            return
        try:
            self._win.addstr(y, x, clipped, attr)
        except curses.error:
            # Writing the bottom-right cell often raises after placing the
            # character; there is nothing else to do in that case.
            pass

    def _draw_spans(self, y: int, spans: SavedRow) -> None:
        x = 0
        for text, width, style in spans:
            if x >= self.cols:
                break
            self._put(y, x, text, width, self.attr_for(style))
            x += width

    def _draw_footer(
        self,
        screen: StickyScreen,
        scroll: int,
        pin_y: int,
    ) -> tuple[int, int] | None:
        """Draw the pinned command line and return its cursor position."""

        width = self.cols
        footer_y = self.rows - 1
        live = scroll == 0
        label = " LIVE " if live else f" SCROLL {scroll} "
        label_attr = self._live_attr if live else self._scroll_attr
        self._put(footer_y, 0, label, len(label), label_attr)
        if len(label) + 2 <= width:
            self._put(footer_y, len(label), "| ", 2, curses.A_DIM)

        text_x = len(label) + 2
        available = max(0, width - text_x)
        cursor = screen.cursor
        cx = max(0, min(width - 1, cursor.x))

        if available > 0:
            # Derive the offset from the cursor each frame.  Keeping an old
            # right-edge offset across a redraw can hide a fresh short prompt
            # that follows a long command.
            largest = max(0, width - available)
            self._footer_hscroll = max(
                0, min(cx - available + 1, largest)
            )
        else:
            self._footer_hscroll = 0

        cells = screen.cells(pin_y)
        start_col = self._footer_hscroll
        visible_cols = min(available, max(0, width - start_col))
        if available > 0 and visible_cols > 0:
            run_style: tuple[object, ...] | None = None
            run_parts: list[str] = []
            run_x = 0
            run_width = 0
            for offset in range(visible_cols):
                cell = cells[start_col + offset]
                cell_style = style_key(cell)
                if run_style is not None and cell_style != run_style:
                    self._put(
                        footer_y,
                        text_x + run_x,
                        "".join(run_parts),
                        run_width,
                        self.attr_for(run_style),
                    )
                    run_x += run_width
                    run_parts = []
                    run_width = 0
                run_style = cell_style
                run_width += 1
                if cell.data:
                    run_parts.append(cell.data)
            if run_style is not None and run_width:
                self._put(
                    footer_y,
                    text_x + run_x,
                    "".join(run_parts),
                    run_width,
                    self.attr_for(run_style),
                )

        if available > 0 and start_col <= cx < start_col + available:
            cursor_x = text_x + (cx - start_col)
            if 0 <= cursor_x < width:
                return (footer_y, cursor_x)
        return None

    # ------------------------------------------------------------------
    # Public render
    # ------------------------------------------------------------------
    def draw(self, screen: StickyScreen, scroll: int) -> RenderResult:
        self._win.erase()
        height, width = self.rows, self.cols
        cursor_pos: tuple[int, int] | None = None

        if screen.alt_active:
            # Full-screen applications get every row; there is no Bash prompt
            # to pin while they are active.
            for y in range(min(height, screen.lines)):
                self._draw_spans(y, screen.row_spans(y))
            cursor = screen.cursor
            if not getattr(cursor, "hidden", False):
                cursor_pos = (
                    max(0, min(height - 1, cursor.y)),
                    max(0, min(width - 1, cursor.x)),
                )
            effective_scroll = 0
            max_scroll = 0
        else:
            pin_y = pinned_row(screen)
            live_indices = live_document_indices(screen, pin_y)
            history = screen.scrollback_rows()
            history_len = len(history)
            document_size = history_len + len(live_indices)

            top_rows = height if pin_y is None else max(0, height - 1)
            max_scroll = max(0, document_size - top_rows)
            effective_scroll = max(0, min(scroll, max_scroll))

            # A negative start bottom-aligns a short document against the
            # pinned row, so recent output sits directly above the command
            # line instead of leaving a gap beneath it.
            start = document_size - top_rows - effective_scroll
            for pane_y in range(top_rows):
                doc_index = start + pane_y
                if doc_index < 0 or doc_index >= document_size:
                    continue
                if doc_index < history_len:
                    row = history[doc_index]
                else:
                    screen_y = live_indices[doc_index - history_len]
                    row = screen.row_spans(screen_y)
                self._draw_spans(pane_y, row)

            if pin_y is not None:
                cursor_pos = self._draw_footer(
                    screen, effective_scroll, pin_y
                )

        if cursor_pos is not None:
            try:
                self._win.move(*cursor_pos)
            except curses.error:
                cursor_pos = None
        self._set_cursor_visibility(cursor_pos is not None)
        self._win.noutrefresh()
        curses.doupdate()
        return RenderResult(
            scroll=effective_scroll,
            max_scroll=max_scroll,
            cursor=cursor_pos,
        )


def pinned_row(screen: StickyScreen) -> int | None:
    """Return the screen row that holds the live cursor, if it is shown."""

    if screen.alt_active or getattr(screen.cursor, "hidden", False):
        return None
    return max(0, min(screen.lines - 1, screen.cursor.y))


def live_document_indices(
    screen: StickyScreen,
    pin_y: int | None,
) -> list[int]:
    """Screen rows to show above the pinned row, in display order.

    Rows *below* the cursor are usually unused space at the bottom of the
    terminal.  Trailing blank rows there are omitted so the pinned command
    line can sit directly under the latest output.  Rows above the cursor are
    always kept: blank lines between output and the prompt are intentional.
    """

    count = screen.lines
    if pin_y is None:
        last = -1
        for y in range(count - 1, -1, -1):
            if not screen.row_is_blank(y):
                last = y
                break
        return list(range(last + 1))

    indices = list(range(pin_y))
    last_below = -1
    for y in range(count - 1, pin_y, -1):
        if not screen.row_is_blank(y):
            last_below = y
            break
    if last_below >= 0:
        indices.extend(range(pin_y + 1, last_below + 1))
    return indices


def document_length(screen: StickyScreen) -> int:
    """Number of rows in the normal-screen scrollback document."""

    if screen.alt_active:
        return len(screen.scrollback) + screen.lines
    pin_y = pinned_row(screen)
    return len(screen.scrollback) + len(
        live_document_indices(screen, pin_y)
    )


def apply_scroll_event(
    event: InputEvent,
    scroll: int,
    max_scroll: int,
    page: int,
    wheel_step: int = 3,
) -> int | None:
    """Return a new scroll offset for a navigation event, else None."""

    if event.kind == "scroll_up":
        return min(max_scroll, scroll + max(1, page))
    if event.kind == "scroll_down":
        return max(0, scroll - max(1, page))
    if event.kind == "live":
        return 0
    if event.kind == "mouse" and event.wheel is not None:
        if event.wheel == "up":
            return min(max_scroll, scroll + wheel_step)
        if event.wheel == "down":
            return max(0, scroll - wheel_step)
    return None
