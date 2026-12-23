"""Show where the elements of the open page are: a box around each, and its name under the mouse.

:func:`load_pages` lists what every page of the project declares. :class:`PageBoxes` then keeps
looking, on a thread of its own, for the pages that are open and draws the boxes of their elements
with ``engine.overlay``. It only reads: the application is never clicked, scrolled or activated.
A box that the user Ctrl+Clicks is reported, so that the Spy can show its element.

Finding every element again takes up to a few seconds, so that happens when something suggests
that another page has opened: the inspector reports a change, a boxed element leaves the screen, or
a window opens. Which pages are open is asked first, which is quicker. If others are, the boxes they
had when they were last open are drawn at once where their elements are on screen again, and the
others as they are found. An answer takes a second or two and can be out of date by then, so it is
asked again while changes go on, and what was missing before a page came back is looked for again.
The change reports cover only the outer part of a large window, so it also happens now and then
without a reason. In between only the bounds are read again, which follows scrolling. All of this
gets rarer while nobody uses the application and nothing in it moves.
"""

from __future__ import annotations

import contextlib
import inspect
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import batched, chain
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.backends.element import TargetElement
    from wintestkit.config import WtkConfig
    from wintestkit.engine.box_layout import Level
    from wintestkit.engine.locator import WindowLocator
    from wintestkit.engine.overlay import BoxesOverlay, Picture
    from wintestkit.inspector.change_listener import ChangeListener
    from wintestkit.model import Page
    from wintestkit.targets import ModuleLoader
    from wintestkit.uia.element import Rect

log = logging.getLogger("wintestkit.page_boxes")

#: Seconds between two reads of the bounds, and how many times longer than a read that is at least.
FOLLOW = 0.4
FOLLOW_SHARE = 4
#: After how many elements a read checks that the same pages are still open, and how many times it
#: starts at most if they are not.
READ_AT_ONCE = 50
READ_TIMES = 3
#: Seconds until the open pages are looked for again without a reason; the factor as above.
LOOK_AGAIN = 5.0
LOOK_SHARE = 6
#: The least time between two looks, however often the application changes; the factor as above.
LOOK_GAP = 0.5
LOOK_GAP_SHARE = 2
#: How many times longer than asking for the open pages it is until that is done again. ``LOOK_GAP``
#: is enough when a page seems to have closed: what tells that it is open has left the screen or,
#: seldom by scrolling, this share of the boxes at once.
ASK_SHARE = 4
MANY = 0.25
#: Seconds for which what has left the screen is still read when the elements of another page are
#: looked for: the user may be back before it is noticed.
KEEP = 3.0
#: How long after a window opened the pages are asked for again and again if no inspector is in its
#: process yet: nothing reports what happens in it.
SETTLE = 20.0
#: Seconds until an application that did not answer is asked again.
RETRY = 1.0
#: Seconds until the bounds are read after the first change that follows this many without any.
SOON = 0.1
QUIET = 2.0
#: Seconds until they are read again when the window moved during a read.
UNMIX = 0.25
#: How long the application counts as in use after the last input in it or movement of a box. After
#: twice as long without any everything takes twice as long, and so on up to this many times.
AWAKE = 3.0
CALMEST = 6.0
#: How often to look whether something has happened.
_TICK = 0.05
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

    page: type[Page]
    #: The dotted name in the page, and the place in a collection.
    label: str
    element: TargetElement
    window: int
    #: The element and its definition: pages with a common base or component find it repeatedly.
    key: tuple[Any, ...]
    rect: Rect | None = None
    #: Where the window was then.
    anchor: Rect | None = None
    #: Its page is open only while this is there.
    decides: bool = False
    #: When it was last seen to leave the screen.
    left: float = 0.0

    @property
    def name(self) -> str:
        return f"{self.page.__qualname__}.{self.label}"


