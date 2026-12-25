"""The common target grammar of ``locate``, ``suggest``, ``coverage`` and the MCP tools.

A target names exactly one control in the configured application, in one of two forms:

``--window TITLE|/REGEX/`` with ``--automation-id``, ``--name``, ``--type``, ``--class-name`` and
``--search`` (a one-shot, window-scoped query)
    The query runs against the live window now and must match exactly one control. More than one
    match is ``ambiguous`` (with the count), none is ``not-found``, and a search that stopped at a
    limit is ``partial``: it never claims the control is unique or absent.
``--ref REF``
    A reference ``wtk inspect --json`` returned. It is validated against the live application:
    process id and start time, window handle, backend, the control's runtime id (UI Automation) or
    label path (WPF object tree) and an identity fingerprint (type, id, name, class and the ordered
    ancestors). A reference never stands for a session-local inspector id.

Resolution answers with a :class:`Resolution`: ``exact`` carries the control (and a fresh
reference); every other status says why not and what to do (inspect again). Codes:

``ambiguous``     more than one control matches (query), or the path matches more than one control
``not-found``     a complete search found no control, or no window matched
``partial``       the search stopped at a limit, so uniqueness or absence is unknown
``stale``         the control, its window or its process is gone
``wrong-window``  the reference was made in another window than the one selected
``recycled``      the process id or window handle is in use by something else, or the control at
                  that place has a different identity now
``expired``       the reference is older than :data:`wintestkit.live.refs.REF_TTL_SECONDS`
``unavailable``   the backend cannot be reached (the managed inspector is off or unreachable)
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

from wintestkit import labels
from wintestkit.commands import common
from wintestkit.engine.locator import match_value
from wintestkit.errors import UIAError, WtkError
from wintestkit.live import generations, inspection
from wintestkit.live.inspection import (
    Adapter,
    Entry,
    InspectedNode,
    InspectionResult,
    UiaAdapter,
    WindowContext,
    WindowSelectionError,
    WpfAdapter,
    app_pids,
    make_node,
    object_roots,
    search_windows,
    searched_windows,
    window_context,
)
from wintestkit.live.nodes import (
    Backend,
    Matcher,
    NodeFilter,
    NodeView,
    matcher_text,
    parse_control_type,
    parse_matcher,
)
from wintestkit.live.refs import RefSyntaxError, TargetRef, fingerprint, stable_key

if TYPE_CHECKING:
    from wintestkit.app import App

ResolutionStatus = Literal[
    "exact",
    "ambiguous",
    "not-found",
    "partial",
    "stale",
    "wrong-window",
    "recycled",
    "expired",
    "unavailable",
]

#: Most nodes one resolution reads.
RESOLVE_MAX_NODES = 5000
#: Most matches a query collects, to count an ambiguous answer.
QUERY_MAX_RESULTS = 25
QUERY_MAX_DEPTH = 50


@dataclass(frozen=True)
class TargetSpec:
    """A parsed target: either a reference or a window-scoped query."""

    window: Matcher | None = None
    filter: NodeFilter = field(default_factory=NodeFilter)
    ref: TargetRef | None = None
    backend: Backend = "uia"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"backend": self.ref.backend if self.ref else self.backend}
        if self.window is not None:
            data["window"] = matcher_text(self.window)
        if self.ref is not None:
            data["ref"] = self.ref.encode()
        else:
            data.update(self.filter.to_dict())
        return data


@dataclass(frozen=True)
class Resolution:
    """The outcome of resolving a target."""

    status: ResolutionStatus
    message: str
    #: The plain next step when the target did not resolve (always "inspect again").
    recovery: str | None = None
    #: Matching controls found (queries); a lower bound when ``count_is_lower_bound``.
    count: int | None = None
    count_is_lower_bound: bool = False
    node: InspectedNode | None = None
    candidates: tuple[InspectedNode, ...] = ()
    inspection: InspectionResult | None = None

    @property
    def ok(self) -> bool:
        return self.status == "exact"

    @property
    def code(self) -> str | None:
        """The error code: the status when the target did not resolve, else ``None``."""
        return None if self.ok else self.status

    def to_dict(self) -> dict[str, Any]:
        """The evidence of the resolution (the control itself, when found, under ``node``)."""
        data: dict[str, Any] = {"status": self.status, "message": self.message}
        if self.recovery is not None:
            data["recovery"] = self.recovery
        if self.count is not None:
            data["count"] = self.count
            data["countIsLowerBound"] = self.count_is_lower_bound
        if self.node is not None:
            data["node"] = self.node.to_dict()
        if self.candidates:
            data["candidates"] = [candidate.to_dict() for candidate in self.candidates]
        return data

    def require(self) -> InspectedNode:
        """The resolved control, or :class:`LiveTargetError` with the code and next step."""
        if self.node is None or not self.ok:
            raise LiveTargetError(self)
        return self.node


class LiveTargetError(WtkError):
    """A target did not resolve to exactly one control (see ``resolution`` for the code)."""

    def __init__(self, resolution: Resolution) -> None:
        text = resolution.message
        if resolution.recovery:
            text = f"{text} {resolution.recovery}"
        super().__init__(text)
        self.resolution = resolution
        self.code = resolution.status


# -- command-line grammar --------------------------------------------------------------------


def _matcher_argument(what: str) -> Any:
    def parse(value: str) -> Matcher:
        try:
            return parse_matcher(value, what)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc

    return parse


def _type_argument(value: str) -> str:
    try:
        return parse_control_type(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def add_filter_arguments(parser: argparse.ArgumentParser) -> None:
    """The filters shared by ``wtk inspect`` and the target grammar.

    Text filters match exactly, or as a regular expression written ``/pattern/``.
    """
    parser.add_argument(
        "--search",
        metavar="TEXT",
        help="keep controls whose id, name, type, class or text contains TEXT (any case)",
    )
    parser.add_argument(
        "--automation-id",
        type=_matcher_argument("automation id"),
        metavar="ID|/REGEX/",
        help="controls with this AutomationId",
    )
    parser.add_argument(
        "--name",
        type=_matcher_argument("name"),
        metavar="NAME|/REGEX/",
        help="controls with this name",
    )
    parser.add_argument(
        "--type",
        type=_type_argument,
        metavar="CONTROL_TYPE",
        help="controls of this UI Automation control type, such as Button",
    )
    parser.add_argument(
        "--class-name",
        type=_matcher_argument("class name"),
        metavar="CLASS|/REGEX/",
        help="controls with this class name",
    )


def add_target_arguments(parser: argparse.ArgumentParser, *, window: bool = True) -> None:
    """Add the target grammar to a command: ``--window``, the filters, ``--ref``, ``--backend``.

    ``window=False`` leaves ``--window`` out for a command that already has it.
    """
    if window:
        parser.add_argument(
            "--window",
            type=_matcher_argument("window"),
            metavar="TITLE|/REGEX/",
            help="the window to search (default: the main window, then the others)",
        )
    add_filter_arguments(parser)
    parser.add_argument(
        "--ref",
        metavar="REF",
        help="a reference returned by 'wtk inspect --json' (instead of the filters)",
    )
    parser.add_argument(
        "--backend",
        choices=("uia", "wpf"),
        help="where a query searches: UI Automation (default) or the WPF object tree",
    )


def filter_from_args(args: argparse.Namespace) -> NodeFilter:
    return NodeFilter(
        automation_id=getattr(args, "automation_id", None),
        name=getattr(args, "name", None),
        control_type=getattr(args, "type", None),
        class_name=getattr(args, "class_name", None),
        search=getattr(args, "search", None),
    )


def target_from_args(args: argparse.Namespace) -> TargetSpec:
    """The target the arguments name; usage errors exit with status 2."""
    filters = filter_from_args(args)
    window: Matcher | None = getattr(args, "window", None)
    ref_text: str | None = getattr(args, "ref", None)
    backend: str | None = getattr(args, "backend", None)
    if ref_text is not None:
        if filters.active or backend is not None:
            raise common.CommandError(
                "Use either --ref or the search filters, not both. A reference already names "
                "its backend.",
                common.EXIT_USAGE,
            )
        return TargetSpec(window=window, ref=parse_ref(ref_text))
    if not filters.active:
        raise common.CommandError(
            "Name the control: pass --ref, or at least one of --automation-id, --name, --type, "
            "--class-name or --search.",
            common.EXIT_USAGE,
        )
    return TargetSpec(window=window, filter=filters, backend="wpf" if backend == "wpf" else "uia")


def parse_ref(text: str) -> TargetRef:
    try:
        return TargetRef.decode(text)
    except RefSyntaxError as exc:
        raise common.CommandError(str(exc), common.EXIT_USAGE) from exc


# -- resolution ------------------------------------------------------------------------------


def _quote(text: str) -> str:
    return '"' + text.replace('"', '\\"') + '"'


def _recovery(title: str | None, *, backend: Backend = "uia", all_windows: bool = False) -> str:
    scope = " --all-windows" if all_windows else f" --window {_quote(title)}" if title else ""
    objects = " --objects" if backend == "wpf" else ""
    return (
        f"Inspect the window again (wtk inspect --json{objects}{scope}) "
        "and use the new ref or a narrower query."
    )


def resolve_target(
    app: App, spec: TargetSpec, *, now: float | None = None, max_nodes: int = RESOLVE_MAX_NODES
) -> Resolution:
    """Resolve ``spec`` against the live application, freshly, to exactly one control.

    The caller holds any configuration scope the backend needs (managed inspection reads it).
    """
    if spec.ref is not None:
        return resolve_ref(app, spec.ref, window=spec.window, now=now, max_nodes=max_nodes)
    return resolve_query(app, spec, now=now, max_nodes=max_nodes)


def resolve_query(
    app: App, spec: TargetSpec, *, now: float | None = None, max_nodes: int = RESOLVE_MAX_NODES
) -> Resolution:
    """Run the one-shot query: it must match exactly one control in exactly one window."""
    try:
        result = search_windows(
            app,
            spec.window,
            backend=spec.backend,
            filters=spec.filter,
            max_depth=QUERY_MAX_DEPTH,
            max_nodes=max_nodes,
            max_results=QUERY_MAX_RESULTS,
            wall_clock=(lambda: now) if now is not None else time.time,
        )
    except WindowSelectionError as exc:
        status: ResolutionStatus = "ambiguous" if exc.code == "ambiguous-window" else "not-found"
        return Resolution(status, str(exc), _recovery(None, backend=spec.backend))
    seen = {node.window.handle: node.window.title for node in result.nodes} or {
        item.window.handle: item.window.title for item in result.windows
    }
    recovery = _recovery(
        next(iter(seen.values())) if len(seen) == 1 else None,
        backend=spec.backend,
        all_windows=len(seen) > 1,
    )
    if not any(report.status in ("ok", "partial") for report in result.windows):
        reasons = "; ".join(str(report.reason) for report in result.windows)
        return Resolution(
            "unavailable",
            f"The {spec.backend} backend cannot inspect this window. {reasons}",
            None,
            inspection=result,
        )
    count = len(result.nodes)
    incomplete = not result.complete
    if count == 0:
        if incomplete:
            return Resolution(
                "partial",
                "No match was found, but the search was incomplete, so the control may "
                f"still exist. {result.advice or ''}".strip(),
                recovery,
                count=0,
                count_is_lower_bound=True,
                inspection=result,
            )
        return Resolution(
            "not-found",
            f"No control matches in {searched_windows(result)}. It may be off screen"
            f"{', in another window' if spec.window is not None else ''} or not created yet.",
            recovery,
            count=0,
            inspection=result,
        )
    if count == 1:
        if incomplete:
            return Resolution(
                "partial",
                "One control matches, but the search was incomplete, so it may not be the "
                f"only one. {result.advice or ''}".strip(),
                recovery,
                count=1,
                count_is_lower_bound=True,
                candidates=result.nodes,
                inspection=result,
            )
        return Resolution(
            "exact",
            "One control matches.",
            count=1,
            node=result.nodes[0],
            inspection=result,
        )
    return Resolution(
        "ambiguous",
        f"{count}{'+' if incomplete else ''} controls match. Narrow the query "
        "(--automation-id, --name, --type, --class-name) so that it matches one.",
        recovery,
        count=count,
        count_is_lower_bound=incomplete,
        candidates=result.nodes,
        inspection=result,
    )


def resolve_ref(
    app: App,
    ref: TargetRef,
    *,
    window: Matcher | None = None,
    now: float | None = None,
    max_nodes: int = RESOLVE_MAX_NODES,
) -> Resolution:
    """Re-find the control a reference names, or say why it cannot be trusted any more."""
    moment = time.time() if now is None else now
    recovery = _recovery(ref.window_title or None, backend=ref.backend)
    if ref.expired(moment):
        return Resolution("expired", "The reference is too old to trust.", recovery)
    pids = app_pids(app)
    if pids is not None and ref.pid not in pids:
        return Resolution(
            "stale",
            "The application was restarted or is another instance: the reference belongs to a "
            "process that is not the running application.",
            recovery,
        )
    if not ref.start:
        return Resolution(
            "unavailable", "The reference has no verifiable process creation time.", recovery
        )
    current = inspection.process_start(ref.pid)
    if not current:
        return Resolution(
            "unavailable",
            "The process creation time could not be read. Run as the same user "
            "and elevation as the app.",
            recovery,
        )
    if current != ref.start:
        return Resolution(
            "recycled",
            "The process id now belongs to a different process than the one inspected.",
            recovery,
        )
    try:
        token = generations.navigation_token(ref.pid, current)
    except generations.NavigationStateError:
        return Resolution(
            "unavailable", "The application navigation state could not be read.", recovery
        )
    if ref.nav is None or ref.nav != token:
        return Resolution(
            "stale",
            "The application was driven by a flow after the reference was made, "
            "or its navigation state is missing.",
            recovery,
        )
    top = _find_window(app, ref.hwnd)
    if top is None:
        return Resolution("stale", "The window the reference was made in is gone.", recovery)
    context = window_context(top)
    if context.process_id and context.process_id != ref.pid:
        return Resolution(
            "recycled", "The window handle is now used by a window of another process.", recovery
        )
    if window is not None and not match_value(window, context.title):
        return Resolution(
            "wrong-window",
            f'The reference was made in window "{ref.window_title}", not in the window '
            f'"{matcher_text(window)}" that was selected.',
            recovery,
        )
    try:
        return _refind(app, ref, top, context, moment, max_nodes, recovery)
    except (WtkError, UIAError) as exc:
        reason = str(exc).split("\n", 1)[0].strip()
        return Resolution(
            "unavailable", f"The control could not be read from the application. {reason}", None
        )


def _find_window(app: App, hwnd: int) -> Any | None:
    for candidate in app.top_level_windows():
        try:
            if candidate.native_window_handle == hwnd:
                return candidate
        except (WtkError, UIAError):
            continue
    return None


def _refind(
    app: App,
    ref: TargetRef,
    window: Any,
    context: WindowContext,
    now: float,
    max_nodes: int,
    recovery: str,
) -> Resolution:
    adapter: Adapter
    if ref.backend == "wpf":
        inspection.require_wpf_provider()
        adapter = WpfAdapter(app)
        found = _descend_wpf(app, adapter, ref, window, max_nodes)
    else:
        adapter = UiaAdapter()
        found = _descend_uia(adapter, ref, window, max_nodes)
    if isinstance(found, Resolution):
        return found if found.recovery else replace(found, recovery=recovery)
    if not found:
        return Resolution(
            "stale", "The control is no longer where the reference found it.", recovery
        )
    if len(found) > 1:
        return Resolution(
            "ambiguous",
            f"{len(found)} controls now match the reference.",
            recovery,
            count=len(found),
        )
    entry, view = found[0]
    if fingerprint(view, entry.ancestors) != ref.fp:
        return Resolution(
            "recycled",
            "A control with a different identity (type, id, name or class, or different "
            "ancestors) is now at the place the reference points to.",
            recovery,
        )
    node = make_node(adapter, context, entry, view, True, {ref.pid: ref.start}, now)
    return Resolution("exact", "The reference resolves to the same control.", node=node)


def _descend_uia(
    adapter: UiaAdapter, ref: TargetRef, window: Any, max_nodes: int
) -> list[tuple[Entry, NodeView]] | Resolution:
    """Find the control by following the ancestors' stable keys, then the runtime id."""
    keys = ref.ancestors
    target_depth = len(keys)
    found: list[tuple[Entry, NodeView]] = []
    visited = 1
    incomplete = False
    root = Entry(window, 0)
    if max_nodes < 1:
        return Resolution(
            "partial",
            "The search stopped after 0 controls; narrow the search or raise the node limit.",
            None,
            count=0,
            count_is_lower_bound=True,
        )
    root_view = adapter.read(root)
    node_key = stable_key(ref.node_descriptor())
    if target_depth == 0:
        return [(root, root_view)] if _is_node(root_view, ref, node_key) else []
    if stable_key(root_view.descriptor()) != keys[0]:
        return Resolution(
            "recycled", "The window handle now belongs to a window of a different kind.", None
        )

    def descend(entry: Entry, view: NodeView) -> None:
        nonlocal visited, incomplete
        for child in adapter.children(entry, view):
            if visited >= max_nodes:
                incomplete = True
                return
            visited += 1
            try:
                child_view = adapter.read(child)
            except (WtkError, UIAError):
                incomplete = True
                continue
            if child.depth == target_depth:
                if _is_node(child_view, ref, node_key):
                    found.append((child, child_view))
            elif stable_key(child_view.descriptor()) == keys[child.depth]:
                descend(child, child_view)

    try:
        descend(root, root_view)
    except (WtkError, UIAError):
        incomplete = True
    if incomplete:
        return Resolution(
            "partial",
            f"The search read {visited} controls but did not finish; "
            "narrow the search or raise the node limit.",
            None,
            count=len(found),
            count_is_lower_bound=True,
        )
    return found


