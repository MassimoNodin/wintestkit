"""Offline MCP reports, sharing the CLI document builders."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any


def flows(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    from wintestkit.commands.flow import _list_document  # pyright: ignore[reportPrivateUsage]

    return _list_document(
        argparse.Namespace(root=str(root), text=args.get("text"), runnable=False, limit=200)
    )
