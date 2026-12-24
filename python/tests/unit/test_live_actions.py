"""The actions the Spy performs on the selected object; the engine's own actions are recorded."""

import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement, stabilize
from rpc_support import make_server, request

from wintestkit import effects, live_actions
from wintestkit.backends.element import WpfElement
from wintestkit.engine import actions, navigate, widgets
from wintestkit.errors import ActionError, NoUiaPeerError, UIAError
from wintestkit.live import generations
from wintestkit.live_actions import ACTIONS, InvalidArguments, describe, perform
from wintestkit.uia import patterns, win32

HANDLE = 100
CENTRE = actions.CENTRE

#: One object of every type that has actions of its own: control type, class name and patterns.
OBJECTS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "TextBox": ("Edit", "TextBox", ("Value",)),
    "CheckBox": ("CheckBox", "CheckBox", ("Toggle",)),
    "ToggleButton": ("Button", "ToggleButton", ("Toggle",)),
    "RadioButton": ("RadioButton", "RadioButton", ("SelectionItem",)),
    "ListItem": ("ListItem", "ListBoxItem", ("SelectionItem",)),
    "ComboBox": ("ComboBox", "ComboBox", ("ExpandCollapse", "Selection")),
    "ListBox": ("List", "ListBox", ("Selection",)),
    "DataGrid": ("DataGrid", "DataGrid", ("Grid",)),
    "TreeView": ("Tree", "TreeView", ()),
    "TabControl": ("Tab", "TabControl", ("Selection",)),
    "Menu": ("Menu", "Menu", ()),
    "ContextMenu": ("Menu", "ContextMenu", ()),
    "ToolBar": ("ToolBar", "ToolBar", ()),
    "Slider": ("Slider", "Slider", ("RangeValue",)),
    "ScrollBar": ("ScrollBar", "ScrollBar", ("RangeValue",)),
    "DatePicker": ("Custom", "DatePicker", ("Value",)),
    "Expander": ("Group", "Expander", ("ExpandCollapse",)),
}


def element(kind: str, cls: str = "", supported: tuple[str, ...] = (), **more: Any) -> FakeElement:
    found = FakeElement(kind, class_name=cls, patterns=supported, automation_id="Subject", **more)
    window = FakeElement("Window", "Demo", patterns=("Window",), children=[found])
    stabilize(window, HANDLE)
    return found


def window_element() -> FakeElement:
    window = element("Button").parent()
    assert window is not None
    return window


def no_range(el: Any) -> None:
    raise ActionError("RangeValue pattern is unavailable.")


