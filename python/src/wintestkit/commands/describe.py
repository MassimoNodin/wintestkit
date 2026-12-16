"""``wtk describe``: what a page or component offers, read from source (offline)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from typing import Any

from wintestkit import envelope
from wintestkit.commands import common

_DESCRIPTION = """\
Show everything one page or component offers: its ancestry, the window it is searched in, the
components it mounts, every accessible selector (declared and effective locator, scope, where it
is declared) and every method, with the code that already uses them. Use it before writing a
selector: the control you need may already be reachable from this page.

TARGET is FILE::Page or FILE::Component (FILE relative to the project root, for example
pages/standard.py::StandardPage) or a bare class name. If several files define the same name,
the command exits with status 2 and lists the FILE::Name choices; a malformed or unknown target
also exits with status 2. A component is described on its own, with paths relative to it, plus
the pages and paths that mount it.

Offline: the project is read as source text. No project code is imported, no application has to
be running and nothing is configured beyond the project root. If some files cannot be read the
answer says so (status "partial" with --json) and never implies that a member does not exist.

With --json one document is printed: version, command, status, complete, results (one page or
component), diagnostics, target and revision.
"""


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "describe",
        help="show what a page offers (offline, imports nothing)",
        description=_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "target", metavar="TARGET", help="FILE::Page, FILE::Component or a class name"
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    from wintestkit.inventory import build_inventory
    from wintestkit.inventory.query import QueryError, describe_document

    root = common.resolve_root(args)
    target: str = args.target

    def body() -> tuple[dict[str, Any], int]:
        try:
            return describe_document(build_inventory(root), target), common.EXIT_OK
        except QueryError as exc:
            return exc.document("describe"), common.EXIT_USAGE

    if args.json:
        return envelope.run_json("describe", body)
    document, code = body()
    if code != common.EXIT_OK:
        error = document["error"]
        choices: list[str] = document.get("choices", [])
        raise common.CommandError("\n".join([error["message"], *(f"  {c}" for c in choices)]), code)
    sys.stdout.write(format_text(document) + "\n")
    return common.EXIT_OK


# -- text -----------------------------------------------------------------------------------------


def location(source: Mapping[str, Any] | None) -> str:
    """``file:line`` of a serialized source reference (1-based line)."""
    if not source:
        return ""
    return f"{source['file']}:{source['range']['start']['line'] + 1}"


def _short(identifier: str) -> str:
    return identifier.partition("::")[2] or identifier


def callers_text(callers: Sequence[Mapping[str, Any]], count: int, *, show: int = 3) -> str | None:
    """``used by pages/calculator.py:34 (CalculatorModePage.add), ...`` or ``None``."""
    if not count:
        return None
    parts: list[str] = []
    for caller in callers[:show]:
        origin = _short(caller["from"])
        notes = [origin] if origin and origin != "<module>" else []
        if caller["certainty"] != "definite":
            notes.append("uncertain")
        label = f" ({', '.join(notes)})" if notes else ""
        parts.append(f"{caller['file']}:{caller['line']}{label}")
    extra = count - len(parts)
    more = f", +{extra} more" if extra > 0 else ""
    return f"used by {', '.join(parts)}{more}"


def notes_text(document: Mapping[str, Any], *, limit: int = 6) -> list[str]:
    """The incompleteness notice and the diagnostics that matter, as lines."""
    lines: list[str] = []
    important = [d for d in document["diagnostics"] if d["severity"] != "info"]
    if not document["complete"]:
        lines.append(
            "Incomplete: some values or files could not be fully read, so something may exist "
            "that is not listed."
        )
    for diagnostic in important[:limit]:
        where = ""
        if diagnostic.get("file"):
            span: Mapping[str, Any] = diagnostic.get("range") or {}
            line: int | None = span.get("start", {}).get("line")
            where = f"{diagnostic['file']}" + (f":{line + 1}" if line is not None else "") + ": "
        lines.append(f"  {where}{diagnostic['message']}")
    if len(important) > limit:
        lines.append(f"  ... and {len(important) - limit} more (see --json diagnostics)")
    return lines


def _scope_note(binding: Mapping[str, Any]) -> str | None:
    scopes: list[Mapping[str, Any]] = binding["scopes"]
    if not scopes:
        return None
    scope = scopes[-1]
    text = f"{scope['path'] or 'the component root'} = {scope['text']}"
    override = scope.get("override")
    if override:
        text += f" (mount override at {location(override)})"
    return f"scope {text}"


def _selector_lines(item: Mapping[str, Any], page_window: str | None) -> list[str]:
    window = item["window"]
    head = f"  {item['path']}  {item['locatorText']}"
    if item["dynamic"]:
        head += " (dynamic)"
    lines = [f"{head}  [{item['origin']}]"]
    definition = item["definition"]
    details: list[str] = []
    if definition is not None:
        details.append(f"declared on {definition['display']} ({location(definition['source'])})")
        if item["overridden"]:
            details.append(f"declared locator {definition['locatorText']}")
    scope = _scope_note(item)
    if scope:
        details.append(scope)
    if window is not None and window["text"] != page_window:
        details.append(f"window {window['text']}")
    if details:
        lines.append("      " + "; ".join(details))
    used = callers_text(item["callers"], item["callerCount"])
    if used:
        lines.append(f"      {used}")
    return lines


def format_text(document: Mapping[str, Any]) -> str:
    """The readable form of a ``describe`` document."""
    item: Mapping[str, Any] = document["results"][0]
    lines = [f"{item['id']}  ({item['kind']})  {location(item['source'])}"]
    if item["summary"]:
        lines.append(f"  {item['summary']}")
    if item["ancestry"]:
        lines.append("Ancestry (method resolution order)")
        width = max(len(ancestor["id"]) for ancestor in item["ancestry"])
        for ancestor in item["ancestry"]:
            where = location(ancestor["source"])
            lines.append(f"  {ancestor['id'].ljust(width)}  {where}".rstrip())
    window = item["window"]
    lines.append("Window")
    if window is None:
        lines.append(
            "  none declared here; the window of the page that mounts it applies"
            if item["kind"] == "component"
            else "  none declared; the application's main window is used"
        )
    else:
        where = "inherited from" if window["inherited"] else "declared on"
        declared = f"{where} {_short(window['declaredOn'] or '')}" if window["declaredOn"] else ""
        lines.append(
            f"  {window['text']}  {declared} ({location(window['source'])})".replace(" ()", "")
        )
        if window.get("override"):
            lines.append(f"  replaced at {location(window['override'])}")
    page_window = window["text"] if window is not None else None

    selectors: list[Mapping[str, Any]] = item["selectors"]
    lines.append(f"Selectors ({len(selectors)})")
    for selector in selectors:
        lines.extend(_selector_lines(selector, page_window))
    intents: list[Mapping[str, Any]] = item["intents"]
    lines.append(f"Methods ({len(intents)})")
    for intent in intents:
        signature = intent["signature"]
        if "." in intent["path"]:
            signature = f"{intent['path'].rpartition('.')[0]}.{signature}"
        declared = _short(intent["declaredBy"]) if intent.get("declaredBy") else ""
        lines.append(f"  {signature}  [{intent['origin']}]")
        where = f"declared on {declared} ({location(intent.get('source'))})" if declared else ""
        lines.append(f"      {where}")
        if intent.get("summary"):
            lines.append(f"      {intent['summary']}")
        used = callers_text(intent["callers"], intent["callerCount"])
        if used:
            lines.append(f"      {used}")
    mounts: list[Mapping[str, Any]] = item["mounts"]
    lines.append(f"Mounts ({len(mounts)})")
    for mount in mounts:
        root_scope = mount["effectiveRoot"]
        text = f"  {mount['path']} -> {mount['componentName'] or mount['componentId']}"
        if root_scope is not None:
            text += f"  root {root_scope['text']}"
        lines.append(text)
        details = [
            f"mounted at {location(mount['source'])} in {_short(mount['declaredBy'])}",
            f"{mount['selectorCount']} selectors",
        ]
        if mount.get("rootOverride"):
            details.append(f"root replaced at {location(mount['rootOverride'])}")
        if mount.get("windowOverride"):
            details.append(f"window replaced at {location(mount['windowOverride'])}")
        lines.append("      " + "; ".join(details))
    flows: list[Mapping[str, Any]] = item["flows"]
    if flows:
        lines.append(f"Flows starting here ({len(flows)})")
        lines.extend(f"  {flow['signature']}  {location(flow['source'])}" for flow in flows)
    mounted_by: list[Mapping[str, Any]] | None = item.get("mountedBy")
    if mounted_by is not None:
        lines.append(f"Mounted by ({len(mounted_by)})")
        for site in mounted_by:
            lines.append(f"  {site['target']}  ({location(site['source'])})")
    notes = notes_text(document)
    if notes:
        lines.append("Notes")
        lines.extend(f"  {line}" if not line.startswith("  ") else line for line in notes)
    return "\n".join(line for line in lines if line.strip())


__all__ = ["add_parser", "callers_text", "format_text", "location", "notes_text", "run"]
