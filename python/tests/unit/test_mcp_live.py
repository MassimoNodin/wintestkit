"""MCP live calls against an in-memory client and a fake application."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")
import anyio
from fakes import FakeApp, FakeElement, stabilize
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from wintestkit.mcp_server.permissions import Permissions
from wintestkit.mcp_server.server import create_server


@pytest.fixture(autouse=True)
def _fake_process_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from wintestkit.live import generations, inspection

    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")
    monkeypatch.setattr(generations, "root_override", tmp_path / "navigation")


def test_live_tools_and_reference_lifetime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.engine import query

    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\nbackend = 'uia'\n", encoding="utf-8"
    )
    (tmp_path / "pages.py").write_text(
        "from wintestkit import Page, Window, Element\n"
        "class OrderPage(Page):\n"
        "    window = Window('Name', 'Orders')\n"
        "    save = Element('AutomationId', 'save')\n",
        encoding="utf-8",
    )
    window = stabilize(
        FakeElement("Window", "Orders", children=[FakeElement("Button", "Save", "save", "Button")])
    )
    app = FakeApp([window])
    server, close = create_server(
        tmp_path,
        Permissions.from_flags(allow_inspect=True, trust_project=True),
        factory=lambda cfg: app,
    )

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                names = {item.name for item in (await session.list_tools()).tools}
                assert {
                    "inspect_window",
                    "find_controls",
                    "get_control_properties",
                    "validate_locator",
                    "list_open_pages",
                } <= names
                found = await session.call_tool(
                    "find_controls", {"automationId": "save", "detail": "full"}
                )
                assert found.structured_content is not None
                node = found.structured_content["results"][0]
                for ref in (node["ref"], node["sessionRef"]):
                    props = await session.call_tool("get_control_properties", {"control": ref})
                    assert props.structured_content is not None
                    assert props.structured_content["results"][0]["automationId"] == "save"
                for tool, arguments in (
                    ("find_existing_definitions", {"control": node["sessionRef"]}),
                    ("suggest_locator", {"control": node["ref"]}),
                    (
                        "validate_locator",
                        {"control": node["sessionRef"], "locator": {"automationId": "save"}},
                    ),
                    ("coverage", {}),
                    ("find_duplicates", {"live": True}),
                ):
                    response = await session.call_tool(tool, arguments)
                    assert response.structured_content is not None
                    assert response.structured_content.get("status") != "error", (
                        tool,
                        response.structured_content,
                    )
                pattern = await session.call_tool(
                    "validate_locator",
                    {
                        "control": node["sessionRef"],
                        "locator": {
                            "names": ["AutomationId", "Name"],
                            "values": ["save", {"regex": "^SAVE$", "flags": "i"}],
                        },
                    },
                )
                assert pattern.structured_content is not None
                assert pattern.structured_content["results"][0]["sameTarget"] is True
                invalid = await session.call_tool(
                    "validate_locator",
                    {"control": node["sessionRef"], "locator": {"UnknownProperty": "x"}},
                )
                assert (
                    invalid.structured_content is not None
                    and invalid.structured_content["error"]["code"] == "invalid-arguments"
                )
                managed = await session.call_tool(
                    "validate_locator",
                    {"control": node["sessionRef"], "locator": {"WPFControlName": "save"}},
                )
                assert (
                    managed.structured_content is not None
                    and managed.structured_content["error"]["flag"] == "--allow-managed"
                )
                inspected = await session.call_tool("inspect_window", {})
                assert inspected.structured_content is not None
                assert len(inspected.structured_content["results"]) == 2
                checked = await session.call_tool(
                    "validate_locator", {"target": "pages.py::OrderPage.save"}
                )
                assert checked.structured_content is not None
                assert checked.structured_content["passed"], str(
                    checked.structured_content["results"]
                )
                assert checked.structured_content["results"][0]["ref"].startswith("wtkref1.")
                assert checked.structured_content["results"][0]["sessionRef"].startswith("ctl-")
                pages = await session.call_tool("list_open_pages", {})
                assert pages.structured_content is not None
                assert pages.structured_content["results"][0]["status"] == "present"
                (tmp_path / "pages.py").write_text(
                    (tmp_path / "pages.py").read_text() + "\n# changed\n"
                )
                for ref in (node["sessionRef"], node["ref"]):
                    stale = await session.call_tool("get_control_properties", {"control": ref})
                    assert stale.structured_content is not None
                    assert stale.structured_content["error"]["code"] == "stale"
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()
    assert not any(t.name.startswith("wtk-mcp-desktop") for t in threading.enumerate())


@pytest.mark.parametrize(
    ("flags", "visible"),
    [
        ({}, set()),
        ({"allow_inspect": True}, {"inspect_window", "find_controls", "get_control_properties"}),
        ({"allow_managed": True}, {"inspect_window", "find_controls", "get_control_properties"}),
        ({"trust_project": True}, set()),
        (
            {"allow_inspect": True, "trust_project": True},
            {
                "inspect_window",
                "find_controls",
                "get_control_properties",
                "validate_locator",
                "list_open_pages",
            },
        ),
        (
            {"allow_managed": True, "trust_project": True, "allow_run_flow": True},
            {
                "inspect_window",
                "find_controls",
                "get_control_properties",
                "validate_locator",
                "list_open_pages",
            },
        ),
    ],
)
def test_permission_matrix(tmp_path: Path, flags: dict[str, bool], visible: set[str]) -> None:
    permissions = Permissions.from_flags(**flags)
    server, close = create_server(tmp_path, permissions)

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                names = {item.name for item in (await session.list_tools()).tools}
                live_names = {
                    "inspect_window",
                    "find_controls",
                    "get_control_properties",
                    "validate_locator",
                    "list_open_pages",
                }
                assert names & live_names == visible
                advanced = {"find_existing_definitions", "suggest_locator", "coverage"}
                assert names & advanced == (
                    advanced if permissions.inspect and permissions.trust else set()
                )
                assert ("run_flow" in names) == permissions.run_flow
                for tool_name in advanced | {"run_flow"}:
                    expected = (
                        permissions.inspect
                        and permissions.trust
                        and (tool_name != "run_flow" or permissions.run_flow)
                    )
                    if not expected:
                        response = await session.call_tool(tool_name, {})
                        assert response.structured_content is not None
                        assert response.structured_content["error"]["code"] == "permission-denied"
                if not (permissions.inspect and permissions.trust):
                    response = await session.call_tool("find_duplicates", {"live": True})
                    assert response.structured_content is not None
                    assert response.structured_content["error"]["code"] == "permission-denied"
                for name in live_names - visible:
                    response = await session.call_tool(name, {})
                    assert response.structured_content is not None
                    assert response.structured_content["error"]["code"] == "permission-denied"
                if permissions.inspect and not permissions.managed:
                    response = await session.call_tool("inspect_window", {"backend": "wpf"})
                    assert response.structured_content is not None
                    assert response.structured_content["error"]["flag"] == "--allow-managed"
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()


def test_timeout_discards_late_result_and_worker_recovers(tmp_path: Path) -> None:
    import time

    window = stabilize(FakeElement("Window", "Orders"))
    app = FakeApp([window])
    first = True

    def factory(cfg: object) -> FakeApp:
        nonlocal first
        if first:
            first = False
            time.sleep(0.2)
        return app

    server, close = create_server(
        tmp_path, Permissions.from_flags(allow_inspect=True), factory=factory, deadline=0.05
    )

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                result = await session.call_tool("inspect_window", {})
                assert result.structured_content is not None
                assert result.structured_content["error"]["code"] == "timeout"
                await anyio.sleep(0.25)
                result = await session.call_tool("inspect_window", {"detail": "full"})
                assert result.structured_content is not None
                assert result.structured_content["results"][0]["name"] == "Orders"
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()


def test_eviction_and_restart_are_stale(tmp_path: Path) -> None:
    from wintestkit.live.inspection import inspect_windows
    from wintestkit.live.refs import TargetRef
    from wintestkit.mcp_server.failures import ToolFailure
    from wintestkit.mcp_server.session import Session

    window = stabilize(FakeElement("Window", "Orders", children=[FakeElement("Button", "Save")]))
    nodes = inspect_windows(FakeApp([window]), [window]).nodes
    session = Session(max_refs=1)
    session.observe_application(((1, "one"),))
    first = session.issue(TargetRef.decode(nodes[0].ref))
    second = session.issue(TargetRef.decode(nodes[1].ref))
    with pytest.raises(ToolFailure) as evicted:
        session.lookup(first)
    assert evicted.value.code == "stale"
    session.observe_application(((2, "two"),))
    with pytest.raises(ToolFailure) as restarted:
        session.lookup(second)
    assert restarted.value.code == "stale"
    assert restarted.value.extra["staleReason"] == "app-restarted"


def test_unknown_expired_and_outside_references_are_stale(tmp_path: Path) -> None:
    from wintestkit.live.inspection import inspect_windows
    from wintestkit.live.refs import TargetRef
    from wintestkit.mcp_server.failures import ToolFailure
    from wintestkit.mcp_server.session import Session

    window = stabilize(FakeElement("Window", "Orders", children=[FakeElement("Button", "Save")]))
    nodes = inspect_windows(FakeApp([window]), [window]).nodes
    now = [1000.0]
    session = Session(max_age=60, clock=lambda: now[0])
    issued = session.issue(TargetRef.decode(nodes[1].ref))
    portable = session.lookup(issued).portable
    assert session.lookup_ref(portable).id == issued  # issued here: accepted
    for unknown in ("ctl-0000-1", "ctl-nope"):
        with pytest.raises(ToolFailure) as failure:
            session.lookup(unknown)
        assert failure.value.code == "stale"
    with pytest.raises(ToolFailure) as outside:  # a ref from `wtk inspect`, never issued here
        session.lookup_ref(nodes[1].ref)
    assert outside.value.code == "stale"
    with pytest.raises(ToolFailure) as earlier:  # a ref issued by an earlier session
        Session(max_age=60, clock=lambda: now[0]).lookup_ref(portable)
    assert earlier.value.code == "stale"
    now[0] += 61
    with pytest.raises(ToolFailure) as expired:
        session.lookup(issued)
    assert expired.value.code == "stale"


def test_cancelled_client_does_not_publish_late_result(tmp_path: Path) -> None:
    import time

    window = stabilize(FakeElement("Window", "Orders"))
    app = FakeApp([window])
    first = True

    def factory(cfg: object) -> FakeApp:
        nonlocal first
        if first:
            first = False
            time.sleep(0.2)
        return app

    server, close = create_server(
        tmp_path, Permissions.from_flags(allow_inspect=True), factory=factory, deadline=2
    )

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                with anyio.move_on_after(0.05) as scope:
                    await session.call_tool("inspect_window", {})
                assert scope.cancel_called
                await anyio.sleep(0.25)
                result = await session.call_tool("inspect_window", {"detail": "full"})
                assert result.structured_content is not None
                assert result.structured_content["results"][0]["name"] == "Orders"
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()


def test_managed_peerless_references(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_live_inspection import _objects, _wpf_tree  # pyright: ignore[reportPrivateUsage]

    fake = _objects(monkeypatch, _wpf_tree())
    monkeypatch.setattr(fake.app, "main_window", lambda: fake.windows[0])
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\nbackend = 'uia'\n")
    server, close = create_server(
        tmp_path, Permissions.from_flags(allow_managed=True), factory=lambda cfg: fake.app
    )

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                result = await session.call_tool(
                    "inspect_window", {"backend": "wpf", "detail": "full"}
                )
                assert result.structured_content is not None
                nodes = result.structured_content["results"]
                assert nodes and nodes[0]["peerless"]
                found = await session.call_tool(
                    "find_controls", {"backend": "wpf", "search": "saveButton", "detail": "full"}
                )
                assert found.structured_content is not None
                node = found.structured_content["results"][0]
                for ref in (node["ref"], node["sessionRef"]):
                    props = await session.call_tool("get_control_properties", {"control": ref})
                    assert props.structured_content is not None
                    assert props.structured_content["results"][0]["peerless"]
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()


def test_flow_once_invalidates_existing_references(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from wintestkit import flows_service

    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\nbackend = 'uia'\n")
    flows = tmp_path / "flows"
    flows.mkdir()
    (flows / "tour.py").write_text("def tour(app, count: int):\n    pass\n")
    window = stabilize(
        FakeElement("Window", "Orders", children=[FakeElement("Button", "Save", "save", "Button")])
    )
    calls: list[int] = []

    def execute(
        app: object,
        loader: object,
        flow: object,
        check: Any,
        *,
        timeout: float,
        cancel: Any = None,
        managed_denial: str | None = None,
    ) -> Any:
        calls.append(check.values["count"])
        return SimpleNamespace(
            passed=True,
            to_dict=lambda: {"invalidated": {"references": True, "reinspect": "inspect_window"}},
        )

    monkeypatch.setattr(flows_service, "run_flow", execute)
    server, close = create_server(
        tmp_path,
        Permissions.from_flags(allow_inspect=True, trust_project=True, allow_run_flow=True),
        factory=lambda cfg: FakeApp([window]),
    )

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                found = await session.call_tool("inspect_window", {"detail": "full"})
                assert found.structured_content is not None
                ref = found.structured_content["results"][0]["sessionRef"]
                invalid = await session.call_tool(
                    "run_flow", {"target": "flows/tour.py::tour", "arguments": {}}
                )
                assert (
                    invalid.structured_content is not None
                    and invalid.structured_content["error"]["code"] == "invalid-arguments"
                )
                result = await session.call_tool(
                    "run_flow", {"target": "flows/tour.py::tour", "arguments": {"count": 2}}
                )
                assert result.structured_content is not None and result.structured_content["passed"]
                stale = await session.call_tool("get_control_properties", {"control": ref})
                assert (
                    stale.structured_content is not None
                    and stale.structured_content["error"]["code"] == "stale"
                )
                assert calls == [2]
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()


def test_candidate_locator_parser() -> None:
    import re

    from wintestkit.mcp_server.failures import ToolFailure
    from wintestkit.mcp_server.locator import candidate_locator

    parsed = candidate_locator(
        {
            "names": ["AutomationId", "Name"],
            "values": ["save", {"regex": "^SAVE$", "flags": "i"}],
            "depth": 2,
        }
    )
    assert parsed.automation_id == "save" and parsed.depth == 2
    assert isinstance(parsed.name, re.Pattern) and parsed.name.search("save")
    assert candidate_locator({"HelpText": "help"}).where == (("HelpText", "help"),)
    for invalid in (
        {"unknown": "x"},
        {"Name": {"regex": "x", "code": "x"}},
        {"names": ["Name"], "values": []},
        {"index": -1},
        {"Name": {"regex": "x", "flags": "z"}},
        {"Name": {"regex": "["}},
    ):
        with pytest.raises(ToolFailure, match="known UIA"):
            candidate_locator(invalid)


def test_untrusted_calls_never_touch_managed_or_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit import flows_service, runtime
    from wintestkit.mcp_server.registry import LIVE_SCHEMAS, TOOLS

    marker = tmp_path / "imported"
    (tmp_path / "poison.py").write_text(f"open({str(marker)!r}, 'w').write('bad')\n")

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("untrusted tool accessed runtime")

    monkeypatch.setattr(runtime, "require_managed", forbidden)
    monkeypatch.setattr(flows_service, "run_flow", forbidden)
    server, close = create_server(tmp_path, Permissions(), factory=forbidden)

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                names = {item.name for item in (await session.list_tools()).tools}
                assert names == {item.name for item in TOOLS}
                for name in LIVE_SCHEMAS:
                    result = await session.call_tool(name, {})
                    assert result.structured_content is not None
                    assert result.structured_content["error"]["code"] == "permission-denied"
                result = await session.call_tool("find_duplicates", {"live": True})
                assert (
                    result.structured_content is not None
                    and result.structured_content["error"]["code"] == "permission-denied"
                )
                for name, args in (
                    ("search_definitions", {}),
                    ("describe_page", {"target": "poison.py::Page"}),
                    ("find_usages", {"target": "poison.py::Page.member"}),
                    ("find_duplicates", {}),
                    ("lint", {}),
                    ("list_flows", {}),
                ):
                    await session.call_tool(name, args)
                assert not marker.exists()
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()
