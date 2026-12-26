"""JSON-RPC method mapping, validation, errors, transport and shutdown."""

import io
import json
import logging
import os
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeApp
from rpc_support import RpcElement, make_server, request

from wintestkit.engine import actions, overlay
from wintestkit.errors import AppNotRunningError, EnvironmentNotReadyError, UIAError, WtkError
from wintestkit.targets import TargetError
from wintestkit.uia import win32
from wintestkit.uia.element import Rect


def test_app_status_survives_an_app_without_a_main_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})

    def no_window(timeout: float = 0.0) -> None:
        raise WtkError("No window matches Window for CalculatorApp.exe (open windows: none)")

    assert server.app is not None
    monkeypatch.setattr(server.app, "main_window", no_window, raising=False)
    assert request(server, output, "app.status")["result"] == {
        "running": True,
        "pids": [1],
        "owned": False,
        "elevated": False,
        "appElevated": False,
    }


def test_app_status_only_claims_unchanged_server_owned_pids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    from wintestkit.inspector.models import ProcessIdentity

    identity = ProcessIdentity(1, "2025-01-01T00:00:00Z")
    server._owned_app_pids = {1}
    server._owned_app_identities = {identity}
    assert request(server, output, "app.status")["result"]["owned"] is True

    monkeypatch.setattr(FakeApp, "pids", property(lambda self: [1, 2]))
    assert request(server, output, "app.status")["result"]["owned"] is False
    assert server._owned_app_pids == {1}
    assert server._owned_app_identities == {identity}
    monkeypatch.setattr(FakeApp, "pids", property(lambda self: [1]))
    assert request(server, output, "app.status")["result"]["owned"] is True
    monkeypatch.setattr(FakeApp, "pids", property(lambda self: [2]))
    result = request(server, output, "app.status")["result"]
    assert result == {
        "running": True,
        "pids": [2],
        "owned": False,
        "elevated": False,
        "appElevated": False,
    }
    assert server._owned_app_pids is None
    assert server._owned_app_identities == set()


def test_app_launch_owns_only_the_process_it_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.app import App

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    app = server.app
    server.app = None

    def not_running(*, process: str | None = None, **_: Any) -> Any:
        raise AppNotRunningError("not running")

    with monkeypatch.context() as patch:
        patch.setattr(App, "attach", not_running)
        patch.setattr(
            "wintestkit.pytest_plugin.launch_app",
            lambda config, progress=None, elevated=False: app,
        )
        request(server, output, "app.launch")
        status = request(server, output, "app.status")["result"]
    assert status == {
        "running": True,
        "pids": [1],
        "owned": True,
        "elevated": False,
        "appElevated": False,
    }


@pytest.mark.parametrize(
    ("server_elevated", "rights", "app_elevated"),
    [(False, [False, True], True), (False, [None], True), (True, [None], False)],
)
def test_app_status_says_whether_windows_blocks_the_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    server_elevated: bool,
    rights: list[bool | None],
    app_elevated: bool,
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(FakeApp, "pids", property(lambda self: list(range(len(rights)))))
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: server_elevated)
    monkeypatch.setattr(win32, "process_is_elevated", rights.__getitem__)
    status = request(server, output, "app.status")["result"]
    assert (status["elevated"], status["appElevated"]) == (server_elevated, app_elevated)


@pytest.mark.parametrize("elevated", [True, False, None])
def test_app_launch_passes_on_the_rights_the_app_should_have(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, elevated: bool | None
) -> None:
    from wintestkit.app import App

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    server.app = None
    seen: list[bool | None] = []

    def launch(config: Any, progress: Any = None, elevated: bool | None = None) -> FakeApp:
        seen.append(elevated)
        return FakeApp([])

    def not_running(**kwargs: Any) -> None:
        raise AppNotRunningError("not running")

    monkeypatch.setattr("wintestkit.pytest_plugin.launch_app", launch)
    monkeypatch.setattr(App, "attach", staticmethod(not_running))
    params = {} if elevated is None else {"elevated": elevated}
    assert "result" in request(server, output, "app.launch", params)
    assert seen == [elevated]


@pytest.mark.parametrize("server_elevated", [False, True])
def test_the_spy_lists_an_administrator_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, server_elevated: bool
) -> None:
    from wintestkit.errors import ElevationError
    from wintestkit.uia import element

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    app: Any = server.app
    [window] = app.windows

    def refused() -> list[Any]:
        raise ElevationError("Demo runs as administrator")

    if not server_elevated:
        monkeypatch.setattr(app, "top_level_windows", refused)
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: server_elevated)
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: True)
    monkeypatch.setattr(win32, "top_level_windows", lambda pids=None, **_: [100])
    monkeypatch.setattr(element, "from_handle", lambda hwnd: window)
    refreshed = request(server, output, "inspect.refresh")["result"]
    assert refreshed["status"]["running"] is True
    [node] = refreshed["nodes"]
    assert node["info"]["name"] == "Demo"
    assert node["info"]["administrator"] == ("readable" if server_elevated else "blocked")


def test_app_launch_with_close_existing_replaces_a_running_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\nclose_existing = true\n",
        encoding="utf-8",
    )
    request(server, output, "initialize", {"root": str(tmp_path)})
    running = server.app
    assert running is not None and running.is_running()
    fresh = FakeApp([])
    launches: list[object] = []

    def launch(config: object, progress: object = None, elevated: bool = False) -> FakeApp:
        launches.append(config)
        return fresh

    monkeypatch.setattr("wintestkit.pytest_plugin.launch_app", launch)
    request(server, output, "app.launch")
    # launch_app closes the running copy first; attaching to it would have skipped that.
    assert len(launches) == 1
    assert server.app is fresh


def test_app_close_reports_an_app_that_stays_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    app = server.app
    assert app is not None
    closes: list[float] = []
    monkeypatch.setattr(app, "close", lambda timeout=10.0: closes.append(timeout), raising=False)
    response = request(server, output, "app.close")
    assert closes
    assert "did not close" in response["error"]["message"]
    assert server.app is app


def test_server_auto_attach_is_always_unowned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.app import App

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    app = server.app
    server.app = None
    with monkeypatch.context() as patch:
        patch.setattr(App, "attach", lambda *, process=None, companions=(): app)
        status = request(server, output, "app.status")["result"]
    assert status == {
        "running": True,
        "pids": [1],
        "owned": False,
        "elevated": False,
        "appElevated": False,
    }


def test_element_check_captures_single_member_without_highlight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit import model, object_previews

    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    resolved = []
    captured = []

    def resolve(bound, timeout):
        resolved.append(bound.definition.name)
        return button

    monkeypatch.setattr(model.BoundElement, "resolve", resolve)
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda bound, actual: captured.append((bound, actual))
    )
    monkeypatch.setattr(server, "_flash", lambda *args: pytest.fail("check must not highlight"))
    result = request(server, output, "element.check", {"file": "page.py", "qualname": "Main.ok"})[
        "result"
    ]
    assert result["status"] == "found"
    assert result["element"]["name"] == "OK"
    assert result["durationMs"] >= 0
    assert "results" not in result and "uia" not in result
    assert resolved == ["ok"]
    assert len(captured) == 1 and captured[0][1] is button


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"file": "page.py"},
        {"file": "page.py", "qualname": 1},
        {"file": False, "qualname": "Main.ok"},
        {"file": "page.py", "qualname": "Main.ok", "durationMs": 0},
        {"file": "page.py", "qualname": "Main.ok", "maxMatches": 0},
        {"file": "page.py", "qualname": "Main.ok", "maxMatches": 101},
        {"file": "page.py", "qualname": "Main.ok", "maxMatches": True},
    ],
)
def test_element_check_validates_params(tmp_path, monkeypatch, params):
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert request(server, output, "element.check", params)["error"]["code"] == -32602


