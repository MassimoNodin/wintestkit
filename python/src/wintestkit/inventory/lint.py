"""Conservative lint findings derived from the offline inventory."""

from __future__ import annotations

import ast
from typing import Any

from wintestkit.inventory.duplicates import duplicates, normalize
from wintestkit.inventory.model import Inventory


def _single_interaction(inventory: Inventory, method: str) -> bool:
    intent = inventory.intents[method]
    try:
        tree = ast.parse((inventory.root / intent.source.file).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, SyntaxError):
        return False
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.lineno - 1 == intent.source.range.start.line
        ):
            body = list(node.body)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                body.pop(0)
            return (
                len(body) == 1
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Call)
            )
    return False


def lint(inventory: Inventory) -> list[dict[str, Any]]:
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

    groups, _, _ = duplicates(inventory)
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
    for inline in inventory.inline_selectors:
        if inline.dynamic or inline.from_id not in inline_scopes:
            continue
        for binding in inventory.bindings_for(inline.receiver_id):
            if (
                not binding.dynamic
                and binding.kind == "element"
                and not binding.scopes
                and not inline.receiver_path
                and normalize(binding.locator) == normalize(inline.locator)
            ):
                add(
                    "WTK102",
                    "inline-selector",
                    inline.source.to_dict(),
                    f"The inline selector matches {binding.target} in the same scope.",
                    "Consider using the existing page member.",
                )
                break
    for definition in inventory.definitions.values():
        if definition.dynamic or definition.kind != "element" or "index" not in definition.locator:
            continue
        try:
            lines = (
                (inventory.root / definition.source.file).read_text(encoding="utf-8").splitlines()
            )
        except (OSError, UnicodeError):
            continue
        line = definition.source.range.start.line
        try:
            tree = ast.parse("\n".join(lines))
            for node in ast.walk(tree):
                if isinstance(node, ast.keyword) and node.arg == "index":
                    index_line = node.lineno - 1
                    if line <= index_line <= definition.source.range.end.line:
                        line = index_line
                        break
        except SyntaxError:
            continue
        if any("#" in lines[i] for i in (line - 1, line) if 0 <= i < len(lines)):
            continue
        add(
            "WTK103",
            "positional-selector",
            definition.source.to_dict(),
            "The selector uses an index without a nearby explanation.",
            "Explain the position or use a stable distinguishing property.",
        )
    tests = {item.id for item in inventory.tests if item.kind == "test"}
    by_method: dict[str, list[Any]] = {}
    for item in inventory.interactions:
        by_method.setdefault(item.from_id, []).append(item)
    for item in inventory.interactions:
        if item.from_id not in tests or item.certainty != "definite":
            continue
        for method, interactions in by_method.items():
            if (
                method not in inventory.intents
                or len(interactions) != 1
                or not _single_interaction(inventory, method)
            ):
                continue
            other = interactions[0]
            if (
                other.certainty == "definite"
                and other.target_id == item.target_id
                and other.action == item.action
                and other.args == item.args
                and inventory.intents[method].owner_id == item.receiver_id
            ):
                add(
                    "WTK104",
                    "bypassed-intent",
                    item.source.to_dict(),
                    f"This interaction matches the single known interaction in {method}.",
                    "Consider calling the page intent.",
                )
                break
    findings.sort(
        key=lambda f: (
            f["source"]["file"],
            f["source"]["range"]["start"]["line"],
            f["source"]["range"]["start"]["character"],
            f["ruleId"],
        )
    )
    return findings
