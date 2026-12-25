"""Actions on already-resolved elements.

The model layer re-resolves the locator and waits for the element before calling these, so every
function here assumes ``el`` is current. Each prefers a UI Automation pattern and falls back to
synthetic mouse and keyboard input.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import re
import time
from collections import Counter
from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from wintestkit import runtime
from wintestkit.backends.element import TargetElement, WpfElement, uia_of
from wintestkit.config import INPUT_MODES
from wintestkit.engine import waits
from wintestkit.engine.diagnose import Candidate, Diagnostic, quote
from wintestkit.engine.locator import Locator
from wintestkit.engine.managed import in_query_budget, operation_deadline
from wintestkit.engine.query import query_all
from wintestkit.engine.wpf_resolve import to_managed, wpf_capable
from wintestkit.errors import (
    ActionError,
    ElementNotFoundError,
    InspectorDeadlineError,
    InspectorError,
    NoUiaPeerError,
    UIAError,
    WtkError,
)
from wintestkit.inspector.client import FocusResult
from wintestkit.inspector.models import ElementState, ItemMatch
from wintestkit.inspector.paths import PathSegment
from wintestkit.uia import element, input, patterns, win32
from wintestkit.uia.constants import ExpandCollapseState, ToggleState
from wintestkit.uia.element import Rect, UIAElement

log = logging.getLogger("wintestkit.actions")

InputMode = Literal["pattern", "mouse"]
MouseButton = input.MouseButton

_ITEM_TYPES = ("ListItem", "DataItem", "TreeItem", "TabItem")
_STABLE_TIMEOUT = 1.0
_HEADER_X = 40
MAX_LISTED_ITEMS = 5


def _short(el: TargetElement) -> str:
    __tracebackhide__ = True
    try:
        return el.info().short()
    except (UIAError, AttributeError, KeyError):
        return repr(el)


def _translate_wpf_error(exc: InspectorError, verb: str = "the request") -> None:
    __tracebackhide__ = True
    if exc.code == "objectStale":
        raise UIAError(
            "The element is no longer available. Find it again and retry.", element_gone=True
        ) from exc
    if isinstance(exc, InspectorDeadlineError) or exc.code == "timeout":
        if in_query_budget():
            if isinstance(exc, InspectorDeadlineError):
                raise exc
            converted = InspectorDeadlineError(
                str(exc.details.get("technical", exc)), code=exc.code
            )
            converted.details = exc.details.copy()
            converted.method = exc.method
            converted.adopt_message(exc)
            raise converted from exc
        raise UIAError(str(exc)) from exc


def _wpf_read(
    el: WpfElement,
    name: str,
    pattern: str | None = None,
    *,
    fail_closed: bool = False,
    independent_deadline: bool = False,
) -> object:
    __tracebackhide__ = True
    try:
        values, _ = el.client.read(
            el.ref.object_id,
            el.ref.generation,
            [(PathSegment("uia", name),)],
            deadline=time.monotonic() + 2 if independent_deadline else operation_deadline(2),
        )
    except InspectorError as exc:
        _translate_wpf_error(exc, f"reading {name}")
        raise
    value = values[0].value
    if value.status == "unavailable" and pattern:
        raise ActionError(
            f"Couldn't perform this action on {_short(el)}. "
            f"Check that it supports the action.\nDetails: {pattern} pattern is unavailable."
        )
    if value.status != "ok" and fail_closed:
        return True
    if value.status != "ok":
        error = UIAError(
            f"Couldn't read {_short(el)}. Check that it is "
            f"available.\nDetails: {name}: {value.status}"
        )
        error.read_status = value.status
        raise error
    return value.scalar


def _wpf_patterns(el: WpfElement) -> set[str]:
    __tracebackhide__ = True
    return set(str(_wpf_read(el, "supported_patterns")).split(","))


# Agent verbs a viewer of the replay would see, as interaction kinds. Focus and scrolling an
# element into view only prepare another action and are left out.
_WPF_INTERACTIONS = {
    "invoke": "invoke",
    "toggle": "toggle",
    "select": "select",
    "expand": "expand",
    "collapse": "collapse",
    "set_value": "setValue",
    "set_range": "setValue",
}


def _note_target(rect: Rect | None) -> None:
    """Tell the replay which rectangle the next interaction of this step acts on."""
    __tracebackhide__ = True
    if rect is not None:
        runtime.note_target(rect.left, rect.top, rect.width, rect.height)


def _note_live(el: TargetElement) -> None:
    """Note where ``el`` is now, read afresh, or that it is off screen or hidden.

    For actions that need no visible area (patterns), whose element may have moved since it
    was last read or may not be on screen at all.
    """
    __tracebackhide__ = True
    with contextlib.suppress(Exception):
        if isinstance(el, WpfElement):
            state = el.client.state_get(el.ref, timeout_ms=2000, deadline=operation_deadline(2))
            hidden = not state.visible or state.offscreen
            bounds = state.bounds
            rect = (
                None
                if bounds is None
                else Rect(
                    round(bounds.x),
                    round(bounds.y),
                    round(bounds.x + bounds.width) - round(bounds.x),
                    round(bounds.y + bounds.height) - round(bounds.y),
                )
            )
        else:
            hidden, rect = el.is_offscreen, el.rect
        if hidden:
            runtime.note_target(0, 0, 0, 0, hidden=True)
        else:
            _note_target(rect)


def note_action(el: TargetElement, kind: str) -> None:
    """Record an action the test asked for that the engine performs without other input."""
    __tracebackhide__ = True
    if runtime.in_step():
        _note_live(el)
        runtime.record_interaction(kind)


def _note_element(el: TargetElement) -> None:
    """Note ``el``'s rectangle for the replay; a rectangle that can't be read is left out."""
    __tracebackhide__ = True
    if runtime.in_step():
        with contextlib.suppress(Exception):
            _note_target(el.rect)


def _wpf_act(
    el: WpfElement, verb: str, pattern: str | None = None, value: str | float | None = None
) -> None:
    __tracebackhide__ = True
    kind = _WPF_INTERACTIONS.get(verb)
    if kind is not None and runtime.in_step():
        _note_live(el)
        runtime.record_interaction(kind)
    try:
        method = getattr(el.client, "act_" + verb)
        args = (el.ref,) if value is None else (el.ref, value)
        method(*args, timeout_ms=2000, deadline=operation_deadline(2))
    except InspectorError as exc:
        if exc.code == "actionUnsupported" and pattern:
            raise ActionError(
                f"Couldn't perform this action on {_short(el)}. "
                f"Check that it supports the action.\nDetails: {pattern} pattern is unavailable."
            ) from exc
        _translate_wpf_error(exc, verb.replace("_", " "))
        raise


def _blocking_window(hwnd: int, target: int, process_id: int, details: str) -> ActionError | None:
    """Describe a different, still-valid window when its identity is available."""
    __tracebackhide__ = True
    if not hwnd or hwnd == target or not win32.IsWindow(hwnd):
        return None
    try:
        pid = win32.window_pid(hwnd)
        program = win32.process_image_name(pid) or "unknown program"
        cls = win32.window_class_name(hwnd) or "unknown class"
        if pid == process_id:
            title = win32.window_text(hwnd)
            if not title:
                with contextlib.suppress(Exception):
                    title = element.from_handle(hwnd).name
            description = (
                f"A window {quote(title)} of {program}"
                if title
                else f"An untitled window ({cls}) of {program}"
            )
        else:
            description = f"A window of {program} ({cls})"
        return ActionError(
            f"{description} is in front of the control. "
            f"Close it or handle it in a fixture.\nDetails: {details}; window handle {hwnd:#x}, "
            f"class {cls}, process ID {pid}."
        )
    except (OSError, ValueError):
        return None


def _bring_forward(hwnd: int, accepted: tuple[int, ...], process_id: int) -> None:
    """Make ``hwnd`` the foreground window; ``ActionError`` with the reason when Windows refuses.

    Nothing has been clicked or typed yet, so another program that is in front for a moment is
    waited for until the action's own deadline, as a control that isn't ready is.
    """
    __tracebackhide__ = True
    started = time.monotonic()
    deadline = _reveal_deadline.get()
    while True:
        raised = win32.bring_to_foreground(hwnd)
        foreground = win32.GetForegroundWindow()
        if raised or foreground in accepted:
            return
        own = bool(foreground) and win32.window_pid(foreground) == process_id
        if own or deadline is None or time.monotonic() >= deadline or not win32.IsWindow(hwnd):
            break
        time.sleep(waits.STABLE_INTERVAL)
    if own:
        blocker = _blocking_window(foreground, hwnd, process_id, "Activation failed")
        if blocker is not None:
            raise blocker
    title = win32.window_text(hwnd)
    waited = time.monotonic() - started
    pid = win32.window_pid(foreground) if foreground else 0
    program = win32.process_image_name(pid) if pid else None
    raise ActionError(
        f"Windows didn't let WinTestKit bring {quote(title) if title else 'the window'} "
        "to the front"
        + (f" for {waited:.0f} s. " if waited >= 1 else ". ")
        + (
            f"{program or 'Another program'} is in front. Close it, or don't use the mouse and "
            "keyboard while tests run."
            if foreground
            else "The screen may be locked. Unlock it and retry."
        )
        + "\nDetails: Activation failed"
        + (
            f"; {win32.window_class_name(foreground)} window {foreground:#x}, process ID {pid}."
            if foreground
            else "."
        )
    )


def _window_guard(hwnd: int, process_id: int, *, activate: bool = False) -> None:
    """Validate the target and its owner chain before allowing global input."""
    __tracebackhide__ = True
    error = "The target window changed or lost focus. Bring it to the front and retry."
    if not hwnd or not win32.IsWindow(hwnd):
        raise ActionError(error)
    if not win32.window_shows(hwnd, process_id):
        program = win32.process_image_name(win32.window_pid(hwnd)) or "another program"
        raise ActionError(
            f"The target window belongs to {program}, not to the app of this control, "
            "so no input was sent. Check the locator."
        )
    root = hwnd
    seen = {hwnd}
    while owner := win32.window_owner(root):
        if owner in seen or not win32.IsWindow(owner) or not win32.window_shows(owner, process_id):
            raise ActionError(error)
        seen.add(owner)
        root = owner
    if not win32.IsWindowEnabled(hwnd):
        popup = win32.GetLastActivePopup(hwnd)
        foreground = win32.GetForegroundWindow()
        candidates = [popup, foreground, *win32.top_level_windows({process_id})]
        for candidate in candidates:
            if (
                candidate
                and candidate != hwnd
                and win32.IsWindow(candidate)
                and win32.window_pid(candidate) == process_id
                and win32.IsWindowVisible(candidate)
                and win32.IsWindowEnabled(candidate)
            ):
                blocker = _blocking_window(candidate, hwnd, process_id, "Target window is disabled")
                if blocker:
                    raise blocker
        raise ActionError("The target window is disabled. Enable it and retry.")
    foreground = win32.GetForegroundWindow()
    if activate and foreground not in (hwnd, root):
        _bring_forward(root, (hwnd, root), process_id)
        foreground = win32.GetForegroundWindow()
    if foreground not in (hwnd, root):
        raise _blocking_window(
            foreground, root, process_id, "Foreground window changed"
        ) or ActionError(error)


def _wpf_window(el: WpfElement, *, activate: bool = False) -> int:
    __tracebackhide__ = True
    state = el.client.state_get(el.ref, timeout_ms=2000, deadline=operation_deadline(2))
    hwnd = state.window_handle or 0
    _window_guard(hwnd, el.process_id, activate=activate)
    return hwnd


def _wpf_keyboard_target(el: WpfElement) -> FocusResult:
    __tracebackhide__ = True
    _wpf_window(el)
    result = el.client.focused(scope=el.ref, deadline=operation_deadline(2))
    if result is None or not result.within_scope:
        raise ActionError(
            f"Couldn't type into {_short(el)} because keyboard "
            f"focus moved to another control. Give it focus and retry.",
            code="focusOutsideTarget",
        )
    if not result.classified:
        raise ActionError(
            f"Couldn't type into {_short(el)} because its "
            f"keyboard focus couldn't be checked. Give it focus and retry.",
            code="focusUnclassified",
        )
    return result


@contextlib.contextmanager
def wpf_input_guard(el: WpfElement, on_password: Callable[[], None] | None = None):
    __tracebackhide__ = True

    def check() -> None:
        __tracebackhide__ = True
        result = _wpf_keyboard_target(el)
        if result.is_password:
            if on_password is None and result.ref != el.ref:
                # Focus was delegated to a password part the caller can't redact (a target that
                # is itself a password field is redacted by its own classification), so refuse.
                raise ActionError(
                    f"Couldn't type into {_short(el)} because focus "
                    f"is on a password field. Type it as a secret.",
                    code="focusPassword",
                )
            if on_password is not None:
                on_password()

    check()
    with input.guard_input(check):
        yield


# -- visibility and focus -------------------------------------------------------------------------

#: Until when an action may wait for its window to come to the front and for its element to get a
#: visible area; ``None``: no waiting.
_reveal_deadline: ContextVar[float | None] = ContextVar("wintestkit_reveal_deadline", default=None)


@contextlib.contextmanager
def revealing(deadline: float | None) -> Generator[None]:
    """Let actions inside wait until ``deadline`` for their window and element to be in view.

    An element can exist with no visible area for a moment: a drop-down entry while its popup
    slides open, an item a scroll is still bringing in. ``actionability: strict`` sets the action's
    deadline here; the wait happens before any input is sent, so the action itself runs once.
    """
    __tracebackhide__ = True
    token = _reveal_deadline.set(deadline)
    try:
        yield
    finally:
        _reveal_deadline.reset(token)


def _await_reveal[T](el: TargetElement, poll: Callable[[], T | None], hidden: ActionError) -> T:
    """Poll until ``poll`` returns a value (the element has a visible area), within the deadline.

    Without a deadline (``actionability: exists``) ``hidden`` is raised at once. ``poll`` returns
    ``None`` while the element is hidden; its other errors (the element went away) propagate.
    """
    __tracebackhide__ = True
    deadline = _reveal_deadline.get()
    remaining = 0.0 if deadline is None else deadline - time.monotonic()
    if remaining <= 0:
        raise hidden
    started = time.monotonic()
    try:
        return waits.wait_until(
            poll,
            remaining,
            description=f"{_short(el)} to be visible",
            interval=waits.STABLE_INTERVAL,
            retry_on=(),
        )
    except waits.WaitTimeoutError:
        raise ActionError(
            f"Couldn't click {_short(el)} because it stayed hidden for "
            f"{time.monotonic() - started:.1f} s. Check what covers or clips it, or wait longer "
            "with timeout=."
        ) from hidden


def _polled_state(el: WpfElement) -> ElementState:
    """Read the state of an element a wait is watching, with a time limit of the read's own.

    The inspector client keeps 300 ms of a request's deadline for the answer. A read that shared
    the wait's deadline would get 1 ms near the end of the wait, and its timeout would fail the
    action although the application answers. The wait checks its own deadline between reads.
    """
    __tracebackhide__ = True
    return el.client.state_get(el.ref, timeout_ms=2000, deadline=time.monotonic() + 2)


def _hidden_error(el: TargetElement) -> ActionError:
    """Why a mouse action can't use an element that has no visible area."""
    __tracebackhide__ = True
    return ActionError(
        f"Couldn't click {_short(el)} because it has no visible area. Wait with "
        "expect(...).to_be_visible(), or set actionability: strict to wait for it."
    )


