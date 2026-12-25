"""Unit tests for waits, using a fake clock."""

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement
from technical_support import raises_technical

from wintestkit.engine import waits
from wintestkit.engine.diagnose import Diagnostic
from wintestkit.engine.waits import element_state_ok, wait_for_state, wait_until
from wintestkit.errors import (
    ElementNotFoundError,
    InspectorDeadlineError,
    InspectorError,
    InvalidStateError,
    UIAError,
    WaitTimeoutError,
)
from wintestkit.uia.element import Rect


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture
def fake_time(monkeypatch: pytest.MonkeyPatch) -> FakeTime:
    fake = FakeTime()
    monkeypatch.setattr(waits, "_clock", fake.clock)
    monkeypatch.setattr(waits, "_sleep", fake.sleep)
    return fake


def not_found() -> ElementNotFoundError:
    return ElementNotFoundError(
        Diagnostic(
            kind="not_found",
            message='No element matches Button[Name="x"] in Window "W"',
            locator='Button[Name="x"]',
            searched_in='Window "W"',
            match_count=0,
        )
    )


@pytest.mark.parametrize(("timeout", "expected"), [(0.5, 2.0), (3.0, 3.0)])
def test_first_attempt_has_at_least_instant_budget(
    fake_time: FakeTime, monkeypatch: pytest.MonkeyPatch, timeout: float, expected: float
) -> None:
    deadlines: list[float | None] = []

    @contextmanager
    def capture_budget(deadline: float | None) -> Iterator[None]:
        deadlines.append(deadline)
        yield

    monkeypatch.setattr(waits, "instant_deadline", lambda: 2.0)
    monkeypatch.setattr(waits, "query_budget", capture_budget)
    results = iter([None, "found"])
    assert wait_until(lambda: next(results), timeout, description="item") == "found"
    assert deadlines == [expected, timeout]


def test_zero_timeout_keeps_instant_budget(
    fake_time: FakeTime, monkeypatch: pytest.MonkeyPatch
) -> None:
    deadlines: list[float | None] = []

    @contextmanager
    def capture_budget(deadline: float | None) -> Iterator[None]:
        deadlines.append(deadline)
        yield

    monkeypatch.setattr(waits, "instant_deadline", lambda: 2.0)
    monkeypatch.setattr(waits, "query_budget", capture_budget)
    with pytest.raises(WaitTimeoutError):
        wait_until(lambda: None, 0, description="item")
    assert deadlines == [2.0]
    assert fake_time.sleeps == []


def test_immediate_success(fake_time: FakeTime) -> None:
    assert wait_until(lambda: "ok", 5, description="thing") == "ok"
    assert fake_time.sleeps == []


def test_success_after_n_polls(fake_time: FakeTime) -> None:
    calls = [0]

    def fn() -> str | None:
        calls[0] += 1
        return "done" if calls[0] == 4 else None

    assert wait_until(fn, 5, description="thing") == "done"
    assert calls[0] == 4
    assert fake_time.sleeps == [0.1, 0.1, 0.1]


def test_false_and_none_mean_not_yet_but_zero_is_a_value(fake_time: FakeTime) -> None:
    results: list[Any] = [False, None, 0]
    assert wait_until(lambda: results.pop(0), 5, description="x") == 0


def test_timeout_raises_wait_timeout_error(fake_time: FakeTime) -> None:
    with pytest.raises(WaitTimeoutError) as exc_info:
        wait_until(lambda: None, 1.0, description="the status to change")
    assert (
        str(exc_info.value)
        == "The status to change didn't happen within 1 s. Check that it happens, or wait longer with timeout=.\nDetails: waiting for the status to change."
    )
    assert exc_info.value.waited == pytest.approx(1.0)
    assert exc_info.value.last_error is None
    assert fake_time.now == pytest.approx(1.0)


def test_timeout_reraises_locator_error_with_suffix(fake_time: FakeTime) -> None:
    def fn() -> None:
        raise not_found()

    with pytest.raises(ElementNotFoundError) as exc_info:
        wait_until(fn, 10.0, description="x")
    assert str(exc_info.value) == (
        'No element matches Button[Name="x"] in Window "W" (waited 10.0s)'
    )
    assert exc_info.value.to_dict()["message"].endswith("(waited 10.0s)")


