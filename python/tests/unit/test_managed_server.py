"""Public managed RPC execution, validation, session ownership and schemas (fake agent)."""

import io
import json
import time
import weakref
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from wintestkit import runtime
from wintestkit.backends.element import WpfElement
from wintestkit.config import load_config
from wintestkit.errors import InspectorError, InspectorUnavailableError, NoUiaPeerError
from wintestkit.inspector import payload, probe
from wintestkit.inspector.client import HitTestResult
from wintestkit.inspector.handouts import attach, object_refs, owner_of
from wintestkit.inspector.models import (
    EventHandler,
    Item,
    ItemsResult,
    ManagedNode,
    Mapping,
    MemberEvent,
    NodeIdentity,
    ObjectRef,
    Page,
    PathValue,
    ProcessFacts,
    ProcessIdentity,
    ResourceResult,
    Session,
    StylingResources,
    StylingResult,
    TypeInfo,
    Value,
)
from wintestkit.server import Server, _managed_node_id
from wintestkit.targets import ModuleLoader

ROOT = Path(__file__).resolve().parents[3]
IDENTITY = ProcessIdentity(42, "2026-01-01T00:00:00Z")
TYPE = TypeInfo("Window", "Test.Window", "Test", "Test.Window, Test", ())
REF = ObjectRef("session", "object", 1, TYPE, "dispatcher")
SESSION = Session("session", IDENTITY, "ready", 2, 0, ("typeMetadata", "clrMembers"))


def _identity(pid: int) -> ProcessIdentity:
    return IDENTITY


def _facts(pid: int) -> ProcessFacts:
    return ProcessFacts(IDENTITY, "app.exe", "x64", "net10", True, 1, "sid", "medium")


def _unexpected_probe(pid: int) -> Any:
    pytest.fail("unexpected probe")


def _element_identity(node: Any) -> tuple[tuple[int, ...], None]:
    return (1, 2), None


def _node(node_id: str) -> Any:
    return SimpleNamespace(process_id=42)


class FakeClient:
    def __init__(self) -> None:
        self.session = SESSION
        self.calls: list[tuple[str, Any]] = []
        self.closed = False

    def resolve(self, runtime_id: Any, hwnd: Any, **kwargs: Any) -> Mapping:
        self.calls.append(("resolve", (runtime_id, hwnd)))
        return self.own_hand_outs(Mapping("exact", IDENTITY, runtime_id, replace(REF)))

    def roots(self, **kwargs: Any) -> Page[ManagedNode]:
        self.calls.append(("roots", kwargs))
        return self.own_hand_outs(
            Page((ManagedNode(replace(REF), "Window", True, False),), True, "snapshot", ())
        )

    def children(self, object_id: str, generation: int, tree: str, **kwargs: Any) -> Page[Any]:
        self.calls.append(("children", (object_id, generation, tree, kwargs)))
        return Page((), True, "snapshot", ())

    def members(self, object_id: str, generation: int, **kwargs: Any) -> Page[Any]:
        self.calls.append(("members", (object_id, generation, kwargs)))
        return Page((), True, "snapshot", ())

    def items(self, object_id: str, generation: int, **kwargs: Any) -> ItemsResult:
        self.calls.append(("items", (object_id, generation, kwargs)))
        return ItemsResult("list", 0, (), None, True)

    def styling(self, object_id: str, generation: int, **kwargs: Any) -> StylingResult:
        self.calls.append(("styling", (object_id, generation, kwargs)))
        return StylingResult(True, resources=StylingResources(0, False, (), False, ()))

    def resource(self, object_id: str, generation: int, **kwargs: Any) -> ResourceResult:
        self.calls.append(("resource", (object_id, generation, kwargs)))
        return ResourceResult(
            True, "System.String", Value("ok", "string", "System.Object", "System.String", "Hi")
        )

    def events(self, object_id: str, generation: int, **kwargs: Any) -> Page[Any]:
        self.calls.append(("events", (object_id, generation, kwargs)))
        return Page(
            (
                MemberEvent(
                    "clr",
                    "Changed",
                    "Demo.Model",
                    "System.EventHandler",
                    True,
                    1,
                    False,
                    (EventHandler("Demo.View", "OnChanged"),),
                ),
            ),
            True,
            "snapshot",
            (),
        )

    def spy_methods(self, object_id: str, generation: int, **kwargs: Any) -> Page[Any]:
        self.calls.append(("spy_methods", (object_id, generation, kwargs)))
        return Page((), True, "snapshot", ())

    def read(self, object_id: str, generation: int, paths: Any, **kwargs: Any) -> Any:
        self.calls.append(("read", (object_id, generation, paths)))
        return (
            tuple(
                PathValue(path, Value("ok", "string", "String", "String", "Window"))
                for path in paths
            ),
            "read",
        )

    def bindings(self, object_id: str, generation: int, keys: Any, **kwargs: Any) -> Any:
        self.calls.append(("bindings", (object_id, generation, keys)))
        return ()

    def release(self, objects: Any, **kwargs: Any) -> Any:
        self.calls.append(("release", [object_id for object_id, _ in objects]))
        return SimpleNamespace(released=len(objects), over_released=0)

    def own_hand_outs(self, result: Any) -> Any:
        """Own the references of a result as the real client does: released when they die."""
        for ref in object_refs(result):
            if owner_of(ref) is None:
                owner = weakref.finalize(ref, self.calls.append, ("release", [ref.object_id]))
                owner.atexit = False
                attach(ref, owner)
        return result

    def owned(self, ref: ObjectRef) -> ObjectRef:
        """A fresh reference that owns a hand-out (a wrapper that dies releases it)."""
        return self.own_hand_outs(replace(ref))

    def release_refs(self, refs: Any, **kwargs: Any) -> Any:
        ids = []
        for ref in refs:
            owner = owner_of(ref)
            if owner is not None and owner.detach() is not None:
                ids.append(ref.object_id)
        if ids:
            self.calls.append(("release", ids))
        return SimpleNamespace(released=len(set(ids)), over_released=0)

    def close(self) -> None:
        self.closed = True


class FakeRegistry:
    def __init__(self, client: FakeClient) -> None:
        self.client = client

    def get(self, identity: ProcessIdentity) -> Any:
        return self.client if identity == IDENTITY and not self.client.closed else None

    def status(self, identity: ProcessIdentity) -> Session:
        return self.client.session


def request(
    server: Server, output: io.BytesIO, method: str, params: dict[str, Any]
) -> dict[str, Any]:
    output.seek(0)
    output.truncate()
    server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    return json.loads(output.getvalue())


@pytest.fixture
def managed_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime.reset()
    output = io.BytesIO()
    server = Server(output)
    server.cfg = load_config(
        tmp_path, {"inspector.enabled": True, "inspector.request_timeout": 0.5}
    )
    server.loader = ModuleLoader(server.cfg)
    client = FakeClient()
    registry = FakeRegistry(client)

    def attach(*args: Any, **kwargs: Any) -> FakeClient:
        return client

    monkeypatch.setattr(runtime, "inspector_sessions", lambda: registry)
    monkeypatch.setattr(runtime, "attach_managed", attach)
    monkeypatch.setattr(runtime, "managed_element_identity", _element_identity)
    monkeypatch.setattr(server, "_node", _node)
    monkeypatch.setattr(probe, "current_identity", _identity)
    monkeypatch.setattr(probe, "identify", _facts)
    yield server, output, client
    runtime.reset()


def test_spy_methods_requires_held_handle_and_validates_schema(
    managed_server: Any, schema_registry: Registry[Any]
) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    params = {
        "sessionId": "session",
        "objectId": "object",
        "generation": 1,
        "pageSize": 1,
        "pageToken": "next",
    }
    assert (
        request(server, output, "inspect.managed.spyMethods", params)["error"]["data"]["code"]
        == "objectStale"
    )
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    result = request(server, output, "inspect.managed.spyMethods", params)["result"]
    assert client.calls[-1][0] == "spy_methods"
    uri = "https://wintestkit.dev/schemas/rpc.schema.json"
    for name, value in (("Params", params), ("Result", result)):
        validator = Draft202012Validator(
            {"$ref": f"{uri}#/$defs/InspectManagedSpyMethods{name}"}, registry=schema_registry
        )
        assert validator.is_valid(value), list(validator.iter_errors(value))
    assert (
        request(server, output, "inspect.managed.spyMethods", {**params, "generation": 2})["error"][
            "data"
        ]["code"]
        == "objectStale"
    )
    assert (
        request(server, output, "inspect.managed.spyMethods", {**params, "pageSize": 201})["error"][
            "code"
        ]
        == -32602
    )


def test_keepalive_releases_no_objects_or_values(managed_server: Any) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    response = request(server, output, "inspect.managed.keepalive", {"sessionId": "session"})
    assert response["result"] == {"alive": True}
    assert client.calls == [("release", [])]


def test_app_under_test_identity_and_config(managed_server: Any, tmp_path: Path) -> None:
    server, output, _ = managed_server
    server._owned_app_identities.add(IDENTITY)
    result = request(server, output, "inspect.managed.identify", {"nodeId": "window"})
    assert result["result"]["appUnderTest"] is True
    reused = ProcessFacts(
        ProcessIdentity(42, "2026-01-02T00:00:00Z"),
        "app.exe",
        "x64",
        "net10",
        True,
        1,
        "sid",
        "medium",
    )
    assert not server._is_app_under_test(reused)
    server.cfg = load_config(tmp_path, {"launch": "per-test", "app.process": "APP"})
    assert server._is_app_under_test(reused)
    server.cfg = load_config(tmp_path, {"launch": "per-test", "app.process": "APP.EXE"})
    assert server._is_app_under_test(replace(reused, executable="app"))
    assert not server._is_app_under_test(replace(reused, executable="other.exe"))
    server.cfg = load_config(tmp_path, {"launch": "per-test", "app.path": "app.exe"})
    matching = ProcessFacts(
        reused.identity, str(tmp_path / "APP.EXE"), "x64", "net10", True, 1, "sid", "medium"
    )
    assert server._is_app_under_test(matching)
    assert not server._is_app_under_test(reused)
    assert not server._is_app_under_test(
        replace(matching, executable=str(tmp_path / "other" / "app.exe"))
    )
    # Also handle a relative path in an already constructed config.
    server.cfg = replace(server.cfg, app=replace(server.cfg.app, path=Path("app.exe")))
    assert server._is_app_under_test(matching)


