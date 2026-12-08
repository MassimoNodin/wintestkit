import re

import pytest

from wintestkit import AsText
from wintestkit.engine.properties import resolve_where
from wintestkit.engine.wpf_query import translate
from wintestkit.errors import InvalidLocatorError
from wintestkit.finders import to_locator


def test_mapped_properties():
    locator = to_locator(
        [
            "WPFControlName",
            "ClrFullClassName",
            "ClrClassName",
            "WPFControlText",
            "WPFControlOrdinalNo",
            "IsVisible",
            "IsEnabled",
        ],
        ["save", "Example.Button", "Button", "Save", 2, True, False],
        depth=1,
    )
    # The object tree of a WPF window: text and ordinal are the managed keys.
    assert (
        locator.automation_id,
        locator.class_name,
        locator.name,
        locator.index,
        locator.depth,
        locator.tree,
    ) == (None, None, None, None, 1, "objects")
    assert dict(locator.where) == {
        "clr:Name": "save",
        "type:FullName": "Example.Button",
        "type:Name": "Button",
        "wpf:Text": "Save",
        "wpf:Ordinal": 2,
        "clr:IsVisible": True,
        "IsEnabled": False,
    }
    # Any other window keeps the UIA tree: the peer name and a zero-based global index.
    uia = locator.uia_form
    assert uia is not None
    assert (uia.automation_id, uia.name, uia.index, uia.tree) == ("save", "Save", 1, None)
    assert "wpf:Text" not in dict(uia.where)
    assert dict(uia.where)["type:Name"] == "Button"


def test_names_and_paths():
    locator = to_locator(["WPFControlName", "DataContext.Status", "Custom"], ["x", "Ready", 3])
    assert dict(locator.where) == {
        "clr:Name": "x",
        "clr:DataContext.Status": "Ready",
        "clr:Custom": 3,
    }
    assert dict(to_locator("ClrClassName", "Button").where) == {"type:Name": "Button"}


def test_invalid_names():
    # "" is the only input that reaches resolve_name's own empty-name check (the coverage guard needs it).
    for name in ["", "a..b", "DataContext[x]", "[0]", "a b"]:
        with pytest.raises(InvalidLocatorError):
            to_locator(name, "x")


def test_name_and_list_shape():
    assert to_locator("Name", "WPFObject").name == "WPFObject"
    for names, values in [(["a", "b"], [1]), (["a"], "x")]:
        with pytest.raises(InvalidLocatorError):
            to_locator(names, values)


def test_booleans():
    for value in (True, False):
        assert dict(to_locator("IsVisible", value).where)["clr:IsVisible"] is value
        assert dict(to_locator("IsEnabled", value).where)["IsEnabled"] is value


def test_invalid_boolean_and_ordinal():
    for value in (1, "True", "false"):
        assert dict(to_locator("IsVisible", value).where)["clr:IsVisible"] == value
        with pytest.raises(TypeError):
            to_locator("IsEnabled", value)
    for value in (0, -1, True, "x"):
        with pytest.raises(InvalidLocatorError):
            to_locator("WPFControlOrdinalNo", value)
    ordinal = to_locator("WPFControlOrdinalNo", 1)
    assert dict(ordinal.where) == {"wpf:Ordinal": 1}
    assert ordinal.index is None
    assert ordinal.uia_form is not None and ordinal.uia_form.index == 0


def test_wildcards_and_wpf_translation():
    exact_value = "Save*"
    locator = to_locator("WPFControlText", exact_value)
    assert dict(locator.where)["wpf:Text"] == "Save*"
    assert locator.uia_form.name == "Save*"
    assert translate(locator, resolve_where(locator.where, "test"), None).predicates


def test_legacy_wildcards_are_escaped_and_strict():
    from wintestkit.engine.legacy_names import legacy_property

    pattern = legacy_property("WPFControlText", "a.[x]+(b)\\?*z")[0][1]
    assert pattern.fullmatch("a.[x]+(b)\\Qanythingz")
    assert not pattern.search("a.[x]+(b)\\Qanythingz\n")
    unicode_pattern = legacy_property("WPFControlText", "caf??")[0][1]
    assert unicode_pattern.search("caf?!")
    assert not unicode_pattern.search("caf?!\n")