def test_locator_error_is_retried_until_it_resolves(fake_time: FakeTime) -> None:
    attempts = [0]

    def fn() -> str:
        attempts[0] += 1
        if attempts[0] < 3:
            raise not_found()
        return "found"

    assert wait_until(fn, 5, description="x") == "found"


def test_uia_error_timeout_becomes_wait_timeout_with_cause(fake_time: FakeTime) -> None:
    gone = UIAError("gone", element_gone=True)

    def fn() -> None:
        raise gone

    with pytest.raises(WaitTimeoutError) as exc_info:
        wait_until(fn, 0.5, description="x")
    assert exc_info.value.last_error is gone


def test_non_retry_exception_propagates(fake_time: FakeTime) -> None:
    def fn() -> None:
        raise KeyError("boom")

    with pytest.raises(KeyError):
        wait_until(fn, 5, description="x")
    assert fake_time.sleeps == []


def test_custom_retry_on(fake_time: FakeTime) -> None:
    calls = [0]

    def fn() -> int:
        calls[0] += 1
        if calls[0] < 2:
            raise ValueError("not yet")
        return 7

    assert wait_until(fn, 5, description="x", retry_on=(ValueError,)) == 7


def test_zero_timeout_is_a_single_attempt(fake_time: FakeTime) -> None:
    calls = [0]

    def fn() -> None:
        calls[0] += 1

    with pytest.raises(
        WaitTimeoutError,
        match=r"^.* isn't true\. Check the condition, or wait with timeout=",
    ):
        wait_until(fn, 0, description="x")
    assert calls[0] == 1
    assert fake_time.sleeps == []


def test_zero_timeout_missing_element(fake_time: FakeTime) -> None:
    with pytest.raises(WaitTimeoutError, match=r"Details: waiting for MainPage\.content to exist"):
        wait_until(lambda: None, 0, description="MainPage.content to exist")


def test_zero_timeout_locator_error(fake_time: FakeTime) -> None:
    def fn() -> None:
        raise not_found()

    with pytest.raises(ElementNotFoundError):
        wait_until(fn, 0, description="x")


def test_sleep_never_overshoots_the_deadline(fake_time: FakeTime) -> None:
    with pytest.raises(WaitTimeoutError):
        wait_until(lambda: None, 0.25, description="x")
    assert sum(fake_time.sleeps) == pytest.approx(0.25)


# -- element states -------------------------------------------------------------------------------


def test_attached_and_detached() -> None:
    element = FakeElement("Button", "x")
    assert element_state_ok(element, "attached")  # type: ignore[arg-type]
    assert not element_state_ok(element, "detached")  # type: ignore[arg-type]
    assert element_state_ok(None, "detached")
    assert not element_state_ok(None, "attached")


def test_dead_element_counts_as_detached() -> None:
    element = FakeElement("Button", "x")
    element.is_alive = lambda: False  # type: ignore[method-assign]
    assert element_state_ok(element, "detached")  # type: ignore[arg-type]


def test_visible_and_hidden() -> None:
    element = FakeElement("Button", "x")
    assert element_state_ok(element, "visible")  # type: ignore[arg-type]
    element.is_offscreen = True
    assert element_state_ok(element, "hidden")  # type: ignore[arg-type]
    assert not element_state_ok(element, "visible")  # type: ignore[arg-type]
    element.is_offscreen = False
    element.rect = None
    assert not element_state_ok(element, "visible")  # type: ignore[arg-type]
    element.rect = Rect(0, 0, 0, 5)
    assert element_state_ok(element, "hidden")  # type: ignore[arg-type]
    assert element_state_ok(None, "hidden")


def test_enabled_and_disabled() -> None:
    element = FakeElement("Button", "x")
    assert element_state_ok(element, "enabled")  # type: ignore[arg-type]
    element.is_enabled = False
    assert element_state_ok(element, "disabled")  # type: ignore[arg-type]
    assert not element_state_ok(element, "enabled")  # type: ignore[arg-type]
    assert not element_state_ok(None, "enabled")


