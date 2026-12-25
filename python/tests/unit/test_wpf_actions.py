import re
from types import SimpleNamespace

import pytest

from wintestkit.backends import WpfElement
from wintestkit.engine import actions
from wintestkit.errors import ActionError, InspectorError, UIAError
from wintestkit.inspector.models import ObjectRef, TypeInfo


class Client:
    def __init__(self):
        self.calls = []
        self.values = {
            "FullName": "T",
            "supported_patterns": "",
            "is_password": False,
            "toggle_state": "Off",
            "is_selected": True,
            "expand_state": "Collapsed",
            "is_read_only": False,
            "value": "before",
            "document_text": "document",
        }
        self.error = None

    def read(self, object_id, generation, paths, *, deadline):
        return tuple(
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=self.values[p[0].name]))
            for p in paths
        ), "read"

    def release(self, *args, **kwargs):
        pass

    def __getattr__(self, name):
        if name.startswith("act_"):

            def action(ref, *args, **kwargs):
                if self.error:
                    raise self.error
                self.calls.append((name, *args))
                if name == "act_toggle":
                    self.values["toggle_state"] = (
                        "On" if self.values["toggle_state"] == "Off" else "Off"
                    )

            return action
        raise AttributeError(name)


@pytest.fixture
def target(monkeypatch):
    client = Client()
    ref = ObjectRef("s", "o", 1, TypeInfo("T", "T", "A", "T, A", ()), "d")
    el = WpfElement(client, ref, 42)

    def no_uia():
        raise UIAError("no UIA mapping")

    monkeypatch.setattr(el, "as_uia", no_uia)
    return client, el


@pytest.mark.parametrize(
    ("pattern", "state", "expected", "verb"),
    [
        ("Invoke,Toggle", "Collapsed", "invoke", "act_invoke"),
        ("Toggle", "Collapsed", "toggle", "act_toggle"),
        ("SelectionItem", "Collapsed", "select", "act_select"),
        ("ExpandCollapse", "Collapsed", "expand_collapse", "act_expand"),
        ("ExpandCollapse", "Expanded", "expand_collapse", "act_collapse"),
    ],
)
def test_click_pattern_order(target, pattern, state, expected, verb):
    client, el = target
    client.values.update(supported_patterns=pattern, expand_state=state)
    assert actions.click(el) == expected
    assert client.calls == [(verb,)]


def test_grid_pattern_validation_uses_agent(target):
    from wintestkit.uia import patterns

    client, el = target
    client.values["supported_patterns"] = "Grid,Selection"
    assert patterns.has_pattern(el, "Grid")


def test_states_and_actions(target):
    client, el = target
    actions.set_checked(el, True)
    assert actions.is_checked(el)
    actions.toggle(el)
    assert not actions.is_checked(el)
    actions.select_self(el)
    assert actions.is_selected(el)
    actions.expand(el)
    actions.collapse(el)
    assert [call[0] for call in client.calls] == [
        "act_toggle",
        "act_toggle",
        "act_select",
        "act_expand",
        "act_collapse",
    ]


def test_value_and_document_reads(target, monkeypatch):
    client, el = target
    client.values["supported_patterns"] = "Value,Text"
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(
        actions, "_wpf_keyboard_target", lambda el: SimpleNamespace(ref=el.ref, is_password=False)
    )
    assert actions.type_text(el, "new", clear=False) == "value"
    actions.clear(el)
    assert client.calls == [("act_set_value", "beforenew"), ("act_set_value", "")]
    assert actions.get_text(el) == "before"
    assert actions.get_value(el) == "before"
    client.values["supported_patterns"] = "Text"
    assert actions.get_text(el) == "document"


@pytest.mark.parametrize("status", ["unavailable", "redacted"])
def test_password_classification_unavailable_fails_closed(target, monkeypatch, status):
    client, el = target
    monkeypatch.setattr(
        client,
        "read",
        lambda *args, **kwargs: ([SimpleNamespace(value=SimpleNamespace(status=status))], "read"),
    )
    assert actions.is_password(el) is True


def test_password_classifier_caches_per_wpf_identity(target, monkeypatch):
    client, el = target
    classifier = actions.PasswordClassifier()
    assert classifier.is_password(el) is False
    monkeypatch.setattr(client, "read", lambda *args, **kwargs: pytest.fail("unexpected reread"))
    other_wrapper = WpfElement(client, el.ref, 42)
    assert classifier.is_password(other_wrapper) is False


def test_password_uses_keys_without_sending_value(target, monkeypatch, caplog):
    client, el = target
    client.values.update(supported_patterns="Value", is_password=True)
    keys = []
    monkeypatch.setattr(actions, "focus", lambda el: keys.append("focus"))
    monkeypatch.setattr(
        actions, "_wpf_keyboard_target", lambda el: SimpleNamespace(ref=el.ref, is_password=True)
    )
    monkeypatch.setattr(actions.input, "press", lambda text: keys.append(text))
    monkeypatch.setattr(actions.input, "type_text", lambda text: keys.append("typed"))
    assert actions.type_text(el, "private") == "keys"
    assert keys == ["focus", "Ctrl+A Delete", "typed"]
    assert client.calls == []
    assert "private" not in caplog.text


def test_selection_names_are_individual_reads(target):
    client, el = target
    client.values.update(supported_patterns="Selection", selection_count=2, control_type="List")
    client.values["selection_name_0"] = "a,b"
    client.values["selection_name_1"] = "c\nd"
    assert actions.selected_items(el) == ["a,b", "c\nd"]


def test_selected_grid_rows_are_checked_by_their_cells(target, monkeypatch):
    client, el = target
    # The object tree names the row after its data object, such as a record or an anonymous type.
    client.values.update(
        supported_patterns="Selection", selection_count=1, selection_name_0="{ Name = First }"
    )
    client.values["control_type"] = "DataGrid"

    def chosen(name):
        return actions.Counter([actions._Entry(name, name)])

    peer = SimpleNamespace(control_type="DataGrid", name="grid")
    row = SimpleNamespace(element=SimpleNamespace(runtime_id="1"), text="First One")
    monkeypatch.setattr(actions, "uia_of", lambda element: peer)
    monkeypatch.setattr(actions.patterns, "grid_size", lambda element: (1, 2))
    monkeypatch.setattr(actions, "grid_data_rows", lambda element: [row])
    monkeypatch.setattr(actions, "_grid_selection", lambda element, rows: {"1": [row.element]})
    actions._verify_selection(el, chosen("First One"), 0)
    with pytest.raises(ActionError, match="selected \\['First One'\\], expected \\['Other'\\]"):
        actions._verify_selection(el, chosen("Other"), 0)
    client.values.update(control_type="List", selection_name_0="Red")
    actions._verify_selection(el, chosen("Red"), 0)


