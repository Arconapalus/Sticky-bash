<div align="center">

<img src="assets/sticky-bash-banner.png" alt="Sticky-bash - A Better Terminal for Developers" width="100%">

</div>

# sticky-bash

`sticky-bash` is a small terminal wrapper that runs a real interactive shell session (Bash by default, or zsh with `--shell zsh`) and keeps the line you are currently editing pinned at the bottom of the screen while you scroll through older output.

You keep typing directly into the shell. PageUp, PageDown, and the mouse wheel only move the viewport; the command line stays visible, keeps its cursor position, and still belongs to the shell. Press Enter and the untouched input executes normally.

```
┌──────────────────────────────────────────────┐
│ line-17                                      │
│ line-18                                      │
│ line-19                                      │
│ line-20                                      │   scrolling output /
│ line-21                                      │   scrollback viewport
│ ...                                          │
├──────────────────────────────────────────────┤
│ SCROLL 42 | prompt> git status --short       │   pinned command line
└──────────────────────────────────────────────┘
```

The tag on the pinned row shows `LIVE` when you are at the bottom or `SCROLL N` when you are looking `N` rows into the past.

## Features

- Real interactive shell under a pseudo-terminal, with job control, line editing, completion, colors, history, prompts, and normal startup files (Bash by default, or zsh via `--shell zsh`).
- Scrollback of up to 10,000 lines by default, with colors and text attributes preserved.
- Current command line pinned while scrolling, including the cursor and horizontal scrolling for long commands.
- New output continues arriving while you read older lines without dragging the viewport away.
- Typing, pasting, completing, and pressing Enter all act on the real shell input.
- Full-screen programs such as `vim`, `less`, and `top` take over the whole terminal as usual and are excluded from the normal scrollback.
- Bracketed paste stays intact, so a multi-line paste is inserted as one block and is not executed until you press Enter.
- Clean restore of cursor, colors, mouse modes, and terminal state on exit.

## Requirements

- Linux, macOS, or another POSIX system with PTYs and `curses`.
- Python 3.10 or newer.
- Bash (default) or zsh. Both have automated PTY coverage. Other POSIX shells can be launched with `--shell`, but the Bash-only startup options below do not apply, and other shells are not in the automated compatibility matrix.
- A UTF-8-capable ANSI terminal described by a working cursor-addressing `terminfo` entry. At least 256-color support gives the best results; 8/16-color and monochrome terminals fall back gracefully.

## Install

