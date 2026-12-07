"""Resolution-facing element interface and the inspector-backed implementation."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Protocol

from wintestkit.backends.mapping import map_runtime_ids, map_state_at_point
from wintestkit.engine.managed import in_query_budget, operation_deadline
from wintestkit.errors import (
    InspectorDeadlineError,
    InspectorError,
    InspectorReadError,
    NoUiaPeerError,
)
from wintestkit.inspector.client import InspectorClient
from wintestkit.inspector.handouts import owner_of
from wintestkit.inspector.models import ElementState, ObjectRef
from wintestkit.inspector.paths import ManagedPath, PathSegment
from wintestkit.uia.constants import CONTROL_TYPES
from wintestkit.uia.element import ElementInfo, Rect, UIAElement


class TargetElement(Protocol):
    @property
    def automation_id(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def control_type(self) -> str: ...
    @property
    def control_type_id(self) -> int: ...
    @property
    def class_name(self) -> str: ...
    @property
    def framework_id(self) -> str: ...
    @property
    def process_id(self) -> int: ...
    @property
    def native_window_handle(self) -> int: ...
    @property
    def rect(self) -> Rect | None: ...
    @property
    def is_enabled(self) -> bool: ...
    @property
    def is_offscreen(self) -> bool: ...
    @property
    def has_keyboard_focus(self) -> bool: ...
    @property
    def runtime_id(self) -> str: ...
    def info(self, with_patterns: bool = False) -> ElementInfo: ...
    def parent(self) -> TargetElement | None: ...
    def children(self) -> list[UIAElement]: ...
    def same_as(self, other: UIAElement) -> bool: ...
    def is_alive(self) -> bool: ...
    def as_live(self) -> TargetElement: ...
    def get_property(self, name: str) -> Any: ...


def check_uia_protocol(element: UIAElement) -> TargetElement:
    return element


class WpfElement:
    """Inspector snapshot of one object handle.

    The agent counts every hand-out of an object ID and ends the object's lease only when all of
    them are given back. Each ``ObjectRef`` the client parsed owns the hand-out it arrived with
    (see ``inspector.handouts``), so wrappers that share a reference keep it alive together and
    it is released, by count, when the last of them dies. Releasing prevents the agent's weak
    entries accumulating across test runs; it can never end a lease that a later response
    handed out again, however the release and that response interleave.
    """

    def __init__(self, client: InspectorClient, ref: ObjectRef, process_id: int) -> None:
        self.client, self.ref, self._process_id = client, ref, process_id
        self._identity: dict[str, str] | None = None
        self._state: ElementState | None = None
        self._uia: UIAElement | None = None

    def release(self) -> None:
        """Queue this reference's hand-out for release now, instead of when it is collected."""
        owner = owner_of(self.ref)
        if owner is not None:
            owner()

    def forget_release(self) -> None:
        """Leave this reference's hand-out unreleased (the caller releases it itself)."""
        owner = owner_of(self.ref)
        if owner is not None:
            owner.detach()

    def _get_identity(self) -> dict[str, str]:
        if self._identity is None:
            names = ("automation_id", "name", "class_name", "control_type")
            paths = [(PathSegment("uia", name),) for name in names]
            values, _ = self.client.read(
                self.ref.object_id, self.ref.generation, paths, deadline=operation_deadline(2)
            )
            identity: dict[str, str] = {}
            for name, item in zip(names, values, strict=True):
                value = item.value
                if value.status == "unavailable":
                    identity[name] = ""
                elif value.status == "ok" and isinstance(value.scalar, str):
                    identity[name] = value.scalar
                else:
                    raise InspectorReadError(
                        (
                            f"Couldn't read the element's {name.replace('_', ' ')}. Select it "
                            f"again.\nDetails: UIA identity {name}: {value.status}."
                        ),
                        code="readFailed",
                        title=f"Can't read the element's {name.replace('_', ' ')}.",
                    )
            self._identity = identity
        return self._identity

    def _read_state(self) -> ElementState:
        started = time.monotonic()
        deadline = operation_deadline(2)
        try:
            return self.client.state_get(self.ref, timeout_ms=2000, deadline=deadline)
        except InspectorDeadlineError as error:
            # A clipped read can retry while the enclosing wait still has time.
            if in_query_budget() and deadline < started + 2 and error.code == "timeout":
                error.details.setdefault("reason", "queryBudget")
            raise

    def _get_state(self) -> ElementState:
        if self._state is None or (self.ref.is_winforms and not self._state.window_handle):
            self._state = self._read_state()
        return self._state

    def state(self) -> ElementState:
        return self._get_state()

    @property
    def automation_id(self) -> str:
        return self._get_identity()["automation_id"]

    @property
    def name(self) -> str:
        return self._get_identity()["name"]

    @property
    def class_name(self) -> str:
        return self._get_identity()["class_name"]

    @property
    def control_type(self) -> str:
        return self._get_identity()["control_type"]

    @property
    def control_type_id(self) -> int:
        return CONTROL_TYPES.get(self.control_type, 0)

    @property
    def framework_id(self) -> str:
        return "WinForms" if self.ref.is_winforms else "WPF"

    @property
    def process_id(self) -> int:
        return self._process_id

    @property
    def rect(self) -> Rect | None:
        bounds = self._get_state().bounds
        if bounds is None:
            return None
        left, top = round(bounds.x), round(bounds.y)
        rect = Rect(
            left, top, round(bounds.x + bounds.width) - left, round(bounds.y + bounds.height) - top
        )
        return None if rect.is_empty() else rect

    @property
    def visible_rect(self) -> Rect | None:
        bounds = self._get_state().visible_bounds
        if bounds is None:
            return None
        left, top = round(bounds.x), round(bounds.y)
        rect = Rect(
            left, top, round(bounds.x + bounds.width) - left, round(bounds.y + bounds.height) - top
        )
        return None if rect.is_empty() else rect

    @property
    def is_enabled(self) -> bool:
        return self._get_state().enabled

    @property
    def is_offscreen(self) -> bool:
        return self._get_state().offscreen

    @property
    def has_keyboard_focus(self) -> bool:
        return self._get_state().focused

    @property
    def runtime_id(self) -> str:
        rid = self._get_state().uia_runtime_id
        return (
            ".".join(map(str, rid))
            if rid
            else f"wpf:{self.ref.session_id}:{self.ref.object_id}:{self.ref.generation}"
        )

    @property
    def managed_window_handle(self) -> int:
        """The HWND reported by the managed state, including hosted child windows."""
        return int(self._get_state().window_handle or 0)

    @property
    def native_window_handle(self) -> int:
        """Only the HWND's UIA root owns the HWND, not its descendants."""
        from wintestkit.uia.element import from_handle

        state = self._get_state()
        if not state.window_handle or not state.uia_runtime_id:
            return 0
        return (
            state.window_handle
            if from_handle(state.window_handle).runtime_id == self.runtime_id
            else 0
        )

    def as_live(self) -> WpfElement:
        return WpfElement(self.client, self.ref, self.process_id)

    def is_alive(self) -> bool:
        try:
            self._read_state()
        except InspectorError as error:
            if error.code in ("objectStale", "mappingFailed"):
                return False
            raise
        return True

    def same_as(self, other: UIAElement | WpfElement) -> bool:
        if isinstance(other, WpfElement):
            return (self.ref.session_id, self.ref.object_id, self.ref.generation) == (
                other.ref.session_id,
                other.ref.object_id,
                other.ref.generation,
            )
        state = self._get_state()
        if state.uia_runtime_id and self.runtime_id == other.runtime_id:
            return True
        # A WPF window's peer can use a different runtime ID from the HWND
        # provider. Ask the agent for the exact object behind that HWND.
        if state.window_handle and other.native_window_handle == state.window_handle:
            from wintestkit.runtime import managed_element_identity

            rid, hwnd = managed_element_identity(other)
            mapping = self.client.resolve(rid, hwnd, deadline=operation_deadline(2))
            return mapping.status == "exact" and mapping.object_ref == self.ref
        return False

    @property
    def cached_uia(self) -> UIAElement | None:
        """The UIA peer found by an earlier mapping, which may have gone stale since."""
        return self._uia

    @cached_uia.setter
    def cached_uia(self, peer: UIAElement | None) -> None:
        self._uia = peer

    def as_uia(self) -> UIAElement:
        """Map the agent handle to its UIA peer for UIA-only operations."""
        state = self._get_state()
        if state.window_handle and state.uia_runtime_id:
            if self._uia is not None:
                try:
                    if self._uia.is_alive() and self._uia.runtime_id == self.runtime_id:
                        return self._uia
                except Exception:
                    pass
                self._uia = None
            result = map_state_at_point(state)
            if result is not None:
                self._uia = result
                return result
            key = (state.window_handle, state.uia_runtime_id)
            result = map_runtime_ids({state.window_handle: [state.uia_runtime_id]}).get(key)
            if result is not None:
                self._uia = result
                return result
        raise NoUiaPeerError(
            f"Couldn't perform this action on the element. Check that it "
            f"supports the action.\nDetails: {self.info().short()} has no UI "
            f"Automation peer."
        )

    @property
    def raw(self) -> Any:
        """Expose the UIA peer for UIAElement.same_as without changing UIAElement."""
        return self.as_uia().raw

    def parent(self) -> WpfElement | None:
        ref = self.client.parent(
            self.ref.object_id, self.ref.generation, deadline=operation_deadline(2)
        )
        return WpfElement(self.client, ref, self.process_id) if ref else None

    def children(self) -> list[UIAElement]:
        """Delegate tree navigation to the UIA peer until the router slice."""
        return self.as_uia().children()

    def get_property(self, name: str) -> Any:
        """Delegate arbitrary UIA property reads to the peer."""
        return self.as_uia().get_property(name)

    def info(self, with_patterns: bool = False) -> ElementInfo:
        """Use agent identity and geometry; delegate pattern enumeration to UIA."""
        return ElementInfo(
            self.automation_id,
            self.name,
            self.control_type,
            self.class_name,
            self.framework_id,
            self.process_id,
            self.rect,
            self.is_enabled,
            self.is_offscreen,
            self.has_keyboard_focus,
            self.runtime_id,
            tuple(self.as_uia().supported_patterns()) if with_patterns else None,
            managed_values=(
                ("type:Name", self.ref.type.name),
                ("type:FullName", self.ref.type.full_name),
            ),
        )

    @staticmethod
    def diagnostic_info(
        candidates: Sequence[tuple[WpfElement, ElementInfo]],
    ) -> list[ElementInfo]:
        """Read candidate ranking values in bounded batches under one deadline."""
        result = [info for _, info in candidates]
        groups: dict[InspectorClient, list[tuple[int, WpfElement]]] = {}
        for index, (element, _) in enumerate(candidates):
            state = element._state
            if state is not None and state.uia_runtime_id:
                groups.setdefault(element.client, []).append((index, element))
        paths = [
            ManagedPath("clr:Name", (PathSegment("property", "Name"),)),
            ManagedPath("wpf:Text", (PathSegment("object", "Text"),)),
            ManagedPath("wpf:NameText", (PathSegment("object", "NameText"),)),
        ]
        deadline = operation_deadline(1)
        for client, group in groups.items():
            for start in range(0, len(group), 32):
                if time.monotonic() >= deadline:
                    return result
                chunk = group[start : start + 32]
                try:
                    requests = [
                        (state.uia_runtime_id, state.window_handle)
                        for _, element in chunk
                        if (state := element._state) is not None and state.uia_runtime_id
                    ]
                    batch = client.read_batch(requests, paths, deadline=deadline)
                    for (index, element), candidate in zip(chunk, batch, strict=True):
                        ref = candidate.mapping.object_ref
                        if (
                            candidate.mapping.status != "exact"
                            or ref is None
                            or ref.object_id != element.ref.object_id
                            or ref.generation != element.ref.generation
                        ):
                            continue
                        managed = list(result[index].managed_values)
                        for key, item in zip(
                            ("clr:Name", "wpf:Text", "wpf:NameText"),
                            candidate.values,
                            strict=True,
                        ):
                            if item.value.status == "ok" and isinstance(item.value.scalar, str):
                                managed.append((key, item.value.scalar))
                        result[index] = replace(result[index], managed_values=tuple(managed))
                except Exception:
                    # A failed diagnostic read must not mask the lookup error.
                    continue
        return result


def uia_of(element: TargetElement) -> UIAElement:
    from typing import cast

    return element.as_uia() if isinstance(element, WpfElement) else cast(UIAElement, element)
