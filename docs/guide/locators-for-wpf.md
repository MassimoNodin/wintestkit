# Locators for WPF

## Start with the WPF tree

With `backend: auto` (the default), WPF locators search the WPF tree, including peerless
objects. Non-WPF windows use UI Automation (UIA). Managed keys require the WPF backend;
they fail clearly with `backend: uia` or on non-WPF windows. Use Spy to inspect values.
Managed getters can execute application code; do not put secrets in locators. See
[managed inspection](managed-inspection.md) and [property matching](property-matching.md).

```python
# pseudo-code
import re
from wintestkit import Element, Window

window = Window("ClrFullClassName", "Company.Views.OrdersWindow")
save = Element("AutomationId", "SaveButton")
order = Element(["ClrInstanceOf", "DataContext.Status"], ["Company.Views.OrderView", "Ready"])
address = Element("ClrFullClassName", re.compile(r"^Company\.Controls\..*Box$"))
```

With `backend: auto`, `AutomationId` uses the peer's AutomationId, or the attached AutomationId on a peerless element, falling back to `x:Name` when empty. With `backend: uia`, it uses only the ID exposed by UIA; a custom peer may suppress WPF's usual name fallback. `WPFControlName` matches x:Name only. If one element's ID equals another's name, the locator is ambiguous.
An explicit AutomationId can differ from `x:Name`. `ClrFullClassName` is the CLR type including namespace; `ClrInstanceOf` also matches
derived types. See [Property-name find helpers](property-matching.md#property-name-find-helpers) for
`ClrFullClassName` and regular expressions.

## Strict matching

Every `Element` locator must match **exactly one** control. When nothing matches, WinTestKit waits
up to the timeout and then fails with `ElementNotFoundError`. When several controls match, it
fails **immediately** with `AmbiguousElementError`, because waiting cannot fix an ambiguous
locator:

```python
# pseudo-code
def test_an_ambiguous_locator_fails_fast_with_a_clear_message(main: MainPage) -> None:
    class Ambiguous(MainPage):
        either_ok = Element(["ControlType", "Name"], ["Button", "OK"])

    with pytest.raises(AmbiguousElementError) as error:
        Ambiguous(main.app).either_ok.click()
    assert "matches 2 elements in" in str(error.value)
```

The message names the element, and its details the locator and the window:

```text
Home.ok matches 2 elements in Orders. Make its locator more specific.
Details: Button[Name="OK"] in Window "Customer"; add within= or index= to pick one
Matches: Button #OkButton "OK", Button #SaveOk "OK"
```

There is no "self-healing". A locator that silently picks the first of several matches, or the
closest of several near misses, clicks the wrong control as soon as the application changes, and
the failure shows up far from its cause. Strict matching fails at the line that is wrong.

## Alternatives and required children

Use `any_of` when a control can match any of several property groups, and `has` when a
container must contain a particular descendant:

```python
# pseudo-code
# Partial class body.
submit = Element("ControlType", "Button", any_of=[
    ("AutomationId", "Submit"), (["Name", "HelpText"], ["Send", "Submit order"]),
])
order = Element("ControlType", "Group", has=Element("AutomationId", "OrderTotal"))
```

A non-empty `any_of` takes at least two `(names, values)` pairs. Each group is combined
with the element's properties. Matches are de-duplicated before strict matching and `index`.
`has` accepts a descendant locator with properties, `any_of` and `depth`, but no nested `has`,
`index`, `within`, or `window`. A typed child does not add a control type; specify `ControlType`
when needed.

If more than 200 candidates need filtering, `InspectorLimitError` reports
`has= query exceeded 200 candidates for local filtering; narrow the locator`. If candidates
match the outer properties but none contains the child, the not-found diagnostic says
`but none contains` the required locator.

## Reading diagnostics

Errors and `wtk check` print the written property names, for example
`Button[Name="OK"]`, `Element[AutomationId="Save", DataContext.Status="Ready", index=2]`,
and `Window[Name="Orders", process="app.exe"]`.

A not-found failure lists the closest candidates and how each differs:

```text
Couldn't find Home.save_order in Orders. Check its locator or open the Spy to see what's there.
Details: locator Button[Name="Save Order"]; searched in Window "Customer"; searched 4 elements (closest: Button "Save order" — name differs) (waited 1.0s)
```

The HTML report and the VS Code test results show the full diagnostic as a table (candidate,
class, rectangle, mismatched properties), plus screenshots of the window and desktop and a dump of
the UI tree (`tree.txt`) at the moment of failure. For a WPF application the report also has the
WPF object tree with your Spy Basic-view rows (`objects.json`, see
[Running tests](running-tests.md)), so you can see what a `WPFObject` step searched.
**Check Element** in VS Code and `wtk check`
show the same diagnostic without running a test.

## Choosing properties

Prefer, in this order:

1. **`AutomationId`**: stable and language-independent. On the WPF backend this also matches
   `x:Name` when no AutomationId is set, including on peerless elements.
2. **`Name`** with **`ControlType`**: the visible label (`Button "Sign in"`). It changes with the
   UI language and wording.
3. **`ClassName`**: the WPF type (`TextBox`, `PasswordBox`, `ComboBox`). Useful for unlabeled
   inputs.
4. **`within`**: scope the search to a uniquely identifiable container (a `GroupBox`, panel, tab or
   dialog).
5. **`index`**: the n-th of several matches. Use it last; it breaks when controls are added or
   reordered.

When an application exposes few AutomationIds, its page definition can combine these strategies:

```python
# pseudo-code
# Partial class body.
# asynchronous loading
load = Element(["ControlType", "Name"], ["Button", "Load"])
continue_button = Element(["ControlType", "Name"], ["Button", "Continue"])
data_loaded = Element(["ControlType", "Name"], ["Text", "Data loaded"])

# choices
color = Element("AutomationId", "ColorCombo")
color_items = Elements("ControlType", "ListItem", within=color)

# virtualized list and grid
items = Element(["ControlType", "ClassName"], ["List", "ListBox"])
products = Element("ControlType", "DataGrid")
```

Use the Spy (`wtk spy` or the VS Code Spy view): its suggested locator follows the same order and
is checked for uniqueness before it is shown.

## Applications without AutomationIds

- Find a container with a unique name (`Group "Credentials"`), then use `within=` for controls
  inside it. Unlabeled `TextBox`es next to a label are usually unique by `ClassName` inside their
  group.
- Use a regular expression for names that contain changing data: `"Name", re.compile(r"^Order \d+")`.
- If two identical controls differ only by position, `index=` within the smallest container is the
  most robust choice.

## Popups, menus and combo boxes

WPF opens menus, combo box drop-downs and context menus in separate popup windows. Use a `Menu`
declaration to navigate menu levels, or open a context menu from its owner:

```python
# pseudo-code
# Partial class body.
menu = Menu('AutomationId', "MainMenu")

# after binding the page
main.menu.click_path("File|Reset")
main.document.open_context_menu().click_path("Edit|Copy")
```

Paths also accept lists of names or compiled regex segments; see [Menus and trees](actions-and-assertions.md#menus-and-trees).

For combo boxes, `select()` opens the drop-down when needed and selects by name, index or pattern:

```python
# pseudo-code
def test_select_a_color_by_index_and_by_pattern(main: MainPage) -> None:
    main.color.select(0)
    expect(main.status).to_have_text("Color: Red")
    main.color.select(re.compile("^Gr"))
    expect(main.status).to_have_text("Color: Green")
```

## Virtualized lists and grids

WPF virtualizes rows. For item selection the WPF backend searches item data first and realizes
the single match when needed, rather than realizing every row. Ask the container:

- `select(item)` on a list, combo box, tree, tab or grid finds the item by name, index or regular
  expression, realizing it if necessary.
- `row(i)` and `cell(row, column)` address grid items by index; `column` may be a header name.
- `find_row(column, value)` finds the first row whose cell matches, in grids of up to 10,000 rows, whether
  the row is on screen or not. Filter a larger grid first, or use `row(i)`.
  With `backend: uia` the rows are read one by one, about 1,300 in a minute, and the search stops then.
- `row_count()` and `column_count()` read the grid size. The empty row for a new item isn't counted,
  and neither are groups when the grid's items are groups themselves.

```python
# pseudo-code
def test_select_a_far_away_list_item(main: MainPage) -> None:
    main.items.select("Item 450")  # not realized yet: WinTestKit asks the container for it
    expect(main.status).to_have_text("Selected: Item 450")
```

```python
# pseudo-code
def test_read_grid_cells(main: MainPage) -> None:
    assert main.products.cell(5, "Name").text == "Product 6"
    assert main.products.cell(9, "Qty").text == "1"  # Product 10: (10 * 7) mod 23


def test_find_a_row_by_value(main: MainPage) -> None:
    main.products.find_row("Name", "Product 180").click()
    expect(main.status).to_have_text("Row: Product 180")
```

## Dialogs and message boxes

Give each dialog its own page with its own `Window(...)`. Owned WPF windows are found by title;
native message boxes (`MessageBox.Show`) are Win32 dialogs with class `#32770`:

```python
# pseudo-code
def test_message_box(main: MainPage) -> None:
    main.show_message.click()
    box = MessageBox(main.app)
    expect(box.window).to_exist()
    expect(box.text).to_have_text("Hello from application")
    box.ok.click()
    expect(main.status).to_have_text("Message closed")
```
