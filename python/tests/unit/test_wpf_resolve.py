import importlib
import re
import time
from types import SimpleNamespace

import pytest

from wintestkit.backends import WpfElement
from wintestkit.engine import actions, wpf_resolve
from wintestkit.engine.locator import ItemSelector, Locator
from wintestkit.engine.managed import query_budget
from wintestkit.engine.properties import resolve_where
from wintestkit.errors import (
    AmbiguousElementError,
    ElementNotFoundError,
    InspectorDeadlineError,
    InspectorLimitError,
    InspectorMappingError,
    InspectorUnavailableError,
    NoUiaPeerError,
)
from wintestkit.inspector.messages import inspector_message
from wintestkit.inspector.models import ObjectRef, TypeInfo


def ref(name):
    return ObjectRef("session", name, 1, TypeInfo("T", "T", "A", "T, A", ()), "dispatcher")


class Client:
    def __init__(self):
        self.session = SimpleNamespace(features=["query", "geometry", "exactUiaMapping"])
        self.mapping = SimpleNamespace(status="exact", object_ref=ref("root"))
        self.matches = (ref("child"),)
        self.complete = True
        self.locators = []

    def resolve(self, rid, hwnd, *, deadline):
        return self.mapping

    def query_find_all(self, locator, *, timeout_ms, deadline):
        self.locators.append(locator)
        return SimpleNamespace(matches=self.matches, complete=self.complete, unreadable=None)

    def query_find(self, locator, *, timeout_ms, deadline):
        self.locators.append(locator)
        return SimpleNamespace(match=ref("indexed"))

    def release(self, ids, *, deadline):
        pass

    def read(self, object_id, generation, paths, *, deadline):
        values = ["id", "name", "class", "Button"]
        return tuple(
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=value)) for value in values
        ), "read"

    def state_get(self, obj, *, timeout_ms, deadline):
        return SimpleNamespace(
            window_handle=0,
            uia_runtime_id=None,
            bounds=None,
            enabled=True,
            offscreen=False,
            focused=False,
        )


@pytest.mark.parametrize(
    ("status", "expected"),
    [("ok", False), ("redacted", True), ("unavailable", True), ("exception", True)],
)
def test_password_classification_uses_agent_redaction(status, expected):
    client = Client()
    client.read = lambda *args, **kwargs: (
        (SimpleNamespace(value=SimpleNamespace(status=status, scalar=False)),),
        "read",
    )
    target = WpfElement(client, ref("child"), 42)
    assert actions.is_password(target) is expected


def test_password_classification_has_independent_deadline(monkeypatch):
    client = Client()
    deadlines = []

    def read(*args, deadline):
        deadlines.append(deadline)
        return ((SimpleNamespace(value=SimpleNamespace(status="ok", scalar=False)),), "read")

    client.read = read
    target = WpfElement(client, ref("child"), 42)
    monkeypatch.setattr(target, "as_uia", lambda: pytest.fail("UIA mapping was attempted"))
    started = time.monotonic()
    with query_budget(started - 1):
        assert not actions.is_password(target)
    # Windows' clock ticks every ~16 ms, so the deadline can equal the later reading plus 2 with
    # a rounding error just above it; allow for that rather than for a longer budget.
    assert started + 1.5 < deadlines[0] <= time.monotonic() + 2 + 1e-6


@pytest.fixture
def setup(monkeypatch):
    client = Client()
    window = SimpleNamespace(framework_id="WPF", process_id=42)
    config = SimpleNamespace(backend="auto", timeout=10)
    monkeypatch.setattr(wpf_resolve.runtime, "get_config", lambda: config)
    monkeypatch.setattr(wpf_resolve.runtime, "managed_client_for", lambda *a, **kw: client)
    monkeypatch.setattr(wpf_resolve.runtime, "managed_element_identity", lambda window: ((1,), 12))
    monkeypatch.setattr(wpf_resolve, "root_handle", lambda window: 12)
    return config, client, window