#: What a scroll bar covers at the edge of a scrolling control. The control doesn't say.
_SCROLL_BAR_SIZE = 18


def _within(rect: Rect, areas: Sequence[Rect]) -> Rect | None:
    """The part of ``rect`` inside every one of ``areas``; ``None`` when there is none."""
    __tracebackhide__ = True
    part: Rect | None = rect
    for area in areas:
        part = part and part.intersection(area)
    return part


def _scroll_areas(el: UIAElement, rect: Rect) -> tuple[list[Rect], list[Rect]]:
    """Where the scrolling controls around ``el`` show their content, and that without scroll bars.

    WPF reports an element that is scrolled out of view as on screen, at the place it would have,
    so its rectangle alone says neither whether it shows nor what a click there hits. Other
    frameworks report it as off screen.
    """
    __tracebackhide__ = True
    if el.framework_id != "WPF":
        return [], []
    containers, window = el.scroll_containers()
    whole = [container.rect for container in containers]
    if _within(rect, whole) != rect:
        # A drop-down is a window of its own, outside the control its items belong to.
        hit = win32.WindowFromPoint(win32.POINT(*rect.center))
        if hit and win32.root_window(hit) != window and win32.window_pid(hit) == el.process_id:
            return [], []
    clear = [
        Rect(
            container.rect.left,
            container.rect.top,
            container.rect.width - (_SCROLL_BAR_SIZE if container.vertical else 0),
            container.rect.height - (_SCROLL_BAR_SIZE if container.horizontal else 0),
        )
        for container in containers
    ]
    return whole, clear


def _in_view(el: UIAElement) -> bool:
    """Whether ``el`` is on screen and not scrolled out of the control that holds it."""
    __tracebackhide__ = True
    if el.is_offscreen:
        return False
    rect = el.rect
    return rect is None or _within(rect, _scroll_areas(el, rect)[0]) is not None


#: How often a scrolling control is moved towards an element: one that scrolls by whole items
#: gives its position in items, so the first move can miss.
_SCROLL_ATTEMPTS = 4


def _scroll_position(
    position: float, shown: float, view: tuple[int, int], aim: tuple[int, int]
) -> float:
    """The position in percent that shows ``aim`` in ``view`` (starts and sizes); -1 to stay."""
    __tracebackhide__ = True
    (view_start, view_size), (start, size) = view, aim
    if position < 0 or not 0 < shown < 100:
        return -1
    after, below = start - view_start, (view_start + view_size) - (start + size)
    if (after >= 0 and below >= 0) or (after <= 0 and below <= 0):
        return -1  # it is inside the view, or fills it
    offset = (start + size / 2) - (view_start + view_size / 2)
    hidden = view_size * 100 / shown - view_size
    return min(100.0, max(0.0, position + offset * 100 / hidden))


def _scroll_containers_to(el: UIAElement, aim: Callable[[Rect], Rect]) -> None:
    """Scroll the controls around ``el`` until the part ``aim`` takes of its rectangle shows."""
    __tracebackhide__ = True
    if el.framework_id != "WPF":
        return
    for container in el.scroll_containers()[0]:
        for _ in range(_SCROLL_ATTEMPTS):
            before, view = el.rect, container.element.rect
            if before is None or view is None:
                return
            part = aim(before)
            across, down = patterns.scroll_axes(container.element)
            horizontal = _scroll_position(*across, (view.left, view.width), (part.left, part.width))
            vertical = _scroll_position(*down, (view.top, view.height), (part.top, part.height))
            if (horizontal in (-1, across[0])) and (vertical in (-1, down[0])):
                break
            patterns.set_scroll_percent(container.element, horizontal, vertical)
            for _ in range(_SETTLE_ATTEMPTS):
                if el.rect != before:
                    break
                time.sleep(0.05)


def ensure_visible(el: TargetElement) -> None:
    """Scroll a virtualized or scrolled-away element into view."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        try:
            if not el.as_live().is_offscreen:
                return
            try:
                peer = el.as_uia()
                _scroll_realized_item(peer, use_agent=False)
                if _settled_visible(peer) and not el.as_live().is_offscreen:
                    return
            except (InspectorError, UIAError, ActionError):
                if "ScrollItem" in _wpf_patterns(el):
                    _wpf_act(el, "scroll_into_view")
                    if not el.as_live().is_offscreen:
                        return
            _wpf_act(el, "bring_into_view")
            for attempt in range(_SETTLE_ATTEMPTS):
                if not el.as_live().is_offscreen:
                    return
                if attempt + 1 < _SETTLE_ATTEMPTS:
                    time.sleep(0.05)
            _wpf_act(el, "scroll_into_view")
            for attempt in range(_SETTLE_ATTEMPTS):
                if not el.as_live().is_offscreen:
                    return
                if attempt + 1 < _SETTLE_ATTEMPTS:
                    time.sleep(0.05)
            raise ActionError(
                f"Couldn't bring {_short(el)} into view. Check that it can be scrolled into view."
            )
        except InspectorError as exc:
            _translate_wpf_error(exc, "checking visibility")
            raise
    el = uia_of(el)
    if _in_view(el):
        return
    if patterns.has_pattern(el, "VirtualizedItem"):
        patterns.realize(el)
    _scroll_realized_item(el)
    if not _in_view(el):
        _scroll_containers_to(el, lambda rect: rect)
    if not _in_view(el):
        raise ActionError(
            f"Couldn't bring {_short(el)} into view. Check that it can be scrolled into view."
        )


#: UI Automation item types that a scrolling container realizes and can scroll to.
_SCROLLABLE_ITEMS = ("DataItem", "ListItem", "TreeItem")
#: How far above a cell or item the ScrollItem pattern of its row is looked for.
_SCROLL_ANCESTORS = 2
_SETTLE_ATTEMPTS = 5


def scrolls_through_agent(el: TargetElement) -> bool:
    """Whether the agent can scroll an off-screen realized grid row, cell or list item into view.

    Its container scrolls it into view even when its own UI Automation peer does not advertise
    the ScrollItem pattern: the agent scrolls the WPF object. That holds for an element found in
    the object tree too, which reports no patterns of its own.
    """
    __tracebackhide__ = True
    agent = wpf_capable(el) or (isinstance(el, WpfElement) and not el.ref.is_winforms)
    return agent and (
        getattr(el, "control_type", "") in _SCROLLABLE_ITEMS
        or getattr(el, "class_name", "") in ("DataGridCell", "DataGridRow")
    )


def _settled_visible(el: UIAElement) -> bool:
    """Whether the element is in view, allowing the layout a moment to follow a scroll."""
    __tracebackhide__ = True
    for attempt in range(_SETTLE_ATTEMPTS):
        if _in_view(el):
            return True
        if attempt + 1 < _SETTLE_ATTEMPTS:
            time.sleep(0.05)
    return False


def _scroll_realized_item(el: UIAElement, *, use_agent: bool = True) -> None:
    """Scroll an off-screen element that is realized (a grid row or cell, a list item).

    First through UI Automation: the element's own ScrollItem pattern, then its row's. When the
    element is still off-screen, through the agent, which scrolls the WPF object into view.
    """
    __tracebackhide__ = True
    node: UIAElement | None = el
    for _ in range(_SCROLL_ANCESTORS + 1):
        if node is None or not patterns.has_pattern(node, "ScrollItem"):
            node = node.parent() if node is not None else None
            continue
        with contextlib.suppress(UIAError):
            patterns.scroll_into_view(node)
        if _settled_visible(el):
            return
        node = node.parent()
    if not use_agent or not wpf_capable(el):
        return
    try:
        managed = to_managed(el)
    except (InspectorError, ActionError, UIAError) as exc:
        log.debug("managed mapping failed for %s: %s", _short(el), exc)
        return
    for verb in ("bring_into_view", "scroll_into_view"):
        try:
            _wpf_act(managed, verb)
        except (InspectorError, ActionError, UIAError) as exc:
            log.debug("managed %s failed for %s: %s", verb, _short(el), exc)
            continue
        if _settled_visible(el):
            return


def _top_level_hwnd(el: TargetElement) -> int:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        handle = el.state().window_handle
        return win32.root_window(handle) if handle else 0
    node: TargetElement | None = el
    while node is not None:
        handle = node.native_window_handle
        if handle:
            return win32.root_window(handle)
        node = node.parent()
    return 0


def note_window_of(el: TargetElement) -> None:
    """Remember the window of an element that was looked for in the whole application."""
    __tracebackhide__ = True
    if runtime.current_test() is None:
        return
    with contextlib.suppress(WtkError):
        hwnd = _top_level_hwnd(el)
        if hwnd:
            runtime.note_window(element.from_handle(hwnd))


def bring_to_front(el: TargetElement) -> bool:
    """Raise the owning window without clicking or focusing the control itself."""
    __tracebackhide__ = True
    hwnd = _top_level_hwnd(el)
    if not hwnd:
        return False
    raised = win32.bring_to_foreground(hwnd)
    if not raised:
        log.debug("could not bring window %#x to the foreground", hwnd)
    return raised


def window_is_minimized(el: TargetElement) -> bool:
    """Whether the element's top-level window is minimized (its controls then have no bounds)."""
    __tracebackhide__ = True
    hwnd = _top_level_hwnd(el)
    return bool(hwnd) and bool(win32.IsIconic(hwnd))


def raise_without_activating(el: TargetElement) -> bool:
    """Show the owning window above the others while the current window keeps keyboard focus."""
    __tracebackhide__ = True
    hwnd = _top_level_hwnd(el)
    if not hwnd:
        return False
    raised = win32.raise_window(hwnd)
    if not raised:
        log.debug("could not raise window %#x", hwnd)
    return raised


def _foreground(el: UIAElement) -> None:
    __tracebackhide__ = True
    _window_guard(_top_level_hwnd(el), el.process_id, activate=True)


def _validate_foreground(el: UIAElement) -> int:
    __tracebackhide__ = True
    hwnd = _top_level_hwnd(el)
    _window_guard(hwnd, el.process_id)
    return hwnd


def _keyboard_target(el: UIAElement) -> None:
    __tracebackhide__ = True
    _validate_foreground(el)
    if not el.has_keyboard_focus:
        raise ActionError(
            f"Couldn't type into {_short(el)} because keyboard "
            f"focus moved to another control. Give it focus and retry."
        )


def focus(el: TargetElement) -> None:
    """Give the element keyboard focus (bringing its window forward first)."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        _wpf_window(el, activate=True)
        _wpf_act(el, "focus")
        return
    el = uia_of(el)
    _foreground(el)
    try:
        el.set_focus()
    except UIAError as exc:
        raise ActionError(
            f"Couldn't focus {_short(el)}. Check that it can receive focus.\nDetails: {exc}"
        ) from exc


# -- windows --------------------------------------------------------------------------------------


def _window_target(el: TargetElement) -> tuple[int, int]:
    """The top-level window handle and process id of a window element."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        state = el.client.state_get(el.ref, timeout_ms=2000, deadline=operation_deadline(2))
        return state.window_handle or 0, el.process_id
    uia = uia_of(el)
    return _top_level_hwnd(uia), uia.process_id


