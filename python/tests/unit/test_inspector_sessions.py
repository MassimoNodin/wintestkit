"""Session registry concurrency, identity and cancellation behavior."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_inspector_client import FACTS, IDENTITY, ScriptedTransport, session

from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector import probe, sessions
from wintestkit.inspector.client import InspectorClient


def test_concurrent_attaches_share_one_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = sessions.SessionRegistry()
    started, release = threading.Event(), threading.Event()
    calls: list[int] = []
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, session())

    def attach(*args: Any) -> InspectorClient:
        calls.append(1)
        started.set()
        assert release.wait(2)
        return client

    monkeypatch.setattr(registry, "_attach_owned", attach)
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    try:
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = [
                executor.submit(
                    registry.attach, IDENTITY, target_hwnd=None, deadline=time.monotonic() + 3
                )
                for _ in range(6)
            ]
            assert started.wait(1)
            time.sleep(0.05)
            release.set()
            assert all(future.result() is client for future in futures)
        assert len(calls) == 1 and registry.get(IDENTITY) is client
        registry.detach("session")
        assert client.session.state == "detached"
    finally:
        release.set()
        registry.close_all()


def test_waiting_caller_deadline_does_not_cancel_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = sessions.SessionRegistry()
    started, release = threading.Event(), threading.Event()
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, session())

    def attach(*args: Any) -> InspectorClient:
        started.set()
        assert release.wait(2)
        return client

    monkeypatch.setattr(registry, "_attach_owned", attach)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            owner = executor.submit(
                registry.attach, IDENTITY, target_hwnd=None, deadline=time.monotonic() + 3
            )
            assert started.wait(1)
            with pytest.raises(InspectorUnavailableError) as error:
                registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 0.05)
            assert error.value.code == "timeout"
            release.set()
            assert owner.result() is client
    finally:
        release.set()
        registry.close_all()


def test_close_all_cancels_inflight_attach(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = sessions.SessionRegistry()
    started = threading.Event()

    def attach(identity: Any, hwnd: Any, deadline: float, entry: Any) -> InspectorClient:
        started.set()
        assert entry.cancel.wait(2)
        sessions._remaining(deadline, entry.cancel)
        raise AssertionError("unreachable")

    monkeypatch.setattr(registry, "_attach_owned", attach)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            registry.attach, IDENTITY, target_hwnd=None, deadline=time.monotonic() + 3
        )
        assert started.wait(1)
        registry.close_all()
        with pytest.raises(InspectorUnavailableError) as error:
            future.result()
    assert error.value.code == "cancelled"


def test_existing_session_revalidates_process_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = sessions.SessionRegistry()
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, session())
    attempts = 0

    def attach(*args: Any) -> InspectorClient:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return client
        raise InspectorUnavailableError("Target process exited", code="processExited")

    monkeypatch.setattr(registry, "_attach_owned", attach)
    monkeypatch.setattr(
        probe,
        "current_identity",
        lambda pid: (_ for _ in ()).throw(
            InspectorUnavailableError("Target process exited", code="processExited")
        ),
    )
    try:
        assert registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1) is client
        with pytest.raises(InspectorUnavailableError) as error:
            registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1)
        assert error.value.code == "processExited"
        assert transport.closed and client.session.state == "exited"
        assert attempts == 2
    finally:
        registry.close_all()


@pytest.mark.parametrize("failure", ["bootstrap", "launcher"])
def test_attach_cleanup_failure_closes_authenticated_client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: str, caplog: pytest.LogCaptureFixture
) -> None:
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, session())
    cleanup: list[str] = []

    def finish(resource: str) -> None:
        cleanup.append(resource)
        if resource == failure:
            raise OSError("cleanup failed")

    payload = SimpleNamespace(
        verify=lambda *args: None,
        inspector_version="1",
        launcher_for=lambda architecture: tmp_path / "launcher.exe",
        agent_for=lambda runtime: tmp_path / "agent.dll",
    )
    settings = SimpleNamespace(
        path=tmp_path / "consumed.json",
        session_id="session",
        pipe_name="pipe",
        token="token",
        cleanup=lambda: finish("bootstrap"),
    )
    monkeypatch.setattr(probe, "identify", lambda pid: FACTS)
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    monkeypatch.setattr(probe, "agent_occupancy", lambda pid, limit: "free")
    monkeypatch.setattr(sessions, "_validate_facts", lambda *args: None)
    staged = SimpleNamespace(
        verify=lambda *args: None,
        inspector_version="1",
        launcher_for=lambda architecture: tmp_path / "staged" / "launcher.exe",
        agent_for=lambda runtime: tmp_path / "staged" / "agent.dll",
    )
    monkeypatch.setattr("wintestkit.inspector.payload.cell_files", lambda *args: set())
    monkeypatch.setattr(sessions, "_stage_payload", lambda original, *args: staged)
    monkeypatch.setattr(sessions, "_payload_path", lambda payload, path: path)
    monkeypatch.setattr(sessions.bootstrap, "create_bootstrap", lambda *args, **kwargs: settings)

    def launch(executable: Path, agent: Path, *args: Any) -> object:
        assert executable == tmp_path / "staged" / "launcher.exe"
        assert agent == tmp_path / "staged" / "agent.dll"
        return object()

    monkeypatch.setattr(sessions.launcher, "launch", launch)
    monkeypatch.setattr(sessions.launcher, "log_size", lambda: None)
    monkeypatch.setattr(sessions.launcher, "close_launcher", lambda process: finish("launcher"))
    monkeypatch.setattr(sessions.WindowsPipe, "connect", lambda *args, **kwargs: transport)
    monkeypatch.setattr(InspectorClient, "authenticate", lambda *args, **kwargs: client)
    registry = sessions.SessionRegistry(payload_loader=lambda: payload)
    try:
        assert registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1) is client
        assert registry.status(IDENTITY).state == "ready"
        assert not transport.closed
        assert cleanup == ["launcher", "bootstrap"]
        assert "cleanup failed" in caplog.text
    finally:
        client.close()
        registry.close_all()


def _attach_without_pipe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, occupancy: Any
) -> tuple[sessions.SessionRegistry, list[object]]:
    """A registry whose attach reaches the injection, but whose agent never opens its pipe."""
    payload = SimpleNamespace(
        verify=lambda *args: None,
        inspector_version="1",
        launcher_for=lambda architecture: tmp_path / "launcher.exe",
        agent_for=lambda runtime: tmp_path / "agent.dll",
    )
    settings = SimpleNamespace(
        path=tmp_path / "consumed.json",
        session_id="session",
        pipe_name="pipe",
        token="token",
        cleanup=lambda: None,
    )
    launched: list[object] = []

    def launch(*args: Any) -> object:
        launched.append(args)
        return SimpleNamespace(poll=lambda: 0)

    def connect(*args: Any, **kwargs: Any) -> Any:
        raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")

    monkeypatch.setattr(probe, "identify", lambda pid: FACTS)
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    monkeypatch.setattr(probe, "agent_occupancy", occupancy)
    monkeypatch.setattr(sessions, "_validate_facts", lambda *args: None)
    monkeypatch.setattr("wintestkit.inspector.payload.cell_files", lambda *args: set())
    monkeypatch.setattr(sessions, "_stage_payload", lambda payload, *args: payload)
    monkeypatch.setattr(sessions, "_payload_path", lambda payload, path: path)
    monkeypatch.setattr(sessions.bootstrap, "create_bootstrap", lambda *args, **kwargs: settings)
    monkeypatch.setattr(sessions.launcher, "launch", launch)
    monkeypatch.setattr(sessions.launcher, "close_launcher", lambda process: None)
    monkeypatch.setattr(sessions.launcher, "policy_failure", lambda *args: None)
    monkeypatch.setattr(sessions.WindowsPipe, "connect", connect)
    return sessions.SessionRegistry(payload_loader=lambda: payload), launched


@pytest.mark.parametrize(
    ("after", "code", "title"),
    [
        ("exclusive", "alreadyAttached", "Another WinTestKit window or test run"),
        ("full", "alreadyAttached", "Too many WinTestKit windows and test runs"),
        ("shared", "agentNotStarted", None),
        ("free", "agentNotStarted", None),
    ],
)
def test_pipe_timeout_reports_agent_without_room(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, after: str, code: str, title: str | None
) -> None:
    """The agent exits without a pipe when it has no room for the session; other agents taking
    sessions alongside this one are no reason for the timeout."""
    checks: list[int] = []

    def occupancy(pid: int, limit: int) -> str:
        checks.append(pid)
        # Room at the pre-attach check; the state under test afterwards.
        return "free" if len(checks) == 1 else after

    registry, launched = _attach_without_pipe(monkeypatch, tmp_path, occupancy)
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1)
        assert error.value.code == code
        assert title is None or error.value.title.startswith(title)
        assert len(checks) == 2 and len(launched) == 1
    finally:
        registry.close_all()


@pytest.mark.parametrize(
    ("occupancy", "title"),
    [
        ("exclusive", "Another WinTestKit window or test run is already inspecting"),
        ("full", "Too many WinTestKit windows and test runs are inspecting"),
    ],
)
def test_attach_stops_before_injecting_when_the_agent_has_no_room(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, occupancy: str, title: str
) -> None:
    registry, launched = _attach_without_pipe(monkeypatch, tmp_path, lambda pid, limit: occupancy)
    try:
        with pytest.raises(InspectorUnavailableError) as error:
            registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 3)
        assert error.value.code == "alreadyAttached"
        assert error.value.title.startswith(title)
        assert not launched
    finally:
        registry.close_all()


def test_attach_joins_an_agent_that_other_processes_are_using(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Sessions of other WinTestKit processes don't stop this one: it injects at once."""
    registry, launched = _attach_without_pipe(monkeypatch, tmp_path, lambda pid, limit: "shared")
    try:
        started = time.monotonic()
        with pytest.raises(InspectorUnavailableError) as error:
            registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1)
        assert error.value.code == "agentNotStarted"  # this fake agent never opens its pipe
        assert len(launched) == 1
        assert time.monotonic() - started < 2
    finally:
        registry.close_all()


