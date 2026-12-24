# Inside WPF and WinForms

Find controls by what they are in the application's own code, and check values that never appear on the screen.

![The sample application with a highlight around its custom-drawn order progress control](../images/app-highlight.png)

*This progress bar is drawn by the application itself, and UI Automation doesn't list it. WinTestKit finds it by its
.NET type and reads its `Stage`.*

## Why use it

- **Reach every control.** Custom-drawn controls, items from templates and grid cells are objects in the WPF tree, even
  when UI Automation doesn't list them.
- **Find by meaning.** Match on a .NET type, a control's `x:Name`, or the data behind a row.
- **Check the value, not the pixels.** `Stage` is `"Packing"` whatever the theme, language or screen size.
- **Nothing to change in the application.** No test hooks, no special build.

## How to find a control by its .NET type or data

1. [Pick it in the Spy](spy.md) and look at **Properties**. `ClrFullClassName` is its type, and `DataContext` the
   data behind it.
2. Use those names in a page:

```python
from wintestkit import Element, Page, Window


class OrdersPage(Page):
    window = Window("Name", "Contoso Orders")

    progress = Element("ClrFullClassName", "Contoso.Orders.Controls.OrderProgress")
    order_1042 = Element(["ClrClassName", "DataContext.Number"], ["DataGridRow", 1042])
```

| Name | What it matches |
|---|---|
| `ClrFullClassName`, `ClrClassName` | The .NET type, with or without its namespace |
| `ClrInstanceOf` | That type and every type derived from it |
| `WPFControlName` | The control's `x:Name` |
| `WPFControlText` | The text the control shows |
| `DataContext.Number`, `Rows[3].Value` | A property, however deep |

## How to check a value

```python
def test_a_new_order_is_being_packed(app):
    page = OrdersPage(app)
    expect(page.progress).to_have_property("Stage", "Packing")
    assert page.progress.get("StageIndex") == 1
```

`expect` waits until the value is right. `get` reads it once.

## How it works

When the application shows its first WPF window, WinTestKit loads a small agent into it. The agent answers questions
about the objects and performs actions on them. Other windows, such as **File Open** and message boxes, are tested
through UI Automation, in the same test and with the same page classes.

Install the agent with the `inspector` extra:

```powershell
pip install --pre "wintestkit[inspector]"
wtk doctor --agent
```

## Good to know

- It works with WPF and WinForms on .NET Framework 4.8, .NET 8 and .NET 10, 32-bit and 64-bit.
- The agent only talks to your Windows user on the same machine, and stays loaded until the application closes. Use it
  only on applications you are allowed to test.
- Security software can block the agent. `wtk doctor --agent` says so, and the [guide](../guide/managed-inspection.md#security-and-endpoint-protection)
  lists what to allow.
- Reading a property runs the application's own code. Changing a property or calling a method is off until the project
  allows that exact member.
- Password boxes are never read. You can name other values to keep out of results.

More: [managed inspection](../guide/managed-inspection.md), [property names](../guide/property-matching.md).
