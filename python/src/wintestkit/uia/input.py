# pyright: basic
"""Synthetic mouse and keyboard input through ``SendInput``."""

from __future__ import annotations

import contextlib
import ctypes
import time
from collections.abc import Callable, Generator
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from wintestkit import effects, runtime
from wintestkit.errors import ActionError
from wintestkit.uia import win32

INPUT_SETTLE_S = 0.02
WHEEL_DELTA = 120
#: How long a busy window may take to answer before each click of the wheel.
_WHEEL_ANSWER_MS = 1000
#: How long a busy application may take to read one typed character.
_READ_S = 5.0
#: The pause after a character when Windows doesn't tell that the application has read it.
_UNREAD_PAUSE_S = 0.005

MouseButton = Literal["left", "right", "middle"]

_BUTTON_FLAGS: dict[str, tuple[int, int]] = {
    "left": (win32.MOUSEEVENTF_LEFTDOWN, win32.MOUSEEVENTF_LEFTUP),
    "right": (win32.MOUSEEVENTF_RIGHTDOWN, win32.MOUSEEVENTF_RIGHTUP),
    "middle": (win32.MOUSEEVENTF_MIDDLEDOWN, win32.MOUSEEVENTF_MIDDLEUP),
}

# -- key grammar (pure) --------------------------------------------------------------------------

_MODIFIERS: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
}

_NAMED_KEYS: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "plus": 0xBB,
    "minus": 0xBD,
    "comma": 0xBC,
    "period": 0xBE,
    "apps": 0x5D,
    "pause": 0x13,
    "capslock": 0x14,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "printscreen": 0x2C,
}

_EXTENDED_KEYS = frozenset({0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5D})


@dataclass(frozen=True)
class KeyCombo:
    """One key press with held modifiers, as virtual-key codes."""

    modifiers: tuple[int, ...]
    key: int


def _key_code(token: str) -> int | None:
    __tracebackhide__ = True
    lower = token.lower()
    if lower in _NAMED_KEYS:
        return _NAMED_KEYS[lower]
    if len(token) == 1 and token.isascii() and token.isalnum():
        return ord(token.upper())
    if lower.startswith("f") and lower[1:].isdigit() and 1 <= int(lower[1:]) <= 24:
        return 0x70 + int(lower[1:]) - 1
    return None


def parse_keys(keys: str) -> list[KeyCombo]:
    """Parse ``"Ctrl+S"``, ``"Ctrl+A Delete"`` etc. into key combos."""
    __tracebackhide__ = True
    combos: list[KeyCombo] = []
    for combo_text in keys.split():
        tokens = combo_text.split("+")
        modifiers: list[int] = []
        for token in tokens[:-1]:
            code = _MODIFIERS.get(token.lower())
            if code is None:
                raise ValueError(
                    f"The keyboard shortcut has an unrecognized "
                    f"modifier. Check the shortcut and retry.\n"
                    f"Details: {token!r} in {combo_text!r}."
                )
            modifiers.append(code)
        last = tokens[-1]
        key = _key_code(last)
        if key is None:
            modifier_key = _MODIFIERS.get(last.lower())
            if modifier_key is None:
                raise ValueError(
                    f"The keyboard shortcut has an unrecognized key. "
                    f"Check the shortcut and retry.\nDetails: {last!r} in {combo_text!r}."
                )
            key = modifier_key
        combos.append(KeyCombo(tuple(modifiers), key))
    if not combos:
        raise ValueError("Give at least one key to press.")
    return combos


# -- SendInput plumbing --------------------------------------------------------------------------


_input_guard: ContextVar[Callable[[], None] | None] = ContextVar("input_guard", default=None)


@contextlib.contextmanager
def guard_input(guard: Callable[[], None] | None) -> Generator[None]:
    __tracebackhide__ = True
    token = _input_guard.set(guard)
    try:
        yield
    finally:
        _input_guard.reset(token)


def _send(events: list[win32.INPUT]) -> None:
    __tracebackhide__ = True
    if not events:
        return
    guard = _input_guard.get()
    if guard is not None:
        guard()
    effects.mark()
    array = (win32.INPUT * len(events))(*events)
    sent = win32.SendInput(len(events), array, ctypes.sizeof(win32.INPUT))
    if sent != len(events):
        raise ActionError(
            f"Couldn't send input to the window. Unlock the "
            f"screen or check the window's permissions and retry.\n"
            f"Details: sent {sent} of {len(events)} events."
        )


