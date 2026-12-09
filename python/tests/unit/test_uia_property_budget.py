"""Budgeted reads abandon a stalled provider without starting another worker."""

import threading
import time

from wintestkit import server


def test_slow_relationship(monkeypatch):
    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)
    release = threading.Event()
    calls = []

    class Peer:
        def get_property(self, name):
            calls.append(name)
            if name == "LabeledBy":
                release.wait(5)
            return name

    try:
        started = time.monotonic()
        properties, inspection, _ = server._full_uia_properties(987654, Peer, ["LabeledBy", "Name"])
        assert time.monotonic() - started < 1
        assert calls == ["Name", "LabeledBy"]
        assert properties == {"Name": "Name"}
        assert inspection[0]["status"] == server._UIA_TOO_SLOW
        started = time.monotonic()
        _, second, _ = server._full_uia_properties(987654, Peer, ["Name"])
        assert time.monotonic() - started < 0.5
        assert second[0]["status"] == server._UIA_TOO_SLOW
        assert calls == ["Name", "LabeledBy"]
    finally:
        release.set()


def test_normal_order():
    class Peer:
        def get_property(self, name):
            return name

    properties, inspection, _ = server._full_uia_properties(987655, Peer, ["LabeledBy", "Name"])
    assert properties == {"LabeledBy": "LabeledBy", "Name": "Name"}
    assert [item["name"] for item in inspection] == ["LabeledBy", "Name"]


def test_overlapping_healthy_reads_wait_for_each_other(monkeypatch):
    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 1.0)
    entered = threading.Event()
    release = threading.Event()
    results = []

    class Peer:
        def __init__(self, first):
            self.first = first

        def get_property(self, name):
            if self.first:
                entered.set()
                assert release.wait(1)
            return name

    def read(first):
        results.append(server._full_uia_properties(987656, lambda: Peer(first), ["Name"])[0])

    first = threading.Thread(target=read, args=(True,))
    second = threading.Thread(target=read, args=(False,))
    first.start()
    assert entered.wait(1)
    second.start()
    release.set()
    first.join(2)
    second.join(2)
    assert results == [{"Name": "Name"}, {"Name": "Name"}]


def test_password_read_stall_hides_sensitive_properties(monkeypatch):
    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)
    release = threading.Event()

    class Peer:
        def get_property(self, name):
            if name == "IsPassword":
                release.wait(1)
                raise ValueError("unavailable")
            return "secret"

    try:
        properties, inspection, _ = server._full_uia_properties(
            987657, Peer, ["Name", "ValueValue"], protect_password=True
        )
        assert properties == {}
        assert inspection == []
    finally:
        release.set()


def test_other_process_and_recovery(monkeypatch):
    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)
    entered = threading.Event()
    release = threading.Event()
    calls = []

    class Peer:
        def get_property(self, name):
            calls.append(name)
            entered.set()
            release.wait(2)
            return name

    class Healthy:
        def get_property(self, name):
            return name

    try:
        _, stalled, _ = server._full_uia_properties(987658, Peer, ["Name"])
        assert entered.is_set()
        assert stalled[0]["status"] == server._UIA_TOO_SLOW
        _, second, _ = server._full_uia_properties(987658, Peer, ["Name"])
        assert second[0]["status"] == server._UIA_TOO_SLOW
        assert calls == ["Name"]
        other, _, _ = server._full_uia_properties(987659, Healthy, ["Name"])
        assert other == {"Name": "Name"}
    finally:
        release.set()
    recovered, _, _ = server._full_uia_properties(987658, Healthy, ["Name"])
    assert recovered == {"Name": "Name"}


def test_password_read_failure_hides_sensitive_properties():
    class Peer:
        def get_property(self, name):
            if name == "IsPassword":
                raise ValueError("unavailable")
            return "secret"

    properties, inspection, _ = server._full_uia_properties(
        987660, Peer, ["Name", "ValueValue"], protect_password=True
    )
    assert properties == {}
    assert inspection == []


def test_pattern_stall_returns_partial(monkeypatch):
    from wintestkit.uia.constants import PATTERN_IDS

    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)
    release = threading.Event()
    ids = list(PATTERN_IDS.items())

    class Raw:
        def GetCurrentPattern(self, ident):
            if ident == ids[1][1]:
                release.wait()
            return True

    class Peer:
        raw = Raw()

        def get_property(self, name):
            return name

    patterns = []
    try:
        start = time.monotonic()
        properties, inspection, _ = server._full_uia_properties(
            987661, Peer, ["Name", "LabeledBy"], patterns=patterns
        )
        assert time.monotonic() - start < 0.5
        assert patterns == [ids[0][0]]
        assert properties == {"Name": "Name"}
        assert any(item.get("status") == server._UIA_TOO_SLOW for item in inspection)
    finally:
        release.set()


