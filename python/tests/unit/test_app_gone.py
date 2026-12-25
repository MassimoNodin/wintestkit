"""An application that has ended, doesn't answer, or ends right after its start."""

from __future__ import annotations

import weakref
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit import app as app_module
from wintestkit import runtime
from wintestkit.app import App
from wintestkit.config import load_config
from wintestkit.engine import query, waits
from wintestkit.errors import (
    AppClosedError,
    AppError,
    AppNotRespondingError,
    AppNotRunningError,
    UIAError,
    WindowNotFoundError,
)
from wintestkit.expect import expect
from wintestkit.model import Element, Elements, Page, Window
from wintestkit.uia import element, win32

UIA_TIMEOUT = -2146233083


class OrdersPage(Page):
    window = Window("Name", "Orders")
    save = Element("AutomationId", "Save")
    rows = Elements("AutomationId", "Row")


class AnyWindowPage(Page):
    save = Element("AutomationId", "Save")


class Desktop:
    """The processes and windows of a computer, and a clock that only waiting moves."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 100.0
        self.processes: dict[int, str] = {1: "Orders.exe"}
        self.started: dict[int, str] = {}
        self.windows: dict[int, str] = {10: "Orders"}
        self.frozen = False
        self.hung = False
        self.asked = 0
        self.on_sleep: Callable[[], None] = lambda: None
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep, time=lambda: self.now)
        monkeypatch.setattr(app_module, "time", clock)
        monkeypatch.setattr(app_module, "_APPS", weakref.WeakSet())
        monkeypatch.setattr("wintestkit.model.time", clock)
        monkeypatch.setattr(waits, "_clock", lambda: self.now)
        monkeypatch.setattr(waits, "_sleep", self.sleep)
        monkeypatch.setattr(win32, "list_processes", lambda: list(self.processes.items()))
        monkeypatch.setattr(win32, "started_by", lambda pids, since=0.0: dict(self.started))
        monkeypatch.setattr(
            win32,
            "top_level_windows",
            lambda pids=None, visible_only=True: list(self.windows) if self.processes else [],
        )
        monkeypatch.setattr(win32, "window_owner", lambda hwnd: 0)
        monkeypatch.setattr(win32, "window_pid", lambda hwnd: 1)
        monkeypatch.setattr(win32, "window_text", lambda hwnd: self.windows.get(hwnd, ""))
        monkeypatch.setattr(win32, "IsWindow", lambda hwnd: hwnd in self.windows)
        monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: hwnd in self.windows)
        monkeypatch.setattr(win32, "is_hung_window", lambda hwnd: self.hung)
        monkeypatch.setattr(win32, "await_answer", lambda hwnd, timeout: True)
        monkeypatch.setattr(element, "from_handle", self.from_handle)
        monkeypatch.setattr(App, "ensure_drivable", lambda self: None)
        monkeypatch.setattr(App, "_wait_for_input_idle", lambda *args: None)

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.01)
        self.on_sleep()

    def from_handle(self, hwnd: int) -> Any:
        self.asked += 1
        if self.frozen:
            self.now += 2.0  # what UI Automation waits
            raise UIAError("Operation timed out.", UIA_TIMEOUT)
        window = FakeElement(
            "Window",
            self.windows[hwnd],
            children=[FakeElement("Button", "Save", automation_id="Save")],
        )
        window.native_window_handle = hwnd
        return window


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    runtime.reset()
    runtime.set_config(load_config(tmp_path, {"timeout": 10.0, "backend": "uia"}))
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    yield Desktop(monkeypatch)
    runtime.reset()


def launched(code: int | None = 0xE0434352) -> App:
    app = App(
        "Orders.exe",
        launched=True,
        popen=SimpleNamespace(pid=1, poll=lambda: code),  # type: ignore[arg-type]
    )
    app._known_pids.add(1)
    return app


# -- the application has ended -------------------------------------------------------------------


def test_a_wait_ends_soon_after_the_launched_app_has_ended(desktop: Desktop) -> None:
    desktop.processes.clear()
    began = desktop.now
    with pytest.raises(AppClosedError) as caught:
        OrdersPage(launched()).save.click()
    assert 2.0 <= desktop.now - began < 3.0
    first, details = str(caught.value).splitlines()
    assert first == (
        "Orders isn't running any more, so OrdersPage.save can't be found. "
        "Check whether it was closed or crashed."
    )
    assert "exit code 0xE0434352 (an error in the app that nothing handled)" in details
    assert details.endswith("(waited 2.1s)")


def test_the_whole_timeout_is_waited_for_an_app_that_was_attached_to(desktop: Desktop) -> None:
    desktop.processes.clear()
    began = desktop.now
    with pytest.raises(AppClosedError, match="Orders isn't running, so"):
        OrdersPage(App("Orders.exe")).save.click(timeout=6)
    assert desktop.now - began >= 6.0


def test_an_app_that_starts_again_in_time_is_found(desktop: Desktop) -> None:
    desktop.processes.clear()
    began = desktop.now

    def restart() -> None:
        if desktop.now - began > 1.5:
            desktop.processes[2] = "Orders.exe"

    desktop.on_sleep = restart
    assert OrdersPage(launched()).save.resolve().name == "Save"


@pytest.mark.parametrize("successor", ["started", "companion"])
def test_an_app_that_another_process_carries_on_for_has_not_ended(
    desktop: Desktop, successor: str
) -> None:
    app = launched(0)
    if successor == "started":
        desktop.processes = {7: "Updater.exe"}
        desktop.started = {7: "Updater.exe"}
    else:
        app.companions = ("Helper.exe",)
        desktop.processes = {8: "Helper.exe"}
    desktop.windows.clear()
    began = desktop.now
    with pytest.raises(WindowNotFoundError) as caught:
        OrdersPage(app).save.click(timeout=5)
    assert not isinstance(caught.value, AppClosedError)
    assert desktop.now - began >= 5.0


def test_the_windows_error_reporter_does_not_carry_on_for_an_app(desktop: Desktop) -> None:
    desktop.processes.clear()
    desktop.started = {9: "WerFault.exe"}
    with pytest.raises(AppClosedError):
        OrdersPage(launched()).window.resolve()


def test_nothing_of_an_ended_app_is_there(desktop: Desktop) -> None:
    desktop.processes.clear()
    for page in (OrdersPage(launched()), AnyWindowPage(launched())):
        assert not page.save.exists()
        assert not page.save.is_visible()
        page.save.wait_for("detached", timeout=0)
        expect(page.save, timeout=0).not_.to_exist()
        expect(page.save, timeout=0).to_be_hidden()


def test_a_check_says_that_the_app_has_ended(desktop: Desktop) -> None:
    desktop.processes.clear()
    began = desktop.now
    with pytest.raises(AssertionError) as caught:
        expect(OrdersPage(launched()).save).to_be_enabled()
    assert desktop.now - began < 3.0
    assert str(caught.value).splitlines()[0] == (
        "Orders isn't running any more, so OrdersPage.save can't be found (waited 2.1 s). "
        "Check whether it was closed or crashed."
    )


def test_the_main_window_of_an_ended_app_still_says_that_it_is_not_running(
    desktop: Desktop,
) -> None:
    desktop.processes.clear()
    with pytest.raises(AppNotRunningError, match="is not running"):
        launched().main_window()


# -- the application doesn't answer --------------------------------------------------------------


def test_a_frozen_app_is_not_reported_as_closed(desktop: Desktop) -> None:
    desktop.frozen = True
    began = desktop.now
    with pytest.raises(AppNotRespondingError) as caught:
        OrdersPage(App("Orders.exe")).save.click(timeout=3)
    assert str(caught.value) == (
        "Orders is open but hasn't responded for 4 s. It may be busy or hanging. "
        "Check what it's doing, or wait longer with timeout=."
    )
    assert desktop.now - began < 6.0


def test_a_window_known_to_hang_is_not_asked_again(desktop: Desktop) -> None:
    desktop.frozen = desktop.hung = True
    with pytest.raises(AppNotRespondingError):
        OrdersPage(App("Orders.exe")).save.click(timeout=5)
    assert desktop.asked == 1


def test_an_app_that_is_only_slow_is_waited_for(desktop: Desktop) -> None:
    desktop.frozen = True
    began = desktop.now

    def answer() -> None:
        desktop.frozen = desktop.now - began < 5

    desktop.on_sleep = answer
    page = OrdersPage(App("Orders.exe"))
    assert page.save.exists()
    assert desktop.now - began >= 5


def test_questions_about_a_frozen_app_are_not_answered_with_no(desktop: Desktop) -> None:
    desktop.frozen = True
    page = OrdersPage(App("Orders.exe"))
    for ask in (page.save.exists, page.save.is_visible, page.rows.count, page.window.exists):
        with pytest.raises(AppNotRespondingError):
            ask()
    with pytest.raises(AppNotRespondingError):
        page.save.wait_for("detached", timeout=1)


@pytest.mark.parametrize("check", ["not_exist", "hidden", "not_visible", "exist", "count"])
def test_no_check_holds_while_the_app_is_frozen(desktop: Desktop, check: str) -> None:
    desktop.frozen = True
    page = OrdersPage(App("Orders.exe"))
    checks: dict[str, Callable[[], object]] = {
        "not_exist": lambda: expect(page.save, timeout=1).not_.to_exist(),
        "hidden": lambda: expect(page.save, timeout=1).to_be_hidden(),
        "not_visible": lambda: expect(page.save, timeout=1).not_.to_be_visible(),
        "exist": lambda: expect(page.save, timeout=1).to_exist(),
        "count": lambda: expect(page.rows, timeout=1).to_have_count(0),
    }
    with pytest.raises(AssertionError, match="Orders is open but hasn't responded for"):
        checks[check]()


def test_another_window_that_is_frozen_does_not_hide_a_missing_one(desktop: Desktop) -> None:
    desktop.frozen = True
    desktop.windows = {10: "Report"}
    with pytest.raises(WindowNotFoundError, match="Couldn't find the 'Orders' window"):
        OrdersPage(App("Orders.exe")).window.resolve(timeout=0)


# -- it ends right after its start ---------------------------------------------------------------


@pytest.fixture
def start(desktop: Desktop, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    exe = tmp_path / "Orders.exe"
    exe.write_bytes(b"")
    desktop.windows.clear()
    desktop.processes = {3: "explorer.exe"}
    monkeypatch.setattr(App, "_attach_window", lambda *args: None)
    monkeypatch.setattr(App, "detach_inspector", lambda self: None)
    monkeypatch.setattr(win32, "process_creation_time", lambda pid: 0.0)

    def launch(code: int, timeout: float = 30.0) -> App:
        monkeypatch.setattr(
            "wintestkit.app.subprocess.Popen",
            lambda *a, **k: SimpleNamespace(pid=1, poll=lambda: code),
        )
        return App.launch(exe, startup_timeout=timeout)

    return launch


def test_a_start_that_fails_at_once_is_reported_soon(desktop: Desktop, start: Any) -> None:
    began = desktop.now
    with pytest.raises(AppError) as caught:
        start(1)
    assert desktop.now - began < 3.0
    assert str(caught.value) == (
        "Orders closed right after it started. Start it by hand to see why.\nDetails: exit code 1."
    )


@pytest.mark.parametrize("handover", ["exit code 0", "a program it started", "an older copy"])
def test_a_start_that_may_hand_over_is_waited_for(
    desktop: Desktop, start: Any, handover: str
) -> None:
    if handover == "a program it started":
        desktop.started = {5: "Setup.exe"}
        desktop.processes[5] = "Setup.exe"
    elif handover == "an older copy":
        desktop.processes[6] = "Orders.exe"
    began = desktop.now
    with pytest.raises(AppError, match="closed without showing a window"):
        start(0 if handover == "exit code 0" else 1, 8.0)
    assert desktop.now - began >= 8.0


def test_a_frozen_window_that_windows_describes_itself_is_no_answer(
    desktop: Desktop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """UI Automation may return a window without its AutomationId when its thread is stuck."""

    def from_outside(hwnd: int) -> Any:
        desktop.now += 2.0
        window = FakeElement("Window", "Orders")
        window.native_window_handle = hwnd
        return window

    monkeypatch.setattr(element, "from_handle", from_outside)
    monkeypatch.setattr(win32, "await_answer", lambda hwnd, timeout: False)
    page = OrdersPage(launched())
    with pytest.raises(AppNotRespondingError):
        page.save.exists()
    # Slow, but the window's thread answers: it is the window itself.
    monkeypatch.setattr(win32, "await_answer", lambda hwnd, timeout: True)
    assert page.window.exists()
