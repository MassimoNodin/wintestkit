"""Global input is mocked throughout: no desktop input or activation is permitted."""

from typing import Any

import pytest
from fakes import FakeElement

from wintestkit.engine import actions
from wintestkit.errors import ActionError
from wintestkit.uia import input, patterns, win32


@pytest.fixture
def target(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, list[str]]:
    control = FakeElement("Edit")
    calls: list[str] = []
    control.has_keyboard_focus = True
    monkeypatch.setattr(actions, "bring_to_front", lambda element: True)
    monkeypatch.setattr(actions, "_top_level_hwnd", lambda element: 100)
    monkeypatch.setattr(win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: control.process_id)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 100)
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 101)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 100)
    monkeypatch.setattr(actions.waits, "wait_for_state", lambda *args: None)
    monkeypatch.setattr(patterns, "has_pattern", lambda *args: False)
    monkeypatch.setattr(control, "set_focus", lambda: None, raising=False)
    for name in ("click", "move_mouse", "press", "type_text"):
        monkeypatch.setattr(input, name, lambda *args, _name=name, **kwargs: calls.append(_name))
    return control, calls


@pytest.mark.parametrize(
    "action",
    [
        actions.click,
        actions.hover,
        actions.clear,
        lambda element: actions.type_text(element, "sentinel"),
        lambda element: actions.press(element, "Enter"),
    ],
)
def test_activation_denied_never_injects(
    target: tuple[Any, list[str]], monkeypatch: pytest.MonkeyPatch, action: Any
) -> None:
    control, calls = target
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 999)
    monkeypatch.setattr(win32, "bring_to_foreground", lambda hwnd: False)
    with pytest.raises(
        ActionError, match=r"target window|another window|A window|An untitled window"
    ):
        action(control)
    assert calls == []


@pytest.mark.parametrize("failure", ["missing", "destroyed", "owner", "foreground", "hit"])
def test_mouse_requires_live_owned_foreground_and_unobscured_point(
    target: tuple[Any, list[str]], monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    control, calls = target
    if failure == "missing":
        monkeypatch.setattr(actions, "_top_level_hwnd", lambda element: 0)
    elif failure == "destroyed":
        monkeypatch.setattr(win32, "IsWindow", lambda hwnd: False)
    elif failure == "owner":
        monkeypatch.setattr(win32, "window_pid", lambda hwnd: 999)
    elif failure == "foreground":
        monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 999)
    else:
        monkeypatch.setattr(win32, "root_window", lambda hwnd: 999)
    with pytest.raises(
        ActionError, match=r"target window|another window|A window|An untitled window"
    ):
        actions.click(control)
    assert calls == []


@pytest.mark.parametrize("case", ["owner", "popup", "foreign", "activate", "denied", "hit"])
def test_popup_mouse_safety(
    target: tuple[Any, list[str]], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    control, calls = target
    foreground = [200 if case != "popup" else 100]
    if case in ("activate", "denied"):
        foreground[0] = 300
    activated: list[int] = []

    def activate(hwnd: int) -> bool:
        activated.append(hwnd)
        if case == "denied":
            return False
        foreground[0] = hwnd
        return True

    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 200 if hwnd == 100 else 0)
    monkeypatch.setattr(
        win32,
        "window_pid",
        lambda hwnd: 999 if case == "foreign" and hwnd == 100 else control.process_id,
    )
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: foreground[0])
    monkeypatch.setattr(win32, "bring_to_foreground", activate)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 300 if case == "hit" else 100)
    if case in ("foreign", "denied", "hit"):
        with pytest.raises(
            ActionError, match=r"target window|another window|A window|An untitled window"
        ):
            actions.click(control)
        assert calls == []
    else:
        actions.click(control)
        assert calls == ["click"]
    assert activated == ([200] if case in ("activate", "denied") else [])


def test_popup_hit_waits_for_owned_window(target, monkeypatch):
    control, calls = target
    hits = iter((200, 101))
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: next(hits))
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 200 if hwnd == 200 else 100)
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 200 if hwnd == 100 else 0)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 200)
    monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: True)
    monkeypatch.setattr(actions.time, "sleep", lambda delay: None)
    actions._validate_point(100, control.process_id, 10, 10)
    assert calls == []


def test_popup_hit_timeout_never_injects(target, monkeypatch):
    control, calls = target
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 200)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 200)
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 200 if hwnd == 100 else 0)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 200)
    monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: True)
    monkeypatch.setattr(actions, "_STABLE_TIMEOUT", 0)
    with pytest.raises(
        ActionError, match=r"target window|another window|A window|An untitled window"
    ):
        actions._validate_point(100, control.process_id, 10, 10)
    assert calls == []


