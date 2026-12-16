"""``wtk flow``: list the project's flows offline, or run one against the application."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from wintestkit.commands import common

if TYPE_CHECKING:
    from wintestkit.flows_service import ArgumentCheck, FlowRun
    from wintestkit.inventory.model import FlowInfo, Inventory

_LIST_HELP = """\
List the flows of this project, read from source. Nothing is imported or run and the application
is not touched, so it is safe to call at any time. Each flow shows its qualified name
(FILE::name), signature, start page, summary and whether `wtk flow run` can run it. TEXT keeps
flows whose name, file, summary, parameters or start page contain every word."""

_RUN_HELP = """\
Run one flow once against the running application. THIS EXECUTES PROJECT CODE AND DRIVES THE
APPLICATION: it can click, type, open and close windows. (`wtk flow list` does neither.)

TARGET is FILE::name from `wtk flow list`. The target and the --arg values are checked against
the flow's signature in source first; nothing is imported and the application is not touched
unless they are valid. Only str, int, float and bool parameters can be supplied: --arg
count=3 --arg label=hello. A failed flow is never retried.

--timeout stops the flow runner at the deadline. The application remains open and may be
part-way through the flow. Output the flow prints is captured and limited. Exit codes: 0 passed,
1 failed or timeout, 2 bad target or arguments,
3 application not running, 130 cancelled. Afterwards inspect again before using element
references or live controls."""


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "flow",
        help="list flows, run a flow",
        description=(
            "Flows are the project's functions in flows/ that move the application between "
            "pages. `list` reads them from source only; `run` executes one (project code, "
            "drives the application)."
        ),
    )
    actions = parser.add_subparsers(dest="flow_action", metavar="ACTION", required=True)

    listing = actions.add_parser(
        "list",
        help="list flows (offline, never runs one)",
        description=_LIST_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    listing.add_argument("text", nargs="?", metavar="TEXT", help="keep flows matching these words")
    listing.add_argument("--runnable", action="store_true", help="only flows that can be run")
    listing.add_argument(
        "--limit", type=int, default=200, metavar="N", help="most flows to list (default: 200)"
    )
    listing.add_argument("--json", action="store_true", help="print one JSON document")
    listing.set_defaults(handler=run_list)

    running = actions.add_parser(
        "run",
        help="run one flow (executes project code, drives the application)",
        description=_RUN_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    running.add_argument("target", metavar="TARGET", help="the flow, as FILE::name")
    running.add_argument(
        "--arg",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="a str, int, float or bool argument; repeat for more",
    )
    running.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="execution limit in seconds (default: 300, at most 3600)",
    )
    running.add_argument("--json", action="store_true", help="print one JSON document")
    running.set_defaults(handler=run_run)


# -- flow list -------------------------------------------------------------------------------------


def _inventory(args: argparse.Namespace) -> Inventory:
    from wintestkit.inventory import build_inventory

    return build_inventory(common.resolve_root(args))


def _list_document(args: argparse.Namespace) -> dict[str, Any]:
    from wintestkit import envelope
    from wintestkit.flows_service import FlowFilter, list_flows

    if args.limit < 1:
        raise common.CommandError("--limit must be at least 1.", common.EXIT_USAGE)
    inventory = _inventory(args)
    found = list_flows(
        inventory, filters=FlowFilter(text=args.text, runnable=True if args.runnable else None)
    )
    shown = found[: args.limit]
    truncated = (
        envelope.Truncation("limit", args.limit, len(found)) if len(found) > len(shown) else None
    )
    return envelope.document(
        "flow list",
        results=shown,
        complete=inventory.complete,
        diagnostics=inventory.diagnostics,
        truncated=truncated or inventory.truncated,
        continuation="Narrow the list with TEXT or --runnable." if truncated else None,
        query=args.text,
        total=len(inventory.flows),
    )


def _format_flow(flow: dict[str, Any]) -> list[str]:
    lines = [f"{flow['id']}  ({flow['signature'].partition('(')[2]}"]
    if flow["summary"]:
        lines.append(f"    {flow['summary']}")
    if flow["startPage"]:
        lines.append(f"    starts on {flow['startPage']}")
    if flow["runnable"]:
        lines.append(f"    run: {flow['runCommand']}")
    else:
        lines.append(f"    cannot be run: {flow['notRunnableReason']}")
    return lines


def _list_text(document: dict[str, Any]) -> str:
    results: list[dict[str, Any]] = document["results"]
    lines: list[str] = []
    if results:
        lines.append(f"Flows ({len(results)})")
        for flow in results:
            lines.extend(_format_flow(flow))
    elif document["query"]:
        lines.append(f"No flow matches {document['query']!r}.")
    else:
        lines.append("This project has no flows (public functions in flows/ modules).")
    if "continuation" in document:
        lines.append(f"More flows match: {document['continuation']}")
    if not document["complete"]:
        problems = [d for d in document["diagnostics"] if d["severity"] != "info"]
        lines.append(
            f"The project could not be read completely ({len(problems)} problems), "
            "so a flow may be missing. Run with --json for details."
        )
    return "\n".join(lines)


def run_list(args: argparse.Namespace) -> int:
    from wintestkit import envelope

    if args.json:
        return envelope.run_json("flow list", lambda: (_list_document(args), common.EXIT_OK))
    sys.stdout.write(_list_text(_list_document(args)) + "\n")
    return common.EXIT_OK


# -- flow run --------------------------------------------------------------------------------------


class _Rejected(Exception):
    """The target or arguments are unusable; nothing was imported and the application is
    untouched."""

    def __init__(
        self,
        code: str,
        message: str,
        issues: list[dict[str, str]] | None = None,
        usage: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.issues = issues or []
        self.usage = usage

    def document(self) -> dict[str, Any]:
        from wintestkit import envelope

        diagnostics = [
            envelope.Diagnostic(f"argument-{issue['code']}", issue["message"], "error")
            for issue in self.issues
        ]
        data = envelope.error_document(
            "flow run", code=self.code, message=str(self), diagnostics=diagnostics
        )
        if self.usage is not None:
            data["signature"] = self.usage
        return data

    def text(self) -> str:
        lines = [str(self), *(f"  {issue['message']}" for issue in self.issues)]
        if self.usage is not None:
            lines.append(f"Signature: {self.usage}")
        return "\n".join(lines)


@dataclass(frozen=True)
class _Plan:
    flow: FlowInfo
    check: ArgumentCheck
    timeout: float


def _plan(args: argparse.Namespace) -> _Plan:
    """Check the target, the arguments and the deadline from source alone."""
    from wintestkit import flows_service as service

    timeout = service.DEFAULT_TIMEOUT_SECONDS if args.timeout is None else args.timeout
    if not 0 < timeout <= service.MAX_TIMEOUT_SECONDS:
        raise _Rejected(
            "usage",
            f"--timeout must be more than 0 and at most {service.MAX_TIMEOUT_SECONDS:g} seconds.",
        )
    inventory = _inventory(args)
    try:
        flow = service.find_flow(inventory, args.target)
    except service.FlowLookupError as exc:
        incomplete = (
            " The project could not be read completely, so the flow may exist."
            if not inventory.complete
            else ""
        )
        raise _Rejected(exc.code, f"{exc}{incomplete}") from None
    reason = service.not_runnable_reason(flow)
    signature = service.signature_text(flow)
    if reason is not None:
        raise _Rejected("not-runnable", f"{flow.id} cannot be run: {reason}", usage=signature)
    check = service.validate_flow_arguments(flow, args.arg)
    if not check.ok:
        raise _Rejected(
            "invalid-arguments",
            f"The arguments do not fit {flow.id}: {len(check.issues)} problem(s).",
            [issue.to_dict() for issue in check.issues],
            signature,
        )
    return _Plan(flow, check, timeout)


def _execute(args: argparse.Namespace, plan: _Plan) -> FlowRun:
    """Attach to the application and run the flow once (project code runs here)."""
    from wintestkit import flows_service as service
    from wintestkit.targets import ModuleLoader

    cfg = common.load(args)
    app = common.attach_app(cfg)
    print(f"Running {plan.flow.id} ...", file=sys.stderr)
    return service.run_flow(app, ModuleLoader(cfg), plan.flow, plan.check, timeout=plan.timeout)


def _exit_code(run: FlowRun) -> int:
    if run.passed:
        return common.EXIT_OK
    return 130 if run.status == "cancelled" else common.EXIT_FAILURE


def _json_run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    from wintestkit import envelope

    try:
        plan = _plan(args)
    except _Rejected as rejected:
        return rejected.document(), common.EXIT_USAGE
    try:
        run = _execute(args, plan)
    except common.CommandError as exc:
        if exc.code != common.EXIT_ENVIRONMENT:
            raise
        document = envelope.error_document(
            "flow run",
            code="app-not-running",
            message="The application is not running. Start it and try again.",
        )
        document["flow"] = plan.flow.id
        return document, common.EXIT_ENVIRONMENT
    document = envelope.document(
        "flow run", results=[run.to_dict()], flow=plan.flow.id, passed=run.passed
    )
    return document, _exit_code(run)


def _seconds(milliseconds: float) -> str:
    return f"{milliseconds / 1000:.1f} s"


def _print_run(run: FlowRun) -> None:
    data = run.to_dict()
    mark = "✓" if run.passed else "✗"
    print(f"{mark} {run.flow.id}  {run.status} in {_seconds(run.duration_ms)}")
    if run.message:
        print(f"  {run.message}")
    if run.output:
        print("Output" + (" (cut)" if run.output_truncated else "") + ":")
        print("\n".join(f"  {line}" for line in run.output.splitlines()))
    print(data["invalidated"]["message"])
    print(f"Inspect again: {data['invalidated']['reinspect']}")
    print(data["navigation"]["hint"])


def run_run(args: argparse.Namespace) -> int:
    from wintestkit import envelope

    if args.json:
        return envelope.run_json("flow run", lambda: _json_run(args))
    try:
        plan = _plan(args)
    except _Rejected as rejected:
        raise common.CommandError(rejected.text(), common.EXIT_USAGE) from None
    try:
        run = _execute(args, plan)
    except common.CommandError as exc:
        if exc.code == common.EXIT_ENVIRONMENT:
            raise common.CommandError(
                "The application is not running. Start it and try again.", common.EXIT_ENVIRONMENT
            ) from None
        raise
    _print_run(run)
    return _exit_code(run)
