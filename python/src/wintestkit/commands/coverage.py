"""``wtk coverage``: how much of what is on screen the project's definitions already reach."""

from __future__ import annotations

import argparse
import contextlib
import re
import sys
from typing import TYPE_CHECKING, Any

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.live.nodes import matcher_text, parse_matcher

if TYPE_CHECKING:
    from wintestkit.live.coverage_report import CoverageNode, CoverageReport

_DESCRIPTION = """\
Say which controls on screen the project's definitions already reach. The selected window (the main
window by default), a page or the subtree of a reference is read once, and every control read is
put into exactly one category:

  covered             a definition resolves to exactly this control
  candidate-only      only partial or static evidence (an ambiguous definition, a type that does not
                      fit, a definition that can only be read statically)
  no-verified-match   the definitions that fit were evaluated and none resolved to it
  pending             the time budget ended first (raise --budget)
  unresolved          a fitting definition could not be evaluated (broken root or window, error)
  unavailable         the control could not be read, or a needed provider is missing

The title bar, scroll bars and parts of a control's template (PART_...) are left out unless a
definition reaches them; --all counts them too.

The counts are about the inspected controls only, never about the whole application: controls past
a traversal limit, items a virtualized list has not created and unreadable windows are reported
apart and never counted as uncovered.

This imports the project's page files (and so runs their module code) and reads the running
application. It edits nothing and never clicks or highlights.

Exit status: 0 the report ran (with --json, status "partial" when something is missing from it);
1 the window or page is not on screen; 2 bad target or reference; 3 the application or the
inspector is not available.
"""

#: Controls listed in the JSON results by default; the counts always cover every inspected one.
_DEFAULT_LIMIT = 500
#: Controls that are not covered shown as text.
_TEXT_EXAMPLES = 10
_MAX_BUDGET = 600.0
#: Control types a user clicks, types into or chooses from.
_INTERACTIVE = frozenset(
    {
        "Button",
        "Calendar",
        "CheckBox",
        "ComboBox",
        "DataGrid",
        "Document",
        "Edit",
        "Hyperlink",
        "List",
        "ListItem",
        "MenuItem",
        "RadioButton",
        "Slider",
        "Spinner",
        "SplitButton",
        "Tab",
        "TabItem",
        "Tree",
        "TreeItem",
    }
)


def _positive(value: str) -> int:
    try:
        count = int(value)
        if count < 1:
            raise ValueError
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "The limit is invalid. Enter a positive whole number."
        ) from exc
    return count


def _depth(value: str) -> int:
    try:
        depth = int(value)
        if not 0 <= depth <= 50:
            raise ValueError
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "The depth is invalid. Enter a whole number from 0 to 50."
        ) from exc
    return depth


def _seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("The time budget is invalid. Enter seconds.") from exc
    if not 0 <= seconds <= _MAX_BUDGET:
        raise argparse.ArgumentTypeError("The time budget is out of range. Enter 0 to 600 seconds.")
    return seconds


def _window(value: str) -> str | re.Pattern[str]:
    try:
        return parse_matcher(value, "window")
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "coverage",
        help="report which controls on screen the definitions already reach",
        description=_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--window",
        type=_window,
        metavar="TITLE|/REGEX/",
        help="the window to measure (default: the main window)",
    )
    parser.add_argument("--all-windows", action="store_true", help="measure every window")
    parser.add_argument(
        "--page", metavar="FILE::Page", help="only the controls in this page's window or root"
    )
    parser.add_argument(
        "--ref", metavar="REF", help="only this control and the controls below it (from inspect)"
    )
    parser.add_argument(
        "--objects",
        action="store_true",
        help="read the WPF object tree, which also has objects without a UI Automation peer",
    )
    parser.add_argument(
        "--max-nodes",
        type=_positive,
        default=None,
        metavar="N",
        help="read at most N controls (default: 2000)",
    )
    parser.add_argument(
        "--depth", type=_depth, default=None, metavar="N", help="read at most N levels (0 to 50)"
    )
    parser.add_argument(
        "--budget",
        type=_seconds,
        default=None,
        metavar="SECONDS",
        help="stop resolving definitions after this long (default: 10); the rest are pending",
    )
    parser.add_argument(
        "--limit",
        type=_positive,
        default=None,
        metavar="N",
        help="list at most N controls with --json (default: 500); the counts stay complete",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="also count the title bar, scroll bars and template parts (PART_...)",
    )
    parser.add_argument(
        "--refs",
        action="store_true",
        help="also print the reference of each listed control (always part of --json)",
    )
    parser.add_argument("--json", action="store_true", help="print one JSON document")
    parser.set_defaults(handler=run)


