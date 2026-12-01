"""Polling waits with rich failure messages."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextvars import ContextVar
from typing import Literal

from wintestkit.backends.element import TargetElement
from wintestkit.engine.managed import instant_deadline, query_budget
from wintestkit.errors import InspectorDeadlineError, LocatorError, UIAError, WaitTimeoutError

POLL_INTERVAL = 0.1
STABLE_INTERVAL = 0.05

# Injectable for unit tests.
_clock: Callable[[], float] = time.monotonic
_sleep: Callable[[float], None] = time.sleep

State = Literal["attached", "detached", "visible", "hidden", "enabled", "disabled", "stable"]
_waker: ContextVar[list[Callable[[float], object]] | None] = ContextVar("wait_waker", default=None)


def set_waker(waker: Callable[[float], object]) -> None:
    __tracebackhide__ = True
    current = _waker.get()
    if current is not None:
        current[:] = [waker]


def wants_waker() -> bool:
    __tracebackhide__ = True
    return _waker.get() is not None and _clock is time.monotonic and _sleep is time.sleep


def wait_until[T](
    fn: Callable[[], T | Literal[False] | None],
    timeout: float,
    *,
    description: str,
    interval: float = POLL_INTERVAL,
    retry_on: tuple[type[BaseException], ...] = (LocatorError, UIAError),
) -> T:
    """Call ``fn`` until it returns something other than ``None``/``False``.

    ``fn`` runs once immediately and then every ``interval`` seconds. Exceptions in ``retry_on``
    are remembered and retried; any other exception propagates. On timeout the last
    ``LocatorError`` is re-raised (with the wait time appended to its message) so the user sees
    the element diagnostic; otherwise ``WaitTimeoutError`` is raised. ``timeout == 0`` means a
    single attempt.
    """
    __tracebackhide__ = True
    start = _clock()
    last_error: BaseException | None = None
    first = True
    while True:
        wakers: list[Callable[[float], object]] = []
        operation_deadline = instant_deadline() if timeout == 0 else None
        budget_deadline = operation_deadline or start + timeout
        if first and operation_deadline is None:
            # Allow the first query enough time to attach and make its request.
            budget_deadline = max(budget_deadline, instant_deadline())
        first = False
        token = _waker.set(wakers)
        try:
            try:
                with query_budget(budget_deadline):
                    result = fn()
            finally:
                _waker.reset(token)
        except InspectorDeadlineError as error:
            if operation_deadline is not None:
                raise
            if not error.busy and not error.budget_exhausted:
                if _clock() < start + timeout - 0.001:
                    raise
                waited = _clock() - start
                break
        except retry_on as exc:
            last_error = exc
        else:
            if result is not None and result is not False:
                return result
            last_error = None
        waited = _clock() - start
        if waited >= timeout:
            break
        remaining = max(timeout - waited, 0.0)
        if wakers and _clock is time.monotonic and _sleep is time.sleep:
            wakers[-1](remaining)
        else:
            _sleep(min(interval, remaining))
        waited = _clock() - start
        if waited >= timeout:
            break
    if isinstance(last_error, LocatorError):
        suffix = f" (waited {timeout:.1f}s)" if timeout else ""
        last_error.message += suffix
        last_error.args = (last_error.message,)
        raise last_error
    raise WaitTimeoutError(
        (
            f"Timed out after {timeout:.1f}s waiting for {description}"
            if timeout
            else (
                f"Not found: {description.removesuffix(' to exist')}"
                if description.endswith(" to exist")
                else f"Condition not met: {description}"
            )
        ),
        last_error=last_error,
        waited=waited,
    )


def _attached(el: TargetElement | None) -> bool:
    __tracebackhide__ = True
    if el is None:
        return False
    try:
        return el.is_alive()
    except UIAError:
        return False


def _visible(el: TargetElement | None) -> bool:
    __tracebackhide__ = True
    if not _attached(el):
        return False
    assert el is not None
    try:
        rect = el.rect
        return not el.is_offscreen and rect is not None and not rect.is_empty()
    except UIAError:
        return False


def element_state_ok(el: TargetElement | None, state: State) -> bool:
    """Whether ``el`` is currently in ``state``."""
    __tracebackhide__ = True
    if state == "attached":
        return _attached(el)
    if state == "detached":
        return not _attached(el)
    if state == "visible":
        return _visible(el)
    if state == "hidden":
        return not _visible(el)
    if not _attached(el):
        return False
    assert el is not None
    try:
        if state == "enabled":
            return el.is_enabled
        if state == "disabled":
            return not el.is_enabled
        first = el.rect
        _sleep(STABLE_INTERVAL)
        return first == el.rect
    except UIAError:
        return False


def wait_for_state(
    get: Callable[[], TargetElement | None],
    state: State,
    timeout: float,
    description: str,
    retry_on: tuple[type[BaseException], ...] = (LocatorError, UIAError),
) -> TargetElement | None:
    """Wait until the element returned by ``get`` is in ``state``; returns it (``None`` if gone).

    ``get`` normally resolves a locator. For ``detached`` and ``hidden`` a failed resolution counts
    as success, because a missing element is both.
    """
    __tracebackhide__ = True
    missing_is_ok = state in ("detached", "hidden")

    def check() -> tuple[TargetElement | None] | None:
        __tracebackhide__ = True
        try:
            el = get()
        except LocatorError:
            if not missing_is_ok:
                raise
            el = None
        return (el,) if element_state_ok(el, state) else None

    return wait_until(check, timeout, description=description, retry_on=retry_on)[0]
