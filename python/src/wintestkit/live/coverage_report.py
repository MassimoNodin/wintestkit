"""Coverage of the controls on screen: which of them the project's definitions already reach.

One service for ``wtk coverage`` and long-running sessions. It takes one bounded inspection of the
selected window or windows (:mod:`wintestkit.live.inspection`), optionally narrows it to a page or
to the subtree of a reference, and puts every control it read into exactly one category, using the
same fresh definition resolution as the editor's ``inspect.coverage``:

``covered``
    at least one definition resolves to exactly this control. A declaration reached by several
    paths counts once; its paths are listed under it.
``candidate-only``
    partial or static evidence only: an ambiguous definition that includes the control, one that
    matches it but declares another type, or one only the offline inventory can read.
``no-verified-match``
    the definitions that fit the control were evaluated and none resolved to it.
``pending``
    the time budget ended before every fitting definition was resolved.
``unresolved``
    a fitting definition could not be evaluated (broken root or window, error, page that does
    not load).
``unavailable``
    the control could not be read, or a provider a fitting definition needs is missing.

Every count is about the controls read in this run. Controls beyond a traversal budget, items a
virtualized list has not created and windows the backend cannot read are reported apart and are
never counted as uncovered.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from heapq import merge
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from wintestkit import runtime
from wintestkit.backends.element import WpfElement
from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS, CandidateMatch, Coverage, Evaluation
from wintestkit.engine.diagnose import quiet_diagnostics
from wintestkit.engine.locator import match_value
from wintestkit.engine.resolve import resolve_window
from wintestkit.envelope import Diagnostic, Truncation, document
from wintestkit.errors import AmbiguousElementError, LocatorError, UIAError, WtkError
from wintestkit.live.inspection import (
    COORDINATES,
    DEFAULT_MAX_NODES,
    MAX_NODES_CEILING,
    Entry,
    InspectedNode,
    InspectionResult,
    TraversalStats,
    UiaAdapter,
    WindowReport,
    WindowSelectionError,
    WpfAdapter,
    inspect_windows,
    select_windows,
)
from wintestkit.live.lookup import project_path
from wintestkit.live.nodes import Backend, Matcher, matcher_text
from wintestkit.live.refs import TargetRef
from wintestkit.live.targets import resolve_ref
from wintestkit.model import BoundWindow, PageObject, scope_window

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.inventory import Binding, Inventory
    from wintestkit.targets import Target
    from wintestkit.uia.element import ElementInfo

log = logging.getLogger("wintestkit.coverage")

Category = Literal[
    "covered", "candidate-only", "no-verified-match", "pending", "unresolved", "unavailable"
]
#: Every category, in the order summaries list them.
CATEGORIES: tuple[Category, ...] = (
    "covered",
    "candidate-only",
    "no-verified-match",
    "pending",
    "unresolved",
    "unavailable",
)
#: Depth walked by default: deeper than a plain inspection, because unread controls are not counted.
DEFAULT_COVERAGE_DEPTH = 50
#: Controls that Windows and the scroll bars add to every window, with everything below them.
_FRAME_TYPES = frozenset({"TitleBar", "ScrollBar"})
#: Bindings listed under one definition of a control (``pathCount`` stays exact).
MAX_PATHS_LISTED = 10
#: Definitions listed as the reason a control is not covered.
MAX_RELATED = 5
#: Time spent asking unread-looking leaves whether they are items a list has not created.
_VIRTUALIZED_SECONDS = 5.0
#: Properties that tie a definition to one control (a shared type or class does not).
_IDENTIFYING = frozenset({"automationId", "name"})


class CoverageScopeError(WtkError):
    """The window, page or reference to measure could not be found (``code`` says why)."""

    def __init__(self, code: str, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


@dataclass(frozen=True)
class CoverageNode:
    """One inspected control, its category and the definitions behind it."""

    node: InspectedNode
    category: Category
    definitions: tuple[dict[str, Any], ...] = ()
    #: Why it is not covered: the definitions that fit it and what happened to each.
    related: tuple[dict[str, Any], ...] = ()
    #: Every definition that could fit was evaluated.
    definitions_complete: bool = True

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.node.ref is not None:
            data["ref"] = self.node.ref
        data.update(self.node.view.to_dict())
        data["window"] = {"title": self.node.window.title, "handle": self.node.window.handle}
        data["category"] = self.category
        data["definitions"] = [dict(entry) for entry in self.definitions]
        data["definitionsComplete"] = self.definitions_complete
        if self.related:
            data["related"] = [dict(entry) for entry in self.related]
        return data


@dataclass(frozen=True)
class DrillDown:
    """The narrower subtree holding the most controls that are not covered."""

    ref: str
    control: str
    not_covered: int

    def to_dict(self) -> dict[str, Any]:
        return {"ref": self.ref, "control": self.control, "notCovered": self.not_covered}


@dataclass(frozen=True)
class CoverageReport:
    backend: Backend
    #: ``{"type": "windows" | "page" | "subtree", ...}``: what was measured.
    scope: Mapping[str, Any]
    nodes: tuple[CoverageNode, ...]
    windows: tuple[WindowReport, ...]
    #: The walk of the whole window or windows, before narrowing to a page or subtree.
    traversal: TraversalStats
    traversal_complete: bool
    #: Branches inside the scope that were not read: past the depth limit or not created yet.
    unexpanded: int
    #: Of those, the items a virtualized list has not created; they are not among ``nodes``.
    virtualized: int
    pending_definitions: int
    budget: float
    page_errors: tuple[dict[str, str], ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    truncation: Truncation | None = None
    #: A larger traversal limit that would read more: ``(option, value)``.
    raise_option: tuple[str, int] | None = None
    drill_down: DrillDown | None = None
    revision: str = ""
    ui_epoch: str = ""
    #: 0 unless no window could be inspected (see :attr:`InspectionResult.exit_code`).
    exit_code: int = 0
    notes: tuple[str, ...] = ()
    #: Title bar, scroll bar and template parts that no definition reaches; not among ``nodes``.
    left_out: int = 0

    @property
    def inspected(self) -> int:
        """The denominator: the controls read and classified."""
        return len(self.nodes)

    @property
    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = dict.fromkeys(CATEGORIES, 0)
        for item in self.nodes:
            counts[item.category] += 1
        return counts

    @property
    def classification_complete(self) -> bool:
        """Every definition that could fit an inspected control was evaluated."""
        return not self.page_errors and all(item.definitions_complete for item in self.nodes)

    @property
    def complete(self) -> bool:
        return (
            self.traversal_complete
            and self.classification_complete
            and not any(
                item.category in ("pending", "unresolved", "unavailable") for item in self.nodes
            )
        )

    @property
    def distinct_definitions(self) -> int:
        return len({entry["id"] for item in self.nodes for entry in item.definitions})

    @property
    def hidden(self) -> int:
        return sum(not item.node.view.visible for item in self.nodes)

    @property
    def peerless(self) -> int:
        return sum(item.node.view.peerless for item in self.nodes)

    def to_document(
        self,
        command: str = "coverage",
        *,
        limit: int | None = None,
        continuation: str | None = None,
    ) -> dict[str, Any]:
        """The agent document; ``limit`` caps the controls listed, never the counts."""
        listed = self.nodes if limit is None else self.nodes[:limit]
        truncation = self.truncation
        if truncation is None and len(listed) < len(self.nodes):
            truncation = Truncation("max-results", limit, len(self.nodes))
        extra: dict[str, Any] = {
            "backend": self.backend,
            "coordinates": COORDINATES,
            "scope": dict(self.scope),
            "windows": [item.to_dict() for item in self.windows],
            "denominator": {"inspectedControls": self.inspected},
            "counts": self.counts,
            "distinctDefinitions": self.distinct_definitions,
            "listed": len(listed),
            "hidden": self.hidden,
            "peerless": self.peerless,
            "leftOut": self.left_out,
            "notInspected": {
                "unexpanded": self.unexpanded,
                "virtualized": self.virtualized,
                "unreadable": self.traversal.unreadable,
                "otherProcesses": self.traversal.foreign,
                "windows": sum(item.status != "ok" for item in self.windows),
            },
            "traversal": self.traversal.to_dict(),
            "completeness": {
                "scope": "inspected-controls",
                "traversalComplete": self.traversal_complete,
                "classificationComplete": self.classification_complete,
                "pendingDefinitions": self.pending_definitions,
                "budgetSeconds": self.budget,
                "pageErrors": [dict(error) for error in self.page_errors],
                "revision": self.revision,
                "uiEpoch": self.ui_epoch,
                "notes": list(self.notes),
            },
        }
        if self.drill_down is not None:
            extra["drillDown"] = self.drill_down.to_dict()
        return document(
            command,
            results=[item.to_dict() for item in listed],
            complete=self.complete,
            diagnostics=self.diagnostics,
            truncated=truncation,
            continuation=continuation,
            **extra,
        )


# -- the service ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Selection:
    """The windows to walk and, when narrowed, the control whose subtree is measured."""

    windows: list[Any]
    scope: dict[str, Any]
    backend: Backend
    root: Any = None


def coverage_report(
    app: App,
    coverage: Coverage,
    *,
    window: Matcher | None = None,
    all_windows: bool = False,
    page: Target | None = None,
    ref: TargetRef | None = None,
    backend: Backend = "uia",
    inventory: Inventory | None = None,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_depth: int = DEFAULT_COVERAGE_DEPTH,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    everything: bool = False,
) -> CoverageReport:
    """Read the selected controls of ``app`` once and classify each of them.

    Without ``page`` or ``ref`` the main window is measured (``window`` picks another,
    ``all_windows`` takes every one). ``page`` is a page or component target; ``ref`` comes from
    an inspection and names its own backend. ``max_seconds`` bounds resolving definitions.
    The title bar, scroll bars and template parts (``PART_…``) are left out unless a definition
    reaches them or ``everything`` is set.
    This imports the project's pages. Raises :class:`CoverageScopeError` when the selection
    cannot be found.
    """
    with runtime.config_scope(coverage.cfg):
        selection = _select(
            app,
            coverage,
            window=window,
            all_windows=all_windows,
            page=page,
            ref=ref,
            backend=backend,
        )
        inspection = inspect_windows(
            app,
            selection.windows,
            backend=selection.backend,
            max_depth=max_depth,
            max_nodes=max_nodes,
            max_results=min(max_nodes, MAX_NODES_CEILING),
            with_patterns=False,
        )
        nodes, complete, unexpanded = _narrow(app, selection, inspection, ref)
        nodes, virtualized = _without_virtualized(nodes)
        queries, unreadable = _queries(selection, nodes)
        batch = coverage.evaluate_nodes(
            app, [query for query in queries if query is not None], max_seconds=max_seconds
        )
        root = coverage.cfg.root.resolve()
        found, blind = _static_evidence(inventory, coverage, batch.revision, batch.errors, root)
        static = _StaticIndex(found)
        evaluations = iter(batch.nodes)
        shared: dict[int, _Doubts] = {}  # by the tuple the nodes share
        classified: list[CoverageNode] = []
        pending: set[str] = set()
        for position, (node, query) in enumerate(zip(nodes, queries, strict=True)):
            if query is None:
                classified.append(
                    CoverageNode(
                        node,
                        "unavailable",
                        related=({"reason": unreadable[position]},),
                        definitions_complete=False,
                    )
                )
                continue
            evaluation = next(evaluations)
            doubts = shared.get(id(evaluation.common))
            if doubts is None:
                doubts = shared[id(evaluation.common)] = _doubts(evaluation.common, root)
                pending.update(doubts.pending)
            pending.update(
                str(item.match["id"]) for item in evaluation.candidates if item.reason == "pending"
            )
            classified.append(_classify(node, query[1], evaluation, doubts, static, blind, root))
    inspected = len(classified)
    if not everything:
        classified = _without_parts(classified)
    page_errors = tuple(
        {
            "file": project_path(error.get("file", ""), root),
            "message": error.get("message", "").split("\n", 1)[0][:200],
        }
        for error in batch.errors
    )
    return CoverageReport(
        backend=selection.backend,
        scope=selection.scope,
        nodes=tuple(classified),
        windows=inspection.windows,
        traversal=inspection.stats,
        traversal_complete=complete and virtualized == 0,
        unexpanded=unexpanded + virtualized,
        virtualized=virtualized,
        pending_definitions=len(pending),
        budget=max_seconds,
        page_errors=page_errors,
        diagnostics=_diagnostics(inspection, page_errors, len(pending), virtualized),
        truncation=None if complete else inspection.truncation,
        raise_option=None if complete else inspection.raise_option,
        drill_down=_drill_down(classified),
        revision=batch.revision,
        ui_epoch=batch.epoch,
        exit_code=inspection.exit_code,
        notes=_notes(selection.backend, page_errors),
        left_out=inspected - len(classified),
    )


# -- what to measure -----------------------------------------------------------------------------


def _select(
    app: App,
    coverage: Coverage,
    *,
    window: Matcher | None,
    all_windows: bool,
    page: Target | None,
    ref: TargetRef | None,
    backend: Backend,
) -> _Selection:
    if ref is not None:
        return _select_ref(app, ref, window)
    if page is not None:
        return _select_page(app, coverage, page, window, backend)
    try:
        windows = select_windows(app, window, all_windows=all_windows)
    except WindowSelectionError as exc:
        raise CoverageScopeError(exc.code, str(exc), 1) from exc
    scope: dict[str, Any] = {"type": "windows"}
    if window is not None:
        scope["window"] = matcher_text(window)
    if all_windows:
        scope["allWindows"] = True
    return _Selection(windows, scope, backend)


def _select_ref(app: App, ref: TargetRef, window: Matcher | None) -> _Selection:
    resolution = resolve_ref(app, ref, window=window)
    if resolution.node is None or not resolution.ok:
        exit_code = {"unavailable": 3, "partial": 1, "not-found": 1}.get(resolution.status, 2)
        message = f"{resolution.message} {resolution.recovery or ''}".strip()
        raise CoverageScopeError(resolution.status, message, exit_code)
    handle = resolution.node.window.handle
    top = [item for item in app.top_level_windows() if item.native_window_handle == handle]
    if not top:
        raise CoverageScopeError(
            "stale", "The window the reference was made in is gone. Inspect it again.", 2
        )
    scope = {"type": "subtree", "ref": ref.encode()}
    return _Selection(top[:1], scope, ref.backend, resolution.node.element)


def _page_object(app: App, coverage: Coverage, target: Target) -> tuple[PageObject, str]:
    """The page or mounted component ``target`` names, bound to ``app``."""
    loader = coverage.loader
    loader.refresh()
    classified = loader.classify(target)  # a TargetError says what does not exist
    if classified.page is None:
        raise CoverageScopeError("usage", "Name a page: FILE::Page.", 2)
    owner: PageObject = classified.page(app)
    for part in classified.attribute.split(".") if classified.attribute else ():
        child = getattr(owner, part, None)
        if not isinstance(child, PageObject):
            raise CoverageScopeError(
                "usage",
                f"{classified.target} names an element. Use a page or a component "
                "(FILE::Page or FILE::Page.component).",
                2,
            )
        owner = child
    return owner, classified.target


def _select_page(
    app: App, coverage: Coverage, target: Target, window: Matcher | None, backend: Backend
) -> _Selection:
    owner, shown = _page_object(app, coverage, target)
    try:
        with quiet_diagnostics():
            bound = owner.bound_at("root")
            root: Any = None
            if isinstance(bound, BoundWindow):
                top = bound.resolve_once()
            else:
                top = resolve_window(app, scope_window(owner))
                root = bound.resolve_once()
    except AmbiguousElementError as exc:
        raise CoverageScopeError(
            "ambiguous",
            f"The window or root of {shown} matches more than one control. "
            f"Check it with: wtk check {shown}",
            1,
        ) from exc
    except LocatorError as exc:
        raise CoverageScopeError(
            "not-found",
            f"The window or root of {shown} is not on screen. Open that page, or check it with: "
            f"wtk check {shown}",
            1,
        ) from exc
    title = str(top.name)
    if window is not None and not match_value(window, title):
        raise CoverageScopeError(
            "wrong-window",
            f'{shown} is in window "{title}", not in "{matcher_text(window)}".',
            2,
        )
    return _Selection([top], {"type": "page", "target": shown}, backend, root)


# -- narrowing the walk --------------------------------------------------------------------------


def _is_control(node: InspectedNode, root: Any) -> bool:
    element = node.element
    runtime_id = node.view.runtime_id
    try:
        if runtime_id and runtime_id == root.runtime_id:
            return True
        if isinstance(element, WpfElement):
            return bool(element.same_as(root))
        if isinstance(root, WpfElement):
            return bool(root.same_as(element))
        return not runtime_id and bool(element.same_as(root))
    except (WtkError, UIAError):
        return False


def _narrow(
    app: App, selection: _Selection, inspection: InspectionResult, ref: TargetRef | None
) -> tuple[list[InspectedNode], bool, int]:
    """The controls in scope, whether the scope was read in full and its unread branches."""
    nodes = list(inspection.nodes)
    stats = inspection.stats
    windows_read = all(item.status == "ok" for item in inspection.windows)
    if selection.root is None:
        return nodes, inspection.complete, stats.unexpanded
    start = next(
        (
            position
            for position, node in enumerate(nodes)
            if (
                TargetRef.decode(node.ref).path == ref.path
                if ref is not None and ref.backend == "wpf" and node.ref is not None
                else _is_control(node, selection.root)
            )
        ),
        None,
    )
    if start is None:
        if not windows_read:
            return [], False, 0
        if inspection.truncation is not None:
            raise CoverageScopeError(
                "partial",
                "The control was not reached before the search stopped at a limit. "
                "Raise --max-nodes or --depth.",
                1,
            )
        raise CoverageScopeError(
            "not-found",
            "The control is not in the window's control tree. It may be in a popup or another "
            "window.",
            1,
        )
    depth = nodes[start].view.depth
    end = start + 1
    while end < len(nodes) and nodes[end].view.depth > depth:
        end += 1
    scoped = nodes[start:end]
    adapter = WpfAdapter(app) if selection.backend == "wpf" else UiaAdapter()
    unexpanded = 0
    if stats.unexpanded:
        for node in scoped:
            if node.view.depth != stats.depth_limit:
                continue
            try:
                unexpanded += int(adapter.has_children(Entry(node.element, node.view.depth)))
            except (WtkError, UIAError):
                # A later read failed: do not claim that this branch was fully inspected.
                unexpanded += 1
    # A node after the subtree shows the walk left it before any budget stopped it.
    cut = any(budget != "max-depth" for budget in stats.exhausted)
    complete = windows_read and unexpanded == 0 and (not cut or end < len(nodes))
    return scoped, complete, unexpanded


def _without_virtualized(nodes: list[InspectedNode]) -> tuple[list[InspectedNode], int]:
    """Leave out the placeholders of items a virtualized list has not created."""
    deadline = time.monotonic() + _VIRTUALIZED_SECONDS
    adapter = UiaAdapter()
    kept: list[InspectedNode] = []
    for position, node in enumerate(nodes):
        view = node.view
        has_child = position + 1 < len(nodes) and nodes[position + 1].view.depth > view.depth
        empty = view.rect is None or view.rect.width <= 0 or view.rect.height <= 0
        if (
            view.backend == "uia"
            and empty
            and not has_child
            and time.monotonic() < deadline
            and "VirtualizedItem" in (adapter.patterns(Entry(node.element, view.depth)) or ())
        ):
            continue
        kept.append(node)
    return kept, len(nodes) - len(kept)


def _queries(
    selection: _Selection, nodes: list[InspectedNode]
) -> tuple[list[tuple[str, ElementInfo, Any] | None], dict[int, str]]:
    """``(runtime id, properties, control)`` of each node; ``None`` for one that cannot be read."""
    windows = {item.native_window_handle: item for item in selection.windows}
    queries: list[tuple[str, ElementInfo, Any] | None] = []
    unreadable: dict[int, str] = {}
    for position, node in enumerate(nodes):
        element = node.element
        runtime_id = node.view.runtime_id
        # The object tree's window node stands for the window that window definitions resolve to.
        if selection.backend == "wpf" and node.view.depth == 0:
            element = windows.get(node.window.handle, element)
            runtime_id = None
        try:
            info: ElementInfo = element.info()
            queries.append((runtime_id or str(element.runtime_id), info, element))
        except (WtkError, UIAError):
            queries.append(None)
            unreadable[position] = "unreadable"
    return queries, unreadable


def _is_part(node: InspectedNode) -> bool:
    view = node.view
    return (view.control_type or view.type_name) in _FRAME_TYPES or (
        view.automation_id or ""
    ).startswith("PART_")


def _without_parts(items: list[CoverageNode]) -> list[CoverageNode]:
    """Leave out what belongs to the window or to a control's template, not to the application.

    That is the title bar and every scroll bar with what is below them, and template parts. A
    part that a definition reaches stays, and so does everything when a part was asked for.
    """
    if items and _is_part(items[0].node):
        return items
    kept: list[CoverageNode] = []
    frame: int | None = None  # the depth of the title bar or scroll bar the walk is in
    for item in items:
        view = item.node.view
        if frame is not None and view.depth <= frame:
            frame = None
        if frame is None and (view.control_type or view.type_name) in _FRAME_TYPES:
            frame = view.depth
        reached = item.category in ("covered", "candidate-only")
        if reached or not (frame is not None or _is_part(item.node)):
            kept.append(item)
    return kept


# -- classifying ---------------------------------------------------------------------------------


def _definition_id(value: str, root: Path) -> str:
    file, separator, name = value.partition("::")
    if Path(file).is_absolute():
        file = project_path(file, root)
    return f"{file}{separator}{name}"


def _binding(binding: Mapping[str, Any], root: Path) -> dict[str, Any]:
    page_file = str(binding.get("pageId", "")).split("::", 1)[0]
    data: dict[str, Any] = {
        "target": f"{page_file}::{binding.get('path', '')}",
        "locator": binding.get("locator"),
    }
    if binding.get("window") is not None:
        data["window"] = binding["window"]
    for key in ("override", "windowOverride"):
        value: Any = binding.get(key)
        if isinstance(value, Mapping):
            override = dict(cast("Mapping[str, Any]", value))
            override["file"] = project_path(str(override["file"]), root)
            data[key] = override
    return data


def _definitions(matches: Sequence[Mapping[str, Any]], root: Path) -> tuple[dict[str, Any], ...]:
    """One entry per declaration, however many paths and scopes reach it."""
    merged: dict[str, dict[str, Any]] = {}
    for match in matches:
        identifier = _definition_id(str(match["id"]), root)
        entry = merged.get(identifier)
        if entry is None:
            entry = merged[identifier] = {
                "id": identifier,
                "qualname": match["qualname"],
                "kind": match["kind"],
                "file": project_path(str(match["file"]), root),
                "line": match["line"],
                "bindings": [],
                "pathCount": 0,
            }
            if "elementType" in match:
                entry["elementType"] = match["elementType"]
        entry["pathCount"] += match["pageCount"]
        listed: list[dict[str, Any]] = entry["bindings"]
        listed.extend(_binding(item, root) for item in match["bindings"])
    for entry in merged.values():
        ordered = sorted(entry["bindings"], key=lambda item: str(item["target"]))
        entry["bindings"] = ordered[:MAX_PATHS_LISTED]
    return tuple(sorted(merged.values(), key=lambda item: (item["file"], item["line"], item["id"])))


@dataclass(frozen=True)
class _Static:
    """A binding only the offline inventory can read."""

    binding: Binding
    entry: Mapping[str, Any]


def _static_evidence(
    inventory: Inventory | None,
    coverage: Coverage,
    revision: str,
    errors: Sequence[Mapping[str, str]],
    root: Path,
) -> tuple[list[_Static], bool]:
    """The bindings the runtime could not index and whether a failed page is unknown to both."""
    if inventory is None or (inventory.revision and revision and inventory.revision != revision):
        return [], bool(errors)
    read = {page.file for page in inventory.pages.values()}
    blind = any(project_path(error.get("file", ""), root) not in read for error in errors)
    known = coverage.known_paths()
    found: list[_Static] = []
    for binding in inventory.bindings:
        if (binding.page_id, binding.path) in known:
            continue
        entry: dict[str, Any] = {
            "id": binding.definition_id,
            "reason": "dynamic" if binding.dynamic else "not-loaded",
            "source": "inventory",
            "paths": [binding.target],
        }
        definition = inventory.definitions.get(binding.definition_id)
        if definition is not None:
            entry["file"] = definition.source.file
            entry["line"] = definition.source.range.start.line + 1
        found.append(_Static(binding, entry))
    return found, blind


def _static_fits(binding: Binding, info: ElementInfo) -> bool:
    """Whether the literal locator names this control by id or name and nothing rules it out."""
    window = info.control_type == "Window"
    if binding.kind == "window" and not window:
        return False
    inner: Any = binding.locator.get("window")
    source = cast(
        "Mapping[str, Any]", inner if window and isinstance(inner, Mapping) else binding.locator
    )
    identified = False
    for key, actual in (
        ("automationId", info.automation_id),
        ("title" if window else "name", info.name),
        ("className", info.class_name),
        ("controlType", info.control_type),
    ):
        want: Any = source.get(key)
        if isinstance(want, str):
            if want != actual:
                return False
        elif isinstance(want, Mapping) and "regex" in want:
            pattern = cast("Mapping[str, Any]", want)
            letters = str(pattern.get("flags", ""))
            flags = sum(
                bit
                for letter, bit in (("i", re.I), ("m", re.M), ("s", re.S), ("x", re.X))
                if letter in letters
            )
            try:
                if re.search(str(pattern["regex"]), actual, flags) is None:
                    return False
            except re.error:
                continue
        else:
            continue
        identified = identified or key in ("automationId", "name", "title")
    return identified


def _identifiers(window: bool) -> tuple[str, str]:
    """The keys of a locator that name one control: its id and its name."""
    return "automationId", "title" if window else "name"


class _StaticIndex:
    """The offline bindings by the literal id or name they need (only those can name a control)."""

    def __init__(self, items: Sequence[_Static]) -> None:
        self._items = items
        self._literal: dict[tuple[Any, ...], list[int]] = {}
        self._patterns: dict[bool, list[int]] = {True: [], False: []}
        for position, item in enumerate(items):
            locator = item.binding.locator
            for window in (True, False):
                inner: Any = locator.get("window")
                source = cast(
                    "Mapping[str, Any]", inner if window and isinstance(inner, Mapping) else locator
                )
                wanted = [(key, source.get(key)) for key in _identifiers(window)]
                literal = next((one for one in wanted if isinstance(one[1], str)), None)
                if literal is not None:
                    self._literal.setdefault((window, *literal), []).append(position)
                elif any(value is not None for _, value in wanted):
                    self._patterns[window].append(position)

    def fitting(self, info: ElementInfo) -> list[_Static]:
        window = info.control_type == "Window"
        near = list(self._patterns[window])
        for key, value in zip(_identifiers(window), (info.automation_id, info.name), strict=True):
            near += self._literal.get((window, key, value), ())
        items = (self._items[position] for position in sorted(near))
        return [item for item in items if _static_fits(item.binding, info)]


@dataclass(frozen=True)
class _Doubts:
    """What the definitions that would fit any control leave open at each of them."""

    reasons: frozenset[str]
    #: Ids of the definitions still to be resolved.
    pending: frozenset[str]
    #: The first few of them, in listing order.
    blocked: tuple[tuple[tuple[Any, ...], dict[str, Any]], ...]


def _doubts(common: Sequence[CandidateMatch], root: Path) -> _Doubts:
    return _Doubts(
        frozenset(item.reason for item in common),
        frozenset(str(item.match["id"]) for item in common if item.reason == "pending"),
        tuple((item.order(), _related(item, root)) for item in common[:MAX_RELATED]),
    )


def _related(item: CandidateMatch, root: Path) -> dict[str, Any]:
    return {
        "id": _definition_id(str(item.match["id"]), root),
        "reason": item.reason,
        "source": "catalogue",
        "file": project_path(str(item.match["file"]), root),
        "line": item.match["line"],
        "paths": [_binding(one, root)["target"] for one in item.match["bindings"][:3]],
    }


def _classify(
    node: InspectedNode,
    info: ElementInfo,
    evaluation: Evaluation,
    doubts: _Doubts,
    static: _StaticIndex,
    blind: bool,
    root: Path,
) -> CoverageNode:
    definitions = _definitions(evaluation.exact, root)
    reasons = doubts.reasons.union(item.reason for item in evaluation.candidates)
    complete = not reasons & {"pending", "error", "unavailable"}
    if definitions:
        return CoverageNode(node, "covered", definitions, definitions_complete=complete)
    partial: list[dict[str, Any]] = []
    doubted: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    other: list[dict[str, Any]] = []
    for item in evaluation.candidates:
        tied = bool(_IDENTIFYING & set(item.fit))
        entry = _related(item, root)
        unchecked = item.reason in ("pending", "unavailable", "error") or (
            item.reason == "ambiguous" and item.contains_node is None
        )
        if unchecked or (tied and item.reason in ("root-unresolved", "window-unresolved")):
            doubted.append((item.order(), entry))
        elif (item.reason == "ambiguous" and item.contains_node) or (
            item.reason == "type-mismatch" and tied
        ):
            partial.append(entry)
        elif tied:
            other.append(entry)
    partial.extend(dict(item.entry) for item in static.fitting(info))
    blocked = [entry for _, entry in merge(doubted, doubts.blocked, key=lambda one: one[0])]
    category: Category
    if "pending" in reasons:
        category = "pending"
    elif "unavailable" in reasons:
        category = "unavailable"
    elif partial:
        category = "candidate-only"
    elif blocked or blind:
        category = "unresolved"
        complete = False
    else:
        category = "no-verified-match"
    order = (blocked, partial, other) if category != "candidate-only" else (partial, blocked, other)
    related = [entry for group in order for entry in group]
    return CoverageNode(
        node, category, related=tuple(related[:MAX_RELATED]), definitions_complete=complete
    )


# -- summaries -----------------------------------------------------------------------------------


def _label(node: InspectedNode) -> str:
    view = node.view
    kind = view.control_type or view.type_name or "Control"
    name = f' "{view.name}"' if view.name else ""
    automation_id = f" [{view.automation_id}]" if view.automation_id else ""
    return f"{kind}{name}{automation_id}"


def _drill_down(nodes: Sequence[CoverageNode]) -> DrillDown | None:
    """The subtree with most controls not covered that is narrower than what was measured.

    From the top it follows the only branch that holds controls not covered and, where several
    do, takes the largest of them.
    """
    inside = [int(item.category != "covered") for item in nodes]
    children: list[list[int]] = [[] for _ in nodes]
    tops: list[int] = []
    open_nodes: list[int] = []
    for position, item in enumerate(nodes):
        depth = item.node.view.depth
        while open_nodes and nodes[open_nodes[-1]].node.view.depth >= depth:
            open_nodes.pop()
        (children[open_nodes[-1]] if open_nodes else tops).append(position)
        open_nodes.append(position)
    for position in reversed(range(len(nodes))):
        inside[position] += sum(inside[child] for child in children[position])

    current: int | None = None
    below = tops
    while True:
        holding = [position for position in below if inside[position]]
        if len(holding) != 1 or not children[holding[0]]:
            break
        current = holding[0]
        below = children[current]
    branches = [position for position in holding if children[position]]
    if branches:
        current = max(branches, key=lambda position: inside[position])
    if current is None or tops == [current]:
        return None
    node = nodes[current].node
    return DrillDown(node.ref, _label(node), inside[current]) if node.ref is not None else None


def _diagnostics(
    inspection: InspectionResult,
    page_errors: Sequence[Mapping[str, str]],
    pending: int,
    virtualized: int,
) -> tuple[Diagnostic, ...]:
    found = list(inspection.diagnostics)
    found.extend(
        Diagnostic(
            "page-not-loaded",
            f"A page file could not be imported: {error['message']}",
            "warning",
            file=error["file"],
        )
        for error in page_errors
    )
    if pending:
        found.append(
            Diagnostic(
                "pending",
                f"{pending} definitions were not resolved before the time budget ended. "
                "Raise --budget.",
            )
        )
    if virtualized:
        found.append(
            Diagnostic(
                "virtualized",
                f"{virtualized} list items are not created yet and were not counted. Scroll to "
                "them and run the command again.",
                "info",
            )
        )
    return tuple(found)


def _notes(backend: Backend, page_errors: Sequence[object]) -> tuple[str, ...]:
    notes = [
        "Counts describe only the controls read in this run, not the whole application.",
        "Items a virtualized list has not created are not in the tree and are not counted.",
    ]
    if backend == "uia":
        notes.append(
            "Objects without a UI Automation peer are not in this tree. Use --objects to include "
            "them."
        )
    if page_errors:
        notes.append("A page file failed to import, so its definitions were not resolved.")
    return tuple(notes)
