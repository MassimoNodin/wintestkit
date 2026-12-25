# Actions and checks

Use the application like a person would, and check what it shows. WinTestKit waits for you.

```python
from wintestkit import expect

from pages.orders import OrdersPage


def test_shipping_moves_the_order_on(app):
    page = OrdersPage(app)
    page.orders.select(3)
    page.status.select("Shipped")
    expect(page.progress).to_have_property("Stage", "Shipped")
```

## Why use them

- **No sleeps.** An action waits until its control exists, is enabled, is visible and has stopped moving. `expect` keeps
  looking until the result is right.
- **Real input.** Clicks and keys go to the application as they would from a user. If a control must not take the mouse,
  switch to `pattern` input.
- **Made for desktop controls.** Grids, trees, menus, combo boxes, sliders, date pickers and drag and drop, each with
  the actions that fit.
- **Long lists are fine.** `select("Item 450")` finds an item that hasn't been scrolled into view yet.
- **Errors that help.** A failed check says what it expected and what it saw last.

## How to act on a control

| To do this | Write |
|---|---|
| Click a button | `page.save.click()` |
| Replace the text in a box | `page.customer.type("Contoso")` |
| Press keys | `page.customer.press("Ctrl+A Delete")` |
| Choose from a list or combo box | `page.status.select("Shipped")` |
| Set a check box | `page.urgent.check()` |
| Open a menu path | `page.menu.click_path("File\|Export")` |
| Find a row in a grid | `page.orders.find_row("Customer", "Contoso").click()` |
| Drag onto something | `page.card.drag_to(page.done)` |

## How to check a result

| To check this | Write |
|---|---|
| The text | `expect(page.total).to_have_text("$1,254.00")` |
| Whether it can be used | `expect(page.save).to_be_enabled()` |
| Whether it is gone | `expect(page.dialog).not_.to_exist()` |
| The rows of a grid | `expect(page.orders).to_have_rows([{"Customer": "Contoso"}])` |
| How many there are | `expect(page.rows).to_have_count(7)` |
| Any property | `expect(page.progress).to_have_property("StageIndex", 1, op=">=")` |

Use `expect` rather than `assert` for anything that can take a moment: `assert` looks once.

## How to see every problem, not just the first

```python
from wintestkit import expect, log, soft


def test_order_details(app):
    page = OrdersPage(app)
    with soft.continue_on_error():
        expect(page.title).to_have_text("Order 1042")
        expect(page.total).to_have_text("$1,254.00")
    log.checkpoint("Order details checked")
```

The test carries on after a wrong value and fails at the end with the full list. A click that fails still stops it.

## How to wait longer

The wait is 10 seconds unless you change it for one call (`click(timeout=30)`), for an element, for a test
(`@pytest.mark.wtk(timeout=30)`) or for the project (`timeout` in [Project settings](project-settings.md)).

## Good to know

- Tests need an unlocked desktop. Don't use the mouse or keyboard while they run.
- Text typed into a password box is left out of its step. With `secret=True` a text is left out of the whole report,
  the saved UI tree and the output too. Pictures and replays are not changed, so check them before you share them.
- If the application closes, the test stops waiting after about 2 seconds and says so. If the application hangs, the
  message says that it isn't responding, not that a control is missing.
- `with step("Sign in"):` groups the actions below it under one heading in the report.

More: [actions and assertions](../guide/actions-and-assertions.md).
