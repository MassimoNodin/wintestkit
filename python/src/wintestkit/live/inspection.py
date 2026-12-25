"""Bounded inspection of an application's windows, for ``wtk inspect`` and long-running sessions.

One service walks the selected windows of the configured application through either backend:
``uia`` (the UI Automation control tree) or ``wpf`` (the managed object tree, which also has
objects without a UI Automation peer). The walk itself stops at every budget, not just the
serialization: nodes read, depth, results kept and wall-clock time. Every stop is reported with
the budget that caused it, so an incomplete answer is never mistaken for an empty window.

Counts always reconcile: ``visited = emitted + filtered + unreadable + foreign``. A provider that
is missing (the managed inspector is off) or a window the backend cannot see (a Win32 window in
the object tree) is reported per window as ``unavailable`` or ``unsupported``; it is never
reported as zero controls.

Password and other sensitive controls keep their identity (type, id, class, geometry) but their
names and text are withheld. Managed members are never invoked: a WPF object is read through the
inspector's fixed identity, state and label reads only.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol

from wintestkit import labels
from wintestkit.commands import common
from wintestkit.engine.locator import match_value
from wintestkit.envelope import Diagnostic, Truncation, document
from wintestkit.errors import UIAError, WtkError
from wintestkit.live import generations
from wintestkit.live.nodes import (
    Backend,
    Matcher,
    NodeFilter,
    NodeView,
    is_sensitive_text,
    matcher_text,
)
from wintestkit.live.refs import make_ref

if TYPE_CHECKING:
    from wintestkit.app import App

log = logging.getLogger("wintestkit.live")

DEFAULT_MAX_DEPTH = 12
DEFAULT_MAX_NODES = 2000
DEFAULT_MAX_RESULTS = 500
DEFAULT_MAX_SECONDS = 30.0
#: The most nodes one call may read, however large a budget is requested.
MAX_NODES_CEILING = 50_000
#: Coordinates in results: physical screen pixels (left, top, width, height).
COORDINATES = "screen-pixels"

#: Window titles named in one message.
MAX_TITLES = 6


class WindowSelectionError(Exception):
    """No window, or more than one window, matched the selection."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def window_titles(titles: Iterable[str], *, joined: str = "") -> str:
    """``titles`` for a message, each once: ``"Orders", "Settings"`` (``joined``: the last comma).

    A window without a title is left out: nobody can pass ``--window`` for it.
    """
    known = [f'"{title}"' for title in dict.fromkeys(titles) if title.strip()]
    if len(known) > MAX_TITLES:
        return ", ".join(known[:MAX_TITLES]) + f" and {len(known) - MAX_TITLES} more"
    if joined and len(known) > 1:
        return f"{', '.join(known[:-1])} {joined} {known[-1]}"
    return ", ".join(known)


def _no_window(window: Matcher | None, opened: Sequence[Any]) -> str:
    shown = window_titles(window_context(item).title for item in opened)
    if not shown:
        return "The app has no open window with a title."
    if window is None:
        return f"No window was found. Open windows: {shown}."
    if isinstance(window, str):
        return f'No window is titled "{window}". Open windows: {shown}.'
    return f"No window title matches {matcher_text(window)}. Open windows: {shown}."


def _many_windows(window: Matcher, windows: Sequence[Any]) -> str:
    titles = [window_context(item).title for item in windows]
    if len(set(titles)) == 1:
        return f'{len(titles)} windows are titled "{titles[0]}". Close the others and try again.'
    return (
        f"More than one window title matches {matcher_text(window)}: {window_titles(titles)}. "
        "Use a more specific title."
    )


def select_windows(
    app: App, window: Matcher | None, *, all_windows: bool = False, default_all: bool = False
) -> list[Any]:
    """The top-level windows to inspect.

    Without ``window`` it is the main window (every window when ``default_all`` or
    ``all_windows``). ``window`` (a title or regular expression) selects by title and must match
    exactly one window unless ``all_windows`` is set.
    """
    if not (all_windows or window is not None or default_all):
        return [app.main_window()]
    opened: list[Any] = list(app.top_level_windows())
    windows = opened
    if window is not None:
        windows = [item for item in opened if match_value(window, item.name)]
    if not windows:
        raise WindowSelectionError("not-found", _no_window(window, opened))
    if window is not None and not all_windows and len(windows) > 1:
        raise WindowSelectionError("ambiguous-window", _many_windows(window, windows))
    return windows


