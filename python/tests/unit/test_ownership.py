"""Ownership: reuse first, then the nearest component, then the page of the window."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import object_tree_fake
import pytest
from object_tree_fake import FakeApp as ObjectApp
from object_tree_fake import Node
from rpc_support import RpcElement
from test_locate import run_cli
from test_lookup import Project, build_project

from wintestkit import coverage as coverage_module
from wintestkit import runtime
from wintestkit.app import App
from wintestkit.cli import main
from wintestkit.config import load_config
from wintestkit.coverage import Coverage
from wintestkit.engine import wpf_resolve
from wintestkit.errors import WtkError
from wintestkit.inventory import build_inventory
from wintestkit.live import inspection
from wintestkit.live.lookup import lookup_target
from wintestkit.live.nodes import NodeFilter
from wintestkit.live.targets import TargetSpec
from wintestkit.targets import ModuleLoader

PAGES = """
from wintestkit import Button, Element, Page, Window


class SuggestionBox(Page):
    root = Element("AutomationId", "SuggestionLeft")
    suggestion = Button("Name", "Scoped suggestion")

    def accept(self) -> None:
        self.suggestion.click()


class FixturePage(Page):
    window = Window("Name", "Orders")
    left = SuggestionBox()
    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))
    save = Button("AutomationId", "saveButton")

    def press_save(self) -> None:
        self.save.click()
