"""Process metadata failures must remain isolated."""

import ctypes as c
from typing import Any

import pytest
from rpc_support import make_server, request

from wintestkit.uia import process_info as info


def test_independent_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[int] = []
    monkeypatch.setattr(info, "open_process", lambda *_: 123)
    monkeypatch.setattr(info, "close", lambda handle: closed.append(handle))
    monkeypatch.setattr(info, "image", lambda *_: 0)
    monkeypatch.setattr(info, "query", lambda *_: -1)
    monkeypatch.setattr(info, "token_open", lambda *_: 0)
    monkeypatch.setattr(info, "snapshot", lambda *_: c.c_void_p(-1).value)
    monkeypatch.setattr(info, "handles", lambda *_: 0)
    monkeypatch.setattr(info, "memory", lambda *_: 0)
    monkeypatch.setattr(info, "priority", lambda *_: 0)
    monkeypatch.setattr(info, "session", lambda *_: 0)
    monkeypatch.setattr(info, "wow2", lambda *_: 0)
    result = info.read_process(42)
    assert result["Id"] == {"value": 42}
    assert result["UserName"].get("reason")
    assert result["CommandLine"].get("reason")
    assert len(result) == 13
    assert closed == [123]


def test_process_properties_rpc(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    monkeypatch.setattr(info, "read_process", lambda pid: {"Id": {"value": pid}})
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "list_processes", lambda: [(42, "demo.exe"), (7, "DEMO.EXE")])
    monkeypatch.setattr(win32, "process_creation_time", lambda pid: {42: 20.0, 7: 10.0}[pid])
    result = request(server, output, "inspect.properties", {"nodeId": "process:42"})["result"]
    assert result["process"]["Id"] == {"value": 42}
    assert result["process"]["Index"] == {"value": 2}
    assert result["info"]["controlType"] == "Process"


def test_all_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    def put(ptr: Any, kind: Any, value: Any) -> None:
        c.cast(ptr, c.POINTER(kind))[0] = value

    closed: list[Any] = []
    monkeypatch.setattr(info, "open_process", lambda *_: 123)
    monkeypatch.setattr(info, "close", lambda handle: closed.append(handle))

    def image(_handle: Any, _flags: Any, buf: Any, _size: Any) -> int:
        buf.value = r"C:\bin\demo.exe"
        return 1

    monkeypatch.setattr(info, "image", image)

    def query(_handle: Any, _kind: Any, buf: Any, size: int, needed: Any) -> int:
        put(needed, info.D, 128)
        if not size:
            return -1
        text = "demo --arg"
        address = c.addressof(buf) + c.sizeof(info.UnicodeString)
        c.memmove(address, c.create_unicode_buffer(text), (len(text) + 1) * 2)
        entry = info.UnicodeString.from_buffer(buf)
        entry.length, entry.buffer = len(text) * 2, address
        return 0

    monkeypatch.setattr(info, "query", query)
    monkeypatch.setattr(info, "token_open", lambda _h, _f, out: (put(out, info.H, 456), 1)[1])

    def token(_h: Any, _kind: Any, buf: Any, size: Any, needed: Any) -> int:
        put(needed, info.D, c.sizeof(info.P))
        if not size:
            return 0
        put(buf, info.P, 789)
        return 1

    monkeypatch.setattr(info, "token_info", token)

    def lookup(_sys: Any, _sid: Any, name: Any, ns: Any, domain: Any, ds: Any, _use: Any) -> int:
        if name is None:
            put(ns, info.D, 5)
            put(ds, info.D, 2)
            return 0
        name.value, domain.value = "user", "d"
        return 1

    monkeypatch.setattr(info, "lookup", lookup)
    monkeypatch.setattr(info, "priority", lambda *_: 0x20)
    monkeypatch.setattr(info, "snapshot", lambda *_: 999)

    def first(_snap: Any, entry: Any) -> int:
        c.cast(entry, c.POINTER(info.Thread))[0].owner = 42
        return 1

    monkeypatch.setattr(info, "thread_first", first)
    monkeypatch.setattr(info, "thread_next", lambda *_: 0)
    monkeypatch.setattr(info, "handles", lambda _h, out: (put(out, info.D, 7), 1)[1])

    def memory(_h: Any, out: Any, _size: Any) -> int:
        data = c.cast(out, c.POINTER(info.Memory))[0]
        data.WorkingSetSize, data.PrivateUsage = 2048, 4096
        return 1

    monkeypatch.setattr(info, "memory", memory)
    monkeypatch.setattr(info, "session", lambda _pid, out: (put(out, info.D, 3), 1)[1])
    monkeypatch.setattr(
        info,
        "wow2",
        lambda _h, machine, native: (
            put(machine, info.w.WORD, 0),
            put(native, info.w.WORD, 0x8664),
            1,
        )[2],
    )
    monkeypatch.setattr(info, "version_size", lambda *_: 64)
    monkeypatch.setattr(info, "version_info", lambda *_: 1)
    version = (info.D * 4)(0, 0, 0x00010002, 0x00030004)

    def version_query(_buf: Any, _path: Any, ptr: Any, length: Any) -> int:
        put(ptr, info.P, c.addressof(version))
        put(length, info.w.UINT, c.sizeof(version))
        return 1

    monkeypatch.setattr(info, "version_query", version_query)
    result = info.read_process(42)
    assert {key: value.get("value") for key, value in result.items()} == {
        "ProcessName": "demo",
        "Id": 42,
        "Path": r"C:\bin\demo.exe",
        "CommandLine": "demo --arg",
        "UserName": "user",
        "Priority": "Normal",
        "ThreadCount": 1,
        "HandleCount": 7,
        "MemUsage": 2,
        "VMSize": 4,
        "SessionId": 3,
        "Bitness": 64,
        "FileVersion": "1.2.3.4",
    }
    assert [getattr(item, "value", item) for item in closed] == [456, 999, 123]
