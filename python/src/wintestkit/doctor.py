# pyright: basic
"""Environment checks: is this machine and session able to run UI tests?"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
from collections.abc import Sequence
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from wintestkit.config import WtkConfig, choose_app_advice
from wintestkit.errors import ConfigError

Status = Literal["ok", "warn", "fail", "skip"]

MIN_WINDOWS_BUILD = 17763  # Windows 10 1809
DESKTOP_SWITCHDESKTOP = 0x0100
UOI_NAME = 2
SM_REMOTESESSION = 0x1000
QUICK_CHECKS = ("interactive_session", "desktop_unlocked", "uia")


@dataclass(frozen=True)
class Check:
    """The outcome of one environment check."""

    id: str
    title: str
    status: Status
    detail: str
    hint: str | None = None
    loaded_agent: dict[str, Any] | None = None
    next_step: str | None = None
    actions: list[str] | None = None
    code: str | None = None
    details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
        }
        if self.next_step is not None:
            data.update(
                next_step=self.next_step, actions=self.actions, code=self.code, details=self.details
            )
        if self.details is not None:
            data["details"] = self.details
        if self.hint is not None:
            data["hint"] = self.hint
        if self.loaded_agent is not None:
            data["loaded_agent"] = self.loaded_agent
        return data


# -- probes (module level so unit tests can replace them) ---------------------------------------


def _windows_build() -> int | None:
    if sys.platform != "win32":
        return None
    return int(sys.getwindowsversion().build)  # type: ignore[attr-defined]


def _session_id() -> int | None:
    from wintestkit.uia import win32

    session = wintypes.DWORD(0)
    if not win32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        return None
    return int(session.value)


def _input_desktop_name() -> str | None:
    """Name of the desktop receiving input, ``None`` when it cannot be opened (locked)."""
    from wintestkit.uia import win32

    desktop = win32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not desktop:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD(0)
        if not win32.GetUserObjectInformationW(
            desktop, UOI_NAME, buffer, ctypes.sizeof(buffer), ctypes.byref(needed)
        ):
            return None
        return buffer.value
    finally:
        win32.CloseDesktop(desktop)


def _is_remote_session() -> bool:
    from wintestkit.uia import win32

    return bool(win32.GetSystemMetrics(SM_REMOTESESSION))


def _uia_error() -> str | None:
    """``None`` if UI Automation works, otherwise the reason it does not."""
    try:
        from wintestkit.uia import com

        com.get_uia().GetRootElement()
    except Exception as exc:
        return str(exc) or type(exc).__name__
    return None


def _monitor_scales() -> list[float]:
    """Scale factor (1.0 = 96 dpi) of every monitor."""
    scales: list[float] = []
    user32 = ctypes.WinDLL("user32")
    shcore = ctypes.WinDLL("shcore")
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HANDLE, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )

    def callback(monitor: Any, hdc: Any, rect: Any, data: Any) -> bool:
        dpi_x, dpi_y = wintypes.UINT(), wintypes.UINT()
        if shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            scales.append(dpi_x.value / 96)
        return True

    user32.EnumDisplayMonitors(None, None, callback_type(callback), 0)
    return scales


def _comtypes_cache() -> tuple[str, bool]:
    """Directory where comtypes writes generated wrappers and whether it is writable."""
    import importlib

    generated = importlib.import_module("comtypes.gen")
    directory = Path(next(iter(generated.__path__)))
    return str(directory), os.access(directory, os.W_OK)


# -- the checks -----------------------------------------------------------------------------------


def _check_platform() -> Check:
    build = _windows_build()
    title = "Windows 10 1809 or later"
    if build is None:
        return Check(
            "platform",
            title,
            "fail",
            "WinTestKit cannot run on this operating system.",
            "Run the tests on Windows.",
            details={"platform": sys.platform},
        )
    if build < MIN_WINDOWS_BUILD:
        return Check(
            "platform",
            title,
            "fail",
            "This version of Windows is too old.",
            "Update to Windows 10 1809 or later.",
            details={"build": build},
        )
    return Check("platform", title, "ok", f"Windows build {build}")


def _check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info < (3, 12):  # noqa: UP036 - the check exists for misconfigured installs
        return Check(
            "python",
            "Python 3.12 or later",
            "fail",
            "This version of Python is too old.",
            "Install Python 3.12 or later.",
            details={"version": version},
        )
    return Check("python", "Python 3.12 or later", "ok", f"Python {version}")


def _check_interactive_session() -> Check:
    title = "Desktop is available"
    session = _session_id()
    if session == 0:
        return Check(
            "interactive_session",
            title,
            "fail",
            "Tests are running without a desktop (a Windows service or scheduled task).",
            "Run them from a logged-in user session.",
        )
    return Check(
        "interactive_session",
        title,
        "ok",
        f"session {session}" if session is not None else "session unknown",
    )


def _check_desktop_unlocked() -> Check:
    title = "Desktop is unlocked"
    name = _input_desktop_name()
    if name is None:
        return Check(
            "desktop_unlocked",
            title,
            "fail",
            "The desktop is locked or a security prompt is open.",
            "Unlock the desktop and dismiss any security prompt.",
        )
    if name.lower() != "default":
        return Check(
            "desktop_unlocked",
            title,
            "fail",
            "The normal desktop is not available.",
            "Unlock the desktop and dismiss any security prompt.",
            details={"desktop": name},
        )
    return Check("desktop_unlocked", title, "ok", "the Default desktop is active")


def _check_remote_session() -> Check:
    title = "Remote Desktop"
    if _is_remote_session():
        return Check(
            "remote_session",
            title,
            "warn",
            "Remote Desktop is in use.",
            "Keep the Remote Desktop window open while tests run.",
        )
    return Check("remote_session", title, "ok", "not a remote session")


def _check_uia() -> Check:
    title = "UI Automation is available"
    error = _uia_error()
    if error is not None:
        return Check(
            "uia",
            title,
            "fail",
            "UI Automation is unavailable.",
            "Unlock the desktop and reinstall wintestkit if the problem continues.",
            details={"error": error},
        )
    return Check("uia", title, "ok", "the UI Automation client works")


def _check_dpi() -> Check:
    title = "Display scaling"
    try:
        scales = _monitor_scales()
    except OSError as exc:
        return Check(
            "dpi",
            title,
            "warn",
            "Display scaling could not be read.",
            "Check your display settings and try again.",
            details={"error": str(exc)},
        )
    if not scales:
        return Check(
            "dpi", title, "warn", "No displays were found.", "Connect a display and try again."
        )
    primary = round(scales[0] * 100)
    if len({round(s * 100) for s in scales}) > 1:
        listed = ", ".join(f"{round(s * 100)}%" for s in scales)
        return Check(
            "dpi",
            title,
            "warn",
            "Displays use different scaling.",
            "Use the same scaling on each display for consistent screenshots.",
            details={"scales": listed},
        )
    return Check("dpi", title, "ok", f"{primary}% on the primary monitor")


def _check_config(cfg: WtkConfig | None, error: ConfigError | None) -> Check:
    title = "WinTestKit configuration"
    if error is not None:
        return Check(
            "config",
            title,
            "fail",
            # Configuration errors are written for the user: they name the file and what to change.
            str(error),
            details={"error": str(error)},
        )
    if cfg is None or not cfg.found:
        return Check(
            "config",
            title,
            "warn",
            "No WinTestKit project settings were found.",
            "Run this in your project's folder, or create a project with `wtk init`.",
        )
    if cfg.ignored:
        return Check("config", title, "warn", "\n".join(cfg.ignored))
    return Check("config", title, "ok", f"project root {cfg.root}")


def _check_app_path(cfg: WtkConfig | None) -> Check:
    title = "Application executable"
    if cfg is None or cfg.app is None or cfg.app.path is None:
        hint = choose_app_advice(cfg.root) if cfg and cfg.found and cfg.app is None else None
        return Check("app_path", title, "skip", "no application path configured", hint)
    if not cfg.app.path.is_file():
        return Check(
            "app_path",
            title,
            "fail",
            f"The application file {cfg.app.path.name} was not found.",
            f"Fix {cfg.place('app.path')}, or build the application.",
            details={"path": str(cfg.app.path)},
        )
    return Check("app_path", title, "ok", str(cfg.app.path))


def _app_pids(cfg: WtkConfig | None) -> tuple[str | None, list[int]]:
    if cfg is None or cfg.app is None:
        return None, []
    try:
        name = cfg.app.process_name
    except ConfigError:
        return None, []
    from wintestkit.uia import win32

    return name, win32.pids_by_name(name)


def _check_app_running(cfg: WtkConfig | None) -> Check:
    title = "Application is running"
    name, pids = _app_pids(cfg)
    if name is None:
        return Check("app_running", title, "skip", "no application configured")
    if not pids:
        return Check(
            "app_running",
            title,
            "warn",
            f"{name} is not running.",
            "Start the application to attach to it or highlight its controls.",
        )
    return Check("app_running", title, "ok", f"{name} (pid {', '.join(str(p) for p in pids)})")


def _higher_rights(pids: Sequence[int]) -> tuple[int, bool | None] | None:
    """The first of the application's processes that has administrator rights WinTestKit lacks.

    With it comes what Windows said: ``None`` when it refused the question, which it does for them.
    """
    from wintestkit.uia import win32

    if win32.current_process_is_elevated():
        return None
    rights = ((pid, win32.process_is_elevated(pid)) for pid in pids)
    return next(((pid, elevated) for pid, elevated in rights if elevated is not False), None)


def _check_elevation(cfg: WtkConfig | None) -> Check:
    title = "Privilege level matches the application"
    name, pids = _app_pids(cfg)
    if name is None or not pids:
        return Check("elevation", title, "skip", "the application is not running")
    from wintestkit.uia import win32

    if win32.current_process_is_elevated():
        return Check("elevation", title, "ok", "WinTestKit runs elevated")
    if higher := _higher_rights(pids):
        pid, elevated = higher
        return Check(
            "elevation",
            title,
            "fail",
            f"{name} may be running as administrator while WinTestKit is not.",
            f"Start VS Code as administrator, or start {name} normally.",
            details={"pid": pid, "reason": "access denied" if elevated is None else "elevated"},
        )
    return Check("elevation", title, "ok", "neither WinTestKit nor the application is elevated")


def _check_comtypes_cache() -> Check:
    title = "Python package files"
    try:
        directory, writable = _comtypes_cache()
    except ImportError as exc:
        return Check(
            "comtypes_cache",
            title,
            "warn",
            "A required Python package (comtypes) is missing.",
            "Reinstall wintestkit in this environment.",
            details={"error": str(exc)},
        )
    if not writable:
        return Check(
            "comtypes_cache",
            title,
            "warn",
            "A required Python package cannot save its files.",
            "Reinstall wintestkit in a writable Python environment.",
            details={"path": directory},
        )
    return Check("comtypes_cache", title, "ok", directory)


def _check_extras() -> Check:
    """The versions of the packages behind the ``mcp`` and ``web`` extras, where installed."""
    from wintestkit.extras import EXTRAS, installed_version, too_old

    title = "Optional packages"
    outdated = [found for package in EXTRAS if (found := too_old(package)) is not None]
    if outdated:
        return Check(
            "extras",
            title,
            "warn",
            " ".join(found.problem for found in outdated),
            "Run " + " and ".join(found.command for found in outdated) + ".",
        )
    found = {package: installed_version(package) for package in EXTRAS}
    return Check(
        "extras",
        title,
        "ok",
        ", ".join(f"{name} {version or 'not installed'}" for name, version in found.items()),
    )


def _inspector_signer() -> str:
    """Verify the installed binaries and return their common signer subject."""
    from wintestkit.inspector.payload import load_payload

    payload = load_payload()
    paths = [
        str(payload.root / entry["path"])
        for entry in payload.manifest["files"]
        if Path(entry["path"]).suffix.lower() in {".exe", ".dll"}
    ]
    if not paths:
        raise ValueError("No inspector binaries")
    script = """
