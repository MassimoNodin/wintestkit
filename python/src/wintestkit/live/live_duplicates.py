"""Fresh, bounded comparison of declarations against inspected controls."""

# The catalogue currently exposes its batch resolution state only as internal APIs.
# pyright: reportPrivateUsage=false

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from wintestkit import runtime
from wintestkit.backends.element import WpfElement
from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS, _failure, _SnapshotApp, resolve_binding
from wintestkit.engine.managed import query_budget
from wintestkit.engine.resolve import shared_missing_scopes
from wintestkit.envelope import Diagnostic, Truncation, document
from wintestkit.errors import AppNotRunningError, UIAError, WtkError
from wintestkit.live.coverage_report import _binding, _definition_id
from wintestkit.live.inspection import (
    DEFAULT_MAX_NODES,
    MAX_NODES_CEILING,
    InspectedNode,
    inspect_windows,
    other_windows,
    select_windows,
    window_context,
)
from wintestkit.live.lookup import project_path
from wintestkit.live.nodes import is_sensitive_text
from wintestkit.uia import win32

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.coverage import Coverage
    from wintestkit.inventory import Inventory
    from wintestkit.live.nodes import Matcher


@dataclass(frozen=True)
class LiveDuplicates:
    results: list[dict[str, Any]]
    exclusions: list[dict[str, Any]]
    completeness: dict[str, Any]
    diagnostics: tuple[Any, ...]
    complete: bool
    truncation: Truncation | None
    exit_code: int

    def to_document(self) -> dict[str, Any]:
        return document(
            "duplicates",
            results=self.results,
            complete=self.complete,
            diagnostics=self.diagnostics,
            truncated=self.truncation,
            mode="live",
            exclusions=self.exclusions,
            completeness=self.completeness,
        )


@dataclass
class _Outcome:
    """What one resolution key reached in the snapshot.

    ``hits`` maps a snapshot control (process id, runtime id) to how it was reached: ``uia``
    directly, ``uia-peer`` through the automation peer of a WPF object. ``reason`` is the
    exclusion to report (the resolution was incomplete or failed), ``None`` when it was not.
    ``elsewhere`` is a control it reached outside the snapshot.
    """

    hits: dict[tuple[int, str], str] = field(default_factory=lambda: {})
    reason: str | None = None
    sensitive: bool = False
    elsewhere: Any = None


def _peer_key(element: WpfElement) -> tuple[tuple[int, str] | None, str | None]:
    """The snapshot key of a WPF object's automation peer, or why there is none.

    The peer is read again under the object's own handle and must equal the one seen when the
    definition resolved: a stale handle, a changed generation or a moved peer is ``partial``; an
    object with no peer is ``unavailable``. Never joined by a synthetic id, a window handle, a name
    or a position.
    """
    try:
        original = tuple(element.state().uia_runtime_id or ())
        live = tuple(element.as_live().state().uia_runtime_id or ())
        process_id = int(element.process_id)
    except (WtkError, OSError, ValueError):
        return None, "partial"
    if not live:
        return None, "unavailable"
    if live != original or process_id <= 0:
        return None, "partial"
    return (process_id, ".".join(map(str, live))), None


def _sensitive(element: WpfElement) -> bool:
    try:
        node = element.ref.type
        return is_sensitive_text(
            element.automation_id, element.class_name, node.name, node.full_name
        )
    except (WtkError, OSError):
        return True


def _window_handle(element: Any) -> int:
    """The top-level window ``element`` is in; 0 when that cannot be read."""
    try:
        if isinstance(element, WpfElement):
            return win32.root_window(element.managed_window_handle)
        for _level in range(50):
            handle = int(element.native_window_handle or 0)
            if handle:
                return win32.root_window(handle)
            element = element.parent()
            if element is None:
                break
    except (WtkError, UIAError, OSError, ValueError):
        pass
    return 0


