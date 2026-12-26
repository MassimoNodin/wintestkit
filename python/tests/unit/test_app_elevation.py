"""Elevated launches (``runas``) and the UIPI check, on a fake Win32 and shell layer."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from wintestkit import app as app_module
from wintestkit import runtime
from wintestkit.app import App, _HandleProcess  # pyright: ignore[reportPrivateUsage]
from wintestkit.config import load_config
from wintestkit.errors import AppError, ConfigError, ElevationError, LaunchDeclinedError
from wintestkit.pytest_plugin import launch_app
from wintestkit.uia import win32


class Shell:
    """What the shell and the process table do; every Win32 call the code makes goes through it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runner_elevated = False
        self.target_elevated: bool | None = True
        self.exit_code: int | None = None
        self.cancelled = False
        self.fail: OSError | None = None
        self.executed: list[tuple[str, str, str | None]] = []
        self.popen_calls: list[dict[str, Any]] = []
        self.closed_handles: list[int] = []
        self.terminated: list[int] = []
        self.running: list[tuple[int, str]] = []
        self.normal_calls: list[tuple[list[str], str, dict[str, str]]] = []
        self.normal_fail: OSError | None = None
        monkeypatch.setattr(win32, "start_with_normal_rights", self.start_with_normal_rights)
        monkeypatch.setattr(win32, "current_process_is_elevated", lambda: self.runner_elevated)
        monkeypatch.setattr(win32, "process_is_elevated", lambda pid: self.target_elevated)
        monkeypatch.setattr(win32, "shell_execute", self.shell_execute)
        monkeypatch.setattr(win32, "process_exit_code", lambda handle: self.exit_code)
        monkeypatch.setattr(win32, "CloseHandle", self.closed_handles.append)
        monkeypatch.setattr(win32, "TerminateProcess", lambda h, c: self.terminated.append(h))
        monkeypatch.setattr(win32, "list_processes", lambda: list(self.running))
        monkeypatch.setattr(app_module.subprocess, "Popen", self.popen)
        monkeypatch.setattr(
            App, "_wait_for_startup", lambda *a, **k: self.popen_calls.append({"waited": True})
        )
        runtime.reset()

    def shell_execute(
        self, path: str, parameters: str = "", directory: str | None = None, *, verb: str = "runas"
    ) -> tuple[int, int]:
        assert verb == "runas"
        self.executed.append((path, parameters, directory))
        if self.cancelled:
            raise OSError(0, "The operation was canceled by the user", None, win32.ERROR_CANCELLED)
        if self.fail is not None:
            raise self.fail
        self.running.append((700, "Admin.exe"))
        return 55, 700

    def start_with_normal_rights(
        self, command: list[str], cwd: str, env: dict[str, str]
    ) -> tuple[int, int]:
        self.normal_calls.append((command, cwd, env))
        if self.normal_fail is not None:
            raise self.normal_fail
        self.running.append((900, "Admin.exe"))
        return 56, 900

    def popen(self, command: list[str], **kwargs: Any) -> Any:
        self.popen_calls.append({"command": command, **kwargs})
        self.running.append((800, "Admin.exe"))
        return SimpleNamespace(pid=800, poll=lambda: None)


@pytest.fixture
def shell(monkeypatch: pytest.MonkeyPatch) -> Any:
    yield Shell(monkeypatch)
    runtime.reset()


@pytest.fixture
def exe(tmp_path: Path) -> Path:
    path = tmp_path / "Admin.exe"
    path.write_bytes(b"")
    return path


def test_a_non_elevated_runner_asks_the_shell_for_runas(shell: Shell, exe: Path) -> None:
    app = App.launch(exe, args=["--mode", "two words"], cwd=exe.parent, elevated=True)
    assert shell.executed == [(str(exe), '--mode "two words"', str(exe.parent))]
    assert shell.popen_calls == []  # no Popen, and no window wait: UIPI makes it unreachable
    assert app.launched and app.elevated and app.pids == [700]
    assert isinstance(app._popen, _HandleProcess)  # pyright: ignore[reportPrivateUsage]


