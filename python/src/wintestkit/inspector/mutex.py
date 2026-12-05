"""Cancellable named mutexes shared by inspector controllers."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager

from wintestkit.errors import InspectorUnavailableError


@contextmanager
def named_mutex(name: str, cancel: threading.Event, message: str) -> Generator[None]:
    if os.name != "nt":
        if cancel.is_set():
            raise InspectorUnavailableError("Inspector attach was cancelled", code="cancelled")
        yield
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.WaitForSingleObject.restype = ctypes.c_ulong
    kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    acquired = False
    try:
        limit = time.monotonic() + 30.0
        while True:
            if cancel.is_set():
                raise InspectorUnavailableError("Inspector attach was cancelled", code="cancelled")
            remaining = limit - time.monotonic()
            if remaining <= 0:
                raise InspectorUnavailableError(
                    message,
                    code="timeout",
                    title="Another WinTestKit window is still connecting to {app}.",
                    next_step="Wait a moment and try again.",
                    actions=("retry", "details"),
                )
            result = kernel.WaitForSingleObject(handle, max(1, min(50, int(remaining * 1000))))
            if result in (0, 0x80):
                acquired = True
                if cancel.is_set():
                    raise InspectorUnavailableError(
                        "Inspector attach was cancelled", code="cancelled"
                    )
                break
            if result != 0x102:
                raise ctypes.WinError(ctypes.get_last_error())
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)
