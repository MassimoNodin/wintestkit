"""``wtk coverage``: every inspected control in one category, with counts that add up."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeApp
from object_tree_fake import FakeApp as ObjectApp
from object_tree_fake import Node
from rpc_support import RpcElement, make_server, request

from wintestkit import cli, runtime
from wintestkit.app import App
from wintestkit.commands import common
from wintestkit.engine import wpf_resolve
from wintestkit.errors import AppNotRunningError, InspectorUnavailableError
from wintestkit.live import inspection
from wintestkit.uia.element import ElementInfo

#: Importing this file prints, which must not reach the JSON document on stdout.
PAGES = """from wintestkit import Button, Element, Page, Window

print("user module print")


class Base(Page):
    window = Window("Name", "Demo")
    ok = Button("Name", "OK", validate=False)


class Main(Base):
    dup = Element("Name", "Dup")
    lost = Element("Name", "Lost", within=Element("AutomationId", "NoSuchRoot"))
"""

MOUNTS = """from wintestkit import Button, Element, Page, Window


class SuggestionBox(Page):
    root = Element("AutomationId", "SuggestionLeft")
    suggestion = Button("Name", "Scoped suggestion", validate=False)


class FixturePage(Page):
    window = Window("Name", "Demo")
    left = SuggestionBox()
    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))


class OtherPage(Page):
    window = Window("Name", "Other")
    ok = Button("Name", "OK", validate=False)
"""


@pytest.fixture(autouse=True)
def _fake_backend(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The in-memory controls are UI Automation ones; the object-tree tests switch to auto."""
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")
    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    yield
    runtime.reset()


def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, *windows: RpcElement
) -> Any:
    """A project in ``tmp_path`` over the given windows; returns the editor server too."""
    server, output, _button = make_server(tmp_path, monkeypatch)
    (tmp_path / "page.py").write_text(source, encoding="utf-8")
    for handle, window in enumerate(windows, start=1):
        _stabilize(window, handle * 100)
    app = FakeApp(list(windows))
    server.app = app
    monkeypatch.setattr(common, "attach_app", lambda cfg, launch=False: app)
    return server, output


def _stabilize(window: RpcElement, handle: int) -> None:
    counter = [0]

    def visit(element: Any) -> None:
        counter[0] += 1
        element.runtime_id = f"42.{handle}.{counter[0]}"
        element.native_window_handle = 0
        for child in element.children_list:
            visit(child)

    visit(window)
    window.native_window_handle = handle


def _run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, dict[str, Any]]:
    capsys.readouterr()
    code = cli.main(["--root", str(tmp_path), "coverage", "--json", *args])
    out = capsys.readouterr().out
    assert out.count("\n") == 1, out
    return code, json.loads(out)


def _text(tmp_path: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str]:
    capsys.readouterr()
    code = cli.main(["--root", str(tmp_path), "coverage", *args])
    return code, capsys.readouterr().out


def _reconciles(document: dict[str, Any]) -> None:
    total = document["denominator"]["inspectedControls"]
    assert sum(document["counts"].values()) == total
    assert document["listed"] == len(document["results"])
    if document["listed"] == total:
        for category, count in document["counts"].items():
            assert sum(item["category"] == category for item in document["results"]) == count


def _by(document: dict[str, Any], key: str) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {}
    for item in document["results"]:
        found.setdefault(item[key], []).append(item)
    return found


def _demo() -> RpcElement:
    hidden = RpcElement("Button", "Hidden")
    hidden.is_offscreen = True
    return RpcElement(
        "Window",
        "Demo",
        children=[
            RpcElement("Button", "OK"),
            RpcElement("Text", "Dup"),
            RpcElement("Text", "Dup"),
            RpcElement("Text", "Lost"),
            RpcElement("Text", "Nothing points here"),
            hidden,
        ],
    )


