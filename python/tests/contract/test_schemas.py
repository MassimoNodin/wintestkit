"""Positive and negative coverage for the shared data contracts."""

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError

FIXTURES_DIRECTORY = Path(__file__).parent / "fixtures"
Validate = Callable[[str, str, Any], None]


def fixture_data(filename: str) -> Any:
    return json.loads((FIXTURES_DIRECTORY / filename).read_text(encoding="utf-8"))


def run_events() -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in (FIXTURES_DIRECTORY / "events.ndjson").read_text(encoding="utf-8").splitlines()
    ]


def test_inspection_property_fixture(validate: Validate) -> None:
    validate("common.schema.json", "InspectionProperty", fixture_data("inspection-property.json"))


def test_all_run_event_variants(validate: Validate) -> None:
    events = run_events()
    assert {event["event"] for event in events} == {
        "session_start",
        "collected",
        "test_start",
        "step",
        "test_output",
        "test_end",
        "session_end",
    }
    for event in events:
        validate("events.schema.json", "RunEvent", event)


def test_schema_documents_are_valid(schema_documents: dict[str, dict[str, Any]]) -> None:
    assert set(schema_documents) == {
        "common.schema.json",
        "discovery.schema.json",
        "step.schema.json",
        "events.schema.json",
        "results.schema.json",
        "rpc.schema.json",
    }
    for document in schema_documents.values():
        assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        Draft202012Validator.check_schema(document)


RELOCATION = {
    "kind": "element",
    "target": "Home.address.street",
    "window": 'Window "Edit Customer"',
    "path": 'Window "Edit Customer" \u203a Group "Address" \u203a Edit "Street"',
}


