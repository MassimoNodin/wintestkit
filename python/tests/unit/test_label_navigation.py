"""parent, children, child_count, label and full_name: they walk the tree and round-trip."""

from __future__ import annotations

import pytest
from fakes import FakeElement
from object_tree_fake import FakeApp, Node
from technical_support import raises_technical
from test_label_steps import build, uia_app

from wintestkit import runtime
from wintestkit.engine import query
from wintestkit.engine.locator import is_window_node
from wintestkit.errors import InspectorLimitError
from wintestkit.finders import from_label, window
from wintestkit.labels import parse_label

PROCESS = 'Process("Demo.exe")'
MAIN = 'WPFObject("HwndSource: MainView", "Main title").WPFObject("MainView", "Main title")'


@pytest.fixture
def fake(monkeypatch):
    tree = build()
    fake = FakeApp(monkeypatch, tree["main"], tree["popup"])
    fake.tree = tree  # type: ignore[attr-defined]
    yield fake
    runtime.reset()


def main_view(fake: FakeApp):
    return from_label(fake.app, MAIN)


def test_labels_and_full_names_of_objects(fake):
    root = main_view(fake)
    grid = root.wpf_object("Grid", "")
    assert grid.label == 'WPFObject("Grid", "")'
    assert grid.full_name == f'{PROCESS}.{MAIN}.WPFObject("Grid", "")'
    assert grid.wpf_object("ok").label == 'WPFObject("ok")'  # an x:Name no sibling shares
    assert grid.wpf_object("Button", "Cancel").label == 'WPFObject("Button", "Cancel")'
    box = grid.wpf_object("ListBox", "")
    labels = [item.label for item in box.children()]
    assert labels == [
        'WPFObject("ListBoxItem", "Alpha")',
        'WPFObject("ListBoxItem", "Beta", 2)',  # the ordinal counts every ListBoxItem
        'WPFObject("ListBoxItem", "")',  # the only item with an empty text
        'WPFObject("ListBoxItem", "Beta", 4)',
    ]
    assert box.child_count == 4
    assert box.children()[1].full_name.endswith(
        '.WPFObject("list").WPFObject("ListBoxItem", "Beta", 2)'
    )