From this checkout, using a virtual environment (the installer is a normal Python CLI, so these commands work from Bash or zsh):

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
```

For development, install it in editable mode with the test requirements:

```bash
python3 -m pip install -e '.[dev]'
```

You can also run it straight from a source checkout without installing:

```bash
./sticky-bash
```

The installed command and the launcher are equivalent.

## Usage

Start a wrapped Bash session:

```bash
sticky-bash
```

Exit a session the same way you exit the underlying shell: type `exit` and press Enter, or press `Ctrl+D` on an empty prompt. `sticky-bash` restores your terminal state and returns you to your previous shell.

The shell runs with the same current directory and environment as the launcher. Its `TERM` is set to `xterm-256color`, `COLORTERM` to `truecolor`, and `TERM_PROGRAM` to `sticky-bash` so the child sees a known terminal identity. If the effective inherited locale is the plain `C` locale (from `LANG` or an explicit `LC_ALL=C`), it is replaced with an installed UTF-8 locale, preferring `C.UTF-8`, so the renderer, Readline/ZLE, and prompts use UTF-8.

### Using zsh

`sticky-bash` is the package and command name, but the wrapped shell is selectable:

```zsh
sticky-bash --shell zsh
sticky-bash --shell /bin/zsh
sticky-bash --shell "$SHELL"   # when your login shell is zsh
```

Zsh reads its normal `ZDOTDIR`/`.zshrc` startup files. The `--rcfile`, `--norc`, and `--noprofile` options are Bash-only and are rejected for zsh; pass zsh flags after `--` if needed. Zsh 5.9 has automated coverage for pinning, scrolling, command execution, bracketed paste, Ctrl+C, and full-screen programs; see [COMPATIBILITY.md](COMPATIBILITY.md).

All arguments after `--` go directly to the shell:

```bash
sticky-bash -- --login
sticky-bash -- -c 'echo non-interactive commands also work'
```

Startup-file and scrollback options:

```bash
sticky-bash --norc --noprofile
sticky-bash --rcfile ~/.bashrc.sticky
sticky-bash --history 50000
sticky-bash --shell "$SHELL"
```

Run `sticky-bash --help` for the complete option list.

### Keys

| Input               | Action                                                                              |
| ------------------- | ----------------------------------------------------------------------------------- |
| `PageUp`            | Scroll one page into scrollback (works with modifiers and `Shift+PageUp` variants). |
| `PageDown`          | Scroll one page toward the live view.                                               |
| Mouse wheel up/down | Scroll three lines through scrollback.                                              |
| `F6`                | Jump back to the live view.                                                         |
| `Ctrl+Shift+End`    | Jump back to the live view (for terminals that send `CSI 1;6 F`).                   |
| Everything else     | Forwarded unchanged to the shell or foreground program.                             |

`PageUp`, `PageDown`, and the wheel are only intercepted on the normal screen. Inside a full-screen program they are passed to that program, and mouse events are passed through once the program enables mouse reporting. `F6` and `Ctrl+Shift+End` are also passed through on the alternate screen.

Typing while scrolled does not jump the view. You can continue editing the pinned command, then press `F6` to see the live tail again without losing what you typed. While scrolled, the viewport stays anchored on the same line as new output arrives.

## How it works

`sticky-bash` does not modify Bash or zsh. It sits between your terminal and a real PTY:

1. `sticky_bash.pty_session` opens a pseudo-terminal, forks a session-leader child attached to it as its controlling terminal, and runs the shell there. It forwards queued input, non-blocking output, window-size changes, and `SIGWINCH`.
2. `sticky_bash.screen` subclasses `pyte.Screen` to maintain the virtual terminal: text, colors, attributes, wide characters, the normal screen, an isolated alternate screen, and a compact scrollback deque. Rows pushed off the top of the normal screen are saved as styled spans.
3. `sticky_bash.keys` tokenizes the outer terminal's input just enough to recognize page keys, the jump keys, mouse wheel reports, and bracketed paste. All other bytes, including arbitrary UTF-8, pass through to the child.
4. `sticky_bash.ui` draws the virtual terminal with `curses`:
   - On the normal screen, the row containing the child cursor is removed from the document and mirrored in a one-row footer pinned at the bottom.
   - Rows above that cursor are always shown as normal output. Rows below it are shown only up to the last nonblank row, so unused blank space at the bottom does not create a gap.
   - If the document is shorter than the viewport, the viewport is bottom-aligned so recent output sits immediately above the pinned row.
   - On the alternate screen, every row is drawn with no footer and no scrollback.
5. `sticky_bash.app` runs the event loop, owns the scroll offset, keeps the viewport anchored when output grows while scrolled, mirrors the child's bracketed-paste and mouse-tracking modes to the outer terminal, and restores everything on exit.

Because the child cursor is the anchor, the pinned row is the command line at a shell prompt. While a foreground command is producing output, it is the row where that command is currently printing; when the shell prints the next prompt, the new command line becomes pinned automatically.

## Terminal behavior and limits

- **Text selection:** Mouse reporting is enabled so the wheel works without terminal-specific bindings. Use your terminal's bypass gesture, usually holding `Shift` while dragging, to select text with the mouse, then use the terminal's normal copy shortcut. Many terminals also offer keyboard selection.
- **Native scrollbar:** Output lives in the wrapper's own scrollback, not in the terminal emulator's scrollback. Use `PageUp`, `PageDown`, or the mouse wheel to navigate it; your terminal's native scrollbar may not reflect it, and entering the curses full-screen view normally switches the outer terminal to its alternate screen.
- **Full-screen programs:** `vim`, `less`, `top`, `tmux`, and similar programs receive the full terminal, all rows, and raw key sequences. The wrapper's scrollback is untouched while they run. Returning to the normal screen restores the previous content and history.
- **Multi-line and narrow command editing:** The pinned row is the row holding the shell cursor. Earlier rows of a wrapped or multi-line command remain part of the normal output above it; only the cursor row stays pinned as you scroll. When a single command row is wider than the footer, the footer scrolls horizontally to keep the cursor visible. All input still belongs to one Readline/ZLE buffer and executes normally.
- **Resizing:** Shrinking moves rows pushed off the top into scrollback. Text is truncated or extended to the new width rather than reflowed. Full-screen applications handle their own resize behavior.
- **Scrollback semantics:** `ED 3` (`ESC[3J`) clears saved lines, matching xterm. Private margins used by full-screen panes do not archive rows. History is capped at the `--history` limit and the oldest lines are dropped first.
- **Curses assumptions:** The wrapper reads the inherited outer `TERM` and needs a working `terminfo` entry with cursor addressing (`xterm-256color`, `xterm`, `screen`, `tmux`, `vt100`, `linux`, and similar). The child shell receives `TERM=xterm-256color`; truecolor and 256-color output are approximated to the outer terminal's available palette, down to 8 colors or monochrome.
- **Shell scope:** Bash is the default and primary target; zsh is supported with `--shell zsh` and covered by automated tests. Other POSIX shells may work with `--shell`, but are not routinely tested, and Bash startup flags are not portable.
- **Platform scope:** Linux and other POSIX systems are supported; macOS is expected to work but was not available in the test environment, so it still needs a run on a Mac. Native Windows is not supported (the implementation relies on POSIX PTYs, `fork`, and `termios`); WSL uses the Linux path.

## Development

Run the test suite:

```bash
python3 -m pytest
```

Run only the portability matrix (Bash, zsh, terminal types, sizes, locales, and tmux):

```bash
python3 -m pytest tests/test_compatibility.py -v
```

The suite includes unit tests for the virtual screen, input parser, UI logic, CLI, and end-to-end tests that launch the real wrapper under a pseudo-terminal and drive it with a small terminal emulator. The end-to-end tests verify:

- the prompt and typed command survive PageUp, PageDown, wheel scrolling, and F6;
- Enter executes the preserved input;
- alternate-screen programs receive every row and restore the prompt afterward;
- Ctrl+C interrupts a foreground command without killing the wrapper;
- bracketed multi-line pastes remain pending until Enter;
- outer bracketed-paste and mouse-tracking modes follow the child program;
- the same pin/scroll/type/execute flow works across common `TERM` values, small and large terminal sizes, plain-C `LANG`/`LC_ALL` environments, zsh, and a real tmux pane.

`tests/test_compatibility.py` skips optional checks when zsh, tmux, or a terminfo entry is absent. See [COMPATIBILITY.md](COMPATIBILITY.md) for the tested matrix, results, and the manual checklist for real terminal emulators and macOS.

The integration tests use `os.fork()`. On Python 3.14 in a multi-threaded test runner they may emit a `DeprecationWarning`; they still pass.

Static checks can be run with `ruff check sticky_bash tests sticky-bash` if `ruff` is installed.

### Source layout

| File                          | Role                                                                                 |
| ----------------------------- | ------------------------------------------------------------------------------------ |
| `sticky_bash/cli.py`          | Argument parsing, TTY checks, shell resolution, child environment.                   |
| `sticky_bash/app.py`          | `select` event loop, signals, input events, output decoding, resize, mode mirroring. |
| `sticky_bash/pty_session.py`  | PTY spawn, non-blocking I/O, window size, termination.                               |
| `sticky_bash/screen.py`       | `pyte.Screen` subclass with scrollback and alternate-screen isolation.               |
| `sticky_bash/keys.py`         | Incremental escape-sequence and paste-aware input parser.                            |
| `sticky_bash/locales.py`      | UTF-8 locale discovery and activation for curses and the child shell.                |
| `sticky_bash/ui.py`           | Curses renderer, colors, pinned footer, scroll math.                                 |
| `sticky-bash`                 | Source-checkout launcher script.                                                     |
| `tests/pty_harness.py`        | Reusable outer-terminal PTY harness for end-to-end tests.                            |
| `tests/test_compatibility.py` | Portability matrix for shells, terminals, sizes, locales, and tmux.                  |
| `tests/`                      | Unit tests and PTY integration tests.                                                |
| `COMPATIBILITY.md`            | Test matrix, results, limitations, and manual terminal checklist.                    |

## Example session

```text
$ sticky-bash
LIVE | prompt> seq 1 100
...
LIVE | prompt> echo "still editing this line"
# press PageUp several times
SCROLL 51 | prompt> echo "still editing this line"
# keep typing; the footer follows you
SCROLL 51 | prompt> echo "still editing this line"
# press F6
LIVE | prompt> echo "still editing this line"
# press Enter
still editing this line
LIVE | prompt>
```

## License

No license has been specified for this checkout. Add one before distributing it.
