"""WPFObject and Window steps on a fake application: what they select, how they fail, how the
Name property and the label chains of the Spy resolve, and how navigation round-trips."""

from __future__ import annotations

import re

import pytest
from fakes import FakeElement
from object_tree_fake import FakeApp, Node

from wintestkit import expect, runtime
from wintestkit.app import App
from wintestkit.engine import query
from wintestkit.engine.locator import is_window_node
from wintestkit.errors import AmbiguousElementError, ElementNotFoundError, InvalidLocatorError
from wintestkit.finders import (
    check_property,
    find_child,
    from_label,
    to_locator,
    wait_property,
    window,
    wpf_object,
)
from wintestkit.labels import LabelSyntaxError


def build() -> dict[str, Node]:
    """A main window and a popup; the main view has a list, a grid and two buttons."""
    items = [
        Node("ListBoxItem", "Alpha"),
        Node("ListBoxItem", "Beta"),
        Node("ListBoxItem", ""),
        Node("ListBoxItem", "Beta"),
    ]
    rows = [
        Node("DataGridRow", "", "", Node("DataGridCell", f"r{row}c1"), Node("DataGridCell", ""))
        for row in range(1, 4)
    ]
    grid = Node("DataGrid", "", "grid", *rows)
    listbox = Node("ListBox", "", "list", *items)
    ok, cancel = Node("Button", "OK", "ok"), Node("Button", "Cancel")
    panel = Node("Grid", "", "", ok, cancel, listbox, grid, Node("TextBlock", "Done"))
    main = Node("MainView", "Main title", "", panel)
    popup = Node("PopupRoot", "", "", Node("ComboBoxItem", "One"), Node("ComboBoxItem", "Two"))
    return {"main": main, "popup": popup, "list": listbox, "grid": grid, "ok": ok, "cancel": cancel}


@pytest.fixture
def fake(monkeypatch):
    tree = build()
    fake = FakeApp(monkeypatch, tree["main"], tree["popup"])
    fake.tree = tree  # type: ignore[attr-defined]
    yield fake
    runtime.reset()


def root_of(fake: FakeApp):
    """The main view, reached the way a ported chain does it."""
    return fake.app.wpf_object("HwndSource: MainView", "Main*").wpf_object("MainView", "Main*")


# -- window nodes -----------------------------------------------------------------------------


def test_window_nodes_come_from_the_application(fake):
    node = fake.app.wpf_object("HwndSource: MainView", "Main*")
    assert fake.resolve(node) is fake.tree["main"]
    assert is_window_node(node.locator)
    # The text is the title and may use wildcards; the type is exact.
    assert (
        fake.resolve(fake.app.WPFObject("HwndSource: MainView", "Main title")) is fake.tree["main"]
    )
    with pytest.raises(ElementNotFoundError):
        fake.app.wpf_object("HwndSource: MainView", "Other*").resolve_once()
    with pytest.raises(ElementNotFoundError):
        fake.app.wpf_object("HwndSource: Main*", "*").resolve_once()
    # A popup is a window node with an empty text.
    popup = fake.app.wpf_object("HwndSource: PopupRoot", "")
    assert fake.resolve(popup) is fake.tree["popup"]
    assert fake.resolve(fake.app.wpf_object("HwndSource: PopupRoot", "*")) is fake.tree["popup"]


def test_window_node_ordinals_count_nodes_of_the_same_type(monkeypatch):
    first, second = Node("Dialog", "A"), Node("Dialog", "B")
    other = Node("Shell", "S")
    fake = FakeApp(monkeypatch, first, other, second)
    for text, index, expected in (("*", 1, first), ("*", 2, second), ("B", 2, second)):
        assert fake.resolve(fake.app.wpf_object("HwndSource: Dialog", text, index)) is expected
    # The ordinal selects whatever the text is (""), and the text is checked when given.
    assert fake.resolve(fake.app.wpf_object("HwndSource: Dialog", "", 2)) is second
    assert fake.resolve(fake.app.wpf_object("HwndSource: Dialog", 2)) is second
    with pytest.raises(ElementNotFoundError):
        fake.app.wpf_object("HwndSource: Dialog", "A", 2).resolve_once()
    with pytest.raises(ElementNotFoundError):
        fake.app.wpf_object("HwndSource: Dialog", "*", 3).resolve_once()
    assert fake.resolve(fake.app.wpf_object("HwndSource: Shell", "*", 1)) is other
    # Without an index the first node of the type with a matching title wins.
    assert fake.resolve(fake.app.wpf_object("HwndSource: Dialog", "*")) is first
    assert fake.resolve(fake.app.wpf_object("HwndSource: Dialog", "B")) is second
    with pytest.raises(AmbiguousElementError):
        fake.app.wpf_object("HwndSource: Dialog", "*", strict=True).resolve_once()


