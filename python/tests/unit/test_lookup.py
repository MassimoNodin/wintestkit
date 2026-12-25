"""The reverse-lookup service: identity, ambiguity, freshness, repair and peerless objects."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeApp, FakeElement, stabilize
from object_tree_fake import FakeApp as ObjectApp
from object_tree_fake import Node
from rpc_support import RpcElement, make_server

from wintestkit import coverage as coverage_module
from wintestkit import runtime
from wintestkit.app import App
from wintestkit.commands import common
from wintestkit.config import load_config
from wintestkit.coverage import Coverage
from wintestkit.engine import query, wpf_resolve
from wintestkit.engine.locator import Locator
from wintestkit.inventory import build_inventory
from wintestkit.live import inspection
from wintestkit.live.lookup import (
    lookup_target,
    suggest_for_target,
    validate_binding,
    validate_locator,
)
from wintestkit.live.nodes import NodeFilter
from wintestkit.live.targets import TargetSpec
from wintestkit.targets import ModuleLoader
from wintestkit.uia import patterns

PAGES = """
from wintestkit import Button, Element, Page, Text, Window


class SuggestionBox(Page):
    root = Element("AutomationId", "SuggestionLeft")
    suggestion = Button("Name", "Scoped suggestion")


class SummaryBox(Page):
    root = Element("AutomationId", "SummaryPanel")
    total = Text("AutomationId", "totalText")


class FixturePage(Page):
    window = Window("Name", "Orders")
    left = SuggestionBox()
    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))
    save = Button("AutomationId", "saveButton")
    twice = Element("Name", "Twice")
    summary = SummaryBox()