def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> win32.INPUT:
    __tracebackhide__ = True
    event = win32.INPUT()
    event.type = win32.INPUT_MOUSE
    event.mi.dx = dx
    event.mi.dy = dy
    event.mi.mouseData = data & 0xFFFFFFFF
    event.mi.dwFlags = flags
    return event


def _key_event(vk: int, up: bool) -> win32.INPUT:
    __tracebackhide__ = True
    event = win32.INPUT()
    event.type = win32.INPUT_KEYBOARD
    event.ki.wVk = vk
    event.ki.wScan = win32.MapVirtualKeyW(vk, 0)
    flags = win32.KEYEVENTF_KEYUP if up else 0
    if vk in _EXTENDED_KEYS:
        flags |= win32.KEYEVENTF_EXTENDEDKEY
    event.ki.dwFlags = flags
    return event


def _unicode_event(unit: int, up: bool) -> win32.INPUT:
    __tracebackhide__ = True
    event = win32.INPUT()
    event.type = win32.INPUT_KEYBOARD
    event.ki.wVk = 0
    event.ki.wScan = unit
    event.ki.dwFlags = win32.KEYEVENTF_UNICODE | (win32.KEYEVENTF_KEYUP if up else 0)
    return event


def _absolute(x: int, y: int) -> tuple[int, int]:
    __tracebackhide__ = True
    screen = win32.virtual_screen_rect()
    nx = round((x - screen.left) * 65535 / max(screen.width - 1, 1))
    ny = round((y - screen.top) * 65535 / max(screen.height - 1, 1))
    return nx, ny


def _move_event(x: int, y: int) -> win32.INPUT:
    __tracebackhide__ = True
    nx, ny = _absolute(x, y)
    flags = win32.MOUSEEVENTF_MOVE | win32.MOUSEEVENTF_ABSOLUTE | win32.MOUSEEVENTF_VIRTUALDESK
    return _mouse_event(flags, nx, ny)


# -- mouse ---------------------------------------------------------------------------------------


def move_mouse(x: int, y: int) -> None:
    """Move the cursor to physical screen coordinates."""
    __tracebackhide__ = True
    runtime.record_interaction("hover", x=x, y=y)
    _send([_move_event(x, y)])


def parse_modifiers(text: str | None) -> tuple[int, ...]:
    """Parse ``"Ctrl+Shift"`` into virtual-key codes (empty for ``None`` or ``""``)."""
    __tracebackhide__ = True
    if not text:
        return ()
    codes: list[int] = []
    for token in text.split("+"):
        code = _MODIFIERS.get(token.strip().lower())
        if code is None:
            raise ValueError(
                f"The keyboard shortcut has an unrecognized "
                f"modifier. Check the shortcut and retry.\nDetails: {token.strip()!r} in {text!r}."
            )
        if code not in codes:
            codes.append(code)
    return tuple(codes)


_MODIFIER_LABELS = {0x11: "Ctrl", 0x10: "Shift", 0x12: "Alt", 0x5B: "Win"}


def _modifier_label(modifiers: tuple[int, ...]) -> str | None:
    """``"Ctrl+Shift"`` for held modifier codes, ``None`` when there are none (for the replay)."""
    __tracebackhide__ = True
    return "+".join(_MODIFIER_LABELS.get(vk, f"{vk:#x}") for vk in modifiers) or None


def _modifier_events(modifiers: tuple[int, ...], up: bool) -> list[win32.INPUT]:
    __tracebackhide__ = True
    ordered = reversed(modifiers) if up else modifiers
    return [_key_event(vk, up=up) for vk in ordered]


def _release_quietly(events: list[win32.INPUT]) -> None:
    __tracebackhide__ = True
    with contextlib.suppress(ActionError):
        _send(events)


def _send_with_modifiers(events: list[win32.INPUT], modifiers: tuple[int, ...]) -> None:
    """Send ``events`` between modifier presses in one batch, never leaving a modifier held."""
    __tracebackhide__ = True
    batch = _modifier_events(modifiers, False) + events + _modifier_events(modifiers, True)
    try:
        _send(batch)
    except BaseException:
        if modifiers:
            _release_quietly(_modifier_events(modifiers, True))
        raise


