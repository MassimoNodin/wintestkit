"""``wtk flow list`` (offline) and ``wtk flow run`` (explicit, trusted execution)."""

import json
import os
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

from wintestkit.cli import main
from wintestkit.commands import common
from wintestkit.flows_service import (
    FlowFilter,
    find_flow,
    list_flows,
    sanitize_text,
    validate_flow_arguments,
)
from wintestkit.inventory import FlowInfo, build_inventory

CALCULATOR = Path(__file__).resolve().parents[3] / "examples" / "calculator-tests"

FLOWS = dedent(
    '''
    import time

    from pages.home import Home

    print("module loaded")
    DEFAULT_LABEL = "x"


    def tour(app):
        """Walk through the home page."""
        app.calls.append("tour")
        if False:
            Home(app)
        print("visited home")


    def greet(app, name: str, count: int = 2, ratio: float = 1.5, loud: bool = False, label: str = DEFAULT_LABEL):
        app.calls.append(("greet", name, count, ratio, loud, label))


    def broken(app):
        app.calls.append("broken")
        raise ValueError("cannot read C:\\\\Windows\\\\secret.ini with password=hunter22")


    def login(app, password: str):
        app.calls.append("login")
        raise RuntimeError(f"rejected {password}")


    async def late(app):
        app.calls.append("late")


    def slow(app):
        app.calls.append("slow")
        time.sleep(0.2)


    def chatty(app):
        print("y" * 30000)


    def stop(app):
        app.calls.append("stop")
        raise KeyboardInterrupt


    def hang(app):
        app.calls.append("hang")
        while True:
            time.sleep(0.1)


    def crash(app):
        import os
        os._exit(8)


    def garbage(app):
        import sys
        from pathlib import Path
        Path(sys.argv[-1]).write_text("not json", encoding="utf8")
        import os
        os._exit(0)


    def expose(app, password: str):
        print(f"VALUE={password}")
        raise ValueError(f"VALUE={password}")


    def needs_page(app, page: Home):
        """Cannot be supplied from the command line."""


    def _private(app):
        pass
    '''
)

HOME = dedent(
    """
    from wintestkit import Element, Page, Window


    class Home(Page):
        window = Window("Name", "Home")
        title = Element("AutomationId", "title")
    """
)


class FakeApp:
    """Reads the calls recorded by the fake application in the child."""

    process_name = "Fixture.exe"

    def __init__(self, calls_path: Path) -> None:
        self.calls_path = calls_path
        self.pids = [42001]
        self.companion_pids: list[int] = []

    @property
    def calls(self) -> list[Any]:
        if not self.calls_path.exists():
            return []
        values = [json.loads(line) for line in self.calls_path.read_text().splitlines()]
        return [tuple(value) if isinstance(value, list) else value for value in values]


class Project:
    def __init__(self, root: Path, app: FakeApp) -> None:
        self.root = root
        self.app = app

    def run(self, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
        capsys.readouterr()
        code = main(["--root", str(self.root), "flow", *args])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def json(self, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, Any]]:
        code, out, _ = self.run(capsys, *args, "--json")
        assert len(out.strip().splitlines()) == 1  # one document, nothing else on stdout
        return code, json.loads(out)


