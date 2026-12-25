"""Command-line entry point of WinTestKit (``wtk``)."""

from __future__ import annotations

import argparse
import contextlib
import io
import logging
import os
import sys
from collections.abc import Callable, Sequence

from wintestkit import __version__
from wintestkit.commands import common

Handler = Callable[[argparse.Namespace], int]


def _command_modules() -> list[str]:
    return [
        "run",
        "discover",
        "describe",
        "find",
        "doctor",
        "highlight",
        "locate",
        "suggest",
        "check",
        "inspect",
        "usages",
        "duplicates",
        "lint",
        "spy",
        "mcp",
        "serve",
        "flow",
        "init",
        "report",
        "coverage",
        "compare",
        "import_namemapping",
        "unused",
    ]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wtk",
        description="UI test automation for Windows WPF applications.",
    )
    parser.add_argument("--version", action="version", version=f"wintestkit {__version__}")
    parser.add_argument("--root", metavar="DIR", help="project root (default: nearest project)")
    parser.add_argument(
        "--log-level",
        metavar="LEVEL",
        default=os.environ.get("WTK_LOG", "WARNING"),
        help="log level of the wintestkit logger (default: WARNING)",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    import importlib

    for name in _command_modules():
        importlib.import_module(f"wintestkit.commands.{name}").add_parser(subparsers)
    return parser


def _configure_logging(level: str) -> None:
    numeric = logging.getLevelNamesMapping().get(level.upper())
    if numeric is None:
        raise common.CommandError(
            f'Unknown log level "{level}". Use debug, info, warning or error.', common.EXIT_USAGE
        )
    logging.basicConfig(format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    logging.getLogger("wintestkit").setLevel(numeric)


def _split_passthrough(argv: list[str]) -> tuple[list[str], list[str]]:
    """Split ``wtk run -k x -- --pytest-arg`` at the first ``--``."""
    if "--" in argv:
        index = argv.index("--")
        return argv[:index], argv[index + 1 :]
    return argv, []


def _configure_streams() -> None:
    """Let non-ASCII marks (check, arrow, chevron) print when piped on Windows codepages."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if (
            reconfigure is None
            or str(getattr(stream, "encoding", "")).lower().replace("-", "") == "utf8"
        ):
            continue
        with contextlib.suppress(ValueError, OSError):  # a stream that cannot change keeps its own
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; returns the process exit code."""
    _configure_streams()
    own, passthrough = _split_passthrough(list(sys.argv[1:] if argv is None else argv))
    parser = build_parser()
    json_requested = "--json" in own
    parse_stderr = io.StringIO()
    try:
        if json_requested:
            with contextlib.redirect_stderr(parse_stderr):
                args = parser.parse_args(own)
        else:
            args = parser.parse_args(own)
    except SystemExit as exit_request:  # argparse exits on --help, --version and usage errors
        code = int(exit_request.code or 0) if isinstance(exit_request.code, int | None) else 2
        if json_requested and code:
            from wintestkit import envelope

            usage = parse_stderr.getvalue()
            print(usage, end="", file=sys.stderr)
            message = usage.strip().splitlines()[-1].partition("error: ")[2] or "Invalid arguments."
            command = next((arg for arg in own if arg in _command_modules()), "")
            if command == "flow":
                action = next((arg for arg in own if arg in ("list", "run")), "")
                command = f"flow {action}".strip()
            envelope.emit(envelope.error_document(command, code="usage", message=message))
        return code
    args.pytest_args = passthrough
    if not getattr(args, "command", None):
        parser.print_help()
        return common.EXIT_OK
    handler: Handler = args.handler
    try:
        _configure_logging(args.log_level)
        return handler(args)
    except common.CommandError as exc:
        if getattr(args, "json", False):
            from wintestkit import envelope

            code = exc.error or "usage"
            envelope.emit(envelope.error_document(args.command, code=code, message=str(exc)))
            return exc.code
        print(f"wtk: {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        return _report_exception(exc, args.log_level)


def _report_exception(exc: Exception, log_level: str) -> int:
    from wintestkit.errors import (
        AppNotRunningError,
        ConfigError,
        EnvironmentNotReadyError,
        WtkError,
    )
    from wintestkit.targets import TargetError

    if isinstance(exc, ConfigError | TargetError):
        print(f"wtk: {exc}", file=sys.stderr)
        return common.EXIT_USAGE
    if isinstance(exc, AppNotRunningError):
        print("wtk: The app isn't running. Start it and try again.", file=sys.stderr)
        return common.EXIT_ENVIRONMENT
    if isinstance(exc, EnvironmentNotReadyError):
        print("wtk: The environment is not ready. Run wtk doctor to check it.", file=sys.stderr)
        return common.EXIT_ENVIRONMENT
    if isinstance(exc, WtkError):
        print(f"wtk: {exc}", file=sys.stderr)
        return common.EXIT_FAILURE
    print("wtk: The command could not finish. Save diagnostics and report it.", file=sys.stderr)
    if log_level.upper() == "DEBUG":
        import traceback

        traceback.print_exc()
    return common.EXIT_INTERNAL
