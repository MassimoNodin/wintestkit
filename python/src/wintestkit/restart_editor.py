"""Restart VS Code as administrator, from outside it.

The extension runs ``python -m wintestkit.restart_editor <pid> <program> [arguments]`` with the
process id of VS Code's main process, and closes VS Code once this prints ``ready``. All windows
have to close first: a VS Code that is still open would take in the new start with its own rights.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys

from wintestkit.uia import win32

#: How long someone may take to answer VS Code's questions about unsaved files while it closes.
CLOSE_SECONDS = 600
WAIT_OBJECT_0 = 0


def _claim(pid: int) -> int | None:
    """A handle that makes this the only restart of that VS Code, or ``None``: one is waiting."""
    handle = win32.CreateMutexW(None, True, f"Local\\wintestkit-restart-{pid}")
    if handle and ctypes.get_last_error() != win32.ERROR_ALREADY_EXISTS:
        return int(handle)
    if handle:
        win32.CloseHandle(handle)
    return None


def _start(program: str, arguments: list[str]) -> None:
    line, folder = subprocess.list2cmdline(arguments), os.path.dirname(program)
    # Whoever declines Windows' question gets VS Code back as it was.
    for verb in ("runas", "open"):
        with contextlib.suppress(OSError):
            handle, _ = win32.shell_execute(program, line, folder, verb=verb)
            win32.CloseHandle(handle)
            return


def main(arguments: list[str]) -> int:
    pid, program = int(arguments[0]), arguments[1]
    if _claim(pid) is None:
        print("waiting", flush=True)
        return 0
    editor = win32.OpenProcess(win32.SYNCHRONIZE, False, pid)
    if not editor:
        return 1
    print("ready", flush=True)
    if win32.WaitForSingleObject(editor, CLOSE_SECONDS * 1000) == WAIT_OBJECT_0:
        _start(program, arguments[2:])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
