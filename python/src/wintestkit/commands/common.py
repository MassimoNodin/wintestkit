"""Helpers shared by the sub-commands."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.config import WtkConfig
    from wintestkit.inventory import Inventory

EXIT_OK = 0
EXIT_FAILURE = 1  # test failures, element not found, check failures
EXIT_USAGE = 2  # usage or configuration error
EXIT_ENVIRONMENT = 3  # environment not ready / application not running
EXIT_INTERNAL = 4
EXIT_NO_TESTS = 5


class CommandError(Exception):
    """A user-facing failure with a chosen exit code (message printed without traceback).

    ``error`` is the error code in the JSON document, when the exit code alone doesn't say enough.
    """

    def __init__(self, message: str, code: int = EXIT_FAILURE, *, error: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.error = error


def resolve_root(args: argparse.Namespace) -> Path:
    """The project root: ``--root``, the nearest folder with settings, or the current folder."""
    from wintestkit.config import find_project_root

    explicit: str | None = getattr(args, "root", None)
    if explicit:
        return Path(explicit).resolve()
    cwd = Path.cwd()
    return find_project_root(cwd) or cwd


def relative_path(path: str, root: Path) -> str:
    """``path`` below ``root`` with forward slashes; as it is when it lies elsewhere."""
    try:
        return Path(path).relative_to(root).as_posix()
    except ValueError:
        return path


def need_project(args: argparse.Namespace, root: Path) -> None:
    """Refuse a folder without settings, for a command that found nothing to read in it.

    Without this, a command started in the wrong folder answers as if all is well.
    """
    from wintestkit.config import has_settings

    if has_settings(root):
        return
    if getattr(args, "root", None):
        message = f"No WinTestKit project in {root}. Check --root."
    else:
        message = "No WinTestKit project here. Run this in your project's folder or pass --root."
    raise CommandError(message, EXIT_USAGE, error="no-project")


def read_project(args: argparse.Namespace) -> Inventory:
    """What the project's source offers, without importing it or touching the application."""
    from wintestkit.inventory import build_inventory

    root = resolve_root(args)
    found = build_inventory(root)
    if not (found.pages or found.flows or found.inline_selectors or found.diagnostics):
        need_project(args, root)
    return found


def load(args: argparse.Namespace) -> WtkConfig:
    from wintestkit.config import load_config

    return load_config(resolve_root(args))


def print_json(data: Any, *, pretty: bool = False, stream: TextIO | None = None) -> None:
    out = stream or sys.stdout
    if pretty:
        out.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    else:
        out.write(json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n")
    out.flush()


def add_json_arguments(parser: argparse.ArgumentParser) -> None:
    """``--json`` for the shared document."""
    parser.add_argument("--json", action="store_true", help="print one JSON document")


def is_tty(stream: TextIO | None = None) -> bool:
    out = stream or sys.stdout
    return bool(getattr(out, "isatty", lambda: False)())


def attach_app(cfg: WtkConfig, *, launch: bool | None = None) -> App:
    """Attach to the configured application.

    ``launch`` is the command's ``--launch`` option: start the application when it is not running.
    ``None`` is for a command without that option, so that its message doesn't name it.
    """
    from wintestkit.app import App
    from wintestkit.errors import AppNotRunningError, ConfigError
    from wintestkit.inspector.messages import friendly_app

    if cfg.app is None:
        raise ConfigError(cfg.no_app_message, key="app")
    try:
        return App.attach(process=cfg.app.process_name, companions=cfg.app.companions)
    except AppNotRunningError:
        if not launch:
            can_launch = launch is not None and cfg.app.path is not None
            advice = "Start it, or pass --launch." if can_launch else "Start it and try again."
            raise CommandError(
                f"{friendly_app(cfg.app.process_name)} isn't running. {advice}",
                EXIT_ENVIRONMENT,
                error="app-not-running",
            ) from None
    from wintestkit.pytest_plugin import launch_app

    return launch_app(cfg)
