"""Report safety, portability, cleanup and regeneration."""

import contextlib
import json
import shutil
import threading
from pathlib import Path
from typing import Any

import pytest

from wintestkit.cli import main
from wintestkit.report.html import TREE_TEXT_LIMIT, render, write_report
from wintestkit.report.results import RunRecorder, prepare_directory


def test_owned_cleanup_preserves_other_files(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("keep", encoding="utf-8")
    (tmp_path / "index.html").write_text("old", encoding="utf-8")
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/old.png").write_bytes(b"old")
    prepare_directory(tmp_path)
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "keep"
    assert not (tmp_path / "artifacts").exists()
    assert not (tmp_path / "index.html").exists()
    _finish_cleanup()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["notes.txt"]


def _finish_cleanup() -> None:
    for thread in threading.enumerate():
        if thread.name == "wintestkit-cleanup":
            thread.join(10)


def test_a_run_starts_before_the_old_artifacts_are_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("artifacts", ".discarded-interrupted"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "old.png").write_bytes(b"old")
    allowed = threading.Event()
    delete = shutil.rmtree

    def waiting(path: Path, **options: Any) -> None:
        assert allowed.wait(10)
        delete(path, **options)

    monkeypatch.setattr(shutil, "rmtree", waiting)
    prepare_directory(tmp_path)
    assert not (tmp_path / "artifacts").exists()
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "new.png").write_bytes(b"new")
    allowed.set()
    _finish_cleanup()
    assert [path.name for path in tmp_path.rglob("*.png")] == ["new.png"]
    assert [path.name for path in tmp_path.iterdir()] == ["artifacts"]


def test_open_artifacts_are_deleted_in_place(tmp_path: Path) -> None:
    (tmp_path / "artifacts").mkdir()
    held = tmp_path / "artifacts" / "log.txt"
    with held.open("w", encoding="utf-8"), contextlib.suppress(PermissionError):
        prepare_directory(tmp_path)
    prepare_directory(tmp_path)
    _finish_cleanup()
    assert list(tmp_path.iterdir()) == []


def test_embedded_json_cannot_end_script() -> None:
    payload = {"message": '</script><script>alert("bad")</script>', "unicode": "日本 ✓"}
    html = render(payload)
    data = html.split('<script type="application/json" id="wtk-data">')[1].split("</script>")[0]
    assert json.loads(data) == payload
    assert "<script>alert" not in html
    assert 'src="http' not in html and 'href="http' not in html
    assert "innerHTML" not in html


@pytest.mark.parametrize("extension", ["png", "webp"])
def test_recorder_paths_are_portable_and_omit_unrun_tests(tmp_path: Path, extension: str) -> None:
    recorder = RunRecorder(tmp_path)
    recorder.record({"event": "session_start", "time": 1})
    recorder.record(
        {
            "event": "collected",
            "tests": [
                {"id": name, "name": name, "file": str(tmp_path / "test.py"), "line": 0}
                for name in ("run", "unrun")
            ],
        }
    )
    recorder.record(
        {"event": "step", "id": "run", "step": {"screenshot": f"artifacts/steps/1.{extension}"}}
    )
    tree_diff = tmp_path / "artifacts" / "tree-diff.txt"
    tree_diff.parent.mkdir(parents=True)
    tree_diff.write_text("- old\n+ new\n", encoding="utf-8")
    recorder.record(
        {
            "event": "test_end",
            "id": "run",
            "outcome": "passed",
            "duration": 1,
            "screenshots": [str(tmp_path / f"artifacts/window.{extension}")],
            "treeDiff": str(tree_diff),
        }
    )
    recorder.record({"event": "session_end", "time": 2, "summary": {}})
    results = recorder.results()
    assert len(results["tests"]) == 1
    assert results["tests"][0]["screenshots"] == [f"artifacts/window.{extension}"]
    assert results["tests"][0]["steps"][0]["screenshot"] == f"artifacts/steps/1.{extension}"
    assert results["tests"][0]["treeDiff"] == "artifacts/tree-diff.txt"