def test_every_control_is_in_one_category_and_the_counts_add_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, PAGES, _demo())
    code, document = _run(tmp_path, capsys)
    assert code == 0
    assert document["command"] == "coverage"
    _reconciles(document)
    assert document["denominator"] == {"inspectedControls": 7}
    assert document["counts"] == {
        "covered": 2,
        "candidate-only": 2,
        "no-verified-match": 2,
        "pending": 0,
        "unresolved": 1,
        "unavailable": 0,
    }
    # One definition could not be evaluated for one control, so the report is partial.
    assert document["status"] == "partial" and document["complete"] is False
    assert document["completeness"]["traversalComplete"] is True
    names = _by(document, "name")
    assert [item["category"] for item in names["Dup"]] == ["candidate-only"] * 2
    assert names["Dup"][0]["related"][0]["reason"] == "ambiguous"
    (lost,) = names["Lost"]
    assert lost["category"] == "unresolved"
    assert lost["related"][0]["id"] == "page.py::Main.lost"
    assert lost["related"][0]["reason"] == "root-unresolved"
    (unrelated,) = names["Nothing points here"]
    assert unrelated["category"] == "no-verified-match" and unrelated["definitions"] == []
    (hidden,) = names["Hidden"]
    assert hidden["visible"] is False and document["hidden"] == 1
    assert all(item["ref"].startswith("wtkref1.") for item in document["results"])
    assert str(tmp_path.resolve().as_posix()) not in json.dumps(document)


def test_one_declaration_reached_by_two_paths_counts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, PAGES, _demo())
    _code, document = _run(tmp_path, capsys)
    (ok,) = _by(document, "name")["OK"]
    (definition,) = ok["definitions"]
    assert definition["id"] == "page.py::Base.ok"
    assert definition["pathCount"] == 2
    assert [item["target"] for item in definition["bindings"]] == [
        "page.py::Base.ok",
        "page.py::Main.ok",
    ]
    assert document["distinctDefinitions"] == 2  # Base.ok and Base.window


def test_text_speaks_of_inspected_controls_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, PAGES, _demo())
    code, text = _text(tmp_path, capsys)
    assert code == 0
    assert 'Coverage of 7 inspected controls (window "Demo", UI Automation)' in text
    assert "no verified match" in text and "wtkref1." not in text
    assert "hidden or off screen 1," in text
    assert "%" not in text and "of the application" not in text


def test_references_are_printed_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, PAGES, _demo())
    assert "    ref: wtkref1." in _text(tmp_path, capsys, "--refs")[1]


def _framed() -> RpcElement:
    bar = RpcElement(
        "ScrollBar", automation_id="VerticalScrollBar", children=[RpcElement("Button", "Line up")]
    )
    frame = RpcElement("TitleBar", children=[RpcElement("Button", "Minimize")])
    grip = RpcElement("Thumb", automation_id="PART_RightHeaderGripper")
    return RpcElement(
        "Window",
        "Demo",
        children=[
            frame,
            bar,
            RpcElement("Text", "A label", automation_id="label"),
            grip,
            RpcElement("Button", "OK"),
            RpcElement("CheckBox", "Later"),
        ],
    )


def test_window_and_template_parts_are_left_out_unless_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, PAGES, _framed())
    _code, document = _run(tmp_path, capsys)
    _reconciles(document)
    assert [item["name"] for item in document["results"]] == ["Demo", "A label", "OK", "Later"]
    assert document["leftOut"] == 5
    _code, everything = _run(tmp_path, capsys, "--all")
    _reconciles(everything)
    assert everything["denominator"] == {"inspectedControls": 9} and everything["leftOut"] == 0

    text = _text(tmp_path, capsys)[1].splitlines()
    assert any(line.startswith("Left out: 5 parts") for line in text)
    # The check box comes before the label, although only the label has an AutomationId.
    first = text.index("Not covered (2 of 2 shown):") + 1
    assert text[first].startswith('  CheckBox "Later"')


def test_a_part_that_a_definition_reaches_is_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pages = PAGES.replace(
        'Button("Name", "OK", validate=False)', 'Button("Name", "Minimize", validate=False)'
    )
    _project(tmp_path, monkeypatch, pages, _framed())
    _code, document = _run(tmp_path, capsys)
    assert "Minimize" in [item["name"] for item in document["results"]]
    assert document["leftOut"] == 4


def _group(automation_id: str, label: str = "Scoped suggestion") -> RpcElement:
    return RpcElement("Group", automation_id=automation_id, children=[RpcElement("Button", label)])


def _mounted_windows() -> tuple[RpcElement, RpcElement]:
    demo = RpcElement(
        "Window", "Demo", children=[_group("SuggestionLeft"), _group("SuggestionRight")]
    )
    other = RpcElement("Window", "Other", children=[RpcElement("Button", "OK")])
    return demo, other