def test_depth_and_managed_wildcard_translation():
    locator = to_locator("DataContext.Status", re.compile(r"^Ready.*$"), depth=2)
    assert locator.depth == 2
    assert translate(locator, resolve_where(locator.where, "test"), None).depth == 2
    assert to_locator("WPFControlName", "x").depth is None
    with pytest.raises(ValueError, match="depth"):
        to_locator("WPFControlName", "x", depth=0)


@pytest.fixture
def helper_tree(monkeypatch):
    from fakes import FakeApp, FakeElement

    from wintestkit import runtime
    from wintestkit.engine import query
    from wintestkit.model import Element, Page

    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    first = FakeElement("Button", "First", automation_id="Match1", class_name="Button")
    second = FakeElement("Button", "Second", automation_id="Match2", class_name="Button")
    group = FakeElement("Group", "Group", automation_id="Group", children=[first, second])
    app = FakeApp([FakeElement("Window", "Demo", children=[group])])

    class TestPage(Page):
        container = Element("AutomationId", "Group")

    yield TestPage(app), group, first, second
    runtime.reset()


def test_find_helpers_lazy_depth_and_order(helper_tree):
    from wintestkit.errors import AmbiguousElementError, ElementNotFoundError
    from wintestkit.finders import find, find_all_children, find_child

    page, group, first, second = helper_tree
    assert (
        find_child(page.container, "AutomationId", re.compile(r"^Match.*$"), 1).resolve_once()
        is first
    )
    assert [
        item.resolve_once() for item in find_all_children(page.container, "ClassName", "Button")
    ] == [first, second]
    missing = find_child(page, "AutomationId", "Match1", 1)
    assert not missing.exists()
    with pytest.raises(ElementNotFoundError, match=r"closest: Button #Match1"):
        missing.resolve_once()
    assert find_child(page, "AutomationId", "Match1", 2).resolve_once() is first
    with pytest.raises(AmbiguousElementError):
        find_child(page.container, "ClassName", "Button", strict=True).resolve_once()
    assert find(page.container, "AutomationId", "Group").resolve_once() is group
    assert find(page.container, "AutomationId", "Match2").resolve_once() is second


@pytest.mark.parametrize("test_id", [None, "example-test"])
def test_first_match_warning_channels_and_once(helper_tree, monkeypatch, caplog, recwarn, test_id):
    from wintestkit import runtime
    from wintestkit.errors import AmbiguousMatchWarning
    from wintestkit.finders import find_child

    page, _, first, _ = helper_tree
    reports = []
    monkeypatch.setattr(runtime, "current_test", lambda: test_id)
    remove_listener = runtime.add_log_listener(reports.append)
    try:
        lookup = find_child(page.container, "ClassName", "Button")
        with pytest.warns(AmbiguousMatchWarning, match="matched 2") as caught:
            assert lookup.resolve_once() is first
        assert caught[0].filename == __file__
        lookup.resolve_once()
        find_child(page.container, "AutomationId", "Match1").resolve_once()
        find_child(
            page.container, ["ClassName", "WPFControlOrdinalNo"], ["Button", 1]
        ).resolve_once()
        assert not recwarn.list
        assert not [record for record in caplog.records if record.name == "wintestkit"]
        assert len(reports) == (1 if test_id else 0)
        if reports:
            assert reports[0]["level"] == "warning"
            assert "matched 2" in reports[0]["text"]
    finally:
        remove_listener()


def test_key_parser_and_conversion():
    from wintestkit.finders import parse_keys, to_keys

    segments = parse_keys("^a[Del]Hello!1[Enter]^^!!~~[[")
    assert [segment.kind for segment in segments] == ["key", "key", "text", "key", "key", "text"]
    assert segments[-1].text == "^!~["
    assert to_keys("^a[Del]") == "Ctrl+A Delete"
    assert to_keys("hello") is None
    assert [part.kind for part in parse_keys("^[Hold]a[Release]")] == ["hold", "key", "release"]
    with pytest.raises(ValueError, match="dangling"):
        parse_keys("^")
    with pytest.raises(ValueError, match="unknown"):
        parse_keys("[Bogus]")


