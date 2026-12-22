"""Link the uses of page members inside methods, flows, tests and helpers to their definitions.

This is a small static type tracker, not an interpreter. It follows ``self``, names that are
assigned a page (``page = StandardPage(app)``), parameters annotated with a page class, pytest
fixtures whose return annotation is a page class, calls that construct a page
(``CalculatorWindow(app).navigation``), calls of functions that are declared to return one, and
attribute chains through mounted components. Whatever it cannot follow is simply not linked.

A link is ``definite`` only when every step resolves to one member that no subclass rebinds and
every local name involved is assigned once. A receiver that cannot be resolved never produces a
definite link: when a parameter or local of unknown type is used with the exact accessible path of
a known member (``page.operators.plus``), the link is recorded as an ``uncertain`` guess from the
spelling alone (``basis == "name"``).

Besides the references the pass records the statements that call a method on a definition
(:class:`~wintestkit.inventory.model.Interaction`), the locators built in place with
``find_child`` (:class:`~wintestkit.inventory.model.InlineSelector`) and what it could not follow
(:class:`~wintestkit.inventory.model.Unknown`). Nothing is imported or executed.
"""

from __future__ import annotations

import ast
import fnmatch
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from wintestkit.discovery import (
    ClassInfo,
    Source,
    element_entries,
    source_text,
    statements_in,
    walk,
)
from wintestkit.inventory.model import (
    Binding,
    InlineSelector,
    IntentBinding,
    Interaction,
    PytestItem,
    Reference,
    Unknown,
)

if TYPE_CHECKING:
    from wintestkit.inventory.build import Builder, Cls, Member

__all__ = ["LinkResult", "link_project"]

_FINDERS = frozenset({"find", "find_child", "find_all_children", "find_ex", "find_child_ex"})
_FINDER_MODULES = frozenset({"wintestkit", "wintestkit.finders"})
_DYNAMIC_BUILTINS = frozenset({"getattr", "setattr", "delattr", "hasattr"})
_WRAPPERS = frozenset(
    {
        "Iterator",
        "Generator",
        "AsyncIterator",
        "AsyncGenerator",
        "Awaitable",
        "Coroutine",
        "Optional",
        "Annotated",
        "Final",
        "ClassVar",
    }
)
_MAX_NAME_TARGETS = 40

Kind = Literal["method", "test", "fixture", "helper"]


@dataclass(frozen=True)
class LinkResult:
    """Everything the linking pass found, each collection sorted deterministically."""

    references: tuple[Reference, ...]
    interactions: tuple[Interaction, ...]
    inline_selectors: tuple[InlineSelector, ...]
    unknowns: tuple[Unknown, ...]
    tests: tuple[PytestItem, ...]


@dataclass(frozen=True)
class _Obj:
    """A page or component instance (or class) the code holds."""

    cls: Cls
    exact: bool  # the value is exactly this class, not possibly a subclass
    certain: bool
    path: str = ""
    mount: Member | None = None  # the mount this instance was reached through
    origin: Cls | None = None  # the class the path starts from
    sup: bool = False  # ``super()``: members come from the classes after ``cls``


@dataclass(frozen=True)
class _Hit:
    """An element, window or public method reached."""

    target_id: str
    path: str
    certain: bool
    origin: Cls


@dataclass(eq=False)
class _Job:
    """One function body to link."""

    source: Source
    function: ast.FunctionDef | ast.AsyncFunctionDef
    from_id: str
    kind: Kind
    owner: Cls | None = None  # the page class of a page method
    in_class: ast.ClassDef | None = None  # the (non-page) class around a method
    class_key: str = ""


@dataclass
class _Fixture:
    name: str
    job: _Job
    directory: str  # project-relative directory of the defining file
    is_conftest: bool


@dataclass
class _Scope:
    source: Source
    from_id: str
    self_name: str | None
    self_cls: Cls | None
    env: dict[str, _Obj]
    test_self: str | None = None
    attrs: Mapping[str, _Obj] = field(default_factory=lambda: {})
    names: frozenset[str] = frozenset()  # parameters and locals of the function


# -- small helpers --------------------------------------------------------------------------------


def _dotted(node: ast.expr) -> str | None:
    """``a.b.c`` for a chain of names and attributes, else ``None``."""
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _chain_root(node: ast.expr) -> ast.expr:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node


def _spelled_path(node: ast.Attribute) -> str:
    parts: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    return ".".join(reversed(parts))


def _single_assignment(statement: ast.stmt) -> tuple[str | None, ast.expr | None]:
    if (
        isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
    ):
        return statement.targets[0].id, statement.value
    if (
        isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.value is not None
    ):
        return statement.target.id, statement.value
    return None, None


def _name_matches(name: str, patterns: Sequence[str]) -> bool:
    """pytest semantics: a pattern matches as a prefix or as a glob."""
    return any(name.startswith(p) or fnmatch.fnmatchcase(name, p) for p in patterns)