#: A page and what was found of it, by what it declares.
type _Elements = tuple[PageElements, dict[_Declared, list[_Found]]]
#: One thing to look for: the page, where to put what is found, and the name.
type _Search = tuple[PageElements, dict[_Declared, list[_Found]], str]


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
        self._watch: _Watch | None = None
        self.color = "#FF0000"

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
            self._watch = watch = _Watch(self, turn, app, cfg, pages, on_changed, on_open)
            threading.Thread(target=watch.run, name="wtk-page-boxes", daemon=True).start()

    def recolor(self, color: str) -> None:
        """Change the colour (``#RRGGBB``) of the boxes that are on screen and of later ones."""
        self.color = color
        if self._watch is not None:
            self._watch.redraw()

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
        on_moved: Callable[[], None] = lambda: None,
    ) -> bool:
        """Replace the boxes of these windows (``None``: take them away) and of no others.

        ``on_open`` gets the names of a box that was Ctrl+Clicked. ``on_moved`` is called when a
        window has settled at another place or size than its boxes were drawn for. Both must return
        at once.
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
                    self._overlays[window].show(picture, on_moved, on_open)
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
    #: The pages that were open when their elements were last looked for.
    _there: list[PageElements] = field(default_factory=list[PageElements])
    #: The open pages have just changed, and may still be filling with elements.
    _opening: bool = False
    _found: list[_Found] = field(default_factory=list["_Found"])
    #: The elements that have a box, by name; replaced as a whole, for the thread of a click.
    _boxed: dict[str, TargetElement] = field(default_factory=dict[str, "TargetElement"])
    #: What each window shows: its place, and the levels and the colour its picture was made of.
    _drawn: dict[int, tuple[Rect, list[Level], str]] = field(default_factory=dict[int, Any])
    _told: BoxesState | None = None
    #: The application did not answer the last look or read: how long that took means nothing.
    _unanswered: bool = False
    #: Seconds until the next read of the bounds, and how long the last one took.
    _pause: float = field(default_factory=lambda: FOLLOW)
    _read_took: float = 0.0
    #: When the bounds were last read.
    _read_at: float = field(default_factory=time.monotonic)
    #: When someone last used the application or a box moved, and when a change was last reported.
    _active: float = field(default_factory=time.monotonic)
    _heard: float = 0.0
    #: Something has changed since the elements were last looked for, and since the pages were.
    _changed: bool = False
    _ask: bool = False
    #: The pages are not asked for again before this, or before that if they have likely changed.
    _ask_from: float = 0.0
    _ask_soon: float = 0.0
    _hurry: bool = False
    #: How often the open pages have been asked for, and every page that was ever open.
    _asked: int = 0
    _known: list[PageElements] = field(default_factory=list[PageElements])
    #: What each page had when it was last open. Many applications keep a page that was left, so its
    #: boxes can be back before its elements have been found again.
    _had: dict[PageElements, dict[_Declared, list[_Found]]] = field(default_factory=dict[Any, Any])
    #: The names of each page that were not there when they were last looked for.
    _lacked: dict[PageElements, set[str]] = field(default_factory=dict[PageElements, "set[str]"])
    #: A page seems to have closed since the pages were asked for: if the same are open, it was left
    #: and is back, perhaps with other elements.
    _gone: bool = False
    #: While elements are looked for, those found so far. The others may be of a page that closed.
    _own: list[_Found] | None = None
    #: The windows that were open, and until when one of them may open pages without a report.
    _windows: frozenset[int] | None = None
    _settling: float = 0.0
    #: The pages to look at next, because they opened while the elements of others were looked for.
    _next: list[PageElements] | None = None
    #: Do not wait any longer. Also set by the overlay once its window has settled elsewhere.
    _settled: threading.Event = field(default_factory=threading.Event)
    #: A window moved while the bounds in it were read, so some of them are wrong.
    _mixed: bool = False
    #: The processes of the application, and its companions.
    _processes: frozenset[int] = frozenset()
    _changes: ChangeListener = field(default_factory=lambda: _change_listener())

    def run(self) -> None:
        from wintestkit import runtime
        from wintestkit.errors import AppNotRunningError
        from wintestkit.uia.com import ensure_com_initialized

        try:
            ensure_com_initialized()
            with runtime.config_scope(self.cfg):
                processes = set(self.app.pids)
                there: list[PageElements] | None = None
                before = 0.0
                while self._current():
                    # Not the same application started again: whoever starts it may want to
                    # inspect it, and this would take one of its few inspector sessions.
                    if processes.isdisjoint(self.app.pids):
                        raise AppNotRunningError(CLOSED)
                    started = time.monotonic()
                    self._look(there)
                    now = time.monotonic() - started
                    there, self._next = self._next, None
                    if there is None:
                        # One slow look means nothing: the first also attaches to the application.
                        usual, before = min(before, now), 0.0 if self._unanswered else now
                        there = self._follow(usual)
        except AppNotRunningError:
            self._clear(CLOSED)
        except Exception as exc:
            log.exception("The boxes of the open page stopped")
            self._clear(str(exc))
        finally:
            self._changes.close()

    def _current(self) -> bool:
        return self.boxes.is_current(self.turn)

    def redraw(self) -> None:
        """Read the bounds and draw what has changed now, not when that is due."""
        self._settled.set()

    def _tell(self, state: BoxesState) -> None:
        if state != self._told and self._current():
            self._told = state
            self.on_changed(state)

    def _clear(self, message: str) -> None:
        self._found, self._drawn = [], {}
        if self.boxes.draw(self.turn, dict.fromkeys(self.boxes.windows())):
            self._tell(BoxesState(message=message))

    # -- finding the elements -------------------------------------------------------------------

    def _look(self, there: list[PageElements] | None = None) -> None:
        """Find the elements of the open pages, and draw them; ``there``: the pages, if known."""
        from wintestkit.errors import AppNotRunningError, WtkError

        self._unanswered = self._changed = self._gone = False
        self._ask &= there is not None  # it may have changed again while they were asked for
        had = {element.key for element in self._found}
        try:
            there = self._open_pages() if there is None else there
            found = None if there is None else self._find(there)
        except AppNotRunningError:
            raise
        except WtkError as exc:
            # Boxes that are there are still right, or are taken away when their bounds are read.
            self._unanswered = _is_busy(exc)
            log.info("The open page could not be looked for: %s", exc)
            if not self._drawn:
                self._tell(BoxesState(message=_BUSY if self._unanswered else str(exc)))
            return
        finally:
            self._own = None
        if there is None or found is None:
            if there is not None:
                self._there, self._opening = there, True
            return
        found.sort(key=lambda each: -_visible(each[1]))
        groups = self._arrange([elements for _, elements in found])
        if self._draw():
            states: list[PageState] = []
            for (page, elements), new in zip(found, groups, strict=True):
                if _visible(new):
                    shown = {each.name.split("[")[0] for each in elements if each.rect is not None}
                    states.append(PageState(page.page.__qualname__, len(page.names), len(shown)))
            self._tell(BoxesState(tuple(states)))
        other, more = there != self._there, not had.issuperset(each.key for each in self._found)
        if other or more:
            self._active = time.monotonic()
        self._there, self._opening = there, other or (self._opening and more)

    def _arrange(self, groups: Sequence[list[_Found]]) -> list[list[_Found]]:
        """Box these elements, each once: in the first group that has it. Returns what is left.

        An element that several pages share is named after the page of that group.
        """
        seen: set[tuple[Any, ...]] = set()
        left: list[list[_Found]] = []
        for elements in groups:
            left.append([element for element in elements if element.key not in seen])
            seen.update(element.key for element in elements)
        self._found = list(chain(*left))
        return left

    def _open_pages(self, there_before: Sequence[PageElements] = ()) -> list[PageElements] | None:
        """The pages that are open now; ``None`` once another request has taken over.

        Asking takes a while. If they change meanwhile, it starts again, but only once.
        """
        self._hurry = False
        with _looking():
            there = self._ask_for_each(there_before)
        if self._hurry:
            self._hurry = False
            with _looking():
                there = self._ask_for_each(there_before, whatever=True)
        return there

    def _ask_for_each(
        self, there_before: Sequence[PageElements], *, whatever: bool = False
    ) -> list[PageElements] | None:
        """Ask for one page after the other, until they seem to have changed or ``whatever``.

        Those that were open before come first. If one of them that is not in ``there_before`` is
        open again, the user went back to it: that is the answer, and ``_ask`` is set for the rest.
        """
        from wintestkit.targets import is_open, presence_anchor, undecided_presence

        there: list[PageElements] = []
        known = list(self._known)
        for index, page in enumerate([*known, *(page for page in self.pages if page not in known)]):
            if not self._current():
                return None
            if index == len(known) and there_before and any(p not in there_before for p in there):
                self._ask = True
                break
            if self._found and self._read_due():
                self._read_again()
                if self._hurry and not whatever:
                    break
            anchor = presence_anchor(page.page)
            if anchor is None and undecided_presence(page.page) is not None:
                continue
            if self._skipping_unreadable(partial(is_open, self.app, page.page, anchor)):
                there.append(page)
        self._known += [page for page in there if page not in known]
        self._listen()  # looking has attached to the processes that the pages are in
        # A page comes before the pages it extends. What it found is not looked for again for them:
        # only what it can't reach is left, such as a toolbar outside the page's own root.
        there.sort(key=lambda page: -len(page.page.__mro__))
        return there

    def _find(
        self, there: Sequence[PageElements]
    ) -> list[tuple[PageElements, list[_Found]]] | None:
        """The elements of these pages; ``None`` once another request has taken over.

        What is found is drawn while it goes on, the pages that have just opened first, and until
        then what they had when they were last open. If others open meanwhile, it stops: ``None``,
        and ``_next`` has them.
        """
        if there != self._there or self._opening:
            self._pause = SOON  # the first boxes of the page that opened show that it was noticed
        found: list[_Elements] = [
            (page, {}) for page in sorted(there, key=lambda page: page in self._there)
        ]
        self._own = []
        complete = self._search(there, found)
        for page, elements in found:
            self._had[page] = elements if complete else {**self._had.get(page, {}), **elements}
        if not complete:
            return None
        return [(page, list(chain(*elements.values()))) for page, elements in found]

    def _search(self, there: Sequence[PageElements], found: list[_Elements]) -> bool:
        """Fill ``found``; ``False`` if another request has taken over or other pages have opened.

        What is missing may have been looked for while its page was away, so it is looked for once
        more if the pages were asked for since. If what tells that a page is open is missing, they
        are asked for soon, and then it is looked for before the rest.
        """
        from wintestkit.targets import presence_anchor

        # The boxes of the request before this one stay until all of the new ones are there.
        gradually = self._told is not None or not self.boxes.windows()
        lately = time.monotonic() - KEEP
        before = [each for each in self._found if each.rect is not None or each.left > lately]
        before = self._renamed(before, [page for page, _ in found])
        had = self._had_before(found, before)
        if gradually and had:
            self._arrange_so_far(found, [*had, *before])
            self._read_again()
            if _visible(had):  # otherwise the application has made the page anew
                before = [*had, *before]
        elif gradually:
            self._arrange_so_far(found, before)
            self._draw()  # with the new names
        todo = self._in_order(found)
        missing: list[tuple[int, _Search]] = []
        away = again = last = False
        while todo:
            with _looking():  # it remembers what is missing, so a new one after each question
                asked = self._asked
                while todo and self._asked == asked:
                    if not self._current():
                        return False
                    page, elements, name = search = todo.popleft()
                    before_it = found[: [each for each, _ in found].index(page)]
                    extending = [each for p, each in before_it if issubclass(p.page, page.page)]
                    look = partial(self._elements, page.page, name, extending)
                    declared, matches = self._skipping_unreadable(look) or (None, [])
                    if declared is not None and matches:
                        elements[declared] = matches
                        self._lacked.get(page, set[str]()).discard(name)
                    else:
                        missing.append((asked, search))
                        if name == presence_anchor(page.page) and not again:
                            away = self._ask = self._hurry = True
                    if self._changes.wait(0):
                        self._hear()
                    if gradually and (self._read_due() or self._ask_due()):
                        self._arrange_so_far(found, before)
                        self._read_again()
                    self._next = self._others(there)
                    if self._next is not None:
                        return False
            if away and self._asked != asked:
                todo.extendleft(search for _, search in reversed(missing))
                missing.clear()
                away, again = False, True
            if self._asked != asked:
                self._note(missing)
            if not todo:
                if gradually and self._ask:  # the answer takes a while
                    self._arrange_so_far(found, before)
                    self._read_again()
                # This replaces the boxes that are there, so its pages must still be the open ones.
                self._next = self._others(there, now=True)
                if self._next is not None:
                    return False
                self._note(missing)
                if not last:  # only once: some elements are never there
                    todo.extend(search for when, search in missing if when != self._asked)
                    last = True
        return True

    def _note(self, missing: Sequence[tuple[int, _Search]]) -> None:
        """Remember what was not there, now that its page is known to be still open."""
        for _, (page, _, name) in missing:
            self._lacked.setdefault(page, set()).add(name)

    def _renamed(self, before: list[_Found], pages: Sequence[PageElements]) -> list[_Found]:
        """Name what a page that has closed shares with one of these pages after that one."""

        def rename(each: _Found) -> _Found:
            name = each.label.partition("[")[0]
            for page in pages:
                if name in page.names:
                    declared = self._skipping_unreadable(
                        partial(page.page(self.app).bound_at, name)
                    )
                    if declared is not None and id(declared.definition) == each.key[-1]:
                        return replace(each, page=page.page)
            return each

        there = {page.page for page in pages}
        return [each if each.page in there else rename(each) for each in before]

    def _had_before(self, found: Sequence[_Elements], before: Sequence[_Found]) -> list[_Found]:
        """What these pages had when they were last open, without what has a box now."""
        boxed = {each.key for each in before}
        had = chain(*(chain(*self._had.get(page, {}).values()) for page, _ in found))
        return [replace(each, rect=None) for each in had if each.key not in boxed]

    def _in_order(self, found: Sequence[_Elements]) -> deque[_Search]:
        """What to look for, and in which order: finding everything can take seconds.

        A page starts with what tells that it is open. What has a box already can wait, and so can
        what it extends, which is usually on screen as well. What was not there last time comes at
        the end: that takes as long as finding something.
        """
        from wintestkit.targets import presence_anchor

        on_screen = {each.key for each in self._found if each.rect is not None}

        def rank(page: PageElements, name: str) -> tuple[bool, bool, bool, bool]:
            missing = name in self._lacked.get(page, ())
            had = chain(*(each for (it, *_), each in self._had.get(page, {}).items() if it == name))
            boxed = any(each.key in on_screen for each in had)
            inherited = name.partition(".")[0] not in vars(page.page)
            return missing, name != presence_anchor(page.page), boxed, inherited

        todo: list[_Search] = []
        for page, elements in found:
            names = sorted(page.names, key=partial(rank, page))
            todo += [(page, elements, name) for name in names]
        return deque(sorted(todo, key=lambda search: rank(search[0], search[2])[0]))

    def _arrange_so_far(self, found: Sequence[_Elements], before: list[_Found]) -> None:
        """Box what has been found, and what was there before for as long as it is on screen."""
        so_far = [list(chain(*elements.values())) for _, elements in found]
        self._own = list(chain(*so_far))
        self._arrange([*sorted(so_far, key=lambda each: -_visible(each)), before])

    def _skipping_unreadable[T](self, read: Callable[[], T]) -> T | None:
        """``None`` for what is not there or cannot be read; other failures concern everything."""
        from wintestkit.errors import AppNotRunningError, InspectorUnavailableError, is_stale

        try:
            return read()
        except AppNotRunningError:
            if not self.app.pids:
                raise
            return None  # its page belongs to another program, which is not running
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
        from wintestkit.engine.resolve import resolve_window
        from wintestkit.model import BoundElements, scope_window
        from wintestkit.targets import presence_anchor
        from wintestkit.uia import win32

        decides = name == presence_anchor(page)
        bound = page(self.app).bound_at(name)
        window = bound.locator.window or scope_window(bound.page)
        declared = (name, id(bound.definition), window)
        for known in extending:
            if declared in known:
                for one in known[declared]:
                    one.decides |= decides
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
            label = f"{name}[{index}]" if many else name
            key = (*identity, id(bound.definition))
            one = _Found(page, label, element, win32.root_window(handle), key, decides=decides)
            self._measure(one, element)
            found.append(one)
        return declared, found

    # -- keeping the boxes right ----------------------------------------------------------------

    def _follow(self, took: float) -> list[PageElements] | None:
        """Read the bounds again and again until it is time to look for the elements again.

        ``took`` is how long a look usually takes. Returns the open pages when others have opened.
        """
        looked = time.monotonic()
        usual = RETRY if self._unanswered else max(LOOK_AGAIN, LOOK_SHARE * took)
        gap = LOOK_GAP if self._opening else max(LOOK_GAP, LOOK_GAP_SHARE * took)
        while self._current():
            self._wait()
            if not self._current():
                return None
            self._read_again()
            self._look_for_windows()
            others = self._others(self._there)
            if others is not None:
                return others
            # A page that has just opened is looked at once more: it may still have been filling.
            again = min(gap, usual) if self._changed or self._opening else usual
            # Without any box there is little to look for, and more to wait for.
            calm = self._calm() if self._found else 1
            if time.monotonic() >= looked + again * calm:
                return None
        return None

    def _others(
        self, there: Sequence[PageElements], *, now: bool = False
    ) -> list[PageElements] | None:
        """The open pages to look at, if something has changed and they are not the ones ``there``.

        Which pages are open is known much sooner than where all their elements are. ``now``: ask
        even if that was done only a moment ago.
        """
        from wintestkit.errors import AppNotRunningError, WtkError

        started = time.monotonic()
        if not self._ask or not (now or self._ask_due()):
            return None
        gone, self._ask, self._gone = self._gone, False, False
        others = None
        try:
            others = self._open_pages(there)
            self._asked += 1
        except AppNotRunningError:
            raise
        except WtkError as exc:
            log.debug("The open pages could not be looked for: %s", exc)
            self._unanswered = _is_busy(exc)
        ended = time.monotonic()
        took = ended - started
        # If the rest is still to be asked for, that would hold up the page that is open again.
        gap = LOOK_AGAIN if self._ask else max(LOOK_GAP, ASK_SHARE * took) * self._calm()
        self._ask_soon, self._ask_from = ended + LOOK_GAP, ended + gap
        return others if others is not None and (gone or others != there) else None

    def _ask_due(self) -> bool:
        return self._ask and time.monotonic() >= (self._ask_soon if self._hurry else self._ask_from)

    def _read_again(self) -> None:
        """Move the boxes to where their elements are now."""
        self._unanswered = self._mixed = False
        started = time.monotonic()
        own = self._found if self._own is None else self._own
        boxed = [each for each in own if each.rect is not None]
        if self._read_everything():
            self._draw()
        closed = _seem_closed(boxed)
        self._hurry |= closed
        self._gone |= closed
        self._read_at = time.monotonic()
        took = self._read_at - started
        # One slow read is an application that was busy for a moment, not a large page.
        share = FOLLOW_SHARE * min(self._read_took, took)
        self._pause = RETRY if self._unanswered else max(FOLLOW, share)
        if closed and not self._unanswered:
            self._pause = max(SOON, took)  # it may already be back
        self._read_took = 0.0 if self._unanswered else took

    def _read_everything(self) -> bool:
        """Read where everything is now; ``False`` when there is nothing new to draw.

        That takes a while, and pages can open and close meanwhile. Then some bounds are from
        before that and others from after, so it starts again.
        """
        deciding = [each for each in self._found if each.decides]
        others = [each for each in self._found if not each.decides]
        before = [(each, each.rect, each.anchor) for each in self._found]
        for _ in range(READ_TIMES):
            if not self._read(deciding):
                return False
            there = [each.rect is not None for each in deciding]
            for some in batched(others, READ_AT_ONCE):
                if not self._read(some) or not self._read(deciding):
                    return False
                if there != [each.rect is not None for each in deciding]:
                    break
            else:
                return True
        for each, rect, anchor in before:
            each.rect, each.anchor = rect, anchor
        return False

    def _read(self, some: Sequence[_Found]) -> bool:
        """Read where these are; ``False`` if the application does not answer, or another request
        has taken over."""
        from wintestkit.errors import is_stale
        from wintestkit.uia import win32

        for found in some:
            if not self._current():
                return False
            if win32.IsIconic(found.window):
                continue  # it has no bounds now, and its boxes are hidden with it
            had = found.rect
            try:
                if win32.IsWindow(found.window):
                    self._measure(found, found.element.as_live())
                else:
                    found.rect = None
            except Exception as exc:
                if not is_stale(exc):
                    log.debug("The bounds could not be read again: %s", exc)
                    self._unanswered = True
                    return False
                found.rect = None
            if had != found.rect:
                self._active = time.monotonic()
                if found.rect is None:  # it has left the screen, and its page perhaps as well
                    self._changed = self._ask = True
                    found.left = self._active
        return True

    def _read_due(self) -> bool:
        return time.monotonic() - self._read_at >= self._pause * self._calm()

    def _measure(self, found: _Found, element: TargetElement) -> None:
        """Read where an element is, and where its window is meanwhile."""
        from wintestkit.engine.highlight import bounds
        from wintestkit.uia import win32

        before = win32.window_rect(found.window)
        rect = bounds(element)
        found.rect, found.anchor = rect, win32.window_rect(found.window)
        self._mixed |= found.anchor != before

    def _draw(self) -> bool:
        """Draw the windows whose boxes have changed; ``False`` once another request took over."""
        from wintestkit.engine.box_layout import Level, Name
        from wintestkit.engine.overlay import draw_boxes
        from wintestkit.uia import win32

        inside: dict[int, list[tuple[_Found, Rect]]] = {}
        for found in self._found:
            if found.rect is not None:
                inside.setdefault(found.window, []).append((found, found.rect))
        self._boxed = {each.name: each.element for each in self._found if each.rect is not None}
        # Also the windows that only the request before this one had boxes in.
        pictures: dict[int, Picture | None] = dict.fromkeys(self.boxes.windows() - inside.keys())
        drawn: dict[int, tuple[Rect, list[Level], str]] = {}
        color = self.boxes.color
        for window, elements in inside.items():
            anchor = win32.window_rect(window)
            if anchor is None:
                pictures[window] = None
                continue
            places = [_moved(rect, found.anchor, anchor) for found, rect in elements]
            if win32.IsIconic(window) or None in places:
                # Its overlay hides until it has its size back, and otherwise reports a new one.
                if window in self._drawn:
                    drawn[window] = self._drawn[window]
                continue
            levels = [
                Level(Name(found.name), place, node_id=found.name)
                for (found, _), place in zip(elements, places, strict=True)
                if place is not None
            ]
            drawn[window] = (anchor, levels, color)
            if self._drawn.get(window) != drawn[window]:
                pictures[window] = draw_boxes(levels, window, anchor, _THICKNESS, page_color=color)
        self._drawn = drawn
        return self.boxes.draw(self.turn, pictures, self._clicked, self._settled.set)

    # -- when to do so --------------------------------------------------------------------------

    def _wait(self) -> None:
        """Wait until the bounds are to be read again.

        The first change after a while is answered at once. More of them are not: one is seldom
        alone, and reading after each would keep the application busy.
        """
        started, first = time.monotonic(), None
        changed = False
        while self._current() and not self._settled.is_set():
            now = time.monotonic()
            due = started + self._pause * self._calm() * (0.5 if changed else 1)
            if first is not None:
                due = min(due, first + SOON)
            if self._mixed:
                due = min(due, started + UNMIX)
            if now >= due:
                break
            if self._changes.wait(min(_TICK, due - now)):
                changed = True
                if time.monotonic() - self._heard >= QUIET:
                    first = time.monotonic()
                self._hear()
        self._settled.clear()

    def _look_for_windows(self) -> None:
        """Notice a window that opened or closed: its process may not report anything.

        A new one may have pages. One that closed may have been like another, so that which of
        them a page is in was not known.
        """
        from wintestkit import runtime
        from wintestkit.uia import win32

        now = time.monotonic()
        processes = {*self.app.pids, *self.app.companion_pids}
        windows = frozenset(win32.top_level_windows(processes))
        known, self._windows = self._windows, windows
        if known is not None and windows != known:
            self._changed, self._active = True, now
            if not windows <= known:
                self._ask = self._hurry = True
                self._settling = now + SETTLE
        if now < self._settling:
            attached = runtime.inspector_sessions().clients_for_pids
            owners = {win32.window_pid(window) for window in windows}
            if attached(owners) and not all(attached({owner}) for owner in owners):
                self._ask = True
            else:
                self._settling = 0.0

    def _hear(self) -> None:
        now = time.monotonic()
        # The first change after a while can be a page that opened; more of them say little.
        self._hurry |= now - self._heard >= QUIET
        self._heard = now
        self._changed = self._ask = True

    def _calm(self) -> float:
        """How many times longer than usual to wait: the longer nothing happens, the more."""
        from wintestkit.uia import win32

        now = time.monotonic()
        used = win32.seconds_since_input() < AWAKE and win32.has_attention(self._processes)
        if used or now < self._settling:
            self._active = now
        return min(CALMEST, max(1.0, (now - self._active) / AWAKE))

    def _listen(self) -> None:
        """Hear of the changes that the inspectors attached to the application now report."""
        from wintestkit import runtime

        self._processes = frozenset([*self.app.pids, *self.app.companion_pids])
        self._changes.listen_to(runtime.inspector_sessions().clients_for_pids(set(self._processes)))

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


@contextlib.contextmanager
def _looking() -> Generator[None]:
    """For looking at many elements in a row: share what they have in common, explain no miss."""
    from wintestkit.engine.diagnose import quiet_diagnostics
    from wintestkit.engine.resolve import shared_missing_scopes, shared_windows

    with shared_missing_scopes(), shared_windows(), quiet_diagnostics():
        yield


def _change_listener() -> ChangeListener:
    from wintestkit.inspector.change_listener import ChangeListener

    return ChangeListener()


def _moved(rect: Rect, anchor: Rect | None, to: Rect) -> Rect | None:
    """Where ``rect`` is now that its window has moved; ``None`` if the window changed size."""
    if anchor is None or (anchor.width, anchor.height) != (to.width, to.height):
        return None
    return replace(rect, left=rect.left + to.left - anchor.left, top=rect.top + to.top - anchor.top)


def _visible(elements: Sequence[_Found]) -> int:
    return sum(element.rect is not None for element in elements)


def _seem_closed(boxed: Sequence[_Found]) -> bool:
    """Whether so many of these have left the screen that a page of them may have been closed."""
    left = [each for each in boxed if each.rect is None]
    return bool(left) and (len(left) >= MANY * len(boxed) or any(each.decides for each in left))


def _is_busy(error: Exception) -> bool:
    from wintestkit.errors import InspectorError
    from wintestkit.targets import BUSY_CODES

    return isinstance(error, InspectorError) and error.code in BUSY_CODES