def test_each_mount_is_covered_by_its_own_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, MOUNTS, *_mounted_windows())
    code, document = _run(tmp_path, capsys)
    assert code == 0 and document["status"] == "ok" and document["complete"] is True
    _reconciles(document)
    left, right = _by(document, "name")["Scoped suggestion"]
    assert left["category"] == right["category"] == "covered"
    assert left["ref"] != right["ref"]
    (first,), (second,) = left["definitions"], right["definitions"]
    assert first["id"] == second["id"] == "page.py::SuggestionBox.suggestion"
    assert [item["target"] for item in first["bindings"]] == [
        "page.py::FixturePage.left.suggestion"
    ]
    assert [item["target"] for item in second["bindings"]] == [
        "page.py::FixturePage.right.suggestion"
    ]
    assert "SuggestionRight" in second["bindings"][0]["locator"]
    assert second["bindings"][0]["override"]["file"] == "page.py"
    assert "override" not in first["bindings"][0]


def test_an_exhausted_budget_leaves_controls_pending_with_a_way_to_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, MOUNTS, *_mounted_windows())
    code, document = _run(tmp_path, capsys, "--budget", "0")
    assert code == 0
    assert document["status"] == "partial" and document["complete"] is False
    _reconciles(document)
    assert document["counts"]["pending"] > 0 and document["counts"]["covered"] == 0
    assert document["completeness"]["pendingDefinitions"] > 0
    assert document["completeness"]["classificationComplete"] is False
    assert document["continuation"].endswith("coverage --budget 30 --json")
    assert any(item["code"] == "pending" for item in document["diagnostics"])


def test_a_traversal_limit_is_reported_and_can_be_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, MOUNTS, *_mounted_windows())
    _code, document = _run(tmp_path, capsys, "--max-nodes", "2")
    _reconciles(document)
    assert document["denominator"] == {"inspectedControls": 2}
    assert document["truncated"] == {"reason": "max-nodes", "limit": 2}
    assert document["completeness"]["traversalComplete"] is False
    assert "--max-nodes 4" in document["continuation"]
    _code, listed = _run(tmp_path, capsys, "--limit", "2")
    assert listed["denominator"] == {"inspectedControls": 5} and listed["listed"] == 2
    assert listed["truncated"] == {"reason": "max-results", "limit": 2, "total": 5}
    assert "--limit 5" in listed["continuation"]
    assert sum(listed["counts"].values()) == 5


def test_unread_and_virtualized_branches_are_not_counted_as_uncovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    placeholder = RpcElement("ListItem", "", rect=None, patterns=("VirtualizedItem",))
    realized = RpcElement("ListItem", "Order 1", children=[RpcElement("Text", "Order 1")])
    rows = RpcElement("List", "Pending orders", children=[realized, placeholder])
    window = RpcElement("Window", "Demo", children=[rows])
    _project(tmp_path, monkeypatch, PAGES, window)
    _code, document = _run(tmp_path, capsys)
    _reconciles(document)
    assert document["notInspected"]["virtualized"] == 1
    assert document["notInspected"]["unexpanded"] == 1
    assert document["denominator"] == {"inspectedControls": 4}
    assert document["complete"] is False and document["status"] == "partial"
    assert [item["controlType"] for item in document["results"]].count("ListItem") == 1

    _code, shallow = _run(tmp_path, capsys, "--depth", "1")
    _reconciles(shallow)
    assert shallow["notInspected"] == {
        "unexpanded": 1,
        "virtualized": 0,
        "unreadable": 0,
        "otherProcesses": 0,
        "windows": 0,
    }
    assert shallow["denominator"] == {"inspectedControls": 2}
    assert shallow["counts"]["no-verified-match"] == 1  # the list; nothing below it is counted
    assert "--depth 5" in shallow["continuation"]


def test_the_page_filter_measures_only_the_page_window_or_component_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, MOUNTS, *_mounted_windows())
    code, other = _run(tmp_path, capsys, "--page", "page.py::OtherPage")
    assert code == 0
    _reconciles(other)
    assert other["scope"] == {"type": "page", "target": "page.py::OtherPage"}
    assert {item["window"]["title"] for item in other["results"]} == {"Other"}
    assert other["denominator"] == {"inspectedControls": 2}
    assert other["counts"]["covered"] == 2

    code, right = _run(tmp_path, capsys, "--page", "page.py::FixturePage.right")
    assert code == 0 and right["complete"] is True
    assert [item["controlType"] for item in right["results"]] == ["Group", "Button"]
    assert right["results"][0]["automationId"] == "SuggestionRight"

    code, element = _run(tmp_path, capsys, "--page", "page.py::OtherPage.ok")
    assert code == 2 and element["status"] == "error" and element["error"]["code"] == "usage"
    code, unknown = _run(tmp_path, capsys, "--page", "page.py::Missing")
    assert code == 2 and unknown["status"] == "error"
    code, mismatch = _run(tmp_path, capsys, "--page", "page.py::OtherPage", "--window", "Demo")
    assert code == 2 and mismatch["error"]["code"] == "wrong-window"


