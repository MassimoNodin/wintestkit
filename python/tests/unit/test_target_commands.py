"""CLI output, options and exit codes for highlight/check."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit import targets
from wintestkit.cli import main
from wintestkit.commands import common
from wintestkit.engine import actions, overlay
from wintestkit.targets import CheckResult, ElementResult, TargetError
from wintestkit.uia.element import Rect

ATTACH = common.attach_app


@pytest.fixture
def command_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n", encoding="utf-8"
    )
    record: dict[str, Any] = {"root": tmp_path, "flashes": [], "closed": []}
    app = SimpleNamespace(launched=False, close=lambda **kwargs: record["closed"].append(kwargs))
    record["app"] = app
    monkeypatch.setattr(common, "attach_app", lambda cfg, **kwargs: app)
    monkeypatch.setattr(targets.ModuleLoader, "get_element", lambda self, target: (object, "ok"))
    monkeypatch.setattr(targets.ModuleLoader, "get_page", lambda self, target: object)
    monkeypatch.setattr(targets.ModuleLoader, "pages_in", lambda self, file: {"Main": object})
    monkeypatch.setattr(
        overlay, "flash", lambda *args, **kwargs: record["flashes"].append((args, kwargs))
    )
    record["info"] = FakeElement("Button", "OK").info()
    return record


def invoke(record: dict[str, Any], *args: str) -> int:
    return main(["--root", str(record["root"]), *args])


def test_highlight_json_and_overlay_options(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = command_setup
    seen: list[float] = []

    def resolve(app: Any, loader: Any, target: Any, timeout: float) -> ElementResult:
        seen.append(timeout)
        return ElementResult("found", 1.0, element=record["info"])

    monkeypatch.setattr(targets, "resolve_target", resolve)
    assert (
        invoke(
            record,
            "highlight",
            "main.py::Main.ok",
            "--duration",
            "25",
            "--timeout",
            "0.5",
            "--json",
        )
        == 0
    )
    assert seen == [0.5]
    assert record["flashes"] == [
        ((record["info"].rect, 25), {"color": overlay.RED, "thickness": 3, "block": True})
    ]
    result = json.loads(capsys.readouterr().out)
    assert (result["found"], result["results"][0]["element"]["name"]) == (True, "OK")
    assert not record["closed"]


def test_highlight_raises_window_before_reading_bounds(
    command_setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    record = command_setup
    live = FakeElement("Button", "OK", rect=None)
    restored = Rect(4, 5, 60, 20)

    def raise_window(element: Any) -> bool:
        assert element is live
        element.rect = restored
        return False

    monkeypatch.setattr(actions, "bring_to_front", raise_window)
    monkeypatch.setattr(
        targets,
        "resolve_target",
        lambda *args: ElementResult("found", 1.0, element=live.info(), uia=live),
    )
    assert invoke(record, "highlight", "main.py::Main.ok", "--duration", "10") == 0
    assert record["flashes"] == [
        ((restored, 10), {"color": overlay.RED, "thickness": 3, "block": True})
    ]


@pytest.mark.parametrize("status", ["not_found", "ambiguous", "error"])
def test_highlight_failed_resolution(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: str,
) -> None:
    monkeypatch.setattr(
        targets,
        "resolve_target",
        lambda *args: ElementResult(status, 2.0, message="cannot find it"),
    )
    assert invoke(command_setup, "highlight", "main.py::Main.ok") == 1
    assert "cannot find it" in capsys.readouterr().out
    assert not command_setup["flashes"]


def test_launch_cleanup_even_when_overlay_fails(
    command_setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    record = command_setup
    record["app"].launched = True
    monkeypatch.setattr(
        targets, "resolve_target", lambda *args: ElementResult("found", 0, element=record["info"])
    )

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("overlay failure")

    monkeypatch.setattr(overlay, "flash", fail)
    assert invoke(record, "highlight", "main.py::Main.ok", "--launch") == 4
    assert record["closed"] == [{"timeout": 10.0}]


@pytest.mark.parametrize(
    "option,value",
    [("--duration", "-1"), ("--timeout", "-1"), ("--timeout", "nan"), ("--timeout", "inf")],
)
def test_highlight_bad_options(command_setup: dict[str, Any], option: str, value: str) -> None:
    assert invoke(command_setup, "highlight", "main.py::Main.ok", option, value) == 2


def test_bad_target_exits_usage_before_attaching(
    command_setup: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def invalid(self: Any, target: Any) -> None:
        raise TargetError("invalid target")

    monkeypatch.setattr(targets.ModuleLoader, "get_element", invalid)
    assert invoke(command_setup, "highlight", "main.py::Missing") == 2
    assert invoke(command_setup, "highlight", "main.py") == 2


def test_missing_app_exits_environment(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from wintestkit.app import App
    from wintestkit.errors import AppNotRunningError

    def absent(**kwargs: Any) -> None:
        raise AppNotRunningError("Demo.exe is not running")

    monkeypatch.setattr(common, "attach_app", ATTACH)
    monkeypatch.setattr(App, "attach", staticmethod(absent))
    # Only highlight can start the app, so only its message names --launch.
    monkeypatch.setenv("WTK_APP_PATH", "bin/Demo.exe")
    assert invoke(command_setup, "highlight", "main.py::Main.ok") == 3
    assert "isn't running. Start it, or pass --launch." in capsys.readouterr().err
    assert invoke(command_setup, "check", "main.py::Main.ok") == 3
    assert "isn't running. Start it and try again." in capsys.readouterr().err
    for command in (["highlight", "main.py::Main.ok"], ["check", "main.py"], ["inspect"]):
        capsys.readouterr()
        assert invoke(command_setup, *command, "--json") == 3
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "app-not-running"


@pytest.mark.parametrize(
    "status,code", [("found", 0), ("not_found", 1), ("ambiguous", 1), ("error", 1)]
)
def test_check_json_and_exit_status(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    status: str,
    code: int,
) -> None:
    result = CheckResult(status, 0, qualname="Main.ok", locator='Button[Name="OK"]')
    monkeypatch.setattr(targets, "check_page", lambda *args: [result])
    assert invoke(command_setup, "check", "main.py::Main", "--json") == code
    document = json.loads(capsys.readouterr().out)
    assert document["results"] == [result.to_dict()]
    assert document["command"] == "check" and document["status"] == "ok"
    assert document["target"] == "main.py::Main" and document["targetKind"] == "page"
    assert document["passed"] is (code == 0)


def test_check_summary_counts_broken_moved_and_exits_nonzero(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results = [
        CheckResult("found", 0, qualname="Main.ok", locator="OK"),
        CheckResult("not_found", 0, qualname="Main.nav", locator="Nav", message="No element"),
        CheckResult(
            "not_found",
            0,
            qualname="Main.moved",
            locator="Moved",
            message="No element\nfound in Other",
        ),
    ]
    monkeypatch.setattr(targets, "check_page", lambda *args: results)
    assert invoke(command_setup, "check", "main.py::Main") == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("✗ Main.nav  No element")
    assert "    found in Other" in lines
    assert lines[-1] == "1 found, 2 broken/moved"


def test_check_summary_lists_other_errors_and_all_found() -> None:
    from wintestkit.commands.check import summary

    ok = CheckResult("found", 0, qualname="a")
    assert summary([ok, ok]) == "2 found, 0 broken/moved"
    mixed = [ok, CheckResult("ambiguous", 0), CheckResult("error", 0), CheckResult("not_found", 0)]
    assert summary(mixed) == "1 found, 1 broken/moved, 2 errors"
    assert summary(mixed[2:]) == "0 found, 1 broken/moved, 1 error"


def test_check_human_output_and_no_pages(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = CheckResult("found", 0, qualname="Main.ok", locator='Button[Name="OK"]')
    monkeypatch.setattr(targets, "check_page", lambda *args: [result])
    assert invoke(command_setup, "check", "main.py") == 0
    assert 'Button[Name="OK"]' in capsys.readouterr().out
    monkeypatch.setattr(targets.ModuleLoader, "pages_in", lambda *args: {})
    assert invoke(command_setup, "check", "main.py") == 2


def test_peerless_highlight_command(command_setup, monkeypatch):
    from test_backend_element import Client

    from wintestkit.backends.element import WpfElement
    from wintestkit.inspector.models import ObjectRef, TypeInfo

    client = Client()
    client.state.uia_runtime_id = None
    ref = ObjectRef("session", "object", 1, TypeInfo("T", "T", "A", "T, A", ()), "dispatcher")
    element = WpfElement(client, ref, 42)
    monkeypatch.setattr(WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA call"))
    monkeypatch.setattr(actions, "bring_to_front", lambda target: True)
    monkeypatch.setattr(
        targets,
        "resolve_target",
        lambda *args: ElementResult("found", 1, element=command_setup["info"], uia=element),
    )
    assert invoke(command_setup, "highlight", "main.py::Main.ok") == 0
    assert command_setup["flashes"][0][0][0] == Rect(1, 3, 11, 4)


def test_check_reports_indexed_multiple_matches() -> None:
    from wintestkit.commands.check import format_results, summary

    result = CheckResult(
        "found", 0, qualname="Main.orders", locator="Orders", match_count=3, index=0
    )
    assert "1 of 3 matches; index 0 picks it" in format_results([result])
    assert summary([result]) == "1 found (1 picked by index from several matches), 0 broken/moved"
    assert result.to_dict()["matchCount"] == 3


def test_check_json_file_target_and_target_errors(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = CheckResult("found", 0, qualname="Main.ok", locator="OK")
    monkeypatch.setattr(targets, "check_page", lambda *args: [result])
    assert invoke(command_setup, "check", "main.py", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document["target"] == "main.py" and document["targetKind"] == "file"
    monkeypatch.setattr(targets.ModuleLoader, "pages_in", lambda *args: {})
    assert invoke(command_setup, "check", "main.py", "--json") == 2
    document = json.loads(capsys.readouterr().out)
    assert document["status"] == "error" and document["error"]["code"] == "target"
    assert document["error"]["message"] == "main.py defines no pages"


def test_check_dispatches_element_targets_to_the_single_element_check(
    command_setup: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def names_an_element(self: Any, target: Any) -> None:
        raise targets.NotAPageError("an element, not a page")

    seen: list[Any] = []

    def check(app: Any, loader: Any, target: Any, *args: Any, **kwargs: Any) -> Any:
        seen.append((target.qualname, args, kwargs))
        result = CheckResult("found", 0, qualname=target.qualname, locator="Plus", match_count=1)
        return targets.ElementCheck(result)

    monkeypatch.setattr(targets.ModuleLoader, "get_page", names_an_element)
    monkeypatch.setattr(
        targets.ModuleLoader,
        "classify",
        lambda self, target: targets.TargetClass("element", "main.py::Main.ok", object, "ok"),
    )
    monkeypatch.setattr(targets, "check_element", check)
    monkeypatch.setattr(
        targets, "check_page", lambda *args: pytest.fail("an element must not check its page")
    )
    assert invoke(command_setup, "check", "main.py::Main.ok", "--json") == 0
    document = json.loads(capsys.readouterr().out)
    assert document["targetKind"] == "element" and document["target"] == "main.py::Main.ok"
    expected = {"status": "found", "durationMs": 0.0, "qualname": "Main.ok", "matchCount": 1}
    assert document["results"] == [expected]
    assert seen == [("Main.ok", (), {})]
    assert invoke(command_setup, "check", "main.py::Main.ok") == 0
    assert capsys.readouterr().out.splitlines() == ["✓ Main.ok  Plus", "found"]