def test_routing_and_failures(setup, monkeypatch):
    config, client, window = setup
    config.backend = "uia"
    assert wpf_resolve.route(window) is window
    config.backend = "auto"
    window.framework_id = "Win32"
    assert wpf_resolve.route(window) is window
    window.framework_id = "WPF"
    assert isinstance(wpf_resolve.route(window), WpfElement)
    client.mapping.status = "ambiguous"
    with pytest.raises(InspectorMappingError) as ambiguous:
        wpf_resolve.route(window)
    assert ambiguous.value.code == "ambiguous"
    assert re.search(r"ambiguous.*backend: uia", ambiguous.value.details["technical"])
    assert str(ambiguous.value) == (
        "More than one WPF object matches this element. Pick the element again."
    )
    client.mapping.status = "exact"
    client.session.features.remove("query")
    with pytest.raises(InspectorMappingError) as missing:
        wpf_resolve.route(window)
    assert re.search(r"query.*backend: uia", missing.value.details["technical"])

    def fail(*args, **kwargs):
        raise InspectorUnavailableError("blocked", code="blockedByPolicy")

    monkeypatch.setattr(wpf_resolve.runtime, "managed_client_for", fail)
    with pytest.raises(InspectorUnavailableError) as blocked:
        wpf_resolve.route(window)
    assert re.search(r"blockedByPolicy.*backend: uia", blocked.value.details["technical"])
    assert blocked.value.code == "blockedByPolicy"


def test_unsupported_regex_automation_id_uses_xname(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    client.read = lambda object_id, generation, paths, **kwargs: (
        tuple(
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=value))
            for value in (
                ["", "caption", "Button", "Button"] if len(paths) == 4 else ["", "OnlyXName"]
            )
        ),
        "read",
    )
    result = wpf_resolve.query(root, Locator(automation_id=re.compile("Only(?=XName)")))
    assert len(result) == 1


def test_identity_fallback_treats_peerless_name_as_id(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)

    def read(object_id, generation, paths, **kwargs):
        if len(paths) == 4:
            values = [("unavailable", None)] * 4
        else:
            values = [("unavailable", None), ("ok", "OnlyXName")]
        return tuple(
            SimpleNamespace(value=SimpleNamespace(status=status, scalar=value))
            for status, value in values
        ), "read"

    client.read = read
    assert wpf_resolve.query(root, Locator(automation_id=re.compile("Only(?=XName)")))


def test_peerless_non_framework_protected_name_is_skipped(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    client.read = lambda object_id, generation, paths, **kwargs: (
        tuple(
            SimpleNamespace(value=SimpleNamespace(status=status, scalar=value))
            for status, value in (
                [("unavailable", None)] * 4
                if len(paths) == 4
                else [("unavailable", None), ("redacted", None)]
            )
        ),
        "read",
    )
    assert not wpf_resolve.query(root, Locator(automation_id=re.compile("Only(?=XName)")))


def test_local_regex_limit_is_not_silent(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    client.matches = tuple(ref(str(index)) for index in range(200))
    client.complete = False
    with pytest.raises(InspectorLimitError) as caught:
        wpf_resolve.query(root, Locator(automation_id=re.compile("missing(?=id)")))
    assert caught.value.code == "limitExceeded"
    assert "200 candidates" in caught.value.details["technical"]
    assert str(caught.value) == "More than 200 elements match. Make the locator more specific."


def test_wpf_id_hint_searches_other_windows(setup, monkeypatch):
    _, client, _ = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = WpfElement(client, ref("root"), 42)
    first = SimpleNamespace(name="First")
    other = SimpleNamespace(name="Second")
    first.same_as = lambda candidate: candidate is first
    other.same_as = lambda candidate: candidate is other
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: [other]))
    monkeypatch.setattr(resolver, "route", lambda window: WpfElement(client, ref(window.name), 42))
    monkeypatch.setattr(
        resolver,
        "wpf_query",
        lambda managed, locator: (
            [WpfElement(client, ref("child"), 42)] if managed.ref.object_id == "Second" else []
        ),
    )
    client.read = lambda *args, **kwargs: (
        tuple(
            SimpleNamespace(value=SimpleNamespace(status=status, scalar=value))
            for status, value in [("unavailable", None), ("ok", "PeerlessName")]
        ),
        "read",
    )
    hint = resolver._wpf_id_hint(scope, root, first, "PeerlessNamu")
    assert hint == 'did you mean Element("AutomationId", "PeerlessName") in window "Second"?'


