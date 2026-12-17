"""Which request's boxes are on screen when showing, hiding and reading overlap."""

import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit.engine import overlay
from wintestkit.engine.box_layout import Level, Name
from wintestkit.engine.parent_boxes import Member, ParentBoxes
from wintestkit.errors import UIAError
from wintestkit.uia import win32
from wintestkit.uia.element import Rect

WINDOW = 77


class FakeOverlay:
    """Records the pictures of every overlay that was opened."""

    opened: list["FakeOverlay"]

    def __init__(self) -> None:
        self.pictures: list[Any] = []
        self.moved: Callable[[], None] = lambda: None
        self.closed = False
        self.emphasized: list[str | None] = []
        FakeOverlay.opened.append(self)

    def show(self, picture: Any, on_moved: Callable[[], None]) -> None:
        self.pictures.append(picture)
        self.moved = on_moved

    def emphasize(self, node_id: str | None) -> None:
        self.emphasized.append(node_id)

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def fake_screen(monkeypatch: pytest.MonkeyPatch) -> Any:
    FakeOverlay.opened = []
    screen = SimpleNamespace(minimized=False, window=Rect(0, 0, 800, 600))

    def draw(levels: list[Level], window: int, anchor: Rect, thickness: int) -> Any:
        assert (window, anchor) == (WINDOW, screen.window)
        return SimpleNamespace(boxes=tuple(level.name.kind for level in levels))  # one box each

    monkeypatch.setattr(overlay, "BoxesOverlay", FakeOverlay)
    monkeypatch.setattr(overlay, "draw_boxes", draw)
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: screen.minimized)
    monkeypatch.setattr(win32, "window_rect", lambda hwnd: screen.window)
    return screen


def members(*elements: Any) -> list[Member]:
    return [
        Member(Name(element.control_type), element, element is elements[-1]) for element in elements
    ]


def show(
    boxes: ParentBoxes,
    *elements: Any,
    turn: int | None = None,
    changed: Callable[[Any], None] = lambda boxes: None,
) -> Any:
    turn = boxes.take_turn() if turn is None else turn
    return boxes.show(turn, members(*elements), WINDOW, 3, changed)


def on_screen() -> list[tuple[str, ...]]:
    return [each.pictures[-1].boxes for each in FakeOverlay.opened if not each.closed]


def test_showing_another_object_replaces_the_boxes_and_hiding_removes_them() -> None:
    boxes = ParentBoxes()
    assert show(boxes, FakeElement("Window"), FakeElement("Button")) == ("Window", "Button")
    show(boxes, FakeElement("Window"), FakeElement("Pane"), FakeElement("Edit"))
    assert on_screen() == [("Window", "Pane", "Edit")]
    boxes.hide()
    assert on_screen() == []
    boxes.hide()


def test_only_boxes_on_screen_can_be_emphasized() -> None:
    boxes = ParentBoxes()
    boxes.emphasize("1")
    show(boxes, FakeElement("Window"))
    boxes.emphasize("2")
    boxes.emphasize(None)
    boxes.hide()
    boxes.emphasize("3")
    assert [each.emphasized for each in FakeOverlay.opened] == [["2", None]]


def test_parents_without_an_area_are_skipped() -> None:
    offscreen = FakeElement("Pane", rect=None)

    class Gone(FakeElement):
        def as_live(self) -> Any:
            raise UIAError("gone", element_gone=True)

    assert show(ParentBoxes(), FakeElement("Window"), offscreen, Gone("Tab"), FakeElement("Button"))
    assert on_screen() == [("Window", "Button")]


def test_nothing_on_screen_takes_the_previous_boxes_away() -> None:
    boxes = ParentBoxes()
    show(boxes, FakeElement("Window"))
    assert show(boxes, FakeElement("Button", rect=None)) == ()
    assert on_screen() == []


def test_the_selected_object_must_still_exist() -> None:
    class Gone(FakeElement):
        def as_live(self) -> Any:
            raise UIAError("gone", element_gone=True)

    with pytest.raises(UIAError):
        show(ParentBoxes(), FakeElement("Window"), Gone("Button"))


def test_a_newer_request_wins_over_one_that_is_still_waiting() -> None:
    boxes = ParentBoxes()
    first, second = boxes.take_turn(), boxes.take_turn()
    assert show(boxes, FakeElement("Button"), turn=first) is None
    assert on_screen() == []
    assert show(boxes, FakeElement("Edit"), turn=second) == ("Edit",)
    # The overtaken request may not take the newer one's boxes away either.
    assert not boxes.hide(first)
    assert on_screen() == [("Edit",)]


def test_hiding_while_the_bounds_are_read_shows_nothing() -> None:
    boxes = ParentBoxes()
    reads: list[str] = []

    class Slow(FakeElement):
        def as_live(self) -> Any:
            reads.append(self.control_type)
            boxes.hide()
            return self

    assert show(boxes, Slow("Window"), Slow("Button")) is None
    assert reads == ["Button"]  # the rest is no longer worth reading
    assert FakeOverlay.opened == []


def test_a_busy_application_costs_the_outermost_boxes_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("wintestkit.engine.parent_boxes.READ_BUDGET", 2.5)
    now = iter(range(10))
    monkeypatch.setattr(
        "wintestkit.engine.parent_boxes.time", SimpleNamespace(monotonic=lambda: next(now))
    )
    chain = [FakeElement(kind) for kind in ("Window", "Pane", "Group", "Button")]
    show(ParentBoxes(), *chain)
    assert on_screen() == [("Group", "Button")]


def test_a_minimised_window_is_read_once_it_is_back(fake_screen: Any) -> None:
    boxes = ParentBoxes()
    fake_screen.minimized = True
    assert show(boxes, FakeElement("Window"), FakeElement("Button", rect=None)) == ()
    assert on_screen() == [()]
    fake_screen.minimized = False
    read_again(FakeOverlay.opened[0])
    assert on_screen() == [("Window",)]


def test_boxes_are_read_again_after_the_window_moved(fake_screen: Any) -> None:
    boxes = ParentBoxes()
    button = FakeElement("Button")
    told: list[Any] = []
    show(boxes, FakeElement("Window"), button, changed=told.append)
    (shown,) = FakeOverlay.opened
    button.rect = None
    fake_screen.window = Rect(50, 50, 800, 600)
    read_again(shown)
    assert on_screen() == [("Window",)]
    assert told == [("Window",)]
    # Boxes that cannot be read again would point at the wrong places.
    button.as_live = lambda: (_ for _ in ()).throw(UIAError("busy"))  # type: ignore[method-assign]
    read_again(shown)
    assert on_screen() == []
    assert told == [("Window",), ()]
    # Nobody is told about boxes that were taken away in the meantime.
    read_again(shown)
    assert len(told) == 2


def read_again(shown: FakeOverlay) -> None:
    shown.moved()
    for thread in threading.enumerate():
        if thread.name == "wtk-parent-boxes-read":
            thread.join(5)
