"""Serve editor requests over standard input/output."""

import argparse
import os
import sys
from typing import Any


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "serve",
        help="start the editor JSON-RPC server",
        description="Serve the VS Code extension. The extension starts it by itself.",
    )
    parser.add_argument(
        "--stdio", action="store_true", required=True, help="talk over stdin and stdout (required)"
    )
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    from wintestkit.server import Server

    return Server(
        sys.stdout.buffer,
        spy_host_capability=os.environ.pop("WINTESTKIT_SPY_HOST_CAPABILITY", None),
    ).serve(sys.stdin.buffer)
