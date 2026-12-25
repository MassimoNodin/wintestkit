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
from wintestkit.errors import ActionError, ElementNotFoundError, UIAError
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
        self.column_type = "System.Windows.Controls.DataGridTextColumn"
        self.value_type = "System.String"
        self.text_format: str | None = None
        self.values_read = 0

    def read(self, object_id: str, generation: int, paths: Any, *, deadline: float) -> Any:
        self.requests += 1
        answers = {
            "data_row_count": self.data,
            "Items": self.placeholder,
            **{f"Columns[{index}]": value for index, value in enumerate(self.columns)},
        }
        return [
            SimpleNamespace(
                value=self.behind(*(part.name for part in path))
                if self.is_behind(path)
                else SimpleNamespace(status="ok", scalar=answers[path[0].name])
            )
            for path in paths
        ], None

    @staticmethod
    def is_behind(path: Any) -> bool:
        return path[0].name.startswith(("Items[", "Columns[")) and path[-1].name != "Visibility"

    def behind(self, *path: str) -> Any:
        """What a column is bound to and the value of a row in it."""
        scalar: Any = None
        owner = None
        runtime_type = ""
        if path == ("Columns[1]",):
            owner = SimpleNamespace(type=SimpleNamespace(full_name=self.column_type))
        elif path[1:] == ("Binding", "Path", "Path"):
            scalar = "Name"
        elif path[1:] == ("Binding", "StringFormat"):
            scalar = self.text_format
        elif path[-1] == "Name":
            self.values_read += 1
            scalar, runtime_type = f"{path[0][6:-1]}.1", self.value_type
        return SimpleNamespace(
            status="ok", scalar=scalar, object_ref=owner, runtime_type=runtime_type
        )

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


# -- long grids -----------------------------------------------------------------------------------


def test_find_row_reads_the_values_behind_a_long_grid(
    monkeypatch: pytest.MonkeyPatch, page: Orders
) -> None:
    grid = KnownGrid(monkeypatch, 5000)
    assert page.grid.find_row("Name", "4321.1").locator.item.row == 4321  # type: ignore[union-attr]
    assert grid.fetched == [(4321, 1)] and grid.requests < 200
    grid.fetched.clear()
    with pytest.raises(ElementNotFoundError, match="5000 rows"):
        page.grid.find_row("Name", "nope")
    assert not grid.fetched


@pytest.mark.parametrize("difference", ["format", "template", "number"])
def test_find_row_reads_the_cells_when_they_may_show_other_texts(
    monkeypatch: pytest.MonkeyPatch, page: Orders, difference: str
) -> None:
    grid = KnownGrid(monkeypatch, 600)
    if difference == "format":
        grid.text_format = "{0:N0}"
    elif difference == "template":
        grid.column_type = "System.Windows.Controls.DataGridTemplateColumn"
    else:
        grid.value_type = "System.Double"
    assert page.grid.find_row("Name", "550.1").locator.item.row == 550  # type: ignore[union-attr]
    assert len(grid.fetched) == 551


def test_find_row_stops_reading_the_cells_of_a_long_grid_in_time(
    monkeypatch: pytest.MonkeyPatch, page: Orders
) -> None:
    grid = KnownGrid(monkeypatch, 600)
    grid.text_format = "{0:N0}"
    monkeypatch.setattr(model, "_FIND_ROW_SECONDS", 0.0)
    with pytest.raises(ActionError, match=r"(?s)Couldn't search all rows .*read 1 of 600 rows"):
        page.grid.find_row("Name", "550.1", timeout=0)


def test_find_row_says_how_many_rows_it_reads(
    monkeypatch: pytest.MonkeyPatch, page: Orders
) -> None:
    KnownGrid(monkeypatch, 12_000)
    with pytest.raises(ActionError) as caught:
        page.grid.find_row("Name", "x")
    assert str(caught.value) == (
        "Orders.grid has 12,000 rows; find_row() reads up to 10,000. "
        "Filter the grid first, or use row(i)."
    )


