# pyright: basic
"""Functional wrappers around UI Automation control patterns.

Every function takes a ``UIAElement`` and raises ``ActionError`` when the element does not
support the required pattern. COM failures surface as ``UIAError``.
"""

from __future__ import annotations

import contextlib
from typing import Any, NamedTuple

import comtypes
import comtypes.automation

from wintestkit import runtime
from wintestkit.backends.element import TargetElement, WpfElement, uia_of
from wintestkit.effects import effect
from wintestkit.errors import ActionError
from wintestkit.uia import com
from wintestkit.uia.constants import PATTERN_IDS, PROPERTY_IDS, ExpandCollapseState, ToggleState
from wintestkit.uia.element import UIAElement, array_to_list

_SCROLL_AMOUNTS = {
    "none": "ScrollAmount_NoAmount",
    "small_inc": "ScrollAmount_SmallIncrement",
    "small_dec": "ScrollAmount_SmallDecrement",
    "large_inc": "ScrollAmount_LargeIncrement",
    "large_dec": "ScrollAmount_LargeDecrement",
}
_WINDOW_STATES = {
    "normal": "WindowVisualState_Normal",
    "maximized": "WindowVisualState_Maximized",
    "minimized": "WindowVisualState_Minimized",
}


def _describe(el: UIAElement) -> str:
    __tracebackhide__ = True
    try:
        return el.info().short()
    except Exception:
        return repr(el)


def _raw_pattern(el: UIAElement, name: str) -> Any:
    __tracebackhide__ = True
    try:
        pattern = el.raw.GetCurrentPattern(PATTERN_IDS[name])
    except comtypes.COMError:
        return None
    return pattern or None


def _pattern(el: UIAElement, name: str) -> Any:
    __tracebackhide__ = True
    pattern = _raw_pattern(el, name)
    if pattern is None:
        raise ActionError(
            f"Couldn't perform this action on {_describe(el)}. "
            f"Check that it supports the action.\nDetails: {name} pattern is unavailable."
        )
    interface = getattr(com.uia_module(), f"IUIAutomation{name}Pattern")
    return pattern.QueryInterface(interface)


def _record(el: UIAElement, kind: str) -> None:
    """Record a pattern call for the replay, with the element's rectangle when it has one."""
    __tracebackhide__ = True
    if not runtime.in_step():
        return
    with contextlib.suppress(Exception):
        rect = el.rect
        if el.is_offscreen:
            # A pattern can act on an element that isn't on screen; don't point at where it'd be.
            runtime.note_target(0, 0, 0, 0, hidden=True)
        elif rect is not None:
            runtime.note_target(rect.left, rect.top, rect.width, rect.height)
    runtime.record_interaction(kind)


def has_pattern(el: TargetElement, name: str) -> bool:
    __tracebackhide__ = True
    if name not in PATTERN_IDS:
        raise ValueError(
            f"This action is not supported. Check the "
            f"requested action.\nDetails: unknown UI Automation pattern {name!r}."
        )
    if isinstance(el, WpfElement) and name in {
        "Invoke",
        "Toggle",
        "SelectionItem",
        "Selection",
        "ExpandCollapse",
        "Value",
        "RangeValue",
        "Scroll",
        "ScrollItem",
        "Text",
        "Grid",
    }:
        from wintestkit.engine.actions import _wpf_patterns

        return name in _wpf_patterns(el)
    el = uia_of(el)
    return _raw_pattern(el, name) is not None


# -- Invoke / Value / Toggle ----------------------------------------------------------------------


