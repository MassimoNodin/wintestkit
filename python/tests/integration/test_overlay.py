"""Overlay lifecycle tests without a fixture app."""

import ctypes
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from wintestkit.engine import overlay
from wintestkit.engine.box_layout import Level, Name
from wintestkit.engine.overlay import BoxesOverlay, Overlay, ProgressLabel
from wintestkit.uia import win32
from wintestkit.uia.element import Rect

pytestmark = pytest.mark.integration


def overlay_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "wtk-overlay" and t.is_alive()]


def test_close_leaves_no_thread_and_is_idempotent() -> None:
    before = len(overlay_threads())
    shown = Overlay()
    assert len(overlay_threads()) == before + 1
    shown.close()
    shown.close()
    assert len(overlay_threads()) == before
    shown.show(overlay.Rect(0, 0, 10, 10))  # no-op after close, must not raise
    assert not shown.is_alive()


def test_many_overlays_can_coexist() -> None:
    with Overlay() as first, Overlay(color=0x0000FF00) as second:
        assert first.hwnd != second.hwnd


# -- the boxes of an object and its parents ------------------------------------------------------

_SW_MINIMIZE = 6


@pytest.fixture
def window() -> Iterator[int]:
    hwnd = win32.CreateWindowExW(
        win32.WS_EX_TOOLWINDOW,
        "STATIC",
        "Boxed",
        win32.WS_POPUP,
        *(300, 250, 500, 400),
        *(None, None, win32.GetModuleHandleW(None), None),
    )
    assert hwnd
    win32.ShowWindow(hwnd, win32.SW_SHOWNOACTIVATE)
    yield int(hwnd)
    win32.DestroyWindow(hwnd)


def picture(window: int) -> overlay.Picture:
    anchor = win32.window_rect(window)
    assert anchor is not None
    button = Rect(anchor.left + 40, anchor.top + 60, 90, 30)
    levels = [
        Level(Name("Window", "Boxed"), anchor, node_id="window"),
        Level(Name("Pane"), anchor, node_id="pane"),
        Level(Name("Button", "OK"), button, selected=True, node_id="button"),
    ]
    return overlay.draw_boxes(levels, window, anchor, 3)


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def is_visible(boxes: BoxesOverlay) -> bool:
    return bool(win32.IsWindowVisible(boxes.hwnd))


def test_boxes_stay_directly_above_their_window_and_follow_it(window: int) -> None:
    drawn = picture(window)
    assert [label.text for label in drawn.labels] == [
        'Window "Boxed" › Pane',  # noqa: RUF001
        'Button "OK"',
    ]
    moved = threading.Event()
    with BoxesOverlay() as boxes:
        boxes.show(drawn, moved.set)
        assert is_visible(boxes)
        assert win32.window_rect(boxes.hwnd) == drawn.bounds
        assert int(win32.GetWindow(window, win32.GW_HWNDPREV) or 0) == boxes.hwnd
        # It may never become the active window or receive the user's clicks.
        style = int(win32.GetWindowLongW(boxes.hwnd, win32.GWL_EXSTYLE))
        assert style & win32.WS_EX_TRANSPARENT and style & win32.WS_EX_NOACTIVATE
        assert not style & win32.WS_EX_TOPMOST
        assert not moved.is_set()

        keep_size = win32.SWP_NOSIZE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
        win32.SetWindowPos(window, None, 360, 280, 0, 0, keep_size)
        old = drawn.bounds
        there = Rect(old.left + 60, old.top + 30, old.width, old.height)
        wait_until(lambda: win32.window_rect(boxes.hwnd) == there)
        assert moved.wait(5)  # the bounds are read again once it has settled


def test_boxes_hide_while_their_window_is_minimised_or_resized(window: int) -> None:
    with BoxesOverlay() as boxes:
        boxes.show(picture(window), lambda: None)
        win32.ShowWindow(window, _SW_MINIMIZE)
        wait_until(lambda: not is_visible(boxes))
        win32.ShowWindow(window, win32.SW_RESTORE)
        wait_until(lambda: is_visible(boxes))
        keep_place = win32.SWP_NOMOVE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
        win32.SetWindowPos(window, None, 0, 0, 640, 480, keep_place)
        wait_until(lambda: not is_visible(boxes))
        boxes.show(picture(window), lambda: None)
        assert is_visible(boxes)