def test_element_check_environment_switch_disables_capture(tmp_path, monkeypatch):
    from wintestkit import object_previews

    monkeypatch.setenv("WTK_OBJECT_PREVIEWS", "false")
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda *args: pytest.fail("disabled check capture")
    )
    result = request(server, output, "element.check", {"file": "page.py", "qualname": "Main.ok"})[
        "result"
    ]
    assert result["status"] == "found"


def test_non_check_rpc_operations_never_capture(tmp_path, monkeypatch):
    from wintestkit import object_previews

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda *args: pytest.fail("automatic RPC capture")
    )
    for method, params in [
        ("discover", {}),
        ("element.highlight", {"file": "page.py", "qualname": "Main.ok"}),
    ]:
        assert "result" in request(server, output, method, params)
    assert "error" in request(
        server, output, "element.check", {"file": "page.py", "qualname": "Main.missing"}
    )


def test_page_check_captures_every_found_element(tmp_path, monkeypatch):
    from wintestkit import object_previews

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    captured: list[str] = []
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda bound, element: captured.append(bound.qualname)
    )
    notified: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(server, "notify", lambda method, params: notified.append((method, params)))
    results = request(server, output, "page.check", {"file": "page.py", "page": "Main"})["result"][
        "results"
    ]
    assert results and all(result["status"] == "found" for result in results)
    assert captured == [result["qualname"] for result in results]
    # Before each element the editor hears how far the check has got.
    updates = [params for method, params in notified if method == "page.checkProgress"]
    assert updates == [
        {
            "file": "page.py",
            "page": "Main",
            "done": index,
            "total": len(results),
            "element": result["qualname"],
        }
        for index, result in enumerate(results)
    ]


def test_page_presence_checks_each_page_in_order(tmp_path, monkeypatch):
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    (tmp_path / "page.py").write_text(
        (tmp_path / "page.py").read_text(encoding="utf-8")
        + "class Gone(Page):\n"
        + "    missing = Element(['ControlType', 'Name'], ['Button', 'Missing'])\n",
        encoding="utf-8",
    )
    pages = [{"file": "page.py", "page": "Gone"}, {"file": "page.py", "page": "Main"}]
    results = request(server, output, "page.presence", {"pages": pages})["result"]["results"]
    assert [(r["page"], r["status"], r.get("anchor")) for r in results] == [
        ("Gone", "absent", "missing"),
        ("Main", "present", "ok"),
    ]
    assert results[0]["file"] == (tmp_path / "page.py").resolve().as_posix()


@pytest.mark.parametrize(
    "pages",
    [
        [],
        [{"file": "page.py"}],
        [{"file": "page.py", "page": ""}],
        [{"file": "page.py", "page": "Main", "extra": 1}],
        ["page.py::Main"],
        [{"file": "page.py", "page": "Main"}] * 51,
        "page.py",
    ],
)
def test_page_presence_rejects_bad_page_lists(tmp_path, monkeypatch, pages):
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert request(server, output, "page.presence", {"pages": pages})["error"]["code"] == -32602


def test_cancel_stops_a_running_page_presence_between_pages(tmp_path, monkeypatch):
    from wintestkit import targets

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    entered, release = threading.Event(), threading.Event()
    looked: list[str] = []

    def look(app: Any, loader: Any, file: Path, name: str) -> Any:
        looked.append(name)
        entered.set()
        assert release.wait(5)
        return targets.PresenceResult(file.as_posix(), name, "absent", 0, None, None)

    monkeypatch.setattr(targets, "_page_presence", look)

    class Input:
        def __iter__(self) -> Any:
            pages = [{"file": "page.py", "page": "Main"}] * 3
            yield (
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 7,
                        "method": "page.presence",
                        "params": {"pages": pages},
                    }
                )
                + "\n"
            ).encode()
            assert entered.wait(5)
            # serve() reads the next line only after it has handled this one.
            yield b'{"jsonrpc":"2.0","method":"$/cancelRequest","params":{"id":7}}\n'
            release.set()

    assert server.serve(Input()) == 0
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [r["error"]["code"] for r in responses if r.get("id") == 7] == [-32800]
    assert looked == ["Main"]


def test_page_presence_needs_a_running_app(tmp_path, monkeypatch):
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(
        server,
        "_app",
        lambda required=True: (_ for _ in ()).throw(AppNotRunningError("App is not running.")),
    )
    pages = [{"file": "page.py", "page": "Main"}]
    assert request(server, output, "page.presence", {"pages": pages})["error"]["code"] == -32002


def test_methods_and_nodes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, button = make_server(tmp_path, monkeypatch)
    assert (
        request(server, output, "discover")["error"]["message"]
        == "Something went wrong inside WinTestKit."
    )
    assert (
        request(server, output, "initialize", {"root": str(tmp_path)})["result"]["protocolVersion"]
        == 1
    )
    assert request(server, output, "app.status")["result"]["running"]
    assert request(server, output, "app.launch")["result"]["pids"] == [1]
    assert request(server, output, "discover")["result"]["pages"]
    assert (
        request(
            server,
            output,
            "element.highlight",
            {"file": "page.py", "qualname": "Main.ok", "durationMs": 0},
        )["result"]["status"]
        == "found"
    )
    assert (
        request(server, output, "page.check", {"file": "page.py", "page": "Main"})["result"][
            "results"
        ][0]["status"]
        == "found"
    )
    root = request(server, output, "inspect.roots")["result"][0]
    assert root["hasChildren"]
    child = request(server, output, "inspect.children", {"nodeId": root["nodeId"]})["result"][0]
    assert child["nodeId"] == button.runtime_id
    params = {"nodeId": child["nodeId"]}
    properties = request(
        server, output, "inspect.properties", {**params, "full": True, "includeAncestors": True}
    )["result"]
    assert properties["properties"]["Name"] == "OK"
    assert properties["ancestors"][0]["info"]["name"] == "Demo"
    assert request(server, output, "inspect.highlight", params)["result"] == {}
    assert request(server, output, "suggest.locator", params)["result"]["strategy"] == "name"
    window_error = request(server, output, "suggest.locator", {"nodeId": root["nodeId"]})["error"]
    assert window_error["code"] == -32006
    assert "element inside the window" in window_error["message"]
    assert (
        request(server, output, "inspect.children", {"nodeId": "stale"})["error"]["code"] == -32005
    )
    assert request(server, output, "initialize", {"root": str(tmp_path)})["error"]["code"] == -32600


