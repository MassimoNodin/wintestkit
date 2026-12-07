"""Authenticated inspector requests, deadlines, and session-scoped DTOs."""

from __future__ import annotations

import csv
import logging
import math
import os
import queue
import threading
import time
import weakref
from collections import deque
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import islice
from typing import Any, Literal, cast

from wintestkit import effects
from wintestkit.errors import (
    InspectorDeadlineError,
    InspectorError,
    InspectorLimitError,
    InspectorReadError,
    InspectorUnavailableError,
    WriteDeniedError,
    WriteRateExceededError,
)
from wintestkit.inspector.handouts import attach, object_refs, owner_of, wire_keys
from wintestkit.inspector.models import (
    ERROR_CODES,
    ActResult,
    BindingInfo,
    CandidateResult,
    ElementState,
    EventsEventParams,
    EventsNotification,
    HelloResult,
    ItemMatch,
    ItemsResult,
    Locator,
    ManagedNode,
    Mapping,
    Member,
    MemberEvent,
    MethodMetadata,
    ObjectRef,
    Page,
    PathValue,
    ProcessFacts,
    QueryFindAllResult,
    QueryFindResult,
    RealizeResult,
    ReleaseItem,
    ReleaseParams,
    ReleaseResult,
    ResourceResult,
    Session,
    StylingResult,
    Value,
    WaitCondition,
    WaitResult,
    WriteAudit,
    parse_path,
)
from wintestkit.inspector.models import array_value as _array
from wintestkit.inspector.models import bool_value as _bool
from wintestkit.inspector.models import choice_value as _choice
from wintestkit.inspector.models import identifier_value as _identifier
from wintestkit.inspector.models import integer_value as _int
from wintestkit.inspector.models import key_value as _key
from wintestkit.inspector.models import object_value as _obj
from wintestkit.inspector.models import runtime_id_value as _runtime_id
from wintestkit.inspector.models import scalar_value as _scalar
from wintestkit.inspector.models import string_value as _str
from wintestkit.inspector.paths import ManagedPath, PathSegment
from wintestkit.inspector.transport import ByteTransport, read_frame, write_frame


@dataclass(frozen=True)
class FocusResult:
    ref: ObjectRef
    is_password: bool
    classified: bool
    within_scope: bool


@dataclass(frozen=True)
class HitTestResult:
    handle: ObjectRef
    path: tuple[ManagedNode, ...] | None = None
    inner_element: dict[str, str] | None = None


_trace_lock = threading.Lock()


def _write_scalar(value: object) -> str | bool | int | float:
    scalar = _scalar(value)
    if type(scalar) is int and not -(2**63) <= scalar <= 2**63 - 1:
        raise ValueError("Invalid write integer")
    return scalar


def validate_spy_arguments(arguments: object) -> list[dict[str, object]]:
    if not isinstance(arguments, (list, tuple)):
        raise ValueError("Invalid arguments")
    arguments = cast("Sequence[object]", arguments)
    if len(arguments) > 16:
        raise ValueError("Invalid arguments")
    values: list[dict[str, object]] = []
    for arg in arguments:
        if not isinstance(arg, dict):
            raise ValueError("Invalid argument")
        item = cast(dict[str, object], arg)
        if set(item) not in ({"type", "value"}, {"type", "enum"}, {"type", "null"}):
            raise ValueError("Invalid argument")
        arg_type = _str(item["type"], 1024)
        kind = next(key for key in item if key != "type")
        raw = item[kind]
        if kind == "null":
            if raw is not True:
                raise ValueError("Invalid null")
        elif kind == "enum":
            if isinstance(raw, str):
                _str(raw, 4096, empty=True)
            else:
                _int(raw, -(2**63), 2**63 - 1)
        else:
            _write_scalar(raw)
        values.append({"type": arg_type, kind: raw})
    return values


def _error_kind(code: str, details: object = None) -> InspectorError:
    if code == "writeDenied":
        return WriteDeniedError("Inspector request failed: writeDenied", code=code)
    if code == "writeRateExceeded":
        return WriteRateExceededError("Inspector request failed: writeRateExceeded", code=code)
    if code == "timeout" or (
        code == "limitExceeded"
        and isinstance(details, dict)
        and cast(dict[str, object], details).get("deadline") is True
    ):
        return InspectorDeadlineError(
            f"Inspector request failed: {code}",
            code=code,
            busy=code == "timeout"
            and isinstance(details, dict)
            and cast(dict[str, object], details).get("dispatcherBusy") is True,
        )
    if code == "valueUnreadable":
        status = (
            cast(dict[str, object], details).get("status") if isinstance(details, dict) else None
        )
        status = status if isinstance(status, str) else code
        return InspectorReadError(
            f"Inspector value unreadable: {status}", code=status, message_code=code
        )
    if code in {"busy", "limitExceeded"}:
        return InspectorLimitError(f"Inspector request failed: {code}", code=code)
    if code in {
        "unsupportedProtocol",
        "unsupportedTarget",
        "accessDenied",
        "authenticationFailed",
        "payloadMissing",
        "payloadMismatch",
        "injectionFailed",
        "injectionStalled",
        "bootstrapRejected",
        "agentNotStarted",
        "alreadyAttached",
        "notAttached",
        "attachFailed",
        "blockedByPolicy",
        "agentVersionMismatch",
        "processExited",
        "processReused",
        "sessionStale",
    }:
        return InspectorUnavailableError(f"Inspector request failed: {code}", code=code)
    return InspectorError(f"Inspector request failed: {code}", code=code)


def _error(code: str, details: object = None) -> InspectorError:
    result = _error_kind(code, details)
    if isinstance(details, dict):
        technical = result.details["technical"]
        result.details = cast(dict[str, object], details).copy()
        result.details["technical"] = technical
    return result


def _response(value: object) -> tuple[int, object, InspectorError | None]:
    data = _obj(value, "id", "result error")
    request_id = _int(data["id"], 1)
    if ("result" in data) == ("error" in data):
        raise ValueError("Invalid response envelope")
    if "error" not in data:
        return request_id, data["result"], None
    error = _obj(data["error"], "code message", "details")
    code = _choice(error["code"], ERROR_CODES)
    if not isinstance(error["message"], str) or len(error["message"]) > 1024:
        raise ValueError("Invalid error message")
    if "details" in error and not isinstance(error["details"], dict):
        raise ValueError("Invalid error details")
    details = error.get("details")
    result = _error(code, details)
    if code in {"timeout", "dispatcherUnavailable", "busy"} and isinstance(details, dict):
        result.details = {}
        raw = cast(dict[str, object], details)
        reason = raw.get("reason")
        if reason in ("queueWait", "workTimeout", "earlierWorkRunning"):
            result.details["reason"] = reason
        for key in ("queuedMs", "ranMs", "runningForMs"):
            value = raw.get(key)
            if type(value) is int and value >= 0:
                result.details[key] = value
        for key in ("runningMethod", "runningObjectId"):
            if isinstance(raw.get(key), str):
                result.details[key] = raw[key]
        for key in ("escalated", "dispatcherBusy"):
            if isinstance(raw.get(key), bool):
                result.details[key] = raw[key]
    result.details["agentMessage"] = error["message"]
    # An unreadable value's technical text names its status (redacted, truncated); keep it.
    if code != "valueUnreadable":
        result.details["technical"] = error["message"]
    if code in {"timeout", "dispatcherUnavailable", "busy"}:
        from wintestkit.inspector.hints import inspector_error_hint

        result.set_next_step(inspector_error_hint(code, result.details))
    if isinstance(details, dict) and "audit" in details:
        result.audit = WriteAudit.from_json(cast(dict[str, object], details)["audit"])
    return request_id, None, result


@dataclass(frozen=True)
class ReleaseOutcome:
    """What a ``release`` did: objects whose lease ended, and objects released more than held."""

    released: int
    over_released: int


@dataclass
class _Pending:
    event: threading.Event
    result: object = None
    error: InspectorError | None = None
    request_id: int = 0
    method: str = ""


class EventSubscription:
    """A session-scoped stream. A sequence gap or overflow requires a rescan."""

    def __init__(self, subscription_id: str) -> None:
        self.subscription_id = subscription_id
        self.events: queue.Queue[EventsEventParams] = queue.Queue()
        self.closed = threading.Event()
        self._sequence = 0
        self._event_lock = threading.Lock()
        self._rescans: deque[tuple[bool, bool]] = deque()
        self.sequence_gap = False
        self.overflow = False

    def receive(self, event: EventsEventParams) -> None:
        with self._event_lock:
            gap = event.sequence != self._sequence + 1
            overflow = event.kind == "overflow"
            self._sequence = event.sequence
            if gap or overflow:
                self._rescans.append((gap, overflow))
                self.sequence_gap |= gap
                self.overflow |= overflow
            self.events.put_nowait(event)

    def consume_rescan(self) -> bool:
        with self._event_lock:
            if not self._rescans:
                return False
            self._rescans.popleft()
            self.sequence_gap = any(gap for gap, _ in self._rescans)
            self.overflow = any(overflow for _, overflow in self._rescans)
            while True:
                try:
                    self.events.get_nowait()
                except queue.Empty:
                    break
            return True