def test_the_child_of_a_window_node_is_its_root_visual(fake):
    root = fake.app.wpf_object("HwndSource: MainView", "Main*").wpf_object("MainView", "Main*")
    assert fake.resolve(root) is fake.tree["main"]
    assert (
        fake.resolve(fake.app.WPFObject("HwndSource: MainView", "*").WPFObject("MainView", "*"))
        is (fake.tree["main"])
    )
    button = root.wpf_object("Grid", "").wpf_object("Button", "OK")
    assert fake.resolve(button) is fake.tree["ok"]
    # Only the root visual is the node's child, not the root visual's children.
    with pytest.raises(ElementNotFoundError):
        fake.app.wpf_object("HwndSource: MainView", "*").wpf_object("Grid").resolve_once()
    # Window nodes exist only below an application; below one, only objects.
    with pytest.raises(ValueError, match="only be selected from an application"):
        root.wpf_object("HwndSource: MainView", "*")
    with pytest.raises(ValueError, match="selects a window node"):
        fake.app.wpf_object("MainView")
    with pytest.raises(ValueError, match="selects a window node"):
        fake.app.wpf_object("name")


# -- the selection rules ------------------------------------------------------------------------


@pytest.fixture
def list_box(fake):
    return root_of(fake).wpf_object("Grid", "").wpf_object("ListBox", "")


def item(fake, list_box, *args, **options):
    node = fake.resolve(list_box.wpf_object("ListBoxItem", *args, **options))
    return fake.tree["list"].children.index(node)  # position in the list


def test_an_index_picks_the_ordinal_and_checks_text_unless_empty_or_star(fake, list_box):
    # ListBoxItem ordinals: Alpha 1, Beta 2, "" 3, Beta 4.
    assert item(fake, list_box, "", 3) == 2
    assert item(fake, list_box, "*", 3) == 2
    assert item(fake, list_box, 3) == 2  # the Spy form for an empty text
    assert item(fake, list_box, None, 4) == 3
    assert item(fake, list_box, "Beta", 4) == 3
    assert item(fake, list_box, "Be*", 2) == 1
    with pytest.raises(ElementNotFoundError):
        list_box.wpf_object("ListBoxItem", "Beta", 1).resolve_once()  # item 1 is Alpha
    with pytest.raises(ElementNotFoundError):
        list_box.wpf_object("ListBoxItem", "", 5).resolve_once()


def test_without_an_index_the_first_child_with_matching_text_wins(fake, list_box):
    assert item(fake, list_box, "*") == 0  # any text: the first item
    assert item(fake, list_box, "") == 2  # empty text only
    assert item(fake, list_box, "Beta") == 1  # two match; the first wins, silently
    assert item(fake, list_box, "B?ta") == 1
    assert item(fake, list_box, "*a") == 0
    with pytest.raises(AmbiguousElementError):
        list_box.wpf_object("ListBoxItem", "Beta", strict=True).resolve_once()
    assert (
        fake.resolve(list_box.wpf_object("ListBoxItem", "Alpha", strict=True))
        is (fake.tree["list"].children[0])
    )


def test_one_argument_is_the_x_name_of_a_direct_child(fake):
    grid = root_of(fake).wpf_object("Grid", "")
    assert fake.resolve(grid.wpf_object("ok")) is fake.tree["ok"]
    assert fake.resolve(grid.wpf_object("li*")) is fake.tree["list"]
    # A type name is not an x:Name, and only direct children count.
    with pytest.raises(ElementNotFoundError):
        grid.wpf_object("Button").resolve_once()
    with pytest.raises(ElementNotFoundError):
        root_of(fake).wpf_object("ok").resolve_once()