def test_the_working_directory_defaults_to_the_runners(
    shell: Shell, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(exe.parent)
    App.launch(exe, elevated=True)
    assert shell.executed[0][2] == str(exe.parent)


def test_a_declined_prompt_says_that_nothing_started(shell: Shell, exe: Path) -> None:
    shell.cancelled = True
    with pytest.raises(LaunchDeclinedError, match=r"permission prompt.*declined.*wasn.t started"):
        App.launch(exe, elevated=True)


def test_another_shell_failure_is_an_app_error(shell: Shell, exe: Path) -> None:
    shell.fail = OSError(0, "no association", None, 31)
    with pytest.raises(AppError, match=r"Couldn.t start .*administrator"):
        App.launch(exe, elevated=True)


def test_env_cannot_reach_an_elevated_process(shell: Shell, exe: Path) -> None:
    with pytest.raises(AppError, match="passes no environment variables"):
        App.launch(exe, env={"A": "1"}, elevated=True)
    assert shell.executed == []


def test_a_process_that_dies_at_once_is_reported(shell: Shell, exe: Path) -> None:
    shell.exit_code = 5
    with pytest.raises(AppError, match=r"closed right after it started(?s:.*)exit code 5"):
        App.launch(exe, elevated=True)


def test_an_elevated_runner_starts_it_directly_with_env_and_waits_for_the_window(
    shell: Shell, exe: Path
) -> None:
    shell.runner_elevated = True
    app = App.launch(exe, args=["-x"], env={"A": "1"}, elevated=True)
    assert shell.executed == []
    (call, waited) = shell.popen_calls
    assert call["command"] == [str(exe), "-x"] and call["env"]["A"] == "1"
    assert waited == {"waited": True}
    assert app.elevated


def test_not_elevated_is_the_plain_launch(shell: Shell, exe: Path) -> None:
    app = App.launch(exe)
    assert shell.executed == [] and not app.elevated and len(shell.popen_calls) == 2


def test_an_elevated_runner_can_start_it_with_normal_rights(shell: Shell, exe: Path) -> None:
    shell.runner_elevated = True
    app = App.launch(exe, args=["-x"], cwd=exe.parent, env={"A": "1"}, elevated=False)
    [(command, cwd, env)] = shell.normal_calls
    assert (command, cwd, env["A"]) == ([str(exe), "-x"], str(exe.parent), "1")
    assert shell.popen_calls == [{"waited": True}]
    assert app.pids == [900] and not app.elevated


@pytest.mark.parametrize(("runner_elevated", "elevated"), [(True, None), (False, False)])
def test_it_keeps_the_runners_rights_otherwise(
    shell: Shell, exe: Path, runner_elevated: bool, elevated: bool | None
) -> None:
    shell.runner_elevated = runner_elevated
    App.launch(exe, elevated=elevated)
    assert shell.normal_calls == [] and len(shell.popen_calls) == 2


def test_a_program_that_always_wants_administrator_rights_gets_them_from_an_elevated_runner(
    shell: Shell, exe: Path
) -> None:
    shell.runner_elevated = True
    shell.normal_fail = OSError(0, "The requested operation requires elevation", None, 740)
    assert App.launch(exe, elevated=False).pids == [800]


def test_a_failed_start_with_normal_rights_is_an_app_error(shell: Shell, exe: Path) -> None:
    shell.runner_elevated = True
    shell.normal_fail = OSError("Windows has no desktop")
    with pytest.raises(AppError, match=r"Couldn.t start Admin(?s:.*)no desktop"):
        App.launch(exe, elevated=False)


def test_a_program_started_with_normal_rights_gets_its_arguments_folder_and_variables(
    tmp_path: Path,
) -> None:
    out = tmp_path / "said by child.txt"
    code = (
        "import os, sys, pathlib;"
        "pathlib.Path(sys.argv[1]).write_text('|'.join([os.environ['WTK_X'], os.getcwd()]))"
    )
    command = [sys.executable, "-c", code, str(out)]
    env = {**os.environ, "WTK_X": "a b"}
    try:
        handle, pid = win32.start_with_normal_rights(command, str(tmp_path), env)
    except OSError as error:
        # Windows allows it only to an administrator (1314), and a service has no desktop.
        if win32.current_process_is_elevated() and win32.GetShellWindow():
            raise
        pytest.skip(str(error))
    process = _HandleProcess(handle, pid)
    assert process.wait(timeout=30) == 0
    assert out.read_text() == f"a b|{tmp_path}"


def test_the_handle_process_follows_the_exit_and_closes_its_handle(shell: Shell) -> None:
    process = _HandleProcess(55, 700)
    assert process.poll() is None
    shell.exit_code = 3
    assert process.poll() == 3 and process.poll() == 3
    assert shell.closed_handles == [55]
    process.kill()  # nothing left to terminate
    assert shell.terminated == []


def test_the_handle_process_can_be_waited_for_and_killed(
    shell: Shell, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _HandleProcess(55, 700)
    monkeypatch.setattr(app_module.time, "sleep", lambda s: None)
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=0)
    process.terminate()
    assert shell.terminated == [55]
    shell.exit_code = 0
    assert process.wait(timeout=1) == 0


# -- driving an elevated app from a runner that is not elevated -------------------------------------


def test_a_lower_integrity_runner_gets_a_clear_error_for_every_window_lookup(shell: Shell) -> None:
    shell.running = [(700, "Admin.exe")]
    app = App.attach(process="Admin.exe")
    for call in (app.top_level_windows, app.main_window, app.close):
        with pytest.raises(
            ElevationError, match=r"runs as administrator and WinTestKit doesn.t.*Start VS Code"
        ):
            call()


def test_nothing_is_wrong_when_the_runner_is_elevated_or_the_target_is_not(shell: Shell) -> None:
    shell.running = [(700, "Admin.exe")]
    app = App.attach(process="Admin.exe")
    shell.runner_elevated = True
    app.ensure_drivable()
    shell.runner_elevated, shell.target_elevated = False, False
    app.ensure_drivable()
    shell.target_elevated = None  # token not readable: nothing proves a mismatch
    App.attach(process="Admin.exe").ensure_drivable()


def test_a_verified_process_is_not_asked_again(shell: Shell) -> None:
    shell.running = [(700, "Admin.exe")]
    app = App.attach(process="Admin.exe")
    shell.target_elevated = False
    app.ensure_drivable()
    shell.target_elevated = True
    app.ensure_drivable()  # cached for that pid


def test_a_refused_kill_of_an_elevated_process_says_why(
    shell: Shell, monkeypatch: pytest.MonkeyPatch
) -> None:
    shell.running = [(700, "Admin.exe")]
    app = App.attach(process="Admin.exe")
    monkeypatch.setattr(app_module.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(app, "wait_for_exit", lambda timeout: False)
    with pytest.raises(ElevationError):
        app.kill()


def test_an_app_that_always_wants_administrator_rights_says_what_to_do(
    shell: Shell, exe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(command: list[str], **kwargs: Any) -> Any:
        raise OSError(0, "The requested operation requires elevation", None, 740)

    monkeypatch.setattr(app_module.subprocess, "Popen", refused)
    with pytest.raises(ElevationError, match=r"Admin always runs as administrator.*Start VS Code"):
        App.launch(exe)


# -- which tests need it -------------------------------------------------------------------------


def test_it_is_not_a_project_setting(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"app\.elevated is an unknown setting"):
        load_config(tmp_path, {"app.path": "A.exe", "app.elevated": True})


def test_the_launch_is_elevated_when_asked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(win32, "pids_by_name", lambda name: [])
    monkeypatch.setattr(App, "launch", staticmethod(lambda path, **kw: seen.append(kw)))
    config = load_config(tmp_path, {"app.path": "A.exe"})
    launch_app(config)
    launch_app(config, elevated=True)
    assert [kwargs["elevated"] for kwargs in seen] == [None, True]
    assert seen[1]["owned_only"] is True


def test_only_a_process_that_exists_can_be_out_of_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    ended, system = 0xFFFFFFF0, 4  # Windows lets nobody open its own process
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: False)
    assert win32.process_is_out_of_reach(ended) is False
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: None)
    assert [win32.process_is_out_of_reach(pid) for pid in (ended, system)] == [False, True]
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: False)
    assert not win32.process_is_out_of_reach(system)
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: True)
    assert win32.process_is_out_of_reach(system)
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: True)
    assert not win32.process_is_out_of_reach(system)
