"""Check every declared element of a page or a Python module."""

from __future__ import annotations

import argparse
from collections import Counter
from typing import TYPE_CHECKING, Any

from wintestkit.commands import common

if TYPE_CHECKING:
    from wintestkit.targets import CheckResult


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("check", help="resolve every element in a page or file")
    parser.add_argument("target", metavar="FILE[::Page]")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    parser.set_defaults(handler=run)


def format_results(results: list[CheckResult]) -> str:
    icons = {"found": "\u2713", "ambiguous": "\u26a0", "not_found": "\u2717", "error": "\u2717"}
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


def run(args: argparse.Namespace) -> int:
    from wintestkit.targets import ModuleLoader, TargetError, check_page, parse_target

    cfg = common.load(args)
    target = parse_target(args.target, cfg.root)
    loader = ModuleLoader(cfg)
    if target.qualname:
        loader.get_page(target)
    elif not loader.pages_in(target.file):
        raise TargetError(f"{target.file.name} defines no pages")
    app = common.attach_app(cfg)
    results = check_page(app, loader, target.file, target.qualname or None)
    if args.json:
        common.print_json({"results": [result.to_dict() for result in results]})
    else:
        print(format_results(results))
        print(summary(results))
    passed = all(result.status == "found" for result in results)
    return common.EXIT_OK if passed else common.EXIT_FAILURE