def test_app_launch_reports_its_stages_while_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    server.app = None  # nothing is running yet, so app.launch has to start the app
    started = FakeApp([])

    def launch(config: Any, progress: Any = None, elevated: bool = False) -> FakeApp:
        progress("process")
        progress("window")
        return started

    monkeypatch.setattr("wintestkit.pytest_plugin.launch_app", launch)

    def not_running(**kwargs: Any) -> None:
        raise AppNotRunningError("not running")

    monkeypatch.setattr("wintestkit.app.App.attach", staticmethod(not_running))
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "app.launch", "params": {}})
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    stages = [m["params"]["stage"] for m in messages if m.get("method") == "app.starting"]
    assert stages == ["process", "window"]
    assert server.app is started


def test_windowed_processes_lists_each_pid_once_per_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wintestkit.uia import win32

    # A UWP window hosts two processes of one application; the first is already listed.
    owners = {1: 8, 2: 7}
    classes = {1: "Main", 2: "ApplicationFrameWindow"}
    monkeypatch.setattr(win32, "top_level_windows", lambda: [1, 2])
    monkeypatch.setattr(win32, "window_text", lambda hwnd: "Main")
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: owners[hwnd])
    monkeypatch.setattr(win32, "window_class_name", lambda hwnd: classes[hwnd])
    monkeypatch.setattr(win32, "_child_window_pids", lambda hwnd, owner: [8, 9])
    monkeypatch.setattr(
        win32,
        "list_processes",
        lambda: [(7, "ApplicationFrameHost.exe"), (8, "App.exe"), (9, "App.exe")],
    )
    assert win32.windowed_processes() == [("App.exe", [8, 9], "Main")]


def test_process_frameworks_tells_wpf_and_winforms_by_the_window_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wintestkit.uia import win32

    windows = {
        1: (8, "WindowsForms10.Window.8.app.0.141b42a_r6_ad1"),
        2: (8, "HwndWrapper[Demo.exe;;5b0c]"),
        3: (8, "WindowsForms10.Window.8.app.0.141b42a_r6_ad1"),
        4: (9, "WindowsForms10.Window.8.app.0.141b42a_r6_ad1"),
        5: (10, "Notepad"),
    }
    monkeypatch.setattr(win32, "top_level_windows", lambda: list(windows))
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: windows[hwnd][0])
    monkeypatch.setattr(win32, "window_class_name", lambda hwnd: windows[hwnd][1])
    assert win32.process_frameworks() == {8: "wpf", 9: "winforms"}


def test_app_processes_lists_the_running_apps_with_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr("wintestkit.uia.win32.process_frameworks", lambda: {9: "wpf"})
    monkeypatch.setattr(
        "wintestkit.uia.win32.windowed_processes",
        lambda: [("CalculatorApp.exe", [38000], "Calculator"), ("code.exe", [7, 9], "Code")],
    )
    assert request(server, output, "app.processes")["result"] == {
        "processes": [
            {"name": "CalculatorApp.exe", "pids": [38000], "windowTitle": "Calculator"},
            {"name": "code.exe", "pids": [7, 9], "windowTitle": "Code", "framework": "wpf"},
        ]
    }


def test_app_processes_lists_windowless_processes_only_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(
        "wintestkit.uia.win32.windowed_processes", lambda: [("App.exe", [8], "Main")]
    )
    monkeypatch.setattr(
        "wintestkit.uia.win32.running_processes",
        lambda: [("App.exe", [8], "Main"), ("Helper.exe", [12], "")],
    )

    def names(params: dict[str, Any]) -> list[str]:
        result = request(server, output, "app.processes", params)["result"]
        return [entry["name"] for entry in result["processes"]]

    assert names({}) == ["App.exe"]
    assert names({"background": False}) == ["App.exe"]
    assert names({"background": True}) == ["App.exe", "Helper.exe"]
    error = request(server, output, "app.processes", {"background": "yes"})["error"]
    assert error["code"] == -32602


def test_running_processes_adds_windowless_processes_of_this_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "windowed_processes", lambda: [("App.exe", [8], "Main")])
    monkeypatch.setattr(
        win32,
        "list_processes",
        lambda: [
            (0, "[System Process]"),
            (4, "System"),
            (8, "App.exe"),
            (9, "app.exe"),
            (12, "Helper.exe"),
            (13, "Helper.exe"),
            (20, "Service.exe"),
            (21, "Unreadable.exe"),
        ],
    )
    sessions = {os.getpid(): 1, 12: 1, 13: 1, 9: 1, 20: 0}
    monkeypatch.setattr(win32, "process_session", lambda pid: sessions.get(pid))
    assert win32.running_processes() == [
        ("App.exe", [8], "Main"),
        ("Helper.exe", [12, 13], ""),
    ]


def test_tutorial_roots_use_only_the_verified_host_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    host = RpcElement("Window", "Any workspace - Visual Studio Code")
    monkeypatch.setattr(
        "wintestkit.uia.win32.foreground_window_for_process",
        lambda pid: 123 if pid == 456 else None,
    )
    monkeypatch.setattr("wintestkit.uia.element.from_handle", lambda hwnd: host)
    roots = request(server, output, "inspect.roots", {"foregroundForProcessId": 456})["result"]
    assert [node["info"]["name"] for node in roots] == [host.name]
    error = request(server, output, "inspect.roots", {"foregroundForProcessId": 789})["error"]
    assert "Focus the VS Code window" in error["message"]


@pytest.mark.parametrize("pid", [True, False, 0, -1, "123", 1.5, None])
def test_tutorial_roots_validate_host_process_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pid: object
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    result = request(server, output, "inspect.roots", {"foregroundForProcessId": pid})
    assert result["error"]["code"] == -32602


@pytest.mark.parametrize("method", ["inspect.roots", "inspect.refresh"])
def test_roots_include_other_apps_only_when_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert server.app is not None
    window = server.app.windows[0]  # type: ignore[attr-defined]
    other = RpcElement("Window", "Notepad")
    other.process_id = 2
    owned = RpcElement("Window", "Owned dialog")
    owned.process_id = 1
    desktop_reads = 0
    handles = {10: window, 11: owned, 12: other}

    def desktop_windows() -> list[int]:
        nonlocal desktop_reads
        desktop_reads += 1
        return list(handles)

    monkeypatch.setattr("wintestkit.uia.win32.desktop_windows", desktop_windows)
    monkeypatch.setattr("wintestkit.uia.element.from_handle", lambda hwnd: handles[hwnd])

    def roots(params: Any = None) -> Any:
        result = request(server, output, method, params)["result"]
        if method == "inspect.refresh":
            assert set(result) == {"nodes", "status"}
            assert result["status"]["running"] is True
            return result["nodes"]
        assert isinstance(result, list)
        return result

    scoped = roots()
    assert [node["info"]["name"] for node in scoped] == ["Demo"]
    assert desktop_reads == 0
    widened = roots({"includeOtherApps": True})
    assert [node["info"]["name"] for node in widened] == ["Demo", "Notepad"]
    assert desktop_reads == 1
    restored = roots({"includeOtherApps": False})
    assert [node["info"]["name"] for node in restored] == ["Demo"]
    assert desktop_reads == 1


