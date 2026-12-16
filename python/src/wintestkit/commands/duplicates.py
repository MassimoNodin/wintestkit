"""Static duplicate selector command."""

from __future__ import annotations

import argparse
import contextlib
import sys
from typing import Any

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.inventory import build_inventory
from wintestkit.inventory.duplicates import duplicates


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "duplicates",
        help="compare selectors",
        description="Compare selectors statically, or use --live to inspect a running application. "
        "--live imports trusted project page files and runs their module code.",
    )
    from wintestkit.commands.coverage import _positive, _seconds, _window  # pyright: ignore[reportPrivateUsage]

    parser.add_argument(
        "--live", action="store_true", help="resolve trusted project pages against the running app"
    )
    parser.add_argument(
        "--window", type=_window, metavar="TITLE|/REGEX/", help="window to inspect with --live"
    )
    parser.add_argument(
        "--max-nodes", type=_positive, metavar="N", help="maximum controls to inspect with --live"
    )
    parser.add_argument(
        "--budget", type=_seconds, metavar="SECONDS", help="resolution time budget with --live"
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.set_defaults(handler=run)


def _report(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    inv = build_inventory(common.resolve_root(args))
    results, exclusions, complete = duplicates(inv)
    return envelope.document(
        "duplicates",
        results=results,
        complete=complete,
        diagnostics=inv.diagnostics,
        exclusions=exclusions,
    ), 0


def _live_report(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS, Coverage
    from wintestkit.live.inspection import DEFAULT_MAX_NODES, WindowSelectionError
    from wintestkit.live.live_duplicates import find_live_duplicates
    from wintestkit.targets import ModuleLoader

    cfg = common.load(args)
    app = common.attach_app(cfg)
    with contextlib.redirect_stdout(sys.stderr):
        try:
            inventory = build_inventory(cfg.root.resolve())
        except (OSError, ValueError):
            inventory = None
        try:
            report = find_live_duplicates(
                app,
                Coverage(ModuleLoader(cfg), cfg),
                inventory=inventory,
                window=args.window,
                max_nodes=args.max_nodes if args.max_nodes is not None else DEFAULT_MAX_NODES,
                max_seconds=args.budget if args.budget is not None else DEFAULT_EVALUATE_SECONDS,
            )
        except WindowSelectionError as exc:
            return envelope.error_document("duplicates", code=exc.code, message=str(exc)), 1
    return report.to_document(), report.exit_code


def run(args: argparse.Namespace) -> int:
    if args.live:
        if args.json:
            return envelope.run_json("duplicates", lambda: _live_report(args))
        data, code = _live_report(args)
        if data.get("error"):
            raise common.CommandError(data["error"]["message"], code)
        for group in data["results"]:
            print(
                f"{group['kind'].capitalize()}: "
                + ", ".join(item["definition"]["id"] for item in group["declarations"])
            )
            print("  " + group["explanation"])
        if not data["complete"]:
            print("Analysis incomplete; see exclusions with --json.")
        elif not data["results"]:
            print("No overlapping definitions found in the inspected state.")
        return code
    if args.json:
        return envelope.run_json("duplicates", lambda: _report(args))
    data, code = _report(args)
    for group in data["results"]:
        print(
            "Duplicate selector: " + ", ".join(d["definition"]["id"] for d in group["declarations"])
        )
    if not data["complete"]:
        print("Analysis incomplete; some selectors could not be compared.")
    elif not data["results"]:
        print("No duplicate selectors found.")
    return code