@pytest.fixture(autouse=True)
def desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Objects say which patterns they have; nothing here reads or drives a real window."""
    monkeypatch.setattr(patterns, "has_pattern", lambda el, name: name in (el.pattern_names or ()))
    monkeypatch.setattr(win32, "root_window", lambda hwnd: HANDLE)
    monkeypatch.setattr(actions, "window_is_minimized", lambda el: False)
    monkeypatch.setattr(actions, "scrolls_through_agent", lambda el: False)
    monkeypatch.setattr(patterns, "range_info", no_range)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """What the engine was asked to do: the function, its element and its other arguments."""
    made: list[tuple[Any, ...]] = []

    def record(module: Any, *names: str) -> None:
        for name in names:

            def called(el: Any, *args: Any, _name: str = name, **options: Any) -> None:
                made.append((_name, el, *args, options))
                effects.mark()

            monkeypatch.setattr(module, name, called)

    record(
        actions,
        *("click", "double_click", "right_click", "middle_click", "hover", "scroll", "drag_to"),
        *("drag_by", "focus", "press", "type_text", "clear", "set_checked", "toggle", "expand"),
        *("collapse", "select", "select_self", "select_in_combo", "select_items", "ensure_visible"),
        *("deselect_items", "clear_selection", "activate_window", "close_window_of"),
        *("press_in_window", "type_in_window", "move_window", "resize_window"),
    )
    record(
        navigate,
        *("open_context_menu", "click_menu_path", "select_tree_path", "expand_tree_path"),
        "collapse_tree_path",
    )
    record(
        widgets,
        *("set_slider", "step_slider", "set_scroll_bar", "set_date", "set_expanded"),
        "click_toolbar_button",
    )
    record(patterns, "window_close", "window_set_state")
    monkeypatch.setattr(actions, "is_password", lambda el: False)
    return made


def act(subject: FakeElement, action: str, find: Any = None, /, **arguments: Any) -> Any:
    return perform(subject, action, arguments, find or (lambda node_id: None))


# -- which actions an object has --------------------------------------------------------------


@pytest.mark.parametrize("name", OBJECTS)
def test_a_typed_object_lists_its_own_actions_first(name: str) -> None:
    kind, cls, supported = OBJECTS[name]
    described = describe(element(kind, cls, supported))
    assert described["type"] == name
    headings = [group["name"] for group in described["groups"]]
    assert headings == [name, "Mouse", "Keyboard", "View", "Its window"]
    assert {g["name"]: tuple(g["actions"]) for g in described["groups"]} == ACTIONS[name]


@pytest.mark.parametrize(
    ("kind", "cls", "supported", "expected"),
    [
        ("Button", "Button", ("Invoke",), "Button"),
        ("Text", "TextBlock", (), "Text"),
        ("Hyperlink", "Hyperlink", ("Invoke",), "Hyperlink"),
        ("ProgressBar", "ProgressBar", ("RangeValue",), "ProgressBar"),
        ("StatusBar", "StatusBar", (), "StatusBar"),
        ("Custom", "OrderProgress", (), "Element"),
        ("Pane", "Border", (), "Element"),
        # Its control type says combo box, but a test that declares one would be refused.
        ("ComboBox", "Odd", ("Value",), "Element"),
    ],
)
def test_an_object_without_its_own_actions_has_the_common_ones(
    kind: str, cls: str, supported: tuple[str, ...], expected: str
) -> None:
    described = describe(element(kind, cls, supported))
    assert described["type"] == expected
    assert [g["name"] for g in described["groups"]] == ["Mouse", "Keyboard", "View", "Its window"]


@pytest.mark.parametrize("kind", ["TabItem", "TreeItem", "DataItem"])
def test_what_can_be_selected_like_a_list_item_is_one(kind: str) -> None:
    assert describe(element(kind, supported=("SelectionItem",)))["type"] == "ListItem"
    assert describe(element(kind))["type"] == "Element"


def test_the_text_box_in_a_date_picker_is_a_text_box() -> None:
    assert describe(element("Edit", "DatePickerTextBox", ("Value",)))["type"] == "TextBox"


def test_a_rich_text_box_is_a_text_box() -> None:
    assert describe(element("Document", "RichTextBox", ("Text",)))["type"] == "TextBox"
    assert describe(element("Document", "FlowDocumentReader", ("Text",)))["type"] == "Element"


def test_a_window_has_the_actions_of_a_window() -> None:
    described = describe(window_element())
    assert described["type"] == "Window"
    assert [g["name"] for g in described["groups"]] == ["Window", "Keyboard"]
    assert described["groups"][1]["actions"] == ["press", "type"]


class InspectedWinForms(WpfElement):
    """A WinForms control as the inspector gives it, which can't say which patterns it has."""

    def __init__(self, peer: FakeElement, shown: bool = True) -> None:
        self.ref: Any = SimpleNamespace(is_winforms=True)
        self.peer, self.shown = peer, shown

    def info(self, with_patterns: bool = False) -> Any:
        return self.peer.info()

    def as_uia(self) -> Any:
        if not self.shown:
            raise NoUiaPeerError("no peer")
        return self.peer


def test_an_inspected_winforms_control_is_acted_on_through_ui_automation(calls: list[Any]) -> None:
    combo, drop = element(*OBJECTS["ComboBox"]), element("Pane")
    assert describe(InspectedWinForms(combo)) == describe(combo)
    perform(InspectedWinForms(combo), "select", {"items": "beta"}, lambda node: None)
    perform(InspectedWinForms(combo), "drag_to", {"target": "n"}, lambda _: InspectedWinForms(drop))
    assert [call[1] for call in calls] == [combo, combo]
    assert drop in calls[1]


