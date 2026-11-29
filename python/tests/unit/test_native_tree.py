"""Native HWND searches use the native hierarchy, independently of the UIA view."""

from types import SimpleNamespace
from typing import Any

import pytest
from name_mapping_support import export, node, write

from wintestkit.engine import resolve as unused  # noqa: F401
from wintestkit.engine.locator import Locator
from wintestkit.engine.resolve import _window_query
from wintestkit.errors import InvalidLocatorError
from wintestkit.name_mapping import convert
from wintestkit.uia import win32
from wintestkit.uia.native_window import RawWindow


class Peer:
    def __init__(self, hwnd: int, parent: Any = None) -> None:
        self.native_window_handle = hwnd
        self._parent = parent

    def as_live(self) -> Any:
        return self

    def parent(self) -> Any:
        return self._parent


@pytest.fixture
def native(monkeypatch: pytest.MonkeyPatch) -> dict[int, Peer]:
    from wintestkit.uia import element

    peers = {i: Peer(i) for i in range(1, 6)}
    children = {1: [2, 5], 2: [3], 3: [4]}
    raw = {
        2: RawWindow(class_name="ComboBoxEx32", control_id=1148),
        3: RawWindow(class_name="ComboBox", control_id=1148),
        4: RawWindow(class_name="Edit", control_id=1148, visible=True),
        5: RawWindow(class_name="Edit", control_id=9),
    }

    def descendants(hwnd: int, depth: int | None) -> list[int]:
        result: list[int] = []

        def visit(parent: int, level: int) -> None:
            for child in children.get(parent, []):
                result.append(child)
                if depth is None or level < depth:
                    visit(child, level + 1)

        visit(hwnd, 1)
        return result

    monkeypatch.setattr(win32, "child_windows", descendants)
    monkeypatch.setattr(win32, "Win32WindowBackend", lambda: SimpleNamespace(read=raw.get))
    monkeypatch.setattr(element, "from_handle", peers.__getitem__)
    monkeypatch.setattr("wintestkit.engine.resolve.uia_of", lambda peer: peer)
    return peers


def test_native_chain_and_depth(native: dict[int, Peer]) -> None:
    root = native[1]
    for cls, expected in [("ComboBoxEx32", 2), ("ComboBox", 3), ("Edit", 4)]:
        root = _window_query(root, Locator(class_name=cls, tree="windows", depth=1))[0]  # type: ignore[assignment]
        assert root is native[expected]
    assert _window_query(native[1], Locator(class_name="Edit", tree="windows")) == [
        native[4],
        native[5],
    ]
    assert _window_query(
        native[1], Locator(where=(("ControlId", 1148), ("Visible", True)), tree="windows")
    ) == [native[4]]


def test_native_index_and_uia_view(
    native: dict[int, Peer], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.engine.resolve import _match_link, _resolve_link

    link = Locator(class_name="Edit", where=(("ControlId", 1148),), tree="windows", index=0)
    assert _resolve_link(None, native[1], link, "dialog", link, False, native[1]) is native[4]  # type: ignore[arg-type]
    link = Locator(class_name="Edit", tree="windows", index=1)
    assert _resolve_link(None, native[1], link, "dialog", link, False, native[1]) is native[5]  # type: ignore[arg-type]
    monkeypatch.setattr("wintestkit.engine.resolve.query_all", lambda root, locator: [])
    uia = Locator(class_name="ComboBoxEx32", depth=1)
    assert _match_link(None, native[1], uia, uia, False) == []  # type: ignore[arg-type]


def test_native_scope_ancestor_and_errors(native: dict[int, Peer]) -> None:
    assert _window_query(Peer(0, native[3]), Locator(class_name="Edit", tree="windows")) == [
        native[4]
    ]
    with pytest.raises(InvalidLocatorError, match="native window handle"):
        _window_query(Peer(0), Locator(class_name="Edit", tree="windows"))
    with pytest.raises(InvalidLocatorError, match="does not support"):
        _window_query(native[1], Locator(where=(("clr:Name", "x"),), tree="windows"))


def test_import_native_chain(tmp_path: Any) -> None:
    edit = node("File", "e", ("WndClass", "Edit"))
    combo = node("Combo", "c", ("WndClass", "ComboBox"), children=edit)
    outer = node("Outer", "o", ("WndClass", "ComboBoxEx32"), children=combo)
    dialog = node("Dialog", "d", ("WndClass", "#32770"), children=outer)
    code = convert(write(tmp_path, export(dialog)))
    assert code.count('tree="windows"') == 3
    assert code.count("depth=1") == 3


def test_native_text_matches_with_or_without_mnemonics(native: dict[int, Peer]) -> None:
    from wintestkit.engine.resolve import _without_mnemonics

    native_raw = win32.Win32WindowBackend().read  # the fixture's lookup
    button = native_raw(5)
    assert button is not None
    object.__setattr__(button, "text", "&Open")
    assert _window_query(native[1], Locator(name="Open", tree="windows")) == [native[5]]
    assert _window_query(native[1], Locator(name="&Open", tree="windows")) == [native[5]]
    assert _window_query(native[1], Locator(where=(("WndCaption", "Open"),), tree="windows")) == [
        native[5]
    ]
    assert _without_mnemonics("Save && E&xit") == "Save & Exit"