def write_project(root: Path, files: dict[str, str]) -> None:
    (root / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n", encoding="utf-8"
    )
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def forget_project_modules() -> None:
    for name in [n for n in sys.modules if n.split(".")[0] in ("flows", "pages")]:
        del sys.modules[name]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    saved_path = sys.path[:]
    saved_modules = {
        name: module
        for name, module in sys.modules.items()
        if name.split(".")[0] in ("flows", "pages")
    }
    write_project(
        tmp_path,
        {
            "pages/__init__.py": "",
            "pages/home.py": HOME,
            "flows/__init__.py": "",
            "flows/tour.py": FLOWS,
        },
    )
    calls_path = tmp_path / "calls.jsonl"
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(
        dedent("""
        import json, os
        from pathlib import Path
        from wintestkit.app import App
        import wintestkit.live.inspection as inspection
        class Calls:
            def append(self, value):
                with Path(os.environ["WTK_TEST_CALLS"]).open("a", encoding="utf-8") as f:
                    f.write(json.dumps(value) + "\\n")
        App.calls = property(lambda self: Calls())
        inspection.process_start = lambda pid: "fixture-start"
    """),
        encoding="utf-8",
    )
    monkeypatch.setenv("WTK_TEST_CALLS", str(calls_path))
    monkeypatch.setenv("PYTHONPATH", str(site) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    from wintestkit.live import generations, inspection

    monkeypatch.setattr(inspection, "process_start", lambda pid: "fixture-start")
    monkeypatch.setattr(generations, "root_override", tmp_path / "navigation")
    app = FakeApp(calls_path)

    def attach(cfg: object, **kwargs: object) -> FakeApp:
        return app

    monkeypatch.setattr(common, "attach_app", attach)
    forget_project_modules()
    yield Project(tmp_path, app)
    forget_project_modules()
    sys.modules.update(saved_modules)
    sys.path[:] = saved_path


TOUR = "flows/tour.py::"


def flow_info(root: Path, name: str) -> FlowInfo:
    return find_flow(build_inventory(root), f"{TOUR}{name}")


# -- flow list -------------------------------------------------------------------------------------


def test_lists_the_calculator_flows_with_signatures(capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert main(["--root", str(CALCULATOR), "flow", "list", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["command"] == "flow list" and document["status"] == "ok"
    assert document["complete"] is True and document["total"] == 2
    by_id = {flow["id"]: flow for flow in document["results"]}
    tour = by_id["flows/navigation.py::tour_calculator"]
    assert tour["signature"] == "tour_calculator(app: App)"
    assert tour["runnable"] is True and tour["parameters"] == []
    assert tour["startPage"] == "pages/calculator.py::CalculatorWindow"
    assert tour["runCommand"] == "wtk flow run flows/navigation.py::tour_calculator"
    opener = by_id["flows/navigation.py::open_page"]
    assert opener["signature"] == "open_page(app: App, page_type: type[Mode])"
    assert opener["runnable"] is False and "page_type" in opener["notRunnableReason"]
    [page_type] = opener["parameters"]
    assert page_type["annotation"] == "type[Mode]" and page_type["settable"] is False
    assert opener["summary"].startswith("Switch Calculator to the mode")
    assert opener["source"]["file"] == "flows/navigation.py"


def test_text_listing_and_filters(capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert main(["--root", str(CALCULATOR), "flow", "list"]) == 0
    text = capsys.readouterr().out
    assert "Flows (2)" in text
    assert "flows/navigation.py::tour_calculator  (app: App)" in text
    assert "cannot be run:" in text
    assert main(["--root", str(CALCULATOR), "flow", "list", "tour", "--runnable"]) == 0
    text = capsys.readouterr().out
    assert "tour_calculator" in text and "open_page" not in text
    assert main(["--root", str(CALCULATOR), "flow", "list", "nothing-like-this"]) == 0
    assert "No flow matches 'nothing-like-this'." in capsys.readouterr().out


def test_listing_reports_runnable_and_filters(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, "list")
    assert code == 0 and document["total"] == 13
    by_name = {flow["name"]: flow for flow in document["results"]}
    assert "_private" not in by_name
    assert by_name["needs_page"]["runnable"] is False
    assert by_name["greet"]["signature"].startswith("greet(app, name: str, count: int = 2,")
    greet = {p["name"]: p for p in by_name["greet"]["parameters"]}
    assert greet["name"]["required"] is True and greet["name"]["type"] == "str"
    assert greet["label"]["default"] == "DEFAULT_LABEL"  # source text, never evaluated
    assert by_name["tour"]["startPage"] == "pages/home.py::Home"
    assert by_name["tour"]["summary"] == "Walk through the home page."
    code, document = project.json(capsys, "list", "--runnable")
    assert {flow["name"] for flow in document["results"]}.isdisjoint({"needs_page"})
    code, document = project.json(capsys, "list", "home")  # summary and start page words
    assert {flow["name"] for flow in document["results"]} == {"tour", "needs_page"}
    code, document = project.json(capsys, "list", "tour")
    assert document["results"][0]["name"] == "tour"  # the exact name ranks first
    assert project.app.calls == []  # listing ran nothing


def test_listing_is_partial_beyond_the_limit_and_when_a_file_cannot_be_read(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, "list", "--limit", "2")
    assert code == 0 and document["status"] == "partial" and len(document["results"]) == 2
    assert document["truncated"] == {"reason": "limit", "limit": 2, "total": 13}
    assert "TEXT" in document["continuation"]
    (project.root / "flows" / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    code, document = project.json(capsys, "list", "no-such-flow")
    assert code == 0 and document["complete"] is False
    assert document["status"] == "partial" and document["results"] == []  # never "empty"
    assert document["diagnostics"]
    code, out, _ = project.run(capsys, "list", "no-such-flow")
    assert "could not be read completely" in out


def test_a_project_without_flows_lists_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, {"pages/__init__.py": ""})
    capsys.readouterr()
    assert main(["--root", str(tmp_path), "flow", "list", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["status"] == "empty" and document["complete"] is True
    assert main(["--root", str(tmp_path), "flow", "list", "--limit", "0", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"


# -- offline and import-free -----------------------------------------------------------------------


POISON = dedent(
    """
    import pathlib
    import sys

    SENTINEL = pathlib.Path(__file__).with_name("sentinel.txt")
    SENTINEL.write_text("imported")
    sys.modules["flow_poison_marker"] = object()


    def boom(*args, **kwargs):
        raise RuntimeError("executed project code")


    @boom
    def decorated(app, value: int = boom()):
        pass


    def poisoned(app, count: int = boom(), name: str = "n", *, flag: bool = boom()):
        '''Written so that evaluating anything fails.'''


    raise RuntimeError("importing this module is an error")
    """
)


def test_listing_and_validating_never_import_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, {"flows/__init__.py": "", "flows/poison.py": POISON})
    sentinel = tmp_path / "flows" / "sentinel.txt"

    def unexpected_attach(cfg: object, **kwargs: object) -> None:
        pytest.fail("the application was touched")

    monkeypatch.setattr(common, "attach_app", unexpected_attach)
    before = set(sys.modules)
    assert main(["--root", str(tmp_path), "flow", "list", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    [poisoned] = [f for f in document["results"] if f["name"] == "poisoned"]
    assert poisoned["parameters"][0]["default"] == "boom()"  # source text only
    assert poisoned["runnable"] is True
    inventory = build_inventory(tmp_path)
    flow = find_flow(inventory, "flows/poison.py::poisoned")
    check = validate_flow_arguments(flow, ["count=3"])
    assert check.ok and check.values == {"count": 3}
    assert check.defaults == {"name": "'n'", "flag": "boom()"}
    # Invalid arguments are refused before anything is imported or the application touched.
    for arguments in (["--arg", "count=many"], ["--arg", "bogus=1"]):
        code = main(
            ["--root", str(tmp_path), "flow", "run", "flows/poison.py::poisoned", *arguments]
        )
        assert code == 2
    code = main(["--root", str(tmp_path), "flow", "run", "flows/poison.py::missing", "--json"])
    assert code == 2 and json.loads(capsys.readouterr().out.splitlines()[-1])["error"]["code"] == (
        "unknown-flow"
    )
    assert not sentinel.exists()
    assert not {n for n in set(sys.modules) - before if n.startswith(("flows", "flow_poison"))}


# -- argument validation ---------------------------------------------------------------------------


def codes(check: Any) -> list[tuple[str, str]]:
    return [(issue.code, issue.name) for issue in check.issues]


def test_valid_arguments_are_typed_and_defaults_stay_source_text(tmp_path: Path) -> None:
    write_project(tmp_path, {"flows/tour.py": FLOWS})
    greet = flow_info(tmp_path, "greet")
    check = validate_flow_arguments(
        greet, ["name=Ann Lee", "count=-3", "ratio=2e3", "loud=TRUE", "label="]
    )
    assert check.ok
    assert check.values == {
        "name": "Ann Lee",
        "count": -3,
        "ratio": 2000.0,
        "loud": True,
        "label": "",
    }
    assert type(check.values["ratio"]) is float and type(check.values["count"]) is int
    assert check.defaults == {}
    check = validate_flow_arguments(greet, ["name=Ann"])
    assert check.values == {"name": "Ann"}
    assert check.defaults == {
        "count": "2",
        "ratio": "1.5",
        "loud": "False",
        "label": "DEFAULT_LABEL",
    }


def test_invalid_arguments_are_all_reported_without_echoing_values(tmp_path: Path) -> None:
    write_project(tmp_path, {"flows/tour.py": FLOWS})
    greet = flow_info(tmp_path, "greet")
    check = validate_flow_arguments(
        greet,
        ["count=3.5", "ratio=abc", "loud=maybe", "nme=Ann", "novalue", "count=4", "=x"],
    )
    assert codes(check) == [
        ("malformed", "novalue"),
        ("duplicate", "count"),
        ("malformed", "=x"[:40]),
        ("unknown", "nme"),
        ("missing", "name"),
        ("mistyped", "count"),
        ("mistyped", "ratio"),
        ("mistyped", "loud"),
    ]
    unknown = next(i for i in check.issues if i.code == "unknown")
    assert "Did you mean 'name'?" in unknown.message
    assert not any("3.5" in i.message or "abc" in i.message for i in check.issues)
    assert not check.ok and check.values == {}
    unsupported = validate_flow_arguments(flow_info(tmp_path, "needs_page"), ["page=Home"])
    assert codes(unsupported) == [("unsupported", "page")]
    long = validate_flow_arguments(greet, ["name=" + "z" * 5000])
    assert codes(long) == [("too-long", "name")]


def test_typed_values_from_a_tool_call_must_have_the_annotated_type(tmp_path: Path) -> None:
    write_project(tmp_path, {"flows/tour.py": FLOWS})
    greet = flow_info(tmp_path, "greet")
    ok = validate_flow_arguments(greet, {"name": "Ann", "count": 4, "ratio": 2, "loud": False})
    assert ok.ok and ok.values["ratio"] == 2.0 and type(ok.values["ratio"]) is float
    bad = validate_flow_arguments(greet, {"name": 3, "count": True, "ratio": "x", "loud": 1})
    assert codes(bad) == [
        ("mistyped", "name"),
        ("mistyped", "count"),
        ("mistyped", "ratio"),
        ("mistyped", "loud"),
    ]


def test_run_cli_reports_argument_problems_as_one_document_and_exit_2(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(
        capsys, "run", f"{TOUR}greet", "--arg", "count=many", "--arg", "extra=1"
    )
    assert code == 2 and document["status"] == "error" and document["complete"] is False
    assert document["error"]["code"] == "invalid-arguments"
    assert {d["code"] for d in document["diagnostics"]} == {
        "argument-unknown",
        "argument-missing",
        "argument-mistyped",
    }
    assert document["signature"].startswith("greet(app, name: str")
    code, out, err = project.run(capsys, "run", f"{TOUR}greet", "--arg", "count=many")
    assert code == 2 and out == ""
    assert "The arguments do not fit flows/tour.py::greet" in err
    assert "Argument 'name' is required" in err
    code, document = project.json(capsys, "run", f"{TOUR}needs_page")
    assert code == 2 and document["error"]["code"] == "not-runnable"
    code, document = project.json(capsys, "run", "flows/tour.py::turo")
    assert code == 2 and document["error"]["code"] == "unknown-flow"
    assert "flows/tour.py::tour" in document["error"]["message"]
    code, document = project.json(capsys, "run", "tour", "--timeout", "0")
    assert code == 2 and document["error"]["code"] == "usage"
    code, document = project.json(capsys, "run", "::")
    assert code == 2 and document["error"]["code"] == "invalid-target"
    assert project.app.calls == []  # nothing ran


def test_flows_are_found_by_bare_name_and_project_relative_or_absolute_file(
    project: Project,
) -> None:
    inventory = build_inventory(project.root)
    assert find_flow(inventory, "tour").id == "flows/tour.py::tour"
    assert find_flow(inventory, "flows\\tour.py::tour").id == "flows/tour.py::tour"
    assert find_flow(inventory, f"{project.root / 'flows' / 'tour.py'}::tour").name == "tour"
    list_result = list_flows(inventory, filters=FlowFilter(text="greet", runnable=True))
    assert [flow["name"] for flow in list_result] == ["greet"]


# -- flow run --------------------------------------------------------------------------------------

REINSPECT = 'wtk inspect --json --window "TITLE"'


def assert_post_run_notice(result: dict[str, Any], start_page: str | None = None) -> None:
    invalidated = result["invalidated"]
    assert invalidated["references"] is True and invalidated["liveLookups"] is False
    assert "invalidated" in invalidated["message"]
    assert invalidated["reinspect"] == REINSPECT
    assert result["navigation"]["startPage"] == start_page
    assert (start_page or "is not known") in result["navigation"]["hint"]


def test_a_passing_flow_runs_once_with_typed_arguments(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(
        capsys, "run", f"{TOUR}greet", "--arg", "name=Ann", "--arg", "count=5", "--arg", "loud=true"
    )
    assert code == 0 and document["status"] == "ok" and document["passed"] is True
    assert document["flow"] == f"{TOUR}greet" and document["command"] == "flow run"
    assert project.app.calls == [("greet", "Ann", 5, 1.5, True, "x")]
    [result] = document["results"]
    assert result["status"] == "passed" and result["durationMs"] >= 0
    assert result["arguments"] == {
        "supplied": ["name", "count", "loud"],
        "defaulted": ["ratio", "label"],
    }
    assert "Ann" not in json.dumps(result)  # argument values are not echoed
    assert "message" not in result


def test_a_passing_flow_reports_its_output_and_the_reinspection_step(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, "run", f"{TOUR}tour")
    assert code == 0
    [result] = document["results"]
    assert result["output"] == {
        "text": "module loaded\nvisited home\n",
        "chars": 27,
        "truncated": False,
    }
    assert_post_run_notice(result, "pages/home.py::Home")
    code, out, err = project.run(capsys, "run", "tour")
    assert code == 0 and "Running flows/tour.py::tour" in err
    assert "✓ flows/tour.py::tour  passed in" in out
    assert "visited home" in out
    # What a coding agent has to do next is in the JSON document only.
    assert "Inspect again" not in out and "invalidated" not in out
    assert project.app.calls == ["tour", "tour"]


def test_async_flows_are_awaited(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = project.json(capsys, "run", f"{TOUR}late")
    assert code == 0 and document["results"][0]["status"] == "passed"
    assert project.app.calls == ["late"]


def test_a_failing_flow_is_a_failed_result_that_is_called_once_and_sanitized(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = project.run(capsys, "run", f"{TOUR}broken", "--json")
    assert code == 1
    assert len(out.strip().splitlines()) == 1
    document = json.loads(out)
    assert document["status"] == "ok" and document["passed"] is False
    [result] = document["results"]
    assert result["status"] == "failed"
    message = result["message"]
    assert message.startswith("ValueError: cannot read <path>")
    assert "flows/tour.py:" in message  # the user's innermost frame, relative to the project
    assert "hunter22" not in out and "C:\\Windows" not in out and "secret.ini" not in out
    assert str(project.root) not in out and project.root.as_posix() not in out
    assert project.app.calls == ["broken"]  # never retried
    assert_post_run_notice(result)


def test_values_of_sensitive_arguments_never_appear(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = project.run(
        capsys, "run", f"{TOUR}login", "--arg", "password=correct-horse", "--json"
    )
    assert code == 1
    assert "correct-horse" not in out
    assert "rejected <redacted>" in json.loads(out)["results"][0]["message"]
    assert project.app.calls == ["login"]


def test_output_is_captured_and_bounded(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = project.run(capsys, "run", f"{TOUR}chatty", "--json")
    assert code == 0 and len(out.strip().splitlines()) == 1  # nothing leaked onto stdout
    output = json.loads(out)["results"][0]["output"]
    assert output["truncated"] is True and output["chars"] == 30015
    assert len(output["text"]) <= 16_384


def test_a_flow_that_outlives_the_deadline_is_stopped(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, "run", f"{TOUR}slow", "--timeout", "0.05")
    assert code == 1 and document["passed"] is False
    [result] = document["results"]
    assert result["status"] == "timeout" and "flowStatus" not in result
    assert result["timeoutSeconds"] == 0.05 and result["durationMs"] < 10000
    assert "stopped" in result["message"]
    assert_post_run_notice(result)
    code, document = project.json(capsys, "run", f"{TOUR}slow")  # inside the default deadline
    assert code == 0 and document["results"][0]["status"] == "passed"


def test_cancellation_is_reported_with_the_reinspection_step(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, "run", f"{TOUR}stop")
    assert code == 130 and document["passed"] is False
    [result] = document["results"]
    assert result["status"] == "cancelled" and "part-way" in result["message"]
    assert result["invalidated"]["reinspect"] == REINSPECT
    assert result["navigation"]["startPage"] is None
    assert project.app.calls == ["stop"]


def test_every_run_outcome_carries_the_invalidation_notice(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: dict[str, str] = {}
    for name, extra in (
        ("tour", []),
        ("broken", []),
        ("slow", ["--timeout", "0.05"]),
        ("stop", []),
    ):
        _, document = project.json(capsys, "run", f"{TOUR}{name}", *extra)
        [result] = document["results"]
        seen[result["status"]] = result["invalidated"]["reinspect"]
        assert "invalidated" in result["invalidated"]["message"]
        assert "hint" in result["navigation"]
    assert seen == {
        "passed": REINSPECT,
        "failed": REINSPECT,
        "timeout": REINSPECT,
        "cancelled": REINSPECT,
    }


def test_application_not_running_is_one_document_with_exit_3(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def not_running(cfg: object, **kwargs: object) -> None:
        raise common.CommandError("Demo isn't running.", 3, error="app-not-running")

    monkeypatch.setattr(common, "attach_app", not_running)
    code, document = project.json(capsys, "run", f"{TOUR}tour")
    assert code == 3 and document["status"] == "error" and document["results"] == []
    assert document["error"]["code"] == "app-not-running"
    assert document["flow"] == f"{TOUR}tour"
    assert "flows" not in sys.modules  # the project was not imported
    code, out, err = project.run(capsys, "run", f"{TOUR}tour")
    assert code == 3 and out == "" and "Demo isn't running." in err


# -- sanitizing and help ---------------------------------------------------------------------------


def test_sanitize_keeps_project_paths_relative_and_drops_the_rest(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    text = (
        f"AssertionError: boom ({(root / 'flows' / 'a.py').as_posix()}:3) "
        f"in {root}\\flows\\b.py, see C:\\Users\\someone\\Documents\\notes.txt and "
        "/home/user/.cache/x.py; \\\\server\\share\\f.txt; token=abc123 Bearer abcdefgh12345"
    )
    clean = sanitize_text(text, root)
    assert clean == (
        "AssertionError: boom (flows/a.py:3) in flows\\b.py, see <path> and <path>; <path>; "
        "token=<redacted> Bearer <redacted>"
    )
    assert sanitize_text("x" * 50, root, limit=10) == "x" * 9 + "…"
    assert sanitize_text("sent hunter22 twice hunter22", root, ["hunter22"]) == (
        "sent <redacted> twice <redacted>"
    )


def test_help_states_what_executes_project_code(capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert main(["flow", "run", "--help"]) == 0
    run_help = capsys.readouterr().out
    assert "EXECUTES PROJECT CODE AND DRIVES THE" in run_help
    assert "`wtk flow list` does neither" in run_help
    assert "--arg NAME=VALUE" in run_help and "--timeout SECONDS" in run_help
    assert "never retried" in run_help and "stops the flow runner" in run_help
    assert main(["flow", "list", "--help"]) == 0
    list_help = capsys.readouterr().out
    assert "Nothing is imported or run" in list_help
    assert "the application\nis not touched" in list_help
    assert main(["flow", "--help"]) == 0
    group_help = capsys.readouterr().out
    assert "list" in group_help and "run" in group_help and "executes one" in group_help
    assert main(["--help"]) == 0
    assert "flow" in capsys.readouterr().out


@pytest.mark.parametrize(
    "secret", ["@", "@#", "@#$", "e", "th", "out", "long-secret-123", "redacted", "path"]
)
def test_child_redacts_sensitive_output_and_exceptions(
    project: Project, capsys: pytest.CaptureFixture[str], secret: str
) -> None:
    _, document = project.json(capsys, "run", f"{TOUR}expose", "--arg", f"password={secret}")
    result = document["results"][0]
    assert result["status"] == "failed"
    assert secret not in result["output"]["text"]
    assert secret not in result["message"]
    if len(secret) < 4:
        assert result["output"]["text"] == result["message"]
    else:
        assert "VALUE=" in result["output"]["text"]
        assert "VALUE=" in result["message"]


def test_child_crash_is_a_failed_result(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _, document = project.json(capsys, "run", f"{TOUR}crash")
    result = document["results"][0]
    assert result["status"] == "failed" and "unexpectedly" in result["message"]
    assert_post_run_notice(result)


def test_hung_child_is_stopped_and_navigation_is_recorded(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    from wintestkit.live import generations

    before = generations.navigation_token(42001, "fixture-start")
    started = time.monotonic()
    _, document = project.json(capsys, "run", f"{TOUR}hang", "--timeout", "8")
    assert time.monotonic() - started < 25
    assert project.app.calls == ["hang"]
    result = document["results"][0]
    assert result["status"] == "timeout"
    assert_post_run_notice(result)
    assert generations.navigation_token(42001, "fixture-start") != before


def test_cancel_event_stops_child(project: Project) -> None:
    from wintestkit.config import load_config
    from wintestkit.flows_service import run_flow
    from wintestkit.targets import ModuleLoader

    flow = flow_info(project.root, "hang")
    cancel = threading.Event()

    def cancel_when_started() -> None:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not project.app.calls:
            time.sleep(0.05)
        cancel.set()

    timer = threading.Thread(target=cancel_when_started, daemon=True)
    timer.start()
    try:
        result = run_flow(
            project.app,
            ModuleLoader(load_config(project.root)),
            flow,
            validate_flow_arguments(flow, {}),
            timeout=15,
            cancel=cancel,
        )  # type: ignore[arg-type]
    finally:
        timer.join(timeout=16)
    assert project.app.calls == ["hang"]
    assert result.status == "cancelled"
    assert_post_run_notice(result.to_dict())


def test_failed_navigation_write_is_reported(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from wintestkit.live import generations

    monkeypatch.setattr(generations, "record_navigation", lambda pid, start: False)
    _, document = project.json(capsys, "run", f"{TOUR}tour")
    invalidated = document["results"][0]["invalidated"]
    assert invalidated["references"] is False and invalidated["liveLookups"] is False
    assert "not invalidated automatically" in invalidated["message"]
    assert "must not be reused" in invalidated["message"]


def test_child_invalid_result_is_failed(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _, document = project.json(capsys, "run", f"{TOUR}garbage")
    result = document["results"][0]
    assert result["status"] == "failed" and "invalid result" in result["message"]
    assert_post_run_notice(result)


def test_parent_releases_sessions_and_invalidates_all_processes(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from wintestkit import runtime
    from wintestkit.live import generations

    released: list[set[int]] = []
    monkeypatch.setattr(runtime, "detach_inspector_pids", lambda pids: released.append(set(pids)))
    project.app.companion_pids = [42002]
    _, document = project.json(capsys, "run", f"{TOUR}tour")
    assert released == [{42001, 42002}]
    assert document["results"][0]["invalidated"]["references"] is True
    assert generations.navigation_token(42001, "fixture-start")
    assert generations.navigation_token(42002, "fixture-start")
