"""Process-wide runtime context: active configuration, current test and step events.

This is the only module with global mutable state.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
import weakref
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import PurePath
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal, cast

from wintestkit.config import WtkConfig, load_config
from wintestkit.errors import ActionError, ElementNotFoundError, WaitTimeoutError

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.inspector.client import InspectorClient
    from wintestkit.inspector.models import ProcessIdentity, WriteAudit
    from wintestkit.inspector.sessions import SessionRegistry
    from wintestkit.uia.element import UIAElement

log = logging.getLogger("wintestkit.runtime")

REDACTED = "***"
_SECRET_NAME_PARTS = ("password", "secret", "token")

# Patched by unit tests.
_sleep: Callable[[float], None] = time.sleep


@dataclass
class StepRecord:
    """One action or assertion performed by a test (mirrors the protocol ``StepEvent``)."""

    seq: int
    action: str
    target: str
    locator: str
    args: dict[str, Any]
    start: float
    duration: float = 0.0
    status: Literal["passed", "failed"] = "passed"
    error: dict[str, Any] | None = None
    screenshot: str | None = None
    backend: Literal["uia", "wpf"] | None = None
    audits: list[dict[str, Any]] = field(default_factory=lambda: [])
    sensitive: bool = field(default=False, repr=False)
    parent: int | None = None
    group: bool = False
    interactions: list[dict[str, Any]] = field(default_factory=lambda: [])
    # The screen rectangle of the element the next interaction acts on (left, top, width, height).
    pending_target: tuple[int, int, int, int] | Literal["hidden"] | None = field(
        default=None, repr=False
    )

    def set_arguments(self, args: Mapping[str, Any], *, secret: bool) -> None:
        __tracebackhide__ = True
        self.sensitive = secret or any(
            part in key.lower() for key in args for part in _SECRET_NAME_PARTS
        )
        self.args = _redact(args, secret)

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        data: dict[str, Any] = {
            "seq": self.seq,
            "action": self.action,
            "target": self.target,
            "locator": self.locator,
            "args": self.args,
            "start": self.start,
            "duration": self.duration,
            "status": self.status,
        }
        if self.parent is not None:
            data["parent"] = self.parent
        if self.backend is not None:
            data["backend"] = self.backend
        if self.audits:
            data["audits"] = self.audits
        if self.interactions:
            data["interactions"] = [
                {key: value for key, value in entry.items() if key != "keys"}
                if self.sensitive
                else dict(entry)
                for entry in self.interactions
            ]
        if self.error is not None:
            data["error"] = self.error
        if self.screenshot is not None:
            data["screenshot"] = self.screenshot
        return data


_current_group: ContextVar[StepRecord | None] = ContextVar("wtk_group", default=None)
_log_listeners: list[Callable[[dict[str, Any]], None]] = []


def add_log_listener(listener: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
    __tracebackhide__ = True
    _log_listeners.append(listener)

    def remove() -> None:
        __tracebackhide__ = True
        _log_listeners.remove(listener)

    return remove


def emit_log(entry: dict[str, Any]) -> None:
    __tracebackhide__ = True
    group = _current_group.get()
    if group is not None:
        entry["parent"] = group.seq
    for listener in list(_log_listeners):
        listener(entry)


_current_step: ContextVar[StepRecord | None] = ContextVar("wtk_step", default=None)


def record_audit(audit: WriteAudit) -> None:
    __tracebackhide__ = True
    record = _current_step.get()
    if record is not None:
        record.audits.append(audit.to_json())


def mark_sensitive() -> None:
    __tracebackhide__ = True
    record = _current_step.get()
    if record is not None:
        record.sensitive = True


def record_backend(element: object) -> None:
    __tracebackhide__ = True
    from wintestkit.backends.element import WpfElement

    record = _current_step.get()
    if record is not None:
        record.backend = "wpf" if isinstance(element, WpfElement) else "uia"


InteractionListener = Callable[["StepRecord", dict[str, Any]], None]
_interaction_listeners: list[InteractionListener] = []


def in_step() -> bool:
    """Whether a step is running in this context (so interactions would be recorded)."""
    __tracebackhide__ = True
    return _current_step.get() is not None


def note_target(left: int, top: int, width: int, height: int, *, hidden: bool = False) -> None:
    """Remember the screen rectangle the current step's next interaction acts on.

    ``hidden`` says the element was off screen or not visible (a pattern can act on such an
    element), so the replay doesn't point at where it would be.
    """
    __tracebackhide__ = True
    record = _current_step.get()
    if record is None:
        return
    if hidden:
        record.pending_target = "hidden"
    elif width > 0 and height > 0:
        record.pending_target = (int(left), int(top), int(width), int(height))


def record_interaction(kind: str, **details: Any) -> None:
    """Record what the current step is about to do to the screen (a click, keys, a pattern).

    Called just before the input or pattern call. Listeners run first (the replay waits there
    for a picture of the screen as it is), then ``time`` is set, so it is when the input was
    sent. The target noted with :func:`note_target` is attached and then forgotten. Details that
    are ``None`` are left out; keys pressed during a sensitive step are never stored.
    """
    __tracebackhide__ = True
    record = _current_step.get()
    if record is None:
        return
    target, record.pending_target = record.pending_target, None
    entry: dict[str, Any] = {"time": time.time(), "kind": kind}
    for key, value in details.items():
        if value is not None and not (key == "keys" and record.sensitive):
            entry[key] = value
    if target == "hidden":
        entry["hidden"] = True
    elif target is not None:
        entry["target"] = dict(zip(("left", "top", "width", "height"), target, strict=True))
    record.interactions.append(entry)
    with _lock:
        listeners = list(_interaction_listeners)
    for listener in listeners:
        try:
            listener(record, entry)
        except Exception:
            log.exception("interaction listener %r failed", listener)
    entry["time"] = time.time()


def add_interaction_listener(fn: InteractionListener) -> Callable[[], None]:
    """Register ``fn`` to hear each interaction as it starts; returns a function that removes it."""
    __tracebackhide__ = True
    with _lock:
        _interaction_listeners.append(fn)

    def remove() -> None:
        __tracebackhide__ = True
        with _lock:
            if fn in _interaction_listeners:
                _interaction_listeners.remove(fn)

    return remove


StepListener = Callable[[StepRecord], None]

_lock = threading.Lock()
_config: WtkConfig | None = None
_scoped_config: ContextVar[WtkConfig | None] = ContextVar("wtk_config", default=None)
_attach_suppressed: ContextVar[bool] = ContextVar("wtk_attach_suppressed", default=False)
_managed_denial: ContextVar[str | None] = ContextVar("wtk_managed_denial", default=None)

#: Why managed inspection is refused when a host (the MCP server) was not granted it.
MANAGED_NOT_ALLOWED = "Restart the server with --allow-managed to check managed controls."


@contextmanager
def managed_denied(message: str = MANAGED_NOT_ALLOWED) -> Generator[None]:
    """Refuse managed inspection (attaching and using sessions) in this context.

    For a host whose user did not grant the WPF inspector: definitions that need it fail with
    ``managedNotAllowed`` while UI Automation definitions resolve as usual.
    """
    __tracebackhide__ = True
    token = _managed_denial.set(message)
    try:
        yield
    finally:
        _managed_denial.reset(token)


def managed_denial() -> str | None:
    """The reason managed inspection is refused in this context, if it is."""
    __tracebackhide__ = True
    return _managed_denial.get()


@contextmanager
def existing_sessions_only() -> Generator[None]:
    """Let managed lookups use attached sessions but not start an attach.

    For diagnostics built after a lookup failed: a scan that only explains the failure must not
    spend another attach budget, nor use up a retry of an attach that timed out.
    """
    __tracebackhide__ = True
    token = _attach_suppressed.set(True)
    try:
        yield
    finally:
        _attach_suppressed.reset(token)


_listeners: list[StepListener] = []
_current_test: str | None = None
_current_app: App | None = None
_known_apps: weakref.WeakSet[App] = weakref.WeakSet()
_seq = 0
_window: UIAElement | None = None
_inspector_registry: SessionRegistry | None = None
_inspector_request_timeout: float | None = None
_inspector_max_connections: int | None = None
_inspector_redact_names: tuple[str, ...] | None = None
_inspector_writes_allow: tuple[str, ...] | None = None
_inspector_failures: dict[ProcessIdentity, Exception] = {}
_inspector_attempted: set[ProcessIdentity] = set()
_inspector_attached: set[ProcessIdentity] = set()
# Consecutive retryable failures and temporary cache expiry, per process run.
_inspector_timeouts: dict[ProcessIdentity, int] = {}
_inspector_failure_expiry: dict[ProcessIdentity, float] = {}
_ATTACH_FAILURES_BEFORE_PAUSE = 3
_ATTACH_FAILURE_PAUSE_SECONDS = 30.0
_RETRYABLE_ATTACH_CODES = frozenset(
    {
        "timeout",
        "injectionStalled",
        "attachFailed",
        "agentNotStarted",
        "injectionFailed",
        "alreadyAttached",
        "busy",
    }
)
_inspector_identity_locks: dict[ProcessIdentity, threading.Lock] = {}
_inspector_epoch = 0
_inspector_lock = threading.RLock()
# Whether this process serves the Spy of VS Code, which may call methods of the application.
_spy_host = False


def serve_spy() -> None:
    """Let every connection of this process serve the Spy's method calls, whoever opens it first."""
    __tracebackhide__ = True
    global _spy_host
    _spy_host = True