def test_rows_of_a_long_grid_are_selected_and_compared_by_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    grid = KnownGrid(monkeypatch, 3000)
    for row in grid.rows:
        row.name = "Demo.Order"  # what a row is called when its data object has no name

    def select(row: Any) -> None:
        grid.selected = [row]

    monkeypatch.setattr(actions, "_multi_container", lambda el, count: None)
    monkeypatch.setattr(actions, "_scroll_item", lambda row: None)
    monkeypatch.setattr(actions, "select_self", select)
    monkeypatch.setattr(patterns, "add_to_selection", lambda row: grid.selected.append(row))
    monkeypatch.setattr(patterns, "remove_from_selection", lambda row: grid.selected.remove(row))
    element: Any = grid.element
    actions.select_items(element, [1, 2000], timeout=0)
    assert grid.selected == [grid.rows[1], grid.rows[2000]]
    actions.select_items(element, [7], add=True, timeout=0)
    actions.deselect_items(element, [2000], timeout=0)
    assert grid.selected == [grid.rows[1], grid.rows[7]]
    actions.clear_selection(element, timeout=0)
    assert not grid.selected
    # The same names, but not the rows that were asked for.
    monkeypatch.setattr(
        patterns, "add_to_selection", lambda row: grid.selected.append(grid.rows[9])
    )
    with pytest.raises(ActionError, match="Couldn't set the selection"):
        actions.select_items(element, [1, 2], timeout=0)


def test_a_missing_column_is_the_reason(monkeypatch: pytest.MonkeyPatch, page: Orders) -> None:
    grid = KnownGrid(monkeypatch, 2)
    wrong = {
        page.grid.cell(0, "Nmae"): 'Orders.grid has no column "Nmae". '
        'Its columns are "Id", "Name", "Kind".',
        page.grid.cell(0, "Total"): 'Orders.grid has no column "Total". '
        'Its columns are "Id", "Name", "Kind".',
        page.grid.cell(0, 9): "Orders.grid has 3 columns, "
        "so there is no column 9 (the first is 0).",
        page.grid.cell(9, 0): "Orders.grid has 2 rows, so there is no row 9 (the first is 0).",
    }
    settled = []
    for bound, message in wrong.items():
        with pytest.raises(ElementNotFoundError) as caught:
            _resolve(grid, bound)
        error = page.grid.named_error(caught.value)
        assert str(error).splitlines()[0] == message
        settled.append(error.diagnostic.settled_after is not None)
    # Only the misspelt name ends the wait early: other columns and rows may still be loading.
    assert settled == [True, False, False, False]


def test_a_numbered_column_may_still_be_loading() -> None:
    assert resolver._missing_column("Column 3", ["Column 1", "Column 2"])[1] is None
    assert resolver._missing_column("Colunm 2", ["Column 1", "Column 2"])[1] is not None


def test_find_row_looks_at_no_row_after_the_match_without_the_inspector(
    monkeypatch: pytest.MonkeyPatch, page: Orders
) -> None:
    grid = KnownGrid(monkeypatch, 600)
    monkeypatch.setattr(actions, "_data_range", lambda el, count: None)
    looked: list[int] = []

    def rows(el: Any, limit: int | None = None) -> Any:
        shared = actions._Grid(el, 3)
        for index in range(600):
            looked.append(index)
            yield actions.GridRow(index, shared).found(grid.rows[index], {})

    monkeypatch.setattr(actions, "_iter_grid_data_rows", rows)
    assert page.grid.find_row("Name", "3.1").locator.item.row == 3  # type: ignore[union-attr]
    assert looked == [0, 1, 2, 3]


@pytest.mark.parametrize("virtualized", [True, False])
def test_an_item_that_the_list_has_made_already_is_not_made_again(
    monkeypatch: pytest.MonkeyPatch, virtualized: bool
) -> None:
    made: list[Any] = []
    monkeypatch.setattr(patterns, "has_pattern", lambda el, name: virtualized)
    monkeypatch.setattr(patterns, "realize", made.append)
    item: Any = FakeElement("DataItem", "Item 5")
    actions._realize_found(item)
    assert made == ([item] if virtualized else [])
