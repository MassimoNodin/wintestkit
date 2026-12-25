"""Bounded live inspection: budgets, counts, filters, redaction and provider availability."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeApp, FakeElement, stabilize
from object_tree_fake import FakeApp as ObjectApp
from object_tree_fake import Node

from wintestkit import runtime
from wintestkit.errors import InspectorUnavailableError, UIAError
from wintestkit.live import inspection
from wintestkit.live.inspection import inspect_windows, select_windows
from wintestkit.live.nodes import NodeFilter, parse_control_type, parse_matcher


@pytest.fixture(autouse=True)
def _no_process_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")


class Counting(FakeElement):
    """A fake element that counts how many of its descriptions were read."""

    reads = 0

    def info(self, with_patterns: bool = False) -> Any:
        type(self).reads += 1
        return super().info(with_patterns)


def _wide(count: int) -> tuple[FakeApp, FakeElement]:
    buttons = [FakeElement("Button", f"B{i}", f"b{i}", "Button") for i in range(count)]
    window = stabilize(FakeElement("Window", "Demo", children=buttons))
    return FakeApp([window]), window


def _reconciles(result: inspection.InspectionResult) -> None:
    stats = result.stats
    assert stats.visited >= stats.emitted
    assert stats.visited == stats.emitted + stats.filtered + stats.unreadable + stats.foreign
    assert stats.emitted == len(result.nodes)


# -- budgets ---------------------------------------------------------------------------------


def test_wide_tree_stops_reading_at_the_node_budget() -> None:
    Counting.reads = 0
    buttons = [Counting("Button", f"B{i}") for i in range(500)]
    window = stabilize(Counting("Window", "Demo", children=buttons))
    result = inspect_windows(FakeApp([window]), [window], max_nodes=10)
    assert Counting.reads == 10  # the walk stopped; it did not read every child and cut later
    assert result.stats.visited == 10
    assert result.truncation is not None
    assert (result.truncation.reason, result.truncation.limit) == ("max-nodes", 10)
    assert result.stats.exhausted == ("max-nodes",)
    assert not result.complete
    assert result.raise_option == ("--max-nodes", 20)
    _reconciles(result)
    document = result.to_document()
    assert document["status"] == "partial" and document["complete"] is False
    assert document["truncated"] == {"reason": "max-nodes", "limit": 10}


def test_exact_size_tree_is_complete() -> None:
    app, window = _wide(4)
    result = inspect_windows(app, [window], max_nodes=5)
    assert result.complete and result.truncation is None
    assert result.stats.visited == 5 == result.stats.emitted
    assert result.to_document()["status"] == "ok"


def test_deep_tree_reports_the_depth_limit() -> None:
    leaf = FakeElement("Button", "Deep")
    node = leaf
    for index in range(30):
        node = FakeElement("Pane", f"P{index}", children=[node])
    window = stabilize(FakeElement("Window", "Demo", children=[node]))
    result = inspect_windows(FakeApp([window]), [window], max_depth=5)
    assert result.stats.max_depth_reached == 5
    assert result.stats.unexpanded == 1
    assert result.truncation is not None and result.truncation.reason == "max-depth"
    assert result.raise_option == ("--depth", 9)
    _reconciles(result)
    complete = inspect_windows(FakeApp([window]), [window], max_depth=40, max_nodes=100)
    assert complete.complete and complete.stats.max_depth_reached == 31


def test_result_limit_stops_the_walk_and_says_so() -> None:
    app, window = _wide(50)
    result = inspect_windows(app, [window], max_results=3)
    assert len(result.nodes) == 3
    assert result.stats.visited == 3
    assert result.truncation is not None and result.truncation.reason == "max-results"
    assert result.raise_option == ("--limit", 6)
    assert "--limit" in (result.advice or "")


def test_time_budget_stops_the_walk() -> None:
    app, window = _wide(50)
    ticks = iter(range(1000))
    result = inspect_windows(app, [window], max_seconds=5, clock=lambda: float(next(ticks)))
    assert result.truncation is not None and result.truncation.reason == "timeout"
    assert 0 < result.stats.visited < 51
    assert not result.complete


def test_node_budget_is_clamped_and_reported() -> None:
    app, window = _wide(2)
    result = inspect_windows(app, [window], max_nodes=10**9)
    assert result.stats.max_nodes == inspection.MAX_NODES_CEILING
    assert any(item.code == "max-nodes-clamped" for item in result.diagnostics)


def test_budget_is_shared_by_all_windows_and_skipped_windows_are_reported() -> None:
    first = stabilize(FakeElement("Window", "One", children=[FakeElement("Button", "A")]), 100)
    second = stabilize(FakeElement("Window", "Two", children=[FakeElement("Button", "B")]), 200)
    result = inspect_windows(FakeApp([first, second]), [first, second], max_nodes=2)
    assert [item.status for item in result.windows] == ["ok", "skipped"]
    assert not result.complete


# -- counts, filters, ancestors ----------------------------------------------------------------


def _form() -> tuple[FakeApp, FakeElement]:
    save = FakeElement("Button", "Save", "saveButton", "Button", patterns=("Invoke",))
    cancel = FakeElement("Button", "Cancel", "cancelButton", "Button")
    name = FakeElement("Edit", "Customer name", "customerName", "TextBox")
    group = FakeElement("Group", "Details", "details", "GroupBox", children=[name, save, cancel])
    window = stabilize(FakeElement("Window", "Orders", "ordersWindow", "Window", children=[group]))
    return FakeApp([window]), window


def test_unfiltered_inspection_lists_every_node_with_ancestors_and_refs() -> None:
    app, window = _form()
    result = inspect_windows(app, [window])
    assert [node.view.control_type for node in result.nodes] == [
        "Window",
        "Group",
        "Edit",
        "Button",
        "Button",
    ]
    save = next(node for node in result.nodes if node.view.automation_id == "saveButton")
    data = save.to_dict()
    assert [a["controlType"] for a in data["ancestors"]] == ["Window", "Group"]
    assert data["ancestors"][1]["automationId"] == "details"
    assert data["backend"] == "uia" and data["depth"] == 2
    assert data["enabled"] is True and data["visible"] is True
    assert data["rect"] == {"left": 0, "top": 0, "width": 10, "height": 10}
    assert data["window"] == {"title": "Orders", "handle": 100}
    assert data["ref"].startswith("wtkref1.")
    assert "patterns" not in data  # patterns are read for targeted searches only
    assert len({node.ref for node in result.nodes}) == len(result.nodes)
    _reconciles(result)
    assert result.to_document()["coordinates"] == "screen-pixels"


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (NodeFilter(automation_id="saveButton"), ["Save"]),
        (NodeFilter(automation_id=parse_matcher("/Button$/", "id")), ["Save", "Cancel"]),
        (NodeFilter(name="Cancel"), ["Cancel"]),
        (NodeFilter(control_type=parse_control_type("button")), ["Save", "Cancel"]),
        (NodeFilter(class_name="TextBox"), ["Customer name"]),
        (NodeFilter(search="CUSTOMER"), ["Customer name"]),
        (NodeFilter(search="box", control_type="Edit"), ["Customer name"]),
        (NodeFilter(search="nothing like this"), []),
    ],
)
def test_filters_select_by_every_property(filters: NodeFilter, expected: list[str]) -> None:
    app, window = _form()
    result = inspect_windows(app, [window], filters=filters)
    assert [node.view.name for node in result.nodes] == expected
    assert result.stats.filtered == result.stats.visited - len(expected)
    assert result.complete
    document = result.to_document()
    assert document["status"] == ("ok" if expected else "empty")
    _reconciles(result)


def test_filtered_search_reads_patterns_of_matches_only() -> None:
    app, window = _form()
    result = inspect_windows(app, [window], filters=NodeFilter(automation_id="saveButton"))
    assert result.nodes[0].to_dict()["patterns"] == ["Invoke"]
    assert result.nodes[0].to_dict()["ancestors"][0]["name"] == "Orders"


def test_query_is_reported_and_regex_is_shown_as_written() -> None:
    app, window = _form()
    filters = NodeFilter(name=parse_matcher("/^Sav/", "name"), control_type="Button")
    document = inspect_windows(app, [window], filters=filters).to_document()
    assert document["query"] == {"name": "/^Sav/", "type": "Button"}


def test_unreadable_nodes_and_other_processes_are_counted_not_emitted() -> None:
    class Broken(FakeElement):
        def info(self, with_patterns: bool = False) -> Any:
            raise UIAError("the element went away")

    foreign = FakeElement("Button", "Other app")
    foreign.process_id = 99
    window = stabilize(
        FakeElement(
            "Window",
            "Demo",
            children=[Broken("Button", "Gone"), foreign, FakeElement("Button", "Ok")],
        )
    )
    result = inspect_windows(FakeApp([window]), [window])
    assert [node.view.name for node in result.nodes] == ["Demo", "Ok"]
    assert (result.stats.unreadable, result.stats.foreign) == (1, 1)
    codes = {item.code for item in result.diagnostics}
    assert {"unreadable-nodes", "foreign-process"} <= codes
    _reconciles(result)


def test_children_that_cannot_be_listed_are_reported() -> None:
    class Hostile(FakeElement):
        def iter_children(self) -> Any:
            raise UIAError("no children for you")

    window = stabilize(FakeElement("Window", "Demo", children=[Hostile("Pane", "P")]))
    result = inspect_windows(FakeApp([window]), [window])
    assert any(item.code == "children-unavailable" for item in result.diagnostics)
    assert result.stats.visited == 2


# -- redaction -----------------------------------------------------------------------------------


def test_password_controls_keep_identity_but_lose_name_and_text() -> None:
    secret = FakeElement("Edit", "hunter2", "loginBox", "TextBox", properties={"IsPassword": True})
    named = FakeElement("Edit", "hunter3", "txtPassword", "TextBox")
    plain = FakeElement("Edit", "Customer", "customerName", "TextBox")
    window = stabilize(FakeElement("Window", "Login", children=[secret, named, plain]))
    app = FakeApp([window])
    result = inspect_windows(app, [window])
    by_id = {node.view.automation_id: node for node in result.nodes}
    for key in ("loginBox", "txtPassword"):
        data = by_id[key].to_dict()
        assert data["name"] is None and data["redacted"] == ["name"]
        assert data["controlType"] == "Edit" and data["className"] == "TextBox"
    assert by_id["customerName"].view.name == "Customer"
    assert result.stats.redacted == 2
    text = repr(result.to_document())
    assert "hunter2" not in text and "hunter3" not in text
    assert any(item.code == "redacted" for item in result.diagnostics)
    # a search cannot be used to probe a withheld value
    guess = inspect_windows(app, [window], filters=NodeFilter(name="hunter2"))
    assert guess.nodes == ()
    guess = inspect_windows(app, [window], filters=NodeFilter(search="hunter"))
    assert guess.nodes == ()
    # ...and neither the ancestors of a child nor a reference carries it
    inner = FakeElement("Edit", "inner", "pwdBox", "TextBox")
    holder = FakeElement("Group", "swordfish", "secretHolder", "Group", children=[inner])
    nested = stabilize(FakeElement("Window", "Nested", children=[holder]))
    found = inspect_windows(FakeApp([nested]), [nested], filters=NodeFilter(automation_id="pwdBox"))
    assert "swordfish" not in repr(found.to_document())


def test_unreadable_password_flag_fails_closed() -> None:
    class Opaque(FakeElement):
        def get_property(self, name: str) -> Any:
            raise UIAError("cannot tell")

    window = stabilize(
        FakeElement("Window", "Demo", children=[Opaque("Edit", "maybe a secret", "box")])
    )
    result = inspect_windows(FakeApp([window]), [window])
    assert next(n for n in result.nodes if n.view.automation_id == "box").view.name is None


# -- windows and provider availability ----------------------------------------------------------


def test_select_windows_defaults_and_errors() -> None:
    one = stabilize(FakeElement("Window", "Orders"), 100)
    two = stabilize(FakeElement("Window", "Orders (copy)"), 200)
    app = FakeApp([one, two])
    assert select_windows(app, None) == [one]
    assert select_windows(app, None, default_all=True) == [one, two]
    assert select_windows(app, "Orders") == [one]
    assert select_windows(app, parse_matcher("/Orders/", "window"), all_windows=True) == [one, two]
    with pytest.raises(inspection.WindowSelectionError, match="More than one window title"):
        select_windows(app, parse_matcher("/Orders/", "window"))
    with pytest.raises(inspection.WindowSelectionError, match='No window is titled "Missing"'):
        select_windows(app, "Missing")
    with pytest.raises(inspection.WindowSelectionError, match="2 windows are titled"):
        select_windows(FakeApp([one, one]), "Orders")
    with pytest.raises(inspection.WindowSelectionError, match="no open window"):
        select_windows(FakeApp([]), "Orders")


def test_a_dialog_that_two_windows_show_counts_once() -> None:
    main = stabilize(FakeElement("Window", "Orders"), 100)
    dialog = FakeElement("Window", "Dialog", children=[FakeElement("Button", "OK")])
    owner = stabilize(FakeElement("Window", "Settings", children=[dialog]), 200)
    dialog.native_window_handle = 300
    app = FakeApp([main, dialog, owner])
    result = inspection.search_windows(app, None, filters=NodeFilter(name="OK"))
    assert len(result.nodes) == 1 and result.complete
    _reconciles(result)


def test_window_titles_in_a_message() -> None:
    assert inspection.window_titles(["A", "", "B", "A"]) == '"A", "B"'
    assert inspection.window_titles(["A", "B", "C"], joined="or") == '"A", "B" or "C"'
    assert inspection.window_titles(map(str, range(8))).endswith('"5" and 2 more')


def _objects(monkeypatch: pytest.MonkeyPatch, *roots: Node) -> ObjectApp:
    from wintestkit.engine import wpf_resolve

    fake = ObjectApp(monkeypatch, *roots)
    monkeypatch.setattr(wpf_resolve, "route", fake.route)
    monkeypatch.setattr(inspection, "require_wpf_provider", lambda: None)
    return fake


def _wpf_tree() -> Node:
    return Node(
        "Grid",
        "",
        "",
        Node("TextBlock", "Customer", "label"),
        Node("Button", "Save", "saveButton"),
        Node("PasswordBox", "hunter2", "pwd"),
        Node("Button", None),
    )


def test_wpf_objects_include_peerless_nodes_with_labels_and_no_session_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _objects(monkeypatch, _wpf_tree())
    result = inspect_windows(fake.app, fake.windows, backend="wpf")
    assert result.complete
    types = [node.view.type_name for node in result.nodes]
    assert types[:3] == ["HwndSource: Grid", "Grid", "TextBlock"]
    assert all(node.view.peerless for node in result.nodes)  # the fake has no UI Automation peers
    data = next(n for n in result.nodes if n.view.x_name == "saveButton").to_dict()
    assert data["backend"] == "wpf" and data["peerless"] is True
    assert data["runtimeId"] is None
    assert data["label"] == 'WPFObject("saveButton")'
    assert data["fullTypeName"] == "Fixture.Button"
    assert [a["typeName"] for a in data["ancestors"]] == ["HwndSource: Grid", "Grid"]
    assert "wpf:" not in repr(result.to_document())  # no session-local ids leak
    _reconciles(result)


def test_wpf_password_object_keeps_type_but_not_text(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _objects(monkeypatch, _wpf_tree())
    result = inspect_windows(fake.app, fake.windows, backend="wpf")
    box = next(n for n in result.nodes if n.view.type_name == "PasswordBox")
    assert box.view.text is None and box.view.name is None
    assert box.to_dict()["redacted"] == ["name", "text"]
    assert "hunter2" not in repr(result.to_document())
    unreadable_text = next(n for n in result.nodes if n.view.label == 'WPFObject("Button", 2)')
    assert unreadable_text.view.text is None and not unreadable_text.view.redacted


def test_wpf_filters_skip_the_window_node(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _objects(monkeypatch, _wpf_tree())
    result = inspect_windows(
        fake.app, fake.windows, backend="wpf", filters=NodeFilter(search="grid")
    )
    assert [n.view.type_name for n in result.nodes] == ["Grid"]  # not the HwndSource window node
    by_name = inspect_windows(
        fake.app, fake.windows, backend="wpf", filters=NodeFilter(automation_id="saveButton")
    )
    assert [n.view.x_name for n in by_name.nodes] == ["saveButton"]


def test_wpf_budgets(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _objects(monkeypatch, _wpf_tree())
    small = inspect_windows(fake.app, fake.windows, backend="wpf", max_nodes=3)
    assert small.stats.visited == 3
    assert small.truncation is not None and small.truncation.reason == "max-nodes"
    shallow = inspect_windows(fake.app, fake.windows, backend="wpf", max_depth=1)
    assert shallow.stats.unexpanded == 1 and shallow.truncation is not None
    assert shallow.truncation.reason == "max-depth"


def test_missing_provider_is_unavailable_not_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = ObjectApp(monkeypatch, _wpf_tree())

    def disabled(*, values: bool = True) -> None:
        raise InspectorUnavailableError(
            "Set inspector.enabled to true to use managed inspection", code="inspectorDisabled"
        )

    monkeypatch.setattr(runtime, "require_managed", disabled)
    result = inspect_windows(fake.app, fake.windows, backend="wpf")
    assert result.nodes == ()
    assert [item.status for item in result.windows] == ["unavailable"]
    assert not result.complete
    document = result.to_document()
    assert document["status"] == "partial" and document["complete"] is False
    assert document["results"] == []
    assert any(item["code"] == "window-unavailable" for item in document["diagnostics"])
    assert result.exit_code == 3


def test_win32_window_is_unsupported_by_the_object_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inspection, "require_wpf_provider", lambda: None)
    window = SimpleNamespace(
        framework_id="Win32", name="Settings", native_window_handle=7, process_id=1
    )
    app = FakeApp([])  # unused: no WPF window needs the object tree
    result = inspect_windows(app, [window], backend="wpf")  # type: ignore[arg-type]
    assert [item.status for item in result.windows] == ["unsupported"]
    assert result.exit_code == 1
    assert result.to_document()["status"] == "partial"


def test_an_empty_complete_window_is_empty_not_unavailable() -> None:
    window = stabilize(FakeElement("Window", "Demo"))
    result = inspect_windows(FakeApp([window]), [window], filters=NodeFilter(name="Nothing"))
    assert result.complete and result.exit_code == 0
    assert result.to_document()["status"] == "empty"


def test_unreadable_node_makes_query_partial(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.live.targets import TargetSpec, resolve_target

    app, window = _wide(2)
    broken = window.children_list[1]

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise UIAError("private provider details")

    monkeypatch.setattr(broken, "info", fail)
    result = inspect_windows(app, [window])
    assert result.windows[0].status == "partial"
    assert not result.complete and not result.to_document()["complete"]
    assert "private provider details" not in repr(result.to_document())
    assert any(d.code == "unreadable-node" for d in result.diagnostics)
    for name in ("B0", "Missing"):
        resolution = resolve_target(app, TargetSpec(filter=NodeFilter(name=name)))
        assert resolution.status == "partial" and resolution.count_is_lower_bound


@pytest.mark.parametrize("backend", ["uia", "wpf"])
def test_failed_child_enumeration_is_partial(monkeypatch: pytest.MonkeyPatch, backend: str) -> None:
    if backend == "uia":
        app, window = _wide(2)

        def fail(*args: Any, **kwargs: Any) -> Any:
            raise UIAError("private details")

        monkeypatch.setattr(window, "iter_children", fail)
        result = inspect_windows(app, [window])
    else:
        fake = _objects(monkeypatch, _wpf_tree())

        def fail_managed(*args: Any, **kwargs: Any) -> Any:
            raise UIAError("private details")

        monkeypatch.setattr(inspection.WpfAdapter, "_children", fail_managed)
        result = inspect_windows(fake.app, fake.windows, backend="wpf")
    assert result.windows[0].status == "partial"
    assert result.to_document()["status"] == "partial"
    assert not result.complete
    assert any(d.code == "children-unavailable" for d in result.diagnostics)
    assert "private details" not in repr(result.to_document())


def test_missing_process_start_keeps_node_without_ref(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(inspection, "process_start", lambda pid: None)
    app, window = _wide(1)
    result = inspect_windows(app, [window])
    assert result.complete
    assert all("ref" not in node.to_dict() for node in result.nodes)
    assert any(d.code == "ref-unavailable" for d in result.diagnostics)


def test_wpf_child_label_read_failure_marks_branch_partial(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.engine import objects

    fake = _objects(monkeypatch, _wpf_tree())
    original = objects.read_node
    calls = 0

    def fail_child(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise UIAError("private detail")
        return original(*args, **kwargs)

    monkeypatch.setattr(objects, "read_node", fail_child)
    result = inspect_windows(fake.app, fake.windows, backend="wpf")
    assert not result.complete and result.windows[0].status == "partial"
    assert any(d.code == "children-unavailable" for d in result.diagnostics)