def _evaluate(
    app: Any,
    binding: Any,
    index: dict[tuple[int, str], list[InspectedNode]],
    deadline: float,
    stopped: Callable[[], bool],
    peers: dict[tuple[int, str], WpfElement],
) -> _Outcome:
    """Resolve ``binding`` once and keep only the members verified in the snapshot.

    ``peers`` keeps the WPF object that first claimed each peer, across bindings: a different
    object claiming the same peer makes the later resolution uncertain. Holding the object keeps
    its handle leased, so resolving the same object again hands out the same handle; a released
    object would come back under a new one and look like a second object.
    """
    try:
        with query_budget(deadline):
            found = resolve_binding(app, binding)
    except Exception as error:
        if getattr(error, "code", None) == "managedNotAllowed":
            return _Outcome(reason="permission-denied")
        return _Outcome(reason=_failure(error).kind)
    outcome = _Outcome()
    uncertain = peerless = absent = False
    for element in found:
        if time.monotonic() >= deadline or stopped():
            uncertain = True
            break
        if isinstance(element, WpfElement):
            key, problem = _peer_key(element)
            if key is None:
                peerless |= problem == "unavailable"
                uncertain |= problem == "partial"
                continue
            held = peers.setdefault(key, element)
            if held is not element and not held.same_as(element):  # two objects claim one peer
                uncertain = True
                continue
            outcome.sensitive |= _sensitive(element)
            evidence = "uia-peer"
        else:
            try:
                key = (int(element.process_id), str(element.runtime_id))
            except (WtkError, OSError, ValueError):
                uncertain = True
                continue
            evidence = "uia"
        candidates = index.get(key, [])
        if not candidates:
            absent = True
            outcome.elsewhere = element
            continue
        if len(candidates) != 1 or key[0] <= 0:
            uncertain = True
            continue
        outcome.hits[key] = evidence
    if uncertain:
        outcome.reason = "partial"
    elif peerless:
        outcome.reason = "unavailable"
    elif absent and not outcome.hits:
        outcome.reason = "not-inspected"
    return outcome


