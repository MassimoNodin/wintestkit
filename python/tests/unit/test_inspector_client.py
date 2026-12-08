"""Authenticated client behavior with an injectable, concurrent byte transport."""

from __future__ import annotations

import json
import re
import struct
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from wintestkit.errors import (
    InspectorDeadlineError,
    InspectorError,
    InspectorLimitError,
    InspectorUnavailableError,
)
from wintestkit.inspector.client import InspectorClient, _error
from wintestkit.inspector.models import (
    FEATURES,
    HelloResult,
    ItemMatch,
    ObjectRef,
    ProcessFacts,
    ProcessIdentity,
    Session,
    TypeInfo,
)
from wintestkit.inspector.paths import parse_managed_key

IDENTITY = ProcessIdentity(42, "2026-10-29T00:00:00.1234567Z")
FACTS = ProcessFacts(IDENTITY, "app.exe", "x64", "net10", True, 1, "S-1-1", "medium")
TOKEN = "A" * 43 + "="


def test_limit_exceeded_retries_only_once() -> None:
    count = 0

    def handler(request: dict[str, Any]) -> object:
        nonlocal count
        count += 1
        return {"id": request["id"], "error": {"code": "limitExceeded", "message": "limit"}}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(InspectorLimitError):
            client._request("members", {}, time.monotonic() + 1)
        assert count == 2
    finally:
        client.close()


@pytest.mark.parametrize(
    "method,params,details,error_type",
    [
        ("members", {}, {"deadline": True}, InspectorDeadlineError),
        ("query.findAll", {"continuation": "token"}, {}, InspectorLimitError),
    ],
)
def test_limit_errors_do_not_retry_deadlines_or_continuations(
    method: str, params: dict[str, Any], details: dict[str, Any], error_type: type[InspectorError]
) -> None:
    count = 0

    def handler(request: dict[str, Any]) -> object:
        nonlocal count
        count += 1
        return {
            "id": request["id"],
            "error": {"code": "limitExceeded", "message": "limit", "details": details},
        }

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(error_type):
            client._request(method, params, time.monotonic() + 1)
        assert count == 1
    finally:
        client.close()


@pytest.mark.parametrize("method", ["state.get", "act.invoke"])
def test_dispatcher_busy_retries_until_success(method: str) -> None:
    count = 0

    def handler(request: dict[str, Any]) -> object:
        nonlocal count
        count += 1
        if count == 1:
            return {
                "id": request["id"],
                "error": {
                    "code": "timeout",
                    "message": "busy",
                    "details": {"dispatcherBusy": True},
                },
            }
        return {"id": request["id"], "result": {"ok": True}}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        assert client._request(method, {}, time.monotonic() + 1) == {"ok": True}
        assert count == 2
    finally:
        client.close()


@pytest.mark.parametrize(
    "method,marked,retries",
    [
        ("state.get", True, True),
        ("state.get", False, False),
        ("act.realizeItem", True, False),
    ],
)
def test_dispatcher_busy_deadline_and_nonretryable(
    method: str, marked: bool, retries: bool
) -> None:
    count = 0

    def handler(request: dict[str, Any]) -> object:
        nonlocal count
        count += 1
        return {
            "id": request["id"],
            "error": {
                "code": "timeout",
                "message": "timeout",
                "details": {"dispatcherBusy": marked},
            },
        }

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(InspectorDeadlineError) as exc:
            client._request(method, {}, time.monotonic() + 0.13)
        assert method in exc.value.details["technical"]
        assert exc.value.busy is (marked and method != "act.realizeItem")
        assert (count > 1) is retries
        if marked and method != "act.realizeItem":
            assert "UI thread stayed busy" in exc.value.details["technical"]
    finally:
        client.close()


def test_dispatcher_busy_stops_after_session_invalidation(monkeypatch: pytest.MonkeyPatch) -> None:
    client = InspectorClient(
        ScriptedTransport(
            lambda request: {
                "id": request["id"],
                "error": {
                    "code": "timeout",
                    "message": "busy",
                    "details": {"dispatcherBusy": True},
                },
            }
        ),
        session(),
    )
    original_sleep = time.sleep

    def invalidate(delay: float) -> None:
        client.invalidate(InspectorUnavailableError("closed", code="sessionStale"))
        original_sleep(delay)

    monkeypatch.setattr("wintestkit.inspector.client.time.sleep", invalidate)
    with pytest.raises(InspectorUnavailableError):
        client._request("state.get", {}, time.monotonic() + 1)


def test_focused_result_and_scope_ownership() -> None:
    from wintestkit.inspector.handouts import owner_of

    ref = ObjectRef(
        "session", "object", 1, TypeInfo("TextBox", "TextBox", "App", "TextBox", ()), "dispatcher"
    )
    requests: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        requests.append(request)
        return {
            "id": request["id"],
            "result": {
                "ref": ref.to_json(),
                "isPassword": False,
                "classified": True,
                "withinScope": True,
            },
        }

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        result = client.focused(ref, deadline=time.monotonic() + 1)
        assert result is not None
        assert result.ref == ref and owner_of(result.ref) is not None
        assert not result.is_password and result.classified and result.within_scope
        assert requests[0]["method"] == "focus.current"
        assert requests[0]["params"] == {
            "sessionId": "session",
            "scope": {"objectId": "object", "generation": 1},
        }
    finally:
        client.close()


def test_focused_none_and_invalid_result() -> None:
    client = InspectorClient(
        ScriptedTransport(lambda r: {"id": r["id"], "result": None}), session()
    )
    try:
        assert client.focused(deadline=time.monotonic() + 1) is None
    finally:
        client.close()
    client = InspectorClient(
        ScriptedTransport(lambda r: {"id": r["id"], "result": {"isPassword": 1}}), session()
    )
    try:
        with pytest.raises(InspectorUnavailableError):
            client.focused(deadline=time.monotonic() + 1)
    finally:
        client.close()


def test_realize_item_wire_validation_and_gate() -> None:
    ref = ObjectRef(
        "session", "object", 1, TypeInfo("ListBox", "ListBox", "App", "ListBox", ()), "dispatcher"
    )
    transport = ScriptedTransport(
        lambda request: {
            "id": request["id"],
            "result": {
                "outcome": "performed",
                "handle": ref.to_json(),
                "warning": {"code": "multipleMatches", "count": 2},
            },
        }
    )
    client = InspectorClient(transport, session())
    try:
        result = client.act_realize_item(
            ref,
            ItemMatch("index", index=4999),
            max_items=5000,
            timeout_ms=500,
            deadline=time.monotonic() + 2,
        )
        assert result.warning is not None and result.warning.count == 2
        assert transport.requests[0]["params"]["search"]["match"] == {
            "kind": "index",
            "index": 4999,
        }
        with pytest.raises(InspectorError) as error:
            client.act_realize_item(
                ref,
                ItemMatch("index", index=-1),
                max_items=5000,
                timeout_ms=500,
                deadline=time.monotonic() + 2,
            )
        assert error.value.code == "invalidParams"
        client.session = Session("session", IDENTITY, "ready", 2, 0, ())
        with pytest.raises(InspectorUnavailableError):
            client.act_realize_item(
                ref,
                ItemMatch("index", index=0),
                max_items=1,
                timeout_ms=500,
                deadline=time.monotonic() + 2,
            )
    finally:
        client.close()