@pytest.mark.parametrize("failure", ["processExited", "processReused"])
def test_status_rechecks_identity_after_pipe_closes_before_process_exit(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    registry = sessions.SessionRegistry()
    stale = replace(session(), state="faulted", error="sessionStale")
    entry = sessions._Entry(stale)
    registry._entries[IDENTITY] = entry
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    assert registry.status(IDENTITY).state == "faulted"

    def terminated(pid: int) -> Any:
        if failure == "processExited":
            raise InspectorUnavailableError("Target exited", code=failure)
        return replace(IDENTITY, creation_time_utc="2026-10-29T00:00:01Z")

    monkeypatch.setattr(probe, "current_identity", terminated)
    assert registry.status(IDENTITY).state == "exited"
    assert registry.status(IDENTITY).error == failure
    assert entry.session.state == "exited"


def test_a_failing_identity_probe_does_not_end_a_working_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = sessions.SessionRegistry()
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, session())
    registry._entries[IDENTITY] = sessions._Entry(session(), client=client)

    def denied(pid: int) -> Any:
        raise InspectorUnavailableError("Cannot open target process", code="accessDenied")

    try:
        monkeypatch.setattr(probe, "current_identity", denied)
        assert registry.get(IDENTITY) is client
        assert client.session.state == "ready"

        def exited(pid: int) -> Any:
            raise InspectorUnavailableError("Target exited", code="processExited")

        monkeypatch.setattr(probe, "current_identity", exited)
        assert registry.get(IDENTITY) is None
        assert client.session.state == "exited"
    finally:
        client.close()


