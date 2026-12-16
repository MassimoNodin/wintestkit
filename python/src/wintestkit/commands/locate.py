"""``wtk locate``: which definitions of the project already point at a live control."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.live.targets import add_target_arguments, target_from_args

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.coverage import Coverage
    from wintestkit.inventory import Inventory
    from wintestkit.live.lookup import LookupCandidate, LookupResult
    from wintestkit.live.ownership import Ownership
    from wintestkit.live.targets import TargetSpec

_DESCRIPTION = """\
Find the definitions that already point at one control of the running application, before you
write a selector. Name the control with --ref (from 'wtk inspect --json') or with --window and the
filters; it must match exactly one control.

This imports the project's page files (and so runs their module code) and reads the running
application. It edits nothing and never clicks or highlights.

Answers
  exact        definitions whose strict, single-match resolution is this control, with every page
               path, effective locator, window, root and where a mount overrides them
  candidates   definitions whose own properties fit the control but did not resolve to it, with the
               reason: resolved-elsewhere, ambiguous, root-unresolved, window-unresolved,
               type-mismatch, unresolved, pending, not-loaded, dynamic or error. Those marked for
               repair are broken or ambiguous definitions that may be meant for this control.
  search       whether everything was looked at. The answer is true of the inspected state only:
               no verified match never means the project has no selector for the control.
  ownership    what to do: reuse an intent or definition, repair a broken one, else add the member
               to the nearest component holding the control (every mount of that class gets it) or
               to the page of this window. Each mount is reported as verified, unverified (hidden
               or not found), absent or ambiguous. Ties and contradictions are reported, not
               decided.

Definitions are resolved afresh on every run.