@pytest.mark.parametrize(
    ("method", "wire", "args", "extra"),
    [
        ("act_focus", "act.focus", (), {}),
        ("act_bring_into_view", "act.bringIntoView", (), {}),
        ("act_scroll_into_view", "act.scrollIntoView", (), {}),
        ("act_invoke", "act.invoke", (), {}),
        ("act_toggle", "act.toggle", (), {}),
        ("act_expand", "act.expand", (), {}),
        ("act_collapse", "act.collapse", (), {}),
        ("act_select", "act.select", (), {}),
        ("act_set_value", "act.setValue", ("secret",), {"value": "secret"}),
        ("act_set_range", "act.setRange", (2.5,), {"value": 2.5}),
        (
            "act_scroll",
            "act.scroll",
            ("none", "smallIncrement"),
            {"horizontal": "none", "vertical": "smallIncrement"},
        ),
    ],
)
def test_actions_wire_and_feature_gate(
    method: str, wire: str, args: tuple[Any, ...], extra: dict[str, object]
) -> None:
    ref = ObjectRef(
        "session", "object", 1, TypeInfo("Button", "Button", "App", "Button", ()), "dispatcher"
    )
    transport = ScriptedTransport(
        lambda request: {
            "id": request["id"],
            "result": {"outcome": "performed", "handle": ref.to_json()},
        }
    )
    client = InspectorClient(transport, session())
    try:
        result = getattr(client, method)(ref, *args, timeout_ms=500, deadline=time.monotonic() + 2)
        assert result.handle == ref and result.outcome == "performed"
        request = transport.requests[0]
        assert request["method"] == wire
        assert request["params"] == {"handle": ref.to_json(), "timeoutMs": 500, **extra}
        client.session = Session("session", IDENTITY, "ready", 2, 0, ())
        with pytest.raises(InspectorUnavailableError):
            getattr(client, method)(ref, *args, timeout_ms=500, deadline=time.monotonic() + 2)
        assert len(transport.requests) == 1
    finally:
        client.close()


def test_action_error_does_not_expose_value(caplog: pytest.LogCaptureFixture) -> None:
    ref = ObjectRef(
        "session", "object", 1, TypeInfo("Button", "Button", "App", "Button", ()), "dispatcher"
    )
    transport = ScriptedTransport(
        lambda request: {
            "id": request["id"],
            "error": {"code": "actionUnsupported", "message": "secret"},
        }
    )
    client = InspectorClient(transport, session())
    try:
        with pytest.raises(InspectorError) as error:
            client.act_set_value(ref, "secret", timeout_ms=100, deadline=time.monotonic() + 2)
        assert error.value.code == "actionUnsupported"
        assert "secret" not in str(error.value) and "secret" not in caplog.text
    finally:
        client.close()


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("act_set_value", ("x" * 4097,)),
        ("act_set_value", ("\ud800",)),
        ("act_set_range", (float("nan"),)),
        ("act_set_range", (float("inf"),)),
        ("act_set_range", (True,)),
        ("act_scroll", ("invalid", "none")),
    ],
)
def test_actions_reject_invalid_parameters(method: str, args: tuple[Any, ...]) -> None:
    ref = ObjectRef(
        "session", "object", 1, TypeInfo("Button", "Button", "App", "Button", ()), "dispatcher"
    )
    transport = ScriptedTransport(lambda request: None)
    client = InspectorClient(transport, session())
    try:
        with pytest.raises(InspectorError) as error:
            getattr(client, method)(ref, *args, timeout_ms=100, deadline=time.monotonic() + 2)
        assert error.value.code == "invalidParams" and not transport.requests
    finally:
        client.invalidate(InspectorError("done", code="cancelled"))


def test_deadline_error_marker_does_not_reclassify_resource_limits() -> None:
    assert isinstance(_error("timeout"), InspectorDeadlineError)
    assert isinstance(_error("limitExceeded", {"deadline": True}), InspectorDeadlineError)
    assert type(_error("limitExceeded")) is InspectorLimitError
    assert type(_error("limitExceeded", {"deadline": False})) is InspectorLimitError


class ScriptedTransport:
    def __init__(self, handler: Callable[[dict[str, Any]], object | None]) -> None:
        self.handler = handler
        self.condition = threading.Condition()
        self.buffer = bytearray()
        self.requests: list[dict[str, Any]] = []
        self.closed = False
        #: Answer ``release`` requests (the client gives parsed handles back as they die) without
        #: involving the handler; a test that scripts releases itself turns this off.
        self.answer_release = True

    def feed(self, value: object) -> None:
        data = json.dumps(value).encode()
        with self.condition:
            self.buffer.extend(struct.pack("<I", len(data)) + data)
            self.condition.notify_all()

    def read_exact(self, size: int, deadline: float) -> bytes:
        with self.condition:
            while len(self.buffer) < size:
                if self.closed:
                    raise EOFError("closed")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("deadline")
                self.condition.wait(remaining)
            result = bytes(self.buffer[:size])
            del self.buffer[:size]
            return result

    def write(self, data: bytes, deadline: float) -> None:
        if deadline <= time.monotonic():
            raise TimeoutError("deadline")
        request = json.loads(data[4:])
        with self.condition:
            self.requests.append(request)
        if self.answer_release and request["method"] == "release":
            count = len(request["params"]["objects"])
            self.feed(
                {"id": request["id"], "result": {"releasedCount": count, "overReleasedCount": 0}}
            )
            return
        response = self.handler(request)
        if response is not None:
            self.feed(response)

    def close(self) -> None:
        with self.condition:
            self.closed = True
            self.condition.notify_all()


def hello(**changes: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "agentVersion": "1",
        "tfm": "net10.0-windows",
        "architecture": "x64",
        "runtimeVersion": "10.0.11",
        "features": sorted(FEATURES),
        "process": IDENTITY.to_json(),
    }
    result.update(changes)
    return result


def session() -> Session:
    return Session("session", IDENTITY, "ready", 2, 0, tuple(FEATURES), "10.0.11", "x64", "1")


def test_spy_method_catalog_transport_and_validation() -> None:
    def handler(request: dict[str, Any]) -> object:
        return {
            "id": request["id"],
            "result": {
                "items": [
                    {
                        "key": "method|key",
                        "name": "Run",
                        "declaringType": "Test.Type",
                        "returnType": "System.Void",
                        "visibility": "public",
                        "isStatic": False,
                        "parameters": [{"name": "x", "type": "System.Int32&", "isOut": True}],
                    }
                ],
                "complete": False,
                "snapshotId": "snapshot",
                "diagnostics": [],
                "nextToken": "next",
            },
        }

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        page = client.spy_methods(
            "object", 1, page_size=1, page_token="cursor", deadline=time.monotonic() + 1
        )
        assert page.items[0].parameters[0].is_out
        assert page.next_token == "next"
        assert transport.requests[0]["method"] == "spy.methods"
        assert transport.requests[0]["params"] == {
            "sessionId": "session",
            "objectId": "object",
            "generation": 1,
            "pageSize": 1,
            "pageToken": "cursor",
        }
    finally:
        client.close()