def inspector_sessions() -> SessionRegistry:
    """Return the lazily constructed process-wide inspector registry."""
    __tracebackhide__ = True
    global \
        _inspector_registry, \
        _inspector_request_timeout, \
        _inspector_max_connections, \
        _inspector_redact_names, \
        _inspector_writes_allow, \
        _inspector_epoch
    config = get_config().inspector
    timeout, names, writes = config.request_timeout, config.redact_names, config.writes_allow
    connections = config.max_connections
    old = None
    with _inspector_lock:
        if (
            _inspector_registry is None
            or _inspector_request_timeout != timeout
            or _inspector_max_connections != connections
            or _inspector_redact_names != names
            or _inspector_writes_allow != writes
        ):
            from wintestkit.inspector.sessions import SessionRegistry

            old = _inspector_registry
            policy_changed = _inspector_redact_names != names or _inspector_writes_allow != writes
            _inspector_registry = SessionRegistry(
                request_timeout=timeout,
                max_connections=connections,
                redact_names=names,
                writes_allow=writes,
            )
            _inspector_request_timeout = timeout
            _inspector_max_connections = connections
            _inspector_redact_names = names
            _inspector_writes_allow = writes
            _inspector_epoch += 1
            if policy_changed:
                _inspector_failures.clear()
                _inspector_failure_expiry.clear()
                _inspector_attempted.clear()
                _inspector_timeouts.clear()
        registry = _inspector_registry
    if old is not None:
        old.close_all()
    return registry


