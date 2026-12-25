"""Without --allow-managed the MCP server refuses the WPF inspector, also for the project's own
pages and the flows it runs; UI Automation answers are unaffected."""

from __future__ import annotations

import time
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("mcp")

from test_duplicates_live import PAGES
from test_flow_cli import Project, project  # noqa: F401  (fixture)
from test_lookup import build_project

from wintestkit import runtime
from wintestkit.mcp_server.failures import ToolFailure
from wintestkit.mcp_server.live import LiveContext


def _call(context: LiveContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return context.call(name, args, time.monotonic() + 30, Event())


@pytest.fixture
def orders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yield build_project(tmp_path, monkeypatch, PAGES)
    runtime.reset()


def test_calls_refuse_managed_inspection_unless_granted(orders, monkeypatch) -> None:
    from wintestkit.live import live_duplicates

    seen: list[str | None] = []
    real = live_duplicates.resolve_binding

    def resolve(app: Any, binding: Any) -> tuple[Any, ...]:
        seen.append(runtime.managed_denial())
        return real(app, binding)

    monkeypatch.setattr(live_duplicates, "resolve_binding", resolve)
    _call(LiveContext(orders.root, lambda cfg: orders.app), "live_duplicates", {"live": True})
    assert seen and set(seen) == {runtime.MANAGED_NOT_ALLOWED}
    seen.clear()
    granted = LiveContext(orders.root, lambda cfg: orders.app, managed=True)
    _call(granted, "live_duplicates", {"live": True})
    assert seen and set(seen) == {None}
    assert runtime.managed_denial() is None  # the refusal ends with the call


def test_refused_routing_never_attaches(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.errors import InspectorUnavailableError

    def attach(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the inspector was attached")

    monkeypatch.setattr(runtime, "_attach_managed", attach)
    with runtime.managed_denied(), pytest.raises(InspectorUnavailableError) as refused:
        runtime.managed_client_for(4242, deadline=time.monotonic() + 1, target_hwnd=None)
    assert refused.value.code == "managedNotAllowed"
    assert "--allow-managed" in str(refused.value)


def test_a_refusal_maps_to_permission_denied() -> None:
    from wintestkit.errors import InspectorUnavailableError
    from wintestkit.mcp_server.failures import from_exception

    error = InspectorUnavailableError(runtime.MANAGED_NOT_ALLOWED, code="managedNotAllowed")
    failure = from_exception("coverage", error)
    assert failure.code == "permission-denied" and failure.flag == "--allow-managed"


def test_validating_a_managed_definition_without_the_grant_is_denied(orders, monkeypatch) -> None:
    from wintestkit.mcp_server import live as mcp_live
    from wintestkit.targets import ElementResult

    refused = ElementResult(
        "error", 1.0, message=runtime.MANAGED_NOT_ALLOWED, code="managedNotAllowed"
    )
    monkeypatch.setattr(
        mcp_live, "check_element", lambda app, loader, target: SimpleNamespace(result=refused)
    )
    context = LiveContext(orders.root, lambda cfg: orders.app)
    with pytest.raises(ToolFailure) as denied:
        _call(context, "validate_locator", {"target": "page.py::Home.first"})
    assert denied.value.code == "permission-denied"


def test_duplicate_references_are_issued_once_and_usable(orders) -> None:
    context = LiveContext(orders.root, lambda cfg: orders.app, managed=True)
    doc = _call(context, "live_duplicates", {"live": True})
    save = [group for group in doc["results"] if group["node"]["name"] == "Save"]
    assert {group["kind"] for group in save} == {"duplicate", "containment"}
    (control,) = {group["node"]["sessionRef"] for group in save}
    assert {group["node"]["ref"] for group in save} == {context.session.lookup(control).portable}
    properties = _call(context, "get_control_properties", {"control": control})
    assert properties["status"] == "ok"


def test_flow_runs_refuse_managed_inspection_unless_granted(
    orders, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit import flows_service
    from wintestkit.flows_service import FlowRun

    passed: list[str | None] = []

    def run_flow(*args: Any, managed_denial: str | None = None, **kwargs: Any) -> FlowRun:
        passed.append(managed_denial)
        raise RuntimeError("stop here")

    monkeypatch.setattr(flows_service, "run_flow", run_flow)
    (orders.root / "flows").mkdir()
    (orders.root / "flows" / "tour.py").write_text("def tour(app):\n    pass\n", encoding="utf-8")
    for managed, expected in ((False, runtime.MANAGED_NOT_ALLOWED), (True, None)):
        context = LiveContext(orders.root, lambda cfg: orders.app, managed=managed)
        with pytest.raises(ToolFailure):
            _call(context, "run_flow", {"target": "flows/tour.py::tour", "arguments": {}})
        assert passed.pop() == expected


def test_the_flow_runner_applies_the_refusal(project: Project) -> None:  # noqa: F811
    from wintestkit import flows_service as service
    from wintestkit.targets import ModuleLoader

    (project.root / "flows" / "probe.py").write_text(
        "from wintestkit import runtime\n\n\ndef probe(app):\n"
        '    print(f"DENIAL={runtime.managed_denial()}")\n',
        encoding="utf-8",
    )
    from wintestkit.config import load_config
    from wintestkit.inventory import build_inventory

    loader = ModuleLoader(load_config(project.root))
    flow = service.find_flow(build_inventory(project.root), "flows/probe.py::probe")
    check = service.validate_flow_arguments(flow, [])
    refused = service.run_flow(project.app, loader, flow, check, managed_denial="Not here.")  # type: ignore[arg-type]
    assert "DENIAL=Not here." in refused.output
    allowed = service.run_flow(project.app, loader, flow, check)  # type: ignore[arg-type]
    assert "DENIAL=None" in allowed.output


# -- validate_locator gives a usable reference for a WPF object ---------------------------------


@pytest.fixture
def fixture_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from test_agent_acceptance import managed_example

    from wintestkit.commands import common

    root = managed_example(tmp_path, monkeypatch)
    yield LiveContext(root, lambda cfg: common.attach_app(cfg), managed=True)
    runtime.reset()


RIGHT = {"target": "pages.py::FixturePage.right.suggestion"}


def test_a_wpf_definition_gets_a_reference_that_round_trips(fixture_app: LiveContext) -> None:
    doc = _call(fixture_app, "validate_locator", RIGHT)
    (evidence,) = doc["results"]
    assert evidence["status"] == "found" and "referenceUnavailable" not in evidence
    assert not str(evidence["element"].get("runtimeId") or "").startswith("wpf:")
    control = evidence["sessionRef"]
    assert fixture_app.session.lookup(control).portable == evidence["ref"]
    assert fixture_app.session.lookup(control).ref.backend == "wpf"  # from the object tree
    properties = _call(fixture_app, "get_control_properties", {"control": control})
    assert properties["status"] == "ok"
    found = _call(fixture_app, "find_existing_definitions", {"control": control})
    bindings = [b["target"] for e in found["results"][0]["exact"] for b in e["bindings"]]
    assert bindings == ["pages.py::FixturePage.right.suggestion"]


def test_a_gone_object_gets_no_reference(fixture_app: LiveContext, monkeypatch) -> None:
    from wintestkit.backends.element import WpfElement

    monkeypatch.setattr(WpfElement, "is_alive", lambda self: False)
    (evidence,) = _call(fixture_app, "validate_locator", RIGHT)["results"]
    assert evidence["status"] == "found" and evidence["referenceUnavailable"] is True
    assert "sessionRef" not in evidence


def test_a_cut_short_walk_gives_no_reference(fixture_app: LiveContext, monkeypatch) -> None:
    from wintestkit.mcp_server import live as mcp_live

    real = mcp_live.inspect_windows
    monkeypatch.setattr(
        mcp_live,
        "inspect_windows",
        lambda app, windows, **kwargs: real(app, windows, **{**kwargs, "max_nodes": 2}),
    )
    (evidence,) = _call(fixture_app, "validate_locator", RIGHT)["results"]
    assert evidence["referenceUnavailable"] is True and "sessionRef" not in evidence


def test_a_cancelled_validation_issues_no_reference(fixture_app: LiveContext) -> None:
    cancelled = Event()
    cancelled.set()
    doc = fixture_app.call("validate_locator", RIGHT, time.monotonic() + 30, cancelled)
    (evidence,) = doc["results"]
    assert evidence["referenceUnavailable"] is True and len(fixture_app.session) == 0
