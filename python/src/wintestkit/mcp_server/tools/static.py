"""Offline inventory tools for the MCP server."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, cast

from wintestkit.commands.common import read_project
from wintestkit.envelope import Truncation
from wintestkit.inventory.query import FindQuery, Kind, describe_document, find_document


def describe(root: Path, args: dict[str, Any]) -> dict[str, Any]:
    doc = describe_document(read_project(argparse.Namespace(root=str(root))), args["target"])
    limit = args.get("limit")
    if limit is not None:
        _limit(doc, limit)
    return doc


def _limit(doc: dict[str, Any], limit: int) -> None:
    """Keep the first ``limit`` selectors and intents; ``counts`` still says how many there are."""
    page = doc["results"][0]
    cut = [key for key in ("selectors", "intents") if len(page[key]) > limit]
    if not cut:
        return
    for key in cut:
        page[key] = page[key][:limit]
    doc["complete"] = False
    doc["status"] = "partial"
    doc.setdefault("truncated", Truncation("limit", limit).to_dict())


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
    return find_document(read_project(argparse.Namespace(root=str(root))), query)