def require_managed(*, values: bool = True) -> None:
    """Check authorization before managed inspection."""
    __tracebackhide__ = True
    from wintestkit.errors import InspectorUnavailableError

    denial = _managed_denial.get()
    if denial is not None:
        raise InspectorUnavailableError(denial, code="managedNotAllowed")
    config = get_config().inspector
    if not config.enabled:
        raise InspectorUnavailableError(
            "Set inspector.enabled to true to use managed inspection", code="inspectorDisabled"
        )


def attach_managed(
    identity: ProcessIdentity,
    *,
    deadline: float,
    target_hwnd: int | None = None,
    spy_invoke: bool = False,
) -> InspectorClient:
    """Explicitly attach or retry a process after a previous on-demand failure."""
    __tracebackhide__ = True
    return _attach_managed(
        identity, deadline=deadline, target_hwnd=target_hwnd, explicit=True, spy_invoke=spy_invoke
    )


def _attach_managed(
    identity: ProcessIdentity,
    *,
    deadline: float,
    target_hwnd: int | None,
    explicit: bool,
    spy_invoke: bool = False,
) -> InspectorClient:
    __tracebackhide__ = True
    from copy import copy

    from wintestkit.errors import InspectorError, InspectorUnavailableError

    require_managed()
    config = get_config().inspector
    registry = inspector_sessions()
    with _inspector_lock:
        lock = _inspector_identity_locks.setdefault(identity, threading.Lock())
    if not lock.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")
    try:
        if time.monotonic() >= deadline:
            raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")
        with _inspector_lock:
            epoch = _inspector_epoch
            if registry is not _inspector_registry:
                raise InspectorUnavailableError("Inspector runtime was reset", code="cancelled")
            if explicit:
                _inspector_failures.pop(identity, None)
                _inspector_failure_expiry.pop(identity, None)
                _inspector_attempted.discard(identity)
                _inspector_timeouts.pop(identity, None)
        client = registry.get(identity)
        if client is not None:
            with _inspector_lock:
                if epoch != _inspector_epoch or registry is not _inspector_registry:
                    raise InspectorUnavailableError("Inspector runtime was reset", code="cancelled")
                return client
        with _inspector_lock:
            expiry = _inspector_failure_expiry.get(identity)
            if expiry is not None and time.monotonic() >= expiry:
                _inspector_failure_expiry.pop(identity, None)
                _inspector_failures.pop(identity, None)
                _inspector_timeouts.pop(identity, None)
            if not explicit and identity in _inspector_failures:
                log.debug("Replaying inspector attach failure for pid %d", identity.pid)
                cached = _inspector_failures[identity]
                fresh = (
                    cached.copy_with_message(str(cached.details.get("technical", "")))
                    if isinstance(cached, InspectorError)
                    else copy(cached)
                )
                raise fresh from cached
            if not explicit and identity in _inspector_attempted:
                if not registry.expired_by_idle(identity):
                    raise InspectorUnavailableError(
                        "Inspector session ended; explicitly attach again", code="notAttached"
                    )
                # The agent drops a session that got no request for five minutes, which a test
                # that only waits can legitimately cause. The process is still the same run (the
                # attach checks its identity), so the lookup attaches again; a process that
                # exited or a session that was detached never gets here.
                log.info("inspector session of pid %d expired while idle", identity.pid)
            _inspector_attempted.add(identity)
        attach_limit = time.monotonic() + config.attach_timeout
        # An implicit attach is one-time setup, not part of the lookup that triggered it: it gets
        # the whole attach budget, so a lookup's short slice of time (a poll of a wait, one window
        # of an application search) cannot cut off an injection that is still loading. An
        # explicit attach keeps the caller's deadline.
        attach_deadline = min(deadline, attach_limit) if explicit else attach_limit
        caller_limited = attach_deadline < attach_limit
        try:
            client = registry.attach(
                identity,
                target_hwnd=target_hwnd,
                deadline=attach_deadline,
                **({"spy_invoke": True} if spy_invoke or _spy_host else {}),
            )
        except Exception as exc:
            with _inspector_lock:
                if epoch == _inspector_epoch:
                    code = exc.code if isinstance(exc, InspectorError) else type(exc).__name__
                    retryable = (
                        not isinstance(exc, InspectorError) or code in _RETRYABLE_ATTACH_CODES
                    )
                    cancelled = code == "cancelled"
                    limited_timeout = caller_limited and (
                        isinstance(exc, TimeoutError) or code in ("timeout", "injectionStalled")
                    )
                    outcome = "will not try again"
                    if retryable or cancelled:
                        _inspector_attempted.discard(identity)
                        outcome = "will try again on the next lookup"
                        if not cancelled and not limited_timeout:
                            count = _inspector_timeouts.get(identity, 0) + 1
                            _inspector_timeouts[identity] = count
                            if count >= _ATTACH_FAILURES_BEFORE_PAUSE:
                                expiry = time.monotonic() + _ATTACH_FAILURE_PAUSE_SECONDS
                                _inspector_failure_expiry[identity] = expiry
                                _inspector_failures[identity] = exc
                                outcome = f"will try again in {_ATTACH_FAILURE_PAUSE_SECONDS:.0f} s"
                    else:
                        _inspector_failures[identity] = exc
                    technical = (
                        str(exc.details.get("technical", ""))
                        if isinstance(exc, InspectorError)
                        else str(exc)
                    )
                    if exc.__cause__ is not None:
                        technical += f"; cause: {type(exc.__cause__).__name__}: {exc.__cause__}"
                    log.warning(
                        "Inspector attach failed for pid %d (%s): %s; %s",
                        identity.pid,
                        code,
                        technical,
                        outcome,
                    )
            raise
        with _inspector_lock:
            valid = epoch == _inspector_epoch and registry is _inspector_registry
            if valid:
                _inspector_attached.add(identity)
                _inspector_failures.pop(identity, None)
                _inspector_failure_expiry.pop(identity, None)
                _inspector_timeouts.pop(identity, None)
        if not valid:
            client.close()
            raise InspectorUnavailableError("Inspector runtime was reset", code="cancelled")
        return client
    finally:
        lock.release()


