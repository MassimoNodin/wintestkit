"""Plain messages and suggested actions for inspector failures."""

from __future__ import annotations

import ntpath
import re

from wintestkit import __version__

#: The command that brings the inspector to this version, and the one that restores its files.
INSTALL_INSPECTOR = f'pip install "wintestkit[inspector]=={__version__}"'
REPAIR_INSPECTOR = f'pip install --force-reinstall "wintestkit[inspector]=={__version__}"'

CATALOGUE: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "agentVersionMismatch": (
        "{app} is using the inspector from a different WinTestKit version.",
        "Close {app} and start it again to use this version.",
        ("closeApp", "restartApp", "details"),
    ),
    "alreadyAttached": (
        # Current agents run several sessions; this one is an older agent still loaded in the app.
        "Another WinTestKit window or test run is already inspecting {app}.",
        "Close the other one, or restart {app} so both can inspect it.",
        ("closeApp", "retry", "details"),
    ),
    "sessionLimit": (
        "Too many WinTestKit windows and test runs are inspecting {app}.",
        "Close one, or raise the limit in the project settings, under Debugging.",
        ("retry", "openSettings", "details"),
    ),
    "timeout": (
        "{app} didn't respond in time.",
        "It may be busy. Wait a moment and try again.",
        ("retry", "details"),
    ),
    "busy": ("{app} is busy.", "Wait for it to finish, then try again.", ("retry",)),
    "dispatcherUnavailable": (
        "{app} is busy or showing a dialog.",
        "Close any open dialog in {app}, then try again.",
        ("retry",),
    ),
    "cancelled": ("Connecting to {app} was cancelled.", "", ("retry",)),
    "notAttached": (
        "WinTestKit isn't connected to {app}.",
        "Attach to it first.",
        ("attach",),
    ),
    "sessionStale": (
        "The connection to {app} was lost.",
        "Try again; WinTestKit reconnects.",
        ("retry",),
    ),
    "objectStale": (
        "This value is no longer available.",
        "{app} released it. Read it again.",
        ("readAgain",),
    ),
    "processReused": (
        "{app} was closed or restarted.",
        "Select the element again.",
        ("startApp", "refresh"),
    ),
    "processExited": ("{app} has closed.", "Start it again to keep inspecting.", ("startApp",)),
    "accessDenied": (
        "Windows didn't allow WinTestKit to inspect {app}.",
        "If {app} runs as administrator, start VS Code as administrator too.",
        ("checkSetup", "details"),
    ),
    "unsupportedTarget": (
        "WinTestKit can't inspect this kind of app.",
        "It works with WPF and WinForms apps and 64-bit Python.",
        ("chooseInterpreter", "details"),
    ),
    "payloadMissing": (
        "The inspector isn't installed in this Python environment.",
        'Install it with pip install "wintestkit[inspector]".',
        ("installInspector", "chooseInterpreter"),
    ),
    "payloadMismatch": (
        "The inspector files are incomplete or changed.",
        f"Run {REPAIR_INSPECTOR}.",
        ("reinstallInspector",),
    ),
    "injectionFailed": (
        "WinTestKit couldn't start the inspector inside {app}.",
        "Security software may have blocked it. Try again, or check your setup.",
        ("retry", "checkSetup", "details"),
    ),
    "injectionStalled": (
        "Starting the inspector inside {app} took too long.",
        "{app} may be busy, or security software may be scanning it. Try again.",
        ("retry", "restartApp", "details"),
    ),
    "blockedByPolicy": (
        "Windows security policy blocked the inspector.",
        "Ask your IT team to allow WinTestKit's inspector folder.",
        ("details", "checkSetup"),
    ),
    "mappingFailed": (
        "WinTestKit can't match this element to its WPF object.",
        "Refresh the Spy tree or pick the element again.",
        ("refresh", "pickAgain"),
    ),
    "limitExceeded": (
        "There are too many matches to search through.",
        "Make the locator more specific.",
        ("details",),
    ),
    "invalidPageToken": ("This list changed while it was loading.", "Load it again.", ("refresh",)),
    "memberNotFound": (
        "The object has no property with that name.",
        "Check the name in the Spy.",
        ("details",),
    ),
    "memberAmbiguous": (
        "More than one property has that name.",
        "Use the full path the Spy shows.",
        ("details",),
    ),
    "notFound": ("Nothing was found there.", "", ("retry",)),
    "actionUnsupported": ("This element can't do that.", "", ("details",)),
    "writeDenied": (
        "Changing this value isn't allowed.",
        "Add it to inspector.writes.allow in the project settings.",
        ("openSettings", "details"),
    ),
    "writeRateExceeded": (
        "Too many changes in a short time.",
        "Wait a moment and try again.",
        ("retry",),
    ),
    "regexTimeout": (
        "A text pattern in the locator took too long to check.",
        "Use a simpler pattern.",
        ("details",),
    ),
    "inspectorDisabled": (
        "WPF inspection is turned off for this project.",
        "Set inspector.enabled to true in the project settings.",
        ("openSettings",),
    ),
    "managedNotAllowed": (
        "WPF inspection isn't allowed here.",
        "Restart the server with --allow-managed to check managed controls.",
        ("details",),
    ),
}
CATALOGUE["ambiguous"] = (
    "More than one WPF object matches this element.",
    "Pick the element again.",
    ("pickAgain", "refresh"),
)
CATALOGUE["unsupportedPeer"] = (
    "This element can't be inspected as a WPF object.",
    "Pick a different element.",
    ("pickAgain", "details"),
)
CATALOGUE["stale"] = (
    "{app} changed while WinTestKit was looking at it.",
    "Refresh and try again.",
    ("refresh", "retry"),
)
for _code in ("unsupported", "unsupportedProtocol"):
    CATALOGUE[_code] = (
        "The inspector inside {app} doesn't support this.",
        "Close {app} and start it again.",
        ("closeApp", "restartApp", "details"),
    )
