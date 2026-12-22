"""The boxes and labels drawn around an object and its parents."""

import itertools
import random

import pytest

from wintestkit.engine.box_layout import (
    PARENT_COLORS,
    SELECTED_COLOR,
    Level,
    Name,
    box_at,
    combine,
    lone_labels,
    page_boxes,
    place_labels,
    texts,
)
from wintestkit.uia.element import Rect

SCREEN = Rect(0, 0, 1920, 1080)
LINE = 18


def measure(text: str) -> tuple[int, int]:
    return 7 * len(text) + 10, LINE


def overlaps(a: Rect, b: Rect) -> bool:
    return a.left < b.right and b.left < a.right and a.top < b.bottom and b.top < a.bottom


def inside(inner: Rect, outer: Rect) -> bool:
    return (
        outer.left <= inner.left
        and outer.top <= inner.top
        and inner.right <= outer.right
        and inner.bottom <= outer.bottom
    )


def chain(*rects: Rect) -> list[Level]:
    last = len(rects) - 1
    return [Level(Name(f"Type{i}"), rect, i == last) for i, rect in enumerate(rects)]


# -- names -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (Name("Border"), "Border"),
        (Name("Button", "Save"), 'Button "Save"'),
        (Name("Text", " two\r\n lines "), 'Text "two lines"'),
        (Name("Edit", "A very long automation identifier"), 'Edit "A very long automation…"'),
    ],
)
def test_a_name_is_the_type_with_a_short_text(name: Name, text: str) -> None:
    assert str(name) == text


def test_the_label_is_shortened_from_the_middle_then_to_a_count() -> None:
    names = [Name("Border"), Name("Grid", "Root"), Name("ContentPresenter", "Save")]
    assert texts(names) == [
        'Border › Grid "Root" › ContentPresenter "Save"',  # noqa: RUF001
        'Border › … › ContentPresenter "Save"',  # noqa: RUF001
        'ContentPresenter "Save" +2',
        "ContentPresenter +2",
    ]
    assert texts(names[:2]) == ['Border › Grid "Root"', 'Grid "Root" +1', "Grid +1"]  # noqa: RUF001
    assert texts(names[1:2]) == ['Grid "Root"', "Grid"]
    assert texts(names[:1]) == ["Border"]


# -- combining ---------------------------------------------------------------------------------


def test_objects_with_the_same_bounds_share_one_box_and_colour() -> None:
    outer, inner = Rect(0, 0, 500, 400), Rect(20, 20, 100, 30)
    boxes = combine(chain(outer, outer, inner, inner))
    assert [[name.kind for name in box.names] for box in boxes] == [
        ["Type0", "Type1"],
        ["Type2", "Type3"],
    ]
    assert [box.color for box in boxes] == [PARENT_COLORS[0], SELECTED_COLOR]
    assert [box.selected for box in boxes] == [False, True]


def test_a_box_tells_the_spy_its_colour_its_full_label_and_its_objects() -> None:
    bounds = Rect(0, 0, 500, 400)
    (box,) = combine(
        [
            Level(Name("Border"), bounds, node_id="1"),
            Level(Name("Grid", "Root"), bounds, node_id="2"),
            Level(Name("Button", "Save"), bounds, True, "3"),
        ]
    )
    assert box.to_dict() == {
        "color": SELECTED_COLOR,
        "label": 'Border › Grid "Root" › Button "Save"',  # noqa: RUF001
        "nodeIds": ["1", "2", "3"],
    }


@pytest.mark.parametrize(("difference", "count"), [(1, 1), (2, 2)])
def test_bounds_one_pixel_apart_are_the_same(difference: int, count: int) -> None:
    outer = Rect(10, 10, 200, 100)
    for other in (
        Rect(10 + difference, 10, 200 - difference, 100),
        Rect(10, 10, 200, 100 - difference),
    ):
        assert len(combine(chain(outer, other))) == count


def test_neighbouring_boxes_never_share_a_colour() -> None:
    count = 2 * len(PARENT_COLORS) + 3
    boxes = combine(chain(*(Rect(5 * i, 5 * i, 900 - 10 * i, 900 - 10 * i) for i in range(count))))
    assert len(boxes) == count
    assert all(a.color != b.color for a, b in itertools.pairwise(boxes))
    assert [box.color for box in boxes].count(SELECTED_COLOR) == 1
    assert len({box.color for box in boxes[: len(PARENT_COLORS)]}) == len(PARENT_COLORS)


@pytest.mark.parametrize("color", [SELECTED_COLOR, *PARENT_COLORS])
def test_white_text_is_readable_on_every_colour(color: str) -> None:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    assert 1.05 / (luminance + 0.05) >= 4.5


# -- placing -----------------------------------------------------------------------------------


def test_a_label_sits_on_top_of_its_box_when_there_is_room() -> None:
    (box,) = combine(chain(Rect(100, 100, 300, 200)))
    (label,) = place_labels([box], SCREEN, measure)
    assert (label.rect.left, label.rect.bottom) == (100, 100)
    assert (label.text, label.color) == ("Type0", box.color)


def test_labels_of_boxes_with_the_same_corner_do_not_overlap() -> None:
    boxes = combine(chain(*(Rect(100, 100, 600 - 90 * i, 500 - 80 * i) for i in range(6))))
    labels = place_labels(boxes, SCREEN, measure)
    assert len(labels) == 6
    for a, b in itertools.combinations(labels, 2):
        assert not overlaps(a.rect, b.rect)