@pytest.fixture
def hosted(fake, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.inspector.models import ObjectRef
    from wintestkit.uia import win32

    first, second = Node("Plot", "", "plot"), Node("Plot", "", "plot")
    inner = Node("Panel", "", "inner")
    second.children.append(inner)
    inner.parent = second
    root = fake.tree["main"]
    for control in (first, second):
        host = Node("Host", "", "", control)
        host.parent = root
        root.children.append(host)
    controls = {id(first): 1, id(second): 2, id(inner): 2}
    monkeypatch.setattr(
        ObjectRef,
        "is_winforms",
        property(lambda ref: id(fake.inspector.nodes[ref.object_id]) in controls),
    )
    monkeypatch.setattr(
        WpfElement,
        "managed_window_handle",
        property(lambda element: controls.get(id(fake.inspector.node_of(element)), 0)),
    )
    monkeypatch.setattr(win32, "hosted_adapter_index", lambda handle: handle or None)
    return first, second, inner


def test_hosted_adapter_navigation_and_round_trip(fake, hosted):
    _, second, inner = hosted
    prefix = 'WPFObject("HwndSource: MainView", "Main title")'
    adapter = '.WinFormsObject("WinFormsAdapter", "", 2)'
    bound = from_label(fake.app, prefix + adapter + '.WinFormsObject("plot")')
    assert fake.resolve(bound) is second
    assert bound.label.startswith(adapter[1:])
    child = from_label(
        fake.app, prefix + adapter + '.WinFormsObject("plot").WinFormsObject("inner")'
    )
    assert fake.resolve(child) is inner
    assert fake.resolve(from_label(fake.app, child.full_name)) is inner
    assert adapter in child.full_name


def test_hosted_adapter_errors(fake, hosted):
    prefix = 'WPFObject("HwndSource: MainView", "Main title")'
    from wintestkit.errors import ElementNotFoundError

    with pytest.raises(ElementNotFoundError, match=r"index 3.*\[1, 2\]"):
        from_label(
            fake.app, prefix + '.WinFormsObject("WinFormsAdapter", "", 3).WinFormsObject("plot")'
        )
    with pytest.raises(ValueError, match="must be followed by a WinForms control step"):
        from_label(fake.app, prefix + '.WinFormsObject("WinFormsAdapter", "", 2)')


def test_legacy_full_name_round_trips(fake):
    text = (
        'Sys.Process("dEmO").WPFObject("HwndSource: MainView", "Main title")'
        '.WPFObject("MainView", "Main title", 1).WPFObject("Grid", "", 1)'
    )
    parsed = parse_label(text)
    assert parsed.process == "dEmO"
    assert str(parsed.steps[-1]) == 'WPFObject("Grid", "", 1)'
    assert fake.resolve(from_label(fake.app, text)) is fake.tree["main"].children[0]


def test_every_element_round_trips_through_its_full_name(fake):
    root = main_view(fake)
    seen = 0

    def visit(bound, node: Node, parent: Node | None) -> None:
        nonlocal seen
        seen += 1
        assert fake.resolve(bound) is node
        # full_name parses back to the same element, with the application or by process name.
        name = bound.full_name
        assert parse_label(name).process == "Demo.exe"
        assert fake.resolve(from_label(fake.app, name)) is node
        assert bound.label == str(parse_label(name).steps[-1])
        # parent: the element above, and the window node above a root visual.
        up = bound.parent
        assert up is not None
        if parent is not None:
            assert fake.resolve(up) is parent
        else:
            assert is_window_node(up.locator)
        # children: bound elements that re-resolve by their own step, in order.
        kids = bound.children()
        assert bound.child_count == len(kids) == len(node.children)
        for child_bound, child in zip(kids, node.children, strict=True):
            visit(child_bound, child, node)

    visit(root, fake.tree["main"], None)
    assert seen == len(fake.tree["main"].preorder())


def test_a_window_node_has_the_root_visual_as_its_only_child(fake):
    node = fake.app.wpf_object("HwndSource: MainView", "*")
    assert node.label == 'WPFObject("HwndSource: MainView", "Main title")'
    assert node.full_name == f'{PROCESS}.WPFObject("HwndSource: MainView", "Main title")'
    assert node.parent is None
    assert node.child_count == 1
    (only,) = node.children()
    assert fake.resolve(only) is fake.tree["main"]
    assert only.label == 'WPFObject("MainView", "Main title")'
    parent = only.parent
    assert parent is not None and is_window_node(parent.locator)
    assert fake.resolve(from_label(fake.app, node.full_name)) is fake.tree["main"]
    popup = fake.app.wpf_object("HwndSource: PopupRoot", "")
    assert popup.label == 'WPFObject("HwndSource: PopupRoot", "")'
    assert popup.children()[0].children()[1].label == 'WPFObject("ComboBoxItem", "Two")'


def test_window_nodes_of_the_same_type_are_told_apart_by_ordinal(monkeypatch):
    one, two, three = Node("Dialog", "Same"), Node("Dialog", "Same"), Node("Dialog", "Other")
    fake = FakeApp(monkeypatch, one, two, three)
    labels = [fake.app.wpf_object("HwndSource: Dialog", "*", index).label for index in (1, 2, 3)]
    assert labels == [
        'WPFObject("HwndSource: Dialog", "Same", 1)',
        'WPFObject("HwndSource: Dialog", "Same", 2)',
        'WPFObject("HwndSource: Dialog", "Other")',
    ]
    for index, node in enumerate((one, two, three), start=1):
        bound = fake.app.wpf_object("HwndSource: Dialog", "*", index)
        assert fake.resolve(from_label(fake.app, bound.full_name)) is node
    runtime.reset()


def test_an_element_found_elsewhere_still_names_itself_from_the_process(fake):
    from wintestkit.finders import find_child

    found = find_child(fake.app, ["ClrClassName", "WPFControlOrdinalNo"], ["Button", 2], 4)
    assert found.full_name.endswith('.WPFObject("Grid", "").WPFObject("Button", "Cancel")')
    assert found.parent is not None and fake.resolve(found.parent) is fake.tree["cancel"].parent
    # An unreadable text still has a label: the ordinal.
    fake.tree["cancel"].text = None
    assert found.label == 'WPFObject("Button", 2)'


def test_children_beyond_one_query_say_so(fake, monkeypatch):
    from wintestkit.engine import objects

    def incomplete(root, locator, **kwargs):
        result = fake.query(root, locator, **kwargs)
        result.complete = False
        return result

    monkeypatch.setattr(objects, "query", incomplete)
    with raises_technical(InspectorLimitError, "more object-tree children") as caught:
        main_view(fake).child_count  # noqa: B018
    assert str(caught.value) == (
        "The element has more children than one search returns. "
        "Address the child with a label or find_child."
    )


# -- child windows --------------------------------------------------------------------------


@pytest.fixture
def dialog(monkeypatch):
    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    children = [
        FakeElement("Button", "OK", class_name="Button"),
        FakeElement("Edit", "", class_name="Edit"),
        FakeElement("Edit", "hello", class_name="Edit"),
        FakeElement("Edit", "hello", class_name="Edit"),
        FakeElement("Pane", "no handle"),  # no class: not a window
    ]
    children[-1].native_window_handle = 0
    save = FakeElement("Window", "Save As", class_name="#32770", children=children)
    other = FakeElement("Window", "Open", class_name="#32770")
    from tests.unit.test_label_steps import fake_hwnds

    fake_hwnds(monkeypatch, [save, other])
    yield uia_app(monkeypatch, [save, other]), save, children
    runtime.reset()


def test_child_windows_are_labelled_by_class_caption_and_index(dialog):
    app, save, children = dialog
    top = window(app, "#32770", "Save*")
    assert top.label == 'Window("#32770", "Save As")'
    assert top.full_name == 'Process("DemoApp.exe").Window("#32770", "Save As")'
    assert top.parent is None
    assert top.child_count == 4  # the pane has no window handle
    kids = top.children()
    assert [kid.label for kid in kids] == [
        'Window("Button")',
        'Window("Edit", "", 1)',
        'Window("Edit", "hello", 2)',
        'Window("Edit", "hello", 3)',
    ]
    for kid, element in zip(kids, children, strict=False):
        assert kid.resolve_once() is element
        again = from_label(app, kid.full_name)
        assert again.resolve_once() is element
        parent = kid.parent
        assert parent is not None and parent.resolve_once() is save
    assert kids[3].full_name == (
        'Process("DemoApp.exe").Window("#32770", "Save As").Window("Edit", "hello", 3)'
    )
    assert window(app, "#32770", "Open").label == 'Window("#32770", "Open")'


def test_a_window_node_is_labelled_by_the_x_name_of_its_root_visual(monkeypatch):
    named = Node("SettingsView", "Options", "SettingsViewWindow", Node("Grid", ""))
    plain = Node("SettingsView", "Other")
    fake = FakeApp(monkeypatch, named, plain)
    generated = 'WPFObject("HwndSource: SettingsViewWindow", "Options")'
    node = fake.app.wpf_object("HwndSource: SettingsViewWindow", "*")
    assert node.label == generated
    assert node.full_name == f"{PROCESS}.{generated}"
    # The type spelling of the same node keeps resolving it; the label is the generated one.
    legacy = fake.app.wpf_object("HwndSource: SettingsView", "Options")
    assert fake.resolve(legacy) is named
    assert legacy.label == generated
    assert fake.resolve(from_label(fake.app, f"{PROCESS}.{generated}")) is named
    # The window without an x:Name is labelled by its type, with its own ordinal.
    other = fake.app.wpf_object("HwndSource: SettingsView", "Other")
    assert other.label == 'WPFObject("HwndSource: SettingsView", "Other")'
    assert fake.resolve(other) is plain
    # The root visual below the node is still addressed by its x:Name.
    (root,) = node.children()
    assert root.label == 'WPFObject("SettingsViewWindow")'
    assert fake.resolve(from_label(fake.app, root.full_name)) is named
    runtime.reset()


def test_window_nodes_raise_when_the_inspector_cannot_be_reached(monkeypatch):
    from types import SimpleNamespace

    from wintestkit.engine import objects
    from wintestkit.errors import InspectorMappingError, InspectorUnavailableError

    windows = [SimpleNamespace(framework_id="WPF"), SimpleNamespace(framework_id="WPF")]
    app = SimpleNamespace(top_level_windows=lambda: windows)

    def unreachable(window):
        raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")

    # Leaving the windows out would report an application with no children.
    monkeypatch.setattr(objects, "route", unreachable)
    with raises_technical(InspectorUnavailableError, "readiness", code="timeout"):
        objects.window_nodes(app)  # type: ignore[arg-type]

    def unmapped(window):
        raise InspectorMappingError("Window mapping is ambiguous", code="ambiguous")

    # A window that cannot be mapped is still just left out.
    monkeypatch.setattr(objects, "route", unmapped)
    assert objects.window_nodes(app) == []  # type: ignore[arg-type]
    runtime.reset()