def test_named_keys_are_keys_and_round_trip_to_presses():
    from wintestkit.finders import parse_keys, to_keys
    from wintestkit.uia.input import parse_keys as parse_press_keys

    names = [
        "Enter",
        "Tab",
        "BS",
        "Del",
        "Ins",
        "Esc",
        "Home",
        "End",
        "PageUp",
        "PageDown",
        "Up",
        "Down",
        "Left",
        "Right",
        "Win",
        "Apps",
        "Pause",
        "CapsLock",
        "NumLock",
        "ScrollLock",
        "PrtSc",
        "Space",
    ] + [f"F{number}" for number in range(1, 25)]
    for name in names:
        assert parse_keys(f"[{name}]")[0].kind == "key", name
        assert parse_press_keys(to_keys(f"[{name}]")), name


@pytest.mark.parametrize("secret, password", [(True, False), (False, True)])
def test_send_keys_sequence_and_redaction(helper_tree, monkeypatch, secret, password):
    from contextlib import contextmanager

    from wintestkit import finders

    page, _, element, _ = helper_tree
    target = finders.find_child(page.container, "WPFControlName", "Match1")
    events = []
    arguments = []

    class Record:
        sensitive = False

        def set_arguments(self, args, *, secret):
            arguments.append((args, secret))

    @contextmanager
    def step(*args, **kwargs):
        assert args[0] == "send_keys"
        assert kwargs["secret"]
        yield Record()

    monkeypatch.setattr(finders.runtime, "step", step)
    monkeypatch.setattr(target, "perform", lambda timeout, action: action(element))
    monkeypatch.setattr(finders.actions.PasswordClassifier, "is_password", lambda *args: password)
    monkeypatch.setattr(finders, "uia_of", lambda el: el)
    monkeypatch.setattr(finders.actions, "focus", lambda el: events.append("focus"))
    monkeypatch.setattr(finders.actions, "_keyboard_target", lambda el: events.append("safe"))
    monkeypatch.setattr(finders.keyboard, "_key_event", lambda key, up: (key, up))
    monkeypatch.setattr(finders.keyboard, "_send", lambda keys: events.extend(keys))
    monkeypatch.setattr(finders.keyboard, "type_text", lambda text: events.append(text))
    finders.send_keys(target, "^[Hold]a[Release]hello[Enter]", secret=secret)
    assert events == [
        "focus",
        "safe",
        (17, False),
        (65, False),
        (65, True),
        (17, True),
        "hello",
        (13, False),
        (13, True),
    ]
    assert arguments == [({"keys": "^[Hold]a[Release]hello[Enter]"}, True)]


def test_native_mappings():
    from wintestkit.engine.legacy_names import legacy_property

    expected = {
        "WndClass": "ClassName",
        "WndCaption": "Name",
        "ControlId": "AutomationId",
        "WinFormsControlName": "AutomationId",
    }
    for old, new in expected.items():
        assert legacy_property(old, "value")[0][0] == new, old


def test_migration_edges():
    from wintestkit.engine.legacy_names import legacy_property

    assert to_locator("Name", "&Yes && No").name == "&Yes && No"
    assert legacy_property("WndCaption", "&Yes && No") == [("Name", "Yes & No")]
    assert legacy_property("Visible", "True") == [("IsVisible", True)]
    assert legacy_property("DataContext.Caption.OleValue", "Pending", all_text=True) == [
        ("DataContext.Caption", AsText("Pending"))
    ]
    assert (
        dict(to_locator("DataContext.Caption", "Pending").where)["clr:DataContext.Caption"]
        == "Pending"
    )
    assert dict(to_locator("WPFControlOrdinalNo", 6).where)["wpf:Ordinal"] == 6
    assert to_locator("WPFControlOrdinalNo", 6).uia_form.index == 5