@pytest.mark.parametrize("code", ["timeout", "objectStale"])
@pytest.mark.parametrize("read", [False, True])
def test_action_errors_map_consistently(target, code, read):
    client, el = target
    error = InspectorError("failure", code=code)
    if read:

        def fail(*args, **kwargs):
            raise error

        client.read = fail
    else:
        client.error = error
    with pytest.raises(UIAError) as exc:
        actions.is_checked(el) if read else actions.toggle(el)
    assert exc.value.element_gone == (code == "objectStale")
    assert str(exc.value) == (
        "The element is no longer available. Find it again and retry."
        if code == "objectStale"
        else "The application didn't respond in time. It may be busy. Wait a moment and try again."
    )


def test_deadline_propagates_in_polling_budget(target):
    from wintestkit.engine.managed import query_budget
    from wintestkit.errors import InspectorDeadlineError

    client, el = target
    error = InspectorDeadlineError("deadline", code="limitExceeded")
    client.error = error
    with query_budget(), pytest.raises(InspectorDeadlineError) as exc:
        actions.toggle(el)
    assert exc.value is error


@pytest.mark.parametrize("budgeted", [False, True])
@pytest.mark.parametrize("fail_on_check", [1, 2])
def test_ensure_visible_translates_state_deadlines(target, monkeypatch, budgeted, fail_on_check):
    from contextlib import nullcontext

    from wintestkit.engine.managed import query_budget
    from wintestkit.errors import InspectorDeadlineError

    _client, el = target
    error = InspectorDeadlineError("deadline", code="timeout")
    checks = 0

    def state():
        nonlocal checks
        checks += 1
        if checks == fail_on_check:
            raise error
        return SimpleNamespace(is_offscreen=True)

    monkeypatch.setattr(el, "as_live", state)
    context = query_budget() if budgeted else nullcontext()
    with context, pytest.raises(InspectorDeadlineError if budgeted else UIAError) as raised:
        actions.ensure_visible(el)
    if budgeted:
        assert raised.value is error
    else:
        assert str(raised.value) == str(error)
        assert "checking visibility" not in str(raised.value)


def test_agent_errors_are_not_retried_via_uia(target, monkeypatch):
    client, el = target
    monkeypatch.setattr(actions, "_short", lambda el: "target")
    client.error = InspectorError("unsupported", code="actionUnsupported")
    with pytest.raises(ActionError, match="Toggle pattern is unavailable"):
        actions.toggle(el)
    client.error = InspectorError("stale", code="objectStale")
    with pytest.raises(UIAError) as exc:
        actions.toggle(el)
    assert exc.value.element_gone


@pytest.fixture
def mouse(target, monkeypatch):
    from wintestkit.inspector.models import Dpi, ElementState, Point, Rect

    client, el = target
    state = ElementState(
        el.ref,
        123,
        Rect(10, 20, 100, 40),
        Dpi(96, 96),
        True,
        False,
        False,
        True,
        False,
        True,
        (),
        click_point=Point(60, 40),
    )
    client.state_get = lambda *args, **kwargs: state
    monkeypatch.setattr(actions, "_short", lambda el: "target")
    monkeypatch.setattr(actions.time, "sleep", lambda _: None)
    monkeypatch.setattr(actions.win32, "bring_to_foreground", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 42)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: 123)
    monkeypatch.setattr(actions.win32, "WindowFromPoint", lambda point: 123)
    monkeypatch.setattr(actions.win32, "root_window", lambda hwnd: hwnd)
    events = []
    monkeypatch.setattr(actions.input, "click", lambda x, y, **kw: events.append((x, y, kw)))
    monkeypatch.setattr(actions.input, "move_mouse", lambda x, y: events.append((x, y)))
    return client, el, state, events


@pytest.mark.parametrize(
    "case", ["owner", "popup", "foreign", "activate", "denied", "hit", "popup_on_activate"]
)
def test_popup_mouse_safety(mouse, monkeypatch, case):
    _client, el, _state, events = mouse
    foreground = [200 if case != "popup" else 123]
    if case in ("activate", "denied", "popup_on_activate"):
        foreground[0] = 300
    activated = []

    def activate(hwnd):
        activated.append(hwnd)
        if case == "denied":
            return False
        if case == "popup_on_activate":
            foreground[0] = 123
            return False
        foreground[0] = hwnd
        return True

    monkeypatch.setattr(actions.win32, "window_owner", lambda hwnd: 200 if hwnd == 123 else 0)
    monkeypatch.setattr(
        actions.win32, "window_pid", lambda hwnd: 999 if case == "foreign" and hwnd == 123 else 42
    )
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: foreground[0])
    monkeypatch.setattr(actions.win32, "bring_to_foreground", activate)
    monkeypatch.setattr(actions.win32, "root_window", lambda hwnd: 300 if case == "hit" else 123)
    if case in ("foreign", "denied", "hit"):
        with pytest.raises(
            ActionError, match=r"target window|another window|A window|An untitled window"
        ):
            actions._wpf_mouse_click(el)
        assert events == []
    else:
        actions._wpf_mouse_click(el)
        assert len(events) == 1
    assert activated == ([200] if case in ("activate", "denied", "popup_on_activate") else [])


def test_mouse_entry_points_and_pattern_fallback(mouse):
    _client, el, state, events = mouse
    assert actions.click(el, mode="mouse") == "mouse"
    assert actions.click(el, button="right") == "mouse"
    assert actions.click(el) == "mouse"
    actions.double_click(el)
    actions.right_click(el)
    actions.hover(el)
    assert events == [
        (60, 40, {"button": "left", "count": 1}),
        (60, 40, {"button": "right", "count": 1}),
        (60, 40, {"button": "left", "count": 1}),
        (60, 40, {"button": "left", "count": 2}),
        (60, 40, {"button": "right", "count": 1}),
        (60, 40),
    ]
    assert state.uia_runtime_id is None


@pytest.mark.parametrize("field", ["visible", "offscreen", "click_point", "bounds"])
def test_mouse_rejects_unsafe_state(mouse, field):
    from dataclasses import replace

    client, el, state, events = mouse
    value = {"visible": False, "offscreen": True, "click_point": None, "bounds": None}[field]
    client.state_get = lambda *a, **k: replace(state, **{field: value})
    with pytest.raises(ActionError):
        actions.click(el, mode="mouse")
    assert not events


