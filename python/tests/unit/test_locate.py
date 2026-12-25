"""``wtk locate``: the JSON document, exit codes, text output and parity with the editor."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fakes import FakeElement
from rpc_support import request
from test_lookup import Project, build_project

from wintestkit import runtime
from wintestkit.cli import main
from wintestkit.live import inspection
from wintestkit.live.refs import TargetRef


@pytest.fixture
def project(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    yield build_project(tmp_path, monkeypatch)
    runtime.reset()


def run_cli(
    project: Project, capsys: pytest.CaptureFixture[str], *args: str
) -> tuple[int, dict[str, Any]]:
    capsys.readouterr()
    code = main(["--root", str(project.root), *args, "--json"])
    return code, json.loads(capsys.readouterr().out)


def ref_of(project: Project, element: FakeElement) -> str:
    nodes = inspection.inspect_windows(project.app, [project.window]).nodes
    return next(node.ref for node in nodes if node.element is element)


def test_locate_reports_only_the_right_hand_binding(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    ref = ref_of(project, project.nodes["right"])
    code, data = run_cli(project, capsys, "locate", "--ref", ref)
    assert (code, data["command"], data["status"], data["complete"]) == (0, "locate", "ok", True)
    assert data["target"] == {"backend": "uia", "ref": ref}
    (item,) = data["results"]
    assert item["status"] == "exact"
    bindings = [binding for entry in item["exact"] for binding in entry["bindings"]]
    assert [binding["target"] for binding in bindings] == ["page.py::FixturePage.right.suggestion"]
    assert bindings[0]["override"]["keyword"] == "root"
    assert item["search"]["outcome"] == "verified-match"
    assert item["state"]["fresh"] is True and item["state"]["cached"] is False
    assert TargetRef.decode(item["node"]["ref"]).fp == TargetRef.decode(ref).fp
    assert str(project.root) not in json.dumps(data)


@pytest.mark.parametrize("command", ["locate", "suggest"])
def test_the_removed_fresh_option_is_a_usage_error(
    project: Project, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    ref = ref_of(project, project.nodes["right"])
    code, data = run_cli(project, capsys, command, "--ref", ref, "--fresh")
    assert code == 2 and data["status"] == "error" and data["error"]["code"] == "usage"


def test_a_complete_search_without_a_match_is_empty_and_exits_zero(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(project, capsys, "locate", "--automation-id", "refreshButton")
    assert (code, data["status"], data["complete"]) == (0, "empty", True)
    assert data["results"][0]["status"] == "unresolved"
    assert "inspected state only" in data["results"][0]["search"]["note"]


def test_a_time_budget_makes_the_answer_partial(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(
        project, capsys, "locate", "--automation-id", "saveButton", "--max-seconds", "0"
    )
    assert (code, data["status"], data["complete"]) == (0, "partial", False)
    assert data["results"][0]["search"]["pending"] > 0
    assert "pending" in [item["code"] for item in data["diagnostics"]]


@pytest.mark.parametrize(
    "args, code, exit_code",
    [
        (["--name", "Twice"], "ambiguous", 2),
        (["--automation-id", "nothingHere"], "not-found", 1),
        (["--automation-id", "saveButton", "--backend", "wpf"], "unavailable", 3),
    ],
)
def test_a_rejected_target_is_an_error_with_its_code(
    project: Project,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    code: str,
    exit_code: int,
) -> None:
    status, data = run_cli(project, capsys, "locate", *args)
    assert (status, data["status"], data["complete"]) == (exit_code, "error", False)
    assert data["error"]["code"] == code
    if code == "ambiguous":
        assert len(data["results"][0]["matches"]) == 2


def test_stale_and_recycled_references_are_rejected(
    project: Project, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = ref_of(project, project.nodes["save"])
    project.window.children_list.remove(project.nodes["save"])
    code, data = run_cli(project, capsys, "locate", "--ref", ref)
    assert (code, data["error"]["code"]) == (2, "stale")
    assert "Inspect the window again" in data["error"]["message"]

    other = ref_of(project, project.nodes["refresh"])
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2027-01-01T00:00:00Z")
    code, data = run_cli(project, capsys, "locate", "--ref", other)
    assert (code, data["error"]["code"]) == (2, "recycled")


def test_usage_errors_keep_the_one_document_form(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, data = run_cli(project, capsys, "locate")
    assert (code, data["status"], data["error"]["code"]) == (2, "error", "usage")


def test_text_output_names_the_binding_and_the_limits_of_the_answer(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(project.root), "locate", "--automation-id", "saveButton"]) == 0
    out = capsys.readouterr().out
    assert "page.py::FixturePage.save" in out and "Exact:" in out
    assert "inspected state only" in out
    assert main(["--root", str(project.root), "locate", "--name", "Twice"]) == 2
    assert "controls match" in capsys.readouterr().err


@pytest.mark.parametrize("node", ["left", "right", "save", "total", "refresh"])
def test_locate_and_inspect_definitions_agree(
    project: Project, capsys: pytest.CaptureFixture[str], node: str
) -> None:
    element = project.nodes[node]
    code, data = run_cli(project, capsys, "locate", "--ref", ref_of(project, element))
    assert code == 0
    cli = {
        (entry["id"], binding["pageId"], binding["path"], binding["locator"])
        for entry in data["results"][0]["exact"]
        for binding in entry["bindings"]
    }
    request(project.server, project.output, "initialize", {"root": str(project.root)})
    registered = project.server._register(element)
    response = request(
        project.server,
        project.output,
        "inspect.definitions",
        {"nodeId": registered["nodeId"]},
    )
    rpc = {
        (entry["id"], binding["pageId"], binding["path"], binding["locator"])
        for entry in response["result"]["definitions"]
        for binding in entry["bindings"]
    }
    assert cli == rpc
    assert bool(cli) is (node in {"left", "right", "save"})


@pytest.mark.parametrize("command", ["locate", "suggest"])
def test_unreadable_branch_keeps_target_lookup_partial(
    project: Project,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    from wintestkit.errors import UIAError

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise UIAError("unreadable")

    monkeypatch.setattr(project.nodes["refresh"], "info", fail)
    code, data = run_cli(project, capsys, command, "--automation-id", "saveButton")
    assert code == 1 and data["status"] == "partial" and not data["complete"]
    assert data["results"][0]["status"] == "partial"
    assert "error" not in data
