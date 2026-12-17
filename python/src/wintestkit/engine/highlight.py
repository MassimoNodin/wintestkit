"""Select the closest outlineable element for highlighting."""

from __future__ import annotations

from wintestkit.backends.element import TargetElement, WpfElement
from wintestkit.errors import ActionError
from wintestkit.uia.element import Rect, UIAElement


def bounds(element: TargetElement) -> Rect | None:
    """The element's visible on-screen rectangle; ``None`` when it has none."""
    rect = element.visible_rect if isinstance(element, WpfElement) else element.rect
    if rect is None and isinstance(element, UIAElement):
        rect = _window_rect(element)
    return None if rect is None or rect.is_empty() else rect


def outline(element: TargetElement) -> tuple[Rect, TargetElement | None]:
    """Return the bounds and, if needed, the ancestor that supplied them."""
    current: TargetElement | None = element
    seen: set[str] = set()
    for _ in range(100):
        if current is None:
            break
        identity = current.runtime_id
        if identity and identity in seen:
            break
        if identity:
            seen.add(identity)
        rect = bounds(current)
        if rect is not None:
            return rect, None if current is element else current
        current = current.parent()
    raise ActionError(
        f"Couldn't highlight the element. Bring it into view and try "
        f"again.\nDetails: {element.info().short()} has no on-screen "
        f"rectangle."
    )


def _window_rect(element: UIAElement) -> Rect | None:
    import ctypes

    from wintestkit.uia import win32

    handle = element.native_window_handle
    if handle and win32.IsWindowVisible(handle):
        box = win32.RECT()
        if win32.GetWindowRect(handle, ctypes.byref(box)):
            rect = Rect(box.left, box.top, box.right - box.left, box.bottom - box.top)
            return None if rect.is_empty() else rect
    return None
