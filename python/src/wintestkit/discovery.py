"""Static discovery of tests and page definitions.

Pure ``ast`` analysis: user code is never imported and UI Automation is never touched, so the
editor can call this on every keystroke. Positions follow the protocol: 0-based lines and
UTF-16 code unit offsets (what VS Code uses).
"""

from __future__ import annotations

import ast
import configparser
import contextlib
import fnmatch
import os
import re
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from wintestkit.config import load_config
from wintestkit.errors import ConfigError
from wintestkit.uia.constants import normalize_control_type

__all__ = [
    "DiscoveryError",
    "DiscoveryResult",
    "ElementEntry",
    "FlowEntry",
    "PageEntry",
    "Position",
    "Range",
    "TestEntry",
    "discover",
    "discover_file",
]

EXCLUDED_DIRS = frozenset(
    {
        ".venv",
        "venv",
        "env",
        ".git",
        "node_modules",
        "__pycache__",
        "build",
        "dist",
        ".tox",
        ".pytest_cache",
        "site-packages",
    }
)
DEFAULT_PYTHON_FILES = ("test_*.py", "*_test.py")
DEFAULT_PYTHON_CLASSES = ("Test",)
DEFAULT_PYTHON_FUNCTIONS = ("test",)
DEFAULT_REPORT_DIR = "wtk-report"

# The built-in typed elements (wintestkit.controls); each is declared like ``Element``.
TYPED_ELEMENTS = (
    "Button",
    "CheckBox",
    "ComboBox",
    "ContextMenu",
    "DataGrid",
    "DatePicker",
    "Expander",
    "Hyperlink",
    "ListBox",
    "ListItem",
    "Menu",
    "ProgressBar",
    "RadioButton",
    "ScrollBar",
    "Slider",
    "StatusBar",
    "TabControl",
    "Text",
    "TextBox",
    "ToggleButton",
    "ToolBar",
    "TreeView",
)
_ELEMENT_FUNCTIONS = {
    "Window": "window",
    "Element": "element",
    "Elements": "elements",
    **dict.fromkeys(TYPED_ELEMENTS, "element"),
}
# Keyword options for element declarations; any other keyword makes the declaration invalid.
_LOCATOR_KEYS = {
    "index": "index",
    "depth": "depth",
    "tree": "tree",
}
_WINDOW_KEYS = {
    "process": "process",
    "index": "index",
}
_MATCHER_KEYS = {"automationId", "name", "className", "title"}
_REGEX_FLAGS = {
    "I": "i",
    "IGNORECASE": "i",
    "M": "m",
    "MULTILINE": "m",
    "S": "s",
    "DOTALL": "s",
    "X": "x",
    "VERBOSE": "x",
}
_NO_OP_FLAGS = {"A", "ASCII", "U", "UNICODE", "L", "LOCALE"}
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


# -- result types ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Position:
    line: int
    character: int

    def to_dict(self) -> dict[str, int]:
        return {"line": self.line, "character": self.character}


@dataclass(frozen=True)
class Range:
    start: Position
    end: Position

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start.to_dict(), "end": self.end.to_dict()}


@dataclass(frozen=True)
class TestEntry:
    __test__ = False  # not a pytest test class

    id: str
    file: str
    name: str
    kind: str
    parent: str | None
    range: Range
    name_range: Range

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "file": self.file,
            "name": self.name,
            "kind": self.kind,
            "parent": self.parent,
            "range": self.range.to_dict(),
            "nameRange": self.name_range.to_dict(),
        }


@dataclass(frozen=True)
class FlowEntry:
    id: str
    file: str
    name: str
    range: Range
    name_range: Range
    runnable: bool = False
    parameters: list[dict[str, Any]] | None = None
    start_page: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "file": self.file,
            "name": self.name,
            "range": self.range.to_dict(),
            "nameRange": self.name_range.to_dict(),
            "runnable": self.runnable,
            "parameters": self.parameters or [],
        }
        if self.start_page is not None:
            data["startPage"] = self.start_page
        return data


def _flow_parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[dict[str, Any]]:
    """Describe scalar flow inputs without evaluating source expressions."""
    args = node.args
    positional = [*args.posonlyargs, *args.args]
    defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    output: list[dict[str, Any]] = []
    for argument, default in zip(positional, defaults, strict=True):
        if argument.arg == "app":
            continue
        if argument in args.posonlyargs:
            continue
        annotation = argument.annotation
        kind = annotation.id if isinstance(annotation, ast.Name) else None
        if kind not in {"str", "int", "float", "bool"}:
            continue
        item: dict[str, Any] = {"name": argument.arg, "type": kind, "required": default is None}
        if default is not None:
            try:
                value = ast.literal_eval(default)
            except (ValueError, TypeError, SyntaxError):
                continue
            if type(value) not in {str, int, float, bool}:
                continue
            item["default"] = value
        output.append(item)
    for argument, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        kind = argument.annotation.id if isinstance(argument.annotation, ast.Name) else None
        if kind not in {"str", "int", "float", "bool"}:
            continue
        item = {"name": argument.arg, "type": kind, "required": default is None}
        if default is not None:
            try:
                value = ast.literal_eval(default)
            except (ValueError, TypeError, SyntaxError):
                continue
            if type(value) not in {str, int, float, bool}:
                continue
            item["default"] = value
        output.append(item)
    return output


