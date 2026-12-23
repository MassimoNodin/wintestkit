"""Real server results satisfy each method contract."""

import json
from pathlib import Path
from typing import Any

import pytest
from rpc_support import make_server, request


def test_stopped_app_definitions_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, validate: Any
) -> None:
    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    node = server._register(button)
    monkeypatch.setattr(server, "_app", lambda required=True: None)
    result = request(server, output, "inspect.definitions", {"nodeId": node["nodeId"]})["result"]
    validate("rpc.schema.json", "InspectDefinitionsResult", result)
    assert result["appRunning"] is False
    assert result["pageCount"] == 1


def test_mounted_component_definitions_and_coverage_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, validate: Any
) -> None:
    from fakes import FakeApp

    from wintestkit import runtime

    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    try:
        server, output, _button = make_server(tmp_path, monkeypatch)
        (tmp_path / "page.py").write_text(
            "from wintestkit import Button, Element, Page, Window\n\n\n"
            "class Box(Page):\n"
            '    root = Element("AutomationId", "Left")\n'
            '    ok = Button("Name", "OK", validate=False)\n\n\n'
            "class Main(Page):\n"
            '    window = Window("Name", "Demo")\n'
            "    left = Box()\n"
            '    right = Box(root=Element("AutomationId", "Right"))\n',
            encoding="utf-8",
        )
        from rpc_support import RpcElement

        right = RpcElement("Group", automation_id="Right", children=[RpcElement("Button", "OK")])
        left = RpcElement("Group", automation_id="Left", children=[RpcElement("Button", "OK")])
        server.app = FakeApp([RpcElement("Window", "Demo", children=[left, right])])
        request(server, output, "initialize", {"root": str(tmp_path)})
        node = server._register(right.children_list[0])
        result = request(server, output, "inspect.definitions", {"nodeId": node["nodeId"]})[
            "result"
        ]
        validate("rpc.schema.json", "InspectDefinitionsResult", result)
        (match,) = result["definitions"]
        assert match["pages"] == ["Main.right.ok"]
        assert match["override"]["keyword"] == "root"
        assert match["bindings"][0]["pageId"] == "page.py::Main"
        coverage = request(server, output, "inspect.coverage", {"nodeIds": [node["nodeId"]]})
        validate("rpc.schema.json", "InspectCoverageResult", coverage["result"])
        assert coverage["result"]["covered"][node["nodeId"]]["bindingCount"] == 1
    finally:
        runtime.reset()


def test_rpc_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, validate: Any) -> None:
    from wintestkit.engine import spy
    from wintestkit.engine.box_layout import Level, Name, combine
    from wintestkit.uia import win32

    server, output, button = make_server(tmp_path, monkeypatch)

    class FakeSpy:
        def __init__(
            self, hover: Any, pick: Any, cancel: Any, process_filter: Any, **kwargs: Any
        ) -> None:
            from wintestkit.server import _SpyTarget

            self.hover, self.pick, self.cancel = hover, pick, cancel
            self.target = _SpyTarget(button, extra={"point": {"x": 1, "y": 2}})

        def start(self) -> None:
            self.hover(button)
            self.pick(self.target)

        def stop(self) -> None:
            pass

    monkeypatch.setattr(spy, "SpySession", FakeSpy)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd)
    level = Level(Name("Button", "OK"), button.rect, True, button.runtime_id)
    monkeypatch.setattr(server._parent_boxes, "show", lambda *args: tuple(combine([level])))
    initialization = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    validate("rpc.schema.json", "InitializeResult", initialization)
    node = server._register(button)
    validate("rpc.schema.json", "NodeInfo", node)
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "spy.start"})
    definitions = {"spy.hover": "SpyHoverNotification", "spy.picked": "SpyPickedNotification"}
    for response in map(json.loads, output.getvalue().splitlines()):
        validate(
            "rpc.schema.json",
            definitions[response["method"]] if "method" in response else "SpyStartResult",
            response.get("params", response.get("result")),
        )
    output.seek(0)
    output.truncate()
    server.notify("spy.cancelled", {})
    validate("rpc.schema.json", "SpyCancelledNotification", json.loads(output.getvalue())["params"])
    output.seek(0)
    output.truncate()
    methods = [
        ("discover", {}, "DiscoverResult"),
        ("app.status", {}, "AppStatusResult"),
        ("app.launch", {}, "AppLaunchResult"),
        ("app.processes", {}, "AppProcessesResult"),
        ("app.processes", {"background": True}, "AppProcessesResult"),
        (
            "element.highlight",
            {"file": "page.py", "qualname": "Main.ok"},
            "ElementHighlightResult",
        ),
        ("page.check", {"file": "page.py", "page": "Main"}, "PageCheckResult"),
        (
            "page.presence",
            {"pages": [{"file": "page.py", "page": "Main"}]},
            "PagePresenceResult",
        ),
        (
            "element.check",
            {"file": "page.py", "qualname": "Main.ok"},
            "ElementCheckResult",
        ),
        (
            "element.locate",
            {"file": "page.py", "qualname": "Main.ok", "tree": "objects"},
            "ElementLocateResult",
        ),
        ("inspect.roots", {}, "InspectRootsResult"),
        ("inspect.refresh", {}, "InspectRefreshResult"),
        ("inspect.children", {"nodeId": node["nodeId"]}, "InspectChildrenResult"),
        ("inspect.properties", {"nodeId": node["nodeId"]}, "InspectPropertiesResult"),
        (
            "inspect.properties",
            {"nodeId": node["nodeId"], "full": True, "includeAncestors": True},
            "InspectPropertiesResult",
        ),
        (
            "inspect.properties",
            {"nodeId": node["nodeId"], "include": ["Name", "RuntimeId"]},
            "InspectPropertiesResult",
        ),
        ("inspect.highlight", {"nodeId": node["nodeId"]}, "InspectHighlightResult"),
        ("inspect.showParents", {"nodeId": node["nodeId"]}, "InspectShowParentsResult"),
        (
            "inspect.emphasizeParent",
            {"nodeId": node["nodeId"]},
            "InspectEmphasizeParentResult",
        ),
        ("inspect.hideParents", {}, "InspectHideParentsResult"),
        ("inspect.colorPageBoxes", {"color": "#00aaff"}, "InspectColorPageBoxesResult"),
        ("inspect.hidePageBoxes", {}, "InspectHidePageBoxesResult"),
        ("inspect.preview", {"nodeId": node["nodeId"]}, "InspectPreviewResult"),
        ("suggest.locator", {"nodeId": node["nodeId"]}, "SuggestLocatorResult"),
        ("inspect.definitions", {"nodeId": node["nodeId"]}, "InspectDefinitionsResult"),
        ("inspect.coverage", {"nodeIds": [node["nodeId"]]}, "InspectCoverageResult"),
        ("inspect.sessions", {"processIds": [1]}, "InspectSessionsResult"),
        ("spy.stop", {}, "SpyStopResult"),
    ]
    for method, params, definition in methods:
        response = request(server, output, method, params)
        assert "result" in response, response
        validate("rpc.schema.json", definition, response["result"])
    closed: list[bool] = []
    monkeypatch.setattr(server.app, "close", lambda **kwargs: closed.append(True), raising=False)
    monkeypatch.setattr(server.app, "is_running", lambda: not closed, raising=False)
    validate("rpc.schema.json", "AppCloseResult", request(server, output, "app.close")["result"])
    validate("rpc.schema.json", "ShutdownResult", request(server, output, "shutdown")["result"])
