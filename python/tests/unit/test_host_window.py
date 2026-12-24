from __future__ import annotations

import ctypes
from typing import Any

import pytest

from wintestkit.uia import win32


@pytest.mark.parametrize(("owner", "expected"), [(10, 123), (12, 123), (99, None)])
def test_foreground_window_must_belong_to_the_host_process_ancestry(
    monkeypatch: pytest.MonkeyPatch, owner: int, expected: int | None
) -> None:
    records = iter([(12, 11), (11, 10), (10, 0), (99, 0)])

    def advance(_snapshot: object, pointer: Any) -> bool:
        record = next(records, None)
        if record is None:
            return False
        entry = ctypes.cast(pointer, ctypes.POINTER(win32.PROCESSENTRY32W)).contents
        entry.th32ProcessID, entry.th32ParentProcessID = record
        return True

    closed: list[int] = []
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 123)
    monkeypatch.setattr(win32, "window_pid", lambda _hwnd: owner)
    monkeypatch.setattr(win32, "CreateToolhelp32Snapshot", lambda *_args: 456)
    monkeypatch.setattr(win32, "Process32FirstW", advance)
    monkeypatch.setattr(win32, "Process32NextW", advance)
    monkeypatch.setattr(win32, "CloseHandle", closed.append)
    assert win32.foreground_window_for_process(12) == expected
    assert closed == [456]


def test_foreground_window_lookup_rejects_missing_window_or_process_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 0)
    assert win32.foreground_window_for_process(12) is None
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 123)
    monkeypatch.setattr(win32, "window_pid", lambda _hwnd: 10)
    monkeypatch.setattr(win32, "CreateToolhelp32Snapshot", lambda *_args: None)
    assert win32.foreground_window_for_process(12) is None


@pytest.mark.parametrize(
    ("windows", "foreground", "expected"),
    [
        ({12: [], 11: [5], 10: [1, 2]}, 9, 5),  # the nearest process with a window counts
        ({12: [], 11: [5, 6]}, 6, 6),
        ({12: [], 11: [5, 6]}, 9, None),  # it could be either
        ({12: [], 11: [7]}, 9, None),  # a window without a title is not a main window
        ({}, 5, None),
    ],
)
def test_the_host_window_is_the_foreground_one_or_the_only_one(
    monkeypatch: pytest.MonkeyPatch,
    windows: dict[int, list[int]],
    foreground: int,
    expected: int | None,
) -> None:
    monkeypatch.setattr(win32, "_ancestry", lambda process_id: [process_id, 11, 10])
    monkeypatch.setattr(win32, "top_level_windows", lambda pids: windows.get(*pids, []))
    monkeypatch.setattr(win32, "window_text", lambda hwnd: "" if hwnd == 7 else "Editor")
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: foreground)
    assert win32.host_window(12) == expected