def test_grid_cells_chain_row_and_column(fake):
    grid = root_of(fake).wpf_object("Grid", "").wpf_object("grid")
    cell = grid.WPFObject("DataGridRow", "", 2).WPFObject("DataGridCell", "*", 1)
    assert fake.resolve(cell).text == "r2c1"
    assert fake.resolve(
        grid.WPFObject("DataGridRow", "", 3).WPFObject("DataGridCell", "r3c1")
    ).text == ("r3c1")
    assert (
        fake.resolve(grid.wpf_object("DataGridRow", 1).wpf_object("DataGridCell", "", 2)).text == ""
    )


def test_a_combo_popup_is_a_window_node_of_its_own(fake):
    item_two = (
        fake.app.WPFObject("HwndSource: PopupRoot", "")
        .WPFObject("PopupRoot", "")
        .WPFObject("ComboBoxItem", "Two")
    )
    assert fake.resolve(item_two).text == "Two"


def test_not_found_lists_the_children_of_that_type(fake, list_box):
    missing = list_box.wpf_object("ListBoxItem", "Gamma")
    with pytest.raises(ElementNotFoundError) as raised:
        missing.resolve_once()
    message = str(raised.value)
    assert 'children of type "ListBoxItem": #1 "Alpha", #2 "Beta", #3 "", #4 "Beta"' in message
    wrong_type = list_box.wpf_object("TreeViewItem", "x")
    with pytest.raises(ElementNotFoundError, match='no children of type "TreeViewItem"') as raised:
        wrong_type.resolve_once()
    assert '"ListBoxItem"' in str(raised.value)
    with pytest.raises(ElementNotFoundError, match="children with an x:Name"):
        root_of(fake).wpf_object("Grid", "").wpf_object("nothing").resolve_once()
    # An application lists its window nodes.
    with pytest.raises(
        ElementNotFoundError, match=r'children of type "HwndSource: MainView": #1 "Main title"'
    ):
        fake.app.wpf_object("HwndSource: MainView", "x").resolve_once()


def test_a_step_is_named_by_its_chain_and_the_error_names_it_once(fake, list_box):
    missing = list_box.wpf_object("ListBoxItem", "Gamma")
    assert missing.qualname == (
        'WPFObject("HwndSource: MainView", "Main*").…'
        '.WPFObject("ListBox", "").WPFObject("ListBoxItem", "Gamma")'
    )
    with pytest.raises(ElementNotFoundError) as raised:
        missing.resolve_once()
    assert raised.value.subject == missing.qualname
    message = str(raised.value)
    assert message.startswith(f"Couldn't find {missing.qualname}")
    assert message.count('WPFObject("ListBoxItem", "Gamma")') == 1


def test_a_step_under_a_page_component_is_named_after_the_component(fake):
    from wintestkit.model import Element, Page

    class ListArea(Page):
        root = Element("WPFControlName", "list")

    class Main(Page):
        area = ListArea()

    step = wpf_object(Main(fake.app).area, "ListBoxItem", "Gamma")
    assert step.qualname.endswith('.Main.area.WPFObject("ListBoxItem", "Gamma")')


def test_results_are_lazy_and_resolve_again(fake, list_box):
    step = list_box.wpf_object("ListBoxItem", "Gamma")
    assert not step.exists()
    fake.tree["list"].children.append(Node("ListBoxItem", "Gamma"))
    assert fake.resolve(step) is fake.tree["list"].children[-1]
    assert step.exists()


# -- the Name property --------------------------------------------------------------------------