def click(
    x: int,
    y: int,
    button: MouseButton = "left",
    count: int = 1,
    modifiers: tuple[int, ...] = (),
) -> None:
    """Click ``count`` times at physical screen coordinates, holding ``modifiers`` throughout."""
    __tracebackhide__ = True
    down, up = _BUTTON_FLAGS[button]
    runtime.record_interaction(
        "click", x=x, y=y, button=button, count=count, modifiers=_modifier_label(modifiers)
    )
    events = [_move_event(x, y)]
    for _ in range(count):
        events.append(_mouse_event(down))
        events.append(_mouse_event(up))
    _send_with_modifiers(events, modifiers)
    time.sleep(INPUT_SETTLE_S)


def mouse_down(button: MouseButton = "left") -> None:
    __tracebackhide__ = True
    _send([_mouse_event(_BUTTON_FLAGS[button][0])])


def mouse_up(button: MouseButton = "left") -> None:
    __tracebackhide__ = True
    _send([_mouse_event(_BUTTON_FLAGS[button][1])])


def scroll_wheel(x: int, y: int, clicks: int, horizontal: bool = False) -> None:
    """Scroll the wheel at a position; positive ``clicks`` scroll up (or right if horizontal).

    Each click is an event of its own, as a mouse sends it, and the window gets time to scroll
    before the next. WPF scrolls one step for an event, however far the wheel turned in it, and
    events that arrive before it has laid out the window again count as one. The pointer moves
    first: WPF drops a wheel event that comes together with the move into its window.
    """
    __tracebackhide__ = True
    flag = win32.MOUSEEVENTF_HWHEEL if horizontal else win32.MOUSEEVENTF_WHEEL
    runtime.record_interaction(
        "scroll", x=x, y=y, amount=clicks, horizontal=True if horizontal else None
    )
    turn = _mouse_event(flag, data=WHEEL_DELTA if clicks > 0 else -WHEEL_DELTA)
    _send([_move_event(x, y)])
    for _ in range(abs(clicks)):
        time.sleep(INPUT_SETTLE_S)
        win32.await_answer(win32.WindowFromPoint(win32.POINT(x, y)), _WHEEL_ANSWER_MS)
        _send([turn])
    time.sleep(INPUT_SETTLE_S)


DRAG_STEPS = 10
DRAG_STEP_DELAY_S = 0.02
DRAG_MIN_FIRST_MOVE = 10


def _drag_threshold() -> int:
    __tracebackhide__ = True
    metric = max(win32.GetSystemMetrics(win32.SM_CXDRAG), win32.GetSystemMetrics(win32.SM_CYDRAG))
    return max(DRAG_MIN_FIRST_MOVE, metric + 1)


def drag_path(x1: int, y1: int, x2: int, y2: int) -> list[tuple[int, int]]:
    """Cursor positions after the press: a first move past the drag threshold, then steps."""
    __tracebackhide__ = True
    dx, dy = x2 - x1, y2 - y1
    distance = (dx * dx + dy * dy) ** 0.5
    if distance == 0:
        return []
    first = min(distance, _drag_threshold()) / distance
    points = [(round(x1 + dx * first), round(y1 + dy * first))]
    for i in range(1, DRAG_STEPS):
        t = first + (1 - first) * i / DRAG_STEPS
        points.append((round(x1 + dx * t), round(y1 + dy * t)))
    return points


def drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    button: MouseButton = "left",
    modifiers: tuple[int, ...] = (),
) -> None:
    """Press at the start, move in steps past the drag threshold, release at the end."""
    __tracebackhide__ = True
    down, up = _BUTTON_FLAGS[button]
    pressed = False
    runtime.record_interaction(
        "drag",
        x=x1,
        y=y1,
        toX=x2,
        toY=y2,
        button=button,
        modifiers=_modifier_label(modifiers),
    )
    try:
        _send([*_modifier_events(modifiers, False), _move_event(x1, y1)])
        time.sleep(DRAG_STEP_DELAY_S)
        _send([_mouse_event(down)])
        pressed = True
        time.sleep(DRAG_STEP_DELAY_S)
        for x, y in drag_path(x1, y1, x2, y2):
            _send([_move_event(x, y)])
            time.sleep(DRAG_STEP_DELAY_S)
        _send([_move_event(x2, y2)])
        time.sleep(DRAG_STEP_DELAY_S * 2)
        _send([_mouse_event(up), *_modifier_events(modifiers, True)])
    except BaseException:
        _release_quietly(
            ([_mouse_event(up)] if pressed else []) + _modifier_events(modifiers, True)
        )
        raise
    time.sleep(INPUT_SETTLE_S)