def definition_examples() -> dict[str, dict[str, Any]]:
    element = fixture_data("element-info.json")
    diagnostic = fixture_data("diagnostic.json")
    discovery = fixture_data("discovery.json")
    results = fixture_data("results.json")
    events = run_events()
    node = {"nodeId": element["runtimeId"], "info": element, "hasChildren": False}
    native_window = {
        "handle": 197066,
        "className": "Edit",
        "text": "hello",
        "styles": [{"name": "WS_CHILD", "value": 0x40000000}, {"name": "ES_MULTILINE", "value": 4}],
        "rawStyle": 0x50300104,
        "unknownStyle": 0x100,
        "exStyles": [{"name": "WS_EX_CLIENTEDGE", "value": 0x200}],
        "rawExStyle": 0x200,
        "controlId": 15,
        "processId": 1234,
        "threadId": 5678,
        "owner": 0,
        "parent": 65828,
        "rect": {"left": 10, "top": 20, "width": 300, "height": 200},
        "clientRect": {"left": 0, "top": 0, "width": 296, "height": 196},
        "visible": True,
        "enabled": True,
        "topmost": False,
        "dpi": 96,
    }
    element_result = {"status": "found", "element": element, "durationMs": 12.5}
    spy_target = {"sessionId": "session-1", "objectId": "object-1", "generation": 1}
    spy_proof = "A" * 43 + "="
    spy_argument = {"type": "System.String", "value": "label"}
    method_page = {"items": [], "complete": True, "snapshotId": "snapshot-1", "diagnostics": []}
    common = {
        "ManagedMethodPage": method_page,
        "ManagedEventPage": method_page,
        "InspectionProperty": {
            "name": "Name",
            "typeName": "str",
            "kind": "scalar",
            "value": "Sign in",
        },
        "Position": {"line": 0, "character": 0},
        "Range": discovery["tests"][0]["range"],
        "Rect": element["rect"],
        "ElementInfo": element,
        "Matcher": {"regex": "^WTK Demo", "flags": "im"},
        "AsTextMatcher": {"asText": "15"},
        "WindowLocatorData": {"title": "WTK Demo", "process": "DemoApp.exe"},
        "ItemSelectorData": {"kind": "cell", "row": 2, "column": "Name"},
        "LocatorData": discovery["pages"][0]["elements"][0]["locator"],
        "Mismatch": {"property": "name", "expected": "Sign in", "actual": "OK"},
        "Candidate": diagnostic["candidates"][0],
        "PageLocation": {"name": "Dialog", "file": "C:/project/dialog.py", "line": 1},
        "Move": {
            "kind": "element",
            "attribute": "ok",
            "owner": "Home",
            "file": "C:/project/home.py",
            "line": 3,
            "endLine": 5,
        },
        "Relocation": RELOCATION,
        "Diagnostic": diagnostic,
        "ErrorInfo": {
            "type": "AmbiguousElementError",
            "message": diagnostic["message"],
            "diagnostic": diagnostic,
        },
        "SourceFrame": {
            "file": "../pages/home.py",
            "absoluteFile": "C:/project/pages/home.py",
            "line": 21,
            "function": "street",
            "code": "return self.address.street",
        },
    }
    rpc = {
        "ElementResult": element_result,
        "CheckResult": {**element_result, "qualname": "MainPage.sign_in"},
        "NodeInfo": node,
        "Suggestion": fixture_data("suggestion.json"),
        "InitializeParams": {"root": discovery["root"]},
        "InitializeResult": {
            "protocolVersion": 1,
            "wintestkitVersion": "0.1.0",
            "python": "3.12.0",
            "config": {
                "found": True,
                "app": {
                    "path": "C:/wtk/DemoApp.exe",
                    "process": "DemoApp.exe",
                    "companions": ["DemoHelper.exe"],
                },
                "launch": "per-test",
                "timeout": 10,
                "reportDir": "C:/wtk/wtk-report",
                "inspectorEnabled": True,
            },
        },
        "ShutdownParams": {},
        "ShutdownResult": None,
        "DiscoverParams": {"overrides": {"C:/wtk/pages/main.py": "class MainPage: pass"}},
        "DiscoverResult": discovery,
        "AppStatusParams": {},
        "AppStatusResult": {
            "running": True,
            "pids": [1234],
            "owned": True,
            "mainWindowTitle": "WTK Demo",
            "companions": [
                {"process": "DemoHelper.exe", "pids": [1240]},
                {"process": "DemoViewer.exe", "pids": []},
            ],
        },
        "AppProcessesParams": {"background": True},
        "RunningProcess": {
            "name": "CalculatorApp.exe",
            "pids": [38000],
            "windowTitle": "Calculator",
        },
        "AppProcessesResult": {
            "processes": [
                {"name": "CalculatorApp.exe", "pids": [38000], "windowTitle": "Calculator"},
                {"name": "DemoHelper.exe", "pids": [1240], "windowTitle": ""},
            ]
        },
        "AppLaunchParams": {},
        "AppLaunchResult": {"pids": [1234]},
        "AppCloseParams": {},
        "AppCloseResult": None,
        "ElementCheckParams": {
            "file": "C:/wtk/pages/main.py",
            "qualname": "MainPage.sign_in",
        },
        "ElementCheckResult": element_result,
        "ElementLocateParams": {
            "file": "C:/wtk/pages/main.py",
            "qualname": "MainPage.toolbar.sign_in",
            "tree": "objects",
        },
        "ElementLocateResult": {**element_result, "node": node},
        "ElementHighlightParams": {
            "file": "C:/wtk/pages/main.py",
            "qualname": "MainPage.sign_in",
            "durationMs": 1500,
        },
        "ElementHighlightResult": element_result,
        "PageCheckParams": {"file": "C:/wtk/pages/main.py", "page": "MainPage"},
        "PageCheckResult": {"results": [{**element_result, "qualname": "MainPage.sign_in"}]},
        "PagePresenceParams": {"pages": [{"file": "C:/wtk/pages/main.py", "page": "MainPage"}]},
        "PagePresence": {
            "file": "C:/wtk/pages/main.py",
            "page": "MainPage",
            "status": "present",
            "durationMs": 14.2,
            "anchor": "sign_in",
        },
        "PagePresenceResult": {
            "results": [
                {
                    "file": "C:/wtk/pages/settings.py",
                    "page": "SettingsDialog",
                    "status": "absent",
                    "durationMs": 6.1,
                },
                {
                    "file": "C:/wtk/pages/main.py",
                    "page": "MainPage",
                    "status": "not_responding",
                    "durationMs": 2001.0,
                    "message": "The application is busy.",
                },
            ]
        },
        "FlowRunParams": {"file": "C:/wtk/flows/navigation.py", "name": "tour_calculator"},
        "FlowFailure": {
            "kind": "element_not_found",
            "summary": "print_button wasn't found.",
            "next": "No element has AutomationId PrintButton. Check its locator.",
            "element": "NotepadWindow.print_button",
            "page": {"name": "NotepadWindow", "file": "pages/notepad.py", "line": 4},
            "file": "flows/print.py",
            "line": 12,
        },
        "FlowRunResult": {
            "status": "failed",
            "durationMs": 12.5,
            "message": "AssertionError: x",
            "failure": {"kind": "check_failed", "summary": "x"},
        },
        "InspectRootsParams": {},
        "InspectManagedKeepaliveParams": {"sessionId": "session-1"},
        "InspectManagedKeepaliveResult": {"alive": True},
        "SpyHostCapability": spy_proof,
        "SpyInvokeArgument": spy_argument,
        "InspectManagedSpyMethodsParams": {**spy_target, "pageSize": 1},
        "InspectManagedSpyMethodsResult": method_page,
        "InspectManagedSpySelectParams": {
            "hostCapability": spy_proof,
            "sessionId": "session-1",
            "nodeId": node["nodeId"],
        },
        "InspectManagedSpySelectResult": {"canInvoke": True},
        "InspectManagedSpyPrepareInvokeParams": {
            **spy_target,
            "hostCapability": spy_proof,
            "memberKey": "SetLabel",
            "arguments": [spy_argument],
        },
        "InspectManagedSpyPrepareInvokeResult": {"ticket": "ticket-1"},
        "InspectManagedSpyInvokeParams": {"hostCapability": spy_proof, "ticket": "ticket-1"},
        "InspectManagedSpyInvokeResult": {
            "audit": {
                "operation": "call",
                "typeFullName": "Fixture.Control",
                "memberKey": "SetLabel",
                "outcome": "performed",
                "timestampUtc": "2026-01-01T00:00:00Z",
            },
            "result": {
                "status": "ok",
                "kind": "string",
                "declaredType": "System.String",
                "runtimeType": "System.String",
                "scalar": "label",
            },
        },
        "InspectRootsResult": [node],
        "InspectRefreshParams": {},
        "InspectRefreshResult": {
            "nodes": [node],
            "status": {"running": True, "pids": [1234], "owned": False},
        },
        "InspectPartialErrorData": {
            "nodes": [node],
            "complete": False,
            "errors": [{"index": 1, "message": "element unavailable"}],
        },
        "InspectChildrenParams": {"nodeId": node["nodeId"]},
        "InspectChildrenResult": [node],
        "InspectPropertiesParams": {
            "nodeId": node["nodeId"],
            "include": ["HelpText", "Orientation"],
        },
        "NativeWindowStyle": {"name": "WS_CHILD", "value": 0x40000000},
        "NativeWindowInfo": native_window,
        "InspectPropertiesResult": {
            "info": element,
            "properties": {"Name": "Sign in"},
            "ancestors": [node],
            "window": native_window,
        },
        "InspectHighlightParams": {
            "nodeId": node["nodeId"],
            "durationMs": 1500,
            "bringToFront": True,
        },
        "InspectHighlightResult": {},
        "InspectShowParentsParams": {"nodeId": node["nodeId"]},
        "InspectShowParentsResult": {
            "boxes": [{"color": "#1565C0", "label": "Window › Pane", "nodeIds": ["1", "2"]}]  # noqa: RUF001
        },
        "ParentBox": {"color": "#C62828", "label": "Button", "nodeIds": ["3"]},
        "InspectParentBoxesNotification": {"nodeId": node["nodeId"], "boxes": []},
        "InspectEmphasizeParentParams": {"nodeId": node["nodeId"]},
        "InspectEmphasizeParentResult": None,
        "InspectHideParentsParams": {},
        "InspectHideParentsResult": None,
        "InspectShowPageBoxesParams": {
            "foregroundForProcessId": 4711,
            "tree": "objects",
            "color": "#ff0000",
        },
        "InspectColorPageBoxesParams": {"color": "#00AAFF"},
        "InspectColorPageBoxesResult": None,
        "InspectPageBoxOpenedNotification": {"name": "LoginPage.sign_in", "node": node},
        "InspectShowPageBoxesResult": None,
        "InspectPageBoxesNotification": {
            "pages": [{"page": "LoginPage", "elements": 14, "onScreen": 12}],
            "progress": {"done": 3, "total": 14, "pages": ["LoginPage"]},
        },
        "InspectHidePageBoxesParams": {},
        "InspectHidePageBoxesResult": None,
        "PreviewImage": {"data": "UklGRg==", "width": 4, "height": 2},
        "InspectPreviewParams": {"nodeId": node["nodeId"]},
        "InspectPreviewResult": {
            "element": {"data": "UklGRg==", "width": 4, "height": 2},
            "window": {"data": "UklGRg==", "width": 40, "height": 20},
        },
        "LiveActionName": "click",
        "LiveActionGroup": {"name": "Mouse", "actions": ["click", "hover"]},
        "InspectSearchParams": {"nodeId": node["nodeId"], "text": "save", "tree": "objects"},
        "InspectSearchResult": {"matches": [{"node": node, "path": ["Window"]}], "complete": True},
        "SearchMatch": {"node": node, "path": ['TabItem "Details"', "Grid LayoutRoot"]},
        "InspectActionsParams": {"nodeId": node["nodeId"]},
        "InspectActionsResult": {
            "type": "Slider",
            "groups": [{"name": "Slider", "actions": ["set_value"]}],
            "range": {"minimum": 0, "maximum": 10, "value": 2.5, "step": 0.5},
        },
        "InspectActParams": {
            "nodeId": node["nodeId"],
            "action": "click",
            "arguments": {"button": "right", "x": 4, "y": 5},
        },
        "InspectActResult": {"status": "failed", "duration": 0.2, "message": "It is disabled."},
        "SuggestLocatorParams": {"nodeId": node["nodeId"]},
        "SuggestLocatorResult": fixture_data("suggestion.json"),
        "DefinitionMatch": {
            "id": "pages/main.py::MainPage.sign_in",
            "qualname": "MainPage.sign_in",
            "kind": "element",
            "elementType": "Button",
            "locator": 'Button[Name="Sign in"]',
            "file": "C:/wtk/pages/main.py",
            "line": 12,
            "range": common["Range"],
            "window": 'Window[Name="Main"]',
            "override": {
                "keyword": "root",
                "file": "C:/wtk/pages/main.py",
                "line": 20,
                "range": common["Range"],
            },
            "windowOverride": {"keyword": "window", "file": "C:/wtk/pages/main.py", "line": 21},
            "pages": ["MainPage.sign_in", "OtherPage.sign_in"],
            "pageCount": 2,
            "bindings": [
                {
                    "path": "MainPage.sign_in",
                    "pageId": "pages/main.py::MainPage",
                    "locator": 'Button[Name="Sign in"]',
                    "window": 'Window[Name="Main"]',
                    "override": {"keyword": "root", "file": "C:/wtk/pages/main.py", "line": 20},
                    "windowOverride": {
                        "keyword": "window",
                        "file": "C:/wtk/pages/main.py",
                        "line": 21,
                        "range": common["Range"],
                    },
                },
                {
                    "path": "OtherPage.sign_in",
                    "pageId": "pages/other.py::OtherPage",
                    "locator": 'Button[Name="Sign in"]',
                },
            ],
            "bindingsTruncated": False,
        },
        "DefinitionBinding": {
            "path": "MainPage.sign_in",
            "pageId": "pages/main.py::MainPage",
            "locator": 'Button[Name="Sign in"]',
        },
        "DefinitionOverride": {"keyword": "window", "file": "C:/wtk/pages/main.py", "line": 21},
        "DefinitionError": {"file": "C:/wtk/pages/broken.py", "message": "cannot import broken.py"},
        "InspectDefinitionsParams": {"nodeId": node["nodeId"]},
        "InspectDefinitionsResult": {
            "definitions": [
                {
                    "id": "pages/main.py::MainPage.sign_in",
                    "qualname": "MainPage.sign_in",
                    "kind": "element",
                    "elementType": "Button",
                    "locator": 'Button[Name="Sign in"]',
                    "file": "C:/wtk/pages/main.py",
                    "line": 12,
                    "range": common["Range"],
                    "pages": ["MainPage.sign_in", "OtherPage.sign_in"],
                    "pageCount": 2,
                    "bindings": [
                        {
                            "path": "MainPage.sign_in",
                            "pageId": "pages/main.py::MainPage",
                            "locator": 'Button[Name="Sign in"]',
                        },
                        {
                            "path": "OtherPage.sign_in",
                            "pageId": "pages/other.py::OtherPage",
                            "locator": 'Button[Name="Sign in"]',
                        },
                    ],
                    "bindingsTruncated": False,
                }
            ],
            "errors": [{"file": "C:/wtk/pages/broken.py", "message": "cannot import broken.py"}],
            "pageCount": 3,
            "pending": 0,
        },
        "NodeCoverage": {"count": 1, "bindingCount": 2, "first": "MainPage.sign_in"},
        "InspectCoverageParams": {"nodeIds": [node["nodeId"]]},
        "InspectCoverageResult": {
            "covered": {
                node["nodeId"]: {"count": 1, "bindingCount": 2, "first": "MainPage.sign_in"}
            },
            "pending": ["1.2.3"],
        },
        "InspectSessionsParams": {"processIds": [1234, 1240]},
        "InspectSessionsResult": {"sessions": [{"processId": 1234, "count": 2, "limit": 4}]},
        "SpyRepickParams": {"x": 1, "y": 2},
        "SpyRepickResult": {"node": node, "point": {"x": 1, "y": 2}},
        "SpyStartParams": {},
        "SpyStartResult": None,
        "SpyStopParams": {},
        "SpyStopResult": None,
        "CancelRequestNotification": {"id": 1},
        "AppStartingNotification": {"stage": "window"},
        "SpyHoverNotification": {"node": node},
        "SpyPickedNotification": {
            "node": node,
            "point": {"x": 1, "y": 2},
            "suggestion": fixture_data("suggestion.json"),
        },
        "SpyCancelledNotification": {},
        "SpyBlockedNotification": {"sessionId": "picker-1", "processId": 4242},
        "SpyOutOfScopeNotification": {
            "sessionId": "picker-1",
            "processId": 4242,
            "app": "Notepad",
            "appRunning": True,
        },
        "LogNotification": {"level": "info", "message": "WinTestKit ready"},
    }
    return {
        "common.schema.json": common,
        "discovery.schema.json": {
            "DiscoveryResult": discovery,
            "TestEntry": discovery["tests"][0],
            "FlowEntry": {
                "id": "flows/navigation.py::open_page",
                "file": discovery["root"] + "/flows/navigation.py",
                "name": "open_page",
                "range": common["Range"],
                "nameRange": common["Range"],
                "runnable": True,
                "startPage": "pages/main.py::MainPage",
                "summary": "Opens the main page.",
            },
            "PageEntry": discovery["pages"][0],
            "ElementEntry": discovery["pages"][0]["elements"][0],
            "ChildPageEntry": {
                "name": "address",
                "pageId": "pages/boxes.py::AddressBox",
                "range": discovery["pages"][0]["range"],
                "nameRange": discovery["pages"][0]["nameRange"],
                "root": {
                    "range": discovery["pages"][0]["range"],
                    "locator": discovery["pages"][0]["elements"][0]["locator"],
                    "dynamic": False,
                    "elementType": "Element",
                },
            },
            "MountOverride": {
                "range": discovery["pages"][0]["range"],
                "locator": {"window": {"title": "Edit Customer"}},
                "dynamic": False,
            },
            "DiscoveryError": discovery["errors"][0],
        },
        "step.schema.json": {
            "StepEvent": fixture_data("step.json"),
            "Interaction": fixture_data("step.json")["interactions"][0],
        },
        "events.schema.json": {
            "RunEvent": events[0],
            "LogEntry": results["tests"][0]["log"][0],
            "TestOutcome": "passed",
            "CollectedTest": events[1]["tests"][0],
            "CollectError": {"file": "C:/wtk/tests/test_broken.py", "message": "invalid syntax"},
            "Summary": results["summary"],
        },
        "results.schema.json": {
            "Results": results,
            "TestResult": results["tests"][0],
            "UnloadedFile": results["collectErrors"][0],
            "TestAttempt": results["tests"][0]["attempts"][0],
            "TestLocation": results["tests"][0]["attempts"][0]["location"],
            "Replay": {
                "startedAt": 1.0,
                "duration": 0.5,
                "frames": [{"time": 0.1, "path": "replay/0001.png"}],
                "truncated": False,
            },
            "ReplayFrame": results["tests"][0]["replay"]["frames"][1],
            "ReplayAction": {"step": 1, "interaction": 0, "at": 0.4, "before": 2},
        },
        "rpc.schema.json": rpc,
    }