"""


@dataclass
class Project:
    root: Path
    app: FakeApp
    window: RpcElement
    nodes: dict[str, RpcElement]
    server: Any
    output: Any

    def coverage(self) -> Coverage:
        cfg = load_config(self.root)
        return Coverage(ModuleLoader(cfg), cfg)


def _button(name: str, automation_id: str = "") -> RpcElement:
    return RpcElement("Button", name, automation_id)


def build_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pages: str = PAGES) -> Project:
    """A project with page files and a fake application (two panels, a moved summary, more)."""
    server, output, _ = make_server(tmp_path, monkeypatch)
    (tmp_path / "page.py").write_text(pages, encoding="utf-8")
    left = _button("Scoped suggestion")
    right = _button("Scoped suggestion")
    nodes = {
        "left": left,
        "right": right,
        "save": _button("Save", "saveButton"),
        "twice1": RpcElement("Text", "Twice"),
        "twice2": RpcElement("Text", "Twice"),
        "total": RpcElement("Text", "42", "totalText"),
        "refresh": _button("Refresh", "refreshButton"),
        "apply_filters": _button("Apply"),
        "apply_totals": _button("Apply"),
        "password": RpcElement("Edit", "hunter2", "passwordBox"),
    }
    groups = [
        RpcElement("Group", "", "SuggestionLeft", children=[left]),
        RpcElement("Group", "", "SuggestionRight", children=[right]),
        RpcElement("Group", "Filters", "filtersGroup", children=[nodes["apply_filters"]]),
        RpcElement("Group", "Totals", "totalsGroup", children=[nodes["apply_totals"]]),
    ]
    rest = [nodes[key] for key in ("save", "twice1", "twice2", "total", "refresh", "password")]
    window = RpcElement("Window", "Orders", "ordersWindow", children=[*groups, *rest])
    stabilize(window, 100)
    app = FakeApp([window])
    server.app = app
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    monkeypatch.setattr(common, "attach_app", lambda cfg, **kwargs: app)
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")
    # Typed checks pass; a button that also toggles would be a ToggleButton.
    monkeypatch.setattr(patterns, "has_pattern", lambda element, name: name != "Toggle")
    monkeypatch.setattr(coverage_module.win32, "top_level_windows", lambda pids: [100])
    monkeypatch.setattr(coverage_module.win32, "window_class_name", lambda hwnd: "Window")
    monkeypatch.setattr(coverage_module.win32, "process_creation_time", lambda pid: 1)
    monkeypatch.setenv("WTK_BACKEND", "uia")
    monkeypatch.setenv("WTK_TIMEOUT", "0.2")
    runtime.reset()
    return Project(tmp_path, app, window, nodes, server, output)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    yield build_project(tmp_path, monkeypatch)
    runtime.reset()


def query_spec(**filters: Any) -> TargetSpec:
    return TargetSpec(filter=NodeFilter(**filters))


def ref_spec(project: Project, element: FakeElement) -> TargetSpec:
    """A reference to exactly ``element``, as ``wtk inspect --json`` would return it."""
    result = inspection.inspect_windows(project.app, [project.window])
    node = next(item for item in result.nodes if item.element is element)
    from wintestkit.live.refs import TargetRef

    return TargetSpec(ref=TargetRef.decode(node.ref))


def test_each_mount_is_found_only_under_its_own_bindings(project: Project) -> None:
    coverage = project.coverage()
    inventory = build_inventory(project.root)
    right = lookup_target(
        project.app, ref_spec(project, project.nodes["right"]), coverage, inventory=inventory
    )
    assert right.status == "exact"
    assert right.targets == ("page.py::FixturePage.right.suggestion",)
    (binding,) = right.exact[0]["bindings"]
    assert 'within=Element[AutomationId="SuggestionRight"]' in binding["locator"]
    assert binding["override"]["keyword"] == "root" and binding["override"]["file"] == "page.py"
    assert right.exact[0]["file"] == "page.py"  # project-relative, never an absolute path
    assert str(project.root) not in str(right.to_dict())
    elsewhere = {
        candidate.definition["bindings"][0]["target"]: candidate.reason
        for candidate in right.candidates
    }
    assert elsewhere == {"page.py::FixturePage.left.suggestion": "resolved-elsewhere"}
    left = lookup_target(
        project.app, ref_spec(project, project.nodes["left"]), coverage, inventory=inventory
    )
    assert left.targets == ("page.py::FixturePage.left.suggestion",)


def test_a_definition_matching_two_controls_is_ambiguous_not_exact(project: Project) -> None:
    result = lookup_target(
        project.app, ref_spec(project, project.nodes["twice1"]), project.coverage()
    )
    assert result.status == "ambiguous" and result.exact == ()
    (candidate,) = result.repairs
    assert candidate.reason == "ambiguous" and candidate.contains_node is True
    assert candidate.diagnostic is not None and candidate.diagnostic["matchCount"] == 2
    assert result.search.outcome == "no-verified-match" and result.complete


def test_a_broken_root_is_a_repair_candidate(project: Project) -> None:
    result = lookup_target(project.app, query_spec(automation_id="totalText"), project.coverage())
    assert result.status == "candidate" and result.exact == ()
    (candidate,) = result.repairs
    assert candidate.reason == "root-unresolved" and candidate.fit == ("automationId",)
    assert candidate.definition["bindings"][0]["target"] == "page.py::FixturePage.summary.total"


def test_a_scan_without_a_match_never_claims_the_project_has_none(project: Project) -> None:
    result = lookup_target(
        project.app, query_spec(automation_id="refreshButton"), project.coverage()
    )
    assert result.status == "unresolved" and result.complete
    assert result.search.outcome == "no-verified-match"
    assert "does not show that the project has" in result.message
    assert "inspected state only" in result.search.note
    state = result.to_dict()["state"]
    assert state["process"] == {"id": 1, "start": "2026-01-01T00:00:00Z"}
    assert state["window"] == {"title": "Orders", "handle": 100}
    assert state["backend"] == "uia" and state["catalogue"]["revision"]


def test_an_exhausted_time_budget_is_partial_with_pending_definitions(project: Project) -> None:
    result = lookup_target(
        project.app, query_spec(automation_id="saveButton"), project.coverage(), max_seconds=0
    )
    assert result.status == "partial" and not result.complete
    assert result.search.pending > 0 and result.search.outcome == "incomplete"
    assert any(item.code == "pending" for item in result.diagnostics)


def test_a_page_that_cannot_be_imported_makes_the_search_incomplete(project: Project) -> None:
    (project.root / "broken.py").write_text(
        "from wintestkit import Button, Page\nraise RuntimeError('x')\n\n\n"
        "class Hidden(Page):\n    refresh = Button('AutomationId', 'refreshButton')\n",
        encoding="utf-8",
    )
    result = lookup_target(
        project.app,
        query_spec(automation_id="refreshButton"),
        project.coverage(),
        inventory=build_inventory(project.root),
    )
    assert not result.complete and result.status in {"partial", "candidate"}
    assert any(item.code == "page-not-loaded" for item in result.diagnostics)
    static = [item for item in result.candidates if item.source == "inventory"]
    assert [item.reason for item in static] == ["not-loaded"]
    assert static[0].definition["file"] == "broken.py"


def test_a_control_replaced_inside_the_same_window_is_resolved_again(project: Project) -> None:
    coverage = project.coverage()
    spec = query_spec(automation_id="saveButton")
    first = lookup_target(project.app, spec, coverage, fresh=False)
    again = lookup_target(project.app, spec, coverage, fresh=False)
    assert first.status == again.status == "exact"
    assert first.state is not None and not first.state.cached
    assert again.state is not None and again.state.cached and again.state.cache_age is not None

    old = project.nodes["save"]
    replacement = _button("Save", "saveButton")
    replacement.runtime_id = "42.100.999"
    replacement._parent = project.window
    children = project.window.children_list
    children[children.index(old)] = replacement
    old.is_alive = lambda: False  # type: ignore[method-assign]

    after = lookup_target(project.app, spec, coverage, fresh=False)
    assert after.status == "exact" and after.state is not None and not after.state.cached
    assert after.state.epoch != again.state.epoch


def test_a_control_that_appeared_is_not_hidden_by_a_cached_miss(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(coverage_module, "PROBE_INTERVAL", 0.0)
    coverage = project.coverage()
    save = project.nodes["save"]
    project.window.children_list.remove(save)
    spec = query_spec(automation_id="refreshButton")
    lookup_target(project.app, spec, coverage, fresh=False)  # caches the miss of ``save``
    project.window.add(save)
    found = lookup_target(
        project.app, query_spec(automation_id="saveButton"), coverage, fresh=False
    )
    assert found.status == "exact"


def test_suggest_reuses_repairs_or_adds(project: Project) -> None:
    coverage = project.coverage()
    reuse = suggest_for_target(project.app, query_spec(automation_id="saveButton"), coverage)
    assert (reuse.status, reuse.action, reuse.withheld) == ("exact", "reuse", "existing")
    assert reuse.suggestion is None
    assert [entry["target"] for entry in reuse.reuse] == ["page.py::FixturePage.save"]

    repair = suggest_for_target(project.app, query_spec(automation_id="totalText"), coverage)
    assert (repair.action, repair.withheld, repair.suggestion) == ("repair", "repair", None)

    add = suggest_for_target(project.app, query_spec(automation_id="refreshButton"), coverage)
    assert (add.status, add.action) == ("exact", "add")
    assert add.suggestion is not None and add.suggestion["verified"]
    assert add.suggestion["snippet"] == ('    refresh = Button("AutomationId", "refreshButton")')
    assert add.suggestion["imports"] == ["from wintestkit import Button, Window"]

    forced = suggest_for_target(
        project.app, query_spec(automation_id="saveButton"), coverage, new=True
    )
    assert forced.action == "add" and forced.suggestion is not None
    assert "partial-evidence" in [note["code"] for note in forced.suggestion["fragility"]]


def test_generated_snippet_loads_as_a_page_and_resolves_to_the_same_control(
    project: Project,
) -> None:
    target = project.nodes["apply_totals"]
    result = suggest_for_target(project.app, ref_spec(project, target), project.coverage())
    suggestion = result.suggestion
    assert suggestion is not None and suggestion["verified"] and suggestion["parentChain"]
    assert any(note["code"] == "scoped" for note in suggestion["fragility"])
    module = "\n".join(
        [
            *suggestion["imports"],
            "from wintestkit import Page",
            "",
            "",
            "class Generated(Page):",
            suggestion["window"]["snippet"],
            suggestion["snippet"],
            "",
        ]
    )
    file = project.root / "generated_page.py"
    file.write_text(module, encoding="utf-8")
    cfg = load_config(project.root)
    with runtime.config_scope(cfg):
        page = ModuleLoader(cfg).pages_in(file)["Generated"](project.app)  # type: ignore[arg-type]
        found = getattr(page, suggestion["attributeName"]).resolve_once()
    assert found is target


def test_a_control_that_fails_the_typed_check_is_declared_as_an_element(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(patterns, "has_pattern", lambda element, name: False)
    result = suggest_for_target(
        project.app, query_spec(automation_id="refreshButton"), project.coverage(), new=True
    )
    assert result.suggestion is not None and result.suggestion["elementClass"] == "Element"
    assert result.suggestion["code"].startswith("Element(")


def test_a_sensitive_controls_name_reaches_no_output(project: Project) -> None:
    result = suggest_for_target(
        project.app, query_spec(automation_id="passwordBox"), project.coverage()
    )
    assert result.action == "add" and result.suggestion is not None
    assert result.suggestion["attributeName"] == "password_box"
    assert "hunter2" not in str(result.to_dict())


def test_validating_one_binding_and_one_candidate_locator(project: Project) -> None:
    coverage = project.coverage()
    lookup = lookup_target(project.app, ref_spec(project, project.nodes["right"]), coverage)
    right = validate_binding(lookup, "page.py::FixturePage.right.suggestion")
    assert (right.status, right.same_target) == ("exact", True)
    left = validate_binding(lookup, "page.py::FixturePage.left.suggestion")
    assert (left.status, left.same_target) == ("unresolved", False)
    missing = validate_binding(lookup, "page.py::FixturePage.nothing")
    assert missing.status == "unresolved"

    assert lookup.node is not None
    within = Locator(automation_id="SuggestionRight")
    good = validate_locator(
        project.app, lookup.node, Locator(name="Scoped suggestion", within=within), coverage
    )
    assert (good.status, good.same_target) == ("exact", True)
    broad = validate_locator(project.app, lookup.node, Locator(name="Scoped suggestion"), coverage)
    assert (broad.status, broad.match_count) == ("ambiguous", 2)
    other = validate_locator(
        project.app, lookup.node, Locator(automation_id="saveButton"), coverage
    )
    assert (other.status, other.same_target) == ("unresolved", False)


def test_a_rejected_target_keeps_its_code(project: Project) -> None:
    result = lookup_target(project.app, query_spec(name=re.compile("Twice")), project.coverage())
    assert result.basis == "target" and result.status == "ambiguous"
    assert len(result.to_dict()["matches"]) == 2


OBJECT_PAGES = """
from wintestkit import Element, Page, Window


