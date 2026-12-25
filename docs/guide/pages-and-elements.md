# Pages and elements

A **page** is a Python class that describes one window, dialog or page of your application: which
window it lives in and how to find each control. Tests use pages instead of raw locators, so a
changed control is fixed in one place.

```python
# pseudo-code
class NoteDialog(Page):
    """The modal dialog opened by "Open dialog" (an owned WPF window)."""

    window = Window("Name", "WTK Demo - Dialog")

    note = Element("ControlType", "Edit")
    save = Element(["ControlType", "Name"], ["Button", "Save"])
    cancel = Element(["ControlType", "Name"], ["Button", "Cancel"])
```

## `Page`

Subclass `Page` and declare `Window`, `Element` and `Elements` attributes. Bind it to the
running application by creating an instance: `NoteDialog(app)`. Accessing an attribute on the
**class** returns the definition (`NoteDialog.save`); accessing it on an **instance** returns a
bound element you can act on (`NoteDialog(app).save.click()`). Nothing is searched until you act
or assert, so creating a page is free.

The `page` fixture is a shortcut: `page(MainPage)` is `MainPage(app)`.

## `Window`

`window = Window(...)` says which top-level window the page's elements are searched in. Its
properties use the same names and values as elements; search options include `process` and `index`. For WPF
windows on `backend: auto`, a managed property can identify the window root, for example
`Window("ClrFullClassName", "My.App.Views.CustomerWindow")`. Without a `window`,
elements are searched in the application's main window.

A page for a native message box matches the Win32 dialog class:

```python
# pseudo-code
class MessageBox(Page):
    """A native Win32 message box (window class ``#32770``)."""

    window = Window("ClassName", "#32770")

    ok = Element(["ControlType", "Name"], ["Button", "OK"])
    text = Element("ControlType", "Text", index=0)
```

Bound windows support `close()`, `maximize()`, `minimize()`, `restore()` and the `title` property,
and can be passed to `expect` (`expect(dialog.window).not_.to_exist()`).

## `Element`

