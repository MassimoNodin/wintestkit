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
    inv = common.read_project(args)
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


#: Why a definition was not compared, for a person: one definition, several.
_NOT_COMPARED = {
    "ambiguous": ("it matches more than one control", "they match more than one control"),
    "unresolved": ("it isn't on the screen", "they aren't on the screen"),
    "root-unresolved": (
        "it is in a part that isn't on the screen",
        "they are in a part that isn't on the screen",
    ),
    "window-unresolved": (
        "it is in a window that isn't open",
        "they are in a window that isn't open",
    ),
    "type-mismatch": (
        "it has another type than its definition says",
        "they have another type than their definitions say",
    ),
    "unavailable": (
        "it can't be compared through UI Automation",
        "they can't be compared through UI Automation",
    ),
    "partial": ("it couldn't be compared in time", "they couldn't be compared in time"),
    "not-loaded": (
        "it couldn't be read from the page files",
        "they couldn't be read from the page files",
    ),
    "permission-denied": (
        "it needs the inspector, which isn't allowed",
        "they need the inspector, which isn't allowed",
    ),
}


def _live_summary(data: dict[str, Any]) -> str:
    """What was compared, what was found and what was left out, one sentence each."""
    from collections import Counter

    from wintestkit.live.inspection import window_titles

    seen = data["completeness"]
    where = window_titles((item["title"] for item in seen["windows"]), joined="and")
    compared = seen["resolvedDefinitions"]
    count = len(data["results"])
    found = f"{count} overlap{'' if count == 1 else 's'}" if count else "No duplicates"
    lines = [f"{found} among the {_elements(compared)} in {where or 'the window'}."]
    left = [item for item in data["exclusions"] if "target" in item]
    elsewhere = [item for item in left if item["reason"] == "not-inspected"]
    if elsewhere:
        titles = window_titles((item.get("window", "") for item in elsewhere), joined="or")
        lines.append(
            f"{_elements(len(elsewhere))} {_were(len(elsewhere))} compared because "
            f"{'its' if len(elsewhere) == 1 else 'their'} window wasn't searched"
            + (f"; use --window {titles}." if titles else ".")
        )
    for reason, count in sorted(Counter(item["reason"] for item in left).items()):
        if reason != "not-inspected":
            fallback = (
                f"it couldn't be resolved ({reason})",
                f"they couldn't be resolved ({reason})",
            )
            why = _NOT_COMPARED.get(reason, fallback)[count != 1]
            lines.append(f"{_elements(count)} {_were(count)} compared because {why}.")
    if data.get("truncated") or not seen["traversalComplete"]:
        lines.append("The window wasn't read in full, so there may be more.")
    if left:
        lines.append("--json lists them.")
    return "\n".join(lines)


def _elements(count: int) -> str:
    return f"{count} element{'' if count == 1 else 's'}"


def _were(count: int) -> str:
    return "wasn't" if count == 1 else "weren't"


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
        print(_live_summary(data))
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