def test_loaded_agent_mismatch_compares_image_content(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    expected = tmp_path / "expected" / "agent.dll"
    loaded = tmp_path / "loaded" / "agent.dll"
    expected.parent.mkdir()
    loaded.parent.mkdir()
    expected.write_bytes(b"expected")
    loaded.write_bytes(b"different")
    monkeypatch.setattr(probe, "loaded_modules", lambda pid: (str(loaded),))
    assert sessions._loaded_agent_mismatch(42, expected)
    loaded.write_bytes(b"expected")
    assert not sessions._loaded_agent_mismatch(42, expected)


def test_detach_then_attach_opens_a_new_session_each_time(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = sessions.SessionRegistry()
    clients: list[InspectorClient] = []

    def attach(identity: Any, hwnd: Any, deadline: float, entry: Any, **kwargs: Any) -> Any:
        transport = ScriptedTransport(
            lambda request: {"id": request["id"], "result": {"closed": True}}
        )
        client = InspectorClient(
            transport,
            replace(session(), session_id=f"session-{len(clients)}"),
            on_closed=lambda closed: registry._client_closed(identity, entry, closed),
        )
        clients.append(client)
        return client

    monkeypatch.setattr(registry, "_attach_owned", attach)
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    try:
        first = registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1)
        for round_ in range(1, 4):
            registry.detach(clients[-1].session.session_id)
            # The detached client is gone from the registry; nothing hands out a closed session.
            assert registry.get(IDENTITY) is None
            assert clients[-1].session.state == "detached"
            assert registry.status(IDENTITY).state == "detached"
            client = registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1)
            assert client is clients[-1] and client is not first
            assert client.session.state == "ready"
            assert client.session.session_id == f"session-{round_}"
            assert registry.get(IDENTITY) is client
            assert len(registry._entries) == 1
        assert len(clients) == 4
    finally:
        registry.close_all()