def test_window_root_query_uses_shared_predicates_and_depth_zero(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    conditions = resolve_where(
        (("type:Is", "Demo.Base"), ("clr:Title", re.compile("^X"))), "window"
    )
    client.matches = (root.ref,)
    assert wpf_resolve.matches_root(root, conditions)
    wire = client.locators[-1]
    assert wire.depth == 0 and wire.scope.handle == root.ref
    assert [p.kind for p in wire.predicates] == ["assignableTo", "regex"]
    client.matches = ()
    assert not wpf_resolve.matches_root(root, conditions)
    client.complete = False
    with pytest.raises(InspectorDeadlineError):
        wpf_resolve.matches_root(root, conditions)


@pytest.mark.parametrize("code", ["notAttached", "blockedByPolicy", "unsupportedTarget"])
def test_attach_failure_reports_cause_and_fix(setup, monkeypatch, code):
    _, _, window = setup

    def fail(*args, **kwargs):
        raise InspectorUnavailableError("cannot attach", code=code)

    monkeypatch.setattr(wpf_resolve.runtime, "managed_client_for", fail)
    with pytest.raises(InspectorUnavailableError) as error:
        wpf_resolve.route(window)
    assert error.value.code == code
    technical = error.value.details["technical"]
    assert "cannot attach" in technical and "Enable the inspector" in technical
    assert "backend: uia" in technical
    title, step, actions = inspector_message(code)
    assert str(error.value) == f"{title} {step}".strip()
    assert error.value.actions == actions
    assert code not in str(error.value) and "cannot attach" not in str(error.value)


def test_default_wpf_missing_payload_suggests_install_or_uia(tmp_path, monkeypatch):
    from wintestkit import runtime
    from wintestkit.config import load_config
    from wintestkit.inspector import payload, probe, sessions
    from wintestkit.inspector.models import ProcessIdentity

    identity = ProcessIdentity(42, "2026-01-01T00:00:00Z")
    window = SimpleNamespace(framework_id="WPF", process_id=42)
    monkeypatch.setattr(probe, "current_identity", lambda pid: identity)
    monkeypatch.setattr(wpf_resolve, "root_handle", lambda window: 12)
    monkeypatch.setattr(
        sessions.SessionRegistry, "_attach_owned", lambda *args: payload.load_payload()
    )

    def missing(package):
        raise ModuleNotFoundError(package)

    monkeypatch.setattr(payload.resources, "files", missing)
    runtime.reset()
    try:
        with (
            runtime.config_scope(load_config(tmp_path)),
            pytest.raises(InspectorUnavailableError) as error,
        ):
            wpf_resolve.route(window)
        assert error.value.code == "payloadMissing"
        assert 'pip install "wintestkit[inspector]"' in str(error.value)
        assert "backend: uia" in error.value.details["technical"]
    finally:
        runtime.reset()


@pytest.mark.parametrize("feature", ["query", "geometry", "exactUiaMapping"])
def test_missing_required_feature_fails(setup, feature):
    _, client, window = setup
    client.session.features.remove(feature)
    with pytest.raises(InspectorMappingError) as error:
        wpf_resolve.route(window)
    assert feature in error.value.details["technical"]
    assert error.value.code == "unsupported"
    assert str(error.value) == (
        "The inspector inside the application doesn't support this. "
        "Close the application and start it again."
    )


def test_query_depth_filter_and_limit(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    assert isinstance(root, WpfElement)
    result = wpf_resolve.query(root, Locator(automation_id="id", depth=3))
    assert [item.ref.object_id for item in result] == ["child"]
    assert client.locators[-1].depth_mode == "peers"
    assert client.locators[-1].depth == 3
    wpf_resolve.query(root, Locator(name=re.compile("^name")))
    assert client.locators[-1].predicates[0].kind == "regex"
    assert wpf_resolve.query(root, Locator(name=re.compile("(?<=na)me")))
    assert client.locators[-1].predicates == ()
    client.complete = False
    with pytest.raises(InspectorLimitError) as caught:
        wpf_resolve.query(root, Locator(automation_id="id"))
    assert "budget" in caught.value.details["technical"]
    assert str(caught.value) == "The search took too long. Make the locator more specific."


def test_action_mouse_fallback_does_not_map_to_uia(setup, monkeypatch):
    _, _, window = setup
    root = wpf_resolve.route(window)
    calls = []
    monkeypatch.setattr(actions, "_wpf_mouse_click", lambda el, **kw: calls.append(el))
    assert actions.click(root) == "mouse"
    assert calls == [root]


def test_index_beyond_cap(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    client.matches = tuple(ref(str(index)) for index in range(200))
    client.complete = False
    result = wpf_resolve.query(root, Locator(automation_id="id", index=250), use_index=True)
    assert result.indexed and result[0].ref.object_id == "indexed"
    assert client.locators[-1].index == 250
    result = wpf_resolve.query(
        root, Locator(name=re.compile("(?<=na)me"), index=201), use_index=True
    )
    assert result.indexed and client.locators[-1].index == 201


def test_uia_where_filters_and_peerless_do_not_match(setup, monkeypatch):
    _, _, window = setup
    root = wpf_resolve.route(window)
    peer = SimpleNamespace(get_property=lambda key: "helpful")
    monkeypatch.setattr(wpf_resolve, "uia_of", lambda element: peer)
    assert wpf_resolve.query(root, Locator(where=(("HelpText", re.compile("help")),)))
    assert not wpf_resolve.query(root, Locator(where=(("HelpText", "other"),)))

    def no_peer(element):
        raise NoUiaPeerError("no peer")

    monkeypatch.setattr(wpf_resolve, "uia_of", no_peer)
    assert not wpf_resolve.query(root, Locator(where=(("HelpText", "helpful"),)))


def test_within_chain_uses_previous_handle(setup, monkeypatch):
    _, client, window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = wpf_resolve.route(window)
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)
    monkeypatch.setattr(resolver, "route", lambda window: root)

    def find(locator, *, timeout_ms, deadline):
        client.locators.append(locator)
        child = "container" if locator.scope.handle == root.ref else "inner"
        return SimpleNamespace(matches=(ref(child),), complete=True, unreadable=None)

    monkeypatch.setattr(client, "query_find_all", find)
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: []))
    found = resolver.resolve(scope, Locator(automation_id="inner", within=Locator(name="parent")))
    assert found.ref.object_id == "inner"
    assert client.locators[1].scope.handle.object_id == "container"


