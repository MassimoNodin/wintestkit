"""Mouse input on WPF elements that a scrolling control hides, which WPF reports as on screen."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit.engine import actions, waits
from wintestkit.errors import ActionError
from wintestkit.uia import input, patterns, win32
from wintestkit.uia.element import Rect

WINDOW = 100
VIEW = Rect(0, 100, 200, 100)


class Viewer:
    """A scroll viewer 100 px high over 500 px of content that holds one button."""

    def __init__(self, top: int, height: int = 20, *, framework: str = "WPF") -> None:
        self.top = top
        self.position = 0.0
        self.moves: list[tuple[float, float]] = []
        self.fixed = False
        self.button = FakeElement("Button", "Far", rect=Rect(10, 0, 50, height))
        self.button.framework_id = framework
        self.pane = FakeElement(
            "Pane",
            rect=VIEW,
            patterns=("Scroll",),
            properties={"down": True},
            children=[self.button],
        )
        self.window = FakeElement("Window", rect=Rect(0, 0, 800, 600), children=[self.pane])
        self.window.native_window_handle = WINDOW
        self.layout()

    def layout(self) -> None:
        rect = self.button.rect
        assert rect is not None
        shift = round(400 * self.position / 100)
        self.button.rect = Rect(rect.left, VIEW.top + self.top - shift, rect.width, rect.height)

    def axes(self, element: Any) -> tuple[tuple[float, float], tuple[float, float]]:
        assert element is self.pane
        return (-1.0, 100.0), (-1.0 if self.fixed else self.position, 20.0)

    def move(self, element: Any, horizontal: float, vertical: float) -> None:
        self.moves.append((horizontal, vertical))
        self.position = vertical
        self.layout()


@pytest.fixture
def hit(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """The top-level window under every point."""
    under = {"window": WINDOW}
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: under["window"])
    monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: 1)
    return under


@pytest.fixture
def show(monkeypatch: pytest.MonkeyPatch, hit: dict[str, int]) -> Callable[..., Viewer]:
    monkeypatch.setattr(actions, "wpf_capable", lambda element: False)
    monkeypatch.setattr(patterns, "has_pattern", lambda element, name: False)
    monkeypatch.setattr(actions, "_foreground", lambda element: None)
    monkeypatch.setattr(actions, "_validate_mouse_target", lambda element, x, y: None)
    monkeypatch.setattr(waits, "wait_for_state", lambda *args: None)
    monkeypatch.setattr(actions.time, "sleep", lambda seconds: None)

    def build(*args: Any, **options: Any) -> Viewer:
        viewer = Viewer(*args, **options)
        monkeypatch.setattr(patterns, "scroll_axes", viewer.axes)
        monkeypatch.setattr(patterns, "set_scroll_percent", viewer.move)
        return viewer

    return build


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    points: list[tuple[int, int]] = []
    monkeypatch.setattr(input, "click", lambda x, y, **options: points.append((x, y)))
    return points


def test_a_click_scrolls_a_hidden_button_into_view_first(
    show: Callable[..., Viewer], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(300)
    assert not viewer.button.is_offscreen  # what WPF says, although the button is below the view
    actions.click(viewer.button, mode="mouse")
    rect = viewer.button.rect
    assert rect is not None and viewer.moves
    assert clicks == [rect.center] and VIEW.contains(*clicks[0])


def test_a_button_above_the_view_is_scrolled_back_to(show: Callable[..., Viewer]) -> None:
    viewer = show(10)
    viewer.position = 80
    viewer.layout()
    actions.ensure_visible(viewer.button)
    assert actions._in_view(viewer.button)
    assert viewer.position < 80


def test_a_control_that_cannot_scroll_makes_the_click_fail(
    show: Callable[..., Viewer], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(300)
    viewer.fixed = True
    with pytest.raises(ActionError, match=r"Couldn't bring .* into view"):
        actions.click(viewer.button, mode="mouse")
    assert clicks == [] and viewer.moves == []


def test_a_button_in_view_is_clicked_without_scrolling(
    show: Callable[..., Viewer], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(30)
    actions.click(viewer.button, mode="mouse")
    assert clicks == [(35, 140)] and viewer.moves == []


@pytest.mark.parametrize(
    ("top", "height", "expected"),
    [
        (-30, 40, (35, 105)),  # its lower 10 px show, at the top of the view
        (70, 80, (35, 185)),  # its upper 30 px show, at the bottom
        (-100, 300, (35, 150)),  # larger than the view, whose middle is inside
        (-20, 60, (35, 110)),  # its centre shows, so it stays the centre
    ],
)
def test_a_partly_hidden_element_is_clicked_where_it_shows(
    show: Callable[..., Viewer],
    clicks: list[tuple[int, int]],
    top: int,
    height: int,
    expected: tuple[int, int],
) -> None:
    viewer = show(top, height)
    actions.click(viewer.button, mode="mouse")
    assert clicks == [expected] and viewer.moves == []


def test_the_part_under_a_scroll_bar_is_avoided(
    show: Callable[..., Viewer], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(30)
    viewer.button.rect = Rect(170, 130, 60, 20)  # its centre is at 200, past the edge of the view
    actions.click(viewer.button, mode="mouse")
    assert clicks == [(176, 140)]


def test_a_position_that_is_hidden_is_scrolled_to(
    show: Callable[..., Viewer], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(60, 200)
    actions.click(viewer.button, mode="mouse", offset=(5, 180))
    rect = viewer.button.rect
    assert rect is not None and viewer.moves
    assert clicks == [(rect.left + 5, rect.top + 180)] and VIEW.contains(*clicks[0])


def test_a_position_that_stays_hidden_is_an_error(
    show: Callable[..., Viewer], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(60, 200)
    viewer.fixed = True
    with pytest.raises(
        ActionError, match="at this position because that part of it is out of view"
    ):
        actions.click(viewer.button, mode="mouse", offset=(5, 180))
    assert clicks == []


def test_an_open_drop_down_is_not_hidden_by_what_holds_its_control(
    show: Callable[..., Viewer], hit: dict[str, int], clicks: list[tuple[int, int]]
) -> None:
    viewer = show(300)
    hit["window"] = 7  # the popup of the same process shows at that point
    actions.click(viewer.button, mode="mouse")
    assert clicks == [(35, 410)] and viewer.moves == []


def test_only_wpf_needs_the_check(show: Callable[..., Viewer]) -> None:
    viewer = show(300, framework="WinForm")
    assert actions._in_view(viewer.button)  # it would say so itself if it were hidden
    viewer.button.is_offscreen = True
    assert not actions._in_view(viewer.button)


@pytest.mark.parametrize(
    ("position", "shown", "aim", "expected"),
    [
        (-1, 20, (300, 20), -1),  # doesn't scroll on this axis
        (0, 100, (300, 20), -1),  # shows everything
        (50, 20, (110, 20), -1),  # in view already
        (50, 20, (0, 500), -1),  # fills the view
        (0, 20, (300, 20), 40),
        (90, 20, (900, 20), 100),
        (5, 20, (-300, 20), 0),
    ],
)
def test_scroll_position(
    position: float, shown: float, aim: tuple[int, int], expected: float
) -> None:
    assert actions._scroll_position(position, shown, (100, 100), aim) == expected
