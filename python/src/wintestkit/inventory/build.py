"""Build the static inventory: the pages, the paths that reach each element, the intents.

The whole analysis is ``ast`` only. No project module is imported and nothing a project wrote is
evaluated: not decorators, default values, computed properties or factories. An expression that
cannot be read from source becomes ``dynamic`` plus a diagnostic.

How a class contributes members mirrors the runtime exactly (``ModuleLoader.element_names``,
``PageObject.children`` and ``PageObject.bound_at``): base classes are walked in method resolution
order, a later (more derived) binding of a name replaces an earlier one, and a name rebound to
anything that is not an element, window or mounted component (a method, a plain value) removes
it. A mounted component's members appear under dotted paths, a mount may replace the component's
``root`` or ``window`` for that one use, and a component already on the active path is not
mounted again (composition cycle), while the same component mounted in two places is walked
twice.
"""

from __future__ import annotations

import ast
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

from wintestkit.discovery import (
    ClassInfo,
    ElementEntry,
    MountDecl,
    Range,
    Source,
    Workspace,
    assigned_name,
    collector_paused,
    element_entries,
    flow_entries,
    load_workspace,
    scanned_files,
    source_text,
    walk,
)
from wintestkit.envelope import Diagnostic, Severity, Truncation
from wintestkit.inventory.model import (
    Binding,
    Definition,
    DefinitionKind,
    FlowInfo,
    Intent,
    IntentBinding,
    Inventory,
    Mount,
    PageInfo,
    Parameter,
    ParameterKind,
    ScopeStep,
    SourceRef,
)

__all__ = ["DEFAULT_PATH_BUDGET", "build_inventory", "source_revision"]

#: The most paths listed for one page. It stops composition that multiplies (components that mount
#: components), so it is counted per page: a project may have any number of ordinary pages.
DEFAULT_PATH_BUDGET = 10_000
#: The most paths of a whole project, as a multiple of the page budget: one for every this many
#: pages. It bounds a project in which every page multiplies.
_PAGES_PER_BUDGET = 10

_PROPERTY_DECORATORS = ("property", "cached_property", "functools.cached_property")
_CONFIG_FILES = (
    "pyproject.toml",
    "wintestkit.yaml",
    "wintestkit.local.yaml",
    "wintestkit.local.toml",
    "pytest.ini",
    "tox.ini",
)

MemberKind = Literal["element", "elements", "window", "mount", "method", "other"]
_ELEMENT_KINDS: tuple[MemberKind, ...] = ("element", "elements", "window")


def _member_kind(kind: str) -> MemberKind:
    return "window" if kind == "window" else "elements" if kind == "elements" else "element"


def _dynamic_properties(call: ast.Call | None) -> tuple[str, ...]:
    if call is None:
        return ("*",)
    from wintestkit.engine.names import resolve_name
    from wintestkit.errors import InvalidLocatorError

    properties: set[str] = set()
    if len(call.args) == 2:
        names, values = call.args
        if isinstance(names, ast.Constant) and isinstance(names.value, str):
            pairs = [(names, values)]
        elif (
            isinstance(names, (ast.List, ast.Tuple))
            and isinstance(values, (ast.List, ast.Tuple))
            and len(names.elts) == len(values.elts)
        ):
            pairs = list(zip(names.elts, values.elts, strict=True))
        else:
            pairs = []
            properties.add("*")
        for name, value in pairs:
            if not isinstance(name, ast.Constant) or not isinstance(name.value, str):
                properties.add("*")
                continue
            try:
                ast.literal_eval(value)
                continue
            except (ValueError, TypeError):
                pass
            try:
                property_name = resolve_name(name.value)
            except InvalidLocatorError:
                properties.add("*")
                continue
            properties.add(
                {
                    "automation_id": "automationId",
                    "class_name": "className",
                    "control_type": "controlType",
                }.get(property_name, property_name)
            )
    elif call.args:
        properties.add("*")
    for keyword in call.keywords:
        if keyword.arg is None:
            properties.add("*")
        elif keyword.arg not in {"timeout", "validate"}:
            try:
                ast.literal_eval(keyword.value)
            except (ValueError, TypeError):
                properties.add("*")
    return tuple(sorted(properties)) or ("*",)


def _known_positional(call: ast.Call, *, window: bool) -> dict[str, Any]:
    """Keep readable pairs when another pair in the same declaration is unknown."""
    from wintestkit.discovery import _positional_data  # pyright: ignore[reportPrivateUsage]

    if len(call.args) != 2:
        return {}
    names, values = call.args
    if not isinstance(names, (ast.List, ast.Tuple)) or not isinstance(
        values, (ast.List, ast.Tuple)
    ):
        return {}
    if len(names.elts) != len(values.elts):
        return {}
    result: dict[str, Any] = {}
    for name, value in zip(names.elts, values.elts, strict=True):
        part, dynamic = _positional_data(
            ast.Call(func=call.func, args=[name, value], keywords=[]), window=window
        )
        if dynamic:
            continue
        for key, item in part.items():
            if key in ("where", "written") and isinstance(item, dict):
                result.setdefault(key, {}).update(item)
            else:
                result[key] = item
    return result