@pytest.mark.parametrize(
    ("exit_code", "reason", "expected"),
    [
        (1, "", "injectionFailed"),
        (1260, "", "blockedByPolicy"),
        (None, "", "injectionStalled"),
        (0, "", "agentNotStarted"),
        (0, "Bootstrap expired.", "bootstrapRejected"),
    ],
)
def test_launcher_outcomes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    exit_code: int | None,
    reason: str,
    expected: str,
) -> None:
    from wintestkit.inspector.bootstrap import Bootstrap

    directory = tmp_path / "session"
    directory.mkdir()
    payload = SimpleNamespace(
        verify=lambda *args: None,
        inspector_version="1",
        launcher_for=lambda architecture: tmp_path / "launcher.exe",
        agent_for=lambda runtime: tmp_path / "agent.dll",
    )
    settings = Bootstrap(
        "session", "pipe", directory / "settings.json", directory, tmp_path, "token"
    )
    if exit_code is None:

        def fail_cleanup() -> None:
            raise OSError("cleanup failure")

        monkeypatch.setattr(settings, "cleanup", fail_cleanup)
    error_file = Path(str(settings.path) + ".error")
    if reason:
        error_file.write_text(reason)
    process = SimpleNamespace(poll=lambda: exit_code, returncode=exit_code)
    monkeypatch.setattr(probe, "identify", lambda pid: FACTS)
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    monkeypatch.setattr(probe, "agent_occupancy", lambda pid, limit: "free")
    monkeypatch.setattr(sessions, "_loaded_agent_mismatch", lambda *args: False)
    monkeypatch.setattr(sessions, "_validate_facts", lambda *args: None)
    monkeypatch.setattr("wintestkit.inspector.payload.cell_files", lambda *args: set())
    monkeypatch.setattr(sessions, "_stage_payload", lambda payload, *args: payload)
    monkeypatch.setattr(sessions, "_payload_path", lambda payload, path: path)
    monkeypatch.setattr(sessions.bootstrap, "create_bootstrap", lambda *args, **kwargs: settings)
    monkeypatch.setattr(sessions.bootstrap, "_no_reparse", lambda *args: None)
    monkeypatch.setattr(sessions.launcher, "launch", lambda *args: process)
    monkeypatch.setattr(sessions.launcher, "close_launcher", lambda process: None)

    def connect(*args: Any, **kwargs: Any) -> Any:
        kwargs["check"]()
        raise InspectorUnavailableError("deadline", code="timeout")

    monkeypatch.setattr(sessions.WindowsPipe, "connect", connect)
    start = time.monotonic()
    with pytest.raises(InspectorUnavailableError) as error:
        sessions.SessionRegistry(payload_loader=lambda: payload).attach(
            IDENTITY, target_hwnd=None, deadline=start + 5
        )
    assert error.value.code == expected
    if reason:
        assert error.value.details["technical"] == reason
        assert reason not in str(error.value)
    assert not error_file.exists()
    if exit_code == 1:
        assert time.monotonic() - start < 1