"""


def _group(automation_id: str, *children: RpcElement, name: str = "") -> RpcElement:
    return RpcElement("Group", name, automation_id, children=list(children))


def _button(name: str, automation_id: str = "") -> RpcElement:
    return RpcElement("Button", name, automation_id)


def make(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pages: str,
    children: list[RpcElement],
    nodes: dict[str, RpcElement],
) -> Project:
    """The fake application of ``build_project`` with another tree in its window."""
    from fakes import stabilize

    project = build_project(tmp_path, monkeypatch, pages)
    project.window.children_list.clear()
    for child in children:
        project.window.add(child)
    stabilize(project.window, 100)
    project.nodes.clear()
    project.nodes.update(nodes)
    return project


def fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    pages: str = PAGES,
    clear_left: bool = False,
    left: bool = True,
) -> Project:
    """Two suggestion panels with a "Clear" button nobody declares below the right one."""
    nodes = {
        "left": _button("Scoped suggestion"),
        "right": _button("Scoped suggestion"),
        "clear": _button("Clear"),
        "save": _button("Save", "saveButton"),
        "refresh": _button("Refresh", "refreshButton"),
    }
    right = _group("SuggestionRight", nodes["right"], nodes["clear"])
    nodes["right_group"] = right
    groups = [right]
    if left:
        extra = [_button("Clear")] if clear_left else []
        nodes["left_group"] = _group("SuggestionLeft", nodes["left"], *extra)
        groups.insert(0, nodes["left_group"])
    return make(tmp_path, monkeypatch, pages, [*groups, nodes["save"], nodes["refresh"]], nodes)


@pytest.fixture(autouse=True)
def _reset() -> Any:
    yield
    runtime.reset()


def locate(project: Project, capsys: pytest.CaptureFixture[str], *args: str) -> dict[str, Any]:
    code, data = run_cli(project, capsys, "locate", *args)
    assert code == 0, data
    return data["results"][0]["ownership"]


def ref(project: Project, element: RpcElement) -> str:
    found = inspection.inspect_windows(project.app, [project.window]).nodes
    return next(node.ref for node in found if node.element is element)


def statuses(recommendation: dict[str, Any]) -> dict[str, tuple[str, str | None]]:
    return {
        check["mount"].split("::")[1]: (check["status"], check["reason"])
        for check in recommendation["verification"]
    }


# -- exit gate C ------------------------------------------------------------------------------------


def test_a_new_control_below_the_right_box_belongs_to_the_component(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch, clear_left=True)
    ownership = locate(project, capsys, "--ref", ref(project, project.nodes["clear"]))
    assert (ownership["action"], ownership["preferred"]) == ("extend", 0)
    (best,) = ownership["recommendations"]  # no second declaration on FixturePage
    assert (best["kind"], best["changeScope"], best["confidence"]) == (
        "component",
        "shared-class",
        "high",
    )
    assert best["class"] == {
        "id": "page.py::SuggestionBox",
        "name": "SuggestionBox",
        "source": {"file": "page.py", "line": 5},
    }
    assert best["mount"]["path"] == "right"
    assert best["mount"]["declaredAt"]["file"] == "page.py"
    assert best["mount"]["rootOverride"]["keyword"] == "root"
    assert best["affects"] == [
        "page.py::FixturePage.left.clear",
        "page.py::FixturePage.right.clear",
    ]
    candidate = best["candidate"]
    assert candidate["code"] == 'Button("Name", "Clear")'
    assert candidate["relativeTo"] == "page.py::FixturePage.right"
    assert candidate["verified"] and candidate["parentChain"] == [] and candidate["window"] is None
    assert statuses(best) == {
        "FixturePage.left": ("verified", None),
        "FixturePage.right": ("verified", None),
    }
    assert [check["selected"] for check in best["verification"]] == [False, True]
    assert best["warnings"] == []
    assert ownership["ties"] == ownership["mismatches"] == ownership["unavailableRoots"] == []


def test_a_control_only_in_the_right_box_is_reported_as_instance_specific(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    (best,) = locate(project, capsys, "--name", "Clear")["recommendations"]
    assert statuses(best)["FixturePage.left"] == ("absent", None)
    assert statuses(best)["FixturePage.right"] == ("verified", None)
    assert best["confidence"] == "medium"
    assert "specific to right" in best["warnings"][0]


@pytest.mark.parametrize("how", ["gone", "offscreen"])
def test_a_hidden_mount_is_unverified_never_failed(
    how: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = fixture(tmp_path, monkeypatch, left=how == "offscreen")
    if how == "offscreen":
        project.nodes["left_group"].is_offscreen = True
    ownership = locate(project, capsys, "--name", "Clear")
    (best,) = ownership["recommendations"]
    assert best["kind"] == "component" and best["warnings"] == []
    assert statuses(best)["FixturePage.left"] == (
        "unverified",
        "hidden" if how == "offscreen" else "not-found",
    )
    assert statuses(best)["FixturePage.right"] == ("verified", None)
    assert "verified under right, unverified under left" in best["summary"]


def test_suggest_generates_the_locator_for_the_component_not_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch, left=False)
    code, data = run_cli(project, capsys, "suggest", "--name", "Clear")
    (item,) = data["results"]
    assert (code, item["action"], item["status"]) == (0, "add", "exact")
    assert "SuggestionBox, not to the page" in item["message"]
    assert item["suggestion"]["relativeTo"] == "page.py::FixturePage.right"
    assert item["suggestion"]["snippet"] == '    clear = Button("Name", "Clear")'
    assert item["suggestion"]["imports"] == ["from wintestkit import Button"]
    assert item["ownership"]["action"] == "extend"
    assert "ownership" not in item["lookup"]

    assert main(["--root", str(project.root), "suggest", "--name", "Clear"]) == 0
    out = capsys.readouterr().out
    assert (
        'Add to SuggestionBox (page.py:5) as Button("Name", "Clear"); affects '
        "FixturePage.left and FixturePage.right; verified under right, unverified under left "
        "(not found or hidden)."
    ) in out


def test_the_proposed_member_resolves_to_the_control_once_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    (best,) = locate(project, capsys, "--name", "Clear")["recommendations"]
    cfg = load_config(project.root)
    loader = ModuleLoader(cfg)
    loader.refresh(force=True)  # remember the sources, so the edit below is noticed
    member = f"{best['candidate']['snippet']}\n\n    def accept"
    (project.root / "page.py").write_text(
        PAGES.replace("    def accept", member, 1), encoding="utf-8"
    )
    with runtime.config_scope(cfg):
        loader.refresh(force=True)
        page = loader.pages_in(project.root / "page.py")["FixturePage"](project.app)  # type: ignore[arg-type]
        found = page.right.clear.resolve_once()  # type: ignore[attr-defined]
    assert found is project.nodes["clear"]


# -- reuse ------------------------------------------------------------------------------------------


def test_an_existing_intent_is_preferred_over_the_selector(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    ownership = locate(project, capsys, "--automation-id", "saveButton")
    assert (ownership["action"], ownership["preferred"]) == ("reuse", 0)
    assert [(r["kind"], r["target"]) for r in ownership["recommendations"]] == [
        ("intent", "page.py::FixturePage.press_save"),
        ("definition", "page.py::FixturePage.save"),
    ]
    assert "press_save()" in ownership["message"]


def test_only_the_intent_of_the_mount_that_holds_the_control_is_offered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    ownership = locate(project, capsys, "--ref", ref(project, project.nodes["right"]))
    assert [(r["kind"], r["target"]) for r in ownership["recommendations"]] == [
        ("intent", "page.py::FixturePage.right.accept"),
        ("definition", "page.py::FixturePage.right.suggestion"),
    ]


def test_suggest_new_keeps_reuse_first_and_still_places_the_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    code, data = run_cli(
        project, capsys, "suggest", "--ref", ref(project, project.nodes["right"]), "--new"
    )
    ownership = data["results"][0]["ownership"]
    assert code == 0 and ownership["action"] == "reuse"
    assert [r["kind"] for r in ownership["recommendations"]] == [
        "intent",
        "definition",
        "component",
    ]
    assert ownership["recommendations"][2]["candidate"]["attributeName"] == "scoped_suggestion"


# -- the page ----------------------------------------------------------------------------------------


def test_a_control_outside_every_component_belongs_to_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    ownership = locate(project, capsys, "--automation-id", "refreshButton")
    assert (ownership["action"], ownership["containers"]) == ("add", [])
    (best,) = ownership["recommendations"]
    assert (best["kind"], best["changeScope"], best["class"]["name"]) == (
        "page",
        "page",
        "FixturePage",
    )
    assert best["candidate"]["code"] == 'Button("AutomationId", "refreshButton")'
    assert best["affects"] == ["page.py::FixturePage.refresh"]
    assert statuses(best) == {"FixturePage": ("verified", None)}
    assert ownership["window"] == {
        "title": "Orders",
        "matched": True,
        "pages": ["page.py::FixturePage"],
    }


def test_two_pages_of_one_window_are_a_tie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pages = (
        PAGES
        + '\n\nclass Toolbar(Page):\n    window = Window("Name", "Orders")\n'
        + ('    save = Button("AutomationId", "otherButton")\n')
    )
    project = fixture(tmp_path, monkeypatch, pages=pages)
    ownership = locate(project, capsys, "--automation-id", "refreshButton")
    assert (ownership["action"], ownership["preferred"]) == ("unclear", None)
    assert ownership["ties"][0]["kind"] == "page"
    assert sorted(ownership["ties"][0]["classes"]) == ["FixturePage", "Toolbar"]
    assert [r["confidence"] for r in ownership["recommendations"]] == ["low", "low"]


def test_an_unmatched_window_never_suggests_a_new_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(
        tmp_path, monkeypatch, pages=PAGES.replace('"Name", "Orders"', '"Name", "Invoices"')
    )
    ownership = locate(project, capsys, "--automation-id", "refreshButton")
    assert (ownership["action"], ownership["preferred"], ownership["recommendations"]) == (
        "unclear",
        None,
        [],
    )
    assert ownership["window"] == {"title": "Orders", "matched": False, "pages": []}
    assert "Check the window locators of the existing pages" in ownership["message"]
    assert "new page" not in str(ownership).lower()


# -- ties, mismatches, broken roots, partial trees --------------------------------------------------

NESTED = """
from wintestkit import Element, Page, Window