def test_a_page_that_is_not_on_screen_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    demo, _other = _mounted_windows()
    _project(tmp_path, monkeypatch, MOUNTS, demo)
    code, document = _run(tmp_path, capsys, "--page", "page.py::OtherPage")
    assert code == 1
    assert document["status"] == "error" and document["error"]["code"] == "not-found"
    assert "wtk check page.py::OtherPage" in document["error"]["message"]


def test_a_reference_narrows_to_its_subtree_and_the_drill_down_names_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cluttered = RpcElement(
        "Group",
        automation_id="Cluttered",
        children=[RpcElement("Text", "One"), RpcElement("Text", "Two")],
    )
    window = RpcElement("Window", "Demo", children=[_group("SuggestionLeft"), cluttered])
    _project(tmp_path, monkeypatch, MOUNTS, window)
    _code, document = _run(tmp_path, capsys)
    drill = document["drillDown"]
    assert drill["notCovered"] == 3 and "[Cluttered]" in drill["control"]
    assert f"--ref {drill['ref']}" in drill["command"]

    code, narrowed = _run(tmp_path, capsys, "--ref", drill["ref"])
    assert code == 0 and narrowed["complete"] is True
    _reconciles(narrowed)
    assert narrowed["scope"]["type"] == "subtree"
    assert [item["name"] for item in narrowed["results"]] == ["", "One", "Two"]
    assert "drillDown" not in narrowed

    cluttered.automation_id = "Renamed"
    code, stale = _run(tmp_path, capsys, "--ref", drill["ref"])
    assert code == 2 and stale["status"] == "error"
    assert stale["error"]["code"] in ("stale", "recycled")
    assert "Inspect" in stale["error"]["message"]
    code, both = _run(tmp_path, capsys, "--ref", drill["ref"], "--page", "page.py::OtherPage")
    assert code == 2 and both["error"]["code"] == "usage"


def test_an_empty_window_counts_only_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, monkeypatch, PAGES, RpcElement("Window", "Demo"))
    code, document = _run(tmp_path, capsys)
    assert code == 0 and document["status"] == "ok" and document["complete"] is True
    assert document["denominator"] == {"inspectedControls": 1}
    assert document["windows"][0]["status"] == "ok"


def test_a_missing_provider_is_unavailable_for_the_definitions_that_need_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from wintestkit import coverage as coverage_module

    window = RpcElement("Window", "Demo", children=[RpcElement("Text", "Dup")])
    _project(tmp_path, monkeypatch, PAGES, window)
    original = coverage_module._bind

    def bind(page: Any, attribute: str) -> Any:
        chain, bound, mount_only = original(page, attribute)
        if attribute == "dup":

            def missing() -> Any:
                raise InspectorUnavailableError("The inspector is off.", code="inspectorDisabled")

            bound = SimpleNamespace(
                resolve_once=missing, definition=bound.definition, locator=bound.locator
            )
        return chain, bound, mount_only

    built = coverage_module.build_catalogue

    def build(loader: Any, cfg: Any) -> Any:
        catalogue = built(loader, cfg)
        monkeypatch.setattr(coverage_module, "_bind", bind)
        return catalogue

    monkeypatch.setattr(coverage_module, "build_catalogue", build)
    _code, document = _run(tmp_path, capsys)
    _reconciles(document)
    (dup,) = _by(document, "name")["Dup"]
    assert dup["category"] == "unavailable"
    assert dup["related"][0]["reason"] == "unavailable"
    assert document["complete"] is False


def test_the_application_not_running_is_one_document_and_exit_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_server(tmp_path, monkeypatch)

    def absent(**kwargs: Any) -> App:
        raise AppNotRunningError("Demo.exe is not running")

    monkeypatch.setattr(App, "attach", absent)
    code, document = _run(tmp_path, capsys)
    assert code == 3
    assert document["status"] == "error" and document["complete"] is False
    assert document["error"]["code"] == "app-not-running"
    code, _output = _text(tmp_path, capsys)
    assert code == 3