def test_popup_hit_rechecks_foreground(target, monkeypatch):
    control, calls = target
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 200)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 200)
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 200 if hwnd == 100 else 0)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 999)
    monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: True)
    with pytest.raises(
        ActionError, match=r"target window|another window|A window|An untitled window"
    ):
        actions._validate_point(100, control.process_id, 10, 10)
    assert calls == []


def test_keyboard_requires_control_focus(target: tuple[Any, list[str]]) -> None:
    control, calls = target
    control.has_keyboard_focus = False
    with pytest.raises(ActionError, match="keyboard focus"):
        actions.type_text(control, "sentinel")
    assert calls == []


def test_mouse_rechecks_after_waiting_for_stability(
    target: tuple[Any, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    control, calls = target

    def lose_foreground(*args: Any) -> None:
        monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 999)

    monkeypatch.setattr(actions.waits, "wait_for_state", lose_foreground)
    with pytest.raises(
        ActionError, match=r"window changed or lost focus|A window|An untitled window"
    ):
        actions.click(control)
    assert calls == []


def test_mouse_rejects_foreign_child_in_owned_window(
    target: tuple[Any, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    control, calls = target
    monkeypatch.setattr(
        win32, "window_pid", lambda hwnd: control.process_id if hwnd == 100 else 999
    )
    with pytest.raises(ActionError, match="another window"):
        actions.click(control)
    assert calls == []


def test_keyboard_rechecks_before_text(
    target: tuple[Any, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    control, calls = target

    def lose_focus(*args: Any) -> None:
        calls.append("press")
        control.has_keyboard_focus = False

    monkeypatch.setattr(input, "press", lose_focus)
    with pytest.raises(ActionError, match="keyboard focus"):
        actions.type_text(control, "sentinel")
    assert calls == ["press"]


def test_validated_mouse_and_keyboard_paths(target: tuple[Any, list[str]]) -> None:
    control, calls = target
    actions.click(control)
    actions.hover(control)
    actions.type_text(control, "sentinel")
    assert calls == ["click", "move_mouse", "press", "type_text"]


def test_foreground_activation_never_uses_synthetic_alt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 999)
    monkeypatch.setattr(win32, "AllowSetForegroundWindow", lambda *args: True)
    monkeypatch.setattr(win32, "SetForegroundWindow", lambda *args: False)
    monkeypatch.setattr(win32, "BringWindowToTop", lambda *args: False)
    monkeypatch.setattr(win32, "_tap_alt", lambda: pytest.fail("unsafe synthetic Alt"))
    assert not win32.bring_to_foreground(100, timeout=0)


def test_foreground_activation_attaches_and_detaches_input(monkeypatch: pytest.MonkeyPatch) -> None:
    foreground = [999]
    calls: list[tuple[int, int, bool]] = []
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: foreground[0])
    monkeypatch.setattr(win32, "AllowSetForegroundWindow", lambda *args: True)
    monkeypatch.setattr(win32, "GetWindowThreadProcessId", lambda hwnd, pid: 22)
    monkeypatch.setattr(win32, "GetCurrentThreadId", lambda: 11)

    def attach(source: int, target: int, enabled: bool) -> bool:
        calls.append((source, target, enabled))
        return True

    def activate(hwnd: int) -> bool:
        if calls:
            foreground[0] = hwnd
        return True

    monkeypatch.setattr(win32, "AttachThreadInput", attach)
    monkeypatch.setattr(win32, "SetForegroundWindow", activate)
    monkeypatch.setattr(win32, "BringWindowToTop", lambda hwnd: True)
    assert win32.bring_to_foreground(100, timeout=0)
    assert calls == [(11, 22, True), (11, 22, False)]


def test_owned_popup_under_the_point_is_accepted(target, monkeypatch):
    control, calls = target
    monkeypatch.setattr(actions, "_top_level_hwnd", lambda element: 100)
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 300)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 300)
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 100 if hwnd == 300 else 0)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 100)
    actions._validate_mouse_target(control, 10, 10)
    assert calls == []


def test_unowned_or_foreign_popup_under_the_point_is_refused(target, monkeypatch):
    control, _ = target
    monkeypatch.setattr(actions, "_top_level_hwnd", lambda element: 100)
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 300)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 300)
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 100)
    monkeypatch.setattr(actions, "_STABLE_TIMEOUT", 0)
    with pytest.raises(
        ActionError, match=r"target window|another window|A window|An untitled window"
    ):
        actions._validate_mouse_target(control, 10, 10)


@pytest.fixture(autouse=True)
def _enabled_test_windows(monkeypatch):
    monkeypatch.setattr(actions.win32, "IsWindowEnabled", lambda hwnd: True)