# How many helper calls deep a flow's start page is looked for: ``tour -> open_page -> Page(app)``.
_START_PAGE_HELPER_DEPTH = 2


def _flow_start_page(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    source: _Source,
    index: _Index,
    depth: int = 0,
    seen: frozenset[tuple[str, str]] = frozenset(),
) -> str | None:
    """Id of the page a flow starts on, read from its code without running it.

    A parameter typed as a page says it; otherwise the first page class the flow calls, in source
    order, or failing that the first one a helper it calls (its own module's or an imported
    function) starts on.
    """
    key = (source.rel, node.name)
    if key in seen:
        return None
    seen |= {key}

    def page_id(expression: ast.expr) -> str | None:
        if not isinstance(expression, ast.Name | ast.Attribute):
            return None
        info = index.resolve_in(source, expression)
        return f"{info.source.rel}::{info.qualname}" if info and index.is_page(info) else None

    arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    for argument in arguments:
        found = page_id(argument.annotation) if argument.annotation is not None else None
        if found:
            return found
    calls = sorted(
        (
            call
            for statement in node.body
            for call in ast.walk(statement)
            if isinstance(call, ast.Call)
        ),
        key=lambda call: (call.lineno, call.col_offset),
    )
    for call in calls:
        found = page_id(call.func)
        if found:
            return found
        if depth < _START_PAGE_HELPER_DEPTH and isinstance(call.func, ast.Name):
            helper = index.function(source, call.func.id)
            if helper is not None:
                found = _flow_start_page(helper[1], helper[0], index, depth + 1, seen)
                if found:
                    return found
    return None


def _editor_runnable(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    positional = [*node.args.posonlyargs, *node.args.args]
    if not positional or positional[0].arg != "app" or len(positional) <= len(node.args.defaults):
        return False
    described = {item["name"] for item in _flow_parameters(node)}
    required = [
        argument.arg
        for argument, default in zip(
            positional,
            [None] * (len(positional) - len(node.args.defaults)) + list(node.args.defaults),
            strict=True,
        )
        if argument.arg != "app" and default is None
    ]
    required.extend(
        argument.arg
        for argument, default in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)
        if default is None
    )
    return all(name in described for name in required)


@dataclass(frozen=True)
class ElementEntry:
    id: str
    name: str
    qualname: str
    kind: str
    range: Range
    name_range: Range
    locator: dict[str, Any]
    dynamic: bool
    within_name: str | None = None
    window_name: str | None = None
    element_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "qualname": self.qualname,
            "kind": self.kind,
            "range": self.range.to_dict(),
            "nameRange": self.name_range.to_dict(),
            "locator": self.locator,
            "dynamic": self.dynamic,
        }
        if self.within_name is not None:
            data["withinName"] = self.within_name
        if self.window_name is not None:
            data["windowName"] = self.window_name
        if self.element_type is not None:
            data["elementType"] = self.element_type
        return data


# Keyword arguments a component mount may carry: ``Box(root=Element(...), window=Window(...))``.
_MOUNT_KEYWORDS = frozenset({"root", "window"})


@dataclass(frozen=True)
class ChildPageEntry:
    name: str
    page_id: str
    range: Range
    name_range: Range

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "pageId": self.page_id,
            "range": self.range.to_dict(),
            "nameRange": self.name_range.to_dict(),
        }


@dataclass(frozen=True)
class PageEntry:
    id: str
    file: str
    name: str
    qualname: str
    bases: tuple[str, ...]
    range: Range
    name_range: Range
    elements: tuple[ElementEntry, ...]
    children: tuple[ChildPageEntry, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "file": self.file,
            "name": self.name,
            "qualname": self.qualname,
            "bases": list(self.bases),
            "range": self.range.to_dict(),
            "nameRange": self.name_range.to_dict(),
            "elements": [e.to_dict() for e in self.elements],
            "children": [child.to_dict() for child in self.children],
        }


@dataclass(frozen=True)
class DiscoveryError:
    file: str
    message: str
    line: int

    def to_dict(self) -> dict[str, Any]:
        return {"file": self.file, "message": self.message, "line": self.line}


@dataclass(frozen=True)
class DiscoveryResult:
    root: str
    tests: tuple[TestEntry, ...] = ()
    pages: tuple[PageEntry, ...] = ()
    errors: tuple[DiscoveryError, ...] = ()
    version: int = 1
    flows: tuple[FlowEntry, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "root": self.root,
            "tests": [t.to_dict() for t in self.tests],
            "pages": [s.to_dict() for s in self.pages],
            "flows": [flow.to_dict() for flow in self.flows],
            "errors": [e.to_dict() for e in self.errors],
        }


# -- pytest collection rules ----------------------------------------------------------------------


@dataclass(frozen=True)
class PytestRules:
    python_files: tuple[str, ...] = DEFAULT_PYTHON_FILES
    python_classes: tuple[str, ...] = DEFAULT_PYTHON_CLASSES
    python_functions: tuple[str, ...] = DEFAULT_PYTHON_FUNCTIONS
    testpaths: tuple[str, ...] = ()


