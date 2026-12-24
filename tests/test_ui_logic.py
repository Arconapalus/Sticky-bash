import pyte

from sticky_bash.keys import InputEvent
from sticky_bash.screen import StickyScreen
from sticky_bash.ui import (
    apply_scroll_event,
    color_to_index,
    document_length,
    live_document_indices,
    pinned_row,
)


def make_screen(lines=10, columns=40, history=100):
    screen = StickyScreen(columns, lines, history_lines=history)
    return screen, pyte.Stream(screen)


def test_prompt_at_top_is_pinned_and_future_blank_rows_are_hidden():
    screen, stream = make_screen()
    stream.feed("prompt> ")
    assert screen.cursor.y == 0
    assert pinned_row(screen) == 0
    assert live_document_indices(screen, 0) == []
    assert document_length(screen) == 0


def test_prompt_after_short_output_keeps_output_above_pinned_row():
    screen, stream = make_screen()
    stream.feed("prompt> echo hi\r\nhi\r\nprompt> ")
    assert screen.cursor.y == 2
    assert pinned_row(screen) == 2
    assert live_document_indices(screen, 2) == [0, 1]
    assert document_length(screen) == 2


def test_blank_lines_above_the_prompt_are_intentional_and_preserved():
    screen, stream = make_screen()
    stream.feed("output\r\n\r\nprompt> ")
    assert screen.cursor.y == 2
    assert live_document_indices(screen, 2) == [0, 1]


def test_nonblank_rows_below_the_cursor_are_preserved_in_order():
    screen, stream = make_screen(lines=6)
    stream.feed("top\r\nprompt> ")
    # Draw a status row below the prompt and then put the cursor back on the
    # prompt row, simulating an app using cursor addressing on the main screen.
    stream.feed("\x1b[5;1HSTATUS\x1b[2;1H")
    assert screen.cursor.y == 1
    assert pinned_row(screen) == 1
    assert live_document_indices(screen, 1) == [0, 2, 3, 4]


def test_hidden_cursor_means_no_pinned_row_and_no_footer():
    screen, stream = make_screen(lines=6)
    stream.feed("one\r\ntwo\r\n\x1b[?25l")
    assert pinned_row(screen) is None
    assert live_document_indices(screen, None) == [0, 1]
    assert document_length(screen) == 2


def test_document_length_includes_scrollback():
    screen, stream = make_screen(lines=4)
    stream.feed("line-1\r\nline-2\r\nline-3\r\nline-4\r\nline-5\r\nprompt> ")
    # Two rows have scrolled into history; the prompt is on row 3 and rows
    # 0..2 remain above it.
    assert len(screen.scrollback) == 2
    assert screen.cursor.y == 3
    assert document_length(screen) == 2 + 3


def test_scroll_event_math():
    up = InputEvent("scroll_up")
    down = InputEvent("scroll_down")
    live = InputEvent("live")
    wheel_up = InputEvent("mouse", wheel="up")
    wheel_down = InputEvent("mouse", wheel="down")
    assert apply_scroll_event(up, 0, 100, page=20) == 20
    assert apply_scroll_event(up, 95, 100, page=20) == 100
    assert apply_scroll_event(down, 10, 100, page=20) == 0
    assert apply_scroll_event(live, 42, 100, page=20) == 0
    assert apply_scroll_event(wheel_up, 0, 100, page=20, wheel_step=3) == 3
    assert apply_scroll_event(wheel_down, 2, 100, page=20, wheel_step=3) == 0
    assert apply_scroll_event(InputEvent("write", b"x"), 5, 100, page=20) is None


def test_color_mapping_handles_names_hex_and_truecolor():
    assert color_to_index("default") == -1
    assert color_to_index("red") == 1
    assert color_to_index("brightblue") == 12
    assert color_to_index("ff0000") == 9
    assert color_to_index("000000") == 0
    # Unknown truecolor is approximated to a valid xterm palette entry.
    assert 0 <= color_to_index("123456") <= 255