class Inner(Page):
    root = Element("AutomationId", "InnerBox")


class Outer(Page):
    root = Element("AutomationId", "OuterBox")
    inner = Inner()


class Screen(Page):
    window = Window("Name", "Orders")
    outer = Outer()
"""


def test_the_nearest_nested_component_wins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = _button("Go", "goButton")
    tree = [_group("OuterBox", _group("InnerBox", target))]
    project = make(tmp_path, monkeypatch, NESTED, tree, {})
    ownership = locate(project, capsys, "--automation-id", "goButton")
    assert [c["class"] for c in ownership["containers"]] == ["Inner", "Outer"]
    (best,) = ownership["recommendations"]
    assert (best["class"]["name"], best["affects"]) == (
        "Inner",
        ["page.py::Screen.outer.inner.go"],
    )
    assert ownership["mismatches"] == []


def test_ancestors_that_contradict_the_mounts_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = _button("Go", "goButton")
    tree = [_group("OuterBox"), _group("InnerBox", target)]
    project = make(tmp_path, monkeypatch, NESTED, tree, {})
    ownership = locate(project, capsys, "--automation-id", "goButton")
    (mismatch,) = ownership["mismatches"]
    assert mismatch["code"] == "nesting"
    assert mismatch["paths"] == ["page.py::Screen.outer", "page.py::Screen.outer.inner"]
    assert (ownership["action"], ownership["preferred"]) == ("unclear", None)
    assert ownership["recommendations"][0]["confidence"] == "low"


TWINS = """
from wintestkit import Element, Page, Window


