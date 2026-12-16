"""Offline inventory tools for the MCP server."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from wintestkit.inventory import build_inventory
from wintestkit.inventory.query import FindQuery, Kind, describe_document, find_document


def describe(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    return describe_document(build_inventory(root), args["target"])


def search(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    query = FindQuery(
        text=args.get("text", ""),
        automation_id=args.get("automationId"),
        name=args.get("name"),
        type=args.get("type"),
        page=args.get("page"),
        component=args.get("component"),
        kinds=cast("tuple[Kind, ...]", tuple(args.get("kinds", []))),
        limit=args.get("limit", 50),
        max_bindings=args.get("maxBindings", 25),
    )
    return find_document(build_inventory(root), query)
