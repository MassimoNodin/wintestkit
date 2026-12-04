# pyright: basic
"""Read process metadata using documented Windows queries, without remote memory reads."""

from __future__ import annotations

import ctypes as c
import ntpath
from ctypes import wintypes as w
from typing import Any

k = c.WinDLL("kernel32", use_last_error=True)
a = c.WinDLL("advapi32", use_last_error=True)
n = c.WinDLL("ntdll", use_last_error=True)
p = c.WinDLL("psapi", use_last_error=True)
v = c.WinDLL("version", use_last_error=True)


# Explicit pointer signatures prevent handle truncation on 64-bit Python.
def _sig(dll: Any, name: str, restype: Any, args: list[Any]) -> Any:
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = restype, args
    return fn


H, D, P = w.HANDLE, w.DWORD, c.c_void_p
open_process = _sig(k, "OpenProcess", H, [D, w.BOOL, D])
close = _sig(k, "CloseHandle", w.BOOL, [H])
image = _sig(k, "QueryFullProcessImageNameW", w.BOOL, [H, D, w.LPWSTR, c.POINTER(D)])
query = _sig(n, "NtQueryInformationProcess", c.c_long, [H, D, P, D, c.POINTER(D)])
handles = _sig(k, "GetProcessHandleCount", w.BOOL, [H, c.POINTER(D)])
priority = _sig(k, "GetPriorityClass", D, [H])
session = _sig(k, "ProcessIdToSessionId", w.BOOL, [D, c.POINTER(D)])
token_open = _sig(a, "OpenProcessToken", w.BOOL, [H, D, c.POINTER(H)])
token_info = _sig(a, "GetTokenInformation", w.BOOL, [H, D, P, D, c.POINTER(D)])
lookup = _sig(
    a,
    "LookupAccountSidW",
    w.BOOL,
    [w.LPCWSTR, P, w.LPWSTR, c.POINTER(D), w.LPWSTR, c.POINTER(D), c.POINTER(D)],
)
memory = _sig(p, "GetProcessMemoryInfo", w.BOOL, [H, P, D])
snapshot = _sig(k, "CreateToolhelp32Snapshot", H, [D, D])
thread_first = _sig(k, "Thread32First", w.BOOL, [H, P])
thread_next = _sig(k, "Thread32Next", w.BOOL, [H, P])
version_size = _sig(v, "GetFileVersionInfoSizeW", D, [w.LPCWSTR, c.POINTER(D)])
version_info = _sig(v, "GetFileVersionInfoW", w.BOOL, [w.LPCWSTR, D, D, P])
version_query = _sig(v, "VerQueryValueW", w.BOOL, [P, w.LPCWSTR, c.POINTER(P), c.POINTER(w.UINT)])
try:
    wow2 = _sig(k, "IsWow64Process2", w.BOOL, [H, c.POINTER(w.WORD), c.POINTER(w.WORD)])
except AttributeError:
    wow2 = None
wow = _sig(k, "IsWow64Process", w.BOOL, [H, c.POINTER(w.BOOL)])


class Memory(c.Structure):
    _fields_ = [("cb", D), ("PageFaultCount", D)] + [
        (name, c.c_size_t)
        for name in (
            "PeakWorkingSetSize",
            "WorkingSetSize",
            "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage",
            "PagefileUsage",
            "PeakPagefileUsage",
            "PrivateUsage",
        )
    ]


class Thread(c.Structure):
    _fields_ = [
        ("size", D),
        ("usage", D),
        ("id", D),
        ("owner", D),
        ("base", w.LONG),
        ("delta", w.LONG),
        ("flags", D),
    ]


class UnicodeString(c.Structure):
    _fields_ = [("length", w.USHORT), ("maximum", w.USHORT), ("buffer", P)]


def _check(ok: Any) -> None:
    if not ok:
        raise OSError(c.get_last_error(), "Windows query failed")