def test_ambiguity_and_not_found_use_uia_root(setup, monkeypatch):
    _, client, window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = wpf_resolve.route(window)
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)
    monkeypatch.setattr(resolver, "route", lambda window: root)
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: []))
    client.matches = (ref("one"), ref("two"))
    with pytest.raises(AmbiguousElementError, match="add within= or index="):
        resolver.resolve(scope, Locator(automation_id="id"))
    client.matches = ()
    seen = []

    def diagnose(diagnostic_root, link, searched_in, full, **kwargs):
        seen.append(diagnostic_root)
        return resolver.Diagnostic("not_found", "not found", "locator", "window", 0)

    monkeypatch.setattr(resolver, "diagnose_not_found", diagnose)
    with pytest.raises(ElementNotFoundError, match="not found"):
        resolver.resolve(scope, Locator(automation_id="missing"))
    assert seen == [window]


def test_popup_uses_its_own_mapped_root(setup, monkeypatch):
    _, client, window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = wpf_resolve.route(window)
    popup_root = WpfElement(client, ref("popup"), 42)
    popup = SimpleNamespace(class_name="Popup", control_type="Menu")
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)
    monkeypatch.setattr(
        resolver, "route", lambda target, **kwargs: root if target is window else popup_root
    )

    def find(locator, *, timeout_ms, deadline):
        client.locators.append(locator)
        matches = (ref("menuitem"),) if locator.scope.handle == popup_root.ref else ()
        return SimpleNamespace(matches=matches, complete=True, unreadable=None)

    monkeypatch.setattr(client, "query_find_all", find)
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: [popup]))
    assert resolver.resolve(scope, Locator(name="item")).ref.object_id == "menuitem"
    assert client.locators[-1].scope.handle == popup_root.ref

    def find_many(locator, *, timeout_ms, deadline):
        matches = tuple(ref(str(index)) for index in range(200))
        return SimpleNamespace(
            matches=matches if locator.scope.handle == popup_root.ref else (),
            complete=locator.scope.handle != popup_root.ref,
            unreadable=None,
        )

    monkeypatch.setattr(client, "query_find_all", find_many)
    assert resolver.resolve(scope, Locator(name="item", index=250)).ref.object_id == "indexed"