def searched_windows(result: InspectionResult) -> str:
    """The windows a search read, for a message: ``"Orders" or "Settings"``."""
    titles = {item.window.title for item in result.windows}
    return window_titles((item.window.title for item in result.windows), joined="or") or (
        "the window" if len(titles) == 1 else "the windows"
    )


def other_windows(app: App, searched: Iterable[int]) -> list[Any]:
    """The application's windows that are not in ``searched`` (window handles)."""
    known = set(searched)
    return [item for item in app.top_level_windows() if window_context(item).handle not in known]


def process_start(pid: int) -> str | None:
    """The creation time of a process (UTC text), or ``None`` when it cannot be read."""
    try:
        from wintestkit.inspector.probe import current_identity

        return current_identity(pid).creation_time_utc
    except Exception:
        log.debug("process start time of %s is not readable", pid, exc_info=True)
        return None


def app_pids(app: App) -> frozenset[int] | None:
    """The process ids of the application and its companions; ``None`` when unknown."""
    try:
        return frozenset([*app.pids, *app.companion_pids])
    except Exception:
        return None


# -- nodes and results ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WindowContext:
    title: str
    handle: int
    process_id: int


@dataclass(frozen=True)
class InspectedNode:
    """One emitted control: what it is, where it sits and a reference to find it again."""

    view: NodeView
    #: The ordered ancestors, outermost first (the window is the first one).
    ancestors: tuple[dict[str, str], ...]
    window: WindowContext
    ref: str | None
    #: The live element (not serialized). ``None`` once the node left the traversal.
    element: Any = field(default=None, compare=False, repr=False)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.ref is not None:
            data["ref"] = self.ref
        data.update(self.view.to_dict())
        data["window"] = {"title": self.window.title, "handle": self.window.handle}
        data["ancestors"] = [dict(ancestor) for ancestor in self.ancestors]
        return data


@dataclass(frozen=True)
class WindowReport:
    window: WindowContext
    backend: Backend
    #: ``ok``, ``unavailable`` (provider missing or unreachable) or ``unsupported`` (backend
    #: cannot see this window).
    status: str
    reason: str | None = None
    visited: int = 0

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "title": self.window.title,
            "handle": self.window.handle,
            "processId": self.window.process_id,
            "backend": self.backend,
            "status": self.status,
            "visited": self.visited,
        }
        if self.reason is not None:
            data["reason"] = self.reason
        return data


@dataclass(frozen=True)
class TraversalStats:
    visited: int
    emitted: int
    filtered: int
    unreadable: int
    foreign: int
    redacted: int
    max_depth_reached: int
    depth_limit: int
    #: Nodes at the depth limit that have children which were not read.
    unexpanded: int
    max_nodes: int
    max_results: int
    exhausted: tuple[str, ...]
    seconds: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "visited": self.visited,
            "emitted": self.emitted,
            "filtered": self.filtered,
            "unreadable": self.unreadable,
            "foreign": self.foreign,
            "redacted": self.redacted,
            "maxDepthReached": self.max_depth_reached,
            "depthLimit": self.depth_limit,
            "unexpanded": self.unexpanded,
            "maxNodes": self.max_nodes,
            "maxResults": self.max_results,
            "exhausted": list(self.exhausted),
            "seconds": self.seconds,
        }