$paths = [Console]::In.ReadToEnd() | ConvertFrom-Json
$signer = $null
foreach ($path in $paths) {
    $sig = Get-AuthenticodeSignature -LiteralPath $path
    if ($sig.Status -ne 'Valid' -or -not $sig.SignerCertificate) { throw 'Invalid signature' }
    if ($signer -and $signer.Thumbprint -ne $sig.SignerCertificate.Thumbprint) {
        throw 'Different signers'
    }
    $signer = $sig.SignerCertificate
}
[Console]::Out.Write($signer.Subject)
"""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps(paths),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    if not result.stdout.strip():
        raise ValueError("Missing signer subject")
    return result.stdout.strip()


def _check_inspector(cfg: WtkConfig | None) -> Check:
    """Report payload and controller facts without attaching to a target."""
    mismatch: InspectorUnavailableError | None = None
    try:
        from wintestkit.errors import InspectorUnavailableError
        from wintestkit.inspector.payload import load_payload, payload_status

        status = payload_status()
        if not status.get("installed"):
            try:
                load_payload()
            except InspectorUnavailableError as error:
                if error.code == "payloadMismatch":
                    status["installed"] = True
                    status["error"] = error.code
                    mismatch = error
    except Exception as exc:
        status = {"installed": False, "error": str(exc)}
    enabled = cfg is not None and cfg.inspector.enabled
    mode = cfg.inspector.attach if cfg is not None else "manual"
    signer = None
    if status.get("signed") and status.get("matches"):
        try:
            signer = _inspector_signer()
        except (InspectorUnavailableError, OSError, ValueError, subprocess.SubprocessError):
            status["signature_error"] = "Signature verification failed"
    signature_detail = f"valid signature, signer={signer}" if signer else "signature not checked"
    if status.get("signature_error"):
        signature_detail = "signature verification failed"
    detail = (
        f"installed={status.get('installed', False)}, version={status.get('version')}, "
        f"version and hashes match={status.get('matches')}, "
        f"signed (manifest)={status.get('signed')} ({signature_detail}), "
        f"controller architecture={status.get('controller_architecture')} "
        f"({struct.calcsize('P') * 8}-bit Python), enabled={enabled}, mode={mode}"
    )
    if status.get("error"):
        detail += f", reason={status['error']}"
    architecture = str(status.get("controller_architecture")).lower()
    supported = struct.calcsize("P") == 8 and architecture in {"amd64", "x86_64"}
    if supported:
        try:
            from wintestkit.inspector.probe import controller_supported

            supported = controller_supported()
        except Exception:
            supported = False
    from packaging.version import InvalidVersion, Version

    try:
        prerelease = Version(str(status.get("version"))).is_prerelease
    except InvalidVersion:
        prerelease = False
    healthy = bool(
        status.get("installed")
        and status.get("matches")
        and (bool(signer) if status.get("signed") else prerelease)
        and supported
    )
    from wintestkit.inspector.messages import REPAIR_INSPECTOR

    problem = "The inspector is not ready."
    hint = None
    if mismatch is not None:
        problem, hint = mismatch.title, mismatch.next_step
    elif not status.get("installed"):
        hint = 'Install the inspector with pip install "wintestkit[inspector]".'
    elif not status.get("matches"):
        hint = f"Its files are incomplete or changed. Run {REPAIR_INSPECTOR}."
    elif status.get("signature_error"):
        hint = "Reinstall the inspector from a trusted source."
    elif not supported:
        hint = "Use native 64-bit x64 Python for managed inspection."
    elif not status.get("signed"):
        hint = "Reinstall the inspector from a trusted source."
    if not healthy:
        return Check(
            "inspector",
            "Managed inspector",
            "warn",
            problem,
            hint,
            details={"status": status, "description": detail},
        )
    message = (
        "The inspector is a prerelease build and isn't signed."
        if not status.get("signed")
        else f"The inspector signature is valid. Signer: {signer}."
    )
    return Check(
        "inspector",
        "Managed inspector",
        "ok",
        message,
        details={"status": status, "description": detail},
    )


def _inspector_check(
    check_id: str,
    title: str,
    status: Status,
    error: Any,
    app: str,
    loaded_agent: dict[str, Any] | None = None,
) -> Check:
    """A check that carries an inspector failure: the full plain message and its actions."""
    error.set_app(app)
    return Check(
        check_id,
        title,
        status,
        error.title,
        hint=error.next_step,
        loaded_agent=loaded_agent,
        next_step=error.next_step,
        actions=error.actions,
        code=error.code,
        details=error.details,
    )


def _check_wpf_agent(cfg: WtkConfig | None, *, launch: bool = False) -> Check:
    """Probe an isolated agent session without querying application data."""
    from wintestkit.errors import InspectorError

    title = "WPF/WinForms inspector"
    check_id = "wpf_agent"
    if cfg is None:
        return Check(check_id, title, "skip", "no application configured")
    if cfg.backend == "uia":
        return Check(check_id, title, "skip", "backend is uia")
    if not cfg.inspector.enabled:
        return Check(
            check_id,
            title,
            "skip",
            "managed inspection is disabled",
            "Enable inspector.enabled to check the agent.",
        )
    from wintestkit.inspector import probe
    from wintestkit.inspector.payload import load_payload
    from wintestkit.inspector.sessions import SessionRegistry, _agent_hash, _loaded_agent_path
    from wintestkit.uia import win32

    app = None
    registry = None
    app_name = "the application"
    try:
        name, pids = _app_pids(cfg)
        if name:
            from wintestkit.inspector.messages import friendly_app

            app_name = friendly_app(executable=name)
        if _higher_rights(pids):
            # The privilege level check fails for it and says what to do; the inspector is fine.
            return Check(
                check_id, title, "skip", f"{app_name} may run as administrator, WinTestKit doesn't"
            )
        if not pids:
            if not launch:
                return Check(
                    check_id,
                    title,
                    "skip",
                    f"{name or 'application'} is not running",
                    "Start the application or run `wtk doctor --agent`.",
                )
            if cfg.app is None or cfg.app.path is None:
                return Check(
                    check_id,
                    title,
                    "fail",
                    "No application path is configured.",
                    "Set app.path before using --agent.",
                )
            from wintestkit import runtime
            from wintestkit.app import App

            settings = cfg.app
            assert settings.path is not None
            # Doctor owns a separate diagnostic registry below. Avoid opening a
            # second, automatic session during launch of its owned fixture.
            launch_cfg = replace(cfg, inspector=replace(cfg.inspector, attach="manual"))
            with runtime.config_scope(launch_cfg):
                app = App.launch(
                    settings.path,
                    args=settings.args,
                    cwd=settings.cwd,
                    env=settings.env,
                    process=settings.process,
                    startup_timeout=min(settings.startup_timeout, 30.0),
                    owned_only=True,
                )
            pids = app.pids
        deadline = time.monotonic() + min(cfg.app.startup_timeout, 30.0) if app and cfg.app else 0
        while True:
            facts_list = [probe.identify(pid) for pid in pids]
            facts = next(
                (item for item in facts_list if item.wpf_loaded or item.winforms_loaded), None
            )
            if app is None or (facts is not None and win32.top_level_windows({facts.identity.pid})):
                break
            if time.monotonic() >= deadline:
                return Check(
                    check_id,
                    title,
                    "fail",
                    "The application did not open a WPF or WinForms window.",
                    "Check the application path and startup timeout.",
                )
            time.sleep(0.1)
        if facts is None:
            return Check(
                check_id,
                title,
                "skip",
                "not a WPF or WinForms application; the UIA backend is used",
            )

        def loaded_details(hello: Any = None) -> tuple[str, dict[str, Any]]:
            path = None
            matches = None
            try:
                payload = load_payload()
                if facts.runtime is None:
                    raise ValueError("Unknown runtime")
                expected = payload.agent_for(facts.runtime)
                if hello is not None:
                    path = hello.agent_path
                    if hello.agent_sha256 is not None:
                        matches = hello.agent_sha256 == _agent_hash(expected)
                else:
                    path = _loaded_agent_path(facts.identity.pid, expected)
                    if path is not None:
                        matches = hashlib.sha256(path.read_bytes()).hexdigest() == _agent_hash(
                            expected
                        )
            except (OSError, InspectorError, KeyError, TypeError, ValueError):
                pass
            result = {"path": str(path) if path else None, "hash_matches_payload": matches}
            return (
                f", loaded agent path={path or 'unknown'}, hash matches payload={matches}",
                result,
            )

        registry = SessionRegistry(
            request_timeout=cfg.inspector.request_timeout,
            max_connections=cfg.inspector.max_connections,
            redact_names=cfg.inspector.redact_names,
            writes_allow=cfg.inspector.writes_allow,
        )
        try:
            client = registry.attach(
                facts.identity,
                target_hwnd=None,
                deadline=time.monotonic() + cfg.inspector.attach_timeout,
            )
        except InspectorError as error:
            if error.code == "agentVersionMismatch":
                _, loaded = loaded_details()
                loaded["path"] = error.details.get("loadedAgentPath") or loaded["path"]
                loaded["hash_matches_payload"] = False
                return _inspector_check(
                    check_id, title, "warn", error, app_name, loaded_agent=loaded
                )
            if error.code != "alreadyAttached" or app is not None:
                raise
            _, loaded = loaded_details()
            return Check(
                check_id,
                title,
                "ok",
                f"The inspector is already connected to {app_name}.",
                loaded_agent=loaded,
                details={
                    "runtime": facts.runtime,
                    "architecture": facts.architecture,
                    "loaded_agent": loaded,
                },
            )
        session = client.session
        tfm = {"net48": "net48", "net8": "net8.0-windows", "net10": "net10.0-windows"}.get(
            facts.runtime or "", str(facts.runtime)
        )
        _, loaded = loaded_details(getattr(client, "hello", None))
        runtime = {"net48": ".NET Framework", "net8": ".NET", "net10": ".NET"}.get(
            facts.runtime or "", ".NET"
        )
        bits = (
            "64-bit"
            if (session.architecture or "").lower() in {"x64", "amd64"}
            else session.architecture
        )
        return Check(
            check_id,
            title,
            "ok",
            f"The inspector works with {app_name} ({runtime}, {bits}).",
            loaded_agent=loaded,
            details={
                "version": session.agent_version,
                "tfm": tfm,
                "architecture": session.architecture,
                "features": list(session.features),
                "loaded_agent": loaded,
            },
        )
    except InspectorError as error:
        return _inspector_check(
            check_id,
            title,
            "warn" if error.code in ("timeout", "injectionStalled") else "fail",
            error,
            app_name,
        )
    except Exception as error:
        return Check(
            check_id,
            title,
            "fail",
            "The inspector check could not run.",
            "Save diagnostics and report it.",
            details={"error": f"{type(error).__name__}: {error}"},
        )
    finally:
        if registry is not None:
            registry.close_all()
        if app is not None and app._popen is not None and app._popen.poll() is None:
            app._popen.terminate()
            try:
                app._popen.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app._popen.kill()
                app._popen.wait()


def run_checks(
    cfg: WtkConfig | None,
    *,
    quick: bool = False,
    agent: bool = False,
    config_error: ConfigError | None = None,
) -> list[Check]:
    """Run the environment checks. ``quick`` runs only those needed before a test run."""
    checks: list[Check] = []
    runners = [
        ("platform", _check_platform),
        ("python", _check_python),
        ("interactive_session", _check_interactive_session),
        ("desktop_unlocked", _check_desktop_unlocked),
        ("remote_session", _check_remote_session),
        ("uia", _check_uia),
        ("dpi", _check_dpi),
        ("config", lambda: _check_config(cfg, config_error)),
        ("app_path", lambda: _check_app_path(cfg)),
        ("app_running", lambda: _check_app_running(cfg)),
        ("elevation", lambda: _check_elevation(cfg)),
        ("comtypes_cache", _check_comtypes_cache),
        ("extras", _check_extras),
        ("inspector", lambda: _check_inspector(cfg)),
        ("wpf_agent", lambda: _check_wpf_agent(cfg, launch=agent)),
    ]
    for check_id, runner in runners:
        if quick and check_id not in QUICK_CHECKS:
            continue
        try:
            checks.append(runner())
        except Exception as exc:
            checks.append(
                Check(
                    check_id,
                    "Environment check",
                    "fail",
                    "This check could not run.",
                    "Save diagnostics and report it.",
                    details={"error": f"{type(exc).__name__}: {exc}"},
                )
            )
    return checks


def has_failures(checks: list[Check]) -> bool:
    return any(c.status == "fail" for c in checks)
