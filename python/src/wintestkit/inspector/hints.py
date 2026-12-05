"""Shared remediation hints for inspector failures."""

from __future__ import annotations

from wintestkit.inspector.messages import inspector_message


def inspector_error_hint(
    code: str, details: dict[str, object] | None = None, method: str = "", app: str | None = None
) -> str:
    """Return a plain next step, refined when more context is available."""
    if code in {"timeout", "busy", "dispatcherUnavailable"}:
        reason = (details or {}).get("reason")
        if reason == "workTimeout":
            return "Wait for the app to respond, then try again."
        if reason == "earlierWorkRunning":
            return "Close any open dialog, then try again."
        if reason == "clientDeadline":
            return "Wait a moment, then try again."
    return inspector_message(code, app)[1]