@dataclass(frozen=True)
class InspectionResult:
    backend: Backend
    nodes: tuple[InspectedNode, ...]
    windows: tuple[WindowReport, ...]
    stats: TraversalStats
    filter: NodeFilter
    truncation: Truncation | None
    #: Plain advice (one sentence) on how to narrow or repeat a truncated or failed search.
    advice: str | None
    diagnostics: tuple[Diagnostic, ...]
    #: Suggested change to repeat the search with more room: ``(option, value)``.
    raise_option: tuple[str, int] | None = None

    @property
    def complete(self) -> bool:
        """Every selected window was read in full: no budget stopped it and none was skipped."""
        return self.truncation is None and all(item.status == "ok" for item in self.windows)

    @property
    def exit_code(self) -> int:
        """0 unless no window could be inspected: 3 when a provider was missing, else 1."""
        if any(item.status in ("ok", "partial") for item in self.windows):
            return common.EXIT_OK
        if any(item.status == "unavailable" for item in self.windows):
            return common.EXIT_ENVIRONMENT
        return common.EXIT_FAILURE

    def to_document(
        self, command: str = "inspect", *, continuation: str | None = None
    ) -> dict[str, Any]:
        return document(
            command,
            results=[node.to_dict() for node in self.nodes],
            complete=self.complete,
            diagnostics=self.diagnostics,
            truncated=self.truncation,
            continuation=continuation,
            backend=self.backend,
            coordinates=COORDINATES,
            query=self.filter.to_dict(),
            windows=[item.to_dict() for item in self.windows],
            traversal=self.stats.to_dict(),
        )


# -- backends --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    element: Any
    depth: int
    ancestors: tuple[dict[str, str], ...] = ()
    #: WPF object-tree label steps from the window node to this object.
    path: tuple[str, ...] = ()
    window_node: bool = False
    node: labels.ObjectNode | None = None


class Adapter(Protocol):
    backend: Backend

    def read(self, entry: Entry) -> NodeView: ...

    def children(self, entry: Entry, view: NodeView) -> Iterator[Entry]: ...

    def has_children(self, entry: Entry) -> bool: ...

    def patterns(self, entry: Entry) -> tuple[str, ...] | None: ...


class UiaAdapter:
    backend: Backend = "uia"

    def read(self, entry: Entry) -> NodeView:
        info = entry.element.info()
        redacted: tuple[str, ...] = ()
        if self._sensitive(entry.element, info.control_type, info.automation_id, info.class_name):
            redacted = ("name",)
        return NodeView(
            backend="uia",
            depth=entry.depth,
            control_type=info.control_type,
            automation_id=info.automation_id,
            name=None if redacted else info.name,
            class_name=info.class_name,
            framework_id=info.framework_id,
            process_id=info.process_id,
            enabled=info.is_enabled,
            offscreen=info.is_offscreen,
            rect=info.rect,
            runtime_id=info.runtime_id or None,
            native_window_handle=info.native_window_handle,
            redacted=redacted,
        )

    @staticmethod
    def _sensitive(element: Any, control_type: str, automation_id: str, class_name: str) -> bool:
        if is_sensitive_text(automation_id, class_name):
            return True
        if control_type != "Edit":
            return False
        try:
            return element.get_property("IsPassword") in (True, 1)
        except (WtkError, UIAError):
            return True  # cannot tell: treat as a password field

    def children(self, entry: Entry, view: NodeView) -> Iterator[Entry]:
        ancestors = (*entry.ancestors, view.descriptor())
        for child in entry.element.iter_children():
            yield Entry(child, entry.depth + 1, ancestors)

    def has_children(self, entry: Entry) -> bool:
        return next(entry.element.iter_children(), None) is not None

    def patterns(self, entry: Entry) -> tuple[str, ...] | None:
        try:
            return entry.element.as_live().info(with_patterns=True).patterns  # type: ignore[no-any-return]
        except (WtkError, UIAError):
            return None