def _is_fixture(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """The fixture name when ``function`` is decorated with ``pytest.fixture``, else ``None``."""
    for decorator in function.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        name = _dotted(target)
        if name is None or not (name == "fixture" or name.endswith(".fixture")):
            continue
        if isinstance(decorator, ast.Call):
            for keyword in decorator.keywords:
                if (
                    keyword.arg == "name"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ):
                    return keyword.value.value
        return function.name
    return None


def _parametrized(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Argument names a ``parametrize`` decorator supplies (they are not fixtures)."""
    names: set[str] = set()
    for decorator in function.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        callee = _dotted(decorator.func)
        if callee is None or not callee.endswith("parametrize") or not decorator.args:
            continue
        first = decorator.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            names.update(part.strip() for part in first.value.split(",") if part.strip())
        elif isinstance(first, ast.List | ast.Tuple):
            for item in first.elts:
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    names.add(item.value.strip())
    return names


def _child_blocks(statement: ast.stmt) -> list[list[ast.stmt]]:
    """The statement lists nested directly in ``statement`` (not in nested functions)."""
    blocks: list[list[ast.stmt]] = []
    if isinstance(statement, ast.If | ast.For | ast.AsyncFor | ast.While):
        blocks.extend([statement.body, statement.orelse])
    elif isinstance(statement, ast.With | ast.AsyncWith):
        blocks.append(statement.body)
    elif isinstance(statement, ast.Try):
        blocks.extend([statement.body, *(h.body for h in statement.handlers)])
        blocks.extend([statement.orelse, statement.finalbody])
    elif isinstance(statement, ast.Match):
        blocks.extend(case.body for case in statement.cases)
    return [block for block in blocks if block]


def _expression_call(statement: ast.stmt) -> ast.Call | None:
    """``call`` for a statement that is just ``call`` or ``await call``."""
    if not isinstance(statement, ast.Expr):
        return None
    value = statement.value
    if isinstance(value, ast.Await):
        value = value.value
    return value if isinstance(value, ast.Call) else None


# -- fixtures -------------------------------------------------------------------------------------


class _Fixtures:
    """The project's fixtures by where they can be seen from.

    Test files often each define a fixture of the same name (``page``), so a request looks only
    in its own file and in the ``conftest.py`` of its folder and the folders above.
    """

    def __init__(self, fixtures: Iterable[_Fixture]) -> None:
        self._in_file: dict[tuple[str, str], list[_Fixture]] = {}
        self._in_folder: dict[tuple[str, str], list[_Fixture]] = {}
        for fixture in fixtures:
            self._in_file.setdefault((fixture.name, fixture.job.source.rel), []).append(fixture)
            if fixture.is_conftest:
                self._in_folder.setdefault((fixture.name, fixture.directory), []).append(fixture)

    def visible(self, name: str, job: _Job) -> _Fixture | None:
        """The fixture ``name`` that ``job`` gets: the nearest one, the first of equals."""

        def first(candidates: Iterable[_Fixture]) -> _Fixture | None:
            # A fixture that asks for its own name gets the one it overrides.
            return next((f for f in candidates if f.job.function is not job.function), None)

        rel = job.source.rel
        own = self._in_file.get((name, rel), ())
        found = first(f for f in own if f.job.class_key and f.job.class_key == job.class_key)
        found = found or first(f for f in own if not f.job.class_key)
        directory = rel.rpartition("/")[0]
        while found is None:
            found = first(self._in_folder.get((name, directory), ()))
            if not directory:
                break
            directory = directory.rpartition("/")[0]
        return found


# -- the linker -----------------------------------------------------------------------------------


class _Linker:
    def __init__(
        self,
        builder: Builder,
        names: Mapping[str, tuple[str, ...]],
        fixtures: _Fixtures,
    ) -> None:
        self.b = builder
        self.names = names
        self.fixtures = fixtures
        self.found: dict[tuple[str, str, int, int, int, int, str], Reference] = {}
        self.interactions: list[Interaction] = []
        self.inline: list[InlineSelector] = []
        self.unknowns: list[Unknown] = []
        self._fixture_cache: dict[int, _Obj | None] = {}
        self._class_attrs: dict[int, dict[str, _Obj]] = {}
        self._rebinds: dict[tuple[int, str, int], bool] = {}
        self._nodes: tuple[ast.AST | None, list[ast.AST]] = (None, [])

    # -- resolution -----------------------------------------------------------------------------

    def _members(self, base: _Obj) -> Mapping[str, Member]:
        if not base.sup:
            return self.b.effective_members(base.cls)
        merged: dict[str, Member] = {}
        for klass in reversed(base.cls.mro[1:]):
            merged.update(klass.own)
        return merged

    def _attribute(self, base: _Obj, name: str) -> _Obj | _Hit | None:
        member = self._members(base).get(name)
        if member is None:
            return None
        certain = base.certain and (base.exact or not self._rebound(base.cls, name, member))
        path = f"{base.path}.{name}" if base.path else name
        origin = base.origin or base.cls
        if member.kind in ("element", "elements", "window") and member.entry is not None:
            return _Hit(member.entry.id, path, certain, origin)
        if member.kind == "mount" and member.mount is not None:
            child = self.b.classes.get(id(member.mount.child))
            return _Obj(child, True, certain, path, member, origin) if child is not None else None
        if member.kind == "method":
            intent = self.b.intent_for(member)
            return _Hit(intent.id, path, certain, origin) if intent is not None else None
        return None

    def _rebound(self, cls: Cls, name: str, member: Member) -> bool:
        """Whether a subclass of ``cls`` binds ``name`` to something else.

        A base page can have every page as a subclass and be used everywhere, so the answer is kept.
        """
        key = (id(cls), name, id(member))
        found = self._rebinds.get(key)
        if found is None:
            found = self._rebinds[key] = any(
                self.b.effective_members(sub).get(name) is not member
                for sub in self.b.subclasses(cls)
            )
        return found

    def _mount_root(self, base: _Obj) -> _Hit | None:
        """``right.root`` where the mount supplies the root and the component declares none."""
        mount = base.mount
        if (
            mount is None
            or mount.mount is None
            or mount.mount.entry.root is None
            or self.b.effective_members(base.cls).get("root") is not None
        ):
            return None
        definition_id = self.b.mount_root_id(mount)
        self.b.define_mount_root(mount)
        return _Hit(definition_id, f"{base.path}.root", base.certain, base.origin or base.cls)

    def _unwrap(self, annotation: ast.expr | None) -> ast.expr | None:
        """The class an annotation names inside ``Iterator[...]``, ``Optional[...]`` and so on."""
        if annotation is None:
            return None
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            try:
                return self._unwrap(ast.parse(annotation.value, mode="eval").body)
            except SyntaxError:
                return None
        if isinstance(annotation, ast.Subscript):
            wrapper = _dotted(annotation.value)
            if wrapper is not None and wrapper.rpartition(".")[2] in _WRAPPERS:
                inner = annotation.slice
                if isinstance(inner, ast.Tuple):
                    inner = inner.elts[0] if inner.elts else inner
                return self._unwrap(inner)
            return None
        return annotation

    def _annotation_class(self, annotation: ast.expr | None, source: Source) -> Cls | None:
        annotation = self._unwrap(annotation)
        if annotation is None:
            return None
        if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
            for side in (annotation.left, annotation.right):
                found = self._annotation_class(side, source)
                if found is not None:
                    return found
            return None
        return self.b.page_class(source, annotation)

    def _call_result(self, node: ast.Call, scope: _Scope) -> _Obj | None:
        """The page a call of a project function returns, from its return annotation."""
        text = _dotted(node.func)
        if text is None or text.split(".")[0] in scope.names:
            return None
        found = self.b.index.function(scope.source, text)
        if found is None:
            return None
        target_source, function = found
        declared = self._unwrap(function.returns)
        cls = self._annotation_class(declared, target_source)
        if cls is not None:
            return _Obj(cls, False, True, "", None, cls)
        if not isinstance(declared, ast.Name):
            return None
        # ``def open_page(app, page_type: type[Mode]) -> Mode``: the class passed in is returned.
        parameters = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
        for position, parameter in enumerate(parameters):
            if not _is_type_of(parameter.annotation, declared.id):
                continue
            argument: ast.expr | None = None
            if position < len(node.args):
                argument = node.args[position]
            else:
                argument = next((k.value for k in node.keywords if k.arg == parameter.arg), None)
            if argument is None:
                return None
            given = self.b.page_class(scope.source, argument)
            return _Obj(given, False, True, "", None, given) if given is not None else None
        return None

    def resolve(self, node: ast.expr, scope: _Scope) -> _Obj | _Hit | None:
        if isinstance(node, ast.Name):
            if node.id == scope.self_name and scope.self_cls is not None:
                return _Obj(scope.self_cls, False, True, "", None, scope.self_cls)
            known = scope.env.get(node.id)
            if known is not None:
                return known
            if node.id in scope.names:
                return None
            cls = self.b.page_class(scope.source, node)
            return _Obj(cls, True, True, "", None, cls) if cls is not None else None
        if isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "super"
                and scope.self_cls is not None
                and node.func.id not in scope.names
            ):
                return _Obj(scope.self_cls, True, True, "", None, scope.self_cls, True)
            cls = self.b.page_class(scope.source, node.func)
            if cls is not None:
                return _Obj(cls, True, True, "", None, cls)
            return self._call_result(node, scope)
        if isinstance(node, ast.Attribute):
            if (
                scope.test_self is not None
                and isinstance(node.value, ast.Name)
                and node.value.id == scope.test_self
            ):
                return scope.attrs.get(node.attr)
            base = self.resolve(node.value, scope)
            if isinstance(base, _Obj):
                if node.attr == "root":
                    root = self._mount_root(base)
                    if root is not None:
                        return root
                return self._attribute(base, node.attr)
            if base is None:
                cls = self.b.page_class(scope.source, node)  # ``module.PageClass``
                return _Obj(cls, True, True, "", None, cls) if cls is not None else None
        return None

    # -- fixtures -------------------------------------------------------------------------------

    def _fixture_for(self, name: str, job: _Job) -> _Obj | None:
        """The page a pytest fixture called ``name`` provides to ``job``, if its type is known."""
        fixture = self.fixtures.visible(name, job)
        return self._fixture_object(fixture) if fixture is not None else None

    def _fixture_object(self, fixture: _Fixture) -> _Obj | None:
        key = id(fixture.job.function)
        if key in self._fixture_cache:
            return self._fixture_cache[key]
        self._fixture_cache[key] = None  # a fixture that returns itself terminates
        job = fixture.job
        found: _Obj | None = None
        cls = self._annotation_class(job.function.returns, job.source)
        if cls is not None:
            found = _Obj(cls, False, True, "", None, cls)
        else:
            classes: dict[int, _Obj] = {}
            for node in walk(job.function):
                value = (
                    node.value
                    if isinstance(node, ast.Return | ast.Yield) and node.value is not None
                    else None
                )
                if isinstance(value, ast.Call):
                    made = self.b.page_class(job.source, value.func)
                    if made is not None:
                        classes[id(made)] = _Obj(made, False, True, "", None, made)
            if len(classes) == 1:
                found = next(iter(classes.values()))
        self._fixture_cache[key] = found
        return found

    # -- one function ---------------------------------------------------------------------------

    def _nodes_of(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
        """Every node in the function's body; the last function asked for is kept."""
        if self._nodes[0] is not function:
            nodes = [node for statement in function.body for node in walk(statement)]
            self._nodes = (function, nodes)
        return self._nodes[1]

    def _scope_for(self, job: _Job) -> tuple[_Scope, Counter[str]]:
        function = job.function
        arguments = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
        decorators = {source_text(decorator) for decorator in function.decorator_list}
        in_method = job.owner is not None or job.in_class is not None
        first = (
            arguments[0].arg
            if in_method and arguments and "staticmethod" not in decorators
            else None
        )
        self_name = first if job.owner is not None else None
        nodes = self._nodes_of(function)
        stores = Counter(
            node.id
            for node in nodes
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        )
        names = frozenset({*stores, *(a.arg for a in arguments)} - ({first} if first else set()))
        scope = _Scope(
            job.source,
            job.from_id,
            self_name,
            job.owner,
            {},
            test_self=first if job.owner is None else None,
            names=names,
        )
        if job.in_class is not None and first is not None:
            scope.attrs = self._attrs_of(job.in_class, job)
        supplied = _parametrized(function)
        for argument in arguments:
            if argument.arg == first:
                continue
            cls = self._annotation_class(argument.annotation, job.source)
            if cls is not None:
                scope.env[argument.arg] = _Obj(cls, False, stores[argument.arg] == 0, "", None, cls)
            elif job.kind in ("test", "fixture") and argument.arg not in supplied:
                provided = self._fixture_for(argument.arg, job)
                if provided is not None:
                    scope.env[argument.arg] = _Obj(
                        provided.cls,
                        provided.exact,
                        provided.certain and stores[argument.arg] == 0,
                        "",
                        None,
                        provided.cls,
                    )
        assignments = sorted(
            (node for node in nodes if isinstance(node, ast.Assign | ast.AnnAssign)),
            key=lambda node: (node.lineno, node.col_offset),
        )
        for statement in assignments:
            name, value = _single_assignment(statement)
            if name is None or value is None:
                if (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                    and statement.value is None
                ):
                    declared = self._annotation_class(statement.annotation, job.source)
                    if declared is not None and statement.target.id not in scope.env:
                        scope.env[statement.target.id] = _Obj(
                            declared, False, stores[statement.target.id] <= 1, "", None, declared
                        )
                continue
            known = self.resolve(value, scope)
            if isinstance(known, _Obj):
                scope.env[name] = _Obj(
                    known.cls,
                    known.exact,
                    known.certain and stores[name] == 1,
                    known.path,
                    known.mount,
                    known.origin,
                    known.sup,
                )
            elif isinstance(statement, ast.AnnAssign):
                declared = self._annotation_class(statement.annotation, job.source)
                if declared is not None:
                    scope.env[name] = _Obj(declared, False, stores[name] == 1, "", None, declared)
                else:
                    scope.env.pop(name, None)
            else:
                scope.env.pop(name, None)
        return scope, stores

    def _attrs_of(self, class_node: ast.ClassDef, job: _Job) -> dict[str, _Obj]:
        """The pages a test class keeps on ``self`` (``self.page = Home(app)``), uncertain."""
        cached = self._class_attrs.get(id(class_node))
        if cached is not None:
            return cached
        found: dict[str, _Obj] = {}
        self._class_attrs[id(class_node)] = found  # guards against recursion through methods
        counts: Counter[str] = Counter()
        for statement in class_node.body:
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                cls = self._annotation_class(statement.annotation, job.source)
                if cls is not None:
                    found[statement.target.id] = _Obj(cls, False, False, "", None, cls)
                    counts[statement.target.id] += 1
        for statement in class_node.body:
            if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            arguments = [*statement.args.posonlyargs, *statement.args.args]
            if not arguments:
                continue
            first = arguments[0].arg
            scope: _Scope | None = None
            for node in walk(statement):
                if not (
                    isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Attribute)
                    and isinstance(node.targets[0].value, ast.Name)
                    and node.targets[0].value.id == first
                ):
                    continue
                if scope is None:
                    scope = self._scope_for(
                        _Job(job.source, statement, job.from_id, "helper", None, class_node)
                    )[0]
                    scope.attrs = {}
                value = self.resolve(node.value, scope)
                attr = node.targets[0].attr
                counts[attr] += 1
                if isinstance(value, _Obj) and counts[attr] == 1:
                    found[attr] = _Obj(
                        value.cls, value.exact, False, value.path, value.mount, value.origin
                    )
                else:
                    found.pop(attr, None)
        for attr, count in counts.items():
            if count > 1:
                found.pop(attr, None)
        return found

    def link(self, job: _Job) -> None:
        """Record every use inside one function."""
        scope, _ = self._scope_for(job)
        self._uses(self._nodes_of(job.function), scope)
        self._blocks(job.function.body, scope, [0])

    def link_module(self, source: Source, body: list[ast.stmt]) -> None:
        """Record the uses at module level (not inside a function or class)."""
        nodes = [node for statement in body for node in walk(statement)]
        stores = Counter(
            node.id
            for node in nodes
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        )
        scope = _Scope(source, f"{source.rel}::<module>", None, None, {}, names=frozenset(stores))
        for statement in sorted(
            (node for node in nodes if isinstance(node, ast.Assign | ast.AnnAssign)),
            key=lambda node: (node.lineno, node.col_offset),
        ):
            name, value = _single_assignment(statement)
            if name is None or value is None:
                continue
            known = self.resolve(value, scope)
            if isinstance(known, _Obj):
                scope.env[name] = _Obj(
                    known.cls,
                    known.exact,
                    known.certain and stores[name] == 1,
                    known.path,
                    known.mount,
                    known.origin,
                    known.sup,
                )
            else:
                scope.env.pop(name, None)
        self._uses(nodes, scope)
        self._blocks(body, scope, [0])

    # -- the references -------------------------------------------------------------------------

    def _add(
        self,
        source: Source,
        node: ast.expr,
        scope: _Scope,
        target_id: str,
        *,
        certain: bool,
        path: str,
        receiver: str,
        basis: Literal["resolved", "name"] = "resolved",
    ) -> None:
        where = source.range_of(node)
        key = (
            scope.from_id,
            target_id,
            where.start.line,
            where.start.character,
            where.end.line,
            where.end.character,
            basis,
        )
        if key in self.found:
            return
        self.found[key] = Reference(
            source=self.b.source_ref(source, where),
            from_id=scope.from_id,
            target_id=target_id,
            certainty="definite" if certain else "uncertain",
            expression=source_text(node),
            path=path,
            receiver_id=receiver,
            basis=basis,
        )

    def _uses(self, nodes: Iterable[ast.AST], scope: _Scope) -> None:
        for node in nodes:
            if isinstance(node, ast.Attribute):
                self._attribute_use(node, scope)
            elif isinstance(node, ast.Call):
                self._call_use(node, scope)

    def _attribute_use(self, node: ast.Attribute, scope: _Scope) -> None:
        hit = self.resolve(node, scope)
        if isinstance(hit, _Hit):
            self._add(
                scope.source,
                node,
                scope,
                hit.target_id,
                certain=hit.certain,
                path=hit.path,
                receiver=hit.origin.id,
            )
            return
        if hit is not None:
            return
        root = _chain_root(node)
        if (
            not isinstance(root, ast.Name)
            or root.id not in scope.names
            or root.id in scope.env
            or root.id == scope.self_name
            or root.id == scope.test_self
        ):
            return
        spelled = _spelled_path(node)
        for target_id in self.names.get(spelled, ())[:_MAX_NAME_TARGETS]:
            self._add(
                scope.source,
                node,
                scope,
                target_id,
                certain=False,
                path=spelled,
                receiver="",
                basis="name",
            )

    def _call_use(self, node: ast.Call, scope: _Scope) -> None:
        func = node.func
        text = _dotted(func)
        # A call of a project function: the edge that chains intents to flows and tests.
        if text is not None and text.split(".")[0] not in scope.names:
            found = self.b.index.function(scope.source, text)
            if found is not None:
                target_source, function = found
                self._add(
                    scope.source,
                    func,
                    scope,
                    f"{target_source.rel}::{function.name}",
                    certain=True,
                    path="",
                    receiver="",
                )
            self._finder_use(node, text, scope)
        if isinstance(func, ast.Name) and func.id in _DYNAMIC_BUILTINS and node.args:
            self._dynamic_access(node, scope)
        if text in ("importlib.import_module", "__import__", "import_module"):
            self.unknowns.append(
                Unknown(
                    "dynamic-import",
                    "A module is imported by a name computed at run time, so what it uses is "
                    "not followed.",
                    self.b.source_ref(scope.source, scope.source.range_of(node)),
                    scope.from_id,
                )
            )

    def _dynamic_access(self, node: ast.Call, scope: _Scope) -> None:
        assert isinstance(node.func, ast.Name)
        receiver = self.resolve(node.args[0], scope)
        if not isinstance(receiver, _Obj):
            self.unknowns.append(
                Unknown(
                    "dynamic-access",
                    f"{node.func.id}() accesses a member of an unknown receiver.",
                    self.b.source_ref(scope.source, scope.source.range_of(node)),
                    scope.from_id,
                )
            )
            return
        name_node = node.args[1] if len(node.args) > 1 else None
        if isinstance(name_node, ast.Constant) and isinstance(name_node.value, str):
            hit = self._attribute(receiver, name_node.value)
            if isinstance(hit, _Hit):
                self._add(
                    scope.source,
                    node,
                    scope,
                    hit.target_id,
                    certain=False,
                    path=hit.path,
                    receiver=hit.origin.id,
                )
            return
        self.unknowns.append(
            Unknown(
                "dynamic-access",
                f"{node.func.id}() reads a member of {receiver.cls.info.qualname} by a name "
                "computed at run time, so any of its members may be used here.",
                self.b.source_ref(scope.source, scope.source.range_of(node)),
                scope.from_id,
                (receiver.origin or receiver.cls).id,
            )
        )

    def _finder_use(self, node: ast.Call, text: str, scope: _Scope) -> None:
        module, _, name = self.b.index.reference(scope.source, text).rpartition(".")
        if name not in _FINDERS or module not in _FINDER_MODULES or len(node.args) < 3:
            return
        receiver = self.resolve(node.args[0], scope)
        if not isinstance(receiver, _Obj):
            return
        depth: ast.expr | None = node.args[3] if len(node.args) > 3 else None
        for keyword in node.keywords:
            if keyword.arg == "depth":
                depth = keyword.value
        locator, dynamic = self._inline_locator(scope.source, node.args[1], node.args[2], depth)
        self.inline.append(
            InlineSelector(
                source=self.b.source_ref(scope.source, scope.source.range_of(node)),
                from_id=scope.from_id,
                receiver_id=(receiver.origin or receiver.cls).id,
                receiver_path=receiver.path,
                function=name,
                locator=locator,
                dynamic=dynamic,
                expression=source_text(node),
            )
        )

    def _inline_locator(
        self, source: Source, props: ast.expr, values: ast.expr, depth: ast.expr | None
    ) -> tuple[dict[str, Any], bool]:
        """The locator ``Element(props, values, depth=...)`` would declare, read like discovery."""
        keywords: list[ast.keyword] = []
        if depth is None:
            keywords.append(ast.keyword(arg="depth", value=ast.Constant(value=1)))
        else:
            keywords.append(ast.keyword(arg="depth", value=depth))
        call = ast.Call(
            func=ast.Name(id="Element", ctx=ast.Load()), args=[props, values], keywords=keywords
        )
        statement = ast.Assign(targets=[ast.Name(id="inline", ctx=ast.Store())], value=call)
        class_node = ast.ClassDef(
            name="_Inline",
            bases=[],
            keywords=[],
            body=[statement],
            decorator_list=[],
            type_params=[],
        )
        ast.fix_missing_locations(class_node)
        info = ClassInfo(
            name="_Inline",
            qualname="_Inline",
            node=class_node,
            source=source,
            bases=(),
            base_names=(),
            elements={"inline": ("element", call)},
        )
        entries = element_entries(info, self.b.index)
        if not entries:
            return {}, True
        entry = entries[0]
        return dict(entry.locator), entry.dynamic

    # -- the interactions -----------------------------------------------------------------------

    def _blocks(self, body: list[ast.stmt], scope: _Scope, counter: list[int]) -> None:
        block = str(counter[0])
        counter[0] += 1
        for position, statement in enumerate(body):
            call = _expression_call(statement)
            if call is not None and isinstance(call.func, ast.Attribute):
                hit = self.resolve(call.func.value, scope)
                if isinstance(hit, _Hit) and hit.target_id in self.b.definitions:
                    args = ", ".join(
                        [
                            *(source_text(argument) for argument in call.args),
                            *(ast.unparse(keyword) for keyword in call.keywords),
                        ]
                    )
                    self.interactions.append(
                        Interaction(
                            source=self.b.source_ref(
                                scope.source, scope.source.range_of(statement)
                            ),
                            from_id=scope.from_id,
                            block=block,
                            position=position,
                            target_id=hit.target_id,
                            path=hit.path,
                            receiver_id=hit.origin.id,
                            action=call.func.attr,
                            args=args,
                            certainty="definite" if hit.certain else "uncertain",
                        )
                    )
            for nested in _child_blocks(statement):
                self._blocks(nested, scope, counter)


def _is_type_of(annotation: ast.expr | None, name: str) -> bool:
    """Whether ``annotation`` is ``type[name]`` (``Type[name]`` too)."""
    if not isinstance(annotation, ast.Subscript):
        return False
    wrapper = _dotted(annotation.value)
    return (
        wrapper is not None
        and wrapper.rpartition(".")[2] in ("type", "Type")
        and isinstance(annotation.slice, ast.Name)
        and annotation.slice.id == name
    )


# -- finding what to link -------------------------------------------------------------------------


def _testpath_roots(root: Path, testpaths: Sequence[str]) -> list[Path]:
    roots: list[Path] = []
    for pattern in testpaths:
        matches = (
            sorted(root.glob(pattern)) if any(ch in pattern for ch in "*?[") else [root / pattern]
        )
        roots.extend(m.resolve() for m in matches)
    return roots


def _is_test_file(source: Source, rules: Any, roots: list[Path] | None) -> bool:
    rel = source.rel
    base = rel.rsplit("/", 1)[-1]
    matches = any(
        fnmatch.fnmatchcase(rel if "/" in pattern else base, pattern)
        for pattern in rules.python_files
    )
    if not matches:
        return False
    if roots is None:
        return True
    return any(source.path == c or c in source.path.parents for c in roots)


def _jobs(builder: Builder, classes: Iterable[Cls]) -> tuple[list[_Job], list[PytestItem]]:
    """Every function body of the project that can use a page member."""
    from wintestkit.inventory.build import parameters_of

    workspace = builder.ws
    rules = workspace.rules
    testpaths = _testpath_roots(workspace.root, rules.testpaths) if rules.testpaths else None
    jobs: list[_Job] = []
    items: list[PytestItem] = []
    done: set[int] = set()
    for cls in classes:
        if not cls.is_page and not cls.own:
            continue
        done.add(id(cls.info.node))
        for member in cls.own.values():
            if member.function is not None:
                jobs.append(
                    _Job(
                        cls.info.source,
                        member.function,
                        f"{cls.id}.{member.name}",
                        "method",
                        owner=cls,
                    )
                )
    skipped = {id(cls.info.node) for cls in builder.classes.values() if cls.is_page} | done

    def add_item(job: _Job, kind: Literal["test", "fixture"], name: str) -> None:
        source = job.source
        items.append(
            PytestItem(
                id=job.from_id,
                name=name,
                file=source.rel,
                kind=kind,
                parent=job.class_key or None,
                parameters=parameters_of(job.function, skip_first=job.in_class is not None),
                source=builder.source_ref(
                    source, source.range_of(job.function), source.name_range(job.function)
                ),
            )
        )

    for source in workspace.parsed:
        tree = source.tree
        assert tree is not None
        is_test_file = _is_test_file(source, rules, testpaths)
        collects = is_test_file or source.rel.rsplit("/", 1)[-1] == "conftest.py"

        def add_function(
            function: ast.FunctionDef | ast.AsyncFunctionDef,
            test_id: str,
            plain_id: str,
            in_class: ast.ClassDef | None,
            class_key: str,
            is_test_scope: bool,
            source: Source = source,
            collects: bool = collects,
        ) -> None:
            fixture = _is_fixture(function) if collects else None
            if fixture is not None:
                job = _Job(source, function, test_id, "fixture", None, in_class, class_key)
                add_item(job, "fixture", fixture)
            elif is_test_scope and _name_matches(function.name, rules.python_functions):
                job = _Job(source, function, test_id, "test", None, in_class, class_key)
                add_item(job, "test", function.name)
            else:
                job = _Job(source, function, plain_id, "helper", None, in_class, class_key)
            jobs.append(job)

        def visit_class(
            node: ast.ClassDef,
            qualname: str,
            test_prefix: str,
            parent_is_test: bool | None,
            source: Source = source,
            is_test_file: bool = is_test_file,
        ) -> None:
            if id(node) in skipped:
                return
            class_id = f"{test_prefix}::{node.name}"
            # pytest's rules: the class name matches and it has no ``__init__`` / ``__new__``;
            # a nested class is only collected inside a collected class.
            is_test_class = (
                is_test_file
                and parent_is_test is not False
                and _name_matches(node.name, rules.python_classes)
                and not any(
                    isinstance(s, ast.FunctionDef) and s.name in ("__init__", "__new__")
                    for s in node.body
                )
            )
            for statement in node.body:
                if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                    add_function(
                        statement,
                        f"{class_id}::{statement.name}",
                        f"{source.rel}::{qualname}.{statement.name}",
                        node,
                        class_id,
                        is_test_class,
                    )
                elif isinstance(statement, ast.ClassDef):
                    visit_class(statement, f"{qualname}.{statement.name}", class_id, is_test_class)

        for statement in tree.body:
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                identifier = f"{source.rel}::{statement.name}"
                add_function(statement, identifier, identifier, None, "", is_test_file)
            elif isinstance(statement, ast.ClassDef):
                visit_class(statement, statement.name, source.rel, None)
    return jobs, items


def _names_index(
    bindings: Iterable[Binding], intent_bindings: Iterable[IntentBinding]
) -> dict[str, tuple[str, ...]]:
    """Accessible path to the definitions and intents it can reach, for spelling-only links."""
    grouped: dict[str, set[str]] = {}
    for binding in bindings:
        grouped.setdefault(binding.path, set()).add(binding.definition_id)
    for intent in intent_bindings:
        grouped.setdefault(intent.path, set()).add(intent.intent_id)
    return {path: tuple(sorted(ids)) for path, ids in grouped.items()}


def link_project(
    builder: Builder,
    classes: Iterable[Cls],
    bindings: Iterable[Binding],
    intent_bindings: Iterable[IntentBinding],
) -> LinkResult:
    """Link every function body of the project and collect what the pass learned.

    ``classes`` are the page classes and their bases (their methods are linked with ``self`` as
    the class). Module-level functions of every module (flows, helpers, tests, fixtures), the
    methods of other classes and the module-level statements are linked from their parameters,
    assignments and calls. The project's imports are checked for names that do not resolve.
    """
    jobs, items = _jobs(builder, list(classes))
    fixtures: list[_Fixture] = []
    for job in jobs:
        if job.kind != "fixture":
            continue
        name = _is_fixture(job.function) or job.function.name
        directory = job.source.rel.rpartition("/")[0]
        fixtures.append(
            _Fixture(name, job, directory, job.source.rel.rsplit("/", 1)[-1] == "conftest.py")
        )
    linker = _Linker(builder, _names_index(bindings, intent_bindings), _Fixtures(fixtures))
    for job in jobs:
        linker.link(job)
    for source in builder.ws.parsed:
        assert source.tree is not None
        body = [
            statement
            for statement in source.tree.body
            if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        ]
        if body:
            linker.link_module(source, body)
    unknowns = [*linker.unknowns, *_import_unknowns(builder)]

    def reference_key(reference: Reference) -> tuple[str, int, int, str, str, str]:
        start = reference.source.range.start
        return (
            reference.source.file,
            start.line,
            start.character,
            reference.target_id,
            reference.from_id,
            reference.basis,
        )

    def interaction_key(item: Interaction) -> tuple[str, int, int, str, str]:
        start = item.source.range.start
        return (item.source.file, start.line, start.character, item.from_id, item.target_id)

    def selector_key(item: InlineSelector) -> tuple[str, int, int, str]:
        start = item.source.range.start
        return (item.source.file, start.line, start.character, item.from_id)

    def unknown_key(item: Unknown) -> tuple[str, int, int, str, str]:
        ref = item.source
        start = ref.range.start if ref is not None else None
        return (
            ref.file if ref is not None else "",
            start.line if start is not None else -1,
            start.character if start is not None else -1,
            item.kind,
            item.message,
        )

    return LinkResult(
        references=tuple(sorted(linker.found.values(), key=reference_key)),
        interactions=tuple(sorted(linker.interactions, key=interaction_key)),
        inline_selectors=tuple(sorted(linker.inline, key=selector_key)),
        unknowns=tuple(sorted(set(unknowns), key=unknown_key)),
        tests=tuple(sorted(items, key=lambda i: (i.file, i.source.range.start.line, i.id))),
    )


# -- imports --------------------------------------------------------------------------------------


def _top_level_names(source: Source) -> tuple[frozenset[str], bool]:
    """The names a module binds at module level, and whether it can bind more (``import *``,
    a module-level ``__getattr__``)."""
    names: set[str] = set()
    open_ended = False
    tree = source.tree
    if tree is None:
        return frozenset(), True

    def visit(statements: list[ast.stmt]) -> None:
        nonlocal open_ended
        for statement in statements:
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                names.add(statement.name)
                if statement.name == "__getattr__":
                    open_ended = True
            elif isinstance(statement, ast.Import | ast.ImportFrom):
                for alias in statement.names:
                    if alias.name == "*":
                        open_ended = True
                    else:
                        names.add((alias.asname or alias.name).split(".")[0])
            elif isinstance(statement, ast.Assign | ast.AnnAssign | ast.AugAssign):
                targets = (
                    statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                )
                for target in targets:
                    for node in walk(target):
                        if isinstance(node, ast.Name):
                            names.add(node.id)
            elif isinstance(statement, ast.If | ast.Try | ast.With | ast.For | ast.While):
                for block in _child_blocks(statement):
                    visit(block)

    visit(tree.body)
    return frozenset(names), open_ended


def _is_type_checking(test: ast.expr) -> bool:
    text = _dotted(test)
    return text is not None and text.rpartition(".")[2] == "TYPE_CHECKING"


def _import_unknowns(builder: Builder) -> list[Unknown]:
    """Imports of project modules or names that are not in the project."""
    index = builder.index
    known = index.sources
    tops = {module.split(".")[0] for module in known}
    packages: set[str] = set()  # every module name that has modules below it
    for module in known:
        while "." in module:
            module = module.rpartition(".")[0]
            packages.add(module)
    cache: dict[str, tuple[frozenset[str], bool]] = {}
    found: list[Unknown] = []

    def names_of(module: str) -> tuple[frozenset[str], bool]:
        if module not in cache:
            cache[module] = _top_level_names(known[module])
        return cache[module]

    def report(
        source: Source,
        node: ast.stmt,
        kind: Literal["unresolved-import", "star-import"],
        message: str,
    ) -> None:
        found.append(
            Unknown(
                kind,
                message,
                builder.source_ref(source, source.range_of(node)),
                f"{source.rel}::<module>",
            )
        )

    def check(source: Source, node: ast.Import | ast.ImportFrom) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                module = alias.name
                if module.split(".")[0] in tops and module not in known and module not in packages:
                    report(
                        source,
                        node,
                        "unresolved-import",
                        f"The module {module} is not in the project.",
                    )
            return
        module = node.module or ""
        if node.level:
            package = index.module_name(source).split(".")
            if not source.rel.endswith("/__init__.py") and package:
                package.pop()
            package = package[: len(package) - node.level + 1]
            module = ".".join([*package, *([module] if module else [])])
        elif module.split(".")[0] not in tops:
            return
        if module not in known:
            if module in packages or not module:
                for alias in node.names:
                    if alias.name != "*" and f"{module}.{alias.name}" not in known:
                        report(
                            source,
                            node,
                            "unresolved-import",
                            f"{alias.name} is not in the project module {module}.",
                        )
                return
            report(source, node, "unresolved-import", f"The module {module} is not in the project.")
            return
        names, open_ended = names_of(module)
        for alias in node.names:
            if alias.name == "*":
                report(
                    source,
                    node,
                    "star-import",
                    f"from {module} import * hides which names are used.",
                )
            elif (
                alias.name not in names and f"{module}.{alias.name}" not in known and not open_ended
            ):
                report(
                    source,
                    node,
                    "unresolved-import",
                    f"{alias.name} is not defined in the project module {module}.",
                )

    for source in builder.ws.parsed:
        assert source.tree is not None
        skipped: set[int] = set()  # imports that only exist for the type checker
        # Imports are statements, so only statements are searched (not every expression).
        imports: list[ast.Import | ast.ImportFrom] = []
        for node in statements_in(source.tree):
            if isinstance(node, ast.If) and _is_type_checking(node.test):
                skipped.update(id(inner) for child in node.body for inner in statements_in(child))
            elif isinstance(node, ast.Import | ast.ImportFrom):
                imports.append(node)
        for node in imports:
            if id(node) not in skipped:
                check(source, node)
    return found
