"""How a grid whose application knows its data rows is read: directly, whatever its length."""

from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit import model, runtime
from wintestkit.config import load_config
from wintestkit.controls import DataGrid
from wintestkit.engine import actions
from wintestkit.errors import ActionError, UIAError
from wintestkit.model import Page, Window
from wintestkit.uia import patterns

resolver = importlib.import_module("wintestkit.engine.resolve")


class Orders(Page):
    window = Window("Name", "Orders")
    grid = DataGrid("AutomationId", "Grid")


class KnownGrid:
    """A WPF grid behind the inspector, counting what is asked of it."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        rows: int,
        *,
        placeholder: str = "None",
        hidden: tuple[int, ...] = (),
        row_class: str = "DataGridRow",
    ) -> None:
        self.element = FakeElement("DataGrid", "grid", automation_id="Grid")
        self.data = rows
        self.placeholder = placeholder
        self.requests = 0
        self.fetched: list[tuple[int, int]] = []
        self.gone: set[int] = set()
        self.selected: list[FakeElement] = []
        names = [str(index) for index in range(rows)]
        if placeholder == "AtBeginning":
            names.insert(0, "{NewItemPlaceholder}")
        elif placeholder == "AtEnd":
            names.append("{NewItemPlaceholder}")
        self.rows = [
            self.element.add(
                FakeElement(
                    "DataItem",
                    name,
                    class_name=row_class,
                    children=[
                        FakeElement("Custom", "", properties={"text": f"{name}.{column}"})
                        for column in range(3)
                    ],
                )
            )
            for name in names
        ]
        self.columns = ["Collapsed" if column in hidden else "Visible" for column in range(3)]
        managed = SimpleNamespace(
            ref=SimpleNamespace(object_id="grid", generation=1),
            client=SimpleNamespace(read=self.read),
        )
        monkeypatch.setattr(actions, "wpf_capable", lambda el: True)
        monkeypatch.setattr(actions, "to_managed", lambda el: managed)
        monkeypatch.setattr(actions, "uia_of", lambda el: el)
        monkeypatch.setattr(resolver, "uia_of", lambda el: el)
        monkeypatch.setattr(model, "resolve", lambda scope, locator: self.element)
        monkeypatch.setattr(patterns, "grid_size", lambda el: (len(self.rows), 3))
        monkeypatch.setattr(patterns, "grid_item", self.item)
        monkeypatch.setattr(patterns, "has_pattern", lambda el, name: True)
        monkeypatch.setattr(
            patterns,
            "column_headers",
            lambda el: [FakeElement("HeaderItem", name) for name in ("Id", "Name", "Kind")],
        )
        monkeypatch.setattr(actions, "get_text", lambda cell: cell.properties["text"])
        monkeypatch.setattr(patterns, "selection", lambda el: self.selected)
        monkeypatch.setattr(actions, "is_selected", lambda row: row in self.selected)

    def read(self, object_id: str, generation: int, paths: Any, *, deadline: float) -> Any:
        self.requests += 1
        answers = {
            "data_row_count": self.data,
            "Items": self.placeholder,
            **{f"Columns[{index}]": value for index, value in enumerate(self.columns)},
        }
        return [
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=answers[path[0].name]))
            for path in paths
        ], None

    def item(self, el: Any, row: int, column: int) -> FakeElement:
        self.fetched.append((row, column))
        if row in self.gone:
            raise UIAError("The UI element is no longer available", element_gone=True)
        return self.rows[row].children()[column]


@pytest.fixture(autouse=True)
def configured(tmp_path: Path) -> Any:
    runtime.reset()
    runtime.set_config(load_config(tmp_path, {"timeout": 2.0}))
    yield
    runtime.reset()


@pytest.fixture
def page() -> Orders:
    return Orders(SimpleNamespace())  # type: ignore[arg-type]


def _resolve(grid: KnownGrid, bound: Any) -> Any:
    return resolver._apply_item(grid.element, bound.locator, "window", bound.locator)


@pytest.mark.parametrize("rows", [10, 5000])
def test_a_cell_is_opened_without_looking_at_the_rows_above(
    monkeypatch: pytest.MonkeyPatch, page: Orders, rows: int
) -> None:
    grid = KnownGrid(monkeypatch, rows)
    cell = _resolve(grid, page.grid.cell(rows - 1, "Name"))
    assert cell is grid.rows[-1].children()[1]
    assert grid.fetched == [(rows - 1, 1)]
    assert grid.requests <= 5
    grid.fetched.clear()
    assert _resolve(grid, page.grid.row(rows - 1)) is grid.rows[-1]
    assert grid.fetched == [(rows - 1, 0)]


def test_reading_every_row_grows_with_the_rows_alone(
    monkeypatch: pytest.MonkeyPatch, page: Orders
) -> None:
    cost: list[int] = []
    for rows in (50, 100):
        grid = KnownGrid(monkeypatch, rows)
        for index in range(rows):
            _resolve(grid, page.grid.cell(index, 1))
        cost.append(len(grid.fetched) + grid.requests)
    assert cost[1] == 2 * cost[0]


@pytest.mark.parametrize(
    ("placeholder", "first", "count"), [("None", 0, 4), ("AtEnd", 0, 4), ("AtBeginning", 1, 4)]
)
def test_the_new_item_row_is_no_data_row(
    monkeypatch: pytest.MonkeyPatch, placeholder: str, first: int, count: int
) -> None:
    grid = KnownGrid(monkeypatch, count, placeholder=placeholder)
    rows = actions.grid_data_rows(grid.element)  # type: ignore[arg-type]
    assert [row.raw_index for row in rows] == list(range(first, first + count))
    assert [row.text for row in rows] == [f"{i}.0 {i}.1 {i}.2" for i in range(count)]


def test_rows_are_looked_at_when_the_counts_do_not_add_up(monkeypatch: pytest.MonkeyPatch) -> None:
    grid = KnownGrid(monkeypatch, 4)
    grid.data = 2  # two of the rows are something else
    grid.rows[1].control_type = grid.rows[2].control_type = "Group"
    rows = actions.grid_data_rows(grid.element)  # type: ignore[arg-type]
    assert [row.raw_index for row in rows] == [0, 3]


def test_hidden_columns_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    grid = KnownGrid(monkeypatch, 2, hidden=(0,))
    rows = actions.grid_data_rows(grid.element)  # type: ignore[arg-type]
    assert [row.text for row in rows] == ["0.1 0.2", "1.1 1.2"]
    assert rows[1].element is grid.rows[1]
    assert all(column for _, column in grid.fetched)


def test_rows_of_a_derived_class_count(monkeypatch: pytest.MonkeyPatch, page: Orders) -> None:
    grid = KnownGrid(monkeypatch, 3, row_class="StripedRow")
    assert _resolve(grid, page.grid.row(2)) is grid.rows[2]


def test_a_row_that_vanished_is_an_error_not_an_empty_row(monkeypatch: pytest.MonkeyPatch) -> None:
    grid = KnownGrid(monkeypatch, 3)
    rows = actions.grid_data_rows(grid.element)  # type: ignore[arg-type]
    grid.gone.add(1)
    assert rows[0].text == "0.0 0.1 0.2"
    with pytest.raises(ActionError, match="Couldn't read row 1 "):
        rows[1].cell_text(0)
    with pytest.raises(ActionError, match="Couldn't read row 1, column 2"):
        rows[1].cell(2)


def test_find_row_stops_at_the_match(monkeypatch: pytest.MonkeyPatch, page: Orders) -> None:
    grid = KnownGrid(monkeypatch, 400)
    assert page.grid.find_row("Name", "3.1").locator.item.row == 3  # type: ignore[union-attr]
    assert grid.fetched == [(row, 1) for row in range(4)]


def test_the_selection_is_read_from_the_selected_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    grid = KnownGrid(monkeypatch, 3000, placeholder="AtEnd")
    cell = grid.rows[2000].children()[1]
    grid.selected = [grid.rows[7], cell, grid.rows[-1]]  # a row, a cell, the new-item row
    found = actions._grid_selection(grid.element)  # type: ignore[arg-type]
    assert found == {grid.rows[7].runtime_id: [grid.rows[7]], grid.rows[2000].runtime_id: [cell]}
    assert not grid.fetched