def test_companions_identify_as_the_app_under_test(
    managed_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = managed_server
    server.cfg = load_config(
        tmp_path,
        {
            "launch": "per-test",
            "app.path": "app.exe",
            "app.companions": ["Helper", "Viewer.exe"],
        },
    )

    def identified(executable: str) -> bool:
        facts = replace(_facts(42), executable=executable)
        monkeypatch.setattr(probe, "identify", lambda pid: facts)
        response = request(server, output, "inspect.managed.identify", {"nodeId": "window"})
        return response["result"]["appUnderTest"]

    assert identified(r"C:\Suite\HELPER.exe")
    assert identified(r"C:\Suite\viewer.exe")
    assert not identified(r"C:\Suite\Other.exe")
    # Failures of a companion keep its own name, not the application's.
    assert not server._is_app_under_test(replace(_facts(42), executable="Helper.exe"))


@pytest.fixture(scope="module")
def schema_registry() -> Registry[Any]:
    paths = [
        *sorted((ROOT / "schemas").glob("*.schema.json")),
        ROOT / "wpf-inspector/protocol/inspector.schema.json",
    ]
    documents = [json.loads(path.read_text(encoding="utf-8-sig")) for path in paths]
    return Registry[Any]().with_resources(
        (doc["$id"], Resource.from_contents(doc)) for doc in documents
    )


def test_every_managed_rpc_returns_its_declared_schema(
    managed_server: Any, schema_registry: Registry[Any]
) -> None:
    server, output, client = managed_server
    process = IDENTITY.to_json()
    obj = {"sessionId": "session", "objectId": "object", "generation": 1}
    cases = [
        ("identify", {"nodeId": "n"}),
        ("attach", {"process": process}),
        ("status", {"process": process}),
        ("resolve", {"sessionId": "session", "nodeId": "n"}),
        ("roots", {"sessionId": "session", "pageSize": 3}),
        ("children", {**obj, "tree": "visual", "pageToken": "next"}),
        ("members", obj),
        ("items", {**obj, "pageToken": "next", "pageSize": 200}),
        ("read", {**obj, "paths": [[{"kind": "type", "name": "Name"}]]}),
        ("bindings", {**obj, "memberKeys": ["key"]}),
        ("release", {"sessionId": "session", "objectIds": ["object"]}),
        ("detach", {"sessionId": "session"}),
    ]
    uri = "https://wintestkit.dev/schemas/rpc.schema.json"
    for method, params in cases:
        response = request(server, output, f"inspect.managed.{method}", params)
        assert "result" in response, response
        for suffix, value in (("Params", params), ("Result", response["result"])):
            name = f"InspectManaged{method.title()}{suffix}"
            validator = Draft202012Validator(
                {"$ref": f"{uri}#/$defs/{name}"}, registry=schema_registry
            )
            assert validator.is_valid(value), list(validator.iter_errors(value))  # pyright: ignore[reportUnknownMemberType]
    assert [name for name, _ in client.calls] == [
        "resolve",
        "roots",
        "children",
        "members",
        "items",
        "read",
        "bindings",
        "release",
    ]
    assert client.closed


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("identify", {"nodeId": ""}),
        ("attach", {"process": {"pid": 42}}),
        ("status", {"process": {"pid": True, "creationTimeUtc": "2026-01-01T00:00:00Z"}}),
        ("detach", {"sessionId": "x" * 129}),
        ("resolve", {"sessionId": "s", "nodeId": "n", "other": 1}),
        ("roots", {"sessionId": "s", "pageSize": True}),
        ("roots", {"sessionId": "s", "pageSize": 201}),
        ("children", {"sessionId": "s", "objectId": "o", "generation": 0, "tree": "visual"}),
        ("children", {"sessionId": "s", "objectId": "o", "generation": 1, "tree": "bad"}),
        ("members", {"sessionId": "s", "objectId": "o", "generation": True}),
        ("items", {"sessionId": "s", "objectId": "o", "generation": True}),
        ("items", {"sessionId": "s", "objectId": "o", "generation": 1, "pageSize": 201}),
        ("items", {"sessionId": "s", "objectId": "o"}),
        ("items", {"sessionId": "s", "objectId": "o", "generation": 1, "tree": "visual"}),
        ("read", {"sessionId": "s", "objectId": "o", "generation": 1, "paths": []}),
        ("bindings", {"sessionId": "s", "objectId": "o", "generation": 1, "memberKeys": []}),
        ("release", {"sessionId": "s", "objectIds": ["o"] * 257}),
    ],
)
def test_managed_parameter_validation(
    managed_server: Any, method: str, params: dict[str, Any]
) -> None:
    server, output, _ = managed_server
    assert request(server, output, f"inspect.managed.{method}", params)["error"]["code"] == -32602


def test_unknown_session_cross_session_object_and_generation_are_rejected(
    managed_server: Any,
) -> None:
    server, output, client = managed_server
    assert (
        request(server, output, "inspect.managed.roots", {"sessionId": "wrong"})["error"]["data"][
            "code"
        ]
        == "sessionStale"
    )
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    for object_id, generation in (("other", 1), ("object", 2)):
        error = request(
            server,
            output,
            "inspect.managed.members",
            {"sessionId": "session", "objectId": object_id, "generation": generation},
        )["error"]
        assert error["data"]["code"] == "objectStale"
    assert all(name != "members" for name, _ in client.calls)


def test_resolve_rejects_process_reuse(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})

    def reused(pid: int) -> ProcessIdentity:
        return ProcessIdentity(pid, "2027-01-01T00:00:00Z")

    monkeypatch.setattr(probe, "current_identity", reused)
    error = request(
        server, output, "inspect.managed.resolve", {"sessionId": "session", "nodeId": "n"}
    )["error"]
    assert error["data"]["code"] == "processReused" and not client.calls


@pytest.mark.parametrize(
    ("method", "target", "params"),
    [
        ("identify", "identify", {"nodeId": "n"}),
        ("attach", "attach", {"process": IDENTITY.to_json()}),
        ("status", "status", {"process": IDENTITY.to_json()}),
        ("detach", "close", {"sessionId": "session"}),
        ("resolve", "resolve", {"sessionId": "session", "nodeId": "n"}),
        ("roots", "roots", {"sessionId": "session"}),
        (
            "children",
            "children",
            {"sessionId": "session", "objectId": "object", "generation": 1, "tree": "visual"},
        ),
        ("members", "members", {"sessionId": "session", "objectId": "object", "generation": 1}),
        (
            "read",
            "read",
            {
                "sessionId": "session",
                "objectId": "object",
                "generation": 1,
                "paths": [[{"kind": "type", "name": "Name"}]],
            },
        ),
        (
            "bindings",
            "bindings",
            {"sessionId": "session", "objectId": "object", "generation": 1, "memberKeys": ["k"]},
        ),
        ("release", "release", {"sessionId": "session", "objectIds": ["object"]}),
    ],
)
def test_agent_errors_are_exposed_with_protocol_code(
    managed_server: Any,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    target: str,
    params: dict[str, Any],
) -> None:
    server, output, client = managed_server
    server._managed_clients["session"] = client
    server._managed_objects["session"] = {"object": 1}
    server._managed_holds["session"] = {"object": [client.owned(REF)]}

    def fail(*args: Any, **kwargs: Any) -> None:
        raise InspectorUnavailableError("Inspector operation failed", code="unsupportedTarget")

    if target == "identify":
        monkeypatch.setattr(probe, "identify", fail)
    elif target == "attach":
        monkeypatch.setattr(runtime, "attach_managed", fail)
    elif target == "status":
        monkeypatch.setattr(runtime.inspector_sessions(), "status", fail)
    else:
        monkeypatch.setattr(client, "release_refs" if target == "release" else target, fail)
    error = request(server, output, f"inspect.managed.{method}", params)["error"]
    data = error["data"]
    assert data["code"] == "unsupportedTarget"
    assert data["details"]["technical"] == "Inspector operation failed"
    assert error["message"] == f"{data['title']} {data['nextStep']}"
    assert "Inspector operation failed" not in error["message"]


def test_unexpected_managed_errors_do_not_expose_target_data(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    server, output, client = managed_server
    server._managed_clients["session"] = client

    def fail(**kwargs: Any) -> None:
        raise RuntimeError("private target value")

    monkeypatch.setattr(client, "roots", fail)
    error = request(server, output, "inspect.managed.roots", {"sessionId": "session"})["error"]
    assert error == {"code": -32603, "message": "internal error"}
    assert "private target value" not in caplog.text


def test_refresh_keeps_leases_and_session(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    monkeypatch.setattr(server, "_app", lambda required=False: None)

    def no_windows() -> list[int]:
        return []

    monkeypatch.setattr(win32, "desktop_windows", no_windows)
    assert "result" in request(server, output, "inspect.refresh", {})
    assert ("release", ["object"]) not in client.calls and not client.closed
    assert "result" in request(
        server,
        output,
        "inspect.managed.members",
        {"sessionId": "session", "objectId": "object", "generation": 1},
    )


def test_disabled_attach_does_not_create_registry(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = managed_server
    server.cfg = load_config(server.cfg.root, {"inspector.enabled": False})
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: pytest.fail("unexpected registry"))
    facts = request(server, output, "inspect.managed.identify", {"nodeId": "n"})["result"]
    assert facts["executable"] == "app.exe"
    error = request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})[
        "error"
    ]
    assert error["data"]["code"] == "inspectorDisabled"
    assert error["data"]["hint"] == "Set inspector.enabled to true in the project settings."
    assert error["data"]["actions"] == ["openSettings"]


def test_uia_properties_ignore_managed_aliases_without_probing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rpc_support import make_server
    from rpc_support import request as rpc_request

    server, output, button = make_server(tmp_path, monkeypatch)
    (tmp_path / "wintestkit.yaml").write_text(
        "property_aliases:\n  Kind: ClrFullClassName\n", encoding="utf-8"
    )
    rpc_request(server, output, "initialize", {"root": str(tmp_path)})
    fake_button = cast(Any, button)
    server.nodes[fake_button.runtime_id] = fake_button
    monkeypatch.setattr(probe, "identify", _unexpected_probe)
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: pytest.fail("unexpected registry"))
    for full in (False, True):
        response = rpc_request(
            server,
            output,
            "inspect.properties",
            {
                "nodeId": fake_button.runtime_id,
                "full": full,
            },
        )
        assert "result" in response, response


@pytest.mark.parametrize("valid", [True, False])
def test_initialize_capability_requires_successful_payload_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid: bool
) -> None:
    def verify() -> None:
        if not valid:
            raise InspectorUnavailableError("bad hash", code="payloadMismatch")

    monkeypatch.setattr(payload, "load_payload", lambda: SimpleNamespace(verify=verify))
    output = io.BytesIO()
    result = request(Server(output), output, "initialize", {"root": str(tmp_path)})["result"]
    assert result["capabilities"]["managedInspector"] is valid


@pytest.mark.parametrize("enabled", [True, False])
def test_initialize_reports_whether_the_project_turns_inspection_off(
    tmp_path: Path, enabled: bool
) -> None:
    (tmp_path / "wintestkit.yaml").write_text(
        f"inspector:\n  enabled: {str(enabled).lower()}\n", encoding="utf-8"
    )
    output = io.BytesIO()
    result = request(Server(output), output, "initialize", {"root": str(tmp_path)})["result"]
    assert result["config"]["inspectorEnabled"] is enabled


@pytest.mark.parametrize("tree", ["visual", "logical"])
def test_spy_wpf_children_identity_and_failures(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, tree: str
) -> None:
    server, output, client = managed_server
    refs = [
        ObjectRef("session", name, 1, TYPE, "dispatcher")
        for name in ("good", "peerless", "failed", "redacted")
    ]
    nodes = tuple(
        ManagedNode(ref, "label", True, False, identity=identity)
        for ref, identity in zip(
            refs, (NodeIdentity("Name", "Id"), NodeIdentity("Name"), None, None), strict=True
        )
    )
    monkeypatch.setattr(
        client,
        "children",
        lambda *args, **kwargs: client.own_hand_outs(Page(nodes, True, "snapshot", ())),
    )

    def read(*args: Any, **kwargs: Any) -> Any:
        return (), "read"

    monkeypatch.setattr(client, "read", read)
    parent_ref = ObjectRef("session", "parent", 1, TYPE, "dispatcher")
    server.nodes["window"] = WpfElement(client, parent_ref, 42)
    result = request(server, output, "inspect.children", {"nodeId": "window", "tree": tree})[
        "result"
    ]
    result = result["nodes"]
    assert [item["source"] for item in result] == ["wpf"] * 4
    assert result[0]["identity"] == {"type": "Test.Window", "xName": "Name", "automationId": "Id"}
    assert result[1]["identity"] == {"type": "Test.Window", "xName": "Name"}
    assert result[2]["identity"] == result[3]["identity"] == {"type": "Test.Window"}
    assert result[0]["hasChildren"] is (tree == "visual")
    assert result[0]["nodeId"].startswith("wpf:")
    with pytest.raises(Exception, match="This element changed since the tree was loaded"):
        Server._node(server, result[0]["nodeId"])
    server._release_managed_objects()
    released = {item for call in client.calls if call[0] == "release" for item in call[1]}
    assert released >= {"good", "peerless", "failed", "redacted"}
    assert result[0]["nodeId"] not in server.nodes


