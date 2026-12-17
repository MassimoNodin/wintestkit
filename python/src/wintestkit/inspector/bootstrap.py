"""Create and dispose the private, one-use agent bootstrap file."""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import secrets
import stat
import time
import uuid
from contextlib import suppress
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector.models import ProcessIdentity
from wintestkit.inspector.probe import win_libraries as _libraries

log = logging.getLogger("wintestkit.inspector.bootstrap")


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("descriptor", ctypes.c_void_p),
        ("inherit", wintypes.BOOL),
    ]


class _AclSize(ctypes.Structure):
    _fields_ = [("count", wintypes.DWORD), ("used", wintypes.DWORD), ("free", wintypes.DWORD)]


def _api() -> tuple[Any, Any]:
    kernel, security = _libraries()
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SecurityAttributes)]
    kernel.CreateDirectoryW.restype = wintypes.BOOL
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_SecurityAttributes),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    kernel.WriteFile.restype = wintypes.BOOL
    security.GetSecurityInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    security.GetSecurityInfo.restype = wintypes.DWORD
    security.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.WORD),
        ctypes.POINTER(wintypes.DWORD),
    ]
    security.GetSecurityDescriptorControl.restype = wintypes.BOOL
    security.GetAclInformation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_int,
    ]
    security.GetAclInformation.restype = wintypes.BOOL
    security.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    security.GetAce.restype = wintypes.BOOL
    return kernel, security


def _private_folder_error(message: str) -> InspectorUnavailableError:
    return InspectorUnavailableError(
        message,
        code="accessDenied",
        title="WinTestKit couldn't create a private start-up file for the inspector.",
        next_step="Check permissions in your local app data folder, then try again.",
        actions=("checkSetup", "details"),
    )


def _error(message: str) -> InspectorUnavailableError:
    return _private_folder_error(f"{message} (Windows error {ctypes.get_last_error()})")


def _descriptor(sid: str, *, directory: bool) -> ctypes.c_void_p:
    if not sid.startswith("S-") or any(char not in "S-0123456789" for char in sid):
        raise _private_folder_error("Invalid user SID")
    _, security = _api()
    descriptor = ctypes.c_void_p()
    inheritance = "OICI" if directory else ""
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        f"O:{sid}D:P(A;{inheritance};FA;;;{sid})", 1, ctypes.byref(descriptor), None
    ):
        raise _error("Cannot create bootstrap security descriptor")
    return descriptor


def _sid_text(pointer: Any) -> str:
    kernel, security = _api()
    text = wintypes.LPWSTR()
    if not security.ConvertSidToStringSidW(pointer, ctypes.byref(text)):
        raise _error("Cannot inspect bootstrap SID")
    try:
        return str(text.value)
    finally:
        kernel.LocalFree(text)


def _verify_acl(handle: Any, sid: str) -> None:
    kernel, security = _api()
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    status = security.GetSecurityInfo(
        handle,
        1,
        0x5,
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if status:
        raise _private_folder_error(f"Cannot inspect bootstrap ACL (Windows error {status})")
    try:
        control, revision = wintypes.WORD(), wintypes.DWORD()
        size = _AclSize()
        if not owner.value or _sid_text(owner) != sid or not dacl.value:
            raise _private_folder_error("Bootstrap owner or ACL is not private")
        if (
            not security.GetSecurityDescriptorControl(
                descriptor, ctypes.byref(control), ctypes.byref(revision)
            )
            or not control.value & 0x1000
        ):
            raise _private_folder_error("Bootstrap ACL is not protected")
        if (
            not security.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2)
            or size.count != 1
        ):
            raise _private_folder_error("Bootstrap ACL is not user-only")
        ace = ctypes.c_void_p()
        if not security.GetAce(dacl, 0, ctypes.byref(ace)) or not ace.value:
            raise _error("Cannot inspect bootstrap ACL")
        ace_type = ctypes.c_ubyte.from_address(ace.value).value
        mask = wintypes.DWORD.from_address(ace.value + 4).value
        if ace_type != 0 or mask & 0x1F01FF != 0x1F01FF or _sid_text(ace.value + 8) != sid:
            raise _private_folder_error("Bootstrap ACL is not user-only")
    finally:
        kernel.LocalFree(descriptor)


def _no_reparse(path: Path, root: Path) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError as error:
        raise _private_folder_error("Bootstrap path is outside local application data") from error
    current = root
    for part in (None, *relative.parts):
        if part is not None:
            current /= part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise _private_folder_error("Bootstrap path contains a reparse point")


def _local_app_data() -> Path:
    if os.name != "nt":
        raise InspectorUnavailableError(
            "The WPF inspector requires Windows", code="unsupportedTarget"
        )
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.SHGetFolderPathW.argtypes = [
        wintypes.HWND,
        ctypes.c_int,
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
    ]
    shell.SHGetFolderPathW.restype = ctypes.c_long
    buffer = ctypes.create_unicode_buffer(32768)
    if shell.SHGetFolderPathW(None, 0x1C, None, 0, buffer) != 0 or not buffer.value:
        raise _private_folder_error("Cannot locate local application data")
    return Path(buffer.value)