def _client_deadline(message: str) -> InspectorDeadlineError:
    error = InspectorDeadlineError(message, code="timeout")
    error.details["reason"] = "clientDeadline"
    return error


class InspectorThreadError(RuntimeError):
    """A pipe request was attempted on the inspector's own reader thread.

    The reader thread is the only thread that can deliver a response, so a request issued from
    it (a finalizer, ``__del__``, or an event callback) could never complete. This is a
    programming error, not an inspector failure, so it is deliberately not an ``InspectorError``.
    """


MAX_RELEASE_BATCH = 256
"""The protocol limit on objects in one ``release`` request."""

MAX_RELEASE_COUNT = 1_000_000
"""The protocol limit on the hand-outs of one object in a ``release`` request."""

_PENDING_RELEASE_LIMIT = 65_536
"""Objects queued for release before the oldest are discarded (the agent expires them)."""

_RELEASE_BATCH_TIMEOUT = 0.25
_RELEASE_FLUSH_BUDGET = 0.25
"""The most extra latency a flush adds after a caller's own request has finished."""
_RELEASE_BACKOFF = 1.0
"""How long flushing pauses after a failed batch, so a busy target is not pestered."""
_ABANDONED_LIMIT = 256
_TRACE_LOCK_WAIT = 0.05

IDLE_SESSION_SECONDS = 300.0
"""How long the agent keeps a session that receives no request."""

_IDLE_READ_SECONDS = IDLE_SESSION_SECONDS + 1
"""The reader gives up a second after the agent would have dropped the session itself."""

_IDLE_TOLERANCE = 10.0
"""A pipe that closes this close to the idle limit, or later, is taken as the agent's drop."""

# Patched by unit tests that fake the passing of minutes.
_clock: Callable[[], float] = time.monotonic


