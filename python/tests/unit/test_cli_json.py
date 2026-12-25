"""JSON CLI output stays a single document, including on parser failures."""

import json
from pathlib import Path
from typing import Any

import pytest

from wintestkit.cli import main
from wintestkit.commands import check, common


@pytest.mark.parametrize(
    ("argv", "command", "argument"),
    [
        (["find", "--json", "--limit", "nope"], "find", "--limit"),
        (["check", "--json"], "check", "FILE"),
        (["describe", "page.py::Main", "--json", "--bad"], "describe", "--bad"),
        (["flow", "bogus", "--json"], "flow", "bogus"),
        (["unknown-command", "--json"], "", "unknown-command"),
    ],
)
def test_parse_errors(argv: list[str], command: str, argument: str, capsys: Any) -> None:
    assert main(argv) == 2
    out = capsys.readouterr()
    doc = json.loads(out.out)
    assert doc["command"] == command
    assert doc["status"] == "error" and doc["error"]["code"] == "usage"
    assert argument in doc["error"]["message"]
    assert "error:" in out.err


def test_non_json_error_and_json_help_unchanged(capsys: Any) -> None:
    assert main(["find", "--limit", "nope"]) == 2
    assert capsys.readouterr().out == ""
    assert main(["find", "--json", "--help"]) == 0
    assert "usage:" in capsys.readouterr().out


def test_check_captures_planning_and_checking(monkeypatch: Any, capsys: Any) -> None:
    def plan(args: Any) -> Any:
        print("planning output")
        return object()

    def body(args: Any) -> tuple[dict[str, Any], int]:
        check._plan(args)
        print("checking output")
        return {"status": "ok"}, 0

    monkeypatch.setattr(check, "_plan", plan)
    monkeypatch.setattr(check, "_json_body", body)
    assert main(["check", "x.py", "--json"]) == 0
    out = capsys.readouterr()
    assert json.loads(out.out) == {"status": "ok"}
    assert "planning output" in out.err and "checking output" in out.err


def test_check_captures_real_project_import(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\n", encoding="utf-8")
    (tmp_path / "pages.py").write_text(
        'print("IMPORT MARKER")\nfrom wintestkit import Page\nclass Main(Page):\n    pass\n',
        encoding="utf-8",
    )

    def absent(*args: Any, **kwargs: Any) -> None:
        raise common.CommandError("absent", common.EXIT_ENVIRONMENT, error="app-not-running")

    monkeypatch.setattr(common, "attach_app", absent)
    assert main(["--root", str(tmp_path), "check", "pages.py::Main", "--json"]) == 3
    out = capsys.readouterr()
    assert json.loads(out.out)["error"]["code"] == "app-not-running"
    assert "IMPORT MARKER" in out.err


def test_legacy_offline_json_commands(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    from wintestkit import doctor
    from wintestkit.commands import compare

    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\n", encoding="utf-8")
    (tmp_path / "pages.py").write_text('print("IMPORT MARKER")\n', encoding="utf-8")
    monkeypatch.setattr(doctor, "run_checks", lambda *a, **kw: [])
    monkeypatch.setattr(compare, "load_results", lambda *a, **kw: {"tests": []})
    monkeypatch.setattr(compare, "compare", lambda *a, **kw: {"summary": {}, "regressions": []})
    for argv in (["doctor"], ["compare", "before.json", "after.json"]):
        main(["--root", str(tmp_path), *argv, "--json"])
        json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    "argv",
    [
        ["describe", "pages.py::Main"],
        ["find", "--name", "Order"],
        ["locate", "--window", "Example", "--name", "Order"],
        ["suggest", "--window", "Example", "--name", "Order"],
        ["usages", "pages.py::Main.order"],
        ["duplicates"],
        ["lint"],
        ["coverage"],
        ["flow", "list"],
        ["flow", "run", "example"],
        ["inspect", "--nodes"],
        ["check", "pages.py::Main"],
        ["unused"],
        ["discover"],
        ["inspect"],
        ["highlight", "pages.py::Main.order"],
    ],
)
def test_project_import_output_is_not_on_stdout(
    argv: list[str], tmp_path: Path, capsys: Any, monkeypatch: Any
) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\n", encoding="utf-8")
    (tmp_path / "pages.py").write_text(
        'print("PROJECT IMPORT OUTPUT")\n'
        "from wintestkit import Page, Element\n"
        "class Main(Page):\n    order = Element(Name='Order')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(common, "attach_app", lambda *a, **kw: None)
    main(["--root", str(tmp_path), *argv, "--json"])
    json.loads(capsys.readouterr().out)


@pytest.mark.parametrize(
    ("error", "exit_code", "error_code"),
    [
        (common.CommandError("app absent", common.EXIT_ENVIRONMENT), 3, "environment"),
        (common.CommandError("window missing", common.EXIT_FAILURE), 1, "failure"),
        (common.CommandError("bad options", common.EXIT_USAGE), 2, "usage"),
        (RuntimeError("private details"), 4, "internal"),
    ],
)
def test_legacy_inspect_failure_document(
    error: Exception, exit_code: int, error_code: str, monkeypatch: Any, capsys: Any
) -> None:
    from wintestkit.commands import inspect

    def fail(*args: Any) -> Any:
        print("inspection output")
        raise error

    monkeypatch.setattr(inspect, "_run_legacy", fail)
    assert main(["inspect", "--json"]) == exit_code
    out = capsys.readouterr()
    doc = json.loads(out.out)
    assert doc["command"] == "inspect" and doc["status"] == "error"
    assert doc["error"]["code"] == error_code
    assert "inspection output" in out.err
    assert "private details" not in out.out


def test_highlight_captures_output_before_result(monkeypatch: Any, capsys: Any) -> None:
    from wintestkit.commands import highlight
    from wintestkit.targets import ElementResult

    def execute(args: Any) -> tuple[ElementResult, int]:
        print("project and cleanup output")
        return ElementResult("not_found", 0), 1

    monkeypatch.setattr(highlight, "_execute", execute)
    assert main(["highlight", "pages.py::Main.order", "--json"]) == 1
    out = capsys.readouterr()
    data = json.loads(out.out)
    assert (data["command"], data["status"], data["found"]) == ("highlight", "ok", False)
    assert data["results"][0]["status"] == "not_found"
    assert "project and cleanup output" in out.err


SHARED = {"version", "command", "status", "complete", "results", "diagnostics"}


@pytest.mark.parametrize(
    "argv",
    [
        ["discover"],
        ["doctor"],
        ["unused"],
        ["lint"],
        ["duplicates"],
        ["find", "order"],
        ["flow", "list"],
        ["describe", "pages.py::Main"],
        ["usages", "pages.py::Main.order"],
    ],
    ids=" ".join,
)
def test_every_command_prints_the_shared_document(
    argv: list[str], tmp_path: Path, capsys: Any, monkeypatch: Any
) -> None:
    from wintestkit import doctor

    monkeypatch.setattr(doctor, "run_checks", lambda *a, **kw: [])
    (tmp_path / "pages.py").write_text(
        "from wintestkit import Page, Element\n"
        "class Main(Page):\n    order = Element('Name', 'Order')\n",
        encoding="utf-8",
    )
    main(["--root", str(tmp_path), *argv, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data.keys() >= SHARED
    assert data["command"] == " ".join(argv[:2] if argv[0] == "flow" else argv[:1])


def test_a_mistake_beside_json_is_a_document(capsys: Any) -> None:
    assert main(["unused", "--json", "--nope"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