def test_every_named_definition(
    validate: Validate, schema_documents: dict[str, dict[str, Any]]
) -> None:
    managed = {
        "common.schema.json": {
            "ManagedProcessIdentity",
            "ManagedSession",
            "ManagedMapping",
            "ManagedInspectorNodePage",
            "ManagedMemberPage",
            "ManagedPath",
            "ManagedPathValue",
            "ManagedBindingInfo",
        },
        "rpc.schema.json": {
            f"InspectManaged{method}{suffix}"
            for method in (
                "Identify",
                "Attach",
                "Status",
                "Detach",
                "Resolve",
                "Roots",
                "Children",
                "Members",
                "Items",
                "Styling",
                "Resource",
                "Events",
                "Read",
                "Bindings",
                "Release",
            )
            for suffix in ("Params", "Result")
        },
    }
    for schema_file, examples in definition_examples().items():
        assert set(examples) | managed.get(schema_file, set()) == set(
            schema_documents[schema_file]["$defs"]
        ), schema_file
        for def_name, example in examples.items():
            validate(schema_file, def_name, example)


def test_named_objects_reject_unknown_keys(validate: Validate) -> None:
    for schema_file, examples in definition_examples().items():
        for def_name, example in examples.items():
            if isinstance(example, dict):
                with pytest.raises(ValidationError):
                    validate(schema_file, def_name, {**example, "unexpected": True})