def test_picker_agent_resolution(managed_server: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.engine.spy import SpySession
    from wintestkit.uia import element as uia_element
    from wintestkit.uia import win32

    server, output, client = managed_server
    window = SimpleNamespace(process_id=42, framework_id="WPF")
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 321)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 999)
    monkeypatch.setattr(uia_element, "from_handle", lambda hwnd: window)
    monkeypatch.setattr(
        server,
        "_register",
        lambda element, **kwargs: {
            "nodeId": "window",
            "info": {"controlType": "Window", "name": "Fixture"},
            "hasChildren": True,
        },
    )
    root = ObjectRef("session", "root", 1, TYPE, "dispatcher")
    path = (
        ManagedNode(root, "root", True, True),
        ManagedNode(REF, "hit", False, False, identity=NodeIdentity("Peerless", None)),
    )
    calls: list[Any] = []

    def hit_test(hwnd: int, x: int, y: int, **kwargs: Any) -> HitTestResult:
        calls.append((hwnd, kwargs["include_path"]))
        return HitTestResult(
            REF, path if kwargs["include_path"] else None, {"type": "Run", "text": "Save"}
        )

    client.hit_test = hit_test
    client.state_get = lambda *a, **kw: SimpleNamespace(
        bounds=SimpleNamespace(x=1, y=2, width=30, height=40, to_json=lambda: {}),
        enabled=True,
        offscreen=False,
        focused=False,
        visible=True,
        uia_runtime_id=None,
        window_handle=321,
    )
    fallback = SimpleNamespace()
    hover = server._spy_resolve(fallback, 10, 20, False, "visual")
    assert hover.node["source"] == "wpf" and hover.rect.width == 30
    assert calls == [(999, False)]
    picked = server._spy_resolve(fallback, 10, 20, True, "visual")
    assert calls[-1] == (999, True)
    assert picked.node["identity"]["xName"] == "Peerless"
    assert picked.extra["innerElement"] == {"type": "Run", "text": "Save"}
    monkeypatch.setattr(SpySession, "start", lambda self: None)
    assert request(server, output, "spy.start", {"tree": "visual"})["result"] is None
    assert server.spy is not None
    output.seek(0)
    output.truncate()
    server.spy._on_hover(hover)
    server.spy._on_pick(picked)
    notifications = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [item["method"] for item in notifications] == ["spy.hover", "spy.picked"]
    assert all(item["params"]["node"]["source"] == "wpf" for item in notifications)
    result = request(
        server,
        output,
        "inspect.properties",
        {"nodeId": picked.node["nodeId"], "includeAncestors": True},
    )["result"]
    root_id = _managed_node_id(root)
    # The window row is a window node; the root visual is its only child.
    assert [ancestor["nodeId"] for ancestor in result["ancestors"]] == ["window", root_id]
    assert server._wpf_descriptions["window"]["windowNode"] is True
    assert server._wpf_descriptions["window"]["identity"]["type"] == "Test.Window"
    # A hit on the root visual itself is the child of the window row.
    client.hit_test = lambda *a, **kw: HitTestResult(root, (path[0],))
    root_pick = server._spy_resolve(fallback, 10, 20, True, "visual")
    assert root_pick.node["nodeId"] == root_id
    assert server._wpf_parents[root_id] == "window"
    assert "window" in server._wpf_windows
    client.hit_test = lambda *a, **kw: None
    assert server._spy_resolve(fallback, 0, 0, False, "visual").extra == {"source": "uia"}

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("failed")

    client.hit_test = fail
    assert server._spy_resolve(fallback, 0, 0, True, "visual").extra == {"source": "uia"}
    client.closed = True
    assert server._spy_resolve(fallback, 0, 0, False, "visual").extra == {
        "attachRequired": True,
        "process": IDENTITY.to_json(),
    }
    client.session = Session("session", IDENTITY, "faulted", 2, 0, (), error="blockedByPolicy")
    assert (
        server._spy_resolve(fallback, 0, 0, False, "visual").extra["blocked"]["code"]
        == "blockedByPolicy"
    )


def test_spy_wpf_attach_required_and_blocked(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, client = managed_server
    server.nodes["window"] = SimpleNamespace(process_id=42)
    server._wpf_windows.add("window")
    registry = FakeRegistry(client)
    monkeypatch.setattr(registry, "get", lambda identity: None)
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: registry)
    assert request(server, output, "inspect.children", {"nodeId": "window", "tree": "visual"})[
        "result"
    ] == {
        "attachRequired": True,
        "process": IDENTITY.to_json(),
    }
    monkeypatch.setattr(
        registry,
        "status",
        lambda identity: Session("session", IDENTITY, "faulted", 2, 0, (), error="blockedByPolicy"),
    )
    result = request(server, output, "inspect.children", {"nodeId": "window", "tree": "visual"})[
        "result"
    ]
    assert result["blocked"]["code"] == "blockedByPolicy"
    assert result["blocked"]["hint"] == "Ask your IT team to allow WinTestKit's inspector folder."
    assert result["blocked"]["actions"] == ["details", "checkSetup"]
    assert "blockedByPolicy" not in result["blocked"]["message"]


def test_spy_wpf_eviction_releases_handle(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:

    server, output, client = managed_server
    node = WpfElement(client, client.owned(REF), 42)
    server.nodes["old"] = node
    server._managed_clients["session"] = client
    server._remember_managed("session", REF.to_json())
    parent_ref = ObjectRef("session", "parent", 1, TYPE, "dispatcher")
    for index in range(4999):
        server.nodes[str(index)] = SimpleNamespace(process_id=42)
    new_ref = ObjectRef("session", "new", 1, TYPE, "dispatcher")
    monkeypatch.setattr(
        client,
        "children",
        lambda *args, **kwargs: Page(
            (ManagedNode(new_ref, "", False, False),), True, "snapshot", ()
        ),
    )
    server.nodes["window"] = WpfElement(client, parent_ref, 42)
    request(server, output, "inspect.children", {"nodeId": "window", "tree": "visual"})
    assert "old" not in server.nodes
    assert ("release", ["object"]) in client.calls
    server._release_managed_objects()


@pytest.mark.parametrize(
    "backend,enabled,framework,expected",
    [
        ("auto", True, "WPF", "wpf"),
        ("uia", True, "WPF", "uia"),
        ("auto", False, "WPF", "wpf"),
        ("auto", True, "Win32", "uia"),
    ],
)
def test_spy_root_source_and_uia_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    enabled: bool,
    framework: str,
    expected: str,
) -> None:
    from rpc_support import make_server
    from rpc_support import request as rpc_request

    server, output, _ = make_server(tmp_path, monkeypatch)
    rpc_request(server, output, "initialize", {"root": str(tmp_path)})
    server.cfg = load_config(tmp_path, {"backend": backend, "inspector.enabled": enabled})
    assert server.app is not None
    window = server.app.top_level_windows()[0]
    window.framework_id = framework
    root = rpc_request(server, output, "inspect.roots")["result"][0]
    assert root["source"] == expected
    if not enabled and expected == "wpf":
        result = rpc_request(
            server, output, "inspect.children", {"nodeId": root["nodeId"], "tree": "visual"}
        )["result"]
        assert result["blocked"]["code"] == "inspectorDisabled"
        assert result["blocked"]["hint"] == (
            "Set inspector.enabled to true in the project settings."
        )
    if expected == "uia":
        result = rpc_request(
            server, output, "inspect.children", {"nodeId": root["nodeId"], "tree": "logical"}
        )["result"]
        assert result["nodes"][0]["source"] == "uia"


def test_spy_wpf_pages(managed_server: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.errors import InspectorError

    server, output, client = managed_server
    refs = [ObjectRef("session", str(i), 1, TYPE, "dispatcher") for i in range(3)]
    calls: list[tuple[str | None, int]] = []
    reads: list[str] = []

    def children(
        *args: Any, page_token: str | None = None, page_size: int = 200, **kwargs: Any
    ) -> Page[Any]:
        calls.append((page_token, page_size))
        if page_token == "bad":
            raise InspectorError("invalid page token", code="invalidPageToken")
        selected = refs[:2] if page_token is None else refs[2:]
        return Page(
            tuple(ManagedNode(ref, "", False, False) for ref in selected),
            page_token is not None,
            "snapshot",
            (),
            "next" if page_token is None else None,
        )

    def read(object_id: str, *args: Any, **kwargs: Any) -> Any:
        reads.append(object_id)
        return (), "read"

    monkeypatch.setattr(client, "children", children)
    monkeypatch.setattr(client, "read", read)
    server.nodes["window"] = WpfElement(client, REF, 42)
    params = {"nodeId": "window", "tree": "visual", "pageSize": 2}
    first = request(server, output, "inspect.children", params)["result"]
    assert len(first["nodes"]) == 2 and reads == ["0", "0", "1", "1"]
    assert first["nextPageToken"] == "next"
    last = request(server, output, "inspect.children", {**params, "pageToken": "next"})["result"]
    assert len(last["nodes"]) == 1 and "nextPageToken" not in last
    assert reads == ["0", "0", "1", "1", "2", "2"] and calls == [(None, 2), ("next", 2)]
    error = request(server, output, "inspect.children", {**params, "pageToken": "bad"})["error"]
    assert error["data"]["code"] == "invalidPageToken"
    server._release_managed_objects()


def test_attached_wpf_window_properties_resolve_window_object(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:

    server, output, client = managed_server
    live_window = SimpleNamespace(process_id=42)
    server.nodes["window"] = SimpleNamespace(process_id=42, as_live=lambda: live_window)
    server._wpf_windows.add("window")

    def properties(node: Any, params: Any, peer: Any = None) -> dict[str, Any]:
        assert isinstance(node, WpfElement)
        assert node.ref == REF
        assert params["nodeId"] == "window"
        # The window's WPF peer may report a different runtime ID from the HWND
        # provider's, so the listed UIA root is passed on as the peer.
        assert peer is live_window
        return {"source": "wpf", "uiaMapped": True}

    monkeypatch.setattr(server, "_wpf_properties", properties)
    assert request(server, output, "inspect.properties", {"nodeId": "window"})["result"] == {
        "source": "wpf",
        "uiaMapped": True,
    }
    assert ("resolve", ((1, 2), None)) in client.calls
    server._release_managed_objects()


def test_spy_auto_wpf_without_tree_uses_uia(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rpc_support import make_server
    from rpc_support import request as rpc_request

    server, output, _ = make_server(tmp_path, monkeypatch)
    rpc_request(server, output, "initialize", {"root": str(tmp_path)})
    server.cfg = load_config(tmp_path, {"backend": "auto", "inspector.enabled": True})
    assert server.app is not None
    window = server.app.top_level_windows()[0]
    window.framework_id = "WPF"
    root = rpc_request(server, output, "inspect.roots")["result"][0]
    monkeypatch.setattr(
        runtime, "inspector_sessions", lambda: pytest.fail("unexpected attach or session lookup")
    )
    result = rpc_request(server, output, "inspect.children", {"nodeId": root["nodeId"]})["result"]
    assert isinstance(result, list)
    assert all(child["source"] == "uia" for child in result)


@pytest.mark.parametrize("peer", [True, False])
def test_spy_wpf_geometry_routes(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, peer: bool
) -> None:
    from wintestkit import live_preview
    from wintestkit.uia import win32
    from wintestkit.uia.element import Rect

    server, output, client = managed_server
    node = WpfElement(client, REF, 42)
    server.nodes["wpf-node"] = node
    state = SimpleNamespace(
        bounds=SimpleNamespace(x=10, y=20, width=30, height=40),
        visible_bounds=SimpleNamespace(x=10, y=20, width=30, height=40),
        window_handle=7,
        uia_runtime_id=(1, 2) if peer else None,
    )
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: True)
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: state)
    flashed: list[Any] = []
    raised: list[int] = []
    monkeypatch.setattr(server, "_flash", lambda rect, params: flashed.append(rect))
    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd + 1)
    monkeypatch.setattr(win32, "raise_window", lambda hwnd: raised.append(hwnd) or True)
    monkeypatch.setattr(
        live_preview, "capture_live_preview", lambda element, **_: {"reason": "test"}
    )
    assert (
        request(server, output, "inspect.highlight", {"nodeId": "wpf-node", "bringToFront": True})[
            "result"
        ]
        == {}
    )
    assert flashed == [Rect(10, 20, 30, 40)]
    assert raised == [8]
    assert request(server, output, "inspect.preview", {"nodeId": "wpf-node"})["result"] == {
        "reason": "test"
    }
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: False)
    for method in ("inspect.highlight", "inspect.preview"):
        assert request(server, output, method, {"nodeId": "wpf-node"})["error"]["code"] == -32005
    node.forget_release()


@pytest.mark.parametrize("value", ["", "Actual control text"])
def test_wpf_control_text_uses_bounded_actual_value(managed_server: Any, value: str) -> None:
    server, _, _ = managed_server
    calls: list[Any] = []

    def read(*args: Any, **kwargs: Any) -> Any:
        calls.append((args, kwargs))
        return [SimpleNamespace(value=SimpleNamespace(status="ok", scalar=value))], None

    client = SimpleNamespace(read=read)
    ref = SimpleNamespace(
        object_id="object", generation=1, is_winforms=False, type=SimpleNamespace(name="TextBox")
    )
    assert (
        server._wpf_control_text(client, ref, ("Example.TextBox",), time.monotonic() + 1) == value
    )
    assert len(calls) == 1
    assert (
        server._wpf_control_text(client, ref, ("Example.PasswordBox",), time.monotonic() + 1)
        is None
    )
    assert len(calls) == 1


