"""``wtk discover``: list tests and page definitions without importing user code."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from wintestkit import envelope
from wintestkit.commands import common

if TYPE_CHECKING:
    from wintestkit.discovery import DiscoveryResult, ElementEntry


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "discover",
        help="list tests and pages",
        description="Statically discover tests and page definitions (no user code is imported).",
    )
    parser.add_argument("paths", nargs="*", metavar="PATHS", help="files or folders to report")
    common.add_json_arguments(parser)
    parser.add_argument("--pretty", action="store_true", help="print the JSON document indented")
    parser.set_defaults(handler=run)


def describe_element(entry: ElementEntry) -> str:
    """The locator of a discovered element as ``Button[Name="Sign in"]`` (best effort)."""
    from wintestkit.engine.locator import Locator, WindowLocator

    try:
        if entry.kind == "window":
            text = WindowLocator.from_dict(entry.locator.get("window", {})).describe()
        else:
            text = Locator.from_dict(entry.locator).describe(entry.element_type)
    except (ValueError, TypeError, KeyError):
        text = "<incomplete locator>"
    return f"{text} (dynamic)" if entry.dynamic else text


def _document(result: DiscoveryResult) -> dict[str, Any]:
    found = result.to_dict()
    kinds = {kind: found[kind] for kind in ("tests", "pages", "flows")}
    diagnostics: list[envelope.Diagnostic] = []
    for error in result.errors:
        at = {"line": error.line, "character": 0}
        file = common.relative_path(error.file, Path(result.root))
        diagnostics.append(
            envelope.Diagnostic(
                "parse-error", error.message, "error", file, {"start": at, "end": at}
            )
        )
    return envelope.document(
        "discover",
        results=kinds,
        status=None if any(kinds.values()) or diagnostics else "empty",
        complete=not diagnostics,
        diagnostics=diagnostics,
        root=result.root,
    )


def format_human(result: DiscoveryResult) -> str:
    root = Path(result.root)

    def relative(path: str) -> str:
        return common.relative_path(path, root)

    lines = [f"Tests ({len(result.tests)})"]
    width = max((len(t.id) for t in result.tests), default=0)
    for test in result.tests:
        lines.append(f"  {test.id.ljust(width)}  (line {test.range.start.line + 1})")
    lines.append(f"Pages ({len(result.pages)})")
    for page in result.pages:
        lines.append(f"  {page.qualname}  {relative(page.file)}:{page.range.start.line + 1}")
        name_width = max((len(e.name) for e in page.elements), default=0)
        lines.extend(
            f"    {element.name.ljust(name_width)}  {describe_element(element)}"
            for element in page.elements
        )
    for error in result.errors:
        lines.append(f"error: {relative(error.file)}:{error.line + 1}: {error.message}")
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    from wintestkit.discovery import discover

    root = common.resolve_root(args)
    paths = [Path(p) if Path(p).is_absolute() else Path.cwd() / p for p in args.paths] or None
    result = discover(root, paths=paths)
    if paths is None and not (result.tests or result.pages or result.flows or result.errors):
        common.need_project(args, root)
    if args.json or args.pretty:
        envelope.emit(_document(result), pretty=args.pretty)
    else:
        sys.stdout.write(format_human(result) + "\n")
    return common.EXIT_OK
