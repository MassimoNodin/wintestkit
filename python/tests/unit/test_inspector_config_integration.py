"""S7 configuration layering and runtime attachment policy."""

import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from technical_support import raises_technical

from wintestkit import runtime
from wintestkit.config import load_config
from wintestkit.errors import ConfigError, InspectorUnavailableError
from wintestkit.inspector import probe, sessions
from wintestkit.inspector.models import ProcessIdentity

IDENTITY = ProcessIdentity(42, "2026-01-01T00:00:00Z")


def _identity(pid: int) -> ProcessIdentity:
    return IDENTITY


def _unexpected_probe(pid: int) -> Any:
    pytest.fail("unexpected probe")


def _unexpected_registry(**kwargs: Any) -> Any:
    pytest.fail("unexpected registry")


@pytest.fixture(autouse=True)
def reset_runtime() -> Any:
    runtime.reset()
    yield
    runtime.reset()


def test_configuration_layers_union_names_and_ignore_inspector_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.wintestkit.inspector]\nenabled = true\nattach = "manual"\n'
        'request_timeout = 1.5\nredact_names = ["account", "private"]\n',
        encoding="utf-8",
    )
    (tmp_path / "wintestkit.yaml").write_text(
        "inspector:\n  attach: on-demand\n  redact_names: [private, pin]\n", encoding="utf-8"
    )
    (tmp_path / "wintestkit.local.toml").write_text(
        '[tool.wintestkit.inspector]\nattach_timeout = 3\nredact_names = ["local"]\n',
        encoding="utf-8",
    )
    (tmp_path / "wintestkit.local.yaml").write_text(
        "inspector:\n  request_timeout: 0.5\n  redact_names: []\n", encoding="utf-8"
    )
    monkeypatch.setenv("WTK_INSPECTOR_ENABLED", "false")
    cfg = load_config(tmp_path, {"inspector.attach": "manual", "inspector.redact_names": ["cli"]})
    assert cfg.inspector.enabled and cfg.inspector.attach == "manual"
    assert cfg.inspector.attach_timeout == 3 and cfg.inspector.request_timeout == 0.5
    assert cfg.inspector.redact_names == ("account", "private", "pin", "local", "cli")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("enabled", 1),
        ("attach", "always"),
        ("attach_timeout", 10.1),
        ("attach_timeout", 0),
        ("request_timeout", 2.1),
        ("request_timeout", float("nan")),
        ("max_connections", 0),
        ("max_connections", 17),
        ("max_connections", 2.0),
        ("max_connections", True),
        ("redact_names", [""]),
        ("redact_names", [1]),
        ("unknown", True),
    ],
)
def test_configuration_rejects_invalid_values(tmp_path: Path, key: str, value: Any) -> None:
    with pytest.raises(ConfigError):
        load_config(tmp_path, {f"inspector.{key}": value})


def test_connection_limit_is_read_from_the_users_file_up_to_the_agents_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "wintestkit.yaml").write_text("{}\n", encoding="utf-8")
    assert load_config(tmp_path).inspector.max_connections == 4
    local = tmp_path / "wintestkit.local.yaml"
    local.write_text(
        f"inspector:\n  max_connections: {probe.MAX_SESSIONS_PER_PROCESS}\n", encoding="utf-8"
    )
    cfg = load_config(tmp_path)
    assert cfg.inspector.max_connections == probe.MAX_SESSIONS_PER_PROCESS
    FakeRegistry.instances.clear()
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    try:
        with runtime.config_scope(cfg):
            assert runtime.inspector_sessions().max_connections == probe.MAX_SESSIONS_PER_PROCESS
            assert runtime.inspector_sessions() is FakeRegistry.instances[0]
        with runtime.config_scope(
            replace(cfg, inspector=replace(cfg.inspector, max_connections=2))
        ):
            assert runtime.inspector_sessions().max_connections == 2
        assert FakeRegistry.instances[0].closed
    finally:
        runtime.close_inspector_sessions()


def test_defaults_and_disabled_mode_never_probe_or_create_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    defaults = load_config(tmp_path)
    assert defaults.inspector.enabled and defaults.inspector.attach == "on-launch"
    cfg = load_config(tmp_path, {"inspector.enabled": False, "inspector.attach": "manual"})
    assert not cfg.inspector.enabled and cfg.inspector.attach == "manual"
    monkeypatch.setattr(probe, "current_identity", _unexpected_probe)
    monkeypatch.setattr(sessions, "SessionRegistry", _unexpected_registry)
    with (
        runtime.config_scope(cfg),
        raises_technical(InspectorUnavailableError, r"inspector\.enabled"),
    ):
        runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)