def find_live_duplicates(
    app: App | None,
    coverage: Coverage,
    *,
    window: Matcher | None = None,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    inventory: Inventory | None = None,
    stop: Callable[[], bool] | None = None,
) -> LiveDuplicates:
    """Inspect one window and compare freshly resolved bindings; imports trusted pages.

    Only identities seen in the bounded UI Automation snapshot can form a group. A WPF object
    counts through its automation peer (``identityBasis: uia-peer``); one without a peer is
    excluded as ``unavailable``. Each effective binding is resolved once, with the engine's
    strict semantics, within ``max_seconds``; ``stop`` ends the comparison early (cancellation).
    """
    if app is None or not app.is_running():
        raise AppNotRunningError("The application is not running.")
    stopped = stop or (lambda: False)
    root = coverage.cfg.root.resolve()
    with runtime.config_scope(coverage.cfg), shared_missing_scopes():
        windows = select_windows(app, window)
        inspection = inspect_windows(
            app,
            windows,
            max_depth=50,
            max_nodes=max_nodes,
            max_results=min(max_nodes, MAX_NODES_CEILING),
            with_patterns=False,
        )
        snapshot = _SnapshotApp(app)
        coverage._ensure_fresh(snapshot, sources=True)
        coverage._forget()
        catalogue = coverage.catalogue
        assert catalogue is not None
        deadline = time.monotonic() + max_seconds
        index: dict[tuple[int, str], list[InspectedNode]] = {}
        for node in inspection.nodes:
            if node.view.runtime_id and node.view.process_id > 0:
                index.setdefault((node.view.process_id, node.view.runtime_id), []).append(node)
        overlaps: dict[tuple[int, str], dict[str, list[Any]]] = {}
        evidence: dict[tuple[int, str], set[str]] = {}
        sensitive: set[tuple[int, str]] = set()
        exclusions: list[dict[str, Any]] = []
        others = {
            context.handle: context.title
            for context in map(
                window_context,
                other_windows(app, (item.window.handle for item in inspection.windows)),
            )
        }
        pending = 0
        denied = False
        outcomes: dict[Any, _Outcome] = {}
        peers: dict[tuple[int, str], WpfElement] = {}  # kept alive until the comparison ends
        resolved: set[str] = set()
        for binding in catalogue.bindings:
            key = binding.resolution_key
            target = f"{binding.page_id.split('::', 1)[0]}::{binding.page_path}"
            if key not in outcomes:
                if time.monotonic() >= deadline or stopped():
                    pending += 1
                    exclusions.append({"target": target, "reason": "partial"})
                    continue
                outcomes[key] = _evaluate(snapshot, binding, index, deadline, stopped, peers)
            outcome = outcomes[key]
            if outcome.reason is not None:
                exclusion = {"target": target, "reason": outcome.reason}
                if outcome.reason == "not-inspected" and others:
                    title = others.get(_window_handle(outcome.elsewhere))
                    if title:
                        exclusion["window"] = title
                exclusions.append(exclusion)
                denied |= outcome.reason == "permission-denied"
            for node_key, how in outcome.hits.items():
                overlaps.setdefault(node_key, {}).setdefault(binding.definition_id, []).append(
                    binding
                )
                evidence.setdefault(node_key, set()).add(how)
                if outcome.sensitive:
                    sensitive.add(node_key)
            if outcome.hits:
                resolved.add(binding.definition_id)
        errors = [
            {"file": project_path(e.get("file", ""), root), "reason": "page-import-error"}
            for e in catalogue.errors
        ]
        exclusions.extend(errors)
        for window_report in inspection.windows:
            if window_report.status != "ok":
                exclusions.append({"reason": "unavailable", "window": window_report.window.title})
        if inspection.stats.unreadable:
            exclusions.append({"reason": "unavailable", "count": inspection.stats.unreadable})
        if inventory is not None:
            known = coverage.known_paths()
            for binding in inventory.bindings:
                if (binding.page_id, binding.path) not in known:
                    exclusions.append({"target": binding.target, "reason": "not-loaded"})
        results: list[dict[str, Any]] = []
        for node_key, declarations in overlaps.items():
            if len(declarations) < 2:
                continue
            node = index[node_key][0]
            hidden = bool(node.view.redacted) or node_key in sensitive
            peer = "uia-peer" in evidence[node_key]
            entries: list[dict[str, Any]] = []
            for identifier, bindings in declarations.items():
                declaration = catalogue.definitions[identifier]
                source: dict[str, Any] = {
                    "file": project_path(declaration.file, root),
                    "line": declaration.line,
                }
                if declaration.range is not None:
                    source["range"] = declaration.range
                paths = [_binding(b.to_dict(), root) for b in bindings]
                if hidden:
                    for path in paths:
                        path["locator"] = "[redacted]"
                entries.append(
                    {
                        "definition": {
                            "id": _definition_id(identifier, root),
                            "kind": declaration.kind,
                            "source": source,
                        },
                        "paths": sorted(paths, key=lambda p: p["target"]),
                    }
                )
            entries.sort(
                key=lambda e: (
                    e["definition"]["source"]["file"],
                    e["definition"]["source"]["line"],
                    e["definition"]["id"],
                )
            )
            singles = [entry for entry in entries if entry["definition"]["kind"] != "elements"]
            collections = [entry for entry in entries if entry["definition"]["kind"] == "elements"]
            groups: list[tuple[str, list[dict[str, Any]]]] = []
            if len(singles) > 1:
                groups.append(("duplicate", singles))
            if collections and len(entries) > 1:
                groups.append(("containment", entries))
            # A ref carries the control's name: never hand it out for a hidden control.
            ref = None if hidden and not node.view.redacted else node.ref
            for kind, members in groups:
                group: dict[str, Any] = {
                    "kind": kind,
                    "node": {
                        **({"ref": ref} if ref is not None else {}),
                        "backend": node.view.backend,
                        "controlType": node.view.control_type,
                        "automationId": node.view.automation_id,
                        "name": None if hidden else node.view.name,
                    },
                    "declarations": members,
                    "evidence": "exact",
                    "explanation": (
                        "These definitions reach the same UI Automation peer in this state; "
                        "they may differ in other states."
                        if peer
                        else "These definitions resolve to the same control in this state; "
                        "they may differ in other states."
                    ),
                }
                if peer:
                    group["identityBasis"] = "uia-peer"
                results.append(group)
        # A control can lack a reference (process identity unreadable): never sort on it alone.
        results.sort(
            key=lambda g: (
                g["declarations"][0]["definition"]["source"]["file"],
                g["declarations"][0]["definition"]["source"]["line"],
                [d["definition"]["id"] for d in g["declarations"]],
                g["kind"],
                g["node"].get("ref", ""),
            )
        )
        exclusions.sort(key=lambda e: (e.get("target", e.get("file", "")), e["reason"]))
        diagnostics = tuple(inspection.diagnostics)
        if denied:
            diagnostics += (
                Diagnostic("permission-denied", runtime.MANAGED_NOT_ALLOWED, "warning"),
            )
        total_results = len(results)
        total_exclusions = len(exclusions)
        output_limited = total_results > 1000 or total_exclusions > 1000
        results = results[:1000]
        exclusions = exclusions[:1000]
        partial = bool(
            output_limited
            or pending
            or exclusions
            or not inspection.complete
            or (inventory is not None and not inventory.complete)
        )
        truncation = inspection.truncation or (Truncation("timeout") if pending else None)
        if truncation is None and output_limited:
            truncation = Truncation("max-results", 1000, max(total_results, total_exclusions))
        return LiveDuplicates(
            results,
            exclusions,
            {
                "scope": "inspected-controls",
                "inspectedControls": len(inspection.nodes),
                "resolvedDefinitions": len(resolved),
                "totalGroups": total_results,
                "totalExclusions": total_exclusions,
                "pendingBindings": pending,
                "traversalComplete": inspection.complete,
                "budgetSeconds": max_seconds,
                "windows": [w.to_dict() for w in inspection.windows],
            },
            diagnostics,
            not partial,
            truncation,
            inspection.exit_code,
        )
