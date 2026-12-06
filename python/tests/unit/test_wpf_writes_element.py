"""Tests for the test-facing WPF write API."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from technical_support import raises_technical

from wintestkit import Enum, Int32, Null, runtime
from wintestkit.backends.element import WpfElement
from wintestkit.errors import ActionError, InspectorError, WriteDeniedError
from wintestkit.inspector.models import Value, WriteAudit
from wintestkit.model import BoundControl


@pytest.fixture
def setup_write(monkeypatch):
    audit = WriteAudit(
        "setProperty", "Shop.Views.OrderView", "key", "performed", "2026-11-11T00:00:00Z"
    )
    calls = []

    class Client:
        def members(self, object_id, generation, **kwargs):
            token = kwargs.get("page_token")
            calls.append(("members", token))
            if token is None:
                return SimpleNamespace(
                    items=[
                        SimpleNamespace(name="IsChecked", category="clrProperty", member_key="clr")
                    ],
                    next_token="next",
                )
            return SimpleNamespace(
                items=[
                    SimpleNamespace(
                        name="IsChecked", category="dependencyProperty", member_key="dp"
                    )
                ],
                next_token=None,
            )

        def write_set_property(self, ref, key, value, **kwargs):
            calls.append(("property", key, value))
            return audit

        def write_call(self, ref, key, arguments, **kwargs):
            calls.append(("call", key, arguments))
            return audit, Value.from_json(
                {
                    "status": "ok",
                    "kind": "string",
                    "declaredType": "System.String",
                    "runtimeType": "System.String",
                    "scalar": "done",
                }
            )

    target = object.__new__(WpfElement)
    target.client = Client()
    target.ref = SimpleNamespace(
        object_id="id", generation=1, type=SimpleNamespace(full_name="Shop.Views.OrderView")
    )
    bound = object.__new__(BoundControl)
    monkeypatch.setattr(BoundControl, "resolve", lambda self: target)
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(
            backend="auto",
            inspector=SimpleNamespace(request_timeout=2, writes_allow=("Example.Control.Prop",)),
            slow_mo_ms=0,
        ),
    )

    @contextmanager
    def step(self, action):
        with runtime.step(action, "target", "locator") as record:
            yield record

    monkeypatch.setattr(BoundControl, "step", step)
    records = []
    unsubscribe = runtime.add_step_listener(records.append)
    yield bound, target, calls, records, audit
    unsubscribe()


def test_property_prefers_dependency_property_and_records_audit(setup_write):
    bound, _, calls, records, audit = setup_write
    bound.set_property("IsChecked", True)
    assert calls == [("members", None), ("members", "next"), ("property", "dp", True)]
    assert records[-1].to_dict()["audits"] == [audit.to_json()]


def test_disabled_writes_only_block_property(setup_write, monkeypatch):
    bound, _, calls, records, _ = setup_write
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(
            backend="auto",
            inspector=SimpleNamespace(request_timeout=2, writes_allow=()),
            slow_mo_ms=0,
        ),
    )
    with pytest.raises(WriteDeniedError):
        bound.set_property("IsChecked", True)
    assert calls == []
    assert records[-1].audits[0]["outcome"] == "denied"
    assert bound.call("Submit") == "done"
    assert calls[-1][0] == "call"


def test_method_overload_and_arguments(setup_write):
    bound, _, calls, records, _ = setup_write
    assert bound.call("Submit", "secret", True, 3, 1.5) == "done"
    assert calls[-1] == (
        "call",
        "Submit(System.String,System.Boolean,System.Int64,System.Double)",
        ("secret", True, 3, 1.5),
    )
    assert "secret" not in str(records[-1].to_dict())


def test_typed_method_overload_key(setup_write):
    bound, _, calls, _, _ = setup_write
    args = (Int32(1), Enum("Ns.Choice", "First"), Null("System.Nullable`1[System.Int32]"))
    assert bound.call("Submit", *args) == "done"
    assert calls[-1] == (
        "call",
        "Submit(System.Int32,Ns.Choice,System.Nullable`1[System.Int32])",
        args,
    )


def test_redacted_method_result_raises_and_keeps_audit(setup_write, monkeypatch):
    bound, target, _, records, audit = setup_write
    result = Value.from_json(
        {
            "status": "redacted",
            "kind": "unavailable",
            "declaredType": "",
            "runtimeType": "",
            "redactionRule": "identity",
        }
    )
    monkeypatch.setattr(target.client, "write_call", lambda *args, **kwargs: (audit, result))
    with pytest.raises(ActionError, match="redacted"):
        bound.call("Submit")
    assert records[-1].to_dict()["audits"] == [audit.to_json()]


def test_non_wpf_and_uia_rejected(setup_write, monkeypatch):
    bound, _, _, _, _ = setup_write
    monkeypatch.setattr(BoundControl, "resolve", lambda self: object())
    with pytest.raises(ActionError, match="WPF backend"):
        bound.call("Reset")
    monkeypatch.setattr(runtime, "get_config", lambda: SimpleNamespace(backend="uia"))
    with pytest.raises(ActionError, match="WPF backend"):
        bound.call("Reset")


def test_denial_records_audit_and_suggests_entry(setup_write, monkeypatch):
    bound, target, _, records, audit = setup_write

    def denied(*args, **kwargs):
        raise WriteDeniedError("denied", code="writeDenied", audit=audit)

    monkeypatch.setattr(target.client, "write_call", denied)
    with pytest.raises(WriteDeniedError, match=r"Shop.Views.OrderView.Submit\(System.String\)"):
        bound.call("Submit", "private")
    assert records[-1].audits == [audit.to_json()]
    assert "private" not in str(records[-1].to_dict())


def test_pre_request_failure_is_audited_without_values(setup_write):
    bound, _, _, records, _ = setup_write
    with raises_technical(
        InspectorError, "Invalid write argument type", code="invalidParams"
    ) as caught:
        bound.call("SecretMethod", {"sensitive": "private-value"})
    assert str(caught.value).startswith("That call argument isn't supported.")
    audit = records[-1].audits[0]
    assert audit["outcome"] == "failed"
    assert audit["reason"] == "clientFailure"
    assert audit["memberKey"] == "identity"
    assert "private-value" not in str(records[-1].to_dict())
