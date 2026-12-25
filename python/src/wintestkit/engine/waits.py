"""Polling waits with rich failure messages."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextvars import ContextVar
from typing import Literal, get_args

from wintestkit.backends.element import TargetElement
from wintestkit.engine.managed import instant_deadline, query_budget
from wintestkit.errors import (
    AppNotRespondingError,
    InspectorDeadlineError,
    InvalidStateError,
    LocatorError,
    UIAError,
    WaitTimeoutError,
)

POLL_INTERVAL = 0.1
STABLE_INTERVAL = 0.05

# Injectable for unit tests.
_clock: Callable[[], float] = time.monotonic
_sleep: Callable[[float], None] = time.sleep

State = Literal["attached", "detached", "visible", "hidden", "enabled", "disabled", "stable"]
# What people write for a state that has another name.
_STATE_HINTS = {
    "gone": "detached",
    "closed": "detached",
    "removed": "detached",
    "missing": "detached",
    "exists": "attached",
    "present": "attached",
    "shown": "visible",
    "invisible": "hidden",
}
_TO_BE_STATE = tuple(f" to be {state}" for state in get_args(State))
_waker: ContextVar[list[Callable[[float], object]] | None] = ContextVar("wait_waker", default=None)


def set_waker(waker: Callable[[float], object]) -> None:
    __tracebackhide__ = True
    current = _waker.get()
    if current is not None:
        current[:] = [waker]


def wants_waker() -> bool:
    __tracebackhide__ = True
    return _waker.get() is not None and _clock is time.monotonic and _sleep is time.sleep


class _Settled:
    """Notices that an error which waiting can't mend has lasted long enough to be believed."""

    def __init__(self) -> None:
        __tracebackhide__ = True
        self._since: float | None = None
        self._said: object = None

    def holds(self, error: BaseException | None) -> bool:
        __tracebackhide__ = True
        diagnostic = error.diagnostic if isinstance(error, LocatorError) else None
        after = diagnostic.settled_after if diagnostic is not None else None
        if diagnostic is None or after is None:
            self._since = None
            return False
        said = (type(error), diagnostic.headline)
        if self._since is None or said != self._said:
            self._since, self._said = _clock(), said
            return False
        return _clock() - self._since >= after


def wait_until[T](
    fn: Callable[[], T | Literal[False] | None],
    timeout: float,
    *,
    description: str,
    interval: float = POLL_INTERVAL,
    retry_on: tuple[type[BaseException], ...] = (LocatorError, UIAError),
    problem: Callable[[], BaseException | None] | None = None,
) -> T:
    """Call ``fn`` until it returns something other than ``None``/``False``.

    ``fn`` runs once immediately and then every ``interval`` seconds. Exceptions in ``retry_on``
    are remembered and retried; any other exception propagates. On timeout the last
    ``LocatorError`` is re-raised (with the wait time appended to its message) so the user sees
    the element diagnostic; otherwise ``WaitTimeoutError`` is raised. ``timeout == 0`` means a
    single attempt.

    The wait ends early when the same error says for a while that waiting can't help
    (``Diagnostic.settled_after``: the application has ended). ``problem`` tells the error of the
    last attempt for a ``fn`` that keeps it to itself.
    """
    __tracebackhide__ = True
    start = _clock()
    settled = _Settled()
    ended_early = False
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
        if settled.holds(last_error or (problem() if problem is not None else None)):
            ended_early = True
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
        shown = waited if ended_early else timeout
        suffix = f" (waited {shown:.1f}s)" if timeout else ""
        last_error.message += suffix
        last_error.args = (last_error.message,)
        last_error.waited = _clock() - start
        raise last_error
    if isinstance(last_error, AppNotRespondingError):
        raise last_error
    # Descriptions may include a locator after the test author's element name.
    import re

    plain = re.sub(r"\s+(?:\*|\w+)\[[^\n]*?\](?=\s+to\s|$)", "", description)
    plain = plain[:1].upper() + plain[1:]
    if plain.endswith((" to exist", " to be attached")):
        subject = plain.removesuffix(" to exist").removesuffix(" to be attached")
        message = (
            f"{subject} didn't appear within {timeout:g} s. "
            "Check that it opens, or wait longer with timeout=."
            if timeout
            else f"{subject} isn't there. Check its locator, or wait for it with timeout=."
        )
    elif plain.endswith((" to be gone", " not to exist", " to be detached")):
        subject = plain.removesuffix(" to be gone").removesuffix(" not to exist")
        subject = subject.removesuffix(" to be detached")
        message = (
            f"{subject} is still there after {timeout:g} s. "
            "Check that it closes, or wait longer with timeout=."
            if timeout
            else f"{subject} is still there. Check that it closes, or wait with timeout=."
        )
    elif timeout and plain.endswith(_TO_BE_STATE):
        subject, state = plain.rsplit(" to be ", 1)
        said = f"is still visible after {timeout:g} s"
        if state != "hidden":
            said = f"isn't {state} after {timeout:g} s"
        message = f"{subject} {said}. Check its state, or wait longer with timeout=."
    elif not timeout and " to be " in plain:
        subject, state = plain.split(" to be ", 1)
        message = f"{subject} isn't {state}. Check the condition, or wait with timeout=."
    else:
        message = (
            f"{plain} didn't happen within {timeout:g} s. "
            "Check that it happens, or wait longer with timeout=."
            if timeout
            else f"{plain} isn't true. Check the condition, or wait with timeout=."
        )
    raise WaitTimeoutError(
        message + f"\nDetails: waiting for {description}.",
        last_error=last_error,
        waited=waited,
    )


def check_state(state: str) -> None:
    """Refuse a state that isn't one, before anything waits for it."""
    __tracebackhide__ = True
    states = get_args(State)
    if state in states:
        return
    from difflib import get_close_matches

    word = str(state).lower()
    meant = _STATE_HINTS.get(word) or next(iter(get_close_matches(word, states, n=1)), None)
    raise InvalidStateError(
        f'"{state}" isn\'t a state to wait for. '
        + (f'Use "{meant}".' if meant else "Use one of the states below.")
        + "\nDetails: the states are "
        + ", ".join(states)
        + "."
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
    check_state(state)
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
    check_state(state)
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