def test_launcher_log_tail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from wintestkit.inspector.launcher import log_tail

    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert log_tail() == ""
    (tmp_path / "Snoop").mkdir()
    log = tmp_path / "Snoop" / "SnoopLog.txt"
    log.write_text("old\n" + "x" * 70000 + "\nlast line\n\n")
    assert log_tail() == "last line"
    log.write_text("y" * 400)
    assert log_tail() == "y" * 300


def test_named_mutex_serializes_processes_and_cancels() -> None:
    from wintestkit.inspector.mutex import named_mutex

    name = "Local\\WinTestKit.Test." + uuid.uuid4().hex
    code = (
        "import sys, threading; from wintestkit.inspector.mutex import named_mutex; "
        "m = named_mutex(sys.argv[1], threading.Event(), 'timeout'); m.__enter__(); "
        "print('ready', flush=True); sys.stdin.readline(); m.__exit__(None, None, None)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        assert child.stdout is not None and child.stdout.readline().strip() == "ready"
        cancel = threading.Event()
        timer = threading.Timer(0.15, cancel.set)
        timer.start()
        with (
            pytest.raises(InspectorUnavailableError) as error,
            named_mutex(name, cancel, "timeout"),
        ):
            pytest.fail("mutex was not serialized")
        timer.join()
        assert error.value.code == "cancelled"
        assert child.stdin is not None
        child.stdin.write("\n")
        child.stdin.flush()
        assert child.wait(timeout=5) == 0
        with named_mutex(name, threading.Event(), "timeout"):
            pass
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_attach_lock_wait_extends_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import contextmanager

    @contextmanager
    def slow_lock(*args):
        time.sleep(0.1)
        yield

    registry = sessions.SessionRegistry()
    observed = []
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}}),
        session(),
    )
    monkeypatch.setattr(sessions, "named_mutex", slow_lock)
    monkeypatch.setattr(
        registry,
        "_attach_owned",
        lambda identity, hwnd, deadline, entry: observed.append(deadline) or client,
    )
    deadline = time.monotonic() + 1
    try:
        registry.attach(IDENTITY, target_hwnd=None, deadline=deadline)
        assert observed[0] >= deadline + 0.09
    finally:
        registry.close_all()


def test_waiter_in_the_same_process_follows_the_owners_deadline_shift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = sessions.SessionRegistry()
    client = InspectorClient(
        ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}}),
        session(),
    )
    owner_started = threading.Event()

    def slow_owner(identity, hwnd, deadline, entry):
        # Staging the payload took longer than the waiter's own budget.
        entry.deadline_shift += 5.0
        owner_started.set()
        time.sleep(0.4)
        return client

    monkeypatch.setattr(registry, "_attach_owned", slow_owner)
    try:
        with ThreadPoolExecutor(1) as pool:
            owner = pool.submit(
                registry.attach, IDENTITY, target_hwnd=None, deadline=time.monotonic() + 5
            )
            assert owner_started.wait(5)
            waited = registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 0.1)
            assert waited is client and owner.result() is client
    finally:
        registry.close_all()


def test_check_loaded_agent_hash_and_fallback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    agent = tmp_path / "expected.dll"
    agent.write_bytes(b"expected")
    digest = sessions._agent_hash(agent)
    hello = SimpleNamespace(agent_sha256=digest, agent_path="loaded.dll")
    sessions._check_loaded_agent(hello, 42, agent)
    hello.agent_sha256 = "0" * 64
    with pytest.raises(InspectorUnavailableError) as exc:
        sessions._check_loaded_agent(hello, 42, agent)
    assert exc.value.code == "agentVersionMismatch"
    technical = exc.value.details["technical"]
    assert "loaded.dll" in technical and str(agent) in technical
    assert "loaded.dll" not in str(exc.value) and str(agent) not in str(exc.value)
    calls = []
    monkeypatch.setattr(
        sessions, "_loaded_agent_mismatch", lambda pid, path: calls.append((pid, path)) or False
    )
    hello.agent_sha256 = None
    sessions._check_loaded_agent(hello, 42, agent)
    assert calls == [(42, agent)]