def test_stable_compares_two_reads(fake_time: FakeTime) -> None:
    element = FakeElement("Button", "x")
    assert element_state_ok(element, "stable")  # type: ignore[arg-type]
    assert fake_time.sleeps == [waits.STABLE_INTERVAL]

    class Moving(FakeElement):
        reads = 0

        @property  # type: ignore[override]
        def rect(self) -> Rect:
            Moving.reads += 1
            return Rect(Moving.reads, 0, 5, 5)

        @rect.setter
        def rect(self, value: Any) -> None:
            pass

    assert not element_state_ok(Moving("Button", "m"), "stable")  # type: ignore[arg-type]


def test_wait_for_state_returns_the_element(fake_time: FakeTime) -> None:
    element = FakeElement("Button", "x")
    element.is_enabled = False
    polls = [0]

    def get() -> FakeElement:
        polls[0] += 1
        if polls[0] == 3:
            element.is_enabled = True
        return element

    result = wait_for_state(get, "enabled", 5, "x to be enabled")  # type: ignore[arg-type]
    assert result is element
    assert polls[0] == 3


def test_wait_for_state_detached_treats_missing_as_success(fake_time: FakeTime) -> None:
    def get() -> None:
        raise not_found()

    assert wait_for_state(get, "detached", 1, "x to disappear") is None
    assert wait_for_state(get, "hidden", 1, "x to hide") is None


def test_wait_for_state_visible_reraises_diagnostic(fake_time: FakeTime) -> None:
    def get() -> None:
        raise not_found()

    with pytest.raises(ElementNotFoundError, match=r"\(waited 1\.0s\)"):
        wait_for_state(get, "visible", 1, "x to appear")


