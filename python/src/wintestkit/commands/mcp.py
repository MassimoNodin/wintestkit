"""Optional local MCP server command."""

from __future__ import annotations

import argparse
import sys
from typing import Any


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "mcp",
        help="start the local MCP stdio server",
        description=(
            "Serve project tools over stdio. A trusted project can execute code; "
            "it is not sandboxed. A timed-out or cancelled desktop call keeps running; "
            "later desktop calls wait for it to finish."
        ),
    )
    parser.add_argument(
        "--stdio", action="store_true", required=True, help="talk over stdin and stdout (required)"
    )
    parser.add_argument("--root", default=argparse.SUPPRESS, metavar="DIR", help="project to serve")
    parser.add_argument(
        "--allow-inspect", action="store_true", help="let the agent read the running application"
    )
    parser.add_argument(
        "--allow-managed",
        action="store_true",
        help="also let it read .NET objects through the inspector (includes --allow-inspect)",
    )
    parser.add_argument(
        "--trust-project",
        action="store_true",
        help="let it import the project's page files, which runs their code",
    )
    parser.add_argument(
        "--allow-run-flow",
        action="store_true",
        help="let it run flows (also needs --allow-inspect and --trust-project)",
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    from wintestkit.commands.common import resolve_root
    from wintestkit.mcp_server.permissions import PermissionConfigError, Permissions

    try:
        permissions = Permissions.from_flags(
            allow_inspect=args.allow_inspect,
            allow_managed=args.allow_managed,
            trust_project=args.trust_project,
            allow_run_flow=args.allow_run_flow,
        )
    except PermissionConfigError as exc:
        print(f"wtk: {exc}", file=sys.stderr)
        return 2
    try:
        from importlib import import_module

        import_module("mcp")
    except ImportError:
        print('Install the MCP extra: pip install "wintestkit[mcp]"', file=sys.stderr)
        return 3
    from wintestkit.extras import too_old

    outdated = too_old("mcp")
    if outdated is not None:
        print(f"{outdated.problem} Run {outdated.command}.", file=sys.stderr)
        return 3
    from wintestkit.mcp_server.server import serve

    serve(resolve_root(args), permissions)
    return 0
