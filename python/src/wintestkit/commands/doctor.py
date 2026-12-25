"""``wtk doctor``: check that this machine and session can run UI tests."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from wintestkit.commands import common

if TYPE_CHECKING:
    from wintestkit.doctor import Check

_ICONS = {"ok": "✓", "warn": "!", "fail": "✗", "skip": "-"}


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "doctor",
        help="check the environment",
        description="Check the machine, session, UI Automation and project configuration.",
    )
    common.add_json_arguments(parser)
    parser.add_argument(
        "--agent",
        action="store_true",
        help="launch the configured app if needed to check the WPF/WinForms agent",
    )
    parser.set_defaults(handler=run)


def format_checks(checks: list[Check]) -> str:
    lines: list[str] = []
    for check in checks:
        first, *more = check.detail.splitlines() or [""]
        lines.append(f"{_ICONS[check.status]} {check.title}: {first}")
        lines += [f"    {line}" for line in more]
        if check.hint and check.status in ("warn", "fail", "skip"):
            lines.append(f"    {check.hint}")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    from wintestkit import envelope
    from wintestkit.config import load_config
    from wintestkit.doctor import has_failures, run_checks
    from wintestkit.errors import ConfigError

    try:
        checks = run_checks(load_config(common.resolve_root(args)), agent=args.agent)
    except ConfigError as error:
        checks = run_checks(None, config_error=error, agent=args.agent)
    if args.json:
        envelope.emit(envelope.document("doctor", results=[c.to_dict() for c in checks]))
    else:
        print(format_checks(checks))
    return common.EXIT_ENVIRONMENT if has_failures(checks) else common.EXIT_OK
