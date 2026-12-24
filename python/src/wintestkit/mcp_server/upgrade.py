"""Notice that WinTestKit was upgraded while the server was running.

The server keeps the code it started with and imports some modules only when a tool needs them, so
after an upgrade it could mix two versions.
"""

from __future__ import annotations

import re
from pathlib import Path

import wintestkit
from wintestkit.mcp_server.failures import ToolFailure

_VERSION = re.compile(r'^__version__ = "([^"]+)"', re.MULTILINE)


def installed_version() -> str | None:
    """The version on disk now, or None while it cannot be read, such as during an upgrade.

    It is read from the source because the metadata of an editable install can be out of date.
    """
    try:
        source = Path(wintestkit.__file__).read_text(encoding="utf-8")
    except OSError:
        return None
    match = _VERSION.search(source)
    return match[1] if match else None


def check_version() -> None:
    """Refuse the call when the installed version is not the one this server runs."""
    running, installed = wintestkit.__version__, installed_version()
    if installed is None or installed == running:
        return
    raise ToolFailure(
        "restart-required",
        f"WinTestKit was changed from {running} to {installed} while this server was running.",
        recovery="Restart the WinTestKit MCP server, or ask the user to restart it.",
    )