def test_event_subscriptions_route_and_close() -> None:
    def handler(request: dict[str, Any]) -> object:
        if request["method"] == "events.subscribe":
            return {"id": request["id"], "result": {"subscriptionId": "sub"}}
        if request["method"] == "events.unsubscribe":
            return {"id": request["id"], "result": {"unsubscribed": True}}
        return {"id": request["id"], "result": {"closed": True}}

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    subscription = client.subscribe(["treeChanged"], deadline=time.monotonic() + 1)
    for sequence, kind in [(1, "treeChanged"), (3, "overflow")]:
        transport.feed(
            {
                "method": "events.event",
                "params": {"subscriptionId": "sub", "sequence": sequence, "kind": kind},
            }
        )
    assert subscription.events.get(timeout=1).sequence == 1
    assert subscription.events.get(timeout=1).kind == "overflow"
    assert subscription.sequence_gap and subscription.overflow
    assert client.unsubscribe("sub", deadline=time.monotonic() + 1)
    assert subscription.closed.is_set()
    client.close()


def test_event_immediately_after_subscribe_response_and_session_close() -> None:
    def handler(request: dict[str, Any]) -> object | None:
        if request["method"] == "events.subscribe":
            transport.feed({"id": request["id"], "result": {"subscriptionId": "sub"}})
            transport.feed(
                {
                    "method": "events.event",
                    "params": {"subscriptionId": "sub", "sequence": 1, "kind": "treeChanged"},
                }
            )
            return None
        return {"id": request["id"], "result": {"closed": True}}

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    subscription = client.subscribe(["treeChanged"], deadline=time.monotonic() + 1)
    assert subscription.events.get(timeout=1).sequence == 1
    client.close()
    assert subscription.closed.is_set()


def page() -> dict[str, object]:
    return {"items": [], "complete": True, "snapshotId": "snapshot", "diagnostics": []}


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"agentVersion": "old"}, "agentVersionMismatch"),
        ({"architecture": "x86"}, "unsupportedTarget"),
        ({"tfm": "net8.0-windows"}, "unsupportedTarget"),
        ({"runtimeVersion": "8.0.1"}, "unsupportedTarget"),
        (
            {"process": {"pid": 42, "creationTimeUtc": "2026-10-29T00:00:00.1234568Z"}},
            "processReused",
        ),
        ({"extra": True}, "authenticationFailed"),
    ],
)
def test_hello_rejects_mismatch_without_leaking_token(
    changes: dict[str, object], code: str
) -> None:
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": hello(**changes)})
    with pytest.raises(InspectorUnavailableError) as error:
        InspectorClient.authenticate(
            transport, FACTS, "session", TOKEN, "1", deadline=time.monotonic() + 1
        )
    assert error.value.code == code and TOKEN not in str(error.value)
    assert transport.closed


@pytest.mark.parametrize(
    ("version", "wording"), [("0.9", "an older"), ("2.0", "a newer"), ("unknown", "a different")]
)
def test_hello_reports_version_direction(version: str, wording: str) -> None:
    transport = ScriptedTransport(
        lambda request: {"id": request["id"], "result": hello(agentVersion=version)}
    )
    with pytest.raises(InspectorUnavailableError) as error:
        InspectorClient.authenticate(
            transport, FACTS, "session", TOKEN, "1", deadline=time.monotonic() + 1
        )
    error.value.set_app("Demo")
    assert error.value.title == f"Demo is using the inspector from {wording} WinTestKit version."


def test_hello_requires_correct_id_and_checks_features_per_operation() -> None:
    transport = ScriptedTransport(lambda request: {"id": 9, "result": hello()})
    with pytest.raises(InspectorUnavailableError) as error:
        InspectorClient.authenticate(
            transport, FACTS, "session", TOKEN, "1", deadline=time.monotonic() + 1
        )
    assert "hello" in error.value.details["technical"]
    transport = ScriptedTransport(
        lambda request: {"id": request["id"], "result": hello(features=[])}
    )
    client = InspectorClient.authenticate(
        transport, FACTS, "session", TOKEN, "1", deadline=time.monotonic() + 1
    )
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            client.resolve((1,), None, deadline=time.monotonic() + 1)
        assert error.value.code == "unsupportedTarget"
        assert len(transport.requests) == 1
    finally:
        client.close()


def test_trace_records_only_request_metadata(tmp_path, monkeypatch) -> None:
    import csv

    trace = tmp_path / "trace.csv"
    monkeypatch.setenv("WTK_INSPECTOR_TRACE", str(trace))
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": page()})
    client = InspectorClient(transport, session())
    try:
        client._request("roots", {"private": "secret"}, time.monotonic() + 1)
        with trace.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.reader(stream))
        assert len(rows) == 1
        assert rows[0][1] == "roots"
        assert float(rows[0][2]) >= 0
        assert rows[0][3] == "ok"
        assert "secret" not in trace.read_text(encoding="utf-8")
    finally:
        client.close()


def test_agent_timeout_is_named_and_traced(tmp_path, monkeypatch) -> None:
    import csv

    trace = tmp_path / "trace.csv"
    monkeypatch.setenv("WTK_INSPECTOR_TRACE", str(trace))
    transport = ScriptedTransport(
        lambda request: {"id": request["id"], "error": {"code": "timeout", "message": "private"}}
    )
    client = InspectorClient(transport, session(), request_timeout=0.5)
    try:
        with pytest.raises(InspectorDeadlineError) as caught:
            client._request("roots", {}, time.monotonic() + 1)
        assert re.search(
            r"roots.*inspector.request_timeout=0.5s", caught.value.details["technical"]
        )
        with trace.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.reader(stream))
        assert rows[0][1] == "roots"
        assert rows[0][3] == "timeout"
        assert "private" not in trace.read_text(encoding="utf-8")
    finally:
        client.close()


def test_pipe_write_timeout_is_a_deadline_and_invalidates_session() -> None:
    class TimeoutTransport(ScriptedTransport):
        def write(self, data: bytes, deadline: float) -> None:
            raise TimeoutError("partial write possible")

    client = InspectorClient(TimeoutTransport(lambda request: None), session(), request_timeout=0.5)
    try:
        with pytest.raises(InspectorDeadlineError) as caught:
            client.roots(deadline=time.monotonic() + 1)
        assert re.search(
            r"roots.*inspector.request_timeout=0.5s", caught.value.details["technical"]
        )
        assert client.session.state == "faulted"
    finally:
        client.close()


