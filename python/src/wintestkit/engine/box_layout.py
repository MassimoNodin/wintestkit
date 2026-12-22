"""Lay out an object inside its parents: one coloured box and one label for each distinct bounds.

This module decides what to draw and where; ``engine.overlay`` draws it. Objects that share their
bounds share one box, whose label names them from the outermost to the innermost. A label never
covers another one: it moves along its box, and is shortened only when the full text fits nowhere.

The boxes of a page's elements (:func:`page_boxes`) are simpler: all have the same colour, and only
the label of the box under the mouse is shown, so each is placed as if it were alone.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Any

from wintestkit.uia.element import Rect

#: The selected object's box. Parents never use it, so the selected object is always recognisable.
SELECTED_COLOR = "#C62828"
#: The parents' boxes, from the outermost. Every colour is dark enough for white text (WCAG AA).
PARENT_COLORS = (
    "#1565C0",  # blue
    "#2E7D32",  # green
    "#6A1B9A",  # purple
    "#B45309",  # orange
    "#0E7490",  # cyan
    "#BE185D",  # pink
    "#5D4037",  # brown
    "#455A64",  # slate
)
#: How many elements with the same bounds a label names before it counts the rest.
_MAX_SHARED = 3

#: Display scaling rounds the edges of equal bounds to different pixels.
_SAME_BOUNDS = 1
_MAX_NAME = 24
_INTO = " › "  # noqa: RUF001
#: A label may be wider than a small box, up to this many pixels at 100% scaling.
_LABEL_WIDTH = 360
_LABEL_GAP = 2
#: A label over more of the selected object than this hides what the user is looking at.
_MAX_COVERED = 0.25

Measure = Callable[[str], tuple[int, int]]


@dataclass(frozen=True, slots=True)
class Name:
    """What a label calls one object: its type and, when it has one, its text or identifier."""

    kind: str
    text: str = ""

    def __str__(self) -> str:
        text = " ".join(self.text.split())
        if len(text) > _MAX_NAME:
            text = text[: _MAX_NAME - 1].rstrip() + "…"
        return f'{self.kind} "{text}"' if text else self.kind


@dataclass(frozen=True, slots=True)
class Level:
    """One object of the chain, with the bounds read for it."""

    name: Name
    rect: Rect
    selected: bool = False
    #: The object's id in the Spy tree, or the full name of a page's element.
    node_id: str = ""


@dataclass(frozen=True, slots=True)
class Box:
    rect: Rect
    color: str
    #: The objects with these bounds, outermost first.
    names: tuple[Name, ...]
    selected: bool = False
    node_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """What the Spy needs to mark the objects of this box in its tree."""
        return {
            "color": self.color,
            "label": texts(self.names)[0],
            "nodeIds": list(self.node_ids),
        }


@dataclass(frozen=True, slots=True)
class Label:
    rect: Rect
    text: str
    color: str
    #: The position of its box among the boxes.
    box: int
    #: How much of its width, at the right, is for saying what a click does.
    hint: int = 0


def combine(levels: Sequence[Level]) -> list[Box]:
    """Group the levels (outermost first) that have the same bounds, and colour each group."""
    boxes: list[Box] = []
    parents = 0
    for group in _groups(levels):
        selected = any(level.selected for level in group)
        color = SELECTED_COLOR if selected else PARENT_COLORS[parents % len(PARENT_COLORS)]
        parents += not selected
        names = tuple(level.name for level in group)
        node_ids = tuple(level.node_id for level in group)
        boxes.append(Box(group[0].rect, color, names, selected, node_ids))
    return boxes


def _groups(levels: Sequence[Level]) -> list[list[Level]]:
    """The levels by their bounds, in the order in which each bounds came first."""
    groups: list[list[Level]] = []
    for level in levels:
        group = next((group for group in groups if _same(group[0].rect, level.rect)), None)
        if group is None:
            groups.append([level])
        else:
            group.append(level)
    return groups


def page_boxes(levels: Sequence[Level], color: str) -> list[Box]:
    """One box for each distinct bounds, the largest first; its one name lists its elements."""
    boxes: list[Box] = []
    for group in _groups(levels):
        names = list(dict.fromkeys(str(level.name) for level in group))
        text = ", ".join(names[:_MAX_SHARED])
        if len(names) > _MAX_SHARED:
            text += f" +{len(names) - _MAX_SHARED}"
        node_ids = tuple(dict.fromkeys(level.node_id for level in group))
        boxes.append(Box(group[0].rect, color, (Name(text),), node_ids=node_ids))
    return sorted(boxes, key=lambda box: -box.rect.width * box.rect.height)


def lone_labels(
    boxes: Sequence[Box],
    area: Rect,
    measure: Measure,
    *,
    thickness: int = 3,
    scale: float = 1.0,
    hint: int = 0,
) -> list[Label]:
    """Every box's label, placed without regard to the others: only one is shown at a time.

    Each gets ``hint`` more pixels at the right, unless the screen is too narrow for that.
    """
    labels: list[Label] = []
    for index, box in enumerate(boxes):
        more = hint if measure(texts(box.names)[0])[0] + hint <= area.width else 0

        def wider(text: str, more: int = more) -> tuple[int, int]:
            width, height = measure(text)
            return width + more, height

        placed = place_labels([box], area, wider, thickness=thickness, scale=scale)
        labels += [replace(label, box=index, hint=more) for label in placed]
    return labels


def box_at(boxes: Sequence[Box], x: int, y: int) -> int | None:
    """The position of the smallest box around a point: the innermost of nested ones."""
    around = [
        (box.rect.width * box.rect.height, -index)
        for index, box in enumerate(boxes)
        if box.rect.left <= x < box.rect.right and box.rect.top <= y < box.rect.bottom
    ]
    return -min(around)[1] if around else None


def texts(names: Sequence[Name]) -> list[str]:
    """The label's wordings, from the full one to the shortest."""
    last = names[-1]
    if len(names) == 1:
        wordings = [str(last), last.kind]
    else:
        more = f" +{len(names) - 1}"
        wordings = [_INTO.join(map(str, names))]
        if len(names) > 2:
            wordings.append(_INTO.join((str(names[0]), "…", str(last))))
        wordings += [f"{last}{more}", f"{last.kind}{more}"]
    return list(dict.fromkeys(wordings))