def _check_combinations(args: argparse.Namespace) -> None:
    if args.ref is not None and (args.page is not None or args.objects):
        raise common.CommandError(
            "--ref cannot be combined with --page or --objects. A reference already names one "
            "control and how to read it.",
            common.EXIT_USAGE,
        )
    if args.all_windows and (args.window, args.page, args.ref) != (None, None, None):
        raise common.CommandError(
            "--all-windows cannot be combined with --window, --page or --ref.", common.EXIT_USAGE
        )


def _report(args: argparse.Namespace) -> CoverageReport:
    from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS, Coverage
    from wintestkit.inventory import build_inventory
    from wintestkit.live.coverage_report import DEFAULT_COVERAGE_DEPTH, coverage_report
    from wintestkit.live.inspection import DEFAULT_MAX_NODES
    from wintestkit.live.targets import parse_ref
    from wintestkit.targets import ModuleLoader, parse_target

    cfg = common.load(args)
    _check_combinations(args)
    page = (
        parse_target(args.page, cfg.root.resolve(), require_qualname=True)
        if args.page is not None
        else None
    )
    ref = parse_ref(args.ref) if args.ref is not None else None
    app = common.attach_app(cfg)
    # Importing page files runs their module code; what it prints must not reach stdout.
    with contextlib.redirect_stdout(sys.stderr):
        try:
            inventory = build_inventory(cfg.root.resolve())
        except (OSError, ValueError):
            inventory = None
        return coverage_report(
            app,
            Coverage(ModuleLoader(cfg), cfg),
            window=args.window,
            all_windows=args.all_windows,
            page=page,
            ref=ref,
            backend="wpf" if args.objects else "uia",
            inventory=inventory,
            max_nodes=DEFAULT_MAX_NODES if args.max_nodes is None else args.max_nodes,
            max_depth=DEFAULT_COVERAGE_DEPTH if args.depth is None else args.depth,
            max_seconds=DEFAULT_EVALUATE_SECONDS if args.budget is None else args.budget,
            everything=args.all,
        )


# -- next steps ----------------------------------------------------------------------------------


def _quote(text: str) -> str:
    return text if re.fullmatch(r"[\w./:\\=-]+", text) else '"' + text.replace('"', '\\"') + '"'


def _command_line(args: argparse.Namespace, **changes: Any) -> str:
    """This command again, with some options replaced (``None`` leaves one out)."""
    values: dict[str, Any] = {
        "window": None if args.window is None else matcher_text(args.window),
        "all_windows": args.all_windows,
        "page": args.page,
        "ref": args.ref,
        "objects": args.objects,
        "max_nodes": args.max_nodes,
        "depth": args.depth,
        "budget": args.budget,
        "limit": args.limit,
        "all": args.all,
        "refs": args.refs,
        "json": args.json,
    }
    values.update(changes)
    parts = ["wtk"]
    if args.root:
        parts += ["--root", _quote(args.root)]
    parts.append("coverage")
    for name, value in values.items():
        flag = "--" + name.replace("_", "-")
        if value is True:
            parts.append(flag)
        elif value is not None and value is not False:
            text = f"{value:g}" if isinstance(value, float) else str(value)
            parts += [flag, _quote(text)]
    return " ".join(parts)


def _continuation(args: argparse.Namespace, report: CoverageReport, limit: int) -> str | None:
    """The command that repeats a partial report with more room, when that would help."""
    if not report.traversal_complete and report.truncation is not None:
        if report.raise_option is not None:
            option, value = report.raise_option
            name = "depth" if option == "--depth" else "max_nodes"
            return _command_line(args, **{name: value})
        if report.truncation.reason == "timeout":
            return _command_line(args)
    if report.pending_definitions and report.budget < _MAX_BUDGET:
        return _command_line(args, budget=min(max(report.budget * 2, 30.0), _MAX_BUDGET))
    if args.json and report.inspected > limit:
        return _command_line(args, limit=report.inspected)
    return None


def _drill_command(args: argparse.Namespace, report: CoverageReport) -> str | None:
    if report.drill_down is None:
        return None
    return _command_line(
        args,
        ref=report.drill_down.ref,
        window=None,
        all_windows=False,
        page=None,
        objects=False,
        limit=None,
    )


# -- text ----------------------------------------------------------------------------------------


