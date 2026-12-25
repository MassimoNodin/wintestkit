"""Regenerate an HTML report from saved results."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from wintestkit.commands import common
from wintestkit.config import load_config
from wintestkit.report.html import render
from wintestkit.report.results import load_results, results_problem


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "report",
        help="regenerate a saved HTML report",
        description="Write index.html again from the results.json of an earlier run.",
    )
    parser.add_argument(
        "directory",
        nargs="?",
        metavar="DIR",
        help="the report's folder (default: report_dir of the project)",
    )
    parser.add_argument(
        "--open", action="store_true", dest="open_browser", help="open the report in the browser"
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    root = common.resolve_root(args)
    directory = Path(args.directory) if args.directory else load_config(root).report_dir
    if not directory.is_absolute():
        directory = root / directory
    source = directory / "results.json"
    try:
        results = load_results(source)
    except (OSError, ValueError) as exc:
        raise common.CommandError(results_problem(source, exc), common.EXIT_USAGE) from exc
    try:
        target = directory / "index.html"
        target.write_text(render(results, directory), encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise common.CommandError(
            f"Couldn't write the report from {source}. "
            + (
                f"Details: {exc}."
                if isinstance(exc, OSError)
                else "The file is incomplete. Run the tests again."
            ),
            common.EXIT_USAGE,
        ) from exc
    print(f"Report: {target.resolve()}")
    audits = [
        (test, step, audit)
        for test in results.get("tests", [])
        for step in test.get("steps", [])
        for audit in step.get("audits", [])
    ]
    if audits:
        counts = {
            outcome: sum(audit.get("outcome") == outcome for _, _, audit in audits)
            for outcome in ("performed", "denied", "failed")
        }
        print(
            f"{len(audits)} writes: {counts['performed']} performed, "
            f"{counts['denied']} denied, {counts['failed']} failed"
        )
        for test, step, audit in audits:
            fields = (
                "operation",
                "typeFullName",
                "memberKey",
                "outcome",
                "authorization",
                "reason",
                "timestampUtc",
            )
            detail = " | ".join(
                str(audit.get(key, "")) for key in fields if key != "authorization" or key in audit
            )
            print(
                f"  {test.get('name', test.get('id', 'Test'))} / "
                f"{step.get('name', step.get('action', 'Step'))}: {detail}"
            )
    if args.open_browser:
        os.startfile(target.resolve())
    return common.EXIT_OK