def managed_client_for(pid: int, *, deadline: float, target_hwnd: int | None) -> InspectorClient:
    """Find an authorized session, attaching at most once per identity on demand."""
    __tracebackhide__ = True
    from wintestkit.errors import InspectorUnavailableError

    require_managed()
    config = get_config().inspector
    from wintestkit.inspector.probe import current_identity

    identity = current_identity(pid)
    registry = inspector_sessions()
    client = registry.get(identity)
    if client is not None:
        with _inspector_lock:
            if registry is not _inspector_registry:
                raise InspectorUnavailableError("Inspector runtime was reset", code="cancelled")
            return client
    if config.attach == "manual":
        raise InspectorUnavailableError(
            "Attach the inspector to this process before using managed locators",
            code="notAttached",
            next_step=(
                "The project sets inspector.attach: manual. Call app.attach_inspector() in the "
                "test first, or change the setting to on-demand."
            ),
        )
    if _attach_suppressed.get():
        raise InspectorUnavailableError(
            "The inspector is not attached to this process", code="notAttached"
        )
    return _attach_managed(identity, deadline=deadline, target_hwnd=target_hwnd, explicit=False)


def attach_on_launch(window: UIAElement, *, deadline: float) -> ProcessIdentity | None:
    """Attach to a WPF window when launch-time inspection is enabled.

    A WinForms application is driven through UI Automation, so launching it never injects the
    agent; Spy attaches to it on demand. An attach that times out does not fail the launch: the
    application is running, and the first managed lookup tries to attach again.

    ``backend: uia`` promises that the agent stays out of the application, so nothing attaches.
    """
    __tracebackhide__ = True
    config = get_config().inspector
    if get_config().backend == "uia" or not config.enabled or config.attach != "on-launch":
        return None
    from wintestkit.errors import InspectorError
    from wintestkit.inspector import probe

    facts = probe.identify(window.process_id)
    if not facts.wpf_loaded:
        return None
    started = time.perf_counter()
    try:
        _attach_managed(
            facts.identity,
            deadline=deadline,
            target_hwnd=window.native_window_handle,
            explicit=False,
        )
    except InspectorError as exc:
        from wintestkit.inspector.messages import friendly_app

        configured = get_config().app
        executable = getattr(facts, "executable", None)
        if configured is not None and (
            executable is None
            or friendly_app(executable=configured.process_name).casefold()
            == friendly_app(executable=executable).casefold()
        ):
            exc.set_app(friendly_app(executable=configured.process_name))
        elif executable:
            exc.set_app(friendly_app(executable=executable))
        if exc.code in ("timeout", "injectionStalled"):
            log.warning(
                "inspector attach to pid %d timed out at launch (%s); managed lookups will retry",
                facts.identity.pid,
                exc.code,
            )
            record = _current_step.get()
            if record is not None:
                record.args["attach_deferred"] = exc.code
            return facts.identity
        raise exc
    finally:
        record = _current_step.get()
        if record is not None:
            record.args["attach_seconds"] = time.perf_counter() - started
    return facts.identity


