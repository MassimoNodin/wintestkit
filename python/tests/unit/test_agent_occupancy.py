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
MOST = probe.MAX_SESSIONS_PER_PROCESS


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
    assert probe.agent_occupancy(pid, MOST) == "free"
    assert not probe.agent_active(pid)


def test_single_session_agent_is_exclusive(kernel: Any, handles: list[int], pid: int) -> None:
    _legacy(kernel, handles, pid)
    assert probe.agent_occupancy(pid, MOST) == "exclusive"


def test_agent_is_full_at_the_wanted_limit_or_at_its_own(
    kernel: Any, handles: list[int], pid: int
) -> None:
    slots = _slots(kernel, handles, pid)
    _legacy(kernel, handles, pid)
    for _ in range(3):
        assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0  # three running sessions
    assert probe.agent_active(pid)
    # The limit can move either way while they run: the agent has slots to spare.
    assert [probe.agent_occupancy(pid, limit) for limit in (1, 3, 4, MOST)] == [
        "full",
        "full",
        "shared",
        "shared",
    ]
    for _ in range(MOST - 3):
        assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0
    assert probe.agent_occupancy(pid, MOST + 1) == "full"


def test_full_agent_frees_a_slot_when_a_session_ends(
    kernel: Any, handles: list[int], pid: int
) -> None:
    slots = _slots(kernel, handles, pid)
    _legacy(kernel, handles, pid)
    for _ in range(probe.MAX_SESSIONS_PER_PROCESS):
        assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0
    assert probe.agent_occupancy(pid, MOST) == "full"
    assert kernel.ReleaseSemaphore(slots, 1, None)
    assert probe.agent_occupancy(pid, MOST) == "shared"


def test_sessions_are_counted_without_taking_a_slot(
    kernel: Any, handles: list[int], pid: int
) -> None:
    limit = probe.MAX_SESSIONS_PER_PROCESS
    assert probe.agent_sessions(pid) == (0, 0)
    slots = _slots(kernel, handles, pid)
    _legacy(kernel, handles, pid)
    assert probe.agent_sessions(pid) == (0, limit)
    for running in range(1, limit + 1):
        assert kernel.WaitForSingleObject(slots, 0) == _WAIT_OBJECT_0
        assert probe.agent_sessions(pid) == (running, limit)
    assert kernel.ReleaseSemaphore(slots, 1, None)
    assert probe.agent_sessions(pid) == (limit - 1, limit)


def test_single_session_agent_counts_as_one(kernel: Any, handles: list[int], pid: int) -> None:
    _legacy(kernel, handles, pid)
    assert probe.agent_sessions(pid) == (1, 1)


def test_slot_name_held_by_another_kind_of_object_is_ignored(
    kernel: Any, handles: list[int], pid: int
) -> None:
    handle = kernel.CreateMutexW(None, False, f"Local\\WinTestKit.Inspector.Sessions.{pid}")
    assert handle
    handles.append(handle)
    assert probe.agent_occupancy(pid, MOST) == "free"