def test_name_matches_any_object_within_depth_by_its_label_step(fake):
    found = find_child(
        fake.app,
        ["ClrClassName", "WPFControlText"],
        ["HwndSource: MainView", re.compile("^Title.*$", re.DOTALL)],
        2,
    )
    assert not found.exists()
    found = find_child(
        fake.app,
        ["ClrClassName", "WPFControlText"],
        ["HwndSource: MainView", re.compile("^Main.*$", re.DOTALL)],
        2,
    )
    assert fake.resolve(found) is fake.tree["main"]
    # Deeper objects, with the same rules as the step.
    assert (
        fake.resolve(
            find_child(fake.app, ["ClrClassName", "WPFControlText"], ["Button", "Cancel"], 4)
        )
        is (fake.tree["cancel"])
    )
    assert not find_child(
        fake.app, ["ClrClassName", "WPFControlText"], ["Button", "Cancel"], 3
    ).exists()
    assert fake.resolve(find_child(fake.app, "WPFControlName", "ok", 4)) is fake.tree["ok"]
    by_ordinal = find_child(
        fake.app,
        ["ClrClassName", "WPFControlText", "WPFControlOrdinalNo"],
        ["ListBoxItem", "Beta", 4],
        None,
    )
    assert fake.resolve(by_ordinal) is fake.tree["list"].children[3]
    empty = find_child(fake.app, ["ClrClassName", "WPFControlText"], ["ListBoxItem", ""], None)
    assert fake.resolve(empty) is fake.tree["list"].children[2]
    # From an element, depth counts below it.
    list_node = root_of(fake)
    assert (
        fake.resolve(find_child(list_node, ["ClrClassName", "WPFControlText"], ["Button", "OK"], 2))
        is (fake.tree["ok"])
    )


def test_finder_name_and_other_properties_are_exact():
    locator = to_locator(["Name", "WPFControlName", "IsVisible"], ["OK", "ident", True])
    assert locator.name == "OK"
    assert dict(locator.where) == {"clr:Name": "ident", "clr:IsVisible": True}
    assert locator.uia_form.name == "OK"


# -- window steps -------------------------------------------------------------------------------


def uia_app(monkeypatch, windows):
    app = object.__new__(App)
    app.process_name = "DemoApp.exe"
    monkeypatch.setattr(app, "top_level_windows", lambda: windows)
    return app


def fake_hwnds(monkeypatch, roots):
    from types import SimpleNamespace

    from wintestkit.uia import element, win32

    nodes = {}

    def visit(node):
        if node.native_window_handle:
            nodes[node.native_window_handle] = node
        for child in node.children_list:
            visit(child)

    for root in roots:
        visit(root)

    class Backend:
        def read(self, hwnd):
            node = nodes.get(hwnd)
            if node is None:
                return None
            return SimpleNamespace(
                class_name=node.class_name,
                text=node.name,
                parent=node._parent.native_window_handle if node._parent else 0,
            )

    monkeypatch.setattr(win32, "Win32WindowBackend", Backend)
    monkeypatch.setattr(
        win32,
        "child_windows",
        lambda hwnd, depth=None: [
            child.native_window_handle
            for child in nodes[hwnd].children_list
            if child.native_window_handle
        ],
    )
    monkeypatch.setattr(element, "from_handle", lambda hwnd: nodes[hwnd])
    return nodes


@pytest.fixture
def dialogs(monkeypatch):
    """A Win32 dialog with its child windows, and a second dialog of the same class."""
    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    ok = FakeElement("Button", "OK", class_name="Button")
    cancel = FakeElement("Button", "&Cancel", class_name="Button")
    first_edit = FakeElement("Edit", "", class_name="Edit")
    second_edit = FakeElement("Edit", "hello", class_name="Edit")
    third_edit = FakeElement("Edit", "hello", class_name="Edit")
    save = FakeElement(
        "Window",
        "Save As",
        class_name="#32770",
        children=[ok, first_edit, cancel, second_edit, third_edit],
    )
    other = FakeElement("Window", "Open", class_name="#32770")
    fake_hwnds(monkeypatch, [save, other])
    yield SimpleNamespace_(
        app=uia_app(monkeypatch, [save, other]),
        save=save,
        other=other,
        ok=ok,
        cancel=cancel,
        edits=[first_edit, second_edit, third_edit],
    )
    runtime.reset()


class SimpleNamespace_:
    def __init__(self, **values):
        self.__dict__.update(values)


