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
        def flush_releases(self):
            pass

        def members(self, object_id, generation, **kwargs):
            token = kwargs.get("page_token")
            calls.append(("members", token))
            if token is None:
                return SimpleNamespace(
                    items=[
                        SimpleNamespace(
                            name="IsChecked",
                            category="clrProperty",
                            member_key="clr",
                            declaring_type="Shop.Views.OrderView",
                        )
                    ],
                    next_token="next",
                )
            return SimpleNamespace(
                items=[
                    SimpleNamespace(
                        name="IsChecked",
                        category="dependencyProperty",
                        member_key="dp",
                        declaring_type="Shop.Views.OrderView",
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
        object_id="id",
        generation=1,
        type=SimpleNamespace(full_name="Shop.Views.OrderView", base_types=()),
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


def test_nested_objects_and_path_sugar(setup_write, monkeypatch):
    from wintestkit.inspector.models import ObjectRef, TypeInfo
    from wintestkit.managed import encode_argument

    bound, target, calls, _, _ = setup_write
    target._process_id = 1
    target.client._closed = False
    info = TypeInfo("Row", "Example.Row", "Example", "Example.Row, Example", ())
    ref = ObjectRef("session", "row", 1, info, "dispatcher")
    target.client.read = lambda *a, **k: (
        [SimpleNamespace(value=SimpleNamespace(status="ok", object_ref=ref))],
        "stamp",
    )
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(
            backend="auto",
            property_aliases={},
            inspector=SimpleNamespace(request_timeout=2, writes_allow=("Example.Row.IsChecked",)),
            slow_mo_ms=0,
        ),
    )
    column = bound.get_ref("GridApi.Column")
    row = bound.get_ref("GridApi.Row")
    assert encode_argument(column)["handle"] == ref.to_json()
    assert encode_argument(column.as_type("Example.IColumn"))["type"] == "Example.IColumn"
    assert bound.call("GridApi.Query", column, row) == "done"
    assert calls[-1][1] == "Query(Example.Row,Example.Row)"
    assert bound.call("GridApi.Query", column.as_type("Example.IColumn")) == "done"
    assert calls[-1][1] == "Query(Example.IColumn)"
    bound.set_property("GridApi.IsChecked", True)
    assert calls[-1] == ("property", "dp", True)
    target.client._closed = True
    with pytest.raises(InspectorError, match="no longer available"):
        row.get("Name")


def test_get_ref_rejects_scalar(setup_write, monkeypatch):
    bound, target, _, _, _ = setup_write
    target._process_id = 1
    target.client._closed = False
    target.client.read = lambda *a, **k: (
        [SimpleNamespace(value=SimpleNamespace(status="ok", object_ref=None))],
        "stamp",
    )
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(
            backend="auto",
            property_aliases={},
            inspector=SimpleNamespace(request_timeout=2, writes_allow=()),
            slow_mo_ms=0,
        ),
    )
    with pytest.raises(ActionError, match="not an object"):
        bound.get_ref("Name")


def test_managed_object_releases_at_test_end_and_collection(setup_write):
    import gc
    import weakref

    from wintestkit.inspector.handouts import attach
    from wintestkit.inspector.models import ObjectRef, TypeInfo
    from wintestkit.managed import ManagedObject

    bound, target, _, _, _ = setup_write
    target.client._closed = False
    target.client.flush_releases = lambda: None
    info = TypeInfo("Row", "Example.Row", "Example", "Example.Row, Example", ())
    released = []
    ref = ObjectRef("session", "first", 1, info, "dispatcher")
    attach(ref, weakref.finalize(ref, released.append, "first"))
    obj = ManagedObject(WpfElement(target.client, ref, 1), bound)
    runtime.end_test()
    assert released == ["first"]
    with pytest.raises(InspectorError, match="no longer available"):
        obj.get("Name")
    ref2 = ObjectRef("session", "second", 1, info, "dispatcher")
    attach(ref2, weakref.finalize(ref2, released.append, "second"))
    obj2 = ManagedObject(WpfElement(target.client, ref2, 1), bound)
    del ref2, obj2
    gc.collect()
    assert released == ["first", "second"]


def test_write_paths_and_attached_property(setup_write, monkeypatch):
    bound, target, calls, _, _ = setup_write
    from wintestkit.model import _split_write_path

    assert _split_write_path("(Grid.Row)") == (None, "(Grid.Row)")
    assert _split_write_path("Parent.(Grid.Row)") == ("Parent", "(Grid.Row)")
    assert _split_write_path("A.B.Prop") == ("A.B", "Prop")
    assert _split_write_path("A.B.Method") == ("A.B", "Method")
    target.client.members = lambda *a, **k: SimpleNamespace(
        items=[
            SimpleNamespace(
                name="Row",
                category="attachedProperty",
                member_key="row",
                declaring_type="System.Windows.Controls.Grid",
            )
        ],
        next_token=None,
    )
    bound.set_property("(Grid.Row)", 2)
    assert calls[-1] == ("property", "row", 2)
    paths = []
    monkeypatch.setattr(BoundControl, "get_ref", lambda self, path: paths.append(path) or bound)
    bound.set_property("Parent.(Grid.Row)", 2)
    assert paths[-1] == "Parent"
    bound.set_property("A.B.(Grid.Row)", 2)
    assert paths[-1] == "A.B"
    target.client.members = lambda *a, **k: SimpleNamespace(
        items=[
            SimpleNamespace(
                name="Prop", category="clrProperty", member_key="prop", declaring_type="Example"
            )
        ],
        next_token=None,
    )
    bound.set_property("A.B.Prop", 3)
    assert paths[-1] == "A.B" and calls[-1] == ("property", "prop", 3)
    bound.call("A.B.Method")
    assert paths[-1] == "A.B" and calls[-1][1] == "Method()"


def test_managed_object_denial_and_hidden_property(setup_write, monkeypatch):
    from wintestkit.managed import ManagedObject

    bound, target, calls, records, _ = setup_write
    target.client._closed = False
    obj = ManagedObject(target, bound)
    monkeypatch.setattr(ManagedObject, "_check", lambda self: None)
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(
            inspector=SimpleNamespace(request_timeout=2, writes_allow=()), slow_mo_ms=0
        ),
    )
    with pytest.raises(WriteDeniedError):
        obj.set_property("IsChecked", True)
    assert calls == [] and records[-1].audits[0]["outcome"] == "denied"
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(
            inspector=SimpleNamespace(request_timeout=2, writes_allow=("allowed",)), slow_mo_ms=0
        ),
    )
    target.ref.type.base_types = ("Example.Base",)
    target.client.members = lambda *a, **k: SimpleNamespace(
        items=[
            SimpleNamespace(
                name="Prop",
                category="clrProperty",
                member_key="base",
                declaring_type="Example.Base",
            ),
            SimpleNamespace(
                name="Prop",
                category="clrProperty",
                member_key="derived",
                declaring_type="Shop.Views.OrderView",
            ),
        ],
        next_token=None,
    )
    obj.set_property("Prop", 1)
    assert calls[-1] == ("property", "derived", 1)


@pytest.mark.parametrize("explicit", [False, True])
def test_denied_handle_call_uses_declared_signature_hint(setup_write, monkeypatch, explicit):
    from wintestkit.managed import ManagedObject

    bound, target, _, _, audit = setup_write
    obj = ManagedObject(target, bound)
    monkeypatch.setattr(ManagedObject, "_check", lambda self: None)
    monkeypatch.setattr(
        target.client,
        "write_call",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            WriteDeniedError("denied", code="writeDenied", audit=audit)
        ),
    )
    value = obj.as_type("System.Object") if explicit else obj
    with pytest.raises(WriteDeniedError) as caught:
        bound.call("Submit", value)
    message = str(caught.value)
    assert "declared parameter types as shown in the Spy" in message
    assert "Called with:" in message
    assert "System.Object" in message if explicit else target.ref.type.full_name in message