def test_grid_items_use_uia_peer(setup, monkeypatch):
    _, _, window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = wpf_resolve.route(window)
    peer = SimpleNamespace(info=lambda: SimpleNamespace(short=lambda: "grid"))
    cell = SimpleNamespace(as_live=lambda: "live cell")
    from wintestkit.engine import actions

    monkeypatch.setattr(
        actions,
        "grid_data_rows",
        lambda el, limit=None: (
            [SimpleNamespace(element=peer, cells=[cell, cell], cell=lambda column: cell)] * 2
        ),
    )
    monkeypatch.setattr(resolver, "uia_of", lambda element: peer)
    monkeypatch.setattr(resolver.patterns, "grid_size", lambda element: (2, 2))
    monkeypatch.setattr(resolver.patterns, "grid_item", lambda element, row, column: cell)
    link = Locator(automation_id="grid", item=ItemSelector("cell", 1, 1))
    assert resolver._apply_item(root, link, "window", link) == "live cell"


def test_mapping_cache_fast_path_and_live_invalidation(setup, monkeypatch):
    from wintestkit.backends import element as backend
    from wintestkit.uia import element as uia_element

    _, client, window = setup
    root = wpf_resolve.route(window)
    state = SimpleNamespace(
        window_handle=12,
        uia_runtime_id=(1, 2),
        bounds=SimpleNamespace(x=10, y=20, width=20, height=10),
        visible=True,
        clipped=False,
        offscreen=False,
    )
    monkeypatch.setattr(client, "state_get", lambda *a, **kw: state)
    peer = SimpleNamespace(runtime_id="1.2", is_alive=lambda: True, parent=lambda: None)
    child = SimpleNamespace(runtime_id="9", parent=lambda: peer)
    points = []
    monkeypatch.setattr(uia_element, "from_point", lambda x, y: points.append((x, y)) or child)
    monkeypatch.setattr(backend, "map_runtime_ids", lambda groups: pytest.fail("unexpected scan"))
    assert root.as_uia() is peer
    assert root.as_uia() is peer
    assert points == [(20, 25)]
    assert root.as_live().as_uia() is peer
    assert len(points) == 2
    peer.is_alive = lambda: False
    replacement = SimpleNamespace(runtime_id="1.2", is_alive=lambda: True, parent=lambda: None)
    monkeypatch.setattr(uia_element, "from_point", lambda x, y: replacement)
    assert root.as_uia() is replacement
    state.offscreen = True
    monkeypatch.setattr(backend, "map_runtime_ids", lambda groups: {(12, (1, 2)): peer})
    assert root.as_live().as_uia() is peer


def test_local_index_continuation_is_bounded(setup):
    _, client, window = setup
    root = wpf_resolve.route(window)
    client.matches = tuple(ref(str(i)) for i in range(200))
    client.complete = False
    with pytest.raises(InspectorLimitError) as caught:
        wpf_resolve.query(root, Locator(name=re.compile("(?<=na)me"), index=300), use_index=True)
    assert "narrow the locator" in caught.value.details["technical"]
    assert len(client.locators) == 51


def test_popup_index_after_capped_popup_and_out_of_range(setup, monkeypatch):
    from wintestkit.errors import InspectorError

    _, client, window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = wpf_resolve.route(window)
    popups = [SimpleNamespace(class_name="Popup", control_type="Menu", number=i) for i in range(2)]
    roots = [WpfElement(client, ref("popup1"), 42), WpfElement(client, ref("popup2"), 42)]
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *a: window)
    monkeypatch.setattr(
        resolver,
        "route",
        lambda target, **kw: root if target is window else roots[popups.index(target)],
    )

    def find_all(wire, **kw):
        if wire.scope.handle == root.ref:
            return SimpleNamespace(matches=(), complete=True, unreadable=None)
        if wire.scope.handle == roots[0].ref:
            return SimpleNamespace(
                matches=tuple(ref(str(i)) for i in range(200)), complete=False, unreadable=None
            )
        return SimpleNamespace(matches=(ref("later"),), complete=True, unreadable=None)

    def find(wire, **kw):
        if wire.index >= 220:
            raise InspectorError("not found", code="notFound")
        return SimpleNamespace(match=ref(str(wire.index)))

    monkeypatch.setattr(client, "query_find_all", find_all)
    monkeypatch.setattr(client, "query_find", find)
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: popups))
    assert resolver.resolve(scope, Locator(name="item", index=220)).ref.object_id == "later"
    with pytest.raises(ElementNotFoundError, match=r"index=222 is out of range.*221"):
        resolver.resolve(scope, Locator(name="item", index=222))