def test_a_winforms_control_that_does_not_show_says_so(calls: list[Any]) -> None:
    hidden = InspectedWinForms(element("Button", "Button"), shown=False)
    for ask in (lambda: describe(hidden), lambda: perform(hidden, "click", {}, lambda _: None)):
        with pytest.raises(ActionError, match="Subject isn't shown in the application now"):
            ask()
    assert calls == []


def test_nothing_offers_to_highlight() -> None:
    """The Spy has its own Highlight button."""
    names = {name for groups in ACTIONS.values() for group in groups.values() for name in group}
    assert "highlight" not in names
    assert len(names) == 36


def test_a_slider_reports_its_range(monkeypatch: pytest.MonkeyPatch) -> None:
    slider = element("Slider", supported=("RangeValue",))

    def info(minimum: float, maximum: float, step: float) -> None:
        reported = patterns.RangeInfo(
            value=3,
            minimum=minimum,
            maximum=maximum,
            small_change=step,
            large_change=5,
            read_only=False,
        )
        monkeypatch.setattr(patterns, "range_info", lambda el: reported)

    info(1, 9, 0.5)
    assert describe(slider)["range"] == {"minimum": 1, "maximum": 9, "value": 3, "step": 0.5}
    info(1, 9, 0)
    assert describe(slider)["range"] == {"minimum": 1, "maximum": 9, "value": 3}
    for minimum, maximum in ((0, 0), (0, float("nan")), (0, float("inf"))):
        info(minimum, maximum, 1)
        assert "range" not in describe(slider)

    monkeypatch.setattr(patterns, "range_info", no_range)
    assert "range" not in describe(slider)


