"""Input-free live attachment failure checks through JSON-RPC."""

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from live_dotnet import live_dotnet_root

from wintestkit import object_previews, runtime
from wintestkit.config import load_config
from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector.hints import inspector_error_hint
from wintestkit.inspector.probe import (
    MAX_SESSIONS_PER_PROCESS,
    agent_occupancy,
    agent_sessions,
    identify,
)
from wintestkit.inspector.sessions import SessionRegistry
from wintestkit.server import Server
from wintestkit.targets import ModuleLoader

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "wpf-inspector/tests/Fixtures/WpfFixture/bin/cells/net10.0-windows-x64"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.name != "nt" or os.environ.get("WTK_INSPECTOR_REAL") != "1",
        reason="requires explicitly enabled owned Windows fixture",
    ),
]


@pytest.fixture
def target(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.syspath_prepend(str(ROOT / "inspector-payload/src"))
    env = os.environ.copy()
    env["DOTNET_ROOT_X64"] = live_dotnet_root()
    env["DOTNET_MULTILEVEL_LOOKUP"] = "0"
    process = subprocess.Popen(
        [str(FIXTURE / "WinTestKit.Fixture.exe")],
        cwd=FIXTURE,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            assert process.poll() is None
            try:
                facts = identify(process.pid)
                from wintestkit.uia import win32

                if (
                    facts.wpf_loaded
                    and facts.runtime == "net10"
                    and win32.top_level_windows({process.pid})
                ):
                    break
            except (OSError, InspectorUnavailableError):
                pass
            assert time.monotonic() < deadline
            time.sleep(0.1)
        yield facts.identity
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)
        runtime.reset()


def rpc_attach(tmp_path: Path, identity: Any, enabled: bool) -> dict[str, Any]:
    """The JSON-RPC response to ``inspect.managed.attach``: its ``result`` or ``error``."""
    output = io.BytesIO()
    server = Server(output)
    server.cfg = load_config(tmp_path, {"inspector.enabled": enabled})
    server.loader = ModuleLoader(server.cfg)
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "inspect.managed.attach",
            "params": {"process": identity.to_json()},
        }
    )
    return json.loads(output.getvalue())


def test_disabled(tmp_path: Path, target: Any) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit.inspector]\nenabled = false\n", encoding="utf-8"
    )
    output = io.BytesIO()
    server = Server(output)
    server.cfg = load_config(tmp_path)
    server.loader = ModuleLoader(server.cfg)
    server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "inspect.managed.attach",
            "params": {"process": target.to_json()},
        }
    )
    error = json.loads(output.getvalue())["error"]
    assert error["data"]["code"] == "inspectorDisabled"
    assert error["data"]["hint"] == inspector_error_hint("inspectorDisabled")


def test_second_session_shares_the_application(tmp_path: Path, target: Any) -> None:
    registry = SessionRegistry()
    try:
        first = registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        response = rpc_attach(tmp_path, target, True)
        assert "result" in response, response
        assert response["result"]["state"] == "ready"
        assert response["result"]["sessionId"] != first.session.session_id
        assert first.roots(deadline=time.monotonic() + 2).items
    finally:
        registry.close_all()


def test_session_limit(target: Any) -> None:
    limit = 4
    registries = [SessionRegistry(max_connections=limit) for _ in range(limit + 1)]
    try:
        assert agent_sessions(target.pid) == (0, 0)
        for running, registry in enumerate(registries[:-1], start=1):
            registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
            assert agent_sessions(target.pid) == (running, MAX_SESSIONS_PER_PROCESS)
        extra = registries[-1]
        with pytest.raises(InspectorUnavailableError) as error:
            extra.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert error.value.code == "alreadyAttached"
        assert error.value.title.startswith("Too many WinTestKit windows and test runs")
        # A higher limit lets another in at once: the running agent has room for it.
        raised = SessionRegistry(max_connections=limit + 1)
        registries.append(raised)
        raised.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert agent_sessions(target.pid) == (limit + 1, MAX_SESSIONS_PER_PROCESS)
        # Ending two sessions makes room under the lower one.
        raised.close_all()
        registries[0].close_all()
        until = time.monotonic() + 3
        while agent_occupancy(target.pid, limit) == "full" and time.monotonic() < until:
            time.sleep(0.05)
        client = extra.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert client.roots(deadline=time.monotonic() + 2).items
    finally:
        for registry in registries:
            registry.close_all()