def test_mouse_part_and_missing_part(mouse):
    from dataclasses import replace

    from wintestkit.inspector.models import PartGeometry, Rect

    client, el, state, events = mouse
    state = replace(state, parts=(PartGeometry("toggle", "expanderToggle", Rect(20, 25, 20, 10)),))
    client.state_get = lambda *a, **k: state
    actions._wpf_mouse_click(el, role="expanderToggle")
    assert events[0][:2] == (30, 30)
    with pytest.raises(ActionError):
        actions._wpf_mouse_click(el, role="comboDropDown")


def test_mouse_rejects_foreground_change(mouse, monkeypatch):
    _client, el, _state, events = mouse
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: 999)
    with pytest.raises(ActionError, match=r"focus|A window|An untitled window"):
        actions.click(el, mode="mouse")
    assert not events


def test_mouse_rejects_unstable_bounds(mouse, monkeypatch):
    from dataclasses import replace

    from wintestkit.inspector.models import Rect

    client, el, state, events = mouse
    states = iter([state, state, state, replace(state, bounds=Rect(11, 20, 100, 40))])
    client.state_get = lambda *a, **k: next(states)

    def fail_wait(fn, *a, **k):
        assert fn() is None
        raise actions.waits.WaitTimeoutError("unstable")

    monkeypatch.setattr(actions.waits, "wait_until", fail_wait)
    with pytest.raises(ActionError, match="unstable"):
        actions.click(el, mode="mouse")
    assert not events


@pytest.mark.parametrize("keys,password", [(True, False), (False, True)])
def test_keyboard_entry_and_clear(target, monkeypatch, keys, password):
    client, el = target
    client.values.update(supported_patterns="Value", is_password=password)
    events = []
    monkeypatch.setattr(actions, "focus", lambda el: events.append("focus"))
    monkeypatch.setattr(
        actions,
        "_wpf_keyboard_target",
        lambda el: (events.append("guard"), SimpleNamespace(ref=el.ref, is_password=password))[1],
    )
    monkeypatch.setattr(WpfElement, "as_uia", lambda el: (_ for _ in ()).throw(UIAError("no peer")))
    monkeypatch.setattr(actions.input, "press", lambda key: events.append(key))
    monkeypatch.setattr(actions.input, "type_text", lambda value: events.append(value))
    assert actions.type_text(el, "hello", clear=False, keys=keys) == "keys"
    assert events == ["focus", "guard", "guard", "Ctrl+End", "hello"]
    events.clear()
    if password:
        actions.clear(el)
        assert events == ["focus", "guard", "Ctrl+A Delete"]
    actions.press(el, "Enter")
    assert events[-3:] == ["focus", "guard", "Enter"]


def test_a_read_only_control_is_refused_instead_of_sent_keys(target, monkeypatch):
    client, el = target
    client.values.update(supported_patterns="Value", is_read_only=True)
    events = []
    monkeypatch.setattr(actions, "_short", lambda el: "Order number")
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(
        actions,
        "_wpf_keyboard_target",
        lambda el: SimpleNamespace(ref=el.ref, is_password=False),
    )
    monkeypatch.setattr(actions.input, "press", lambda key: events.append(key))
    monkeypatch.setattr(actions.input, "type_text", lambda value: events.append(value))
    with pytest.raises(ActionError, match=r"Couldn't type into Order number .* read-only") as error:
        actions.type_text(el, "hello")
    assert "keys=True" in str(error.value)
    with pytest.raises(ActionError, match=r"Couldn't clear Order number .* read-only") as error:
        actions.clear(el)
    assert "keys=True" not in str(error.value)  # clear has no such argument
    assert not events
    assert actions.type_text(el, "hello", keys=True) == "keys"  # the test's own decision
    assert events == ["Ctrl+A Delete", "hello"]


def test_a_read_only_part_that_has_the_focus_is_refused(target, monkeypatch):
    _client, el = target
    part = ObjectRef("s", "part", 1, TypeInfo("T", "T", "A", "T, A", ()), "d")
    monkeypatch.setattr(actions, "_short", lambda el: "Order number")
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(
        actions, "_wpf_keyboard_target", lambda el: SimpleNamespace(ref=part, is_password=False)
    )
    monkeypatch.setattr(WpfElement, "as_uia", lambda self: object())
    monkeypatch.setattr(actions.patterns, "has_pattern", lambda el, name: name == "Value")
    monkeypatch.setattr(actions.patterns, "is_read_only", lambda el: True)
    with pytest.raises(ActionError, match="read-only"):
        actions.type_text(el, "hello")


def test_checked_does_not_converge(target, monkeypatch):
    _client, el = target
    monkeypatch.setattr(actions, "_short", lambda el: "target")
    monkeypatch.setattr(actions, "_wpf_act", lambda *args: None)
    with pytest.raises(ActionError, match="change target to On"):
        actions.set_checked(el, True)


def test_get_text_name_and_password(target, monkeypatch):
    client, el = target
    monkeypatch.setattr(type(el), "name", property(lambda self: "label"))
    client.values.update(supported_patterns="Value,Text", is_password=True)
    assert actions.get_text(el) == "label"
    client.values.update(supported_patterns="", is_password=False)
    assert actions.get_text(el) == "label"


@pytest.mark.parametrize(
    "patterns,verb", [("ScrollItem", "act_scroll_into_view"), ("", "act_bring_into_view")]
)
def test_ensure_visible_uses_agent(target, monkeypatch, patterns, verb):
    client, el = target
    client.values["supported_patterns"] = patterns
    states = iter([True, False])
    monkeypatch.setattr(el, "as_live", lambda: SimpleNamespace(is_offscreen=next(states)))
    actions.ensure_visible(el)
    assert client.calls == [(verb,)]


@pytest.mark.parametrize(
    ("control_type", "role"),
    [("ComboBox", "comboDropDown"), ("TreeItem", "treeItemExpander"), ("Group", "expanderToggle")],
)
def test_expand_collapse_mouse_uses_part(target, monkeypatch, control_type, role):
    client, el = target
    monkeypatch.setattr(type(el), "control_type", property(lambda self: control_type))
    calls = []
    monkeypatch.setattr(actions, "_wpf_mouse_click", lambda el, **kw: calls.append(kw["role"]))
    actions.expand(el, mode="mouse")
    client.values["expand_state"] = "Expanded"
    actions.collapse(el, mode="mouse")
    assert calls == [role, role]


