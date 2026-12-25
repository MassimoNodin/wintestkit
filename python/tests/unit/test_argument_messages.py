"""Wrong values in actions and calls say what to write instead."""

import datetime
from decimal import Decimal as PythonDecimal
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeApp, FakeElement

from wintestkit import controls, model, runtime
from wintestkit.controls import ComboBox, DatePicker
from wintestkit.engine import actions, widgets
from wintestkit.engine.diagnose import Candidate, Diagnostic
from wintestkit.engine.locator import WindowLocator
from wintestkit.errors import (
    ActionError,
    AmbiguousElementError,
    ElementNotFoundError,
    InvalidLocatorError,
    WtkError,
)
from wintestkit.managed import Decimal, Enum, rejected_arguments
from wintestkit.model import Element, PageObject, Window


class Page(PageObject):
    field = Element("Name", "Field")
    date = DatePicker("Name", "Date")
    combo = ComboBox("Name", "Combo")


class Viewer(PageObject):
    window = Window("Name", "Viewer", process="Viewer.exe")
    nope = Element("Name", "nope")


@pytest.fixture
def element(monkeypatch: pytest.MonkeyPatch) -> FakeElement:
    found = FakeElement("Edit", "Field", class_name="DatePicker")
    monkeypatch.setattr(model, "resolve", lambda _scope, _locator: found)
    return found


@pytest.fixture
def page(element: FakeElement) -> Any:
    return Page(FakeApp([]))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (5, 'type() needs text, not a number. Write type("5").'),
        (2.5, 'type() needs text, not a number. Write type("2.5").'),
        (None, "type() needs text, not None. Use clear() to empty the field."),
        (["a"], "type() needs text, not list. Convert it with str() first."),
    ],
)
def test_type_needs_text(page: Any, value: Any, message: str) -> None:
    with pytest.raises(ActionError) as error:
        page.field.type(value)
    assert str(error.value) == message


def test_click_names_the_buttons_and_modes_it_knows(page: Any) -> None:
    with pytest.raises(ActionError) as error:
        page.field.click(button="middel")
    assert str(error.value) == ('button can\'t be \'middel\'. Use "left", "right" or "middle".')
    with pytest.raises(ActionError) as error:
        page.field.click(mode="mose")
    assert str(error.value) == 'mode can\'t be \'mose\'. Use "pattern" or "mouse".'


def test_set_date_takes_dates_and_iso_dates(page: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    entered: list[datetime.date] = []
    monkeypatch.setattr(widgets, "set_date", lambda _el, value, *, mode: entered.append(value))
    page.date.set_date("2026-02-04")
    page.date.set_date(datetime.datetime(2026, 2, 4, 9, 30))
    page.date.set_date(datetime.date(2026, 2, 4))
    assert entered == [datetime.date(2026, 2, 4)] * 3
    for wrong in ("4 Feb", 5, None):
        with pytest.raises(ActionError, match=r"set_date\(\) needs a date, not .*2026-02-04"):
            page.date.set_date(wrong)


def test_call_arguments_name_the_value_that_is_wrong() -> None:
    with pytest.raises(ValueError, match=r"such as .*, not 'abc'"):
        Decimal("abc")
    assert Decimal(PythonDecimal("1.5")).value == "1.5"
    third = Enum("Shop.Choice", "Third")
    assert rejected_arguments("Pick", (third, 1)) == "Choice has no value 'Third'."
    assert rejected_arguments("Pick", (1,)) == "Pick doesn't accept these arguments."


def test_a_combo_box_without_an_edit_part_gives_its_selected_item(
    page: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions.patterns, "has_pattern", lambda _el, _name: False)
    monkeypatch.setattr(controls.BoundComboBox, "check_type", lambda _self, _el: None)
    chosen = ["Two"]
    monkeypatch.setattr(actions, "selected_items", lambda _el: chosen)
    assert page.combo.value == "Two"
    chosen.clear()
    assert page.combo.value == ""


def test_the_text_of_a_grid_row_is_its_cells(monkeypatch: pytest.MonkeyPatch) -> None:
    cells = [FakeElement("Custom", text) for text in ("A-1001", "Open", "12")]
    row = FakeElement("DataItem", "Shop.Order", children=[FakeElement("HeaderItem"), *cells])
    monkeypatch.setattr(row, "children", lambda: row.children_list, raising=False)
    monkeypatch.setattr(actions, "uia_of", lambda el: el)
    monkeypatch.setattr(
        actions.patterns, "has_pattern", lambda el, name: name == "GridItem" and el in cells
    )
    assert actions.get_text(row) == "A-1001 | Open | 12"  # type: ignore[arg-type]
    row.children_list = []
    assert actions.get_text(row) == "Shop.Order"  # type: ignore[arg-type]


def _ambiguous(*elements: FakeElement, count: int) -> AmbiguousElementError:
    candidates = tuple(Candidate(el.info(), 4, ()) for el in elements)
    return AmbiguousElementError(
        Diagnostic("ambiguous", "Several.", "x", "Window", count, candidates)
    )


def test_an_ambiguous_locator_names_the_first_three_matches() -> None:
    many = [FakeElement("Button", f"Row {i}", f"Button{i}") for i in range(4)]
    assert str(_ambiguous(*many, count=9)) == (
        "Several.\nFirst matches: "
        'Button #Button0 "Row 0", Button #Button1 "Row 1", Button #Button2 "Row 2"'
    )
    same = _ambiguous(FakeElement("Button", "OK"), FakeElement("Button", "OK"), count=2)
    assert str(same).count('Button "OK" at (') == 2 and "\nMatches: " in str(same)
    assert str(_ambiguous(count=2)) == "Several."
    unnamed = FakeElement("", "")
    assert str(_ambiguous(unnamed, unnamed, count=2)) == "Several."
    assert str(_ambiguous(unnamed, many[0], count=2)).endswith('matches: Button #Button0 "Row 0"')


def test_a_failed_lookup_in_a_companion_names_its_program(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(_scope: Any, _locator: Any) -> None:
        raise ElementNotFoundError(Diagnostic("not_found", "No.\nDetails: x", "x", "Window", 0))

    monkeypatch.setattr(model, "resolve", missing)
    viewer = Viewer(FakeApp([]))  # type: ignore[arg-type]
    assert Viewer.window.locator == WindowLocator(title="Viewer", process="Viewer.exe")
    with pytest.raises(ElementNotFoundError, match=r"Couldn't find Viewer\.nope in Viewer\. "):
        viewer.nope.resolve_once()


def test_the_uia_backend_is_named_as_the_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.engine import objects, property_read

    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(backend="uia", property_aliases={}, inspector=SimpleNamespace()),
    )
    inner = FakeElement("Button", "Save")
    inner.native_window_handle = 0
    with pytest.raises(WtkError, match=r"because backend is set to uia\. Set backend: auto"):
        objects._position([], inner)  # type: ignore[arg-type]
    with pytest.raises(InvalidLocatorError, match="because backend is set to uia"):
        property_read.read_property(inner, "clr:Tag")  # type: ignore[arg-type]
