"""Conservative static estimate of page definitions without known source references."""

from __future__ import annotations

import argparse
import ast
import os
from collections.abc import Collection, Iterator
from pathlib import Path
from typing import Any

from wintestkit.commands import common
from wintestkit.discovery import DiscoveryResult, PageEntry, discover, read_source, walk

_SKIP = {".git", ".venv", "venv", "node_modules", "build", "dist", "__pycache__", ".tox"}
_BY_NAME = {"getattr", "setattr", "delattr", "vars"}


def _python_sources(root: Path, errors: list[dict[str, str]]) -> Iterator[Path]:
    def inaccessible(error: OSError) -> None:
        errors.append({"file": str(error.filename or root), "message": str(error)})

    for directory, folders, files in os.walk(root, followlinks=False, onerror=inaccessible):
        folders[:] = sorted(
            folder for folder in folders if folder not in _SKIP and not folder.startswith(".")
        )
        for filename in sorted(files):
            if filename.endswith(".py"):
                yield Path(directory) / filename


class _Sources:
    """What the project's files say, collected in one pass over each of them."""

    def __init__(self, names: Collection[str]) -> None:
        self._names = names
        #: Where each name is mentioned. Two places are enough: only one can be its declaration.
        self.mentions: dict[str, set[tuple[str, int]]] = {}
        #: Per file, the first class with each name and the plain names it calls.
        self.classes: dict[str, dict[str, ast.ClassDef]] = {}
        self.calls: dict[str, set[str]] = {}
        #: Whether an attribute is looked up under a name that only running the code would tell.
        self.dynamic = False

    def add(self, file: str, tree: ast.Module) -> None:
        classes = self.classes[file] = {}
        calls = self.calls[file] = set()
        for node in walk(tree):
            if isinstance(node, ast.ClassDef):
                classes.setdefault(node.name, node)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    calls.add(node.func.id)
                    if node.func.id in _BY_NAME and not (
                        len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                    ):
                        self.dynamic = True
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                self._mention(node.id, file, node.lineno)
            elif isinstance(node, ast.Attribute):
                self._mention(node.attr, file, node.lineno)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                self._mention(node.value, file, node.lineno)

    def _mention(self, name: str, file: str, line: int) -> None:
        if name in self._names:
            places = self.mentions.setdefault(name, set())
            if len(places) < 2:
                places.add((file, line))


def _used(result: DiscoveryResult, sources: _Sources) -> set[tuple[str, str]]:
    """The definitions something refers to, as ``(file, name)``."""
    by_name = {page.name: page for page in result.pages}
    whole: dict[str, PageEntry] = {}
    used: set[tuple[str, str]] = set()
    for page in result.pages:
        classes = sources.classes.get(page.file)
        if classes is None:
            used.update((page.file, element.name) for element in page.elements)
            continue
        node = classes.get(page.name)
        for base in node.bases if node is not None else ():
            if isinstance(base, ast.Name) and base.id in by_name:
                whole[base.id] = by_name[base.id]
        for element in page.elements:
            declared = (page.file, element.name_range.start.line + 1)
            if any(place != declared for place in sources.mentions.get(element.name, ())):
                used.add((page.file, element.name))
    # A mounted component's class can expose its members through delegation even when callers
    # don't spell each member; count those members conservatively as used.
    for file in {page.file for page in result.pages}:
        for name in sources.calls.get(file, ()):
            if name in by_name:
                whole[name] = by_name[name]
    used.update((page.file, element.name) for page in whole.values() for element in page.elements)
    return used


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("unused", help="estimate unused page definitions (static)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.set_defaults(handler=run)


def run(args: argparse.Namespace) -> int:
    root = common.resolve_root(args).resolve()
    result = discover(root)
    from wintestkit.inventory import build_inventory

    inventory = build_inventory(root)
    # Any source syntax/encoding error suppresses positive findings, since a missed reference
    # would otherwise create a false unused marker.
    sources = _Sources({element.name for page in result.pages for element in page.elements})
    errors: list[dict[str, str]] = []
    for path in _python_sources(root, errors):
        rel = path.relative_to(root).as_posix()
        try:
            source = read_source(path.resolve() if path.is_symlink() else path, rel)
        except OSError as exc:
            errors.append({"file": rel, "message": str(exc)})
            continue
        if source.tree is None:
            message = source.error.message if source.error is not None else "cannot be parsed"
            errors.append({"file": rel, "message": message})
        else:
            sources.add(source.path.as_posix(), source.tree)
    complete = not (errors or not inventory.complete or inventory.unknowns or sources.dynamic)
    used = _used(result, sources) if complete else None
    candidates = [
        {"name": element.name, "file": page.file, "line": element.name_range.start.line + 1}
        for page in result.pages
        for element in page.elements
        if used is not None and (page.file, element.name) not in used
    ]
    if args.json or not common.is_tty():
        common.print_json(
            {
                "complete": complete,
                "status": "ok" if complete else "partial",
                "estimate": True,
                "label": "Static estimate; dynamic references may be missed.",
                "errors": errors,
                "unused": candidates,
            }
        )
    else:
        print("Unused definitions (static estimate; dynamic references may be missed)")
        for item in candidates:
            print(f"  {item['name']}  {item['file']}:{item['line']}")
        if not complete:
            print("Analysis incomplete; dynamic references or unreadable files may hide uses.")
    return common.EXIT_OK
