"""Show where the elements of the open page are: a box around each, and its name under the mouse.

:func:`load_pages` lists what every page of the project declares. :class:`PageBoxes` then keeps
looking, on a thread of its own, for the pages that are open and draws the boxes of their elements
with ``engine.overlay``. It only reads: the application is never clicked, scrolled or activated.
A box that the user Ctrl+Clicks is reported, so that the Spy can show its element.

Finding every element again takes up to a few seconds, so that happens when something suggests
that another page has opened: the inspector reports a change, or a boxed element leaves the screen.
The change reports cover only the outer part of a large window, so it also happens now and then
without a reason. In between only the bounds are read again, which is quick and follows scrolling.
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.backends.element import TargetElement
    from wintestkit.config import WtkConfig
    from wintestkit.engine.box_layout import Level
    from wintestkit.engine.locator import WindowLocator
    from wintestkit.engine.overlay import BoxesOverlay, Picture
    from wintestkit.inspector.client import InspectorClient
    from wintestkit.inspector.event_waiter import EventWaiter
    from wintestkit.model import Page
    from wintestkit.targets import ModuleLoader
    from wintestkit.uia.element import Rect

log = logging.getLogger("wintestkit.page_boxes")

#: Seconds between two reads of the bounds, and how many times longer than a read that is at least.
FOLLOW = 0.4
FOLLOW_SHARE = 4
#: Seconds until the open pages are looked for again without a reason; the factor as above.
LOOK_AGAIN = 5.0
LOOK_SHARE = 6
#: The least time between two looks, however often the application changes; the factor as above.
LOOK_GAP = 0.5
LOOK_GAP_SHARE = 2
#: Seconds until an application that did not answer is asked again.
RETRY = 1.0
#: Boxes of one ``Elements`` collection.
MAX_ITEMS = 100
#: Thinner than a highlight: there are many boxes, and the one under the mouse is twice as thick.
_THICKNESS = 2

_BUSY = "The app isn't responding. The boxes come back when it does."
CLOSED = "The app isn't running."


@dataclass(frozen=True, slots=True)
class PageElements:
    """A page and the dotted names of the elements that it and its components declare."""

    page: type[Page]
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PageState:
    """An open page: how many elements it declares, and how many of them have a box."""

    name: str
    elements: int
    on_screen: int

    def to_dict(self) -> dict[str, Any]:
        return {"page": self.name, "elements": self.elements, "onScreen": self.on_screen}


@dataclass(frozen=True, slots=True)
class BoxesState:
    """What is on screen now; ``message`` says why nothing is, when there is a reason."""

    pages: tuple[PageState, ...] = ()
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"pages": [page.to_dict() for page in self.pages]}
        if self.message is not None:
            data["message"] = self.message
        return data


def load_pages(loader: ModuleLoader) -> list[PageElements]:
    """Every page of the project that declares elements, without the components of other pages.

    A component is drawn as part of the pages that mount it. A file that does not import is
    skipped: the editor already reports it.
    """
    from wintestkit.discovery import discover
    from wintestkit.targets import TargetError

    classes: list[type[Page]] = []
    with loader.batch():
        for file in sorted({Path(page.file) for page in discover(loader.root).pages}):
            try:
                classes += loader.pages_in(file).values()
            except TargetError as exc:
                log.info("No boxes for the pages of %s: %s", file.name, exc)
    mounted = loader.mounted_components()
    pages: list[PageElements] = []
    for page in classes:
        if page in mounted:
            continue
        names = tuple(name for name in loader.element_names(page) if not _is_window(page, name))
        if names:
            pages.append(PageElements(page, names))
    return pages


def _is_window(page: type[Page], name: str) -> bool:
    """Whether a name is a window: a box around all of it would say nothing."""
    from wintestkit.model import PageObject, Window

    owner: type[PageObject] = page
    *components, last = name.split(".")
    for part in components:
        owner = type(owner.children()[part])
    return isinstance(inspect.getattr_static(owner, last, None), Window)


#: A dotted name, the definition behind it and the window it is searched in.
type _Declared = tuple[str, int, WindowLocator | None]


#: Hears of the element whose box was Ctrl+Clicked, and its name.
type OnOpen = Callable[[str, TargetElement], None]


@dataclass(slots=True)
class _Found:
    """One element of an open page, and where it was when its bounds were last read."""

    name: str
    element: TargetElement
    window: int
    #: The element and its definition: pages with a common base or component find it repeatedly.
    key: tuple[Any, ...]
    rect: Rect | None


class PageBoxes:
    """The boxes on screen, one overlay for each window that has any.

    Showing and hiding come from different threads. Each request takes a turn, and one whose turn
    has passed draws nothing and stops.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turn = 0
        self._overlays: dict[int, BoxesOverlay] = {}
        self._pages: tuple[ModuleLoader, int, list[PageElements]] | None = None

    def pages_of(self, loader: ModuleLoader) -> list[PageElements]:
        """:func:`load_pages`, again only after a file of the project changed."""
        loader.refresh(force=True)  # the file that was saved just now counts
        known = self._pages
        if known is None or known[0] is not loader or known[1] != loader.generation:
            pages = load_pages(loader)
            known = self._pages = (loader, loader.generation, pages)
        return known[2]

    def take_turn(self) -> int:
        with self._lock:
            self._turn += 1
            return self._turn

    def is_current(self, turn: int) -> bool:
        return turn == self._turn

    def show(
        self,
        turn: int,
        app: App,
        cfg: WtkConfig,
        pages: Sequence[PageElements],
        on_changed: Callable[[BoxesState], None],
        on_open: OnOpen,
    ) -> None:
        """Box the elements of whichever of ``pages`` is open, until ``hide`` or the next ``show``.

        Returns at once. ``on_changed`` hears on another thread what is on screen, whenever that
        changes, and ``on_open`` which element's box was Ctrl+Clicked. The boxes of the request
        before stay until the new ones are found.
        """
        if self.is_current(turn):
            watch = _Watch(self, turn, app, cfg, pages, on_changed, on_open)
            threading.Thread(target=watch.run, name="wtk-page-boxes", daemon=True).start()

    def hide(self, turn: int | None = None) -> bool:
        """Take the boxes off the screen; with ``turn``, only while that request is the latest."""
        with self._lock:
            if turn is not None and not self.is_current(turn):
                return False
            self._turn += 1
            self._close(set(self._overlays))
            return True

    def draw(
        self,
        turn: int,
        pictures: dict[int, Picture | None],
        on_open: Callable[[tuple[str, ...]], None] | None = None,
    ) -> bool:
        """Replace the boxes of these windows (``None``: take them away) and of no others.

        ``on_open`` gets the names of a box that was Ctrl+Clicked, and must return at once.
        """
        from wintestkit.engine.overlay import BoxesOverlay

        with self._lock:
            if not self.is_current(turn):
                return False
            self._close({window for window, picture in pictures.items() if picture is None})
            for window, picture in pictures.items():
                if picture is not None:
                    if window not in self._overlays:
                        self._overlays[window] = BoxesOverlay()
                    # The bounds are read again soon in any case, also after the window moved.
                    self._overlays[window].show(picture, lambda: None, on_open)
            return True

    def windows(self) -> set[int]:
        with self._lock:
            return set(self._overlays)

    def _close(self, windows: set[int]) -> None:
        for window in windows:
            overlay = self._overlays.pop(window, None)
            if overlay is not None:
                overlay.close()


