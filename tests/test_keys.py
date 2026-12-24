from sticky_bash.keys import (
    PASTE_END,
    PASTE_START,
    InputEvent,
    KeyParser,
)


def joined_writes(events):
    return b"".join(event.raw for event in events if event.kind == "write")


def test_plain_input_is_forwarded_unchanged():
    parser = KeyParser()
    events = parser.feed(b"echo hello \xe2\x9c\x93")
    assert events == [InputEvent("write", b"echo hello \xe2\x9c\x93")]


def test_page_keys_and_modified_page_keys_scroll():
    parser = KeyParser()
    cases = [
        (b"\x1b[5~", "scroll_up"),
        (b"\x1b[6~", "scroll_down"),
        (b"\x1b[5;2~", "scroll_up"),
        (b"\x1b[5;6~", "scroll_up"),
        (b"\x1b[6;5~", "scroll_down"),
    ]
    for sequence, expected in cases:
        events = parser.feed(sequence)
        assert [event.kind for event in events] == [expected]


def test_live_jump_sequences():
    parser = KeyParser()
    assert [e.kind for e in parser.feed(b"\x1b[17~")] == ["live"]
    assert [e.kind for e in parser.feed(b"\x1b[17;2~")] == ["live"]
    assert [e.kind for e in parser.feed(b"\x1b[1;6F")] == ["live"]


def test_partial_sequence_is_held_across_chunks():
    parser = KeyParser()
    assert parser.feed(b"abc\x1b[5") == [InputEvent("write", b"abc")]
    assert parser.has_pending()
    events = parser.feed(b"~xyz")
    assert [event.kind for event in events] == ["scroll_up", "write"]
    assert events[1].raw == b"xyz"


def test_lone_escape_is_flushed_after_timeout():
    parser = KeyParser()
    assert parser.feed(b"\x1b", now=10.0) == []
    assert parser.flush_stale(10.01) == []
    assert parser.flush_stale(10.1) == [InputEvent("write", b"\x1b")]


def test_sgr_mouse_wheel_and_click():
    parser = KeyParser()
    up = parser.feed(b"\x1b[<64;10;5M")[0]
    assert up.kind == "mouse"
    assert up.wheel == "up"
    assert up.button == 64
    assert up.pressed is True

    down = parser.feed(b"\x1b[<69;10;5M")[0]
    assert down.kind == "mouse"
    assert down.wheel == "down"

    click = parser.feed(b"\x1b[<0;10;5M")[0]
    assert click.kind == "mouse"
    assert click.wheel is None

    release = parser.feed(b"\x1b[<64;10;5m")[0]
    assert release.kind == "mouse"
    assert release.wheel is None
    assert release.pressed is False


def test_x10_mouse_wheel():
    parser = KeyParser()
    # Button 64 (wheel up) + 32 = 96, one-based coordinates + 32.
    event = parser.feed(b"\x1b[M" + bytes([96, 42, 37]))[0]
    assert event.kind == "mouse"
    assert event.wheel == "up"


def test_sgr_mouse_sequence_split_across_chunks():
    parser = KeyParser()
    assert parser.feed(b"\x1b[<6") == []
    events = parser.feed(b"4;3;4M")
    assert len(events) == 1
    assert events[0].wheel == "up"


def test_bracketed_paste_is_forwarded_verbatim():
    parser = KeyParser()
    payload = b"echo " + b"\x1b[5~" + b" not a scroll key"
    events = parser.feed(PASTE_START + payload + PASTE_END)
    assert all(event.kind == "write" for event in events)
    assert joined_writes(events) == PASTE_START + payload + PASTE_END


def test_streaming_bracketed_paste_preserves_terminator():
    parser = KeyParser()
    first = parser.feed(PASTE_START + b"first line\nsecond")
    # The start marker and payload without a partial terminator suffix can
    # flow through at once.
    assert joined_writes(first) == PASTE_START + b"first line\nsecond"
    assert parser.in_paste is True

    second = parser.feed(b" line\n" + PASTE_END)
    assert joined_writes(second) == b" line\n" + PASTE_END
    assert parser.in_paste is False


def test_paste_ending_in_partial_terminator_is_not_forwarded_prematurely():
    parser = KeyParser()
    events = parser.feed(PASTE_START + b"abc\x1b[20")
    assert joined_writes(events) == PASTE_START + b"abc"
    assert parser.has_pending()
    events = parser.feed(b"1~")
    assert joined_writes(events) == b"\x1b[201~"
    assert parser.in_paste is False


def test_stale_flush_while_paste_is_open_keeps_paste_state():
    parser = KeyParser()
    parser.feed(PASTE_START + b"abc\x1b[20", now=5.0)
    events = parser.flush_stale(5.1)
    assert joined_writes(events) == b"\x1b[20"
    assert parser.in_paste is True
    events = parser.feed(b"1~" + PASTE_END)
    assert joined_writes(events) == b"1~" + PASTE_END
    assert parser.in_paste is False


def test_unknown_escape_is_forwarded_without_waiting_long():
    parser = KeyParser()
    events = parser.feed(b"\x1b[99~")
    assert events == [InputEvent("write", b"\x1b[99~")]