class WpfAdapter:
    backend: Backend = "wpf"

    def __init__(self, app: App) -> None:
        self.app = app

    def read(self, entry: Entry) -> NodeView:
        element = entry.element
        info = element.info()
        node = entry.node
        if entry.window_node:
            type_name = node.type_name if node is not None else "HwndSource"
            full_name = "System.Windows.Interop.HwndSource"
            x_name = ""
        else:
            type_name = element.ref.type.name
            full_name = element.ref.type.full_name
            x_name = node.name if node is not None else ""
        text = node.text if node is not None else None
        sensitive = is_sensitive_text(
            info.automation_id, info.class_name, type_name, full_name, x_name
        )
        redacted = ("name", "text") if sensitive else ()
        peerless = not info.runtime_id or info.runtime_id.startswith("wpf:")
        return NodeView(
            backend="wpf",
            depth=entry.depth,
            control_type=info.control_type,
            automation_id=info.automation_id,
            name=None if sensitive else info.name,
            class_name=info.class_name,
            framework_id=info.framework_id,
            process_id=info.process_id,
            enabled=info.is_enabled,
            offscreen=info.is_offscreen,
            rect=info.rect,
            runtime_id=None if peerless else info.runtime_id,
            native_window_handle=info.native_window_handle,
            type_name=type_name,
            full_type_name=full_name,
            x_name=x_name or None,
            text=None if sensitive else text,
            label=entry.path[-1] if entry.path else None,
            redacted=redacted,
        )

    def children(self, entry: Entry, view: NodeView) -> Iterator[Entry]:
        from wintestkit.engine import objects

        found = self._children(entry)
        hidden = [
            objects.Child(child.element, _hide_text(child.node))
            if isinstance(child.node, labels.ObjectNode)
            else child
            for child in found
        ]
        steps = objects.child_steps(hidden)
        ancestors = (*entry.ancestors, view.descriptor())
        for child, step in zip(hidden, steps, strict=True):
            node = child.node if isinstance(child.node, labels.ObjectNode) else None
            yield Entry(
                child.element,
                entry.depth + 1,
                ancestors,
                (*entry.path, labels.format_step(step)),
                False,
                node,
            )

    def _children(self, entry: Entry) -> list[Any]:
        # The shared object walker skips unreadable child labels; inspection must fail closed.
        from wintestkit.backends.element import WpfElement
        from wintestkit.engine import objects
        from wintestkit.engine.locator import Locator
        from wintestkit.errors import InspectorLimitError

        element = entry.element
        if not isinstance(element, WpfElement) or entry.window_node:
            return objects.children_of(self.app, element, window_node=entry.window_node)
        found = objects.query(element, Locator(tree="objects", depth=1, allow_empty=True))
        if not found.complete:
            raise InspectorLimitError(
                "The object children could not all be listed.", code="limitExceeded"
            )
        return [objects.Child(child, objects.read_node(child)) for child in found]

    def has_children(self, entry: Entry) -> bool:
        from wintestkit.errors import InspectorLimitError

        try:
            return bool(self._children(entry))
        except InspectorLimitError:
            return True

    def patterns(self, entry: Entry) -> tuple[str, ...] | None:
        return None  # a peerless object has none, and reading a peer's patterns is not cheap


def _hide_text(node: labels.ObjectNode) -> labels.ObjectNode:
    """The node as the label grammar sees it, without the text of a sensitive object."""
    if is_sensitive_text(node.type_name, node.name):
        return labels.ObjectNode(node.type_name, None, node.name)
    return node


@dataclass(frozen=True)
class ObjectRoot:
    """A top-level window as the object tree sees it."""

    window: Any
    element: Any
    step: labels.Step
    node: labels.ObjectNode | labels.WindowNode
    window_node: bool


def object_roots(app: App, windows: Sequence[Any]) -> list[ObjectRoot]:
    """The object-tree root of each window: its WPF window node, else its plain window node."""
    from wintestkit.backends.element import WpfElement
    from wintestkit.engine import objects
    from wintestkit.engine.wpf_resolve import route

    window_nodes = objects.window_nodes(app)
    top_windows = objects.top_level_windows(app)
    window_steps = objects.child_steps(window_nodes)
    top_steps = objects.child_steps(top_windows)
    roots: list[ObjectRoot] = []
    for window in windows:
        if window.framework_id == "WPF":
            root = route(window)
            if isinstance(root, WpfElement):
                found = next(
                    (
                        (child, step)
                        for child, step in zip(window_nodes, window_steps, strict=True)
                        if child.element.same_as(root)  # type: ignore[arg-type]
                    ),
                    None,
                )
                if found is not None:
                    roots.append(ObjectRoot(window, root, found[1], found[0].node, True))
                    continue
        plain = next(
            (
                (child, step)
                for child, step in zip(top_windows, top_steps, strict=True)
                if child.element.same_as(window)
            ),
            None,
        )
        if plain is not None:
            roots.append(ObjectRoot(window, window, plain[1], plain[0].node, False))
    return roots