# -- keyboard ------------------------------------------------------------------------------------


@contextlib.contextmanager
def hold_modifiers(modifiers: tuple[int, ...]) -> Generator[None]:
    """Hold modifier keys down for the block; they are always released, even on an error."""
    __tracebackhide__ = True
    try:
        _send(_modifier_events(modifiers, False))
        yield
    finally:
        _release_quietly(_modifier_events(modifiers, True))


_CHARACTER_KEYS = frozenset({0x20, 0xBB, 0xBC, 0xBD, 0xBE, *range(0x30, 0x3A), *range(0x41, 0x5B)})
_COMMAND_MODIFIERS = frozenset({0x11, 0x12, 0x5B})  # Ctrl, Alt, Win: not Shift


def _types_characters(combo: KeyCombo) -> bool:
    """Whether the press would type a character, which a sequence could spell a secret with."""
    __tracebackhide__ = True
    return combo.key in _CHARACTER_KEYS and not _COMMAND_MODIFIERS.intersection(combo.modifiers)


def press(keys: str) -> None:
    """Press key combos such as ``"Ctrl+S"`` or ``"Ctrl+A Delete"``."""
    __tracebackhide__ = True
    combos = parse_keys(keys)
    # Shortcuts and named keys are recorded as written; presses that type characters are only
    # counted, like typed text.
    if any(_types_characters(combo) for combo in combos):
        runtime.record_interaction("keys", count=len(combos))
    else:
        runtime.record_interaction("keys", keys=" ".join(keys.split()))
    for combo in combos:
        events = [_key_event(vk, up=False) for vk in combo.modifiers]
        events.append(_key_event(combo.key, up=False))
        events.append(_key_event(combo.key, up=True))
        events.extend(_key_event(vk, up=True) for vk in reversed(combo.modifiers))
        _send(events)
    time.sleep(INPUT_SETTLE_S)


def _utf16_units(char: str) -> list[int]:
    __tracebackhide__ = True
    data = char.encode("utf-16-le")
    return [int.from_bytes(data[i : i + 2], "little") for i in range(0, len(data), 2)]


def _wait_until_read(thread: int, toggled: int) -> bool:
    """Wait until the application has read the last character; ``False`` if it can't be told."""
    __tracebackhide__ = True
    deadline = time.monotonic() + _READ_S
    while time.monotonic() < deadline and win32.foreground_thread() == thread:
        state = win32.GetKeyState(win32.VK_PACKET)
        if state >= 0 and state & 1 != toggled:  # released, and pressed once more than before
            return True
        time.sleep(0.001)
    return False


@contextlib.contextmanager
def _character_keys() -> Generator[Callable[[int], None]]:
    """Give a function that types one UTF-16 unit and waits until the application has read it.

    When something reads the window while typed characters still wait for it, the application can
    get the last one sent in place of the one it is at: 2026 arrives as 2066.
    """
    __tracebackhide__ = True
    with win32.shared_key_state() as thread:

        def send(unit: int) -> None:
            nonlocal thread
            __tracebackhide__ = True
            toggled = win32.GetKeyState(win32.VK_PACKET) & 1
            _send([_unicode_event(unit, up=False), _unicode_event(unit, up=True)])
            if thread and not _wait_until_read(thread, toggled):
                thread = 0
            if not thread:
                time.sleep(_UNREAD_PAUSE_S)

        yield send


def type_text(text: str, interval: float = 0.0) -> None:
    """Type text using Unicode key events; ``\\n`` presses Enter and ``\\t`` presses Tab."""
    __tracebackhide__ = True
    # Only the length: typed text may be a secret, and the step's arguments already show it.
    runtime.record_interaction("type", chars=len(text))
    with _character_keys() as send_unit:
        for char in text:
            if char == "\n":
                _send([_key_event(0x0D, up=False), _key_event(0x0D, up=True)])
            elif char == "\t":
                _send([_key_event(0x09, up=False), _key_event(0x09, up=True)])
            else:
                for unit in _utf16_units(char):
                    send_unit(unit)
            if interval > 0:
                time.sleep(interval)
    time.sleep(INPUT_SETTLE_S)
