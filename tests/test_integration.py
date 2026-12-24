"""End-to-end tests that run the real wrapper inside an outer pseudo-terminal."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

import pytest
from pty_harness import TerminalHarness

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="PTY integration test requires a POSIX system"
)


@pytest.fixture
def harness_factory(tmp_path):
    created: list[TerminalHarness] = []

    def factory(rcfile: Path | None = None) -> TerminalHarness:
        rc = tmp_path / "bashrc"
        if rcfile is None:
            rc.write_text("PS1='prompt> '\n", encoding="utf-8")
        else:
            rc = rcfile
        harness = TerminalHarness(
            [
                sys.executable,
                "-m",
                "sticky_bash",
                "--rcfile",
                str(rc),
                "--noprofile",
            ]
        )
        created.append(harness)
        return harness

    yield factory
    for harness in created:
        harness.close()


def wait_for_prompt(harness: TerminalHarness) -> None:
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="initial Bash prompt in the sticky row",
    )


def test_sticky_command_line_survives_page_up_and_returns_live(harness_factory):
    harness = harness_factory()
    wait_for_prompt(harness)

    # The prompt starts at the top-left of a fresh terminal.  It should exist
    # once in the UI: pinned at the bottom, not duplicated in the top pane.
    assert harness.top_text().count("prompt>") == 0

    harness.send(
        b"for i in $(seq 1 80); do echo row-$i; done\r"
    )
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>")
        and "row-80" in harness.top_text(),
        what="command output and the next prompt",
    )

    # Type without executing: the command line must sit in the pinned row.
    harness.send(b"echo sticky-check")
    harness.wait_for(
        lambda: harness.bottom().endswith("prompt> echo sticky-check"),
        what="typed command in the sticky row",
    )
    live_top = harness.top_lines()

    # PageUp must move the top pane without disturbing the pinned command.
    harness.send(b"\x1b[5~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" SCROLL ")
        and harness.bottom().endswith("prompt> echo sticky-check")
        and harness.top_lines() != live_top,
        what="PageUp to change the viewport while preserving the command",
    )

    # More PageUps reach the beginning of scrollback; the command stays put.
    for _ in range(6):
        harness.send(b"\x1b[5~")
        harness.pump(0.08)
    harness.wait_for(
        lambda: any(line.strip() == "row-1" for line in harness.top_lines()),
        what="oldest scrollback line to become visible",
    )
    assert harness.bottom().startswith(" SCROLL ")
    assert harness.bottom().endswith("prompt> echo sticky-check")

    # F6 jumps back to live output; the same unexecuted command is still there.
    harness.send(b"\x1b[17~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt> echo sticky-check")
        and any(line.strip() == "row-80" for line in harness.top_lines()),
        what="F6 to return to the live view",
    )

    # The untouched input is still Bash's real input line: Enter executes it.
    harness.send(b"\r")
    harness.wait_for(
        lambda: "sticky-check" in harness.top_text()
        and harness.bottom().endswith("prompt>"),
        what="the preserved command to execute on Enter",
    )

    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


def test_full_screen_alternate_screen_gets_every_row_and_no_footer(
    harness_factory, tmp_path
):
    app = tmp_path / "alt_app.py"
    app.write_text(
        "import os, sys\n"
        "sys.stdout.write('\\x1b[?1049h\\x1b[2J\\x1b[HALT-APP')\n"
        "sys.stdout.flush()\n"
        "os.read(0, 1)\n"
        "sys.stdout.write('\\x1b[?1049l')\n"
        "sys.stdout.flush()\n",
        encoding="utf-8",
    )

    harness = harness_factory()
    wait_for_prompt(harness)

    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(app))}\r"
    harness.send(command.encode())
    harness.wait_for(
        lambda: harness.row_text(0) == "ALT-APP"
        and not harness.bottom().startswith(" LIVE |")
        and not harness.bottom().startswith(" SCROLL "),
        what="alternate-screen app to own the whole terminal",
    )

    # The helper script reads one canonical line; Enter delivers it.
    harness.send(b"x\r")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="sticky Bash prompt to return after the alternate-screen app exits",
    )

    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


def test_outer_terminal_modes_follow_child_paste_and_mouse_requests(
    harness_factory, tmp_path
):
    app = tmp_path / "mode_app.py"
    app.write_text(
        "import os, sys\n"
        "sys.stdout.write('\\x1b[?1003h\\x1b[?2004h')\n"
        "sys.stdout.flush()\n"
        "os.read(0, 1)\n"
        "sys.stdout.write('\\x1b[?1003l\\x1b[?2004l')\n"
        "sys.stdout.flush()\n",
        encoding="utf-8",
    )

    harness = harness_factory()
    wait_for_prompt(harness)

    def has_mode(mode: int) -> bool:
        return (mode << 5) in harness.screen.mode

    # Bash enables bracketed paste at its prompt; the wrapper keeps base mouse
    # tracking on so wheel events can become scrollback movement.
    harness.wait_for(
        lambda: has_mode(2004) and has_mode(1000) and not has_mode(1003),
        what="outer bracketed paste and base mouse mode from Bash",
    )

    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(app))}\r"
    harness.send(command.encode())
    harness.wait_for(
        lambda: has_mode(1003) and has_mode(2004) and not has_mode(1000),
        what="outer any-event mouse tracking requested by the child",
    )

    harness.send(b"x\r")
    harness.wait_for(
        lambda: has_mode(2004)
        and has_mode(1000)
        and not has_mode(1003)
        and harness.bottom().endswith("prompt>"),
        what="outer modes to follow the child back to the Bash prompt",
    )

    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


def test_mouse_wheel_scrolls_and_keeps_typed_input(harness_factory):
    harness = harness_factory()
    wait_for_prompt(harness)

    harness.send(b"seq 1 60\r")
    harness.wait_for(
        lambda: harness.bottom().endswith("prompt>")
        and "60" in harness.top_text(),
        what="number output",
    )
    harness.send(b"echo wheel-check")
    harness.wait_for(
        lambda: harness.bottom().endswith("prompt> echo wheel-check"),
        what="typed command before wheel scrolling",
    )
    live_lines = harness.top_lines()

    harness.send(b"\x1b[<64;5;5M")  # SGR mouse wheel up, three rows
    harness.wait_for(
        lambda: harness.bottom().startswith(" SCROLL 3 ")
        and harness.bottom().endswith("prompt> echo wheel-check")
        and harness.top_lines() != live_lines,
        what="wheel-up scrollback with the command line still pinned",
    )

    harness.send(b"\x1b[<65;5;5M")  # SGR mouse wheel down
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt> echo wheel-check"),
        what="wheel-down to return to the live view",
    )

    harness.send(b"\r")
    harness.wait_for(
        lambda: any(line.strip() == "wheel-check" for line in harness.top_lines()),
        what="the pinned command to execute after wheel scrolling",
    )
    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


def test_ctrl_c_interrupts_command_without_killing_the_wrapper(harness_factory):
    harness = harness_factory()
    wait_for_prompt(harness)

    harness.send(b"sleep 30\r")
    harness.pump(0.15)
    harness.send(b"\x03")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="Bash prompt after interrupting a foreground command",
    )

    harness.send(b"echo still-alive\r")
    harness.wait_for(
        lambda: any(
            line.strip() == "still-alive" for line in harness.top_lines()
        )
        and harness.bottom().endswith("prompt>"),
        what="the shell to accept another command after Ctrl+C",
    )
    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


def test_bracketed_paste_keeps_multiline_command_pending_until_enter(
    harness_factory,
):
    harness = harness_factory()
    wait_for_prompt(harness)

    paste = (
        b"\x1b[200~echo pasted-one\necho pasted-two\x1b[201~"
    )
    harness.send(paste)
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("echo pasted-two")
        and "prompt> echo pasted-one" in harness.top_text(),
        what="both pasted lines displayed with the cursor line pinned",
    )
    # Bracketed paste inserts newlines literally; nothing has executed yet.
    assert not any(
        line.strip() == "pasted-one" for line in harness.top_lines()
    )

    harness.send(b"\r")
    harness.wait_for(
        lambda: any(line.strip() == "pasted-one" for line in harness.top_lines())
        and any(line.strip() == "pasted-two" for line in harness.top_lines())
        and harness.bottom().endswith("prompt>"),
        what="both pasted commands to run after Enter",
    )
    harness.send(b"exit\r")
    assert harness.wait_exit() == 0