def place_labels(
    boxes: Sequence[Box], area: Rect, measure: Measure, *, thickness: int = 3, scale: float = 1.0
) -> list[Label]:
    """Find a place in ``area`` for every box's label; a box without any free place gets none.

    The innermost boxes choose first: they are the smallest, so they have the fewest places.
    """
    selected = next((box.rect for box in boxes if box.selected), None)
    labels: list[Label] = []
    for index, box in reversed(list(enumerate(boxes))):
        others = [other.rect for other in boxes if other is not box]
        placed = [label.rect for label in labels]
        widest = min(max(box.rect.width, round(_LABEL_WIDTH * scale)), area.width)
        sizes = [(text, *measure(text)) for text in texts(box.names)]
        fitting = [size for size in sizes if size[1] <= widest] or sizes[-1:]
        found: tuple[str, Rect] | None = None
        # The full wording beside the selected object beats a shorter one, and any wording beats
        # covering the selected object.
        for limit in (_MAX_COVERED, 1.0):
            for text, width, height in fitting:
                rect = _best_place(
                    box.rect, width, height, area, placed, others, selected, limit, thickness
                )
                if rect is not None:
                    found = text, rect
                    break
            if found is not None:
                break
        if found is None:
            text, width, height = fitting[-1]
            rect = _nearest_free(box.rect, width, height, area, placed)
            if rect is None:
                continue
            found = text, rect
        labels.append(Label(found[1], found[0], box.color, index))
    labels.reverse()
    return labels


def _same(a: Rect, b: Rect) -> bool:
    return all(
        abs(first - second) <= _SAME_BOUNDS
        for first, second in (
            (a.left, b.left),
            (a.top, b.top),
            (a.right, b.right),
            (a.bottom, b.bottom),
        )
    )


def _overlap(a: Rect, b: Rect) -> int:
    width = min(a.right, b.right) - max(a.left, b.left)
    height = min(a.bottom, b.bottom) - max(a.top, b.top)
    return width * height if width > 0 and height > 0 else 0


