"""Highlight placement stays inside the requested screen bounds."""

import queue
import threading

import pytest

from wintestkit.engine import overlay
from wintestkit.engine.box_layout import PARENT_COLORS, SELECTED_COLOR
from wintestkit.uia import win32
from wintestkit.uia.element import Rect


@pytest.mark.parametrize(
    "rect",
    [Rect(100, 80, 640, 480), Rect(-800, -200, 640, 480), Rect(10, 20, 1, 2)],
)
@pytest.mark.parametrize("thickness", [1, 3, 8])
def test_highlight_does_not_expand_target_bounds(
    monkeypatch: pytest.MonkeyPatch, rect: Rect, thickness: int
) -> None:
    shown = object.__new__(overlay.Overlay)
    shown._thickness = thickness
    shown._requests = queue.Queue()
    done = threading.Event()
    shown._requests.put((overlay._WM_SHOW, rect, done))
    positions: list[tuple[int, ...]] = []
    invalidations: list[int] = []
    monkeypatch.setattr(win32, "SetWindowPos", lambda *args: positions.append(args))
    monkeypatch.setattr(
        win32, "InvalidateRect", lambda hwnd, region, erase: invalidations.append(hwnd)
    )

    shown._handle(123, overlay._WM_SHOW)

    assert positions == [
        (
            123,
            win32.HWND_TOPMOST,
            rect.left,
            rect.top,
            rect.width,
            rect.height,
            win32.SWP_NOACTIVATE | win32.SWP_SHOWWINDOW,
        )
    ]
    assert invalidations == [123]
    assert done.is_set()


@pytest.mark.parametrize(
    ("text", "colorref"),
    [
        ("#FF0000", 0x0000FF),
        ("#00ff7f", 0x7FFF00),
        ("#1E90FF", 0xFF901E),
        ("#FF00FF", 0xFF01FF),  # magenta is the transparent colour key, so it is nudged
    ],
)
def test_parse_color_builds_a_colorref(text: str, colorref: int) -> None:
    assert overlay.parse_color(text) == colorref


def test_text_is_white_unless_its_background_is_too_light_for_it() -> None:
    dark = ["#FF0000", "#000000", "#0078D4", *PARENT_COLORS, SELECTED_COLOR]
    light = ["#FFFF00", "#FFFFFF", "#00FF00", "#FFA500"]
    assert {overlay.text_color(overlay.parse_color(each)) for each in dark} == {0x00FFFFFF}
    assert {overlay.text_color(overlay.parse_color(each)) for each in light} == {0}
