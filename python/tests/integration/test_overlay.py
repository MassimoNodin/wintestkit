"""Overlay lifecycle tests without a fixture app."""

import threading
import time
from collections.abc import Callable, Iterator

import pytest

from wintestkit.engine import overlay
from wintestkit.engine.box_layout import Level, Name
from wintestkit.engine.overlay import BoxesOverlay, Overlay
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
