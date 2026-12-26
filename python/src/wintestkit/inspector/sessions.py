"""Runtime-owned process session registry and secure attach orchestration."""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from wintestkit.errors import InspectorError, InspectorUnavailableError
from wintestkit.inspector import bootstrap, launcher, probe
from wintestkit.inspector.client import InspectorClient
from wintestkit.inspector.event_waiter import EventWaiter
from wintestkit.inspector.models import ProcessFacts, ProcessIdentity, Session
from wintestkit.inspector.mutex import named_mutex
from wintestkit.inspector.pipe import WindowsPipe

log = logging.getLogger("wintestkit.inspector.sessions")

if TYPE_CHECKING:
    from wintestkit.inspector.payload import Payload


def _stage_payload(
    payload: Payload, architecture: str, runtime: str, cancel: threading.Event
) -> Payload:
    from wintestkit.inspector.payload import stage_payload

    return stage_payload(payload, architecture, runtime, cancel)


def _load_payload() -> Payload:
    from wintestkit.inspector.payload import load_payload

    return load_payload()


@dataclass
class _Entry:
    session: Session
    done: threading.Event = field(default_factory=threading.Event)
    cancel: threading.Event = field(default_factory=threading.Event)
    client: InspectorClient | None = None
    error: InspectorError | None = None
    waiter: EventWaiter | None = None
    idle_expired: bool = False
    deadline_shift: float = 0.0


_MAX_DEADLINE_SHIFT = 60.0


def _extend(entry: _Entry, started: float) -> float:
    """Exclude time spent since ``started`` from the attach budget, up to the shared cap."""
    __tracebackhide__ = True
    extra = min(max(0.0, _MAX_DEADLINE_SHIFT - entry.deadline_shift), time.monotonic() - started)
    entry.deadline_shift += extra
    return extra


def _remaining(deadline: float, cancelled: threading.Event) -> None:
    if cancelled.is_set():
        raise InspectorUnavailableError("Inspector attach was cancelled", code="cancelled")
    if time.monotonic() >= deadline:
        raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")


def _occupied(pid: int, limit: int) -> probe.AgentOccupancy | None:
    """``exclusive`` or ``full`` when the loaded agent turns another session away, else ``None``."""
    try:
        occupancy = probe.agent_occupancy(pid, limit)
    except InspectorError:
        return None
    return occupancy if occupancy in ("exclusive", "full") else None


def _occupied_error(occupancy: probe.AgentOccupancy, limit: int) -> InspectorUnavailableError:
    if occupancy == "full":
        return InspectorUnavailableError(
            "The inspector has no free connection in this process "
            f"(inspector.max_connections={limit})",
            code="alreadyAttached",
            message_code="sessionLimit",
        )
    return InspectorUnavailableError(
        "An inspector is already attached to this process", code="alreadyAttached"
    )


def _agent_hash(agent: Path) -> str:
    resolved = agent.resolve()
    stat = resolved.stat()
    return _agent_hash_cached(resolved, stat.st_size, stat.st_mtime_ns)


@lru_cache(maxsize=128)
def _agent_hash_cached(agent: Path, size: int, mtime_ns: int) -> str:
    return hashlib.sha256(agent.read_bytes()).hexdigest()


def _loaded_agent_path(pid: int, agent: Path) -> Path | None:
    try:
        return next(
            (
                Path(m)
                for m in probe.agent_modules(pid)
                if Path(m).name.casefold() == agent.name.casefold()
            ),
            None,
        )
    except (OSError, InspectorError):
        return None


def _loaded_agent_mismatch(pid: int, agent: Path) -> bool:
    try:
        expected = bytes.fromhex(_agent_hash(agent))
        for module in probe.agent_modules(pid):
            loaded = Path(module)
            if loaded.name.casefold() == agent.name.casefold():
                return hashlib.sha256(loaded.read_bytes()).digest() != expected
    except (OSError, InspectorError):
        return False
    return False