def test_roots_skip_a_window_that_closes_while_listing_the_desktop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.errors import UIAError

    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    other = RpcElement("Window", "Notepad")
    other.process_id = 2

    def from_handle(hwnd: int) -> Any:
        if hwnd == 11:
            raise UIAError("The UI element is no longer available", element_gone=True)
        return other

    monkeypatch.setattr("wintestkit.uia.win32.desktop_windows", lambda: [11, 12])
    monkeypatch.setattr("wintestkit.uia.element.from_handle", from_handle)
    response = request(server, output, "inspect.roots", {"includeOtherApps": True})
    assert "error" not in response
    assert "Notepad" in [node["info"]["name"] for node in response["result"]]


def test_roots_leave_out_the_servers_own_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    other = RpcElement("Window", "Notepad")
    other.process_id = 2
    monkeypatch.setattr("wintestkit.uia.win32.desktop_windows", lambda: [11, 12])
    monkeypatch.setattr(
        "wintestkit.uia.win32.window_pid", lambda hwnd: os.getpid() if hwnd == 11 else 2
    )
    read: list[int] = []
    monkeypatch.setattr(
        "wintestkit.uia.element.from_handle", lambda hwnd: read.append(hwnd) or other
    )
    roots = request(server, output, "inspect.roots", {"includeOtherApps": True})["result"]
    assert [node["info"]["name"] for node in roots] == ["Demo", "Notepad"]
    assert read == [12]


def test_roots_leave_out_transient_popup_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert server.app is not None
    window = server.app.windows[0]  # type: ignore[attr-defined]
    for popup_class in ("Xaml_WindowedPopupClass", "Microsoft.UI.Content.PopupWindowSiteBridge"):
        server.app.windows.append(  # type: ignore[attr-defined]
            RpcElement("Window", "PopupHost", class_name=popup_class)
        )
    roots = request(server, output, "inspect.roots")["result"]
    assert [node["info"]["name"] for node in roots] == [window.name]


def test_wpf_popup_is_a_separate_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert server.app is not None
    popup = RpcElement("Window", "Context menu", class_name="HwndWrapper[PopupRoot]")
    server.app.windows.append(popup)  # type: ignore[attr-defined]
    roots = request(server, output, "inspect.roots")["result"]
    assert [node["info"]["name"] for node in roots].count("Context menu") == 1


@pytest.mark.parametrize("full", [False, True])
@pytest.mark.parametrize("ancestors", [False, True])
def test_inspection_expensive_reads_are_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, full: bool, ancestors: bool
) -> None:
    from wintestkit.uia.constants import PROPERTY_IDS

    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    node = server._register(button)
    property_reads: list[str] = []
    pattern_reads: list[bool] = []
    parent_reads: list[bool] = []
    monkeypatch.setattr(
        button,
        "raw",
        type("Raw", (), {"GetCurrentPattern": lambda self, ident: None})(),
        raising=False,
    )
    original_info = button.info
    original_parent = button.parent

    def info(with_patterns: bool = False) -> Any:
        pattern_reads.append(with_patterns)
        return original_info(with_patterns)

    def parent() -> Any:
        parent_reads.append(True)
        return original_parent()

    monkeypatch.setattr(
        button,
        "get_property",
        lambda name: property_reads.append(name) or (False if name == "IsPassword" else "value"),
    )
    monkeypatch.setattr(button, "info", info)
    monkeypatch.setattr(button, "parent", parent)
    params = {"nodeId": node["nodeId"]}
    if full:
        params["full"] = True
    if ancestors:
        params["includeAncestors"] = True
    result = request(server, output, "inspect.properties", params)["result"]
    from wintestkit.server import _UIA_RELATIONSHIPS

    expected_reads = sorted(
        (name for name in PROPERTY_IDS if name != "LegacyIAccessibleSelection"),
        key=lambda name: name in _UIA_RELATIONSHIPS,
    )
    assert property_reads == (["IsPassword", *expected_reads] if full else [])
    assert pattern_reads == [False]
    assert bool(parent_reads) is ancestors
    assert bool(result["ancestors"]) is ancestors
    assert result["info"]["name"] == "OK"


@pytest.mark.parametrize("activated", [True, False])
@pytest.mark.parametrize("method", ["inspect.highlight", "element.highlight"])
def test_highlight_raises_window_before_reading_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, activated: bool, method: str
) -> None:
    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    node = server._register(button)
    button.rect = None
    calls: list[str] = []
    restored_rect = Rect(20, 30, 100, 50)

    def foreground(element: Any) -> bool:
        assert element is button
        calls.append("foreground")
        button.rect = restored_rect
        return activated

    def flash(rect: Rect, duration: int, *, color: int, thickness: int, block: bool) -> None:
        assert rect == restored_rect
        assert duration == 800
        assert not block
        calls.append("highlight")

    monkeypatch.setattr(actions, "raise_without_activating", foreground)
    monkeypatch.setattr(actions, "window_is_minimized", lambda element: True)
    monkeypatch.setattr(overlay, "flash", flash)
    if method == "inspect.highlight":
        response = request(
            server,
            output,
            method,
            {"nodeId": node["nodeId"], "durationMs": 800, "bringToFront": True},
        )
        assert response["result"] == {}
    else:
        response = request(
            server,
            output,
            method,
            {"file": "page.py", "qualname": "Main.ok", "durationMs": 800},
        )
        assert response["result"]["status"] == "found"
    assert calls == ["foreground", "highlight"]


@pytest.mark.parametrize("method", ["inspect.highlight", "element.highlight"])
def test_highlight_uses_ancestor_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    node = server._register(button)
    button.rect = None
    outlined: list[Rect] = []
    monkeypatch.setattr(actions, "raise_without_activating", lambda element: pytest.fail("raised"))
    monkeypatch.setattr(actions, "window_is_minimized", lambda element: False)
    monkeypatch.setattr(overlay, "flash", lambda rect, *args, **kwargs: outlined.append(rect))
    params = (
        {"nodeId": node["nodeId"], "bringToFront": True}
        if method == "inspect.highlight"
        else {"file": "page.py", "qualname": "Main.ok"}
    )
    response = request(server, output, method, params)["result"]
    assert response["outlinedAncestor"] == button.parent().info().short()
    assert outlined == [button.parent().rect]


def test_inspect_highlight_outlines_without_raising_the_window_unless_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    node = server._register(button)
    raised: list[str] = []
    outlined: list[Rect] = []
    monkeypatch.setattr(
        actions, "raise_without_activating", lambda element: raised.append("raised") or True
    )
    monkeypatch.setattr(
        overlay, "flash", lambda rect, duration, *, color, thickness, block: outlined.append(rect)
    )
    request(server, output, "inspect.highlight", {"nodeId": node["nodeId"]})
    assert raised == []  # off by default: the outline alone marks the element
    assert outlined == [button.rect]
    request(server, output, "inspect.highlight", {"nodeId": node["nodeId"], "bringToFront": False})
    assert raised == []
    request(server, output, "inspect.highlight", {"nodeId": node["nodeId"], "bringToFront": True})
    assert raised == ["raised"]
    assert (
        request(
            server, output, "inspect.highlight", {"nodeId": node["nodeId"], "bringToFront": "yes"}
        )["error"]["code"]
        == -32602
    )


def test_element_highlight_does_not_activate_a_missing_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})

    def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("must not activate or outline a target that does not resolve")

    monkeypatch.setattr(actions, "raise_without_activating", unexpected)
    monkeypatch.setattr(overlay, "flash", unexpected)
    response = request(
        server, output, "element.highlight", {"file": "page.py", "qualname": "Main.missing"}
    )
    assert response["error"]["code"] == -32003