An element is found by its locator in the WPF tree or, for a UIA window, by UI Automation properties (a plain `Element` offers generic actions; see
[Typed elements](#typed-elements) for declarations that offer only what a control supports). Pass property names and values as a pair or two matching lists; see [property names](property-matching.md#property-names):

| Option | Matches |
|---|---|
| `AutomationId` | UIA AutomationId (WPF `x:Name` or `AutomationProperties.AutomationId`) |
| `Name` | UIA Name: the label, content or text |
| `ControlType` | UIA ControlType: `Button`, `Edit`, `CheckBox`, `ComboBox`, `List`, `DataGrid`, … |
| `ClassName` | UIA ClassName: the WPF type, e.g. `TextBox`, `PasswordBox` |
| `any_of` | alternative property groups; matches their de-duplicated union |
| `has` | require a matching descendant; see [Alternatives and required children](locators-for-wpf.md#alternatives-and-required-children) |
| `index` | the n-th match (0-based) when several elements match |
| `depth` | maximum search depth below the container (`1`: direct children only) |
| `tree` | `"objects"` searches the migration [object tree](managed-inspection.md#the-object-tree) of a WPF window: `depth`, the first match and `index` follow it, and `WPFControlText` and `WPFControlOrdinalNo` match its text and same-type position |
| `within` | another `Element` to search inside instead of the whole window; see also [Direct children](#direct-children) |
| `window` | a `Window` overriding the page's window for this element |
| `timeout` | default auto-wait for this element, in seconds |
| `validate` | typed elements only: `False` skips the check that the match fits the type (default `True`) |

`Name`, `ClassName` and `AutomationId` accept a string for an exact match or
a compiled regular expression, which matches with `re.search`:

```python
# pseudo-code
class AnyDemoWindow(Page):
    # Regular expressions match with re.search; plain strings must match exactly.
    window = Window("Name", re.compile(r"^WTK Demo$"))

    sign_in = Element(["ControlType", "Name"], ["Button", re.compile(r"^Sign\s+in$")])
```

A locator must match **exactly one** element. See [Locators for WPF](locators-for-wpf.md) for why
and how to choose properties.

## `within`

`within=` searches inside another element. It is the main tool for applications without
AutomationIds: find a uniquely named container, then the control inside it.

```python
# pseudo-code
# Partial class body.
# two groups that each contain an "OK" button
panel_a = Element(["ControlType", "Name"], ["Group", "Panel A"])
panel_b = Element(["ControlType", "Name"], ["Group", "Panel B"])
ok_a = Element(["ControlType", "Name"], ["Button", "OK"], within=panel_a)
ok_b = Element(["ControlType", "Name"], ["Button", "OK"], within=panel_b)
all_ok_buttons = Elements(["ControlType", "Name"], ["Button", "OK"])
```

`within` chains can be as deep as needed; each link must itself be unique.

## Direct children

`within=` searches **every descendant** of the container. To search only its **direct children**,
call the element you want to search in: `panel.Element(...)`, `panel.Button(...)`,
`panel.TextBox(...)` and the other typed elements, or `panel.Elements(...)` for a group.

```python
# pseudo-code
class CheckoutPage(Page):
    window = Window("Name", "Checkout")

    panel = Element(["ControlType", "Name"], ["Group", "Shipping"])

    ok = panel.Button("Name", "OK")                         # a direct child of panel
    street = panel.TextBox("AutomationId", "Street")
    rows = panel.Elements("ControlType", "ListItem")       # every direct child that matches
    zip_code = panel.Element("Name", "Address").TextBox("Name", "Zip")  # children of a child
```

`panel.Button("Name", "OK")` is the same as `Button("Name", "OK", within=panel, depth=1)`, so the result is
a normal declaration: it shows in the Page Tree under `panel`, works with `expect`, CodeLens and
`wtk check`, and takes the same options except `within`, `depth` and `window` (a child is always
in its parent's window). A component's `root` can have children too: `street = root.TextBox(...)`.

On a **bound** element the same calls look the child up on the fly, which is handy inside an
intent method:

```python
# pseudo-code
class CheckoutPage(Page):
    panel = Element(["ControlType", "Name"], ["Group", "Shipping"])

    def confirm(self) -> None:
        self.panel.Button("Name", "OK").click()            # searched in panel's direct children
```

Nothing is searched until the child is used, and errors show the parent first
(`CheckoutPage.panel.Button`). Children created this way are not declared members of the page, so
the Page Tree, `wtk unused`, saved-object images and the found-in-another-window diagnostic do not
cover them; declare the child on the page when you want those. A grid row or cell
(`grid.row(2)`) cannot be searched for children.

"Direct child" means a direct automation-peer level (also on the WPF backend), which is not always the XAML
tree: WPF layout containers are often not exposed. Check with `wtk inspect` before relying on it.
Custom element types have no child method; use `MyType(..., within=panel, depth=1)`.

## Label chains

A suite migrated from another tool addresses elements by walking *object labels*: `WPFObject(type, text, index)` for a
direct child in the WPF object tree and `Window(class, caption, index)` for a Win32 window. The same calls are methods
of bound elements, bound windows and the `App`, and every result is a lazy element like any other:

```python
# pseudo-code
class OrdersPage(Page):
    window = Window("Name", "Orders")
    grid = Element("AutomationId", "OrdersGrid")

    def cell(self, row: int, column: int):
        return self.grid.WPFObject("DataGridRow", "", row).WPFObject("DataGridCell", "*", column)

def test_total(app):
    root = app.WPFObject("HwndSource: OrdersView", "Orders*").WPFObject("OrdersView", "Orders*")
    root.WPFObject("SaveButton").click()
    save_as = app.Window("#32770", "Save As")
    expect(save_as.Window("Edit", "", 1)).to_have_text("")
```

`.wpf_object(...)` and `.window(...)` are the same methods in Python spelling, `wintestkit.finders.from_label(parent,
'WPFObject("A").Window("B", "x", 2)')` parses a whole chain (for example a label copied from the Spy), and
`el.parent`, `el.children()`, `el.child_count`, `el.label` and `el.full_name` walk and name the tree. The arguments, the
selection rules (`""` and `"*"` with and without an index, one-argument x:Name lookups, window nodes, the Win32 index
rules) and the navigation are described in [migrating an existing suite](migrating-existing-suites.md#object-labels-wpfobject-and-window).
Declared elements stay the primary way to build pages; label chains are for ported code and for places a chain is
shorter than a locator, such as one row or cell of a grid or one item of a popup.

## `Elements`

`Elements(...)` describes a group of elements matching one locator. It takes the same options as
`Element` except `index`. A bound collection supports `count()`, `nth(i)`, `first()`, `last()`,
`all()`, `texts()`, `filter("Name", value)`, iteration and `len()`.

```python
# pseudo-code
def test_the_dropdown_items(main: MainPage) -> None:
    main.color.expand()
    assert main.color_items.texts() == ["Red", "Green", "Blue"]
    main.color_items.filter('Name', "Green").first().click()
    expect(main.status).to_have_text("Color: Green")
```

## Typed elements

`Element` is the generic declaration: its bound element offers generic actions (`click`, `type`,
`select`, `check`, `expand`, `row`, ...) whatever the control. When you know what the control is,
declare it with a **typed element**. It takes the same options as `Element`, but the bound element
offers only the actions and reads that apply, so autocomplete and the type checker reject the rest
(`save.type("x")` on a button is an error before the test ever runs).

```python
# pseudo-code
from wintestkit import Button, CheckBox, ComboBox, DataGrid, Page, TextBox, Window


class CustomerPage(Page):
    window = Window("Name", "Customer")

    name = TextBox("AutomationId", "Name")
    vip = CheckBox('AutomationId', "Vip")
    country = ComboBox('AutomationId', "Country")
    orders = DataGrid('AutomationId', "Orders")
    save = Button("Name", "Save")


def test_create_a_customer(customer: CustomerPage) -> None:
    customer.name.type("Ada")
    customer.vip.check()
    customer.country.select("Norway")
    customer.save.click()
    assert customer.orders.row_count() == 1
    customer.save.type("x")  # type checker: "type" is not an attribute of BoundButton
```

| Type | Bound class | Actions and reads (besides the common ones) |
|---|---|---|
| `Button` | `BoundButton` | `click()`, `double_click()`, `right_click()` |
| `TextBox` | `BoundTextBox` | `type(text, clear=True, keys=False)`, `clear()`, `press(keys)`, `value` |
| `CheckBox` | `BoundCheckBox` | `check()`, `uncheck()`, `toggle()`, `is_checked()`, `click()`, `double_click()`, `right_click()` |
| `RadioButton` | `BoundRadioButton` | `select()`, `is_selected()`, `click()`, `double_click()`, `right_click()` |
| `ComboBox` | `BoundComboBox` | `select(item)`, `selected`, `selected_items()`, `items()` (expands, reads, collapses), `expand()`, `collapse()`, `value` (the selected item when it can't be typed in) |
| `ListBox` | `BoundListBox` | `select(item or items, add=False)`, `deselect(item)`, `clear_selection()`, `selected`, `selected_items()`, `items()` |
| `ListItem` | `BoundListItem` | `select()`, `is_selected()`, `click()`, `double_click()`, `right_click()` |
| `DataGrid` | `BoundDataGrid` | `row(i)`, `cell(row, column)`, `row_count()`, `column_count()`, `find_row(column, value)`, `select(items, add=False)`, `deselect(item)`, `clear_selection()`, `selected_items()` |
| `TreeView` | `BoundTreeView` | `select(item or path)`, `expand(path)`, `collapse(path)`, `selected`, `selected_items()`, `items(path=None)` |
| `TabControl` | `BoundTabControl` | `select(tab)`, `selected`, `selected_items()`, `items()` (the tabs) |
| `Text` | `BoundText` | nothing extra: a read-only label, read with `text` |
| `Menu` / `ContextMenu` | `BoundMenu` / `BoundContextMenu` | `click_path(path)` |
| `Slider` / `ScrollBar` | `BoundSlider` / `BoundScrollBar` | `value`, `minimum`, `maximum`, `set_value(value)`; slider also has `increase(steps=1)`, `decrease(steps=1)` |
| `ProgressBar` | `BoundProgressBar` | `value`, `minimum`, `maximum` |
| `DatePicker` | `BoundDatePicker` | `value`, `date`, `set_date(date)` |
| `Expander` | `BoundExpander` | `expand()`, `collapse()`, `is_expanded()` |
| `ToggleButton` | `BoundToggleButton` | `click()`, `double_click()`, `right_click()`, `check()`, `uncheck()`, `toggle()`, `is_checked()` |
| `Hyperlink` | `BoundHyperlink` | `click()`, `double_click()`, `right_click()` |
| `ToolBar` | `BoundToolBar` | `click_button(name)` |
| `StatusBar` | `BoundStatusBar` | `texts()` |

These types validate the resolved control as follows: `Menu` accepts Menu or MenuBar;
`ContextMenu` accepts Menu. Slider, ScrollBar, ProgressBar, Hyperlink, ToolBar and StatusBar
check their corresponding control type. `DatePicker` requires a class name containing
`DatePicker`; `Expander` requires a Group whose class ends in `Expander`; `ToggleButton` requires
a Button with the Toggle pattern. A context menu returned by `open_context_menu()` is anchored to
its owner. A `ComboBox` of Windows Forms has no Selection pattern; it is accepted by its control
type, and `selected` is the text it shows. See [Actions and assertions](actions-and-assertions.md)
for modes and limits.

Every typed element, and the plain `Element`, also has the **common** members: `resolve()`,
`exists()`, `is_visible()`, `info()`, `wait_for(state)`, `highlight()`, `text`, `is_enabled()`,
`focus()`, `scroll_into_view()`, `hover()`, `middle_click()`, `drag_to()`, `drag_by()`, `scroll()`,
`open_context_menu()`, `nth(i)`, `locator`, `qualname`, and works with
`expect(...)`. `items()` of a list, tree or tab control returns the items that are currently
realized (a virtualized list yields only those on screen). `row()`, `cell()` and `find_row()` return
a plain bound element. The `text` of a row is its cells, such as `A-1001 | Open | 12`.

`Element(...)` stays the generic fallback for controls without a fitting type.
There are no typed `Elements(...)` collections; those keep returning plain bound elements.

In an editor, `page.save` is the bound class (`BoundButton`), and `CustomerPage.save` on the class
is the definition (`Button`). The `within=` and `root=` options accept any element, typed or not.

### Type validation

A typed element does **not** add a `ControlType` filter to its locator: custom WPF controls
often report `Custom`, and a filter would hide them. The locator finds the element exactly as
`Element` would. Afterwards, whenever the element is resolved, WinTestKit checks that the match
really fits the declared type, by the UI Automation **patterns** the type needs (`ComboBox`:
ExpandCollapse and Selection; `CheckBox`: Toggle; `TextBox`: Value or Text; `DataGrid`: Grid; ...),
falling back to the control type where there is no pattern (`TreeView`: `Tree`; `Text`: `Text`,
`Edit` or `Document`). A mismatch fails at once, without waiting, and names everything you need:

```text
Home.country matched the wrong kind of control. Check the locator or declared type.
Details: Home.country is declared as ComboBox but matched control type 'Edit' (class 'TextBox', name 'Country'), which does not support the ExpandCollapse and Selection pattern. You can also pass validate=False.
```

`wtk check` and `Page.check()` report the same message as a failure. For an odd control that
legitimately lacks the patterns, switch the check off for that declaration:
`country = ComboBox('AutomationId', "Country", validate=False)`.

## Custom controls

Give a custom WPF control its own type with two small classes: a **bound** class with the actions,
and an **element** class that names it.

```python
# pseudo-code
import datetime

from wintestkit import BoundControl, Element
from wintestkit.engine import actions


class BoundDatePicker(BoundControl):
    required_patterns = ("Value",)  # optional: what a DatePicker must support

    def pick(self, day: datetime.date, *, timeout: float | None = None) -> None:
        with self.step("pick", {"day": day.isoformat()}):
            self.perform(timeout, lambda el: actions.type_text(el, day.isoformat()))


class DatePicker(Element[BoundDatePicker]):
    """A date picker."""


class BookingPage(Page):
    window = Window("Name", "Booking")

    start = DatePicker('AutomationId', "Start")


def test_booking(booking: BookingPage) -> None:
    booking.start.pick(datetime.date(2026, 1, 2))
    expect(booking.start).to_have_value("2026-01-02")
```

The type argument of `Element[...]` is the only link between the two; it also gives
`booking.start` its type in the editor and under pyright strict. Inside a bound class:

- `self.perform(timeout, act)` waits according to [actionability](actions-and-assertions.md#auto-waiting), then calls
  `act(element)` with the live UI Automation element and returns its result (retrying once if the
  element disappears mid-action). The helpers in `wintestkit.engine.actions` (`click`, `type_text`,
  `select`, `set_checked`, `expand`, ...) and `wintestkit.uia.patterns` take such an element.
- `self.step(name, args, secret=False)` reports the action in logs and the report like the
  built-in ones; `secret=True` hides the arguments.
- `self.resolve()`, `self.text`, `self.locator`, `self.qualname` and the other common members are
  available.
- `required_patterns` (UIA patterns that must all be present; `"A|B"` accepts either) or
  `accepted_control_types` define the type check. For any other rule, override
  `check_type(element)` and raise `self.type_mismatch(element, "reason")`.

To extend a built-in control, subclass its bound class (`class BoundMyCombo(BoundComboBox)`) and
declare `class MyCombo(Element[BoundMyCombo])`; an existing typed element can also be subclassed
as is (`class StateCombo(ComboBox)`). Discovery (`wtk discover`, the Explorer **Pages** tab)
finds your element classes statically, including across modules, and shows their type.

## Inheritance

Pages are classes, so they inherit. A subclass has every element of its base and can add or
override elements:

```python
# pseudo-code
class SignedInPage(MainPage):
    """Inherits every element of MainPage and adds its own."""

    welcome = Element(["AutomationId", "Name"], ["StatusText", re.compile("^Welcome")])
```

Use this for windows that share a menu or toolbar, or for states of the same window.

## Components

A box that appears in several windows, or that may move from one window to another (an address
group, a toolbar, a dialog region, a user control), is a **component**: a `Page` subclass
without a window of its own, with a `root` element that finds the box. Declare the component
once and **mount** it on every page that shows it with `name = Box()`.

```python
# pseudo-code
class AddressBox(Page):
    """The AddressBox user control."""

    root = Element("ClassName", "AddressBox")
    street = Element(["ControlType", "Name"], ["Edit", "Street"])
    city = Element(["ControlType", "Name"], ["Edit", "City"])


class CustomerPage(Page):
    window = Window("Name", "Customer")

    address = AddressBox()


def test_fill_the_address(customer: CustomerPage) -> None:
    customer.address.street.type("1 Main St")
    expect(customer.address.city).to_have_text("")
```

Rules:

- **One page per window, one component per reusable or movable box.** Pages declare the
  `window`; components declare the `root`. A component without a `window` is searched in the
  window of the page it is mounted on.
- **Elements of a component are searched inside its `root`.** The `root` itself is searched in
  the window. It is not searched inside the root of the page that mounts it, so a component does
  not care what else surrounds it.
- A page can have a `root` too. Its own elements are then searched inside it, but mounted
  components are still searched in the window.
- A component that declares its own `window` uses it wherever it is mounted.
- Tests reach into a component through the mount: `customer.address.street`. Errors and `wtk
  check` show the full path (`CustomerPage.address.street`), so a failure says where the box is
  mounted.

### Per-mount overrides

A mount can replace the component's `root` or `window` for that one use. This is how one
component serves two boxes in the same window: give each mount a `root` that is told apart with
`within`, using an element declared on the page.

```python
# pseudo-code
class CheckoutPage(Page):
    window = Window("Name", "Checkout")

    shipping_panel = Element(["ControlType", "Name"], ["Group", "Shipping"])
    billing_panel = Element(["ControlType", "Name"], ["Group", "Billing"])

    shipping = AddressBox(root=Element("ClassName", "AddressBox", within=shipping_panel))
    billing = AddressBox(root=Element("ClassName", "AddressBox", within=billing_panel))
    invoice = AddressBox(window=Window("Name", "Invoice"))
```

`within=` in a mount's `root` refers to elements of the page that mounts it, and follows that
page's own rules. `AddressBox(app)` also works on its own: the box is searched in its window.

### Moving a box to another window

When the box moves, move its mount line. The component and every test stay as they are:

```python
# pseudo-code
class CustomerPage(Page):
    window = Window("Name", "Customer")
    # address = AddressBox()      <- removed

class CustomerDetailsPage(Page):
    window = Window("Name", "Customer details")

    address = AddressBox()        # <- added
```

Tests that used `customer.address` now use `details.address`. If the box also gets a new
location inside the window, change the component's `root` once.

You do not have to guess which test broke because of a move: a failing member of a component reports whether its root, or the element itself, was found in another window and prints the mount line to change (see [Found in another window](troubleshooting.md#found-in-another-window)).

## Organizing pages

- One module per window or group of related dialogs under `pages/`, re-exported from
  `pages/__init__.py` so tests can write `from pages import MainPage`.
- One `Page` per window or dialog; a page per tab or region of a large window keeps classes
  small.
- Name elements after what the user sees and what they are for (`sign_in`, `username`), not after
  their locator (`button_3`).
- Keep locators in pages and behaviour in tests or fixtures. A fixture that returns the bound
  page keeps tests short:

```python
# pseudo-code
@pytest.fixture(autouse=True)
def reset_app(main: MainPage) -> None:
    """Start every test from a clean app: the app is shared by the whole session."""
    main.menu_file.click()
    main.menu_reset.click()
    expect(main.status).to_have_text("Ready")
```

Pages are discovered statically (without importing your code) by `wtk discover`, the Explorer
**Pages** tab and CodeLens, so define them as plain class attributes at class level.

## Finding unused definitions

Run `wtk unused` or `wtk unused --json`. The report lists page element declarations with no
statically visible source reference. Treat it as a review aid, never as coverage or a deletion list.

The analyzer parses each in-scope Python file once. It excludes common dependency and build trees
such as `node_modules`, `.venv`, `build`, and `dist`. It counts loaded names, attributes and string
references, and conservatively counts inherited page members and mounted component members as
used. A page's `window` and a component's `root` count as used while the page has another element
or is named anywhere, because its other elements are looked up in them. A Python encoding or syntax error suppresses all unused findings and is reported under
`errors`; the analyzer does not guess around files it could not read or parse.

Reflection, external consumers and references generated outside the scanned project can still be
missed. Review each result manually before removing a locator. This command does not alter source.