def _check_loaded_agent(hello: Any, pid: int, agent: Path) -> None:
    mismatch = (
        hello.agent_sha256 != _agent_hash(agent)
        if hello.agent_sha256 is not None
        else _loaded_agent_mismatch(pid, agent)
    )
    if mismatch:
        loaded = hello.agent_path or _loaded_agent_path(pid, agent) or "unknown path"
        error = InspectorUnavailableError(
            f"A different inspector build is already loaded in this process ({loaded}); "
            f"restart the application to load {agent}.",
            code="agentVersionMismatch",
        )
        error.details["loadedAgentPath"] = str(loaded) if loaded != "unknown path" else None
        raise error


def _validate_hwnd(hwnd: int | None, pid: int) -> None:
    if hwnd is None:
        return
    if type(hwnd) is not int or hwnd <= 0:
        raise InspectorUnavailableError("Invalid target window handle", code="invalidParams")
    if os.name != "nt":
        raise InspectorUnavailableError(
            "The WPF inspector requires Windows", code="unsupportedTarget"
        )
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.IsWindow.argtypes = [ctypes.c_void_p]
    user.IsWindow.restype = ctypes.c_int
    user.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user.GetWindowThreadProcessId.restype = ctypes.c_ulong
    owner = ctypes.c_ulong()
    if (
        not user.IsWindow(hwnd)
        or not user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        or owner.value != pid
    ):
        raise InspectorUnavailableError(
            "Target window does not belong to the selected process",
            code="invalidParams",
            title="That window belongs to a different app.",
            next_step="Pick an element in the app you're inspecting.",
            actions=("pickAgain", "details"),
        )


def _integrity_level(sid: str) -> int:
    """The level at the end of a mandatory label, such as 12288 (high) in ``S-1-16-12288``."""
    return int(sid.rpartition("-")[2])


def _validate_facts(facts: ProcessFacts, identity: ProcessIdentity) -> None:
    if facts.identity != identity:
        raise InspectorUnavailableError("Target process identity changed", code="processReused")
    if (
        facts.architecture not in {"x86", "x64"}
        or facts.runtime not in {"net48", "net8", "net10"}
        or not (facts.wpf_loaded or facts.winforms_loaded)
    ):
        raise InspectorUnavailableError(
            "Target runtime, architecture, or WPF/WinForms UI is unsupported",
            code="unsupportedTarget",
        )
    user, integrity, session = probe.current_security()
    if (facts.user_sid, facts.session_id) != (user, session):
        raise InspectorUnavailableError(
            "Target must have the same user and Windows session",
            code="accessDenied",
            title="{app} belongs to another Windows user.",
            next_step="Start VS Code and {app} as the same user.",
            actions=("details",),
        )
    # Windows lets a process reach one with fewer rights, never one with more.
    if _integrity_level(facts.integrity) > _integrity_level(integrity):
        raise InspectorUnavailableError(
            "Target must not have more rights than the controller", code="accessDenied"
        )
    if not probe.controller_supported():
        raise InspectorUnavailableError(
            "Inspector requires a native 64-bit x64 Python controller", code="unsupportedTarget"
        )


def _payload_path(payload: Payload, path: Path) -> Path:
    root = payload.root.resolve(strict=True)
    result = path.resolve(strict=True)
    if not result.is_relative_to(root) or not result.is_file():
        raise InspectorUnavailableError(
            "Inspector payload path is outside its root", code="payloadMismatch"
        )
    relative = result.relative_to(root).as_posix()
    if not any(item.get("path") == relative for item in payload.manifest["files"]):
        raise InspectorUnavailableError(
            "Inspector payload path is not in its manifest", code="payloadMismatch"
        )
    return result


def _disconnected_session(session: Session) -> Session:
    if session.error == "sessionStale":
        try:
            if probe.current_identity(session.process.pid) != session.process:
                return replace(session, state="exited", error="processReused")
        except InspectorUnavailableError as error:
            if error.code == "processExited":
                return replace(session, state="exited", error="processExited")
    return session