def detach_inspector(identity: ProcessIdentity) -> None:
    """Release the resources and cached attachment state for one process run."""
    __tracebackhide__ = True
    with _inspector_lock:
        registry = _inspector_registry
        _inspector_failures.pop(identity, None)
        _inspector_failure_expiry.pop(identity, None)
        _inspector_attempted.discard(identity)
        _inspector_timeouts.pop(identity, None)
        _inspector_identity_locks.pop(identity, None)
    if registry is not None:
        registry.remove(identity)


def detach_inspector_pids(pids: Iterable[int]) -> None:
    __tracebackhide__ = True
    wanted = set(pids)
    with _inspector_lock:
        identities = {identity for identity in _inspector_attempted if identity.pid in wanted}
    for identity in identities:
        detach_inspector(identity)


def managed_element_identity(element: UIAElement) -> tuple[tuple[int, ...], int | None]:
    """Use the actual UIA runtime ID and pass an HWND only for its own element."""
    __tracebackhide__ = True
    from wintestkit.errors import InspectorMappingError
    from wintestkit.inspector.models import runtime_id_value
    from wintestkit.uia.element import from_handle

    try:
        runtime_id = runtime_id_value([int(part) for part in element.runtime_id.split(".")])
        hwnd = element.native_window_handle
        own_hwnd = hwnd if hwnd and element.same_as(from_handle(hwnd)) else None
    except (ValueError, TypeError, OverflowError) as exc:
        raise InspectorMappingError(
            "Element has no valid UIA runtime ID", code="mappingFailed"
        ) from exc
    return runtime_id, own_hwnd