def test_wait_for_state_inspector_deadline_at_budget_edge(
    fake_time: FakeTime, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.backends.element import WpfElement

    monkeypatch.setattr(waits, "instant_deadline", fake_time.clock)

    class Client:
        def state_get(self, ref, *, timeout_ms, deadline):
            assert deadline == 1.0
            fake_time.now = 1.0
            raise InspectorDeadlineError("request deadline", code="timeout")

        def release(self, *args, **kwargs):
            pass

    element = WpfElement(Client(), SimpleNamespace(session_id="s", object_id="o", generation=1), 1)

    with pytest.raises(WaitTimeoutError):
        wait_for_state(lambda: element, "visible", 1, "visible")


@pytest.mark.parametrize(
    "error,expected",
    [
        (InspectorDeadlineError("any text", code="limitExceeded"), WaitTimeoutError),
        (InspectorError("deadline reached", code="limitExceeded"), InspectorError),
        (InspectorError("dispatcher unavailable", code="dispatcherUnavailable"), InspectorError),
    ],
)
def test_wait_preserves_real_inspector_failures_at_deadline(fake_time, error, expected):
    def get():
        fake_time.now = 1.0
        raise error

    with pytest.raises(expected):
        wait_for_state(get, "visible", 1, "visible")


def test_wait_retries_busy_deadline_and_preserves_normal_timeout(fake_time):
    calls = 0

    def poll():
        nonlocal calls
        calls += 1
        raise InspectorDeadlineError("busy", code="timeout", busy=True)

    with pytest.raises(WaitTimeoutError, match=r"Details: waiting for status"):
        wait_until(poll, 0.3, description="status")
    assert calls > 1


def test_wait_propagates_deadline_before_outer_budget(fake_time):
    def get():
        raise InspectorDeadlineError("early", code="timeout")

    with raises_technical(InspectorDeadlineError, "early", code="timeout"):
        wait_for_state(get, "visible", 1, "visible")


def test_wait_for_state_timeout_message(fake_time: FakeTime) -> None:
    element = FakeElement("Button", "x")
    with pytest.raises(WaitTimeoutError, match=r"Details: waiting for x to be disabled"):
        wait_for_state(lambda: element, "disabled", 0.5, "x to be disabled")  # type: ignore[arg-type,return-value]


def test_client_chunk_expiry_retries_until_overall_timeout(fake_time: FakeTime) -> None:
    calls = 0

    def chunk() -> None:
        nonlocal calls
        calls += 1
        fake_time.now += min(2, 10 - fake_time.now)
        error = InspectorDeadlineError("chunk expired", code="timeout")
        error.details = {"reason": "clientDeadline"}
        raise error

    with pytest.raises(WaitTimeoutError):
        wait_until(chunk, 10, description="visible")
    assert fake_time.now == pytest.approx(10)
    assert calls > 1


@pytest.mark.parametrize(
    "details", [{"deadline": True}, {"reason": "queryBudget"}, {"reason": "clientDeadline"}]
)
def test_budget_deadline_waits_until_timeout(
    fake_time: FakeTime, details: dict[str, object]
) -> None:
    calls = []

    def poll() -> None:
        calls.append(fake_time.now)
        fake_time.now = max(fake_time.now, 0.7)
        error = InspectorDeadlineError("budget", code="limitExceeded")
        error.details = details
        raise error

    with pytest.raises(WaitTimeoutError):
        waits.wait_until(poll, 1, description="missing", interval=0.1)
    assert fake_time.now == pytest.approx(1)
    assert len(calls) > 1
    assert fake_time.sleeps


@pytest.mark.parametrize(
    ("state", "meant"),
    [("gone", "detached"), ("closed", "detached"), ("Visible", "visible"), ("enable", "enabled")],
)
def test_an_unknown_state_is_refused_at_once(fake_time: FakeTime, state: Any, meant: str) -> None:
    def get() -> None:
        pytest.fail("nothing should be looked for")

    with pytest.raises(InvalidStateError) as error:
        wait_for_state(get, state, 10, "Save to be " + state)
    message = str(error.value)
    assert message.startswith(f'"{state}" isn\'t a state to wait for. Use "{meant}".')
    for known in ("attached", "detached", "visible", "hidden", "enabled", "disabled", "stable"):
        assert known in message
    assert fake_time.now == 0
    assert isinstance(error.value, ValueError)


def test_a_state_that_resembles_nothing_gets_the_list() -> None:
    with pytest.raises(
        InvalidStateError, match=r"Use one of the states below\.\nDetails: .*stable"
    ):
        element_state_ok(FakeElement("Button"), "purple")  # type: ignore[arg-type]


# -- when waiting longer can't help ----------------------------------------------------------------


def settled(headline: str = "has ended") -> ElementNotFoundError:
    return ElementNotFoundError(
        Diagnostic("not_found", "gone", "x", "W", 0, headline=headline, settled_after=2.0)
    )


def test_a_reason_that_waiting_cannot_mend_ends_the_wait_early(fake_time: FakeTime) -> None:
    def fail() -> None:
        raise settled()

    with pytest.raises(ElementNotFoundError, match=r"waited 2\.\ds") as caught:
        wait_until(fail, 30, description="x to exist")
    assert 2.0 <= fake_time.now < 2.5
    assert caught.value.waited == fake_time.now


def test_only_the_same_reason_over_the_whole_time_counts(fake_time: FakeTime) -> None:
    def fail() -> None:
        raise settled(f"reason {int(fake_time.now)}") if fake_time.now % 3 < 2.9 else not_found()

    with pytest.raises(ElementNotFoundError, match=r"waited 10\.0s"):
        wait_until(fail, 10, description="x to exist")


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("detached", "Main.save is still there after 1 s."),
        ("hidden", "Main.save is still visible after 1 s."),
        ("enabled", "Main.save isn't enabled after 1 s."),
        ("attached", "Main.save didn't appear within 1 s."),
    ],
)
def test_the_wait_for_a_state_says_what_did_not_happen(
    fake_time: FakeTime, state: Any, expected: str
) -> None:
    with pytest.raises(WaitTimeoutError) as caught:
        wait_until(
            lambda: None, 1, description=f'Main.save Button[AutomationId="Save"] to be {state}'
        )
    assert str(caught.value).startswith(expected)
