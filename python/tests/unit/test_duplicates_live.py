"""Live overlap analysis against fake windows and trusted temporary pages."""

import json
from pathlib import Path

import pytest
from test_lookup import build_project

from wintestkit import runtime
from wintestkit.commands import common
from wintestkit.inventory import build_inventory
from wintestkit.live.live_duplicates import find_live_duplicates

PAGES = """
from wintestkit import Page, Element, Elements, Window
class Box(Page):
    root = Element("AutomationId", "SuggestionLeft")
    item = Element("Name", "Scoped suggestion")
class Home(Page):
    window = Window("Name", "Orders")
    left = Box()
    right = Box(root=Element("AutomationId", "SuggestionRight"))
    first = Element("AutomationId", "saveButton")
    second = Element("Name", "Save")
    collection = Elements("AutomationId", "saveButton")
    missing = Element("AutomationId", "missing")
    ambiguous = Element("Name", "Twice")
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yield build_project(tmp_path, monkeypatch, PAGES)
    runtime.reset()


def test_distinct_locators_containment_and_exclusions(project):
    result = find_live_duplicates(
        project.app, project.coverage(), inventory=build_inventory(project.root)
    )
    data = result.to_document()
    assert {item["kind"] for item in data["results"]} == {"duplicate", "containment"}
    group = next(item for item in data["results"] if item["kind"] == "containment")
    assert group["evidence"] == "exact"
    assert {x["definition"]["id"].split(".")[-1] for x in group["declarations"]} == {
        "first",
        "second",
        "collection",
    }
    assert group["node"]["name"] == "Save"
    assert group["node"]["ref"].startswith("wtkref1.")
    assert any(e["reason"] == "ambiguous" for e in data["exclusions"])
    assert any(e["reason"] == "unresolved" for e in data["exclusions"])
    assert str(project.root) not in json.dumps(data)


def test_aliases_and_separate_mounts_are_not_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pages = """
from wintestkit import Page, Element, Window
class Box(Page):
    root = Element("AutomationId", "SuggestionLeft")
    item = Element("Name", "Scoped suggestion")
class Home(Page):
    window = Window("Name", "Orders")
    left = Box()
    right = Box(root=Element("AutomationId", "SuggestionRight"))
class Derived(Home):
    pass
"""
    project = build_project(tmp_path, monkeypatch, pages)
    result = find_live_duplicates(project.app, project.coverage())
    assert not result.results
    runtime.reset()


def test_two_single_definitions_are_duplicates(project):
    source = project.root / "page.py"
    source.write_text(
        PAGES.replace('    collection = Elements("AutomationId", "saveButton")\n', ""),
        encoding="utf-8",
    )
    result = find_live_duplicates(project.app, project.coverage())
    assert result.results[0]["kind"] == "duplicate"
    assert len(result.results[0]["declarations"]) == 2


def test_budget_and_node_limit_are_partial(project):
    result = find_live_duplicates(project.app, project.coverage(), max_seconds=0)
    assert not result.complete
    assert result.truncation and result.truncation.reason == "timeout"
    assert result.completeness["pendingBindings"] > 0
    result = find_live_duplicates(project.app, project.coverage(), max_nodes=1)
    assert not result.complete
    assert result.truncation is not None


def test_cli_app_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    from wintestkit.cli import main

    build_project(tmp_path, monkeypatch, PAGES)

    def fail(*args, **kwargs):
        raise common.CommandError("App is not running.", common.EXIT_ENVIRONMENT)

    monkeypatch.setattr(common, "attach_app", fail)
    assert main(["--root", str(tmp_path), "duplicates", "--live", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["status"] == "error"
    runtime.reset()


def test_fresh_resolution_after_node_changes(project):
    coverage = project.coverage()
    first = find_live_duplicates(project.app, coverage)
    assert first.results
    project.nodes["save"].name = "Changed"
    second = find_live_duplicates(project.app, coverage)
    assert not any(group["kind"] == "duplicate" for group in second.results)


def test_sensitive_node_name_and_locator_are_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pages = """
from wintestkit import Page, Element, Window
class Home(Page):
    window = Window("Name", "Orders")
    a = Element("AutomationId", "passwordBox")
    b = Element("Name", "hunter2")
"""
    project = build_project(tmp_path, monkeypatch, pages)
    result = find_live_duplicates(project.app, project.coverage())
    assert len(result.results) == 1
    assert result.results[0]["node"]["name"] is None
    assert "hunter2" not in json.dumps(result.to_document())
    runtime.reset()


def test_page_import_errors_are_excluded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project = build_project(tmp_path, monkeypatch, PAGES + '\nraise RuntimeError("bad page")\n')
    result = find_live_duplicates(
        project.app, project.coverage(), inventory=build_inventory(project.root)
    )
    assert not result.complete
    assert any(entry["reason"] == "page-import-error" for entry in result.exclusions)
    runtime.reset()


def test_cli_live_json(project, capsys):
    from wintestkit.cli import main

    assert main(["--root", str(project.root), "duplicates", "--live", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["mode"] == "live"
    assert any(item["kind"] == "duplicate" for item in data["results"])


def test_unreadable_branch_makes_coverage_and_duplicates_partial(project, monkeypatch):
    from wintestkit.errors import UIAError
    from wintestkit.live.coverage_report import coverage_report

    def fail(*args, **kwargs):
        raise UIAError("unreadable")

    monkeypatch.setattr(project.nodes["refresh"], "info", fail)
    coverage = coverage_report(project.app, project.coverage())
    assert not coverage.complete
    assert coverage.to_document()["status"] == "partial"
    duplicates = find_live_duplicates(project.app, project.coverage())
    assert not duplicates.complete
    assert duplicates.to_document()["status"] == "partial"
