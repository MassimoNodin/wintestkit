"""Which elements of the open pages are boxed, how they are named, and when that changes."""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pytest
from fakes import FakeApp, FakeElement

from wintestkit import page_boxes, runtime, targets
from wintestkit.config import load_config
from wintestkit.engine import overlay, query
from wintestkit.engine.box_layout import Level
from wintestkit.errors import InspectorDeadlineError, UIAError
from wintestkit.inspector import change_listener
from wintestkit.page_boxes import BoxesState, PageBoxes, PageElements, PageState, Progress
from wintestkit.targets import ModuleLoader
from wintestkit.uia import win32
from wintestkit.uia.element import Rect

SOURCE = """
from wintestkit import Element, Elements, Page, Window

class Shell(Page):
    window = Window("Name", "Demo")
    home = Element("Name", "Home")

class Address(Page):
    root = Element("Name", "Address")
    street = Element("Name", "Street")

class Login(Shell):
    root = Element("Name", "Login")
    user = Element("Name", "User")
    missing = Element("Name", "Missing")
    address = Address()

class Results(Shell):
    root = Element("Name", "Results")
    rows = Elements("Name", "Row")
    first = Element("Name", "Row", index=0)

class Settings(Page):
    window = Window("Name", "Settings")
    save = Element("Name", "Save")

class Nothing(Page):
    window = Window("Name", "Demo")
"""

SIDE = """
from wintestkit import Element, Page, Window

class Side(Page):
    window = Window("Name", "Side", process="NotRunningHere.exe")
    start = Element("Name", "Start")
"""

TABS = """
from wintestkit import Element, Elements, Page, Window

class Tabs(Page):
    window = Window("Name", "Demo")
    home = Element("Name", "Home")
    tabs = Elements("Name", "Tab")

class First(Tabs):
    one = Element("Name", "One")

class Second(Tabs):
    two = Element("Name", "Two")
"""


class Boxed:
    """Stands in for ``BoxesOverlay``: the pictures that every opened one was given."""

    opened: list["Boxed"]

    def __init__(self) -> None:
        self.pictures: list[Any] = []
        self.closed = False
        self.moved: Any = None
        self.click: Any = None
        Boxed.opened.append(self)

    def show(self, picture: Any, on_moved: Callable[[], None], on_open: Any) -> None:
        self.pictures.append(picture)
        self.moved, self.click = on_moved, on_open

    def close(self) -> None:
        self.closed = True


class Labelled:
    """Stands in for ``ProgressLabel``: what every opened one showed."""

    opened: list["Labelled"]

    def __init__(self) -> None:
        self.shown: list[tuple[int, str, float]] = []
        self.closed = False
        Labelled.opened.append(self)

    @staticmethod
    def fits(window: int) -> bool:
        rect = win32.window_rect(window)
        return rect is not None and rect.width > 250

    def show(self, window: int, text: str, share: float) -> None:
        self.shown.append((window, text, share))

    def close(self) -> None:
        self.closed = True


def without_handle(element: FakeElement) -> FakeElement:
    """Most elements have no window handle of their own."""
    for each in [element, *element._descendants()]:
        each.native_window_handle = 0
    return element


BOOKS = """
from wintestkit import Element, Elements, Page, Window

class Book(Page):
    window = Window("Name", "Demo")
    title = Element("Name", "Title")
    home = Element("Name", "Home")

class Recent(Book):
    others = Elements("Name", "Other")

class New(Book):
    cover = Element("Name", "Cover")

class Reader(Page):
    window = Window("Name", "Demo")
    text = Element("Name", "Text")
"""


class Desktop:
    """An application whose page can be changed, and what is boxed in it."""

    def __init__(self) -> None:
        self.cfg: Any = None
        self.minimized = False
        self.window = FakeElement("Window", "Demo", rect=Rect(0, 0, 800, 600))
        self.app: Any = FakeApp([self.window])
        self.running = True
        self.home = self.window.add(FakeElement("Button", "Home", rect=Rect(0, 0, 50, 20)))
        self.show_login()

    def show_login(self) -> None:
        street = FakeElement("Edit", "Street", rect=Rect(20, 220, 100, 20))
        address = FakeElement("Group", "Address", rect=Rect(10, 200, 300, 80), children=[street])
        self.user = FakeElement("Edit", "User", rect=Rect(10, 100, 100, 20))
        self._open(FakeElement("Pane", "Login", children=[self.user, address]))

    def show_results(self) -> None:
        rows = [FakeElement("ListItem", "Row", rect=Rect(0, 50 + 20 * i, 90, 20)) for i in range(3)]
        self._open(FakeElement("Pane", "Results", children=rows))

    def _open(self, page: FakeElement) -> None:
        page.rect = Rect(0, 30, 800, 570)
        for old in self.window.children_list[1:]:
            for element in [old, *old._descendants()]:
                element.rect = None
        self.window.children_list[1:] = []
        self.window.add(without_handle(page))

    def keep_page(self) -> list[tuple[FakeElement, Rect | None]]:
        """The open page, which many applications show again instead of making a new one."""
        page = self.window.children_list[1]
        return [(element, element.rect) for element in [page, *page._descendants()]]

    def bring_back(self, kept: list[tuple[FakeElement, Rect | None]]) -> None:
        self._open(kept[0][0])
        for element, rect in kept:
            element.rect = rect

    def boxed(self) -> dict[str, dict[str, Rect]]:
        """The names and bounds on screen, by the title of the window."""
        titles = {window.native_window_handle: window.name for window in self.app.windows}
        shown = [each.pictures[-1] for each in Boxed.opened if not each.closed]
        return {titles.get(picture.window, "gone"): picture.boxes for picture in shown}


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desktop]:
    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    Boxed.opened, Labelled.opened = [], []
    desktop = Desktop()
    desktop.cfg = load_config(tmp_path)
    windows = lambda: {each.native_window_handle: each for each in desktop.app.windows}  # noqa: E731

    def root(hwnd: int) -> int:
        home = hwnd == desktop.home.native_window_handle  # the only control with a handle
        return desktop.window.native_window_handle if home else hwnd

    def draw(
        levels: list[Level], window: int, anchor: Rect, thickness: int, *, page_color: str
    ) -> Any:
        assert anchor == windows()[window].rect
        assert all(level.node_id == str(level.name) for level in levels)
        boxes = {str(level.name): level.rect for level in levels}
        return SimpleNamespace(window=window, boxes=boxes, color=page_color)

    monkeypatch.setattr(overlay, "BoxesOverlay", Boxed)
    monkeypatch.setattr(overlay, "ProgressLabel", Labelled)
    monkeypatch.setattr(overlay, "draw_boxes", draw)
    monkeypatch.setattr(page_boxes, "PROGRESS_AFTER", 1000.0)  # see ``progress``
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    monkeypatch.setattr(win32, "root_window", root)
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: desktop.minimized)
    monkeypatch.setattr(win32, "IsWindow", lambda hwnd: hwnd in windows())
    monkeypatch.setattr(
        win32, "window_rect", lambda hwnd: windows()[hwnd].rect if hwnd in windows() else None
    )
    monkeypatch.setattr(FakeApp, "pids", property(lambda self: [1] if desktop.running else []))
    monkeypatch.setattr(win32, "seconds_since_input", lambda: 1000.0)
    monkeypatch.setattr(page_boxes, "FOLLOW", 0.01)
    monkeypatch.setattr(page_boxes, "LOOK_GAP", 0.01)
    monkeypatch.setattr(page_boxes, "SOON", 0.0)
    # Before Python 3.13 this clock ticks every 15 ms on Windows, so a look could seem to take no
    # time, and a test that holds the next one back by a multiple of it would not.
    monkeypatch.setattr(page_boxes, "time", SimpleNamespace(monotonic=time.perf_counter))
    yield desktop
    runtime.reset()


@pytest.fixture
def loader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleLoader]:
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "boxed_pages.py").write_text(SOURCE, encoding="utf-8")
    loader = ModuleLoader(load_config(tmp_path))
    yield loader
    loader._purge_project_modules()


@pytest.fixture
def pages(loader: ModuleLoader) -> list[PageElements]:
    return page_boxes.load_pages(loader)