def inspector_attached_processes() -> tuple[ProcessIdentity, ...]:
    """Successful identities for this run, including sessions already detached."""
    __tracebackhide__ = True
    with _inspector_lock:
        return tuple(
            sorted(_inspector_attached, key=lambda item: (item.pid, item.creation_time_utc))
        )


def clear_inspector_history() -> None:
    """Start a new run's attachment history without creating a registry."""
    __tracebackhide__ = True
    with _inspector_lock:
        _inspector_attached.clear()


def close_inspector_sessions() -> None:
    """Cancel pending attaches and close sessions without touching target processes."""
    __tracebackhide__ = True
    global \
        _inspector_registry, \
        _inspector_request_timeout, \
        _inspector_max_connections, \
        _inspector_redact_names, \
        _inspector_writes_allow, \
        _inspector_epoch
    with _inspector_lock:
        registry, _inspector_registry = _inspector_registry, None
        _inspector_request_timeout = None
        _inspector_max_connections = None
        _inspector_redact_names = None
        _inspector_writes_allow = None
        _inspector_epoch += 1
        _inspector_failures.clear()
        _inspector_failure_expiry.clear()
        _inspector_attempted.clear()
        _inspector_timeouts.clear()
        _inspector_identity_locks.clear()
    if registry is not None:
        registry.close_all()


# -- configuration --------------------------------------------------------------------------------


def get_config() -> WtkConfig:
    """The active configuration (loaded from the working directory on first use)."""
    __tracebackhide__ = True
    scoped = _scoped_config.get()
    if scoped is not None:
        return scoped
    global _config
    with _lock:
        if _config is None:
            _config = load_config()
        return _config


def set_config(cfg: WtkConfig) -> None:
    __tracebackhide__ = True
    global _config
    with _lock:
        _config = cfg


@contextmanager
def config_scope(cfg: WtkConfig) -> Generator[None]:
    """Use a project's configuration for one CLI/editor operation without leaking it."""
    __tracebackhide__ = True
    token = _scoped_config.set(cfg)
    try:
        yield
    finally:
        _scoped_config.reset(token)


# -- listeners and test lifecycle -----------------------------------------------------------------


def add_step_listener(fn: StepListener) -> Callable[[], None]:
    """Register ``fn`` to receive every finished step; returns a function that removes it."""
    __tracebackhide__ = True
    with _lock:
        _listeners.append(fn)

    def remove() -> None:
        __tracebackhide__ = True
        with _lock:
            if fn in _listeners:
                _listeners.remove(fn)

    return remove


def begin_test(test_id: str) -> None:
    """Mark the start of a test and restart step numbering."""
    __tracebackhide__ = True
    global _current_test, _seq, _window
    with _lock:
        _current_test = test_id
        _seq = 0
        _window = None


def end_test() -> None:
    __tracebackhide__ = True
    global _current_test, _window
    with _lock:
        _current_test = None
        _window = None
    managed = sys.modules.get("wintestkit.managed")
    if managed is not None:
        managed.release_test_objects()
    web = sys.modules.get("wintestkit.web")
    if web is not None:  # only a test that used WebView2 content has connections to close
        web.close_all()


def note_window(window: UIAElement) -> None:
    """Remember the window the test looks in, so its evidence shows that one."""
    __tracebackhide__ = True
    global _window
    with _lock:
        if _current_test is not None:
            _window = window


def window_in_use() -> UIAElement | None:
    """The window the current test last looked in; it may have closed since."""
    __tracebackhide__ = True
    with _lock:
        return _window


@contextmanager
def same_window() -> Generator[None]:
    """Look in other windows (to explain a failure) without making them the one in use."""
    __tracebackhide__ = True
    global _window
    before = window_in_use()
    try:
        yield
    finally:
        with _lock:
            _window = before


def set_current_app(app: App | None) -> None:
    """Record the application under test (what ``wintestkit.keyboard`` may send keys to).

    An application that is set is also known: a test that drives several applications keeps
    sending keys to each of them (see :func:`known_apps`).
    """
    __tracebackhide__ = True
    global _current_app
    with _lock:
        _current_app = app
        if app is not None:
            _known_apps.add(app)