def test_wpf_control_text_prefers_non_empty_content_after_empty_header(managed_server: Any) -> None:
    server, _, _ = managed_server
    values = iter(["", "Tab content"])

    def read(*args: Any, **kwargs: Any) -> Any:
        return [SimpleNamespace(value=SimpleNamespace(status="ok", scalar=next(values)))], None

    client = SimpleNamespace(read=read)
    ref = SimpleNamespace(
        object_id="object", generation=1, is_winforms=False, type=SimpleNamespace(name="TabItem")
    )
    assert server._wpf_control_text(client, ref, (None,), time.monotonic() + 1) == "Tab content"


@pytest.mark.parametrize("case", ["peer", "peerless", "unreachable", "password", "stale"])
def test_wpf_properties_and_managed_resolve(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, schema_registry: Registry[Any], case: str
) -> None:

    server, output, client = managed_server
    server._managed_clients["session"] = client
    node = WpfElement(client, REF, 42)
    server.nodes["wpf-node"] = node
    state = SimpleNamespace(
        bounds=None,
        window_handle=7,
        uia_runtime_id=None if case == "peerless" else (1, 2),
        enabled=True,
        offscreen=False,
        visible=True,
        focused=False,
    )
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: case != "stale")
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    monkeypatch.setattr(WpfElement, "state", lambda self: state)
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: state)
    calls: list[str] = []
    monkeypatch.setattr(
        "wintestkit.engine.legacy_helpers.indexed_helpers",
        lambda node: [{"name": "wItem", "parameters": []}],
    )

    def get_property(name: str) -> Any:
        calls.append(name)
        if name == "IsPassword":
            return case == "password"
        if "Value" in name:
            return "secret"
        return "peer"

    def as_uia(self: Any) -> Any:
        if case == "unreachable":
            raise NoUiaPeerError("no peer")
        return SimpleNamespace(get_property=get_property)

    monkeypatch.setattr(WpfElement, "as_uia", as_uia)
    params = {"nodeId": "wpf-node", "full": True, "include": ["ValueValue"]}
    properties = request(server, output, "inspect.properties", params)
    resolve = request(
        server, output, "inspect.managed.resolve", {"sessionId": "session", "nodeId": "wpf-node"}
    )
    if case == "stale":
        assert properties["error"]["code"] == resolve["error"]["code"] == -32005
    else:
        result = properties["result"]
        assert result["source"] == "wpf"
        assert result["indexedHelpers"] == [{"name": "wItem", "parameters": []}]
        assert result["properties"]["ClrFullClassName"] == "Test.Window"
        mapped = case not in ("peerless", "unreachable")
        assert result["uiaMapped"] == mapped
        assert ("uia" in result) == mapped
        assert resolve["result"]["object"] == REF.to_json()
        assert not any(call[0] == "resolve" for call in client.calls)
        for name, value in (
            ("InspectPropertiesResult", {k: v for k, v in result.items() if k != "indexedHelpers"}),
            ("InspectManagedResolveResult", resolve["result"]),
        ):
            validator = Draft202012Validator(
                {"$ref": f"https://wintestkit.dev/schemas/rpc.schema.json#/$defs/{name}"},
                registry=schema_registry,
            )
            assert validator.is_valid(value), list(validator.iter_errors(value))
        if case == "password":
            assert "secret" not in json.dumps(result)
            assert not any("value" in name.lower() for name in calls)
    node.forget_release()


@pytest.mark.parametrize("mapped", [False, True])
def test_wpf_coverage_definitions_and_suggestion(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, mapped: bool
) -> None:
    from wintestkit.engine import suggest
    from wintestkit.errors import NoUiaPeerError
    from wintestkit.uia.element import ElementInfo

    server, output, client = managed_server
    node = WpfElement(client, REF, 42)
    server.nodes["wpf-node"] = node
    info = ElementInfo("id", "name", "Button", "Button", "WPF", 42, None, True, False, False, "1.2")
    server.node_infos["wpf-node"] = info
    peer = SimpleNamespace(runtime_id="1.2", info=lambda: info)
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: True)
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    monkeypatch.setattr(WpfElement, "info", lambda self: info)

    def as_uia(self: Any) -> Any:
        if not mapped:
            raise NoUiaPeerError("no peer")
        return peer

    monkeypatch.setattr(WpfElement, "as_uia", as_uia)
    monkeypatch.setattr(
        WpfElement, "state", lambda self: SimpleNamespace(window_handle=123, uia_runtime_id=(1, 2))
    )
    monkeypatch.setattr(
        "wintestkit.backends.mapping.map_runtime_ids",
        lambda groups: {(123, (1, 2)): peer} if mapped else {},
    )
    monkeypatch.setattr(server, "_app", lambda *args: object())

    class FakeCoverage:
        def covered_nodes(self, app: Any, nodes: Any, *, elements: Any) -> Any:
            assert set(elements) == set(nodes)
            return {
                "covered": {key: {"count": 1, "first": "Page.button"} for key in nodes},
                "pending": [],
            }

        def definitions_of(self, app: Any, node_id: str, node_info: Any, *, node: Any) -> Any:
            return {
                "definitions": [node_id] if node_id == "1.2" else [],
                "errors": [],
                "pageCount": 1,
                "appRunning": True,
            }

    monkeypatch.setattr(server, "_coverage", lambda: FakeCoverage())
    monkeypatch.setattr(
        suggest,
        "suggest_locator",
        lambda element, app, **kwargs: SimpleNamespace(to_dict=lambda: {"code": "ok"}),
    )
    coverage = request(server, output, "inspect.coverage", {"nodeIds": ["wpf-node"]})["result"]
    assert "wpf-node" in coverage["covered"]
    definitions = request(server, output, "inspect.definitions", {"nodeId": "wpf-node"})["result"]
    assert definitions["definitions"] == ["1.2"]
    suggestion = request(server, output, "suggest.locator", {"nodeId": "wpf-node"})
    assert suggestion["result"]["code"] == "ok"
    node.forget_release()


class ObjectsClient(FakeClient):
    """Inspected objects by id: the UI Automation id the inspector has for each, and its x:Name."""

    def __init__(self, objects: dict[str, tuple[tuple[int, ...] | None, str]]) -> None:
        super().__init__()
        self.objects = objects

    def state_get(self, ref: ObjectRef, **kwargs: Any) -> Any:
        return SimpleNamespace(
            bounds=None,
            window_handle=7,
            uia_runtime_id=self.objects[ref.object_id][0],
            enabled=True,
            offscreen=False,
            focused=False,
        )

    def read(self, object_id: str, generation: int, paths: Any, **kwargs: Any) -> Any:
        self.calls.append(("read", (object_id, generation, paths)))
        if object_id not in self.objects:
            raise InspectorError("The object is gone", code="objectStale")
        name = self.objects[object_id][1]
        return (
            tuple(
                PathValue(
                    path,
                    Value(
                        "ok", "string", "String", "String", name if path[0].name == "Name" else ""
                    ),
                )
                for path in paths
            ),
            "read",
        )

    def identity_reads(self) -> list[str]:
        """The objects whose UI Automation properties were asked for, in order."""
        return [
            what[0] for call, what in self.calls if call == "read" and what[2][0][0].kind == "uia"
        ]


def _object_rows(server: Any, client: ObjectsClient, *object_ids: str) -> list[str]:
    """Rows of the Spy tree for these objects, with the ids that the tree gives them."""
    from wintestkit.uia.element import ElementInfo

    rows = []
    for object_id in object_ids:
        ref = ObjectRef("session", object_id, 1, TYPE, "dispatcher")
        node_id = _managed_node_id(ref)
        server.nodes[node_id] = WpfElement(client, ref, 42)
        server.node_infos[node_id] = ElementInfo(
            "", "", "Row", "Test.Row", "WPF", 42, None, True, False, False, node_id
        )
        rows.append(node_id)
    return rows