def activate_window(el: TargetElement) -> None:
    """Make the window the foreground window; ``ActionError`` when Windows refuses."""
    __tracebackhide__ = True
    hwnd, process_id = _window_target(el)
    if not hwnd or not win32.IsWindow(hwnd) or not win32.window_shows(hwnd, process_id):
        raise ActionError(
            f"Couldn't activate {_short(el)} because its window is unavailable. Open it and retry."
        )
    if win32.GetForegroundWindow() == hwnd:
        return
    _bring_forward(hwnd, (hwnd,), process_id)


def close_window_of(el: TargetElement) -> None:
    """Ask the window that holds ``el`` to close, like its close button (``WM_CLOSE``)."""
    __tracebackhide__ = True
    hwnd, process_id = _window_target(el)
    if not hwnd or not win32.IsWindow(hwnd) or not win32.window_shows(hwnd, process_id):
        raise ActionError(
            f"Couldn't close {_short(el)} because its window is unavailable. Check that it is open."
        )
    if not win32.PostMessageW(hwnd, win32.WM_CLOSE, 0, 0):
        raise ActionError(
            f"Couldn't close {_short(el)}. Check whether its window needs attention and retry."
        )


def window_is_active(el: TargetElement) -> bool:
    """Whether the window, or a window it owns, is the foreground window."""
    __tracebackhide__ = True
    hwnd, _ = _window_target(el)
    current = win32.GetForegroundWindow()
    seen: set[int] = set()
    while current and current not in seen:
        if current == hwnd:
            return bool(hwnd)
        seen.add(current)
        current = win32.window_owner(current)
    return False


def activate_for_keys(el: TargetElement) -> None:
    """Activate the window and check it owns the foreground; no element focus is required."""
    __tracebackhide__ = True
    hwnd, process_id = _window_target(el)
    _window_guard(hwnd, process_id, activate=True)


def press_in_window(el: TargetElement, keys: str) -> None:
    """Activate the window and press keys; they go to whatever has focus inside it."""
    __tracebackhide__ = True
    activate_for_keys(el)
    input.press(keys)


def type_in_window(el: TargetElement, text: str) -> None:
    """Activate the window and type text into whatever has focus inside it."""
    __tracebackhide__ = True
    activate_for_keys(el)
    input.type_text(text)


def _require_normal_window(el: TargetElement, verb: str) -> None:
    __tracebackhide__ = True
    state = patterns.window_visual_state(el)
    if state != "normal":
        raise ActionError(
            f"Couldn't {verb} {_short(el)} while its window is {state}. Call restore() first."
        )


def move_window(el: TargetElement, x: int, y: int) -> None:
    """Move the window's top-left corner to physical screen coordinates."""
    __tracebackhide__ = True
    _require_normal_window(el, "move")
    if patterns.transform_can(el, "move"):
        patterns.transform_move(el, x, y)
        return
    hwnd, _ = _window_target(el)
    if not hwnd or not win32.move_resize_window(hwnd, x=x, y=y):
        raise ActionError(f"Couldn't move {_short(el)}. Check that its window can be moved.")


def resize_window(el: TargetElement, width: int, height: int) -> None:
    """Resize the window to ``width`` x ``height`` physical pixels (outer size)."""
    __tracebackhide__ = True
    _require_normal_window(el, "resize")
    if patterns.transform_can(el, "resize"):
        patterns.transform_resize(el, width, height)
        return
    hwnd, _ = _window_target(el)
    if not hwnd or not win32.move_resize_window(hwnd, width=width, height=height):
        raise ActionError(f"Couldn't resize {_short(el)}. Check that its window can be resized.")


# -- mouse ----------------------------------------------------------------------------------------


Offset = tuple[int, int]


def parse_offset(x: int | None, y: int | None) -> Offset | None:
    """Combine the ``x``/``y`` arguments of an action into one offset (both or neither)."""
    __tracebackhide__ = True
    if (x is None) != (y is None):
        raise ActionError("Give x and y together.")
    if x is None or y is None:
        return None
    return int(x), int(y)


def check_typed(value: object) -> None:
    """Refuse to type a value that is not text, saying what to write instead."""
    __tracebackhide__ = True
    if isinstance(value, str):
        return
    if value is None:
        problem = "None. Use clear() to empty the field."
    elif type(value) in (int, float):
        problem = f'a number. Write type("{value}").'
    else:
        problem = f"{type(value).__name__}. Convert it with str() first."
    raise ActionError(f"type() needs text, not {problem}")


def check_choice(name: str, value: object, allowed: Iterable[str]) -> None:
    """Refuse a value an option doesn't have, listing the ones it has."""
    __tracebackhide__ = True
    choices = list(allowed)
    if value not in choices:
        listed = ", ".join(f'"{choice}"' for choice in choices[:-1])
        raise ActionError(f'{name} can\'t be {value!r}. Use {listed} or "{choices[-1]}".')


def input_mode(mode: str | None) -> InputMode:
    """The mode of one action: the one it was given, else the ``input_mode`` setting."""
    __tracebackhide__ = True
    if mode is None:
        return runtime.get_config().input_mode
    check_choice("mode", mode, INPUT_MODES)
    return cast("InputMode", mode)


def parse_modifiers(text: str | None) -> tuple[int, ...]:
    """Parse a modifier string such as ``"Ctrl+Shift"`` into key codes."""
    __tracebackhide__ = True
    try:
        return input.parse_modifiers(text)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc


#: An offset of ``-1`` on an axis stands for the centre of the element on that axis.
CENTRE = -1