def test_events_reject_unknown_keys(validate: Validate) -> None:
    for event in run_events():
        with pytest.raises(ValidationError):
            validate("events.schema.json", "RunEvent", {**event, "unexpected": True})


def test_invalid_item_selectors(validate: Validate) -> None:
    for data in [
        {"kind": "cell", "row": 0},
        {"kind": "cell", "row": -1, "column": 0},
        {"kind": "cell", "row": 0, "column": -1},
        {"kind": "row", "row": 0.5},
        {"kind": "other", "row": 0},
    ]:
        with pytest.raises(ValidationError):
            validate("common.schema.json", "ItemSelectorData", data)


def test_invalid_contract_values(validate: Validate) -> None:
    rows: list[tuple[str, str, Any]] = [
        ("common.schema.json", "Matcher", {"regex": "test", "flags": "g"}),
        ("common.schema.json", "AsTextMatcher", {"asText": 15}),
        ("common.schema.json", "LocatorData", {"where": {"clr:A": {"asText": "1", "x": 1}}}),
        ("common.schema.json", "Position", {"line": -1, "character": 0}),
        ("common.schema.json", "Position", {"line": 0, "character": 1.5}),
        ("common.schema.json", "Rect", {"left": -10, "top": 0, "width": -1, "height": 10}),
        ("common.schema.json", "LocatorData", {"index": -1}),
        ("common.schema.json", "LocatorData", {"within": {"unexpected": True}}),
        ("common.schema.json", "WindowLocatorData", {"title": None}),
        ("events.schema.json", "TestOutcome", "unknown"),
        ("events.schema.json", "RunEvent", {"event": "unknown", "time": 0}),
        ("events.schema.json", "RunEvent", {"event": "test_start", "time": 0}),
        ("rpc.schema.json", "InitializeParams", {}),
        ("rpc.schema.json", "DiscoverParams", {"overrides": {"file.py": 42}}),
        ("rpc.schema.json", "InspectRootsParams", {"includeOtherApps": "yes"}),
        ("rpc.schema.json", "InspectHighlightResult", None),
        ("rpc.schema.json", "InspectShowParentsParams", {}),
        ("rpc.schema.json", "InspectShowParentsResult", {"boxes": 1}),
        ("rpc.schema.json", "InspectColorPageBoxesParams", {"color": "blue"}),
        ("rpc.schema.json", "InspectPageBoxesNotification", {}),
        ("rpc.schema.json", "InspectPageBoxesNotification", {"pages": [], "progress": {"done": 1}}),
        ("rpc.schema.json", "InspectPageBoxOpenedNotification", {}),
        ("rpc.schema.json", "InspectPageBoxesNotification", {"pages": [{"page": "LoginPage"}]}),
        ("rpc.schema.json", "ParentBox", {"color": "red", "label": "Button", "nodeIds": ["3"]}),
        ("rpc.schema.json", "ParentBox", {"color": "#C62828", "label": "Button", "nodeIds": []}),
        ("rpc.schema.json", "InspectPropertiesParams", {"nodeId": "n", "include": "HelpText"}),
        ("rpc.schema.json", "InspectPropertiesParams", {"nodeId": "n", "include": [""]}),
        ("rpc.schema.json", "InspectPropertiesParams", {"nodeId": "n", "include": ["x"] * 65}),
        (
            "rpc.schema.json",
            "InspectPreviewResult",
            {"element": {"data": "not base64!", "width": 1, "height": 1}},
        ),
        (
            "rpc.schema.json",
            "InspectPreviewResult",
            {"window": {"data": "AAAA", "width": 0, "height": 1}},
        ),
        ("rpc.schema.json", "LiveActionName", "highlight"),
        ("rpc.schema.json", "InspectActParams", {"nodeId": "n", "action": "click"}),
        (
            "rpc.schema.json",
            "InspectActParams",
            {"nodeId": "n", "action": "click", "arguments": {"x": [1]}},
        ),
        ("rpc.schema.json", "InspectActResult", {"status": "skipped", "duration": 0}),
        ("rpc.schema.json", "LogNotification", {"level": "trace", "message": "test"}),
    ]
    for schema_file, def_name, data in rows:
        with pytest.raises(ValidationError):
            validate(schema_file, def_name, data)