def test_report_command_regenerates_html(tmp_path: Path) -> None:
    write_report(tmp_path, {"version": 1, "message": "saved results"})
    (tmp_path / "index.html").unlink()
    assert main(["report", str(tmp_path)]) == 0
    assert "saved results" in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_a_test_without_an_id_is_reported_but_not_listed(tmp_path: Path) -> None:
    tests = [{"id": "a.py::test_a", "name": "test_a"}, {"name": "unnamed run", "steps": []}]
    report = write_report(tmp_path, {"version": 1, "tests": tests})
    assert json.loads((tmp_path / "tests.json").read_text(encoding="utf-8")) == ["a.py::test_a"]
    saved = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert saved["tests"] == tests
    assert "unnamed run" in report.read_text(encoding="utf-8")


def test_report_command_handles_missing_results(tmp_path: Path) -> None:
    assert main(["report", str(tmp_path)]) == 2


@pytest.mark.parametrize("extension", ["png", "webp"])
def test_replay_paths_are_portable_and_payload_is_not_mutated(
    tmp_path: Path, extension: str
) -> None:
    recorder = RunRecorder(tmp_path)
    recorder.record(
        {
            "event": "collected",
            "tests": [{"id": "test", "name": "test", "file": str(tmp_path / "test.py"), "line": 0}],
        }
    )
    replay = {
        "startedAt": 1,
        "duration": 1,
        "truncated": False,
        "frames": [{"time": 0, "path": str(tmp_path / f"artifacts/frame.{extension}")}],
    }
    recorder.record(
        {
            "event": "test_end",
            "id": "test",
            "outcome": "passed",
            "duration": 1,
            "screenshots": [],
            "replay": replay,
        }
    )
    recorded = recorder.results()["tests"][0]["replay"]
    assert recorded["frames"][0]["path"] == f"artifacts/frame.{extension}"
    assert replay["frames"][0]["path"] == str(tmp_path / f"artifacts/frame.{extension}")


def embedded_results(html: str) -> dict:
    return json.loads(
        html.split('<script type="application/json" id="wtk-data">')[1].split("</script>")[0]
    )


def test_tree_is_embedded_without_mutating_saved_results(tmp_path: Path) -> None:
    tree = tmp_path / "artifacts" / "tree.txt"
    tree.parent.mkdir()
    content = 'Window "App"\n  Button "</script><script>bad()</script>" id=save disabled'
    tree.write_bytes(content.encode("utf-8"))
    results: dict[str, Any] = {"tests": [{"id": "test", "treeDump": "artifacts/tree.txt"}]}
    results["tests"][0]["attempts"] = [{"treeDump": "artifacts/tree.txt"}]
    report = write_report(tmp_path, results)
    embedded = embedded_results(report.read_text(encoding="utf-8"))
    assert embedded["tests"][0]["treeText"] == content
    assert embedded["tests"][0]["attempts"][0]["treeText"] == content
    assert embedded["tests"][0]["treeTextTruncated"] is False
    assert "treeText" not in results["tests"][0]
    assert json.loads((tmp_path / "results.json").read_text(encoding="utf-8")) == results
    assert "<script>bad()" not in report.read_text(encoding="utf-8")


