"""Find the objects of a window by their text, also the ones the Spy's tree has not loaded.

The inspector searches the objects of its application itself, in a few requests. What it cannot see
is read through UI Automation, one parent at a time and for a few seconds at most.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from wintestkit.errors import InspectorError, UIAError, WtkError
from wintestkit.inspector.models import Locator, ObjectRef, Predicate, Scope
from wintestkit.inspector.paths import PathSegment
from wintestkit.live.nodes import is_sensitive_text

#: The longest text to search for, so that the pattern made of it stays within the agent's limit.
MAX_TEXT = 100
#: How many objects one search returns.
DEFAULT_LIMIT = 50
#: How long a window is read through UI Automation.
WALK_SECONDS = 5.0

_MAX_LEVELS = 64
_MAX_NAME = 40
_AUTOMATION_ID = (PathSegment("uia", "automation_id"),)
_NAME = (PathSegment("property", "Name"),)
_TEXT = (PathSegment("object", "Text"),)
#: What a text is looked for in: names first, as they identify an object best, the type last.
_SEARCHED = (
    _AUTOMATION_ID,
    _NAME,
    _TEXT,
    (PathSegment("uia", "name"),),
    (PathSegment("type", "Name"),),
)
_HOST = "System.Windows.Interop.HwndHost"
#: Its controls are objects of the inspector's own tree.
_WINFORMS_HOST = "System.Windows.Forms.Integration.WindowsFormsHost"


@dataclass(frozen=True)
class Found:
    """A match, and the parents that have a name, from the window down."""

    element: Any
    path: tuple[str, ...]
    #: The id that matched, when an object was found by it: its tree row doesn't show one.
    automation_id: str = ""


@dataclass(frozen=True)
class SearchResult:
    found: tuple[Found, ...]
    #: False when there are more matches, or when the window was not read to its end.
    complete: bool


def text_predicate(path: tuple[PathSegment, ...], text: str) -> Predicate:
    """``text`` anywhere in the value at ``path``, whatever its case."""
    pattern: list[str] = []
    for char in text:
        cases = dict.fromkeys((char, char.lower(), char.upper()))
        if char in r"\.^$|?*+()[]{}":
            pattern.append("\\" + char)
        elif len(cases) == 1:
            pattern.append(char)
        elif char.isascii():
            pattern.append(f"[{''.join(cases)}]")
        else:
            # The agent compares letters outside ASCII exactly, and takes none in a class.
            pattern.append(f"(?:{'|'.join(cases)})")
    return Predicate("regex", path=path, pattern="".join(pattern), flags=())


def search_objects(
    client: Any,
    root: ObjectRef,
    text: str,
    *,
    tree: str,
    limit: int = DEFAULT_LIMIT,
    timeout: float = 5.0,
) -> SearchResult:
    """The objects below ``root``, or ``root`` itself, that ``text`` names or types."""
    deadline = time.monotonic() + timeout
    found: dict[str, ObjectRef] = {}
    by_id: set[str] = set()
    complete = True
    for path in _SEARCHED:
        result = _query(client, root, tree, text_predicate(path, text), limit, deadline)
        if result is None:
            complete = False
            continue
        complete = complete and result.complete
        for ref in result.matches:
            found.setdefault(ref.object_id, ref)
            if path is _AUTOMATION_ID:
                by_id.add(ref.object_id)
    refs = list(found.values())
    paths = _ObjectPaths(client, tree, time.monotonic() + timeout)
    return SearchResult(
        tuple(
            Found(ref, paths.above(ref), paths.automation_id(ref) if ref.object_id in by_id else "")
            for ref in refs[:limit]
        ),
        complete and len(refs) <= limit,
    )


def hosts_of(client: Any, root: ObjectRef, *, tree: str, timeout: float = 5.0) -> list[Found]:
    """The objects below ``root`` that show a window of another technology, such as a browser."""
    predicate = Predicate("assignableTo", full_name=_HOST)
    result = _query(client, root, tree, predicate, DEFAULT_LIMIT, time.monotonic() + timeout)
    if result is None:
        return []
    paths = _ObjectPaths(client, tree, time.monotonic() + timeout)
    return [
        Found(ref, paths.above(ref))
        for ref in result.matches
        if _WINFORMS_HOST not in (ref.type.full_name, *ref.type.base_types)
    ]


def _query(
    client: Any, root: ObjectRef, tree: str, predicate: Predicate, limit: int, deadline: float
) -> Any:
    """One search by the agent, or ``None`` when it could not be made."""
    locator = Locator(Scope("object", root), tree, (predicate,), 256, min(limit, 200), "tree")
    try:
        return client.query_find_all(locator, timeout_ms=2000, deadline=deadline)
    except InspectorError:
        return None


class _ObjectPaths:
    """The named parents of objects; matches of one window share most of theirs."""

    def __init__(self, client: Any, tree: str, deadline: float) -> None:
        self.client = client
        self.extra = {"tree": "objects"} if tree == "objects" else {}
        self.deadline = deadline
        self.parents: dict[str, ObjectRef | None] = {}
        self.labels: dict[str, str] = {}

    def above(self, ref: ObjectRef) -> tuple[str, ...]:
        labels: list[str] = []
        seen = {ref.object_id}
        current: ObjectRef | None = ref
        for _ in range(_MAX_LEVELS):
            current = self._parent(current)
            if current is None or current.object_id in seen:
                break
            seen.add(current.object_id)
            if label := self._label(current):
                labels.append(label)
        return tuple(reversed(labels))

    def automation_id(self, ref: ObjectRef) -> str:
        if time.monotonic() < self.deadline:
            with contextlib.suppress(InspectorError):
                values, _ = self.client.read(
                    ref.object_id, ref.generation, [_AUTOMATION_ID], deadline=self.deadline
                )
                return _text_of(values[0].value)
        return ""

    def _parent(self, ref: ObjectRef) -> ObjectRef | None:
        if ref.object_id not in self.parents:
            parent = None
            if time.monotonic() < self.deadline:
                with contextlib.suppress(InspectorError):
                    parent = self.client.parent(
                        ref.object_id, ref.generation, deadline=self.deadline, **self.extra
                    )
            self.parents[ref.object_id] = parent
        return self.parents[ref.object_id]

    def _label(self, ref: ObjectRef) -> str:
        if ref.object_id not in self.labels:
            name = text = ""
            if time.monotonic() < self.deadline:
                with contextlib.suppress(InspectorError):
                    values, _ = self.client.read(
                        ref.object_id, ref.generation, [_NAME, _TEXT], deadline=self.deadline
                    )
                    name, text = (_text_of(item.value) for item in values)
            self.labels[ref.object_id] = _label(ref.type.name, name, text)
        return self.labels[ref.object_id]


def _text_of(value: Any) -> str:
    return value.scalar if value.status == "ok" and isinstance(value.scalar, str) else ""


def _label(kind: str, name: str, text: str) -> str:
    """How a parent is called: by its text, else its name; empty without either."""
    if is_sensitive_text(kind, name):
        text = ""
    text = " ".join(text.split())
    if text:
        return f'{kind} "{text if len(text) <= _MAX_NAME else text[: _MAX_NAME - 1] + "…"}"'
    return f"{kind} {name}" if name else ""


def walk_elements(
    roots: Sequence[Found],
    text: str,
    *,
    limit: int = DEFAULT_LIMIT,
    seconds: float = WALK_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> SearchResult:
    """The UI Automation elements below ``roots`` that ``text`` names or types, in tree order."""
    from wintestkit.uia.constants import TreeScope

    deadline = clock() + seconds
    needle = text.casefold()
    # A match is noted when its parent is read, so its place in the tree is kept with it.
    found: list[tuple[tuple[int, ...], Found]] = []
    waiting: list[tuple[tuple[int, ...], Found]] = [
        ((index,), root) for index, root in enumerate(roots)
    ]
    waiting.reverse()  # the next one to read is last
    complete = True
    while waiting:
        if clock() >= deadline:
            complete = False
            break
        place, parent = waiting.pop()
        try:
            children = parent.element.find_all(TreeScope.Children, cached=True)
        except (UIAError, WtkError):
            complete = False  # it closed meanwhile, or does not answer
            continue
        below: list[tuple[tuple[int, ...], Found]] = []
        for index, child in enumerate(children):
            info = child.info()
            values = (info.automation_id, info.name, info.control_type, info.class_name)
            if any(needle in value.casefold() for value in values if value):
                found.append(((*place, index), Found(child, parent.path)))
            label = _label(info.control_type, info.automation_id, info.name)
            path = (*parent.path, label) if label else parent.path
            below.append(((*place, index), Found(child, path)))
        if len(found) > limit:
            complete = False
            break
        waiting.extend(reversed(below))
    found.sort(key=lambda item: item[0])
    return SearchResult(tuple(item for _, item in found[:limit]), complete)
