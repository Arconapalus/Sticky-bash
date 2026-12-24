import pyte

from sticky_bash.screen import StickyScreen, all_spans_text


def make_screen(lines=5, columns=30, history=100):
    screen = StickyScreen(columns, lines, history_lines=history)
    return screen, pyte.Stream(screen)


def history_text(screen):
    return [all_spans_text(row) for row in screen.scrollback]


def test_full_screen_scroll_archives_rows_in_order():
    screen, stream = make_screen(lines=4)
    stream.feed("one\r\ntwo\r\nthree\r\nfour\r\nfive\r\n")
    assert history_text(screen) == ["one", "two"]
    assert [all_spans_text(screen.row_spans(y)) for y in range(4)] == [
        "three",
        "four",
        "five",
        "",
    ]


def test_partial_scroll_region_is_not_archived():
    screen, stream = make_screen(lines=5)
    # Restrict scrolling to rows 2..4 and print through them.
    stream.feed("\x1b[2;4r\x1b[4;1HAAA\r\nBBB\r\nCCC\r\n")
    assert history_text(screen) == []


def test_colored_and_styled_spans_are_preserved():
    screen, stream = make_screen(lines=2, columns=20)
    stream.feed("\x1b[31mred\x1b[0m plain\r\nnext")
    row = screen.row_spans(0)
    assert "".join(text for text, _, _ in row) == "red plain"
    assert row[0][0] == "red"
    assert row[0][2][0] == "red"  # fg
    assert row[1][0] == " plain"
    assert row[1][2][0] == "default"


def test_colored_trailing_spaces_are_not_trimmed():
    screen, stream = make_screen(lines=2, columns=10)
    stream.feed("\x1b[41m   \x1b[0m")
    row = screen.row_spans(0)
    assert "".join(text for text, _, _ in row) == "   "
    assert row[0][1] == 3


def test_wide_character_keeps_its_two_columns():
    screen, stream = make_screen(lines=2, columns=10)
    stream.feed("a界b")
    row = screen.row_spans(0)
    assert "".join(text for text, _, _ in row) == "a界b"
    assert sum(width for _, width, _ in row) == 4


def test_alternate_screen_is_isolated_and_does_not_add_history():
    screen, stream = make_screen(lines=4, columns=20)
    stream.feed("main-1\r\nmain-2\r\nmain-3\r\nmain-4")
    before = history_text(screen)

    stream.feed("\x1b[?1049h\x1b[2J\x1b[HALT-APP\r\n")
    assert screen.alt_active is True
    for index in range(12):
        stream.feed(f"alt-{index}\r\n")
    assert history_text(screen) == before

    stream.feed("\x1b[?1049l")
    assert screen.alt_active is False
    assert history_text(screen) == before
    assert [all_spans_text(screen.row_spans(y)) for y in range(4)] == [
        "main-1",
        "main-2",
        "main-3",
        "main-4",
    ]


def test_output_after_alternate_screen_resumes_normal_history():
    screen, stream = make_screen(lines=4, columns=20, history=10)
    stream.feed("one\r\ntwo\r\nthree\r\nfour")
    stream.feed("\x1b[?1049hALT\x1b[?1049l")
    stream.feed("\r\nfive\r\n")
    assert history_text(screen) == ["one", "two"]


def test_ed3_clears_saved_lines():
    screen, stream = make_screen(lines=3, history=20)
    stream.feed("a\r\nb\r\nc\r\nd\r\ne\r\n")
    assert history_text(screen) == ["a", "b", "c"]
    stream.feed("\x1b[3J")
    assert history_text(screen) == []


def test_shrinking_height_moves_dropped_rows_to_history():
    screen, stream = make_screen(lines=5, history=20)
    stream.feed("0\r\n1\r\n2\r\n3\r\n4")
    screen.resize(lines=3, columns=30)
    assert history_text(screen) == ["0", "1"]
    assert [all_spans_text(screen.row_spans(y)) for y in range(3)] == [
        "2",
        "3",
        "4",
    ]


def test_resize_during_alternate_screen_preserves_resized_main_screen():
    screen, stream = make_screen(lines=5, columns=10, history=20)
    stream.feed("aaaa\r\nbbbb\r\ncccc\r\ndddd")
    stream.feed("\x1b[?1049hALT")
    screen.resize(lines=3, columns=6)
    stream.feed("\x1b[?1049l")
    assert screen.alt_active is False
    assert [all_spans_text(screen.row_spans(y)) for y in range(3)] == [
        "cccc",
        "dddd",
        "",
    ]


def test_history_limit_is_respected():
    screen, stream = make_screen(lines=2, history=3)
    for index in range(10):
        stream.feed(f"line-{index}\r\n")
    assert history_text(screen) == ["line-6", "line-7", "line-8"]
