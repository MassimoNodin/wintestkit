"""Resolve child controls to their owning window, then highlight the restored bounds."""

from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit.engine import actions, overlay
from wintestkit.errors import ActionError
from wintestkit.model import _BoundBase
from wintestkit.uia import win32
from wintestkit.uia.element import Rect


@pytest.mark.parametrize("child_handle", [0, 101])
def test_child_raises_owning_window(monkeypatch: pytest.MonkeyPatch, child_handle: int) -> None:
    child = FakeElement("Button", "Save")
    root = FakeElement("Window", "Demo", children=[child])
    root.native_window_handle = 100
    child.native_window_handle = child_handle
    resolved: list[int] = []
    raised: list[int] = []

    def root_window(handle: int) -> int:
        resolved.append(handle)
        return 100

    def foreground(handle: int) -> bool:
        raised.append(handle)
        return True

    monkeypatch.setattr(win32, "root_window", root_window)
    monkeypatch.setattr(win32, "bring_to_foreground", foreground)
    assert actions.bring_to_front(child)
    assert resolved == [child_handle or 100]
    assert raised == [100]
    assert not child.has_keyboard_focus


def test_foreground_denied_is_best_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    root = FakeElement("Window", "Demo")
    monkeypatch.setattr(win32, "root_window", lambda handle: 100)
    monkeypatch.setattr(win32, "bring_to_foreground", lambda handle: False)
    assert not actions.bring_to_front(root)


def test_no_native_window_does_not_activate_another_app(monkeypatch: pytest.MonkeyPatch) -> None:
    root = FakeElement("Pane", "Desktop")
    root.native_window_handle = 0

    def unexpected(handle: int) -> bool:
        pytest.fail("must not activate a window without a native handle")

    monkeypatch.setattr(win32, "bring_to_foreground", unexpected)
    assert not actions.bring_to_front(root)


def test_bound_highlight_reads_bounds_after_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    target = FakeElement("Button", "Save", rect=None)
    restored = Rect(8, 9, 40, 16)
    calls: list[str] = []

    def foreground(element: Any) -> bool:
        assert element is target
        target.rect = restored
        calls.append("foreground")
        return True

    def flash(rect: Rect, duration: int, *, color: int, thickness: int, block: bool) -> None:
        assert rect == restored
        assert duration == 250
        assert block
        calls.append("highlight")

    class Stub(_BoundBase):
        def resolve(self, timeout: float | None = None) -> Any:
            return target

        def _description(self) -> str:
            return "Main.save"

    monkeypatch.setattr(actions, "bring_to_front", foreground)
    monkeypatch.setattr(overlay, "flash", flash)
    Stub().highlight(250)
    assert calls == ["foreground", "highlight"]


def test_bound_highlight_without_bounds_does_not_draw(monkeypatch: pytest.MonkeyPatch) -> None:
    target = FakeElement("Button", "Save", rect=None)

    class Stub(_BoundBase):
        def resolve(self, timeout: float | None = None) -> Any:
            return target

        def _description(self) -> str:
            return "Main.save"

    monkeypatch.setattr(actions, "bring_to_front", lambda element: False)
    monkeypatch.setattr(overlay, "flash", lambda *args, **kwargs: pytest.fail("must not flash"))
    with pytest.raises(ActionError, match="no on-screen rectangle"):
        Stub().highlight()


def test_raise_without_activating_raises_the_owning_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    child = FakeElement("Button", "Save")
    root = FakeElement("Window", "Demo", children=[child])
    root.native_window_handle = 100
    raised: list[int] = []
    monkeypatch.setattr(win32, "root_window", lambda handle: 100)
    monkeypatch.setattr(win32, "raise_window", lambda handle: raised.append(handle) or True)
    monkeypatch.setattr(
        win32, "bring_to_foreground", lambda handle: pytest.fail("must not take focus")
    )
    assert actions.raise_without_activating(child)
    assert raised == [100]


def test_raise_without_activating_ignores_an_element_without_a_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pane = FakeElement("Pane", "Desktop")
    pane.native_window_handle = 0
    monkeypatch.setattr(win32, "raise_window", lambda handle: pytest.fail("no window to raise"))
    assert not actions.raise_without_activating(pane)