def _words(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(value.split())
    if isinstance(value, list | tuple):
        return tuple(str(v) for v in value)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return ()


def _table(parent: Mapping[str, Any], key: str) -> dict[str, Any]:
    value: Any = parent.get(key)
    return dict(cast("Mapping[str, Any]", value)) if isinstance(value, dict) else {}


def load_pytest_rules(root: Path) -> PytestRules:
    """Collection settings from ``[tool.pytest.ini_options]`` or ``pytest.ini``/``tox.ini``."""
    options: dict[str, Any] = {}
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, OSError):
            data = {}
        options = _table(_table(_table(data, "tool"), "pytest"), "ini_options")
    if not options:
        for name, section in (("pytest.ini", "pytest"), ("tox.ini", "pytest")):
            path = root / name
            if path.is_file():
                parser = configparser.ConfigParser()
                try:
                    parser.read(path, encoding="utf-8")
                except configparser.Error:
                    continue
                if parser.has_section(section):
                    options = dict(parser.items(section))
                    break
    files = _words(options.get("python_files")) or DEFAULT_PYTHON_FILES
    classes = _words(options.get("python_classes")) or DEFAULT_PYTHON_CLASSES
    functions = _words(options.get("python_functions")) or DEFAULT_PYTHON_FUNCTIONS
    return PytestRules(files, classes, functions, _words(options.get("testpaths")))


def _name_matches(name: str, patterns: Sequence[str]) -> bool:
    """pytest semantics: a pattern matches as a prefix or as a glob."""
    return any(name.startswith(p) or fnmatch.fnmatchcase(name, p) for p in patterns)


def _is_test_file(rel: str, rules: PytestRules) -> bool:
    base = rel.rsplit("/", 1)[-1]
    return any(
        fnmatch.fnmatchcase(rel if "/" in pattern else base, pattern)
        for pattern in rules.python_files
    )


# -- source handling ------------------------------------------------------------------------------