class SessionRegistry:
    def __init__(
        self,
        payload_loader: Callable[[], Payload] = _load_payload,
        *,
        request_timeout: float = 2.0,
        max_connections: int = 4,
        redact_names: tuple[str, ...] = (),
        writes_allow: tuple[str, ...] = (),
    ) -> None:
        if not 0 < request_timeout <= 2:
            raise ValueError("Request timeout must be between zero and two seconds")
        self._payload_loader = payload_loader
        self._request_timeout = request_timeout
        self._max_connections = max_connections
        from wintestkit.inspector.redaction import validate_redact_names
        from wintestkit.inspector.write_policy import parse_write_allowlist

        self._redact_names = validate_redact_names(redact_names)
        self._writes_allow = parse_write_allowlist(writes_allow)[0]
        self._lock = threading.RLock()
        self._entries: dict[ProcessIdentity, _Entry] = {}

    def attach(
        self,
        identity: ProcessIdentity,
        *,
        target_hwnd: int | None,
        deadline: float,
        spy_invoke: bool = False,
    ) -> InspectorClient:
        try:
            return self._attach(
                identity, target_hwnd=target_hwnd, deadline=deadline, spy_invoke=spy_invoke
            )
        except InspectorError as error:
            from wintestkit.inspector.messages import process_app

            error.set_app(process_app(identity.pid))
            raise

    def _attach(
        self,
        identity: ProcessIdentity,
        *,
        target_hwnd: int | None,
        deadline: float,
        spy_invoke: bool = False,
    ) -> InspectorClient:
        deadline = min(deadline, time.monotonic() + 10.0)
        if time.monotonic() >= deadline:
            raise InspectorUnavailableError("Inspector readiness deadline expired", code="timeout")
        while True:
            with self._lock:
                entry = self._entries.get(identity)
                ready = (
                    entry is not None
                    and entry.client is not None
                    and entry.client.session.state == "ready"
                )
                if not ready:
                    owner = entry is None or entry.done.is_set()
                    if owner:
                        entry = _Entry(Session("pending", identity, "probing", 1, 0, ()))
                        self._entries[identity] = entry
                    break
            existing = self.get(identity)
            if existing is not None:
                return existing
        assert entry is not None
        if not owner:
            # The owner's deadline moves while it waits for other controllers or stages the
            # payload, so this waiter's deadline moves with it.
            while not entry.done.wait(0.05):
                if time.monotonic() >= deadline + entry.deadline_shift:
                    raise InspectorUnavailableError(
                        "Inspector readiness deadline expired", code="timeout"
                    )
            if entry.client is not None and entry.client.session.state == "ready":
                return entry.client
            raise entry.error or InspectorUnavailableError(
                "Inspector attach failed", code="attachFailed"
            )
        try:
            wait_started = time.monotonic()
            key = hashlib.sha256(identity.creation_time_utc.encode()).hexdigest()[:16]
            with named_mutex(
                f"Local\\WinTestKit.Attach.{identity.pid}.{key}",
                entry.cancel,
                "Another WinTestKit process is still attaching to this application",
            ):
                deadline += _extend(entry, wait_started)
                if spy_invoke:
                    client = self._attach_owned(
                        identity, target_hwnd, deadline, entry, spy_invoke=True
                    )
                else:
                    client = self._attach_owned(identity, target_hwnd, deadline, entry)
            with self._lock:
                if entry.cancel.is_set():
                    client.close()
                    raise InspectorUnavailableError(
                        "Inspector attach was cancelled", code="cancelled"
                    )
                entry.client = client
                entry.session = client.session
            return client
        except InspectorError as error:
            with self._lock:
                entry.error = error
                state = "exited" if error.code == "processExited" else "faulted"
                entry.session = replace(entry.session, state=state, error=error.code)
            raise
        except (OSError, ValueError) as error:
            failure = InspectorUnavailableError(
                f"Inspector attachment failed: {type(error).__name__}: {error}", code="attachFailed"
            )
            with self._lock:
                entry.error = failure
                entry.session = replace(entry.session, state="faulted", error=failure.code)
            raise failure from error
        except BaseException as error:
            with self._lock:
                entry.error = InspectorUnavailableError(
                    f"Inspector attachment failed: {type(error).__name__}: {error}",
                    code="attachFailed",
                )
                entry.session = replace(entry.session, state="faulted", error=entry.error.code)
            raise
        finally:
            entry.done.set()

    def _attach_owned(
        self,
        identity: ProcessIdentity,
        target_hwnd: int | None,
        deadline: float,
        entry: _Entry,
        *,
        spy_invoke: bool = False,
    ) -> InspectorClient:
        _remaining(deadline, entry.cancel)
        facts = probe.identify(identity.pid)
        _validate_facts(facts, identity)
        _validate_hwnd(target_hwnd, identity.pid)
        _remaining(deadline, entry.cancel)
        # The agent runs several sessions, so other WinTestKit processes inspecting this one are no
        # obstacle. Only an older agent, which runs one session at a time, or a full one turns
        # this session away. A disconnected controller can leave either disposing its session
        # briefly, so give that cleanup time to finish without taking over a live session.
        cleanup_deadline = min(deadline, time.monotonic() + 1.0)
        limit = self._max_connections
        while (occupancy := probe.agent_occupancy(identity.pid, limit)) in ("exclusive", "full"):
            if time.monotonic() >= cleanup_deadline:
                raise _occupied_error(occupancy, limit)
            if entry.cancel.wait(max(0.0, min(0.05, cleanup_deadline - time.monotonic()))):
                _remaining(deadline, entry.cancel)
        from wintestkit.inspector.payload import cell_files

        assert facts.runtime is not None
        staging_started = time.monotonic()
        payload = _stage_payload(
            self._payload_loader(), facts.architecture, facts.runtime, entry.cancel
        )
        subset = cell_files(payload, facts.architecture, facts.runtime)
        deadline += _extend(entry, staging_started)
        executable = _payload_path(payload, payload.launcher_for(cast(Any, facts.architecture)))
        agent = _payload_path(payload, payload.agent_for(cast(Any, facts.runtime)))
        _remaining(deadline, entry.cancel)
        settings = bootstrap.create_bootstrap(
            identity,
            facts.user_sid,
            payload.inspector_version,
            request_timeout_ms=max(1, int(self._request_timeout * 1000)),
            redact_names=self._redact_names,
            writes_allow=self._writes_allow,
            **({"spy_invoke": True} if spy_invoke else {}),
        )
        inject_started = time.monotonic()
        inject_budget = max(1, round(deadline - inject_started))
        process = None
        client = None
        pipe = None
        try:
            with self._lock:
                entry.session = replace(
                    entry.session, session_id=settings.session_id, state="attaching"
                )
            _remaining(deadline, entry.cancel)
            if probe.current_identity(identity.pid) != identity:
                raise InspectorUnavailableError(
                    "Target process identity changed", code="processReused"
                )
            verify_started = time.monotonic()
            payload.verify(subset)
            deadline += _extend(entry, verify_started)
            inject_budget = max(1, round(deadline - time.monotonic()))
            _remaining(deadline, entry.cancel)
            initial_log_size = launcher.log_size()
            start_wait = time.monotonic()
            last_wait = start_wait
            started = initial_log_size is None
            process = launcher.launch(executable, agent, identity, settings.path)

            def update_start() -> None:
                nonlocal deadline, last_wait, started, inject_budget
                if started or initial_log_size is None:
                    return
                now = time.monotonic()
                deadline += _extend(entry, last_wait)
                last_wait = now
                size = launcher.log_size()
                if process.poll() is not None or (size is not None and size > initial_log_size):
                    started = True
                    if now - start_wait > 2:
                        log.info("Inspector injector started after %.1f s", now - start_wait)
                inject_budget = max(1, round(deadline - inject_started))

            def check() -> None:
                assert process is not None
                update_start()
                launcher.policy_failure(process, executable)
                result = process.poll()
                if result is not None and result != 0:
                    tail = launcher.log_tail()
                    detail = f": {tail}" if tail else ""
                    raise InspectorUnavailableError(
                        f"The inspector injector failed (exit code {result}){detail}",
                        code="injectionFailed",
                    )
                _remaining(deadline, entry.cancel)

            pipe = WindowsPipe.connect(settings.pipe_name, identity, lambda: deadline, check=check)
            update_start()
            if not started and time.monotonic() - start_wait > 2:
                log.info("Inspector injector started after %.1f s", time.monotonic() - start_wait)

            client = InspectorClient.authenticate(
                pipe,
                facts,
                settings.session_id,
                settings.token,
                payload.inspector_version,
                deadline=deadline,
                request_timeout=self._request_timeout,
                on_closed=lambda closed: self._client_closed(identity, entry, closed),
                check_agent=lambda hello: _check_loaded_agent(hello, identity.pid, agent),
                **({"spy_invoke_capability": settings.spy_invoke_capability} if spy_invoke else {}),
            )
            _remaining(deadline, entry.cancel)
            if settings.path.exists():
                raise InspectorUnavailableError(
                    "Inspector did not consume its bootstrap file", code="authenticationFailed"
                )
            if probe.current_identity(identity.pid) != identity:
                raise InspectorUnavailableError(
                    "Target process identity changed", code="processReused"
                )
            return client
        except BaseException as error:
            if client is not None:
                client.close()
            elif pipe is not None:
                pipe.close()
            if process is not None:
                launcher.policy_failure(process, executable)
            if (
                isinstance(error, InspectorError)
                and error.code == "timeout"
                and pipe is None
                and (occupancy := _occupied(identity.pid, limit)) is not None
            ):
                # The agent exits without a pipe when it has no room for this session, so one
                # that started after our check looks like a timeout.
                raise _occupied_error(occupancy, limit) from error
            if (
                isinstance(error, InspectorError)
                and error.code == "timeout"
                and pipe is None
                and _loaded_agent_mismatch(identity.pid, agent)
            ):
                raise InspectorUnavailableError(
                    "A different inspector build is already loaded; "
                    "restart the application to load the matching inspector",
                    code="agentVersionMismatch",
                ) from error
            if (
                isinstance(error, InspectorError)
                and error.code == "timeout"
                and pipe is None
                and process is not None
            ):
                result = process.poll()
                if result is not None and result != 0:
                    tail = launcher.log_tail()
                    raise InspectorUnavailableError(
                        f"The inspector injector failed (exit code {result})"
                        + (f": {tail}" if tail else ""),
                        code="injectionFailed",
                    ) from error
                if result is None:
                    raise InspectorUnavailableError(
                        f"Injecting the inspector did not finish within {inject_budget} s. "
                        "The application may be blocked, or security software may be holding "
                        "the injection.",
                        code="injectionStalled",
                    ) from error
                try:
                    reason = (
                        Path(str(settings.path) + ".error")
                        .read_text(encoding="utf-8")[:300]
                        .strip()
                    )
                except (OSError, UnicodeError):
                    reason = ""
                if reason:
                    raise InspectorUnavailableError(reason, code="bootstrapRejected") from error
                raise InspectorUnavailableError(
                    "The inspector was injected but did not open its connection.",
                    code="agentNotStarted",
                ) from error
            raise
        finally:
            if process is not None:
                try:
                    launcher.close_launcher(process)
                except Exception as error:
                    log.warning("Cannot close inspector launcher: %s", error)
            try:
                settings.cleanup()
            except Exception as error:
                log.warning("Cannot clean inspector bootstrap: %s", error)

    def _client_closed(
        self, identity: ProcessIdentity, entry: _Entry, client: InspectorClient
    ) -> None:
        client.session = _disconnected_session(client.session)
        with self._lock:
            if self._entries.get(identity) is entry:
                entry.session = client.session
                entry.client = None
                entry.idle_expired = client.idle_expired
                waiter, entry.waiter = entry.waiter, None
            else:
                waiter = None
        if waiter is not None:
            waiter.close()

    def get(self, identity: ProcessIdentity) -> InspectorClient | None:
        with self._lock:
            entry = self._entries.get(identity)
            client = entry.client if entry is not None else None
        if client is None or client.session.state != "ready":
            return None
        try:
            if probe.current_identity(identity.pid) != identity:
                client.invalidate(
                    InspectorUnavailableError(
                        "Target process identity changed", code="processReused"
                    ),
                    "exited",
                )
                return None
        except InspectorUnavailableError as error:
            if error.code != "processExited":
                # The probe itself failed (access denied, a transient Win32 error). That says
                # nothing about the pipe, so the working session stays; only the target's exit
                # or reuse, or a transport failure, ends it.
                return client
            client.invalidate(error, "exited")
            return None
        return client

    def expired_by_idle(self, identity: ProcessIdentity) -> bool:
        """Whether the last session of this process run ended because the agent dropped it for
        being idle (and nothing since attached or detached it).

        A session that ended for any other reason (the process exited, a transport failure, a
        detach) is not idle expiry, so the runtime does not attach again behind the caller's back.
        """
        with self._lock:
            entry = self._entries.get(identity)
            return (
                entry is not None
                and entry.client is None
                and entry.done.is_set()
                and entry.idle_expired
            )

    def event_waiter(self, client: InspectorClient) -> EventWaiter | None:
        if "events" not in client.session.features:
            return None
        with self._lock:
            entry = next((item for item in self._entries.values() if item.client is client), None)
            if entry is None or client.session.state != "ready":
                return None
            if entry.waiter is None:
                entry.waiter = EventWaiter(client, {"treeChanged", "windowOpened", "windowClosed"})
            return entry.waiter

    def clients_for_pids(self, pids: set[int]) -> list[InspectorClient]:
        """The inspectors attached to these processes now; attaches to none."""
        with self._lock:
            return [
                entry.client
                for identity, entry in self._entries.items()
                if identity.pid in pids and entry.client is not None
            ]

    def event_waiter_for_pids(self, pids: set[int]) -> EventWaiter | None:
        for client in self.clients_for_pids(pids):
            waiter = self.event_waiter(client)
            if waiter is not None:
                return waiter
        return None

    def failure(self, identity: ProcessIdentity) -> InspectorError | None:
        with self._lock:
            entry = self._entries.get(identity)
            return entry.error if entry else None

    def status(self, identity: ProcessIdentity) -> Session:
        self.get(identity)
        with self._lock:
            entry = self._entries.get(identity)
            session = (
                entry.client.session
                if entry is not None and entry.client is not None
                else (
                    entry.session
                    if entry is not None
                    else Session("detached", identity, "detached", 1, 0, ())
                )
            )
        refreshed = _disconnected_session(session)
        if refreshed is not session:
            with self._lock:
                if entry is not None and self._entries.get(identity) is entry:
                    if entry.client is not None and entry.client.session is session:
                        entry.client.session = refreshed
                    if entry.session is session:
                        entry.session = refreshed
        return refreshed

    def detach(self, session_id: str) -> None:
        with self._lock:
            entry = next(
                (item for item in self._entries.values() if item.session.session_id == session_id),
                None,
            )
            if entry is None:
                return
            entry.cancel.set()
            client = entry.client
            if client is not None:
                entry.session = replace(client.session, state="detaching")
        if entry.waiter is not None:
            entry.waiter.close()
        if client is not None:
            client.close()
        elif not entry.done.is_set():
            entry.done.wait(10.0)

    def close_all(self) -> None:
        with self._lock:
            entries = tuple(self._entries.values())
            self._entries.clear()
            for entry in entries:
                entry.cancel.set()
        for entry in entries:
            if entry.waiter is not None:
                entry.waiter.close()
            if entry.client is not None:
                entry.client.close()
            elif not entry.done.is_set():
                entry.done.wait(10.0)

    def remove(self, identity: ProcessIdentity) -> None:
        """Cancel and release one process run, including its registry entry."""
        with self._lock:
            entry = self._entries.pop(identity, None)
            if entry is None:
                return
            entry.cancel.set()
            client = entry.client
        if entry.waiter is not None:
            entry.waiter.close()
        if client is not None:
            client.close()
        elif not entry.done.is_set():
            entry.done.wait(10.0)