def test_required_fields_and_nested_objects(validate: Validate) -> None:
    element = fixture_data("element-info.json")
    for required_key in ("name", "rect", "isEnabled", "runtimeId"):
        incomplete = {key: value for key, value in element.items() if key != required_key}
        with pytest.raises(ValidationError):
            validate("common.schema.json", "ElementInfo", incomplete)
    diagnostic = fixture_data("diagnostic.json")
    diagnostic["candidates"][0]["info"]["unexpected"] = True
    with pytest.raises(ValidationError):
        validate("common.schema.json", "Diagnostic", diagnostic)


def test_optional_and_nullable_fields(validate: Validate) -> None:
    element = fixture_data("element-info.json")
    element.pop("patterns")
    element["rect"] = None
    validate("common.schema.json", "ElementInfo", element)
    validate("common.schema.json", "LocatorData", {})
    validate("common.schema.json", "ItemSelectorData", {"kind": "row", "row": 0})
    validate("rpc.schema.json", "DiscoverParams", {})
    validate("rpc.schema.json", "AppStatusResult", {"running": False, "pids": [], "owned": False})
    initialize = definition_examples()["rpc.schema.json"]["InitializeResult"]
    initialize["config"].pop("app")
    validate("rpc.schema.json", "InitializeResult", initialize)