def _offset_point(
    el_text: str, left: float, top: float, width: float, height: float, offset: Offset
) -> tuple[int, int]:
    __tracebackhide__ = True
    ox, oy = offset
    shown = (ox, oy)
    # The centre is floored, so a one-pixel element still has a point inside it.
    ox = float(int(width // 2)) if ox == CENTRE else ox
    oy = float(int(height // 2)) if oy == CENTRE else oy
    if not (0 <= ox < width and 0 <= oy < height):
        raise ActionError(
            f"The click position is outside {el_text}. Choose "
            f"a position inside it; -1 means the centre.\n"
            f"Details: offset {shown}, size {round(width)}x{round(height)} px."
        )
    return round(left + ox), round(top + oy)


def _check_screen_point(x: int, y: int) -> None:
    __tracebackhide__ = True
    screen = win32.virtual_screen_rect()
    if not (screen.left <= x < screen.right and screen.top <= y < screen.bottom):
        raise ActionError(
            f"The drag destination is outside the screen. "
            f"Choose a point on the screen.\nDetails: ({x}, {y})"
        )


def _wpf_mouse_target(
    el: WpfElement,
    role: str | None = None,
    offset: Offset | None = None,
    *,
    guard: bool = True,
    header: bool = False,
    header_height: float | None = None,
) -> tuple[int, int]:
    """Resolve stable agent-verified physical-pixel geometry.

    ``offset`` replaces the default point by a position relative to the element's top-left corner.
    ``guard=False`` skips window activation and ownership checks (drag destinations).
    """
    __tracebackhide__ = True

    def read() -> ElementState:
        __tracebackhide__ = True
        try:
            return _polled_state(el)
        except InspectorError as exc:
            _translate_wpf_error(exc, "state.get")
            raise

    def target(state: ElementState) -> tuple[int, int]:
        __tracebackhide__ = True
        if header:
            rect = state.bounds
            if (
                state.visible
                and not state.offscreen
                and rect
                and rect.width > 0
                and rect.height > 0
            ):
                dx, dy = _header_offset(rect.width, rect.height, header_height)
                return round(rect.x + dx), round(rect.y + dy)
        elif role is None:
            point = state.click_point
            if point is not None and state.visible and not state.offscreen:
                return round(point.x), round(point.y)
        else:
            matches = [part for part in state.parts if part.role == role]
            rect = matches[0].bounds if len(matches) == 1 else None
            if (
                state.visible
                and not state.offscreen
                and rect
                and rect.width > 0
                and rect.height > 0
            ):
                x, y = round(rect.x + rect.width / 2), round(rect.y + rect.height / 2)
                if rect.x <= x < rect.x + rect.width and rect.y <= y < rect.y + rect.height:
                    return x, y
        raise _hidden_error(el)

    def revealed() -> ElementState | None:
        __tracebackhide__ = True
        state = read()
        try:
            target(state)
        except ActionError:
            return None
        return state

    first = read()
    if first.offscreen or (role is None and first.click_point is None and first.clipped):
        _wpf_act(el, "scroll_into_view" if "ScrollItem" in _wpf_patterns(el) else "bring_into_view")
        first = read()
    if role == "gridRowHeader" and not any(
        part.role == role and part.bounds and part.bounds.width > 0 and part.bounds.height > 0
        for part in first.parts
    ):
        # A grid can hide row headers permanently. Let selection use its fallback immediately.
        raise _hidden_error(el)
    try:
        target(first)
    except ActionError as hidden:
        # Still hidden after the scroll: a popup sliding open, a layout that hasn't caught up.
        first = _await_reveal(el, revealed, hidden)
    if guard:
        _wpf_window(el, activate=True)

    def stable() -> ElementState | None:
        __tracebackhide__ = True
        before = read()
        a = target(before)
        time.sleep(waits.STABLE_INTERVAL)
        after = read()
        b = target(after)
        return (
            after
            if a == b
            and before.bounds == after.bounds
            and before.click_point == after.click_point
            and before.window_handle == after.window_handle
            else None
        )

    try:
        state = waits.wait_until(
            stable, _STABLE_TIMEOUT, description=f"{_short(el)} to stop moving"
        )
    except waits.WaitTimeoutError as exc:
        raise ActionError(str(exc)) from exc
    x, y = target(state)
    bounds = state.bounds
    if offset is not None and bounds is not None:
        x, y = _offset_point(_short(el), bounds.x, bounds.y, bounds.width, bounds.height, offset)
        shown = state.visible_bounds
        # The point is rounded to a whole pixel, which can be just outside.
        if (
            state.clipped
            and shown is not None
            and not (
                shown.x - 1 < x < shown.x + shown.width + 1
                and shown.y - 1 < y < shown.y + shown.height + 1
            )
        ):
            raise _hidden_point_error(el)
    if bounds is None or not (
        bounds.x <= x < bounds.x + bounds.width and bounds.y <= y < bounds.y + bounds.height
    ):
        raise ActionError(
            f"Couldn't click {_short(el)} because it has no "
            f"visible area. Make it visible and retry."
        )
    if guard:
        hwnd = _wpf_window(el)
        if hwnd != state.window_handle:
            raise ActionError(
                "The target window changed or lost focus. Bring it to the front and retry."
            )
        _validate_point(hwnd, el.process_id, x, y)
    left, top = round(bounds.x), round(bounds.y)
    runtime.note_target(
        left, top, round(bounds.x + bounds.width) - left, round(bounds.y + bounds.height) - top
    )
    return x, y


def _click_kwargs(button: MouseButton, count: int, modifiers: tuple[int, ...]) -> dict[str, Any]:
    __tracebackhide__ = True
    kwargs: dict[str, Any] = {"button": button, "count": count}
    if modifiers:
        kwargs["modifiers"] = modifiers
    return kwargs


def _header_offset(width: float, height: float, header_height: float | None) -> tuple[float, float]:
    """A point on the header row of a tree item whose rectangle also covers its children."""
    __tracebackhide__ = True
    row = height if header_height is None else max(1.0, min(height, header_height))
    return min(width / 2, _HEADER_X), row / 2


def click_header(el: TargetElement, header_height: float | None = None) -> None:
    """Click the header row of a tree item (its rectangle includes the expanded children).

    ``header_height`` is the height of that row; without it the whole rectangle is the row.
    """
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        x, y = _wpf_mouse_target(el, header=True, header_height=header_height)
        input.click(x, y, button="left", count=1)
        return
    uia = uia_of(el)
    rect = uia.rect
    if rect is None:
        raise ActionError(
            f"Couldn't click {_short(uia)} because it has "
            f"no visible area. Make it visible and retry."
        )
    dx, dy = _header_offset(rect.width, rect.height, header_height)
    _mouse_click(uia, offset=(int(dx), int(dy)))


def _wpf_mouse_click(
    el: WpfElement,
    button: MouseButton = "left",
    count: int = 1,
    *,
    role: str | None = None,
    offset: Offset | None = None,
    modifiers: tuple[int, ...] = (),
) -> None:
    __tracebackhide__ = True
    x, y = _wpf_mouse_target(el, role, offset)
    input.click(x, y, **_click_kwargs(button, count, modifiers))


def _mouse_target(
    el: UIAElement, offset: Offset | None = None, *, guard: bool = True
) -> tuple[int, int]:
    __tracebackhide__ = True
    try:
        ensure_visible(el)
    except ActionError as hidden:

        def revealed() -> bool | None:
            __tracebackhide__ = True
            rect = el.rect
            return True if rect is not None and not rect.is_empty() and _in_view(el) else None

        _await_reveal(el, revealed, hidden)
    if guard:
        _foreground(el)
    waits.wait_for_state(lambda: el, "stable", _STABLE_TIMEOUT, f"{_short(el)} to stop moving")
    return _shown_centre(el) if offset is None else _shown_offset(el, offset)


def _clickable_rect(el: UIAElement) -> Rect:
    __tracebackhide__ = True
    rect = el.rect
    if rect is None:
        raise ActionError(
            f"Couldn't click {_short(el)} because it has no "
            f"visible area. Make it visible and retry."
        )
    _note_target(rect)
    return rect


def _shown_centre(el: UIAElement) -> tuple[int, int]:
    """The centre of ``el``, or of the part that shows when its centre is scrolled out of view."""
    __tracebackhide__ = True
    rect = _clickable_rect(el)
    for areas in reversed(_scroll_areas(el, rect)):
        part = _within(rect, areas)
        if part is not None:
            return rect.center if part.contains(*rect.center) else part.center
    raise _hidden_error(el)


def _shown_offset(el: UIAElement, offset: Offset) -> tuple[int, int]:
    """The point at ``offset`` in ``el``, scrolled into view when only other parts of it show."""
    __tracebackhide__ = True

    def point(rect: Rect) -> tuple[int, int]:
        __tracebackhide__ = True
        return _offset_point(_short(el), rect.left, rect.top, rect.width, rect.height, offset)

    for scrolled in (False, True):
        if scrolled:
            _scroll_containers_to(el, lambda rect: Rect(*point(rect), 1, 1))
        rect = _clickable_rect(el)
        part = _within(rect, _scroll_areas(el, rect)[0])
        if part is not None and part.contains(*point(rect)):
            return point(rect)
    raise _hidden_point_error(el)


def _hidden_point_error(el: TargetElement) -> ActionError:
    """Why a mouse action can't use a position that is scrolled out of view."""
    __tracebackhide__ = True
    return ActionError(
        f"Couldn't click {_short(el)} at this position because that part of it is out of view. "
        "Choose a position that shows."
    )


def _mouse_click(
    el: UIAElement,
    button: MouseButton = "left",
    count: int = 1,
    *,
    offset: Offset | None = None,
    modifiers: tuple[int, ...] = (),
) -> None:
    __tracebackhide__ = True
    x, y = _mouse_target(el, offset)
    _validate_mouse_target(el, x, y)
    input.click(x, y, **_click_kwargs(button, count, modifiers))


def _validate_mouse_target(el: UIAElement, x: int, y: int) -> None:
    __tracebackhide__ = True
    hwnd = _validate_foreground(el)
    popup = _owned_popup_at(hwnd, el.process_id, x, y)
    if popup:
        # Submenus, context menus and drop-downs live in popup windows owned by the app's window.
        _window_guard(popup, el.process_id)
        return
    _validate_point(hwnd, el.process_id, x, y)


def _owned_popup_at(hwnd: int, process_id: int, x: int, y: int) -> int:
    """The root window under the point when it is a window of this process owned by ``hwnd``."""
    __tracebackhide__ = True
    hit = win32.WindowFromPoint(win32.POINT(x, y))
    if not hit:
        return 0
    top = win32.root_window(hit)
    if top == hwnd or win32.window_pid(top) != process_id:
        return 0
    seen = {top}
    owner = win32.window_owner(top)
    while owner and owner not in seen:
        if owner == hwnd:
            return top
        seen.add(owner)
        owner = win32.window_owner(owner)
    return 0


def _validate_point(hwnd: int, process_id: int, x: int, y: int) -> None:
    __tracebackhide__ = True
    deadline = operation_deadline(_STABLE_TIMEOUT)
    while True:
        hit = win32.WindowFromPoint(win32.POINT(x, y))
        if hit and win32.root_window(hit) == hwnd and win32.window_pid(hit) == process_id:
            _window_guard(hwnd, process_id)
            return
        remaining = deadline - time.monotonic()
        if (
            remaining <= 0
            or not hit
            or win32.window_pid(hit) != process_id
            or win32.root_window(hit) != win32.window_owner(hwnd)
            or not win32.IsWindowVisible(hwnd)
        ):
            blocking = win32.root_window(hit) if hit else 0
            raise _blocking_window(
                blocking, hwnd, process_id, "Mouse hit-test landed outside the target"
            ) or ActionError(
                "Couldn't click because another window covers the target. "
                "Bring the target window to the front and retry."
            )
        _window_guard(hwnd, process_id)
        time.sleep(min(waits.STABLE_INTERVAL, remaining))


def click(
    el: TargetElement,
    *,
    mode: InputMode = "pattern",
    button: MouseButton = "left",
    offset: Offset | None = None,
    modifiers: tuple[int, ...] = (),
) -> str:
    """Click the element; returns the strategy used (``invoke``, ``toggle``, ``mouse`` ...).

    A position, a non-left button or modifier keys always use the mouse.
    """
    __tracebackhide__ = True
    plain = button == "left" and offset is None and not modifiers
    if isinstance(el, WpfElement) and mode == "pattern" and plain:
        available = _wpf_patterns(el)
        for pattern, verb, strategy in (
            ("Invoke", "invoke", "invoke"),
            ("Toggle", "toggle", "toggle"),
            ("SelectionItem", "select", "select"),
            ("ExpandCollapse", "expand", "expand_collapse"),
        ):
            if pattern in available:
                if (
                    pattern == "ExpandCollapse"
                    and _wpf_read(el, "expand_state", pattern) != "Collapsed"
                ):
                    verb = "collapse"
                _wpf_act(el, verb, pattern)
                return strategy
        _wpf_mouse_click(el, button=button)
        return "mouse"
    if isinstance(el, WpfElement):
        if plain:
            _wpf_mouse_click(el, button=button)
        else:
            _wpf_mouse_click(el, button=button, offset=offset, modifiers=modifiers)
        return "mouse"
    el = uia_of(el)
    if mode == "pattern" and plain:
        if patterns.has_pattern(el, "Invoke"):
            patterns.invoke(el)
            return "invoke"
        if patterns.has_pattern(el, "Toggle"):
            patterns.toggle(el)
            return "toggle"
        if patterns.has_pattern(el, "SelectionItem"):
            patterns.select_item(el)
            return "select"
        if patterns.has_pattern(el, "ExpandCollapse"):
            if patterns.expand_state(el) == ExpandCollapseState.Collapsed:
                patterns.expand(el)
            else:
                patterns.collapse(el)
            return "expand_collapse"
    if plain:
        _mouse_click(el, button=button)
    else:
        _mouse_click(el, button=button, offset=offset, modifiers=modifiers)
    return "mouse"


def _repeat_click(
    el: TargetElement,
    button: MouseButton,
    count: int,
    offset: Offset | None,
    modifiers: tuple[int, ...],
) -> None:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        _wpf_mouse_click(el, button=button, count=count, offset=offset, modifiers=modifiers)
        return
    _mouse_click(uia_of(el), button=button, count=count, offset=offset, modifiers=modifiers)


def double_click(
    el: TargetElement, *, offset: Offset | None = None, modifiers: tuple[int, ...] = ()
) -> None:
    __tracebackhide__ = True
    _repeat_click(el, "left", 2, offset, modifiers)


def right_click(
    el: TargetElement, *, offset: Offset | None = None, modifiers: tuple[int, ...] = ()
) -> None:
    __tracebackhide__ = True
    _repeat_click(el, "right", 1, offset, modifiers)


def middle_click(
    el: TargetElement, *, offset: Offset | None = None, modifiers: tuple[int, ...] = ()
) -> None:
    __tracebackhide__ = True
    _repeat_click(el, "middle", 1, offset, modifiers)


def _source_point(el: TargetElement, offset: Offset | None) -> tuple[int, int]:
    """A validated point on ``el``: its window is active and owns the point."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        return _wpf_mouse_target(el, None, offset)
    uia = uia_of(el)
    x, y = _mouse_target(uia, offset)
    _validate_mouse_target(uia, x, y)
    return x, y


def _destination_point(el: TargetElement, offset: Offset | None) -> tuple[int, int]:
    """A point on ``el`` that may belong to another window of the application."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        x, y = _wpf_mouse_target(el, None, offset, guard=False)
    else:
        x, y = _mouse_target(uia_of(el), offset, guard=False)
    _check_screen_point(x, y)
    return x, y


def hover(el: TargetElement) -> None:
    __tracebackhide__ = True
    x, y = _source_point(el, None)
    input.move_mouse(x, y)


def drag_to(
    el: TargetElement,
    destination: TargetElement,
    *,
    source_offset: Offset | None = None,
    target_offset: Offset | None = None,
    button: MouseButton = "left",
    modifiers: tuple[int, ...] = (),
) -> None:
    """Drag from ``el`` to ``destination`` (resolved first, so the source window ends up active)."""
    __tracebackhide__ = True
    x2, y2 = _destination_point(destination, target_offset)
    x1, y1 = _source_point(el, source_offset)
    input.drag(x1, y1, x2, y2, button=button, modifiers=modifiers)


def drag_by(
    el: TargetElement,
    dx: int,
    dy: int,
    *,
    source_offset: Offset | None = None,
    button: MouseButton = "left",
    modifiers: tuple[int, ...] = (),
) -> None:
    __tracebackhide__ = True
    x1, y1 = _source_point(el, source_offset)
    x2, y2 = x1 + int(dx), y1 + int(dy)
    _check_screen_point(x2, y2)
    input.drag(x1, y1, x2, y2, button=button, modifiers=modifiers)


def scroll(
    el: TargetElement, clicks: int, *, offset: Offset | None = None, horizontal: bool = False
) -> None:
    """Turn the mouse wheel over the element; positive scrolls up (or right if horizontal)."""
    __tracebackhide__ = True
    x, y = _source_point(el, offset)
    input.scroll_wheel(x, y, clicks, horizontal=horizontal)


# -- text -----------------------------------------------------------------------------------------


def is_password(el: TargetElement) -> bool:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        return bool(_wpf_read(el, "is_password", fail_closed=True, independent_deadline=True))
    try:
        el = uia_of(el)
    except NoUiaPeerError:
        return True
    return el.get_property("IsPassword") == 1 or el.class_name == "PasswordBox"


class PasswordClassifier:
    """Remember completed WPF classifications for one action or expectation."""

    def __init__(self) -> None:
        __tracebackhide__ = True
        self._results: dict[tuple[object, str, str, int], bool] = {}

    def is_password(self, el: TargetElement) -> bool:
        __tracebackhide__ = True
        if not isinstance(el, WpfElement):
            return is_password(el)
        key = (el.client, el.ref.session_id, el.ref.object_id, el.ref.generation)
        if key not in self._results:
            self._results[key] = is_password(el)
        return self._results[key]


def _read_only(el: TargetElement, verb: str, instead: str) -> ActionError:
    """Keys sent to a read-only control do nothing, so the step must not pass."""
    __tracebackhide__ = True
    return ActionError(
        f"Couldn't {verb} {_short(el)} because it is read-only. "
        f"Check what makes it editable first{instead}."
    )


_SEND_KEYS_ANYWAY = ", or pass keys=True to send the keys anyway"


def _can_set_value(el: UIAElement, verb: str, instead: str = "") -> bool:
    """Whether the Value pattern can set the text; ``ActionError`` when it says it is read-only."""
    __tracebackhide__ = True
    if not patterns.has_pattern(el, "Value"):
        return False
    if patterns.is_read_only(el):
        raise _read_only(el, verb, instead)
    return True


def type_text(
    el: TargetElement,
    text: str,
    *,
    clear: bool = True,
    keys: bool = False,
    on_password: Callable[[], None] | None = None,
) -> str:
    """Enter text; returns ``"value"`` (ValuePattern) or ``"keys"`` (keyboard input)."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        focus(el)
        with wpf_input_guard(el, on_password):
            focused = _wpf_keyboard_target(el)
            if focused.is_password and on_password is not None:
                on_password()
            if not keys and not focused.is_password:
                try:
                    if focused.ref == el.ref and "Value" in _wpf_patterns(el):
                        if _wpf_read(el, "is_read_only", "Value"):
                            raise _read_only(el, "type into", _SEND_KEYS_ANYWAY)
                        value = text if clear else str(_wpf_read(el, "value", "Value")) + text
                        _wpf_act(el, "set_value", "Value", value)
                        return "value"
                    if focused.ref != el.ref:
                        peer = WpfElement(el.client, focused.ref, el.process_id).as_uia()
                        if _can_set_value(peer, "type into", _SEND_KEYS_ANYWAY):
                            patterns.set_value(
                                peer, text if clear else patterns.get_value(peer) + text
                            )
                            return "value"
                except (NoUiaPeerError, InspectorError, UIAError):
                    log.debug("Focused element has no usable ValuePattern; falling back to keys")
            _note_element(el)
            input.press("Ctrl+A Delete" if clear else "Ctrl+End")
            _note_element(el)
            input.type_text(text)
        return "keys"
    el = uia_of(el)
    if (
        not keys
        and _can_set_value(el, "type into", _SEND_KEYS_ANYWAY)
        and (clear or not is_password(el))
    ):
        try:
            patterns.set_value(el, text if clear else patterns.get_value(el) + text)
            return "value"
        except UIAError:
            log.debug("ValuePattern.SetValue failed; falling back to keys")
    focus(el)
    # Appending needs the caret at the end: SetValue and focus changes can leave it at the start.
    _keyboard_target(el)
    _note_element(el)
    input.press("Ctrl+A Delete" if clear else "Ctrl+End")
    _keyboard_target(el)
    _note_element(el)
    input.type_text(text)
    return "keys"


def clear(el: TargetElement) -> None:
    """Remove all text from an edit control."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        if not is_password(el) and "Value" in _wpf_patterns(el):
            if _wpf_read(el, "is_read_only", "Value"):
                raise _read_only(el, "clear", "")
            _wpf_act(el, "set_value", "Value", "")
            return
        focus(el)
        _wpf_keyboard_target(el)
        _note_element(el)
        input.press("Ctrl+A Delete")
        return
    el = uia_of(el)
    if _can_set_value(el, "clear"):
        try:
            patterns.set_value(el, "")
            return
        except UIAError:
            log.debug("ValuePattern.SetValue failed; falling back to keys")
    focus(el)
    _keyboard_target(el)
    _note_element(el)
    input.press("Ctrl+A Delete")


def press(el: TargetElement, keys: str) -> None:
    """Focus the element and press key combinations such as ``"Ctrl+S"``."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        focus(el)
        _wpf_keyboard_target(el)
        _note_element(el)
        input.press(keys)
        return
    el = uia_of(el)
    focus(el)
    _keyboard_target(el)
    _note_element(el)
    input.press(keys)


def get_text(el: TargetElement) -> str:
    """Return text, treating unavailable elements as empty."""
    __tracebackhide__ = True
    try:
        return _get_text(el)
    except UIAError as exc:
        if exc.element_gone:
            return ""
        raise


def _row_text(el: TargetElement) -> str | None:
    """The cells of a grid row as ``A-1001 | Open``; ``None`` for an item without cells.

    The UIA name of such a row is often only the .NET type of the object it shows.
    """
    __tracebackhide__ = True
    try:
        cells = [c for c in uia_of(el).children() if patterns.has_pattern(c, "GridItem")]
        return " | ".join(get_text(cell).strip() for cell in cells) if cells else None
    except (UIAError, ActionError, InspectorError):
        return None


def _get_text(el: TargetElement) -> str:
    """The element's text: its value, document text or UIA name; the cells of a grid row."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        available = _wpf_patterns(el)
        password = is_password(el)
        if "Value" in available and not password:
            return str(_wpf_read(el, "value", "Value"))
        if "Text" in available and not password:
            return str(_wpf_read(el, "document_text", "Text"))
        types = (el.ref.type.full_name, *el.ref.type.base_types)
        row = any(name.endswith(".DataGridRow") for name in types)
        return (_row_text(el) if row else None) or el.name
    el = uia_of(el)
    if patterns.has_pattern(el, "Value") and not is_password(el):
        return patterns.get_value(el)
    if patterns.has_pattern(el, "Text") and not is_password(el):
        return patterns.document_text(el)
    return (_row_text(el) if el.control_type == "DataItem" else None) or el.name


def get_value(el: TargetElement) -> str:
    __tracebackhide__ = True
    if is_password(el):
        raise ActionError(
            f"Couldn't read the password in {_short(el)}. "
            f"Check the result without reading the password.",
            code="passwordValue",
        )
    if isinstance(el, WpfElement):
        return str(_wpf_read(el, "value", "Value"))
    el = uia_of(el)
    return patterns.get_value(el)


def combo_value(el: TargetElement) -> str:
    """A combo box's text, or its selected item (empty for none) when it has no edit part."""
    __tracebackhide__ = True
    typed = (
        "Value" in _wpf_patterns(el)
        if isinstance(el, WpfElement)
        else patterns.has_pattern(el, "Value")
    )
    if typed:
        return get_value(el)
    chosen = selected_items(el)
    return chosen[0] if chosen else ""


# -- state ----------------------------------------------------------------------------------------


def _new_dialog(el: TargetElement, previous: set[int]) -> str | None:
    __tracebackhide__ = True
    for hwnd in win32.top_level_windows({el.process_id}):
        if hwnd not in previous and win32.is_dialog_window(hwnd):
            return win32.window_text(hwnd) or "Untitled"
    return None


def set_checked(
    el: TargetElement, checked: bool, *, mode: InputMode = "pattern", timeout: float | None = None
) -> None:
    """Toggle a check box or toggle button until it reaches the requested state."""
    __tracebackhide__ = True
    if mode == "mouse":
        if is_checked(el) == checked:
            return
        windows = set(win32.top_level_windows({el.process_id}))
        click(el, mode="mouse")
        deadline = time.monotonic() + (runtime.get_config().timeout if timeout is None else timeout)
        while is_checked(el) != checked:
            dialog = _new_dialog(el, windows)
            if dialog is not None:
                raise ActionError(
                    f"Could not change {_short(el)} because a dialog opened. "
                    f"Close it and retry.\nDetails: dialog {dialog!r}."
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ActionError(
                    f"Couldn't change {_short(el)}. Check whether a dialog opened and retry."
                )
            time.sleep(min(waits.POLL_INTERVAL, remaining))
        return
    if isinstance(el, WpfElement):
        target_name = "On" if checked else "Off"
        for _ in range(3):
            if _wpf_read(el, "toggle_state", "Toggle") == target_name:
                return
            windows = set(win32.top_level_windows({el.process_id}))
            try:
                _wpf_act(el, "toggle", "Toggle")
            except (InspectorError, UIAError) as exc:
                cause: BaseException | None = exc
                seen: set[int] = set()
                while cause is not None and id(cause) not in seen:
                    seen.add(id(cause))
                    if isinstance(cause, InspectorDeadlineError) or (
                        isinstance(cause, InspectorError) and cause.code == "dispatcherUnavailable"
                    ):
                        break
                    cause = cause.__cause__
                if isinstance(cause, InspectorDeadlineError) or (
                    isinstance(cause, InspectorError) and cause.code == "dispatcherUnavailable"
                ):
                    dialog = _new_dialog(el, windows)
                    if dialog is not None:
                        raise ActionError(
                            f"Could not change {_short(el)} because a dialog opened. "
                            f"Close it and retry.\nDetails: dialog {dialog!r}."
                        ) from exc
                raise
        if _wpf_read(el, "toggle_state", "Toggle") != target_name:
            raise ActionError(
                f"Couldn't change {_short(el)} to {target_name}. Check the control and retry."
            )
        return
    el = uia_of(el)
    target = ToggleState.On if checked else ToggleState.Off
    for _ in range(3):
        if patterns.toggle_state(el) == target:
            return
        patterns.toggle(el)
    if patterns.toggle_state(el) != target:
        raise ActionError(
            f"Couldn't change {_short(el)} to {target.name}. Check the control and retry."
        )


def is_checked(el: TargetElement) -> bool:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        return _wpf_read(el, "toggle_state", "Toggle") == "On"
    el = uia_of(el)
    return patterns.toggle_state(el) == ToggleState.On


def toggle(el: TargetElement, *, mode: InputMode = "pattern", timeout: float | None = None) -> None:
    __tracebackhide__ = True
    if mode == "mouse":
        set_checked(el, not is_checked(el), mode=mode, timeout=timeout)
        return
    if isinstance(el, WpfElement):
        _wpf_act(el, "toggle", "Toggle")
        return
    el = uia_of(el)
    patterns.toggle(el)


def select_self(el: TargetElement) -> None:
    """Select the element itself (a radio button, list item or tab)."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        _wpf_act(el, "select", "SelectionItem")
        return
    el = uia_of(el)
    patterns.select_item(el)


def is_selected(el: TargetElement) -> bool:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        return bool(_wpf_read(el, "is_selected", "SelectionItem"))
    el = uia_of(el)
    return patterns.is_selected(el)


def _wpf_expand_collapse_mouse(el: WpfElement, *, expanded: bool) -> None:
    __tracebackhide__ = True
    state = _wpf_read(el, "expand_state", "ExpandCollapse")
    if state == ("Expanded" if expanded else "Collapsed"):
        return
    roles = {"ComboBox": "comboDropDown", "TreeItem": "treeItemExpander", "Group": "expanderToggle"}
    role = roles.get(el.control_type)
    if role is None:
        raise ActionError(
            f"Couldn't click {_short(el)} because it has no "
            f"visible area. Make it visible and retry."
        )
    _wpf_mouse_click(el, role=role)


def expand(el: TargetElement, *, mode: InputMode = "pattern") -> None:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        if mode == "mouse":
            _wpf_expand_collapse_mouse(el, expanded=True)
            return
        _wpf_act(el, "expand", "ExpandCollapse")
        return
    el = uia_of(el)
    patterns.expand(el)


def collapse(el: TargetElement, *, mode: InputMode = "pattern") -> None:
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        if mode == "mouse":
            _wpf_expand_collapse_mouse(el, expanded=False)
            return
        _wpf_act(el, "collapse", "ExpandCollapse")
        return
    el = uia_of(el)
    patterns.collapse(el)


def is_expanded(el: TargetElement) -> bool:
    """Whether the element reports the Expanded state (False when it has no such state)."""
    __tracebackhide__ = True
    try:
        if isinstance(el, WpfElement):
            return _wpf_read(el, "expand_state", "ExpandCollapse") == "Expanded"
        return patterns.expand_state(uia_of(el)) == ExpandCollapseState.Expanded
    except (ActionError, UIAError):
        return False


def _grid_selection(
    el: TargetElement, rows: list[GridRow] | None = None, *, for_removal: bool = False
) -> dict[str, list[TargetElement]]:
    """Group selected rows and cells by row identity without reading every cell."""
    __tracebackhide__ = True
    row_elements: dict[str, UIAElement] = {}
    known = rows is None and (
        _is_long_grid(el) or _data_range(el, patterns.grid_size(el)[0]) is not None
    )
    if not known:
        for row in rows if rows is not None else grid_data_rows(el):
            row_elements[row.element.runtime_id] = row.element
    selected: dict[str, list[TargetElement]] = {}
    for item in patterns.selection(el):
        try:
            row_id = item.runtime_id
            if known:
                # Every row but the placeholder holds data, so the selection says which they are.
                row = item if item.control_type == "DataItem" else item.parent()
                if row is None or row.name in _PLACEHOLDERS:
                    continue
                row_id = row.runtime_id
                row_elements[row_id] = row
            elif row_id not in row_elements:
                parent = item.parent()
                row_id = parent.runtime_id if parent is not None else ""
            if row_id in row_elements:
                selected.setdefault(row_id, []).append(item)
        except UIAError as exc:
            if not exc.element_gone:
                raise
    if for_removal:
        for row_id in selected:
            row = row_elements[row_id]
            if is_selected(row):
                selected[row_id] = [row]
    return selected


def selected_items(el: TargetElement) -> list[str]:
    """Names of the selected items of a list-like element."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        available = _wpf_patterns(el)
        if "Selection" not in available:
            if "SelectionItem" in available:
                return [el.name] if is_selected(el) else []
            raise ActionError(
                f"Couldn't read the selection in {_short(el)}. Check that it supports selection."
            )
        count = int(str(_wpf_read(el, "selection_count", "Selection")))
        return [
            str(_wpf_read(el, f"selection_name_{index}", "Selection")) for index in range(count)
        ]
    if _is_grid(el):
        if _is_long_grid(el):
            return [item.name for item in patterns.selection(el)]
        rows = grid_data_rows(el)
        selected = _grid_selection(el, rows)
        return [row.text for row in rows if row.element.runtime_id in selected]
    el = uia_of(el)
    if patterns.has_pattern(el, "Selection"):
        return [item.name for item in patterns.selection(el)]
    if patterns.has_pattern(el, "SelectionItem"):
        return [el.name] if patterns.is_selected(el) else []
    if el.control_type == "ComboBox" and patterns.has_pattern(el, "Value"):
        # Windows Forms: the combo box says only what it shows.
        shown = patterns.get_value(el)
        return [shown] if shown else []
    raise ActionError(
        f"Couldn't read the selection in {_short(el)}. Check that it supports selection."
    )


# -- selecting items ------------------------------------------------------------------------------

Item = str | int | re.Pattern[str]


def _describe_item(item: Item) -> str:
    __tracebackhide__ = True
    if isinstance(item, str):
        return quote(item)
    if isinstance(item, int):
        return f"#{item}"
    return f"/{item.pattern}/"


def _item_matches(item: str | re.Pattern[str], name: str) -> bool:
    __tracebackhide__ = True
    return item == name if isinstance(item, str) else item.search(name) is not None


def _item_not_found(
    el: UIAElement, item: Item, available: list[UIAElement]
) -> ElementNotFoundError:
    __tracebackhide__ = True
    names = ", ".join(quote(a.name) for a in available[:MAX_LISTED_ITEMS]) or "none"
    short = _short(el)
    return ElementNotFoundError(
        Diagnostic(
            kind="not_found",
            message=f"No item {_describe_item(item)} in {short} (available: {names})",
            locator=f"select({_describe_item(item)})",
            searched_in=short,
            match_count=0,
            candidates=tuple(Candidate(a.info(), 0, ()) for a in available[:MAX_LISTED_ITEMS]),
        )
    )


def _popup_roots(el: UIAElement) -> list[UIAElement]:
    __tracebackhide__ = True
    roots: list[UIAElement] = []
    for hwnd in win32.top_level_windows({el.process_id}):
        try:
            window = element.from_handle(hwnd)
            if window.class_name == "Popup" or window.control_type == "Menu":
                roots.append(window)
        except UIAError:
            continue
    return roots


def _combo_items(combo: UIAElement) -> list[UIAElement]:
    __tracebackhide__ = True
    locator = Locator(control_type="ListItem")
    items = query_all(combo, locator)
    if items:
        return items
    for popup in _popup_roots(combo):
        items.extend(query_all(popup, locator))
    return items


def _select_in_combo(el: UIAElement, item: Item) -> None:
    __tracebackhide__ = True
    patterns.expand(el)
    try:
        items = waits.wait_until(
            lambda: _combo_items(el) or None,
            _STABLE_TIMEOUT,
            description=f"the items of {_short(el)}",
        )
    except waits.WaitTimeoutError:
        items = []
    if isinstance(item, int):
        chosen = items[item] if 0 <= item < len(items) else None
    else:
        chosen = next((i for i in items if _item_matches(item, i.name)), None)
    try:
        if chosen is None:
            raise _item_not_found(el, item, items)
        patterns.select_item(chosen)
    finally:
        if patterns.expand_state(el) == ExpandCollapseState.Expanded:
            patterns.collapse(el)


def select_in_combo(el: TargetElement, item: Item, *, mode: InputMode = "pattern") -> None:
    """Select an item of a combo box (even one that does not report the ``ComboBox`` type)."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        _wpf_select(el, item, mode=mode, combo=True)
        return
    el = uia_of(el)
    _select_in_combo(el, item)


def combo_item_names(el: TargetElement) -> list[str]:
    """Names of a combo box's items."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        # Item peer reads work with the dropdown closed; open only if unavailable.
        try:
            return _wpf_item_names(el)
        except UIAError as error:
            if error.read_status != "unavailable":
                raise
        was_expanded = _wpf_read(el, "expand_state", "ExpandCollapse") == "Expanded"
        if not was_expanded:
            expand(el)
        try:
            return _wpf_item_names(el)
        finally:
            if not was_expanded and _wpf_read(el, "expand_state", "ExpandCollapse") == "Expanded":
                collapse(el)
    el = uia_of(el)
    was_expanded = patterns.expand_state(el) == ExpandCollapseState.Expanded
    if not was_expanded:
        patterns.expand(el)
    try:
        try:
            items = waits.wait_until(
                lambda: _combo_items(el) or None,
                _STABLE_TIMEOUT,
                description=f"the items of {_short(el)}",
            )
        except waits.WaitTimeoutError:
            items = []
        return [item.name for item in items]
    finally:
        if not was_expanded and patterns.expand_state(el) == ExpandCollapseState.Expanded:
            patterns.collapse(el)


def listed_item_names(el: TargetElement) -> list[str]:
    """Names of the items of a list, tree or tab control that are currently realized."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        from wintestkit.engine.wpf_resolve import query

        return [
            str(_wpf_read(c, "name"))
            for t in _ITEM_TYPES
            for c in query(el, Locator(control_type=t))
        ]
    el = uia_of(el)
    return [c.name for t in _ITEM_TYPES for c in query_all(el, Locator(control_type=t))]


def _find_listed_item(el: UIAElement, item: str | re.Pattern[str]) -> UIAElement | None:
    """Find an item among the realized children, then ask a virtualized container for it."""
    __tracebackhide__ = True
    for item_type in _ITEM_TYPES:
        for candidate in query_all(el, Locator(control_type=item_type)):
            if _item_matches(item, candidate.name):
                return candidate.as_live()
    if isinstance(item, str) and patterns.has_pattern(el, "ItemContainer"):
        found = patterns.find_item_by_property(el, None, "Name", item)
        if found is not None:
            _realize_found(found)
            return found
    return None


def _realize_found(item: UIAElement) -> None:
    """Have a virtualized container make the item it named, unless it has done so already."""
    __tracebackhide__ = True
    if patterns.has_pattern(item, "VirtualizedItem"):
        patterns.realize(item)


def _item_by_index(el: UIAElement, index: int) -> UIAElement | None:
    __tracebackhide__ = True
    if index < 0:
        return None
    if _is_grid(el):
        rows = grid_data_rows(el, index + 1)
        return rows[index].element if index < len(rows) else None
    if patterns.has_pattern(el, "ItemContainer"):
        current: UIAElement | None = None
        for _ in range(index + 1):
            current = patterns.find_item_by_property(el, current, None, None)
            if current is None:
                return None
        return current
    realized = [c for t in _ITEM_TYPES for c in query_all(el, Locator(control_type=t))]
    return realized[index].as_live() if index < len(realized) else None


def _wpf_item_names(el: WpfElement, *, limit: int | None = None) -> list[str]:
    __tracebackhide__ = True
    count = int(str(_wpf_read(el, "item_count")))
    return [str(_wpf_read(el, f"item_name_{i}")) for i in range(min(count, limit or count))]


def _wpf_item_not_found(el: WpfElement, item: Item) -> ElementNotFoundError:
    __tracebackhide__ = True
    names = ", ".join(quote(name) for name in _wpf_item_names(el, limit=MAX_LISTED_ITEMS)) or "none"
    short = _short(el)
    return ElementNotFoundError(
        Diagnostic(
            kind="not_found",
            message=f"No item {_describe_item(item)} in {short} (available: {names})",
            locator=f"select({_describe_item(item)})",
            searched_in=short,
            match_count=0,
            candidates=(),
        )
    )


def _wpf_realize(el: WpfElement, item: Item) -> WpfElement:
    """Realize one item of a container and return its element."""
    __tracebackhide__ = True
    from wintestkit.engine.wpf_query import UnsupportedQuery, predicate
    from wintestkit.errors import InvalidLocatorError

    if isinstance(item, int):
        match = ItemMatch("index", index=item) if 0 <= item <= 9999 else None
    else:
        try:
            match = ItemMatch.from_json(predicate((PathSegment("uia", "name"),), item).to_json())
        except UnsupportedQuery as error:
            raise InvalidLocatorError(
                f"Couldn't find the item in {_short(el)} with "
                f"this locator. Use a supported item locator.\nDetails: {error}"
            ) from error
    if match is None:
        raise _wpf_item_not_found(el, item)
    try:
        result = el.client.act_realize_item(
            el.ref, match, max_items=10000, timeout_ms=2000, deadline=operation_deadline(2)
        )
    except InspectorError as error:
        if error.code == "notFound":
            raise _wpf_item_not_found(el, item) from error
        _translate_wpf_error(error, "realizing item")
        raise
    return WpfElement(el.client, result.handle, el.process_id)


def _wpf_select(el: WpfElement, item: Item, *, mode: InputMode, combo: bool) -> None:
    __tracebackhide__ = True
    if combo:
        expand(el, mode=mode)
    try:
        chosen = _wpf_realize(el, item)
        if mode == "mouse":
            if combo:

                def ready() -> bool:
                    __tracebackhide__ = True
                    state = _polled_state(chosen)
                    return state.visible and not state.offscreen and state.click_point is not None

                waits.wait_until(ready, _STABLE_TIMEOUT, description="combo item to become visible")
            if _wpf_read(el, "control_type") == "DataGrid":
                try:
                    point = _wpf_mouse_target(chosen, "gridRowHeader")
                except ActionError:
                    _wpf_act(chosen, "select", "SelectionItem")
                else:
                    input.click(*point, button="left", count=1)
            else:
                _wpf_mouse_click(chosen)
        else:
            if "ScrollItem" in _wpf_patterns(chosen):
                _wpf_act(chosen, "scroll_into_view", "ScrollItem")
            _wpf_act(chosen, "select", "SelectionItem")
    finally:
        if combo and _wpf_read(el, "expand_state", "ExpandCollapse") == "Expanded":
            collapse(el, mode=mode)


def select(el: TargetElement, item: Item, *, mode: InputMode = "pattern") -> None:
    """Select an item of a combo box, list, grid, tree or tab control by name, regex or index."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        kind = str(_wpf_read(el, "control_type"))
        if kind != "ComboBox" and "Selection" not in _wpf_patterns(el):
            raise ActionError(
                f"Couldn't select an item in {_short(el)}. Check that it supports selection."
            )
        _wpf_select(el, item, mode=mode, combo=kind == "ComboBox")
        return
    if _is_grid(el):
        chosen = _row_element(_resolve_grid_row(el, item, single=True))
        if mode == "mouse":
            _click_item(el, chosen, ())
        else:
            _scroll_item(chosen)
            select_self(chosen)
        return
    el = uia_of(el)
    if el.control_type == "ComboBox":
        _select_in_combo(el, item)
        return
    if not patterns.has_pattern(el, "Selection"):
        raise ActionError(
            f"Couldn't select an item in {_short(el)}. Check that it supports selection."
        )
    chosen = _item_by_index(el, item) if isinstance(item, int) else _find_listed_item(el, item)
    if chosen is None:
        available = [c for t in _ITEM_TYPES for c in query_all(el, Locator(control_type=t))]
        raise _item_not_found(el, item, available)
    if patterns.has_pattern(chosen, "ScrollItem"):
        patterns.scroll_into_view(chosen)
    patterns.select_item(chosen)


# -- multi-selection ------------------------------------------------------------------------------

Items = Sequence[Item]
_CTRL = input.parse_modifiers("Ctrl")


def _unique_items(items: Items) -> list[Item]:
    __tracebackhide__ = True
    unique: dict[str, Item] = {}
    for item in items:
        unique.setdefault(_describe_item(item), item)
    return list(unique.values())


def _multi_container(el: TargetElement, count: int) -> None:
    """Refuse a container that cannot select several items."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        available = _wpf_patterns(el)
        kind = str(_wpf_read(el, "control_type"))
    else:
        uia = uia_of(el)
        available = {"Selection"} if patterns.has_pattern(uia, "Selection") else set[str]()
        kind = uia.control_type
    if kind == "ComboBox" or "Selection" not in available:
        raise ActionError(
            f"Couldn't select multiple items in {_short(el)}. "
            f"Use a control that supports multiple selection."
        )
    if count > 1 and not patterns.can_select_multiple(el):
        raise ActionError(
            f"Couldn't select multiple items in {_short(el)}. "
            f"Select one item at a time.\nDetails: CanSelectMultiple is false."
        )


def _resolve_item(el: TargetElement, item: Item, mode: InputMode) -> TargetElement:
    """The element of one item: an agent element for WPF mouse input, else its UIA peer.

    The agent has no add or remove selection verbs, so pattern input goes through the UIA tree.
    """
    __tracebackhide__ = True
    if _is_grid(el):
        return _row_element(_resolve_grid_row(el, item))
    if isinstance(el, WpfElement) and mode == "mouse":
        return _wpf_realize(el, item)
    uia = uia_of(el)
    chosen = _item_by_index(uia, item) if isinstance(item, int) else _find_listed_item(uia, item)
    if chosen is None:
        available = [c for t in _ITEM_TYPES for c in query_all(uia, Locator(control_type=t))]
        raise _item_not_found(uia, item, available)
    return chosen


@dataclass(frozen=True)
class _Entry:
    """An item of a selection: what tells it from the others and what a person calls it.

    Items are told apart by their names, which is the text of the cells for a grid row. In a long
    grid only the selected rows can be read, so its rows are told apart by their runtime ids.
    """

    key: str
    name: str = field(compare=False)


def _is_long_grid(el: TargetElement) -> bool:
    """Whether the grid has too many rows to read them all."""
    __tracebackhide__ = True
    from wintestkit.engine.table import MAX_TABLE_ROWS

    return _is_grid(el) and patterns.grid_size(uia_of(el))[0] > MAX_TABLE_ROWS


def _resolve_named_item(
    el: TargetElement, item: Item, mode: InputMode
) -> tuple[TargetElement, _Entry]:
    """The element of one item and what stands for it in the selection."""
    __tracebackhide__ = True
    if _is_grid(el):
        found = _resolve_grid_row(el, item)
        element = _row_element(found)
        if _is_long_grid(el):
            return element, _Entry(element.runtime_id, element.name)
        name = found.text if isinstance(found, GridRow) else _grid_row_text(el, element)
        return element, _Entry(name, name)
    chosen = _resolve_item(el, item, mode)
    return chosen, _Entry(chosen.name, chosen.name)


def _scroll_item(chosen: TargetElement) -> None:
    __tracebackhide__ = True
    if patterns.has_pattern(chosen, "ScrollItem"):
        patterns.scroll_into_view(chosen)


def _click_item(
    container: TargetElement, chosen: TargetElement, modifiers: tuple[int, ...]
) -> None:
    """Click an item with the mouse (a grid row at its row header)."""
    __tracebackhide__ = True
    if isinstance(chosen, WpfElement):
        if isinstance(container, WpfElement) and _wpf_read(container, "control_type") == "DataGrid":
            try:
                x, y = _wpf_mouse_target(chosen, "gridRowHeader")
            except ActionError:
                pass
            else:
                input.click(x, y, **_click_kwargs("left", 1, modifiers))
                return
        _wpf_mouse_click(chosen, modifiers=modifiers)
        return
    uia = uia_of(chosen)
    if uia.control_type == "DataItem":
        # The empty part of a grid row does not take clicks: use its row header, else a cell.
        cells = uia.children()
        header = next((c for c in cells if c.control_type == "HeaderItem"), None)
        uia = header or (cells[0] if cells else uia)
    _mouse_click(uia, modifiers=modifiers)


def _select_only(container: TargetElement, chosen: TargetElement, mode: InputMode) -> None:
    __tracebackhide__ = True
    if mode == "mouse":
        _click_item(container, chosen, ())
        return
    _scroll_item(chosen)
    select_self(chosen)


def _toggle_on(container: TargetElement, chosen: TargetElement, mode: InputMode) -> None:
    __tracebackhide__ = True
    if mode == "mouse":
        _click_item(container, chosen, _CTRL)
        return
    _scroll_item(chosen)
    patterns.add_to_selection(chosen)


def _toggle_off(container: TargetElement, chosen: TargetElement, mode: InputMode) -> None:
    __tracebackhide__ = True
    if mode == "mouse":
        _click_item(container, chosen, _CTRL)
        return
    _scroll_item(chosen)
    patterns.remove_from_selection(chosen)


def _selected_rows(el: TargetElement) -> list[UIAElement]:
    """The rows of a grid that are selected or have a selected cell, without the other rows."""
    __tracebackhide__ = True
    rows: list[UIAElement] = []
    for items in _grid_selection(el).values():
        item = uia_of(items[0])
        row = item if item.control_type == "DataItem" else item.parent()
        if row is not None:
            rows.append(row)
    return rows


def _selected_entries(el: TargetElement) -> list[_Entry]:
    """The selected items as ``_resolve_named_item`` describes them.

    That is the text of the cells for a grid row. The object tree names a selected row after its
    data object instead, so a grid is read through UI Automation, where its rows are found too.
    """
    __tracebackhide__ = True
    source = uia_of(el) if isinstance(el, WpfElement) and _is_grid(el) else el
    if _is_long_grid(source):
        return [_Entry(row.runtime_id, row.name) for row in _selected_rows(source)]
    return [_Entry(name, name) for name in selected_items(source)]


def _verify_selection(el: TargetElement, expected: Counter[_Entry], timeout: float) -> None:
    """Wait for the selection to equal ``expected``; ``ActionError`` naming both otherwise."""
    __tracebackhide__ = True
    try:
        waits.wait_until(
            lambda: Counter(_selected_entries(el)) == expected or None,
            timeout,
            description=f"the selection of {_short(el)}",
        )
    except waits.WaitTimeoutError:
        actual = [entry.name for entry in _selected_entries(el)]
        wanted = [entry.name for entry in expected.elements()]
        raise ActionError(
            f"Couldn't set the selection in {_short(el)}. Check the available items and retry.\n"
            f"Details: selected {actual}, expected {wanted}."
        ) from None


def select_items(
    el: TargetElement,
    items: Items,
    *,
    add: bool = False,
    mode: InputMode = "pattern",
    timeout: float = 2.0,
) -> None:
    """Select several items: replace the selection (``add=False``) or add to it.

    Pattern mode uses Select and AddToSelection, mouse mode a plain click and Ctrl+clicks. Fails
    with ``ActionError`` when the resulting selection differs from the requested one.
    """
    __tracebackhide__ = True
    unique = _unique_items(items)
    if not unique:
        raise ActionError("Give select() at least one item. Use clear_selection() to select none.")
    _multi_container(el, len(unique))
    expected = Counter(_selected_entries(el)) if add else Counter[_Entry]()
    for position, item in enumerate(unique):
        chosen, entry = _resolve_named_item(el, item, mode)
        if position == 0 and not add:
            _select_only(el, chosen, mode)
            expected = Counter({entry: 1})
        elif not is_selected(chosen):
            _toggle_on(el, chosen, mode)
            expected[entry] += 1
    _verify_selection(el, expected, timeout)


_MOUSE_DESELECT_LIMIT = 256


def _selection_ids(items: Sequence[TargetElement]) -> tuple[str, ...]:
    """Runtime ids of a fresh selection read; an item that vanished meanwhile is skipped."""
    __tracebackhide__ = True
    ids: list[str] = []
    for item in items:
        try:
            ids.append(item.runtime_id)
        except UIAError as exc:
            if not exc.element_gone:
                raise
    return tuple(ids)


def _selected_grid_row_targets(el: TargetElement, row: TargetElement) -> list[TargetElement]:
    """Read the current selection for one freshly resolved grid row."""
    __tracebackhide__ = True
    if is_selected(row):
        return [row]
    row_id = row.runtime_id
    targets: list[TargetElement] = []
    for selected in patterns.selection(el):
        try:
            parent = selected.parent()
            if selected.runtime_id == row_id or (
                parent is not None and parent.runtime_id == row_id
            ):
                targets.append(selected)
        except UIAError as exc:
            if not exc.element_gone:
                raise
    return targets


def deselect_items(
    el: TargetElement, items: Items, *, mode: InputMode = "pattern", timeout: float = 2.0
) -> None:
    """Remove items from the selection (RemoveFromSelection, or Ctrl+click in mouse mode)."""
    __tracebackhide__ = True
    unique = _unique_items(items)
    if not unique:
        raise ActionError(
            "Give deselect() at least one item. Use clear_selection() to clear the selection."
        )
    _multi_container(el, 1)
    expected = Counter(_selected_entries(el))
    grid = _is_grid(el)
    selected = _grid_selection(el, for_removal=True) if grid and mode != "mouse" else {}
    for item in unique:
        chosen, entry = _resolve_named_item(el, item, mode)
        if grid and mode == "mouse":
            removed = False
            previous: tuple[str, ...] | None = None
            for _ in range(_MOUSE_DESELECT_LIMIT):
                chosen = _resolve_item(el, item, mode)
                targets = _selected_grid_row_targets(el, chosen)
                current = _selection_ids(targets)
                # Stop when the last click changed nothing; _verify_selection reports it.
                if not targets or current == previous:
                    break
                previous = current
                _toggle_off(el, chosen, mode)
                removed = True
            if removed:
                expected[entry] -= 1
        else:
            targets = (
                selected.pop(chosen.runtime_id, [])
                if grid
                else ([chosen] if is_selected(chosen) else [])
            )
            for target in targets:
                _toggle_off(el, target, mode)
            if targets:
                expected[entry] -= 1
    _verify_selection(el, +expected, timeout)


def clear_selection(
    el: TargetElement, *, mode: InputMode = "pattern", timeout: float = 2.0
) -> None:
    """Deselect every selected item."""
    __tracebackhide__ = True
    _multi_container(el, 1)
    if mode == "mouse":
        previous: tuple[str, ...] | None = None
        for _ in range(_MOUSE_DESELECT_LIMIT):
            if _is_grid(el):
                rows = None if _is_long_grid(el) else grid_data_rows(el)
                selected = _grid_selection(el, rows, for_removal=True)
                chosen_items = (
                    _selected_rows(el)
                    if rows is None
                    else [row.element for row in rows if row.element.runtime_id in selected]
                )
                current = tuple(
                    value
                    for row in chosen_items
                    for value in (row.runtime_id, *_selection_ids(selected[row.runtime_id]))
                )
            else:
                chosen_items = patterns.selection(el)
                current = _selection_ids(chosen_items)
            # Stop when the last click changed nothing; _verify_selection reports it.
            if not chosen_items or current == previous:
                break
            previous = current
            try:
                _toggle_off(el, chosen_items[0], mode)
            except UIAError as exc:
                if not exc.element_gone:
                    raise
    else:
        chosen_items = (
            [item for items in _grid_selection(el, for_removal=True).values() for item in items]
            if _is_grid(el)
            else patterns.selection(el)
        )
        for chosen in chosen_items:
            try:
                _toggle_off(el, chosen, mode)
            except UIAError as exc:
                if not exc.element_gone:
                    raise
    _verify_selection(el, Counter[_Entry](), timeout)


# -- grid contents --------------------------------------------------------------------------------


def grid_headers(el: TargetElement) -> list[str]:
    """The column header names of a grid (empty when it exposes none)."""
    __tracebackhide__ = True
    try:
        names = [header.name for header in patterns.column_headers(el)]
        count, columns = patterns.grid_size(el)
        if len(names) >= columns and columns:
            names = names[:columns]
            if count:
                available = grid_visible_columns(el)
                if len(available) < columns:
                    return [names[index] for index in available]
        return names
    except (ActionError, UIAError):
        return []


def grid_visible_columns(el: TargetElement) -> list[int]:
    """Return GridPattern indexes for columns with cells, in visible order."""
    __tracebackhide__ = True
    count, columns = patterns.grid_size(el)
    if isinstance(el, WpfElement) or wpf_capable(el):
        try:
            managed = el if isinstance(el, WpfElement) else to_managed(uia_of(el))
            paths = [
                (PathSegment("property", f"Columns[{c}]"), PathSegment("property", "Visibility"))
                for c in range(columns)
            ]
            if paths:
                values, _ = managed.client.read(
                    managed.ref.object_id,
                    managed.ref.generation,
                    paths,
                    deadline=operation_deadline(2),
                )
                if len(values) == columns and all(item.value.status == "ok" for item in values):
                    return [
                        c for c, item in enumerate(values) if str(item.value.scalar) == "Visible"
                    ]
        except (InspectorError, UIAError, ActionError, ValueError, TypeError):
            pass
    if not count:
        return list(range(columns))
    try:
        headers = patterns.column_headers(el)
        if len(headers) >= columns and all(hasattr(header, "rect") for header in headers[:columns]):
            visible = [
                c
                for c, header in enumerate(headers[:columns])
                if not header.is_offscreen
                and header.rect is not None
                and not header.rect.is_empty()
            ]
            if len(visible) < columns:
                return visible
    except (ActionError, UIAError, AttributeError):
        pass
    available: list[int] = []
    for c in range(columns):
        try:
            if patterns.grid_item(el, 0, c) is not None:
                available.append(c)
        except UIAError as exc:
            if not exc.element_gone:
                raise
            available.append(c)
    return available


def grid_row_count(el: TargetElement) -> int:
    """Prefer the managed data count on disagreement: it excludes the new-item placeholder.

    GridPattern is authoritative when the agent is unavailable or agrees; a negative
    GridPattern count is invalid and falls back to the managed count or row enumeration.
    """
    __tracebackhide__ = True
    try:
        count, _ = patterns.grid_size(el)
    except (ActionError, UIAError):
        count = -1
    if isinstance(el, WpfElement) or wpf_capable(el):
        try:
            managed = el if isinstance(el, WpfElement) else to_managed(uia_of(el))
            actual = int(str(_wpf_read(managed, "data_row_count")))
            if actual >= 0:
                return actual if count != actual else count
        except (InspectorError, UIAError, ActionError, ValueError, TypeError):
            pass
    if count >= 0 and getattr(el, "framework_id", "") == "WPF":
        return count
    return len(grid_data_rows(el))


def grid_header_index(el: TargetElement, name: str) -> int | None:
    """Resolve a visible header to its underlying GridPattern column index."""
    __tracebackhide__ = True
    headers = grid_headers(el)
    if not name or name not in headers:
        return None
    count, columns = patterns.grid_size(el)
    index = headers.index(name)
    try:
        raw = [header.name for header in patterns.column_headers(el)]
        if len(raw) >= columns and name in raw[:columns]:
            candidate = raw.index(name)
            if not count or candidate in grid_visible_columns(el):
                return candidate
    except (ActionError, UIAError):
        pass
    if count:
        available = grid_visible_columns(el)
        if len(headers) == len(available):
            return available[index]
        if index not in available:
            return None
    return index if index < columns else None


def _is_grid(el: TargetElement) -> bool:
    """Whether selection uses grid rows rather than generic list items."""
    __tracebackhide__ = True
    if isinstance(el, WpfElement):
        return str(_wpf_read(el, "control_type")) == "DataGrid"
    return el.control_type == "DataGrid"


class _Grid:
    """What the rows of one grid share."""

    def __init__(self, el: TargetElement, columns: int) -> None:
        __tracebackhide__ = True
        self._el = el
        self.uia = uia_of(el)
        self.columns = columns
        #: The columns without readable cells.
        self.hidden: set[int] = set()

    @functools.cached_property
    def headers(self) -> list[str]:
        """The header name of each column; the names alone when the grid does not say which."""
        __tracebackhide__ = True
        names = grid_headers(self._el)
        visible = [column for column in range(self.columns) if column not in self.hidden]
        if not self.hidden or len(names) != len(visible):
            return names
        by_column = dict(zip(visible, names, strict=True))
        return [by_column.get(column, "") for column in range(self.columns)]


class GridRow:
    """A data row whose element, cells and display text are fetched on demand."""

    def __init__(self, raw_index: int, grid: _Grid) -> None:
        __tracebackhide__ = True
        self.raw_index = raw_index
        self._grid = grid
        self._element: UIAElement | None = None
        self._looked = False
        self._cells: dict[int, UIAElement] = {}
        self._texts: list[str] | None = None

    def found(self, element: UIAElement | None, cells: dict[int, UIAElement]) -> GridRow:
        """The same row with what was read to find it; ``None`` when its element is gone."""
        __tracebackhide__ = True
        self._element, self._cells, self._looked = element, cells, True
        return self

    @property
    def hidden(self) -> set[int]:
        __tracebackhide__ = True
        return self._grid.hidden

    @property
    def element(self) -> UIAElement:
        __tracebackhide__ = True
        if not self._looked:
            self._element = self._find_element()
            self._looked = True
        if self._element is None:
            raise ActionError(
                f"Couldn't read row {self.raw_index} in "
                f"{_short(self._grid.uia)}. Check that the row is available."
            )
        return self._element

    def _find_element(self) -> UIAElement | None:
        __tracebackhide__ = True
        column = next((c for c in range(self._grid.columns) if c not in self.hidden), 0)
        for _ in range(2):
            try:
                return self.cell(column).parent()
            except ActionError:
                pass
            except UIAError as exc:
                if not exc.element_gone:
                    raise
            self._cells.pop(column, None)
        return None

    @property
    def column_count(self) -> int:
        __tracebackhide__ = True
        return self._grid.columns

    def cell(self, column: int) -> UIAElement:
        """One cell, fetched on first use (the other cells are not touched)."""
        __tracebackhide__ = True
        found = self._cells.get(column)
        if found is None:
            try:
                found = patterns.grid_item(self._grid.uia, self.raw_index, column)
            except UIAError as exc:
                if not exc.element_gone:
                    raise
                raise ActionError(
                    f"Couldn't read row {self.raw_index}, column "
                    f"{column} in {_short(self._grid.uia)}. Check that the cell is available."
                ) from exc
            if found is None:
                raise ActionError(
                    f"Couldn't read column {column} in {_short(self._grid.uia)}. "
                    f"Check that the cell is available."
                )
            self._cells[column] = found
        return found

    @property
    def texts(self) -> list[str]:
        __tracebackhide__ = True
        if self._texts is None:
            self._texts = [self.cell_text(i) for i in range(self._grid.columns)]
        return self._texts

    def cell_text(self, column: int) -> str:
        """The text of a cell, empty for one that cannot be read; fails when the row is gone."""
        __tracebackhide__ = True
        if self._looked:
            _ = self.element
        if column in self.hidden:
            return ""
        text = self._read(column)
        if not text:
            _ = self.element
        return text

    def _read(self, column: int) -> str:
        __tracebackhide__ = True
        try:
            cell = self.cell(column)
            headers = self._grid.headers
            unnamed = column >= len(headers) or not headers[column]
            if unnamed:
                cell.get_property("IsPassword")
            return get_text(cell).strip()
        except ActionError:
            self.hidden.add(column)
            return ""
        except UIAError as exc:
            if not exc.element_gone:
                raise
            headers = self._grid.headers
            if column >= len(headers) or not headers[column]:
                self.hidden.add(column)
            return ""

    @property
    def text(self) -> str:
        __tracebackhide__ = True
        return " ".join(text for i, text in enumerate(self.texts) if i not in self.hidden)


_PLACEHOLDERS = ("{NewItemPlaceholder}", "NewItemPlaceholder")


def _data_range(el: TargetElement, count: int) -> range | None:
    """The indexes of the data rows of a WPF grid with ``count`` rows, asked in one request.

    ``None`` when the application cannot tell; each row has to be looked at then.
    """
    __tracebackhide__ = True
    if not (isinstance(el, WpfElement) or wpf_capable(el)):
        return None
    try:
        managed = el if isinstance(el, WpfElement) else to_managed(uia_of(el))
        values, _ = managed.client.read(
            managed.ref.object_id,
            managed.ref.generation,
            [
                (PathSegment("uia", "data_row_count"),),
                (
                    PathSegment("property", "Items"),
                    PathSegment("property", "NewItemPlaceholderPosition"),
                ),
            ],
            deadline=operation_deadline(2),
        )
        rows, placeholder = (item.value for item in values)
        if rows.status != "ok":
            return None
        data = int(str(rows.scalar))
    except (InspectorError, UIAError, ActionError, ValueError, TypeError):
        return None
    if data == count:
        return range(count)
    if data == count - 1 and placeholder.status == "ok":
        return {"AtEnd": range(data), "AtBeginning": range(1, count)}.get(str(placeholder.scalar))
    return None


def _managed_group_row(grid: WpfElement, row: UIAElement) -> bool | None:
    """Identify a WPF group item when the managed row can be mapped."""
    __tracebackhide__ = True
    try:
        rid, hwnd = runtime.managed_element_identity(row)
        mapping = grid.client.resolve(rid, hwnd, deadline=operation_deadline(2))
        if mapping.status != "exact" or mapping.object_ref is None:
            return None
        ref = mapping.object_ref
        values, _ = grid.client.read(
            ref.object_id,
            ref.generation,
            [(PathSegment("property", "Item"),)],
            deadline=operation_deadline(2),
        )
        value = values[0].value
        if value.status != "ok":
            return None
        info = value.type_info or (value.object_ref.type if value.object_ref else None)
        names = [value.runtime_type]
        if info is not None:
            names.extend(info.base_types)
        return any("CollectionViewGroup" in name for name in names)
    except (InspectorError, UIAError):
        return None


def _iter_grid_data_rows(el: TargetElement, limit: int | None = None) -> Iterator[GridRow]:
    """Data rows (no group headers or placeholders), stopping after ``limit`` when it is given.

    A WPF grid says which rows these are. In others each row is looked at, and named rows are
    checked until a readable nonempty cell is found. Without a limit, a grid beyond
    ``MAX_TABLE_ROWS`` rows is refused.
    """
    __tracebackhide__ = True
    from wintestkit.engine.table import MAX_TABLE_ROWS

    uia = uia_of(el)
    count, columns = patterns.grid_size(uia)
    if limit is None and count > MAX_TABLE_ROWS:
        raise ActionError(
            f"Couldn't read {_short(el)} because it has too "
            f"many rows. Read fewer rows.\nDetails: {count} rows; limit {MAX_TABLE_ROWS}."
        )
    if not columns or limit == 0:
        return
    grid = _Grid(el, columns)
    known = _data_range(el, count)
    if known is not None:
        grid.hidden.update(set(range(columns)).difference(grid_visible_columns(el)))
        for index in known[:limit]:
            yield GridRow(index, grid)
        return
    found = 0
    for index in range(count):
        for attempt in range(2):
            try:
                first_column = next(
                    (
                        c
                        for c in range(columns)
                        if (first := patterns.grid_item(uia, index, c)) is not None
                    ),
                    None,
                )
                if first_column is None or first is None:
                    break
                row = first.parent()
                if row is None or row.control_type in ("Group", "Header", "HeaderItem"):
                    break
                if row.class_name in ("GroupItem", "DataGridColumnHeader"):
                    break
                if row.framework_id == "WPF" and row.class_name and row.class_name != "DataGridRow":
                    break
                if row.name in _PLACEHOLDERS:
                    break
                candidate = GridRow(index, grid).found(row, {first_column: first})
                managed_group = _managed_group_row(el, row) if isinstance(el, WpfElement) else None
                if managed_group is True or (
                    managed_group is None
                    and not isinstance(el, WpfElement)
                    and row.name
                    and not any(candidate.cell_text(c) for c in range(columns))
                ):
                    break
                yield candidate
                found += 1
                break
            except UIAError as exc:
                if not exc.element_gone:
                    raise
                if attempt == 1:
                    if isinstance(el, WpfElement):
                        yield GridRow(index, grid).found(None, {})
                        found += 1
                    break
        if limit is not None and found >= limit:
            break


def grid_data_rows(el: TargetElement, limit: int | None = None) -> list[GridRow]:
    """Read data rows, excluding group headers and placeholders."""
    __tracebackhide__ = True
    return list(_iter_grid_data_rows(el, limit))


#: How many values the inspector reads in one request.
_VALUES_AT_ONCE = 32


#: Values that a text column shows as they are.
_SHOWN_AS_IS = frozenset(
    f"System.{name}" for name in ("String", "Int16", "Int32", "Int64", "Byte", "Boolean", "Guid")
)


def _texts_behind(
    el: TargetElement, column: int, rows: Sequence[int], deadline: float
) -> list[str] | None:
    """The texts of a WPF text column in the grid's ``rows``, read without showing the rows.

    ``None`` when the application can't tell, or when a converter, a format or another kind of
    column makes a different text of the values.
    """
    __tracebackhide__ = True
    if not (isinstance(el, WpfElement) or wpf_capable(el)):
        return None

    def path(*names: str) -> tuple[PathSegment, ...]:
        __tracebackhide__ = True
        return tuple(PathSegment("property", name) for name in names)

    try:
        managed = el if isinstance(el, WpfElement) else to_managed(uia_of(el))

        def read(paths: list[tuple[PathSegment, ...]]) -> list[Any]:
            __tracebackhide__ = True
            values, _ = managed.client.read(
                managed.ref.object_id, managed.ref.generation, paths, deadline=operation_deadline(2)
            )
            return [item.value for item in values]

        one = f"Columns[{column}]"
        shown_by, bound_to, *changed_by = read(
            [
                path(one),
                path(one, "Binding", "Path", "Path"),
                path(one, "Binding", "Converter"),
                path(one, "Binding", "StringFormat"),
            ]
        )
        kind = shown_by.object_ref.type.full_name if shown_by.object_ref is not None else ""
        member = str(bound_to.scalar)
        if (
            kind != "System.Windows.Controls.DataGridTextColumn"
            or bound_to.status != "ok"
            or not re.fullmatch(r"\w+(\.\w+)*", member)
            or not all(_is_null(value) for value in changed_by)
        ):
            return None
        found: list[str] = []
        for start in range(0, len(rows), _VALUES_AT_ONCE):
            if time.monotonic() >= deadline:
                return None
            for value in read(
                [
                    path(f"Items[{row}]", *member.split("."))
                    for row in rows[start : start + _VALUES_AT_ONCE]
                ]
            ):
                if _is_null(value):
                    found.append("")
                elif value.status == "ok" and value.runtime_type in _SHOWN_AS_IS:
                    found.append(str(value.scalar))
                else:
                    return None
        return found
    except (InspectorError, UIAError, ActionError, ValueError, TypeError):
        return None


def _is_null(value: Any) -> bool:
    __tracebackhide__ = True
    return value.status == "ok" and value.scalar is None and value.object_ref is None


def find_grid_row(
    el: TargetElement, column: int, matches: Callable[[str], bool], limit: int, seconds: float
) -> int | None:
    """The index among the data rows of the first one whose cell ``matches``; ``None`` if none.

    In a long WPF grid the values behind the cells are read first, which takes a hundredth of
    the time that showing every row does. The cell of the row found that way is still read.
    """
    __tracebackhide__ = True
    deadline = time.monotonic() + seconds
    if _is_long_grid(el) and _data_range(el, patterns.grid_size(el)[0]) is not None:
        rows = grid_data_rows(el, limit)
        texts = _texts_behind(el, column, [row.raw_index for row in rows], deadline)
        if texts is not None:
            likely = next((index for index, text in enumerate(texts) if matches(text)), None)
            if likely is None or matches(get_text(rows[likely].cell(column))):
                return likely
    for index, row in enumerate(_iter_grid_data_rows(el, limit)):
        if matches(get_text(row.cell(column))):
            return index
        if time.monotonic() >= deadline:
            raise ActionError(
                f"Couldn't search all rows of {_short(el)} in {seconds:g} s. "
                "Filter the grid first, use row(i), or wait longer with timeout=.\n"
                f"Details: read {index + 1} of {patterns.grid_size(el)[0]} rows."
            )
    return None


def _resolve_grid_row(
    el: TargetElement, item: Item, *, single: bool = False
) -> GridRow | UIAElement:
    """The row of one item, or only its element when a long grid was searched by name."""
    __tracebackhide__ = True
    grid = uia_of(el)
    count = patterns.grid_size(grid)[0]
    from wintestkit.engine.table import MAX_TABLE_ROWS

    # Virtualized grids can locate a named item without realizing every preceding row.
    if (
        count > MAX_TABLE_ROWS
        and isinstance(item, str)
        and patterns.has_pattern(grid, "ItemContainer")
    ):
        found = patterns.find_item_by_property(grid, None, "Name", item)
        if found is not None:
            _realize_found(found)
            return found
    limit = item + 1 if isinstance(item, int) and item >= 0 else count + 1
    rows: list[GridRow] = []
    for row in _iter_grid_data_rows(el, limit):
        rows.append(row)
        if isinstance(item, int):
            matched = len(rows) - 1 == item
        else:
            matched = _item_matches(item, row.text) or any(
                _item_matches(item, text) for text in row.texts
            )
        if matched:
            return row
    if single:
        available = [c for t in _ITEM_TYPES for c in query_all(grid, Locator(control_type=t))]
        raise _item_not_found(grid, item, available)
    shown = ", ".join(quote(row.text[:120]) for row in rows[:10]) or "none"
    if len(rows) > 10:
        shown += f", ... {len(rows) - 10} more"
    raise ActionError(
        f"Couldn't find row {_describe_item(item)} in "
        f"{_short(el)}. Check the row name or number.\nDetails: available: {shown}"
    )


def _row_element(found: GridRow | UIAElement) -> UIAElement:
    __tracebackhide__ = True
    return found.element if isinstance(found, GridRow) else found


def _grid_row_text(el: TargetElement, chosen: UIAElement) -> str:
    __tracebackhide__ = True
    for row in grid_data_rows(el):
        if row.element.same_as(chosen):
            return row.text
    raise ActionError(
        f"Couldn't read the selected row in {_short(el)} "
        f"because it is unavailable. Select it again and retry."
    )


def read_grid(el: TargetElement, columns: Sequence[int] | None = None) -> list[list[str]]:
    """Read cell texts of data rows, excluding group headers and placeholders."""
    __tracebackhide__ = True
    rows = grid_data_rows(el)
    if rows and columns is None:
        _ = rows[0].texts
    return [
        [
            row.cell_text(column)
            for column in (range(row.column_count) if columns is None else columns)
            if columns is not None or column not in row.hidden
        ]
        for row in rows
    ]