for _code in ("bootstrapRejected", "agentNotStarted", "authenticationFailed"):
    CATALOGUE[_code] = (
        "The inspector inside {app} didn't start.",
        "Close {app}, start it again, and try again.",
        ("closeApp", "retry", "details"),
    )
for _code in ("readFailed", "valueUnreadable"):
    CATALOGUE[_code] = ("This value can't be read.", "", ("readAgain", "details"))
_FALLBACK = (
    "Something went wrong inside WinTestKit.",
    "Save diagnostics and report it.",
    ("saveDiagnostics", "details"),
)
CATALOGUE["attachFailed"] = (
    "WinTestKit couldn't connect to {app}.",
    "Try again.",
    ("retry", "saveDiagnostics", "details"),
)
for _code in ("invalidParams", "internalError"):
    CATALOGUE[_code] = _FALLBACK


def friendly_app(configured_name: str | None = None, executable: str | None = None) -> str:
    """Choose a display name for the relevant application."""
    if configured_name or executable:
        name = ntpath.basename(configured_name or executable or "")
        return name[:-4] if name.lower().endswith(".exe") else name
    return "the application"


def process_app(pid: int) -> str:
    """Find a display name for a process when it is available."""
    try:
        from wintestkit import runtime
        from wintestkit.inspector import probe

        facts = probe.identify(pid)
        config = runtime.get_config().app
        if config is not None:
            configured = config.process_name
            if (
                friendly_app(executable=configured).casefold()
                == friendly_app(executable=facts.executable).casefold()
            ):
                return friendly_app(executable=configured)
        return friendly_app(executable=facts.executable)
    except Exception:
        return "the application"


def render_message(text: str, app: str | None = None) -> str:
    """Fill ``{app}`` in a message and capitalise its first letter."""
    text = text.replace("{app}", app or "the application")
    return text[:1].upper() + text[1:]


def inspector_message(code: str, app: str | None = None) -> tuple[str, str, list[str]]:
    """Return the title, next step and action IDs for an inspector code."""
    title, step, actions = CATALOGUE.get(code, _FALLBACK)
    return render_message(title, app), render_message(step, app), list(actions)


def version_mismatch_title(loaded: str, installed: str) -> str:
    """Describe the direction only for versions whose ordering is understood."""

    def parse(version: str) -> tuple[tuple[int, ...], int, int] | None:
        match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:(a|b|rc)(\d+))?", version)
        if not match:
            return None
        parts = tuple(int(part) for part in match[1].split("."))
        parts = parts + (0,) * max(0, 3 - len(parts))
        return parts, {"a": 0, "b": 1, "rc": 2, None: 3}[match[2]], int(match[3] or 0)

    old, new = parse(loaded), parse(installed)
    direction = "different"
    if old is not None and new is not None:
        direction = "older" if old < new else "newer" if old > new else direction
    article = "an" if direction == "older" else "a"
    return f"{{app}} is using the inspector from {article} {direction} WinTestKit version."