def test_app_search_and_visibility(monkeypatch):
    from fakes import FakeElement

    from wintestkit import runtime
    from wintestkit.app import App
    from wintestkit.engine import query
    from wintestkit.errors import AmbiguousElementError
    from wintestkit.finders import find, find_all_children, find_child

    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    button = FakeElement("Button", "Save")
    hidden = FakeElement("Button", "Save", rect=None)
    main = FakeElement("Window", "Orders", children=[button, hidden])
    dialog = FakeElement("Window", "Save As")
    app = object.__new__(App)
    monkeypatch.setattr(app, "top_level_windows", lambda: [main, dialog])
    assert find_child(app, "Name", re.compile(r"^Save.*$"), 1).resolve_once() is dialog
    assert find(app, "Name", "Orders", 1).resolve_once() is main
    assert find_child(app, "Name", "Save", 2).resolve_once() is button
    assert [e.resolve_once() for e in find_all_children(app, "Name", "Save", 2)] == [
        button,
        hidden,
    ]
    assert find_child(app, ["Name", "VisibleOnScreen"], ["Save", False], 2).resolve_once() is hidden
    with pytest.raises(AmbiguousElementError):
        find_child(app, "Name", "Save", 2, strict=True).resolve_once()
    runtime.reset()


def test_plain_strings_on_managed_keys_compare_as_text():
    where = dict(
        to_locator(
            ["PersistId", "DataContext.Count", "IsVisible", "DataContext.Label", "WPFControlName"],
            [AsText("15"), AsText("True"), False, re.compile(r"^Order.*$"), "Save"],
        ).where
    )
    assert where["clr:PersistId"] == AsText("15")
    assert where["clr:DataContext.Count"] == AsText("True")
    assert where["clr:IsVisible"] is False
    # Wildcards stay patterns; identity properties and type facets stay exact.
    assert where["clr:DataContext.Label"].fullmatch("Order 7")
    assert dict(to_locator("ClrFullClassName", "A.B").where) == {"type:FullName": "A.B"}
    # Numbers and booleans passed natively keep their exact types.
    assert dict(to_locator(["Count", "Flag"], [3, True]).where) == {
        "clr:Count": 3,
        "clr:Flag": True,
    }
    translated = translate(
        to_locator("PersistId", AsText("15")),
        resolve_where(to_locator("PersistId", AsText("15")).where, "t"),
        None,
    )
    assert [(p.kind, p.value) for p in translated.predicates] == [("equalsText", "15")]


def test_nested_class_names_map_to_a_typed_path():
    cases = [
        ("DataContext.ClrClassName", "Order*", "type:Name@DataContext"),
        ("DataContext.ClrFullClassName", "A.B", "type:FullName@DataContext"),
        (
            "datacontext.items.item[0].clrclassname",
            "A.B",
            "clr:datacontext.items.item[0].clrclassname",
        ),
    ]
    for name, value, key in cases:
        locator = to_locator(name, value)
        assert list(dict(locator.where)) == [key], name


def test_indexed_property_names_are_accepted():
    locator = to_locator(["Items.Item[0].Name", "DataContext.Rows[3].Value"], ["a", AsText("5")])
    assert dict(locator.where) == {
        "clr:Items.Item[0].Name": "a",
        "clr:DataContext.Rows[3].Value": AsText("5"),
    }
    for bad in ("Items[]", "Items[x]", "Items[0]x", "[0]", "Items.[0]"):
        with pytest.raises(InvalidLocatorError):
            to_locator(bad, "x")


