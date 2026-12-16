"""Fresh, bounded comparison of declarations against inspected controls."""

# The catalogue currently exposes its batch resolution state only as internal APIs.
# pyright: reportPrivateUsage=false

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from wintestkit import runtime
from wintestkit.backends.element import WpfElement
from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS, _SnapshotApp
from wintestkit.envelope import Truncation, document
from wintestkit.errors import AppNotRunningError
from wintestkit.live.coverage_report import _binding, _definition_id
from wintestkit.live.inspection import (
    DEFAULT_MAX_NODES,
    MAX_NODES_CEILING,
    inspect_windows,
    select_windows,
)
from wintestkit.live.lookup import project_path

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


def find_live_duplicates(
    app: App | None,
    coverage: Coverage,
    *,
    window: Matcher | None = None,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    inventory: Inventory | None = None,
) -> LiveDuplicates:
    """Inspect one window and compare freshly resolved bindings; imports trusted pages.

    Only identities seen in the bounded UI Automation snapshot can form a group. The
    engine resolves each effective binding once, with its normal strict semantics.
    """
    if app is None or not app.is_running():
        raise AppNotRunningError("The application is not running.")
    root = coverage.cfg.root.resolve()
    with runtime.config_scope(coverage.cfg):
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
        nodes: dict[str, list[Any]] = {}
        for node in inspection.nodes:
            if node.view.runtime_id:
                nodes.setdefault(node.view.runtime_id, []).append(node)
        overlaps: dict[str, dict[str, list[Any]]] = {}
        exclusions: list[dict[str, Any]] = []
        pending = 0
        seen: set[Any] = set()
        resolved: set[str] = set()
        for binding in catalogue.bindings:
            key = binding.resolution_key
            target = f"{binding.page_id.split('::', 1)[0]}::{binding.page_path}"
            if key not in seen:
                if time.monotonic() >= deadline:
                    pending += 1
                    exclusions.append({"target": target, "reason": "partial"})
                    continue
                coverage._ids(snapshot, binding)
                seen.add(key)
            ids = coverage._resolved[key]
            failure = coverage._failures.get(key)
            if not ids:
                exclusions.append(
                    {"target": target, "reason": failure.kind if failure else "unresolved"}
                )
                continue
            # A managed identity is not interchangeable with a UI Automation identity.
            if any(isinstance(item, WpfElement) for item in coverage._elements.get(key, ())):
                exclusions.append({"target": target, "reason": "unavailable"})
                continue
            matched = False
            tracked = {item.runtime_id: item for item in coverage._elements.get(key, ())}
            unverified = False
            for node_id in ids:
                candidates = nodes.get(node_id, [])
                if not candidates:
                    continue
                element = tracked.get(node_id)
                if len(candidates) != 1 or element is None:
                    unverified = True
                    continue
                node = candidates[0]
                if element.process_id != node.view.process_id:
                    unverified = True
                    continue
                overlaps.setdefault(node_id, {}).setdefault(binding.definition_id, []).append(
                    binding
                )
                matched = True
            if matched:
                resolved.add(binding.definition_id)
            if unverified:
                exclusions.append({"target": target, "reason": "partial"})
            elif not matched:
                exclusions.append({"target": target, "reason": "not-inspected"})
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
        for node_id, declarations in overlaps.items():
            if len(declarations) < 2:
                continue
            node = nodes[node_id][0]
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
                if node.view.redacted:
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
            for kind, members in groups:
                results.append(
                    {
                        "kind": kind,
                        "node": {
                            **({"ref": node.ref} if node.ref is not None else {}),
                            "backend": node.view.backend,
                            "controlType": node.view.control_type,
                            "automationId": node.view.automation_id,
                            "name": node.view.name,
                        },
                        "declarations": members,
                        "evidence": "exact",
                        "explanation": (
                            "These definitions resolve to the same control in this state; "
                            "they may differ in other states."
                        ),
                    }
                )
        results.sort(
            key=lambda g: (
                g["declarations"][0]["definition"]["source"]["file"],
                g["declarations"][0]["definition"]["source"]["line"],
                g["node"]["ref"],
            )
        )
        exclusions.sort(key=lambda e: (e.get("target", e.get("file", "")), e["reason"]))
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
            inspection.diagnostics,
            not partial,
            truncation,
            inspection.exit_code,
        )