def test_the_hovered_box_is_drawn_heavier_and_only_the_last_request_counts(
    window: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    drawn = picture(window)
    for label, larger in zip(drawn.labels, drawn.emphasized, strict=True):
        assert larger.width > label.rect.width and larger.height > label.rect.height
    renders: list[int | None] = []
    render = BoxesOverlay._render
    busy = threading.Event()

    def slow(self: BoxesOverlay, *args: object, **kwargs: object) -> None:
        render(self, *args, **kwargs)  # type: ignore[arg-type]
        renders.append(self._drawn)
        busy.wait(5)

    with BoxesOverlay() as boxes:
        boxes.show(drawn, lambda: None)
        place = win32.window_rect(boxes.hwnd)
        monkeypatch.setattr(BoxesOverlay, "_render", slow)
        boxes.emphasize("pane")  # shares its box with the window
        wait_until(lambda: renders == [0])
        for node_id in ("window", "button", None, "not outlined", "button"):
            boxes.emphasize(node_id)
        busy.set()
        wait_until(lambda: renders == [0, 1])
        boxes.emphasize("button")  # drawn already
        boxes.emphasize(None)
        wait_until(lambda: renders == [0, 1, None])
        # The window neither moves nor grows, so nothing jumps.
        assert win32.window_rect(boxes.hwnd) == place
        # Boxes read again for the same object keep the emphasis.
        boxes.emphasize("button")
        wait_until(lambda: renders[-1] == 1)
        boxes.show(picture(window), lambda: None)
        assert renders[-1] == 1


def test_boxes_leave_the_screen_with_their_window_and_their_thread_ends(window: int) -> None:
    boxes = BoxesOverlay()
    boxes.show(picture(window), lambda: None)
    win32.ShowWindow(window, win32.SW_HIDE)
    wait_until(lambda: not is_visible(boxes))
    boxes.close()
    boxes.close()
    assert not boxes.is_alive()
    assert not win32.IsWindow(boxes.hwnd)


# -- the boxes of a page's elements --------------------------------------------------------------


@pytest.fixture
def target() -> Iterator[int]:
    """Unlike ``window``, one that the mouse can point at."""
    hwnd = win32.CreateWindowExW(
        win32.WS_EX_TOOLWINDOW,
        "BUTTON",
        "Boxed",
        win32.WS_POPUP,
        *(300, 250, 500, 400),
        *(None, None, win32.GetModuleHandleW(None), None),
    )
    assert hwnd
    win32.ShowWindow(hwnd, win32.SW_SHOWNOACTIVATE)
    win32.raise_window(int(hwnd))
    yield int(hwnd)
    win32.DestroyWindow(hwnd)


def test_a_name_shows_only_while_the_mouse_is_in_its_box(
    target: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    anchor = win32.window_rect(target)
    assert anchor is not None
    group = Rect(anchor.left + 20, anchor.top + 60, 300, 200)
    button = Rect(anchor.left + 40, anchor.top + 100, 90, 30)
    levels = [Level(Name("Login.group"), group), Level(Name("Login.ok"), button)]
    mouse = [button.left + 5, button.top + 5]

    def cursor(point: object) -> int:
        point._obj.x, point._obj.y = mouse  # type: ignore[attr-defined]
        return 1

    monkeypatch.setattr(win32, "GetCursorPos", cursor)
    drawn = overlay.draw_boxes(levels, target, anchor, 2, page_color="#FF0000")
    assert [label.text for label in drawn.labels] == ["Login.group", "Login.ok"]

    def hovered() -> str | None:
        index = boxes._drawn
        return None if index is None else drawn.labels[index].text

    with BoxesOverlay() as boxes:
        boxes.show(drawn, lambda: None)
        assert hovered() == "Login.ok"  # the inner one, although the mouse never moved
        mouse[:] = group.left + 5, group.top + 5
        wait_until(lambda: hovered() == "Login.group")
        mouse[:] = anchor.left + 1, anchor.top + 1
        wait_until(lambda: hovered() is None)
        # The boxes move with the window before their bounds are read again.
        keep_size = win32.SWP_NOSIZE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
        win32.SetWindowPos(target, None, anchor.left + 60, anchor.top, 0, 0, keep_size)
        mouse[:] = button.right + 40, button.top + 5
        wait_until(lambda: hovered() == "Login.ok")
        # Another window in front has the mouse.
        cover = win32.CreateWindowExW(
            win32.WS_EX_TOOLWINDOW | win32.WS_EX_TOPMOST,
            "BUTTON",
            "Cover",
            win32.WS_POPUP,
            *(anchor.left, anchor.top, 700, 400),
            *(None, None, win32.GetModuleHandleW(None), None),
        )
        win32.ShowWindow(cover, win32.SW_SHOWNOACTIVATE)
        wait_until(lambda: hovered() is None)
        win32.DestroyWindow(cover)
        wait_until(lambda: hovered() == "Login.ok")


def test_a_ctrl_click_in_a_box_opens_it_and_other_clicks_reach_the_application(
    target: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    anchor = win32.window_rect(target)
    assert anchor is not None
    button = Rect(anchor.left + 40, anchor.top + 100, 90, 30)
    levels = [Level(Name("Login.ok"), button, node_id="Login.ok")]
    mouse = [button.left + 5, button.top + 5]
    down: set[int] = set()
    installed: list[int] = []
    removed: list[int] = []

    def cursor(point: object) -> int:
        point._obj.x, point._obj.y = mouse  # type: ignore[attr-defined]
        return 1

    def install(kind: int, proc: object, module: object, thread: int) -> int:
        assert (kind, thread) == (14, 0)
        installed.append(len(installed) + 1)
        return installed[-1]

    monkeypatch.setattr(win32, "GetCursorPos", cursor)
    monkeypatch.setattr(win32, "GetAsyncKeyState", lambda key: 0x8000 if key in down else 0)
    # Nothing here may touch the real mouse.
    monkeypatch.setattr(win32, "SetWindowsHookExW", install)
    monkeypatch.setattr(win32, "UnhookWindowsHookEx", removed.append)
    monkeypatch.setattr(win32, "CallNextHookEx", lambda *args: 42)
    drawn = overlay.draw_boxes(levels, target, anchor, 2, page_color="#FF0000")
    opened: list[tuple[str, ...]] = []

    def send(message: int, x: int = mouse[0], y: int = mouse[1], injected: bool = False) -> bool:
        """Whether the hook kept the event from the application."""
        event = win32.MSLLHOOKSTRUCT()
        event.pt.x, event.pt.y, event.flags = x, y, int(injected)
        return boxes._mouse_event(0, message, ctypes.addressof(event)) == 1

    press, release, move = 0x0201, 0x0202, 0x0200
    with BoxesOverlay() as boxes:
        boxes.show(drawn, lambda: None, opened.append)
        time.sleep(0.1)
        assert not installed  # the mouse is only hooked while Ctrl is down
        down.add(win32.VK_CONTROL)
        wait_until(lambda: installed == [1])
        assert not send(move) and not send(release)
        assert not send(
            press, injected=True
        )  # a test or an action of the Spy clicks the application
        assert send(press)
        assert opened == [("Login.ok",)]
        down.clear()
        time.sleep(0.1)
        assert not removed  # the button is still down: letting it go belongs to the same click
        assert send(release) and not send(release)
        wait_until(lambda: removed == [1])
        down.add(win32.VK_CONTROL)
        wait_until(lambda: installed == [1, 2])
        assert not send(press, anchor.left + 1, anchor.top + 1)  # beside the box
        down.add(win32.VK_SHIFT)
        assert not send(press)
        wait_until(lambda: removed == [1, 2])
        down.discard(win32.VK_SHIFT)
        wait_until(lambda: installed == [1, 2, 3])
        mouse[:] = anchor.left + 1, anchor.top + 1
        wait_until(lambda: removed == [1, 2, 3])
        mouse[:] = button.left + 5, button.top + 5
        wait_until(lambda: installed == [1, 2, 3, 4])
        # The boxes of a selected object and its parents do not take clicks.
        boxes.show(drawn, lambda: None)
        wait_until(lambda: removed == [1, 2, 3, 4])
        assert not send(press)
        boxes.show(drawn, lambda: None, opened.append)
        wait_until(lambda: len(installed) == 5)
    assert removed == installed  # closing leaves no hook behind
    assert opened == [("Login.ok",)]


def test_boxes_are_above_a_window_that_is_always_on_top(window: int) -> None:
    keep_place = win32.SWP_NOMOVE | win32.SWP_NOSIZE | win32.SWP_NOACTIVATE
    win32.SetWindowPos(window, win32.HWND_TOPMOST, 0, 0, 0, 0, keep_place)
    with BoxesOverlay() as boxes:
        boxes.show(picture(window), lambda: None)
        assert int(win32.GetWindow(window, win32.GW_HWNDPREV) or 0) == boxes.hwnd
        # A second, hidden window for text input would be put there instead.
        owners = map(win32.window_owner, win32.top_level_windows(visible_only=False))
        assert boxes.hwnd not in owners
        win32.SetWindowPos(window, win32.HWND_NOTOPMOST, 0, 0, 0, 0, keep_place)
        style = lambda: int(win32.GetWindowLongW(boxes.hwnd, win32.GWL_EXSTYLE))  # noqa: E731
        wait_until(lambda: not style() & win32.WS_EX_TOPMOST)
        # They leave the topmost windows first and then go to their place.
        wait_until(lambda: int(win32.GetWindow(window, win32.GW_HWNDPREV) or 0) == boxes.hwnd)


def test_every_settled_move_is_reported_until_the_boxes_are_drawn_again(window: int) -> None:
    moved = threading.Event()
    keep_size = win32.SWP_NOSIZE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
    with BoxesOverlay() as boxes:
        boxes.show(picture(window), moved.set)
        for left in (360, 420):
            win32.SetWindowPos(window, None, left, 280, 0, 0, keep_size)
            assert moved.wait(5)
            moved.clear()
        assert not moved.wait(0.5)  # once for each place


def test_two_kinds_of_boxes_share_the_place_above_their_window(
    window: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    with BoxesOverlay() as first, BoxesOverlay() as second:
        first.show(picture(window), lambda: None)
        second.show(picture(window), lambda: None)
        below = int(win32.GetWindow(window, win32.GW_HWNDPREV) or 0)
        above = int(win32.GetWindow(below, win32.GW_HWNDPREV) or 0)
        assert {below, above} == {first.hwnd, second.hwnd}
        moved: list[int] = []
        place = win32.SetWindowPos

        def record(hwnd: object, after: object, *rest: int) -> int:
            if after is not None:
                moved.append(int(hwnd))  # type: ignore[call-overload]
            return int(place(hwnd, after, *rest))

        monkeypatch.setattr(win32, "SetWindowPos", record)
        time.sleep(0.3)  # about ten looks at the window by each
        assert not {first.hwnd, second.hwnd} & set(moved)


# -- the progress of loading the boxes -----------------------------------------------------------


def test_the_progress_stays_in_the_corner_above_the_boxes(window: int) -> None:
    scale = win32.monitor_scale(window)
    size = (round(224 * scale), round(42 * scale))

    def in_corner() -> bool:
        place, frame = win32.window_rect(label.hwnd), win32.window_rect(window)
        assert place is not None and frame is not None
        right, bottom = frame.right - round(12 * scale), frame.bottom - round(10 * scale)
        return (place.right, place.bottom, place.width, place.height) == (right, bottom, *size)

    def order() -> list[int]:
        boxes_above = int(win32.GetWindow(window, win32.GW_HWNDPREV) or 0)
        return [boxes_above, int(win32.GetWindow(boxes_above, win32.GW_HWNDPREV) or 0)]

    with ProgressLabel() as label:
        label.show(window, "Finding boxes 3 of 7", 3 / 7)
        assert win32.IsWindowVisible(label.hwnd) and in_corner()
        style = int(win32.GetWindowLongW(label.hwnd, win32.GWL_EXSTYLE))
        assert style & win32.WS_EX_TRANSPARENT and style & win32.WS_EX_NOACTIVATE
        with BoxesOverlay() as boxes:  # the first boxes come while it is there
            boxes.show(picture(window), lambda: None)
            wait_until(lambda: order() == [boxes.hwnd, label.hwnd])
            keep = win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
            win32.SetWindowPos(window, None, 340, 270, 600, 450, keep)
            wait_until(in_corner)
            assert order() == [boxes.hwnd, label.hwnd]


def test_the_progress_hides_with_its_window_and_where_it_does_not_fit(window: int) -> None:
    with ProgressLabel() as label:
        label.show(window, "Finding boxes 3 of 7", 3 / 7)
        assert win32.IsWindowVisible(label.hwnd) and ProgressLabel.fits(window)
        win32.ShowWindow(window, _SW_MINIMIZE)
        wait_until(lambda: not win32.IsWindowVisible(label.hwnd))
        win32.ShowWindow(window, win32.SW_RESTORE)
        wait_until(lambda: bool(win32.IsWindowVisible(label.hwnd)))
        keep = win32.SWP_NOMOVE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
        win32.SetWindowPos(window, None, 0, 0, 120, 90, keep)
        wait_until(lambda: not win32.IsWindowVisible(label.hwnd))
        assert not ProgressLabel.fits(window)