def test_object_snapshot_is_recorded_and_embedded_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.report import html

    report = tmp_path / "report"
    recorder = RunRecorder(report)
    artifacts = report / "artifacts" / "t"
    artifacts.mkdir(parents=True)
    snapshot = {"version": 1, "columns": [], "objects": 1, "processes": [{"pid": 1, "roots": []}]}
    (artifacts / "objects.json").write_text(json.dumps(snapshot), encoding="utf-8")
    recorder.record(
        {
            "event": "collected",
            "tests": [{"id": "t.py::t", "name": "t", "file": str(tmp_path / "t.py"), "line": 0}],
        }
    )
    recorder.record(
        {
            "event": "test_end",
            "id": "t.py::t",
            "outcome": "failed",
            "duration": 1.0,
            "screenshots": [],
            "artifactsDir": str(artifacts),
        }
    )
    results = recorder.results()
    assert results["tests"][0]["objectsSnapshot"] == "artifacts/t/objects.json"
    page = write_report(report, results)
    assert embedded_results(page.read_text(encoding="utf-8"))["tests"][0]["objectsTree"] == snapshot
    monkeypatch.setattr(html, "OBJECTS_LIMIT", 10)
    page = write_report(report, results)
    assert "objectsTree" not in embedded_results(page.read_text(encoding="utf-8"))["tests"][0]
    outside = {"tests": [{"id": "x", "objectsSnapshot": "../outside.json"}]}
    (tmp_path / "outside.json").write_text("{}", encoding="utf-8")
    page = write_report(report, outside)
    assert "objectsTree" not in embedded_results(page.read_text(encoding="utf-8"))["tests"][0]


def test_tree_embedding_is_bounded_and_rejects_outside_files(tmp_path: Path) -> None:
    report_dir = tmp_path / "report"
    report_dir.mkdir()
    (report_dir / "large.txt").write_bytes(b"x" * (TREE_TEXT_LIMIT + 10))
    (tmp_path / "private.txt").write_text("secret", encoding="utf-8")
    results = {
        "tests": [{"treeDump": name} for name in ("large.txt", "../private.txt", "missing.txt")]
    }
    embedded = embedded_results(render(results, report_dir))["tests"]
    assert len(embedded[0]["treeText"]) == TREE_TEXT_LIMIT
    assert embedded[0]["treeTextTruncated"] is True
    assert "treeText" not in embedded[1]
    assert "treeText" not in embedded[2]


def test_recorder_retains_editor_and_run_metadata(tmp_path: Path) -> None:
    recorder = RunRecorder(tmp_path)
    recorder.record(
        {"event": "session_start", "time": 1, "root": str(tmp_path), "command": "pytest -q"}
    )
    recorder.record(
        {
            "event": "collected",
            "tests": [
                {
                    "id": "test.py::test",
                    "name": "test",
                    "file": str(tmp_path / "test.py"),
                    "line": 9,
                    "markers": ["smoke"],
                }
            ],
        }
    )
    recorder.record(
        {
            "event": "test_end",
            "id": "test.py::test",
            "outcome": "error",
            "duration": 0.1,
            "screenshots": [],
            "message": "setup failed",
        }
    )
    result = recorder.results()
    assert result["root"] == str(tmp_path)
    assert result["command"] == "pytest -q"
    test = result["tests"][0]
    assert test["absoluteFile"] == str(tmp_path / "test.py")
    assert test["line"] == 9
    assert test["markers"] == ["smoke"]
    assert test["outcome"] == "error"


