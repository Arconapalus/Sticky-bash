"""Compatibility matrix for shells, terminal types, sizes, locales, and tmux.

The tests drive the real wrapper in a pseudo-terminal.  Unavailable optional
components (zsh, tmux, or a terminfo entry) are skipped rather than failed, so
the same file can run on Linux and macOS development machines.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time

import pytest
from pty_harness import ROOT, TerminalHarness

pytestmark = pytest.mark.skipif(
    os.name != "posix", reason="compatibility tests require POSIX PTYs"
)

TERMINAL_TYPES = [
    "xterm-256color",
    "xterm",
    "screen",
    "screen-256color",
    "tmux-256color",
    "vt100",
    "linux",
]
TERMINAL_SIZES = [(8, 32), (10, 40), (12, 60), (24, 80), (40, 120)]
LOCALE_ENVIRONMENTS = [
    {"LANG": "C", "LC_ALL": ""},
    {"LANG": "C.UTF-8", "LC_ALL": ""},
    {"LANG": "C", "LC_ALL": "C"},
    {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
]


def _terminfo_available(term: str) -> bool:
    infocmp = shutil.which("infocmp")
    if infocmp is None:
        return True
    result = subprocess.run(
        [infocmp, term],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


@pytest.fixture
def compat_factory(tmp_path):
    created: list[TerminalHarness] = []

    def factory(
        shell: str = "bash",
        *,
        term: str = "xterm-256color",
        rows: int = 12,
        cols: int = 60,
        env: dict[str, str] | None = None,
    ) -> TerminalHarness:
        child_env = dict(env or {})
        if shell == "bash":
            rc = tmp_path / "bashrc"
            if not rc.exists():
                rc.write_text("PS1='prompt> '\n", encoding="utf-8")
            argv = [
                sys.executable,
                "-m",
                "sticky_bash",
                "--rcfile",
                str(rc),
                "--noprofile",
            ]
        elif shell == "zsh":
            if shutil.which("zsh") is None:
                pytest.skip("zsh is not installed")
            zdotdir = tmp_path / "zdotdir"
            zdotdir.mkdir(exist_ok=True)
            rc = zdotdir / ".zshrc"
            if not rc.exists():
                rc.write_text("PS1='prompt> '\n", encoding="utf-8")
            child_env["ZDOTDIR"] = str(zdotdir)
            argv = [sys.executable, "-m", "sticky_bash", "--shell", "zsh"]
        else:
            raise AssertionError(f"unsupported test shell: {shell}")

        harness = TerminalHarness(
            argv, rows=rows, cols=cols, term=term, env=child_env
        )
        created.append(harness)
        return harness

    yield factory
    for harness in created:
        harness.close()


def _wait_for_prompt(harness: TerminalHarness, shell: str) -> None:
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what=f"initial {shell} prompt in the sticky row",
    )


def _exercise_sticky_session(
    harness: TerminalHarness,
    *,
    shell: str,
    marker: str,
) -> None:
    """Run the core pin/scroll/type/execute flow and exit cleanly."""

    _wait_for_prompt(harness, shell)
    assert harness.top_text().count("prompt>") == 0

    harness.send(b"for i in $(seq 1 80); do echo row-$i; done\r")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>")
        and any(line.strip() == "row-80" for line in harness.top_lines()),
        what=f"output and next prompt under {shell}",
    )

    command = f"echo {marker}"
    harness.send(command.encode("utf-8"))
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith(f"prompt> {command}"),
        what=f"typed command pinned under {shell}",
    )
    live_top = harness.top_lines()

    harness.send(b"\x1b[5~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" SCROLL ")
        and harness.bottom().endswith(f"prompt> {command}")
        and harness.top_lines() != live_top,
        what=f"PageUp scrolling with command pinned under {shell}",
    )

    page = max(1, harness.rows - 3)
    pages = (84 // page) + 2
    for _ in range(pages):
        harness.send(b"\x1b[5~")
        harness.pump(0.04)
    harness.wait_for(
        lambda: any(line.strip() == "row-1" for line in harness.top_lines())
        and harness.bottom().startswith(" SCROLL ")
        and harness.bottom().endswith(f"prompt> {command}"),
        what=f"oldest scrollback reachable under {shell}",
    )
    oldest_top = harness.top_lines()

    harness.send(b"\x1b[6~")
    harness.wait_for(
        lambda: harness.top_lines() != oldest_top
        and harness.bottom().startswith(" SCROLL ")
        and harness.bottom().endswith(f"prompt> {command}"),
        what=f"PageDown toward live output under {shell}",
    )

    harness.send(b"\x1b[17~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith(f"prompt> {command}")
        and any(line.strip() == "row-80" for line in harness.top_lines()),
        what=f"F6 return to live output under {shell}",
    )

    harness.send(b"\r")
    harness.wait_for(
        lambda: any(line.strip() == marker for line in harness.top_lines())
        and harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what=f"preserved command execution under {shell}",
    )

    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


@pytest.mark.parametrize("term", TERMINAL_TYPES)
def test_outer_terminal_type(compat_factory, term):
    if not _terminfo_available(term):
        pytest.skip(f"terminfo entry is not installed: {term}")
    harness = compat_factory(term=term, rows=12, cols=60)
    _exercise_sticky_session(harness, shell="bash", marker="term-ok")


@pytest.mark.parametrize(("rows", "cols"), TERMINAL_SIZES)
def test_terminal_size(compat_factory, rows, cols):
    harness = compat_factory(rows=rows, cols=cols)
    _exercise_sticky_session(harness, shell="bash", marker="ok")


def test_narrow_terminal_horizontally_scrolls_the_pinned_command(compat_factory):
    # The command fits on Bash's input line (so it stays one row) but is wider
    # than the footer once the tag is included, exercising footer hscroll.
    harness = compat_factory(rows=8, cols=32)
    _wait_for_prompt(harness, "bash")
    harness.send(b"seq 1 20\r")
    harness.wait_for(
        lambda: "20" in harness.top_text()
        and harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="scrollback for the narrow-footer test",
    )

    command = "echo longcompat-target"
    harness.send(command.encode())
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("longcompat-target"),
        what="the tail of a long command visible in a narrow pinned footer",
    )
    live_top = harness.top_lines()

    harness.send(b"\x1b[5~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" SCROLL ")
        and harness.bottom().endswith("longcompat-target")
        and harness.top_lines() != live_top,
        what="PageUp to preserve the horizontally scrolled command",
    )
    harness.send(b"\x1b[17~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("longcompat-target"),
        what="F6 to restore the narrow live footer",
    )
    harness.send(b"\r")
    harness.wait_for(
        lambda: any(
            line.strip() == "longcompat-target"
            for line in harness.top_lines()
        )
        and harness.bottom().endswith("prompt>"),
        what="the narrow-footer command to execute unchanged",
    )
    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


@pytest.mark.parametrize("locale_env", LOCALE_ENVIRONMENTS)
def test_locale_environment(compat_factory, locale_env):
    harness = compat_factory(rows=12, cols=60, env=locale_env)
    _exercise_sticky_session(harness, shell="bash", marker="caf\u00e9-ok")


def test_zsh_core_scrolling(compat_factory):
    harness = compat_factory("zsh", rows=12, cols=60)
    _exercise_sticky_session(harness, shell="zsh", marker="zsh-ok")


def test_zsh_paste_interrupt_and_full_screen(compat_factory, tmp_path):
    if shutil.which("zsh") is None:
        pytest.skip("zsh is not installed")

    app = tmp_path / "alt_app.py"
    app.write_text(
        "import os, sys\n"
        "sys.stdout.write('\\x1b[?1049h\\x1b[2J\\x1b[HALT-ZSH')\n"
        "sys.stdout.flush()\n"
        "os.read(0, 1)\n"
        "sys.stdout.write('\\x1b[?1049l')\n"
        "sys.stdout.flush()\n",
        encoding="utf-8",
    )

    harness = compat_factory("zsh", rows=12, cols=60)
    _wait_for_prompt(harness, "zsh")

    # Zsh enables bracketed paste by default; the wrapper should mirror it.
    harness.wait_for(
        lambda: harness.has_mode(2004), what="zsh bracketed-paste mode"
    )
    harness.send(b"\x1b[200~echo zpaste-one\necho zpaste-two\x1b[201~")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("echo zpaste-two")
        and "zpaste-one" in harness.top_text(),
        what="zsh multi-line pasted text",
    )
    assert not any(
        line.strip() == "zpaste-one" for line in harness.top_lines()
    )
    harness.send(b"\r")
    harness.wait_for(
        lambda: any(line.strip() == "zpaste-one" for line in harness.top_lines())
        and any(line.strip() == "zpaste-two" for line in harness.top_lines())
        and harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="zsh pasted commands after Enter",
    )

    harness.send(b"sleep 30\r")
    harness.pump(0.15)
    harness.send(b"\x03")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="zsh prompt after interrupting a foreground command",
    )

    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(app))}\r"
    harness.send(command.encode())
    harness.wait_for(
        lambda: harness.row_text(0) == "ALT-ZSH"
        and not harness.bottom().startswith(" LIVE |")
        and not harness.bottom().startswith(" SCROLL "),
        what="alternate-screen app to own every row under zsh",
    )
    harness.send(b"x\r")
    harness.wait_for(
        lambda: harness.bottom().startswith(" LIVE |")
        and harness.bottom().endswith("prompt>"),
        what="zsh prompt restored after alternate-screen app",
    )

    harness.send(b"exit\r")
    assert harness.wait_exit() == 0


def _run_tmux(base: list[str], *args: str, timeout: float = 8.0):
    return subprocess.run(
        [*base, *args],
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _wait_tmux(predicate, capture, what: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        text = capture()
        if predicate(text):
            return
        time.sleep(0.05)
    raise AssertionError(
        f"timed out waiting for {what}\n--- tmux pane ---\n{capture()}"
    )


def _last_nonempty_line(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines[-1] if lines else ""


def test_wrapper_inside_real_tmux(tmp_path):
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")

    pane_term = (
        "tmux-256color" if _terminfo_available("tmux-256color") else "screen-256color"
    )
    socket = f"sticky-bash-compat-{os.getpid()}"
    config = tmp_path / "tmux.conf"
    config.write_text(
        f"set -g default-terminal {pane_term}\n"
        "set -g status off\n"
        "set -g history-limit 0\n",
        encoding="utf-8",
    )
    tmux = ["tmux", "-L", socket, "-f", str(config)]
    rc = tmp_path / "bashrc"
    rc.write_text("PS1='prompt> '\n", encoding="utf-8")

    try:
        wrapper = shlex.join(
            [
                sys.executable,
                "-m",
                "sticky_bash",
                "--rcfile",
                str(rc),
                "--noprofile",
            ]
        )
        after_exit = (
            f"{wrapper}; code=$?; echo WRAPPER_EXIT=$code; sleep 60"
        )
        pane_command = shlex.join(
            [
                "env",
                f"PYTHONPATH={ROOT}",
                "LANG=C.UTF-8",
                "LC_ALL=",
                "sh",
                "-c",
                after_exit,
            ]
        )
        created = _run_tmux(
            tmux,
            "new-session",
            "-d",
            "-P",
            "-F",
            "#{pane_id}",
            "-s",
            "compat",
            "-x",
            "80",
            "-y",
            "24",
            "-c",
            str(ROOT),
            pane_command,
        )
        created.check_returncode()
        pane = created.stdout.strip()
        assert pane, created.stderr

        def capture() -> str:
            result = _run_tmux(tmux, "capture-pane", "-p", "-t", pane)
            return result.stdout if result.returncode == 0 else ""

        def send_literal(text: str) -> None:
            _run_tmux(tmux, "send-keys", "-l", "-t", pane, text).check_returncode()

        def send_key(key: str) -> None:
            _run_tmux(tmux, "send-keys", "-t", pane, key).check_returncode()

        _wait_tmux(
            lambda text: "LIVE |" in _last_nonempty_line(text)
            and _last_nonempty_line(text).endswith("prompt>"),
            capture,
            "pinned Bash prompt inside tmux",
        )

        send_literal(
            "for i in $(seq 1 80); do echo tmux-row-$i; done"
        )
        send_key("Enter")
        _wait_tmux(
            lambda text: "tmux-row-80" in text
            and "LIVE |" in _last_nonempty_line(text)
            and _last_nonempty_line(text).endswith("prompt>"),
            capture,
            "tmux command output and next prompt",
        )

        send_literal("echo tmux-sticky")
        _wait_tmux(
            lambda text: "LIVE |" in _last_nonempty_line(text)
            and _last_nonempty_line(text).endswith("prompt> echo tmux-sticky"),
            capture,
            "typed command pinned inside tmux",
        )
        live_text = capture()

        send_key("PageUp")
        _wait_tmux(
            lambda text: "SCROLL " in _last_nonempty_line(text)
            and _last_nonempty_line(text).endswith("prompt> echo tmux-sticky")
            and text != live_text,
            capture,
            "PageUp scrollback inside tmux",
        )

        send_key("F6")
        _wait_tmux(
            lambda text: "tmux-row-80" in text
            and "LIVE |" in _last_nonempty_line(text)
            and _last_nonempty_line(text).endswith("prompt> echo tmux-sticky"),
            capture,
            "F6 live view inside tmux",
        )

        send_key("Enter")
        _wait_tmux(
            lambda text: any(
                line.strip() == "tmux-sticky" for line in text.splitlines()
            )
            and _last_nonempty_line(text).endswith("prompt>"),
            capture,
            "command execution inside tmux",
        )

        send_literal("exit")
        send_key("Enter")
        _wait_tmux(
            lambda text: "WRAPPER_EXIT=0" in text,
            capture,
            "clean wrapper exit inside tmux",
        )
    finally:
        _run_tmux(tmux, "kill-server")
