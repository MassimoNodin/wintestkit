"""Offline MCP reports, sharing the CLI document builders."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any


def usages(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    from wintestkit.commands.usages import _document  # pyright: ignore[reportPrivateUsage]
    from wintestkit.inventory.usages import DEFAULT_LIMIT, DEFAULT_MAX_DEPTH

    return _document(
        argparse.Namespace(
            root=str(root), target=args["target"], limit=DEFAULT_LIMIT, max_depth=DEFAULT_MAX_DEPTH
        )
    )[0]