class Filters(Page):
    root = Element("AutomationId", "Panel")


class Totals(Page):
    root = Element("Name", "Shared")


class Screen(Page):
    window = Window("Name", "Orders")
    filters = Filters()
    totals = Totals()
"""


def test_two_equally_near_components_are_a_tie_without_a_pick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = _button("Go", "goButton")
    project = make(tmp_path, monkeypatch, TWINS, [_group("Panel", target, name="Shared")], {})
    ownership = locate(project, capsys, "--automation-id", "goButton")
    assert (ownership["action"], ownership["preferred"]) == ("unclear", None)
    assert ownership["ties"][0]["classes"] == ["Filters", "Totals"]
    assert [(r["class"]["name"], r["confidence"]) for r in ownership["recommendations"]] == [
        ("Filters", "low"),
        ("Totals", "low"),
    ]

    code, data = run_cli(project, capsys, "suggest", "--automation-id", "goButton")
    suggestion = data["results"][0]["suggestion"]
    assert code == 0
    assert "ownership-unclear" in [note["code"] for note in suggestion["fragility"]]


@pytest.mark.parametrize(
    "old, new, scope, needle",
    [
        ('"SuggestionRight"', '"SuggestionRigth"', "mount", "the root= of FixturePage.right"),
        ('"SuggestionLeft")', '"SuggestionLft")', "shared-class", "SuggestionBox.root"),
    ],
)
def test_a_broken_root_is_repaired_before_any_new_declaration(
    old: str,
    new: str,
    scope: str,
    needle: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pages = PAGES.replace(old, new)
    nodes = {"clear": _button("Clear")}
    extra = {"SuggestionLeft": [], "SuggestionRight": []}
    extra["SuggestionRight" if scope == "mount" else "SuggestionLeft"] = [nodes["clear"]]
    tree = [
        _group(panel, _button("Scoped suggestion"), *controls) for panel, controls in extra.items()
    ]
    project = make(tmp_path, monkeypatch, pages, tree, nodes)
    ownership = locate(project, capsys, "--name", "Clear")
    assert (ownership["action"], ownership["preferred"]) == ("repair", 0)
    assert {r["kind"] for r in ownership["recommendations"]} == {"repair"}
    best = ownership["recommendations"][0]
    assert best["changeScope"] == scope and needle in best["summary"]
    line = next(
        number for number, text in enumerate(pages.splitlines(), 1) if new.strip(")") in text
    )
    assert best["source"]["line"] == line and best["source"]["file"] == "page.py"
    held = [item for item in ownership["unavailableRoots"] if item["mayHoldControl"]]
    assert [item["repairAt"]["line"] for item in held] == [line]

    code, data = run_cli(project, capsys, "suggest", "--name", "Clear")
    (item,) = data["results"]
    assert (code, item["action"], item["withheld"], item["suggestion"]) == (
        0,
        "repair",
        "repair",
        None,
    )
    code, data = run_cli(project, capsys, "suggest", "--name", "Clear", "--new")
    assert data["results"][0]["action"] == "add" and data["results"][0]["suggestion"]


def test_two_broken_roots_that_could_both_hold_the_control_are_a_tie(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clear = _button("Clear")
    tree = [_group("Renamed", _button("Scoped suggestion"), clear)]
    project = make(tmp_path, monkeypatch, PAGES, tree, {})
    ownership = locate(project, capsys, "--name", "Clear")
    assert (ownership["action"], ownership["preferred"]) == ("repair", None)
    assert ownership["ties"][0]["kind"] == "repair"
    assert [r["kind"] for r in ownership["recommendations"]] == ["repair", "repair"]


def test_a_broken_root_elsewhere_does_not_block_an_unrelated_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch, left=False)
    ownership = locate(project, capsys, "--automation-id", "refreshButton")
    assert ownership["action"] == "add"
    (root,) = ownership["unavailableRoots"]
    assert root["path"] == "page.py::FixturePage.left" and root["mayHoldControl"] is False


def _unreadable() -> Any:
    raise WtkError("The control could not be read.")


def test_a_partly_readable_chain_lowers_the_confidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch, clear_left=True)
    project.nodes["right_group"].parent = _unreadable  # type: ignore[method-assign]
    ownership = locate(project, capsys, "--ref", ref(project, project.nodes["clear"]))
    assert ownership["partial"]["ancestors"] is True
    (best,) = ownership["recommendations"]
    assert best["class"]["name"] == "SuggestionBox" and best["confidence"] == "medium"


def test_unreadable_ancestors_never_put_the_control_on_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = fixture(tmp_path, monkeypatch)
    project.nodes["clear"].parent = _unreadable  # type: ignore[method-assign]
    ownership = locate(project, capsys, "--ref", ref(project, project.nodes["clear"]))
    assert ownership["partial"]["ancestors"] is True
    assert (ownership["action"], ownership["recommendations"]) == ("unclear", [])
    assert "Inspect the window again" in ownership["message"]


def test_the_lookup_service_returns_ownership_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = fixture(tmp_path, monkeypatch)
    spec = TargetSpec(filter=NodeFilter(name="Clear"))
    assert lookup_target(project.app, spec, project.coverage()).ownership is None
    found = lookup_target(
        project.app,
        spec,
        project.coverage(),
        inventory=build_inventory(project.root),
        ownership=True,
    )
    assert found.ownership is not None and found.ownership.best is not None
    assert found.ownership.best.kind == "component"
    assert str(project.root) not in str(found.ownership.to_dict())


# -- the WPF object tree ----------------------------------------------------------------------------

OBJECT_PAGES = """
from wintestkit import Element, Page, Window


