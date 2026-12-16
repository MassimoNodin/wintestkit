"""Offline MCP reports, sharing the CLI document builders."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any


def duplicates(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    from wintestkit.commands.duplicates import _report  # pyright: ignore[reportPrivateUsage]

    return _report(argparse.Namespace(root=str(root)))[0]