def test_timeout_cancels_and_discards_late_response() -> None:
    cancel = threading.Event()

    def handle(request: dict[str, Any]) -> object | None:
        if request["method"] == "request.cancel":
            cancel.set()
            return {"id": request["id"], "result": {"accepted": True}}
        if request["method"] == "roots" and request["id"] > 2:
            return {"id": request["id"], "result": page()}
        if request["method"] == "session.close":
            return {"id": request["id"], "result": {"closed": True}}
        return None

    transport = ScriptedTransport(handle)
    client = InspectorClient(transport, session(), request_timeout=0.1)
    try:
        with pytest.raises(InspectorDeadlineError) as error:
            client.roots(deadline=time.monotonic() + 1)
        assert error.value.code == "timeout"
        assert "roots" in error.value.details["technical"]
        assert "inspector.request_timeout=0.1s" in error.value.details["technical"]
        assert cancel.wait(1)
        transport.feed({"id": 2, "result": page()})
        assert client.roots(deadline=time.monotonic() + 1).complete
        requests = transport.requests
        assert any(
            item["method"] == "request.cancel" and item["params"] == {"requestId": 2}
            for item in requests
        )
        assert [item["id"] for item in requests] == sorted(item["id"] for item in requests)
    finally:
        client.close()


def test_concurrent_out_of_order_responses_are_matched() -> None:
    two = threading.Event()

    def handle(request: dict[str, Any]) -> object | None:
        if request["method"] == "session.close":
            return {"id": request["id"], "result": {"closed": True}}
        if len(transport.requests) == 2:
            two.set()
        return None

    transport = ScriptedTransport(handle)
    client = InspectorClient(transport, session())
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(client.roots, deadline=time.monotonic() + 1) for _ in range(2)
            ]
            assert two.wait(1)
            ids = [request["id"] for request in transport.requests]
            for request_id in reversed(ids):
                transport.feed({"id": request_id, "result": page()})
            assert all(future.result().complete for future in futures)
    finally:
        client.close()


def test_unexpected_id_and_unknown_fields_fault_session() -> None:
    transport = ScriptedTransport(lambda request: {"id": request["id"] + 1, "result": page()})
    client = InspectorClient(transport, session())
    with pytest.raises(InspectorUnavailableError) as error:
        client.roots(deadline=time.monotonic() + 1)
    assert error.value.code == "sessionStale" and transport.closed
    transport = ScriptedTransport(
        lambda request: {"id": request["id"], "result": {**page(), "unknown": 1}}
    )
    client = InspectorClient(transport, session())
    with pytest.raises(InspectorUnavailableError):
        client.roots(deadline=time.monotonic() + 1)
    assert client.session.state == "faulted" and transport.closed


def test_batch_checks_path_features_before_sending() -> None:
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    limited = Session("session", IDENTITY, "ready", 2, 0, ("exactUiaMapping", "batchReads"))
    client = InspectorClient(transport, limited)
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            client.read_batch(
                [((1,), None)], [parse_managed_key("clr:Name")], deadline=time.monotonic() + 1
            )
        assert error.value.code == "unsupportedTarget" and not transport.requests
    finally:
        client.close()


def test_unexpected_hello_failure_closes_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": hello()})

    def fail(value: object) -> Any:
        raise RuntimeError("unexpected parser failure")

    monkeypatch.setattr(HelloResult, "from_json", fail)
    with pytest.raises(RuntimeError):
        InspectorClient.authenticate(
            transport, FACTS, "session", TOKEN, "1", deadline=time.monotonic() + 1
        )
    assert transport.closed


def test_read_uia_path() -> None:
    from wintestkit.inspector.paths import PathSegment

    path = PathSegment("uia", "name")

    def handler(request: dict[str, Any]) -> object:
        if request["method"] == "session.close":
            return {"id": request["id"], "result": {"closed": True}}
        return {
            "id": request["id"],
            "result": {
                "readId": "read",
                "values": [
                    {
                        "path": [path.to_json()],
                        "value": {
                            "status": "ok",
                            "kind": "string",
                            "declaredType": "System.String",
                            "runtimeType": "System.String",
                            "scalar": "Caption",
                        },
                    }
                ],
            },
        }

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        values, _ = client.read("object", 1, [(path,)], deadline=time.monotonic() + 2)
        assert values[0].value.scalar == "Caption"
        assert transport.requests[0]["params"]["paths"] == [[path.to_json()]]
        with pytest.raises(InspectorError):
            client.read("object", 1, [(path, path)], deadline=time.monotonic() + 2)
    finally:
        client.close()


def test_decimal_read_preserves_precision_and_keeps_session_ready() -> None:
    from wintestkit.inspector.paths import PathSegment

    def handler(request: dict[str, Any]) -> object:
        if request["method"] == "session.close":
            return {"id": request["id"], "result": {"closed": True}}
        paths = request["params"]["paths"]
        is_decimal = paths[0][0]["name"] == "Decimal"
        type_name = "System.Decimal" if is_decimal else "System.String"
        value = {
            "status": "ok",
            "kind": "number" if is_decimal else "string",
            "declaredType": type_name,
            "runtimeType": type_name,
            "scalar": "123.4500000000000000001" if is_decimal else "still ready",
        }
        if is_decimal:
            value["numericValue"] = value["scalar"]
        return {
            "id": request["id"],
            "result": {"readId": "read", "values": [{"path": paths[0], "value": value}]},
        }

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        deadline = time.monotonic() + 2
        decimals, _ = client.read(
            "object", 1, [(PathSegment("property", "Decimal"),)], deadline=deadline
        )
        assert decimals[0].value.as_python() == Decimal("123.4500000000000000001")
        assert decimals[0].value.to_json()["numericValue"] == "123.4500000000000000001"
        assert client.session.state == "ready"
        following, _ = client.read(
            "object", 1, [(PathSegment("property", "Name"),)], deadline=deadline
        )
        assert following[0].value.scalar == "still ready"
    finally:
        client.close()


def test_hit_test_request_and_not_found() -> None:
    reference = ObjectRef(
        "session", "object", 1, TypeInfo("Button", "Button", "app", "Button", ()), "dispatcher"
    )
    missing = False

    def handler(request: dict[str, Any]) -> object:
        if missing:
            return {"id": request["id"], "error": {"code": "notFound", "message": "missing"}}
        result = {"handle": reference.to_json()}
        if request["params"].get("includePath"):
            result["path"] = [
                {
                    "object": reference.to_json(),
                    "label": "Button",
                    "hasVisualChildren": False,
                    "hasLogicalChildren": False,
                    "identity": {"xName": "target"},
                }
            ]
        return {"id": request["id"], "result": result}

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        assert (
            client.hit_test(123, 10.5, 20.5, timeout_ms=1000, deadline=time.monotonic() + 2).handle
            == reference
        )
        assert transport.requests[0]["params"] == {
            "nativeWindowHandle": 123,
            "point": {"x": 10.5, "y": 20.5},
            "timeoutMs": 1000,
        }
        with_path = client.hit_test(
            123, 10, 20, timeout_ms=1000, deadline=time.monotonic() + 2, include_path=True
        )
        assert with_path is not None and with_path.path is not None
        assert with_path.path[0].identity.x_name == "target"
        assert transport.requests[1]["params"]["includePath"] is True
        missing = True
        assert client.hit_test(123, 10, 20, timeout_ms=1000, deadline=time.monotonic() + 2) is None
    finally:
        client.close()