def _element_kind(kind: str) -> DefinitionKind:
    return "window" if kind == "window" else "elements" if kind == "elements" else "element"


# -- revision -------------------------------------------------------------------------------------


def source_revision(root: Path, overrides: Mapping[Path, str] | None = None) -> str:
    """A fingerprint of everything the inventory reads: the sources, the config, the overrides.

    It changes when any scanned Python file (path, modification time, size) or any project
    config file changes, or when the unsaved contents in ``overrides`` do. Computing it stats
    files but parses nothing.
    """
    root = root.resolve()
    digest = hashlib.sha1(usedforsecurity=False)
    contents = {path.resolve(): text for path, text in (overrides or {}).items()}
    skip = len(str(root))
    for path in scanned_files(root):  # resolved paths below the root
        if contents and path in contents:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        digest.update(f"{str(path)[skip:]}\0{stat.st_mtime_ns}\0{stat.st_size}\n".encode())
    for name in _CONFIG_FILES:
        try:
            stat = (root / name).stat()
        except OSError:
            continue
        digest.update(f"{name}\0{stat.st_mtime_ns}\0{stat.st_size}\n".encode())
    for path in sorted(contents):
        digest.update(f"override\0{path.as_posix()}\0".encode())
        digest.update(contents[path].encode("utf-8", errors="replace"))
        digest.update(b"\n")
    return digest.hexdigest()


# -- class model ----------------------------------------------------------------------------------


@dataclass(eq=False)
class Member:
    """The last binding of one name in one class body."""

    kind: MemberKind
    name: str
    owner: Cls
    entry: ElementEntry | None = None
    call: ast.Call | None = None
    mount: MountDecl | None = None
    function: ast.FunctionDef | ast.AsyncFunctionDef | None = None


@dataclass(eq=False)
class Cls:
    """One class of the project with what its own body binds."""

    info: ClassInfo
    id: str
    is_page: bool
    top_level: bool
    own: dict[str, Member] = field(default_factory=lambda: {})
    mro: list[Cls] = field(default_factory=lambda: [])
    effective: dict[str, Member] | None = None


@dataclass(eq=False)
class _RootInfo:
    locator: Mapping[str, Any]
    declared_by: str | None
    override: SourceRef | None
    window: dict[str, Any] | None
    dynamic: bool


@dataclass(frozen=True)
class _Step:
    step: ScopeStep
    dynamic: bool


@dataclass(eq=False)
class _Frame:
    """One class instance on the way from a page to an element: the page, then its mounts."""

    cls: Cls
    path: str
    mount: Member | None
    parent: _Frame | None
    via: tuple[str, ...]
    window: _Step | None = None
    window_known: bool = False
    root: _RootInfo | None = None
    root_known: bool = False


def first_line(text: str | None) -> str | None:
    """The first non-empty line of a docstring, stripped."""
    if not text:
        return None
    for line in text.strip().splitlines():
        if line.strip():
            return line.strip()
    return None


def _decorator_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
    return tuple(source_text(decorator) for decorator in function.decorator_list)


def _is_property_like(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        name in _PROPERTY_DECORATORS or name.endswith((".setter", ".getter", ".deleter"))
        for name in _decorator_names(function)
    )


def parameters_of(
    function: ast.FunctionDef | ast.AsyncFunctionDef, *, skip_first: bool = False
) -> tuple[Parameter, ...]:
    """The parameters of a function as source text; nothing is evaluated."""
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults))
    defaults.extend(args.defaults)
    found: list[Parameter] = []

    def annotation(argument: ast.arg) -> str | None:
        return source_text(argument.annotation) if argument.annotation is not None else None

    for position, (argument, default) in enumerate(zip(positional, defaults, strict=True)):
        if skip_first and position == 0:
            continue
        kind: ParameterKind = (
            "positional-only" if argument in args.posonlyargs else "positional-or-keyword"
        )
        found.append(
            Parameter(
                argument.arg,
                kind,
                annotation(argument),
                source_text(default) if default is not None else None,
                default is None,
            )
        )
    if args.vararg is not None:
        found.append(
            Parameter(args.vararg.arg, "var-positional", annotation(args.vararg), None, False)
        )
    for argument, default in zip(args.kwonlyargs, args.kw_defaults, strict=True):
        found.append(
            Parameter(
                argument.arg,
                "keyword-only",
                annotation(argument),
                source_text(default) if default is not None else None,
                default is None,
            )
        )
    if args.kwarg is not None:
        found.append(Parameter(args.kwarg.arg, "var-keyword", annotation(args.kwarg), None, False))
    return tuple(found)


def _declared_window(member: Member) -> dict[str, Any] | None:
    """The ``window=`` an element declaration writes (``{}``: any window), else ``None``."""
    call, entry = member.call, member.entry
    if call is None or entry is None:
        return None
    keyword = next((k for k in call.keywords if k.arg == "window"), None)
    if keyword is None or (isinstance(keyword.value, ast.Constant) and keyword.value.value is None):
        return None
    window = entry.locator.get("window")
    return dict(window) if isinstance(window, dict) else {}  # pyright: ignore[reportUnknownArgumentType]