def test_mouse_uses_agent_point_for_clipped_element(mouse):
    from dataclasses import replace

    from wintestkit.inspector.models import Point

    client, el, state, events = mouse
    client.state_get = lambda *args, **kwargs: replace(
        state, clipped=True, click_point=Point(25, 35)
    )
    actions.click(el, mode="mouse")
    assert events[0][:2] == (25, 35)


@pytest.mark.parametrize(("offset", "sent"), [((5, 30), True), ((5, 5), False)])
def test_a_position_in_the_clipped_part_is_refused(mouse, offset, sent):
    from dataclasses import replace

    from wintestkit.inspector.models import Rect

    client, el, state, events = mouse
    client.state_get = lambda *args, **kwargs: replace(
        state, clipped=True, visible_bounds=Rect(10, 40, 100, 20)
    )
    if sent:
        actions.click(el, mode="mouse", offset=offset)
        assert events[0][:2] == (15, 50)
        return
    with pytest.raises(ActionError, match="that part of it is out of view"):
        actions.click(el, mode="mouse", offset=offset)
    assert events == []


def test_mouse_scrolls_offscreen_before_click(mouse):
    from dataclasses import replace

    client, el, state, events = mouse
    from itertools import chain, repeat

    states = chain([replace(state, offscreen=True)], repeat(state))
    client.state_get = lambda *args, **kwargs: next(states)
    actions.click(el, mode="mouse")
    assert client.calls == [("act_bring_into_view",)]
    assert events[0][:2] == (60, 40)


@pytest.mark.parametrize("bounds", [None, (0, 0, 0, 0)])
def test_grid_without_row_header_does_not_wait_for_one(mouse, monkeypatch, bounds):
    from dataclasses import replace

    from wintestkit.inspector.models import PartGeometry, Rect

    client, el, state, events = mouse
    part = PartGeometry("header", "gridRowHeader", Rect(*bounds) if bounds else None)
    client.state_get = lambda *args, **kwargs: replace(state, parts=(part,))
    monkeypatch.setattr(actions, "_short", lambda el: "row")
    monkeypatch.setattr(actions, "_await_reveal", lambda *args: pytest.fail("waited for header"))
    with actions.revealing(actions.time.monotonic() + 5), pytest.raises(ActionError):
        actions._wpf_mouse_target(el, "gridRowHeader")
    assert not events


def _hidden(state):
    """The state of a drop-down entry while its popup slides open: clipped away entirely."""
    from dataclasses import replace

    return replace(state, visible=False, offscreen=True, clipped=True, click_point=None)


def test_mouse_fails_at_once_on_a_hidden_element_without_a_reveal_deadline(mouse):
    client, el, state, events = mouse
    reads = []

    def read(*args, **kwargs):
        reads.append(1)
        return _hidden(state)

    client.state_get = read
    with pytest.raises(ActionError, match=r"no visible area\. Wait with expect\(\.\.\.\)"):
        actions.click(el, mode="mouse")
    assert not events
    assert len(reads) == 2  # before and after the one scroll attempt
    assert client.calls == [("act_bring_into_view",)]


def test_mouse_waits_for_a_hidden_element_to_be_revealed(mouse, monkeypatch):
    from itertools import chain, repeat

    client, el, state, events = mouse
    monkeypatch.setattr(actions.waits, "_sleep", lambda _: None)
    states = chain(repeat(_hidden(state), 4), repeat(state))
    client.state_get = lambda *args, **kwargs: next(states)
    with actions.revealing(actions.time.monotonic() + 5):
        actions.click(el, mode="mouse")
    assert client.calls == [("act_bring_into_view",)]  # scrolled once, never repeated
    assert events == [(60, 40, {"button": "left", "count": 1})]  # clicked once


def test_mouse_reveal_wait_ends_at_the_deadline(mouse, monkeypatch):
    client, el, state, events = mouse
    monkeypatch.setattr(actions.waits, "_sleep", lambda _: None)
    client.state_get = lambda *args, **kwargs: _hidden(state)
    with (
        pytest.raises(ActionError, match=r"stayed hidden for \d+\.\d s") as failure,
        actions.revealing(actions.time.monotonic() + 0.05),
    ):
        actions.click(el, mode="mouse")
    assert "no visible area" in str(failure.value.__cause__)
    assert not events


def test_mouse_reveal_wait_lets_a_vanished_element_propagate(mouse, monkeypatch):
    client, el, state, events = mouse
    monkeypatch.setattr(actions.waits, "_sleep", lambda _: None)
    reads = iter([_hidden(state), _hidden(state)])

    def read(*args, **kwargs):
        try:
            return next(reads)
        except StopIteration:
            raise InspectorError("stale", code="objectStale") from None

    client.state_get = read
    with pytest.raises(UIAError) as failure, actions.revealing(actions.time.monotonic() + 5):
        actions.click(el, mode="mouse")
    assert failure.value.element_gone  # perform finds it again instead of waiting it out
    assert not events


@pytest.mark.parametrize("failure", ["owner", "point_window", "point_owner"])
def test_mouse_rejects_foreign_window(mouse, monkeypatch, failure):
    _client, el, _state, events = mouse
    if failure == "owner":
        monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 99)
    elif failure == "point_window":
        monkeypatch.setattr(actions.win32, "root_window", lambda hwnd: 999)
    else:
        monkeypatch.setattr(actions.win32, "WindowFromPoint", lambda point: 124)
        monkeypatch.setattr(actions.win32, "root_window", lambda hwnd: 123)
        monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 99 if hwnd == 124 else 42)
    with pytest.raises(
        ActionError, match=r"target window|another window|A window|An untitled window"
    ):
        actions.click(el, mode="mouse")
    assert not events


def test_mouse_rejects_unstable_click_point(mouse, monkeypatch):
    from dataclasses import replace
    from itertools import chain, repeat

    from wintestkit.inspector.models import Point

    client, el, state, events = mouse
    changed = replace(state, click_point=Point(61, 40))
    states = chain([state, state, state, changed], repeat(changed))
    client.state_get = lambda *args, **kwargs: next(states)

    def fail_wait(fn, *args, **kwargs):
        assert fn() is None
        raise actions.waits.WaitTimeoutError("unstable")

    monkeypatch.setattr(actions.waits, "wait_until", fail_wait)
    with pytest.raises(ActionError, match="unstable"):
        actions.click(el, mode="mouse")
    assert not events