class Box(Page):
    root = Element("WPFControlName", "boxMark")


class Objects(Page):
    window = Window("Name", "Window 1")
    box = Box()
"""


def test_a_peerless_object_inside_a_component_gets_a_relative_locator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n", encoding="utf-8"
    )
    (tmp_path / "objects_page.py").write_text(OBJECT_PAGES, encoding="utf-8")
    fake = ObjectApp(
        monkeypatch,
        Node("Grid", "", "", Node("Border", "", "boxMark", Node("Border", "", "saveMark"))),
    )
    monkeypatch.setattr(wpf_resolve, "route", fake.route)
    monkeypatch.setattr(wpf_resolve, "query", fake.query)
    known = object_tree_fake.condition_ok
    monkeypatch.setattr(  # the fake agent has no type test; every object here is a Border
        object_tree_fake,
        "condition_ok",
        lambda node, window_node, key, expected: (
            node.type_name == "Border"
            if key == "type:Is"
            else known(node, window_node, key, expected)
        ),
    )
    monkeypatch.setattr(inspection, "require_wpf_provider", lambda: None)
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")
    monkeypatch.setattr(App, "pids", property(lambda self: [1]))
    monkeypatch.setattr(App, "companion_pids", property(lambda self: []))
    monkeypatch.setattr(coverage_module.win32, "top_level_windows", lambda pids: [1001])
    monkeypatch.setattr(coverage_module.win32, "window_class_name", lambda hwnd: "Window")
    cfg = load_config(tmp_path)
    spec = TargetSpec(window="Window 1", filter=NodeFilter(automation_id="saveMark"), backend="wpf")
    result = lookup_target(fake.app, spec, Coverage(ModuleLoader(cfg), cfg), ownership=True)
    assert result.ownership is not None
    best = result.ownership.best
    assert best is not None and best.kind == "component"
    assert best.owner is not None and best.owner["name"] == "Box"
    assert best.candidate is not None and best.candidate["verified"]
    assert [(check.label, check.status) for check in best.verification] == [("box", "verified")]