def register_app(app: App) -> None:
    """Make an application one that ``wintestkit.keyboard`` may send keys to, without making it
    the current one. Launching or attaching an :class:`~wintestkit.app.App` does this."""
    __tracebackhide__ = True
    with _lock:
        _known_apps.add(app)


def current_app() -> App | None:
    __tracebackhide__ = True
    with _lock:
        return _current_app


def known_apps() -> list[App]:
    """The current application first, then every other one the test launched, attached or bound
    a page to, while it is still referenced."""
    __tracebackhide__ = True
    with _lock:
        others = [app for app in _known_apps if app is not _current_app]
        return ([_current_app] if _current_app is not None else []) + others


def current_test() -> str | None:
    __tracebackhide__ = True
    with _lock:
        return _current_test


def reset() -> None:
    """Forget configuration, listeners and the current test (for tests of WinTestKit itself)."""
    __tracebackhide__ = True
    global _config, _current_test, _current_app, _seq, _window, _spy_host
    close_inspector_sessions()
    with _inspector_lock:
        _inspector_attached.clear()
        _spy_host = False
    with _lock:
        _config = None
        _current_test = None
        _current_app = None
        _known_apps.clear()
        _seq = 0
        _window = None
        _listeners.clear()
        _log_listeners.clear()
        _interaction_listeners.clear()


# -- steps ----------------------------------------------------------------------------------------


def _json_safe(value: Any) -> Any:
    __tracebackhide__ = True
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, re.Pattern):
        pattern = value  # type: ignore[assignment]
        flags = "".join(
            letter
            for bit, letter in ((re.IGNORECASE, "i"), (re.MULTILINE, "m"), (re.DOTALL, "s"))
            if pattern.flags & bit  # pyright: ignore[reportUnknownMemberType]
        )
        return f"/{pattern.pattern}/{flags}"  # pyright: ignore[reportUnknownMemberType]
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, list | tuple | set | frozenset):
        return [_json_safe(v) for v in cast("Iterable[Any]", value)]
    if isinstance(value, Mapping):
        mapping = cast("Mapping[Any, Any]", value)
        return {str(k): _json_safe(v) for k, v in mapping.items()}
    return repr(value)


def _redact(args: Mapping[str, Any] | None, secret: bool) -> dict[str, Any]:
    __tracebackhide__ = True
    safe: dict[str, Any] = {}
    for key, value in (args or {}).items():
        sensitive = secret or any(part in key.lower() for part in _SECRET_NAME_PARTS)
        safe[key] = REDACTED if sensitive else _json_safe(value)
    return safe


def redact_details(args: Mapping[str, Any], secret: bool = False) -> dict[str, Any]:
    """Return JSON-safe details with sensitive values removed."""
    __tracebackhide__ = True
    return _redact(args, secret)


def _error_info(exc: BaseException) -> dict[str, Any]:
    __tracebackhide__ = True
    to_dict = getattr(exc, "to_dict", None)
    if callable(to_dict):
        try:
            info = to_dict()
            if isinstance(info, dict):
                return info  # pyright: ignore[reportUnknownVariableType]
        except Exception:
            log.debug("to_dict() of %r failed", exc, exc_info=True)
    return {"type": type(exc).__name__, "message": str(exc)}


def _notify(record: StepRecord) -> None:
    __tracebackhide__ = True
    with _lock:
        listeners = list(_listeners)
    for listener in listeners:
        try:
            listener(record)
        except Exception:
            log.exception("step listener %r failed", listener)


_PROTOCOL_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,63}")


def _failure_label(exc: BaseException) -> str:
    """The protocol error code behind a failure, which says what happened and carries no value.

    A redacted failure still has to say *what* failed: ``objectStale`` and ``timeout`` are fixed
    protocol identifiers, so they are kept (looking through the exceptions this one was raised
    from), while the message, which may quote the text that was typed, is dropped.
    """
    __tracebackhide__ = True
    # A hidden target can be absent from one backend and present but not ready in another.
    if isinstance(exc, (ElementNotFoundError, WaitTimeoutError)):
        return "notReady"
    current: BaseException | None = exc
    for _ in range(4):
        if current is None:
            break
        code = getattr(current, "code", None)
        if isinstance(code, str) and _PROTOCOL_CODE.fullmatch(code):
            return code
        current = current.__cause__
    return ""


#: Codes of errors that say why a step on a password failed and never hold its value.
_SAYS_NO_VALUE = frozenset({"focusUnclassified", "focusOutsideTarget", "passwordValue"})