@pytest.fixture
def timed(monkeypatch):
    """A clock that only the waits and the application's answers move on.

    Its ``limit`` stands in for the inspector client, which keeps 300 ms of a request's deadline
    for the answer: with less time left than that, the request ends in a timeout.
    """
    from wintestkit.errors import InspectorDeadlineError

    now = [1000.0]

    def advance(seconds):
        now[0] += seconds

    def limit(deadline):
        if deadline - now[0] <= 0.3:
            raise InspectorDeadlineError("Inspector request failed: timeout", code="timeout")
        advance(0.004)
        return now[0] - 1000.0

    monkeypatch.setattr(actions.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(actions.time, "sleep", advance)
    monkeypatch.setattr(actions.waits, "_clock", lambda: now[0])
    monkeypatch.setattr(actions.waits, "_sleep", advance)
    return limit


def _moving(state, limit, seconds):
    """Reads of an element that moves down for the first ``seconds``."""
    from dataclasses import replace

    from wintestkit.inspector.models import Point, Rect

    def read(*args, deadline, **kwargs):
        y = round(min(limit(deadline), seconds) * 100)
        return replace(state, bounds=Rect(10, y, 100, 40), click_point=Point(60, y + 20))

    return read


@pytest.mark.parametrize("seconds", [0.3, 0.65, 0.7, 0.8, 0.9])
def test_mouse_clicks_an_element_that_stops_moving_late_in_the_wait(mouse, timed, seconds):
    client, el, state, events = mouse
    client.state_get = _moving(state, timed, seconds)
    actions.click(el, mode="mouse")
    assert events == [(60, round(seconds * 100) + 20, {"button": "left", "count": 1})]


def test_mouse_says_so_when_an_element_never_stops_moving(mouse, timed):
    client, el, state, events = mouse
    client.state_get = _moving(state, timed, 60)
    with pytest.raises(ActionError, match="to stop moving"):
        actions.click(el, mode="mouse")
    assert not events


def test_mouse_reveal_wait_reports_the_hidden_element_when_its_time_runs_out(mouse, timed):
    client, el, state, events = mouse

    def read(*args, deadline, **kwargs):
        timed(deadline)
        return _hidden(state)

    client.state_get = read
    with (
        pytest.raises(ActionError, match=r"stayed hidden for \d+\.\d s"),
        actions.revealing(actions.time.monotonic() + 2),
    ):
        actions.click(el, mode="mouse")
    assert not events


def test_deadline_outside_query_budget_is_honest(target):
    from wintestkit.errors import InspectorDeadlineError

    client, el = target
    client.error = InspectorDeadlineError("deadline", code="limitExceeded")
    with pytest.raises(UIAError, match="There are too many matches to search through") as caught:
        actions.toggle(el)
    assert caught.value.__cause__.details["technical"] == "deadline"


@pytest.fixture
def item_target(target, monkeypatch):
    from wintestkit.inspector.models import RealizeResult

    client, el = target
    client.values.update(
        control_type="List", supported_patterns="Selection,ScrollItem", item_count=2
    )
    client.values.update(item_name_0="Alpha", item_name_1="Beta")
    monkeypatch.setattr(actions, "_short", lambda el: "target")
    monkeypatch.setattr(
        actions, "_wpf_mouse_click", lambda el, **kw: client.calls.append(("click", kw.get("role")))
    )

    monkeypatch.setattr(actions, "_wpf_mouse_target", lambda el, role: (10, 20))
    monkeypatch.setattr(
        actions.input,
        "click",
        lambda *args, **kwargs: client.calls.append(("click", "gridRowHeader")),
    )

    def realize(ref, match, **kwargs):
        client.calls.append(("realize", match))
        if client.error:
            raise client.error
        return RealizeResult("performed", ref)

    client.act_realize_item = realize
    client.state_get = lambda *args, **kwargs: SimpleNamespace(
        visible=True, offscreen=False, click_point=object()
    )

    def action(name):
        def call(ref, **kwargs):
            client.calls.append((name,))
            if name == "act_expand":
                client.values["expand_state"] = "Expanded"
            elif name == "act_collapse":
                client.values["expand_state"] = "Collapsed"

        return call

    client.act_expand = action("act_expand")
    client.act_collapse = action("act_collapse")
    return client, el


@pytest.mark.parametrize(
    ("kind", "mode", "item"),
    [
        # Every kind with every mode, every item type with every mode and every kind with every
        # item type: the kind and mode branches and the item conversion are each covered twice.
        ("List", "pattern", "Alpha"),
        ("List", "mouse", 1),
        ("List", "pattern", re.compile("lPh", re.IGNORECASE)),
        ("ComboBox", "mouse", "Alpha"),
        ("ComboBox", "pattern", 1),
        ("ComboBox", "mouse", re.compile("lPh", re.IGNORECASE)),
        ("DataGrid", "pattern", "Alpha"),
        ("DataGrid", "mouse", 1),
        ("DataGrid", "pattern", re.compile("lPh", re.IGNORECASE)),
    ],
)
def test_wpf_select_items(item_target, monkeypatch, kind, mode, item):
    client, el = item_target
    client.values["control_type"] = kind
    if mode == "mouse" and kind == "ComboBox":

        def expand_mouse(el, *, expanded):
            client.calls.append(("part", "comboDropDown", expanded))
            client.values["expand_state"] = "Expanded" if expanded else "Collapsed"

        monkeypatch.setattr(actions, "_wpf_expand_collapse_mouse", expand_mouse)
    if kind == "DataGrid":
        actions._wpf_select(el, item, mode=mode, combo=False)
    else:
        actions.select(el, item, mode=mode)
    calls = client.calls
    if mode == "mouse":
        assert ("click", "gridRowHeader" if kind == "DataGrid" else None) in calls
    match = next(call[1] for call in calls if call[0] == "realize")
    if isinstance(item, str):
        assert match.kind == "equals" and match.value == item
    elif isinstance(item, int):
        assert match.kind == "index" and match.index == item
    else:
        assert match.kind == "regex" and match.pattern == "lPh" and match.flags == ("ignoreCase",)
    assert [c[0] for c in calls] == (
        (
            ["act_expand"]
            if kind == "ComboBox" and mode == "pattern"
            else ["part"]
            if kind == "ComboBox"
            else []
        )
        + ["realize"]
        + (["act_scroll_into_view", "act_select"] if mode == "pattern" else ["click"])
        + (
            ["act_collapse"]
            if kind == "ComboBox" and mode == "pattern"
            else ["part"]
            if kind == "ComboBox"
            else []
        )
    )


def test_wpf_grid_mouse_falls_back_when_header_unsafe(item_target, monkeypatch):
    client, el = item_target
    client.values["control_type"] = "DataGrid"

    def unsafe(el, role):
        raise actions.ActionError("no safe row header")

    monkeypatch.setattr(actions, "_wpf_mouse_target", unsafe)
    actions._wpf_select(el, "Alpha", mode="mouse", combo=False)
    assert [call[0] for call in client.calls] == ["realize", "act_select"]


def test_wpf_combo_mouse_waits_for_item_geometry(item_target, monkeypatch):
    client, el = item_target
    client.values["control_type"] = "ComboBox"
    states = iter(
        [
            SimpleNamespace(visible=False, offscreen=True, click_point=None),
            SimpleNamespace(visible=True, offscreen=False, click_point=object()),
        ]
    )
    client.state_get = lambda *args, **kwargs: next(states)

    def expand_mouse(el, *, expanded):
        client.values["expand_state"] = "Expanded" if expanded else "Collapsed"

    monkeypatch.setattr(actions, "_wpf_expand_collapse_mouse", expand_mouse)
    actions.select(el, "Alpha", mode="mouse")
    assert ("click", None) in client.calls


def test_wpf_combo_mouse_waits_for_an_item_that_shows_late(item_target, monkeypatch, timed):
    client, el = item_target
    client.values["control_type"] = "ComboBox"

    def read(*args, deadline, **kwargs):
        shown = timed(deadline) >= 0.8
        return SimpleNamespace(
            visible=shown, offscreen=not shown, click_point=object() if shown else None
        )

    client.state_get = read

    def expand_mouse(el, *, expanded):
        client.values["expand_state"] = "Expanded" if expanded else "Collapsed"

    monkeypatch.setattr(actions, "_wpf_expand_collapse_mouse", expand_mouse)
    actions.select(el, "Alpha", mode="mouse")
    assert ("click", None) in client.calls


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_wpf_combo_failure_collapses(item_target, monkeypatch, mode):
    client, el = item_target
    client.values.update(control_type="ComboBox", item_count=7)
    for i in range(7):
        client.values[f"item_name_{i}"] = f"item{i}"
    client.error = InspectorError("missing", code="notFound")
    if mode == "mouse":

        def expand_mouse(el, *, expanded):
            client.calls.append(("part", expanded))
            client.values["expand_state"] = "Expanded" if expanded else "Collapsed"

        monkeypatch.setattr(actions, "_wpf_expand_collapse_mouse", expand_mouse)
    from wintestkit.errors import ElementNotFoundError

    with pytest.raises(ElementNotFoundError) as exc:
        actions.select(el, "missing", mode=mode)
    assert str(exc.value).startswith(
        'No item "missing" in target (available: "item0", "item1", "item2", "item3", "item4")'
    )
    assert client.values["expand_state"] == "Collapsed"
    assert client.calls[-1][0] == ("act_collapse" if mode == "pattern" else "part")


def test_wpf_negative_and_unsupported_regex(item_target):
    import re

    from wintestkit.errors import ElementNotFoundError, InvalidLocatorError

    client, el = item_target
    with pytest.raises(ElementNotFoundError):
        actions.select(el, -1)
    assert not client.calls
    with pytest.raises(InvalidLocatorError, match="with this locator"):
        actions.select(el, re.compile("x", re.ASCII))


def test_wpf_item_name_reads_and_query(item_target, monkeypatch):
    from wintestkit.engine import wpf_resolve

    client, el = item_target
    assert actions.combo_item_names(el) == ["Alpha", "Beta"]
    calls = []

    def query(root, locator):
        calls.append(locator.control_type)
        return [el] if locator.control_type in ("ListItem", "TreeItem") else []

    monkeypatch.setattr(wpf_resolve, "query", query)
    client.values["name"] = "Realized"
    assert actions.listed_item_names(el) == ["Realized", "Realized"]
    assert calls == list(actions._ITEM_TYPES)


def test_wpf_offset_click_uses_bounds_and_modifiers(mouse):
    _, el, _, events = mouse
    assert actions.click(el, mode="pattern", offset=(5, 6), modifiers=(0x11,)) == "mouse"
    assert events == [(15, 26, {"button": "left", "count": 1, "modifiers": (0x11,)})]


def test_wpf_offset_outside_bounds_is_rejected(mouse):
    _, el, _, events = mouse
    with pytest.raises(ActionError, match="outside"):
        actions.middle_click(el, offset=(100, 0))
    assert events == []


def test_wpf_drag_destination_skips_window_activation(mouse, monkeypatch):
    _, el, _, _ = mouse
    activated = []
    monkeypatch.setattr(actions.win32, "bring_to_foreground", lambda hwnd: activated.append(hwnd))
    monkeypatch.setattr(
        actions.win32, "virtual_screen_rect", lambda: actions.win32.Rect(0, 0, 500, 500)
    )
    drags = []
    monkeypatch.setattr(actions.input, "drag", lambda *a, **kw: drags.append((a, kw)))
    assert actions._destination_point(el, (1, 1)) == (11, 21)
    assert activated == []
    actions.drag_to(el, el, target_offset=(0, 0), source_offset=(10, 10))
    assert drags == [((20, 30, 10, 20), {"button": "left", "modifiers": ()})]


def test_delegated_value_and_select_all(target, monkeypatch):
    from types import SimpleNamespace

    from wintestkit.backends.element import WpfElement
    from wintestkit.errors import UIAError
    from wintestkit.inspector.models import ObjectRef, TypeInfo

    _client, el = target
    ref = ObjectRef("s", "part", 1, TypeInfo("T", "T", "A", "T, A", ()), "d")
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(
        actions, "_wpf_keyboard_target", lambda el: SimpleNamespace(ref=ref, is_password=False)
    )
    peer = object()
    monkeypatch.setattr(WpfElement, "as_uia", lambda self: peer)
    monkeypatch.setattr(actions, "_can_set_value", lambda *args: True)
    values = []
    monkeypatch.setattr(actions.patterns, "set_value", lambda el, text: values.append((el, text)))
    assert actions.type_text(el, "abc") == "value"
    assert values == [(peer, "abc")]
    monkeypatch.setattr(
        WpfElement, "as_uia", lambda self: (_ for _ in ()).throw(UIAError("no peer"))
    )
    keys = []
    monkeypatch.setattr(actions.input, "press", lambda text: keys.append(text))
    monkeypatch.setattr(actions.input, "type_text", lambda text: keys.append(text))
    assert actions.type_text(el, "abc") == "keys"
    assert keys == ["Ctrl+A Delete", "abc"]


def test_delegated_password_focus_without_redaction_refuses(target, monkeypatch):
    from types import SimpleNamespace

    from wintestkit.inspector.models import ObjectRef, TypeInfo

    _client, el = target
    ref = ObjectRef("s", "part", 1, TypeInfo("T", "T", "A", "T, A", ()), "d")
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(
        actions, "_wpf_keyboard_target", lambda el: SimpleNamespace(ref=ref, is_password=True)
    )
    sent = []
    monkeypatch.setattr(actions.input, "press", lambda text: sent.append(text))
    monkeypatch.setattr(actions.input, "type_text", lambda text: sent.append(text))
    with pytest.raises(ActionError) as error:
        actions.type_text(el, "hunter2")
    assert error.value.code == "focusPassword"
    assert sent == []


def test_delegated_typing_checks_focus_before_each_input_batch(target, monkeypatch):
    client, el = target
    ref = ObjectRef("s", "part", 1, TypeInfo("T", "T", "A", "T, A", ()), "d")
    events = []
    monkeypatch.setattr(actions, "_wpf_window", lambda *args, **kwargs: None)

    def focused(*args, **kwargs):
        events.append("check")
        return SimpleNamespace(ref=ref, within_scope=True, classified=True, is_password=False)

    monkeypatch.setattr(client, "focused", focused, raising=False)
    monkeypatch.setattr(
        actions.input.win32, "SendInput", lambda count, *args: events.append("send") or count
    )
    assert actions.type_text(el, "5", keys=True) == "keys"
    assert client.calls == [("act_focus",)]
    assert events[:2] == ["check", "check"]
    assert events[2:] == ["check", "send"] * 3


def test_timeout_translation_keeps_technical_request_timeout(monkeypatch):
    from wintestkit.errors import InspectorDeadlineError, UIAError

    monkeypatch.setattr(actions, "in_query_budget", lambda: False)
    error = InspectorDeadlineError("inspector.request_timeout=0.5s", code="timeout")
    with pytest.raises(UIAError) as caught:
        actions._translate_wpf_error(error)
    assert "request_timeout" not in str(caught.value)
    assert "inspector.request_timeout=0.5s" in caught.value.__cause__.details["technical"]


def test_combo_retries_unavailable_read(item_target, monkeypatch):
    from wintestkit.errors import UIAError

    _, el = item_target
    calls = []

    def names(_el):
        calls.append("read")
        if len(calls) == 1:
            error = UIAError("read failed")
            error.read_status = "unavailable"
            raise error
        return ["Item"]

    monkeypatch.setattr(actions, "_wpf_item_names", names)
    monkeypatch.setattr(actions, "_wpf_read", lambda *_args: "Expanded")
    assert actions.combo_item_names(el) == ["Item"]
    assert calls == ["read", "read"]


def test_sensitive_focus_error_keeps_its_code():
    from wintestkit import runtime
    from wintestkit.errors import ActionError

    with pytest.raises(ActionError) as caught, runtime.step("type", "target", "", secret=True):
        raise ActionError("keyboard focus is outside the target", code="focusOutsideTarget")
    assert caught.value.code == "focusOutsideTarget"
    assert str(caught.value) == "keyboard focus is outside the target"


def test_blocking_window_is_named(monkeypatch):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 42)
    monkeypatch.setattr(actions.win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: 200)
    monkeypatch.setattr(actions.win32, "bring_to_foreground", lambda hwnd: False)
    monkeypatch.setattr(actions.win32, "process_image_name", lambda pid: "Orders.exe")
    monkeypatch.setattr(actions.win32, "window_text", lambda hwnd: "Save changes?")
    monkeypatch.setattr(actions.win32, "window_class_name", lambda hwnd: "#32770")
    with pytest.raises(ActionError, match=r"(?s)Save changes.*Orders.exe.*Details:.*#32770"):
        actions._window_guard(100, 42, activate=True)


