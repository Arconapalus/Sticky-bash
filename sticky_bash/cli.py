"""Command-line entry point for sticky-bash."""

from __future__ import annotations

import argparse
import os
import shutil
import sys

from . import __version__
from .app import StickyBashApp
from .locales import find_utf8_locale


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sticky-bash",
        description=(
            "Run Bash in a terminal that keeps the current command line "
            "pinned at the bottom while you scroll through output."
        ),
        epilog=(
            "Keys: PageUp/PageDown or mouse wheel scroll; F6 (or "
            "Ctrl+Shift+End) returns to the live view. Arguments after -- "
            "are passed to the shell."
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument(
        "--shell",
        default="bash",
        help="shell executable to run (default: bash)",
    )
    parser.add_argument(
        "--history",
        type=_positive_int,
        default=10_000,
        metavar="N",
        help="number of scrollback lines to keep (default: 10000)",
    )
    parser.add_argument(
        "--rcfile",
        metavar="FILE",
        help="Bash only: read FILE instead of ~/.bashrc",
    )
    parser.add_argument(
        "--norc",
        action="store_true",
        help="Bash only: do not read ~/.bashrc",
    )
    parser.add_argument(
        "--noprofile",
        action="store_true",
        help="Bash only: do not read system or personal profile files",
    )
    parser.add_argument(
        "shell_args",
        nargs=argparse.REMAINDER,
        help="arguments passed to the shell (put them after --)",
    )
    return parser


def _resolve_shell(shell: str) -> str | None:
    if "/" in shell:
        return shell if os.path.isfile(shell) and os.access(shell, os.X_OK) else None
    return shutil.which(shell)


def build_shell_argv(
    shell_path: str,
    args: argparse.Namespace,
) -> list[str]:
    is_bash = os.path.basename(shell_path) == "bash"
    if (args.rcfile or args.norc or args.noprofile) and not is_bash:
        raise ValueError("--rcfile, --norc, and --noprofile are Bash-only options")

    shell_args = list(args.shell_args)
    if shell_args and shell_args[0] == "--":
        shell_args = shell_args[1:]
    if shell_args and (
        args.rcfile or args.norc or args.noprofile
    ):
        raise ValueError(
            "do not combine --rcfile/--norc/--noprofile with shell arguments"
        )

    argv = [shell_path]
    if shell_args:
        argv.extend(shell_args)
        return argv

    if is_bash:
        if args.norc:
            argv.append("--norc")
        if args.noprofile:
            argv.append("--noprofile")
        if args.rcfile:
            argv.extend(["--rcfile", args.rcfile])
    # An interactive shell is selected automatically when stdin is a TTY.
    # The PTY slave is a TTY, so the shell remains interactive.
    return argv


def build_child_env(source: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if source is None else source)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["TERM_PROGRAM"] = "sticky-bash"
    env["TERM_PROGRAM_VERSION"] = __version__

    # pyte decodes child output as UTF-8.  If the effective inherited locale
    # is plain C (whether from LANG or an explicit LC_ALL), give the child an
    # installed UTF-8 locale so line editors and prompts do not fall back to
    # ASCII.
    locale_value = (
        env.get("LC_ALL")
        or env.get("LC_CTYPE")
        or env.get("LANG")
        or ""
    )
    if "utf" not in locale_value.lower():
        utf8_locale = find_utf8_locale()
        if env.get("LC_ALL"):
            env["LC_ALL"] = utf8_locale
        else:
            env["LANG"] = utf8_locale
            env.pop("LC_CTYPE", None)
    return env


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("stdin and stdout must both be a terminal (TTY)")

    shell_path = _resolve_shell(args.shell)
    if shell_path is None:
        parser.error(f"shell not found or not executable: {args.shell}")

    try:
        shell_argv = build_shell_argv(shell_path, args)
    except ValueError as exc:
        parser.error(str(exc))

    if args.rcfile and not os.path.isfile(args.rcfile):
        parser.error(f"rcfile not found: {args.rcfile}")

    try:
        size = os.get_terminal_size(sys.stdout.fileno())
        rows, cols = size.lines, size.columns
    except OSError:
        rows, cols = 24, 80

    app = StickyBashApp(
        argv=shell_argv,
        env=build_child_env(),
        rows=rows,
        cols=cols,
        history_lines=args.history,
    )
    return app.run()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