def test_native_window_facts_are_closed_and_optional(validate: Validate) -> None:
    element = fixture_data("element-info.json")
    validate("common.schema.json", "ElementInfo", {**element, "nativeWindowHandle": 199242})
    with pytest.raises(ValidationError):
        validate("common.schema.json", "ElementInfo", {**element, "nativeWindowHandle": 0})
    minimal = {
        "handle": 7,
        "className": "Edit",
        "styles": [],
        "rawStyle": 0,
        "exStyles": [],
        "rawExStyle": 0,
        "owner": 0,
        "parent": 0,
        "enabled": True,
        "topmost": False,
    }
    validate("rpc.schema.json", "NativeWindowInfo", minimal)
    with pytest.raises(ValidationError):
        validate("rpc.schema.json", "NativeWindowInfo", {**minimal, "unexpected": 1})
    with pytest.raises(ValidationError):
        validate("rpc.schema.json", "NativeWindowInfo", {**minimal, "handle": 0})
    with pytest.raises(ValidationError):
        validate(
            "rpc.schema.json", "NativeWindowInfo", {**minimal, "styles": [{"name": "WS_CHILD"}]}
        )


def test_recursive_diagnostic(validate: Validate) -> None:
    diagnostic = fixture_data("diagnostic.json")
    outer = copy.deepcopy(diagnostic)
    outer["kind"] = "within_failed"
    outer["within"] = diagnostic
    validate("common.schema.json", "Diagnostic", outer)
    # "Compare matches" asks for up to 100 of them.
    outer["candidates"] = (diagnostic["candidates"] * 101)[:100]
    validate("common.schema.json", "Diagnostic", outer)
    outer["candidates"] = (diagnostic["candidates"] * 101)[:101]
    with pytest.raises(ValidationError):
        validate("common.schema.json", "Diagnostic", outer)