def test_the_covered_set_equals_the_editor_coverage_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    demo = _demo()
    server, output = _project(tmp_path, monkeypatch, PAGES, demo)
    _code, document = _run(tmp_path, capsys)
    request(server, output, "initialize", {"root": str(tmp_path)})
    ids = [server._register(node)["nodeId"] for node in (demo, *demo.children_list)]
    result = request(server, output, "inspect.coverage", {"nodeIds": ids})["result"]
    assert result["pending"] == []
    covered = {
        item["runtimeId"]: len(item["definitions"])
        for item in document["results"]
        if item["category"] == "covered"
    }
    assert covered == {key: value["count"] for key, value in result["covered"].items()}


def test_a_batch_resolves_each_definition_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from wintestkit.coverage import Coverage

    _project(tmp_path, monkeypatch, PAGES, _demo())
    calls: list[Any] = []
    original = Coverage._resolve

    def counting(self: Coverage, app: Any, binding: Any) -> Any:
        calls.append(binding.resolution_key)
        return original(self, app, binding)

    monkeypatch.setattr(Coverage, "_resolve", counting)
    _run(tmp_path, capsys)
    assert calls and len(calls) == len(set(calls))


# -- the WPF object tree ---------------------------------------------------------------------------

OBJECT_PAGES = """from wintestkit import Element, Page, Window


class Main(Page):
    window = Window("Name", "Window 1")
    save = Element("WPFControlName", "saveButton")
"""


def _object_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, inspector: bool = True
) -> ObjectApp:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n"
        f"[tool.wintestkit.inspector]\nenabled = {str(inspector).lower()}\n",
        encoding="utf-8",
    )
    (tmp_path / "page.py").write_text(OBJECT_PAGES, encoding="utf-8")
    tree = Node(
        "Grid",
        "",
        "",
        Node("TextBlock", "Customer", "label"),
        Node("Button", "Save", "saveButton"),
    )
    fake = ObjectApp(monkeypatch, tree)
    window = fake.windows[0]
    window.runtime_id = "42.1"
    window.info = lambda with_patterns=False: ElementInfo(
        "", "Window 1", "Window", "HwndWrapper", "WPF", 1, None, True, False, False, "42.1"
    )
    monkeypatch.setattr(App, "pids", property(lambda self: [1]))
    monkeypatch.setattr(App, "companion_pids", property(lambda self: []))
    monkeypatch.setattr(fake.app, "main_window", lambda timeout=0.0: window)
    monkeypatch.setattr(wpf_resolve, "route", fake.route)

    def attach(cfg: object, launch: bool = False) -> App:
        return fake.app

    monkeypatch.setattr(common, "attach_app", attach)
    return fake


def test_peerless_objects_are_classified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _object_project(tmp_path, monkeypatch)
    monkeypatch.setattr(inspection, "require_wpf_provider", lambda: None)
    code, document = _run(tmp_path, capsys, "--objects")
    assert code == 0, document
    _reconciles(document)
    assert document["backend"] == "wpf"
    assert document["denominator"] == {"inspectedControls": 4}
    assert document["peerless"] == 4
    named = {item["xName"]: item for item in document["results"]}
    assert named["saveButton"]["category"] == "covered"
    assert named["saveButton"]["definitions"][0]["id"] == "page.py::Main.save"
    assert named["label"]["category"] == "no-verified-match"
    assert document["results"][0]["category"] == "covered"  # the window definition

    code, narrowed = _run(tmp_path, capsys, "--ref", named["saveButton"]["ref"])
    assert code == 0, narrowed
    assert narrowed["backend"] == "wpf"
    assert [item["xName"] for item in narrowed["results"]] == ["saveButton"]
    code, page = _run(tmp_path, capsys, "--objects", "--page", "page.py::Main")
    assert code == 0 and page["denominator"] == {"inspectedControls": 4}, page


def test_an_unreachable_object_tree_is_unavailable_not_an_empty_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _object_project(tmp_path, monkeypatch)

    def disabled() -> None:
        raise InspectorUnavailableError("The inspector is off.", code="inspectorDisabled")

    monkeypatch.setattr(inspection, "require_wpf_provider", disabled)
    code, document = _run(tmp_path, capsys, "--objects")
    assert code == 3
    assert document["status"] == "partial" and document["complete"] is False
    assert document["denominator"] == {"inspectedControls": 0}
    assert document["windows"][0]["status"] == "unavailable"
    assert document["notInspected"]["windows"] == 1
    capsys.readouterr()
    assert cli.main(["--root", str(tmp_path), "coverage", "--objects"]) == 3
    assert "inspection is turned off" in capsys.readouterr().err