@pytest.mark.parametrize(
    ("caption", "uia_name", "expected"),
    [
        ("", "Save changes?", 'A window "Save changes?" of Orders.exe'),
        ("", "", "An untitled window (Dialog) of Orders.exe"),
        ("Caption", "UIA title", 'A window "Caption" of Orders.exe'),
    ],
)
def test_blocking_window_title(monkeypatch, caption, uia_name, expected):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 42)
    monkeypatch.setattr(actions.win32, "process_image_name", lambda pid: "Orders.exe")
    monkeypatch.setattr(actions.win32, "window_class_name", lambda hwnd: "Dialog")
    monkeypatch.setattr(actions.win32, "window_text", lambda hwnd: caption)
    calls = []
    monkeypatch.setattr(
        actions.element,
        "from_handle",
        lambda hwnd: calls.append(hwnd) or SimpleNamespace(name=uia_name),
    )

    error = actions._blocking_window(200, 100, 42, "Activation failed")
    assert str(error) == (
        f"{expected} is in front of the control. Close it or handle it in a fixture.\n"
        "Details: Activation failed; window handle 0xc8, class Dialog, process ID 42."
    )
    assert calls == ([] if caption else [200])


def test_blocking_window_uia_failure_is_untitled(monkeypatch):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 42)
    monkeypatch.setattr(actions.win32, "process_image_name", lambda pid: "Orders.exe")
    monkeypatch.setattr(actions.win32, "window_class_name", lambda hwnd: "Dialog")
    monkeypatch.setattr(actions.win32, "window_text", lambda hwnd: "")

    def fail(hwnd):
        raise RuntimeError("UIA unavailable")

    monkeypatch.setattr(actions.element, "from_handle", fail)
    assert str(actions._blocking_window(200, 100, 42, "test")).startswith(
        "An untitled window (Dialog) of Orders.exe"
    )