def test_new_registry_after_close(target: Any) -> None:
    first = SessionRegistry()
    second = SessionRegistry()
    try:
        first.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        first.close_all()
        client = second.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert client.session.state == "ready"
    finally:
        first.close_all()
        second.close_all()


def test_same_registry_reuses_session(target: Any) -> None:
    registry = SessionRegistry()
    try:
        tree = registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        properties = registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert properties is tree
    finally:
        registry.close_all()


def test_controller_exit_allows_new_registry(target: Any) -> None:
    code = (
        "import sys,time; "
        "from wintestkit.inspector.probe import current_identity; "
        "from wintestkit.inspector.sessions import SessionRegistry; "
        "r=SessionRegistry(); "
        "r.attach(current_identity(int(sys.argv[1])), target_hwnd=None, "
        "deadline=time.monotonic()+10); "
        "print('ready', flush=True); time.sleep(60)"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "inspector-payload/src")
    controller = subprocess.Popen(
        [sys.executable, "-c", code, str(target.pid)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    registry = SessionRegistry()
    try:
        assert controller.stdout is not None
        assert controller.stdout.readline().strip() == "ready"
        controller.terminate()
        controller.wait(timeout=5)
        client = registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert client.session.state == "ready"
    finally:
        if controller.poll() is None:
            controller.terminate()
        controller.wait(timeout=5)
        registry.close_all()


def _rpc(server: Server, output: io.BytesIO, method: str, params: dict[str, Any]) -> dict[str, Any]:
    output.seek(0)
    output.truncate()
    server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    return json.loads(output.getvalue())


def _live_server(target: Any) -> tuple[Server, io.BytesIO]:
    from wintestkit.app import App

    output = io.BytesIO()
    server = Server(output)
    root = ROOT / "examples/wpf-fixture-tests"
    server.cfg = load_config(root, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    server.loader = ModuleLoader(server.cfg)
    server.app = App.attach(pid=target.pid)
    return server, output


def _result(server: Server, output: io.BytesIO, method: str, params: dict[str, Any]) -> Any:
    response = _rpc(server, output, method, params)
    assert "result" in response, response
    return response["result"]


def _check(server: Server, output: io.BytesIO) -> dict[str, Any]:
    return _result(
        server, output, "element.check", {"file": "pages.py", "qualname": "FixturePage.content"}
    )


@pytest.mark.parametrize("tree_first", [True, False])
def test_tree_properties_and_check_reuse(target: Any, tree_first: bool) -> None:
    from wintestkit.uia import com
    from wintestkit.uia.constants import TreeScope

    server, output = _live_server(target)
    assert server.app is not None
    window = server.app.main_window()
    root = server._register(window)
    server._mark_roots([root])
    window_id = root["nodeId"]
    identity = _result(server, output, "inspect.managed.identify", {"nodeId": window_id})["process"]
    fixture = window.find_first(
        TreeScope.Descendants, com.create_condition(automation_id="FixtureControl")
    )
    assert fixture is not None
    fixture_id = server._register(fixture)["nodeId"]
    if not tree_first:
        _result(server, output, "inspect.managed.identify", {"nodeId": fixture_id})
    session = _result(server, output, "inspect.managed.attach", {"process": identity})
    assert session["state"] == "ready"
    session_id = session["sessionId"]

    def members_for(node_id: str) -> None:
        mapping = _result(
            server, output, "inspect.managed.resolve", {"sessionId": session_id, "nodeId": node_id}
        )
        assert mapping["status"] == "exact"
        ref = mapping["object"]
        members = _result(
            server,
            output,
            "inspect.managed.members",
            {**{k: ref[k] for k in ("sessionId", "objectId", "generation")}, "pageSize": 200},
        )
        assert members["items"]

    if not tree_first:
        members_for(fixture_id)
    children = _result(
        server, output, "inspect.children", {"nodeId": window_id, "tree": "visual", "pageSize": 200}
    )
    assert children["nodes"]
    content_id = children["nodes"][0]["nodeId"]
    facts = _result(server, output, "inspect.managed.identify", {"nodeId": content_id})
    assert facts["process"] == identity
    status = _result(server, output, "inspect.managed.status", {"process": identity})
    assert status["sessionId"] == session_id
    members_for(content_id)
    assert (
        _result(server, output, "inspect.managed.attach", {"process": identity})["sessionId"]
        == session_id
    )
    assert _check(server, output)["status"] == "found"


def test_fresh_check_attaches(target: Any) -> None:
    server, output = _live_server(target)
    assert _check(server, output)["status"] == "found"


def test_check_works_beside_another_session(target: Any) -> None:
    registry = SessionRegistry()
    try:
        other = registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        server, output = _live_server(target)
        assert _check(server, output)["status"] == "found"
        assert other.roots(deadline=time.monotonic() + 2).items
    finally:
        registry.close_all()


def test_different_loaded_build_reports_restart(
    tmp_path: Path, target: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace

    from wintestkit import doctor

    external_python = os.environ.get("WTK_PYPI_PYTHON")
    if not external_python:
        pytest.skip("requires a separately installed release payload")
    code = (
        "import sys,time; from wintestkit.inspector.probe import identify; "
        "from wintestkit.inspector.sessions import SessionRegistry; "
        "r=SessionRegistry(); c=r.attach(identify(int(sys.argv[1])).identity, "
        "target_hwnd=None, deadline=time.monotonic()+10); c.close()"
    )
    subprocess.run([external_python, "-c", code, str(target.pid)], check=True, timeout=20)
    registry = SessionRegistry()
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            registry.attach(target, target_hwnd=None, deadline=time.monotonic() + 10)
        assert error.value.code == "agentVersionMismatch"
    finally:
        registry.close_all()
    cfg = load_config(tmp_path, {"backend": "auto", "inspector.enabled": True})
    cfg = replace(cfg, inspector=replace(cfg.inspector, attach_timeout=10))
    monkeypatch.setattr(doctor, "_app_pids", lambda cfg: ("fixture", [target.pid]))
    check = doctor._check_wpf_agent(cfg)
    assert check.status == "fail"
    assert "agentVersionMismatch" in check.detail


def test_peerless_panel_saves_preview(tmp_path: Path, target: Any) -> None:
    import hashlib
    import shutil

    from wintestkit.app import App
    from wintestkit.uia import win32

    shutil.copy(ROOT / "examples/wpf-fixture-tests/pages.py", tmp_path / "pages.py")
    output = io.BytesIO()
    server = Server(output)
    server.cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    server.loader = ModuleLoader(server.cfg)
    server.app = App.attach(pid=target.pid)
    hwnd = win32.top_level_windows({target.pid})[0]
    import ctypes

    ctypes.windll.user32.ShowWindow(hwnd, 9)
    ctypes.windll.user32.SetForegroundWindow(hwnd)
    result = _check(server, output)
    assert result["status"] == "found", result
    panel_rect = result["element"]["rect"]
    key = hashlib.sha256(b"pages.py::FixturePage.content").hexdigest()
    manifest = tmp_path / "object-previews" / key / "manifest.json"
    status = manifest.parent / "status.json"
    assert manifest.exists(), status.read_text() if status.exists() else "no status"
    from PIL import Image

    data = json.loads(manifest.read_text(encoding="utf-8"))
    with Image.open(manifest.parent / data["crop"]) as crop:
        assert crop.size == (data["width"], data["height"])
        assert crop.size == (panel_rect["width"], panel_rect["height"])
        assert crop.width > 0 and crop.height > 0


def _saved_manifest(root: Path, definition_id: str) -> tuple[dict[str, Any], Path]:
    import hashlib

    directory = root / "object-previews" / hashlib.sha256(definition_id.encode()).hexdigest()
    manifest = directory / "manifest.json"
    status = directory / "status.json"
    assert manifest.exists(), status.read_text() if status.exists() else "no status"
    return json.loads(manifest.read_text(encoding="utf-8")), directory


def test_window_and_collection_save_previews(
    tmp_path: Path, target: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ctypes
    import shutil

    from PIL import Image

    from wintestkit.app import App
    from wintestkit.uia import win32

    pages = (ROOT / "examples/wpf-fixture-tests/pages.py").read_text(encoding="utf-8")
    pages = pages.replace("import Button, Element,", "import Button, Element, Elements,")
    pages += (
        "\n"
        "\n"
        "class ButtonsPage(Page):\n"
        "    window = Window('ClrFullClassName', \"WinTestKit.Fixture.MainWindow\")\n"
        "    buttons = Elements('ClrInstanceOf', \"System.Windows.Controls.Button\")\n"
    )
    (tmp_path / "pages.py").write_text(pages, encoding="utf-8")
    shutil.rmtree(tmp_path / "object-previews", ignore_errors=True)
    output = io.BytesIO()
    server = Server(output)
    server.cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    server.loader = ModuleLoader(server.cfg)
    server.app = App.attach(pid=target.pid)
    hwnd = win32.top_level_windows({target.pid})[0]
    ctypes.windll.user32.ShowWindow(hwnd, 9)
    ctypes.windll.user32.SetForegroundWindow(hwnd)

    window = _result(
        server, output, "element.check", {"file": "pages.py", "qualname": "FixturePage.window"}
    )
    assert window["status"] == "found", window
    data, directory = _saved_manifest(tmp_path, "pages.py::FixturePage.window")
    assert "matchCount" not in data
    with (
        Image.open(directory / data["crop"]) as crop,
        Image.open(directory / data["window"]) as full,
    ):
        assert crop.size == full.size == (data["width"], data["height"])
        assert crop.convert("RGB").tobytes() == full.convert("RGB").tobytes()  # no outline

    collection = _result(
        server,
        output,
        "element.check",
        {"file": "pages.py", "qualname": "ButtonsPage.buttons"},
    )
    assert collection["status"] == "found", collection
    data, directory = _saved_manifest(tmp_path, "pages.py::ButtonsPage.buttons")
    assert data["matchCount"] >= 1
    with (
        Image.open(directory / data["crop"]) as crop,
        Image.open(directory / data["window"]) as full,
    ):
        assert crop.size == (data["width"], data["height"])
        assert full.width >= crop.width and full.height >= crop.height

    # An element keeps its window context even when the UI Automation scan alone could not
    # clear the window: the inspector password query over the window is what clears it.
    monkeypatch.setattr(object_previews, "_WINDOW_SCAN_NODES", 1)
    for qualname in ("FixturePage.fixture_control", "FixturePage.content"):
        element = _result(
            server, output, "element.check", {"file": "pages.py", "qualname": qualname}
        )
        assert element["status"] == "found", element
        data, directory = _saved_manifest(tmp_path, f"pages.py::{qualname}")
        assert not (directory / "status.json").exists(), qualname
        with (
            Image.open(directory / data["crop"]) as crop,
            Image.open(directory / data["window"]) as full,
        ):
            assert crop.size == (data["width"], data["height"])
            assert full.width >= crop.width and full.height > crop.height, qualname