def test_hit_test_requires_feature() -> None:
    from dataclasses import replace

    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, replace(session(), features=()))
    try:
        with pytest.raises(InspectorUnavailableError):
            client.hit_test(1, 2, 3, timeout_ms=100, deadline=time.monotonic() + 1)
        assert not transport.requests
    finally:
        client.close()


def test_protocol2_query_and_state_requests() -> None:
    from pathlib import Path

    from wintestkit.inspector.models import ElementState, Locator, Scope, WaitCondition

    fixture = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "wpf-inspector/protocol/fixtures/valid/p2-state-runtime-id.json"
        ).read_text(encoding="utf-8")
    )["instance"]
    fixture["handle"]["sessionId"] = "session"
    state = ElementState.from_json(fixture)
    locator = Locator(Scope("object", state.handle), "combined", (), 256, 200, "tree")

    def handler(request: dict[str, Any]) -> object:
        method = request["method"]
        result = {
            "query.find": {"match": state.handle.to_json()},
            "query.findAll": {"matches": [state.handle.to_json()], "complete": True},
            "state.get": {"state": state.to_json()},
            "wait.until": {
                "satisfied": True,
                "handle": state.handle.to_json(),
                "state": state.to_json(),
            },
            "session.close": {"closed": True},
        }[method]
        return {"id": request["id"], "result": result}

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        deadline = time.monotonic() + 1
        assert client.query_find(locator, timeout_ms=2000, deadline=deadline).match == state.handle
        assert client.query_find_all(locator, timeout_ms=2000, deadline=deadline).matches == (
            state.handle,
        )
        assert client.state_get(state.handle, timeout_ms=2000, deadline=deadline) == state
        assert client.wait_until(
            WaitCondition("exists", locator), timeout_ms=2000, deadline=deadline
        ).satisfied
        # Handles dropped on the way are given back, after the request that follows them.
        assert [r["method"] for r in transport.requests if r["method"] != "release"] == [
            "query.find",
            "query.findAll",
            "state.get",
            "wait.until",
        ]
        assert all(
            1 <= r["params"]["timeoutMs"] <= 1000
            for r in transport.requests
            if r["method"] != "release"
        )
    finally:
        client.close()


# notFound, regexTimeout and objectStale all reach the plain InspectorError fallthrough.
@pytest.mark.parametrize("code", ["notFound", "limitExceeded", "valueUnreadable"])
def test_protocol2_query_error_propagation(code: str) -> None:
    from wintestkit.inspector.models import Locator, Scope

    transport = ScriptedTransport(
        lambda request: {
            "id": request["id"],
            "error": {"code": code, "message": "error", "details": {"status": "redacted"}},
        }
    )
    client = InspectorClient(transport, session())
    try:
        with pytest.raises(InspectorError) as exc:
            client.query_find_all(
                Locator(Scope("allRoots"), "combined", (), 256, 200, "tree"),
                timeout_ms=1000,
                deadline=time.monotonic() + 1,
            )
        assert exc.value.code == ("redacted" if code == "valueUnreadable" else code)
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def _styling_instance(name: str = "styling-result-templates") -> dict[str, Any]:
    root = Path(__file__).resolve().parents[3] / "wpf-inspector/protocol/fixtures/valid"
    return cast(
        dict[str, Any], json.loads((root / f"{name}.json").read_text(encoding="utf-8"))["instance"]
    )


def test_styling_request_and_parse() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        seen.append(request)
        return {"id": request["id"], "result": _styling_instance("styling-result-style")}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        result = client.styling("object", 1, deadline=time.monotonic() + 2)
        assert seen[0]["method"] == "members.styling"
        assert seen[0]["params"]["objectId"] == "object" and seen[0]["params"]["generation"] == 1
        assert result.applicable and result.style is not None and result.style.key == "Fancy"
        assert result.to_json() == _styling_instance("styling-result-style")
    finally:
        client.close()


def test_styling_values_are_checked_against_the_session() -> None:
    page = _styling_instance()
    page["templates"]["templatedParent"]["object"]["sessionId"] = "other"
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": page}), session()
    )
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            client.styling("object", 1, deadline=time.monotonic() + 1)
        assert error.value.code == "sessionStale"
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def test_styling_requires_the_feature_and_a_valid_request() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        sent.append(request)
        return {"id": request["id"], "result": {"applicable": False}}

    features = tuple(feature for feature in FEATURES if feature != "membersStyling")
    old = InspectorClient(ScriptedTransport(handler), replace(session(), features=features))
    try:
        with pytest.raises(InspectorUnavailableError) as unsupported:
            old.styling("object", 1, deadline=time.monotonic() + 1)
        assert unsupported.value.code == "unsupportedTarget"
    finally:
        old.close()
    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(InspectorError) as bad_generation:
            client.styling("object", 0, deadline=time.monotonic() + 1)
        assert bad_generation.value.code == "invalidParams"
        assert all(request["method"] != "members.styling" for request in sent)
        assert not client.styling("object", 1, deadline=time.monotonic() + 1).applicable
    finally:
        client.close()


@pytest.mark.parametrize(
    "page",
    [
        {"applicable": False, "style": {}},
        {"applicable": "yes"},
        {"applicable": True, "extra": 1},
        {"applicable": True, "resources": {"count": 0}},
    ],
)
def test_styling_rejects_invalid_results(page: dict[str, Any]) -> None:
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": page}), session()
    )
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            client.styling("object", 1, deadline=time.monotonic() + 1)
        assert error.value.code == "sessionStale"
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def test_styling_retries_while_the_dispatcher_is_busy() -> None:
    count = 0

    def handler(request: dict[str, Any]) -> object:
        nonlocal count
        count += 1
        if count == 1:
            return {
                "id": request["id"],
                "error": {
                    "code": "timeout",
                    "message": "busy",
                    "details": {"dispatcherBusy": True},
                },
            }
        return {"id": request["id"], "result": {"applicable": False}}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        assert not client.styling("object", 1, deadline=time.monotonic() + 1).applicable
        assert count == 2
    finally:
        client.close()


def _fixture_instance(name: str) -> dict[str, Any]:
    return _styling_instance(name)


def test_events_request_and_parse() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        seen.append(request)
        return {"id": request["id"], "result": _fixture_instance("member-event-page")}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        page = client.events(
            "object", 1, page_size=50, page_token="snap.next", deadline=time.monotonic() + 2
        )
        assert seen[0]["method"] == "members.events"
        assert seen[0]["params"] == {
            "sessionId": seen[0]["params"]["sessionId"],
            "objectId": "object",
            "generation": 1,
            "pageSize": 50,
            "pageToken": "snap.next",
        }
        assert [item.kind for item in page.items] == ["routed", "clr"]
        assert page.items[0].handlers[1].handled_events_too is True
        assert page.to_json() == _fixture_instance("member-event-page")
    finally:
        client.close()


