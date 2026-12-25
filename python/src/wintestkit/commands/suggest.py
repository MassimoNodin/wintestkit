"""``wtk suggest``: reuse, repair or add a selector for a live control."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from wintestkit import envelope
from wintestkit.commands import common, locate

if TYPE_CHECKING:
    from wintestkit.live.lookup import SuggestResult
    from wintestkit.live.targets import TargetSpec

_DESCRIPTION = """\
Say what to do about one control of the running application. Name the control with --ref (from
'wtk inspect --json') or with --window and the filters; it must match exactly one control.

The existing definitions are looked up first (as 'wtk locate' does):
  reuse     a definition already resolves to the control: use it; no selector is generated
  repair    a definition that fits the control is broken or ambiguous here: fix it first
  add       nothing to reuse or repair: a typed snippet is generated, resolved and compared with
            the control

The answer also says where the selector belongs (ownership): a control inside a component gets a
locator relative to the component's root, to add to that class; every mount of it is listed.

--new generates a selector even when there is something to reuse or repair. A generated selector
is verified only when resolving it gives the very same control; its warnings name position-based,
name-only or type-only locators and incomplete evidence. A complete search without a match says
nothing about other windows or screens.

This imports the project's page files (and so runs their module code) and reads the running
application. It edits no source and never clicks or highlights.

Exit status: 0 there is something to reuse, repair or add; 1 no control matched, no selector could
be generated (for example for a WinForms control in the object tree) or the search for the control
stopped at a limit; 2 bad or rejected target (inspect again); 3 the application or the inspector
is not available.
"""


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "suggest",
        help="reuse, repair or generate a selector for a live control",
        description=_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    locate.add_search_arguments(parser)
    parser.add_argument(
        "--new",
        action="store_true",
        help="generate a selector even when a definition could be reused or repaired",
    )
    parser.set_defaults(handler=run)


def _suggest(args: argparse.Namespace) -> tuple[TargetSpec, SuggestResult]:
    from wintestkit.live.lookup import suggest_for_target

    context = locate.open_context(args)
    result = suggest_for_target(
        context.app,
        context.spec,
        context.coverage,
        inventory=context.inventory,
        new=args.new,
        fresh=True,
        max_seconds=context.max_seconds,
    )
    return context.spec, result


def _document(spec: TargetSpec, result: SuggestResult) -> tuple[dict[str, Any], int]:
    item = result.to_dict()
    item["lookup"] = locate.lookup_item(result.lookup)
    data, exit_code = locate.lookup_document(
        "suggest", spec, result.lookup, item, found=result.action != "none"
    )
    if exit_code == common.EXIT_OK and result.action == "none":
        exit_code = common.EXIT_FAILURE
    return data, exit_code


def result_text(result: SuggestResult) -> str:
    lines = [locate.node_text(result.lookup), result.message]
    if result.action == "reuse":
        for entry in result.reuse:
            lines.append(f"  {entry['target']}  {entry['locator']}")
            lines.append(f"    declared at {entry['file']}:{entry['line']}")
        lines.append("No new selector was generated. --new generates one anyway.")
    elif result.action == "repair":
        for candidate in result.repair:
            lines.extend(locate.candidate_lines(candidate))
        lines.append("No new selector was generated. --new generates one anyway.")
    lines.extend(locate.ownership_lines(result.ownership))
    suggestion = result.suggestion
    if suggestion is not None:
        lines.append("")
        lines.extend(suggestion["imports"])
        window = suggestion["window"]
        if window is not None:
            lines.append(f"{window['snippet']}  # only when the page has no window yet")
        lines.append(suggestion["snippet"])
        lines.append("")
        verified = "yes" if suggestion["verified"] else "NO"
        lines.append(
            f"strategy: {suggestion['strategy']}, matches: {suggestion['matchCount']}, "
            f"verified: {verified}"
        )
        for warning in suggestion["fragility"]:
            lines.append(f"{warning['severity']}: {warning['message']}")
    lines.extend(locate.search_lines(result.lookup))
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    if args.json:

        def body() -> tuple[dict[str, Any], int]:
            return _document(*_suggest(args))

        return envelope.run_json("suggest", body)
    _spec, result = _suggest(args)
    rejected = locate.rejection(result.lookup)
    if rejected is not None:
        raise common.CommandError(rejected[1], rejected[2])
    locate.print_diagnostics(result.lookup)
    if result.action == "none":
        raise common.CommandError(result.message, common.EXIT_FAILURE)
    print(result_text(result))
    return common.EXIT_OK
