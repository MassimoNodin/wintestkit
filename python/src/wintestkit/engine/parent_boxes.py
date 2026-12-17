"""Show an object inside its parents: read their bounds and keep their boxes on screen.

``engine.box_layout`` decides what is drawn and ``engine.overlay`` draws it. Both are imported when
boxes are first shown, because the server starts without loading UI Automation.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from wintestkit.backends.element import TargetElement
    from wintestkit.engine.box_layout import Box, Level, Name
    from wintestkit.engine.overlay import BoxesOverlay

log = logging.getLogger("wintestkit.parent_boxes")

#: Reading the bounds of a whole chain may not hold up the Spy's other requests for longer.
READ_BUDGET = 3.0


@dataclass(frozen=True, slots=True)
class Member:
    """An object of the chain whose bounds are read again whenever its window moves."""

    name: Name
    element: TargetElement
    selected: bool = False
    node_id: str = ""


class ParentBoxes:
    """The boxes on screen: those of at most one selected object.

    Showing and hiding come from different threads, and reading the bounds of a busy application
    takes time. Each request therefore takes a turn, and one whose turn has passed draws nothing.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turn = 0
        self._overlay: BoxesOverlay | None = None

    def take_turn(self) -> int:
        with self._lock:
            self._turn += 1
            return self._turn

    def show(
        self,
        turn: int,
        members: Sequence[Member],
        window: int,
        thickness: int,
        on_changed: Callable[[tuple[Box, ...]], None] = lambda boxes: None,
    ) -> tuple[Box, ...] | None:
        """Outline the members (outermost first) in ``window``; returns the boxes it drew.

        Members without an on-screen area are skipped. The boxes stay until ``hide`` or the next
        ``show``, follow the window, and are read again once it has moved or changed size:
        ``on_changed`` then gets the new ones, on another thread. Returns ``None``, and draws
        nothing, when another request has taken over.
        """
        from wintestkit.uia import win32

        if turn != self._turn:
            return None
        # A minimized window has no bounds to read; the overlay asks again when it is restored.
        anchor = win32.window_rect(window)
        minimized = bool(win32.IsIconic(window))
        levels = [] if minimized else self._read(turn, members)
        picture = None
        if anchor is not None and (levels or minimized):
            from wintestkit.engine.overlay import draw_boxes

            picture = draw_boxes(levels or [], window, anchor, thickness)
        with self._lock:
            if turn != self._turn:
                return None
            if picture is None:
                self._close()
                return ()
            if self._overlay is None:
                from wintestkit.engine.overlay import BoxesOverlay

                self._overlay = BoxesOverlay()
            self._overlay.show(
                picture, lambda: self._read_again(turn, members, window, thickness, on_changed)
            )
            return picture.boxes

    def hide(self, turn: int | None = None) -> bool:
        """Take the boxes off the screen; with ``turn``, only while that request is the latest."""
        with self._lock:
            if turn is not None and turn != self._turn:
                return False
            self._turn += 1
            self._close()
            return True

    def emphasize(self, node_id: str | None) -> None:
        """Draw the box of this object heavier, or none; without boxes it does nothing."""
        with self._lock:
            if self._overlay is not None:
                self._overlay.emphasize(node_id)

    def _close(self) -> None:
        overlay, self._overlay = self._overlay, None
        if overlay is not None:
            overlay.close()

    def _read(self, turn: int, members: Sequence[Member]) -> list[Level] | None:
        """The members that are on screen; ``None`` once another request has taken over."""
        from wintestkit.engine.box_layout import Level
        from wintestkit.engine.highlight import bounds
        from wintestkit.errors import is_stale

        levels: list[Level] = []
        deadline = time.monotonic() + READ_BUDGET
        # The selected object first, then outwards: if time runs out, its nearest parents are there.
        for member in reversed(members):
            if turn != self._turn:
                return None
            if time.monotonic() >= deadline:
                log.info("The application is busy: the outermost parents have no box.")
                break
            try:
                rect = bounds(member.element.as_live())
            except Exception as exc:
                if member.selected or not is_stale(exc):
                    raise
                continue
            if rect is not None:
                levels.append(Level(member.name, rect, member.selected, member.node_id))
        levels.reverse()
        return levels

    def _read_again(
        self,
        turn: int,
        members: Sequence[Member],
        window: int,
        thickness: int,
        on_changed: Callable[[tuple[Box, ...]], None],
    ) -> None:
        """Called on the overlay's thread, which must keep drawing: read on another one."""

        def run() -> None:
            try:
                from wintestkit.uia.com import ensure_com_initialized

                ensure_com_initialized()
                boxes = self.show(turn, members, window, thickness, on_changed)
            except Exception:
                # Boxes around places the objects have left would be wrong.
                log.info("The parent boxes could not be read again", exc_info=True)
                boxes = () if self.hide(turn) else None
            if boxes is not None:
                on_changed(boxes)

        threading.Thread(target=run, name="wtk-parent-boxes-read", daemon=True).start()
