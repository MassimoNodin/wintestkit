"""Conservative literal substitution for inventory locator arguments; never imports project code."""

from __future__ import annotations

import ast
from collections import Counter
from typing import Any, cast

from wintestkit.discovery import ClassInfo, Source, Workspace, statements_in, walk

Literal = str | int | float


def _bindings(body: list[ast.stmt]) -> tuple[Counter[str], dict[str, Literal]]:
    counts: Counter[str] = Counter()
    literals: dict[str, Literal] = {}

    def visit(stmt: ast.stmt, *, direct: bool) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            counts[stmt.name] += 1
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                global_names = {
                    name
                    for node in statements_in(stmt)
                    if isinstance(node, ast.Global)
                    for name in node.names
                }
                for node in walk(stmt) if global_names else ():
                    if (
                        isinstance(node, ast.Name)
                        and isinstance(node.ctx, (ast.Store, ast.Del))
                        and node.id in global_names
                    ):
                        counts[node.id] += 1
            return
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                counts[alias.asname or alias.name.split(".")[0]] += 1
            return
        if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            for target in targets:
                for node in walk(target):
                    if isinstance(node, ast.Name):
                        counts[node.id] += 1
            value = stmt.value
            if (
                direct
                and len(targets) == 1
                and isinstance(targets[0], ast.Name)
                and isinstance(value, ast.Constant)
                and type(value.value) in (str, int, float)
            ):
                literals[targets[0].id] = cast(Literal, value.value)
            return
        for child in ast.iter_child_nodes(stmt):
            if isinstance(child, ast.expr):
                for item in walk(child):
                    if isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)):
                        counts[item.id] += 1
            if isinstance(child, ast.stmt):
                visit(child, direct=False)
            elif isinstance(child, ast.ExceptHandler):
                if child.name:
                    counts[child.name] += 1
                for item in child.body:
                    visit(item, direct=False)

    for item in body:
        visit(item, direct=True)
    return counts, {name: value for name, value in literals.items() if counts[name] == 1}


class Resolver:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.modules = {
            source.rel: _bindings(source.tree.body) for source in workspace.sources if source.tree
        }
        self.classes = {id(info): _bindings(info.node.body) for info in workspace.classes}
        self._declared: dict[int, dict[str, int]] = {}
        # A write through a class or instance attribute makes its class constant uncertain. The
        # writes of a file are collected once, however many classes it holds.
        writes: dict[int, dict[str, set[str]]] = {}
        for info in workspace.classes:
            _, literals = self.classes[id(info)]
            tree = info.source.tree
            if tree is None or not literals:
                continue
            written = writes.get(id(tree))
            if written is None:
                written = writes[id(tree)] = {}
                for node in walk(tree):
                    if (
                        isinstance(node, ast.Attribute)
                        and isinstance(node.ctx, (ast.Store, ast.Del))
                        and isinstance(node.value, ast.Name)
                    ):
                        written.setdefault(node.value.id, set()).add(node.attr)
            for receiver in (info.name, "self", "cls"):
                for attribute in written.get(receiver, ()):
                    literals.pop(attribute, None)

    def declared(self, source: Source) -> dict[str, int]:
        """The line of the first module-level assignment that mentions each name."""
        found = self._declared.get(id(source))
        if found is None:
            found = self._declared[id(source)] = {}
            for statement in source.tree.body if source.tree is not None else ():
                if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                    for item in walk(statement):
                        if isinstance(item, ast.Name):
                            found.setdefault(item.id, statement.lineno)
        return found

    def value(self, node: ast.expr, info: ClassInfo) -> Literal | None:
        if isinstance(node, ast.Constant) and type(node.value) in (str, int, float):
            return cast(Literal, node.value)
        if isinstance(node, ast.Name):
            class_counts, _ = self.classes[id(info)]
            counts, values = self.modules[info.source.rel]
            if node.id in class_counts:
                return None
            if node.id in values:
                declared = self.declared(info.source).get(node.id)
                return values[node.id] if declared is not None and declared < node.lineno else None
            if counts[node.id] != 1:
                return None
            return self.imported(info.source, node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id in (info.name, "self", "cls"):
                return self.classes[id(info)][1].get(node.attr)
            counts, _ = self.modules[info.source.rel]
            if counts[node.value.id] == 1:
                return self.imported(info.source, node.value.id + "." + node.attr)
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.value(node.left, info), self.value(node.right, info)
            if (
                type(left) is type(right)
                and isinstance(left, (str, int, float))
                and not isinstance(left, bool)
            ):
                if isinstance(left, str) and isinstance(right, str):
                    return left + right if len(left) + len(right) <= 10000 else None
                if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                    return left + right
        if isinstance(node, ast.JoinedStr):
            parts: list[str] = []
            for part in node.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    parts.append(part.value)
                elif (
                    isinstance(part, ast.FormattedValue)
                    and part.format_spec is None
                    and part.conversion in (-1, 115)
                ):
                    value = self.value(part.value, info)
                    if value is None:
                        return None
                    parts.append(str(value))
                else:
                    return None
            result = "".join(parts)
            return result if len(result) <= 10000 else None
        return None

    def imported(self, source: Source, expression: str) -> Literal | None:
        qualified = self.workspace.index.reference(source, expression)
        module, _, name = qualified.rpartition(".")
        target = self.workspace.index.sources.get(module)
        if target is None or target.rel == source.rel:
            return None
        return self.modules.get(target.rel, (Counter(), {}))[1].get(name)

    def expression(self, node: ast.expr, info: ClassInfo) -> ast.expr:
        value = self.value(node, info)
        if value is not None:
            return ast.copy_location(ast.Constant(value=value), node)
        if isinstance(node, (ast.List, ast.Tuple)):
            node.elts = [self.expression(item, info) for item in node.elts]
        elif isinstance(node, ast.Dict):
            node.keys = [
                self.expression(item, info) if item is not None else None for item in node.keys
            ]
            node.values = [self.expression(item, info) for item in node.values]
        elif isinstance(node, ast.Call):
            self.call(node, info)
        return node

    def call(self, node: ast.Call, info: ClassInfo) -> None:
        node.args = [
            self.expression(arg, info) if not isinstance(arg, ast.Starred) else arg
            for arg in node.args
        ]
        for keyword in node.keywords:
            if keyword.arg is not None:
                keyword.value = self.expression(keyword.value, info)


def resolve_locator_constants(workspace: Workspace) -> None:
    resolver = Resolver(workspace)
    for info in workspace.classes:
        for _, call in info.elements.values():
            resolver.call(call, info)
        for statement in info.node.body:
            value: Any = (
                statement.value if isinstance(statement, (ast.Assign, ast.AnnAssign)) else None
            )
            if isinstance(value, ast.Call):
                for keyword in value.keywords:
                    if keyword.arg in ("root", "window") and isinstance(keyword.value, ast.Call):
                        resolver.call(keyword.value, info)