def _inside(inner: Rect, outer: Rect) -> bool:
    return (
        inner.left >= outer.left
        and inner.top >= outer.top
        and inner.right <= outer.right
        and inner.bottom <= outer.bottom
    )


def _best_place(
    box: Rect,
    width: int,
    height: int,
    area: Rect,
    placed: Sequence[Rect],
    others: Sequence[Rect],
    selected: Rect | None,
    max_covered: float,
    thickness: int,
) -> Rect | None:
    best: Rect | None = None
    best_cost = 0.0
    for base, rect in sorted(
        _places(box, width, height, area, placed, others, thickness),
        key=lambda place: (place[0], place[1].left, place[1].top),
    ):
        if best is not None and base >= best_cost:
            break  # the places are sorted and every extra only adds to the cost
        if not _inside(rect, area) or any(_overlap(rect.inflate(1), other) for other in placed):
            continue
        cost = base
        if selected is not None:
            covered = _overlap(rect, selected) / (selected.width * selected.height)
            if covered > max_covered:
                continue
            cost += 20 * covered
        cost += 3 * sum(
            1
            for other in others
            if _overlap(rect, other) and not _inside(rect, other.inflate(-thickness))
        )
        if best is None or cost < best_cost:
            best, best_cost = rect, cost
    return best


def _places(
    box: Rect,
    width: int,
    height: int,
    area: Rect,
    placed: Sequence[Rect],
    others: Sequence[Rect],
    thickness: int,
) -> Iterator[tuple[float, Rect]]:
    """Places along the box's edges, with how far each is from the preferred top-left corner.

    A label slides along an edge but does not stick out past its ends, unless it is longer.
    """
    rows = [(0, box.top - height), (6, box.bottom)]
    columns = [(10, box.right), (12, box.left - width)]
    if width <= box.width and height <= box.height:
        rows += [(4, box.top), (8, box.bottom - height)]
        columns += [(14, box.left), (16, box.right - width)]
    for base, top in rows:
        starts = {area.left, area.right - width}
        for other in others:
            starts |= {other.left + thickness, other.right - thickness - width}
        for other in placed:
            if other.top - _LABEL_GAP < top + height and other.bottom + _LABEL_GAP > top:
                starts |= {other.right + _LABEL_GAP, other.left - _LABEL_GAP - width}
        for left in _along(starts, box.left, box.right, width):
            yield base + abs(left - box.left) / 100, Rect(left, top, width, height)
    for base, left in columns:
        starts = {area.top, area.bottom - height}
        for other in others:
            starts |= {other.top + thickness, other.bottom - thickness - height}
        for other in placed:
            if other.left - _LABEL_GAP < left + width and other.right + _LABEL_GAP > left:
                starts |= {other.bottom + _LABEL_GAP, other.top - _LABEL_GAP - height}
        for top in _along(starts, box.top, box.bottom, height):
            yield base + abs(top - box.top) / 100, Rect(left, top, width, height)


def _along(starts: set[int], first: int, last: int, length: int) -> list[int]:
    """The starts that keep ``length`` pixels on an edge, or touching it when it is shorter."""
    ends = {first, last - length}
    if length <= last - first:
        return [start for start in starts | ends if first <= start <= last - length]
    return [start for start in starts | ends if first - length < start < last]


def _nearest_free(
    box: Rect, width: int, height: int, area: Rect, placed: Sequence[Rect]
) -> Rect | None:
    """The free place closest to the box's corner, for a box whose edges are all taken."""
    best: tuple[int, Rect] | None = None
    for top in range(area.top, area.bottom - height + 1, height + _LABEL_GAP):
        lefts = {min(max(box.left, area.left), area.right - width), area.left}
        lefts |= {other.right + _LABEL_GAP for other in placed}
        for left in lefts:
            rect = Rect(left, top, width, height)
            if not _inside(rect, area) or any(_overlap(rect, other) for other in placed):
                continue
            distance = abs(left - box.left) + abs(top - box.top)
            if best is None or distance < best[0]:
                best = distance, rect
    return best[1] if best else None