@pytest.fixture
def unmapped_objects(managed_server: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A server with a page that defines ``target``, in an app where UI Automation finds nothing.

    The definitions are looked up for real; only the search in the application is replaced.
    """
    from wintestkit import coverage

    server, output, _ = managed_server
    (tmp_path / "page.py").write_text(
        "from wintestkit import Element, Page, Window\n\n\n"
        "class MainPage(Page):\n"
        '    window = Window("Name", "Demo")\n'
        '    target = Element("WPFControlName", "Target")\n',
        encoding="utf-8",
    )
    client = ObjectsClient({"target": (None, "Target"), "other": (None, "Other")})
    monkeypatch.setattr(runtime, "managed_client_for", lambda *args, **kwargs: client)
    monkeypatch.setattr(server, "_app", lambda *args: SimpleNamespace(pids=[42]))
    monkeypatch.setattr(coverage.Coverage, "_ui_epoch", staticmethod(lambda app: ()))
    monkeypatch.setattr("wintestkit.backends.mapping.map_runtime_ids", lambda groups: {})
    monkeypatch.setattr("wintestkit.backends.element.map_runtime_ids", lambda groups: {})

    def resolve_binding(app: Any, binding: Any) -> tuple[Any, ...]:
        assert binding.page_path == "MainPage.target"
        # Another wrapper than the row's, as every search returns.
        return (WpfElement(client, ObjectRef("session", "target", 1, TYPE, "dispatcher"), 42),)

    monkeypatch.setattr(coverage, "resolve_binding", resolve_binding)
    return server, output, client


@pytest.mark.parametrize(
    "runtime_id",
    [
        pytest.param((7, 42, 1), id="listed-under-another-id"),  # a hosted control, a tab
        pytest.param(None, id="no-peer"),  # a panel
    ],
)
def test_definitions_of_an_object_that_ui_automation_does_not_find(
    unmapped_objects: Any, runtime_id: tuple[int, ...] | None
) -> None:
    server, output, client = unmapped_objects
    other_id = None if runtime_id is None else (7, 42, 2)
    client.objects = {"target": (runtime_id, "Target"), "other": (other_id, "Other")}
    target, other = _object_rows(server, client, "target", "other")
    found = [
        request(server, output, "inspect.definitions", {"nodeId": row})["result"]
        for row in (target, other)
    ]
    assert [[each["qualname"] for each in one["definitions"]] for one in found] == [
        ["MainPage.target"],
        [],
    ]
    coverage = request(server, output, "inspect.coverage", {"nodeIds": [target, other]})["result"]
    assert coverage == {
        "covered": {target: {"count": 1, "bindingCount": 1, "first": "MainPage.target"}},
        "pending": [],
    }


def test_coverage_answers_for_mapped_and_unmapped_objects_together(
    unmapped_objects: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia.element import ElementInfo

    server, output, client = unmapped_objects
    client.objects = {"target": (None, "Target"), "mapped": ((7, 42, 3), "Mapped")}
    # "gone" is no longer in the application when its values are read.
    target, mapped, gone = _object_rows(server, client, "target", "mapped", "gone")
    server.nodes[gone]._state = SimpleNamespace(window_handle=7, uia_runtime_id=None)
    again = "another-row-of-the-target"
    server.nodes[again], server.node_infos[again] = server.nodes[target], server.node_infos[target]
    info = ElementInfo("", "", "Pane", "", "WPF", 42, None, True, False, False, "7.42.3")
    monkeypatch.setattr(
        "wintestkit.backends.mapping.map_runtime_ids",
        lambda groups: {(7, (7, 42, 3)): SimpleNamespace(info=lambda: info)},
    )
    asked: list[Any] = []

    def covered_nodes(app: Any, infos: Any, *, elements: Any) -> Any:
        asked.append((infos, elements))
        return {"covered": {key: {"count": 1} for key in infos}, "pending": []}

    monkeypatch.setattr(server, "_coverage", lambda: SimpleNamespace(covered_nodes=covered_nodes))
    rows = [gone, target, mapped, again]
    result = request(server, output, "inspect.coverage", {"nodeIds": rows})["result"]
    assert set(result["covered"]) == {target, mapped, again}
    assert result["pending"] == []
    ((infos, elements),) = asked
    assert set(infos) == set(elements) == {"wpf:session:target:1", "7.42.3"}
    assert infos["7.42.3"] is info
    assert client.identity_reads() == ["gone", "target"]  # nothing is read for the mapped one


def test_coverage_leaves_objects_it_has_no_time_to_read_for_the_next_call(
    unmapped_objects: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, client = unmapped_objects
    names = [f"other{index}" for index in range(4)] + ["target"]
    client.objects = {name: (None, name.capitalize()) for name in names}
    rows = _object_rows(server, client, *names)
    # No time at all: a call still reads one object, so that asking again gets to the end.
    monkeypatch.setattr("wintestkit.coverage.DEFAULT_BUDGET_SECONDS", 0.0)
    covered: dict[str, Any] = {}
    pending, calls = rows, 0
    while pending:
        result = request(server, output, "inspect.coverage", {"nodeIds": pending})["result"]
        assert result["pending"] == pending[1:]
        covered |= result["covered"]
        pending = result["pending"]
        calls += 1
    assert calls == len(names)
    assert client.identity_reads() == names
    assert list(covered) == [rows[-1]]


def test_coverage_searches_a_window_once_for_objects_it_does_not_find(
    unmapped_objects: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, client = unmapped_objects
    names = ["other0", "other1", "target"]
    client.objects = {name: ((7, 42, i), name.capitalize()) for i, name in enumerate(names)}
    rows = _object_rows(server, client, *names)
    searches: list[Any] = []

    def search(groups: Any) -> dict[Any, Any]:
        searches.append(groups)
        return {}

    monkeypatch.setattr("wintestkit.backends.mapping.map_runtime_ids", search)
    monkeypatch.setattr("wintestkit.coverage.DEFAULT_BUDGET_SECONDS", 0.0)
    pending = rows
    while pending:
        result = request(server, output, "inspect.coverage", {"nodeIds": pending})["result"]
        pending = result["pending"]
    assert list(result["covered"]) == [rows[-1]]
    again = request(server, output, "inspect.coverage", {"nodeIds": [rows[-1]]})["result"]
    assert again["covered"] == result["covered"]
    assert searches == [{7: [(7, 42, 0), (7, 42, 1), (7, 42, 2)]}]


def test_wpf_ancestors_use_walked_nodes(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32
    from wintestkit.uia.element import ElementInfo

    server, output, client = managed_server
    root_info = ElementInfo(
        "", "root", "Window", "Window", "WPF", 42, None, True, False, False, "root"
    )
    server.node_infos["root"] = root_info
    server.nodes["root"] = SimpleNamespace(process_id=42)
    server._wpf_windows.add("root")
    refs = [ObjectRef("session", name, 1, TYPE, "dispatcher") for name in ("parent", "child")]

    def children(object_id: str, *args: Any, **kwargs: Any) -> Any:
        ref = refs[0] if object_id == REF.object_id else refs[1]
        return Page((ManagedNode(ref, "Window", True, False),), True, "snapshot", ())

    monkeypatch.setattr(client, "children", children)
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: True)
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    state = SimpleNamespace(
        bounds=None,
        window_handle=7,
        uia_runtime_id=None,
        enabled=True,
        offscreen=False,
        visible=True,
        focused=False,
    )
    monkeypatch.setattr(WpfElement, "state", lambda self: state)
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: state)
    parent = request(server, output, "inspect.children", {"nodeId": "root", "tree": "visual"})[
        "result"
    ]["nodes"][0]
    child = request(
        server, output, "inspect.children", {"nodeId": parent["nodeId"], "tree": "visual"}
    )["result"]["nodes"][0]
    result = request(
        server, output, "inspect.properties", {"nodeId": child["nodeId"], "includeAncestors": True}
    )["result"]
    assert [item["nodeId"] for item in result["ancestors"]] == ["root", parent["nodeId"]]
    # The Properties sidebar derives Parent, FullName and Name from these: the owning window first,
    # then the immediate parent, each described like a tree node, plus the keys it reads directly.
    assert result["source"] == "wpf"
    assert all({"nodeId", "info"} <= set(item) for item in result["ancestors"])
    assert {"ClrFullClassName", "x:Name", "Visible", "IsEnabled", "Bounds"} <= set(
        result["properties"]
    )
    assert (
        request(server, output, "inspect.properties", {"nodeId": child["nodeId"]})["result"][
            "ancestors"
        ]
        == []
    )

    # Show parent boxes outlines the same chain, for WPF objects and what they host.
    shown: list[Any] = []
    kinds: list[Any] = []

    def show(turn: int, members: Any, window: int, *args: Any) -> None:
        kinds.append([(member.name.kind, member.selected) for member in members])
        shown.append(([member.node_id for member in members], window))

    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd + 1)
    monkeypatch.setattr(server._parent_boxes, "show", show)
    shown_for = request(server, output, "inspect.showParents", {"nodeId": child["nodeId"]})
    assert shown_for["result"] == {"boxes": []}
    kind = child["info"]["controlType"]
    assert kinds.pop() == [("Window", False), (kind, False), (kind, True)]
    # The ids are the tree's own, so the Spy can mark the rows of the outlined objects.
    ids = ["root", parent["nodeId"], child["nodeId"]]
    assert shown.pop() == (ids, 8)
    hosted = ElementInfo("", "Hosted", "Edit", "Edit", "Win32", 42, None, True, False, False, "1.9")
    server.node_infos["hosted"] = hosted
    server.nodes["hosted"] = SimpleNamespace(process_id=42)
    server._wpf_parents["hosted"] = child["nodeId"]
    request(server, output, "inspect.showParents", {"nodeId": "hosted"})
    assert kinds.pop() == [("Window", False), (kind, False), (kind, False), ("Edit", True)]
    assert shown.pop() == ([*ids, "hosted"], 8)
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: False)
    gone = request(server, output, "inspect.showParents", {"nodeId": child["nodeId"]})
    assert gone["error"]["code"] == -32005
    server._release_managed_objects()


def test_hwnd_host_pages_and_mapping_failure(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:

    server, _, client = managed_server
    host_type = TypeInfo(
        "ChildHost",
        "Fixture.ChildHost",
        "Fixture",
        "Fixture.ChildHost, Fixture",
        ("System.Windows.Interop.HwndHost",),
    )
    host_ref = replace(REF, object_id="host", type=host_type)
    host = WpfElement(client, host_ref, 42)
    child_ref = replace(REF, object_id="visual")
    monkeypatch.setattr(
        client,
        "children",
        lambda *a, **kw: Page(
            (ManagedNode(child_ref, "visual", False, False),), True, "snapshot", ()
        ),
    )
    hosted = ["native-a", "native-b"]
    monkeypatch.setattr(server, "_hosted_children", lambda node: hosted)
    monkeypatch.setattr(
        server,
        "_register_nodes",
        lambda nodes, **kw: [{"nodeId": n, "source": "uia"} for n in nodes],
    )
    first = server._wpf_children(host, "visual", 2, None, "host")
    assert [n["nodeId"] for n in first["nodes"]] == [first["nodes"][0]["nodeId"], "native-a"]
    assert first["nodes"][0]["source"] == "wpf"
    second = server._wpf_children(host, "visual", 2, first["nextPageToken"], "host")
    assert [n["nodeId"] for n in second["nodes"]] == ["native-b"]
    assert "nextPageToken" not in second
    monkeypatch.setattr(server, "_hosted_children", lambda node: [])
    monkeypatch.setattr(client, "children", lambda *a, **kw: Page((), True, "snapshot", ()))
    assert server._wpf_children(host, "visual", 2, None, "host") == {"nodes": []}
    host.forget_release()


def test_host_peer_mapping_failure_is_empty(managed_server: Any) -> None:
    server, _, _ = managed_server

    def fail() -> Any:
        raise RuntimeError("no peer")

    assert server._hosted_children(SimpleNamespace(as_uia=fail)) == []


def test_hwnd_host_advertises_children(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:

    server, _, client = managed_server
    host_type = TypeInfo(
        "ChildHost",
        "Fixture.ChildHost",
        "Fixture",
        "Fixture.ChildHost, Fixture",
        ("System.Windows.Interop.HwndHost",),
    )
    host_ref = replace(REF, object_id="host", type=host_type)
    monkeypatch.setattr(
        client,
        "children",
        lambda *a, **kw: Page((ManagedNode(host_ref, "host", False, False),), True, "snapshot", ()),
    )
    monkeypatch.setattr(server, "_hosted_children", lambda node: [object()])
    parent = WpfElement(client, REF, 42)
    result = server._wpf_children(parent, "visual", 10, None, "parent")
    assert result["nodes"][0]["hasChildren"] is True
    parent.forget_release()


def test_picker_reveals_hosted_uia_under_wpf_host(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import element as uia_element
    from wintestkit.uia import win32

    server, _, client = managed_server
    host_type = TypeInfo(
        "ChildHost",
        "Fixture.ChildHost",
        "Fixture",
        "Fixture.ChildHost, Fixture",
        ("System.Windows.Interop.HwndHost",),
    )
    host_ref = replace(REF, object_id="host", type=host_type)
    root_ref = replace(REF, object_id="root")
    client.hit_test = lambda *a, **kw: HitTestResult(
        host_ref,
        (ManagedNode(root_ref, "root", True, False), ManagedNode(host_ref, "host", False, False)),
    )
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 321)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 999)
    monkeypatch.setattr(
        uia_element, "from_handle", lambda hwnd: SimpleNamespace(process_id=42, framework_id="WPF")
    )

    class Peer:
        def __init__(self, name: str, parent: Any = None) -> None:
            self.name, self._parent = name, parent
            self.children: list[Any] = []

        def parent(self) -> Any:
            return self._parent

        def same_as(self, other: Any) -> bool:
            return self is other

        def find_all(self, *args: Any, **kwargs: Any) -> list[Any]:
            return self.children

    peer = Peer("host")
    native = Peer("native", peer)
    peer.children = [native]
    monkeypatch.setattr(WpfElement, "as_uia", lambda self: peer)
    monkeypatch.setattr(server, "_hosted_children", lambda node: [native])
    monkeypatch.setattr(
        server, "_register_nodes", lambda nodes, **kw: [{"nodeId": "native", "source": "uia"}]
    )
    monkeypatch.setattr(
        server, "_register", lambda node, *args, **kwargs: {"nodeId": "window", "source": "uia"}
    )
    picked = server._spy_resolve(native, 10, 20, True, "visual")
    assert picked.node["nodeId"] == "native"
    host_id = server._wpf_parents["native"]
    assert server._wpf_descriptions[host_id]["identity"]["type"] == "Fixture.ChildHost"
    root_id = server._wpf_parents[host_id]
    assert server._wpf_descriptions[root_id]["identity"]["type"] == "Test.Window"
    assert server._wpf_parents[root_id] == "window"


def test_picker_uses_registered_hosted_node_before_window_hit_test(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    server, _, _ = managed_server

    class Native:
        process_id = 42

        def same_as(self, other: Any) -> bool:
            return isinstance(other, Native)

    description = {"nodeId": "host~0", "source": "uia"}
    server.nodes["host~0"] = Native()
    server._wpf_parents["host~0"] = "host"
    server._wpf_descriptions["host~0"] = description

    def unexpected_hit(point: Any) -> Any:
        pytest.fail("a registered hosted hit should not depend on the window under the point")

    monkeypatch.setattr(win32, "WindowFromPoint", unexpected_hit)
    picked = server._spy_resolve(Native(), 10, 20, True, "visual")
    assert picked.node == description
    assert server._wpf_parents[picked.node["nodeId"]] == "host"


def test_attach_errors_include_code_and_hint(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.inspector.hints import inspector_error_hint

    server, output, _ = managed_server

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise InspectorUnavailableError("owned by another session", code="alreadyAttached")

    monkeypatch.setattr(runtime, "attach_managed", fail)
    error = request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})[
        "error"
    ]
    data = error["data"]
    assert data["code"] == "alreadyAttached"
    assert data["details"]["technical"] == "owned by another session"
    assert error["message"] == f"{data['title']} {data['nextStep']}"
    assert "owned by another session" not in error["message"]
    assert data["hint"] == inspector_error_hint("alreadyAttached", app=data["app"])


def test_full_application_gets_its_own_advice(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It shares its code with an older inspector's refusal, whose advice doesn't help here."""
    server, output, _ = managed_server

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise InspectorUnavailableError(
            "no free connection", code="alreadyAttached", message_code="sessionLimit"
        )

    monkeypatch.setattr(runtime, "attach_managed", fail)
    error = request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})[
        "error"
    ]
    data = error["data"]
    assert data["code"] == "alreadyAttached"
    assert data["title"].startswith("Too many WinTestKit windows and test runs")
    assert data["nextStep"] == data["hint"]
    assert "raise the limit in the project settings" in data["nextStep"]
    assert "openSettings" in data["actions"] and "closeApp" not in data["actions"]
    assert error["message"] == f"{data['title']} {data['nextStep']}"