# -- the builder ----------------------------------------------------------------------------------


class Builder:
    """One build: the class model, the walk of every page and the assembled collections."""

    def __init__(self, workspace: Workspace, path_budget: int) -> None:
        self.ws = workspace
        self.index = workspace.index
        self.path_budget = path_budget
        self.diagnostics: list[Diagnostic] = []
        self.complete = True
        self.truncated: Truncation | None = None
        self.paths_used = 0
        #: Paths this page may still add (``path_budget`` again for each page).
        self.page_left = path_budget
        self.page_stopped = False
        self.total_budget = path_budget
        self.classes: dict[int, Cls] = {}
        self.live: dict[str, Cls] = {}
        self.definitions: dict[str, Definition] = {}
        self.intents: dict[str, Intent] = {}
        self._subclasses: dict[int, list[Cls]] | None = None
        self._seen_diagnostics: set[tuple[str, str, int, str]] = set()

    # -- diagnostics ----------------------------------------------------------------------------

    def diagnose(
        self,
        code: str,
        message: str,
        *,
        severity: Severity = "warning",
        source: Source | None = None,
        node: ast.AST | None = None,
        file: str | None = None,
        line: int | None = None,
        incomplete: bool = False,
    ) -> None:
        """Record something the caller should know; ``incomplete`` also ends ``complete``."""
        where = source.rel if source is not None else file
        at = (
            source.range_of(node).to_dict()
            if source is not None and node is not None
            else {
                "start": {"line": line, "character": 0},
                "end": {"line": line, "character": 0},
            }
            if line is not None
            else None
        )
        key = (code, where or "", getattr(node, "lineno", line or 0), message)
        if key not in self._seen_diagnostics:
            self._seen_diagnostics.add(key)
            self.diagnostics.append(Diagnostic(code, message, severity, where, at))
        if incomplete:
            self.complete = False

    # -- classes --------------------------------------------------------------------------------

    def build_classes(self) -> None:
        """Index every class, what its own body binds, and its method resolution order."""
        for info in self.ws.classes:
            cls = Cls(
                info=info,
                id=f"{info.source.rel}::{info.qualname}",
                is_page=self.index.is_page(info),
                top_level=info.parent_qualname is None,
            )
            self.classes[id(info)] = cls
            if cls.top_level:
                self.live[cls.id] = cls  # a class defined twice: the later one is the live one
        for cls in self.classes.values():
            self._collect_members(cls)
        for cls in self.classes.values():
            order, unresolved, consistent = self.index.linearize(cls.info)
            cls.mro = [self.classes[id(item)] for item in order if id(item) in self.classes]
            if not cls.is_page:
                continue
            if not consistent:
                self.diagnose(
                    "inconsistent-bases",
                    f"The base classes of {cls.info.qualname} cannot be ordered; "
                    "the members found may differ from what Python uses.",
                    source=cls.info.source,
                    node=cls.info.node,
                    incomplete=True,
                )
            for base in unresolved:
                self.diagnose(
                    "unresolved-base",
                    f"The base class {base} of {cls.info.qualname} is not in the project, "
                    "so what it declares is not listed.",
                    source=cls.info.source,
                    node=cls.info.node,
                    incomplete=True,
                )

    def _collect_members(self, cls: Cls) -> None:
        info = cls.info
        entries = {entry.name: entry for entry in element_entries(info, self.index)}
        mounts = self.index.mount_decls(info)

        def bind(member: Member) -> None:
            cls.own[member.name] = member

        def other(name: str) -> None:
            bind(Member("other", name, cls))

        def conditional(statement: ast.stmt) -> None:
            names: list[str] = []
            has_call = False
            for node in walk(statement):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    names.append(node.id)
                elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    names.append(node.name)
                elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    has_call = True
            for name in names:
                other(name)
            if has_call and cls.is_page:
                self.diagnose(
                    "conditional-member",
                    f"{info.qualname} declares members inside a condition or loop; "
                    "they are not listed.",
                    source=info.source,
                    node=statement,
                    incomplete=True,
                )

        for statement in info.node.body:
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                kind: MemberKind = "other" if _is_property_like(statement) else "method"
                bind(Member(kind, statement.name, cls, function=statement))
            elif isinstance(statement, ast.ClassDef):
                other(statement.name)
            elif isinstance(statement, ast.Import | ast.ImportFrom):
                for alias in statement.names:
                    other((alias.asname or alias.name).split(".")[0])
            elif isinstance(statement, ast.Assign | ast.AnnAssign):
                name, value = assigned_name(statement)
                if name is None or value is None:
                    if isinstance(statement, ast.Assign):
                        for target in statement.targets:
                            for node in walk(target):
                                if isinstance(node, ast.Name):
                                    other(node.id)
                        if cls.is_page and isinstance(statement.value, ast.Call):
                            self.diagnose(
                                "unsupported-member",
                                f"A declaration in {info.qualname} assigns several names at "
                                "once; it is not listed.",
                                source=info.source,
                                node=statement,
                                incomplete=True,
                            )
                    continue
                declared = info.elements.get(name)
                if (
                    isinstance(value, ast.Call)
                    and declared is not None
                    and declared[1] is value
                    and name in entries
                ):
                    entry = entries[name]
                    if entry.dynamic:
                        known = _known_positional(value, window=entry.kind == "window")
                        if entry.kind == "window" and known:
                            known = {"window": known}
                        if known:
                            entry = replace(entry, locator={**known, **entry.locator})
                    bind(Member(_member_kind(entry.kind), name, cls, entry=entry, call=value))
                elif isinstance(value, ast.Call) and name in mounts and mounts[name].call is value:
                    bind(Member("mount", name, cls, mount=mounts[name]))
                    self._check_mount(cls, mounts[name])
                else:
                    other(name)
            elif isinstance(statement, ast.If | ast.Try | ast.For | ast.While | ast.With):
                conditional(statement)

    def _check_mount(self, cls: Cls, decl: MountDecl) -> None:
        source = cls.info.source
        if decl.problems:
            self.diagnose(
                "mount-arguments",
                f"The mount {cls.info.qualname}.{decl.name} passes {', '.join(decl.problems)}, "
                "which are not read; only root= and window= are.",
                source=source,
                node=decl.call,
            )
        for keyword, override in (("root", decl.entry.root), ("window", decl.entry.window)):
            if override is not None and override.dynamic:
                self.diagnose(
                    "dynamic-locator",
                    f"Part of the {keyword}= of {cls.info.qualname}.{decl.name} is not a literal "
                    "and was not read.",
                    severity="info",
                    source=source,
                    node=decl.call,
                )

    def effective_members(self, cls: Cls) -> dict[str, Member]:
        """The last binding of every name along the MRO, as the runtime sees ``vars(klass)``."""
        if cls.effective is None:
            found: dict[str, Member] = {}
            for klass in reversed(cls.mro):
                found.update(klass.own)
            cls.effective = found
        return cls.effective

    def subclasses(self, cls: Cls) -> list[Cls]:
        """Every project class that derives from ``cls``."""
        if self._subclasses is None:
            grouped: dict[int, list[Cls]] = {}
            for item in self.classes.values():
                for ancestor in item.mro[1:]:
                    grouped.setdefault(id(ancestor), []).append(item)
            self._subclasses = grouped
        return self._subclasses.get(id(cls), [])

    def page_class(self, source: Source, expression: ast.expr) -> Cls | None:
        """The page class an expression names in ``source``, through its imports."""
        if not isinstance(expression, ast.Name | ast.Attribute):
            return None
        info = self.index.resolve_in(source, expression)
        if info is None:
            return None
        cls = self.classes.get(id(info))
        return cls if cls is not None and cls.is_page else None

    # -- definitions ----------------------------------------------------------------------------

    def source_ref(
        self, source: Source, range_: Range, name_range: Range | None = None
    ) -> SourceRef:
        """A reference to ``range_`` in ``source``."""
        return SourceRef(source.rel, range_, name_range)

    def define_all(self, classes: list[Cls]) -> None:
        """Register every element and window declared in ``classes``."""
        for cls in classes:
            for member in cls.own.values():
                entry = member.entry
                if entry is None or member.kind not in _ELEMENT_KINDS:
                    continue
                self.definitions[entry.id] = Definition(
                    id=entry.id,
                    owner_id=cls.id,
                    name=entry.name,
                    kind=_element_kind(entry.kind),
                    element_type=entry.element_type,
                    locator=entry.locator,
                    dynamic=entry.dynamic,
                    source=self.source_ref(cls.info.source, entry.range, entry.name_range),
                    dynamic_properties=_dynamic_properties(member.call) if entry.dynamic else (),
                )
                if entry.dynamic:
                    self.diagnose(
                        "dynamic-locator",
                        f"Part of the locator of {entry.qualname} is not a literal and was not "
                        "read.",
                        severity="info",
                        source=cls.info.source,
                        node=cls.info.node,
                    )

    def mount_root_id(self, mount: Member) -> str:
        """The definition id of the root a mount supplies where its component declares none."""
        return f"{mount.owner.id}.{mount.name}.root"

    def define_mount_root(self, mount: Member) -> str:
        """Register the root a mount's ``root=`` supplies (the component declares no root)."""
        assert mount.mount is not None
        override = mount.mount.entry.root
        assert override is not None
        owner = mount.owner
        definition_id = self.mount_root_id(mount)
        if definition_id not in self.definitions:
            self.definitions[definition_id] = Definition(
                id=definition_id,
                owner_id=owner.id,
                name=f"{mount.name}.root",
                kind="element",
                element_type=override.element_type,
                locator=override.locator,
                dynamic=override.dynamic,
                source=self.source_ref(owner.info.source, override.range),
            )
            if override.dynamic:
                self.diagnose(
                    "dynamic-locator",
                    f"Part of the root that {owner.info.qualname}.{mount.name} supplies is not a "
                    "literal and was not read.",
                    severity="info",
                    source=owner.info.source,
                    node=mount.mount.call,
                )
        return definition_id

    # -- scopes ---------------------------------------------------------------------------------

    def _root_of(self, frame: _Frame) -> _RootInfo | None:
        if frame.root_known:
            return frame.root
        frame.root_known = True
        class_root = self.effective_members(frame.cls).get("root")
        if class_root is not None and class_root.kind != "element":
            class_root = None
        override = frame.mount.mount.entry.root if frame.mount and frame.mount.mount else None
        if override is not None:
            assert frame.mount is not None
            frame.root = _RootInfo(
                override.locator,
                class_root.entry.id if class_root and class_root.entry else None,
                self.source_ref(frame.mount.owner.info.source, override.range),
                override.root_window,
                override.dynamic,
            )
        elif (
            frame.mount is not None
            and frame.mount.mount is not None
            and any(p in {"**kwargs", "positional arguments"} for p in frame.mount.mount.problems)
        ):
            mount = frame.mount
            assert mount.mount is not None
            frame.root = _RootInfo(
                {},
                class_root.entry.id if class_root and class_root.entry else None,
                self.source_ref(
                    mount.owner.info.source, mount.owner.info.source.range_of(mount.mount.call)
                ),
                None,
                True,
            )
        elif class_root is not None and class_root.entry is not None:
            frame.root = _RootInfo(
                class_root.entry.locator,
                class_root.entry.id,
                None,
                _declared_window(class_root),
                class_root.entry.dynamic,
            )
        return frame.root

    def _root_step(self, frame: _Frame) -> _Step | None:
        root = self._root_of(frame)
        if root is None:
            return None
        return _Step(
            ScopeStep("root", root.locator, root.declared_by, root.override, frame.path),
            root.dynamic,
        )

    def _window_step(self, frame: _Frame) -> _Step | None:
        """The window ``frame``'s elements are searched in, as ``model._scope`` decides: the
        mount's ``window=``, else the root's, else the class's, else the mounting parent's."""
        if frame.window_known:
            return frame.window
        step: _Step | None = None
        current: _Frame | None = frame
        while current is not None and step is None:
            step = self._own_window(current)
            current = current.parent
        frame.window, frame.window_known = step, True
        return step

    def _own_window(self, frame: _Frame) -> _Step | None:
        class_window = self.effective_members(frame.cls).get("window")
        if class_window is not None and (
            class_window.kind != "window" or class_window.entry is None
        ):
            class_window = None
        declared = class_window.entry.id if class_window and class_window.entry else None
        mount = frame.mount
        if mount is not None and mount.mount is not None and mount.mount.entry.window is not None:
            override = mount.mount.entry.window
            return _Step(
                ScopeStep(
                    "window",
                    override.locator,
                    declared,
                    self.source_ref(mount.owner.info.source, override.range),
                    frame.path,
                ),
                override.dynamic,
            )
        if (
            mount is not None
            and mount.mount is not None
            and any(p in {"**kwargs", "positional arguments"} for p in mount.mount.problems)
        ):
            return _Step(
                ScopeStep(
                    "window",
                    {},
                    declared,
                    self.source_ref(
                        mount.owner.info.source, mount.owner.info.source.range_of(mount.mount.call)
                    ),
                    frame.path,
                ),
                True,
            )
        root = self._root_of(frame)
        if root is not None and root.window is not None:
            return _Step(
                ScopeStep(
                    "window",
                    {"window": root.window} if root.window else {},
                    root.declared_by,
                    root.override,
                    frame.path,
                ),
                root.dynamic,
            )
        if class_window is not None and class_window.entry is not None:
            return _Step(
                ScopeStep(
                    "window", class_window.entry.locator, class_window.entry.id, None, frame.path
                ),
                class_window.entry.dynamic,
            )
        return None

    # -- walking --------------------------------------------------------------------------------

    def _spend(self, page: Cls) -> bool:
        """Count one produced path; ``False`` once the page's or the project's budget is used up."""
        if self.page_left > 0 and self.paths_used < self.total_budget:
            self.page_left -= 1
            self.paths_used += 1
            return True
        self.page_stopped = True
        if self.paths_used >= self.total_budget:
            self.truncated = Truncation("path-budget", self.total_budget)
            self.diagnose(
                "path-budget",
                f"Stopped after {self.total_budget} paths in the project; the inventory lists "
                "only what was reached before that.",
                incomplete=True,
            )
        else:
            self.truncated = self.truncated or Truncation("path-budget", self.path_budget)
            self.diagnose(
                "path-budget",
                f"{page.info.qualname} has more than {self.path_budget} paths; the rest of them "
                "are not listed.",
                source=page.info.source,
                node=page.info.node,
                incomplete=True,
            )
        return False

    def walk(self, root: Cls, bindings: list[Binding], intents: list[IntentBinding]) -> None:
        """Every accessible path from ``root`` to an element, window or public method."""
        self.page_left = self.path_budget
        self.page_stopped = False
        frame = _Frame(root, "", None, None, (root.id,))
        self._expand(frame, root, (root,), bindings, intents)

    def _expand(
        self,
        frame: _Frame,
        page: Cls,
        active: tuple[Cls, ...],
        bindings: list[Binding],
        intents: list[IntentBinding],
    ) -> None:
        prefix = frame.path + "." if frame.path else ""
        members = self.effective_members(frame.cls)
        override = frame.mount.mount.entry.root if frame.mount and frame.mount.mount else None
        class_root = members.get("root")
        if override is not None and (class_root is None or class_root.kind != "element"):
            self._emit_mount_root(frame, page, bindings)
        for name, member in members.items():
            if self.page_stopped:
                return
            if member.kind in _ELEMENT_KINDS and member.entry is not None:
                self._emit_element(frame, page, prefix + name, member, bindings)
            elif member.kind == "method" and not name.startswith("_"):
                self._emit_intent(frame, page, prefix + name, member, intents)
            elif member.kind == "mount" and member.mount is not None:
                child = self.classes.get(id(member.mount.child))
                if child is None:
                    continue
                if child in active:
                    self.diagnose(
                        "cyclic-composition",
                        f"{member.owner.info.qualname}.{name} mounts {child.info.qualname}, "
                        "which is already on the path; the cycle is not followed.",
                        source=member.owner.info.source,
                        node=member.mount.call,
                    )
                    continue
                child_frame = _Frame(child, prefix + name, member, frame, (*frame.via, child.id))
                self._expand(child_frame, page, (*active, child), bindings, intents)

    @staticmethod
    def _via(frame: _Frame, owner: Cls) -> tuple[str, ...]:
        return frame.via if frame.via[-1] == owner.id else (*frame.via, owner.id)

    @staticmethod
    def _target(page: Cls, path: str) -> str:
        return f"{page.info.source.rel}::{page.info.qualname}.{path}"

    def _emit_mount_root(self, frame: _Frame, page: Cls, bindings: list[Binding]) -> None:
        assert frame.mount is not None
        if not self._spend(page):
            return
        definition_id = self.define_mount_root(frame.mount)
        definition = self.definitions[definition_id]
        root = self._root_of(frame)
        root_step = self._root_step(frame)
        assert root is not None and root_step is not None
        window = (
            _Step(
                ScopeStep(
                    "window",
                    {"window": root.window} if root.window else {},
                    root.declared_by,
                    root.override,
                    frame.path,
                ),
                root.dynamic,
            )
            if root.window is not None
            else self._window_step(frame)
        )
        path = f"{frame.path}.root"
        bindings.append(
            Binding(
                page_id=page.id,
                path=path,
                target=self._target(page, path),
                definition_id=definition_id,
                kind="element",
                element_type=definition.element_type,
                window=window.step if window else None,
                scopes=(root_step.step,),
                locator=definition.locator,
                origin="override",
                via=frame.via,
                dynamic=root.dynamic or bool(window and window.dynamic),
            )
        )

    def _emit_element(
        self, frame: _Frame, page: Cls, path: str, member: Member, bindings: list[Binding]
    ) -> None:
        entry = member.entry
        assert entry is not None
        if not self._spend(page):
            return
        mount = frame.mount.mount if frame.mount else None
        is_root = member.name == "root" and member.kind == "element"
        root_override = mount.entry.root if mount else None
        window_override = mount.entry.window if mount else None
        kind = _element_kind(member.kind)
        locator: Mapping[str, Any] = entry.locator
        dynamic = entry.dynamic
        origin: Literal["declared", "inherited", "mounted", "override"]
        if frame.path:
            origin = "mounted"
        else:
            origin = "declared" if member.owner is frame.cls else "inherited"
        class_window = self.effective_members(frame.cls).get("window")
        if is_root and root_override is not None:
            locator, dynamic, origin = root_override.locator, root_override.dynamic, "override"
        elif kind == "window" and window_override is not None and class_window is member:
            locator, dynamic, origin = window_override.locator, window_override.dynamic, "override"
        window: _Step | None
        scopes: tuple[ScopeStep, ...]
        root_info = self._root_of(frame) if is_root else None
        own_window = _declared_window(member) if not is_root and kind != "window" else None
        if root_info is not None and root_info.window is not None:
            # A root that writes its own ``window=`` is searched there, whatever the mount says.
            window = _Step(
                ScopeStep(
                    "window",
                    {"window": root_info.window} if root_info.window else {},
                    root_info.declared_by,
                    root_info.override,
                    frame.path,
                ),
                root_info.dynamic,
            )
            root_step = self._root_step(frame)
            scopes = (root_step.step,) if root_step is not None else ()
        elif own_window is not None:
            declared_by = entry.id
            if entry.window_name is not None:
                named = self.effective_members(frame.cls).get(entry.window_name)
                if named is not None and named.kind == "window" and named.entry is not None:
                    declared_by = named.entry.id
            window = _Step(
                ScopeStep(
                    "window",
                    {"window": own_window} if own_window else {},
                    declared_by,
                    None,
                    frame.path,
                ),
                entry.dynamic,
            )
            scopes = ()
        else:
            window = self._window_step(frame)
            root_step = self._root_step(frame) if kind != "window" else None
            scopes = (root_step.step,) if root_step is not None else ()
            dynamic = dynamic or bool(root_step and root_step.dynamic)
        dynamic = dynamic or bool(window and window.dynamic)
        # A nested component still depends on every enclosing root.
        parent = frame.parent
        while parent is not None and own_window is None:
            parent_root = self._root_step(parent)
            dynamic = dynamic or bool(parent_root and parent_root.dynamic)
            parent = parent.parent
        bindings.append(
            Binding(
                page_id=page.id,
                path=path,
                target=self._target(page, path),
                definition_id=entry.id,
                kind=kind,
                element_type=entry.element_type,
                window=window.step if window else None,
                scopes=scopes,
                locator=locator,
                origin=origin,
                via=self._via(frame, member.owner),
                dynamic=dynamic,
            )
        )

    def intent_for(self, member: Member) -> Intent | None:
        """The intent a public method declares (registered on first use)."""
        function = member.function
        if function is None or member.kind != "method" or member.name.startswith("_"):
            return None
        intent_id = f"{member.owner.id}.{member.name}"
        found = self.intents.get(intent_id)
        if found is not None:
            return found
        source = member.owner.info.source
        decorators = _decorator_names(function)
        overrides: str | None = None
        for later in member.owner.mro[1:]:
            earlier = later.own.get(member.name)
            if earlier is not None:
                if earlier.kind == "method":
                    overrides = f"{later.id}.{member.name}"
                break
        intent = Intent(
            id=intent_id,
            owner_id=member.owner.id,
            name=member.name,
            parameters=parameters_of(function, skip_first="staticmethod" not in decorators),
            returns=source_text(function.returns) if function.returns is not None else None,
            summary=first_line(ast.get_docstring(function)),
            source=self.source_ref(source, source.range_of(function), source.name_range(function)),
            is_async=isinstance(function, ast.AsyncFunctionDef),
            decorators=decorators,
            overrides=overrides,
        )
        self.intents[intent_id] = intent
        return intent

    def _emit_intent(
        self, frame: _Frame, page: Cls, path: str, member: Member, intents: list[IntentBinding]
    ) -> None:
        intent = self.intent_for(member)
        if intent is None or not self._spend(page):
            return
        origin: Literal["declared", "inherited", "mounted", "overridden"]
        if frame.path:
            origin = "mounted"
        elif member.owner is not frame.cls:
            origin = "inherited"
        else:
            origin = "overridden" if intent.overrides is not None else "declared"
        intents.append(IntentBinding(page.id, path, self._target(page, path), intent.id, origin))

    # -- pages ----------------------------------------------------------------------------------

    def mounts_of(self, cls: Cls) -> tuple[Mount, ...]:
        """The components ``cls`` mounts, its bases' included, by name."""
        found: list[Mount] = []
        for name, member in self.effective_members(cls).items():
            decl = member.mount
            if member.kind != "mount" or decl is None:
                continue
            child = self.classes.get(id(decl.child))
            if child is None:
                continue
            source = member.owner.info.source
            entry = decl.entry
            found.append(
                Mount(
                    name=name,
                    component_id=child.id,
                    declared_by=member.owner.id,
                    source=self.source_ref(source, entry.range, entry.name_range),
                    root_override=(
                        self.source_ref(source, entry.root.range) if entry.root else None
                    ),
                    window_override=(
                        self.source_ref(source, entry.window.range) if entry.window else None
                    ),
                    dynamic=bool(decl.problems)
                    or bool(entry.root and entry.root.dynamic)
                    or bool(entry.window and entry.window.dynamic),
                )
            )
        return tuple(found)

    def page_info(self, cls: Cls, *, component: bool) -> PageInfo:
        """The page record of a page or component class."""
        info = cls.info
        source = info.source
        return PageInfo(
            id=cls.id,
            file=source.rel,
            name=info.name,
            qualname=info.qualname,
            bases=info.bases,
            is_component=component,
            summary=first_line(ast.get_docstring(info.node)),
            source=self.source_ref(
                source, source.range_of(info.node), source.name_range(info.node)
            ),
            mro=tuple(item.id for item in cls.mro),
            mounts=self.mounts_of(cls),
        )


