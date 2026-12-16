"""``wtk suggest``: reuse first, repair before adding, verified snippets and editor parity."""

from __future__ import annotations

from typing import Any

import pytest
from fakes import FakeElement
from rpc_support import RpcElement, request
from test_locate import ref_of, run_cli
from test_lookup import Project, build_project

from wintestkit import runtime
from wintestkit.cli import main
from wintestkit.config import load_config
from wintestkit.engine import suggest
from wintestkit.engine.locator import Locator, WindowLocator


@pytest.fixture
def project(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    yield build_project(tmp_path, monkeypatch)
    runtime.reset()


def test_an_existing_definition_is_reused_and_nothing_is_generated(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(project, capsys, "suggest", "--automation-id", "saveButton")
    assert (code, data["command"], data["status"]) == (0, "suggest", "ok")
    (item,) = data["results"]
    assert (item["status"], item["action"], item["withheld"]) == ("exact", "reuse", "existing")
    assert item["suggestion"] is None
    assert [entry["target"] for entry in item["reuse"]] == ["page.py::FixturePage.save"]
    assert item["lookup"]["search"]["outcome"] == "verified-match"


def test_a_broken_root_is_repaired_before_any_new_selector(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(project, capsys, "suggest", "--automation-id", "totalText")
    (item,) = data["results"]
    assert (code, item["action"], item["suggestion"]) == (0, "repair", None)
    assert item["repair"][0]["reason"] == "root-unresolved"

    code, data = run_cli(project, capsys, "suggest", "--automation-id", "totalText", "--new")
    (item,) = data["results"]
    assert item["action"] == "add" and item["suggestion"]["verified"]
    assert "partial-evidence" in [note["code"] for note in item["suggestion"]["fragility"]]


def test_a_new_control_gets_a_typed_verified_snippet(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(project, capsys, "suggest", "--automation-id", "refreshButton")
    (item,) = data["results"]
    assert (code, data["status"], item["status"], item["action"]) == (0, "ok", "exact", "add")
    generated = item["suggestion"]
    assert generated["elementClass"] == "Button"
    assert generated["strategy"] == "automation_id"
    assert generated["snippet"] == '    refresh = Button("AutomationId", "refreshButton")'
    assert generated["window"]["snippet"] == '    window = Window("Name", "Orders")'
    assert (generated["matchCount"], generated["candidateMatches"], generated["unique"]) == (
        1,
        1,
        True,
    )
    assert generated["verification"] == {
        "method": "resolve-and-compare",
        "sameTarget": True,
        "note": "Resolving the locator returned the selected control.",
    }


def test_a_unique_match_on_another_control_is_not_verified(project: Project) -> None:
    window = WindowLocator(title="Orders")
    with runtime.config_scope(load_config(project.root)):
        same, count = suggest.verify_locator(
            project.app,  # type: ignore[arg-type]
            window,
            Locator(automation_id="saveButton"),
            project.nodes["refresh"],  # type: ignore[arg-type]
        )
    assert (same, count) == (False, 1)


def test_position_based_selectors_are_flagged(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    nodes = [RpcElement("Image"), RpcElement("Image")]
    for node, suffix in zip(nodes, ("901", "902"), strict=True):
        node.runtime_id = f"42.100.{suffix}"
        node.native_window_handle = 0
        project.window.add(node)
    code, data = run_cli(project, capsys, "suggest", "--ref", ref_of(project, nodes[1]))
    generated = data["results"][0]["suggestion"]
    assert code == 0 and generated["strategy"] == "index" and generated["verified"]
    assert generated["candidateMatches"] == 2
    assert "index-fallback" in [note["code"] for note in generated["fragility"]]


def test_the_window_itself_has_no_selector(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(project, capsys, "suggest", "--automation-id", "ordersWindow", "--new")
    (item,) = data["results"]
    assert (code, item["action"], item["suggestion"]) == (1, "none", None)
    assert "inside the window" in item["message"]


def test_managed_winforms_is_reported_as_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from wintestkit.backends.element import WpfElement

    node = object.__new__(WpfElement)
    node.ref = SimpleNamespace(is_winforms=True)  # type: ignore[assignment]
    assert suggest.unsupported_reason(node) == (
        "Locator suggestions are not available for WinForms yet"
    )
    assert suggest.unsupported_reason(FakeElement("Button")) is None  # type: ignore[arg-type]


def test_text_output_shows_the_snippet_or_what_to_reuse(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    root = str(project.root)
    assert main(["--root", root, "suggest", "--automation-id", "saveButton"]) == 0
    out = capsys.readouterr().out
    assert "Reuse it" in out and "page.py::FixturePage.save" in out and "--new" in out

    assert main(["--root", root, "suggest", "--automation-id", "refreshButton"]) == 0
    out = capsys.readouterr().out
    assert "from wintestkit import Button, Window" in out
    assert 'refresh = Button("AutomationId", "refreshButton")' in out
    assert "verified: yes" in out


def test_nothing_is_written_to_the_project(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {path.name: path.read_bytes() for path in project.root.glob("*.py")}
    run_cli(project, capsys, "suggest", "--automation-id", "refreshButton")
    assert {path.name: path.read_bytes() for path in project.root.glob("*.py")} == before


@pytest.mark.parametrize("node", ["save", "refresh", "apply_totals", "right"])
def test_suggest_new_and_suggest_locator_agree(
    project: Project, capsys: pytest.CaptureFixture[str], node: str
) -> None:
    element = project.nodes[node]
    code, data = run_cli(project, capsys, "suggest", "--ref", ref_of(project, element), "--new")
    assert code == 0
    generated = data["results"][0]["suggestion"]
    request(project.server, project.output, "initialize", {"root": str(project.root)})
    registered = project.server._register(element)
    response = request(
        project.server, project.output, "suggest.locator", {"nodeId": registered["nodeId"]}
    )
    rpc = response["result"]
    assert rpc["locator"] == generated["locator"]
    assert rpc["code"] == generated["code"]
    assert [helper["locator"] for helper in rpc["helpers"]] == [
        helper["locator"] for helper in generated["parentChain"]
    ]
