"""Check every declared element of a page or a Python module, or exactly one element."""

from __future__ import annotations

import argparse
import contextlib
import sys
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from wintestkit.commands import common

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.config import WtkConfig
    from wintestkit.targets import CheckResult, ElementCheck, ModuleLoader, Target


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "check",
        help="resolve every element in a page or file, or one element",
        description=(
            "Resolve the elements of a file (FILE), a page or component (FILE::Page) or exactly "
            "one element (FILE::Page.operators.plus). An element is checked on its own, in its "
            "own scope: its siblings are not searched. Exit status: 0 everything found, 1 not "
            "found or ambiguous, 2 bad or unknown target, 3 application not running."
        ),
    )
    parser.add_argument("target", metavar="FILE[::Page[.element]]")
    parser.add_argument(
        "--json", action="store_true", help="print the results as one JSON document"
    )
    parser.set_defaults(handler=run)


def format_results(results: list[CheckResult]) -> str:
    icons = {"found": "✓", "ambiguous": "⚠", "not_found": "✗", "error": "✗"}
    return "\n".join(
        f"{icons[result.status]} {result.qualname}  "
        + (
            (
                f"{result.locator} (1 of {result.match_count} matches; "
                f"index {result.index} picks it)"
                if result.match_count is not None and result.match_count > 1
                else result.locator
            )
            if result.status == "found"
            else (result.message or result.status).replace("\n", "\n    ")
        )
        for result in results
    )


def summary(results: list[CheckResult]) -> str:
    """``25 found, 4 broken/moved`` (plus ``, 1 errors`` for ambiguous or failed checks)."""
    count = Counter(result.status for result in results)
    picked = sum(
        result.status == "found" and result.match_count is not None and result.match_count > 1
        for result in results
    )
    detail = f" ({picked} picked by index from several matches)" if picked else ""
    line = f"{count['found']} found{detail}, {count['not_found']} broken/moved"
    errors = count["ambiguous"] + count["error"]
    return f"{line}, {errors} errors" if errors else line


def format_element(check: ElementCheck) -> str:
    """The one-line result of an element check, in the format of :func:`format_results`."""
    result = check.result
    if (
        check.collection
        and result.status == "found"
        and result.match_count is not None
        and result.match_count > 1
    ):
        return f"✓ {result.qualname}  {result.locator} ({result.match_count} matches)"
    return format_results([result])


def element_summary(check: ElementCheck) -> str:
    """A short verdict for one element: ``found``, ``not found``, ``ambiguous: 3 matches``."""
    result = check.result
    count = result.match_count
    if result.status == "found":
        if check.collection and count is not None:
            return f"found ({count} {'match' if count == 1 else 'matches'})"
        return "found"
    if result.status == "ambiguous":
        return f"ambiguous: {count} matches" if count is not None else "ambiguous"
    if result.status == "not_found":
        return "not found"
    if result.status == "not_responding":
        return "application not responding"
    return "error"


@dataclass
class _Plan:
    """A classified target, ready to be checked once the application is attached."""

    cfg: WtkConfig
    loader: ModuleLoader
    target: Target
    kind: str  # file | page | element
    canonical: str


@dataclass
class _Checked:
    plan: _Plan
    results: list[CheckResult]
    element: ElementCheck | None = None

    @property
    def passed(self) -> bool:
        return all(result.status == "found" for result in self.results)


def _plan(args: argparse.Namespace) -> _Plan:
    """Parse and classify the target. Raises ``TargetError`` (exit 2) before any app is touched."""
    from wintestkit.targets import ModuleLoader, NotAPageError, TargetError, parse_target

    cfg = common.load(args)
    target = parse_target(args.target, cfg.root)
    loader = ModuleLoader(cfg)
    shown = target.display(loader.root)
    if not target.qualname:
        if not loader.pages_in(target.file):
            raise TargetError(f"{target.file.name} defines no pages")
        return _Plan(cfg, loader, target, "file", shown)
    try:
        loader.get_page(target)
    except NotAPageError:
        info = loader.classify(target)  # a method or unknown member raises a distinct error
        return _Plan(cfg, loader, target, info.kind, info.target)
    return _Plan(cfg, loader, target, "page", shown)


def _check(plan: _Plan, app: App) -> _Checked:
    from wintestkit.targets import check_element, check_page

    if plan.kind == "element":
        element = check_element(app, plan.loader, plan.target)
        return _Checked(plan, [element.result], element)
    results = check_page(app, plan.loader, plan.target.file, plan.target.qualname or None)
    return _Checked(plan, results)


def _print_text(checked: _Checked) -> None:
    if checked.element is not None:
        print(format_element(checked.element))
        print(element_summary(checked.element))
    else:
        print(format_results(checked.results))
        print(summary(checked.results))


def _target_error_code(error: Exception) -> str:
    from wintestkit.targets import InvalidTargetError, NotAnElementError, UnknownTargetError

    if isinstance(error, InvalidTargetError):
        return "invalid-target"
    if isinstance(error, UnknownTargetError):
        return "unknown-target"
    if isinstance(error, NotAnElementError):
        return "not-an-element"
    return "target"


def _json_body(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    from wintestkit import envelope
    from wintestkit.targets import TargetError

    try:
        plan = _plan(args)
    except TargetError as exc:
        document = envelope.error_document("check", code=_target_error_code(exc), message=str(exc))
        return document, common.EXIT_USAGE
    try:
        app = common.attach_app(plan.cfg)
    except common.CommandError as exc:
        if exc.code != common.EXIT_ENVIRONMENT:
            raise
        document = envelope.error_document(
            "check",
            code="app-not-running",
            message="The application is not running. Start it and try again.",
        )
        document.update(target=plan.canonical, targetKind=plan.kind)
        return document, common.EXIT_ENVIRONMENT
    checked = _check(plan, app)
    document = envelope.document(
        "check",
        results=[result.to_dict() for result in checked.results],
        target=plan.canonical,
        targetKind=plan.kind,
        passed=checked.passed,
    )
    return document, common.EXIT_OK if checked.passed else common.EXIT_FAILURE


def run(args: argparse.Namespace) -> int:
    if args.json:
        from wintestkit import envelope

        def body() -> tuple[dict[str, Any], int]:
            with contextlib.redirect_stdout(sys.stderr):
                return _json_body(args)

        return envelope.run_json("check", body)
    plan = _plan(args)
    app = common.attach_app(plan.cfg)
    checked = _check(plan, app)
    _print_text(checked)
    return common.EXIT_OK if checked.passed else common.EXIT_FAILURE