def test_events_require_the_feature_and_a_valid_page() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        sent.append(request)
        return {"id": request["id"], "result": {"items": [{}], "complete": True}}

    features = tuple(feature for feature in FEATURES if feature != "membersEvents")
    old = InspectorClient(ScriptedTransport(handler), replace(session(), features=features))
    try:
        with pytest.raises(InspectorUnavailableError) as unsupported:
            old.events("object", 1, deadline=time.monotonic() + 1)
        assert unsupported.value.code == "unsupportedTarget"
        assert not sent
    finally:
        old.close()
    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(InspectorUnavailableError) as invalid:
            client.events("object", 1, deadline=time.monotonic() + 1)
        assert invalid.value.code == "sessionStale"
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def test_events_retry_while_the_dispatcher_is_busy() -> None:
    count = 0

    def handler(request: dict[str, Any]) -> object:
        nonlocal count
        count += 1
        if count == 1:
            return {
                "id": request["id"],
                "error": {
                    "code": "timeout",
                    "message": "busy",
                    "details": {"dispatcherBusy": True},
                },
            }
        return {"id": request["id"], "result": _fixture_instance("member-event-page")}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        assert len(client.events("object", 1, deadline=time.monotonic() + 1).items) == 2
        assert count == 2
    finally:
        client.close()


def test_resource_request_and_parse() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        seen.append(request)
        return {"id": request["id"], "result": _fixture_instance("resource-result-found")}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        result = client.resource(
            "object",
            1,
            scope="application",
            key="Accent",
            key_kind="string",
            index=3,
            deadline=time.monotonic() + 2,
        )
        assert seen[0]["method"] == "members.resource"
        params = seen[0]["params"]
        assert (params["scope"], params["key"], params["keyKind"], params["index"]) == (
            "application",
            "Accent",
            "string",
            3,
        )
        assert result.found and result.value_type == "System.String"
        assert result.to_json() == _fixture_instance("resource-result-found")
        client.resource(
            "object", 1, scope="local", key="k", key_kind="type", deadline=time.monotonic() + 2
        )
        assert "index" not in seen[1]["params"]
        client.resource(
            "object", 1, scope="local", key="gone", key_kind="string", deadline=time.monotonic() + 2
        )
    finally:
        client.close()


def test_resource_not_found_is_an_empty_result() -> None:
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": {"found": False}}),
        session(),
    )
    try:
        result = client.resource(
            "object", 1, scope="local", key="k", key_kind="string", deadline=time.monotonic() + 1
        )
        assert not result.found and result.value is None
    finally:
        client.close()


def test_resource_validates_the_reference_the_feature_and_the_handles() -> None:
    sent: list[dict[str, Any]] = []
    foreign = _fixture_instance("resource-result-found")
    foreign["value"] = {
        **_styling_instance()["templates"]["templatedParent"],
    }
    foreign["value"]["object"]["sessionId"] = "other"

    def handler(request: dict[str, Any]) -> object:
        sent.append(request)
        return {"id": request["id"], "result": foreign}

    features = tuple(feature for feature in FEATURES if feature != "membersStyling")
    old = InspectorClient(ScriptedTransport(handler), replace(session(), features=features))
    try:
        with pytest.raises(InspectorUnavailableError) as unsupported:
            old.resource(
                "object",
                1,
                scope="local",
                key="k",
                key_kind="string",
                deadline=time.monotonic() + 1,
            )
        assert unsupported.value.code == "unsupportedTarget"
    finally:
        old.close()
    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        for scope, kind in (("merged", "string"), ("local", "number")):
            with pytest.raises(InspectorError) as invalid:
                client.resource(
                    "object",
                    1,
                    scope=cast(Any, scope),
                    key="k",
                    key_kind=kind,
                    deadline=time.monotonic() + 1,
                )
            assert invalid.value.code == "invalidParams"
        assert all(request["method"] != "members.resource" for request in sent)
        with pytest.raises(InspectorUnavailableError) as stale:
            client.resource(
                "object",
                1,
                scope="local",
                key="k",
                key_kind="string",
                deadline=time.monotonic() + 1,
            )
        assert stale.value.code == "sessionStale"
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def test_items_request_and_parse() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        seen.append(request)
        return {
            "id": request["id"],
            "result": {
                "kind": "list",
                "count": 0,
                "items": [],
                "nextPageToken": None,
                "complete": True,
            },
        }

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        result = client.items(
            "object", 1, page_size=2, page_token="token", deadline=time.monotonic() + 2
        )
        assert result.kind == "list" and result.count == 0
        assert seen[0]["method"] == "members.items"
        assert seen[0]["params"]["pageToken"] == "token"
    finally:
        client.close()


def _item_page(**changes: Any) -> dict[str, Any]:
    page: dict[str, Any] = {
        "kind": "dictionary",
        "count": 3,
        "items": [
            {
                "index": None,
                "key": {
                    "status": "ok",
                    "kind": "string",
                    "declaredType": "System.Object",
                    "runtimeType": "System.String",
                    "scalar": "first",
                },
                "value": {
                    "status": "ok",
                    "kind": "object",
                    "declaredType": "System.Object",
                    "runtimeType": "Demo.Person",
                    "object": {
                        "sessionId": "session",
                        "objectId": "person",
                        "generation": 1,
                        "type": {
                            "name": "Person",
                            "fullName": "Demo.Person",
                            "assemblyName": "Demo",
                            "assemblyQualifiedName": "Demo.Person, Demo",
                            "baseTypes": [],
                        },
                        "dispatcherId": "d",
                    },
                },
            }
        ],
        "nextPageToken": "more",
        "complete": False,
    }
    page.update(changes)
    return page


def test_items_parse_dictionary_page_with_object_value_and_next_token() -> None:
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": _item_page()}),
        session(),
    )
    try:
        result = client.items("object", 1, deadline=time.monotonic() + 2)
        assert (result.kind, result.count, result.next_page_token, result.complete) == (
            "dictionary",
            3,
            "more",
            False,
        )
        item = result.items[0]
        assert item.index is None and item.key is not None and item.key.scalar == "first"
        assert item.value.object_ref is not None and item.value.object_ref.object_id == "person"
        assert result.to_json()["items"][0]["value"]["object"]["objectId"] == "person"
    finally:
        client.close()


def test_items_parse_page_error_and_not_enumerable() -> None:
    pages = iter(
        [
            _item_page(
                items=[],
                nextPageToken=None,
                complete=False,
                error={"type": "System.InvalidOperationException", "message": "changed"},
            ),
            {
                "kind": "notEnumerable",
                "count": None,
                "items": [],
                "nextPageToken": None,
                "complete": True,
            },
        ]
    )
    client = InspectorClient(
        ScriptedTransport(
            lambda request: {
                "id": request["id"],
                "result": next(pages) if request["method"] == "members.items" else {},
            }
        ),
        session(),
    )
    try:
        broken = client.items("object", 1, deadline=time.monotonic() + 2)
        assert broken.error is not None
        assert (broken.error.type, broken.error.message) == (
            "System.InvalidOperationException",
            "changed",
        )
        assert broken.to_json()["error"] == {
            "type": "System.InvalidOperationException",
            "message": "changed",
        }
        plain = client.items("object", 1, deadline=time.monotonic() + 2)
        assert plain.kind == "notEnumerable" and plain.count is None and not plain.items
        assert "error" not in plain.to_json()
    finally:
        client.close()