class InspectorClient:
    """One authenticated pipe session.

    When a session ends
    --------------------
    Only a lost or corrupted transport ends a session (``invalidate``):

    * the pipe closes, errors or the idle read deadline passes (``sessionStale``). When that
      happens after the session had no request for about ``IDLE_SESSION_SECONDS`` it is the
      agent's own idle expiry: ``idle_expired`` is set and the runtime attaches again on demand;
    * a frame, response or subscription is malformed, or a response carries an ID that was
      never issued (a protocol violation);
    * a request frame cannot be written (a partial frame would desynchronise the stream);
    * a response fails validation in ``_parse``;
    * the caller detaches, or the process exits or is reused (``close``, the registry).

    Everything below is ordinary and leaves the session open: one request timing out (it is
    cancelled and its ID abandoned), a *late* response to an abandoned request (matched by ID
    and discarded, even after the abandoned-ID bookkeeping evicted the entry), an error response
    of any code, and any failure of a deferred object release.

    Threading rules
    ---------------
    The reader thread only reads, matches responses and hands events to subscriptions. It never
    issues a request (``_request`` raises ``InspectorThreadError`` there), and no code that can
    run inside garbage collection touches the pipe or a client lock: lease finalizers only call
    ``_hand_out_died``, which appends to a ``deque``. Queued counts are sent in batches by
    ``flush_releases`` on an ordinary caller's thread once its own request has finished.
    """

    def __init__(
        self,
        transport: ByteTransport,
        session: Session,
        *,
        request_timeout: float = 2.0,
        on_closed: Callable[[InspectorClient], None] | None = None,
        spy_invoke_capability: str | None = None,
    ) -> None:
        if not 0 < request_timeout <= 2:
            raise ValueError("Request timeout must be between zero and two seconds")
        self._transport = transport
        self.hello: HelloResult | None = None
        self.session = session
        self._request_timeout = request_timeout
        self._on_closed = on_closed
        self.__spy_invoke_capability = spy_invoke_capability
        self._app: str | None = None
        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._pending: dict[int, _Pending] = {}
        self._subscriptions: dict[str, EventSubscription] = {}
        # Request IDs whose caller gave up. Their late responses are matched by ID and dropped.
        self._abandoned: dict[int, None] = {}
        # Responses with an ID at or below this may belong to an evicted abandoned entry.
        self._stale_through = 1
        self._next_id = 2
        # Hand-outs whose owner died, as ((object id, generation), count). Filled from finalizers,
        # so only deque.append touches it there: it is atomic and takes no lock, which makes it
        # safe at any allocation point. Ordinary threads fold it into ``_pending`` under
        # ``_ledger_lock``; a finalizer never takes that lock.
        self._dead: deque[tuple[tuple[str, int], int]] = deque(maxlen=_PENDING_RELEASE_LIMIT)
        self._release_pending: dict[tuple[str, int], int] = {}
        self._ledger_lock = threading.Lock()
        # Queued releases that a response just handed out again, kept for the thread that is about
        # to parse that response: its new references take them over (see ``_reserve``).
        self._reserved = threading.local()
        self._release_flush_lock = threading.Lock()
        self._release_backoff_until = 0.0
        self.releases_sent = 0
        self.release_failures = 0
        self.releases_dropped = 0
        #: Objects the agent reported as released more often than they were handed out.
        self.over_releases = 0
        #: Hand-outs this client took ownership of (every object handle it parsed).
        self.hand_outs_owned = 0
        self._closed = False
        self._closing_session = False
        self._last_request = _clock()
        #: Set when the session ended because the agent dropped it for being idle.
        self.idle_expired = False
        self._reader = threading.Thread(
            target=self._read_responses, name="WinTestKit inspector pipe", daemon=True
        )
        self._reader.start()

    @classmethod
    def authenticate(
        cls,
        transport: ByteTransport,
        facts: ProcessFacts,
        session_id: str,
        token: str,
        agent_version: str,
        *,
        deadline: float,
        request_timeout: float = 2.0,
        on_closed: Callable[[InspectorClient], None] | None = None,
        spy_invoke_capability: str | None = None,
        check_agent: Callable[[HelloResult], None] | None = None,
    ) -> InspectorClient:
        try:
            write_frame(
                transport,
                {
                    "id": 1,
                    "method": "session.hello",
                    "params": {
                        "protocolMajor": 2,
                        "protocolMinor": 0,
                        "sessionId": session_id,
                        "token": token,
                        "process": facts.identity.to_json(),
                    },
                },
                deadline,
            )
            response_id, result, error = _response(read_frame(transport, deadline))
            if response_id != 1:
                raise ValueError("Mismatched hello response ID")
            if error is not None:
                raise error
            hello = HelloResult.from_json(result)
            if hello.process != facts.identity:
                raise InspectorUnavailableError(
                    "Inspector hello process identity mismatch", code="processReused"
                )
            if hello.agent_version != agent_version:
                from wintestkit.inspector.messages import version_mismatch_title

                raise InspectorUnavailableError(
                    "Inspector agent version mismatch; restart the application",
                    code="agentVersionMismatch",
                    title=version_mismatch_title(hello.agent_version, agent_version),
                )
            if check_agent is not None:
                check_agent(hello)
            expected_tfm = {
                "net48": "net48",
                "net8": "net8.0-windows",
                "net10": "net10.0-windows",
            }.get(facts.runtime or "")
            expected_major = {"net48": "4", "net8": "8", "net10": "10"}.get(facts.runtime or "")
            if (
                hello.tfm != expected_tfm
                or hello.architecture != facts.architecture
                or hello.runtime_version.split(".")[0] != expected_major
            ):
                raise InspectorUnavailableError(
                    "Inspector hello runtime or architecture mismatch", code="unsupportedTarget"
                )
            session = Session(
                session_id,
                facts.identity,
                "ready",
                2,
                0,
                hello.features,
                hello.runtime_version,
                hello.architecture,
                hello.agent_version,
            )
            client = cls(
                transport,
                session,
                request_timeout=request_timeout,
                on_closed=on_closed,
                spy_invoke_capability=spy_invoke_capability,
            )
            client.hello = hello
            return client
        except InspectorError:
            transport.close()
            raise
        except TimeoutError as error:
            transport.close()
            raise InspectorUnavailableError("Inspector hello timed out", code="timeout") from error
        except (ValueError, TypeError, OverflowError, EOFError, OSError, UnicodeError) as error:
            transport.close()
            raise InspectorUnavailableError(
                "Invalid or unavailable inspector hello", code="authenticationFailed"
            ) from error
        except BaseException:
            transport.close()
            raise

    def _app_name(self) -> str:
        """The application's display name, found once and kept for this session."""
        if self._app is None:
            from wintestkit.inspector.messages import process_app

            name = process_app(self.session.process.pid)
            if name == "the application":
                return name
            self._app = name
        return self._app

    def invalidate(self, error: InspectorError, state: str = "faulted") -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self.session = replace(self.session, state=state, error=error.code)
            # The agent discards a session's leases with it, so queued releases are moot.
            self.releases_dropped += len(self._dead) + len(self._release_pending)
            self._dead.clear()
            self._release_pending.clear()
            pending = tuple(self._pending.values())
            self._pending.clear()
            for subscription in self._subscriptions.values():
                subscription.closed.set()
            self._subscriptions.clear()
            for entry in pending:
                entry.error = error
                entry.event.set()
        self._transport.close()
        if self._on_closed is not None:
            self._on_closed(self)

    def _read_responses(self) -> None:
        try:
            while True:
                frame: object = read_frame(self._transport, time.monotonic() + _IDLE_READ_SECONDS)
                if isinstance(frame, dict) and "id" not in frame:
                    notification = EventsNotification.from_json(
                        cast(dict[str, object], frame)
                    ).params
                    with self._lock:
                        subscription = self._subscriptions.get(notification.subscription_id)
                        if subscription is not None:
                            subscription.receive(notification)
                    continue
                request_id, result, error = _response(cast(object, frame))
                with self._lock:
                    if request_id in self._abandoned:
                        # A late answer to a request whose caller timed out: not a desync.
                        del self._abandoned[request_id]
                        continue
                    pending = self._pending.pop(request_id, None)
                    if pending is None:
                        if 1 < request_id <= self._stale_through:
                            continue  # late answer whose abandoned entry was evicted
                        raise ValueError("Response ID is not outstanding")
                    if pending.method == "events.subscribe" and error is None:
                        data = _obj(result, "subscriptionId")
                        subscription_id = _identifier(data["subscriptionId"])
                        if subscription_id in self._subscriptions:
                            raise ValueError("Duplicate subscription ID")
                        self._subscriptions[subscription_id] = EventSubscription(subscription_id)
                    pending.result = result
                    if error is not None:
                        error.method = pending.method
                    pending.error = error
                    pending.event.set()
        except TimeoutError:
            self.idle_expired = True
            self.invalidate(
                InspectorUnavailableError("Inspector session became idle", code="sessionStale")
            )
        except (ValueError, EOFError, OSError, UnicodeError):
            # The agent drops an idle session by closing its pipe, which looks like any other
            # lost connection; only the time since the last request tells the two apart.
            if (
                not self._closing_session
                and _clock() - self._last_request >= IDLE_SESSION_SECONDS - _IDLE_TOLERANCE
            ):
                self.idle_expired = True
            if self._closing_session:
                self.invalidate(
                    InspectorUnavailableError("Inspector session detached", code="notAttached"),
                    "detached",
                )
            else:
                self.invalidate(
                    InspectorUnavailableError(
                        "Inspector connection closed or returned invalid data", code="sessionStale"
                    )
                )

    def _send(
        self, method: str, params: dict[str, object], deadline: float, *, discard: bool = False
    ) -> _Pending:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self._write_lock.acquire(timeout=max(0, remaining)):
            raise _client_deadline("Inspector request deadline expired")
        entry = _Pending(threading.Event(), method=method)
        try:
            with self._lock:
                if self._closed:
                    raise InspectorUnavailableError(
                        "Inspector session is not ready", code="sessionStale"
                    )
                if len(self._pending) >= 16:
                    raise InspectorLimitError("Inspector request queue is full", code="busy")
                request_id = self._next_id
                self._next_id += 1
                self._last_request = _clock()
                if discard:
                    self._abandon(request_id)
                else:
                    self._pending[request_id] = entry
            if deadline - time.monotonic() < 0.05:
                with self._lock:
                    self._pending.pop(request_id, None)
                    self._abandoned.pop(request_id, None)
                raise _client_deadline("Inspector request deadline expired")
            try:
                if "timeoutMs" in params:
                    remaining_ms = int((deadline - time.monotonic()) * 1000)
                    params = {
                        **params,
                        "timeoutMs": min(
                            _int(params["timeoutMs"], 1, 2000),
                            max(1, remaining_ms - 300),
                            max(1, int(self._request_timeout * 1000) - 300),
                        ),
                    }
                write_frame(
                    self._transport,
                    {"id": request_id, "method": method, "params": params},
                    max(deadline, time.monotonic() + 0.5),
                )
            except TimeoutError as error:
                self.invalidate(
                    InspectorUnavailableError("Inspector pipe write failed", code="sessionStale")
                )
                raise _client_deadline("Inspector pipe write timed out") from error
            except (ValueError, EOFError, OSError, UnicodeError) as error:
                self.invalidate(
                    InspectorUnavailableError("Inspector pipe write failed", code="sessionStale")
                )
                raise InspectorUnavailableError(
                    "Inspector pipe write failed", code="sessionStale"
                ) from error
            entry.request_id = request_id
            return entry
        finally:
            self._write_lock.release()

    def _abandon(self, request_id: int) -> None:
        """Remember an ID whose response is no longer awaited. Call with ``_lock`` held."""
        self._abandoned[request_id] = None
        while len(self._abandoned) > _ABANDONED_LIMIT:
            evicted = next(iter(self._abandoned))
            del self._abandoned[evicted]
            self._stale_through = max(self._stale_through, evicted)

    def _cancel(self, request_id: int) -> None:
        with suppress(InspectorError):
            self._send(
                "request.cancel", {"requestId": request_id}, time.monotonic() + 0.25, discard=True
            )

    def _request(self, method: str, params: dict[str, object], deadline: float) -> object:
        try:
            result = self._request_now(method, params, deadline)
            if method not in ("release", "session.close"):
                self._reserve(result)
            return result
        finally:
            if method not in ("release", "session.close"):
                # After the caller's own answer is in hand, so its latency is unaffected.
                self.flush_releases()

    def _request_now(self, method: str, params: dict[str, object], deadline: float) -> object:
        if threading.current_thread() is self._reader:
            raise InspectorThreadError(
                f"Inspector request {method} was issued on the inspector reader thread; "
                "it can never be answered. Finalizers and callbacks must queue work instead."
            )
        start = time.monotonic()
        trace_path = os.environ.get("WTK_INSPECTOR_TRACE")
        outcome = "ok"
        diagnostic_details: dict[str, object] = {}
        retries = 0
        limit_retried = False
        # A request that may act on the application counts as an effect from the moment it is sent;
        # an objectStale answer proves the agent refused it before doing anything.
        side_effect = method.startswith(("act.", "write.")) or method == "spy.invoke"
        if side_effect:
            effects.mark()
        retryable = (
            method
            in {
                "roots",
                "children",
                "members",
                "members.items",
                "members.styling",
                "members.resource",
                "members.events",
                "read",
                "spy.fieldRead",
                "spy.methods",
                "bindings",
                "element.resolve",
                "element.readBatch",
                "state.get",
                "wait.until",
                "hitTest",
            }
            or method.startswith("query.")
            or (method.startswith("act.") and method != "act.realizeItem")
        )
        try:
            deadline = min(deadline, start + self._request_timeout + 0.25)
            while True:
                entry = self._send(method, params, deadline)
                if not entry.event.wait(max(0, deadline - time.monotonic())):
                    request_id = entry.request_id
                    with self._lock:
                        if self._pending.pop(request_id, None) is not None:
                            self._abandon(request_id)
                            threading.Thread(
                                target=self._cancel,
                                args=(request_id,),
                                name="WinTestKit inspector cancel",
                                daemon=True,
                            ).start()
                            raise _client_deadline("Inspector request deadline expired")
                if (
                    isinstance(entry.error, InspectorDeadlineError)
                    and entry.error.busy
                    and retryable
                ):
                    with self._lock:
                        if self._closed:
                            raise InspectorUnavailableError(
                                "Inspector session is not ready", code="sessionStale"
                            )
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.05:
                        if remaining > 0:
                            time.sleep(remaining)
                        with self._lock:
                            if self._closed:
                                raise InspectorUnavailableError(
                                    "Inspector session is not ready", code="sessionStale"
                                )
                        raise entry.error
                    retries += 1
                    time.sleep(min(0.05, remaining))
                    with self._lock:
                        if self._closed:
                            raise InspectorUnavailableError(
                                "Inspector session is not ready", code="sessionStale"
                            )
                    remaining = deadline - time.monotonic()
                    if remaining < 0.05:
                        if remaining > 0:
                            time.sleep(remaining)
                        raise entry.error
                    continue
                if (
                    isinstance(entry.error, InspectorDeadlineError)
                    and entry.error.busy
                    and not retryable
                ):
                    entry.error.busy = False
                    raise entry.error
                if (
                    type(entry.error) is InspectorLimitError
                    and "continuation" not in params
                    and entry.error.code == "limitExceeded"
                    and retryable
                    and not side_effect
                    and not limit_retried
                    and deadline - time.monotonic() > 0.05
                ):
                    limit_retried = True
                    time.sleep(0.05)
                    continue
                if entry.error is not None:
                    raise entry.error
                return entry.result
        except InspectorDeadlineError as error:
            diagnostic_details = error.details
            outcome = error.code if error.code in ERROR_CODES else "timeout"
            wrapped = InspectorDeadlineError(
                f"Inspector request {method} timed out "
                f"(budget={max(0, deadline - start):g}s, "
                f"inspector.request_timeout={self._request_timeout:g}s)"
                + ("; target's UI thread stayed busy" if error.busy else ""),
                code=error.code,
                busy=error.busy,
            )
            wrapped.audit = error.audit
            technical = wrapped.details["technical"]
            wrapped.details = error.details.copy()
            wrapped.details["technical"] = technical
            wrapped.method = error.method or method
            wrapped.adopt_message(error)
            wrapped.set_app(self._app_name())
            raise wrapped from error
        except InspectorError as error:
            error.set_app(self._app_name())
            diagnostic_details = error.details
            outcome = error.code if error.code in ERROR_CODES else "error"
            if side_effect and error.code == "objectStale":
                effects.unmark()
            raise
        except Exception:
            outcome = "error"
            raise
        finally:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            if elapsed_ms >= 1000 or outcome in {
                "timeout",
                "dispatcherUnavailable",
                "clientDeadline",
            }:
                fields = {
                    key: diagnostic_details[key]
                    for key in ("queuedMs", "ranMs", "runningForMs", "runningMethod", "escalated")
                    if key in diagnostic_details
                }
                logging.getLogger(__name__).info(
                    "Inspector request method=%s objectId=%s elapsedMs=%d outcome=%s details=%s",
                    method,
                    params.get("objectId"),
                    elapsed_ms,
                    outcome,
                    fields,
                )
            if trace_path and _trace_lock.acquire(timeout=_TRACE_LOCK_WAIT):
                # Bounded: a tracing hiccup must never stall or deadlock a request.
                try:
                    with (
                        suppress(OSError, csv.Error),
                        open(trace_path, "a", encoding="utf-8", newline="") as trace,
                    ):
                        csv.writer(trace).writerow(
                            (
                                datetime.now(UTC).isoformat(),
                                method,
                                f"{time.monotonic() - start:.6f}",
                                f"{outcome};retries={retries}" if retries else outcome,
                            )
                        )
                finally:
                    _trace_lock.release()

    def _parse(self, parser: Callable[[object], Any], value: object) -> Any:
        try:
            result = parser(value)
        except (ValueError, TypeError, OverflowError, UnicodeError) as error:
            self.invalidate(
                InspectorUnavailableError(
                    "Invalid inspector response", code="sessionStale", internal=True
                )
            )
            raise InspectorUnavailableError(
                "Invalid inspector response", code="sessionStale", internal=True
            ) from error
        # Every object handle in the response was counted by the agent; own them before anyone
        # else can see the result.
        return self.own_hand_outs(result)

    def _feature(self, *names: str) -> None:
        if not set(names) <= set(self.session.features):
            failure = InspectorUnavailableError(
                "Inspector agent does not support this operation",
                code="unsupportedTarget",
                title="The inspector inside {app} doesn't support this.",
                next_step="Close {app} and start it again.",
                actions=("closeApp", "restartApp", "details"),
            )
            failure.set_app(self._app_name())
            raise failure

    def subscribe(self, kinds: Sequence[str], *, deadline: float) -> EventSubscription:
        self._feature("events")
        selected = tuple(kinds)
        if (
            not 1 <= len(selected) <= 3
            or len(set(selected)) != len(selected)
            or not set(selected) <= {"windowOpened", "windowClosed", "treeChanged"}
        ):
            raise ValueError("Invalid event kinds")
        result = self._request("events.subscribe", {"kinds": list(selected)}, deadline)
        subscription_id = self._parse(
            lambda value: _identifier(_obj(value, "subscriptionId")["subscriptionId"]), result
        )
        with self._lock:
            subscription = self._subscriptions.get(subscription_id)
            if subscription is None:
                raise InspectorUnavailableError("Inspector session closed", code="sessionStale")
            return subscription

    def unsubscribe(self, subscription_id: str, *, deadline: float) -> bool:
        self._feature("events")
        subscription_id = _identifier(subscription_id)
        result = self._request("events.unsubscribe", {"subscriptionId": subscription_id}, deadline)
        unsubscribed = self._parse(
            lambda value: _bool(_obj(value, "unsubscribed")["unsubscribed"]), result
        )
        with self._lock:
            subscription = self._subscriptions.pop(subscription_id, None)
            if subscription is not None:
                subscription.closed.set()
        return bool(unsubscribed)

    def _path_features(self, paths: Sequence[Sequence[PathSegment]]) -> None:
        for path in paths:
            for segment in path:
                if segment.kind == "uia":
                    continue
                self._feature(
                    {
                        "type": "typeMetadata",
                        "dependency": "dependencyProperties",
                        "property": "clrMembers",
                        "field": "clrMembers",
                        "object": "clrMembers",
                    }[segment.kind]
                )

    def _object_ref(self, reference: ObjectRef | None) -> None:
        if reference is not None and reference.session_id != self.session.session_id:
            raise ValueError("Object belongs to another session")

    def _mapping(self, value: object) -> Mapping:
        result = Mapping.from_json(value)
        if result.process != self.session.process:
            raise ValueError("Mapping belongs to another process")
        self._object_ref(result.object_ref)
        return result

    def _value(self, value: Value) -> None:
        self._object_ref(value.object_ref)
        self._object_ref(value.cycle_to)

    def resolve(
        self, runtime_id: tuple[int, ...], native_window_handle: int | None, *, deadline: float
    ) -> Mapping:
        self._feature("exactUiaMapping")
        try:
            expected = _runtime_id(list(runtime_id))
            params: dict[str, object] = {"runtimeId": list(expected)}
            if native_window_handle is not None:
                params["nativeWindowHandle"] = _int(
                    native_window_handle, -9_223_372_036_854_775_808
                )
        except ValueError as error:
            raise InspectorError("Invalid UIA identity", code="invalidParams") from error

        def parse(value: object) -> Mapping:
            result = self._mapping(value)
            if result.runtime_id != expected:
                raise ValueError("Mismatched mapping identity")
            return result

        return self._parse(parse, self._request("element.resolve", params, deadline))

    def _timed_params(self, timeout_ms: int, deadline: float) -> int:
        try:
            requested = _int(timeout_ms, 1, 2000)
        except (ValueError, TypeError) as error:
            raise InspectorError("Invalid request timeout", code="invalidParams") from error
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining < 1:
            raise _client_deadline("Inspector request deadline expired")
        return min(requested, remaining)

    def _query(
        self,
        method: str,
        locator: Locator,
        timeout_ms: int,
        deadline: float,
        continuation: str | None = None,
    ) -> object:
        self._feature("query")
        self._object_ref(locator.scope.handle)
        try:
            wire = Locator.from_json(locator.to_json()).to_json()
        except (ValueError, TypeError) as error:
            raise InspectorError("Invalid query locator", code="invalidParams") from error
        params: dict[str, object] = {
            "locator": wire,
            "timeoutMs": self._timed_params(timeout_ms, deadline),
        }
        if continuation is not None:
            params["continuation"] = continuation
        return self._request(method, params, deadline)

    def query_find(self, locator: Locator, *, timeout_ms: int, deadline: float) -> QueryFindResult:
        def parse(value: object) -> QueryFindResult:
            result = QueryFindResult.from_json(value)
            self._object_ref(result.match)
            return result

        return self._parse(parse, self._query("query.find", locator, timeout_ms, deadline))

    def query_find_all(
        self, locator: Locator, *, timeout_ms: int, deadline: float
    ) -> QueryFindAllResult:
        """Search the tree, resuming a traversal the agent had to pause until ``deadline``.

        The result is complete, or holds the matches found up to the match limit, or (when the
        deadline passed first) is incomplete and still carries its ``continuation`` token.
        """

        def parse(value: object) -> QueryFindAllResult:
            result = QueryFindAllResult.from_json(value)
            if len(result.matches) > locator.limit:
                raise ValueError("Too many matches")
            for match in result.matches:
                self._object_ref(match)
            return result

        # Leave room for the reply: the agent stops at its own budget, which must end before
        # the client gives up on the request.
        limit_ms = int(self._request_timeout * 1000)
        budget_ms = max(1, min(timeout_ms, max(limit_ms * 3 // 4, limit_ms - 500)))
        continuation: str | None = None
        while True:
            result = self._parse(
                parse,
                self._query("query.findAll", locator, budget_ms, deadline, continuation),
            )
            continuation = result.continuation
            if continuation is None or time.monotonic() >= deadline - 0.15:
                return result

    def wait_until(
        self, condition: WaitCondition, *, timeout_ms: int, deadline: float
    ) -> WaitResult:
        self._feature("waits")
        self._object_ref(condition.locator.scope.handle)
        try:
            wire = WaitCondition.from_json(condition.to_json()).to_json()
        except (ValueError, TypeError) as error:
            raise InspectorError("Invalid wait condition", code="invalidParams") from error

        def parse(value: object) -> WaitResult:
            result = WaitResult.from_json(value)
            self._object_ref(result.handle)
            if result.state is not None:
                self._object_ref(result.state.handle)
                if result.state.handle != result.handle:
                    raise ValueError("Mismatched state handle")
            return result

        return self._parse(
            parse,
            self._request(
                "wait.until",
                {"condition": wire, "timeoutMs": self._timed_params(timeout_ms, deadline)},
                deadline,
            ),
        )

    def focused(self, scope: ObjectRef | None = None, *, deadline: float) -> FocusResult | None:
        self._object_ref(scope)
        params: dict[str, object] = {"sessionId": self.session.session_id}
        if scope is not None:
            params["scope"] = {"objectId": scope.object_id, "generation": scope.generation}

        def parse(value: object) -> FocusResult | None:
            if value is None:
                return None
            data = _obj(value, "ref isPassword classified withinScope")
            ref = ObjectRef.from_json(data["ref"])
            self._object_ref(ref)
            return FocusResult(
                ref,
                _bool(data["isPassword"]),
                _bool(data["classified"]),
                _bool(data["withinScope"]),
            )

        return self._parse(parse, self._request("focus.current", params, deadline))

    def hit_test(
        self,
        native_window_handle: int,
        x: float,
        y: float,
        *,
        timeout_ms: int,
        deadline: float,
        include_path: bool = False,
        tree: Literal["objects"] | None = None,
    ) -> HitTestResult | None:
        """The object under a point; ``tree="objects"`` snaps a hit on a template part to its
        nearest visible ancestor and walks the path in the object tree."""
        self._feature("hitTest")

        def parse(value: object) -> HitTestResult:
            data = _obj(value, "handle", "path innerElement")
            reference = ObjectRef.from_json(data["handle"])
            self._object_ref(reference)
            path = _array(data["path"], self._node, 256) if "path" in data else None
            if include_path != (path is not None):
                raise ValueError("Unexpected hit test path")
            inner = None
            if "innerElement" in data:
                raw_inner = _obj(data["innerElement"], "type", "text")
                inner = {"type": _str(raw_inner["type"], 1024)}
                if "text" in raw_inner:
                    inner["text"] = _str(raw_inner["text"], 128, empty=True)
            return HitTestResult(reference, path, inner)

        try:
            result = self._request(
                "hitTest",
                {
                    "nativeWindowHandle": native_window_handle,
                    "point": {"x": x, "y": y},
                    **({"includePath": True} if include_path else {}),
                    **({"tree": tree} if tree is not None else {}),
                    "timeoutMs": self._timed_params(timeout_ms, deadline),
                },
                deadline,
            )
        except InspectorError as error:
            if error.code == "notFound":
                return None
            raise
        return self._parse(parse, result)

    def state_get(self, handle: ObjectRef, *, timeout_ms: int, deadline: float) -> ElementState:
        self._feature("geometry")
        self._object_ref(handle)

        def parse(value: object) -> ElementState:
            state = ElementState.from_json(_obj(value, "state")["state"])
            self._object_ref(state.handle)
            if state.handle != handle:
                raise ValueError("Mismatched state handle")
            return state

        return self._parse(
            parse,
            self._request(
                "state.get",
                {"handle": handle.to_json(), "timeoutMs": self._timed_params(timeout_ms, deadline)},
                deadline,
            ),
        )

    def _act(
        self,
        method: str,
        ref: ObjectRef,
        params: dict[str, object],
        timeout_ms: int,
        deadline: float,
    ) -> ActResult:
        self._feature("actions")
        self._object_ref(ref)
        try:
            handle = ObjectRef.from_json(ref.to_json()).to_json()
        except (ValueError, TypeError, AttributeError) as error:
            raise InspectorError("Invalid action handle", code="invalidParams") from error

        def parse(value: object) -> ActResult:
            result = ActResult.from_json(value)
            self._object_ref(result.handle)
            if result.handle != ref:
                raise ValueError("Mismatched action handle")
            return result

        return self._parse(
            parse,
            self._request(
                method,
                {"handle": handle, **params, "timeoutMs": self._timed_params(timeout_ms, deadline)},
                deadline,
            ),
        )

    def _write(
        self,
        method: str,
        ref: ObjectRef,
        member_key: str,
        params: dict[str, object],
        timeout_ms: int,
        deadline: float,
    ) -> tuple[WriteAudit, Value | None]:
        self._feature("writes")
        try:
            self._object_ref(ref)
            handle = ObjectRef.from_json(ref.to_json()).to_json()
            member = _key(member_key)
        except (ValueError, TypeError, AttributeError) as error:
            raise InspectorError("Invalid write target", code="invalidParams") from error

        def parse(value: object) -> tuple[WriteAudit, Value | None]:
            data = _obj(value, "audit result" if method == "write.call" else "audit")
            audit = WriteAudit.from_json(data["audit"])
            if audit.operation != method.removeprefix("write.") or audit.outcome != "performed":
                raise ValueError("Invalid write audit")
            return audit, Value.from_json(data["result"]) if method == "write.call" else None

        return self._parse(
            parse,
            self._request(
                method,
                {
                    "handle": handle,
                    "memberKey": member,
                    **params,
                    "timeoutMs": self._timed_params(timeout_ms, deadline),
                },
                deadline,
            ),
        )

    @property
    def _spy_invoke_available(self) -> bool:
        return self.__spy_invoke_capability is not None and not self._closed

    def _spy_invoke(
        self,
        ref: ObjectRef,
        member_key: str,
        arguments: Sequence[object],
        *,
        timeout_ms: int,
        deadline: float,
    ) -> tuple[WriteAudit, Value, str | None]:
        capability = self.__spy_invoke_capability
        if capability is None:
            unavailable = InspectorUnavailableError(
                "Spy invocation is unavailable",
                code="accessDenied",
                title="Calling members from the Spy isn't available for {app}.",
                next_step="Attach to {app} again from the Spy.",
                actions=("attach", "details"),
            )
            unavailable.set_app(self._app_name())
            raise unavailable
        try:
            self._object_ref(ref)
            handle = ObjectRef.from_json(ref.to_json()).to_json()
            member = _str(member_key, 8192)
            values = validate_spy_arguments(arguments)
        except (ValueError, TypeError, AttributeError, OverflowError) as error:
            raise InspectorError("Invalid Spy invocation", code="invalidParams") from error

        def parse(value: object) -> tuple[WriteAudit, Value, str | None]:
            data = _obj(value, "audit result", "text")
            audit = WriteAudit.from_json(data["audit"])
            if audit.operation != "call" or audit.outcome != "performed":
                raise ValueError("Invalid invocation audit")
            result = Value.from_json(data["result"])
            self._value(result)
            return audit, result, _str(data["text"], 4096, empty=True) if "text" in data else None

        return self._parse(
            parse,
            self._request(
                "spy.invoke",
                {
                    "capability": capability,
                    "handle": handle,
                    "memberKey": member,
                    "arguments": values,
                    "timeoutMs": self._timed_params(timeout_ms, deadline),
                },
                deadline,
            ),
        )

    def write_set_property(
        self,
        ref: ObjectRef,
        member_key: str,
        value: object,
        *,
        timeout_ms: int,
        deadline: float,
    ) -> WriteAudit:
        try:
            scalar = _write_scalar(value)
        except (ValueError, TypeError, OverflowError) as error:
            raise InspectorError(
                "Invalid write value",
                code="invalidParams",
                title="The value to write isn't valid.",
                next_step="Use text, a number, or true/false.",
            ) from error
        audit, _ = self._write(
            "write.setProperty", ref, member_key, {"value": scalar}, timeout_ms, deadline
        )
        return audit

    def write_call(
        self,
        ref: ObjectRef,
        member_key: str,
        arguments: Sequence[object],
        *,
        timeout_ms: int,
        deadline: float,
    ) -> tuple[WriteAudit, Value]:
        try:
            if not isinstance(arguments, (list, tuple)) or len(arguments) > 16:
                raise ValueError("Invalid arguments")
            from wintestkit.managed import encode_argument

            values = [encode_argument(value) for value in arguments]
            for item in values:
                if "value" in item:
                    _write_scalar(item["value"])
                elif "enum" in item:
                    _write_scalar(item["enum"])
                elif "handle" in item:
                    self._object_ref(ObjectRef.from_json(item["handle"]))
        except (ValueError, TypeError, OverflowError) as error:
            raise InspectorError(
                "Invalid write arguments",
                code="invalidParams",
                title="The call arguments aren't valid.",
                next_step="Pass up to 16 arguments made of text, numbers or true/false.",
            ) from error
        audit, result = self._write(
            "write.call", ref, member_key, {"arguments": values}, timeout_ms, deadline
        )
        assert result is not None
        return audit, result

    def act_realize_item(
        self,
        container_ref: ObjectRef,
        match: ItemMatch,
        *,
        max_items: int,
        timeout_ms: int,
        deadline: float,
    ) -> RealizeResult:
        self._feature("virtualItems")
        self._object_ref(container_ref)
        try:
            container = ObjectRef.from_json(container_ref.to_json()).to_json()
            item_match = ItemMatch.from_json(match.to_json()).to_json()
            maximum = _int(max_items, 1, 10000)
        except (ValueError, TypeError, AttributeError) as error:
            raise InspectorError("Invalid item search", code="invalidParams") from error

        def parse(value: object) -> RealizeResult:
            result = RealizeResult.from_json(value)
            self._object_ref(result.handle)
            return result

        return self._parse(
            parse,
            self._request(
                "act.realizeItem",
                {
                    "search": {"container": container, "match": item_match, "maxItems": maximum},
                    "timeoutMs": self._timed_params(timeout_ms, deadline),
                },
                deadline,
            ),
        )

    def act_focus(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.focus", ref, {}, timeout_ms, deadline)

    def act_bring_into_view(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.bringIntoView", ref, {}, timeout_ms, deadline)

    def act_scroll_into_view(
        self, ref: ObjectRef, *, timeout_ms: int, deadline: float
    ) -> ActResult:
        return self._act("act.scrollIntoView", ref, {}, timeout_ms, deadline)

    def act_invoke(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.invoke", ref, {}, timeout_ms, deadline)

    def act_toggle(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.toggle", ref, {}, timeout_ms, deadline)

    def act_expand(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.expand", ref, {}, timeout_ms, deadline)

    def act_collapse(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.collapse", ref, {}, timeout_ms, deadline)

    def act_select(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> ActResult:
        return self._act("act.select", ref, {}, timeout_ms, deadline)

    def act_set_value(
        self, ref: ObjectRef, value: str, *, timeout_ms: int, deadline: float
    ) -> ActResult:
        self._feature("actions")
        if (
            not isinstance(cast(object, value), str)
            or len(value) > 4096
            or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        ):
            raise InspectorError(
                "Invalid action value",
                code="invalidParams",
                title="The action value must be valid text.",
                next_step="Check the value argument and try again.",
            )
        return self._act("act.setValue", ref, {"value": value}, timeout_ms, deadline)

    def act_set_range(
        self, ref: ObjectRef, value: float, *, timeout_ms: int, deadline: float
    ) -> ActResult:
        self._feature("actions")
        if isinstance(value, bool) or not isinstance(cast(object, value), (int, float)):
            raise InspectorError(
                "Invalid range value",
                code="invalidParams",
                title="The range value must be a finite number.",
                next_step="Check the value argument and try again.",
            )
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise InspectorError(
                "Invalid range value",
                code="invalidParams",
                title="The range value must be a finite number.",
                next_step="Check the value argument and try again.",
            )
        return self._act("act.setRange", ref, {"value": value}, timeout_ms, deadline)

    def act_scroll(
        self, ref: ObjectRef, horizontal: str, vertical: str, *, timeout_ms: int, deadline: float
    ) -> ActResult:
        self._feature("actions")
        amounts = {"none", "smallIncrement", "smallDecrement", "largeIncrement", "largeDecrement"}
        if (
            not isinstance(cast(object, horizontal), str)
            or not isinstance(cast(object, vertical), str)
            or horizontal not in amounts
            or vertical not in amounts
        ):
            raise InspectorError(
                "Invalid scroll amount",
                code="invalidParams",
                title="The scroll amount is not valid.",
                next_step="Check the scroll arguments and try again.",
            )
        return self._act(
            "act.scroll",
            ref,
            {"horizontal": horizontal, "vertical": vertical},
            timeout_ms,
            deadline,
        )

    def read_batch(
        self,
        candidates: Sequence[tuple[tuple[int, ...], int | None]],
        paths: Sequence[ManagedPath],
        *,
        deadline: float,
    ) -> list[CandidateResult]:
        self._feature("exactUiaMapping", "batchReads")
        if not 1 <= len(candidates) <= 32 or not 1 <= len(paths) <= 32:
            raise InspectorLimitError(
                "Batch requires 1 to 32 candidates and paths", code="limitExceeded", internal=True
            )
        try:
            requests: list[dict[str, object]] = []
            expected_ids: list[tuple[int, ...]] = []
            for runtime_id, handle in candidates:
                runtime_id = _runtime_id(list(runtime_id))
                expected_ids.append(runtime_id)
                item: dict[str, object] = {"runtimeId": list(runtime_id)}
                if handle is not None:
                    item["nativeWindowHandle"] = _int(handle, -9_223_372_036_854_775_808)
                requests.append(item)
            expected_paths = tuple(parse_path(path.to_json()) for path in paths)
        except (ValueError, TypeError, UnicodeError) as error:
            raise InspectorError("Invalid batch input", code="invalidParams") from error
        self._path_features(expected_paths)

        def parse(value: object) -> list[CandidateResult]:
            data = _obj(value, "candidates")
            results = _array(data["candidates"], CandidateResult.from_json, 32, 1)
            if len(results) != len(expected_ids):
                raise ValueError("Incomplete batch")
            for expected, result in zip(expected_ids, results, strict=True):
                if (
                    result.runtime_id != expected
                    or result.mapping.runtime_id != expected
                    or result.mapping.process != self.session.process
                ):
                    raise ValueError("Mismatched batch identity")
                self._object_ref(result.mapping.object_ref)
                if (
                    result.mapping.status == "exact"
                    and tuple(item.path for item in result.values) != expected_paths
                ):
                    raise ValueError("Mismatched batch paths")
                for item in result.values:
                    self._value(item.value)
            return list(results)

        return self._parse(
            parse,
            self._request(
                "element.readBatch",
                {"candidates": requests, "paths": [path.to_json() for path in paths]},
                deadline,
            ),
        )

    def _page_params(self, page_size: int | None, page_token: str | None) -> dict[str, object]:
        params: dict[str, object] = {"sessionId": self.session.session_id}
        try:
            if page_size is not None:
                params["pageSize"] = _int(page_size, 1, 200)
            if page_token is not None:
                params["pageToken"] = _identifier(page_token)
        except ValueError as error:
            raise InspectorError("Invalid page parameters", code="invalidParams") from error
        return params

    def _object_params(self, object_id: str, generation: int) -> dict[str, object]:
        try:
            return {
                "sessionId": self.session.session_id,
                "objectId": _identifier(object_id),
                "generation": _int(generation, 1),
            }
        except ValueError as error:
            raise InspectorError("Invalid object identity", code="invalidParams") from error

    def _node(self, value: object) -> ManagedNode:
        node = ManagedNode.from_json(value)
        self._object_ref(node.object_ref)
        return node

    def roots(
        self, *, page_size: int | None = None, page_token: str | None = None, deadline: float
    ) -> Page[ManagedNode]:
        params = self._page_params(page_size, page_token)
        return self._parse(
            lambda value: Page[ManagedNode].from_json(value, self._node),
            self._request("roots", params, deadline),
        )

    def parent(
        self,
        object_id: str,
        generation: int,
        *,
        tree: Literal["objects"] | None = None,
        deadline: float,
    ) -> ObjectRef | None:
        """The visual (else logical) parent; ``tree="objects"`` the object-tree parent instead."""
        self._feature("treeParent")
        if tree not in (None, "objects"):
            raise InspectorError("Invalid tree", code="invalidParams")

        def parse(value: object) -> ObjectRef | None:
            result = _obj(value, "handle")
            handle = result["handle"]
            ref = None if handle is None else ObjectRef.from_json(handle)
            self._object_ref(ref)
            return ref

        params = self._object_params(object_id, generation)
        if tree is not None:
            params["tree"] = tree
        return self._parse(
            parse,
            self._request("tree.parent", params, deadline),
        )

    def children(
        self,
        object_id: str,
        generation: int,
        tree: Literal["visual", "logical", "objects"],
        *,
        page_size: int | None = None,
        page_token: str | None = None,
        deadline: float,
    ) -> Page[ManagedNode]:
        """One page of children; ``tree="objects"`` hides template parts and items panels."""
        if tree not in ("visual", "logical", "objects"):
            raise InspectorError("Invalid tree", code="invalidParams")
        params = self._page_params(page_size, page_token)
        params.update(self._object_params(object_id, generation))
        params["tree"] = tree
        return self._parse(
            lambda value: Page[ManagedNode].from_json(value, self._node),
            self._request("children", params, deadline),
        )

    def members(
        self,
        object_id: str,
        generation: int,
        *,
        page_size: int | None = None,
        page_token: str | None = None,
        deadline: float,
    ) -> Page[Member]:
        self._feature("clrMembers")
        params = self._page_params(page_size, page_token)
        params.update(self._object_params(object_id, generation))
        return self._parse(
            lambda value: Page[Member].from_json(value, Member.from_json),
            self._request("members", params, deadline),
        )

    def items(
        self,
        object_id: str,
        generation: int,
        *,
        page_size: int | None = None,
        page_token: str | None = None,
        deadline: float,
    ) -> ItemsResult:
        self._feature("membersItems")
        params = self._page_params(page_size, page_token)
        params.update(self._object_params(object_id, generation))

        def parse(value: object) -> ItemsResult:
            result = ItemsResult.from_json(value)
            for item in result.items:
                self._value(item.value)
                if item.key is not None:
                    self._value(item.key)
            return result

        return self._parse(parse, self._request("members.items", params, deadline))

    def styling(self, object_id: str, generation: int, *, deadline: float) -> StylingResult:
        """The Style, templates and resources of an object; no application code runs."""
        self._feature("membersStyling")
        params = self._object_params(object_id, generation)

        def parse(value: object) -> StylingResult:
            result = StylingResult.from_json(value)
            for item in result.values():
                self._value(item)
            return result

        return self._parse(parse, self._request("members.styling", params, deadline))

    def resource(
        self,
        object_id: str,
        generation: int,
        *,
        scope: Literal["local", "application"],
        key: str,
        key_kind: str,
        index: int | None = None,
        deadline: float,
    ) -> ResourceResult:
        """
        One value of a resource dictionary, named by a key the styling listing returned.

        This is the only request that creates a resource: reading the value of a deferred resource
        instantiates it in the application.
        """
        self._feature("membersStyling")
        if scope not in ("local", "application") or key_kind not in (
            "string",
            "type",
            "componentResourceKey",
            "other",
        ):
            raise InspectorError("Invalid resource reference", code="invalidParams")
        params: dict[str, object] = self._object_params(object_id, generation)
        params.update({"scope": scope, "key": key, "keyKind": key_kind})
        if index is not None:
            params["index"] = index

        def parse(value: object) -> ResourceResult:
            result = ResourceResult.from_json(value)
            if result.value is not None:
                self._value(result.value)
            return result

        return self._parse(parse, self._request("members.resource", params, deadline))

    def events(
        self,
        object_id: str,
        generation: int,
        *,
        page_size: int | None = None,
        page_token: str | None = None,
        deadline: float,
    ) -> Page[MemberEvent]:
        """The routed and CLR events of an object and who handles them; no handler runs."""
        self._feature("membersEvents")
        params = self._page_params(page_size, page_token)
        params.update(self._object_params(object_id, generation))
        return self._parse(
            lambda value: Page[MemberEvent].from_json(value, MemberEvent.from_json),
            self._request("members.events", params, deadline),
        )

    def spy_methods(
        self,
        object_id: str,
        generation: int,
        *,
        page_size: int | None = None,
        page_token: str | None = None,
        deadline: float,
    ) -> Page[MethodMetadata]:
        self._feature("clrMembers")
        params = self._page_params(page_size, page_token)
        params.update(self._object_params(object_id, generation))
        return self._parse(
            lambda value: Page[MethodMetadata].from_json(value, MethodMetadata.from_json),
            self._request("spy.methods", params, deadline),
        )

    def read(
        self,
        object_id: str,
        generation: int,
        paths: Sequence[Sequence[PathSegment]],
        *,
        deadline: float,
    ) -> tuple[tuple[PathValue, ...], str]:
        return self._read_paths(object_id, generation, paths, deadline=deadline, method="read")

    def spy_field_read(
        self,
        object_id: str,
        generation: int,
        paths: Sequence[Sequence[PathSegment]],
        *,
        deadline: float,
    ) -> tuple[tuple[PathValue, ...], str]:
        if (
            len(paths) != 1
            or len(paths[0]) != 1
            or paths[0][0].kind != "field"
            or not paths[0][0].member_key
            or not paths[0][0].declaring_type
        ):
            raise InspectorError("Spy field reads require one exact field", code="invalidParams")
        return self._read_paths(
            object_id, generation, paths, deadline=deadline, method="spy.fieldRead"
        )

    def _read_paths(
        self,
        object_id: str,
        generation: int,
        paths: Sequence[Sequence[PathSegment]],
        *,
        deadline: float,
        method: str,
    ) -> tuple[tuple[PathValue, ...], str]:
        if not 1 <= len(paths) <= 32:
            raise InspectorLimitError(
                "Read requires 1 to 32 paths", code="limitExceeded", internal=True
            )
        try:
            expected = tuple(parse_path([segment.to_json() for segment in path]) for path in paths)
        except (ValueError, TypeError, UnicodeError) as error:
            raise InspectorError("Invalid read paths", code="invalidParams") from error
        self._path_features(expected)
        params = self._object_params(object_id, generation)
        params["paths"] = [[segment.to_json() for segment in path] for path in expected]

        def parse(value: object) -> tuple[tuple[PathValue, ...], str]:
            data = _obj(value, "values readId")
            values = _array(data["values"], PathValue.from_json, 32)
            if tuple(item.path for item in values) != expected:
                raise ValueError("Mismatched read paths")
            for item in values:
                self._value(item.value)
            return values, _identifier(data["readId"])

        return self._parse(parse, self._request(method, params, deadline))

    def bindings(
        self, object_id: str, generation: int, member_keys: Sequence[str], *, deadline: float
    ) -> tuple[BindingInfo, ...]:
        self._feature("bindings")
        if len(member_keys) > 32:
            raise InspectorLimitError(
                "At most 32 binding keys are allowed", code="limitExceeded", internal=True
            )
        try:
            keys = [_key(key) for key in member_keys]
        except ValueError as error:
            raise InspectorError("Invalid binding key", code="invalidParams") from error
        params = self._object_params(object_id, generation)
        params["memberKeys"] = keys

        def parse(value: object) -> tuple[BindingInfo, ...]:
            data = _obj(value, "bindings")
            return _array(data["bindings"], BindingInfo.from_json, 32)

        return self._parse(parse, self._request("bindings", params, deadline))

    def release(self, objects: Sequence[tuple[str, int]], *, deadline: float) -> ReleaseOutcome:
        """Give back ``count`` hand-outs of each object. Nothing is freed while others remain."""
        if len(objects) > MAX_RELEASE_BATCH:
            raise InspectorLimitError(
                "At most 256 object IDs are allowed", code="limitExceeded", internal=True
            )
        try:
            merged: dict[str, int] = {}
            for object_id, count in objects:
                merged[_identifier(object_id)] = merged.get(object_id, 0) + _int(
                    count, 1, MAX_RELEASE_COUNT
                )
        except ValueError as error:
            raise InspectorError("Invalid object release", code="invalidParams") from error
        return self._send_release(list(merged.items()), deadline, self._request)

    def release_refs(self, refs: Sequence[ObjectRef], *, deadline: float) -> ReleaseOutcome:
        """Give back, now, the hand-outs that these references own.

        Used by a holder that keeps references only for someone else (the VS Code spy). Each
        reference's hand-out is detached from its finalizer first, so it is released exactly once.
        """
        counts: dict[str, int] = {}
        for ref in refs:
            owner = owner_of(ref)
            detached = owner.detach() if owner is not None else None
            if detached is not None:
                (key, box) = detached[2]
                counts[key[0]] = counts.get(key[0], 0) + box[0]
        items = list(counts.items())
        outcome = ReleaseOutcome(0, 0)
        for offset in range(0, len(items), MAX_RELEASE_BATCH):
            try:
                batch = self._send_release(
                    items[offset : offset + MAX_RELEASE_BATCH], deadline, self._request
                )
            except InspectorError:
                # Not given back: queue them again for the next flush rather than lose them.
                for object_id, count in items[offset:]:
                    self._dead.append(((object_id, 0), count))
                raise
            outcome = ReleaseOutcome(
                outcome.released + batch.released, outcome.over_released + batch.over_released
            )
        return outcome

    def _send_release(
        self,
        items: list[tuple[str, int]],
        deadline: float,
        request: Callable[[str, dict[str, object], float], object],
    ) -> ReleaseOutcome:
        def parse(value: object) -> ReleaseOutcome:
            result = ReleaseResult.from_json(value)
            if max(result.released_count, result.over_released_count) > len(items):
                raise ValueError("More objects released than requested")
            return ReleaseOutcome(result.released_count, result.over_released_count)

        wire = ReleaseParams(
            self.session.session_id,
            tuple(ReleaseItem(object_id, count) for object_id, count in items),
        )
        params: dict[str, object] = wire.to_json()
        outcome: ReleaseOutcome = self._parse(parse, request("release", params, deadline))
        self.over_releases += outcome.over_released
        return outcome

    # --- Hand-out ownership -------------------------------------------------------------------
    #
    # Memory-ordering argument. A hand-out is owned by the ``ObjectRef`` instance that was parsed
    # for it; ``_own`` attaches a ``weakref.finalize`` to that instance *before the response is
    # returned to anyone*, so no thread can hold a reference whose hand-out is not owned yet, and
    # nothing but that instance's own death ever gives its hand-out back. There is no shared
    # counter that a finalizer reads, so a hand-out parsed on one thread can never be given back
    # by a finalizer that runs on another: a finalizer only describes its own instance, and
    # appends to a ``deque``, which is atomic and takes no lock, so it is safe at any allocation
    # point (on the reader thread, inside a request holding the client's locks, or mid-flush).
    # Locks (``_ledger_lock``) are taken only by ordinary threads that never wait on a finalizer.
    #
    # The agent counts the same hand-outs before a response is written and subtracts a release
    # by count, so a release that overtakes or trails any response can only leave it with
    # outstanding hand-outs, never end a lease that something still holds.

    def _own(self, ref: ObjectRef) -> None:
        """Make ``ref`` own one hand-out of its object, to be given back when it dies."""
        if owner_of(ref) is not None or self._closed:
            return
        key = (ref.object_id, ref.generation)
        units = 1
        reserved: dict[tuple[str, int], int] | None = getattr(self._reserved, "units", None)
        if reserved and reserved.get(key):
            # The response that handed this ID out again arrived while a release for it was still
            # queued: the new owner takes over that hand-out too, so the release is never sent.
            units += 1
            if reserved[key] == 1:
                del reserved[key]
            else:
                reserved[key] -= 1
        self.hand_outs_owned += 1
        box = [units]
        owner = weakref.finalize(ref, self._hand_out_died, key, box)
        owner.atexit = False
        attach(ref, owner)

    def own_hand_outs(self, result: Any) -> Any:
        """Own every ``ObjectRef`` in a parsed response and return it."""
        try:
            for ref in object_refs(result):
                self._own(ref)
        finally:
            self._return_reserved()
        return result

    def _reserve(self, result: object) -> None:
        """Set aside the queued releases that ``result`` hands out again, for its parser.

        Runs on the requesting thread when the answer arrives, before the flush that follows the
        request. The counts stay exact: a queued hand-out moves from the queue to the reservation
        and from there to the owner of the new reference, or back to the queue if none takes it.
        An optimisation only; correctness never depends on it, because the agent counts.
        """
        if not (self._dead or self._release_pending) or self._closed:
            return
        keys = list(wire_keys(result))
        if not keys:
            return
        with self._ledger_lock:
            self._absorb()
            reserved: dict[tuple[str, int], int] = self._reserved.__dict__.setdefault("units", {})
            for key in keys:
                queued = self._release_pending.get(key, 0)
                if queued:
                    if queued == 1:
                        del self._release_pending[key]
                    else:
                        self._release_pending[key] = queued - 1
                    reserved[key] = reserved.get(key, 0) + 1

    def _return_reserved(self) -> None:
        """Queue again what this thread reserved and no new reference took over."""
        reserved: dict[tuple[str, int], int] | None = getattr(self._reserved, "units", None)
        if reserved:
            for key, units in reserved.items():
                self._dead.append((key, units))
            reserved.clear()

    def _hand_out_died(self, key: tuple[str, int], box: list[int]) -> None:
        """Queue a dead reference's hand-out for release. A finalizer: no I/O, no locks."""
        if self._closed:
            self.releases_dropped += box[0]
            return
        self._dead.append((key, box[0]))

    def _absorb(self) -> None:
        """Move finalizer output into the pending table. Call with ``_ledger_lock`` held."""
        while True:
            try:
                key, units = self._dead.popleft()
            except IndexError:
                break
            self._release_pending[key] = self._release_pending.get(key, 0) + units
        while len(self._release_pending) > _PENDING_RELEASE_LIMIT:
            del self._release_pending[next(iter(self._release_pending))]
            self.releases_dropped += 1

    def defer_release(self, object_id: str, generation: int = 1, count: int = 1) -> None:
        """Queue hand-outs for release. Safe from a finalizer on any thread.

        It never blocks, takes a lock or does I/O: a finalizer can run at any allocation, on the
        reader thread or inside a request that holds a client lock, where a pipe request would
        stall or deadlock. The count is sent later by ``flush_releases``. Nothing is queued once
        the session is closed, because its leases went with it.
        """
        self._hand_out_died((object_id, generation), [count])

    @property
    def pending_releases(self) -> int:
        """Hand-outs queued for release and not yet sent."""
        with self._ledger_lock:
            self._absorb()
            return sum(self._release_pending.values())

    def _take_batch(self) -> list[tuple[str, int]]:
        with self._ledger_lock:
            self._absorb()
            merged: dict[str, int] = {}
            for key in list(islice(self._release_pending, MAX_RELEASE_BATCH)):
                merged[key[0]] = merged.get(key[0], 0) + self._release_pending.pop(key)
            return list(merged.items())

    def flush_releases(self) -> int:
        """Send queued releases in batches of at most 256; failures are counted, not raised.

        Runs on the caller's own thread, outside the client lock, after its request finished. It
        does nothing on the reader thread or for a closed session, at most one thread flushes at
        a time, and it adds at most ``_RELEASE_FLUSH_BUDGET`` seconds. A failed batch is dropped
        (the agent expires unreleased leases itself) and pauses flushing briefly. Returns the
        number of objects sent successfully.
        """
        if (
            not (self._dead or self._release_pending)
            or self._closed
            or threading.current_thread() is self._reader
            or time.monotonic() < self._release_backoff_until
            or not self._release_flush_lock.acquire(blocking=False)
        ):
            return 0
        sent = 0
        try:
            budget = time.monotonic() + _RELEASE_FLUSH_BUDGET
            while not self._closed:
                now = time.monotonic()
                if now >= budget:
                    break
                batch = self._take_batch()
                if not batch:
                    break
                try:
                    self._send_release(
                        batch, min(budget, now + _RELEASE_BATCH_TIMEOUT), self._request_now
                    )
                except Exception:
                    self.release_failures += 1
                    self._release_backoff_until = time.monotonic() + _RELEASE_BACKOFF
                    break
                sent += len(batch)
                self.releases_sent += len(batch)
        finally:
            self._release_flush_lock.release()
        return sent

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closing_session = True
        try:
            if threading.current_thread() is not self._reader:
                result = self._request(
                    "session.close", {}, time.monotonic() + min(self._request_timeout, 1.0)
                )
                data = _obj(result, "closed")
                if not _bool(data["closed"]):
                    raise ValueError("Close was not acknowledged")
        except (InspectorError, ValueError):
            pass
        finally:
            self.invalidate(
                InspectorUnavailableError("Inspector session detached", code="notAttached"),
                "detached",
            )
            if threading.current_thread() is not self._reader:
                self._reader.join(timeout=2.0)
