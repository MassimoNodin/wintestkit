"""Render portable HTML without remote assets or executable test content."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

TREE_TEXT_LIMIT = 512 * 1024
OBJECTS_LIMIT = 4 * 1024 * 1024


def _inside(root: Path, relative: str) -> Path | None:
    source = (root / relative).resolve()
    return source if source.is_relative_to(root) else None


def render(results: dict[str, Any], directory: Path | None = None) -> str:
    if directory is not None:
        results = copy.deepcopy(results)
        root = directory.resolve()
        tests = results.get("tests", [])
        for test in [each for entry in tests for each in (entry, *entry.get("attempts", []))]:
            if test.get("treeDump"):
                try:
                    source = _inside(root, test["treeDump"])
                    if source is not None:
                        with source.open("rb") as stream:
                            content = stream.read(TREE_TEXT_LIMIT + 1)
                        test["treeText"] = content[:TREE_TEXT_LIMIT].decode("utf-8", "replace")
                        test["treeTextTruncated"] = len(content) > TREE_TEXT_LIMIT
                except (OSError, ValueError):
                    pass
            if test.get("objectsSnapshot"):
                # The WPF object snapshot is embedded whole or not at all: half a tree misleads.
                try:
                    source = _inside(root, test["objectsSnapshot"])
                    if source is not None and source.stat().st_size <= OBJECTS_LIMIT:
                        test["objectsTree"] = json.loads(source.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
    template = files("wintestkit.report").joinpath("template.html").read_text(encoding="utf-8")
    data = json.dumps(results, ensure_ascii=False).replace("</", "<\\/").replace("<", "\\u003c")
    return template.replace("__WTK_DATA__", data)


def write_report(directory: Path, results: dict[str, Any], *, html: bool = True) -> Path:
    """Write ``results.json`` and, unless ``html`` is false, the self-contained ``index.html``.

    Returns where the HTML report is (or would be); ``results.json`` is always written before it.
    ``tests.json`` lists the ids alone: the editor looks up which stored runs hold a test, and the
    results of a large suite are over 100 MB. It comes first, because the editor reads it again when
    ``results.json`` changes. A test without an id can't be looked up, so it isn't listed.
    """
    directory.mkdir(parents=True, exist_ok=True)
    ids = [test["id"] for test in results.get("tests", []) if "id" in test]
    (directory / "tests.json").write_text(json.dumps(ids, ensure_ascii=False), encoding="utf-8")
    (directory / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    target = directory / "index.html"
    if html:
        target.write_text(render(results, directory), encoding="utf-8")
    return target.resolve()
