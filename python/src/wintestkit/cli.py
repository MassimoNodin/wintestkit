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


# Every command with the line ``wtk --help`` shows for it. The module of a command is imported only
# when that command is chosen, so starting ``wtk`` doesn't load the whole tool.
_COMMANDS = {
    "run": "run tests",
    "discover": "list tests and pages",
    "describe": "show what a page offers (offline, imports nothing)",
    "find": "search what exists (offline, imports nothing)",
    "doctor": "check the environment",
    "highlight": "find and outline a page or element",
    "locate": "find the definitions that point at a live control",
    "suggest": "reuse, repair or generate a selector for a live control",
    "check": "resolve every element in a page or file, or one element",
    "inspect": "inspect the application UI Automation tree",
    "usages": "show where a page member is used (static)",
    "duplicates": "compare selectors",
    "lint": "lint page definitions statically",
    "spy": "pick locators with Ctrl+Click; Esc exits",
    "mcp": "start the local MCP stdio server",
    "serve": "start the editor JSON-RPC server",
    "flow": "list flows, run a flow",
    "init": "create a WinTestKit project",
    "report": "regenerate a saved HTML report",
    "coverage": "report which controls on screen the definitions already reach",
    "compare": "compare two saved results files",
    "import-namemapping": "generate a Python page from NameMapping XML",
    "unused": "estimate unused page definitions (static)",
}


def _chosen_command(argv: Sequence[str]) -> str | None:
    """The first word of ``argv`` that is neither an option nor the value of one."""
    words = iter(argv)
    for word in words:
        if word in ("--root", "--log-level"):
            next(words, None)
        elif not word.startswith("-"):
            return word
    return None


def build_parser(argv: Sequence[str] | None = None) -> argparse.ArgumentParser:
    """The parser for ``argv``, with the options of the command it names; all without ``argv``."""
    parser = argparse.ArgumentParser(
        prog="wtk",
        description="UI tests for Windows desktop applications (WPF, WinForms, Win32).",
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

    chosen = None if argv is None else _chosen_command(argv)
    # A word that isn't a command may be the value of a shortened option: then load them all.
    load_all = argv is None or (chosen is not None and chosen not in _COMMANDS)
    for name, summary in _COMMANDS.items():
        if load_all or name == chosen:
            module = name.replace("-", "_")
            importlib.import_module(f"wintestkit.commands.{module}").add_parser(subparsers)
        else:
            subparsers.add_parser(name, help=summary)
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


def _output_closed() -> bool:
    """Whether the program that reads the output has gone, as ``head`` does after its lines.

    The rest of the output is dropped, so Python has nothing left to complain about at exit.
    """
    try:
        sys.stdout.flush()
    except OSError:
        with contextlib.suppress(OSError, ValueError):
            sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
        return True
    return False


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI; returns the process exit code."""
    try:
        code = _main(argv)
    except OSError:
        if not _output_closed():
            raise
        return common.EXIT_OK
    _output_closed()
    return code


def _main(argv: Sequence[str] | None) -> int:
    _configure_streams()
    own, passthrough = _split_passthrough(list(sys.argv[1:] if argv is None else argv))
    parser = build_parser(own)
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
            command = next((arg for arg in own if arg in _COMMANDS), "")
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
        if isinstance(exc, OSError) and _output_closed():
            return common.EXIT_OK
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
    if log_level.upper() == "DEBUG":
        import traceback

        print("wtk: Something went wrong inside WinTestKit. Report this output:", file=sys.stderr)
        traceback.print_exc()
    else:
        print(
            "wtk: Something went wrong inside WinTestKit. Run the command again with "
            "wtk --log-level debug in front of its name, and report the output.",
            file=sys.stderr,
        )
    return common.EXIT_INTERNAL