def test_app_level_results_are_parents_that_resolve_in_their_own_window(monkeypatch):
    """A dialog found from the application anchors its children, whatever the main window holds."""
    from fakes import FakeElement

    from wintestkit import runtime
    from wintestkit.app import App
    from wintestkit.engine import query
    from wintestkit.errors import ElementNotFoundError
    from wintestkit.finders import find, find_all_children, find_child

    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    main_edit = FakeElement("Edit", "Search", class_name="Edit")
    main = FakeElement("Window", "Orders", class_name="Window", children=[main_edit])
    dialog_edit = FakeElement("Edit", "File name", class_name="Edit")
    dialog_pane = FakeElement("Pane", "", class_name="Pane", children=[dialog_edit])
    dialog = FakeElement("Window", "Open", class_name="#32770", children=[dialog_pane])
    app = object.__new__(App)
    monkeypatch.setattr(app, "top_level_windows", lambda: [main, dialog])
    # The main window is not needed (and, here, not even available): the anchor is the dialog.
    monkeypatch.setattr(app, "main_window", lambda: pytest.fail("the main window was searched"))

    dlg = find_child(app, ["ClassName", "Name"], ["#32770", "Open"], 1)
    assert dlg.resolve_once() is dialog
    assert find_child(dlg, "ClassName", "Edit", 5).resolve_once() is dialog_edit
    assert find_child(dlg, "ClassName", "Pane", 1).resolve_once() is dialog_pane
    assert find_child(
        find_child(dlg, "ClassName", "Pane", 1), "ClassName", "Edit", 1
    ).resolve_once() is (dialog_edit)
    assert [e.resolve_once() for e in find_all_children(dlg, "ClassName", "Edit", None)] == [
        dialog_edit
    ]
    # find() includes the parent itself, found in the application rather than in the main window.
    assert find(dlg, "ClassName", "#32770", 1).resolve_once() is dialog
    # An App-level link that matches nothing fails there, naming the link, not the child.
    gone = find_child(app, "Name", "Nope", 1)
    with pytest.raises(ElementNotFoundError, match="Nope"):
        find_child(gone, "ClassName", "Edit", 1).resolve_once()
    runtime.reset()


def test_app_search_skips_unready_inspector(monkeypatch):
    from fakes import FakeElement

    from wintestkit import runtime
    from wintestkit.app import App
    from wintestkit.engine import query
    from wintestkit.engine import resolve as resolver
    from wintestkit.errors import ElementNotFoundError, InspectorUnavailableError
    from wintestkit.finders import find_child

    monkeypatch.setenv("WTK_BACKEND", "auto")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    main = FakeElement("Window", "Main", class_name="Main")
    dialog = FakeElement("Window", "Open", class_name="#32770")
    dialog.framework_id = "Win32"
    app = object.__new__(App)
    monkeypatch.setattr(app, "top_level_windows", lambda: [main, dialog])
    calls = []

    def unready(*args, **kwargs):
        calls.append(1)
        raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")

    monkeypatch.setattr(resolver, "route", unready)
    assert find_child(app, ["ClassName", "Name"], ["#32770", "Open"], 1).resolve_once() is dialog
    assert calls  # WPF windows use the object tree; the native dialog still resolves.
    calls.clear()
    with pytest.raises(ElementNotFoundError, match="inspector unavailable: The application didn't"):
        find_child(app, "Missing", "value", 1).resolve_once()
    assert calls
    runtime.reset()


def test_app_wait_reenumerates_late_popup(monkeypatch):
    from fakes import FakeElement

    from wintestkit import runtime
    from wintestkit.app import App
    from wintestkit.engine import query
    from wintestkit.finders import find_child

    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    main = FakeElement("Window", "Main")
    item = FakeElement("MenuItem", "Copy", class_name="MenuItem")
    popup = FakeElement("Menu", "Menu", children=[item])
    calls = []
    app = object.__new__(App)

    def windows():
        calls.append(1)
        return [main] if len(calls) == 1 else [main, popup]

    monkeypatch.setattr(app, "top_level_windows", windows)
    assert (
        find_child(app, ["ClassName", "Name"], ["MenuItem", "Copy"], 2).resolve(timeout=1) is item
    )
    assert len(calls) >= 2
    runtime.reset()


def test_wpf_identification_keys_use_managed_values():
    from wintestkit.finders import map_property

    assert dict(to_locator("WPFControlName", "name").where) == {"clr:Name": "name"}
    assert to_locator("AutomationId", "id").automation_id == "id"
    assert map_property("WPFControlName") == "clr:Name"
    assert map_property("WPFControlAutomationId") == "wpf:AutomationId"