def test_diagnostic_relocations(validate: Validate) -> None:
    diagnostic = fixture_data("diagnostic.json")
    same = {**RELOCATION, "window": 'Window "Customer"', "sameWindow": True}
    diagnostic["relocations"] = [RELOCATION, {**RELOCATION, "kind": "component_root"}, same]
    diagnostic["hint"] = "the box moved"
    diagnostic["declared"] = "pages/components/address.py:9"
    validate("common.schema.json", "Diagnostic", diagnostic)
    diagnostic["relocations"] = [RELOCATION] * 6
    with pytest.raises(ValidationError):
        validate("common.schema.json", "Diagnostic", diagnostic)
    diagnostic["relocations"] = [{**RELOCATION, "sameWindow": "yes"}]
    with pytest.raises(ValidationError):
        validate("common.schema.json", "Diagnostic", diagnostic)
    diagnostic["relocations"] = [{**RELOCATION, "kind": "window"}]
    with pytest.raises(ValidationError):
        validate("common.schema.json", "Diagnostic", diagnostic)


def test_open_argument_map(validate: Validate) -> None:
    step = fixture_data("step.json")
    step["args"] = {"text": "***", "nested": {"choices": [1, True, None, "test"]}}
    validate("step.schema.json", "StepEvent", step)
    step["seq"] = 0
    with pytest.raises(ValidationError):
        validate("step.schema.json", "StepEvent", step)