def test_a_label_does_not_stick_out_past_the_ends_of_its_box() -> None:
    # Three boxes share their top left corner, so their labels compete for the same edge.
    boxes = combine(chain(Rect(0, 100, 900, 700), Rect(0, 100, 890, 690), Rect(0, 100, 880, 680)))
    for box, label in zip(boxes, place_labels(boxes, SCREEN, measure), strict=True):
        assert box.rect.left <= label.rect.left
        assert label.rect.right <= box.rect.right


def test_a_maximised_window_keeps_its_labels_on_the_screen() -> None:
    boxes = combine(chain(SCREEN, SCREEN, Rect(0, 30, 1920, 1050), Rect(1800, 1040, 120, 40)))
    labels = place_labels(boxes, SCREEN, measure)
    assert len(labels) == 3
    assert all(inside(label.rect, SCREEN) for label in labels)


def test_the_text_is_shortened_when_the_full_one_does_not_fit() -> None:
    area = Rect(0, 0, 170, 120)
    names = ("Border", "AdornerDecorator", "ContentPresenter")
    levels = [Level(Name(kind), Rect(10, 40, 150, 40), kind == names[-1]) for kind in names]
    (label,) = place_labels(combine(levels), area, measure)
    assert label.text == "ContentPresenter +2"
    assert inside(label.rect, area)


def test_a_box_without_a_free_place_gets_no_label() -> None:
    area = Rect(0, 0, 70, LINE)
    boxes = combine(chain(area, Rect(5, 2, 50, 10)))
    labels = place_labels(boxes, area, measure)
    assert [label.color for label in labels] == [SELECTED_COLOR]


def test_random_chains_never_overlap_labels_or_cover_the_selected_object() -> None:
    generator = random.Random(7)
    for _ in range(150):
        left, top, width, height = 200, 100, 1300, 850
        rects = [Rect(left, top, width, height)]
        for _ in range(generator.randrange(1, 14)):
            left += generator.choice([0, 0, 1, 8, 40])
            top += generator.choice([0, 0, 1, 8, 25])
            width = max(60, width - generator.choice([0, 1, 16, 120, 300]))
            height = max(24, height - generator.choice([0, 1, 16, 60, 200]))
            rects.append(Rect(left, top, width, height))
        boxes = combine(chain(*rects))
        labels = place_labels(boxes, SCREEN, measure)
        assert len(labels) == len(boxes)
        assert all(inside(label.rect, SCREEN) for label in labels)
        for a, b in itertools.combinations(labels, 2):
            assert not overlaps(a.rect, b.rect)
        selected = boxes[-1].rect
        for label in labels:
            width = min(label.rect.right, selected.right) - max(label.rect.left, selected.left)
            height = min(label.rect.bottom, selected.bottom) - max(label.rect.top, selected.top)
            if width > 0 and height > 0:
                assert width * height <= selected.width * selected.height / 4


# -- the elements of a page ----------------------------------------------------------------------


def elements(**rects: Rect) -> list[Level]:
    return [
        Level(Name(f"Login.{name}"), rect, node_id=f"Login.{name}") for name, rect in rects.items()
    ]


def test_elements_with_the_same_bounds_share_a_box_that_names_three_of_them() -> None:
    small, large = Rect(10, 10, 50, 20), Rect(0, 0, 400, 300)
    levels = elements(ok=small, root=large, save=Rect(11, 10, 50, 19), ok_again=small, more=small)
    levels += elements(ok=small)  # found through two pages
    boxes = page_boxes(levels, "#FF8800")
    assert [(str(box.names[0]), box.rect) for box in boxes] == [
        ("Login.root", large),
        ("Login.ok, Login.save, Login.ok_again +1", small),
    ]
    assert {box.color for box in boxes} == {"#FF8800"}
    ids = ("Login.ok", "Login.save", "Login.ok_again", "Login.more")
    assert [box.node_ids for box in boxes] == [("Login.root",), ids]


def test_the_smallest_box_around_the_mouse_is_the_hovered_one() -> None:
    nested = elements(
        root=Rect(0, 0, 400, 300), group=Rect(10, 10, 200, 100), ok=Rect(20, 20, 50, 20)
    )
    boxes = page_boxes(nested, "#FF0000")

    def hovered(x: int, y: int) -> str | None:
        index = box_at(boxes, x, y)
        return None if index is None else str(boxes[index].names[0])

    assert hovered(20, 20) == "Login.ok"
    assert hovered(70, 20) == "Login.group"  # the right and bottom edges are outside
    assert hovered(399, 299) == "Login.root"
    assert hovered(400, 0) is None and hovered(-1, 5) is None
    assert box_at([], 0, 0) is None


def test_a_label_has_room_for_a_hint_beside_its_name_when_the_screen_does() -> None:
    boxes = page_boxes(elements(ok=Rect(1800, 100, 50, 20)), "#FF0000")
    (plain,) = lone_labels(boxes, SCREEN, measure)
    (label,) = lone_labels(boxes, SCREEN, measure, hint=150)
    assert (label.text, label.rect.width, label.hint) == ("Login.ok", plain.rect.width + 150, 150)
    assert inside(label.rect, SCREEN)
    (narrow,) = lone_labels(boxes, SCREEN, measure, hint=SCREEN.width)
    assert narrow == plain


def test_every_box_of_a_page_has_a_whole_label_on_the_screen_however_many_there_are() -> None:
    many = {f"row_{i}": Rect(1700, 4 * i, 200, 24) for i in range(200)}
    boxes = page_boxes(elements(**many), "#FF0000")
    labels = lone_labels(boxes, SCREEN, measure)
    assert [label.box for label in labels] == list(range(200))
    for label in labels:
        assert label.text == str(boxes[label.box].names[0])
        assert inside(label.rect, SCREEN)