def test_redaction_policy_change_replaces_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    cfg = load_config(tmp_path, {"inspector.enabled": True})
    with runtime.config_scope(cfg):
        original = runtime.inspector_sessions()
    cfg = replace(cfg, inspector=replace(cfg.inspector, redact_names=("account",)))
    with runtime.config_scope(cfg):
        runtime.require_managed()
        replacement = runtime.inspector_sessions()
        assert replacement is not original
        assert replacement.redact_names == ("account",)
        assert original.closed
        assert runtime.inspector_sessions() is replacement


@pytest.mark.parametrize("rules", ["private", [""], ["x" * 129], ["x"] * 33, [1], ["\ud800"]])
def test_invalid_redaction_config_does_not_echo_rules(tmp_path: Path, rules: object) -> None:
    with pytest.raises(ConfigError) as error:
        load_config(tmp_path, {"inspector.redact_names": rules})
    assert "private" not in str(error.value)


def test_additive_redaction_total_is_bounded(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text(
        "inspector:\n  redact_names: [" + ", ".join(f"rule{index}" for index in range(32)) + "]\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_config(tmp_path, {"inspector.redact_names": ["one-more"]})


class FakeRegistry:
    instances: ClassVar[list["FakeRegistry"]] = []
    code: ClassVar[str] = "attachFailed"

    def __init__(
        self,
        *,
        request_timeout: float,
        max_connections: int = 4,
        redact_names: tuple[str, ...] = (),
        writes_allow: tuple[str, ...] = (),
    ) -> None:
        self.timeout = request_timeout
        self.max_connections = max_connections
        self.redact_names = redact_names
        self.writes_allow = writes_allow
        self.attempts = 0
        self.fail = True
        self.client: Any = None
        self.closed = False
        self.__class__.instances.append(self)

    def get(self, identity: ProcessIdentity) -> Any:
        return self.client

    def expired_by_idle(self, identity: ProcessIdentity) -> bool:
        return False

    def attach(self, identity: ProcessIdentity, *, target_hwnd: int | None, deadline: float) -> Any:
        self.attempts += 1
        if self.fail:
            raise InspectorUnavailableError("injection failed", code=self.code)
        self.client = SimpleNamespace(session=SimpleNamespace(process=identity), close=lambda: None)
        return self.client

    def close_all(self) -> None:
        self.closed = True
        self.client = None


def test_manual_on_demand_failure_cache_explicit_retry_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeRegistry.instances.clear()
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(
        tmp_path,
        {
            "inspector.enabled": True,
            "inspector.attach": "manual",
            "inspector.request_timeout": 0.25,
        },
    )
    with runtime.config_scope(cfg):
        with raises_technical(InspectorUnavailableError, "before using") as manual:
            runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
        assert "Call app.attach_inspector() in the test first" in str(manual.value)
        registry = FakeRegistry.instances[-1]
        assert registry.timeout == 0.25 and registry.attempts == 0
    cfg = replace(cfg, inspector=replace(cfg.inspector, attach="on-demand"))
    with runtime.config_scope(cfg):
        failures = []
        for _ in range(3):
            with raises_technical(InspectorUnavailableError, "injection failed") as error:
                runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
            failures.append(error.value)
        assert len({id(error) for error in failures}) == 3
        assert len({str(error) for error in failures}) == 1
        assert registry.attempts == 3
        registry.fail = False
        client = runtime.attach_managed(IDENTITY, deadline=time.monotonic() + 1)
        assert runtime.inspector_attached_processes() == (IDENTITY,)
        assert (
            runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
            is client
        )
        registry.client = None
        with raises_technical(InspectorUnavailableError, "explicitly attach"):
            runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
        assert registry.attempts == 4
        runtime.close_inspector_sessions()
        assert registry.closed


def test_every_connection_of_the_editors_server_serves_the_spy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    options: list[dict[str, Any]] = []

    class Registry(FakeRegistry):
        def attach(self, identity: ProcessIdentity, **kwargs: Any) -> Any:
            options.append(kwargs)
            return SimpleNamespace(session=SimpleNamespace(process=identity), close=lambda: None)

    monkeypatch.setattr(sessions, "SessionRegistry", Registry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})

    def connect() -> dict[str, Any]:
        runtime.set_config(cfg)
        runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
        return options.pop()

    assert "spy_invoke" not in connect()
    runtime.close_inspector_sessions()
    runtime.serve_spy()
    # Starting the app connects first, without a word about the Spy, which then uses this connection.
    assert connect()["spy_invoke"] is True
    runtime.reset()
    assert "spy_invoke" not in connect()


def test_concurrent_on_demand_failure_is_attempted_until_paused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeRegistry.instances.clear()
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    runtime.set_config(cfg)
    barrier = threading.Barrier(5)
    failures: list[str] = []

    def worker() -> None:
        barrier.wait()
        try:
            runtime.managed_client_for(42, deadline=time.monotonic() + 2, target_hwnd=None)
        except InspectorUnavailableError as exc:
            failures.append(exc.code)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert failures == ["attachFailed"] * 4
    assert FakeRegistry.instances[-1].attempts == 3


def test_timeout_change_does_not_clear_on_demand_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeRegistry.instances.clear()
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    # A failure that is remembered for the process run, not retried.
    monkeypatch.setattr(FakeRegistry, "code", "blockedByPolicy")
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    with (
        runtime.config_scope(cfg),
        raises_technical(InspectorUnavailableError, "injection failed"),
    ):
        runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
    old = FakeRegistry.instances[-1]
    cfg = replace(cfg, inspector=replace(cfg.inspector, request_timeout=0.25))
    with (
        runtime.config_scope(cfg),
        raises_technical(InspectorUnavailableError, "injection failed"),
    ):
        runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
    assert old.closed and FakeRegistry.instances[-1].attempts == 0


def test_reset_cancels_an_inflight_attachment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, cancelled = threading.Event(), threading.Event()
    closed: list[bool] = []

    class BlockingRegistry(FakeRegistry):
        def attach(
            self, identity: ProcessIdentity, *, target_hwnd: int | None, deadline: float
        ) -> Any:
            started.set()
            assert cancelled.wait(5)
            return SimpleNamespace(close=lambda: closed.append(True))

        def close_all(self) -> None:
            cancelled.set()

    monkeypatch.setattr(sessions, "SessionRegistry", BlockingRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    runtime.set_config(cfg)
    failures: list[str] = []

    def worker() -> None:
        try:
            runtime.managed_client_for(42, deadline=time.monotonic() + 5, target_hwnd=None)
        except InspectorUnavailableError as exc:
            failures.append(exc.code)

    thread = threading.Thread(target=worker)
    thread.start()
    assert started.wait(5)
    runtime.reset()
    thread.join(timeout=5)
    assert not thread.is_alive() and failures == ["cancelled"] and closed == [True]


def test_concurrent_wait_respects_its_own_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, finish = threading.Event(), threading.Event()

    class BlockingRegistry(FakeRegistry):
        def attach(
            self, identity: ProcessIdentity, *, target_hwnd: int | None, deadline: float
        ) -> Any:
            started.set()
            assert finish.wait(5)
            raise InspectorUnavailableError("failed", code="attachFailed")

    monkeypatch.setattr(sessions, "SessionRegistry", BlockingRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    runtime.set_config(
        load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    )

    def first() -> None:
        with pytest.raises(InspectorUnavailableError):
            runtime.managed_client_for(42, deadline=time.monotonic() + 5, target_hwnd=None)

    thread = threading.Thread(target=first)
    thread.start()
    try:
        assert started.wait(5)
        start = time.monotonic()
        with pytest.raises(InspectorUnavailableError) as error:
            runtime.managed_client_for(42, deadline=start + 0.1, target_hwnd=None)
        assert error.value.code == "timeout" and time.monotonic() - start < 1
    finally:
        finish.set()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_implicit_attach_gets_the_whole_attach_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lookup's short slice of time must not cut off a first injection that is still loading."""
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    with runtime.config_scope(cfg):
        registry = runtime.inspector_sessions()
        deadlines: list[float] = []

        def fail(*args: Any, deadline: float, **kwargs: Any) -> Any:
            deadlines.append(deadline - time.monotonic())
            raise InspectorUnavailableError("did not finish", code="injectionStalled")

        monkeypatch.setattr(registry, "attach", fail)
        for _ in range(4):
            with raises_technical(InspectorUnavailableError, "did not finish"):
                runtime.managed_client_for(42, deadline=time.monotonic() + 0.5, target_hwnd=None)
        # Each attempt gets the whole budget. A slow start can outlast one, so a timeout is
        # retried; after three in a row it is the process's failure and is no longer retried.
        assert len(deadlines) == 3
        assert all(deadline > cfg.inspector.attach_timeout - 1 for deadline in deadlines)


def test_attach_timeout_retry_count_restarts_after_an_explicit_attach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    with runtime.config_scope(cfg):
        registry = runtime.inspector_sessions()
        calls: list[int] = []

        def fail(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            raise InspectorUnavailableError("readiness deadline expired", code="timeout")

        monkeypatch.setattr(registry, "attach", fail)
        for _ in range(2):
            with pytest.raises(InspectorUnavailableError):
                runtime.managed_client_for(42, deadline=time.monotonic() + 0.5, target_hwnd=None)
        with pytest.raises(InspectorUnavailableError):
            runtime.attach_managed(_identity(42), deadline=time.monotonic() + 60)
        # The explicit attach started a new count, so two more lookups still try again.
        for _ in range(2):
            with pytest.raises(InspectorUnavailableError):
                runtime.managed_client_for(42, deadline=time.monotonic() + 0.5, target_hwnd=None)
        assert len(calls) == 5


@pytest.mark.parametrize(
    ("code", "message"),
    [("timeout", "readiness deadline expired"), ("injectionStalled", "did not finish")],
)
def test_caller_limited_explicit_attach_timeout_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, message: str
) -> None:
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    with runtime.config_scope(cfg):
        registry = runtime.inspector_sessions()
        calls = []

        def fail(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            raise InspectorUnavailableError(message, code=code)

        monkeypatch.setattr(registry, "attach", fail)
        with raises_technical(InspectorUnavailableError, message):
            runtime.attach_managed(_identity(42), deadline=time.monotonic() + 0.5)
        # The explicit attempt was cut off by its caller, so the next lookup attaches again.
        with raises_technical(InspectorUnavailableError, message):
            runtime.managed_client_for(42, deadline=time.monotonic() + 0.5, target_hwnd=None)
        assert len(calls) == 2


def test_diagnostics_use_existing_sessions_without_attaching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    with runtime.config_scope(cfg):
        registry = runtime.inspector_sessions()
        calls: list[int] = []

        def fail(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            raise InspectorUnavailableError("readiness deadline expired", code="timeout")

        monkeypatch.setattr(registry, "attach", fail)
        with (
            runtime.existing_sessions_only(),
            pytest.raises(InspectorUnavailableError) as error,
        ):
            runtime.managed_client_for(42, deadline=time.monotonic() + 0.5, target_hwnd=None)
        assert error.value.code == "notAttached" and calls == []
        # A diagnostic spent no retry: three later lookups still try to attach.
        for _ in range(3):
            with raises_technical(InspectorUnavailableError, "readiness"):
                runtime.managed_client_for(42, deadline=time.monotonic() + 0.5, target_hwnd=None)
        assert len(calls) == 3
        # An attached session is still used.
        registry.client = SimpleNamespace(session=SimpleNamespace(process=IDENTITY))
        with runtime.existing_sessions_only():
            client = runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
        assert client is registry.client


@pytest.mark.parametrize(
    "code,expected",
    [("attachFailed", 3), ("cancelled", 4), ("blockedByPolicy", 1), ("agentVersionMismatch", 1)],
)
def test_failure_retry_pause_and_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    code: str,
    expected: int,
) -> None:
    import logging

    clock = [1000.0]
    monkeypatch.setattr(runtime.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)

    def fail(self: FakeRegistry, *args: Any, **kwargs: Any) -> Any:
        self.attempts += 1
        raise InspectorUnavailableError("technical reason", code=code)

    monkeypatch.setattr(FakeRegistry, "attach", fail)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "on-demand"})
    with runtime.config_scope(cfg), caplog.at_level(logging.DEBUG, logger="wintestkit.runtime"):
        for _ in range(4):
            with pytest.raises(InspectorUnavailableError):
                runtime.managed_client_for(42, deadline=clock[0] + 10, target_hwnd=None)
        registry = FakeRegistry.instances[-1]
        assert registry.attempts == expected
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == expected
        assert code in warnings[0].message and "technical reason" in warnings[0].message
        if expected < 4:
            assert any(
                r.levelno == logging.DEBUG and "Replaying" in r.message for r in caplog.records
            )
        clock[0] += 31
        with pytest.raises(InspectorUnavailableError):
            runtime.managed_client_for(42, deadline=clock[0] + 10, target_hwnd=None)
        assert registry.attempts == expected + (code in ("attachFailed", "cancelled"))
        with pytest.raises(InspectorUnavailableError):
            runtime.attach_managed(IDENTITY, deadline=clock[0] + 10)
        assert registry.attempts == expected + (code in ("attachFailed", "cancelled")) + 1


def test_app_attach_inspector_connects_in_manual_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from wintestkit.app import App

    FakeRegistry.instances.clear()
    monkeypatch.setattr(sessions, "SessionRegistry", FakeRegistry)
    monkeypatch.setattr(probe, "current_identity", _identity)
    window = SimpleNamespace(process_id=42, native_window_handle=7)
    app = App.__new__(App)
    app.process_name = "Orders.exe"
    app._inspector_identities = set()
    monkeypatch.setattr(App, "main_window", lambda self, timeout=0.0: window)
    cfg = load_config(tmp_path, {"inspector.enabled": True, "inspector.attach": "manual"})
    with runtime.config_scope(cfg):
        runtime.inspector_sessions().fail = False
        app.attach_inspector()
        assert runtime.inspector_attached_processes() == (IDENTITY,)
        assert runtime.managed_client_for(42, deadline=time.monotonic() + 1, target_hwnd=None)
