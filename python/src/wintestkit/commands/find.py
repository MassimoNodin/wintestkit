"""``wtk find``: search what already exists before writing a selector (offline)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from typing import Any, cast

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.commands.describe import callers_text, location, notes_text

_DESCRIPTION = """\
Search the selectors, components, pages, methods (intents) and flows the project already has,
so you can reuse or extend them instead of writing a new selector. TEXT is searched in names,
paths, qualified targets (FILE::Page.path), automation ids, names and labels written in locators
and the summaries of methods and flows. Every filter must hold (they combine with AND).

Ranking: exact identifier, path or property matches come first, then matches where every word of
the query is a word of the value (plus in plusButton), then substring matches; ties follow file,
position and id, so the same project always answers in the same order. Each hit says why it
matched, shows the definition (where it is declared, declared locator, element type), every path
that reaches it (qualified target, effective locator, origin and scopes; --max-bindings caps how
many are listed, the count is always given) and the code that already uses it.

--page and --component constrain the paths returned, not only the hits: --page FILE::Page keeps
only paths of that page, --component FILE::Component keeps only paths reached through that
component. Both take the same targets as 'wtk describe'; a malformed or ambiguous target exits with
status 2. --automation-id, --name and --type match selectors only; --automation-id is the whole
AutomationId, while TEXT also finds a part of one. --kind (repeatable) limits the
kind of hit; --intent is shorthand for --kind intent (methods).

Exit status: 0 when the search ran, including no hits (status "empty" with --json); 2 for a usage
error, such as no TEXT and no filter at all, or a malformed target. If some project files could
not be read the answer is "partial" with "complete": false and lists them: no hit then never
proves that a selector does not exist. At most --limit hits are returned (default 50) and the
total is reported.

Offline: the project is read as source text. No project code is imported and no application has
to be running.
"""


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "find",
        help="search what exists (offline, imports nothing)",
        description=_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("text", nargs="?", default="", metavar="TEXT", help="what to search for")
    parser.add_argument(
        "--automation-id", metavar="ID", help="selectors with exactly this AutomationId"
    )
    parser.add_argument("--name", metavar="NAME", help="selectors with this Name (label)")
    parser.add_argument("--type", metavar="TYPE", help="selectors of this element type (Button)")
    parser.add_argument("--page", metavar="TARGET", help="only paths of this page")
    parser.add_argument("--component", metavar="TARGET", help="only paths through this component")
    parser.add_argument(
        "--intent", action="store_true", help="only methods (same as --kind intent)"
    )
    parser.add_argument(
        "--kind",
        action="append",
        metavar="KIND",
        help="selector, component, page, intent or flow (repeatable, or comma separated)",
    )
    parser.add_argument("--limit", type=int, default=50, metavar="N", help="at most N hits (50)")
    parser.add_argument(
        "--max-bindings",
        type=int,
        default=25,
        metavar="N",
        help="list at most N paths per hit (25); the count is always given",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.set_defaults(handler=run)


def _kinds(args: argparse.Namespace) -> tuple[str, ...]:
    from wintestkit.inventory.query import KINDS

    chosen: list[str] = []
    values: list[str] = args.kind or []
    for value in values:
        for part in value.split(","):
            kind = part.strip().lower()
            if not kind:
                continue
            if kind not in KINDS:
                raise common.CommandError(
                    f"Unknown kind '{part.strip()}'. "
                    "Use selector, component, page, intent or flow.",
                    common.EXIT_USAGE,
                )
            if kind not in chosen:
                chosen.append(kind)
    if args.intent:
        if chosen and "intent" not in chosen:
            raise common.CommandError(
                "--intent only lists methods, which --kind leaves out. Drop one of them.",
                common.EXIT_USAGE,
            )
        chosen = ["intent"]
    return tuple(chosen)


def run(args: argparse.Namespace) -> int:
    from wintestkit.inventory.query import FindQuery, Kind, QueryError, find_document

    def body() -> tuple[dict[str, Any], int]:
        query = FindQuery(
            text=args.text or "",
            automation_id=args.automation_id,
            name=args.name,
            type=args.type,
            page=args.page,
            component=args.component,
            kinds=cast("tuple[Kind, ...]", _kinds(args)),
            limit=args.limit,
            max_bindings=args.max_bindings,
        )
        try:
            return find_document(common.read_project(args), query), common.EXIT_OK
        except QueryError as exc:
            return exc.document("find"), common.EXIT_USAGE

    if args.json:
        return envelope.run_json("find", body)
    document, code = body()
    if code != common.EXIT_OK:
        error = document["error"]
        choices: list[str] = document.get("choices", [])
        raise common.CommandError("\n".join([error["message"], *(f"  {c}" for c in choices)]), code)
    sys.stdout.write(format_text(document) + "\n")
    return common.EXIT_OK


# -- text -----------------------------------------------------------------------------------------


def _headline(hit: Mapping[str, Any]) -> str:
    kind = hit["kind"]
    definition = hit["definition"]
    if kind == "selector":
        return f"{hit['display']}  {definition['locatorText']}"
    if kind in ("intent", "flow"):
        return str(definition["signature"])
    return f"{hit['display']}  {definition.get('summary') or ''}".rstrip()


def _why_text(why: Mapping[str, Any]) -> str:
    where = f" on {why['target']}" if why.get("scope") == "effective" and why.get("target") else ""
    return f'{why["field"]} "{why["value"]}" ({why["matchType"]}{where})'


def format_text(document: Mapping[str, Any]) -> str:
    """The readable form of a ``find`` document."""
    hits: list[Mapping[str, Any]] = document["results"]
    total: int = document["totalHits"]
    lines: list[str] = []
    if not hits:
        if document["complete"]:
            lines.append("No matches.")
        else:
            lines.append(
                "No known matches. The search is incomplete because some values "
                "or files could not be read."
            )
    else:
        lines.append(f"{total} match{'es' if total != 1 else ''}")
    for number, hit in enumerate(hits, 1):
        lines.append(f"{number:>3}. {hit['kind']}  {_headline(hit)}")
        definition = hit["definition"]
        source = definition.get("source")
        facts = [location(source)] if source else []
        facts.append("matched " + "; ".join(_why_text(why) for why in hit["why"][:2]))
        lines.append("       " + "  ".join(fact for fact in facts if fact))
        bindings: list[Mapping[str, Any]] = hit["bindings"]
        if bindings:
            label = "reachable as" if hit["kind"] != "component" else "mounted at"
            targets = [binding["target"] for binding in bindings[:4]]
            extra = hit["bindingCount"] - len(targets)
            more = f" (+{extra} more)" if extra > 0 else ""
            lines.append(f"       {label} {', '.join(targets)}{more}")
        elif hit["kind"] == "selector":
            lines.append("       not reachable from any page")
        used = callers_text(hit["callers"], hit["callerCount"])
        if used:
            lines.append(f"       {used}")
    cut = total > len(hits)
    if cut:
        lines.append(
            f"Showing the first {len(hits)} of {total} matches. Use --limit to see more, or "
            "narrow the search with --page, --component or --kind."
        )
    # A list that only the limit cut isn't an incomplete search: the project was read in full.
    # Whatever else is missing has a diagnostic of its own.
    important = any(entry["severity"] != "info" for entry in document["diagnostics"])
    notes = notes_text(document) if important or not cut else []
    if notes:
        lines.append("Notes")
        lines.extend(f"  {line}" if not line.startswith("  ") else line for line in notes)
    return "\n".join(lines)


__all__ = ["add_parser", "format_text", "run"]
