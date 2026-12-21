"""How a loaded agent admits another session, read from the names it keeps open."""

from __future__ import annotations

import ctypes
import os
import random
from collections.abc import Iterator
from ctypes import wintypes
from typing import Any

import pytest

from wintestkit.inspector import probe

pytestmark = pytest.mark.skipif(os.name != "nt", reason="named kernel objects need Windows")

_WAIT_OBJECT_0 = 0


@pytest.fixture
def kernel() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateSemaphoreW.argtypes = [
        ctypes.c_void_p,
        wintypes.LONG,
        wintypes.LONG,
        wintypes.LPCWSTR,
    ]
    kernel.CreateSemaphoreW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseSemaphore.argtypes = [
        wintypes.HANDLE,
        wintypes.LONG,
        ctypes.POINTER(wintypes.LONG),
    ]
    kernel.ReleaseSemaphore.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


@pytest.fixture
def pid() -> int:
    # Names only: no process needs this id, and a random one keeps parallel runs apart.
    return random.randrange(10_000_000, 20_000_000)


@pytest.fixture
def handles(kernel: Any) -> Iterator[list[int]]:
    opened: list[int] = []
    yield opened
    for handle in opened:
        kernel.CloseHandle(handle)


def _slots(kernel: Any, handles: list[int], pid: int) -> int:
    limit = probe.MAX_SESSIONS_PER_PROCESS
    name = f"Local\\WinTestKit.Inspector.Sessions.{pid}"
    handle = kernel.CreateSemaphoreW(None, limit, limit, name)
    assert handle, ctypes.get_last_error()
    handles.append(handle)
    return handle


def _legacy(kernel: Any, handles: list[int], pid: int) -> None:
    handle = kernel.CreateMutexW(None, False, f"Local\\WinTestKit.Inspector.Agent.{pid}")
    assert handle, ctypes.get_last_error()
    handles.append(handle)


def test_no_agent_session_is_free(pid: int) -> None:
    assert probe.agent_occupancy(pid) == "free"
    assert not probe.agent_active(pid)


def test_single_session_agent_is_exclusive(kernel: Any, handles: list[int], pid: int) -> None:
    _legacy(kernel, handles, pid)
    assert probe.agent_occupancy(pid) == "exclusive"


def test_agent_with_free_slots_is_shared_and_keeps_them(
    kernel: Any, handles: list[int], pid: int
) -> None:
    slots = _slots(kernel, handles, pid)
    _legacy(kernel, handles, pid)
    assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0  # one running session
    for _ in range(3):
        assert probe.agent_occupancy(pid) == "shared"
    assert probe.agent_active(pid)
    # Checking gave every slot it took back: the remaining ones are all still free.
    for _ in range(probe.MAX_SESSIONS_PER_PROCESS - 1):
        assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0
    assert probe.agent_occupancy(pid) == "full"


def test_full_agent_frees_a_slot_when_a_session_ends(
    kernel: Any, handles: list[int], pid: int
) -> None:
    slots = _slots(kernel, handles, pid)
    _legacy(kernel, handles, pid)
    for _ in range(probe.MAX_SESSIONS_PER_PROCESS):
        assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0
    assert probe.agent_occupancy(pid) == "full"
    assert kernel.ReleaseSemaphore(slots, 1, None)
    assert probe.agent_occupancy(pid) == "shared"


def test_slot_name_held_by_another_kind_of_object_is_ignored(
    kernel: Any, handles: list[int], pid: int
) -> None:
    handle = kernel.CreateMutexW(None, False, f"Local\\WinTestKit.Inspector.Sessions.{pid}")
    assert handle
    handles.append(handle)
    assert probe.agent_occupancy(pid) == "free"