@pytest.mark.parametrize(
    "method,params",
    [
        ("unknown", {}),
        ("discover", {"overrides": []}),
        ("discover", {"overrides": {"file": 1}}),
        ("inspect.children", {}),
        ("inspect.properties", {"nodeId": "x", "full": "true"}),
        ("inspect.properties", {"nodeId": "x", "includeAncestors": 1}),
        ("inspect.roots", {"includeOtherApps": "yes"}),
        ("inspect.highlight", {"nodeId": "x", "durationMs": -1}),
        ("inspect.highlight", {"nodeId": "x", "durationMs": True}),
        ("inspect.highlight", {"nodeId": "x", "durationMs": float("nan")}),
        ("inspect.sessions", {}),
        ("inspect.sessions", {"processIds": ["1"]}),
        ("inspect.sessions", {"processIds": [0]}),
        ("inspect.sessions", {"processIds": [True]}),
        ("inspect.sessions", {"processIds": list(range(1, 502))}),
        ("app.status", {"extra": 1}),
        ("app.status", []),
    ],
)
def test_invalid_params(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str, params: Any
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert request(server, output, method, params)["error"]["code"] == (
        -32601 if method == "unknown" else -32602
    )


@pytest.mark.parametrize(
    "exception,code",
    [
        (AppNotRunningError("absent"), -32002),
        (TargetError("bad target"), -32003),
        (EnvironmentNotReadyError("locked"), -32004),
        (RuntimeError("oops"), -32603),
    ],
)
def test_error_mapping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exception: Exception, code: int
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})

    def fail(*args: Any) -> None:
        raise exception

    monkeypatch.setattr(server, "dispatch", fail)
    assert request(server, output, "app.status")["error"]["code"] == code


def test_transport_eof_order_and_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"root": str(tmp_path)}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "element.highlight",
            "params": {"file": "page.py", "qualname": "Main.ok"},
        },
        {"jsonrpc": "2.0", "method": "app.status"},
        None,
        {"jsonrpc": "2.0", "id": 3, "method": "app.status"},
    ]
    source = io.BytesIO(
        b"invalid\n" + b"".join((json.dumps(message) + "\n").encode() for message in messages)
    )
    assert server.serve(source) == 0
    responses = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [response["id"] for response in responses if response.get("id") is not None] == [1, 2, 3]
    assert sorted(response["error"]["code"] for response in responses if "error" in response) == [
        -32700,
        -32600,
    ]
    assert "user module print" in capsys.readouterr().err


def test_spy_notifications_and_shutdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.engine import spy

    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    stopped: list[bool] = []

    class FakeSpy:
        def __init__(
            self, hover: Any, pick: Any, cancel: Any, process_filter: Any, **kwargs: Any
        ) -> None:
            self.hover, self.pick, self.cancel = hover, pick, cancel

        def start(self) -> None:
            self.hover(button)
            self.pick(button)

        def stop(self) -> None:
            stopped.append(True)

    monkeypatch.setattr(spy, "SpySession", FakeSpy)
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "spy.start"})
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [message["method"] for message in messages if "method" in message] == [
        "spy.hover",
        "spy.picked",
    ]
    output.seek(0)
    output.truncate()
    assert request(server, output, "spy.stop")["result"] is None
    assert stopped == [True]
    assert request(server, output, "shutdown")["result"] is None


def test_picker_scope_follows_the_spy_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.engine import spy
    from wintestkit.uia import win32

    server, output, _ = make_server(tmp_path, monkeypatch)
    initialized = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    assert initialized["capabilities"]["spyScope"] is True
    sessions: list[Any] = []

    class FakeSpy:
        def __init__(
            self, hover: Any, pick: Any, cancel: Any, process_filter: Any, **kwargs: Any
        ) -> None:
            self.process_filter, self.on_reject = process_filter, kwargs.get("on_reject")
            self.on_blocked = kwargs.get("on_blocked")
            sessions.append(self)

        def start(self) -> None:
            pass

        def stop(self) -> None:
            pass

    monkeypatch.setattr(spy, "SpySession", FakeSpy)
    monkeypatch.setattr(win32, "list_processes", lambda: [(1, "Demo.exe"), (7, "Notepad.exe")])

    def start(params: dict[str, Any]) -> Any:
        assert "result" in request(server, output, "spy.start", params)
        assert request(server, output, "spy.stop")["result"] is None
        return sessions[-1]

    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: True)
    assert start({}).on_blocked is None  # nothing is out of an administrator's reach
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: False)
    legacy = start({})  # an editor that does not send the scope: the running app only
    assert legacy.process_filter(1) and not legacy.process_filter(7)
    assert legacy.on_reject is None
    every = start({"includeOtherApps": True})
    assert every.process_filter is None and every.on_reject is None
    assert request(server, output, "spy.start", {"includeOtherApps": "yes"})["error"]["code"] == (
        -32602
    )

    request(server, output, "spy.start", {"sessionId": "s1", "includeOtherApps": False})
    only_app = sessions[-1]
    assert only_app.process_filter(1) and not only_app.process_filter(7)
    only_app.on_reject(7)
    [message] = [json.loads(line) for line in output.getvalue().splitlines()]
    assert message["method"] == "spy.outOfScope"
    assert message["params"] == {
        "sessionId": "s1",
        "processId": 7,
        "app": "Notepad",
        "appRunning": True,
    }
    output.seek(0)
    output.truncate()
    only_app.on_blocked(1)
    [message] = [json.loads(line) for line in output.getvalue().splitlines()]
    assert message["method"] == "spy.blocked"
    assert message["params"] == {"sessionId": "s1", "processId": 1}
    output.seek(0)
    output.truncate()
    assert request(server, output, "spy.stop")["result"] is None
    only_app.on_blocked(1)
    only_app.on_reject(7)  # a click that arrives after the picker stopped is not reported
    assert output.getvalue() == b""


def test_companions_belong_to_the_selected_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import element, win32

    server, output, _ = make_server(tmp_path, monkeypatch)
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit.app]\nprocess = 'Demo.exe'\ncompanions = ['Helper.exe', 'Viewer']\n",
        encoding="utf-8",
    )
    initialized = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    assert initialized["config"]["app"]["companions"] == ["Helper.exe", "Viewer.exe"]
    main_window = server.app.windows[0]  # type: ignore[union-attr]
    server.app = FakeApp([main_window], companions={"Helper.exe": [5], "Viewer.exe": []})
    helper = RpcElement("Window", "Viewer")
    helper.process_id = 5
    monkeypatch.setattr(
        win32, "top_level_windows", lambda pids=None, **_: [500] if 5 in (pids or ()) else []
    )
    monkeypatch.setattr(element, "from_handle", lambda hwnd: helper)
    status = request(server, output, "app.status")["result"]
    assert status["pids"] == [1]  # the application's own processes only
    assert status["companions"] == [
        {"process": "Helper.exe", "pids": [5]},
        {"process": "Viewer.exe", "pids": []},
    ]
    server.app.earlier_companion_map = {"Viewer.exe": [6]}  # type: ignore[union-attr]
    assert request(server, output, "app.status")["result"]["companions"][1] == {
        "process": "Viewer.exe",
        "pids": [],
        "earlierPids": [6],
    }
    refreshed = request(server, output, "inspect.refresh")["result"]
    assert [node["info"]["name"] for node in refreshed["nodes"]] == ["Demo", "Viewer"]
    assert refreshed["status"]["companions"][0] == {"process": "Helper.exe", "pids": [5]}