def test_non_ready_attach_reports_reason(managed_server: Any) -> None:
    server, output, client = managed_server
    client.session = replace(SESSION, state="faulted", error="alreadyAttached")
    error = request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})[
        "error"
    ]
    assert error["data"]["code"] == "alreadyAttached"
    assert "faulted" in error["data"]["details"]["technical"]
    assert "faulted" not in error["message"]


def test_identify_names_the_process_of_a_node_whose_session_was_detached(
    managed_server: Any,
) -> None:
    """Attach identifies the selected node first: a closed session must not make that fail."""

    server, output, client = managed_server
    node = WpfElement(client, REF, 42)
    server.nodes["wpf-node"] = node
    client.session = replace(SESSION, state="detached", error="notAttached")
    # The closed client cannot answer; asking it would raise sessionStale ("Inspector session is not ready").
    facts = request(server, output, "inspect.managed.identify", {"nodeId": "wpf-node"})
    assert facts["result"]["executable"] == "app.exe"
    assert facts["result"]["process"] == IDENTITY.to_json()
    node.forget_release()


def test_identify_keeps_asking_a_ready_session_whether_the_element_is_gone(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:

    server, output, client = managed_server
    node = WpfElement(client, REF, 42)
    server.nodes["wpf-node"] = node
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: False)
    assert (
        request(server, output, "inspect.managed.identify", {"nodeId": "wpf-node"})["error"]["code"]
        == -32005
    )

    def closed_meanwhile(self: Any) -> bool:
        raise InspectorUnavailableError("Inspector session is not ready", code="sessionStale")

    monkeypatch.setattr(WpfElement, "is_alive", closed_meanwhile)
    assert "result" in request(server, output, "inspect.managed.identify", {"nodeId": "wpf-node"})

    def broken(self: Any) -> bool:
        raise InspectorUnavailableError("Inspector denied", code="accessDenied")

    monkeypatch.setattr(WpfElement, "is_alive", broken)
    assert (
        request(server, output, "inspect.managed.identify", {"nodeId": "wpf-node"})["error"][
            "data"
        ]["code"]
        == "accessDenied"
    )
    node.forget_release()


def test_resolve_of_a_node_from_a_detached_session_is_stale_not_unavailable(
    managed_server: Any,
) -> None:

    server, output, _ = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    old = FakeClient()
    old.session = replace(SESSION, session_id="old", state="detached", error="notAttached")
    node = WpfElement(old, replace(REF, session_id="old"), 42)  # type: ignore[arg-type]
    server.nodes["wpf-old"] = node
    error = request(
        server, output, "inspect.managed.resolve", {"sessionId": "session", "nodeId": "wpf-old"}
    )["error"]
    assert error["data"]["code"] == "objectStale"
    node.forget_release()


WINFORMS_BASES = (
    "System.Windows.Forms.ButtonBase",
    "System.Windows.Forms.Control",
    "System.ComponentModel.Component",
    "System.Object",
)
WINFORMS_TYPE = TypeInfo(
    "Button",
    "System.Windows.Forms.Button",
    "System.Windows.Forms",
    "System.Windows.Forms.Button, System.Windows.Forms",
    WINFORMS_BASES,
)
WINFORMS_REF = ObjectRef("session", "button", 1, WINFORMS_TYPE, "dispatcher")


def _winforms_facts(
    pid: int, runtime_name: Any = "net10", architecture: str = "x64"
) -> ProcessFacts:
    return ProcessFacts(
        IDENTITY, "app.exe", architecture, runtime_name, False, 1, "sid", "medium", True
    )


def test_object_ref_tells_winforms_objects_from_wpf_objects() -> None:
    assert WINFORMS_REF.is_winforms and not WINFORMS_REF.is_winforms_item
    item_type = TypeInfo(
        "ToolStripMenuItem",
        "System.Windows.Forms.ToolStripMenuItem",
        "System.Windows.Forms",
        "System.Windows.Forms.ToolStripMenuItem, System.Windows.Forms",
        ("System.Windows.Forms.ToolStripDropDownItem", "System.Windows.Forms.ToolStripItem"),
    )
    item = ObjectRef("session", "item", 1, item_type, "dispatcher")
    assert item.is_winforms and item.is_winforms_item
    assert not REF.is_winforms and not REF.is_winforms_item


def test_winforms_control_text_reads_text_and_skips_sensitive_names(managed_server: Any) -> None:
    server, _, _ = managed_server
    paths: list[Any] = []

    def read(*args: Any, **kwargs: Any) -> Any:
        paths.append(args[2][0][0].name)
        return [SimpleNamespace(value=SimpleNamespace(status="ok", scalar="OK"))], None

    client = SimpleNamespace(read=read)
    assert (
        server._wpf_control_text(client, WINFORMS_REF, ("button1",), time.monotonic() + 1) == "OK"
    )
    assert paths == ["Text"]
    assert (
        server._wpf_control_text(client, WINFORMS_REF, ("passwordBox",), time.monotonic() + 1)
        is None
    )
    assert paths == ["Text"]