@effect
def invoke(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Invoke")
    _record(el, "invoke")
    with com.wrap_com_errors:
        pattern.Invoke()


def get_value(el: TargetElement) -> str:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Value")
    with com.wrap_com_errors:
        return pattern.CurrentValue or ""


@effect
def set_value(el: TargetElement, value: str) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Value")
    _record(el, "setValue")
    with com.wrap_com_errors:
        pattern.SetValue(value)


def is_read_only(el: TargetElement) -> bool:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Value")
    with com.wrap_com_errors:
        return bool(pattern.CurrentIsReadOnly)


@effect
def toggle(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Toggle")
    _record(el, "toggle")
    with com.wrap_com_errors:
        pattern.Toggle()


def toggle_state(el: TargetElement) -> ToggleState:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        from wintestkit.engine.actions import _wpf_read

        return ToggleState[str(_wpf_read(el, "toggle_state", "Toggle"))]
    el = uia_of(el)
    pattern = _pattern(el, "Toggle")
    with com.wrap_com_errors:
        return ToggleState(int(pattern.CurrentToggleState))


# -- RangeValue -----------------------------------------------------------------------------------


class RangeInfo(NamedTuple):
    value: float
    minimum: float
    maximum: float
    small_change: float
    large_change: float
    read_only: bool


def range_info(el: TargetElement) -> RangeInfo:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "RangeValue")
    with com.wrap_com_errors:
        return RangeInfo(
            float(pattern.CurrentValue),
            float(pattern.CurrentMinimum),
            float(pattern.CurrentMaximum),
            float(pattern.CurrentSmallChange),
            float(pattern.CurrentLargeChange),
            bool(pattern.CurrentIsReadOnly),
        )


@effect
def set_range_value(el: TargetElement, value: float) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "RangeValue")
    _record(el, "setValue")
    with com.wrap_com_errors:
        pattern.SetValue(float(value))


# -- Selection ------------------------------------------------------------------------------------


@effect
def select_item(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "SelectionItem")
    _record(el, "select")
    with com.wrap_com_errors:
        pattern.Select()


@effect
def add_to_selection(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "SelectionItem")
    _record(el, "addToSelection")
    with com.wrap_com_errors:
        pattern.AddToSelection()


@effect
def remove_from_selection(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "SelectionItem")
    _record(el, "removeFromSelection")
    with com.wrap_com_errors:
        pattern.RemoveFromSelection()


def can_select_multiple(el: TargetElement) -> bool:
    """Whether the container's Selection pattern allows more than one selected item."""
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Selection")
    with com.wrap_com_errors:
        return bool(pattern.CurrentCanSelectMultiple)


def is_selected(el: TargetElement) -> bool:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        from wintestkit.engine.actions import _wpf_read

        return bool(_wpf_read(el, "is_selected", "SelectionItem"))
    el = uia_of(el)
    pattern = _pattern(el, "SelectionItem")
    with com.wrap_com_errors:
        return bool(pattern.CurrentIsSelected)


def selection(el: TargetElement) -> list[UIAElement]:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Selection")
    with com.wrap_com_errors:
        return array_to_list(pattern.GetCurrentSelection())


# -- ExpandCollapse -------------------------------------------------------------------------------


@effect
def expand(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "ExpandCollapse")
    _record(el, "expand")
    with com.wrap_com_errors:
        pattern.Expand()


@effect
def collapse(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "ExpandCollapse")
    _record(el, "collapse")
    with com.wrap_com_errors:
        pattern.Collapse()


def expand_state(el: TargetElement) -> ExpandCollapseState:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "ExpandCollapse")
    with com.wrap_com_errors:
        return ExpandCollapseState(int(pattern.CurrentExpandCollapseState))


# -- Scrolling and virtualization -----------------------------------------------------------------


@effect
def scroll_into_view(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "ScrollItem")
    with com.wrap_com_errors:
        pattern.ScrollIntoView()


@effect
def scroll(el: TargetElement, horizontal: str = "none", vertical: str = "none") -> None:
    """Scroll by ``none|small_inc|small_dec|large_inc|large_dec`` in each direction."""
    __tracebackhide__ = True
    el = uia_of(el)
    for amount in (horizontal, vertical):
        if amount not in _SCROLL_AMOUNTS:
            raise ValueError(
                f"The scroll amount is not recognized. Choose "
                f"a supported amount.\nDetails: {amount!r}; use {sorted(_SCROLL_AMOUNTS)}."
            )
    module = com.uia_module()
    pattern = _pattern(el, "Scroll")
    _record(el, "scroll")
    with com.wrap_com_errors:
        pattern.Scroll(
            getattr(module, _SCROLL_AMOUNTS[horizontal]),
            getattr(module, _SCROLL_AMOUNTS[vertical]),
        )


def scroll_percent(el: TargetElement) -> tuple[float, float]:
    """``(horizontal, vertical)`` scroll position in percent; -1 where not scrollable."""
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Scroll")
    with com.wrap_com_errors:
        return (
            float(pattern.CurrentHorizontalScrollPercent),
            float(pattern.CurrentVerticalScrollPercent),
        )


def scroll_axes(el: TargetElement) -> tuple[tuple[float, float], tuple[float, float]]:
    """``(position, part shown)`` in percent, horizontally and vertically; position -1: fixed."""
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Scroll")
    with com.wrap_com_errors:
        return (
            (
                float(pattern.CurrentHorizontalScrollPercent),
                float(pattern.CurrentHorizontalViewSize),
            ),
            (float(pattern.CurrentVerticalScrollPercent), float(pattern.CurrentVerticalViewSize)),
        )


