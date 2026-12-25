from dataclasses import replace
from types import SimpleNamespace

import pytest

from wintestkit import doctor
from wintestkit.app import App
from wintestkit.config import AppConfig, load_config
from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector import probe, sessions
from wintestkit.inspector.hints import inspector_error_hint
from wintestkit.inspector.messages import inspector_message
from wintestkit.uia import win32


@pytest.fixture
def setup_agent(tmp_path, monkeypatch):
    cfg = replace(load_config(tmp_path), app=AppConfig(path=tmp_path / "app.exe"))
    cfg = replace(cfg, inspector=replace(cfg.inspector, enabled=True))
    monkeypatch.setattr(doctor, "_app_pids", lambda cfg: ("app.exe", [123]))
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: False)
    facts = SimpleNamespace(
        wpf_loaded=True,
        winforms_loaded=False,
        identity=SimpleNamespace(pid=123),
        runtime="net10",
        architecture="x64",
    )
    monkeypatch.setattr(probe, "identify", lambda pid: facts)
    state = SimpleNamespace(agent_version="1.2", architecture="x64", features=("query", "state"))
    registry = SimpleNamespace(
        attach=lambda *args, **kwargs: SimpleNamespace(session=state), close_all=lambda: None
    )
    monkeypatch.setattr(sessions, "SessionRegistry", lambda **kwargs: registry)
    return cfg, facts, registry


def test_not_running(setup_agent, monkeypatch):
    cfg, _, _ = setup_agent
    monkeypatch.setattr(doctor, "_app_pids", lambda cfg: ("app.exe", []))
    check = doctor._check_wpf_agent(cfg)
    assert check.status == "skip" and "--agent" in check.hint


def test_non_wpf(setup_agent):
    cfg, facts, _ = setup_agent
    facts.wpf_loaded = False
    assert "not a WPF or WinForms application" in doctor._check_wpf_agent(cfg).detail


def test_ok_and_closed(setup_agent):
    cfg, _, registry = setup_agent
    closed = []
    registry.close_all = lambda: closed.append(True)
    check = doctor._check_wpf_agent(cfg)
    assert check.status == "ok"
    assert check.detail == "The inspector works with app (.NET, 64-bit)."
    assert check.details["version"] == "1.2"
    assert check.details["tfm"] == "net10.0-windows"
    assert check.details["features"] == ["query", "state"]
    assert closed == [True]


@pytest.mark.parametrize(
    "code,hint",
    [
        ("blockedByPolicy", "IT team"),
        ("unsupportedTarget", "64-bit Python"),
        ("agentVersionMismatch", "start it again"),
        ("payloadMismatch", "pip install --force-reinstall"),
        ("attachFailed", "Try again"),
    ],
)
def test_errors_close(setup_agent, code, hint):
    cfg, _, registry = setup_agent
    closed = []

    def fail(*args, **kwargs):
        raise InspectorUnavailableError("failure", code=code)

    registry.attach = fail
    registry.close_all = lambda: closed.append(True)
    check = doctor._check_wpf_agent(cfg)
    assert check.status == ("warn" if code == "agentVersionMismatch" else "fail")
    title, step, actions = inspector_message(code, "app")
    assert check.detail == title and hint in check.hint
    assert check.hint == step
    assert code not in check.detail and "failure" not in check.detail
    assert check.code == code and check.actions == actions
    assert check.details["technical"] == "failure"
    assert check.to_dict()["actions"] == actions
    assert closed == [True]


def test_config_skips(setup_agent):
    cfg, _, _ = setup_agent
    assert doctor._check_wpf_agent(replace(cfg, backend="uia")).detail == "backend is uia"
    assert (
        "disabled"
        in doctor._check_wpf_agent(
            replace(cfg, inspector=replace(cfg.inspector, enabled=False))
        ).detail
    )


def test_existing_agent_is_ok_without_detaching(setup_agent):
    cfg, _, registry = setup_agent
    closed = []

    def fail(*args, **kwargs):
        raise InspectorUnavailableError("An inspector is already attached", code="alreadyAttached")

    registry.attach = fail
    registry.close_all = lambda: closed.append(True)
    check = doctor._check_wpf_agent(cfg, launch=True)
    assert check.status == "ok"
    assert check.detail == "The inspector is already connected to app."
    assert check.details["runtime"] == "net10" and check.details["architecture"] == "x64"
    assert closed == [True]  # Only the empty diagnostic registry is closed.


def test_already_attached_hint():
    hint = inspector_error_hint("alreadyAttached")
    assert hint == ("Close the other one, or restart the application so both can inspect it.")


def test_expired_page_hint_does_not_blame_the_payload():
    hint = inspector_error_hint("invalidPageToken")
    assert hint == "Load it again."
    assert "payload" not in hint


def test_quick_never_attaches(setup_agent, monkeypatch):
    cfg, _, _ = setup_agent
    monkeypatch.setattr(doctor, "_check_wpf_agent", lambda *args, **kwargs: pytest.fail("attached"))
    assert "wpf_agent" not in [check.id for check in doctor.run_checks(cfg, quick=True, agent=True)]


