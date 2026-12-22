"""Conservative lint findings derived from the offline inventory."""

from __future__ import annotations

import ast
import json
from typing import Any

from wintestkit.discovery import Source, read_source, walk
from wintestkit.inventory.duplicates import duplicates, normalize
from wintestkit.inventory.model import Definition, Intent, Interaction, Inventory

Duplicates = tuple[list[dict[str, Any]], list[dict[str, Any]], bool]


class _File:
    """What the rules look up in one file, collected in one pass over it."""

    def __init__(self, source: Source) -> None:
        self.lines = source.lines
        self.functions: dict[int, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        #: The lines with an ``index=`` argument, numbered in the order they are met.
        self.indexes: dict[int, int] = {}
        for node in walk(source.tree) if source.tree is not None else ():
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                self.functions.setdefault(node.lineno - 1, node)
            elif isinstance(node, ast.keyword) and node.arg == "index":
                self.indexes.setdefault(node.lineno - 1, len(self.indexes))


class _Files:
    """The project's files, each read and searched once."""

    def __init__(self, inventory: Inventory) -> None:
        self.root = inventory.root
        self._files: dict[str, _File | None] = {}

    def get(self, rel: str) -> _File | None:
        """The file, or ``None`` when it cannot be read or parsed."""
        if rel not in self._files:
            try:
                source = read_source(self.root / rel, rel)
            except OSError:
                self._files[rel] = None
            else:
                self._files[rel] = _File(source) if source.tree is not None else None
        return self._files[rel]


def _is_single_call(files: _Files, intent: Intent) -> bool:
    """Whether the method does nothing but one call (after its docstring)."""
    file = files.get(intent.source.file)
    node = file.functions.get(intent.source.range.start.line) if file is not None else None
    if node is None:
        return False
    body = list(node.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body.pop(0)
    return len(body) == 1 and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Call)


def _unexplained_index(files: _Files, definition: Definition) -> bool:
    """Whether a selector's ``index`` has no comment on its line or the line above."""
    file = files.get(definition.source.file)
    if file is None:
        return False
    line = definition.source.range.start.line
    written = [at for at in range(line, definition.source.range.end.line + 1) if at in file.indexes]
    if written:
        line = min(written, key=file.indexes.__getitem__)
    return not any("#" in file.lines[i] for i in (line - 1, line) if 0 <= i < len(file.lines))


class _Intents:
    """The methods that only perform one known interaction, found by that interaction."""

    def __init__(self, inventory: Inventory, files: _Files) -> None:
        self._files = files
        self._intents = inventory.intents
        self._single: dict[str, bool] = {}
        by_method: dict[str, list[Interaction]] = {}
        for item in inventory.interactions:
            by_method.setdefault(item.from_id, []).append(item)
        self._methods: dict[tuple[str, str, str, str], list[str]] = {}
        for method, (first, *others) in by_method.items():
            intent = inventory.intents.get(method)
            if intent is not None and not others and first.certainty == "definite":
                key = (first.target_id, first.action, first.args, intent.owner_id)
                self._methods.setdefault(key, []).append(method)

    def matching(self, item: Interaction) -> str | None:
        """The first method of the receiver that does exactly this."""
        key = (item.target_id, item.action, item.args, item.receiver_id)
        return next((name for name in self._methods.get(key, ()) if self._is_single(name)), None)

    def _is_single(self, method: str) -> bool:
        if method not in self._single:
            self._single[method] = _is_single_call(self._files, self._intents[method])
        return self._single[method]


def _own_selectors(inventory: Inventory, page_id: str) -> dict[str, str]:
    """The target of the first unscoped element of a page with each selector."""
    found: dict[str, str] = {}
    for binding in inventory.bindings_for(page_id):
        if not binding.dynamic and binding.kind == "element" and not binding.scopes:
            found.setdefault(_selector_text(binding.locator), binding.target)
    return found


def _selector_text(locator: Any) -> str:
    return json.dumps(normalize(locator), sort_keys=True)


def lint(inventory: Inventory, repeated: Duplicates | None = None) -> list[dict[str, Any]]:
    """The findings, by place. ``repeated`` is ``duplicates(inventory)`` when already known."""
    findings: list[dict[str, Any]] = []

    def add(rule: str, name: str, source: dict[str, Any], reason: str, remedy: str) -> None:
        findings.append(
            {
                "ruleId": rule,
                "name": name,
                "severity": "warning",
                "source": source,
                "reason": reason,
                "remediation": remedy,
            }
        )

    files = _Files(inventory)
    groups, _, _ = repeated or duplicates(inventory)
    for group in groups:
        declarations = group["declarations"]
        for entry in declarations[1:]:
            add(
                "WTK101",
                "duplicate-selector",
                entry["definition"]["source"],
                "Distinct declarations have the same effective selector and scope.",
                "Consider reusing one declaration after checking ownership.",
            )
    inline_scopes = {item.id for item in inventory.tests if item.kind == "test"}
    inline_scopes.update(flow.id for flow in inventory.flows)
    selectors: dict[str, dict[str, str]] = {}
    for inline in inventory.inline_selectors:
        if inline.dynamic or inline.receiver_path or inline.from_id not in inline_scopes:
            continue
        page = inline.receiver_id
        if page not in selectors:
            selectors[page] = _own_selectors(inventory, page)
        target = selectors[page].get(_selector_text(inline.locator))
        if target is not None:
            add(
                "WTK102",
                "inline-selector",
                inline.source.to_dict(),
                f"The inline selector matches {target} in the same scope.",
                "Consider using the existing page member.",
            )
    for definition in inventory.definitions.values():
        if definition.dynamic or definition.kind != "element" or "index" not in definition.locator:
            continue
        if _unexplained_index(files, definition):
            add(
                "WTK103",
                "positional-selector",
                definition.source.to_dict(),
                "The selector uses an index without a nearby explanation.",
                "Explain the position or use a stable distinguishing property.",
            )
    tests = {item.id for item in inventory.tests if item.kind == "test"}
    intents = _Intents(inventory, files)
    for item in inventory.interactions:
        if item.from_id not in tests or item.certainty != "definite":
            continue
        method = intents.matching(item)
        if method is not None:
            add(
                "WTK104",
                "bypassed-intent",
                item.source.to_dict(),
                f"This interaction matches the single known interaction in {method}.",
                "Consider calling the page intent.",
            )
    findings.sort(
        key=lambda f: (
            f["source"]["file"],
            f["source"]["range"]["start"]["line"],
            f["source"]["range"]["start"]["character"],
            f["ruleId"],
        )
    )
    return findings