def test_wpf_name_uia_mapping():
    from wintestkit.finders import map_property

    locator = to_locator("WPFControlName", "X")
    assert dict(locator.where) == {"clr:Name": "X"}
    assert locator.uia_form.automation_id == "X"
    assert not locator.uia_form.where
    wildcard = to_locator("WPFControlName", re.compile(r"^X.*$"))
    assert isinstance(dict(wildcard.where)["clr:Name"], re.Pattern)
    assert isinstance(wildcard.uia_form.automation_id, re.Pattern)
    assert map_property("WPFControlName", wpf=False) == "AutomationId"
    assert map_property("WPFControlAutomationId", wpf=False) == "AutomationId"


def test_cmp_conditions():
    from wintestkit.engine.conditions import parse_condition

    expected = {
        "cmpEqual": "==",
        "CMPNotEqual": "!=",
        "cmpLess": "<",
        "cmpLessOrEqual": "<=",
        "cmpGreater": ">",
        "cmpGreaterOrEqual": ">=",
        "cmpContains": "contains",
        "cmpNotContains": "not contains",
    }
    for name, operator in expected.items():
        assert parse_condition(name) == operator, name
    with pytest.raises(ValueError, match="supported condition"):
        parse_condition("cmpStartsWith")


def test_refresh_and_extended_finders(helper_tree):
    from wintestkit import find_child_ex, find_ex
    from wintestkit.finders import check_property, find, find_all_children, find_child

    page, group, first, _ = helper_tree
    assert find_child(page.container, "AutomationId", "Match1", 1, False).resolve_once() is first
    assert len(find_all_children(page.container, "ClassName", "Button", 1, False)) == 2
    assert find(page.container, "AutomationId", "Group", 1, False).resolve_once() is group
    assert find_child_ex(page.container, "AutomationId", "Match1", 1, True, 0).exists()
    missing = find_ex(page.container, "AutomationId", "Missing", 1, True, 0)
    assert not missing.exists()
    assert check_property(missing, "Exists", "cmpEqual", False, timeout=0)


def test_ambiguity_ignores_descendants(helper_tree, monkeypatch):
    from fakes import FakeElement

    from wintestkit.finders import _independent_match_count

    first = FakeElement("Group", "Save", children=[FakeElement("Text", "Save")])
    other = FakeElement("Group", "Save")
    assert _independent_match_count([first, first.children()[0]]) == 1
    assert _independent_match_count([first, first.children()[0], other]) == 2


def test_object_tree_ambiguity_parent_walk():
    from object_tree_fake import FakeInspector, Node

    from wintestkit.finders import _independent_match_count

    text = Node("TextBlock", "Save")
    first = Node("Label", "Save", "", text)
    other = Node("Label", "Save")
    Node("Panel", "", "", first, other)
    inspector = FakeInspector()
    assert _independent_match_count([inspector.element(first), inspector.element(text)]) == 1
    assert (
        _independent_match_count(
            [inspector.element(first), inspector.element(text), inspector.element(other)]
        )
        == 2
    )


def test_find_strict_includes_parent(helper_tree):
    from wintestkit.finders import find

    page, group, _, _ = helper_tree
    assert find(page.container, "AutomationId", "Group", strict=True).resolve_once() is group


def test_legacy_names_map_to_both_forms_without_plain_wildcards():
    locator = to_locator(["WndCaption", "WndClass", "ControlId"], ["&Open*", "Edit?", 42], depth=2)
    assert locator.tree == "windows"
    assert dict(locator.where) == {"WndCaption": "&Open*", "WndClass": "Edit?", "ControlId": 42}
    assert (locator.name, locator.class_name, locator.automation_id) == (None, None, None)


def test_label_wildcard_uses_agent_regex_grammar():
    from wintestkit.inspector.models import _regex_pattern

    locator = to_locator("Name", 'WPFObject("HwndSource: MainWindow", "Orders (A)+.?*")')
    pattern = dict(locator.where)["wpf:Text"]
    _regex_pattern(pattern.pattern.replace(r"\Z", r"\z"))
    assert pattern.fullmatch("Orders (A)+.12")
    assert not pattern.fullmatch("Orders A+X12")