@pytest.mark.parametrize("blocker_pid", [42, 99])
@pytest.mark.parametrize("path", ["activation", "foreground", "mouse", "activate_window"])
def test_blocking_window_privacy(monkeypatch, blocker_pid, path):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(
        actions.win32, "window_pid", lambda hwnd: 42 if hwnd == 100 else blocker_pid
    )
    monkeypatch.setattr(actions.win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: 200)
    monkeypatch.setattr(actions.win32, "bring_to_foreground", lambda hwnd: False)
    monkeypatch.setattr(
        actions.win32, "process_image_name", lambda pid: "Orders.exe" if pid == 42 else "Other.exe"
    )
    titles = []
    monkeypatch.setattr(
        actions.win32,
        "window_text",
        lambda hwnd: titles.append(hwnd) or ("Orders" if hwnd == 100 else "Private title"),
    )
    monkeypatch.setattr(actions.win32, "window_class_name", lambda hwnd: "Dialog")
    monkeypatch.setattr(actions.win32, "WindowFromPoint", lambda point: 200)
    monkeypatch.setattr(actions.win32, "root_window", lambda hwnd: hwnd)
    monkeypatch.setattr(actions, "_window_target", lambda el: (100, 42))
    with pytest.raises(ActionError) as caught:
        if path == "mouse":
            actions._validate_point(100, 42, 5, 5)
        elif path == "activate_window":
            actions.activate_window(None)
        else:
            actions._window_guard(100, 42, activate=path == "activation")
    message = str(caught.value)
    assert ("Private title" in message) == (blocker_pid == 42)
    assert (200 in titles) == (blocker_pid == 42)  # the title of another program stays unread
    assert ("Orders.exe" if blocker_pid == 42 else "Other.exe") in message
    assert "Dialog" in message and "0xc8" in message and str(blocker_pid) in message


