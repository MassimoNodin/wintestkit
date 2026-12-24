"""The names of running processes are read once and then only for the processes that started."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from wintestkit.uia import win32


class Machine:
    """The running processes, and how often their names were read."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.running = [(0, "[System Process]"), (4, "System"), (100, "a.exe"), (200, "b.exe")]
        self.now = 100.0
        self.all_read = 0
        self.one_read: list[int] = []
        self.protected: set[int] = set()
        monkeypatch.setattr(win32, "time", SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(win32, "_processes_read", (float("-inf"), []))
        monkeypatch.setattr(win32, "_process_ids", lambda: [pid for pid, _ in self.running])
        monkeypatch.setattr(win32, "_read_processes", self.read_all)
        monkeypatch.setattr(win32, "process_image_name", self.read_one)

    def read_all(self) -> list[tuple[int, str]]:
        self.all_read += 1
        return list(self.running)

    def read_one(self, pid: int) -> str | None:
        self.one_read.append(pid)
        return None if pid in self.protected else dict(self.running)[pid]


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Machine:
    machine = Machine(monkeypatch)
    assert win32.list_processes() == machine.running
    return machine


def test_names_are_kept_while_processes_end(machine: Machine) -> None:
    del machine.running[2]
    assert win32.list_processes() == machine.running
    assert (machine.all_read, machine.one_read) == (1, [])


def test_only_the_name_of_a_started_process_is_read_and_only_once(machine: Machine) -> None:
    machine.running.append((300, "c.exe"))
    for _ in range(3):
        assert win32.list_processes() == machine.running
    assert (machine.all_read, machine.one_read) == (1, [300])


def test_a_process_that_got_the_id_of_another_is_noticed(machine: Machine) -> None:
    machine.running = [*machine.running[:2], (200, "b.exe"), (100, "new.exe")]
    assert win32.list_processes() == machine.running
    assert machine.one_read == [100]


def test_all_names_are_read_again_for_a_protected_or_for_many_new_processes(
    machine: Machine,
) -> None:
    machine.running.append((300, "guard.exe"))
    machine.protected.add(300)
    assert win32.list_processes() == machine.running
    assert machine.all_read == 2
    machine.running += [(1000 + number, "many.exe") for number in range(100)]
    assert win32.list_processes() == machine.running
    assert machine.all_read == 3
    assert len(machine.one_read) <= 1 + 32


def test_names_are_read_again_after_a_second(machine: Machine) -> None:
    machine.now += 1.1
    assert win32.list_processes() == machine.running
    assert machine.all_read == 2


def test_the_caller_may_change_the_list_it_gets(machine: Machine) -> None:
    win32.list_processes().clear()
    assert win32.list_processes() == machine.running
