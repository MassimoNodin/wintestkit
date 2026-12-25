from __future__ import annotations

import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_locate import ref_of
from test_lookup import build_project

from wintestkit import runtime
from wintestkit.cli import main

ROOT = Path(__file__).resolve().parents[3]


def copy_example(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    shutil.copytree(
        ROOT / "examples" / name,
        root,
        ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.pyc", ".pytest_cache"),
    )
    return root


def files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def run(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, Any]]:
    capsys.readouterr()
    code = main(["--root", str(root), *args, "--json"])
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["version"] == 1 and result["command"] == args[0]
    return code, result


@pytest.fixture(autouse=True)
def clean_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    original_path = sys.path[:]
    original_modules = dict(sys.modules)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    yield
    runtime.reset()
    sys.path[:] = original_path
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if file and Path(file).resolve().is_relative_to(tmp_path):
            del sys.modules[name]
    for name, module in original_modules.items():
        if name not in sys.modules:
            sys.modules[name] = module


def test_natural_language_finds_existing_add(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = copy_example(tmp_path, "calculator-tests")
    before = files(root)
    code, doc = run(root, capsys, "find", "add two numbers")
    assert (code, doc["status"], doc["complete"]) == (0, "ok", True)
    assert doc["results"][0]["id"].endswith("CalculatorModePage.add")
    assert files(root) == before


def test_reuse_existing_intent_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = copy_example(tmp_path, "calculator-tests")
    before = files(root)
    code, doc = run(root, capsys, "find", "add", "--intent")
    assert (code, doc["status"], doc["complete"]) == (0, "ok", True)
    assert any(item["id"].endswith("CalculatorModePage.add") for item in doc["results"])
    code, doc = run(root, capsys, "describe", "pages/standard.py::StandardPage")
    assert (code, doc["status"], doc["complete"]) == (0, "ok", True)
    page = doc["results"][0]
    assert (
        next(x for x in page["intents"] if x["path"] == "add")["signature"]
        == "add(first: int, second: int) -> None"
    )
    assert next(x for x in page["selectors"] if x["path"] == "operators.plus")["definition"][
        "id"
    ].endswith("StandardOperators.plus")
    code, doc = run(root, capsys, "usages", "pages/standard.py::StandardPage.add")
    assert (code, doc["status"], doc["complete"]) == (0, "ok", True)
    assert doc["declaration"]["id"].endswith("CalculatorModePage.add") and doc["results"]
    for command in ("lint", "duplicates"):
        code, doc = run(root, capsys, command)
        assert code == 0 and doc["complete"] is True and not doc["results"]
    assert files(root) == before


def test_fake_existing_binding_and_stale_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = build_project(tmp_path, monkeypatch)
    before = files(tmp_path)
    ref = ref_of(project, project.nodes["right"])
    code, doc = run(tmp_path, capsys, "locate", "--ref", ref)
    assert (code, doc["status"], doc["complete"]) == (0, "ok", True)
    item = doc["results"][0]
    assert item["status"] == "exact"
    bindings = [b for entry in item["exact"] for b in entry["bindings"]]
    assert [b["target"] for b in bindings] == ["page.py::FixturePage.right.suggestion"]
    assert "SuggestionRight" in bindings[0]["locator"]
    code, doc = run(tmp_path, capsys, "usages", "page.py::FixturePage.right.suggestion")
    assert (
        code == 0
        and doc["complete"]
        and doc["declaration"]["id"] == "page.py::SuggestionBox.suggestion"
    )
    from rpc_support import RpcElement

    group = project.window.children_list[1]
    group.children_list.remove(project.nodes["right"])
    replacement = RpcElement("Button", "Scoped suggestion")
    replacement.runtime_id = "42.100.999"
    group.add(replacement)
    code, doc = run(tmp_path, capsys, "locate", "--ref", ref)
    assert (code, doc["status"], doc["complete"], doc["error"]["code"]) == (
        2,
        "error",
        False,
        "stale",
    )
    assert "Inspect the window again" in doc["error"]["message"]
    assert files(tmp_path) == before


def test_extend_component_and_check_both_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_ownership import fixture

    project = fixture(tmp_path, monkeypatch, clear_left=True)
    before = files(tmp_path)
    ref = ref_of(project, project.nodes["clear"])
    code, doc = run(tmp_path, capsys, "locate", "--ref", ref)
    assert (code, doc["status"], doc["complete"]) == (0, "empty", True)
    item = doc["results"][0]
    assert not item["exact"] and item["ownership"]["action"] == "extend"
    best = item["ownership"]["recommendations"][0]
    assert best["class"]["id"] == "page.py::SuggestionBox" and best["mount"]["path"] == "right"
    assert best["affects"] == [
        "page.py::FixturePage.left.clear",
        "page.py::FixturePage.right.clear",
    ]
    code, doc = run(tmp_path, capsys, "suggest", "--ref", ref)
    assert code == 0 and doc["complete"] and doc["results"][0]["action"] == "add"
    candidate = doc["results"][0]["ownership"]["recommendations"][0]["candidate"]
    assert candidate["verified"] and candidate["relativeTo"] == "page.py::FixturePage.right"
    page = tmp_path / "page.py"
    source = page.read_text(encoding="utf-8")
    anchor = '    suggestion = Button("Name", "Scoped suggestion")'
    assert source.count(anchor) == 1
    page.write_text(
        source.replace(anchor, anchor + "\n    clear = " + candidate["code"]), encoding="utf-8"
    )
    for side in ("left", "right"):
        code, doc = run(tmp_path, capsys, "check", f"page.py::FixturePage.{side}.clear")
        assert code == 0 and doc["complete"] and doc["results"][0]["status"] == "found", str(
            doc.get("error")
        )
        assert doc["results"][0]["matchCount"] == 1
    for command in ("lint", "duplicates"):
        code, doc = run(tmp_path, capsys, command)
        assert code == 0 and doc["complete"] and not doc["results"]
    after = files(tmp_path)
    assert set(after) == set(before) and all(
        after[k] == before[k] for k in before if k != "page.py"
    )


def test_broken_ambiguous_and_partial_are_not_absence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from test_lookup import PAGES

    pages = PAGES.replace(
        '    twice = Element("Name", "Twice")',
        '    twice = Element("Name", "Twice")\n    gone = Element("AutomationId", "missing")',
    )
    build_project(tmp_path, monkeypatch, pages)
    before = files(tmp_path)
    for name, status, count in [("gone", "not_found", 0), ("twice", "ambiguous", 2)]:
        code, doc = run(tmp_path, capsys, "check", f"page.py::FixturePage.{name}")
        assert code == 1 and doc["complete"] and doc["results"][0]["status"] == status
        assert doc["results"][0]["matchCount"] == count
    for args, error, status in [
        (["--automation-id", "missing"], "not-found", 1),
        (["--name", "Twice"], "ambiguous", 2),
    ]:
        code, doc = run(tmp_path, capsys, "locate", *args)
        assert (code, doc["status"], doc["complete"], doc["error"]["code"]) == (
            status,
            "error",
            False,
            error,
        )
        assert doc["error"]["message"]
    code, doc = run(tmp_path, capsys, "inspect", "--nodes", "--max-nodes", "2")
    assert code == 0 and doc["status"] == "partial" and not doc["complete"]
    code, doc = run(
        tmp_path, capsys, "locate", "--automation-id", "saveButton", "--max-seconds", "0"
    )
    assert code == 0 and doc["status"] == "partial" and not doc["complete"]
    assert doc["results"][0]["search"]["outcome"] == "incomplete"
    code, doc = run(tmp_path, capsys, "coverage", "--max-nodes", "2")
    assert code == 0 and doc["status"] == "partial" and not doc["complete"]
    assert doc["completeness"]["traversalComplete"] is False
    assert files(tmp_path) == before


def managed_example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import object_tree_fake
    from object_tree_fake import FakeApp, Node

    from wintestkit import coverage as coverage_module
    from wintestkit.app import App
    from wintestkit.commands import common
    from wintestkit.engine import resolve as resolver
    from wintestkit.engine import wpf_resolve
    from wintestkit.live import inspection
    from wintestkit.uia import patterns

    monkeypatch.setattr(patterns, "has_pattern", lambda element, name: True)
    root = copy_example(tmp_path, "wpf-fixture-tests")
    page = root / "pages.py"
    source = page.read_text(encoding="utf-8")
    source = source.replace(
        'Window("ClrFullClassName", "WinTestKit.Fixture.MainWindow")', 'Window("Name", "Window 1")'
    )
    page.write_text(source, encoding="utf-8")
    fake = FakeApp(
        monkeypatch,
        Node(
            "Grid",
            "",
            "",
            Node(
                "GroupBox",
                "",
                "SuggestionLeft",
                Node("Button", "Scoped suggestion", "", Node("Text", "Scoped suggestion")),
                Node("Button", "Clear", "clearMark"),
            ),
            Node(
                "GroupBox",
                "",
                "SuggestionRight",
                Node("Button", "Scoped suggestion", "", Node("Text", "Scoped suggestion")),
                Node("Button", "Clear", "clearMark"),
            ),
        ),
    )
    monkeypatch.setattr(common, "attach_app", lambda cfg, **kwargs: fake.app)
    fake.windows[0].runtime_id = ""
    from types import SimpleNamespace

    from wintestkit.uia import element as uia_element

    monkeypatch.setattr(
        fake.inspector,
        "state_get",
        lambda *args, **kwargs: SimpleNamespace(
            bounds=None,
            visible_bounds=None,
            enabled=True,
            offscreen=False,
            focused=False,
            uia_runtime_id=(),
            window_handle=1001,
        ),
    )
    monkeypatch.setattr(uia_element, "from_handle", lambda hwnd: fake.windows[0])
    from wintestkit.backends.element import WpfElement

    plain_info = WpfElement.info

    def info(element: WpfElement, with_patterns: bool = False) -> Any:
        """Buttons and their text report a UI Automation control type, as real peers do."""
        found = plain_info(element, with_patterns)
        type_name = fake.inspector.node_of(element).type_name
        return replace(found, control_type=type_name) if type_name in ("Button", "Text") else found

    monkeypatch.setattr(WpfElement, "info", info)
    monkeypatch.setattr(wpf_resolve, "route", lambda window, **kwargs: fake.route(window))
    from wintestkit.engine.wpf_resolve import QueryMatches

    def query(root: Any, locator: Any, **kwargs: Any) -> Any:
        matches = fake.query(root, locator, **kwargs)
        return QueryMatches(
            element
            for element in matches
            if all(
                expected is None or actual == expected
                for actual, expected in (
                    (fake.inspector.node_of(element).name, locator.automation_id),
                    (fake.inspector.node_of(element).text, locator.name),
                    (fake.inspector.node_of(element).type_name, locator.control_type),
                )
            )
        )

    monkeypatch.setattr(wpf_resolve, "query", query)
    monkeypatch.setattr(resolver, "wpf_query", query)
    known = object_tree_fake.condition_ok
    monkeypatch.setattr(
        object_tree_fake,
        "condition_ok",
        lambda node, window_node, key, expected: (
            ("Fixture." + node.type_name) == expected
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
    return root


def test_managed_existing_and_extend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = managed_example(tmp_path, monkeypatch)
    before = files(root)
    code, doc = run(root, capsys, "inspect", "--objects", "--name", "Scoped suggestion")
    assert code == 0 and doc["complete"]
    right = next(n for n in doc["results"] if "SuggestionRight" in str(n["ancestors"]))
    assert right.get("ref")
    code, doc = run(root, capsys, "locate", "--ref", right["ref"])
    assert code == 0 and doc["complete"] and doc["results"][0]["status"] == "exact", json.dumps(
        doc, indent=2
    )
    bindings = [b for entry in doc["results"][0]["exact"] for b in entry["bindings"]]
    assert [b["target"] for b in bindings] == ["pages.py::FixturePage.right.suggestion"]
    assert "SuggestionRight" in bindings[0]["locator"]
    code, doc = run(root, capsys, "usages", "pages.py::FixturePage.right.suggestion")
    assert (
        code == 0
        and doc["complete"]
        and doc["declaration"]["id"] == "pages.py::SuggestionBox.suggestion"
    )
    code, inspected = run(root, capsys, "inspect", "--objects", "--automation-id", "clearMark")
    assert code == 0 and inspected["complete"]
    clear = next(n for n in inspected["results"] if "SuggestionRight" in str(n["ancestors"]))
    code, doc = run(root, capsys, "locate", "--ref", clear["ref"])
    assert code == 0 and doc["complete"] and not doc["results"][0]["exact"], json.dumps(
        doc, indent=2
    )
    best = doc["results"][0]["ownership"]["recommendations"][0]
    assert best["class"]["id"] == "pages.py::SuggestionBox"
    assert best["affects"] == [
        "pages.py::FixturePage.left.clear",
        "pages.py::FixturePage.right.clear",
    ], best
    code, doc = run(root, capsys, "suggest", "--ref", clear["ref"])
    assert code == 0 and doc["complete"], json.dumps(doc, indent=2)
    candidate = doc["results"][0]["ownership"]["recommendations"][0]["candidate"]
    assert candidate["verified"] and candidate["relativeTo"] == "pages.py::FixturePage.right"
    page = root / "pages.py"
    source = page.read_text(encoding="utf-8")
    anchor = '    suggestion = Button(["ControlType", "Name"], ["Button", "Scoped suggestion"])'
    assert source.count(anchor) == 1
    page.write_text(
        source.replace(anchor, anchor + "\n    clear = " + candidate["code"]), encoding="utf-8"
    )
    for target in ("left.clear", "right.clear", "left.suggestion", "right.suggestion"):
        code, doc = run(root, capsys, "check", f"pages.py::FixturePage.{target}")
        assert (
            code == 0
            and doc["complete"]
            and doc["results"][0]["status"] == "found"
            and doc["results"][0]["matchCount"] == 1
        )
    for command in ("lint", "duplicates"):
        code, doc = run(root, capsys, command)
        assert code == 0 and doc["complete"] and not doc["results"]
    after = files(root)
    assert set(after) == set(before) and all(
        after[k] == before[k] for k in before if k != "pages.py"
    )