@pytest.mark.parametrize("hwnd", [0, 100, 200])
def test_blocking_window_unavailable_falls_back(monkeypatch, hwnd):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda handle: handle == 100)
    monkeypatch.setattr(actions.win32, "window_pid", lambda handle: 42)
    monkeypatch.setattr(actions.win32, "window_owner", lambda handle: 0)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: hwnd)
    monkeypatch.setattr(actions.win32, "window_text", lambda handle: "")
    monkeypatch.setattr(actions.win32, "bring_to_foreground", lambda handle: False)
    if hwnd == 100:
        assert actions._blocking_window(hwnd, 100, 42, "test") is None
    else:
        with pytest.raises(
            ActionError, match="Windows didn't let WinTestKit bring the window to the front"
        ):
            actions._window_guard(100, 42, activate=True)


@pytest.mark.parametrize("popup", [0, 200])
def test_disabled_window_reports_modal_or_disabled(monkeypatch, popup):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 42)
    monkeypatch.setattr(actions.win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(actions.win32, "IsWindowEnabled", lambda hwnd: hwnd == 200)
    monkeypatch.setattr(actions.win32, "IsWindowVisible", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "GetLastActivePopup", lambda hwnd: popup)
    monkeypatch.setattr(actions.win32, "process_image_name", lambda pid: "Orders.exe")
    monkeypatch.setattr(actions.win32, "window_text", lambda hwnd: "Options")
    monkeypatch.setattr(actions.win32, "window_class_name", lambda hwnd: "Dialog")
    with pytest.raises(ActionError, match="(?s)Options.*Dialog" if popup else "window is disabled"):
        actions._window_guard(100, 42)


def test_enabled_window_guard_unchanged(monkeypatch):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 42)
    monkeypatch.setattr(actions.win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(actions.win32, "IsWindowEnabled", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: 100)
    actions._window_guard(100, 42)


@pytest.fixture(autouse=True)
def _enabled_test_windows(monkeypatch):
    monkeypatch.setattr(actions.win32, "IsWindowEnabled", lambda hwnd: True)


@pytest.mark.parametrize(
    ("popup", "foreground", "windows", "other_pid", "named"),
    [
        (0, 200, [200], False, True),
        (0, 100, [200], False, True),
        (200, 100, [200], False, True),
        (0, 200, [200], True, False),
        (0, 100, [], False, False),
    ],
)
def test_disabled_window_modal_candidates(
    monkeypatch, popup, foreground, windows, other_pid, named
):
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(
        actions.win32, "window_pid", lambda hwnd: 99 if hwnd == 200 and other_pid else 42
    )
    monkeypatch.setattr(
        actions.win32, "window_owner", lambda hwnd: 100 if popup and hwnd == 200 else 0
    )
    monkeypatch.setattr(actions.win32, "IsWindowEnabled", lambda hwnd: hwnd == 200)
    monkeypatch.setattr(actions.win32, "IsWindowVisible", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "GetLastActivePopup", lambda hwnd: popup)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: foreground)
    monkeypatch.setattr(actions.win32, "top_level_windows", lambda pids: windows)
    monkeypatch.setattr(actions.win32, "process_image_name", lambda pid: "Orders.exe")
    monkeypatch.setattr(actions.win32, "window_text", lambda hwnd: "Modal title")
    monkeypatch.setattr(actions.win32, "window_class_name", lambda hwnd: "Dialog")
    with pytest.raises(ActionError) as raised:
        actions._window_guard(100, 42)
    assert ("Modal title" in str(raised.value)) == named
    if not named:
        assert "window is disabled" in str(raised.value)


FRAME, CORE = 100, 101


@pytest.fixture
def store_app(monkeypatch):
    """A Store app (process 42) inside the frame window of ApplicationFrameHost.exe (process 7)."""
    shown = {FRAME: [42]}
    monkeypatch.setattr(actions.win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "IsWindowEnabled", lambda hwnd: True)
    monkeypatch.setattr(actions.win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(actions.win32, "GetForegroundWindow", lambda: FRAME)
    monkeypatch.setattr(actions.win32, "root_window", lambda hwnd: FRAME)
    monkeypatch.setattr(actions.win32, "WindowFromPoint", lambda point: CORE)
    monkeypatch.setattr(actions.win32, "window_pid", lambda hwnd: 7 if hwnd == FRAME else 42)
    monkeypatch.setattr(
        actions.win32,
        "window_class_name",
        lambda hwnd: "ApplicationFrameWindow" if hwnd == FRAME else "Windows.UI.Core.CoreWindow",
    )
    monkeypatch.setattr(
        actions.win32, "_child_window_pids", lambda hwnd, exclude: shown.get(hwnd, [])
    )
    monkeypatch.setattr(
        actions.win32, "process_image_name", lambda pid: {7: "ApplicationFrameHost.exe"}.get(pid)
    )
    return shown


def test_input_reaches_a_store_app_through_its_frame(store_app):
    actions._window_guard(FRAME, 42, activate=True)
    actions._validate_point(FRAME, 42, 10, 10)


def test_the_frame_of_another_store_app_is_refused(store_app):
    store_app[FRAME] = [99]
    with pytest.raises(ActionError, match=r"belongs to ApplicationFrameHost\.exe") as error:
        actions._window_guard(FRAME, 42, activate=True)
    assert "focus" not in str(error.value)


def test_keys_reach_a_store_app(store_app, monkeypatch):
    from wintestkit import keyboard

    app = SimpleNamespace(pids=[42], process_name="Calculator.exe")
    monkeypatch.setattr(keyboard.runtime, "known_apps", lambda: [app])
    keyboard._check_foreground()
    store_app[FRAME] = [99]
    with pytest.raises(ActionError, match="does not belong to Calculator"):
        keyboard._check_foreground()