@dataclass
class Bootstrap:
    session_id: str
    pipe_name: str
    path: Path
    directory: Path
    root: Path
    token: str = field(repr=False)
    spy_invoke_capability: str | None = field(default=None, repr=False)

    def cleanup(self) -> None:
        try:
            _no_reparse(self.directory, self.root)
        except FileNotFoundError:
            return
        except Exception as error:
            log.warning("Cannot safely clean bootstrap %s: %s", self.directory, error)
            return
        for path in (self.path, Path(str(self.path) + ".error"), self.directory):
            for attempt in range(10):
                try:
                    _no_reparse(self.directory, self.root)
                except FileNotFoundError:
                    return
                except Exception as error:
                    log.warning("Cannot safely clean bootstrap %s: %s", path, error)
                    return
                try:
                    if path == self.directory:
                        path.rmdir()
                    else:
                        path.unlink(missing_ok=True)
                    break
                except FileNotFoundError:
                    break
                except OSError as error:
                    if attempt == 9:
                        log.warning("Cannot clean bootstrap %s: %s", path, error)
                    else:
                        time.sleep(0.05 / 3)
                except Exception as error:
                    log.warning("Cannot clean bootstrap %s: %s", path, error)
                    return


def _sweep(root: Path, local: Path) -> None:
    try:
        for directory in root.iterdir():
            try:
                uuid.UUID(directory.name)
                _no_reparse(directory, local)
                if directory.stat().st_mtime < time.time() - 600:
                    directory.rmdir()
            except Exception:
                pass
    except Exception:
        pass


def create_bootstrap(
    identity: ProcessIdentity,
    sid: str,
    agent_version: str,
    *,
    request_timeout_ms: int = 2000,
    idle_timeout_ms: int = 300000,
    redact_names: tuple[str, ...] = (),
    writes_allow: tuple[str, ...] = (),
    spy_invoke: bool = False,
) -> Bootstrap:
    if not 1 <= request_timeout_ms <= 2000 or not 1 <= idle_timeout_ms <= 300000:
        raise InspectorUnavailableError(
            "Invalid bootstrap timeout",
            code="invalidParams",
            title="The inspector timeout settings aren't valid.",
            next_step="Check the inspector timeouts in the project settings.",
            actions=("openSettings", "details"),
        )
    from wintestkit.inspector.redaction import validate_redact_names
    from wintestkit.inspector.write_policy import parse_write_allowlist

    try:
        rules = validate_redact_names(redact_names)
        _, write_allowlist = parse_write_allowlist(writes_allow)
    except ValueError as error:
        raise InspectorUnavailableError(
            "Invalid inspector policy",
            code="invalidParams",
            title="The inspector's redact or write settings aren't valid.",
            next_step="Check them in the project settings.",
            actions=("openSettings", "details"),
        ) from error
    kernel, _ = _api()
    local = _local_app_data()
    _no_reparse(local, local)
    root = local
    for part in ("WinTestKit", "inspector", "bootstrap"):
        root /= part
        with suppress(FileExistsError):
            root.mkdir()
        _no_reparse(root, local)
        if not root.is_dir():
            raise _private_folder_error("Invalid bootstrap directory")
    _sweep(root, local)
    session_id = str(uuid.uuid4())
    directory = root / session_id
    path = directory / (secrets.token_hex(16) + ".json")
    token = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    pipe_name = f"WinTestKit.Inspector.{identity.pid}.{session_id}"
    capability = base64.b64encode(secrets.token_bytes(32)).decode("ascii") if spy_invoke else None
    bootstrap = Bootstrap(session_id, pipe_name, path, directory, local, token, capability)
    descriptor = _descriptor(sid, directory=True)
    try:
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        if not kernel.CreateDirectoryW(str(directory), ctypes.byref(attributes)):
            raise _error("Cannot create private bootstrap directory")
    finally:
        kernel.LocalFree(descriptor)
    try:
        _no_reparse(directory, local)
        handle = kernel.CreateFileW(str(directory), 0x00020000, 7, None, 3, 0x02200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise _error("Cannot open bootstrap directory")
        try:
            _verify_acl(handle, sid)
        finally:
            kernel.CloseHandle(handle)
        settings: dict[str, Any] = {
            "schemaVersion": 1,
            "protocolMajor": 2,
            "protocolMinor": 0,
            "sessionId": session_id,
            "process": identity.to_json(),
            "pipeName": pipe_name,
            "token": token,
            "clientSid": sid,
            "expiresUtc": (datetime.now(UTC) + timedelta(seconds=30))
            .isoformat()
            .replace("+00:00", "Z"),
            "requestTimeoutMs": request_timeout_ms,
            "idleTimeoutMs": idle_timeout_ms,
            "agentVersion": agent_version,
            "redactNames": list(rules),
            "writeAllowlist": write_allowlist,
        }
        if capability is not None:
            settings["spyInvokeCapability"] = capability
        payload = json.dumps(settings, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if len(payload) > 16384:
            raise InspectorUnavailableError(
                "Bootstrap exceeds size limit",
                code="limitExceeded",
                title="The inspector's redact and write settings are too long.",
                next_step="Shorten them in the project settings.",
                actions=("openSettings", "details"),
            )
        descriptor = _descriptor(sid, directory=False)
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            handle = kernel.CreateFileW(
                str(path), 0x40020000, 0, ctypes.byref(attributes), 1, 0x00200080, None
            )
            if handle == ctypes.c_void_p(-1).value:
                raise _error("Cannot create bootstrap file")
        finally:
            kernel.LocalFree(descriptor)
        try:
            _verify_acl(handle, sid)
            written = wintypes.DWORD()
            data = ctypes.create_string_buffer(payload)
            if not kernel.WriteFile(
                handle, data, len(payload), ctypes.byref(written), None
            ) or written.value != len(payload):
                raise _error("Cannot write bootstrap file")
        finally:
            kernel.CloseHandle(handle)
        _no_reparse(path, local)
        return bootstrap
    except BaseException:
        bootstrap.cleanup()
        raise