# -- the walk --------------------------------------------------------------------------------


def window_context(window: Any) -> WindowContext:
    def read(attribute: str, default: Any) -> Any:
        try:
            return getattr(window, attribute, default)
        except (WtkError, UIAError):
            return default

    return WindowContext(
        str(read("name", "")), int(read("native_window_handle", 0)), int(read("process_id", 0))
    )


@dataclass
class _Counters:
    visited: int = 0
    emitted: int = 0
    filtered: int = 0
    unreadable: int = 0
    foreign: int = 0
    redacted: int = 0
    deepest: int = 0
    unexpanded: int = 0
    children_failed: int = 0
    exhausted: list[str] = field(default_factory=lambda: [])

    def exhaust(self, budget: str) -> None:
        if budget not in self.exhausted:
            self.exhausted.append(budget)


_ADVICE = {
    "max-nodes": (
        "The search stopped after reading {limit} controls. Raise --max-nodes, or narrow it "
        "with --window, --search, --name, --automation-id or --type."
    ),
    "max-results": (
        "The search stopped after {limit} results and did not read the rest of the tree. "
        "Raise --limit, or narrow it with --search, --name, --automation-id or --type."
    ),
    "timeout": (
        "The search ran out of time after {limit} seconds. Repeat it for one --window, or narrow "
        "it with --search, --name, --automation-id or --type."
    ),
    "max-depth": (
        "Controls below depth {limit} were not read. Raise --depth, or inspect the container "
        "you are interested in with --search."
    ),
}


