import pytest

from sticky_bash.cli import build_child_env, build_parser, build_shell_argv


def parse(*args):
    return build_parser().parse_args(list(args))


def test_default_shell_argv_is_bare_bash():
    assert build_shell_argv("/bin/bash", parse()) == ["/bin/bash"]


def test_bash_rc_options_are_forwarded():
    argv = build_shell_argv(
        "/bin/bash", parse("--norc", "--noprofile", "--rcfile", "/tmp/myrc")
    )
    assert argv == [
        "/bin/bash",
        "--norc",
        "--noprofile",
        "--rcfile",
        "/tmp/myrc",
    ]


def test_arguments_after_double_dash_go_to_shell():
    argv = build_shell_argv("/bin/bash", parse("--", "-c", "echo hi"))
    assert argv == ["/bin/bash", "-c", "echo hi"]


def test_bash_only_options_rejected_for_other_shells():
    with pytest.raises(ValueError):
        build_shell_argv("/bin/zsh", parse("--norc"))


def test_rc_options_cannot_be_combined_with_explicit_shell_arguments():
    with pytest.raises(ValueError):
        build_shell_argv("/bin/bash", parse("--norc", "--", "-c", "true"))


def test_negative_history_is_rejected():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--history", "-1"])


def test_child_environment_sets_terminal_identity_and_utf8_locale():
    env = build_child_env({"PATH": "/usr/bin", "LANG": "C"})
    assert env["TERM"] == "xterm-256color"
    assert env["COLORTERM"] == "truecolor"
    assert env["TERM_PROGRAM"] == "sticky-bash"
    assert "utf" in env["LANG"].lower()


def test_child_environment_promotes_explicit_plain_c_lc_all():
    env = build_child_env(
        {"PATH": "/usr/bin", "LANG": "C.UTF-8", "LC_ALL": "C"}
    )
    assert "utf" in env["LC_ALL"].lower()


def test_child_environment_keeps_an_existing_utf8_locale():
    env = build_child_env({"PATH": "/usr/bin", "LANG": "en_US.UTF-8"})
    assert env["LANG"] == "en_US.UTF-8"
