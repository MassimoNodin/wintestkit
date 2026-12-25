"""Inspection command selection, bounds, and output."""

import json
from pathlib import Path

import pytest
from fakes import FakeApp, FakeElement

from wintestkit.cli import main
from wintestkit.commands import common
from wintestkit.uia import element


@pytest.fixture
def inspection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, FakeElement]:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\n", encoding="utf-8")
    button = FakeElement("Button", "Sign in")
    window = FakeElement("Window", "Demo", children=[button])
    app = FakeApp([window, FakeElement("Window", "Other")])
    monkeypatch.setattr(common, "attach_app", lambda cfg: app)
    monkeypatch.setattr(element, "from_point", lambda *coords: button)
    return tmp_path, button


def test_tree_selection(
    inspection: tuple[Path, FakeElement], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _ = inspection
    assert main(["--root", str(root), "inspect", "--window", "/Dem/", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["children"][0]["info"]["name"] == "Sign in"
    assert main(["--root", str(root), "inspect", "--all-windows", "--depth", "0", "--json"]) == 0
    windows = json.loads(capsys.readouterr().out)["windows"]
    assert len(windows) == 2
    assert all(not window["children"] for window in windows)
    assert main(["--root", str(root), "inspect", "--window", "Missing"]) == 1
    assert capsys.readouterr().err == (
        'wtk: No window is titled "Missing". Open windows: "Demo", "Other".\n'
    )
    assert main(["--root", str(root), "inspect", "--window", "/.*/"]) == 1
    assert capsys.readouterr().err == (
        'wtk: More than one window title matches /.*/: "Demo", "Other". '
        "Use a more specific title.\n"
    )


def test_the_tree_of_one_window_names_the_others(
    inspection: tuple[Path, FakeElement], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _ = inspection
    note = 'The app also has "Other"; pass --window or --all-windows.\n'
    assert main(["--root", str(root), "inspect"]) == 0
    printed = capsys.readouterr()
    assert note not in printed.out and printed.err == note
    for options in (["--window", "Demo"], ["--all-windows"], ["--json"]):
        assert main(["--root", str(root), "inspect", *options]) == 0
        assert capsys.readouterr().err == ""


def test_a_filter_finds_a_control_of_another_window(
    inspection: tuple[Path, FakeElement], capsys: pytest.CaptureFixture[str]
) -> None:
    root, _ = inspection
    app = common.attach_app(None)  # type: ignore[arg-type]
    app.windows[1].children_list.append(FakeElement("Button", "Save"))
    app.windows[1].children_list[0].parent_element = app.windows[1]
    app.windows[1].native_window_handle = 7
    assert main(["--root", str(root), "inspect", "--name", "Save"]) == 0
    assert '  in: Window "Other"' in capsys.readouterr().out
    assert main(["--root", str(root), "inspect", "--name", "Save", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [item["title"] for item in data["windows"]] == ["Demo", "Other"]
    assert [item["window"]["title"] for item in data["results"]] == ["Other"]
    assert data["traversal"]["visited"] == 4 and data["traversal"]["emitted"] == 1
    # Naming a window keeps the search in it.
    assert main(["--root", str(root), "inspect", "--name", "Save", "--window", "Demo"]) == 0
    assert capsys.readouterr().out == 'No control matched in "Demo".\n'
    assert main(["--root", str(root), "inspect", "--name", "Nothing"]) == 0
    assert capsys.readouterr().out == 'No control matched in "Demo" or "Other".\n'


def test_point_and_process_scope(
    inspection: tuple[Path, FakeElement], capsys: pytest.CaptureFixture[str]
) -> None:
    root, button = inspection
    assert main(["--root", str(root), "inspect", "--at=-20,30", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["element"]["controlType"] == "Button"
    assert data["ancestors"][0]["name"] == "Demo"
    button.process_id = 999
    assert main(["--root", str(root), "inspect", "--at", "1,2"]) == 1
    assert "No control from the application" in capsys.readouterr().err


@pytest.mark.parametrize(
    "options",
    [
        ["--depth", "-1"],
        ["--depth", "51"],
        ["--at", "1"],
        ["--at", "1,2,3"],
        ["--at", "2147483648,0"],
        ["--window", "/[/"],
        ["--window", "Demo", "--all-windows"],
    ],
)
def test_invalid_arguments(options: list[str]) -> None:
    assert main(["inspect", *options]) == 2


# -- budgets and the agent document -----------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_process_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.live import inspection

    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")


@pytest.fixture
def form(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\n", encoding="utf-8")
    box = FakeElement("Edit", "hunter2", "pwdBox", "TextBox", properties={"IsPassword": True})
    buttons = [FakeElement("Button", f"Item {i}", f"item{i}", "Button") for i in range(8)]
    window = FakeElement("Window", "Demo", "demo", "Window", children=[box, *buttons])
    app = FakeApp([window, FakeElement("Window", "Other")])
    monkeypatch.setattr(common, "attach_app", lambda cfg: app)
    return tmp_path


def _run(root: Path, *argv: str) -> int:
    return main(["--root", str(root), "inspect", *argv])


def test_tree_json_stops_at_max_nodes_and_says_so(
    form: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(form, "--json", "--max-nodes", "3") == 0
    tree = json.loads(capsys.readouterr().out)
    assert 1 + len(tree["children"]) == 3
    assert tree["truncated"] == {"reason": "max-nodes", "limit": 3}
    assert _run(form, "--json", "--max-nodes", "10") == 0  # exactly the tree: 1 + 9 nodes
    assert "truncated" not in json.loads(capsys.readouterr().out)
    assert _run(form, "--json") == 0  # the default stays legacy-shaped and complete
    legacy = json.loads(capsys.readouterr().out)
    assert set(legacy) == {"info", "children", "properties"} and len(legacy["children"]) == 9


def test_tree_text_honours_max_nodes(form: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(form, "--max-nodes", "2") == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 3 and out[-1] == "… (truncated at 2 nodes)"
    assert _run(form, "--max-nodes", "10") == 0
    assert "truncated" not in capsys.readouterr().out


def test_search_prints_the_agent_document(form: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(form, "--json", "--search", "item 3") == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["version"], data["command"], data["status"], data["complete"]) == (
        1,
        "inspect",
        "ok",
        True,
    )
    assert data["backend"] == "uia" and data["query"] == {"search": "item 3"}
    (node,) = data["results"]
    assert node["name"] == "Item 3" and node["automationId"] == "item3"
    assert [a["controlType"] for a in node["ancestors"]] == ["Window"]
    assert node["ref"].startswith("wtkref1.") and node["window"]["title"] == "Demo"
    assert data["traversal"]["visited"] == 10 and data["traversal"]["emitted"] == 1
    assert data["windows"][0]["status"] == "ok"
    assert "truncated" not in data and "continuation" not in data


def test_nodes_lists_everything_redacted_and_empty_is_not_an_error(
    form: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(form, "--json", "--nodes") == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["results"]) == 10
    box = next(node for node in data["results"] if node["automationId"] == "pwdBox")
    assert box["name"] is None and box["redacted"] == ["name"]
    assert "hunter2" not in json.dumps(data)
    assert _run(form, "--json", "--name", "Nothing", "--window", "Demo") == 0
    empty = json.loads(capsys.readouterr().out)
    assert (empty["status"], empty["complete"], empty["results"]) == ("empty", True, [])


def test_truncated_agent_document_says_how_to_continue(
    form: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(form, "--json", "--nodes", "--max-nodes", "4", "--window", "Demo") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "partial" and data["complete"] is False
    assert data["truncated"] == {"reason": "max-nodes", "limit": 4}
    assert data["continuation"].endswith("inspect --json --nodes --window Demo --max-nodes 8")
    assert any(item["code"] == "truncated-max-nodes" for item in data["diagnostics"])
    assert _run(form, "--json", "--search", "item", "--limit", "2") == 0
    limited = json.loads(capsys.readouterr().out)
    assert len(limited["results"]) == 2 and limited["truncated"]["reason"] == "max-results"
    assert "--limit 4" in limited["continuation"] and "--search item" in limited["continuation"]


def test_search_text_output(form: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(form, "--automation-id", "item1") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith('Button "Item 1" [class=Button]') and out[0].endswith("id=item1")
    assert out[1:] == ['  in: Window "Demo"']
    assert _run(form, "--automation-id", "item1", "--refs") == 0
    assert capsys.readouterr().out.splitlines()[2].startswith("  ref: wtkref1.")
    assert _run(form, "--search", "no such control") == 0
    assert capsys.readouterr().out == 'No control matched in "Demo" or "Other".\n'


def test_agent_failures_are_json_documents(form: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(form, "--json", "--search", "x", "--window", "Missing") == 1
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "error" and data["error"]["code"] == "failure"
    assert data["error"]["message"].startswith('No window is titled "Missing". Open windows:')
    assert _run(form, "--json", "--search", "x", "--at", "1,2") == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"


@pytest.mark.parametrize(
    "options",
    [
        ["--search", "x", "--at", "1,2"],
        ["--nodes", "--managed"],
        ["--name", "x", "--read-managed", "type:Name", "--managed"],
        ["--objects", "--at", "1,2"],
        ["--objects", "--managed"],
        ["--limit", "5"],
        ["--limit", "0", "--nodes"],
        ["--type", "Gizmo"],
        ["--name", "/[/"],
    ],
)
def test_agent_options_reject_bad_combinations(form: Path, options: list[str]) -> None:
    assert _run(form, *options) == 2


def test_legacy_json_reports_real_selection_and_attachment_failures(
    form: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(form, "--json", "--window", "Missing") == 1
    data = json.loads(capsys.readouterr().out)
    assert data["command"] == "inspect" and data["error"]["code"] == "failure"
    assert data["error"]["message"].startswith('No window is titled "Missing". Open windows:')

    def absent(*args: object, **kwargs: object) -> None:
        raise common.CommandError("Application is not running.", common.EXIT_ENVIRONMENT)

    monkeypatch.setattr(common, "attach_app", absent)
    assert _run(form, "--json") == 3
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "error" and data["error"]["code"] == "environment"