def test_actions_and_patterns_accept_wpf_element(setup, monkeypatch):
    _, client, window = setup
    root = wpf_resolve.route(window)
    monkeypatch.setattr(root, "as_uia", lambda: pytest.fail("unexpected UIA mapping"))
    seen = []
    values = {
        "supported_patterns": "Invoke,Value",
        "value": "value",
        "is_read_only": False,
        "is_password": False,
        "FullName": "T",
    }

    def read(object_id, generation, paths, *, deadline):
        return tuple(
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=values[p[0].name]))
            for p in paths
        ), "read"

    client.read = read
    client.act_invoke = lambda ref, **kw: seen.append(("invoke", ref))
    client.act_set_value = lambda ref, value, **kw: seen.append((value, ref))
    assert actions.click(root) == "invoke"
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(
        actions, "_wpf_keyboard_target", lambda el: SimpleNamespace(ref=el.ref, is_password=False)
    )
    assert actions.type_text(root, "hello") == "value"
    assert actions.get_text(root) == "value"
    assert seen == [("invoke", root.ref), ("hello", root.ref)]


@pytest.mark.parametrize(
    "state,kind", [("attached", "exists"), ("visible", "visible"), ("enabled", "enabled")]
)
def test_agent_wait_translates_and_checks_ambiguity(setup, monkeypatch, state, kind):
    import time

    from wintestkit.engine.managed import query_budget

    resolver = importlib.import_module("wintestkit.engine.resolve")
    _, client, window = setup
    client.session.features.append("waits")
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)
    calls = []

    def wait(condition, *, timeout_ms, deadline):
        calls.append((condition, timeout_ms))
        return SimpleNamespace(satisfied=True, handle=ref("child"))

    client.wait_until = wait
    scope = resolver.Scope(SimpleNamespace(), window=SimpleNamespace())
    with query_budget(time.monotonic() + 5):
        eligible, element = resolver.wait_link(scope, Locator(automation_id="id"), state)
    assert eligible and isinstance(element, WpfElement)
    assert calls[0][0].kind == kind and calls[0][0].locator.depth_mode == "peers"
    assert calls[0][1] == 2000
    client.matches = (ref("child"), ref("other"))
    with query_budget(time.monotonic() + 5), pytest.raises(AmbiguousElementError):
        resolver.wait_link(scope, Locator(automation_id="id"), state)


@pytest.mark.parametrize("state", ["hidden", "detached", "disabled", "stable"])
def test_agent_wait_ineligible_states(setup, state):
    resolver = importlib.import_module("wintestkit.engine.resolve")
    assert resolver.wait_link(
        resolver.Scope(SimpleNamespace()), Locator(automation_id="id"), state
    ) == (False, None)


def test_agent_wait_ineligible_filters_and_item(setup):
    resolver = importlib.import_module("wintestkit.engine.resolve")
    scope = resolver.Scope(SimpleNamespace())
    assert resolver.wait_link(scope, Locator(name=re.compile("(?<=na)me")), "visible") == (
        False,
        None,
    )
    assert resolver.wait_link(scope, Locator(where=(("HelpText", "x"),)), "visible") == (
        False,
        None,
    )
    assert resolver.wait_link(
        scope, Locator(automation_id="id", item=ItemSelector("row", 0)), "visible"
    ) == (
        False,
        None,
    )


def test_agent_wait_chunks_until_satisfied(setup, monkeypatch):
    from wintestkit.engine import waits

    resolver = importlib.import_module("wintestkit.engine.resolve")
    _, client, window = setup
    client.session.features.append("waits")
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(resolver, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(waits, "_clock", lambda: clock.now)
    monkeypatch.setattr(waits, "instant_deadline", lambda: clock.now)
    monkeypatch.setattr(waits, "_sleep", lambda seconds: setattr(clock, "now", clock.now + seconds))
    chunks = []

    def wait(condition, *, timeout_ms, deadline):
        chunks.append(timeout_ms)
        clock.now += timeout_ms / 1000
        return SimpleNamespace(satisfied=len(chunks) == 3, handle=ref("child"))

    client.wait_until = wait
    monkeypatch.setattr(waits, "element_state_ok", lambda element, state: len(chunks) == 3)
    scope = resolver.Scope(SimpleNamespace(), window=SimpleNamespace())
    locator = Locator(automation_id="id")
    result = waits.wait_for_state(
        lambda: resolver.wait_link(scope, locator, "enabled")[1], "enabled", 6, "enabled"
    )
    assert isinstance(result, WpfElement)
    assert chunks[:2] == [2000, 2000]
    assert all(1 <= chunk <= 2000 for chunk in chunks)


@pytest.mark.parametrize(
    "error",
    [
        InspectorDeadlineError("request timeout", code="timeout"),
        InspectorDeadlineError("busy", code="limitExceeded", busy=True),
        InspectorLimitError("candidate cap", code="limitExceeded"),
    ],
)
def test_agent_wait_preserves_non_chunk_failures(setup, monkeypatch, error):
    resolver = importlib.import_module("wintestkit.engine.resolve")
    _, client, window = setup
    client.session.features.append("waits")
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)

    def fail(*args, **kwargs):
        raise error

    client.wait_until = fail
    scope = resolver.Scope(SimpleNamespace(), window=SimpleNamespace())
    with query_budget(time.monotonic() + 5), pytest.raises(type(error)) as raised:
        resolver.wait_link(scope, Locator(automation_id="id"), "attached")
    assert raised.value is error


