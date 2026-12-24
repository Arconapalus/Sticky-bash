# Compatibility testing

`tests/test_compatibility.py` is the repeatable portability suite. It launches the real wrapper inside pseudo-terminals and checks the core contract: the current command line stays pinned and editable while PageUp/PageDown scroll the output, F6 returns to live output, and Enter executes the untouched input.

Run the complete test suite:

```bash
python3 -m pytest
```

Run only the compatibility matrix:

```bash
python3 -m pytest tests/test_compatibility.py -v
```

Optional cases skip cleanly when `zsh`, `tmux`, or the requested `terminfo` entry is not installed on the machine. The PTY tests require a POSIX system.

## Results from the test environment

Tested on 2026-12-24 in a Linux x86_64 Ubuntu 26.04 container with Python 3.14.8, GNU Bash 5.3.9, zsh 5.9, tmux 3.6a, and ncurses 6.6.

- Full suite: **67 passed**.
- Compatibility suite: **20 passed**.
- Optional tools were installed in the test environment to exercise zsh and tmux instead of skipping them.

| Area | Cases exercised | What was checked | Result |
| --- | --- | --- | --- |
| Outer terminal types | `xterm-256color`, `xterm`, `screen`, `screen-256color`, `tmux-256color`, `vt100`, `linux` | Prompt pinned; output grows; PageUp and PageDown move the viewport; F6 returns live; typed input executes; clean exit | Pass |
| Terminal sizes | 8x32, 10x40, 12x60, 24x80, 40x120 | Complete core flow at every size | Pass |
| Narrow footer | 8x32 with a command wider than the footer | Horizontal footer scrolling keeps the tail and cursor visible through PageUp/F6; command executes unchanged; a fresh prompt is visible after execution | Pass |
| Locales | `LANG=C`; `LANG=C.UTF-8`; `LC_ALL=C`; `LC_ALL=C.UTF-8` | Unicode command (`café-ok`) renders, stays pinned while scrolling, executes, and exits | Pass |
| Bash end-to-end suite | Bash 5.3.9 | Core flow, SGR mouse wheel, Ctrl+C interrupt, bracketed multi-line paste, alternate-screen program, outer mouse/paste mode mirroring | Pass |
| zsh | zsh 5.9 via `--shell zsh` | Core pin/scroll/execute flow, bracketed multi-line paste, Ctrl+C, alternate-screen program and prompt restoration | Pass |
| tmux | tmux 3.6a, 80x24 pane, `tmux-256color` when its terminfo is installed | Real wrapper inside a real tmux pane; typing, PageUp scrollback, F6, Enter execution, and exit status 0 | Pass |
| Unit and CLI tests | Screen, keys, UI math, CLI, environment | Escape parsing, scroll math, alternate-screen isolation, Bash-only option validation, locale promotion | Pass |

The outer terminal receives whatever `TERM` the wrapper inherited. The child shell always receives `TERM=xterm-256color` and `COLORTERM=truecolor`; the renderer maps child colors down to the outer terminal's capabilities.

## Issues found and fixed by this suite

- An explicit `LC_ALL=C` previously bypassed UTF-8 promotion: the child received plain C and curses could not render `é` correctly. The wrapper now detects the effective locale (including `LC_ALL`), selects an installed UTF-8 locale, and activates it for curses. `C.UTF-8` is preferred on Linux; `en_US.UTF-8` is a macOS-oriented fallback.
- After executing a long command that had horizontally scrolled the footer, the saved offset could slice away the fresh short prompt on the next row. The offset is now derived from the current cursor each frame, and the narrow-terminal regression test checks the next prompt is visible.

## Not covered by automated runs

- **macOS:** No macOS runner was available in this environment. The code uses POSIX PTYs, `termios`, and curses and has macOS locale fallbacks, but it should be verified on a Mac with the commands above. macOS Terminal and iTerm2 should be checked manually.
- **GUI terminal emulators:** The PTY harness emulates xterm control sequences and tmux is a real multiplexer, but Terminal.app, iTerm2, Ghostty, WezTerm, kitty, Alacritty, VS Code's integrated terminal, GNOME Terminal/Console, and Konsole were not launched. Differences in word-wheel conventions, paste shortcuts, or mouse-reporting preferences can only be confirmed in the real application.
- **Other shells:** fish, ksh, dash, PowerShell, and others can be passed to `--shell`, but they are not part of the tested matrix. Bash-only flags are intentionally rejected for non-Bash shells.
- **Native Windows:** Unsupported because the wrapper needs POSIX PTYs, `fork`, and `termios`. WSL should follow the Linux path but was not run separately.
- **Non-addressable terminals:** `TERM=dumb` and similar terminals without cursor-addressing capabilities are not supported by curses.
- **Older zsh releases:** Only zsh 5.9 was exercised. Zsh versions before bracketed-paste support may not enable outer bracketed paste, but basic pin/scroll behavior should still apply.
- **Older tmux releases:** Only tmux 3.6a was exercised; the key names and terminal feature negotiation may differ on much older versions.

## Manual checklist for real terminals and macOS

Run this on each terminal application and record: terminal name and version, `TERM`, shell and version, Python version, OS, and whether tmux was involved.

1. Start with default Bash: `sticky-bash`.
2. Run `seq 1 200`; type an unexecuted `echo sticky-check`; press PageUp several times, then PageDown, then F6. The tag should alternate between `LIVE` and `SCROLL N`, and the typed line should remain pinned and editable.
3. Use the mouse wheel while the prompt is pinned. On macOS terminals that use a different wheel gesture, note the exact shortcut and whether it reaches the wrapper.
4. While scrolled, keep typing and let more output arrive; the view should stay anchored and the command should remain intact. Press F6, then Enter, and confirm the command executes once.
5. Paste a two-line bracketed paste; confirm it waits for Enter instead of executing immediately. If the terminal asks about unsafe paste, test with the warning disabled.
6. Run `sleep 30`, press Ctrl+C, and confirm the prompt returns without exiting the wrapper.
7. Run `less README.md` or `vim README.md`; confirm the full-screen program owns every row, PageUp scrolls the program rather than sticky history, and quitting restores the previous prompt and scrollback.
8. Resize the window narrower and wider; confirm the pinned line stays visible and a full-screen application handles its own resize.
9. Type a command wider than the window but shorter than a wrapped line; confirm the footer scrolls horizontally. Execute it and confirm the next short prompt is fully visible.
10. Start zsh with `sticky-bash --shell zsh` and repeat the core checks. Confirm your normal `ZDOTDIR`/`.zshrc` prompt and aliases load.
11. Select text with the terminal's bypass gesture (usually Shift-drag) and copy it; confirm mouse reporting does not block selection.
12. Exit with `exit` and confirm the terminal cursor, colors, and mouse reporting are restored and the shell reports status 0.

On macOS, also run:

```bash
python3 -m pytest tests/test_compatibility.py -v
```

Record any skipped case and the reason, especially a missing `zsh`, `tmux`, or `terminfo` entry.
