"""Fake UI Automation tree and application for resolver / diagnostics unit tests."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from wintestkit.uia.constants import TreeScope
from wintestkit.uia.element import ElementInfo, Rect, ScrollContainer

_COUNTER = [0]
DEFAULT_RECT = Rect(0, 0, 10, 10)


class FakeElement:
    """Duck-typed stand-in for ``UIAElement`` backed by an in-memory tree."""

    def __init__(
        self,
        control_type: str,
        name: str = "",
        automation_id: str = "",
        class_name: str = "",
        children: list[FakeElement] | None = None,
        rect: Rect | None = DEFAULT_RECT,
        properties: dict[str, Any] | None = None,
        patterns: tuple[str, ...] | None = None,
    ) -> None:
        _COUNTER[0] += 1
        self.control_type = control_type
        self.properties = properties or {}
        #: What ``info(with_patterns=True)`` reports as supported patterns (``None``: unknown).
        self.pattern_names = patterns
        self.name = name
        self.automation_id = automation_id
        self.class_name = class_name
        self.framework_id = "WPF"
        self.process_id = 1
        self.rect = rect
        self.is_enabled = True
        self.is_offscreen = False
        self.has_keyboard_focus = False
        self.runtime_id = f"1.{_COUNTER[0]}"
        self.native_window_handle = _COUNTER[0]
        self._parent: FakeElement | None = None
        self.children_list: list[FakeElement] = []
        for child in children or []:
            self.add(child)

    def add(self, child: FakeElement) -> FakeElement:
        child._parent = self
        self.children_list.append(child)
        return child

    # -- UIAElement surface -----------------------------------------------------------------

    def as_live(self) -> FakeElement:
        return self

    def get_property(self, name: str) -> Any:
        from wintestkit.uia.com import _CONDITION_PROPS
        from wintestkit.uia.constants import CONTROL_TYPES

        if name in self.properties:
            return self.properties[name]
        if name == "ControlType":
            return CONTROL_TYPES[self.control_type]
        attribute = next((key for key, value in _CONDITION_PROPS.items() if value == name), name)
        return getattr(self, attribute, "")

    def info(self, with_patterns: bool = False) -> ElementInfo:
        return ElementInfo(
            automation_id=self.automation_id,
            name=self.name,
            control_type=self.control_type,
            class_name=self.class_name,
            framework_id=self.framework_id,
            process_id=self.process_id,
            rect=self.rect,
            is_enabled=self.is_enabled,
            is_offscreen=self.is_offscreen,
            has_keyboard_focus=self.has_keyboard_focus,
            runtime_id=self.runtime_id,
            patterns=self.pattern_names if with_patterns else None,
        )

    def parent(self) -> FakeElement | None:
        return self._parent

    def scroll_containers(self) -> tuple[list[ScrollContainer], int]:
        found: list[ScrollContainer] = []
        node = self._parent
        window = self.native_window_handle
        while node is not None:
            window = node.native_window_handle
            if "Scroll" in (node.pattern_names or ()) and node.rect is not None:
                bars = node.properties
                across, down = bars.get("across", False), bars.get("down", False)
                found.append(ScrollContainer(node, node.rect, across, down))  # type: ignore[arg-type]
            node = node._parent
        return found, window

    def children(self) -> list[FakeElement]:
        return list(self.children_list)

    def iter_children(self) -> Iterator[FakeElement]:
        yield from self.children_list

    def same_as(self, other: Any) -> bool:
        return self is other

    def is_alive(self) -> bool:
        return True

    def find_all(
        self, scope: TreeScope, condition: Any | None = None, cached: bool = False
    ) -> list[FakeElement]:
        """``condition`` is the property dict produced by the patched condition factory."""
        if scope == TreeScope.Children:
            candidates = list(self.children_list)
        else:
            candidates = list(self._descendants())
        return [e for e in candidates if _matches(e, condition or {})]

    def _descendants(self) -> list[FakeElement]:
        found: list[FakeElement] = []
        for child in self.children_list:
            found.append(child)
            found.extend(child._descendants())
        return found

    def __repr__(self) -> str:
        return f"<Fake {self.control_type} {self.name!r}>"


_CONDITION_ATTRS = {
    "control_type": "control_type",
    "automation_id": "automation_id",
    "name": "name",
    "class_name": "class_name",
}


def _matches(element: FakeElement, props: dict[str, Any]) -> bool:
    for key, value in props.items():
        from wintestkit.uia.com import _CONDITION_PROPS

        actual = (
            getattr(element, _CONDITION_ATTRS[key])
            if key in _CONDITION_ATTRS
            else element.get_property(_CONDITION_PROPS.get(key, key))
        )
        if key == "control_type":
            from wintestkit.uia.constants import CONTROL_TYPES

            if CONTROL_TYPES[actual] != value:
                return False
        elif actual != value:
            return False
    return True


class FakeApp:
    """Stand-in for ``App`` exposing the surface used by the resolver."""

    def __init__(
        self,
        windows: list[FakeElement],
        process_name: str = "DemoApp.exe",
        companions: dict[str, list[int]] | None = None,
    ) -> None:
        self.windows = windows
        self.process_name = process_name
        self.launched = True
        #: Each companion exe name with its process ids, as App.companion_processes reports them.
        self.companion_map = dict(companions or {})
        self.companions = tuple(self.companion_map)
        #: Companions that ran before the launch, as App.earlier_companion_processes reports them.
        self.earlier_companion_map: dict[str, list[int]] = {}

    @property
    def pids(self) -> list[int]:
        return [1]

    def companion_processes(self) -> dict[str, list[int]]:
        return {name: list(pids) for name, pids in self.companion_map.items()}

    def earlier_companion_processes(self) -> dict[str, list[int]]:
        return {name: list(pids) for name, pids in self.earlier_companion_map.items()}

    @property
    def companion_pids(self) -> list[int]:
        return sorted(pid for pids in self.companion_map.values() for pid in pids)

    def is_running(self) -> bool:
        return True

    def not_responding(self, could_be: Any = None) -> None:
        """Every window of the fake answers."""

    def closed(self, looked_for: Any = None) -> None:
        """The fake never ends."""

    def matches_process(self, name: str) -> bool:
        from wintestkit.app import _same_exe

        return _same_exe(self.process_name, name)

    def top_level_windows(self) -> list[FakeElement]:
        return list(self.windows)

    def main_window(self, timeout: float = 0.0) -> FakeElement:
        for window in self.windows:
            if window.control_type == "Window":
                return window
        raise AssertionError("no main window in fake app")


def stabilize(window: FakeElement, handle: int = 100) -> FakeElement:
    """Give a tree runtime ids and a window handle that depend only on its shape.

    Two builds of the same tree then look like the same application to a reference made from
    one of them (fresh objects, same identities).
    """
    counter = [0]

    def visit(element: FakeElement) -> None:
        counter[0] += 1
        element.runtime_id = f"42.{handle}.{counter[0]}"
        element.native_window_handle = 0
        for child in element.children_list:
            visit(child)

    visit(window)
    window.native_window_handle = handle
    return window