class _StepContext:
    """Context manager behind :func:`step`.

    A class rather than ``@contextmanager`` so that no ``contextlib`` frames appear in the
    tracebacks of failing tests (the frames of this module are hidden from pytest).
    """

    def __init__(self, record: StepRecord) -> None:
        __tracebackhide__ = True
        self._record = record
        self._started = 0.0

    def __enter__(self) -> StepRecord:
        __tracebackhide__ = True
        self._started = time.perf_counter()
        parent = _current_group.get()
        self._record.parent = parent.seq if parent else None
        if self._record.group:
            self._group_token = _current_group.set(self._record)
        self._token = _current_step.set(self._record)
        return self._record

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        __tracebackhide__ = True
        _current_step.reset(self._token)
        if self._record.group:
            _current_group.reset(self._group_token)
        record = self._record
        record.duration = time.perf_counter() - self._started
        if exc is not None:
            record.status = "failed"
            if record.sensitive:
                record.args = _redact(record.args, True)
                if isinstance(exc, ActionError) and exc.code in _SAYS_NO_VALUE:
                    record.error = _error_info(exc)
                    _notify(record)
                    return
                label = _failure_label(exc)
                safe_error = (
                    AssertionError(
                        f"Sensitive assertion failed{': ' + label if label else ''} "
                        "(details redacted)"
                    )
                    if isinstance(exc, AssertionError)
                    else ActionError(
                        f"Sensitive action failed: {label or type(exc).__name__} (details redacted)"
                    )
                )
                record.error = _error_info(safe_error)
                _mark_reported(safe_error, record.seq)
                _notify(record)
                raise safe_error from None
            record.error = _error_info(exc)
            _mark_reported(exc, record.seq)
            _notify(record)
            return
        _notify(record)
        slow_mo = get_config().slow_mo_ms
        if slow_mo > 0:
            _sleep(slow_mo / 1000)


def step(
    action: str,
    target: str,
    locator: str,
    args: Mapping[str, Any] | None = None,
    *,
    secret: bool = False,
) -> _StepContext:
    """Record one step. Arguments named like secrets (or all of them with ``secret=True``) are
    replaced by ``"***"`` before anything is stored or sent to listeners.
    Sensitive failures replace provider details with a safe action or assertion error.
    """
    __tracebackhide__ = True
    global _seq
    with _lock:
        _seq += 1
        seq = _seq
    return _StepContext(
        StepRecord(
            seq=seq,
            action=action,
            target=target,
            locator=locator,
            args=_redact(args, secret),
            start=time.time(),
            sensitive=secret
            or any(part in key.lower() for key in (args or {}) for part in _SECRET_NAME_PARTS),
        )
    )


_REPORTED = "_wtk_failed_step"


def _mark_reported(exc: BaseException, seq: int) -> None:
    """Remember that the failed step ``seq`` already reports ``exc``."""
    __tracebackhide__ = True
    with suppress(Exception):
        setattr(exc, _REPORTED, seq)


def reported_by_step(exc: BaseException) -> bool:
    """Whether a failed step reported ``exc`` or an exception it was raised from or while handling.

    A failure that no step reported (an element lookup, a property read or a plain ``assert`` in the
    test) would otherwise be missing from the steps a report lists.
    """
    __tracebackhide__ = True
    current: BaseException | None = exc
    for _ in range(8):
        if current is None:
            return False
        if getattr(current, _REPORTED, None) is not None:
            return True
        current = current.__cause__ or current.__context__
    return False


def record_failure(
    action: str,
    target: str,
    locator: str,
    error: dict[str, Any],
    *,
    start: float,
    duration: float,
) -> StepRecord:
    """Report a failure that happened outside any step as one failed step, numbered in order."""
    __tracebackhide__ = True
    global _seq
    with _lock:
        _seq += 1
        seq = _seq
    record = StepRecord(
        seq=seq,
        action=action,
        target=target,
        locator=locator,
        args={},
        start=start,
        duration=max(0.0, duration),
        status="failed",
        error=error,
    )
    _notify(record)
    return record


def user_step(name: str, **details: Any) -> _StepContext:
    """Group actions and log entries within a named step."""
    __tracebackhide__ = True
    secret = bool(details.pop("secret", False))
    context = step("step", name, "", details, secret=secret)
    context._record.group = True  # pyright: ignore[reportPrivateUsage]
    return context
