"""``wtk run``: run the tests through pytest with the WinTestKit options."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from wintestkit.commands import common

# pytest exit codes -> wtk exit codes
# (a test file that can't be loaded interrupts pytest too: see _LoadErrors)
_EXIT_MAP = {0: 0, 1: 1, 2: 4, 3: 4, 4: 2, 5: 5}

_FORWARDED = (
    ("launch", "--wtk-launch"),
    ("timeout", "--wtk-timeout"),
    ("app", "--wtk-app"),
    ("input_mode", "--wtk-input-mode"),
    ("actionability", "--wtk-actionability"),
    ("screenshots", "--wtk-screenshots"),
    ("slowmo", "--wtk-slowmo"),
    ("report", "--wtk-report"),
    ("events", "--wtk-events"),
    ("replay", "--wtk-replay"),
    ("replay_fps", "--wtk-replay-fps"),
    ("replay_scope", "--wtk-replay-scope"),
)


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "run",
        help="run tests",
        description="Run the tests with pytest. Put raw pytest arguments after `--`.",
    )
    parser.add_argument(
        "tests",
        nargs="*",
        metavar="TESTS",
        help="test ids or paths, or @FILE with one on each line",
    )
    parser.add_argument(
        "--launch",
        choices=("per-test", "attach"),
        help="start the app for each test, or use the one that is open",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        metavar="SECONDS",
        help="how long actions and checks wait (default: the project's timeout)",
    )
    parser.add_argument(
        "--app", metavar="PATH", help="the application to test, instead of the configured one"
    )
    parser.add_argument(
        "--input-mode",
        dest="input_mode",
        choices=("pattern", "mouse"),
        help="click through UI Automation, or with the real mouse",
    )
    parser.add_argument(
        "--actionability",
        choices=("exists", "strict"),
        help="act as soon as a control exists, or wait until it is visible and enabled",
    )
    parser.add_argument(
        "--screenshots",
        choices=("off", "on-failure", "every-step"),
        help="when to take screenshots for the report",
    )
    parser.add_argument(
        "--highlight", action="store_true", help="outline each control before acting on it"
    )
    parser.add_argument(
        "--slowmo", type=int, metavar="MS", help="pause this long after every action"
    )
    parser.add_argument("--report", metavar="DIR", help="folder for the report")
    parser.add_argument(
        "--no-report", action="store_true", help="write no report, screenshots or replay"
    )
    parser.add_argument("--no-html", action="store_true", help="write results.json only")
    parser.add_argument("--junit", metavar="PATH", help="also write a JUnit XML file")
    parser.add_argument(
        "--events",
        metavar="URL",
        help="stream run events to tcp://HOST:PORT or to a file, one JSON object on each line",
    )
    parser.add_argument(
        "--replay",
        choices=("off", "on", "retain-on-failure"),
        help="record the screen: never, always, or keep it only for failed tests",
    )
    parser.add_argument(
        "--replay-fps", type=float, metavar="FPS", help="replay pictures per second (up to 30)"
    )
    parser.add_argument(
        "--replay-scope",
        choices=("window", "desktop"),
        help="record the app's window or the whole desktop",
    )
    parser.add_argument(
        "-k", dest="keyword", metavar="EXPR", help="only tests whose names match, as in pytest"
    )
    parser.add_argument(
        "-m", dest="marker", metavar="EXPR", help="only tests with these markers, as in pytest"
    )
    parser.add_argument(
        "-x", dest="exitfirst", action="store_true", help="stop after the first failure"
    )
    parser.add_argument("--lf", action="store_true", help="re-run the last failures")
    parser.add_argument(
        "--no-env-check", action="store_true", help="skip the environment check before running"
    )
    parser.set_defaults(handler=run)


def build_pytest_args(args: argparse.Namespace) -> list[str]:
    """The pytest command line equivalent to the ``wtk run`` arguments."""
    argv: list[str] = []
    for attribute, option in _FORWARDED:
        value = getattr(args, attribute, None)
        if value is not None:
            argv += [option, str(value)]
    if args.highlight:
        argv.append("--wtk-highlight")
    if args.no_report:
        argv.append("--wtk-no-report")
    if args.no_html:
        argv.append("--wtk-no-html")
    if args.junit:
        argv.append(f"--junitxml={args.junit}")
    if args.keyword:
        argv += ["-k", args.keyword]
    if args.marker:
        argv += ["-m", args.marker]
    if args.exitfirst:
        argv.append("-x")
    if args.lf:
        argv.append("--lf")
    if os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
        argv += ["-p", "wintestkit.pytest_plugin"]  # the entry point will not load it
    for value in (*args.tests, *getattr(args, "pytest_args", [])):
        argv += _listed(value)
    return argv


def _listed(value: str) -> list[str]:
    """The arguments in ``@FILE``, one to a line, for a selection too long for a command line.

    pytest reads such a file as well, but before Python 3.12 in the code page of the PC, which
    breaks test ids with other characters.
    """
    path = Path(value[1:])
    if not value.startswith("@") or not path.is_file():
        return [value]
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line]


def _check_environment(root: Path) -> bool:
    """Run the quick environment checks; print the failures and return whether to proceed."""
    from wintestkit.config import load_config
    from wintestkit.doctor import run_checks
    from wintestkit.errors import ConfigError

    try:
        cfg = load_config(root)
    except ConfigError:
        return True  # reported by pytest as a usage error with the full message
    failures = [c for c in run_checks(cfg, quick=True) if c.status == "fail"]
    for check in failures:
        print(f"✗ {check.title}: {check.detail}", file=sys.stderr)
        if check.hint:
            print(f"  {check.hint}", file=sys.stderr)
    if failures:
        print("wtk: the environment is not ready for UI tests (see `wtk doctor`)", file=sys.stderr)
    return not failures


class _LoadErrors:
    """Counts the test files that can't be loaded, for which pytest stops before any test.

    Its exit code is then the one of an interrupted run; for ``wtk run`` it is a failure.
    """

    def __init__(self) -> None:
        self.count = 0

    def pytest_collectreport(self, report: Any) -> None:
        self.count += bool(report.failed)


def run(args: argparse.Namespace) -> int:
    import pytest

    root = common.resolve_root(args)
    if not args.no_env_check and not _check_environment(root):
        return common.EXIT_ENVIRONMENT
    argv = build_pytest_args(args)
    previous = Path.cwd()
    os.chdir(root)
    try:
        errors = _LoadErrors()
        code = int(pytest.main(argv, plugins=[errors]))
    finally:
        os.chdir(previous)
    if code == pytest.ExitCode.INTERRUPTED and errors.count:
        return common.EXIT_FAILURE
    return _EXIT_MAP.get(code, common.EXIT_INTERNAL)