def test_app_only_picker_rereads_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit import server as server_module
    from wintestkit.app import App

    now = [100.0]
    monkeypatch.setattr(server_module.time, "monotonic", lambda: now[0])
    running: list[FakeApp] = []

    def attach(
        process: str | None = None, pid: int | None = None, companions: tuple[str, ...] = ()
    ) -> FakeApp:
        assert process == "Demo.exe" and companions == ("Helper.exe",)
        if not running:
            raise AppNotRunningError("not running")
        return running[0]

    monkeypatch.setattr(App, "attach", attach)
    scope = server_module._AppProcesses(None, "Demo.exe", ("Helper.exe",))
    assert not scope.running and not scope(1)
    # The app starts while the picker runs (its pid is 1), and opens its companion (pid 5).
    running.append(FakeApp([], companions={"Helper.exe": [5]}))
    assert not scope(1)  # read at most once a second
    now[0] += 1
    assert scope(5) and scope.running
    assert scope(1) and scope.running


class ShownBoxes:
    """Stands in for the boxes on screen: what each request would draw."""

    def __init__(self) -> None:
        self.turn = 0
        self.events: list[Any] = []

    def take_turn(self) -> int:
        self.turn += 1
        return self.turn

    def show(self, turn: int, members: Any, window: int, thickness: int, changed: Any) -> Any:
        from wintestkit.engine.box_layout import Level, combine

        names = [("*" if member.selected else "") + str(member.name) for member in members]
        self.events.append((turn, names, window, thickness))
        self.changed = changed
        rects = [member.element.rect for member in members]
        each = zip(members, rects, strict=True)
        return tuple(combine([Level(m.name, rect, m.selected, m.node_id) for m, rect in each]))

    def hide(self, turn: int | None = None) -> None:
        self.events.append("hide" if turn is None else f"hide {turn}")

    def emphasize(self, node_id: str | None) -> None:
        self.events.append(f"emphasize {node_id}")


def test_show_parents_outlines_the_chain_up_to_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    server, output, button = make_server(tmp_path, monkeypatch)
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\nhighlight_thickness = 5\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n",
        encoding="utf-8",
    )
    capabilities = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    assert capabilities["capabilities"]["parentBoxes"] is True
    window = button.parent()
    assert window is not None
    RpcElement("Pane", "Desktop", children=[window])  # above the last thing shown
    pane = RpcElement("Pane", automation_id="Side", children=[button])
    window.add(pane)
    content = button.add(RpcElement("Text", "Acme.Shop.ViewModels.SaveCommand: Save", "label"))
    monkeypatch.setattr(win32, "root_window", lambda hwnd: window.native_window_handle)
    shown = ShownBoxes()
    monkeypatch.setattr(server, "_parent_boxes", shown)
    node = server._register(content)
    window.rect = Rect(0, 0, 800, 600)
    result = request(server, output, "inspect.showParents", {"nodeId": node["nodeId"]})["result"]
    # The three others share their bounds. The ids are the ones the tree uses.
    outer = {"color": "#1565C0", "label": 'Window "Demo"', "nodeIds": [window.runtime_id]}
    inner = {
        "color": "#C62828",
        "label": 'Pane "Side" › Button "OK" › Text "label"',  # noqa: RUF001
        "nodeIds": [pane.runtime_id, button.runtime_id, content.runtime_id],
    }
    assert result == {"boxes": [outer, inner]}
    # An object whose name is only the .NET type of its content is called by its identifier.
    names = ['Window "Demo"', 'Pane "Side"', 'Button "OK"', '*Text "label"']
    assert shown.events == [(1, names, window.native_window_handle, 5)]
    # The window was resized, and the bounds could not be read again.
    shown.changed(())
    assert json.loads(output.getvalue().splitlines()[-1]) == {
        "jsonrpc": "2.0",
        "method": "inspect.parentBoxes",
        "params": {"nodeId": node["nodeId"], "boxes": []},
    }
    assert request(server, output, "inspect.hideParents")["result"] is None
    assert shown.events[1:] == ["hide"]


def test_show_parents_takes_the_old_boxes_away_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.errors import UIAError
    from wintestkit.uia import win32

    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    shown = ShownBoxes()
    monkeypatch.setattr(server, "_parent_boxes", shown)
    assert (
        request(server, output, "inspect.showParents", {"nodeId": "unknown"})["error"]["code"]
        == -32005
    )
    node = server._register(button)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 0)
    without_window = request(server, output, "inspect.showParents", {"nodeId": node["nodeId"]})
    assert without_window["error"]["code"] == -32005

    def gone(*args: Any, **kwargs: Any) -> Any:
        raise UIAError("The UI element is no longer available", element_gone=True)

    monkeypatch.setattr(button, "info", gone)
    failed = request(server, output, "inspect.showParents", {"nodeId": node["nodeId"]})
    assert failed["error"]["code"] == -32005
    assert shown.events == ["hide 1", "hide 2", "hide 3"]


def test_hide_parents_and_newer_requests_overtake_a_busy_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    shown = ShownBoxes()
    monkeypatch.setattr(server, "_parent_boxes", shown)
    entered, release = threading.Event(), threading.Event()

    def show_parents(node_id: str, turn: int | None) -> Any:
        if node_id == "first":
            entered.set()
            assert release.wait(5)
        shown.events.append((node_id, turn, shown.turn))
        return {"boxes": 0}

    monkeypatch.setattr(server, "_show_parents", show_parents)

    def line(request_id: int, method: str, node_id: str | None = None) -> bytes:
        params = {"nodeId": node_id} if node_id else {}
        message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        return json.dumps(message).encode() + b"\n"

    class Input:
        def __iter__(self) -> Any:
            yield line(1, "inspect.showParents", "first")
            assert entered.wait(5)
            yield line(2, "inspect.showParents", "second")
            yield line(3, "inspect.emphasizeParent", "window")
            yield line(4, "inspect.emphasizeParent")
            yield line(5, "inspect.hideParents")
            assert shown.events == early  # they do not wait for the two others
            release.set()

    early = ["emphasize window", "emphasize None", "hide"]

    assert server.serve(Input()) == 0
    # Both turns were taken on arrival, so the first request already knows it was overtaken.
    assert shown.events == [*early, ("first", 1, 2), ("second", 2, 2), "hide"]
    assert {json.loads(each)["id"] for each in output.getvalue().splitlines()} == set(range(1, 6))