def inspect_windows(
    app: App,
    windows: Sequence[Any],
    *,
    backend: Backend = "uia",
    filters: NodeFilter | None = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_results: int | None = None,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    with_patterns: bool | None = None,
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
) -> InspectionResult:
    """Walk ``windows`` of ``app`` within the budgets and return the controls that match.

    ``backend="wpf"`` walks the managed object tree (the caller holds the configuration scope
    that authorizes managed inspection); ``"uia"`` walks the UI Automation control view. The
    traversal stops reading at ``max_nodes`` nodes, ``max_depth`` levels, ``max_results``
    emitted nodes or ``max_seconds``, whichever comes first, and says which. Patterns are read
    for emitted UI Automation nodes only when ``with_patterns`` is set (by default when
    ``filters`` is active).
    """
    started = clock()
    deadline = started + max_seconds
    filters = filters or NodeFilter()
    diagnostics: list[Diagnostic] = []
    if max_nodes > MAX_NODES_CEILING:
        diagnostics.append(
            Diagnostic(
                "max-nodes-clamped",
                f"--max-nodes was lowered to {MAX_NODES_CEILING}, the most one search reads.",
                "info",
            )
        )
        max_nodes = MAX_NODES_CEILING
    limit_results = max_results if max_results is not None else min(max_nodes, DEFAULT_MAX_RESULTS)
    patterns = filters.active if with_patterns is None else with_patterns
    pids = app_pids(app)
    starts: dict[int, str | None] = {}
    counters = _Counters()
    reports: list[WindowReport] = []
    nodes: list[InspectedNode] = []

    roots: list[tuple[WindowContext, Entry]] = []
    adapter: Adapter
    if backend == "uia":
        adapter = UiaAdapter()
        for window in windows:
            roots.append((window_context(window), Entry(window, 0)))
    else:
        adapter = WpfAdapter(app)
        roots = _object_entries(app, windows, reports)

    def emit(context: WindowContext, entry: Entry, view: NodeView) -> None:
        node = make_node(adapter, context, entry, view, patterns, starts, wall_clock())
        nodes.append(node)
        if node.ref is None and not any(d.code == "ref-unavailable" for d in diagnostics):
            diagnostics.append(
                Diagnostic(
                    "ref-unavailable",
                    "A reference could not be made because process identity or navigation state "
                    "could not be read. Run as the same user and elevation as the app, "
                    "then inspect again.",
                    "warning",
                )
            )
        counters.emitted += 1

    stopped = False
    for context, root in roots:
        if stopped:
            reports.append(
                WindowReport(
                    context,
                    backend,
                    "skipped",
                    "Not read: the search stopped at a limit before it reached this window.",
                )
            )
            continue
        before = counters.visited
        failures_before = counters.unreadable + counters.children_failed
        stack: list[tuple[Iterator[Entry], str, int]] = [(iter((root,)), "window", 0)]
        while stack:
            try:
                entry = next(stack[-1][0], None)
            except (WtkError, UIAError):
                counters.children_failed += 1
                diagnostics.append(
                    Diagnostic(
                        "children-unavailable",
                        f"Could not list children at {stack[-1][1]}; "
                        "inspect again or narrow the search.",
                        "warning",
                    )
                )
                stack.pop()
                continue
            if entry is None:
                stack.pop()
                continue
            iterator, parent_path, ordinal = stack[-1]
            stack[-1] = (iterator, parent_path, ordinal + 1)
            branch = parent_path if entry.depth == 0 else f"{parent_path}/{ordinal + 1}"
            if counters.visited >= max_nodes:
                counters.exhaust("max-nodes")
            elif clock() >= deadline:
                counters.exhaust("timeout")
            elif counters.emitted >= limit_results:
                counters.exhaust("max-results")
            if counters.exhausted:
                stopped = True
                break
            counters.visited += 1
            counters.deepest = max(counters.deepest, entry.depth)
            try:
                view = adapter.read(entry)
            except (WtkError, UIAError):
                counters.unreadable += 1
                diagnostics.append(
                    Diagnostic(
                        "unreadable-node",
                        f"Could not read the control at {branch}; "
                        "inspect again or narrow the search.",
                        "warning",
                    )
                )
                continue
            if view.redacted:
                counters.redacted += 1
            if pids is not None and view.process_id not in pids:
                counters.foreign += 1
                continue
            structural = entry.window_node and filters.active
            if not structural and filters.matches(view):
                emit(context, entry, view)
            else:
                counters.filtered += 1
            if entry.depth >= max_depth:
                try:
                    if adapter.has_children(entry):
                        counters.unexpanded += 1
                except (WtkError, UIAError):
                    counters.children_failed += 1
                    diagnostics.append(
                        Diagnostic(
                            "children-unavailable",
                            f"Could not list children at {branch}; "
                            "inspect again or narrow the search.",
                            "warning",
                        )
                    )
                continue
            stack.append((adapter.children(entry, view), branch, 0))
        if stopped and counters.visited == before:
            reports.append(
                WindowReport(
                    context,
                    backend,
                    "skipped",
                    "Not read: the search stopped at a limit before it reached this window.",
                )
            )
        else:
            failed = counters.unreadable + counters.children_failed > failures_before
            status = "partial" if failed or stopped else "ok"
            reason = (
                "Some branches could not be read or the search stopped; "
                "inspect again or narrow the search."
                if status == "partial"
                else None
            )
            reports.append(
                WindowReport(context, backend, status, reason, counters.visited - before)
            )

    if counters.unexpanded:
        counters.exhaust("max-depth")
    return _finish(
        backend,
        nodes,
        reports,
        counters,
        filters,
        diagnostics,
        max_depth,
        max_nodes,
        limit_results,
        max_seconds,
        clock() - started,
    )


def search_windows(
    app: App,
    window: Matcher | None,
    *,
    all_windows: bool = False,
    default_all: bool = False,
    filters: NodeFilter,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    **options: Any,
) -> InspectionResult:
    """Inspect the selected windows; without a match in the main one, the application's others too.

    Which window is the main one depends on the one that was used last. A search that names no
    window must find a control of another window as well, and say so when no window has it.
    ``options`` are those of :func:`inspect_windows`.
    """
    started = time.monotonic()
    windows = select_windows(app, window, all_windows=all_windows, default_all=default_all)
    result = inspect_windows(app, windows, filters=filters, max_seconds=max_seconds, **options)
    if window is not None or all_windows or default_all or not filters.active:
        return result
    if result.nodes or result.exit_code != common.EXIT_OK:  # found, or nothing can be read
        return result
    others = other_windows(app, (item.window.handle for item in result.windows))
    if not others:
        return result
    left = max(0.001, max_seconds - (time.monotonic() - started))
    more = inspect_windows(app, others, filters=filters, max_seconds=left, **options)
    return _joined(result, more)