# -- what each action does --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "arguments", "expected"),
    [
        (
            "click",
            {},
            ("click", {"mode": "mouse", "button": "left", "offset": None, "modifiers": ()}),
        ),
        (
            "click",
            {"button": "right", "x": 4, "modifiers": "Ctrl+Shift", "mode": "pattern"},
            # Only the mouse can do that, and the other axis is the centre.
            (
                "click",
                {
                    "mode": "mouse",
                    "button": "right",
                    "offset": (4, CENTRE),
                    "modifiers": (0x11, 0x10),
                },
            ),
        ),
        ("double_click", {"y": 5}, ("double_click", {"offset": (CENTRE, 5), "modifiers": ()})),
        ("right_click", {}, ("right_click", {"offset": None, "modifiers": ()})),
        ("middle_click", {"x": 1, "y": 2}, ("middle_click", {"offset": (1, 2), "modifiers": ()})),
        ("hover", {}, ("hover", {})),
        ("open_context_menu", {"mode": "pattern"}, ("open_context_menu", {"mode": "pattern"})),
        (
            "drag_by",
            {"dx": 40},
            ("drag_by", 40, 0, {"source_offset": None, "button": "left", "modifiers": ()}),
        ),
        (
            "drag",
            {"x": 1, "y": 2, "dy": -5, "button": "middle", "modifiers": "Alt"},
            ("drag_by", 0, -5, {"source_offset": (1, 2), "button": "middle", "modifiers": (0x12,)}),
        ),
        ("focus", {}, ("focus", {})),
        ("press", {"keys": "Ctrl+A Delete"}, ("press", "Ctrl+A Delete", {})),
        ("scroll_into_view", {}, ("ensure_visible", {})),
        ("activate", {}, ("activate_window", {})),
        ("close", {}, ("close_window_of", {})),
    ],
)
def test_actions_of_every_object(
    calls: list[Any], action: str, arguments: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    subject = element("Text", "TextBlock")
    assert act(subject, action, **arguments).error is None
    name, *rest = expected
    assert calls == [(name, subject, *rest)]


@pytest.mark.parametrize(
    ("arguments", "clicks", "options"),
    [
        ({}, -3, {"offset": None, "horizontal": False}),
        ({"direction": "up", "clicks": 2}, 2, {"offset": None, "horizontal": False}),
        ({"direction": "left", "x": 1, "y": 2}, -3, {"offset": (1, 2), "horizontal": True}),
        ({"direction": "right", "clicks": 1}, 1, {"offset": None, "horizontal": True}),
    ],
)
def test_the_wheel_turns_in_the_direction_given(
    calls: list[Any], arguments: dict[str, Any], clicks: int, options: dict[str, Any]
) -> None:
    subject = element("Pane")
    assert act(subject, "scroll", **arguments).error is None
    assert calls == [("scroll", subject, clicks, options)]


def test_drag_onto_another_object(calls: list[Any]) -> None:
    subject, target = element("Button", "Button", ("Invoke",)), element("List", "ListBox")
    found = {"list": target}.get
    assert act(subject, "drag_to", found, target="list", targetX=3, x=1, y=1).error is None
    options = {
        "source_offset": (1, 1),
        "target_offset": (3, CENTRE),
        "button": "left",
        "modifiers": (),
    }
    assert calls == [("drag_to", subject, target, options)]
    outcome = act(subject, "drag_to", found, target="another")
    assert outcome.error == "The object to drop on is gone. Pick it again."
    assert not outcome.acted and len(calls) == 1


@pytest.mark.parametrize(
    ("kind", "action", "arguments", "expected"),
    [
        ("TextBox", "type", {"text": "Hi"}, ("type_text", "Hi", {"clear": True, "keys": False})),
        (
            "TextBox",
            "type",
            {"text": " ", "clear": False, "keys": True},
            ("type_text", " ", {"clear": False, "keys": True}),
        ),
        ("TextBox", "clear", {}, ("clear", {})),
        (
            "CheckBox",
            "check",
            {"mode": "pattern"},
            ("set_checked", True, {"mode": "pattern", "timeout": None}),
        ),
        ("CheckBox", "uncheck", {}, ("set_checked", False, {"mode": "mouse", "timeout": None})),
        ("ToggleButton", "toggle", {}, ("toggle", {"mode": "mouse", "timeout": None})),
        ("RadioButton", "select", {}, ("select_self", {})),
        ("ListItem", "select", {}, ("select_self", {})),
        ("ComboBox", "select", {"items": "Open"}, ("select_in_combo", "Open", {})),
        ("ComboBox", "select", {"items": "Smith, John"}, ("select_in_combo", "Smith, John", {})),
        ("ComboBox", "select", {"items": "2"}, ("select_in_combo", 2, {})),
        ("ComboBox", "select", {"items": '"2"'}, ("select_in_combo", "2", {})),
        ("ComboBox", "expand", {}, ("expand", {"mode": "mouse"})),
        ("ComboBox", "collapse", {"mode": "pattern"}, ("collapse", {"mode": "pattern"})),
        (
            "ListBox",
            "select",
            {"items": "Red"},
            ("select_items", ["Red"], {"add": False, "mode": "mouse", "timeout": 3.0}),
        ),
        (
            "ListBox",
            "deselect",
            {"items": 'Red, 1,"a, ""b"""'},
            ("deselect_items", ["Red", 1, 'a, "b"'], {"mode": "mouse", "timeout": 3.0}),
        ),
        (
            "DataGrid",
            "select",
            {"items": "0,2", "add": True},
            ("select_items", [0, 2], {"add": True, "mode": "mouse", "timeout": 3.0}),
        ),
        ("DataGrid", "clear_selection", {}, ("clear_selection", {"mode": "mouse", "timeout": 3.0})),
        (
            "TreeView",
            "select",
            {"path": "Root|A"},
            ("select_tree_path", ["Root", "A"], {"mode": "mouse", "timeout": 3.0}),
        ),
        ("TreeView", "select", {"path": "Root"}, ("select", "Root", {})),
        (
            "TreeView",
            "expand",
            {"path": "Root|A"},
            ("expand_tree_path", ["Root", "A"], {"timeout": 3.0}),
        ),
        (
            "TreeView",
            "collapse",
            {"path": "Root"},
            ("collapse_tree_path", ["Root"], {"timeout": 3.0}),
        ),
        ("TabControl", "select", {"items": "Details"}, ("select", "Details", {})),
        (
            "Menu",
            "click_path",
            {"path": "File|Exit"},
            (
                "click_menu_path",
                ["File", "Exit"],
                {"mode": "mouse", "timeout": 3.0, "base_open": 0},
            ),
        ),
        (
            "ContextMenu",
            "click_path",
            {"path": "Copy"},
            ("click_menu_path", ["Copy"], {"mode": "mouse", "timeout": 3.0, "base_open": 1}),
        ),
        (
            "ToolBar",
            "click_button",
            {"name": "Save"},
            ("click_toolbar_button", "Save", {"mode": "mouse"}),
        ),
        (
            "Slider",
            "set_value",
            {"value": 4, "mode": "pattern"},
            ("set_slider", 4.0, {"mode": "pattern"}),
        ),
        ("Slider", "increase", {}, ("step_slider", 1, {"up": True})),
        ("Slider", "decrease", {"steps": 3}, ("step_slider", 3, {"up": False})),
        ("ScrollBar", "set_value", {"value": 1.5}, ("set_scroll_bar", 1.5, {"mode": "pattern"})),
        (
            "DatePicker",
            "set_date",
            {"date": "2026-05-31"},
            ("set_date", datetime.date(2026, 5, 31), {"mode": "mouse"}),
        ),
        ("Expander", "expand", {}, ("set_expanded", True, {"mode": "mouse"})),
        ("Expander", "collapse", {}, ("set_expanded", False, {"mode": "mouse"})),
    ],
)
def test_actions_of_one_type(
    calls: list[Any], kind: str, action: str, arguments: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    subject = element(*OBJECTS[kind])
    assert act(subject, action, **arguments).error is None
    name, *rest = expected
    assert calls == [(name, subject, *rest)]


@pytest.mark.parametrize(
    ("action", "arguments", "expected"),
    [
        ("activate", {}, ("activate_window", {})),
        ("maximize", {}, ("window_set_state", "maximized", {})),
        ("minimize", {}, ("window_set_state", "minimized", {})),
        ("restore", {}, ("window_set_state", "normal", {})),
        ("move", {"x": -10, "y": 20}, ("move_window", -10, 20, {})),
        ("resize", {"width": 800, "height": 600}, ("resize_window", 800, 600, {})),
        ("close", {}, ("window_close", {})),
        ("press", {"keys": "Alt+F4"}, ("press_in_window", "Alt+F4", {})),
        ("type", {"text": "Hi"}, ("type_in_window", "Hi", {})),
    ],
)
def test_actions_of_a_window(
    calls: list[Any], action: str, arguments: dict[str, Any], expected: tuple[Any, ...]
) -> None:
    window = window_element()
    assert act(window, action, **arguments).error is None
    name, *rest = expected
    assert calls == [(name, window, *rest)]


def test_every_action_is_performed_by_some_case() -> None:
    """The tables above leave out no action of any type."""
    cases: dict[str, set[str]] = {"": set(), "Window": set()}
    marks = {
        "": test_actions_of_every_object,
        "Window": test_actions_of_a_window,
        "own": test_actions_of_one_type,
    }
    for where, test in marks.items():
        for row in test.pytestmark[0].args[1]:  # type: ignore[attr-defined]
            kind, action = (row[0], row[1]) if where == "own" else (where, row[0])
            cases.setdefault(kind, set()).add(action)
    cases[""] |= {"drag_to", "scroll"}  # have tests of their own
    # A toggle button is switched like a check box, and an own action also covers its twins.
    twins = {
        "ToggleButton": "CheckBox",
        "CheckBox": "ToggleButton",
        "ListBox": "DataGrid",
        "DataGrid": "ListBox",
    }
    for name, groups in ACTIONS.items():
        if name == "Window":
            assert {a for group in groups.values() for a in group} == cases["Window"]
            continue
        covered = cases.get(name, set()) | cases.get(twins.get(name, ""), set())
        assert set(groups.get(name, ())) <= covered, name
        assert {a for heading, group in groups.items() if heading != name for a in group} == cases[
            ""
        ]


# -- objects that can't be acted on -----------------------------------------------------------


def test_a_disabled_object_fails_at_once_and_gets_no_input(calls: list[Any]) -> None:
    subject = element("Button", "Button", ("Invoke",))
    subject.is_enabled = False
    outcome = act(subject, "click")
    assert outcome.error == "Subject is disabled, so nothing was sent."
    assert not outcome.acted and outcome.seconds < 1 and calls == []
    assert outcome.to_dict() == {
        "status": "failed",
        "duration": outcome.seconds,
        "message": "Subject is disabled, so nothing was sent.",
    }
    assert act(subject, "activate").error is None  # its window can still come to the front


def test_a_disabled_text_box_says_so_without_the_text(calls: list[Any]) -> None:
    subject = element(*OBJECTS["TextBox"])
    subject.is_enabled = False
    assert act(subject, "type", text="Hi").error == "Subject is disabled, so nothing was sent."


def test_an_object_off_screen_needs_a_way_to_scroll_to_it(calls: list[Any]) -> None:
    subject = element("Button", "Button", ("Invoke",))
    subject.is_offscreen = True
    assert act(subject, "click").error == (
        "Subject isn't on screen, so nothing was sent. Try scroll_into_view first."
    )
    assert calls == []
    subject.pattern_names = ("Invoke", "ScrollItem")
    assert act(subject, "click").error is None


def test_a_minimized_window_is_restored_first(
    calls: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    subject = element("Button", "Button", ("Invoke",))
    subject.is_offscreen = True

    def restore(el: Any) -> bool:
        subject.is_offscreen = False
        return True

    monkeypatch.setattr(actions, "window_is_minimized", lambda el: subject.is_offscreen)
    monkeypatch.setattr(actions, "bring_to_front", restore)
    assert act(subject, "click").error is None
    assert [call[0] for call in calls] == ["click"]


def test_an_object_that_is_gone_is_told_apart_from_a_failed_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gone = UIAError("The element is no longer available.", element_gone=True)
    subject = element("Button", "Button", ("Invoke",))

    def vanish(el: Any, **options: Any) -> None:
        raise gone

    monkeypatch.setattr(actions, "click", vanish)
    with pytest.raises(UIAError):
        act(subject, "click")

    def click_then_vanish(el: Any, **options: Any) -> None:
        effects.mark()
        raise gone

    # The click was sent: doing it again on another object would be a second click.
    monkeypatch.setattr(actions, "click", click_then_vanish)
    outcome = act(subject, "click")
    assert outcome.acted and outcome.error == str(gone)


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({"automation_id": "Save", "name": "Save it"}, "Save"),
        ({"automation_id": "132456", "name": "Save\n it"}, "Save it"),
        ({"class_name": "Border"}, "This Border"),
        ({}, "This Button"),
        ({"name": "x" * 80}, "x" * 59 + "\u2026"),
    ],
)
def test_messages_name_the_object(info: dict[str, str], expected: str) -> None:
    assert live_actions._name_of(FakeElement("Button", **info)) == expected  # type: ignore[arg-type]


# -- arguments --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "action", "arguments", "message"),
    [
        ("Menu", "type", {"text": "a"}, "type isn't an action of this Menu."),
        ("TextBox", "type", {}, "text needs a value."),
        ("TextBox", "type", {"text": ""}, "text needs text."),
        ("TextBox", "type", {"text": "a", "clear": 1}, "clear must be true or false."),
        (
            "TextBox",
            "type",
            {"text": "a", "secret": True},
            "secret isn't an argument of this action.",
        ),
        ("Menu", "click", {"button": "back"}, "button must be left or right or middle."),
        ("Menu", "click", {"x": 1.5}, "x must be a whole number."),
        ("Menu", "click", {"x": True}, "x must be a whole number."),
        ("Menu", "scroll", {"clicks": 0}, "clicks must be from 1 to 100."),
        ("Menu", "drag_by", {}, "dx or dy needs a distance."),
        ("Menu", "drag_by", {"dx": 0}, "dx or dy needs a distance."),
        ("Menu", "drag", {"dx": 1, "x": 1}, "y needs a value."),
        ("Slider", "set_value", {"value": "4"}, "value must be a number."),
        ("DatePicker", "set_date", {"date": "31.05."}, "date must be a date such as 2026-05-31."),
        (
            "ListBox",
            "select",
            {"items": "a,,b"},
            "items has an item that is empty or has an open quote.",
        ),
        (
            "ListBox",
            "select",
            {"items": 'a,"b'},
            "items has an item that is empty or has an open quote.",
        ),
        (
            "ListBox",
            "select",
            {"items": "a,"},
            "items has an item that is empty or has an open quote.",
        ),
        ("ComboBox", "select", {"items": "  "}, "items needs text."),
    ],
)
def test_arguments_that_do_not_fit_are_refused(
    calls: list[Any], kind: str, action: str, arguments: dict[str, Any], message: str
) -> None:
    with pytest.raises(InvalidArguments) as failure:
        perform(element(*OBJECTS[kind]), action, arguments, lambda node_id: None)
    assert str(failure.value) == message
    assert calls == []