def test_shutdown_takes_the_parent_boxes_away(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    shown = ShownBoxes()
    monkeypatch.setattr(server, "_parent_boxes", shown)
    assert request(server, output, "shutdown")["result"] is None
    assert shown.events == ["hide"]


def test_lru_and_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.server import _LogForwarder

    server, output, button = make_server(tmp_path, monkeypatch)
    for index in range(5001):
        button.runtime_id = str(index)
        server._register(button)
    assert len(server.nodes) == 5000
    assert "0" not in server.nodes
    record = logging.LogRecord("wintestkit", logging.WARNING, "", 0, "hello", (), None)
    _LogForwarder(server).emit(record)
    assert json.loads(output.getvalue())["params"] == {"level": "warning", "message": "hello"}


def test_stop_bypasses_busy_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    entered = threading.Event()
    release = threading.Event()
    original = server.dispatch

    def dispatch(method: str, params: Any, epoch: Any = None) -> Any:
        if method == "app.status":
            entered.set()
            assert release.wait(2)
        if method == "spy.stop":
            assert entered.is_set()
            release.set()
        return original(method, params, epoch)

    monkeypatch.setattr(server, "dispatch", dispatch)

    class Input:
        def __iter__(self) -> Any:
            yield b'{"jsonrpc":"2.0","id":1,"method":"app.status"}\n'
            assert entered.wait(2)
            yield b'{"jsonrpc":"2.0","id":2,"method":"spy.stop"}\n'

    assert server.serve(Input()) == 0
    assert release.is_set()
    assert {json.loads(line)["id"] for line in output.getvalue().splitlines()} == {1, 2}


def test_inspector_sessions_lists_only_inspected_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.errors import InspectorUnavailableError
    from wintestkit.inspector import probe

    server, output, _ = make_server(tmp_path, monkeypatch)
    initialized = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    assert initialized["capabilities"]["inspectorSessions"] is True
    asked: list[int] = []

    def sessions(pid: int) -> tuple[int, int]:
        asked.append(pid)
        if pid == 3:
            raise InspectorUnavailableError("unreadable", code="probeFailed")
        return {1: (2, 16), 4: (1, 1)}.get(pid, (0, 0))

    monkeypatch.setattr(probe, "agent_sessions", sessions)
    result = request(server, output, "inspect.sessions", {"processIds": [1, 2, 3, 4, 1]})["result"]
    assert result == {
        "sessions": [
            {"processId": 1, "count": 2, "limit": 4},
            {"processId": 4, "count": 1, "limit": 1},
        ]
    }
    assert asked == [1, 2, 3, 4]
    server.cfg = replace(server.cfg, inspector=replace(server.cfg.inspector, max_connections=6))
    result = request(server, output, "inspect.sessions", {"processIds": [1, 4]})["result"]
    assert [entry["limit"] for entry in result["sessions"]] == [6, 1]


def test_inspector_sessions_answer_while_the_worker_is_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    entered, answered = threading.Event(), threading.Event()
    original = server.dispatch

    def dispatch(method: str, params: Any, epoch: Any = None) -> Any:
        if method == "inspect.roots":
            entered.set()
            assert answered.wait(2)
            return []
        if method == "inspect.sessions":
            answered.set()
        return original(method, params, epoch)

    monkeypatch.setattr(server, "dispatch", dispatch)

    class Input:
        def __iter__(self) -> Any:
            yield b'{"jsonrpc":"2.0","id":1,"method":"inspect.roots"}\n'
            assert entered.wait(2)
            yield (
                b'{"jsonrpc":"2.0","id":2,"method":"inspect.sessions",'
                b'"params":{"processIds":[1]}}\n'
            )
            assert answered.wait(2)

    assert server.serve(Input()) == 0
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    assert {message["id"] for message in messages if "result" in message} == {1, 2}


def test_config_errors_and_notifications(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\ntimeout = -1\n", encoding="utf-8")
    assert request(server, output, "initialize", {"root": str(tmp_path)})["error"]["code"] == -32001
    assert server.cfg is None
    server.handle({"jsonrpc": "2.0", "method": "unknown"})
    assert not output.getvalue()


def test_missing_app_has_no_desktop_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(server, "_app", lambda *args: None)
    monkeypatch.setattr(
        "wintestkit.uia.win32.desktop_windows",
        lambda: (_ for _ in ()).throw(AssertionError("desktop enumerated")),
    )
    assert request(server, output, "inspect.roots")["result"] == []
    result = request(server, output, "inspect.refresh")["result"]
    assert result["nodes"] == []
    assert result["status"]["running"] is False


def test_children_past_end_and_boolean_summaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.server import _summarize

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    root = request(server, output, "inspect.roots")["result"][0]
    params = {"nodeId": root["nodeId"], "tree": "visual", "pageToken": "999"}
    assert request(server, output, "inspect.children", params)["result"] == {"nodes": []}
    assert "error" in request(server, output, "inspect.children", {**params, "pageToken": "01"})
    assert _summarize({"kind": "scalar", "value": True}) == "true"
    assert (
        _summarize({"kind": "array", "children": [{"kind": "scalar", "value": False}]}) == "false"
    )


def test_queue_coalescing_cancellation_status_and_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wintestkit.server as server_module

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(server_module, "_MAX_QUEUED_INSPECTIONS", 2)
    entered, release, status = threading.Event(), threading.Event(), threading.Event()
    calls: list[str] = []

    def dispatch(method: str, params: Any, epoch: Any = None) -> Any:
        if method == "block":
            entered.set()
            assert release.wait(5)
        if method == "app.status":
            status.set()
        if method == "inspect.children":
            calls.append(params["nodeId"])
        return method

    monkeypatch.setattr(server, "dispatch", dispatch)
    monkeypatch.setitem(server_module._PARAMS, "block", (set(), set()))

    class Input:
        def __iter__(self) -> Any:
            def line(id: int, method: str, params: Any = None) -> bytes:
                return (
                    json.dumps(
                        {"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}}
                    )
                    + "\n"
                ).encode()

            yield line(1, "block")
            assert entered.wait(5)
            yield line(2, "inspect.children", {"nodeId": "a"})
            yield line(3, "inspect.children", {"nodeId": "a"})
            yield line(4, "inspect.children", {"nodeId": "b"})
            yield b'{"jsonrpc":"2.0","method":"$/cancelRequest","params":{"id":4}}\n'
            yield line(5, "inspect.children", {"nodeId": "c"})
            yield line(6, "app.status")
            assert status.wait(5)
            release.set()

    assert server.serve(Input()) == 0
    responses = {item["id"]: item for item in map(json.loads, output.getvalue().splitlines())}
    assert calls == ["a"]
    assert responses[2]["result"] == responses[3]["result"] == "inspect.children"
    assert 4 not in responses
    assert "server busy" in responses[5]["error"]["message"]
    assert responses[6]["result"] == "app.status"


@pytest.mark.parametrize(
    "method",
    [
        "inspect.properties",
        "inspect.children",
        "inspect.highlight",
        "inspect.preview",
        "spy.repick",
    ],
)
def test_gone_element_rpc_paths(tmp_path, monkeypatch, method):
    from wintestkit.errors import UIAError

    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})

    def gone(*args, **kwargs):
        raise UIAError("technical detail", hresult=-2147220991)

    if method == "spy.repick":
        from wintestkit.engine import spy

        monkeypatch.setattr(spy, "element_at", gone)
    else:
        monkeypatch.setattr(server, "_node", gone)
    params = {"x": 1, "y": 1} if method == "spy.repick" else {"nodeId": "node"}
    error = request(server, output, method, params)["error"]
    assert error["code"] == -32005
    assert error["data"] == {
        "code": "elementGone",
        "title": "This element is gone (its window may have closed).",
        "nextStep": "Refresh the Spy tree or pick the element again.",
        "actions": ["refresh", "pickAgain"],
    }


class ShownPages:
    """Records the requests that reach ``PageBoxes``; a real one would watch the application."""

    def __init__(self) -> None:
        self.turn = 0
        self.events: list[Any] = []
        self.changed: Any = None
        self.opened: Any = None

    def take_turn(self) -> int:
        self.turn += 1
        return self.turn

    def pages_of(self, loader: Any) -> list[str]:
        return [loader.root.name]

    def recolor(self, color: str) -> None:
        self.events.append(color)

    def show(self, turn: int, app: Any, cfg: Any, pages: Any, changed: Any, opened: Any) -> None:
        self.events.append(("show", turn, app, pages))
        self.changed, self.opened = changed, opened

    def hide(self, turn: int | None = None) -> bool:
        self.events.append("hide" if turn is None else f"hide {turn}")
        return turn is None or turn == self.turn


def test_show_page_boxes_answers_at_once_and_reports_the_open_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.page_boxes import BoxesState, PageState

    server, output, _ = make_server(tmp_path, monkeypatch)
    capabilities = request(server, output, "initialize", {"root": str(tmp_path)})["result"]
    assert capabilities["capabilities"]["pageBoxes"] is True
    shown = ShownPages()
    monkeypatch.setattr(server, "_page_boxes", shown)
    assert request(server, output, "inspect.showPageBoxes")["result"] is None
    assert shown.events == [("show", 1, server.app, [tmp_path.name])]
    shown.changed(BoxesState((PageState("Main", 3, 2),)))
    assert json.loads(output.getvalue().splitlines()[-1]) == {
        "jsonrpc": "2.0",
        "method": "inspect.pageBoxes",
        "params": {"pages": [{"page": "Main", "elements": 3, "onScreen": 2}]},
    }
    color = {"color": "#00AAFF"}
    assert request(server, output, "inspect.colorPageBoxes", color)["result"] is None
    assert request(server, output, "inspect.hidePageBoxes")["result"] is None
    assert request(server, output, "shutdown")["result"] is None
    assert shown.events[1:] == ["#00AAFF", "hide", "hide"]


def test_a_clicked_page_box_brings_the_editor_to_the_front_and_names_the_tree_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    shown = ShownPages()
    monkeypatch.setattr(server, "_page_boxes", shown)
    # The second time another program is in front, so the editor's window cannot be told.
    windows = iter([77, None])
    monkeypatch.setattr(win32, "host_window", lambda process_id: next(windows))
    raised: list[int] = []
    monkeypatch.setattr(win32, "bring_to_foreground", raised.append)
    for _ in range(2):
        params = {"foregroundForProcessId": 4, "tree": "objects", "color": "#00AAFF"}
        assert request(server, output, "inspect.showPageBoxes", params)["result"] is None
    assert shown.events[0] == "#00AAFF"  # before there are any boxes

    def opened(element: Any) -> Any:
        shown.opened("Main.ok", element)
        message = json.loads(output.getvalue().splitlines()[-1])
        assert message["method"] == "inspect.pageBoxOpened"
        return message["params"]

    first = opened(button)
    assert (first["name"], first["node"]["nodeId"]) == ("Main.ok", button.runtime_id)
    # The editor asks for the rows above it next; they have to come from the same tree.
    assert server._spy_tree == "objects"
    assert raised == [77]

    def closed(hwnd: int) -> bool:
        raise OSError("the window closed")

    monkeypatch.setattr(win32, "bring_to_foreground", closed)
    assert "node" in opened(button)

    def gone(element: Any) -> Any:
        raise UIAError("gone", element_gone=True)

    monkeypatch.setattr(server, "_tree_node", gone)
    assert opened(button) == {"name": "Main.ok"}


def test_show_page_boxes_without_an_application_or_readable_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    shown = ShownPages()
    monkeypatch.setattr(server, "_page_boxes", shown)
    monkeypatch.setattr(server, "_app", lambda required=True: None)
    server.handle({"jsonrpc": "2.0", "id": 1, "method": "inspect.showPageBoxes"})
    state, answer = [json.loads(line) for line in output.getvalue().splitlines()][-2:]
    assert state["params"] == {"pages": [], "message": "The app isn't running."}
    assert answer["result"] is None
    monkeypatch.undo()

    def unreadable(loader: Any) -> Any:
        raise OSError("disk")

    monkeypatch.setattr(server, "_page_boxes", shown)
    monkeypatch.setattr(shown, "pages_of", unreadable)
    assert "error" in request(server, output, "inspect.showPageBoxes")
    assert shown.events == ["hide 1", "hide 2"]


def test_hiding_the_page_boxes_overtakes_a_request_that_is_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    shown = ShownPages()
    monkeypatch.setattr(server, "_page_boxes", shown)
    entered, release = threading.Event(), threading.Event()

    def busy(node_id: str, turn: int | None) -> Any:
        entered.set()
        assert release.wait(5)
        return {"boxes": []}

    monkeypatch.setattr(server, "_show_parents", busy)

    def line(request_id: int, method: str, params: dict[str, Any]) -> bytes:
        message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        return json.dumps(message).encode() + b"\n"

    class Input:
        def __iter__(self) -> Any:
            yield line(1, "inspect.showParents", {"nodeId": "first"})
            assert entered.wait(5)
            yield line(2, "inspect.showPageBoxes", {})
            assert shown.turn == 1  # taken on arrival
            yield line(3, "inspect.hidePageBoxes", {})
            assert shown.events == ["hide"]
            release.set()

    assert server.serve(Input()) == 0
    assert [each if isinstance(each, str) else each[:2] for each in shown.events] == [
        "hide",
        ("show", 1),
        "hide",
    ]


def test_element_locate_names_the_tree_row_and_captures_nothing(tmp_path, monkeypatch):
    from wintestkit import object_previews

    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(object_previews, "capture_bound", lambda *args: pytest.fail("captured"))
    monkeypatch.setattr(server, "_flash", lambda *args: pytest.fail("highlighted"))
    params = {"file": "page.py", "qualname": "Main.ok", "tree": "objects"}
    result = request(server, output, "element.locate", params)["result"]
    assert result["status"] == "found"
    assert result["node"]["nodeId"] == button.runtime_id
    assert server._spy_tree == "objects"
    # The row can be opened like any other the tree listed.
    read = request(
        server,
        output,
        "inspect.properties",
        {"nodeId": result["node"]["nodeId"], "includeAncestors": True},
    )["result"]
    assert read["info"]["name"] == "OK"


def test_element_locate_without_a_match_has_no_row(tmp_path, monkeypatch):
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    (tmp_path / "gone.py").write_text(
        "from wintestkit import Page, Element\n"
        "class Gone(Page):\n"
        "    x = Element(['ControlType', 'Name'], ['Button', 'Nope'])\n",
        encoding="utf-8",
    )
    params = {"file": "gone.py", "qualname": "Gone.x"}
    result = request(server, output, "element.locate", params)["result"]
    assert result["status"] == "not_found" and "node" not in result
    assert "error" in request(server, output, "element.locate", {**params, "tree": "other"})