def _joined(first: InspectionResult, second: InspectionResult) -> InspectionResult:
    """Two searches with the same options as one; a control both walks reach counts once."""
    nodes: dict[tuple[int, str], InspectedNode] = {}
    for position, node in enumerate((*first.nodes, *second.nodes)):
        # A dialog is listed on its own and below the window that owns it.
        identity = node.view.runtime_id or f"#{position}"
        nodes.setdefault((node.view.process_id, identity), node)
    one, two = first.stats, second.stats
    repeated = one.emitted + two.emitted - len(nodes)
    stats = replace(
        one,
        visited=one.visited + two.visited,
        emitted=len(nodes),
        filtered=one.filtered + two.filtered + repeated,
        unreadable=one.unreadable + two.unreadable,
        foreign=one.foreign + two.foreign,
        redacted=one.redacted + two.redacted,
        max_depth_reached=max(one.max_depth_reached, two.max_depth_reached),
        unexpanded=one.unexpanded + two.unexpanded,
        exhausted=tuple(dict.fromkeys((*one.exhausted, *two.exhausted))),
        seconds=round(one.seconds + two.seconds, 3),
    )
    limited = first if first.truncation is not None else second
    # A window without WPF objects hides none of them, so it doesn't make the answer partial.
    windows = tuple(item for item in second.windows if item.status != "unsupported")
    diagnostics = (item for item in second.diagnostics if item.code != "window-unsupported")
    return replace(
        first,
        nodes=tuple(nodes.values()),
        windows=(*first.windows, *windows),
        stats=stats,
        truncation=limited.truncation,
        advice=limited.advice,
        raise_option=limited.raise_option,
        diagnostics=tuple(dict.fromkeys((*first.diagnostics, *diagnostics))),
    )


def make_node(
    adapter: Adapter,
    context: WindowContext,
    entry: Entry,
    view: NodeView,
    with_patterns: bool,
    starts: dict[int, str | None],
    now: float,
) -> InspectedNode:
    """The emitted form of ``entry``: its view with patterns when asked and a fresh reference."""
    if with_patterns:
        view = replace(view, patterns=adapter.patterns(entry))
    pid = view.process_id
    if pid not in starts:
        starts[pid] = process_start(pid)
    ref: str | None = None
    if starts[pid]:
        with contextlib.suppress(generations.NavigationStateError):
            ref = make_ref(
                view,
                entry.ancestors,
                pid=pid,
                start=starts[pid],
                hwnd=context.handle,
                window_title=context.title,
                path=entry.path,
                now=now,
            ).encode()
    return InspectedNode(view, entry.ancestors, context, ref, entry.element)


def require_wpf_provider() -> None:
    """Raise when managed inspection is off or the backend is not ``auto``."""
    from wintestkit import runtime

    runtime.require_managed()
    if runtime.get_config().backend != "auto":
        raise WtkError("Object inspection needs the WPF inspector. Set backend to auto.")


def _object_entries(
    app: App, windows: Sequence[Any], reports: list[WindowReport]
) -> list[tuple[WindowContext, Entry]]:
    """The object-tree roots to walk; windows the object tree cannot show go to ``reports``."""
    entries: list[tuple[WindowContext, Entry]] = []
    wpf = [window for window in windows if window.framework_id == "WPF"]
    unavailable: str | None = None
    roots: list[ObjectRoot] = []
    if wpf:
        try:
            require_wpf_provider()
            roots = object_roots(app, wpf)
        except (WtkError, UIAError) as exc:
            unavailable = _reason(exc)
    for window in windows:
        context = window_context(window)
        if window.framework_id != "WPF":
            reports.append(
                WindowReport(
                    context,
                    "wpf",
                    "unsupported",
                    "The window is not a WPF window, so it has no object tree. "
                    "Inspect it with UI Automation instead (leave out --objects).",
                )
            )
        elif unavailable is not None:
            reports.append(WindowReport(context, "wpf", "unavailable", unavailable))
        else:
            root = next(
                (item for item in roots if item.window is window and item.window_node), None
            )
            if root is None:
                reports.append(
                    WindowReport(
                        context,
                        "wpf",
                        "unavailable",
                        "The window's object tree could not be reached. Check that the WPF "
                        "inspector can attach to the application.",
                    )
                )
                continue
            node = root.node if isinstance(root.node, labels.ObjectNode) else None
            entries.append(
                (
                    context,
                    Entry(root.element, 0, (), (labels.format_step(root.step),), True, node),
                )
            )
    return entries