def test_items_requires_the_feature_and_a_valid_request() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        sent.append(request)
        return {"id": request["id"], "result": _item_page()}

    features = tuple(feature for feature in FEATURES if feature != "membersItems")
    old = InspectorClient(ScriptedTransport(handler), replace(session(), features=features))
    try:
        with pytest.raises(InspectorUnavailableError) as unsupported:
            old.items("object", 1, deadline=time.monotonic() + 1)
        assert unsupported.value.code == "unsupportedTarget"
    finally:
        old.close()
    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(InspectorError) as bad_page:
            client.items("object", 1, page_size=201, deadline=time.monotonic() + 1)
        assert bad_page.value.code == "invalidParams"
        with pytest.raises(InspectorError) as bad_generation:
            client.items("object", 0, deadline=time.monotonic() + 1)
        assert bad_generation.value.code == "invalidParams"
        assert all(request["method"] != "members.items" for request in sent)
    finally:
        client.close()


@pytest.mark.parametrize(
    "page",
    [
        _item_page(complete=True),
        _item_page(kind="set"),
        _item_page(items=[{"index": 0, "value": {}}]),
        _item_page(extra=True),
    ],
)
def test_items_reject_invalid_pages(page: dict[str, Any]) -> None:
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": page}), session()
    )
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            client.items("object", 1, deadline=time.monotonic() + 1)
        assert error.value.code == "sessionStale"
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def test_items_reject_objects_from_another_session() -> None:
    page = _item_page()
    page["items"][0]["value"]["object"]["sessionId"] = "other"
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": page}), session()
    )
    try:
        with pytest.raises(InspectorUnavailableError):
            client.items("object", 1, deadline=time.monotonic() + 1)
    finally:
        client.invalidate(InspectorUnavailableError("done", code="notAttached"))


def test_dispatcher_diagnostic_message_survives_response_mapping() -> None:
    from wintestkit.inspector.client import _response

    message = "Dispatcher queue wait exceeded 500 ms (waited 512 ms)"
    _, _, error = _response({"id": 1, "error": {"code": "timeout", "message": message}})
    assert error is not None
    assert (
        str(error)
        == "The application didn't respond in time. It may be busy. Wait a moment and try again."
    )
    assert error.details["technical"] == message
    assert error.to_dict()["message"] == str(error)
    assert error.to_dict()["details"]["technical"] == message


@pytest.mark.parametrize("reason", ["queueWait", "workTimeout", "earlierWorkRunning"])
def test_dispatcher_diagnostics_are_preserved_and_whitelisted(reason: str) -> None:
    from wintestkit.inspector.client import _response
    from wintestkit.inspector.hints import inspector_error_hint

    _, _, error = _response(
        {
            "id": 1,
            "error": {
                "code": "timeout",
                "message": "failed",
                "details": {
                    "reason": reason,
                    "queuedMs": 10,
                    "ranMs": 2000,
                    "runningForMs": 2500,
                    "runningMethod": "bindings",
                    "runningObjectId": "object-1",
                    "escalated": True,
                    "secret": "hidden",
                    "dispatcherBusy": "invalid",
                },
            },
        }
    )
    assert error is not None
    assert "secret" not in error.details and "dispatcherBusy" not in error.details
    hint = inspector_error_hint(error.code, error.details, "read")
    assert str(error) == f"{error.title} {error.next_step}"
    assert error.next_step == hint
    if reason == "queueWait":
        assert hint == "It may be busy. Wait a moment and try again."
    elif reason == "workTimeout":
        assert hint == "Wait for the app to respond, then try again."
    else:
        assert hint == "Close any open dialog, then try again."
        assert error.details["runningObjectId"] == "object-1"


def test_client_waits_for_agent_timeout_and_logs_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import logging

    records: list[str] = []
    monkeypatch.setattr(
        logging.getLogger("wintestkit.inspector.client"),
        "info",
        lambda fmt, *args: records.append(fmt % args),
    )

    def handler(request: dict[str, Any]) -> object | None:
        if request["method"] != "bindings":
            return {"id": request["id"], "result": {"closed": True}}
        response = {
            "id": request["id"],
            "error": {
                "code": "dispatcherUnavailable",
                "message": "late",
                "details": {"reason": "workTimeout", "ranMs": 120},
            },
        }
        threading.Timer(0.13, transport.feed, args=(response,)).start()
        return None

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session(), request_timeout=0.1)
    try:
        with pytest.raises(InspectorError) as error:
            client._request(
                "bindings", {"objectId": "object-1", "private": "do-not-log"}, time.monotonic() + 1
            )
        assert error.value.details["ranMs"] == 120
        assert "object-1" in records[0] and "ranMs" in records[0]
        assert "do-not-log" not in records[0]
    finally:
        client.close()


def test_wire_timeout_has_headroom_and_preserves_server_details() -> None:
    def handler(request: dict[str, Any]) -> object:
        return {
            "id": request["id"],
            "error": {
                "code": "timeout",
                "message": "late",
                "details": {"reason": "workTimeout", "ranMs": 1700},
            },
        }

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        with pytest.raises(InspectorDeadlineError) as exc:
            client._request("act.toggle", {"timeoutMs": 2000}, time.monotonic() + 10)
        assert 1 <= transport.requests[0]["params"]["timeoutMs"] <= 1700
        assert _without_technical(exc.value.details) == {"reason": "workTimeout", "ranMs": 1700}
        assert exc.value.method == "act.toggle"
    finally:
        client.close()


def test_local_expiry_has_distinct_reason() -> None:
    client = InspectorClient(ScriptedTransport(lambda request: None), session())
    try:
        with pytest.raises(InspectorDeadlineError) as exc:
            client._request("state.get", {}, time.monotonic() - 1)
        assert exc.value.details["reason"] == "clientDeadline"
        assert exc.value.method == "state.get"
    finally:
        client.close()


def test_error_preserves_server_details() -> None:
    details = {"deadline": True, "extra": 3}
    assert _without_technical(_error("limitExceeded", details).details) == details
    assert _without_technical(_error("writeDenied", details).details) == details
    from wintestkit.inspector.client import _response

    _, _, error = _response(
        {"id": 1, "error": {"code": "limitExceeded", "message": "expired", "details": details}}
    )
    assert error is not None
    assert _without_technical(error.details) == details
    assert error.details["technical"] == "expired"


def _without_technical(details: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value for key, value in details.items() if key not in ("technical", "agentMessage")
    }


def test_send_short_budget_preserves_session_and_write_has_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import wintestkit.inspector.client as client_module

    writes: list[float] = []
    monkeypatch.setattr(
        client_module, "write_frame", lambda transport, frame, deadline: writes.append(deadline)
    )
    client = InspectorClient(ScriptedTransport(lambda request: None), session())
    try:
        with pytest.raises(InspectorDeadlineError) as caught:
            client._send("test", {}, time.monotonic() + 0.01)
        assert caught.value.budget_exhausted and caught.value.details["reason"] == "clientDeadline"
        assert not writes and not client._closed
        start = time.monotonic()
        client._send("test", {}, start + 0.1)
        assert writes[0] >= start + 0.5
        assert not client._closed
    finally:
        client.close()