def test_managed_kind_takes_over_winforms_only_when_the_agent_can_attach(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, _, _ = managed_server
    form = SimpleNamespace(process_id=42, framework_id="WinForm")
    assert server._managed_kind(SimpleNamespace(process_id=7, framework_id="WPF")) == "wpf"
    assert server._managed_kind(SimpleNamespace(process_id=7, framework_id="Win32")) is None
    monkeypatch.setattr(probe, "identify", _winforms_facts)
    assert server._managed_kind(form) == "winforms"
    assert server._wpf_enabled(form)
    for facts in (_winforms_facts(42, None), _winforms_facts(42, "net10", "arm64")):
        server._winforms_support.clear()
        monkeypatch.setattr(probe, "identify", lambda pid, facts=facts: facts)
        assert server._managed_kind(form) is None

    def broken(pid: int) -> Any:
        raise InspectorUnavailableError("denied", code="accessDenied")

    server._winforms_support.clear()
    monkeypatch.setattr(probe, "identify", broken)
    assert server._managed_kind(form) is None
    # One answer per process and refresh: no second probe.
    monkeypatch.setattr(probe, "identify", _unexpected_probe)
    assert server._managed_kind(form) is None
    server.cfg = load_config(server.cfg.root, {"backend": "uia"})
    assert server._managed_kind(SimpleNamespace(process_id=7, framework_id="WPF")) is None


def test_roots_of_a_winforms_application_use_the_winforms_source(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    server, _, _ = managed_server
    monkeypatch.setattr(probe, "identify", _winforms_facts)
    monkeypatch.setattr(win32, "list_processes", lambda: [(42, "app.exe")])
    server.nodes["form"] = SimpleNamespace(process_id=42, framework_id="WinForm")
    server.nodes["native"] = SimpleNamespace(process_id=43, framework_id="Win32")
    nodes = [
        {"nodeId": "form", "info": {"processId": 42}},
        {"nodeId": "native", "info": {"processId": 43}},
    ]
    server._mark_roots(nodes)
    assert [node["source"] for node in nodes[:1]] == ["winforms"]
    assert "source" not in nodes[1]
    assert server._wpf_windows == {"form"}


def test_identify_reports_whether_winforms_is_loaded(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = managed_server
    monkeypatch.setattr(probe, "identify", _winforms_facts)
    facts = request(server, output, "inspect.managed.identify", {"nodeId": "n"})["result"]
    assert facts["winformsLoaded"] is True and facts["wpfLoaded"] is False
    monkeypatch.setattr(probe, "identify", _facts)
    facts = request(server, output, "inspect.managed.identify", {"nodeId": "n"})["result"]
    assert facts["winformsLoaded"] is False and facts["wpfLoaded"] is True


def test_winforms_children_get_winforms_ids_names_and_text(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, client = managed_server
    node = ManagedNode(
        WINFORMS_REF, "Button", False, False, identity=NodeIdentity("button1", "button1")
    )
    monkeypatch.setattr(client, "children", lambda *a, **kw: Page((node,), True, "snapshot", ()))
    read_names: list[str] = []

    def read(object_id: str, generation: int, paths: Any, **kwargs: Any) -> Any:
        read_names.append(paths[0][0].name)
        return (PathValue(paths[0], Value("ok", "string", "String", "String", "OK")),), "read"

    monkeypatch.setattr(client, "read", read)
    server.nodes["window"] = WpfElement(client, REF, 42)
    item = request(server, output, "inspect.children", {"nodeId": "window", "tree": "visual"})[
        "result"
    ]["nodes"][0]
    assert item["nodeId"].startswith("winforms:") and item["source"] == "winforms"
    assert item["identity"] == {
        "type": "System.Windows.Forms.Button",
        "xName": "button1",
        "automationId": "button1",
    }
    assert item["info"]["name"] == "OK"
    assert item["info"]["frameworkId"] == "WinForms"
    assert item["info"]["controlType"] == "Button"
    assert read_names == ["Text"]
    server._release_managed_objects()


def test_picker_resolves_winforms_controls_through_the_agent(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import element as uia_element
    from wintestkit.uia import win32

    server, _, client = managed_server
    window = SimpleNamespace(process_id=42, framework_id="WinForm")
    monkeypatch.setattr(probe, "identify", _winforms_facts)
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 321)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 999)
    monkeypatch.setattr(uia_element, "from_handle", lambda hwnd: window)
    monkeypatch.setattr(
        server,
        "_register",
        lambda element, **kwargs: {
            "nodeId": "window",
            "info": {"controlType": "Window", "name": "Fixture"},
            "hasChildren": True,
        },
    )
    form_type = TypeInfo(
        "Form",
        "System.Windows.Forms.Form",
        "System.Windows.Forms",
        "System.Windows.Forms.Form, System.Windows.Forms",
        ("System.Windows.Forms.ContainerControl", "System.Windows.Forms.Control"),
    )
    form = ObjectRef("session", "form", 1, form_type, "dispatcher")
    path = (
        ManagedNode(form, "Form", True, True, identity=NodeIdentity("mainForm", "mainForm")),
        ManagedNode(
            WINFORMS_REF, "Button", False, False, identity=NodeIdentity("button1", "button1")
        ),
    )
    client.hit_test = lambda hwnd, x, y, **kw: HitTestResult(
        WINFORMS_REF, path if kw["include_path"] else None
    )
    client.state_get = lambda *a, **kw: SimpleNamespace(
        bounds=SimpleNamespace(x=1, y=2, width=30, height=40, to_json=lambda: {}),
        enabled=True,
        offscreen=False,
        focused=False,
        visible=True,
        uia_runtime_id=None,
        window_handle=321,
    )
    hover = server._spy_resolve(SimpleNamespace(), 10, 20, False, "visual")
    assert hover.node["source"] == "winforms" and hover.node["nodeId"].startswith("winforms:")
    picked = server._spy_resolve(SimpleNamespace(), 10, 20, True, "visual")
    assert picked.node["identity"] == {
        "type": "System.Windows.Forms.Button",
        "xName": "button1",
        "automationId": "button1",
    }
    assert picked.node["info"]["frameworkId"] == "WinForms"
    parent = server._wpf_parents[picked.node["nodeId"]]
    assert server._wpf_descriptions[parent]["source"] == "winforms" or parent == "window"
    assert server._wpf_descriptions["window"]["source"] == "winforms"


def test_winforms_properties_name_the_control_and_its_text(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:

    server, output, client = managed_server
    node = WpfElement(client, WINFORMS_REF, 42)
    server.nodes["winforms:node"] = node
    state = SimpleNamespace(
        bounds=SimpleNamespace(x=10, y=20, width=30, height=40, to_json=lambda: {"left": 10}),
        enabled=True,
        offscreen=False,
        focused=False,
        visible=True,
        uia_runtime_id=None,
        window_handle=0,
    )
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: True)
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: state)
    values = {
        "Name": "button1",
        "automation_id": "button1",
        "name": "OK",
        "control_type": "Button",
        "Text": "OK",
    }
    owners: list[Any] = []

    def read(object_id: str, generation: int, paths: Any, **kwargs: Any) -> Any:
        owners.extend(path[0].declaring_type for path in paths if path[0].kind == "property")
        return (
            tuple(
                PathValue(path, Value("ok", "string", "String", "String", values[path[0].name]))
                for path in paths
            ),
            "read",
        )

    monkeypatch.setattr(client, "read", read)
    result = request(server, output, "inspect.properties", {"nodeId": "winforms:node"})["result"]
    assert result["source"] == "winforms" and result["uiaMapped"] is False
    properties = result["properties"]
    assert properties["ControlName"] == "button1" and "x:Name" not in properties
    assert properties["WinFormsControlText"] == "OK" and "WPFControlText" not in properties
    assert properties["ClrFullClassName"] == "System.Windows.Forms.Button"
    assert result["info"]["frameworkId"] == "WinForms"
    assert owners[0] == "System.Windows.Forms.Control"
    error = request(server, output, "suggest.locator", {"nodeId": "winforms:node"})["error"]
    assert error["code"] == -32006
    server._release_managed_objects()


def test_resolve_names_the_source_of_a_winforms_selection(managed_server: Any) -> None:

    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    node = WpfElement(client, ObjectRef("session", "button", 1, WINFORMS_TYPE, "dispatcher"), 42)
    server.nodes["winforms:node"] = node
    node.is_alive = lambda: True  # type: ignore[method-assign]
    result = request(
        server,
        output,
        "inspect.managed.resolve",
        {"sessionId": "session", "nodeId": "winforms:node"},
    )["result"]
    assert result["source"] == "winforms" and result["status"] == "exact"
    assert node.framework_id == "WinForms"
    server._release_managed_objects()


def test_peerless_element_highlight_rpc(managed_server, monkeypatch):
    from test_backend_element import Client

    from wintestkit.targets import ElementResult
    from wintestkit.uia.element import Rect

    server, output, _ = managed_server
    client = Client()
    client.state.uia_runtime_id = None
    element = WpfElement(client, REF, 42)
    monkeypatch.setattr(WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA call"))
    monkeypatch.setattr(server, "_app", lambda *args: object())
    monkeypatch.setattr(server, "_raise_for_highlight", lambda target: target)
    monkeypatch.setattr(
        "wintestkit.targets.resolve_target",
        lambda *args, **kwargs: ElementResult("found", 1, uia=element),
    )
    flashed = []
    monkeypatch.setattr(server, "_flash", lambda rect, params: flashed.append(rect))
    assert (
        request(server, output, "element.highlight", {"file": "page.py", "qualname": "Main.ok"})[
            "result"
        ]["status"]
        == "found"
    )
    assert flashed == [Rect(1, 3, 11, 4)]


def test_managed_items_rpc(managed_server: Any) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    result = request(
        server,
        output,
        "inspect.managed.items",
        {"sessionId": "session", "objectId": "object", "generation": 1, "pageSize": 2},
    )
    assert result["result"] == {
        "kind": "list",
        "count": 0,
        "items": [],
        "nextPageToken": None,
        "complete": True,
    }
    assert client.calls[-1][1][:2] == ("object", 1)
    assert client.calls[-1][1][2]["page_size"] == 2
    stale = request(
        server,
        output,
        "inspect.managed.items",
        {"sessionId": "session", "objectId": "object", "generation": 2},
    )
    assert stale["error"]["data"]["code"] == "objectStale"
    assert client.calls[-1][0] == "items" and client.calls[-1][1][1] == 1


def test_managed_styling_rpc(managed_server: Any) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    result = request(
        server,
        output,
        "inspect.managed.styling",
        {"sessionId": "session", "objectId": "object", "generation": 1},
    )
    assert result["result"] == {
        "applicable": True,
        "resources": {
            "count": 0,
            "truncated": False,
            "entries": [],
            "mergedTruncated": False,
            "mergedDictionaries": [],
        },
    }
    assert client.calls[-1][0] == "styling" and client.calls[-1][1][:2] == ("object", 1)
    stale = request(
        server,
        output,
        "inspect.managed.styling",
        {"sessionId": "session", "objectId": "object", "generation": 2},
    )
    assert stale["error"]["data"]["code"] == "objectStale"
    paged = request(
        server,
        output,
        "inspect.managed.styling",
        {"sessionId": "session", "objectId": "object", "generation": 1, "pageSize": 5},
    )
    assert paged["error"]["code"] == -32602


def test_managed_items_handles_can_be_used_by_later_requests(managed_server: Any) -> None:
    server, output, client = managed_server
    person = ObjectRef("session", "person", 3, TYPE, "dispatcher")

    def items(object_id: str, generation: int, **kwargs: Any) -> ItemsResult:
        client.calls.append(("items", (object_id, generation, kwargs)))
        return ItemsResult(
            "list",
            1,
            (
                Item(
                    0,
                    None,
                    Value("ok", "object", "System.Object", "Test.Person", object_ref=person),
                ),
            ),
            None,
            True,
        )

    client.items = items  # pyright: ignore[reportAttributeAccessIssue]
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    first = request(
        server,
        output,
        "inspect.managed.items",
        {"sessionId": "session", "objectId": "object", "generation": 1},
    )
    assert first["result"]["items"][0]["value"]["object"]["objectId"] == "person"
    nested = request(
        server,
        output,
        "inspect.managed.items",
        {"sessionId": "session", "objectId": "person", "generation": 3},
    )
    assert "result" in nested
    assert client.calls[-1][1][:2] == ("person", 3)


def test_managed_events_rpc(managed_server: Any) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    result = request(
        server,
        output,
        "inspect.managed.events",
        {"sessionId": "session", "objectId": "object", "generation": 1, "pageSize": 20},
    )
    assert result["result"]["items"] == [
        {
            "kind": "clr",
            "name": "Changed",
            "declaringType": "Demo.Model",
            "handlerType": "System.EventHandler",
            "isStatic": False,
            "subscribersKnown": True,
            "subscriberCount": 1,
            "subscribersTruncated": False,
            "subscribers": [{"declaringType": "Demo.View", "method": "OnChanged"}],
        }
    ]
    assert client.calls[-1][0] == "events" and client.calls[-1][1][:2] == ("object", 1)
    assert client.calls[-1][1][2]["page_size"] == 20
    stale = request(
        server,
        output,
        "inspect.managed.events",
        {"sessionId": "session", "objectId": "object", "generation": 2},
    )
    assert stale["error"]["data"]["code"] == "objectStale"
    invalid = request(
        server,
        output,
        "inspect.managed.events",
        {"sessionId": "session", "objectId": "object", "generation": 1, "pageSize": 201},
    )
    assert invalid["error"]["code"] == -32602


def test_managed_resource_rpc(managed_server: Any) -> None:
    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    request(server, output, "inspect.managed.roots", {"sessionId": "session"})
    params = {
        "sessionId": "session",
        "objectId": "object",
        "generation": 1,
        "scope": "application",
        "key": "Accent",
        "keyKind": "string",
        "index": 2,
    }
    result = request(server, output, "inspect.managed.resource", params)
    assert result["result"]["found"] is True and result["result"]["valueType"] == "System.String"
    assert client.calls[-1][0] == "resource" and client.calls[-1][1][:2] == ("object", 1)
    assert client.calls[-1][1][2]["scope"] == "application"
    assert client.calls[-1][1][2]["key_kind"] == "string"
    assert client.calls[-1][1][2]["index"] == 2
    stale = request(server, output, "inspect.managed.resource", {**params, "generation": 2})
    assert stale["error"]["data"]["code"] == "objectStale"
    for bad in (
        {**params, "scope": "merged"},
        {**params, "keyKind": "number"},
        {**params, "index": -1},
        {**params, "key": 5},
        {**params, "pageSize": 5},
        {key: value for key, value in params.items() if key != "scope"},
    ):
        assert request(server, output, "inspect.managed.resource", bad)["error"]["code"] == -32602


def test_sidebar_release_preserves_tree_handles(managed_server: Any) -> None:

    server, output, client = managed_server
    request(server, output, "inspect.managed.attach", {"process": IDENTITY.to_json()})
    node = WpfElement(client, REF, 42)
    server.nodes["wpf-node"] = node
    server._remember_managed("session", REF.to_json())
    server._managed_objects["session"]["other"] = 1
    server._managed_holds["session"] = {"other": [client.owned(replace(REF, object_id="other"))]}
    response = request(
        server,
        output,
        "inspect.managed.release",
        {"sessionId": "session", "objectIds": ["object", "other"]},
    )
    assert response["result"]["releasedCount"] == 1
    assert ("release", ["other"]) in client.calls
    assert server._managed_objects["session"] == {"object": 1}
    result = request(server, output, "inspect.children", {"nodeId": "wpf-node", "tree": "visual"})
    assert "result" in result
    assert any(call[0] == "children" and call[1][0] == "object" for call in client.calls)
    node.forget_release()


@pytest.mark.parametrize("case", ["missing", "broken", "released", "failure"])
def test_properties_repairs_managed_ancestors(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, caplog: Any, case: str
) -> None:
    from wintestkit.uia import element as uia_element
    from wintestkit.uia import win32

    server, output, client = managed_server
    leaf, middle, upper, root = (
        replace(REF, object_id=name) for name in ("leaf", "middle", "upper", "root")
    )
    ids = [_managed_node_id(ref) for ref in (leaf, middle, upper)]
    server.nodes[ids[0]] = WpfElement(client, leaf, 42)
    server._managed_clients["session"] = client
    state = SimpleNamespace(
        bounds=None,
        window_handle=7,
        uia_runtime_id=None,
        enabled=True,
        offscreen=False,
        visible=True,
        focused=False,
    )
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: True)
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    monkeypatch.setattr(WpfElement, "state", lambda self: state)
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: state)
    monkeypatch.setattr(server, "_wpf_control_text", lambda *args: None)
    window = SimpleNamespace(process_id=42, framework_id="WPF")
    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd)
    monkeypatch.setattr(uia_element, "from_handle", lambda hwnd: window)

    def register(element: Any) -> dict[str, Any]:
        server.nodes["window"] = element
        return {"nodeId": "window", "info": {}, "hasChildren": True, "source": "wpf"}

    monkeypatch.setattr(server, "_register", register)
    parents = {"leaf": middle, "middle": upper, "upper": root, "root": None}

    def parent(object_id: str, generation: int, *, deadline: float) -> Any:
        assert deadline > time.monotonic()
        if case == "failure":
            raise RuntimeError("parent failed")
        return parents[object_id]

    client.parent = parent
    if case != "missing":
        server._wpf_parents[ids[0]] = ids[1]
        server.nodes[ids[1]] = WpfElement(client, client.owned(middle), 42)
        if case == "released":
            with server._node_lock:
                server._release_tree_node(server.nodes.pop(ids[1]))
            assert ("release", ["middle"]) in client.calls
        if case in ("released", "failure"):
            server._wpf_descriptions[ids[1]] = {
                "nodeId": ids[1],
                "info": {},
                "hasChildren": True,
                "source": "wpf",
            }
    result = request(
        server, output, "inspect.properties", {"nodeId": ids[0], "includeAncestors": True}
    )
    assert "result" in result
    ancestors = result["result"]["ancestors"]
    if case == "failure":
        assert [item["nodeId"] for item in ancestors] == [ids[1]]
        assert ids[0] in caplog.text and "WARNING" in caplog.text
    else:
        root_id = _managed_node_id(root)
        assert [item["nodeId"] for item in ancestors] == ["window", root_id, ids[2], ids[1]]
        assert isinstance(server.nodes[ids[1]], WpfElement)
        assert server._wpf_parents[ids[2]] == root_id
        assert server._wpf_parents[root_id] == "window"


@pytest.mark.parametrize(
    ("node_id", "expected"),
    [
        ("process:1234", {"reason": "windows of 1234"}),
        ("process:abc", {"reason": "No preview: this app is no longer running. Refresh Spy."}),
    ],
)
def test_process_row_preview_is_answered_with_a_reason(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, node_id: str, expected: dict[str, str]
) -> None:
    from wintestkit import live_preview

    server, output, _ = managed_server
    monkeypatch.setattr(
        live_preview, "capture_process_preview", lambda pid: {"reason": f"windows of {pid}"}
    )
    assert request(server, output, "inspect.preview", {"nodeId": node_id})["result"] == expected