def test_window_from_an_application_matches_class_caption_and_index(dialogs):
    app = dialogs.app
    assert window(app, "#32770", "Save As").resolve_once() is dialogs.save
    assert window(app, "#32770", "Op*").resolve_once() is dialogs.other
    assert window(app, "#32770").resolve_once() is dialogs.save  # the first of the class
    assert window(app, "#32770", "", 2).resolve_once() is dialogs.other
    assert window(app, "#32770", 2).resolve_once() is dialogs.other
    assert window(app, "#32770", "Open", 2).resolve_once() is dialogs.other
    with pytest.raises(ElementNotFoundError, match="name does not match"):
        window(app, "#32770", "Save As", 2).resolve_once()  # the second dialog is Open
    with pytest.raises(ElementNotFoundError):
        window(app, "#32770", "*", 3).resolve_once()
    with pytest.raises(AmbiguousElementError):
        window(app, "#32770", strict=True).resolve_once()
    assert App.Window is App.window  # the ported spelling is on the application too


def test_window_children_count_siblings_of_the_class_in_child_order(dialogs):
    dialog = window(dialogs.app, "#32770", "Save*")
    assert dialog.window("Button", "OK").resolve_once() is dialogs.ok
    assert dialog.Window("Button", "Cancel").resolve_once() is dialogs.cancel  # mnemonic
    assert dialog.Window("Button", "Cancel", 2).resolve_once() is dialogs.cancel
    assert dialog.window("Button", "", 2).resolve_once() is dialogs.cancel
    assert dialog.window("Edit").resolve_once() is dialogs.edits[0]
    assert dialog.window("Edit", "hello", 2).resolve_once() is dialogs.edits[1]
    assert dialog.window("Edit", "hello", 3).resolve_once() is dialogs.edits[2]
    assert dialog.window("Edit", "hel*").resolve_once() is dialogs.edits[1]
    assert dialog.window("Edit", "").resolve_once() is dialogs.edits[0]
    with pytest.raises(ElementNotFoundError) as raised:
        dialog.window("Edit", "hello", 1).resolve_once()  # the first Edit has no caption
    assert "name does not match" in str(raised.value)
    with pytest.raises(ElementNotFoundError, match='windows of class "Edit": #1 "", #2 "hello"'):
        dialog.window("Edit", "nope").resolve_once()
    with pytest.raises(ElementNotFoundError, match="no windows of class"):
        dialog.window("Static").resolve_once()
    # Windows below an index and caption are resolved through the checked parent.
    parent = window(dialogs.app, "#32770", "Save As", 2)
    with pytest.raises(ElementNotFoundError):
        parent.window("Button", "OK").resolve_once()
    assert window(dialogs.app, "#32770", "Save As", 1).resolve_once() is dialogs.save


def test_labels_parse_into_the_same_elements(dialogs, monkeypatch):
    label = 'Process("DemoApp.exe").Window("#32770", "Save As").Window("Edit", "hello", 3)'
    assert from_label(dialogs.app, label).resolve_once() is dialogs.edits[2]
    chain = "Sys.Process('DemoApp.exe').Window('#32770', 'Save*'). Window('Button', 2)"
    assert from_label(dialogs.app, chain).resolve_once() is dialogs.cancel
    # Without a process the label starts at the parent; with one, the application is attached.
    assert from_label(dialogs.app, 'Window("#32770", "Open")').resolve_once() is dialogs.other
    monkeypatch.setattr(
        App, "attach", staticmethod(lambda process=None, pid=None, companions=(): dialogs.app)
    )
    assert from_label(None, 'Process("DemoApp.exe").Window("#32770", 2)').resolve_once() is (
        dialogs.other
    )
    with pytest.raises(ValueError, match="needs a parent"):
        from_label(None, 'Window("#32770")')
    with pytest.raises(LabelSyntaxError, match="position 11"):
        from_label(dialogs.app, 'Window("a" "b")')