def test_fast_patterns_match_original():
    from wintestkit.uia.constants import PATTERN_IDS
    from wintestkit.uia.element import UIAElement

    chosen = set(list(PATTERN_IDS.values())[:2])

    class Raw:
        def GetCurrentPattern(self, ident):
            return ident in chosen

    class Peer:
        raw = Raw()

        def get_property(self, name):
            return name

    from fakes import FakeElement

    from wintestkit.uia.element import inspection_property

    peer = Peer()
    info_peer = FakeElement("Button", "Name")
    info_peer.raw = peer.raw
    info_peer.supported_patterns = lambda: UIAElement.supported_patterns(info_peer)
    previous_info = UIAElement.info(info_peer, with_patterns=True)
    patterns = []
    names = ["Name", "LabeledBy"]
    properties, inspection, _ = server._full_uia_properties(
        987662, lambda: peer, names, patterns=patterns
    )
    assert tuple(patterns) == previous_info.patterns
    assert properties == {name: name for name in names}
    assert inspection == [inspection_property(name, name) for name in names]


def test_ordered_loop_releases_roots(tmp_path, monkeypatch):
    import json

    from rpc_support import make_server, request

    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)
    instance, output, node = make_server(tmp_path, monkeypatch)
    request(instance, output, "initialize", {"root": str(tmp_path)})
    node_id = instance._register(node)["nodeId"]
    entered = threading.Event()
    release = threading.Event()
    original = node.get_property

    def blocked(name):
        if name != "IsPassword":
            entered.set()
            release.wait()
        return original(name)

    monkeypatch.setattr(node, "get_property", blocked)
    sent = []

    class Input:
        def __iter__(self):
            yield (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "inspect.properties",
                        "params": {"nodeId": node_id, "full": True},
                    }
                ).encode()
                + b"\n"
            )
            assert entered.wait(1)
            sent.append(time.monotonic())
            yield b'{"jsonrpc":"2.0","id":2,"method":"inspect.roots"}\n'

    try:
        assert instance.serve(Input()) == 0
        assert time.monotonic() - sent[0] < 0.5
        messages = [json.loads(line) for line in output.getvalue().splitlines()]
        assert {item["id"] for item in messages if "id" in item} == {1, 2}
        assert all("result" in item for item in messages if "id" in item)
    finally:
        release.set()


def test_wpf_managed_values_survive_peer_stall(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS

    from rpc_support import make_server, request

    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)
    instance, output, _ = make_server(tmp_path, monkeypatch)
    request(instance, output, "initialize", {"root": str(tmp_path)})
    release = threading.Event()

    class Client:
        def read(self, *args, **kwargs):
            return (
                [
                    NS(value=NS(status="ok", scalar=x))
                    for x in ("named", "attached", 1, "aid", "caption", "Button")
                ],
                None,
            )

    class Peer:
        def get_property(self, name):
            release.wait()

    state = NS(
        enabled=True,
        offscreen=False,
        focused=False,
        bounds=None,
        visible=True,
        window_handle=0,
        uia_runtime_id=(1,),
    )
    ref = NS(
        source="wpf",
        is_winforms_item=False,
        type=NS(name="Button", full_name="Example.Button", base_types=()),
        object_id=1,
        generation=1,
    )
    node = NS(ref=ref, client=Client(), process_id=987663, rect=None, state=lambda: state)
    monkeypatch.setattr(server, "_ref_source", lambda ref: "wpf")
    monkeypatch.setattr(instance, "_wpf_label_data", lambda *args: ("managed text", None))
    try:
        start = time.monotonic()
        result = instance._wpf_properties(node, {"nodeId": "fake", "full": True}, Peer())
        assert time.monotonic() - start < 0.5
        assert result["properties"]["ClrFullClassName"] == "Example.Button"
        assert result["properties"]["x:Name"] == "named"
        assert result["properties"]["WPFControlAutomationId"] == "attached"
        assert result["properties"]["AutomationId"] == "aid"
        assert result["properties"]["WPFControlText"] == "managed text"
        assert result["uiaMapped"]
    finally:
        release.set()


def test_legacy_selection_is_never_read_and_relationships_are_last():
    calls = []

    class Peer:
        def get_property(self, name):
            calls.append(name)
            return "value"

    _, inspection, _ = server._full_uia_properties(
        987699, Peer, ["LabeledBy", "LegacyIAccessibleSelection", "Name"]
    )
    assert calls == ["Name", "LabeledBy"]
    skipped = next(item for item in inspection if item["name"] == "LegacyIAccessibleSelection")
    assert skipped["status"] == "Not read: this property can block the application"
    assert skipped["kind"] == "unavailable"


def test_a_peer_that_arrives_after_the_budget_is_never_read(monkeypatch):
    monkeypatch.setattr(server, "UIA_PROPERTIES_BUDGET", 0.05)

    class Peer:
        def get_property(self, name):
            raise AssertionError("read after the budget")

    def late_peer():
        time.sleep(0.2)
        return Peer()

    properties, inspection, peer_missing = server._full_uia_properties(987662, late_peer, ["Name"])
    time.sleep(0.3)  # let the abandoned worker reach its check and finish
    assert properties == {}
    assert inspection[0]["status"] == server._UIA_TOO_SLOW
    assert peer_missing is False
