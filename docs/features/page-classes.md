# Page classes

Describe each window of your application once, as a Python class. Tests use the names, never the locators.

```python
from wintestkit import Button, DataGrid, Element, ListItem, Page, Text, TextBox, Window


class NavigationPane(Page):
    """The list of sections on the left of every page."""

    root = Element("AutomationId", "Navigation")
    orders = ListItem("AutomationId", "OrdersTab")
    customers = ListItem("AutomationId", "CustomersTab")


class OrdersPage(Page):
    """The list of open orders, with the selected order beside it."""

    window = Window("Name", "Contoso Orders")
    navigation = NavigationPane()

    orders = DataGrid("AutomationId", "OrdersGrid")
    customer = TextBox("AutomationId", "CustomerBox")
    total = Text("AutomationId", "TotalText")
    save = Button("AutomationId", "SaveButton")
```

## Why use them

- **Fix a change in one place.** When a button gets a new ID, you edit one line and every test works again.
- **Tests read like instructions.** `page.save.click()` says what happens. The locator stays out of the way.
- **Your editor helps.** It completes element names, and a `TextBox` offers `type` while a `Button` offers `click`. A
  type checker finds the mistake before the test runs.
- **Reuse parts.** A toolbar or an address box that appears on several pages is written once and added to each of them.
- **Ordinary Python.** Pages are reviewed, compared and merged like any other code.

## How to write a page

1. Create a file in `pages/`, such as `pages/orders.py`.
2. Add a class based on `Page`, with the `window` it belongs to.
3. Add an element for each control a test needs. [The Spy](spy.md) can write these lines for you.
4. Check the page against the running app with **Check all elements in this class** above the class, or:

```powershell
wtk check pages/orders.py
```

## How to choose a locator

Use the first of these that the control has:

1. `AutomationId`: doesn't change with the language or the text.
2. `ControlType` with `Name`: the visible label, such as `Button(["ControlType", "Name"], ["Button", "Save"])`.
3. A [.NET type or property](inside-your-app.md).
4. `within=`: look inside another element that is easy to find.
5. `index=`: the position. Use it last, because it breaks when controls are added.

A locator has to match exactly one control. If two match, the test stops at once and says so, instead of clicking the
wrong one.

## How to reuse a part of a page

Give the part its own class with a `root`, and add it to each page that shows it, as `navigation = NavigationPane()`
above. Tests then write `page.navigation.customers.select()`. If the part moves to another window, you move that one line.

## Good to know

- Nothing is searched until a test uses an element, so creating a page costs nothing.
- `Elements(...)` describes a group, such as all rows of a list.
- A page can be based on another page and inherits its elements.
- Custom controls can have their own class with their own actions.

More: [pages and elements](../guide/pages-and-elements.md), [locators for WPF](../guide/locators-for-wpf.md).