def test_regenerating_a_report_keeps_the_ui_trees(tmp_path: Path) -> None:
    import argparse

    from wintestkit.commands import report as report_command

    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "tree.txt").write_text('Window "App"\n', encoding="utf-8")
    results = {"version": 1, "tests": [{"id": "t.py::a", "treeDump": "artifacts/tree.txt"}]}
    (tmp_path / "results.json").write_text(json.dumps(results), encoding="utf-8")
    args = argparse.Namespace(directory=str(tmp_path), root=str(tmp_path), open_browser=False)
    assert report_command.run(args) == 0
    assert 'Window \\"App\\"' in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_write_audits_in_report_and_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = {
        "operation": "setProperty",
        "typeFullName": "Example.Control",
        "memberKey": "identity",
        "outcome": "denied",
        "reason": "redacted",
        "timestampUtc": "2026-11-11T00:00:00Z",
    }
    results = {
        "version": 1,
        "tests": [
            {
                "id": "example",
                "name": "example",
                "steps": [{"action": "write", "audits": [audit]}],
            }
        ],
    }
    write_report(tmp_path, results)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert '"memberKey": "identity"' in html
    assert "audit.memberKey" in html and "audit.reason" in html
    assert "${counts('performed')} performed" in html and "${counts('denied')} denied" in html
    assert main(["report", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "1 writes: 0 performed, 1 denied, 0 failed" in output
    assert (
        "setProperty | Example.Control | identity | denied | redacted | 2026-11-11T00:00:00Z"
        in output
    )


def test_structured_log_round_trip_and_html_escaping(tmp_path: Path) -> None:
    recorder = RunRecorder(tmp_path)
    recorder.record(
        {
            "event": "collected",
            "tests": [{"id": "t", "name": "t", "file": str(tmp_path / "t.py"), "line": 0}],
        }
    )
    entry = {
        "level": "warning",
        "text": "</script><b>unsafe</b>",
        "details": {},
        "timestamp": 2,
        "parent": 1,
    }
    recorder.record({"event": "log", "id": "t", "entry": entry})
    recorder.record({"event": "step", "id": "t", "step": {"seq": 2, "parent": 1}})
    recorder.record(
        {"event": "test_end", "id": "t", "outcome": "passed", "duration": 1, "screenshots": []}
    )
    results = recorder.results()
    write_report(tmp_path, results)
    saved = json.loads((tmp_path / "results.json").read_text(encoding="utf-8"))
    assert saved["tests"][0]["log"] == [entry]
    assert saved["tests"][0]["steps"][0]["parent"] == 1
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "</script><b>unsafe</b>" not in html
    assert "innerHTML" not in html
    assert main(["report", str(tmp_path)]) == 0


def test_log_event_matches_schema() -> None:
    from jsonschema import Draft202012Validator
    from referencing import Registry, Resource

    schemas = Path(__file__).resolve().parents[3] / "schemas"
    registry = Registry()
    for path in schemas.glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    validator = Draft202012Validator(
        {"$ref": "https://wintestkit.dev/schemas/events.schema.json#/$defs/RunEvent"},
        registry=registry,
    )
    validator.validate(
        {
            "event": "log",
            "time": 1,
            "id": "test",
            "entry": {
                "level": "warning",
                "text": "warning",
                "details": {},
                "timestamp": 1,
                "parent": 1,
            },
        }
    )


def test_failure_location_keeps_the_absolute_file_of_every_frame(tmp_path: Path) -> None:
    report = tmp_path / "report"
    recorder = RunRecorder(report)
    page = tmp_path / "pages" / "home.py"
    test_file = tmp_path / "test.py"
    recorder.record({"event": "session_start", "time": 1, "root": str(tmp_path)})
    recorder.record(
        {
            "event": "collected",
            "tests": [{"id": "test.py::test", "name": "test", "file": str(test_file), "line": 0}],
        }
    )
    frames = [
        {
            "file": test_file.as_posix(),
            "line": 4,
            "function": "test",
            "code": "home.street.click()",
        },
        {"file": page.as_posix(), "line": 21, "function": "street", "code": "return self.find()"},
    ]
    recorder.record(
        {
            "event": "test_end",
            "id": "test.py::test",
            "outcome": "failed",
            "duration": 0.1,
            "screenshots": [],
            "location": {**frames[-1], "frames": frames},
        }
    )
    location = recorder.results()["tests"][0]["location"]
    assert (location["file"], location["absoluteFile"]) == ("../pages/home.py", str(page.resolve()))
    assert [(f["file"], f["absoluteFile"], f["line"]) for f in location["frames"]] == [
        ("../test.py", str(test_file.resolve()), 4),
        ("../pages/home.py", str(page.resolve()), 21),
    ]
    assert location["code"] == "return self.find()"
