"""Failures a tool reports to the agent as a structured error document.

A tool that cannot answer raises :class:`ToolFailure` with a short ``code`` and a plain message;
the server turns it into the error document of :mod:`wintestkit.envelope` (``status: "error"``)
with ``error.code``, ``error.message`` and, where it helps, ``error.recovery`` (the next step) and
``error.flag`` (the startup flag a permission error names). Anything that is not a
:class:`ToolFailure` is mapped by :func:`from_exception` so no traceback or raw exception text
reaches the agent.

Error codes (``error.code``):

``permission-denied``  the server was not started with the flag the tool needs (``error.flag``)
``invalid-arguments``  the arguments do not match the tool's input schema; the message names them
                       and ``error.details`` has one ``argument`` and ``message`` for each
``timeout``            the call ran out of time (the per-call deadline)
``cancelled``          the client cancelled the call
``busy``               an earlier call still holds the desktop worker
``shutting-down``      the server is closing
``restart-required``   the installed WinTestKit is no longer the version this server runs
``expired`` ``stale`` ``recycled`` ``wrong-window`` ``ambiguous`` ``not-found`` ``unavailable``
                       a control reference no longer identifies the same control
                       (see :mod:`wintestkit.live.targets`). ``stale`` also covers a reference
                       this server session never issued (including one from ``wtk inspect`` or
                       an earlier session), one evicted to make room, one past its age limit, and
                       one issued before navigation, a source change or an application restart
``no-project``         the server was started in a folder without a WinTestKit project
``app-not-running`` ``no-app-configured`` ``environment``
                       the application or the desktop is not available
``invalid-target`` ``unknown-target`` ``not-an-element`` ``outside-project`` ``project-error``
                       the target names nothing usable, or the project could not be imported
``config`` ``failure`` ``internal``
                       configuration errors, other WinTestKit failures, unexpected failures
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from wintestkit import envelope
from wintestkit.envelope import Diagnostic

log = logging.getLogger("wintestkit.mcp")


class ToolFailure(Exception):
    """The tool could not answer; ``code`` and the plain ``message`` go to the agent."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        recovery: str | None = None,
        flag: str | None = None,
        details: Sequence[Mapping[str, Any]] = (),
        extra: Mapping[str, Any] | None = None,
        diagnostics: Sequence[Diagnostic] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.recovery = recovery
        self.flag = flag
        self.details = tuple(dict(item) for item in details)
        self.extra = dict(extra or {})
        self.diagnostics = tuple(diagnostics)

    def document(self, tool: str) -> dict[str, Any]:
        data = envelope.error_document(
            tool, code=self.code, message=self.message, diagnostics=self.diagnostics
        )
        error: dict[str, Any] = data["error"]
        if self.recovery:
            error["recovery"] = self.recovery
        if self.flag:
            error["flag"] = self.flag
        if self.details:
            error["details"] = list(self.details)
        for key, value in self.extra.items():
            if key not in data:
                data[key] = value
        data["tool"] = tool
        return data


_RECOVERY = {
    "stale": "Call inspect_window or find_controls again and use the new sessionRef.",
    "expired": "Call inspect_window or find_controls again and use the new sessionRef.",
    "recycled": "Call inspect_window or find_controls again and use the new sessionRef.",
    "wrong-window": "Use the window the reference was made in, or inspect the other window.",
    "ambiguous": "Narrow the query (automationId, name, controlType, className) to one control.",
    "not-found": "Check the window and filters, or inspect the window to see what is there.",
    "unavailable": "Check that the application runs and, for the WPF backend, that the inspector "
    "is enabled in the project configuration.",
}


def recovery_for(code: str) -> str | None:
    """The next step for an agent after a control reference failed with ``code``."""
    return _RECOVERY.get(code)


def permission_denied(tool: str, missing: Sequence[str], flags: Sequence[str]) -> ToolFailure:
    """The error for a tool whose capabilities were not granted at startup."""
    flag_text = " and ".join(flags)
    return ToolFailure(
        "permission-denied",
        f"{tool} needs {flag_text}, which this server was not started with. "
        f"({'; '.join(missing)}.)",
        recovery=(
            f"Restart the server with {flag_text} if you trust this project and want this. "
            "A tool argument cannot grant it."
        ),
        flag=flags[0] if flags else None,
        extra={"requiredFlags": list(flags)},
    )


def from_exception(tool: str, exc: BaseException) -> ToolFailure:
    """Map an exception from a tool to a failure without leaking its internals.

    WinTestKit's own errors carry messages written for users and pass through (the server
    sanitizes paths and values in them); anything else becomes ``internal`` and is logged to
    stderr only.
    """
    from wintestkit.commands.common import CommandError
    from wintestkit.errors import (
        AppNotRunningError,
        ConfigError,
        EnvironmentNotReadyError,
        WtkError,
    )
    from wintestkit.live.inspection import WindowSelectionError
    from wintestkit.live.targets import LiveTargetError
    from wintestkit.targets import (
        InvalidTargetError,
        NotAnElementError,
        TargetError,
        UnknownTargetError,
    )

    if isinstance(exc, ToolFailure):
        return exc
    if isinstance(exc, WtkError) and getattr(exc, "code", None) == "managedNotAllowed":
        return permission_denied(tool, ("managed",), ("--allow-managed",))
    if isinstance(exc, CommandError):
        if exc.error == "no-project":
            return ToolFailure(
                "no-project",
                "There is no WinTestKit project in the folder this server reads.",
                recovery="Start the server with --root and the project's folder.",
            )
        return ToolFailure(
            "app-not-running",
            "The application is not running.",
            recovery="Start the application and try again.",
        )
    if isinstance(exc, WindowSelectionError):
        return ToolFailure(exc.code, str(exc), recovery="Inspect the window again.")
    if isinstance(exc, LiveTargetError):
        resolution = exc.resolution
        return ToolFailure(
            resolution.status, resolution.message, recovery=recovery_for(resolution.status)
        )
    if isinstance(exc, InvalidTargetError):
        return ToolFailure("invalid-target", str(exc))
    if isinstance(exc, UnknownTargetError):
        return ToolFailure("unknown-target", str(exc))
    if isinstance(exc, NotAnElementError):
        return ToolFailure("not-an-element", str(exc))
    if isinstance(exc, TargetError):
        text = str(exc)
        code = "project-error" if text.startswith("cannot import") else "invalid-target"
        return ToolFailure(code, text)
    if isinstance(exc, ConfigError):
        return ToolFailure("config", str(exc))
    if isinstance(exc, AppNotRunningError):
        return ToolFailure(
            "app-not-running",
            "The application is not running.",
            recovery="Start the application, then call the tool again.",
        )
    if isinstance(exc, EnvironmentNotReadyError):
        return ToolFailure(
            "environment",
            "The desktop is not ready for automation.",
            recovery="Run wtk doctor in a terminal to see what is missing.",
        )
    if isinstance(exc, WtkError):
        return ToolFailure("failure", str(exc))
    log.warning("tool %s failed unexpectedly", tool, exc_info=exc)
    return ToolFailure(
        "internal",
        "The tool could not finish. Run the server with --log-level debug and check stderr.",
    )