def read_process(pid: int) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}

    def read(name: str, fn: Any) -> None:
        try:
            result[name] = {"value": fn()}
        except Exception as exc:
            result[name] = {"reason": str(exc)[:160] or "Unavailable"}

    handle = open_process(0x1000, False, pid)

    def need() -> Any:
        if not handle:
            raise OSError("Cannot open process")
        return handle

    def path() -> str:
        buf, size = c.create_unicode_buffer(32768), D(32768)
        _check(image(need(), 0, buf, c.byref(size)))
        return buf.value

    def command() -> str:
        size = D()
        query(need(), 60, None, 0, c.byref(size))
        if not size.value or size.value > 1024 * 1024:
            raise OSError("Command line unavailable")
        for _ in range(3):
            buf = c.create_string_buffer(size.value)
            status = query(need(), 60, buf, len(buf), c.byref(size))
            if status == 0:
                text = UnicodeString.from_buffer(buf)
                start = text.buffer or 0
                if start < c.addressof(buf) or start + text.length > c.addressof(buf) + len(buf):
                    raise OSError("Invalid command line buffer")
                return c.wstring_at(start, text.length // 2)
            if size.value <= len(buf) or size.value > 1024 * 1024:
                break
        raise OSError("Command line query failed")

    def username() -> str:
        token = H()
        _check(token_open(need(), 8, c.byref(token)))
        try:
            size = D()
            token_info(token, 1, None, 0, c.byref(size))
            if not size.value:
                raise OSError("Token user unavailable")
            buf = c.create_string_buffer(size.value)
            _check(token_info(token, 1, buf, size, c.byref(size)))
            sid = c.cast(buf, c.POINTER(P))[0]
            ns, ds, use = D(), D(), D()
            lookup(None, sid, None, c.byref(ns), None, c.byref(ds), c.byref(use))
            name, domain = (
                c.create_unicode_buffer(ns.value or 1),
                c.create_unicode_buffer(ds.value or 1),
            )
            _check(lookup(None, sid, name, c.byref(ns), domain, c.byref(ds), c.byref(use)))
            return name.value
        finally:
            close(token)

    def count_threads() -> int:
        snap = snapshot(4, 0)
        if snap == c.c_void_p(-1).value:
            raise OSError("Thread snapshot failed")
        try:
            entry = Thread()
            entry.size = c.sizeof(entry)
            _check(thread_first(snap, c.byref(entry)))
            count = 0
            while True:
                count += entry.owner == pid
                if not thread_next(snap, c.byref(entry)):
                    break
            return count
        finally:
            close(snap)

    def mem(field: str) -> int:
        data = Memory()
        data.cb = c.sizeof(data)
        _check(memory(need(), c.byref(data), data.cb))
        return int(getattr(data, field)) // 1024

    def number(fn: Any, arg: Any) -> int:
        value = D()
        _check(fn(arg, c.byref(value)))
        return value.value

    def bits() -> int:
        if wow2:
            machine, native = w.WORD(), w.WORD()
            _check(wow2(need(), c.byref(machine), c.byref(native)))
            return 32 if machine.value or native.value == 0x14C else 64
        value = w.BOOL()
        _check(wow(need(), c.byref(value)))
        return 32 if value.value or (c.sizeof(P) == 4 and not _native_64()) else 64

    def file_version() -> str:
        filename = path()
        size = version_size(filename, None)
        _check(size)
        buf = c.create_string_buffer(size)
        _check(version_info(filename, 0, size, buf))
        ptr, length = P(), w.UINT()
        _check(version_query(buf, "\\", c.byref(ptr), c.byref(length)))
        if length.value < 16:
            raise OSError("Invalid version information")
        words = c.cast(ptr, c.POINTER(D))
        return ".".join(
            str(x) for x in (words[2] >> 16, words[2] & 65535, words[3] >> 16, words[3] & 65535)
        )

    try:
        read("ProcessName", lambda: ntpath.splitext(ntpath.basename(path()))[0])
        read("Id", lambda: pid)
        read("Path", path)
        read("CommandLine", command)
        read("UserName", username)

        def priority_name() -> str:
            value = priority(need())
            _check(value)
            return {
                0x40: "Idle",
                0x4000: "BelowNormal",
                0x20: "Normal",
                0x8000: "AboveNormal",
                0x80: "High",
                0x100: "Realtime",
            }.get(value, str(value))

        read("Priority", priority_name)
        read("ThreadCount", count_threads)
        read("HandleCount", lambda: number(handles, need()))
        read("MemUsage", lambda: mem("WorkingSetSize"))
        read("VMSize", lambda: mem("PrivateUsage"))
        read("SessionId", lambda: number(session, pid))
        read("Bitness", bits)
        read("FileVersion", file_version)
    finally:
        if handle:
            close(handle)
    return result


def _native_64() -> bool:
    # A 32-bit interpreter can itself be under WOW64.
    current = _sig(k, "GetCurrentProcess", H, [])()
    value = w.BOOL()
    _check(wow(current, c.byref(value)))
    return bool(value.value)
