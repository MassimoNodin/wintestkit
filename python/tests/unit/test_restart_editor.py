"""Starting VS Code again as administrator once it has closed."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

import pytest

from wintestkit import restart_editor
from wintestkit.uia import win32

PROGRAM = r"C:\Program Files\VS Code\Code.exe"


@pytest.fixture
def editor() -> Any:
    """A process that closes when its input does, as VS Code does on Quit."""
    process = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    yield process
    process.kill()
    process.wait()


@pytest.fixture
def starts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    seen: list[tuple[str, ...]] = []

    def shell_execute(
        path: str, parameters: str = "", directory: str | None = None, *, verb: str = "runas"
    ) -> tuple[int, int]:
        seen.append((verb, path, parameters, directory or ""))
        if verb == "runas" and "--declined" in parameters:
            raise OSError(0, "The operation was canceled by the user", None, win32.ERROR_CANCELLED)
        return 0, 1

    monkeypatch.setattr(win32, "shell_execute", shell_execute)
    return seen


def test_it_starts_again_as_administrator_after_it_closed(
    editor: Any, starts: list[tuple[str, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    waited = win32.WaitForSingleObject

    def wait(handle: int, milliseconds: int) -> Any:
        assert capsys.readouterr().out == "ready\n"
        assert waited(handle, 0) != restart_editor.WAIT_OBJECT_0 and starts == []
        editor.communicate(b"\n", timeout=30)
        return waited(handle, milliseconds)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(win32, "WaitForSingleObject", wait)
        code = restart_editor.main([str(editor.pid), PROGRAM, "--user-data-dir", r"C:\my data"])
    assert code == 0
    folder = r"C:\Program Files\VS Code"
    assert starts == [("runas", PROGRAM, r'--user-data-dir "C:\my data"', folder)]


def test_a_declined_prompt_brings_it_back_as_it_was(
    editor: Any, starts: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(win32, "WaitForSingleObject", lambda *_: restart_editor.WAIT_OBJECT_0)
    restart_editor.main([str(editor.pid), PROGRAM, "--declined"])
    assert [verb for verb, *_ in starts] == ["runas", "open"]


def test_only_one_window_restarts_it(
    editor: Any, starts: list[tuple[str, ...]], capsys: pytest.CaptureFixture[str]
) -> None:
    claim = restart_editor._claim(editor.pid)  # pyright: ignore[reportPrivateUsage]
    assert claim is not None
    assert restart_editor.main([str(editor.pid), PROGRAM]) == 0
    assert capsys.readouterr().out == "waiting\n"
    assert starts == []
    win32.CloseHandle(claim)


def test_nothing_starts_while_it_stays_open(
    editor: Any, starts: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(restart_editor, "CLOSE_SECONDS", 0)
    assert restart_editor.main([str(editor.pid), PROGRAM]) == 0
    assert starts == []


def test_a_vs_code_that_is_gone_is_left_alone(starts: list[tuple[str, ...]]) -> None:
    # No process has an id this high, and another test run at the same time uses a different one.
    assert restart_editor.main([str(2**31 + os.getpid()), PROGRAM]) == 1
    assert starts == []