class _Z:
    """Records the window calls made by ``win32.raise_window``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, iconic: bool, topmost: bool) -> None:
        self.calls: list[tuple[str, int]] = []
        monkeypatch.setattr(win32, "IsIconic", lambda handle: iconic)
        monkeypatch.setattr(
            win32,
            "ShowWindow",
            lambda handle, command: self.calls.append(("show", command)) or True,
        )
        monkeypatch.setattr(
            win32, "GetWindowLongW", lambda handle, index: win32.WS_EX_TOPMOST if topmost else 0
        )
        monkeypatch.setattr(
            win32,
            "SetWindowPos",
            lambda handle, after, x, y, w, h, flags: (
                self.calls.append(("pos", after, flags)) or True
            ),
        )


_NO_FOCUS = win32.SWP_NOMOVE | win32.SWP_NOSIZE | win32.SWP_NOACTIVATE


def test_raise_window_goes_topmost_then_back_without_activating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    z = _Z(monkeypatch, iconic=False, topmost=False)
    assert win32.raise_window(100)
    assert z.calls == [
        ("pos", win32.HWND_TOPMOST, _NO_FOCUS),
        ("pos", win32.HWND_NOTOPMOST, _NO_FOCUS),
    ]


def test_raise_window_keeps_a_window_that_was_already_topmost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    z = _Z(monkeypatch, iconic=False, topmost=True)
    assert win32.raise_window(100)
    assert z.calls == [("pos", win32.HWND_TOPMOST, _NO_FOCUS)]


def test_raise_window_restores_a_minimized_window_without_activating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    z = _Z(monkeypatch, iconic=True, topmost=False)
    assert win32.raise_window(100)
    assert z.calls[0] == ("show", win32.SW_SHOWNOACTIVATE)


def test_flash_runs_after_when_the_outline_is_done(monkeypatch: pytest.MonkeyPatch) -> None:
    done: list[str] = []
    monkeypatch.setattr(overlay.time, "sleep", lambda seconds: None)

    class Shown:
        def __enter__(self) -> "Shown":
            return self

        def __exit__(self, *exc: object) -> None:
            done.append("hidden")

        def show(self, rect: Rect) -> None:
            done.append("show")

        def hide(self) -> None:
            done.append("hide")

    monkeypatch.setattr(overlay, "Overlay", lambda color, thickness: Shown())
    overlay.flash(Rect(0, 0, 5, 5), 60, block=True, after=lambda: done.append("after"))
    assert done[-2:] == ["hidden", "after"]


# -- Windows refuses for a while ------------------------------------------------------------------


class Refusal:
    """Another program's window is in front until ``given_up`` requests were refused."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, given_up: int) -> None:
        self.requests = 0
        self.now = 0.0
        self.front = 999
        self.given_up = given_up
        monkeypatch.setattr(win32, "IsWindow", lambda hwnd: True)
        monkeypatch.setattr(win32, "IsWindowEnabled", lambda hwnd: True)
        monkeypatch.setattr(win32, "window_shows", lambda hwnd, pid: True)
        monkeypatch.setattr(win32, "window_owner", lambda hwnd: 0)
        monkeypatch.setattr(win32, "window_pid", lambda hwnd: 42 if hwnd == 100 else 7)
        monkeypatch.setattr(win32, "window_text", lambda hwnd: "Orders")
        monkeypatch.setattr(win32, "window_class_name", lambda hwnd: "Shell_TrayWnd")
        monkeypatch.setattr(win32, "process_image_name", lambda pid: "explorer.exe")
        monkeypatch.setattr(win32, "GetForegroundWindow", lambda: self.front)
        monkeypatch.setattr(win32, "bring_to_foreground", self.bring)
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.sleep)
        monkeypatch.setattr(actions, "time", clock)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def bring(self, hwnd: int) -> bool:
        self.requests += 1
        self.now += 0.5
        if self.requests > self.given_up:
            self.front = hwnd
        return self.front == hwnd


def test_a_window_in_front_for_a_moment_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = Refusal(monkeypatch, given_up=3)
    with actions.revealing(10.0):
        actions._window_guard(100, 42, activate=True)
    assert refusal.requests == 4


def test_a_lasting_refusal_names_the_window_and_the_program(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    Refusal(monkeypatch, given_up=1000)
    with actions.revealing(10.0), pytest.raises(ActionError) as caught:
        actions._window_guard(100, 42, activate=True)
    first, details = str(caught.value).splitlines()
    assert first == (
        'Windows didn\'t let WinTestKit bring "Orders" to the front for 10 s. '
        "explorer.exe is in front. Close it, or don't use the mouse and keyboard while tests run."
    )
    assert "Shell_TrayWnd" in details


def test_without_a_deadline_it_is_asked_once(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = Refusal(monkeypatch, given_up=1000)
    with pytest.raises(ActionError, match=r"to the front\. explorer.exe is in front"):
        actions._window_guard(100, 42, activate=True)
    assert refusal.requests == 1


def test_a_window_of_the_app_itself_is_not_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    refusal = Refusal(monkeypatch, given_up=1000)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: 42)
    with (
        actions.revealing(10.0),
        pytest.raises(ActionError, match=r'"Orders" .* is in front of the control'),
    ):
        actions._window_guard(100, 42, activate=True)
    assert refusal.requests == 1


def test_windows_is_asked_again_while_it_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    asked: list[float] = []
    monkeypatch.setattr(
        win32,
        "time",
        SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)),
    )
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 100 if len(asked) == 3 else 999)
    monkeypatch.setattr(win32, "_ask_for_foreground", lambda hwnd: asked.append(now[0]))
    assert win32.bring_to_foreground(100, timeout=2)
    assert len(asked) == 3 and 0.2 < asked[1] - asked[0] < 0.4


def test_the_input_of_a_hung_window_is_not_shared(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: False)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 999)
    monkeypatch.setattr(win32, "AllowSetForegroundWindow", lambda *args: True)
    monkeypatch.setattr(win32, "SetForegroundWindow", lambda *args: False)
    monkeypatch.setattr(win32, "BringWindowToTop", lambda *args: False)
    monkeypatch.setattr(win32, "is_hung_window", lambda hwnd: True)
    monkeypatch.setattr(
        win32, "AttachThreadInput", lambda *args: pytest.fail("would wait for the hung window")
    )
    assert not win32.bring_to_foreground(100, timeout=0)