def _sorted_diagnostics(items: list[Diagnostic]) -> tuple[Diagnostic, ...]:
    def key(item: Diagnostic) -> tuple[str, int, int, str, str]:
        line = column = 0
        if item.range is not None:
            start = item.range.get("start", {})
            line, column = int(start.get("line", 0)), int(start.get("character", 0))
        return (item.file or "", line, column, item.code, item.message)

    return tuple(sorted(items, key=key))


@collector_paused()
def build_inventory(
    root: Path,
    *,
    overrides: Mapping[Path, str] | None = None,
    path_budget: int = DEFAULT_PATH_BUDGET,
) -> Inventory:
    """Read the project under ``root`` and list what its page objects offer.

    Pure ``ast`` analysis: no project module is imported and no decorator, default value,
    computed property or factory is executed, so it is safe on untrusted code and needs no
    application. ``overrides`` maps absolute paths to unsaved editor contents. ``path_budget``
    caps how many paths one page lists (and, times a tenth of the pages, how many the project
    does); when it is hit the result is incomplete and says so in ``truncated`` and the
    diagnostics.

    The result never claims what it did not see: a file that does not parse, a base class that
    is not in the project or a budget leaves ``complete`` false and adds a diagnostic, while
    everything else is still listed. Collections are sorted by file, qualified name and path.
    """
    from wintestkit.inventory.links import link_project

    root = root.resolve()
    contents = {path.resolve(): text for path, text in (overrides or {}).items()}
    workspace = load_workspace(root, contents)
    from wintestkit.inventory.constants import resolve_locator_constants

    resolve_locator_constants(workspace)
    builder = Builder(workspace, path_budget)
    for source in workspace.sources:
        if source.error is not None:
            builder.diagnose(
                "parse-error",
                f"{source.rel} could not be read ({source.error.message}); "
                "its pages and flows are not listed.",
                severity="error",
                file=source.rel,
                line=source.error.line,
                incomplete=True,
            )
    builder.build_classes()

    # The runtime's pages: module-level classes that no page class mounts.
    top_pages = [cls for cls in builder.live.values() if cls.is_page]
    mounted: set[int] = set()
    for cls in top_pages:
        for member in builder.effective_members(cls).values():
            if member.kind == "mount" and member.mount is not None:
                mounted.add(id(member.mount.child))
    pages_by_id = sorted(top_pages, key=lambda c: (c.info.source.rel, c.info.qualname))
    builder.total_budget = path_budget * max(1, len(pages_by_id) // _PAGES_PER_BUDGET)

    relevant: dict[int, Cls] = {}
    for cls in pages_by_id:
        for item in cls.mro:
            relevant.setdefault(id(item), item)
    builder.define_all(list(relevant.values()))

    page_infos: dict[str, PageInfo] = {}
    bindings: list[Binding] = []
    intent_bindings: list[IntentBinding] = []
    component_bindings: list[Binding] = []
    component_intents: list[IntentBinding] = []
    for cls in pages_by_id:
        is_component = id(cls.info) in mounted
        page_infos[cls.id] = builder.page_info(cls, component=is_component)
        if is_component:
            builder.walk(cls, component_bindings, component_intents)
        else:
            builder.walk(cls, bindings, intent_bindings)
    for cls in relevant.values():  # intents of mixins and shadowed methods stay known
        for member in cls.own.values():
            builder.intent_for(member)

    flows: list[FlowInfo] = []
    for source in workspace.parsed:
        entries = {entry.name: entry for entry in flow_entries(source, workspace.index)}
        if "flows" not in Path(source.rel).parts[:-1] or source.tree is None:
            continue
        for node in source.tree.body:
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            entry = entries.get(node.name)
            if entry is None:
                continue
            flows.append(
                FlowInfo(
                    id=entry.id,
                    name=node.name,
                    file=source.rel,
                    parameters=parameters_of(node),
                    start_page=entry.start_page,
                    summary=first_line(ast.get_docstring(node)),
                    runnable=entry.runnable,
                    source=builder.source_ref(source, entry.range, entry.name_range),
                )
            )
    linked = link_project(
        builder,
        list(relevant.values()),
        [*bindings, *component_bindings],
        [*intent_bindings, *component_intents],
    )

    def binding_key(item: Binding | IntentBinding) -> tuple[str, str, str]:
        file, _, qualname = item.page_id.partition("::")
        return (file, qualname, item.path)

    def definition_key(item: Definition) -> tuple[str, int, int, str]:
        start = item.source.range.start
        return (item.source.file, start.line, start.character, item.id)

    def intent_key(item: Intent) -> tuple[str, int, int, str]:
        start = item.source.range.start
        return (item.source.file, start.line, start.character, item.id)

    return Inventory(
        root=root,
        pages=page_infos,
        definitions={d.id: d for d in sorted(builder.definitions.values(), key=definition_key)},
        bindings=tuple(sorted(bindings, key=binding_key)),
        intents={i.id: i for i in sorted(builder.intents.values(), key=intent_key)},
        intent_bindings=tuple(sorted(intent_bindings, key=binding_key)),
        flows=tuple(sorted(flows, key=lambda f: (f.file, f.source.range.start.line, f.id))),
        references=linked.references,
        diagnostics=_sorted_diagnostics(builder.diagnostics),
        complete=builder.complete,
        component_bindings=tuple(sorted(component_bindings, key=binding_key)),
        component_intent_bindings=tuple(sorted(component_intents, key=binding_key)),
        truncated=builder.truncated,
        revision=source_revision(root, contents),
        tests=linked.tests,
        interactions=linked.interactions,
        inline_selectors=linked.inline_selectors,
        unknowns=linked.unknowns,
    )