def test_steps_below_a_bound_window_or_a_page(fake, monkeypatch):
    from wintestkit import Page, Window, finders
    from wintestkit.engine import resolve as resolver

    first = fake.windows[0]
    monkeypatch.setattr(resolver, "resolve_window", lambda app, wl: first)
    monkeypatch.setattr(finders, "resolve_window", lambda app, wl: first)
    monkeypatch.setattr(finders, "route", fake.route)

    class MainPage(Page):
        window = Window("Name", "Main*")

    page = MainPage(fake.app)
    # Below a window, the root visual is the first object-tree level.
    root = page.window.wpf_object("MainView", "Main*")
    assert fake.resolve(root) is fake.tree["main"]
    assert (
        fake.resolve(page.window.WPFObject("MainView", "Main*").WPFObject("Grid", ""))
        is (fake.tree["main"].children[0])
    )
    assert (
        fake.resolve(from_label(page, 'WPFObject("MainView", "*").WPFObject("Grid", "")'))
        is (fake.tree["main"].children[0])
    )
    assert fake.resolve(wpf_object(page, "MainView", "Main title")) is fake.tree["main"]
    with pytest.raises(ElementNotFoundError) as raised:
        page.window.wpf_object("Nope", "*").resolve_once()
    assert 'no children of type "Nope"; its children have the types "MainView"' in str(raised.value)
    assert root.parent is not None and is_window_node(root.parent.locator)
    assert [child.label for child in root.children()] == ['WPFObject("Grid", "")']


def test_single_argument_window_node_round_trip(fake):
    from wintestkit import labels

    text = 'WPFObject("HwndSource: MainView")'
    assert fake.resolve(from_label(fake.app, text)) is fake.tree["main"]
    assert labels.parse_step(labels.format_step(labels.parse_step(text))) == labels.parse_step(text)
    assert labels.object_spec("MainView").name == "MainView"


def test_label_uses_name_text_and_explicit_finder_uses_full_text(fake):
    scroll = Node("ScrollViewer", "System.Windows.Controls.ItemsControl Items.Count:11")
    scroll.name_text = ""
    panel = fake.tree["main"].children[0]
    panel.children.append(scroll)
    scroll.parent = panel
    assert (
        fake.resolve(root_of(fake).wpf_object("Grid", "").wpf_object("ScrollViewer", "", 1))
        is scroll
    )
    assert (
        fake.resolve(
            find_child(fake.app, ["ClrClassName", "WPFControlOrdinalNo"], ["ScrollViewer", 1], None)
        )
        is scroll
    )
    assert fake.resolve(find_child(root_of(fake), "WPFControlText", scroll.text, None)) is scroll


@pytest.mark.parametrize("all_matches", [False, True])
def test_app_found_grid_navigation(fake, all_matches):
    from wintestkit.finders import find_all_children

    grid = (
        find_all_children(fake.app, "WPFControlName", "grid", 30)[0]
        if all_matches
        else find_child(fake.app, "WPFControlName", "grid", 30)
    )
    assert fake.resolve(grid) is fake.tree["grid"]
    assert fake.resolve(grid.WPFObject("DataGridRow", "", 2)) is fake.tree["grid"].children[1]
    assert grid.child_count == 3
    assert len(grid.children()) == 3
    assert grid.parent is not None
    assert grid.label == 'WPFObject("grid")'
    assert fake.resolve(from_label(fake.app, grid.full_name)) is fake.tree["grid"]
    assert (
        fake.resolve(find_child(grid, "ClrClassName", "DataGridCell", 3))
        is fake.tree["grid"].children[0].children[0]
    )


def test_native_window_hidden_from_uia_has_a_label(monkeypatch):
    from wintestkit.engine import objects
    from wintestkit.uia import win32

    edit = FakeElement("Edit", "", class_name="Edit")
    combo = FakeElement("ComboBox", "", class_name="ComboBox", children=[edit])
    hidden = FakeElement("Pane", "", class_name="ComboBoxEx32", children=[combo])
    dialog = FakeElement("Window", "Open", class_name="#32770", children=[hidden])
    fake_hwnds(monkeypatch, [dialog])
    # The HWND exists, but UI Automation omits it from the dialog's children.
    monkeypatch.setattr(dialog, "children", lambda: [])
    app = uia_app(monkeypatch, [dialog])
    assert objects.own_step(app, hidden).kind == "Window"
    label = 'Window("#32770", "Open", 1).Window("ComboBoxEx32", "", 1).Window("ComboBox", "", 1).Window("Edit", "", 1)'
    assert from_label(app, label).resolve_once() is edit
    assert (
        from_label(
            app,
            ".".join(
                __import__("wintestkit.labels", fromlist=["format_step"]).format_step(step)
                for step in objects.label_chain(app, edit)
            ),
        ).resolve_once()
        is edit
    )
    assert win32.child_windows(dialog.native_window_handle, depth=1) == [
        hidden.native_window_handle
    ]


