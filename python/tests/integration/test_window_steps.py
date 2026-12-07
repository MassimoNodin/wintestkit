"""Recorded native window paths through a common Open dialog (desktop only)."""

import time

import pytest

from wintestkit.app import App
from wintestkit.finders import from_label
from wintestkit.uia import input as keyboard
from wintestkit.uia import win32

pytestmark = pytest.mark.integration


def test_open_dialog_file_name_window_path() -> None:
    app = App.launch("notepad.exe", startup_timeout=15)
    try:
        win32.SetForegroundWindow(app.main_window().native_window_handle)
        keyboard.press("Ctrl+O")
        deadline = time.monotonic() + 10
        dialog = app.Window("#32770", "Open", 1)
        while not dialog.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        edit = from_label(
            app,
            'Window("#32770", "Open", 1).Window("ComboBoxEx32", "", 1)'
            '.Window("ComboBox", "", 1).Window("Edit", "", 1)',
        )
        assert edit.resolve_once().class_name == "Edit"
    finally:
        app.close(timeout=5)