@pytest.mark.parametrize("reason", ["queueWait", "workTimeout", "earlierWorkRunning"])
def test_route_preserves_busy_reason_and_hint(monkeypatch, reason):
    error = InspectorDeadlineError("busy.", code="dispatcherUnavailable", busy=True)
    error.details = {"reason": reason, "runningForMs": 123, "ranMs": 456}
    error.method = "act.toggle"

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(wpf_resolve.runtime, "managed_client_for", fail)
    window = SimpleNamespace(framework_id="WPF", process_id=1)
    monkeypatch.setattr(wpf_resolve, "root_handle", lambda window: 1)
    with pytest.raises(InspectorDeadlineError) as caught:
        wpf_resolve.route(window, force=True)
    assert caught.value is not error and caught.value.busy
    assert "busy.." not in str(caught.value)
    assert caught.value.details["reason"] == reason
    assert "set backend: uia" not in str(caught.value)
    if reason == "earlierWorkRunning":
        assert "dialog" in str(caught.value)


def test_route_wraps_without_mutating_original_error(setup, monkeypatch):
    _, _, window = setup
    original = InspectorDeadlineError("expired", code="timeout", busy=True)
    original.details = {"reason": "clientDeadline"}
    original.method = "attach"

    def fail(*args, **kwargs):
        raise original

    monkeypatch.setattr(wpf_resolve.runtime, "managed_client_for", fail)
    errors = []
    for _ in range(2):
        with pytest.raises(InspectorDeadlineError) as caught:
            wpf_resolve.route(window)
        errors.append(caught.value)
    assert errors[0] is not errors[1] and str(errors[0]) == str(errors[1])
    assert original.details == {"reason": "clientDeadline"}
    assert errors[0].busy and errors[0].details["reason"] == "clientDeadline"
    assert "WPF backend unavailable" in errors[0].details["technical"]
    assert str(errors[0]) == str(original)
    assert errors[0].method == original.method and errors[0].__cause__ is original


def test_unreadable_candidates_are_reported_when_nothing_matches(setup, monkeypatch):
    """A search skips candidates it cannot read; the not-found message says how many it skipped."""
    from wintestkit.inspector.models import QueryUnreadable

    _, client, window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    root = wpf_resolve.route(window)
    window.info = lambda: SimpleNamespace(short=lambda: "window")
    monkeypatch.setattr(resolver, "resolve_window", lambda *args: window)
    monkeypatch.setattr(resolver, "route", lambda window: root)
    monkeypatch.setattr(
        resolver,
        "diagnose_not_found",
        lambda *args, **kwargs: resolver.Diagnostic(
            "not_found", "No element matches x", "x", "window", 0
        ),
    )
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: []))
    client.matches = ()
    unreadable = QueryUnreadable(3, (("exception", 2), ("notReadable", 1)))
    monkeypatch.setattr(
        client,
        "query_find_all",
        lambda locator, *, timeout_ms, deadline: SimpleNamespace(
            matches=(), complete=True, unreadable=unreadable
        ),
    )
    with pytest.raises(ElementNotFoundError) as raised:
        resolver.resolve(scope, Locator(automation_id="missing"))
    assert raised.value.diagnostic.message == (
        "No element matches x; 3 candidates could not be read (exception: 2, notReadable: 1)"
    )
    with pytest.raises(ElementNotFoundError, match="3 candidates could not be read"):
        resolver.resolve(scope, Locator(where=(("clr:Name", "missing"),), index=0))
    # Without unreadable candidates the message is unchanged.
    monkeypatch.setattr(
        client,
        "query_find_all",
        lambda locator, *, timeout_ms, deadline: SimpleNamespace(
            matches=(), complete=True, unreadable=None
        ),
    )
    with pytest.raises(ElementNotFoundError) as raised:
        resolver.resolve(scope, Locator(automation_id="missing"))
    assert raised.value.diagnostic.message == "No element matches x"