@pytest.mark.parametrize("prefix", ["Sys.Process", "Process"])
@pytest.mark.parametrize("quote", ["'", '"'])
def test_process_only_label_reports_application(fake, prefix, quote):
    label = f"{prefix}({quote}Orders{quote})"
    with pytest.raises(ValueError, match=r"names only the application.*finders\.process"):
        from_label(fake.app, label)
    with pytest.raises(ValueError, match=r"names only the application.*finders\.process"):
        from_label(None, label)


def test_window_node_class_finders_and_reads(fake, monkeypatch):
    from wintestkit.engine import resolve as resolver
    from wintestkit.engine.wpf_resolve import QueryMatches

    monkeypatch.setattr(resolver, "matches_root", lambda *args: False)
    monkeypatch.setattr(resolver, "wpf_query", lambda *args, **kwargs: QueryMatches())
    full = "System.Windows.Interop.HwndSource"
    node = find_child(
        fake.app, ["Name", "ClrFullClassName"], ['WPFObject("HwndSource: MainView")', full], 20
    )
    assert fake.resolve(node) is fake.tree["main"]
    assert node.get("ClrClassName") == "HwndSource"
    assert node.get("ClrFullClassName") == full
    assert check_property(node, "ClrClassName", "equal", "HwndSource", timeout=0)
    assert wait_property(node, "ClrFullClassName", full, 0)
    expect(node, timeout=0).to_have_property("ClrFullClassName", full)
    assert fake.resolve(find_child(fake.app, "ClrFullClassName", full, 30)) is fake.tree["main"]
    assert (
        fake.resolve(find_child(fake.app, "ClrFullClassName", re.compile("HwndSource$"), 30))
        is fake.tree["main"]
    )
    with pytest.raises(InvalidLocatorError, match="only once"):
        find_child(
            fake.app, ["Name", "ClrClassName"], ['WPFObject("HwndSource: MainView")', "Other"], 20
        )


@pytest.mark.parametrize(
    ("property_name", "value"),
    [("ClrClassName", "HwndSource"), ("ClrFullClassName", "System.Windows.Interop.HwndSource")],
)
def test_class_found_window_node_navigation(fake, monkeypatch, property_name, value):
    from wintestkit.engine import resolve as resolver
    from wintestkit.engine.wpf_resolve import QueryMatches

    def matches_root(root, conditions):
        return not any(c.key == "type:FullName" for c in conditions) and fake.matches_root(
            root, conditions
        )

    def query(root, locator, **kwargs):
        if any(key == "type:FullName" for key, _ in locator.where):
            return QueryMatches()
        return fake.query(root, locator, **kwargs)

    monkeypatch.setattr(resolver, "matches_root", matches_root)
    monkeypatch.setattr(resolver, "wpf_query", query)
    node = find_child(fake.app, property_name, value, 30)
    assert fake.resolve(node) is fake.tree["main"]
    assert is_window_node(node.locator)
    children = node.children()
    assert len(children) == node.child_count == 1
    assert fake.resolve(children[0]) is fake.tree["main"]
    assert fake.resolve(node.WPFObject("MainView", "Main title")) is fake.tree["main"]
    assert node.label == 'WPFObject("HwndSource: MainView", "Main title")'
    assert node.parent is None
    assert node.get("ClrFullClassName") == "System.Windows.Interop.HwndSource"
    assert fake.resolve(find_child(node, "ClrClassName", "MainView", 1)) is fake.tree["main"]
    with pytest.raises(ElementNotFoundError):
        find_child(node, "ClrClassName", "Grid", 1).resolve_once()


