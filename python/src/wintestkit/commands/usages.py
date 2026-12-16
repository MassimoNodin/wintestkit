"""``wtk usages``: where a page member is used and which mounts a change would reach (static)."""

from __future__ import annotations

import argparse
from typing import Any

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.inventory.usages import (
    DEFAULT_LIMIT,
    DEFAULT_MAX_DEPTH,
    UsageReport,
    find_usages,
    resolve_target,
)

_DESCRIPTION = """\
Show what depends on one page member before you change it. TARGET is FILE::Page.member (an
element, a window, the root of a mounted component such as FixturePage.right.root, or an intent
method). Reads the source only: nothing is imported and no application is needed.

The report lists the declaration; the mounts a change reaches (a member of a shared component
reaches every page path that mounts it, a root that one mount overrides reaches only that mount);
the direct uses in methods, flows, fixtures and tests, with source spans and a certainty
(definite, or uncertain when a receiver could not be typed); the transitive uses through the
intents and functions that call those methods, each with its call chain; and everything that
could not be followed. When anything could not be followed the answer is partial and no use or
absence of use is proven.

With --json one document is printed: status ok, empty (nothing uses it, and the search was
complete), partial (evidence is incomplete) or error. Lines and characters are 0-based, as in
wtk discover. Exit codes: 0 answered, 2 bad target or usage, 1 other failure.
"""


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "usages",
        help="show where a page member is used (static)",
        description=_DESCRIPTION,
    )
    parser.add_argument(
        "target", metavar="TARGET", help="FILE::Page.member, e.g. pages.py::Home.title"
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        metavar="N",
        help=f"report at most N uses (default {DEFAULT_LIMIT})",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=DEFAULT_MAX_DEPTH,
        metavar="N",
        help=f"follow call chains at most N calls deep (default {DEFAULT_MAX_DEPTH})",
    )
    parser.set_defaults(handler=run)


def _check(args: argparse.Namespace) -> None:
    if args.limit < 1 or args.max_depth < 1:
        raise common.CommandError("--limit and --max-depth must be at least 1.", common.EXIT_USAGE)


def _report(args: argparse.Namespace) -> UsageReport:
    from wintestkit.inventory import build_inventory

    inventory = build_inventory(common.resolve_root(args))
    target = resolve_target(inventory, args.target)
    return find_usages(inventory, target, limit=args.limit, max_depth=args.max_depth)


def _document(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    _check(args)
    report = _report(args)
    return (
        envelope.document(
            "usages",
            results=report.results(),
            complete=report.complete,
            diagnostics=report.diagnostics,
            truncated=report.truncated,
            **report.extras(),
        ),
        common.EXIT_OK,
    )


def _where(item: dict[str, Any]) -> str:
    source = item["source"]
    return f"{source['file']}:{source['range']['start']['line'] + 1}"


def format_text(report: UsageReport) -> str:
    """The readable report (lines are 1-based here)."""
    target = report.target
    declaration = target.definition if target.definition is not None else target.intent
    assert declaration is not None
    kind = target.kind if target.kind != "intent" else "intent method"
    lines = [
        f"{target.canonical}  ({kind}, "
        f"{'one mount only' if target.scope == 'mount-override' else 'shared member'})",
        f"  declared at {declaration.source.file}:{declaration.source.range.start.line + 1}",
    ]
    if target.override is not None:
        lines.append(
            f"  this root is replaced by the mount at "
            f"{target.override.file}:{target.override.range.start.line + 1}"
        )
    lines.append(f"Reached through {report.mount_total} page path(s):")
    for row in report.mounts:
        note = ""
        if row.get("locatorFrom") == "mount-override":
            note = "  (its locator is set by the mount)"
        lines.append(f"  {row['target']}{note}")
    if report.mount_total > len(report.mounts):
        lines.append(f"  ... {report.mount_total - len(report.mounts)} more (see --json)")
    items = report.results()
    direct = [item for item in items if item["kind"] == "direct"]
    chained = [item for item in items if item["kind"] == "transitive"]
    lines.append(f"Direct uses ({len(direct)}):")
    for item in direct:
        lines.append(
            f"  {_where(item)}  {item['expression']}  [{item['certainty']}]  "
            f"in {item['endpoint']['name']} ({item['endpoint']['kind']})"
        )
    lines.append(f"Transitive uses ({len(chained)}):")
    for item in chained:
        route = " <- ".join(step["fromId"].partition("::")[2] for step in item["chain"])
        lines.append(
            f"  {item['endpoint']['name']} ({item['endpoint']['kind']})  [{item['certainty']}]  "
            f"{route}"
        )
    if report.unknowns:
        lines.append(f"Could not follow ({len(report.unknowns)}):")
        for unknown in report.unknowns:
            where = ""
            if unknown.source is not None:
                where = f"{unknown.source.file}:{unknown.source.range.start.line + 1}  "
            lines.append(f"  {where}{unknown.message}")
    if not report.complete:
        lines.append(
            "This answer is incomplete, so a missing use proves nothing. "
            "Run with --json for the details."
        )
    elif not items:
        lines.append("Nothing uses this member (the search was complete).")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    if args.json:
        return envelope.run_json("usages", lambda: _document(args))
    _check(args)
    print(format_text(_report(args)))
    return common.EXIT_OK