def test_launch_owned_and_close(setup_agent, monkeypatch):
    cfg, _, _ = setup_agent
    monkeypatch.setattr(doctor, "_app_pids", lambda cfg: ("app.exe", []))
    events = []
    process = SimpleNamespace(
        poll=lambda: None,
        terminate=lambda: events.append("terminate"),
        wait=lambda **kwargs: events.append("wait"),
    )
    app = SimpleNamespace(pids=[123], _popen=process)

    def launch(*args, **kwargs):
        assert kwargs["owned_only"] is True
        events.append("launch")
        return app

    monkeypatch.setattr(App, "launch", launch)
    monkeypatch.setattr(win32, "top_level_windows", lambda pids: [1])
    assert doctor._check_wpf_agent(cfg, launch=True).status == "ok"
    assert events == ["launch", "terminate", "wait"]


def test_launch_failure(setup_agent, monkeypatch):
    cfg, _, _ = setup_agent
    monkeypatch.setattr(doctor, "_app_pids", lambda cfg: ("app.exe", []))

    def fail(*args, **kwargs):
        raise RuntimeError("did not show a window")

    monkeypatch.setattr(App, "launch", fail)
    check = doctor._check_wpf_agent(cfg, launch=True)
    assert check.status == "fail" and "inspector check" in check.detail


def test_launched_app_already_attached_fails(setup_agent, monkeypatch):
    cfg, _, registry = setup_agent
    monkeypatch.setattr(doctor, "_app_pids", lambda cfg: ("app.exe", []))
    process = SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda **kwargs: None)
    monkeypatch.setattr(
        App, "launch", lambda *args, **kwargs: SimpleNamespace(pids=[123], _popen=process)
    )
    monkeypatch.setattr(win32, "top_level_windows", lambda pids: [1])

    def fail(*args, **kwargs):
        raise InspectorUnavailableError("An inspector is already attached", code="alreadyAttached")

    registry.attach = fail
    check = doctor._check_wpf_agent(cfg, launch=True)
    assert check.status == "fail" and "alreadyAttached" not in check.detail
    assert check.code == "alreadyAttached"
    assert check.next_step == inspector_error_hint("alreadyAttached", app="app")
    assert check.hint == check.next_step


@pytest.mark.parametrize("code", ["timeout", "injectionStalled"])
def test_attach_timeout_is_retryable(setup_agent, code):
    cfg, _, registry = setup_agent

    def fail(*args, **kwargs):
        raise InspectorUnavailableError("failure", code=code)

    registry.attach = fail
    check = doctor._check_wpf_agent(cfg)
    assert check.status == "warn"
    title, step, actions = inspector_message(code, "app")
    assert check.detail == title
    assert check.hint == step
    assert check.code == code and check.actions == actions and "retry" in actions
    assert "again" in check.hint and code not in check.detail


def test_loaded_agent_report(setup_agent, monkeypatch, tmp_path):
    from wintestkit.inspector import payload

    cfg, _, _ = setup_agent
    expected = tmp_path / "agent.dll"
    expected.write_bytes(b"agent")
    monkeypatch.setattr(
        payload, "load_payload", lambda: SimpleNamespace(agent_for=lambda runtime: expected)
    )
    monkeypatch.setattr(sessions, "_loaded_agent_path", lambda pid, agent: expected)
    check = doctor._check_wpf_agent(cfg)
    assert check.details["loaded_agent"]["path"] == str(expected)
    assert check.to_dict()["loaded_agent"] == {"path": str(expected), "hash_matches_payload": True}


@pytest.mark.parametrize("same", [True, False])
def test_loaded_agent_uses_hello_hash(setup_agent, monkeypatch, tmp_path, same):
    import hashlib

    from wintestkit.inspector import payload

    cfg, _, registry = setup_agent
    expected = tmp_path / "agent.dll"
    expected.write_bytes(b"agent")
    monkeypatch.setattr(
        payload, "load_payload", lambda: SimpleNamespace(agent_for=lambda _: expected)
    )
    monkeypatch.setattr(
        sessions, "_loaded_agent_path", lambda *args: pytest.fail("unexpected lookup")
    )
    original = registry.attach
    hello = SimpleNamespace(
        agent_path="C:/loaded/agent.dll",
        agent_sha256=hashlib.sha256(b"agent" if same else b"old").hexdigest(),
    )

    def attach(*args, **kwargs):
        client = original(*args, **kwargs)
        client.hello = hello
        return client

    registry.attach = attach
    assert doctor._check_wpf_agent(cfg).loaded_agent == {
        "path": hello.agent_path,
        "hash_matches_payload": same,
    }


def test_mismatch_reports_warning_and_loaded_path(setup_agent):
    cfg, _, registry = setup_agent

    def attach(*args, **kwargs):
        error = InspectorUnavailableError("different build", code="agentVersionMismatch")
        error.details["loadedAgentPath"] = "C:/loaded/agent.dll"
        raise error

    registry.attach = attach
    check = doctor._check_wpf_agent(cfg)
    assert check.status == "warn"
    assert check.loaded_agent == {"path": "C:/loaded/agent.dll", "hash_matches_payload": False}
