"""Key presses that are not tied to an element, sent to the foreground window of the app under test.

Nothing is activated: the foreground window must already belong to the application under test,
otherwise the call is refused. To press keys into a specific window, use ``window.press``.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from wintestkit import hidden_text, runtime
from wintestkit.errors import ActionError
from wintestkit.uia import input, win32

_TARGET = "keyboard"
_LOCATOR = "foreground window"


def _check_foreground() -> None:
    """Refuse unless the foreground window belongs to the application under test."""
    __tracebackhide__ = True
    apps = runtime.known_apps()
    if not apps:
        raise ActionError(
            "There's no app to send keys to. Use "
            "wintestkit.keyboard in a test that uses the app fixture."
        )
    hwnd = win32.GetForegroundWindow()
    if not hwnd or not any(win32.window_shows(hwnd, pid) for app in apps for pid in app.pids):
        names = " or ".join(dict.fromkeys(app.process_name for app in apps))
        raise ActionError(
            f"The active window does not belong to {names}. Activate one of its windows first."
        )


def press(keys: str, *, secret: bool = False) -> None:
    """Press key combinations such as ``"Ctrl+S Enter"`` in the foreground window."""
    __tracebackhide__ = True
    args = {"keys": keys}
    if secret:
        hidden_text.hide_keys(keys)
    with runtime.step("press", _TARGET, _LOCATOR, args, secret=True) as record:
        record.sensitive = True
        record.set_arguments(args, secret=secret)
        _check_foreground()
        input.press(keys)


def keys(text: str, *, secret: bool = False) -> None:
    """Send a migrated key string (``"^s"``, ``"[Hold]![F5]"``) to the foreground window.

    The grammar is the one of ``finders.send_keys`` (see ``wintestkit.keystrings``): ``^`` Ctrl,
    ``~`` Alt, ``!`` Shift, ``[Enter]``-style names, ``[Hold]`` and ``[Release]``. This is the
    global form: the keys go to whatever has focus in the foreground window, which must belong
    to the application under test.
    """
    __tracebackhide__ = True
    from wintestkit.keystrings import parse_keys, play_keys

    segments = parse_keys(text)
    args = {"keys": text}
    if secret:
        hidden_text.hide_key_segments(text)
    with runtime.step("keys", _TARGET, _LOCATOR, args, secret=True) as record:
        record.sensitive = True
        record.set_arguments(args, secret=secret)
        _check_foreground()
        play_keys(segments)


def type(text: str, *, secret: bool = False) -> None:
    """Type text into the foreground window."""
    __tracebackhide__ = True
    args = {"text": text}
    if secret:
        hidden_text.hide(text)
    with runtime.step("type", _TARGET, _LOCATOR, args, secret=True) as record:
        record.sensitive = True
        record.set_arguments(args, secret=secret)
        _check_foreground()
        input.type_text(text)


@contextmanager
def hold(modifiers: str) -> Generator[None]:
    """Hold modifier keys (``"Ctrl+Shift"``) down for the block, e.g. around clicks.

    The modifiers are always released, also when the block raises.
    """
    __tracebackhide__ = True
    codes = input.parse_modifiers(modifiers)
    if not codes:
        raise ValueError("hold() needs at least one modifier, such as 'Ctrl' or 'Shift+Alt'")
    with runtime.step("hold", _TARGET, _LOCATOR, {"modifiers": modifiers}):
        _check_foreground()
        with input.hold_modifiers(codes):
            yield