def test_find_all_resumes_a_suspended_traversal() -> None:
    from pathlib import Path

    from wintestkit.inspector.models import ElementState, Locator, Scope

    fixture = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "wpf-inspector/protocol/fixtures/valid/p2-state-runtime-id.json"
        ).read_text(encoding="utf-8")
    )["instance"]
    fixture["handle"]["sessionId"] = "session"
    handle = ElementState.from_json(fixture).handle
    locator = Locator(Scope("object", handle), "combined", (), 256, 200, "tree")
    pages = iter(
        [
            {"matches": [], "complete": False, "continuation": "one"},
            {"matches": [], "complete": False, "continuation": "two"},
            {"matches": [handle.to_json()], "complete": True, "count": 1},
        ]
    )

    def handler(request: dict[str, Any]) -> object:
        if request["method"] == "session.close":
            return {"id": request["id"], "result": {"closed": True}}
        return {"id": request["id"], "result": next(pages)}

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        deadline = time.monotonic() + 5
        result = client.query_find_all(locator, timeout_ms=2000, deadline=deadline)
        assert result.complete and result.matches == (handle,)
        assert [r["params"].get("continuation") for r in transport.requests] == [
            None,
            "one",
            "two",
        ]
        assert all(
            r["params"]["locator"] == transport.requests[0]["params"]["locator"]
            for r in transport.requests
        )
    finally:
        client.close()


def test_find_all_returns_the_incomplete_result_when_the_deadline_passes() -> None:
    from wintestkit.inspector.models import Locator, Scope

    transport = ScriptedTransport(
        lambda request: {
            "id": request["id"],
            "result": {"closed": True}
            if request["method"] == "session.close"
            else {"matches": [], "complete": False, "continuation": "more"},
        }
    )
    client = InspectorClient(transport, session())
    try:
        result = client.query_find_all(
            Locator(Scope("allRoots"), "combined", (), 256, 200, "tree"),
            timeout_ms=2000,
            deadline=time.monotonic() + 0.3,
        )
        assert not result.complete and result.continuation == "more"
        assert len(transport.requests) >= 1
    finally:
        client.close()


def test_nested_type_read_round_trips_through_the_client() -> None:
    """``type:Name@DataContext`` is a property segment followed by the type facet."""
    from wintestkit.inspector.paths import parse_managed_key

    segments = parse_managed_key("type:FullName@DataContext").segments
    wire = [segment.to_json() for segment in segments]
    assert wire == [
        {"kind": "property", "name": "DataContext"},
        {"kind": "type", "name": "FullName"},
    ]

    def handler(request: dict[str, Any]) -> object:
        if request["method"] == "session.close":
            return {"id": request["id"], "result": {"closed": True}}
        return {
            "id": request["id"],
            "result": {
                "readId": "read",
                "values": [
                    {
                        "path": request["params"]["paths"][0],
                        "value": {
                            "status": "ok",
                            "kind": "string",
                            "declaredType": "System.String",
                            "runtimeType": "System.String",
                            "scalar": "Example.OrderViewModel",
                        },
                    }
                ],
            },
        }

    transport = ScriptedTransport(handler)
    client = InspectorClient(transport, session())
    try:
        values, _ = client.read("object", 1, [segments], deadline=time.monotonic() + 2)
        assert values[0].value.scalar == "Example.OrderViewModel"
        assert transport.requests[0]["params"]["paths"] == [wire]
        # The facet ends a path: it cannot start or sit inside one.
        with pytest.raises(InspectorError) as bad:
            client.read("object", 1, [tuple(reversed(segments))], deadline=time.monotonic() + 2)
        assert bad.value.code == "invalidParams"
    finally:
        client.close()


def test_find_all_result_reports_unreadable_candidates() -> None:
    from wintestkit.inspector.models import QueryFindAllResult

    parsed = QueryFindAllResult.from_json(
        {
            "matches": [],
            "complete": True,
            "count": 0,
            "unreadable": {"count": 3, "reasons": {"redacted": 1, "exception": 2}},
        }
    )
    assert parsed.unreadable is not None
    assert parsed.unreadable.reasons == (("exception", 2), ("redacted", 1))
    assert (
        parsed.unreadable.describe() == "3 candidates could not be read (exception: 2, redacted: 1)"
    )
    assert QueryFindAllResult.from_json({"matches": [], "complete": True}).unreadable is None
    for bad in (
        {"count": 5, "reasons": {"exception": 2}},
        {"count": 1, "reasons": {"mystery": 1}},
        {"count": 1, "reasons": {}},
        {"count": 0, "reasons": {"exception": 0}},
        {"count": 1},
        {"count": 1, "reasons": {"exception": 1}, "extra": 1},
    ):
        with pytest.raises(ValueError):
            QueryFindAllResult.from_json({"matches": [], "complete": True, "unreadable": bad})


def test_parent_asks_for_the_object_tree_only_when_told_to() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: dict[str, Any]) -> object:
        seen.append(request)
        return {"id": request["id"], "result": {"handle": None}}

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        assert client.parent("object", 1, deadline=time.monotonic() + 1) is None
        assert client.parent("object", 1, tree="objects", deadline=time.monotonic() + 1) is None
        with pytest.raises(InspectorError) as invalid:
            client.parent("object", 1, tree="visual", deadline=time.monotonic() + 1)  # type: ignore[arg-type]
        assert invalid.value.details["technical"] == "Invalid tree"
        assert invalid.value.code == "invalidParams"
    finally:
        client.close()
    assert [request["method"] for request in seen][:2] == ["tree.parent", "tree.parent"]
    assert "tree" not in seen[0]["params"]
    assert seen[1]["params"]["tree"] == "objects"


def test_hello_agent_fingerprint_validation() -> None:
    parsed = HelloResult.from_json(hello(agentPath="C:/agent.dll", agentSha256="a" * 64))
    assert parsed.agent_path == "C:/agent.dll" and parsed.agent_sha256 == "a" * 64
    for bad in ("A" * 64, "a" * 63, "g" * 64):
        with pytest.raises(ValueError):
            HelloResult.from_json(hello(agentSha256=bad))


def test_busy_retry_whose_wait_overshoots_the_deadline_gives_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A wait can return after its deadline (a scheduler overshoot). The fake clock below
    # overshoots every sleep by 0.5 s, so the retry loop sees an expired deadline and stops.
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds + 0.5)
    )

    def handler(request: dict[str, Any]) -> object:
        return {
            "id": request["id"],
            "error": {
                "code": "timeout",
                "message": "timeout",
                "details": {"dispatcherBusy": True},
            },
        }

    client = InspectorClient(ScriptedTransport(handler), session())
    try:
        with pytest.raises(InspectorDeadlineError) as exc:
            client._request("state.get", {}, 0.2)
        assert exc.value.busy is True
    finally:
        client.close()