@dataclass
class _Watch:
    """One request: finds the open pages, draws their elements' boxes and keeps them right."""

    boxes: PageBoxes
    turn: int
    app: App
    cfg: WtkConfig
    pages: Sequence[PageElements]
    on_changed: Callable[[BoxesState], None]
    on_open: OnOpen
    _found: list[_Found] = field(default_factory=list["_Found"])
    #: The elements that have a box, by name; replaced as a whole, for the thread of a click.
    _boxed: dict[str, TargetElement] = field(default_factory=dict[str, "TargetElement"])
    #: What each window shows: its place and the levels its picture was made of.
    _drawn: dict[int, tuple[Rect, list[Level]]] = field(default_factory=dict[int, Any])
    _told: BoxesState | None = None
    #: The application did not answer the last look or read: how long that took means nothing.
    _unanswered: bool = False
    _client: InspectorClient | None = None
    _waiter: EventWaiter | None = None

    def run(self) -> None:
        from wintestkit import runtime
        from wintestkit.errors import AppNotRunningError
        from wintestkit.uia.com import ensure_com_initialized

        try:
            ensure_com_initialized()
            with runtime.config_scope(self.cfg):
                processes = set(self.app.pids)
                before = 0.0
                while self._current():
                    # Not the same application started again: whoever starts it may want to
                    # inspect it, and only one process can.
                    if processes.isdisjoint(self.app.pids):
                        raise AppNotRunningError(CLOSED)
                    started = time.monotonic()
                    self._look()
                    now = time.monotonic() - started
                    # One slow look means nothing: the first also attaches to the application.
                    usual, before = min(before, now), 0.0 if self._unanswered else now
                    self._follow(usual)
        except AppNotRunningError:
            self._clear(CLOSED)
        except Exception as exc:
            log.exception("The boxes of the open page stopped")
            self._clear(str(exc))
        finally:
            if self._waiter is not None:
                self._waiter.close()

    def _current(self) -> bool:
        return self.boxes.is_current(self.turn)

    def _tell(self, state: BoxesState) -> None:
        if state != self._told and self._current():
            self._told = state
            self.on_changed(state)

    def _clear(self, message: str) -> None:
        self._found, self._drawn = [], {}
        if self.boxes.draw(self.turn, dict.fromkeys(self.boxes.windows())):
            self._tell(BoxesState(message=message))

    # -- finding the elements -------------------------------------------------------------------

    def _look(self) -> None:
        """Find the open pages and their elements, and draw them."""
        from wintestkit.engine.diagnose import quiet_diagnostics
        from wintestkit.engine.resolve import shared_missing_scopes, shared_windows
        from wintestkit.errors import AppNotRunningError, WtkError

        self._listen()
        self._unanswered = False
        try:
            with shared_missing_scopes(), shared_windows(), quiet_diagnostics():
                found = self._find()
        except AppNotRunningError:
            raise
        except WtkError as exc:
            # Boxes that are there are still right, or are taken away when their bounds are read.
            self._unanswered = _is_busy(exc)
            log.info("The open page could not be looked for: %s", exc)
            if not self._drawn:
                self._tell(BoxesState(message=_BUSY if self._unanswered else str(exc)))
            return
        if found is None:
            return
        self._found = []
        states: list[PageState] = []
        seen: set[tuple[Any, ...]] = set()
        # An element that several pages share is named after the page that shows the most.
        for page, elements in sorted(found, key=lambda each: -_visible(each[1])):
            new = [element for element in elements if element.key not in seen]
            seen.update(element.key for element in elements)
            self._found += new
            if _visible(new):
                shown = {each.name.split("[")[0] for each in elements if each.rect is not None}
                states.append(PageState(page.page.__qualname__, len(page.names), len(shown)))
        if self._draw():
            self._tell(BoxesState(tuple(states)))

    def _find(self) -> list[tuple[PageElements, list[_Found]]] | None:
        """The elements of every open page; ``None`` once another request has taken over."""
        from wintestkit.targets import is_open, presence_anchor, undecided_presence

        there: list[PageElements] = []
        for page in self.pages:
            if not self._current():
                return None
            anchor = presence_anchor(page.page)
            if anchor is None and undecided_presence(page.page) is not None:
                continue
            if self._skipping_unreadable(partial(is_open, self.app, page.page, anchor)):
                there.append(page)
        # A page comes before the pages it extends. What it found is not looked for again for them:
        # only what it can't reach is left, such as a toolbar outside the page's own root.
        there.sort(key=lambda page: -len(page.page.__mro__))
        found: list[tuple[PageElements, dict[_Declared, list[_Found]]]] = []
        for page in there:
            extending = [each for other, each in found if issubclass(other.page, page.page)]
            elements: dict[_Declared, list[_Found]] = {}
            for name in page.names:
                if not self._current():
                    return None
                look = partial(self._elements, page.page, name, extending)
                declared, matches = self._skipping_unreadable(look) or (None, [])
                if declared is not None and matches:
                    elements[declared] = matches
            found.append((page, elements))
        return [(page, list(chain(*elements.values()))) for page, elements in found]

    def _skipping_unreadable[T](self, read: Callable[[], T]) -> T | None:
        """``None`` for what is not there or cannot be read; other failures concern everything."""
        from wintestkit.errors import AppNotRunningError, InspectorUnavailableError, is_stale

        try:
            return read()
        except AppNotRunningError:
            raise
        except Exception as exc:  # also whatever the project's own page classes raise
            if (isinstance(exc, InspectorUnavailableError) and not is_stale(exc)) or _is_busy(exc):
                raise
            log.debug("No box for one element: %s", exc)
            return None

    def _elements(
        self, page: type[Page], name: str, extending: Sequence[dict[_Declared, list[_Found]]]
    ) -> tuple[_Declared, list[_Found]]:
        """What a name declares, and its elements: one, or every match of a collection."""
        from wintestkit.backends.element import WpfElement
        from wintestkit.engine.highlight import bounds
        from wintestkit.engine.resolve import resolve_window
        from wintestkit.model import BoundElements, scope_window
        from wintestkit.uia import win32

        bound = page(self.app).bound_at(name)
        window = bound.locator.window or scope_window(bound.page)
        declared = (name, id(bound.definition), window)
        for known in extending:
            if declared in known:
                return declared, known[declared]
        many = isinstance(bound, BoundElements)
        elements = bound.resolve_all()[:MAX_ITEMS] if many else [bound.resolve_once()]
        found: list[_Found] = []
        for index, element in enumerate(elements):
            if isinstance(element, WpfElement):
                handle, identity = element.managed_window_handle, element.identity
            else:
                handle, identity = element.native_window_handle, (element.runtime_id,)
            if not handle:
                handle = resolve_window(self.app, window).native_window_handle
            title = f"{page.__qualname__}.{name}" + (f"[{index}]" if many else "")
            key = (*identity, id(bound.definition))
            root = win32.root_window(handle)
            found.append(_Found(title, element, root, key, bounds(element)))
        return declared, found

    # -- keeping the boxes right ----------------------------------------------------------------

    def _follow(self, took: float) -> None:
        """Read the bounds again and again until it is time to look for the page again.

        ``took`` is how long a look usually takes.
        """
        looked = time.monotonic()
        due = looked + (RETRY if self._unanswered else max(LOOK_AGAIN, LOOK_SHARE * took))
        changed = False
        pause, before = FOLLOW, 0.0
        while self._current() and time.monotonic() < due:
            changed |= self._wait(pause)
            if not self._current():
                return
            started = time.monotonic()
            changed |= self._read_again()
            now = time.monotonic() - started
            # One slow read is an application that was busy for a moment, not a large page.
            pause = RETRY if self._unanswered else max(FOLLOW, FOLLOW_SHARE * min(before, now))
            before = 0.0 if self._unanswered else now
            if changed:
                due = min(due, looked + max(LOOK_GAP, LOOK_GAP_SHARE * took))

    def _read_again(self) -> bool:
        """Move the boxes to where their elements are now; whether any has left the screen."""
        from wintestkit.engine.highlight import bounds
        from wintestkit.errors import is_stale
        from wintestkit.uia import win32

        left = self._unanswered = False
        for found in self._found:
            if not self._current():
                return False
            if win32.IsIconic(found.window):
                continue  # it has no bounds now, and its boxes are hidden with it
            try:
                gone = not win32.IsWindow(found.window)
                rect = None if gone else bounds(found.element.as_live())
            except Exception as exc:
                if not is_stale(exc):
                    log.debug("The bounds could not be read again: %s", exc)
                    self._unanswered = True
                    return left
                rect = None
            left |= found.rect is not None and rect is None
            found.rect = rect
        self._draw()
        return left

    def _draw(self) -> bool:
        """Draw the windows whose boxes have changed; ``False`` once another request took over."""
        from wintestkit.engine.box_layout import Level, Name
        from wintestkit.engine.overlay import draw_boxes
        from wintestkit.uia import win32

        levels: dict[int, list[Level]] = {}
        for found in self._found:
            if found.rect is not None:
                level = Level(Name(found.name), found.rect, node_id=found.name)
                levels.setdefault(found.window, []).append(level)
        self._boxed = {each.name: each.element for each in self._found if each.rect is not None}
        # Also the windows that only the request before this one had boxes in.
        pictures: dict[int, Picture | None] = dict.fromkeys(self.boxes.windows() - levels.keys())
        drawn: dict[int, tuple[Rect, list[Level]]] = {}
        for window, inside in levels.items():
            anchor = win32.window_rect(window)
            if anchor is None:
                pictures[window] = None
                continue
            drawn[window] = (anchor, inside)
            if self._drawn.get(window) != drawn[window] and not win32.IsIconic(window):
                color = self.cfg.highlight_color
                pictures[window] = draw_boxes(inside, window, anchor, _THICKNESS, page_color=color)
        self._drawn = drawn
        return self.boxes.draw(self.turn, pictures, self._clicked)

    # -- opening an element ---------------------------------------------------------------------

    def _clicked(self, names: tuple[str, ...]) -> None:
        """Report the first of the elements whose box was Ctrl+Clicked, from another thread."""
        element = self._boxed.get(names[0])
        if element is not None:
            arguments = (names[0], element)
            threading.Thread(
                target=self._open, args=arguments, name="wtk-open-box", daemon=True
            ).start()

    def _open(self, name: str, element: TargetElement) -> None:
        from wintestkit import runtime
        from wintestkit.uia.com import ensure_com_initialized

        ensure_com_initialized()
        with runtime.config_scope(self.cfg):
            self.on_open(name, element)

    # -- hearing of changes ---------------------------------------------------------------------

    def _listen(self) -> None:
        """Hear of the application's changes from the inspector attached to it now, if any."""
        from wintestkit import runtime
        from wintestkit.inspector.event_waiter import EventWaiter

        clients = runtime.inspector_sessions().clients_for_pids(set(self.app.pids))
        client = clients[0] if clients else None
        if client is self._client:
            return
        if self._waiter is not None:
            self._waiter.close()
        self._client = client
        # Its own subscription: a shared one would take events from a wait that needs them.
        kinds = {"treeChanged", "windowOpened", "windowClosed"}
        self._waiter = EventWaiter(client, kinds) if client is not None else None

    def _wait(self, seconds: float) -> bool:
        """Wait, or until the application changes; whether it did."""
        from wintestkit.errors import InspectorError

        started = time.monotonic()
        changed = False
        if self._waiter is not None:
            try:
                changed = self._waiter.wait(seconds, fallback=seconds) != "timeout"
            except InspectorError:
                log.debug("No change events", exc_info=True)
        # One change is seldom alone, and reading after each would keep the application busy.
        least = seconds / 2 if changed else seconds
        time.sleep(max(0.0, started + least - time.monotonic()))
        return changed


def _visible(elements: Sequence[_Found]) -> int:
    return sum(element.rect is not None for element in elements)


def _is_busy(error: Exception) -> bool:
    from wintestkit.errors import InspectorError
    from wintestkit.targets import BUSY_CODES

    return isinstance(error, InspectorError) and error.code in BUSY_CODES