class _Source:
    """One parsed file with helpers converting ``ast`` offsets to protocol positions."""

    def __init__(self, path: Path, rel: str, text: str) -> None:
        self.path = path
        self.rel = rel
        self.text = text
        self.lines = _LINE_BREAK.split(text)
        self.tree: ast.Module | None = None
        self.error: DiscoveryError | None = None
        try:
            self.tree = ast.parse(text, filename=str(path))
        except SyntaxError as exc:
            self.error = DiscoveryError(path.as_posix(), exc.msg, max((exc.lineno or 1) - 1, 0))
        except (ValueError, RecursionError, MemoryError) as exc:
            self.error = DiscoveryError(path.as_posix(), str(exc) or type(exc).__name__, 0)

    def position(self, line1: int, col_utf8: int) -> Position:
        line = self.lines[line1 - 1] if 0 < line1 <= len(self.lines) else ""
        prefix = line.encode("utf-8")[:col_utf8].decode("utf-8", errors="ignore")
        return Position(line1 - 1, len(prefix.encode("utf-16-le")) // 2)

    def range_of(self, node: ast.AST) -> Range:
        """Range of a statement; for decorated definitions it starts at the first decorator."""
        start_line = getattr(node, "lineno", 1)
        start_col = getattr(node, "col_offset", 0)
        decorators: list[ast.expr] = getattr(node, "decorator_list", [])
        if decorators:
            first = min(decorators, key=lambda d: d.lineno)
            start_line = first.lineno
            line = self.lines[start_line - 1] if start_line <= len(self.lines) else ""
            start_col = len(line.encode("utf-8")) - len(line.lstrip().encode("utf-8"))
        return Range(
            self.position(start_line, start_col),
            self.position(
                getattr(node, "end_lineno", start_line) or start_line,
                getattr(node, "end_col_offset", 0) or 0,
            ),
        )

    def name_range(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> Range:
        """Range of the identifier after ``def`` / ``async def`` / ``class``."""
        line = self.lines[node.lineno - 1] if node.lineno <= len(self.lines) else ""
        match = re.compile(r"\b(?:async\s+def|def|class)\s+(\w+)").search(line)
        if match is None:
            return self.range_of(node)
        # Character offsets here are in str characters; convert through UTF-16.
        start = len(line[: match.start(1)].encode("utf-16-le")) // 2
        end = len(line[: match.end(1)].encode("utf-16-le")) // 2
        return Range(Position(node.lineno - 1, start), Position(node.lineno - 1, end))


@dataclass
class _ClassInfo:
    name: str
    qualname: str
    node: ast.ClassDef
    source: _Source
    bases: tuple[str, ...]
    base_names: tuple[str, ...]
    parent_qualname: str | None = None
    elements: dict[str, tuple[str, ast.Call]] = field(default_factory=lambda: {})
    # Calls of other names, which are elements only if the class resolves to an Element subclass.
    other_calls: dict[str, ast.Call] = field(default_factory=lambda: {})


def _base_text(base: ast.expr) -> str:
    return ast.unparse(base)


def _base_short_name(base: ast.expr) -> str | None:
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return None


def _collect_classes(
    source: _Source, body: Sequence[ast.stmt], prefix: str = ""
) -> list[_ClassInfo]:
    found: list[_ClassInfo] = []
    for node in body:
        if not isinstance(node, ast.ClassDef):
            continue
        qualname = f"{prefix}{node.name}"
        info = _ClassInfo(
            name=node.name,
            qualname=qualname,
            node=node,
            source=source,
            bases=tuple(_base_text(b) for b in node.bases),
            base_names=tuple(n for n in (_base_short_name(b) for b in node.bases) if n),
            parent_qualname=prefix[:-1] or None,
        )
        for stmt in node.body:
            target_name, value = _assignment(stmt)
            if target_name and isinstance(value, ast.Call):
                kind = _call_kind(value)
                if kind:
                    info.elements[target_name] = (kind, value)
                elif _call_name(value) is not None:
                    info.other_calls[target_name] = value
        found.append(info)
        found.extend(_collect_classes(source, node.body, f"{qualname}."))
    return found


def _assignment(stmt: ast.stmt) -> tuple[str | None, ast.expr | None]:
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        target = stmt.targets[0]
        if isinstance(target, ast.Name):
            return target.id, stmt.value
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value:
        return stmt.target.id, stmt.value
    return None, None


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    return (
        func.id
        if isinstance(func, ast.Name)
        else func.attr
        if isinstance(func, ast.Attribute)
        else None
    )


def _call_kind(call: ast.Call) -> str | None:
    name = _call_name(call)
    return _ELEMENT_FUNCTIONS.get(name) if name else None


# -- locator extraction ---------------------------------------------------------------------------


@dataclass
class _Built:
    locator: dict[str, Any] = field(default_factory=lambda: {})
    dynamic: bool = False
    within_name: str | None = None
    window_name: str | None = None


class _Index:
    """All classes of the project, to resolve ``within=`` across inheritance."""

    def __init__(self, classes: Sequence[_ClassInfo], modules: Sequence[_Source] = ()) -> None:
        self.by_name: dict[str, list[_ClassInfo]] = {}
        self.by_symbol: dict[str, _ClassInfo] = {}
        # Modules without classes still matter: a package ``__init__`` re-exports classes.
        self.sources: dict[str, _Source] = {self.module_name(m): m for m in modules}
        for info in classes:
            self.by_name.setdefault(info.name, []).append(info)
            module = self.module_name(info.source)
            self.sources[module] = info.source
            self.by_symbol[module + "." + info.qualname] = info
        for info in classes:  # user subclasses of Element: ``date = DatePicker(...)``
            for attribute, call in info.other_calls.items():
                resolved = self.resolve_class(info, call.func)
                kind = self.element_class_kind(resolved) if resolved is not None else None
                if kind is not None:
                    info.elements[attribute] = (kind, call)

    @staticmethod
    def module_name(source: _Source) -> str:
        return source.rel.removesuffix(".py").replace("/", ".").removesuffix(".__init__")

    def reference(self, source: _Source, expression: str) -> str:
        head, separator, tail = expression.partition(".")
        if source.tree is None:
            return expression
        for statement in source.tree.body:
            if isinstance(statement, ast.ImportFrom):
                module = statement.module or ""
                if statement.level:
                    package = self.module_name(source).split(".")
                    if not source.rel.endswith("/__init__.py"):
                        package.pop()
                    package = package[: len(package) - statement.level + 1]
                    module = ".".join([*package, *([module] if module else [])])
                for alias in statement.names:
                    if (alias.asname or alias.name) == head:
                        return module + "." + alias.name + (separator + tail if separator else "")
            elif isinstance(statement, ast.Import):
                for alias in statement.names:
                    if (alias.asname or alias.name.split(".")[0]) == head:
                        prefix = alias.name if alias.asname else head
                        return prefix + (separator + tail if separator else "")
        return self.module_name(source) + "." + expression

    def resolve_symbol(self, symbol: str, seen: frozenset[str] = frozenset()) -> _ClassInfo | None:
        if symbol in seen:
            return None
        if symbol in self.by_symbol:
            return self.by_symbol[symbol]
        module, _, name = symbol.rpartition(".")
        source = self.sources.get(module)
        if source is not None:
            target = self.reference(source, name)
            if target != symbol:
                return self.resolve_symbol(target, seen | {symbol})
        return None

    def resolve_class(self, info: _ClassInfo, expression: ast.expr) -> _ClassInfo | None:
        return self.resolve_in(info.source, expression)

    def resolve_in(self, source: _Source, expression: ast.expr) -> _ClassInfo | None:
        """The project class ``expression`` names in ``source``, through its imports."""
        text = ast.unparse(expression)
        symbol = self.reference(source, text)
        resolved = self.resolve_symbol(symbol)
        if resolved is not None:
            return resolved
        candidates = self.by_name.get(text, [])
        return (
            candidates[0]
            if len(candidates) == 1 and symbol == self.module_name(source) + "." + text
            else None
        )

    def function(
        self, source: _Source, name: str
    ) -> tuple[_Source, ast.FunctionDef | ast.AsyncFunctionDef] | None:
        """The module-level function ``name`` calls in ``source``: its own, or one it imports."""
        module, _, function = self.reference(source, name).rpartition(".")
        target = self.sources.get(module)
        if target is None or target.tree is None:
            return None
        for node in target.tree.body:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == function:
                return target, node
        return None

    def element_class_kind(
        self, info: _ClassInfo, seen: frozenset[int] = frozenset()
    ) -> str | None:
        """``"element"``/``"elements"`` when the class derives from ``Element``/``Elements``.

        Bases may be subscripted (``Element[BoundDatePicker]``) or user classes in other modules.
        """
        if id(info) in seen:
            return None
        for base in info.node.bases:
            expression = base.value if isinstance(base, ast.Subscript) else base
            name = _base_short_name(expression)
            if name == "Elements":
                return "elements"
            if name == "Element" or name in TYPED_ELEMENTS:
                return "element"
            parent = self.resolve_class(info, expression)
            if parent is not None:
                kind = self.element_class_kind(parent, seen | {id(info)})
                if kind is not None:
                    return kind
        return None

    def is_page(self, info: _ClassInfo, seen: frozenset[int] = frozenset()) -> bool:
        if id(info) in seen:
            return False
        for base in info.node.bases:
            reference = self.reference(info.source, ast.unparse(base))
            if ast.unparse(base) in {"Page", "PageObject"} or reference in {
                "wintestkit.Page",
                "wintestkit.PageObject",
                "wintestkit.model.Page",
                "wintestkit.model.PageObject",
            }:
                return True
            parent = self.resolve_class(info, base)
            if parent is not None and self.is_page(parent, seen | {id(info)}):
                return True
        return False

    def child_pages(
        self, info: _ClassInfo, seen: frozenset[int] = frozenset()
    ) -> dict[str, ChildPageEntry]:
        if id(info) in seen:
            return {}
        children: dict[str, ChildPageEntry] = {}
        for base in reversed(info.node.bases):
            parent = self.resolve_class(info, base)
            if parent is not None:
                children.update(self.child_pages(parent, seen | {id(info)}))
        for statement in info.node.body:
            name, value = _assignment(statement)
            if name is None:
                continue
            children.pop(name, None)
            if not isinstance(value, ast.Call) or value.args:
                continue
            if any(keyword.arg not in _MOUNT_KEYWORDS for keyword in value.keywords):
                continue
            child = self.resolve_class(info, value.func)
            if child is not None and self.is_page(child):
                target = (
                    statement.targets[0]
                    if isinstance(statement, ast.Assign)
                    else cast("ast.AnnAssign", statement).target
                )
                children[name] = ChildPageEntry(
                    name,
                    child.source.rel + "::" + child.qualname,
                    info.source.range_of(statement),
                    info.source.range_of(target),
                )
        return children

    def find_element(
        self, cls: _ClassInfo, attribute: str, seen: frozenset[int] = frozenset()
    ) -> tuple[_ClassInfo, str, ast.Call] | None:
        """The definition of ``attribute`` in ``cls`` or its (statically known) base classes."""
        if id(cls) in seen:
            return None
        if attribute in cls.elements:
            kind, call = cls.elements[attribute]
            return cls, kind, call
        for base_name in cls.base_names:
            for base in self.by_name.get(base_name, []):
                found = self.find_element(base, attribute, seen | {id(cls)})
                if found is not None:
                    return found
        return None


def _literal(node: ast.expr) -> Any:
    """str / int / None literal value, or the sentinel ``_NOT_LITERAL``."""
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return _NOT_LITERAL
    if value is None or (isinstance(value, str | int) and not isinstance(value, bool)):
        return value
    return _NOT_LITERAL


_NOT_LITERAL: Any = object()


def _flag_letters(node: ast.expr) -> str | None:
    """Letters for ``re.I | re.M`` style flag expressions; ``None`` if not statically known."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _flag_letters(node.left), _flag_letters(node.right)
        return None if left is None or right is None else left + right
    name = (
        node.attr
        if isinstance(node, ast.Attribute)
        else node.id
        if isinstance(node, ast.Name)
        else None
    )
    if name in _REGEX_FLAGS:
        return _REGEX_FLAGS[name]
    if name in _NO_OP_FLAGS:
        return ""
    if isinstance(node, ast.Constant) and node.value == 0:
        return ""
    return None


def _matcher(node: ast.expr) -> Any:
    """A string, a ``{"regex", "flags"}`` dict for ``re.compile`` calls, or ``_NOT_LITERAL``."""
    if isinstance(node, ast.Call):
        func = node.func
        name = (
            func.attr
            if isinstance(func, ast.Attribute)
            else func.id
            if isinstance(func, ast.Name)
            else None
        )
        if name == "compile" and node.args:
            pattern = _literal(node.args[0])
            if not isinstance(pattern, str):
                return _NOT_LITERAL
            flag_node: ast.expr | None = node.args[1] if len(node.args) > 1 else None
            for keyword in node.keywords:
                if keyword.arg == "flags":
                    flag_node = keyword.value
            letters = ""
            if flag_node is not None:
                found = _flag_letters(flag_node)
                if found is None:
                    return _NOT_LITERAL
                letters = found
            data: dict[str, str] = {"regex": pattern}
            flags = "".join(sorted(set(letters)))
            if flags:
                data["flags"] = flags
            return data
        return _NOT_LITERAL
    value = _literal(node)
    return value if isinstance(value, str) or value is None else _NOT_LITERAL


def _where_value(node: ast.expr) -> Any:
    """A literal property value of a ``where`` entry: text, number, bool or a regex matcher."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str | bool | int | float):
        return node.value
    if isinstance(node, ast.UnaryOp):
        try:
            value = ast.literal_eval(node)
        except (ValueError, TypeError, SyntaxError):
            return _NOT_LITERAL
        return value if isinstance(value, int | float) else _NOT_LITERAL
    value = _matcher(node)
    return _NOT_LITERAL if value is None else value


def _locator_value(key: str, node: ast.expr) -> Any:
    return _matcher(node) if key in _MATCHER_KEYS else _literal(node)


def _positional_data(call: ast.Call, *, window: bool = False) -> tuple[dict[str, Any], bool]:
    """Read literal positional locator properties without evaluating source code."""
    if not call.args:
        return {}, False
    if len(call.args) != 2:
        return {}, True
    from wintestkit.engine.names import resolve_name
    from wintestkit.errors import InvalidLocatorError

    names, values = call.args
    if isinstance(names, ast.Constant) and isinstance(names.value, str):
        pairs = [(names, values)]
    elif (
        isinstance(names, ast.List | ast.Tuple)
        and isinstance(values, ast.List | ast.Tuple)
        and len(names.elts) == len(values.elts)
        and names.elts
    ):
        pairs = list(zip(names.elts, values.elts, strict=True))
    else:
        return {}, True
    data: dict[str, Any] = {}
    where: dict[str, Any] = {}
    written: dict[str, str] = {}
    fields = {
        "automation_id": "automationId",
        "name": "title" if window else "name",
        "class_name": "className",
        "control_type": "controlType",
    }
    for name, value_node in pairs:
        if not isinstance(name, ast.Constant) or not isinstance(name.value, str):
            return {}, True
        try:
            resolved = resolve_name(name.value)
        except InvalidLocatorError:
            return {}, True
        key = fields.get(resolved)
        value = _locator_value(key, value_node) if key else _where_value(value_node)
        if value is _NOT_LITERAL or value is None:  # None is not a valid property value
            return {}, True
        if key:
            if key in data or (window and key == "controlType"):
                return {}, True
            if key == "controlType" and isinstance(value, str):
                with contextlib.suppress(ValueError):  # keep the text as written
                    value = normalize_control_type(value)
            data[key] = value
        else:
            where[resolved] = value
        written.setdefault(key or resolved, name.value)
    if where:
        data["where"] = where
    if written:
        data["written"] = written
    return data, False


def _window_data(call: ast.Call) -> tuple[dict[str, Any], bool]:
    data, dynamic = _positional_data(call, window=True)
    for keyword in call.keywords:
        key = _WINDOW_KEYS.get(keyword.arg or "")
        if key is None:
            if keyword.arg != "timeout":
                dynamic = True  # an unknown keyword makes the declaration invalid
            continue
        value = _locator_value(key, keyword.value)
        if value is _NOT_LITERAL or (key == "index" and not isinstance(value, int | None)):
            dynamic = True
        elif value is not None:
            data[key] = value
    return data, dynamic


def _build(
    call: ast.Call,
    kind: str,
    cls: _ClassInfo,
    index: _Index,
    visiting: frozenset[tuple[int, str]] = frozenset(),
    own_name: str | None = None,
) -> _Built:
    built = _Built()
    if kind == "window":
        data, dynamic = _window_data(call)
        built.dynamic = dynamic
        if data:
            built.locator["window"] = data
        return built
    built.locator, built.dynamic = _positional_data(call)
    receiver = _child_receiver(call, cls, index)
    if receiver is not None:  # ``panel.Button(...)``: a direct child of ``panel``
        _resolve_child_parent(receiver, built, cls, index, visiting, own_name)
        built.locator["depth"] = 1
    for keyword in call.keywords:
        arg = keyword.arg
        if arg is None:  # **kwargs
            built.dynamic = True
            continue
        if arg in ("timeout", "validate"):
            continue
        if receiver is not None and arg in ("within", "depth", "window"):
            built.dynamic = True  # the runtime rejects these on a child; do not guess
            continue
        if arg == "within":
            _resolve_within(keyword.value, built, cls, index, visiting, own_name)
        elif arg == "window":
            _resolve_window(keyword.value, built, cls, index)
        elif arg in _LOCATOR_KEYS:
            key = _LOCATOR_KEYS[arg]
            value = _locator_value(key, keyword.value)
            if (
                value is _NOT_LITERAL
                or (key in ("index", "depth") and not isinstance(value, int | None))
                or (key == "tree" and value not in ("objects", None))
            ):
                built.dynamic = True
            elif value is not None:
                built.locator[key] = value
        else:
            built.dynamic = True  # unknown keyword: cannot be sure the locator is complete
    return built


def _child_receiver(call: ast.Call, cls: _ClassInfo, index: _Index) -> ast.expr | None:
    """``panel`` in ``panel.Button(...)``; ``None`` for plain ``Button(...)`` or ``wt.Button(...)``.

    The receiver is a child parent when it names an element of the class (or its bases), or is
    itself an element call (``panel.Element(...).TextBox(...)``, ``Element(...).Button(...)``).
    A module-qualified call such as ``wintestkit.Button(...)`` is not a child call.
    """
    func = call.func
    if not isinstance(func, ast.Attribute):
        return None
    receiver = func.value
    if isinstance(receiver, ast.Name):
        found = index.find_element(cls, receiver.id)
        return receiver if found is not None and found[1] == "element" else None
    if isinstance(receiver, ast.Call) and _call_kind(receiver) == "element":
        return receiver
    return None


def _resolve_child_parent(
    receiver: ast.expr,
    built: _Built,
    cls: _ClassInfo,
    index: _Index,
    visiting: frozenset[tuple[int, str]],
    own_name: str | None,
) -> None:
    if isinstance(receiver, ast.Name):
        _resolve_within(receiver, built, cls, index, visiting, own_name)
        return
    assert isinstance(receiver, ast.Call)
    inner = _build(receiver, "element", cls, index, visiting, own_name)
    built.dynamic = built.dynamic or inner.dynamic
    built.within_name = inner.within_name
    inner_locator = {k: v for k, v in inner.locator.items() if k != "window"}
    if inner_locator:
        built.locator["within"] = inner_locator


def _resolve_within(
    node: ast.expr,
    built: _Built,
    cls: _ClassInfo,
    index: _Index,
    visiting: frozenset[tuple[int, str]],
    own_name: str | None,
) -> None:
    if not isinstance(node, ast.Name):
        built.dynamic = True
        return
    built.within_name = node.id
    found = index.find_element(cls, node.id)
    if found is None:
        built.dynamic = True
        return
    owner, kind, call = found
    key = (id(owner), node.id)
    if kind != "element" or key in visiting or (owner is cls and node.id == own_name):
        built.dynamic = True
        return
    inner = _build(call, kind, owner, index, visiting | {key}, node.id)
    inner_locator = {k: v for k, v in inner.locator.items() if k != "window"}
    if inner_locator:
        built.locator["within"] = inner_locator
    built.dynamic = built.dynamic or inner.dynamic


def _resolve_window(node: ast.expr, built: _Built, cls: _ClassInfo, index: _Index) -> None:
    if isinstance(node, ast.Call) and _call_kind(node) == "window":
        data, dynamic = _window_data(node)
        built.dynamic = built.dynamic or dynamic
        if data:
            built.locator["window"] = data
        return
    if isinstance(node, ast.Name):
        built.window_name = node.id
        found = index.find_element(cls, node.id)
        if found is not None and found[1] == "window":
            data, dynamic = _window_data(found[2])
            built.dynamic = built.dynamic or dynamic
            if data:
                built.locator["window"] = data
            return
    built.dynamic = True


# -- per-file analysis ----------------------------------------------------------------------------


def _page_names(classes: Sequence[_ClassInfo]) -> set[str]:
    names = {"Page", "PageObject"}
    changed = True
    while changed:
        changed = False
        for info in classes:
            if info.name not in names and any(base in names for base in info.base_names):
                names.add(info.name)
                changed = True
    return names


def _page_entries(
    source: _Source, classes: Sequence[_ClassInfo], pages: set[str], index: _Index
) -> list[PageEntry]:
    entries: list[PageEntry] = []
    for info in classes:
        if info.source is not source or not index.is_page(info):
            continue
        elements: list[ElementEntry] = []
        for stmt in info.node.body:
            name, value = _assignment(stmt)
            if not name or not isinstance(value, ast.Call):
                continue
            kind = info.elements[name][0] if name in info.elements else None
            if kind is None or info.elements[name][1] is not value:
                continue
            built = _build(value, kind, info, index, own_name=name)
            target: ast.AST = (
                stmt.targets[0]
                if isinstance(stmt, ast.Assign)
                else cast("ast.AnnAssign", stmt).target
            )
            elements.append(
                ElementEntry(
                    id=f"{source.rel}::{info.qualname}.{name}",
                    name=name,
                    qualname=f"{info.qualname}.{name}",
                    kind=kind,
                    range=source.range_of(stmt),
                    name_range=source.range_of(target),
                    locator=built.locator,
                    dynamic=built.dynamic,
                    within_name=built.within_name,
                    window_name=built.window_name,
                    element_type=None if kind == "window" else _call_name(value),
                )
            )
        entries.append(
            PageEntry(
                id=f"{source.rel}::{info.qualname}",
                file=source.path.as_posix(),
                name=info.name,
                qualname=info.qualname,
                bases=info.bases,
                range=source.range_of(info.node),
                name_range=source.name_range(info.node),
                elements=tuple(elements),
                children=tuple(index.child_pages(info).values()),
            )
        )
    return entries


def _test_entries(source: _Source, rules: PytestRules) -> list[TestEntry]:
    assert source.tree is not None
    entries: list[TestEntry] = []

    def visit_class(node: ast.ClassDef, prefix: str, parent_id: str | None) -> None:
        if not _name_matches(node.name, rules.python_classes):
            return
        if any(
            isinstance(s, ast.FunctionDef) and s.name in ("__init__", "__new__") for s in node.body
        ):
            return
        class_id = f"{prefix}::{node.name}"
        before = len(entries)
        for stmt in node.body:
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                if _name_matches(stmt.name, rules.python_functions):
                    entries.append(_function_entry(stmt, class_id, class_id))
            elif isinstance(stmt, ast.ClassDef):
                visit_class(stmt, class_id, class_id)
        if len(entries) > before:
            entries.insert(
                before,
                TestEntry(
                    id=class_id,
                    file=source.path.as_posix(),
                    name=node.name,
                    kind="class",
                    parent=parent_id,
                    range=source.range_of(node),
                    name_range=source.name_range(node),
                ),
            )

    def _function_entry(
        node: ast.FunctionDef | ast.AsyncFunctionDef, prefix: str, parent_id: str | None
    ) -> TestEntry:
        return TestEntry(
            id=f"{prefix}::{node.name}",
            file=source.path.as_posix(),
            name=node.name,
            kind="function",
            parent=parent_id,
            range=source.range_of(node),
            name_range=source.name_range(node),
        )

    for stmt in source.tree.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            if _name_matches(stmt.name, rules.python_functions):
                entries.append(_function_entry(stmt, source.rel, None))
        elif isinstance(stmt, ast.ClassDef):
            visit_class(stmt, source.rel, None)
    return entries


# -- scanning -------------------------------------------------------------------------------------

_cache: dict[tuple[str, int, int], _Source] = {}
_CACHE_LIMIT = 4096


def _read_source(path: Path, rel: str, overrides: Mapping[Path, str]) -> _Source:
    if path in overrides:
        return _Source(path, rel, overrides[path])
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    cached = _cache.get(key)
    if cached is not None and cached.rel == rel:
        return cached
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        source = _Source(path, rel, "")
        source.tree = None
        source.error = DiscoveryError(path.as_posix(), f"not valid UTF-8: {exc.reason}", 0)
    else:
        source = _Source(path, rel, text)
    if len(_cache) >= _CACHE_LIMIT:
        _cache.pop(next(iter(_cache)))
    _cache[key] = source
    return source


def _report_dir(root: Path) -> Path | None:
    try:
        return load_config(root).report_dir.resolve()
    except ConfigError:
        return (root / DEFAULT_REPORT_DIR).resolve()


def _scan(root: Path, report_dir: Path | None) -> list[Path]:
    files: list[Path] = []
    for directory, subdirs, names in os.walk(root):
        here = Path(directory)
        subdirs[:] = sorted(
            d
            for d in subdirs
            if not d.startswith(".")
            and d not in EXCLUDED_DIRS
            and (report_dir is None or (here / d).resolve() != report_dir)
        )
        files.extend(here / name for name in sorted(names) if name.endswith(".py"))
    return files


def _within(path: Path, candidates: Sequence[Path]) -> bool:
    return any(path == c or c in path.parents for c in candidates)


def _testpath_roots(root: Path, rules: PytestRules) -> list[Path]:
    roots: list[Path] = []
    for pattern in rules.testpaths:
        matches = (
            sorted(root.glob(pattern)) if any(ch in pattern for ch in "*?[") else [root / pattern]
        )
        roots.extend(m.resolve() for m in matches)
    return roots


def discover(
    root: Path,
    *,
    paths: Sequence[Path] | None = None,
    overrides: Mapping[Path, str] | None = None,
) -> DiscoveryResult:
    """Discover tests, pages and public functions in ``flows/`` directories under ``root``.

    ``paths`` restricts which files are *reported*; the whole project is still read (from a
    cache) so pages that inherit from a page in another file are recognized. ``overrides``
    maps absolute paths to unsaved editor contents, which win over the files on disk.
    """
    root = root.resolve()
    contents = {p.resolve(): text for p, text in (overrides or {}).items()}
    rules = load_pytest_rules(root)
    disk_files = _scan(root, _report_dir(root))
    all_files = sorted(
        {*(f.resolve() for f in disk_files), *(p for p in contents if _is_under(p, root))}
    )
    sources: list[_Source] = []
    for path in all_files:
        if any(part.startswith(".") for part in path.relative_to(root).parts[:-1]):
            continue
        rel = path.relative_to(root).as_posix()
        try:
            sources.append(_read_source(path, rel, contents))
        except OSError:
            continue  # deleted between the scan and the read
    selected = [p.resolve() for p in paths] if paths else None
    testpath_roots = _testpath_roots(root, rules) if rules.testpaths else None

    parsed = [s for s in sources if s.tree is not None]
    classes: list[_ClassInfo] = []
    for source in parsed:
        assert source.tree is not None
        classes.extend(_collect_classes(source, source.tree.body))
    pages = _page_names(classes)
    index = _Index(classes, parsed)

    tests: list[TestEntry] = []
    page_entries: list[PageEntry] = []
    flows: list[FlowEntry] = []
    errors: list[DiscoveryError] = []
    for source in sources:
        if selected is not None and not _within(source.path, selected):
            continue
        if source.error is not None:
            errors.append(source.error)
            continue
        if _is_test_file(source.rel, rules) and (
            testpath_roots is None or _within(source.path, testpath_roots)
        ):
            tests.extend(_test_entries(source, rules))
        page_entries.extend(_page_entries(source, classes, pages, index))
        if "flows" in Path(source.rel).parts[:-1]:
            assert source.tree is not None
            flows.extend(
                FlowEntry(
                    id=f"{source.rel}::{node.name}",
                    file=source.path.as_posix(),
                    name=node.name,
                    range=source.range_of(node),
                    name_range=source.name_range(node),
                    runnable=_editor_runnable(node),
                    parameters=_flow_parameters(node),
                    start_page=_flow_start_page(node, source, index),
                )
                for node in source.tree.body
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and not node.name.startswith("_")
            )
    return DiscoveryResult(
        root=root.as_posix(),
        tests=tuple(tests),
        pages=tuple(page_entries),
        errors=tuple(errors),
        flows=tuple(flows),
    )


def _is_under(path: Path, root: Path) -> bool:
    return root == path or root in path.parents


def discover_file(
    root: Path, file: Path, source: str
) -> tuple[list[TestEntry], list[PageEntry], list[DiscoveryError]]:
    """Analyse one file in isolation (pages are recognized only through bases in this file)."""
    root = root.resolve()
    path = file.resolve()
    rel = path.relative_to(root).as_posix() if _is_under(path, root) else path.name
    parsed = _Source(path, rel, source)
    if parsed.error is not None or parsed.tree is None:
        return [], [], [parsed.error] if parsed.error else []
    rules = load_pytest_rules(root)
    classes = _collect_classes(parsed, parsed.tree.body)
    index = _Index(classes)
    tests = _test_entries(parsed, rules) if _is_test_file(rel, rules) else []
    return tests, _page_entries(parsed, classes, _page_names(classes), index), []