@pytest.mark.parametrize("size", [0, -5])
def test_a_window_needs_a_size(size: int) -> None:
    with pytest.raises(InvalidArguments, match="width must be at least 1"):
        act(window_element(), "resize", width=size, height=10)


def test_unknown_keys_are_a_failed_action() -> None:
    outcome = act(element("Text"), "click", modifiers="Hyper")
    assert outcome.error is not None and "Hyper" in outcome.error
    assert not outcome.acted


# -- over RPC ---------------------------------------------------------------------------------


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list[Any]) -> Any:
    server, output, button = make_server(tmp_path, monkeypatch)
    button.pattern_names, button.native_window_handle = ("Invoke",), 0
    ready = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    assert ready["capabilities"]["liveActions"] is True
    navigations: list[Any] = []
    monkeypatch.setattr(generations, "record_app_navigation", navigations.append)
    node_id = server._register(button)["nodeId"]

    def send(method: str, node: str = node_id, **params: Any) -> dict[str, Any]:
        return request(server, output, method, {"nodeId": node, **params})

    return send, button, navigations, server


def test_actions_are_listed_and_performed(served: Any, calls: list[Any]) -> None:
    send, button, navigations, server = served
    listed = send("inspect.actions")["result"]
    assert listed["type"] == "Button"
    result = send("inspect.act", action="click", arguments={})["result"]
    assert result["status"] == "passed" and "message" not in result
    assert [call[:2] for call in calls] == [("click", button)]
    assert navigations == [server.app]


