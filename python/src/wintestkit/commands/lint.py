"""Offline conservative lint command."""

from __future__ import annotations

import argparse
from typing import Any

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.inventory import build_inventory
from wintestkit.inventory.duplicates import duplicates
from wintestkit.inventory.lint import lint


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "lint",
        help="lint page definitions statically",
        description="Offline lint. Exit 1 for errors; --strict also fails on warnings.",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.add_argument("--strict", action="store_true", help="also exit 1 for warnings")
    parser.set_defaults(handler=run)


def _report(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    inv = build_inventory(common.resolve_root(args))
    repeated = duplicates(inv)
    findings = lint(inv, repeated)
    _, exclusions, complete = repeated
    complete = complete and not inv.unknowns
    code = int(
        any(
            f["severity"] == "error" or (args.strict and f["severity"] == "warning")
            for f in findings
        )
    )
    return envelope.document(
        "lint",
        results=findings,
        complete=complete,
        diagnostics=inv.diagnostics,
        exclusions=exclusions,
        unknowns=[u.to_dict() for u in inv.unknowns],
    ), code


def run(args: argparse.Namespace) -> int:
    if args.json:
        return envelope.run_json("lint", lambda: _report(args))
    data, code = _report(args)
    for item in data["results"]:
        source = item["source"]
        print(
            f"{source['file']}:{source['range']['start']['line'] + 1}: "
            f"{item['ruleId']} {item['name']}: {item['reason']}"
        )
    if not data["complete"]:
        print("Analysis incomplete; some selectors could not be compared.")
    elif not data["results"]:
        print("No lint findings.")
    return code
