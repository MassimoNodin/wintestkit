"""Companion processes: other exes that belong to the application under test."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from wintestkit import app as app_module
from wintestkit.app import App
from wintestkit.uia import win32

HELPER_WINDOW = 300


class Desktop:
    """A main process that has exited and a companion that is still open."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, closes: bool) -> None:
        self.now = 0.0
        self.processes: list[tuple[int, str]] = [(20, "Helper.exe")]
        self.posted: list[int] = []
        self.killed: list[str] = []
        self.closes = closes
        monkeypatch.setattr(win32, "list_processes", lambda: list(self.processes))
        monkeypatch.setattr(win32, "top_level_windows", self.windows)
        monkeypatch.setattr(win32, "PostMessageW", self.post)
        monkeypatch.setattr(App, "pids", property(lambda app: []))
        monkeypatch.setattr(App, "close_web", lambda app: None)
        monkeypatch.setattr(App, "detach_inspector", lambda app: None)
        monkeypatch.setattr(app_module.subprocess, "run", self.run)
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        monkeypatch.setattr(app_module, "time", clock)

    def windows(self, pids: set[int] | None = None, visible_only: bool = True) -> list[int]:
        return [HELPER_WINDOW] if pids and 20 in pids and self.processes else []

    def post(self, hwnd: int, message: int, wparam: int, lparam: int) -> None:
        self.posted.append(hwnd)
        if self.closes:
            self.processes.clear()

    def run(self, command: list[str], **kwargs: Any) -> None:
        self.killed.append(command[2])
        self.processes = [entry for entry in self.processes if str(entry[0]) != command[2]]

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_companion_processes_leave_out_copies_from_before_the_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processes = [(7, "Main.exe"), (21, "helper.exe"), (20, "Helper.exe"), (30, "Viewer.exe")]
    monkeypatch.setattr(win32, "list_processes", lambda: processes)
    app = App("Main.exe", companions=("Helper.exe", "Viewer", "Absent.exe"))
    assert app.companion_processes() == {
        "Helper.exe": [20, 21],
        "Viewer": [30],
        "Absent.exe": [],
    }
    assert app.earlier_companion_processes() == {}
    app._companion_baseline = frozenset({20, 99})  # already running when the app was launched
    assert app.companion_pids == [21, 30]
    assert app.earlier_companion_processes() == {"Helper.exe": [20]}
    assert App("Main.exe").companion_pids == []


def test_a_companion_that_closes_with_the_app_is_not_killed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop = Desktop(monkeypatch, closes=True)
    App("Main.exe", launched=True, companions=("Helper.exe",)).close(timeout=5)
    assert desktop.posted == [HELPER_WINDOW]
    assert desktop.killed == []


def test_a_launched_apps_companion_is_killed_when_it_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop = Desktop(monkeypatch, closes=False)
    App("Main.exe", launched=True, companions=("Helper.exe",)).close(timeout=5)
    assert desktop.posted == [HELPER_WINDOW]
    assert desktop.killed == ["20"]
    assert desktop.now >= 5


def test_an_attached_apps_companion_is_asked_but_never_killed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop = Desktop(monkeypatch, closes=False)
    App("Main.exe", companions=("Helper.exe",)).close(timeout=5)
    assert desktop.posted == [HELPER_WINDOW]
    assert desktop.killed == []


def test_kill_stops_the_companions_too(monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = Desktop(monkeypatch, closes=False)
    monkeypatch.setattr(App, "pids", property(lambda app: [7]))
    monkeypatch.setattr(App, "wait_for_exit", lambda app, timeout: True)
    monkeypatch.setattr(App, "is_running", lambda app: False)
    App("Main.exe", launched=True, companions=("Helper.exe",)).kill()
    assert desktop.killed == ["7", "20"]