class Objects(Page):
    window = Window("Name", "Window 1")
    save = Element("WPFControlName", "saveMark")
    cancel = Element("WPFControlName", "cancelMark")
"""


def test_a_peerless_object_is_located_by_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n", encoding="utf-8"
    )
    (tmp_path / "objects_page.py").write_text(OBJECT_PAGES, encoding="utf-8")
    fake = ObjectApp(
        monkeypatch,
        Node("Grid", "", "", Node("Border", "", "saveMark"), Node("Border", "", "cancelMark")),
    )
    monkeypatch.setattr(wpf_resolve, "route", fake.route)
    monkeypatch.setattr(inspection, "require_wpf_provider", lambda: None)
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")
    monkeypatch.setattr(App, "pids", property(lambda self: [1]))
    monkeypatch.setattr(App, "companion_pids", property(lambda self: []))
    monkeypatch.setattr(coverage_module.win32, "top_level_windows", lambda pids: [1001])
    monkeypatch.setattr(coverage_module.win32, "window_class_name", lambda hwnd: "Window")
    cfg = load_config(tmp_path)
    spec = TargetSpec(window="Window 1", filter=NodeFilter(automation_id="saveMark"), backend="wpf")
    result = lookup_target(fake.app, spec, Coverage(ModuleLoader(cfg), cfg))
    assert result.node is not None and result.node.view.peerless
    assert result.status == "exact"
    assert result.targets == ("objects_page.py::Objects.save",)
    runtime.reset()