def _is_node(view: NodeView, ref: TargetRef, node_key: str) -> bool:
    if ref.rid is not None:
        return view.runtime_id == ref.rid
    return stable_key(view.descriptor()) == node_key


def _descend_wpf(
    app: App, adapter: WpfAdapter, ref: TargetRef, window: Any, max_nodes: int
) -> list[tuple[Entry, NodeView]] | Resolution:
    """Follow the label path from the window's object-tree root."""
    roots = [item for item in object_roots(app, [window]) if item.window_node]
    if not roots or not ref.path:
        return []
    root = roots[0]
    node = root.node if isinstance(root.node, labels.ObjectNode) else None
    entry = Entry(root.element, 0, (), (labels.format_step(root.step),), True, node)
    if max_nodes < 1:
        return Resolution(
            "partial", "The search stopped after 0 controls; raise the node limit.", None
        )
    visited = 1
    view = adapter.read(entry)
    for step_text in ref.path[1:]:
        try:
            spec = labels.step_spec(labels.parse_step(step_text))
        except ValueError:
            return []
        if not isinstance(spec, labels.ObjectSpec):
            return []
        children: list[Entry] = []
        try:
            children_iter = adapter.children(entry, view)
            while True:
                child = next(children_iter, None)
                if child is None:
                    break
                if visited >= max_nodes:
                    return Resolution(
                        "partial",
                        f"The search read {visited} controls but did not finish; "
                        "narrow the search or raise the node limit.",
                        None,
                    )
                visited += 1
                children.append(child)
        except (WtkError, UIAError):
            return Resolution(
                "partial", f"The search could not read children after {visited} controls.", None
            )
        nodes = [child.node for child in children if child.node is not None]
        if len(nodes) != len(children):
            return []
        positions = labels.select_objects(spec, nodes)
        if not positions:
            return []
        if len(positions) > 1:
            return [(children[position], view) for position in positions]  # counted only
        entry = children[positions[0]]
        view = adapter.read(entry)
    return [(entry, view)]