def _reason(error: Exception) -> str:
    """The first line of an error message: what happened, without internal details."""
    return str(error).split("\n", 1)[0].strip() or "The inspector is not available."


def _finish(
    backend: Backend,
    nodes: list[InspectedNode],
    reports: list[WindowReport],
    counters: _Counters,
    filters: NodeFilter,
    diagnostics: list[Diagnostic],
    max_depth: int,
    max_nodes: int,
    max_results: int,
    max_seconds: float,
    seconds: float,
) -> InspectionResult:
    stats = TraversalStats(
        visited=counters.visited,
        emitted=counters.emitted,
        filtered=counters.filtered,
        unreadable=counters.unreadable,
        foreign=counters.foreign,
        redacted=counters.redacted,
        max_depth_reached=counters.deepest,
        depth_limit=max_depth,
        unexpanded=counters.unexpanded,
        max_nodes=max_nodes,
        max_results=max_results,
        exhausted=tuple(counters.exhausted),
        seconds=round(seconds, 3),
    )
    limits = {
        "max-nodes": max_nodes,
        "max-results": max_results,
        "timeout": int(max_seconds),
        "max-depth": max_depth,
    }
    truncation: Truncation | None = None
    advice: str | None = None
    raise_option: tuple[str, int] | None = None
    if counters.exhausted:
        reason = counters.exhausted[0]
        truncation = Truncation(reason, limits[reason], None)
        advice = _ADVICE[reason].format(limit=limits[reason])
        if reason == "max-nodes" and max_nodes < MAX_NODES_CEILING:
            raise_option = ("--max-nodes", min(max_nodes * 2, MAX_NODES_CEILING))
        elif reason == "max-results" and max_results < MAX_NODES_CEILING:
            raise_option = ("--limit", min(max_results * 2, MAX_NODES_CEILING))
        elif reason == "max-depth":
            raise_option = ("--depth", min(max_depth + 4, 50))
        for budget in counters.exhausted:
            diagnostics.append(
                Diagnostic(f"truncated-{budget}", _ADVICE[budget].format(limit=limits[budget]))
            )
    for item in reports:
        if item.status != "ok":
            diagnostics.append(
                Diagnostic(
                    f"window-{item.status}",
                    f'Window "{item.window.title}": {item.reason}',
                    "warning",
                )
            )
    if counters.unreadable:
        diagnostics.append(
            Diagnostic(
                "unreadable-nodes",
                f"{counters.unreadable} controls could not be read and were skipped.",
                "info",
            )
        )
    if counters.children_failed:
        diagnostics.append(
            Diagnostic(
                "children-unavailable",
                f"The children of {counters.children_failed} controls could not be listed.",
                "warning",
            )
        )
    if counters.foreign:
        diagnostics.append(
            Diagnostic(
                "foreign-process",
                f"{counters.foreign} controls belong to other processes and were left out.",
                "info",
            )
        )
    if counters.redacted:
        diagnostics.append(
            Diagnostic(
                "redacted",
                f"{counters.redacted} controls look sensitive; their names and text are withheld.",
                "info",
            )
        )
    return InspectionResult(
        backend=backend,
        nodes=tuple(nodes),
        windows=tuple(reports),
        stats=stats,
        filter=filters,
        truncation=truncation,
        advice=advice,
        diagnostics=tuple(diagnostics),
        raise_option=raise_option,
    )