class Shown:
    """One request, and everything it reported."""

    def __init__(self, desktop: Desktop, pages: list[PageElements]) -> None:
        self.boxes = PageBoxes()
        self.states: list[BoxesState] = []
        self.opened: list[tuple[str, Any, str]] = []
        self.desktop, self.pages = desktop, pages

    def show(self) -> None:
        turn = self.boxes.take_turn()
        app, cfg = self.desktop.app, self.desktop.cfg
        self.boxes.show(turn, app, cfg, self.pages, self.states.append, self.open)

    def open(self, name: str, element: Any) -> None:
        self.opened.append((name, element, threading.current_thread().name))

    def names(self) -> list[tuple[str, int, int]]:
        if not self.states:
            return []
        return [(page.name, page.on_screen, page.elements) for page in self.states[-1].pages]


@pytest.fixture
def shown(desktop: Desktop, pages: list[PageElements]) -> Iterator[Shown]:
    shown = Shown(desktop, pages)
    yield shown
    shown.boxes.hide()
    wait_until(lambda: not watching())


def watching() -> bool:
    return any(thread.name == "wtk-page-boxes" for thread in threading.enumerate())


def wait_until(condition: Callable[[], object], seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


LOGIN = {
    "Login.root": Rect(0, 30, 800, 570),
    "Login.user": Rect(10, 100, 100, 20),
    "Login.address.root": Rect(10, 200, 300, 80),
    "Login.address.street": Rect(20, 220, 100, 20),
    # Login only searches its own root; the page it extends is open as well and finds it.
    "Shell.home": Rect(0, 0, 50, 20),
}


def test_pages_are_listed_without_windows_components_and_empty_pages(
    loader: ModuleLoader, pages: list[PageElements]
) -> None:
    assert {page.page.__name__: page.names for page in pages} == {
        "Shell": ("home",),
        "Login": ("home", "root", "user", "missing", "address.root", "address.street"),
        "Results": ("home", "root", "rows", "first"),
        "Settings": ("save",),
    }
    assert loader.root is not None


def test_a_page_file_that_does_not_import_is_left_out(loader: ModuleLoader) -> None:
    (loader.root / "broken_page.py").write_text(
        "from wintestkit import Page\nimport nowhere_to_be_found\nclass Broken(Page): ...\n",
        encoding="utf-8",
    )
    assert "Login" in {page.page.__name__ for page in page_boxes.load_pages(loader)}


def test_the_pages_are_read_again_only_after_a_file_changed(loader: ModuleLoader) -> None:
    boxes = PageBoxes()
    first = boxes.pages_of(loader)
    assert boxes.pages_of(loader) is first
    file = loader.root / "boxed_pages.py"
    file.write_text(
        SOURCE.replace('"Save")', '"Save")\n    undo = Element("Name", "Undo")'), encoding="utf-8"
    )
    again = {page.page.__name__: page.names for page in boxes.pages_of(loader)}
    assert again["Settings"] == ("save", "undo")


def test_the_elements_of_the_open_page_are_boxed_and_named(desktop: Desktop, shown: Shown) -> None:
    shown.show()
    wait_until(lambda: shown.states)
    assert desktop.boxed() == {"Demo": LOGIN}
    assert shown.names() == [("Login", 4, 6), ("Shell", 1, 1)]
    assert shown.states[0].to_dict() == {
        "pages": [
            {"page": "Login", "elements": 6, "onScreen": 4},
            {"page": "Shell", "elements": 1, "onScreen": 1},
        ]
    }


def test_another_page_and_another_window_change_the_boxes(desktop: Desktop, shown: Shown) -> None:
    shown.show()
    wait_until(lambda: shown.names())
    desktop.show_results()
    wait_until(lambda: shown.names()[0][0] == "Results")
    assert shown.names() == [("Results", 3, 4), ("Shell", 1, 1)]
    assert set(desktop.boxed()["Demo"]) == {
        "Results.root",
        "Results.rows[0]",
        "Results.rows[1]",
        "Results.rows[2]",
        "Results.first",
        "Shell.home",
    }
    save = without_handle(FakeElement("Button", "Save", rect=Rect(110, 110, 50, 20)))
    settings = FakeElement("Window", "Settings", rect=Rect(100, 100, 200, 100), children=[save])
    desktop.app.windows.append(settings)
    desktop.home.rect = None  # something left the screen, so it looks again
    wait_until(lambda: "Settings" in desktop.boxed())
    assert desktop.boxed()["Settings"] == {"Settings.save": Rect(110, 110, 50, 20)}
    desktop.app.windows.remove(settings)
    wait_until(lambda: "Settings" not in desktop.boxed() and "gone" not in desktop.boxed())
    assert "Results.root" in desktop.boxed()["Demo"]


def test_the_boxes_follow_their_elements_without_looking_for_the_page_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)  # once more, in case the page was still filling
    desktop.user.rect = Rect(10, 60, 100, 20)
    wait_until(lambda: desktop.boxed()["Demo"]["Login.user"] == Rect(10, 60, 100, 20))
    # The same boxes are not drawn again.
    pictures = len(Boxed.opened[0].pictures)
    time.sleep(0.05)
    assert (len(looks), len(Boxed.opened[0].pictures)) == (2, pictures)
    assert len(shown.states) == 1


def test_a_minimised_window_keeps_its_boxes_for_later(desktop: Desktop, shown: Shown) -> None:
    shown.show()
    wait_until(lambda: shown.states)
    desktop.minimized = True
    pictures = len(Boxed.opened[0].pictures)
    desktop.window.rect = Rect(-32000, -32000, 160, 28)
    time.sleep(0.05)
    assert not Boxed.opened[0].closed and len(Boxed.opened[0].pictures) == pictures
    desktop.window.rect, desktop.minimized = Rect(5, 5, 800, 600), False
    wait_until(lambda: len(Boxed.opened[0].pictures) > pictures)
    assert desktop.boxed() == {"Demo": LOGIN}


def test_no_open_page_and_a_closed_application_are_reported(desktop: Desktop, shown: Shown) -> None:
    desktop.window.name = "Another"
    shown.show()
    wait_until(lambda: shown.states)
    assert shown.states == [BoxesState()]
    desktop.window.name = "Demo"
    shown.show()
    wait_until(lambda: shown.names())
    desktop.running = False
    desktop.app.windows.clear()
    wait_until(lambda: shown.states[-1].message)
    assert shown.states[-1] == BoxesState(message="The app isn't running.")
    assert desktop.boxed() == {}
    wait_until(lambda: not watching())


def test_a_busy_application_keeps_its_boxes_and_is_asked_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    busy = True
    find = page_boxes._Watch._find
    monkeypatch.setattr(page_boxes, "RETRY", 0.02)

    def answer(self: Any, there: Any) -> Any:
        if busy:
            raise InspectorDeadlineError("no answer", code="timeout")
        return find(self, there)

    monkeypatch.setattr(page_boxes._Watch, "_find", answer)
    shown.show()
    wait_until(lambda: shown.states)
    assert shown.states[-1].message == (
        "The app isn't responding. The boxes come back when it does."
    )
    busy = False
    wait_until(lambda: shown.names())
    busy = True
    desktop.home.rect = None
    wait_until(lambda: "Shell.home" not in desktop.boxed()["Demo"])
    time.sleep(0.05)
    assert "Login.user" in desktop.boxed()["Demo"]
    assert shown.states[-1].message is None