def test_step_backend_contract(validate: Validate) -> None:
    step = fixture_data("step.json")
    for backend in ("uia", "wpf"):
        step["backend"] = backend
        validate("step.schema.json", "StepEvent", step)
    step["backend"] = "other"
    with pytest.raises(ValidationError):
        validate("step.schema.json", "StepEvent", step)


def test_interactions_and_placed_frames(validate: Validate) -> None:
    step = fixture_data("step.json")
    keys = {"time": 1.0, "kind": "keys", "keys": "Ctrl+A Delete"}
    drag = {"time": 1.0, "kind": "drag", "x": 1, "y": 2, "toX": -30, "toY": 4, "modifiers": "Ctrl"}
    scroll = {"time": 1.0, "kind": "scroll", "x": 5, "y": 6, "amount": -3, "horizontal": True}
    for interaction in (keys, drag, scroll, {"time": 1.0, "kind": "expand"}):
        validate("step.schema.json", "Interaction", interaction)
    for invalid in (
        {"time": 1.0, "kind": "teleport"},
        {"kind": "click"},
        {"time": 1.0, "kind": "click", "x": 1.5},
        {"time": 1.0, "kind": "click", "count": 0},
        {"time": 1.0, "kind": "type", "text": "secret"},
    ):
        with pytest.raises(ValidationError):
            validate("step.schema.json", "Interaction", invalid)
    step["interactions"] = [{"time": 1.0, "kind": "click", "button": "back"}]
    with pytest.raises(ValidationError):
        validate("step.schema.json", "StepEvent", step)
    frame = {"time": 0, "path": "replay/0001.webp", "left": -1920, "top": 0}
    validate("results.schema.json", "ReplayFrame", {**frame, "width": 1, "height": 1})
    in_video = {**frame, "path": "replay/000000.mp4", "offset": 1.2333}
    validate("results.schema.json", "ReplayFrame", in_video)
    for invalid_frame in (
        {**frame, "width": 0, "height": 1},
        {**frame, "after": [0]},
        {**frame, "after": [1.5]},
        {**in_video, "offset": -0.1},
    ):
        with pytest.raises(ValidationError):
            validate("results.schema.json", "ReplayFrame", invalid_frame)
    action = {"step": 3, "interaction": 0, "at": 1.25}
    for valid in (
        {**action, "before": 4, "capturedAt": 1.2, "outside": True},
        {**action, "missing": "timeout"},
    ):
        validate("results.schema.json", "ReplayAction", valid)
    for invalid_action in (
        {**action, "missing": "late"},
        {**action, "before": -1},
        {"step": 3, "at": 1.25},
        {**action, "frame": 4},
    ):
        with pytest.raises(ValidationError):
            validate("results.schema.json", "ReplayAction", invalid_action)
    hidden = {"time": 1.0, "kind": "scrollIntoView", "hidden": True}
    validate("step.schema.json", "Interaction", hidden)
    validate("step.schema.json", "Interaction", {"time": 1.0, "kind": "focus"})


def test_report_metadata_fields(validate: Validate) -> None:
    results = fixture_data("results.json")
    results.update(root="C:/project", command="pytest -q")
    results["tests"][0].update(absoluteFile="C:/project/tests/test_login.py", markers=["smoke"])
    validate("results.schema.json", "Results", results)
    events = run_events()
    events[0]["command"] = "pytest -q"
    events[1]["tests"][0]["markers"] = ["smoke"]
    for event in events[:2]:
        validate("events.schema.json", "RunEvent", event)