def test_coverage_maps_many_wpf_nodes_in_one_call(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia.element import ElementInfo

    server, output, client = managed_server
    info = ElementInfo("id", "name", "Button", "Button", "WPF", 42, None, True, False, False, "1.2")
    nodes = []
    for i in range(43):
        node = WpfElement(client, REF, 42)
        node._state = SimpleNamespace(window_handle=123, uia_runtime_id=(1, i))
        server.nodes[str(i)] = node
        server.node_infos[str(i)] = info
        nodes.append(node)
    calls = []

    def mapping(groups: Any) -> Any:
        calls.append(groups)
        return {
            (123, (1, i)): SimpleNamespace(
                info=lambda i=i: __import__("dataclasses").replace(info, runtime_id=f"1.{i}")
            )
            for i in range(43)
        }

    monkeypatch.setattr("wintestkit.backends.mapping.map_runtime_ids", mapping)
    monkeypatch.setattr(server, "_app", lambda *args: object())
    monkeypatch.setattr(
        server,
        "_coverage",
        lambda: SimpleNamespace(
            covered_nodes=lambda app, infos, elements: {
                "covered": {key: {} for key in elements},
                "pending": [],
            }
        ),
    )
    result = request(server, output, "inspect.coverage", {"nodeIds": [str(i) for i in range(43)]})[
        "result"
    ]
    assert len(calls) == 1 and len(calls[0][123]) == 43
    assert len(result["covered"]) == 43
    assert all(node.cached_uia is not None for node in nodes)
    for node in nodes:
        node.forget_release()


def test_identify_reads_a_listed_window_process_without_uia(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from wintestkit.uia import win32

    server, output, _ = managed_server
    server.node_infos["window"] = SimpleNamespace(process_id=42, native_window_handle=77)

    def blocked(node_id: str) -> Any:
        raise AssertionError("a busy UI thread blocks live UIA reads")

    monkeypatch.setattr(server, "_node", blocked)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: 42 if hwnd == 77 else 0)
    result = request(server, output, "inspect.managed.identify", {"nodeId": "window"})
    assert result["result"]["process"]["pid"] == 42


def _label_reads(client: FakeClient, monkeypatch: pytest.MonkeyPatch, **values: Any) -> None:
    """Answer the reads a Spy label is made of: x:Name, wpf:Text and wpf:Ordinal by object id."""

    def read(object_id: str, generation: int, paths: Any, **kwargs: Any) -> Any:
        found = values.get(object_id, {})
        out = []
        for path in paths:
            segment = path[0]
            key = {"Name": "name", "Text": "text", "NameText": "name_text", "Ordinal": "ordinal"}[
                segment.name
            ]
            if key not in found:
                out.append(PathValue(path, Value("redacted", "unavailable", "", "", None)))
            elif key == "ordinal":
                out.append(PathValue(path, Value("ok", "integer", "Int32", "Int32", found[key])))
            else:
                out.append(PathValue(path, Value("ok", "string", "String", "String", found[key])))
        return tuple(out), "read"

    monkeypatch.setattr(client, "read", read)


@pytest.mark.parametrize("tree", ["objects", "visual"])
def test_a_wpf_window_row_has_its_root_visual_as_the_only_child(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, tree: str
) -> None:
    server, output, client = managed_server
    requested: list[str] = []
    probe_node = ManagedNode(replace(REF, object_id="below"), "", True, False)

    def children(object_id: str, generation: int, tree: str, **kwargs: Any) -> Page[Any]:
        requested.append(tree)
        return Page((probe_node,), False, "snapshot", (), "more")

    monkeypatch.setattr(client, "children", children)
    _label_reads(
        client,
        monkeypatch,
        object={"name": "SettingsViewWindow", "text": "Options", "ordinal": 1},
    )
    server.nodes["window"] = SimpleNamespace(process_id=42)
    server._wpf_windows.add("window")
    result = request(server, output, "inspect.children", {"nodeId": "window", "tree": tree})[
        "result"
    ]
    (root,) = result["nodes"]
    assert "nextPageToken" not in result and requested == [tree]
    assert root["identity"] == {"type": "Test.Window", "xName": "SettingsViewWindow"}
    assert root["wpfText"] == "Options" and root["wpfOrdinal"] == 1
    assert root["hasChildren"] is True
    assert server._wpf_parents[root["nodeId"]] == "window"
    assert server._spy_tree == tree
    server._release_managed_objects()


def test_objects_children_carry_wpf_text_and_ordinal_and_unreadable_text_is_absent(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, client = managed_server
    readable, hidden = replace(REF, object_id="readable"), replace(REF, object_id="hidden")
    seen: list[str] = []

    def children(object_id: str, generation: int, tree: str, **kwargs: Any) -> Page[Any]:
        seen.append(tree)
        nodes = (ManagedNode(readable, "", True, True), ManagedNode(hidden, "", False, False))
        return Page(nodes, True, "snapshot", ())

    monkeypatch.setattr(client, "children", children)
    _label_reads(
        client,
        monkeypatch,
        readable={"text": "rendered", "name_text": "", "ordinal": 2},
        hidden={"ordinal": 1},  # a redacted text has no value
    )
    server.nodes["parent"] = WpfElement(client, replace(REF, object_id="parent"), 42)
    nodes = request(server, output, "inspect.children", {"nodeId": "parent", "tree": "objects"})[
        "result"
    ]["nodes"]
    assert seen == ["objects"]
    assert nodes[0]["wpfText"] == "rendered" and nodes[0]["wpfNameText"] == ""
    assert nodes[0]["wpfOrdinal"] == 2 and nodes[0]["hasChildren"]
    assert "wpfText" not in nodes[1] and nodes[1]["wpfOrdinal"] == 1
    assert [node["info"]["name"] for node in nodes] == ["rendered", ""]
    server._release_managed_objects()


def test_roots_describe_wpf_window_nodes_when_the_inspector_is_attached(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, _output, client = managed_server
    _label_reads(client, monkeypatch, object={"name": "MainWindowName", "text": "Main"})
    window = SimpleNamespace(process_id=42)
    server.nodes["window"] = window
    other = SimpleNamespace(process_id=43)
    server.nodes["other"] = other
    nodes = [
        {"nodeId": "window", "info": {}, "hasChildren": False, "source": "wpf"},
        {"nodeId": "other", "info": {}, "hasChildren": False, "source": "uia"},
    ]
    server._describe_window_nodes(nodes)
    assert nodes[0]["windowNode"] is True and nodes[0]["hasChildren"] is True
    assert nodes[0]["identity"] == {"type": "Test.Window", "xName": "MainWindowName"}
    assert nodes[0]["wpfText"] == "Main"
    assert "windowNode" not in nodes[1]
    # Without a session the window keeps its Win32 label.
    client.closed = True
    unattached = [{"nodeId": "window", "info": {}, "hasChildren": False, "source": "wpf"}]
    server._describe_window_nodes(unattached)
    assert "windowNode" not in unattached[0]


def test_the_object_tree_reaches_the_agent_through_the_pick(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import element as uia_element
    from wintestkit.uia import win32

    server, _, client = managed_server
    window = SimpleNamespace(process_id=42, framework_id="WPF")
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 321)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 999)
    monkeypatch.setattr(uia_element, "from_handle", lambda hwnd: window)
    monkeypatch.setattr(
        server, "_register", lambda element, **kwargs: {"nodeId": "window", "info": {}}
    )
    trees: list[Any] = []
    root = replace(REF, object_id="root")

    def hit_test(hwnd: int, x: int, y: int, **kwargs: Any) -> HitTestResult:
        trees.append(kwargs.get("tree"))
        return HitTestResult(root, (ManagedNode(root, "", False, False),))

    client.hit_test = hit_test
    client.state_get = lambda *a, **kw: SimpleNamespace(
        bounds=SimpleNamespace(x=1, y=2, width=3, height=4, to_json=lambda: {}),
        enabled=True,
        offscreen=False,
        focused=False,
        visible=True,
        uia_runtime_id=None,
        window_handle=321,
    )
    server._spy_resolve(SimpleNamespace(), 1, 1, True, "objects")
    server._spy_resolve(SimpleNamespace(), 1, 1, True, "visual")
    assert trees == ["objects", None]


def test_helper_rpc_and_validation(managed_server: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, client = managed_server
    target = WpfElement(client, REF, 42)
    server.nodes["helper"] = target
    monkeypatch.setattr(WpfElement, "is_alive", lambda self: True)
    monkeypatch.setattr(WpfElement, "as_live", lambda self: self)
    monkeypatch.setattr(
        "wintestkit.engine.legacy_helpers.read_indexed_helper",
        lambda node, name, args, deadline: {"value": "ok"},
    )
    assert request(
        server, output, "inspect.helper", {"nodeId": "helper", "name": "wItem", "arguments": [1]}
    )["result"] == {"value": "ok"}
    for params in (
        {"nodeId": "helper", "name": "wItem"},
        {"nodeId": "helper", "name": "wItem", "arguments": [True]},
    ):
        assert request(server, output, "inspect.helper", params)["error"]["code"] == -32602
    server.nodes["other"] = object()
    assert (
        request(
            server, output, "inspect.helper", {"nodeId": "other", "name": "wItem", "arguments": [1]}
        )["error"]["code"]
        == -32602
    )


def test_managed_read_passes_indexer_arguments(managed_server: Any) -> None:
    server, output, client = managed_server
    server._managed_clients["session"] = client
    server._managed_objects["session"] = {"object": 1}
    segment = {"kind": "property", "name": "Item", "arguments": [{"kind": "value", "text": "1"}]}
    for method in ("inspect.managed.read", "inspect.managed.spyRead"):
        response = request(
            server,
            output,
            method,
            {"sessionId": "session", "objectId": "object", "generation": 1, "paths": [[segment]]},
        )
        assert "result" in response, method
        calls = [call for call in client.calls if call[0] == "read"]
        assert calls[-1][1][2][0][0].to_json() == segment, method


def test_locate_describes_a_resolved_object_as_its_tree_row(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, _, client = managed_server
    monkeypatch.setattr(WpfElement, "state", lambda self: SimpleNamespace(window_handle=7))
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: SimpleNamespace(window_handle=7))
    node_id = _managed_node_id(REF)
    # A parent from an earlier tree kind may be wrong now; inspect.properties finds it again.
    server._wpf_parents[node_id] = "old-parent"
    node = server._tree_node(WpfElement(client, client.owned(REF), 42))
    assert (node["nodeId"], node["source"]) == (node_id, "wpf")
    assert node["identity"]["type"] == REF.type.full_name
    assert isinstance(server.nodes[node_id], WpfElement)
    assert node_id not in server._wpf_parents
    assert server._managed_clients[client.session.session_id] is client


@pytest.mark.parametrize("case", ["mapped", "unmapped", "hosted", "detached", "window"])
def test_locate_finds_the_tree_row_of_a_uia_element(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    from wintestkit.uia import win32

    server, _, client = managed_server
    peer = SimpleNamespace(
        process_id=42,
        framework_id="Win32" if case == "hosted" else "WPF",
        native_window_handle=7 if case == "window" else 0,
    )
    peer.as_live = lambda: peer
    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd)
    monkeypatch.setattr(server, "_register", lambda element: {"nodeId": "uia", "source": "uia"})
    hosted = SimpleNamespace(node={"nodeId": "hosted", "source": "uia"})
    monkeypatch.setattr(
        server,
        "_registered_hosted_hit",
        lambda element, pid: hosted if case == "hosted" else None,
    )
    if case == "unmapped":
        client.resolve = lambda *args, **kwargs: Mapping("notFound", IDENTITY, (1, 2), None)
    client.closed = case == "detached"
    expected = {"mapped": _managed_node_id(REF), "hosted": "hosted"}.get(case, "uia")
    assert server._tree_node(peer)["nodeId"] == expected


def test_locate_shows_a_form_as_its_window_row(
    managed_server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import element as uia_element
    from wintestkit.uia import win32

    server, _, client = managed_server
    monkeypatch.setattr(ObjectRef, "is_winforms", property(lambda self: True))
    monkeypatch.setattr(WpfElement, "_get_state", lambda self: SimpleNamespace(window_handle=7))
    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd)
    window = SimpleNamespace(process_id=42, framework_id="WinForm", native_window_handle=7)
    window.as_live = lambda: window
    monkeypatch.setattr(uia_element, "from_handle", lambda hwnd: window)
    monkeypatch.setattr(server, "_register", lambda element: {"nodeId": "form", "source": "uia"})
    assert server._tree_node(WpfElement(client, client.owned(REF), 42))["nodeId"] == "form"