def test_bounds_that_cannot_be_read_now_leave_the_boxes_as_they_are(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    failing = True
    # The time an unanswered read took is no reason to wait longer until the next one.
    monkeypatch.setattr(page_boxes, "RETRY", 0.02)
    monkeypatch.setattr(page_boxes, "FOLLOW_SHARE", 1000)

    def as_live(self: FakeElement) -> FakeElement:
        if failing:
            time.sleep(0.01)
            raise UIAError("no answer")
        if self is desktop.user:
            raise UIAError("gone", element_gone=True)
        return self

    monkeypatch.setattr(FakeElement, "as_live", as_live)
    time.sleep(0.05)
    assert desktop.boxed() == {"Demo": LOGIN}
    before = len(Boxed.opened[0].pictures)
    failing = False
    wait_until(lambda: len(Boxed.opened[0].pictures) > before)
    assert "Login.user" not in Boxed.opened[0].pictures[before].boxes


def test_one_slow_read_does_not_delay_the_next_but_slow_reads_do(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses: list[float] = []
    reads = iter([0.0, 0.06, 0.0, 0.06, 0.06])

    def wait(self: Any) -> bool:
        pauses.append(self._pause)
        return False

    def draw(self: Any) -> bool:
        try:
            time.sleep(next(reads))
        except StopIteration:
            shown.boxes.take_turn()
        return True

    monkeypatch.setattr(page_boxes, "FOLLOW", 0.04)
    monkeypatch.setattr(page_boxes._Watch, "_look", lambda self, there: None)
    monkeypatch.setattr(page_boxes._Watch, "_wait", wait)
    monkeypatch.setattr(page_boxes._Watch, "_draw", draw)
    shown.show()
    wait_until(lambda: not watching())
    assert pauses[:5] == [page_boxes.FOLLOW] * 5
    assert pauses[5] >= 4 * 0.05


def test_a_page_class_that_raises_does_not_take_the_others_with_it(
    desktop: Desktop, shown: Shown
) -> None:
    class Broken(shown.pages[0].page):  # type: ignore[name-defined]
        def __init__(self, *args: Any) -> None:
            raise RuntimeError("needs an account")

    shown.pages = [PageElements(Broken, ("home",)), *shown.pages]
    shown.show()
    wait_until(lambda: shown.names())
    assert desktop.boxed() == {"Demo": LOGIN}


def test_a_page_of_another_program_that_is_not_running_does_not_take_the_others_with_it(
    desktop: Desktop, shown: Shown, loader: ModuleLoader, tmp_path: Path
) -> None:
    (tmp_path / "side_pages.py").write_text(SIDE, encoding="utf-8")
    shown.pages = page_boxes.load_pages(loader)
    assert "Side" in [each.page.__name__ for each in shown.pages]
    shown.show()
    wait_until(lambda: shown.states)
    assert shown.names()[0][0] == "Login"
    assert desktop.boxed() == {"Demo": LOGIN}
    desktop.running = False
    wait_until(lambda: shown.states[-1].message == page_boxes.CLOSED)


def test_an_unexpected_failure_takes_the_boxes_away_and_says_so(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown.show()
    wait_until(lambda: shown.states)

    def fail(*args: Any) -> Any:
        raise RuntimeError("no more memory")

    monkeypatch.setattr(page_boxes._Watch, "_read_again", fail)
    wait_until(lambda: shown.states[-1].message)
    assert shown.states[-1] == BoxesState(message="no more memory")
    assert desktop.boxed() == {}


def test_only_the_latest_request_draws(desktop: Desktop, pages: list[PageElements]) -> None:
    boxes = PageBoxes()
    states: list[BoxesState] = []
    ignore = lambda name, element: None  # noqa: E731
    first, second = boxes.take_turn(), boxes.take_turn()
    boxes.show(first, desktop.app, desktop.cfg, pages, states.append, ignore)
    assert not watching()
    assert not boxes.draw(first, {1: SimpleNamespace(window=1, boxes={})})  # type: ignore[dict-item]
    assert not boxes.hide(first)
    boxes.show(second, desktop.app, desktop.cfg, pages, states.append, ignore)
    wait_until(lambda: states)
    # A new request leaves the boxes until it has found its own, then keeps using the overlay.
    third = boxes.take_turn()
    wait_until(lambda: not watching())
    assert desktop.boxed() == {"Demo": LOGIN}
    boxes.show(third, desktop.app, desktop.cfg, pages, states.append, ignore)
    wait_until(lambda: len(states) == 2)
    assert len(Boxed.opened) == 1
    boxes.hide()
    assert desktop.boxed() == {}
    wait_until(lambda: not watching())
    assert states == [states[0]] * 2


def test_long_collections_are_cut_off(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_boxes, "MAX_ITEMS", 2)
    desktop.show_results()
    shown.show()
    wait_until(lambda: shown.names())
    assert "Results.rows[1]" in desktop.boxed()["Demo"]
    assert "Results.rows[2]" not in desktop.boxed()["Demo"]


class Changes:
    """Stands in for ``EventWaiter``: the changes that each process reports."""

    happened: dict[str, threading.Event]
    closed: list[str]

    def __init__(self, client: str, kinds: set[str]) -> None:
        assert "treeChanged" in kinds
        self.client = client

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        Changes.closed.append(self.client)

    def wait(self, seconds: float, *, fallback: float) -> str:
        happened = Changes.happened[self.client].wait(0.01)
        if happened:  # otherwise a change that came just after the wait would be lost
            Changes.happened[self.client].clear()
        return "event" if happened else "timeout"


@pytest.fixture
def changes(monkeypatch: pytest.MonkeyPatch) -> dict[str, threading.Event]:
    """The changes that the application and its companion report when set."""
    clients = {1: "app", 2: "companion"}
    Changes.happened, Changes.closed = {name: threading.Event() for name in clients.values()}, []
    sessions = SimpleNamespace(
        clients_for_pids=lambda pids: [clients[pid] for pid in sorted(pids)], close=lambda: None
    )
    monkeypatch.setattr(change_listener, "EventWaiter", Changes)
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: sessions)
    return Changes.happened


def count_looks(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The names of the pages that were open, for every time their elements are looked for."""
    looks: list[list[str]] = []
    find = page_boxes._Watch._find

    def count(self: Any, there: list[PageElements]) -> Any:
        found = find(self, there)
        looks.append([page.page.__name__ for page in there])
        return found

    monkeypatch.setattr(page_boxes._Watch, "_find", count)
    return looks


@pytest.mark.parametrize("process", ["app", "companion"])
def test_a_change_that_any_process_reports_makes_it_look_again(
    desktop: Desktop,
    shown: Shown,
    changes: dict[str, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
    process: str,
) -> None:
    desktop.app.companion_map = {"Helper.exe": [2]}
    looks = count_looks(monkeypatch)
    desktop.window.children_list[1:] = []
    shown.show()
    wait_until(lambda: len(looks) == 2)
    desktop.show_login()  # nothing that has a box left the screen
    time.sleep(0.05)
    assert shown.names() == [("Shell", 1, 1)]
    changes[process].set()
    wait_until(lambda: shown.names()[0][0] == "Login")
    shown.boxes.hide()
    wait_until(lambda: sorted(Changes.closed) == ["app", "companion"])


def test_other_open_pages_are_noticed_long_before_the_next_look_is_due(
    desktop: Desktop,
    shown: Shown,
    changes: dict[str, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    monkeypatch.setattr(page_boxes, "ASK_SHARE", 100_000)
    desktop.window.name = "Another"
    changes["app"].set()
    wait_until(lambda: len(looks) == 3)
    # Looking for the elements themselves waits: the same pages are still open.
    desktop.window.name = "Demo"
    changes["app"].set()
    wait_until(lambda: len(looks) == 5)
    changes["app"].set()
    time.sleep(0.05)
    assert looks[2:] == [[], ["Login", "Shell"], ["Login", "Shell"]]


def test_a_page_that_opens_while_another_is_looked_at_is_not_kept_waiting(
    desktop: Desktop,
    shown: Shown,
    changes: dict[str, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looked: list[str] = []
    elements = page_boxes._Watch._elements

    def switch(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked.append(f"{page.__name__}.{name}")
        if looked[-1] == "Login.root":
            desktop.show_results()
            changes["app"].set()
            wait_until(lambda: not changes["app"].is_set())
            time.sleep(0.05)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", switch)
    shown.show()
    wait_until(lambda: shown.states)
    assert shown.names() == [("Results", 3, 4), ("Shell", 1, 1)]
    assert "Results.rows[2]" in desktop.boxed()["Demo"]
    assert [name for name in looked if name.startswith("Login")] == ["Login.root"]


def test_a_search_that_ends_after_its_page_was_left_keeps_the_boxes_of_the_open_page(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    login = desktop.keep_page()
    drawn: list[int] = []
    elements = page_boxes._Watch._elements

    def go_back(self: Any, page: Any, name: str, extending: Any) -> Any:
        found = elements(self, page, name, extending)
        if name == "first" and not drawn:  # the last one of the page that is looked at
            desktop.bring_back(login)
            self._hear()
            self._ask_from = time.monotonic() + 60  # the pages have only just been asked for
            drawn.append(len(Boxed.opened[0].pictures))
        return found

    monkeypatch.setattr(page_boxes._Watch, "_elements", go_back)
    desktop.show_results()
    wait_until(lambda: drawn and len(looks) >= 4 and desktop.boxed() == {"Demo": LOGIN})
    assert all("Login.user" in each.boxes for each in Boxed.opened[0].pictures[drawn[0] :])


def test_a_search_starts_again_when_its_page_was_replaced_by_a_new_one(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[str] = []
    elements = page_boxes._Watch._elements

    def leave_and_return(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked.append(name)
        if len(looked) == 4:
            desktop.show_login()
            time.sleep(0.02)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", leave_and_return)
    shown.show()
    wait_until(lambda: shown.states)
    assert looked[:5] == ["root", "user", "missing", "address.root", "root"]
    assert desktop.boxed() == {"Demo": LOGIN}


def test_what_was_missing_and_has_appeared_since_is_looked_for_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    looked: list[str] = []
    elements = page_boxes._Watch._elements
    login = desktop.window.children_list[1]
    address = login.children_list.pop()
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    monkeypatch.setattr(page_boxes, "LOOK_AGAIN", 60)

    def fill(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked.append(name)
        if name == "home" and address not in login.children_list:
            login.children_list.append(address)
            self._opening = False
            self._hear()
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", fill)
    shown.show()
    wait_until(lambda: looks)
    assert desktop.boxed() == {"Demo": LOGIN}
    assert looked.count("address.root") == looked.count("address.street") == 2
    assert looked.count("root") == looked.count("user") == 1
    assert looks == [["Login", "Shell"]]


def test_a_page_that_the_application_kept_has_its_boxes_back_before_they_are_found_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    elements = page_boxes._Watch._elements
    held, back = threading.Event(), False
    monkeypatch.setattr(page_boxes, "KEEP", 0)

    def find(self: Any, page: Any, name: str, extending: Any) -> Any:
        if back:
            held.wait(5)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", find)
    shown.show()
    wait_until(lambda: len(looks) == 2 and desktop.boxed() == {"Demo": LOGIN})
    login = desktop.keep_page()
    desktop.show_results()
    wait_until(lambda: shown.names()[0][0] == "Results")
    back = True
    desktop.bring_back(login)
    desktop.user.rect = moved = Rect(10, 130, 100, 20)  # not where it was before
    try:
        wait_until(lambda: "Login.user" in desktop.boxed().get("Demo", {}))
        assert desktop.boxed() == {"Demo": {**LOGIN, "Login.user": moved}}
    finally:
        held.set()


def test_what_only_the_page_declares_comes_first_and_what_was_missing_last(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[list[str]] = []
    find, elements = page_boxes._Watch._find, page_boxes._Watch._elements

    def start(self: Any, there: Any) -> Any:
        looked.append([])
        return find(self, there)

    def look(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked[-1].append(f"{page.__name__}.{name}")
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_find", start)
    monkeypatch.setattr(page_boxes._Watch, "_elements", look)
    shown.show()
    wait_until(lambda: len(looked) > 2 or (len(looked) == 2 and len(looked[1]) >= 7))
    own = ["Login.root", "Login.user", "Login.missing", "Login.address.root"]
    assert looked[0][:4] == own
    assert looked[0][4:7] == ["Login.address.street", "Login.home", "Shell.home"]
    assert looked[1][:3] == ["Login.root", "Login.user", "Login.address.root"]
    assert set(looked[1][5:7]) == {"Login.missing", "Login.home"}


def test_a_page_that_the_application_made_anew_is_not_held_up_by_what_it_had_before(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[str] = []
    elements = page_boxes._Watch._elements
    old: list[FakeElement] = []
    read: list[FakeElement] = []
    as_live = FakeElement.as_live

    def look(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked.append(f"{page.__name__}.{name}")
        return elements(self, page, name, extending)

    def live(self: FakeElement) -> FakeElement:
        if self in old:
            read.append(self)
        return as_live(self)

    monkeypatch.setattr(page_boxes._Watch, "_elements", look)
    monkeypatch.setattr(FakeElement, "as_live", live)
    shown.show()
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN} and shown.states)
    old += [element for element, _ in desktop.keep_page()]
    desktop.show_results()
    wait_until(lambda: shown.names()[0][0] == "Results")
    time.sleep(0.1)
    looked.clear()
    read.clear()
    desktop.show_login()
    wait_until(lambda: "Login.home" in looked)
    # What it extends waits, although what it declares itself was there before and that was not.
    login = [name for name in looked if name.startswith("Login")]
    assert set(login[:4]) >= {"Login.root", "Login.user", "Login.address.root"}
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN})
    # Once, to see whether they are back. Its root tells whether the page is, so that is read more.
    assert len([each for each in read if each is not old[0]]) < len(old)


def test_what_left_the_screen_some_time_ago_is_no_longer_read(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[FakeElement] = []
    as_live = FakeElement.as_live

    def live(self: FakeElement) -> FakeElement:
        read.append(self)
        return as_live(self)

    monkeypatch.setattr(FakeElement, "as_live", live)
    monkeypatch.setattr(page_boxes, "KEEP", 0.1)
    shown.show()
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN} and shown.states)
    login = [element for element, _ in desktop.keep_page()]
    slow = page_boxes._Watch._elements

    def look(self: Any, page: Any, name: str, extending: Any) -> Any:
        time.sleep(0.05)
        if name == "first":  # by now it is long known that another page is open
            read.clear()
        return slow(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", look)
    for each in login:
        each.rect = None
    time.sleep(0.2)
    desktop.show_results()
    desktop.home.rect = None  # so that the pages are asked for
    wait_until(lambda: shown.names()[0][0] == "Results")
    assert not set(map(id, login)) & set(map(id, read))


@pytest.mark.parametrize("noticed", ["at once", "later"])
@pytest.mark.parametrize("page", ["kept", "made anew"])
def test_what_was_not_reached_before_the_page_was_left_comes_before_what_has_a_box(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch, noticed: str, page: str
) -> None:
    looked: list[str] = []
    elements = page_boxes._Watch._elements
    login = desktop.keep_page()
    left = False

    def leave(self: Any, page: Any, name: str, extending: Any) -> Any:
        nonlocal left
        looked.append(f"{page.__name__}.{name}")
        if looked[-1] == "Login.missing" and not left:
            left = True
            desktop.show_results()
            time.sleep(0.02)
            if noticed == "later":  # so the rest is looked for on the page that opened meanwhile
                self._ask_soon = self._ask_from = time.monotonic() + 60
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", leave)
    shown.show()
    wait_until(lambda: shown.names() and shown.names()[0][0] == "Results")
    assert ("Login.address.root" in looked) == (noticed == "later")
    looked.clear()
    if page == "kept":
        desktop.bring_back(login)
        wait_until(lambda: "Login.user" in looked)
        before = looked[: looked.index("Login.user")]
        assert {"Login.root", "Login.address.root", "Login.address.street"} <= set(before)
    else:  # then nothing has a box, and what only the page declares comes first
        desktop.show_login()
        wait_until(lambda: "Login.home" in looked)
        before = looked[: looked.index("Login.home")]
        assert {"Login.root", "Login.user", "Login.address.street"} <= set(before)


def test_a_page_counts_as_closed_once_what_tells_that_it_is_open_has_left(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_boxes, "MANY", 2)  # however many boxes leave, there are more
    monkeypatch.setattr(page_boxes, "QUIET", 60)
    shown.show()
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN})
    time.sleep(0.1)
    monkeypatch.setattr(page_boxes, "ASK_SHARE", 100_000)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    desktop.user.rect = None  # one box of many
    wait_until(lambda: "Login.user" not in desktop.boxed()["Demo"])
    desktop.show_results()
    wait_until(lambda: "Results.root" in desktop.boxed().get("Demo", {}), 2)


def test_the_pages_are_asked_for_again_at_once_if_they_change_meanwhile(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    is_open, switched = targets.is_open, threading.Event()

    def ask(app: Any, page: Any, anchor: Any) -> bool:
        there = is_open(app, page, anchor)
        if switch and not switched.is_set() and page.__name__ == "Results":
            desktop.show_results()  # so what was said about it, and about the page before, is wrong
            time.sleep(0.05)
            switched.set()
        return there

    switch = False
    looks = count_looks(monkeypatch)
    monkeypatch.setattr(targets, "is_open", ask)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    monkeypatch.setattr(page_boxes, "LOOK_GAP", 0.6)
    shown.show()
    wait_until(lambda: len(looks) == 2)  # the page had just opened, so it is looked at twice
    time.sleep(0.7)
    switch = True
    desktop.user.rect = None
    wait_until(switched.is_set)
    wait_until(lambda: "Results.root" in desktop.boxed().get("Demo", {}), 0.4)


def test_a_page_that_went_away_as_the_search_began_is_soon_looked_at_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[str] = []
    elements = page_boxes._Watch._elements

    def away_at_first(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked.append(name)
        if len(looked) == 1:
            raise UIAError("not there now")
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", away_at_first)
    shown.show()
    wait_until(lambda: shown.states)
    assert looked[:3] == ["root", "root", "user"]
    assert desktop.boxed() == {"Demo": LOGIN}


def test_the_first_change_after_a_while_is_answered_at_once(
    desktop: Desktop,
    shown: Shown,
    changes: dict[str, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(page_boxes, "QUIET", 0.3)
    desktop.window.children_list[1:] = []  # a page that nothing is defined for
    shown.show()
    wait_until(lambda: "Shell.home" in desktop.boxed().get("Demo", {}))
    changes["app"].set()
    monkeypatch.setattr(page_boxes, "ASK_SHARE", 100_000)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    time.sleep(0.5)
    desktop.show_results()
    changes["app"].set()
    wait_until(lambda: "Results.root" in desktop.boxed()["Demo"], 2)


def test_what_two_pages_share_is_named_after_the_open_one_before_it_is_found_again(
    desktop: Desktop,
    shown: Shown,
    loader: ModuleLoader,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "tab_pages.py").write_text(TABS, encoding="utf-8")
    shown.pages = [
        page for page in page_boxes.load_pages(loader) if page.page.__module__ == "tab_pages"
    ]
    tabs = [without_handle(FakeElement("Tab", "Tab", rect=Rect(60 * i, 0, 50, 20))) for i in (1, 2)]
    for tab in tabs:
        desktop.window.add(tab)
    one, two = (FakeElement("Edit", name, rect=Rect(10, 100, 90, 20)) for name in ("One", "Two"))
    desktop.window.children_list[1].name = "Other"
    desktop.window.add(without_handle(one))
    held, elements, hold = threading.Event(), page_boxes._Watch._elements, False

    def find(self: Any, page: Any, name: str, extending: Any) -> Any:
        if hold:
            held.wait(5)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", find)
    shown.show()
    wait_until(lambda: shown.names() == [("First", 3, 3)])
    names = {"First.one", "First.home", "First.tabs[0]", "First.tabs[1]"}
    assert set(desktop.boxed()["Demo"]) == names
    hold = True
    one.rect = None
    desktop.window.children_list.remove(one)
    desktop.window.add(without_handle(two))
    try:
        shared = {"Second.home", "Second.tabs[0]", "Second.tabs[1]"}
        wait_until(lambda: set(desktop.boxed()["Demo"]) == shared, 3)
    finally:
        held.set()
    wait_until(lambda: set(desktop.boxed()["Demo"]) == {"Second.two", *shared})


@pytest.mark.parametrize(
    ("there", "switches"),
    # The first time, its root, that of the page it extends, and one more were read.
    [(False, [4]), (True, [4]), (True, [4, 11, 18])],
    ids=["it is back", "it has closed", "each time it is read"],
)
def test_a_page_that_opens_or_closes_during_a_read_is_never_drawn_in_part(
    desktop: Desktop,
    shown: Shown,
    monkeypatch: pytest.MonkeyPatch,
    there: bool,
    switches: list[int],
) -> None:
    monkeypatch.setattr(page_boxes, "READ_AT_ONCE", 3)
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2 and desktop.boxed() == {"Demo": LOGIN})
    login = desktop.keep_page()
    as_live, read, begun = FakeElement.as_live, list[FakeElement](), False
    read_again, there_after = page_boxes._Watch._read_again, list[set[str]]()

    def reading(self: Any) -> None:
        read_again(self)
        if begun:
            there_after.append({each.name for each in self._found if each.rect is not None})

    def switch() -> None:
        away = login[0][0].rect is not None
        for element, rect in login:
            element.rect = None if away else rect

    def live(self: FakeElement) -> FakeElement:
        nonlocal begun
        begun = begun or self is login[0][0]  # its root, which each read starts with
        if begun:
            read.append(self)
            if len(read) in switches:
                switch()
        return as_live(self)

    if not there:
        switch()
    before = len(Boxed.opened[0].pictures)
    monkeypatch.setattr(page_boxes._Watch, "_read_again", reading)
    monkeypatch.setattr(FakeElement, "as_live", live)
    wait_until(lambda: len(read) > 40)
    left = {"Shell.home": LOGIN["Shell.home"]}
    pictures = [each.boxes for each in Boxed.opened[0].pictures[before:]]
    assert all(each in (LOGIN, left) for each in pictures)
    assert desktop.boxed() == {"Demo": left if there else LOGIN}
    # It is right at once, or as it was before if the page did not stay long enough to be read.
    assert there_after[0] == set(left if there and len(switches) == 1 else LOGIN)


def test_going_back_to_a_page_is_noticed_before_every_other_page_was_asked_for(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    looked: list[str] = []
    found_by_then: list[str] = []
    is_open, elements = targets.is_open, page_boxes._Watch._elements
    looks = count_looks(monkeypatch)

    def ask(app: Any, page: Any, anchor: Any) -> bool:
        if page.__name__ == "Settings" and "Settings" not in asked:
            found_by_then[:] = looked
        asked.append(page.__name__)
        return is_open(app, page, anchor)

    def look(self: Any, page: Any, name: str, extending: Any) -> Any:
        looked.append(f"{page.__name__}.{name}")
        time.sleep(0.02)
        return elements(self, page, name, extending)

    monkeypatch.setattr(targets, "is_open", ask)
    monkeypatch.setattr(page_boxes._Watch, "_elements", look)
    shown.show()
    wait_until(lambda: shown.names())
    desktop.show_results()
    wait_until(lambda: shown.names()[0][0] == "Results" and "Results" in looks[-1])
    asked.clear()
    looked.clear()
    before = len(looks)
    desktop.show_login()
    wait_until(lambda: len(looks) > before and "Login" in looks[before])
    first = asked[: len(asked) if "Settings" not in asked else asked.index("Settings")]
    assert {"Login", "Shell", "Results"} == set(first)
    wait_until(lambda: "Settings" in asked)  # it asks for the others once it has the elements
    assert "Shell.home" in found_by_then
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN})


@pytest.mark.parametrize("attached", [True, False])
def test_a_new_window_is_noticed_although_nothing_reports_it(
    desktop: Desktop,
    shown: Shown,
    changes: dict[str, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
    attached: bool,
) -> None:
    looks = count_looks(monkeypatch)
    handles: list[int] = [1001]
    monkeypatch.setattr(win32, "top_level_windows", lambda pids: list(handles))
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: 1 if hwnd == 1001 or attached else 3)
    known = runtime.inspector_sessions().clients_for_pids
    sessions = SimpleNamespace(clients_for_pids=lambda pids: known(set(pids) - {3}), close=int)
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: sessions)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    time.sleep(0.05)
    save = without_handle(FakeElement("Button", "Save", rect=Rect(110, 110, 50, 20)))
    settings = FakeElement("Window", "Settings", rect=Rect(100, 100, 200, 100), children=[save])
    if attached:
        desktop.app.windows.append(settings)
    handles.append(1002)
    if not attached:  # it is empty at first, and no inspector is in its process
        time.sleep(0.2)
        assert "Settings" not in desktop.boxed()
        desktop.app.windows.append(settings)
    wait_until(lambda: "Settings" in desktop.boxed(), 3)


def test_the_boxes_are_soon_back_when_a_second_window_like_theirs_has_closed(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = desktop.app.windows
    monkeypatch.setattr(
        win32, "top_level_windows", lambda pids: [each.native_window_handle for each in windows]
    )
    shown.show()
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN})
    windows.append(FakeElement("Window", "Demo", rect=Rect(0, 0, 800, 600)))
    wait_until(lambda: desktop.boxed() == {})  # which of the two is meant is not known
    time.sleep(0.2)
    windows.pop()
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN}, 2)


def test_a_page_that_is_replaced_by_a_new_one_gets_its_boxes_back_at_once(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    old = desktop.window.children_list[1]
    desktop.show_login()
    wait_until(lambda: len(looks) == 3, 2)
    wait_until(lambda: desktop.boxed() == {"Demo": LOGIN})
    assert old.rect is None


def test_the_open_pages_are_soon_asked_for_when_many_boxes_leave_the_screen_at_once(
    desktop: Desktop,
    shown: Shown,
    changes: dict[str, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looks, asked = count_looks(monkeypatch), []
    open_pages = page_boxes._Watch._open_pages

    def ask(self: Any, *args: Any, **options: Any) -> Any:
        asked.append(None)
        return open_pages(self, *args, **options)

    monkeypatch.setattr(page_boxes._Watch, "_open_pages", ask)
    monkeypatch.setattr(page_boxes, "LOOK_GAP_SHARE", 100_000)
    monkeypatch.setattr(page_boxes, "ASK_SHARE", 100_000)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    changes["app"].set()
    wait_until(lambda: len(asked) == 3)
    desktop.user.rect = None  # one of five: it was scrolled away, or hidden
    wait_until(lambda: "Login.user" not in desktop.boxed()["Demo"])
    time.sleep(0.05)
    assert (len(looks), len(asked)) == (2, 3)
    desktop.show_results()
    wait_until(lambda: len(looks) == 3)
    assert looks[2] == ["Results", "Shell"]


def test_the_boxes_of_a_page_that_opened_appear_as_they_are_found(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    waiting, go_on = threading.Event(), threading.Event()
    elements = page_boxes._Watch._elements

    def slow(self: Any, page: Any, name: str, extending: Any) -> Any:
        if name == "first":
            waiting.set()
            assert go_on.wait(5)
            time.sleep(0.02)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", slow)
    monkeypatch.setattr(page_boxes, "FOLLOW", 0.0)
    monkeypatch.setattr(page_boxes, "FOLLOW_SHARE", 0)
    states = len(shown.states)
    desktop.show_results()
    assert waiting.wait(5)
    # The home button was found before. It stays, and the old page's boxes are gone.
    rows = {f"Results.rows[{i}]": Rect(0, 50 + 20 * i, 90, 20) for i in range(3)}
    home, root = LOGIN["Shell.home"], Rect(0, 30, 800, 570)
    assert desktop.boxed() == {"Demo": {"Results.root": root, **rows, "Shell.home": home}}
    # The page that was left is no longer listed; the counts are told once they are complete.
    assert [state.pages for state in shown.states[states:]] == [(PageState("Shell", 1, 1),)]
    go_on.set()
    wait_until(lambda: shown.names()[0][0] == "Results")
    assert "Results.first" in desktop.boxed()["Demo"]


def test_a_page_that_is_still_filling_is_looked_at_again_until_it_is_complete(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_boxes, "FOLLOW", 0.0)
    monkeypatch.setattr(page_boxes, "FOLLOW_SHARE", 0)
    looks: list[None] = []
    find = page_boxes._Watch._find

    def fill(self: Any, there: list[PageElements]) -> Any:
        found = find(self, there)
        looks.append(None)
        if len(looks) == 1:  # nothing reports this
            late = FakeElement("Button", "Missing", rect=Rect(10, 400, 90, 20))
            desktop.window.children_list[1].add(without_handle(late))
        return found

    monkeypatch.setattr(page_boxes._Watch, "_find", fill)
    shown.show()
    wait_until(lambda: "Login.missing" in desktop.boxed().get("Demo", {}))
    wait_until(lambda: len(looks) == 3)
    time.sleep(0.05)
    assert len(looks) == 3


def test_a_new_request_replaces_the_boxes_of_the_one_before_at_once(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown.show()
    wait_until(lambda: shown.states)
    monkeypatch.setattr(page_boxes, "FOLLOW", 0.0)
    monkeypatch.setattr(page_boxes, "FOLLOW_SHARE", 0)
    shown.boxes.take_turn()
    wait_until(lambda: not watching())
    pictures = Boxed.opened[0].pictures
    drawn = len(pictures)
    shown.show()
    wait_until(lambda: len(shown.states) == 2)
    assert len(pictures[drawn].boxes) == len(LOGIN)


def test_boxes_move_with_their_window_and_wait_for_its_new_layout(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    monkeypatch.setattr(page_boxes, "FOLLOW", 60)
    boxes = Boxed.opened[0]
    time.sleep(0.05)
    watch: Any = boxes.moved.__self__  # the event that a settled window sets
    # Where they were read a moment ago, and the window has moved since.
    desktop.window.rect = Rect(100, 50, 800, 600)
    drawn = page_boxes._moved(LOGIN["Login.user"], Rect(0, 0, 800, 600), desktop.window.rect)
    assert drawn == Rect(110, 150, 100, 20)
    # With another size they are elsewhere in it: nothing is drawn until they are read again.
    assert page_boxes._moved(LOGIN["Login.user"], Rect(0, 0, 800, 600), Rect(0, 0, 9, 9)) is None
    pictures = len(boxes.pictures)
    desktop.window.rect, desktop.user.rect = Rect(0, 0, 900, 600), Rect(10, 100, 200, 20)
    boxes.moved()
    wait_until(lambda: len(boxes.pictures) > pictures)
    assert desktop.boxed()["Demo"]["Login.user"] == Rect(10, 100, 200, 20)
    assert not watch.is_set()


def test_bounds_read_while_the_window_moved_are_soon_read_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    monkeypatch.setattr(page_boxes, "UNMIX", 0.01)
    time.sleep(0.05)
    reads: list[None] = []
    as_live = FakeElement.as_live

    def moving(self: FakeElement) -> FakeElement:
        if self is desktop.user:
            reads.append(None)
        return as_live(self)

    window_rect, places = win32.window_rect, iter(range(1, 40))
    monkeypatch.setattr(FakeElement, "as_live", moving)
    monkeypatch.setattr(page_boxes, "FOLLOW", 60)
    wait_until(lambda: reads)
    time.sleep(0.05)
    reads.clear()

    def rect(hwnd: int) -> Rect | None:
        desktop.window.rect = Rect(next(places, 40), 0, 800, 600)
        return window_rect(hwnd)

    monkeypatch.setattr(win32, "window_rect", rect)
    Boxed.opened[0].moved()
    wait_until(lambda: len(reads) > 2)
    wait_until(lambda: next(places, None) is None)
    time.sleep(0.05)
    count = len(reads)
    time.sleep(0.05)
    assert len(reads) == count


def test_it_looks_less_often_the_longer_nothing_happens(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn = shown.boxes.take_turn()
    watch = page_boxes._Watch(
        shown.boxes, turn, desktop.app, desktop.cfg, [], shown.states.append, shown.open
    )
    watch._processes = frozenset({1})
    now = 1000.0
    monkeypatch.setattr(page_boxes.time, "monotonic", lambda: now)
    monkeypatch.setattr(win32, "has_attention", lambda processes: processes == {1})
    watch._active = now
    expected = {1: 1, page_boxes.AWAKE: 1, 2 * page_boxes.AWAKE: 2, 1000: page_boxes.CALMEST}
    for quiet, calm in expected.items():
        now = watch._active + quiet
        assert watch._calm() == calm
    # Input in the application counts, and input elsewhere does not.
    monkeypatch.setattr(win32, "seconds_since_input", lambda: 0.1)
    monkeypatch.setattr(win32, "has_attention", lambda processes: False)
    assert watch._calm() == page_boxes.CALMEST
    monkeypatch.setattr(win32, "has_attention", lambda processes: True)
    assert watch._calm() == 1


def test_an_application_has_attention_when_active_or_under_the_mouse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active, pointed = 11, 22
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: active)
    monkeypatch.setattr(win32, "GetCursorPos", lambda point: 1)
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: pointed)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: {11: 1, 22: 2}[hwnd])
    assert win32.has_attention({1}) and win32.has_attention({2, 5})
    assert not win32.has_attention({5})


def test_page_states_compare_by_value() -> None:
    assert BoxesState((PageState("Login", 6, 4),)) == BoxesState((PageState("Login", 6, 4),))


def test_a_new_colour_shows_at_once_and_stays(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    colors = lambda: [picture.color for picture in Boxed.opened[-1].pictures]  # noqa: E731
    shown.show()
    wait_until(lambda: len(looks) == 2)
    assert set(colors()) == {"#FF0000"}
    monkeypatch.setattr(page_boxes, "FOLLOW", 60)
    time.sleep(0.05)  # it is waiting for that long now
    shown.boxes.recolor("#00AAFF")
    wait_until(lambda: colors()[-1] == "#00AAFF")
    assert desktop.boxed() == {"Demo": LOGIN} and len(looks) == 2
    shown.boxes.hide()
    shown.show()
    wait_until(lambda: not Boxed.opened[-1].closed)
    assert set(colors()) == {"#00AAFF"}


def test_a_clicked_box_reports_the_first_of_its_elements(desktop: Desktop, shown: Shown) -> None:
    desktop.show_results()
    shown.show()
    wait_until(lambda: shown.states)
    row = desktop.window.children_list[1].children_list[1]
    Boxed.opened[0].click(("Results.rows[1]", "Results.first"))
    wait_until(lambda: shown.opened)
    # Not on the thread of the overlay, which holds up the mouse until it returns.
    assert shown.opened == [("Results.rows[1]", row, "wtk-open-box")]
    row.rect = None
    wait_until(lambda: "Results.rows[1]" not in desktop.boxed()["Demo"])
    Boxed.opened[0].click(("Results.rows[1]",))  # clicked just before its box went away
    time.sleep(0.05)
    assert len(shown.opened) == 1


# -- how far loading is ----------------------------------------------------------------------------


@pytest.fixture
def progress(desktop: Desktop, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every step is reported, however short loading is."""
    monkeypatch.setattr(page_boxes, "PROGRESS_AFTER", 0.0)
    monkeypatch.setattr(page_boxes, "PROGRESS_GAP", 0.0)
    monkeypatch.setattr(win32, "is_cloaked", lambda hwnd: False)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 0)
    monkeypatch.setattr(
        win32,
        "top_level_windows",
        lambda pids=None: [each.native_window_handle for each in desktop.app.windows],
    )


def steps(states: list[BoxesState]) -> list[Progress]:
    return [state.progress for state in states if state.progress is not None]


def visible_labels() -> list[Labelled]:
    return [label for label in Labelled.opened if not label.closed]


@pytest.mark.usefixtures("progress")
def test_loading_counts_the_pages_and_then_the_elements(desktop: Desktop, shown: Shown) -> None:
    shown.show()
    wait_until(lambda: shown.names())
    reported = steps(shown.states)
    asked = [each for each in reported if not each.pages]
    looked = [each for each in reported if each.pages]
    assert reported == asked + looked
    assert [(each.done, each.total) for each in asked] == [(done, 4) for done in range(4)]
    # As many as the page is said to have in the end, without those of the page it extends.
    assert [(each.pages, each.done, each.total) for each in looked] == [
        (("Login",), done, 6) for done in range(7)
    ]
    assert shown.states[-1].progress is None
    assert shown.names() == [("Login", 4, 6), ("Shell", 1, 1)]
    (label,) = Labelled.opened
    window = desktop.window.native_window_handle
    assert label.shown[0] == (window, "Looking for the open page\u2026", 0)
    assert label.shown[-1] == (window, "Finding boxes 6 of 6", 1)
    assert label.closed


@pytest.mark.usefixtures("progress")
def test_looking_again_at_the_same_page_shows_no_progress(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    count = len(shown.states)
    desktop.user.rect = None
    wait_until(lambda: shown.names() == [("Login", 3, 6), ("Shell", 1, 1)])
    assert not steps(shown.states[count:])
    # Neither does a request that finds the boxes of the one before, such as after saving a file.
    count = len(shown.states)
    shown.show()
    wait_until(lambda: len(shown.states) > count)
    assert not steps(shown.states[count:])
    assert len(Labelled.opened) == 1


@pytest.mark.usefixtures("progress")
def test_a_page_that_opens_shows_progress_unless_its_boxes_are_back_at_once(
    desktop: Desktop, shown: Shown
) -> None:
    shown.show()
    wait_until(lambda: shown.names())
    login = desktop.keep_page()
    count = len(shown.states)
    desktop.show_results()
    wait_until(lambda: shown.names() and shown.names()[0][0] == "Results")
    assert ("Results",) in {each.pages for each in steps(shown.states[count:])}
    assert Labelled.opened[-1].shown[-1][1].startswith("Finding boxes")
    wait_until(lambda: not visible_labels())
    # Elements are still looked for again, but there is no box to wait for.
    count = len(shown.states)
    labels = len(Labelled.opened)
    desktop.bring_back(login)
    wait_until(lambda: shown.names() and shown.names()[0][0] == "Login")
    assert ("Login",) in {each.pages for each in steps(shown.states[count:])}
    texts = [text for label in Labelled.opened[labels:] for _, text, _ in label.shown]
    assert not [text for text in texts if text.startswith("Finding")]
    assert not visible_labels()


@pytest.mark.usefixtures("progress")
def test_every_page_that_opens_at_once_is_counted(desktop: Desktop, shown: Shown) -> None:
    settings = FakeElement("Window", "Settings", rect=Rect(0, 0, 300, 200))
    settings.add(without_handle(FakeElement("Button", "Save", rect=Rect(5, 5, 50, 20))))
    desktop.app.windows.append(settings)
    shown.show()
    wait_until(lambda: shown.names())
    looked = [each for each in steps(shown.states) if each.pages]
    assert {(frozenset(each.pages), each.total) for each in looked} == {
        (frozenset({"Login", "Settings"}), 7)
    }
    assert sum(elements for name, _, elements in shown.names() if name != "Shell") == 7


@pytest.mark.usefixtures("progress")
def test_the_progress_ends_once_the_page_that_opened_has_its_boxes(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    waiting, go_on = threading.Event(), threading.Event()
    elements = page_boxes._Watch._elements

    def slow(self: Any, page: Any, name: str, extending: Any) -> Any:
        if page.__name__ == "Login" and shown.names()[:1] != [("Login", 4, 6)]:
            waiting.set()
            assert go_on.wait(5)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", slow)
    count = len(shown.states)
    settings = FakeElement("Window", "Settings", rect=Rect(0, 0, 300, 200))
    settings.add(without_handle(FakeElement("Button", "Save", rect=Rect(5, 5, 50, 20))))
    desktop.app.windows.append(settings)
    # The page that stays open is still being looked at again, but it has its boxes.
    expected = [("Login", 4, 6), ("Settings", 1, 1), ("Shell", 1, 1)]
    wait_until(lambda: sorted(shown.names()) == expected)
    assert {(each.pages, each.total) for each in steps(shown.states[count:]) if each.pages} == {
        (("Settings",), 1)
    }
    assert "Settings.save" in desktop.boxed()["Settings"]
    assert not visible_labels()
    go_on.set()


@pytest.mark.usefixtures("progress")
def test_closing_a_page_never_adds_another_one_to_the_list(
    desktop: Desktop,
    shown: Shown,
    loader: ModuleLoader,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "book_pages.py").write_text(BOOKS, encoding="utf-8")
    shown.pages = [
        page for page in page_boxes.load_pages(loader) if page.page.__module__ == "book_pages"
    ]
    title, cover, text = (
        without_handle(FakeElement("Text", name, rect=Rect(9, 40, width, 20)))
        for name, width in (("Title", 80), ("Cover", 90), ("Text", 100))
    )
    desktop.window.children_list[1:] = [title, cover]
    monkeypatch.setattr(page_boxes, "LOOK_AGAIN", 0.1)
    looks = count_looks(monkeypatch)
    shown.show()
    # The page it extends and another one like it are open too, but have nothing of their own.
    wait_until(lambda: shown.names() == [("New", 3, 3)] and len(looks) == 2)
    assert set(looks[-1]) == {"New", "Recent", "Book"}
    elements = page_boxes._Watch._elements
    states: list[int] = []

    def leave(self: Any, page: Any, name: str, extending: Any) -> Any:
        if not states:  # while everything is looked at again
            states.append(len(shown.states))
            desktop.window.children_list[1:] = [text]
            title.rect = cover.rect = None
        time.sleep(0.02)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", leave)
    wait_until(lambda: shown.names() == [("Reader", 1, 1)])
    told = {page.name for state in shown.states[states[0] :] for page in state.pages}
    assert told == {"Reader"}


@pytest.mark.usefixtures("progress")
def test_a_page_that_was_left_before_its_root_was_read_is_not_listed(
    desktop: Desktop,
    shown: Shown,
    loader: ModuleLoader,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / "tab_pages.py").write_text(TABS, encoding="utf-8")
    shown.pages = [
        page for page in page_boxes.load_pages(loader) if page.page.__module__ == "tab_pages"
    ]
    one, two = (
        without_handle(FakeElement("Edit", name, rect=Rect(10, 100, 90, 20)))
        for name in ("One", "Two")
    )
    desktop.window.children_list[1:] = [one]
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: shown.names() == [("First", 2, 3)] and len(looks) == 2)
    count = len(shown.states)
    elements = page_boxes._Watch._elements
    left: list[str] = []

    def leave(self: Any, page: Any, name: str, extending: Any) -> Any:
        declared, found = elements(self, page, name, extending)
        if name == "two" and not left:
            # The application has kept the page it left: this is there, but not on screen.
            left.append(name)
            desktop.window.children_list[1:] = [one]
            one.rect, two.rect = two.rect, None
            for each in found:
                each.rect = None
        time.sleep(0.02)
        return declared, found

    monkeypatch.setattr(page_boxes._Watch, "_elements", leave)
    desktop.window.children_list[1:] = [two]
    one.rect = None
    wait_until(lambda: left and shown.states[-1].progress is None)
    told = {page.name for state in shown.states[count:] for page in state.pages}
    assert told == {"First"}


def open_settings(desktop: Desktop) -> FakeElement:
    settings = FakeElement("Window", "Settings", rect=Rect(0, 0, 300, 200))
    settings.add(without_handle(FakeElement("Button", "Save", rect=Rect(5, 5, 50, 20))))
    desktop.app.windows.append(settings)
    return settings


@pytest.mark.usefixtures("progress")
def test_a_page_that_closes_is_not_listed_while_the_others_are_still_looked_at(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    open_settings(desktop)
    shown.show()
    wait_until(lambda: len(looks) == 2 and ("Settings", 1, 1) in shown.names())
    elements = page_boxes._Watch._elements
    closed: list[int] = []

    def close(self: Any, page: Any, name: str, extending: Any) -> Any:
        if not closed:  # while everything is looked at again
            closed.append(len(shown.states))
            desktop.app.windows.pop()
        time.sleep(0.02)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", close)
    desktop.user.rect = None
    wait_until(lambda: closed and "Settings" not in {name for name, _, _ in shown.names()})
    assert all("Settings" in there for there in looks)  # no other search has ended
    assert not steps(shown.states[closed[0] :]) and not visible_labels()


@pytest.mark.usefixtures("progress")
def test_a_page_left_right_after_another_closed_is_not_listed_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_settings(desktop)
    shown.show()
    wait_until(lambda: ("Settings", 1, 1) in shown.names())
    left: list[int] = []
    find = page_boxes._Watch._find

    def leave(self: Any, there: list[PageElements]) -> Any:
        # Which pages are open was just asked, and the answer is out of date by now.
        if not left and "Settings" not in {page.page.__name__ for page in there}:
            left.append(len(shown.states))
            desktop.show_results()
        return find(self, there)

    monkeypatch.setattr(page_boxes._Watch, "_find", leave)
    desktop.app.windows.pop()
    wait_until(lambda: left and shown.names() and shown.names()[0][0] == "Results")
    told = {page.name for state in shown.states[left[0] :] for page in state.pages}
    assert told == {"Results", "Shell"}


@pytest.mark.usefixtures("progress")
def test_the_label_does_not_wait_for_what_has_its_box_already(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown.show()
    wait_until(lambda: shown.names())
    elements = page_boxes._Watch._elements
    at_home: list[tuple[bool, set[str]]] = []

    def look(self: Any, page: Any, name: str, extending: Any) -> Any:
        if page.__name__ == "Results" and name == "home":  # the other page has its box
            at_home.append((bool(visible_labels()), set(desktop.boxed()["Demo"])))
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", look)
    count, labels = len(shown.states), len(Labelled.opened)
    desktop.show_results()
    wait_until(lambda: shown.names() and shown.names()[0][0] == "Results")
    assert any(text.startswith("Finding") for _, text, _ in Labelled.opened[labels].shown)
    labelled, boxes = at_home[0]
    assert not labelled and {"Results.root", "Results.rows[2]", "Results.first"} <= boxes
    # The Spy counts it nevertheless: its line says how many elements were checked.
    done = [each.done for each in steps(shown.states[count:]) if each.pages == ("Results",)]
    assert done == list(range(len(done)))


@pytest.mark.usefixtures("progress")
def test_the_elements_of_a_page_that_was_left_are_no_longer_counted(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    login = desktop.keep_page()
    left: list[int] = []
    elements, ask = page_boxes._Watch._elements, page_boxes._Watch._ask_for_each
    asking: list[list[Progress]] = []

    def leave(self: Any, page: Any, name: str, extending: Any) -> Any:
        found = elements(self, page, name, extending)
        if name == "rows" and not left:
            desktop.bring_back(login)
            left.append(len(shown.states))
        return found

    def asked(self: Any, *args: Any, **options: Any) -> Any:
        if left:
            asking.append(steps(shown.states))
        return ask(self, *args, **options)

    monkeypatch.setattr(page_boxes._Watch, "_elements", leave)
    monkeypatch.setattr(page_boxes._Watch, "_ask_for_each", asked)
    desktop.show_results()
    wait_until(lambda: left and shown.names() and shown.names()[0][0] == "Login")
    # As soon as that is seen, and not only when it is known what is open instead.
    assert not asking[0][-1].pages
    after = [each.pages for each in steps(shown.states[left[0] :])]
    assert ("Results",) not in after[after.index(()) :]
    assert not visible_labels()


@pytest.mark.usefixtures("progress")
def test_the_progress_ends_when_nothing_opens_after_a_page_was_left(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks = count_looks(monkeypatch)
    shown.show()
    wait_until(lambda: len(looks) == 2)
    count = len(shown.states)
    desktop.window.name = "Another"
    for element in [desktop.home, *desktop.window.children_list[1:], desktop.user]:
        element.rect = None  # what tells that the pages are open is among them
    wait_until(lambda: shown.states[-1] == BoxesState())
    assert not steps(shown.states[count:])[0].pages
    assert not visible_labels()


@pytest.mark.usefixtures("progress")
def test_a_request_goes_on_with_the_progress_of_the_one_it_replaces(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting, go_on = threading.Event(), threading.Event()
    elements = page_boxes._Watch._elements

    def slow(self: Any, page: Any, name: str, extending: Any) -> Any:
        if name == "user" and not go_on.is_set():
            waiting.set()
            assert go_on.wait(5)
        return elements(self, page, name, extending)

    monkeypatch.setattr(page_boxes._Watch, "_elements", slow)
    shown.show()
    assert waiting.wait(5)
    assert visible_labels()
    turn = shown.boxes.take_turn()
    app, cfg = desktop.app, desktop.cfg
    states: list[BoxesState] = []
    shown.boxes.show(turn, app, cfg, shown.pages, states.append, shown.open)
    wait_until(lambda: steps(states))
    assert len(visible_labels()) == 1
    go_on.set()
    wait_until(lambda: states[-1].pages)
    assert not visible_labels()


@pytest.mark.usefixtures("progress")
def test_hiding_the_boxes_takes_the_progress_away(
    shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting, go_on = threading.Event(), threading.Event()

    def stuck(self: Any, *args: Any) -> Any:
        waiting.set()
        assert go_on.wait(5)
        return None

    monkeypatch.setattr(page_boxes._Watch, "_elements", stuck)
    shown.show()
    assert waiting.wait(5)
    assert visible_labels()
    shown.boxes.hide()
    assert not visible_labels()
    count = len(shown.states)
    go_on.set()
    wait_until(lambda: not watching())
    assert not visible_labels() and len(shown.states) == count


@pytest.mark.usefixtures("progress")
def test_the_progress_is_in_the_active_window_of_the_application(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    dialog = FakeElement("Window", "Small", rect=Rect(0, 0, 300, 200))
    desktop.app.windows.append(dialog)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: dialog.native_window_handle)
    shown.show()
    wait_until(lambda: shown.names())
    assert {window for window, _, _ in Labelled.opened[0].shown} == {dialog.native_window_handle}


@pytest.mark.usefixtures("progress")
def test_the_progress_is_in_the_uppermost_window_with_room_while_another_program_is_active(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    tiny = FakeElement("Window", "Tiny", rect=Rect(0, 0, 60, 40))
    above = FakeElement("Window", "Above", rect=Rect(0, 0, 400, 300))
    desktop.app.windows[:] = [tiny, above, desktop.window]  # the uppermost first
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 12345)
    shown.show()
    wait_until(lambda: shown.names())
    assert {window for window, _, _ in Labelled.opened[0].shown} == {above.native_window_handle}


def test_a_quick_load_shows_no_progress(shown: Shown) -> None:
    shown.show()
    wait_until(lambda: shown.names())
    assert not steps(shown.states) and not Labelled.opened


def test_progress_as_the_editor_gets_it() -> None:
    assert BoxesState(progress=Progress(31, 77)).to_dict() == {
        "pages": [],
        "progress": {"done": 31, "total": 77},
    }
    assert Progress(3, 7, ("Login",)).to_dict() == {"done": 3, "total": 7, "pages": ["Login"]}
