"""Session-scoped live tools. All methods run on the desktop worker."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from typing import Any, cast

from wintestkit import envelope, runtime
from wintestkit.backends.element import WpfElement
from wintestkit.commands.common import attach_app
from wintestkit.config import load_config
from wintestkit.errors import WtkError
from wintestkit.inventory import build_inventory, source_revision
from wintestkit.live.inspection import app_pids, inspect_windows, process_start, search_windows
from wintestkit.live.nodes import (
    Backend,
    NodeFilter,
    is_sensitive_text,
    parse_control_type,
    parse_matcher,
)
from wintestkit.live.refs import REF_PREFIX, TargetRef
from wintestkit.live.targets import resolve_ref
from wintestkit.mcp_server.failures import ToolFailure, permission_denied
from wintestkit.mcp_server.permissions import FLAGS
from wintestkit.mcp_server.session import Session
from wintestkit.targets import ModuleLoader, check_element, page_presence, parse_target


class LiveContext:
    """``managed`` says whether the user granted the WPF inspector (``--allow-managed``); without
    it every call and flow run refuses managed inspection, also for the project's own pages."""

    def __init__(
        self, root: Path, factory: Callable[[Any], Any] = attach_app, *, managed: bool = False
    ) -> None:
        self.root = root
        self.factory = factory
        self.managed = managed
        self.session = Session()
        self.cfg: Any = None
        self.app: Any = None
        self.loader: Any = None

    def mark_navigated(self) -> None:
        self.session.mark_navigated()

    def prepare(self) -> None:
        changed = self.session.observe_revision(source_revision(self.root))
        if self.cfg is None or changed:
            if changed and self.loader is not None:
                self.loader.refresh(force=True)
            self.cfg = load_config(self.root)
            self.loader = None
        # Attach again each time to notice a changed process group; never launch.
        self.app = self.factory(self.cfg)
        pids = app_pids(self.app)
        if pids is not None:
            self.session.observe_application(
                tuple(sorted((pid, process_start(pid)) for pid in pids))
            )

    def close(self) -> None:
        self.app = None
        self.loader = None
        runtime.close_inspector_sessions()

    def call(
        self, name: str, args: dict[str, Any], deadline: float, cancelled: Event
    ) -> dict[str, Any]:
        with nullcontext() if self.managed else runtime.managed_denied():
            return self._call(name, args, deadline, cancelled)

    def _call(
        self, name: str, args: dict[str, Any], deadline: float, cancelled: Event
    ) -> dict[str, Any]:
        if name == "run_flow":
            return self.run_flow(args, deadline, cancelled)
        self.prepare()
        if name in ("inspect_window", "find_controls"):
            return self.inspect(name, args, deadline, cancelled)
        if name == "get_control_properties":
            return self.properties(args)
        if self.loader is None:
            self.loader = ModuleLoader(self.cfg)
        if name in (
            "find_existing_definitions",
            "suggest_locator",
            "coverage",
            "live_duplicates",
        ) or (name == "validate_locator" and "control" in args):
            return self.analysis(name, args, deadline, cancelled)
        if name == "validate_locator":
            target = parse_target(args["target"], self.root, require_qualname=True)
            if not target.file.is_relative_to(self.root.resolve()):
                raise ToolFailure("outside-project", "Choose a target inside the project.")
            info = self.loader.classify(target)
            if info.kind != "element":
                raise ToolFailure("not-an-element", "Choose an existing element binding.")
            result = check_element(self.app, self.loader, target)
            if result.result.code == "managedNotAllowed":
                raise permission_denied("validate_locator", ("managed",), (FLAGS["managed"],))
            evidence = result.result.to_dict()
            element = result.result.uia
            if element is not None and not cancelled.is_set():
                ref = (
                    self._object_ref(element, deadline)
                    if isinstance(element, WpfElement)
                    else self._control_ref(element, deadline)
                )
                if ref is not None and not cancelled.is_set():
                    entry_id = self.session.issue(TargetRef.decode(ref))
                    evidence["ref"] = self.session.lookup(entry_id).portable
                    evidence["sessionRef"] = entry_id
                else:
                    evidence["referenceUnavailable"] = True
            elif result.result.status == "found":
                evidence["referenceUnavailable"] = True
            if isinstance(element, WpfElement):
                shown = evidence.get("element")
                if isinstance(shown, dict):
                    shown = cast(dict[str, Any], shown)
                    if str(shown.get("runtimeId") or "").startswith("wpf:"):
                        shown["runtimeId"] = None  # a session-local id, never shown
                    if _sensitive_object(element):
                        shown["name"] = None
            return envelope.document(
                "check",
                results=[evidence],
                target=info.target,
                targetKind=info.kind,
                passed=result.result.status == "found",
            )
        inventory = build_inventory(self.root)
        pages = [
            (self.root / p.file, p.qualname) for p in inventory.pages.values() if not p.is_component
        ]
        results = page_presence(
            self.app,
            self.loader,
            pages,
            stop=lambda: cancelled.is_set() or time.monotonic() >= deadline,
        )
        complete = len(results) == len(pages) and inventory.complete
        return envelope.document(
            "list_open_pages",
            results=[p.to_dict() for p in results],
            complete=complete,
            diagnostics=inventory.diagnostics,
        )

    def _control_ref(self, element: Any, deadline: float) -> str | None:
        """A portable reference to a UI Automation control: a fresh traversal supplies the
        window and ancestors it needs. ``None`` unless exactly one control is that element."""
        with runtime.config_scope(self.cfg):
            snapshot = inspect_windows(
                self.app,
                list(self.app.top_level_windows()),
                max_nodes=2000,
                max_results=500,
                max_seconds=max(0.001, deadline - time.monotonic()),
            )
        matches = [
            node
            for node in snapshot.nodes
            if node.element is not None and node.element.same_as(element)
        ]
        return matches[0].ref if len(matches) == 1 else None

    def _object_ref(self, element: WpfElement, deadline: float) -> str | None:
        """A portable reference to a WPF object, from its label path in a fresh object-tree walk.

        ``None`` (no reference) when the walk was cut short, the object is gone, or not exactly
        one object of the same process is the same handle.
        """
        windows = [w for w in self.app.top_level_windows() if w.framework_id == "WPF"]
        if not windows:
            return None
        with runtime.config_scope(self.cfg):
            snapshot = inspect_windows(
                self.app,
                windows,
                backend="wpf",
                max_nodes=2000,
                max_results=500,
                max_seconds=max(0.001, deadline - time.monotonic()),
            )
            if snapshot.truncation is not None or not snapshot.complete:
                return None
            matches = [
                node
                for node in snapshot.nodes
                if isinstance(node.element, WpfElement)
                and node.element.process_id == element.process_id
                and node.element.same_as(element)
            ]
            if len(matches) != 1 or matches[0].ref is None:
                return None
            try:
                alive = element.is_alive()
            except WtkError:
                alive = False
        return matches[0].ref if alive else None

    def entry(self, text: str) -> Any:
        return (
            self.session.lookup_ref(text)
            if text.startswith(REF_PREFIX)
            else self.session.lookup(text)
        )

    def issue_results(self, doc: dict[str, Any]) -> None:
        """Issue a session entry for every reference in ``doc`` (one per distinct reference)."""
        issued: dict[str, str] = {}

        def visit(value: Any) -> None:
            if isinstance(value, dict):
                item = cast(dict[str, Any], value)
                ref = item.get("ref")
                if isinstance(ref, str) and ref.startswith(REF_PREFIX):
                    if ref not in issued:
                        issued[ref] = self.session.issue(TargetRef.decode(ref))
                    entry_id = issued[ref]
                    item["sessionRef"] = entry_id
                    item["ref"] = self.session.lookup(entry_id).portable
                elif "ref" in item and ref is None:
                    item["referenceUnavailable"] = True
                for child in item.values():
                    visit(child)
            elif isinstance(value, list):
                for child in cast(list[Any], value):
                    visit(child)

        visit(doc)

    def run_flow(self, args: dict[str, Any], deadline: float, cancelled: Event) -> dict[str, Any]:
        from wintestkit import flows_service as service

        inv = build_inventory(self.root)
        try:
            flow = service.find_flow(inv, args["target"])
        except service.FlowLookupError as exc:
            raise ToolFailure(exc.code, str(exc)) from exc
        reason = service.not_runnable_reason(flow)
        if reason:
            raise ToolFailure("not-runnable", reason)
        check = service.validate_flow_arguments(flow, args.get("arguments", {}))
        if not check.ok:
            raise ToolFailure(
                "invalid-arguments",
                "Flow arguments are invalid.",
                details=[i.to_dict() for i in check.issues],
            )
        if cancelled.is_set():
            raise ToolFailure("cancelled", "The call was cancelled.")
        self.prepare()
        if cancelled.is_set() or time.monotonic() >= deadline:
            raise ToolFailure("cancelled", "The call ended before the flow started.")
        if self.loader is None:
            self.loader = ModuleLoader(self.cfg)
        # Invalidate before execution, including while a timed-out call is still running.
        self.mark_navigated()
        try:
            result = service.run_flow(
                self.app,
                self.loader,
                flow,
                check,
                timeout=max(0.001, min(service.MAX_TIMEOUT_SECONDS, deadline - time.monotonic())),
                cancel=cancelled,
                managed_denial=None if self.managed else runtime.MANAGED_NOT_ALLOWED,
            )
        except Exception as exc:
            raise ToolFailure(
                "failure",
                "The flow could not finish; earlier references are stale.",
                recovery="Inspect the window again before using live references.",
            ) from exc
        return envelope.document(
            "flow run", results=[result.to_dict()], flow=flow.id, passed=result.passed
        )

    def analysis(
        self, name: str, args: dict[str, Any], deadline: float, cancelled: Event
    ) -> dict[str, Any]:
        from wintestkit.commands import locate, suggest
        from wintestkit.coverage import Coverage
        from wintestkit.live.coverage_report import coverage_report
        from wintestkit.live.live_duplicates import find_live_duplicates
        from wintestkit.live.lookup import lookup_target, suggest_for_target, validate_locator
        from wintestkit.live.targets import TargetSpec

        coverage = Coverage(self.loader, self.cfg)
        inventory = build_inventory(self.root)
        budget = max(0.001, min(args.get("budget", 10.0), deadline - time.monotonic()))
        if name == "live_duplicates":
            doc = find_live_duplicates(
                self.app, coverage, inventory=inventory, max_seconds=budget, stop=cancelled.is_set
            ).to_document()
            if not cancelled.is_set():
                self.issue_results(doc)
            return doc
        entry = self.entry(args["control"]) if "control" in args else None
        if name == "coverage":
            page = (
                parse_target(args["page"], self.root, require_qualname=True)
                if "page" in args
                else None
            )
            if page is not None and not page.file.is_relative_to(self.root.resolve()):
                raise ToolFailure("outside-project", "Choose a page inside the project.")
            report = coverage_report(
                self.app,
                coverage,
                window=parse_matcher(args["window"], "window") if "window" in args else None,
                page=page,
                ref=entry.ref if entry else None,
                backend=cast(Backend, args.get("backend", "uia")),
                inventory=inventory,
                max_nodes=args.get("maxNodes", 2000),
                max_depth=args.get("maxDepth", 20),
                max_seconds=budget,
                everything=args.get("all", False),
            )
            doc = report.to_document(limit=args.get("limit", 500))
            if not cancelled.is_set():
                self.issue_results(doc)
            return doc
        assert entry is not None
        spec = TargetSpec(ref=entry.ref)
        if name == "validate_locator":
            with runtime.config_scope(self.cfg):
                resolution = resolve_ref(self.app, entry.ref)
            if resolution.status != "exact" or resolution.node is None:
                raise ToolFailure(
                    "stale", "The control is no longer valid.", recovery="Inspect the window again."
                )
            from wintestkit.mcp_server.locator import candidate_locator

            locator = candidate_locator(args["locator"])

            validation = validate_locator(self.app, resolution.node, locator, coverage)
            return envelope.document("validate_locator", results=[validation.to_dict()])
        if name == "find_existing_definitions":
            result = lookup_target(
                self.app, spec, coverage, inventory=inventory, ownership=True, max_seconds=budget
            )
            item = locate.lookup_item(result)
            doc = locate.lookup_document(
                "locate", spec, result, item, found=bool(result.exact or result.candidates)
            )[0]
        else:
            suggestion = suggest_for_target(
                self.app,
                spec,
                coverage,
                inventory=inventory,
                new=args.get("new", False),
                max_seconds=budget,
            )
            doc = suggest._document(spec, suggestion)[0]  # pyright: ignore[reportPrivateUsage]
        if not cancelled.is_set():
            self.issue_results(doc)
        return doc

    def inspect(
        self, name: str, args: dict[str, Any], deadline: float, cancelled: Event
    ) -> dict[str, Any]:
        def matcher(key: str) -> Any:
            return parse_matcher(args[key], key) if key in args else None

        filters = NodeFilter(
            automation_id=matcher("automationId"),
            name=matcher("name"),
            control_type=parse_control_type(args["controlType"]) if "controlType" in args else None,
            class_name=matcher("className"),
            search=args.get("search"),
        )
        if name == "find_controls" and not filters.active:
            raise ToolFailure("invalid-arguments", "Provide at least one control filter.")
        backend = cast(Backend, args.get("backend", "uia"))
        with runtime.config_scope(self.cfg):
            result = search_windows(
                self.app,
                matcher("window"),
                backend=backend,
                filters=filters,
                max_nodes=args.get("maxNodes", 2000),
                max_depth=args.get("maxDepth", 20),
                max_results=args.get("maxResults", 500),
                max_seconds=max(0.001, deadline - time.monotonic()),
            )
        doc = result.to_document("inspect")
        if not cancelled.is_set():
            self.issue_results(doc)
            for item in doc["results"]:
                if not item.get("ref"):
                    item["referenceUnavailable"] = True
        return doc

    def properties(self, args: dict[str, Any]) -> dict[str, Any]:
        text = args["control"]
        entry = (
            self.session.lookup_ref(text)
            if text.startswith(REF_PREFIX)
            else self.session.lookup(text)
        )
        with runtime.config_scope(self.cfg):
            resolution = resolve_ref(self.app, entry.ref)
        if resolution.status != "exact" or resolution.node is None:
            raise ToolFailure(
                "stale",
                "The control reference is no longer valid.",
                recovery="Inspect the window again and use the new reference.",
            )
        data = resolution.node.to_dict()
        data["ref"] = entry.portable
        data["sessionRef"] = entry.id
        return envelope.document("get_control_properties", results=[data])


def _sensitive_object(element: WpfElement) -> bool:
    try:
        kind = element.ref.type
        return is_sensitive_text(
            element.automation_id, element.class_name, kind.name, kind.full_name
        )
    except WtkError:
        return True
