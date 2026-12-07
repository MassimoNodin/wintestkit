"""Recorded native window paths through a common Open dialog (desktop only)."""

import pytest

from wintestkit.app import App
from wintestkit.expect import expect
from wintestkit.finders import from_label
from wintestkit.uia import input as keyboard
from wintestkit.uia import win32

pytestmark = pytest.mark.integration


def test_open_dialog_file_name_window_path() -> None:
    app = App.launch("notepad.exe", startup_timeout=15)
    dialog = app.Window("#32770", "Open", 1)
    try:
        assert win32.bring_to_foreground(app.main_window().native_window_handle), (
            "Could not activate Notepad"
        )
        keyboard.press("Ctrl+O")
        expect(dialog, timeout=10).to_exist()
        edit = from_label(
            app,
            'Window("#32770", "Open", 1).Window("ComboBoxEx32", "", 1)'
            '.Window("ComboBox", "", 1).Window("Edit", "", 1)',
        )
        assert edit.resolve_once().class_name == "Edit"
    finally:
        try:
            if dialog.exists():
                dialog.close()
        finally:
            app.close(timeout=5)
