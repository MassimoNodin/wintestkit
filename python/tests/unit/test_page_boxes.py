"""Which elements of the open pages are boxed, how they are named, and when that changes."""

import dataclasses
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeApp, FakeElement

from wintestkit import page_boxes, runtime
from wintestkit.config import load_config
from wintestkit.engine import overlay, query
from wintestkit.engine.box_layout import Level
from wintestkit.errors import InspectorDeadlineError, UIAError
from wintestkit.page_boxes import BoxesState, PageBoxes, PageElements, PageState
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


class Boxed:
    """Stands in for ``BoxesOverlay``: the pictures that every opened one was given."""

    opened: list["Boxed"]

    def __init__(self) -> None:
        self.pictures: list[Any] = []
        self.closed = False
        self.click: Any = None
        Boxed.opened.append(self)

    def show(self, picture: Any, on_moved: Callable[[], None], on_open: Any) -> None:
        self.pictures.append(picture)
        self.click = on_open

    def close(self) -> None:
        self.closed = True


def without_handle(element: FakeElement) -> FakeElement:
    """Most elements have no window handle of their own."""
    for each in [element, *element._descendants()]:
        each.native_window_handle = 0
    return element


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

    def boxed(self) -> dict[str, dict[str, Rect]]:
        """The names and bounds on screen, by the title of the window."""
        titles = {window.native_window_handle: window.name for window in self.app.windows}
        shown = [each.pictures[-1] for each in Boxed.opened if not each.closed]
        return {titles.get(picture.window, "gone"): picture.boxes for picture in shown}


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desktop]:
    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    Boxed.opened = []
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
    monkeypatch.setattr(overlay, "draw_boxes", draw)
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    monkeypatch.setattr(win32, "root_window", root)
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: desktop.minimized)
    monkeypatch.setattr(win32, "IsWindow", lambda hwnd: hwnd in windows())
    monkeypatch.setattr(
        win32, "window_rect", lambda hwnd: windows()[hwnd].rect if hwnd in windows() else None
    )
    monkeypatch.setattr(FakeApp, "pids", property(lambda self: [1] if desktop.running else []))
    monkeypatch.setattr(page_boxes, "FOLLOW", 0.01)
    monkeypatch.setattr(page_boxes, "LOOK_GAP", 0.01)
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
    looks: list[None] = []
    find = page_boxes._Watch._find
    monkeypatch.setattr(
        page_boxes._Watch, "_find", lambda self: (looks.append(None), find(self))[1]
    )
    shown.show()
    wait_until(lambda: shown.states)
    desktop.user.rect = Rect(10, 60, 100, 20)
    wait_until(lambda: desktop.boxed()["Demo"]["Login.user"] == Rect(10, 60, 100, 20))
    # The same boxes are not drawn again.
    pictures = len(Boxed.opened[0].pictures)
    time.sleep(0.05)
    assert (len(looks), len(Boxed.opened[0].pictures)) == (1, pictures)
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

    def answer(self: Any) -> Any:
        if busy:
            raise InspectorDeadlineError("no answer", code="timeout")
        return find(self)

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
    shown.show()
    wait_until(lambda: shown.states)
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
    failing = False
    wait_until(lambda: len(Boxed.opened[0].pictures) > 1)
    assert "Login.user" not in Boxed.opened[0].pictures[1].boxes


def test_one_slow_read_does_not_delay_the_next_but_slow_reads_do(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    pauses: list[float] = []
    reads = iter([0.0, 0.06, 0.0, 0.06, 0.06])

    def wait(self: Any, seconds: float) -> bool:
        pauses.append(seconds)
        return False

    def read(self: Any) -> bool:
        try:
            time.sleep(next(reads))
        except StopIteration:
            shown.boxes.take_turn()
        return False

    monkeypatch.setattr(page_boxes._Watch, "_wait", wait)
    monkeypatch.setattr(page_boxes._Watch, "_read_again", read)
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


def test_a_change_event_makes_it_look_again(
    desktop: Desktop, shown: Shown, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.inspector import event_waiter

    changed = threading.Event()
    closed: list[None] = []

    class Waiter:
        def __init__(self, client: Any, kinds: set[str]) -> None:
            assert client == "client" and "treeChanged" in kinds

        def wait(self, seconds: float, *, fallback: float) -> str:
            happened = changed.wait(seconds)
            changed.clear()
            return "event" if happened else "timeout"

        def close(self) -> None:
            closed.append(None)

    monkeypatch.setattr(event_waiter, "EventWaiter", Waiter)
    sessions = SimpleNamespace(clients_for_pids=lambda pids: ["client"], close=lambda: None)
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: sessions)
    desktop.window.children_list[1:] = []
    shown.show()
    wait_until(lambda: shown.states)
    assert shown.names() == [("Shell", 1, 1)]
    desktop.show_login()  # nothing that has a box left the screen
    time.sleep(0.05)
    assert shown.names() == [("Shell", 1, 1)]
    changed.set()
    wait_until(lambda: shown.names()[0][0] == "Login")
    shown.boxes.hide()
    wait_until(lambda: closed)


def test_page_states_compare_by_value() -> None:
    assert BoxesState((PageState("Login", 6, 4),)) == BoxesState((PageState("Login", 6, 4),))


def test_the_boxes_have_the_highlight_colour_of_the_project(desktop: Desktop, shown: Shown) -> None:
    shown.show()
    wait_until(lambda: shown.states)
    assert Boxed.opened[0].pictures[-1].color == "#FF0000"
    desktop.cfg = dataclasses.replace(desktop.cfg, highlight_color="#00AA55")
    shown.show()
    wait_until(lambda: Boxed.opened[0].pictures[-1].color == "#00AA55")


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