@effect
def set_scroll_percent(el: TargetElement, h: float, v: float) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Scroll")
    with com.wrap_com_errors:
        pattern.SetScrollPercent(h, v)


@effect
def realize(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "VirtualizedItem")
    with com.wrap_com_errors:
        pattern.Realize()


def find_item_by_property(
    container: TargetElement, start: TargetElement | None, prop: str | None, value: Any
) -> UIAElement | None:
    """Ask an ItemContainer for the next item (after ``start``) whose ``prop`` equals ``value``.

    With ``prop=None`` it returns the item following ``start`` (the first one for ``start=None``).
    """
    __tracebackhide__ = True
    container = uia_of(container)
    start = uia_of(start) if start is not None else None
    pattern = _pattern(container, "ItemContainer")
    property_id = PROPERTY_IDS[prop] if prop is not None else 0
    with com.wrap_com_errors:
        found = pattern.FindItemByProperty(
            start.raw if start is not None else None,
            property_id,
            value if prop is not None else comtypes.automation.VARIANT(),
        )
    return UIAElement(found) if found else None


# -- Grid and Table -------------------------------------------------------------------------------


def grid_size(el: TargetElement) -> tuple[int, int]:
    """``(row count, column count)``."""
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Grid")
    with com.wrap_com_errors:
        return (int(pattern.CurrentRowCount), int(pattern.CurrentColumnCount))


def grid_item(el: TargetElement, row: int, col: int) -> UIAElement | None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Grid")
    with com.wrap_com_errors:
        found = pattern.GetItem(row, col)
        return UIAElement(found) if found else None


def column_headers(el: TargetElement) -> list[UIAElement]:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Table")
    with com.wrap_com_errors:
        return array_to_list(pattern.GetCurrentColumnHeaders())


# -- Text -----------------------------------------------------------------------------------------


def document_text(el: TargetElement) -> str:
    """The full text of an element supporting the Text pattern."""
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Text")
    with com.wrap_com_errors:
        return pattern.DocumentRange.GetText(-1) or ""


# -- Window and legacy ----------------------------------------------------------------------------


@effect
def window_close(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Window")
    with com.wrap_com_errors:
        pattern.Close()


@effect
def window_set_state(el: TargetElement, state: str) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    if state not in _WINDOW_STATES:
        raise ValueError(
            f"The window state is not recognized. Choose a "
            f"supported state.\nDetails: {state!r}; use {sorted(_WINDOW_STATES)}."
        )
    pattern = _pattern(el, "Window")
    with com.wrap_com_errors:
        pattern.SetWindowVisualState(getattr(com.uia_module(), _WINDOW_STATES[state]))


def window_visual_state(el: TargetElement) -> str:
    """``"normal"``, ``"maximized"`` or ``"minimized"``."""
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Window")
    with com.wrap_com_errors:
        current = int(pattern.CurrentWindowVisualState)
    module = com.uia_module()
    for name, constant in _WINDOW_STATES.items():
        if int(getattr(module, constant)) == current:
            return name
    return "normal"


def transform_can(el: TargetElement, what: str) -> bool:
    """Whether the Transform pattern is supported and allows ``"move"`` or ``"resize"``."""
    __tracebackhide__ = True
    el = uia_of(el)
    if _raw_pattern(el, "Transform") is None:
        return False
    pattern = _pattern(el, "Transform")
    with com.wrap_com_errors:
        return bool(pattern.CurrentCanMove if what == "move" else pattern.CurrentCanResize)


@effect
def transform_move(el: TargetElement, x: int, y: int) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Transform")
    with com.wrap_com_errors:
        pattern.Move(float(x), float(y))


@effect
def transform_resize(el: TargetElement, width: int, height: int) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Transform")
    with com.wrap_com_errors:
        pattern.Resize(float(width), float(height))


def window_is_modal(el: TargetElement) -> bool:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "Window")
    with com.wrap_com_errors:
        return bool(pattern.CurrentIsModal)


@effect
def legacy_default_action(el: TargetElement) -> None:
    __tracebackhide__ = True
    el = uia_of(el)
    pattern = _pattern(el, "LegacyIAccessible")
    with com.wrap_com_errors:
        pattern.DoDefaultAction()