Exit status: 0 the lookup ran (with --json, status "empty" when nothing fits and "partial" when
the search is incomplete); 1 the search for the control stopped at a limit; 2 bad or rejected
target (none, several, stale, recycled, expired or wrong window: inspect again); 3 the application
or the inspector is not available.
"""


def add_search_arguments(parser: argparse.ArgumentParser) -> None:
    """The options ``locate`` and ``suggest`` share."""
    add_target_arguments(parser)
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="resolve every definition again, without any cached result (a command-line run "
        "always does)",
    )
    parser.add_argument(
        "--max-seconds",
        type=_seconds,
        default=None,
        metavar="N",
        help="stop resolving definitions after N seconds (default: 10); the rest are pending",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")


def _seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("The time limit is invalid. Enter seconds.") from exc
    if not 0 <= seconds <= 600:
        raise argparse.ArgumentTypeError("The time limit is out of range. Enter 0 to 600 seconds.")
    return seconds


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "locate",
        help="find the definitions that point at a live control",
        description=_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_search_arguments(parser)
    parser.set_defaults(handler=run)


@dataclass(frozen=True)
class Context:
    """What one lookup needs: the target, the application, the catalogue and the inventory."""

    spec: TargetSpec
    app: App
    coverage: Coverage
    inventory: Inventory | None
    max_seconds: float


def open_context(args: argparse.Namespace) -> Context:
    from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS, Coverage
    from wintestkit.inventory import build_inventory
    from wintestkit.targets import ModuleLoader

    cfg = common.load(args)
    spec = target_from_args(args)
    app = common.attach_app(cfg)
    try:
        inventory = build_inventory(cfg.root.resolve())
    except (OSError, ValueError):
        inventory = None
    seconds = DEFAULT_EVALUATE_SECONDS if args.max_seconds is None else args.max_seconds
    return Context(spec, app, Coverage(ModuleLoader(cfg), cfg), inventory, seconds)


def rejection(lookup: LookupResult) -> tuple[str, str, int] | None:
    """Why no control could be looked up, as ``(code, message, exit status)``."""
    if lookup.basis != "target":
        return None
    resolution = lookup.resolution
    code = resolution.status if resolution is not None and not resolution.ok else str(lookup.status)
    exit_code = (
        common.EXIT_ENVIRONMENT
        if code == "unavailable"
        else common.EXIT_FAILURE
        if code == "partial"
        else common.EXIT_USAGE
    )
    message = lookup.message
    if lookup.recovery:
        message = f"{message} {lookup.recovery}"
    return code, message, exit_code


def lookup_document(
    command: str, spec: TargetSpec, lookup: LookupResult, item: dict[str, Any], *, found: bool
) -> tuple[dict[str, Any], int]:
    """The one document of ``locate`` or ``suggest``: ``item`` as the only result.

    ``found`` says the result holds something (a match, a candidate or a selector), so a complete
    answer without it is ``empty``. A rejected target is an ``error`` that keeps its evidence.
    """
    rejected = rejection(lookup)
    status: envelope.Status | None = None
    if rejected is not None:
        status = "partial" if rejected[0] == "partial" else "error"
    elif lookup.complete and not found:
        status = "empty"
    data = envelope.document(
        command,
        results=[item],
        status=status,
        complete=lookup.complete and rejected is None,
        diagnostics=lookup.diagnostics,
        truncated=lookup.truncated,
        target=spec.to_dict(),
    )
    if rejected is None:
        return data, common.EXIT_OK
    if rejected[0] != "partial":
        data["error"] = {"code": rejected[0], "message": rejected[1]}
    return data, rejected[2]


def lookup_item(lookup: LookupResult) -> dict[str, Any]:
    """A lookup as a result item; the document already carries diagnostics and truncation."""
    item = lookup.to_dict()
    item.pop("diagnostics", None)
    item.pop("truncated", None)
    item.pop("target", None)
    return item


# -- text ----------------------------------------------------------------------------------------


def node_text(lookup: LookupResult) -> str:
    node = lookup.node
    if node is None:
        return ""
    view = node.view
    kind = view.control_type or view.type_name or "Control"
    name = f' "{view.name}"' if view.name else ""
    automation_id = f" [{view.automation_id}]" if view.automation_id else ""
    shown = f'{kind}{name}{automation_id} in window "{node.window.title}"'
    return f"{shown}\n  ref: {node.ref}" if node.ref else shown


def _place(entry: dict[str, Any]) -> str:
    return f"{entry.get('file', '?')}:{entry.get('line', '?')}"


def exact_lines(definition: dict[str, Any]) -> list[str]:
    lines = [f"  {definition.get('qualname')}  declared at {_place(definition)}"]
    for binding in definition.get("bindings", ()):
        lines.append(f"    {binding.get('target')}  {binding.get('locator')}")
        scope = [str(binding["window"])] if binding.get("window") else []
        for key, label in (("override", "override"), ("windowOverride", "window override")):
            if binding.get(key):
                override = binding[key]
                scope.append(f"{override['keyword']}= {label} at {_place(override)}")
        if scope:
            lines.append(f"      scope: {'; '.join(scope)}")
    if definition.get("bindingsTruncated"):
        lines.append(f"    ... {definition.get('pageCount')} paths in all")
    return lines


def candidate_lines(candidate: LookupCandidate) -> list[str]:
    definition = candidate.definition
    mark = " (repair)" if candidate.repair else ""
    lines = [
        f"  {definition.get('qualname')}  {candidate.reason}{mark}  declared at "
        f"{_place(definition)}"
    ]
    paths = [str(b.get("target")) for b in definition.get("bindings", ())]
    if paths:
        more = int(definition.get("pageCount", len(paths))) - min(len(paths), 5)
        lines.append(f"    {', '.join(paths[:5])}" + (f" (+{more} more)" if more > 0 else ""))
    if candidate.diagnostic is not None:
        lines.append(f"    {candidate.diagnostic.get('message')}")
    return lines


def search_lines(lookup: LookupResult) -> list[str]:
    search = lookup.search
    lines = [
        f"Search: {search.outcome} ({search.considered} of {search.bindings} paths could fit, "
        f"{search.pending} pending, {search.unresolved} unresolved)",
        search.note,
    ]
    return lines


def ownership_lines(ownership: Ownership | None) -> list[str]:
    if ownership is None:
        return []
    lines = ["Ownership:"]
    for item in ownership.recommendations:
        mark = "" if item.confidence == "high" else f" [{item.confidence} confidence]"
        lines.append(f"  {item.summary}{mark}")
        lines.extend(f"    warning: {warning}" for warning in item.warnings)
    lines.extend(f"  tie: {tie['message']}" for tie in ownership.ties)
    lines.extend(f"  mismatch: {entry['message']}" for entry in ownership.mismatches)
    if not ownership.recommendations or (
        ownership.action == "unclear" and not (ownership.ties or ownership.mismatches)
    ):
        lines.append(f"  {ownership.message}")
    for root in ownership.unavailable_roots:
        place = root["repairAt"]
        where = f" at {place['file']}:{place['line']}" if place else ""
        lines.append(f"  root not resolved: {root['path']} ({root['reason']}){where}")
    return lines


def lookup_text(lookup: LookupResult) -> str:
    lines = [node_text(lookup), lookup.message]
    if lookup.exact:
        lines.append("Exact:")
        for definition in lookup.exact:
            lines.extend(exact_lines(definition))
    if lookup.candidates:
        lines.append("Candidates (not verified):")
        for candidate in lookup.candidates:
            lines.extend(candidate_lines(candidate))
    lines.extend(ownership_lines(lookup.ownership))
    lines.extend(search_lines(lookup))
    return "\n".join(line for line in lines if line)


def print_diagnostics(lookup: LookupResult) -> None:
    for diagnostic in lookup.diagnostics:
        print(f"wtk: {diagnostic.message}", file=sys.stderr)


def run(args: argparse.Namespace) -> int:
    from wintestkit.live.lookup import lookup_target

    def look() -> tuple[TargetSpec, LookupResult]:
        context = open_context(args)
        lookup = lookup_target(
            context.app,
            context.spec,
            context.coverage,
            inventory=context.inventory,
            fresh=True,
            max_seconds=context.max_seconds,
            ownership=True,
        )
        return context.spec, lookup

    if args.json:

        def body() -> tuple[dict[str, Any], int]:
            spec, lookup = look()
            found = bool(lookup.exact or lookup.candidates)
            return lookup_document("locate", spec, lookup, lookup_item(lookup), found=found)

        return envelope.run_json("locate", body)
    _spec, lookup = look()
    rejected = rejection(lookup)
    if rejected is not None:
        raise common.CommandError(rejected[1], rejected[2])
    print_diagnostics(lookup)
    print(lookup_text(lookup))
    return common.EXIT_OK