def test_unreadable_counts_merge_across_searches():
    from wintestkit.inspector.models import QueryUnreadable

    merged = wpf_resolve.merge_unreadable(
        [
            QueryUnreadable(2, (("exception", 2),)),
            None,
            QueryUnreadable(2, (("exception", 1), ("redacted", 1))),
        ]
    )
    assert merged == QueryUnreadable(4, (("exception", 3), ("redacted", 1)))
    assert wpf_resolve.merge_unreadable([None, None]) is None
    assert QueryUnreadable(1, (("redacted", 1),)).describe() == (
        "1 candidate could not be read (redacted: 1)"
    )


def test_grid_helper_roots_are_searched_through_their_wpf_object_for_managed_keys(
    setup, monkeypatch
):
    """A row or cell comes from UI Automation; a managed ``where`` needs its WPF object."""
    _, client, _window = setup
    resolver = importlib.import_module("wintestkit.engine.resolve")
    row = SimpleNamespace(framework_id="WPF", process_id=42, control_type="DataItem")
    mapped = WpfElement(client, ref("row"), 42)
    mapped_for: list[object] = []
    monkeypatch.setattr(
        resolver, "to_managed", lambda element: mapped_for.append(element) or mapped
    )
    monkeypatch.setattr(
        resolver,
        "wpf_query",
        lambda root, link, **kwargs: [root] if root is mapped else pytest.fail("UIA query"),
    )
    scope = resolver.Scope(SimpleNamespace(top_level_windows=lambda: []))
    managed = Locator(where=(("clr:DataContext.Label", "x"),))
    assert resolver._match_link(scope, row, managed, managed, False) == [mapped]
    assert mapped_for == [row]
    # Links without managed keys keep the UI Automation search of their UIA root.
    plain = Locator(name="plain")
    monkeypatch.setattr(resolver, "query_all", lambda root, link: ["uia"])
    assert resolver._match_link(scope, row, plain, plain, False) == ["uia"]
    assert mapped_for == [row]
    # So does a row of a window that is not WPF.
    other = SimpleNamespace(framework_id="Win32", process_id=42)
    assert resolver._match_link(scope, other, managed, managed, False) == ["uia"]


def test_missing_member_diagnostics_and_round_trip():
    from wintestkit.engine.diagnose import Diagnostic
    from wintestkit.inspector.models import QueryFindAllResult, QueryUnreadable

    result = QueryFindAllResult.from_json(
        {
            "matches": [],
            "count": 0,
            "complete": True,
            "unreadable": {"count": 3, "checked": 3, "reasons": {"memberMissing": 3}},
        }
    )
    assert result.to_json()["unreadable"]["reasons"] == {"memberMissing": 3}
    diagnostic = Diagnostic("not_found", "No match", "*[clr:DataContext.Caption=x]", "window", 0)
    assert wpf_resolve.with_unreadable(diagnostic, result.unreadable).message == (
        "No match; 3 of 3 candidates have no member DataContext.Caption"
    )
    generic = Diagnostic("not_found", "No match", "*", "window", 0)
    assert wpf_resolve.with_unreadable(generic, result.unreadable).message == (
        "No match; 3 of 3 candidates have no such member"
    )
    multiple = Diagnostic("not_found", "No match", "*[clr:First=x,field:Second=y]", "window", 0)
    assert wpf_resolve.with_unreadable(multiple, result.unreadable).message == (
        "No match; 3 of 3 candidates have no such member"
    )
    mixed = QueryUnreadable(2, (("exception", 1), ("memberMissing", 1)))
    assert wpf_resolve.with_unreadable(diagnostic, mixed).message == (
        "No match; 1 candidate has no member DataContext.Caption; "
        "1 candidate could not be read (exception: 1)"
    )