def test_regex_class_is_not_window_node():
    from dataclasses import replace

    locator = replace(to_locator("ClrFullClassName", re.compile("HwndSource$")), app_scope=True)
    assert not is_window_node(locator)


def test_window_search_from_parent_without_handle(dialogs):
    from wintestkit.engine.locator import Locator
    from wintestkit.engine.resolve import _window_query

    parent = FakeElement("Pane", "virtual")
    parent.native_window_handle = 0
    parent._parent = dialogs.save
    assert _window_query(parent, Locator(class_name="Button", tree="windows", depth=1)) == [
        dialogs.ok,
        dialogs.cancel,
    ]


def test_page_windows_tree_full_name_round_trips(dialogs):
    from wintestkit import Element, Page, Window

    class DialogPage(Page):
        window = Window("Name", "Save As")
        edit = Element("ClassName", "Edit", tree="windows", depth=1, index=1)

    page = DialogPage(dialogs.app)
    assert page.edit.resolve_once() is dialogs.edits[1]
    assert from_label(dialogs.app, page.edit.full_name).resolve_once() is dialogs.edits[1]


def test_long_label_chain_walks_once_and_reuses_failing_parent(monkeypatch):
    from wintestkit.engine import resolve as resolver

    node = Node("Leaf", "available")
    for _ in range(34):
        node = Node("Panel", "", "", node)
    fake = FakeApp(monkeypatch, Node("MainView", "Title", "", node))
    calls = []
    original = resolver._app_walk

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(resolver, "_app_walk", counted)
    monkeypatch.setattr(resolver, "_hosting_window", lambda *args: pytest.fail("mapped UIA"))
    prefix = 'WPFObject("HwndSource: MainView", "Title").WPFObject("MainView", "Title")'
    success = prefix + '.WPFObject("Panel", "")' * 22
    assert fake.resolve(from_label(fake.app, success)) is not None
    assert len(calls) == 1
    calls.clear()
    failing = prefix + '.WPFObject("Panel", "")' * 14
    failing += '.WPFObject("Panel", "missing")' + '.WPFObject("Panel", "")' * 19
    with pytest.raises(ElementNotFoundError) as raised:
        from_label(fake.app, failing).resolve_once()
    assert len(calls) == 1
    assert 'children of type "Panel": #1 ""' in str(raised.value)
    assert "missing" in str(raised.value)
    runtime.reset()


def test_find_child_native_window_properties(dialogs, monkeypatch):
    from wintestkit.errors import InvalidLocatorError
    from wintestkit.finders import find_child
    from wintestkit.uia import win32

    original = win32.Win32WindowBackend

    class Backend(original):
        def read(self, hwnd):
            raw = super().read(hwnd)
            if raw is not None:
                raw.control_id = 1 if hwnd == dialogs.ok.native_window_handle else 0
            return raw

    monkeypatch.setattr(win32, "Win32WindowBackend", Backend)
    assert find_child(dialogs.app, "WndCaption", "Open", 30).resolve_once() is dialogs.other
    dialog = find_child(dialogs.app, "WndCaption", "Save As", 30)
    assert find_child(dialog, "WndClass", "Edit", 10).resolve_once() is dialogs.edits[0]
    for control_id in (1, "1"):
        assert (
            find_child(dialog, ["WndClass", "ControlId"], ["Button", control_id], 10).resolve_once()
            is dialogs.ok
        )
    with pytest.raises(InvalidLocatorError, match="Cannot combine native window properties"):
        find_child(dialogs.app, ["WndCaption", "ClrClassName"], ["Open", "Window"], 30)


def test_native_caption_finds_wpf_window_and_ignores_wpf_text(dialogs):
    from wintestkit.finders import find_child

    dialogs.save.framework_id = "WPF"
    dialogs.edits[0].name = "Open"
    dialogs.edits[0].native_window_handle = 0  # A managed WPF element, not an HWND.
    assert find_child(dialogs.app, "WndCaption", "Open", 30).resolve_once() is dialogs.other
    assert find_child(dialogs.app, "WndCaption", "Save As", 30).resolve_once() is dialogs.save