def test_expected_agent_hash_is_cached(tmp_path: Path) -> None:
    agent = tmp_path / "cached.dll"
    agent.write_bytes(b"first")
    first = sessions._agent_hash(agent)
    agent.write_bytes(b"second")
    assert sessions._agent_hash(agent) != first
    assert sessions._agent_hash(agent) == hashlib.sha256(b"second").hexdigest()


def test_oserror_attach_preserves_technical_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = sessions.SessionRegistry()

    def fail(*args: Any) -> Any:
        raise OSError("specific failure")

    monkeypatch.setattr(registry, "_attach_owned", fail)
    with pytest.raises(InspectorUnavailableError) as error:
        registry.attach(IDENTITY, target_hwnd=None, deadline=time.monotonic() + 1)
    assert error.value.code == "attachFailed"
    assert "OSError: specific failure" in error.value.details["technical"]


@pytest.mark.parametrize(
    "initial_size,duration,success", [(0, 12, True), (None, 12, False), (0, 72, False)]
)
def test_slow_injector_start_budget(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    initial_size: int | None,
    duration: int,
    success: bool,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(sessions.time, "monotonic", lambda: clock[0])
    payload = SimpleNamespace(
        verify=lambda *args: None,
        inspector_version="1",
        launcher_for=lambda architecture: tmp_path / "launcher.exe",
        agent_for=lambda runtime: tmp_path / "agent.dll",
    )
    settings = SimpleNamespace(
        path=tmp_path / "consumed.json",
        session_id="session",
        pipe_name="pipe",
        token="token",
        cleanup=lambda: None,
    )
    process = SimpleNamespace(poll=lambda: None)
    transport = ScriptedTransport(lambda request: {"id": request["id"], "result": {"closed": True}})
    client = InspectorClient(transport, session())
    monkeypatch.setattr(probe, "identify", lambda pid: FACTS)
    monkeypatch.setattr(probe, "current_identity", lambda pid: IDENTITY)
    monkeypatch.setattr(probe, "agent_occupancy", lambda pid, limit: "free")
    monkeypatch.setattr(sessions, "_loaded_agent_mismatch", lambda *args: False)
    monkeypatch.setattr(sessions, "_validate_facts", lambda *args: None)
    monkeypatch.setattr("wintestkit.inspector.payload.cell_files", lambda *args: set())
    monkeypatch.setattr(sessions, "_stage_payload", lambda payload, *args: payload)
    monkeypatch.setattr(sessions, "_payload_path", lambda payload, path: path)
    monkeypatch.setattr(sessions.bootstrap, "create_bootstrap", lambda *args, **kwargs: settings)
    monkeypatch.setattr(sessions.launcher, "launch", lambda *args: process)
    monkeypatch.setattr(sessions.launcher, "close_launcher", lambda process: None)
    monkeypatch.setattr(sessions.launcher, "policy_failure", lambda *args: None)
    monkeypatch.setattr(
        sessions.launcher, "log_size", lambda: initial_size if clock[0] < 100 + duration else 1
    )

    def connect(*args: Any, **kwargs: Any) -> Any:
        for _ in range(duration):
            clock[0] += 1
            kwargs["check"]()
        return transport

    monkeypatch.setattr(sessions.WindowsPipe, "connect", connect)
    monkeypatch.setattr(InspectorClient, "authenticate", lambda *args, **kwargs: client)
    registry = sessions.SessionRegistry(payload_loader=lambda: payload)
    entry = sessions._Entry(session())
    try:
        if success:
            assert registry._attach_owned(IDENTITY, None, 110, entry) is client
            assert entry.deadline_shift == 12
        else:
            with pytest.raises(InspectorUnavailableError) as error:
                registry._attach_owned(IDENTITY, None, 110, entry)
            assert error.value.code == "injectionStalled"
            assert entry.deadline_shift == (0 if initial_size is None else 60)
    finally:
        client.close()