def _where(report: CoverageReport) -> str:
    scope = report.scope
    if scope["type"] == "page":
        return f"page {scope['target']}"
    titles = ", ".join(f'"{item.window.title}"' for item in report.windows)
    kind = "subtree in window" if scope["type"] == "subtree" else "window"
    return f"{kind} {titles}" if len(report.windows) == 1 else f"windows {titles}"


def _order(item: CoverageNode) -> tuple[bool, int]:
    """Controls a user works with come first, then those a selector can name."""
    view = item.node.view
    named = 0 if view.automation_id else 1 if view.name else 2
    return (view.control_type or view.type_name) not in _INTERACTIVE, named


def _control_lines(item: CoverageNode, *, refs: bool) -> list[str]:
    view = item.node.view
    kind = view.control_type or view.type_name or "Control"
    name = f' "{view.name}"' if view.name else ""
    automation_id = f" [{view.automation_id}]" if view.automation_id else ""
    lines = [f"  {kind}{name}{automation_id}  {item.category}"]
    for entry in item.related[:2]:
        place = f"  {entry['file']}:{entry['line']}" if "file" in entry else ""
        if "id" in entry:
            lines.append(f"    {entry['reason']}: {entry['id']}{place}")
    if refs:
        lines.append(f"    ref: {item.node.ref}")
    return lines


def _text(args: argparse.Namespace, report: CoverageReport) -> str:
    backend = "WPF object tree" if report.backend == "wpf" else "UI Automation"
    lines = [f"Coverage of {report.inspected} inspected controls ({_where(report)}, {backend})"]
    lines.extend(
        f"  {category.replace('-', ' '):<20}{count:>5}" for category, count in report.counts.items()
    )
    lines.append(
        f"Among them: hidden or off screen {report.hidden}, without a UI Automation peer "
        f"{report.peerless}."
    )
    if report.left_out:
        lines.append(
            f"Left out: {report.left_out} parts of the title bar, scroll bars and templates "
            "(--all counts them)."
        )
    if report.unexpanded or report.virtualized or report.traversal.unreadable:
        lines.append(
            f"Not inspected: {report.unexpanded} unexpanded branches ({report.virtualized} of "
            f"them virtualized list items), {report.traversal.unreadable} unreadable controls."
        )
    missing = [item for item in report.nodes if item.category != "covered"]
    if missing:
        missing.sort(key=_order)
        shown = missing[:_TEXT_EXAMPLES]
        lines.append(f"Not covered ({len(shown)} of {len(missing)} shown):")
        for item in shown:
            lines.extend(_control_lines(item, refs=args.refs))
    if not report.complete:
        lines.append("This report is partial, so a missing match proves nothing.")
    continuation = _continuation(args, report, report.inspected or 1)
    if continuation is not None:
        lines.append(f"Run again: {continuation}")
    drill = _drill_command(args, report)
    if report.drill_down is not None and drill is not None:
        lines.append(
            f"Drill down into {report.drill_down.control} "
            f"({report.drill_down.not_covered} not covered): {drill}"
            if args.refs
            else f"{report.drill_down.not_covered} of them are in {report.drill_down.control}; "
            "--refs prints the command that looks only there."
        )
    return "\n".join(lines)


# -- entry point ---------------------------------------------------------------------------------


def run(args: argparse.Namespace) -> int:
    from wintestkit.live.coverage_report import CoverageScopeError

    if args.json:

        def body() -> tuple[dict[str, Any], int]:
            try:
                report = _report(args)
            except CoverageScopeError as exc:
                data = envelope.error_document("coverage", code=exc.code, message=str(exc))
                return data, exc.exit_code
            limit = _DEFAULT_LIMIT if args.limit is None else args.limit
            data = report.to_document(
                "coverage", limit=limit, continuation=_continuation(args, report, limit)
            )
            drill = _drill_command(args, report)
            if drill is not None:
                data["drillDown"]["command"] = drill
            return data, report.exit_code

        return envelope.run_json("coverage", body)
    try:
        report = _report(args)
    except CoverageScopeError as exc:
        raise common.CommandError(str(exc), exc.exit_code) from exc
    if not any(item.status == "ok" for item in report.windows):
        reasons = " ".join(str(item.reason) for item in report.windows)
        raise common.CommandError(reasons, report.exit_code)
    for item in report.diagnostics:
        if item.severity != "info":
            print(f"wtk: {item.message}", file=sys.stderr)
    print(_text(args, report))
    return common.EXIT_OK