def test_an_action_that_sent_nothing_did_not_navigate(served: Any) -> None:
    send, button, navigations, _ = served
    button.is_enabled = False
    result = send("inspect.act", action="click", arguments={})["result"]
    assert result["status"] == "failed" and navigations == []


def test_requests_that_cannot_be_performed(
    served: Any, monkeypatch: pytest.MonkeyPatch, calls: list[Any]
) -> None:
    send, button, navigations, _ = served
    assert send("inspect.actions", node="process:1")["result"] == {"type": "Process", "groups": []}
    assert send("inspect.actions", node="none")["error"]["code"] == -32005
    assert send("inspect.act", node="none", action="click", arguments={})["error"]["code"] == -32005
    refused = send("inspect.act", action="type", arguments={"text": "a"})["result"]
    assert refused == {
        "status": "failed",
        "duration": 0,
        "message": "type isn't an action of this Button.",
    }
    assert send("inspect.act", action="click", arguments=[])["error"]["code"] == -32602

    def vanish(el: Any, **options: Any) -> None:
        raise UIAError("gone", element_gone=True)

    monkeypatch.setattr(actions, "click", vanish)
    gone = send("inspect.act", action="click", arguments={})["error"]
    assert gone["code"] == -32005 and gone["data"]["code"] == "elementGone"
    monkeypatch.setattr(button, "is_alive", lambda: False)
    assert send("inspect.actions")["error"]["code"] == -32005
    assert calls == [] and navigations == []
