# Match properties

Pass one property name and value, or two equally sized lists. Every property must match.
Use Spy to inspect values and paths.

```python
# pseudo-code
import re
from wintestkit import AsText, Element, Window

window = Window("Name", "Orders", process="app.exe")
ready = Element(["ClrClassName", "DataContext.Status", "IsEnabled"],
                ["DataGridRow", "Ready", True])
order = Element("Name", re.compile(r"^Order \d+"))
amount = Element("DataContext.Amount", AsText("15"))
```

## Property names

| Written name | Meaning |
| --- | --- |
| `AutomationId` | UIA AutomationId; on WPF falls back to x:Name |
| `Name`, `ClassName`, `ControlType`, `HelpText` | UIA properties |
| `IsEnabled`, `IsOffscreen`, `VisibleOnScreen`, `ProcessId` | UIA state or process properties |
| `RangeValueValue`, `ValueValue` | UIA range value and value |
| `ClrClassName`, `ClrFullClassName` | .NET short type name and full type name |
| `ClrInstanceOf` | The named .NET type or a derived type |
| `DataContext.ClrClassName` | Runtime short type of a nested value; `ClrFullClassName` also works at the end of a path |
| `WPFControlName` | WPF x:Name only |
| `WPFControlText` | Object-tree text |
| `WPFControlOrdinalNo` | One-based position among siblings of the same type |
| `DataContext.Status`, `Rows[3].Value`, `IsChecked` | .NET property paths; a bare name reads a property or, if absent, a field such as `_isDirty` |
| `(Grid.Row)`, `Parent.(Grid.Row)` | Attached property, with a short or full owner type name |

Names are case-sensitive. Near misses of known names, such as `AutomationID`, `Classname` and
`IsEnable`, fail when the page is defined and suggest the intended name. UIA wins for `Name`,
`IsEnabled`, `Orientation` and `Culture`. `Value` reads the .NET Value; use `ValueValue` for
the UIA value. See [managed inspection](managed-inspection.md#managed-locators).

Strings match exactly; compiled regular expressions use `re.search`. Numbers and booleans match
their exact types. `AsText("15")` compares a managed value by its text. Locator values do not
use `*` or `?` wildcards; the separate [label grammar](migrating-existing-suites.md#object-labels-wpfobject-and-window) retains them.

## Property-name find helpers

`find_child`, `find_all_children`, `find` and `to_locator` use the same names and values.
Old names such as `WndCaption`, `WndClass`, `Enabled`, `Visible` and `ControlId` raise an error
with a replacement. On WPF windows the finders search the [object tree](managed-inspection.md#the-object-tree):
depth counts object-tree levels and the first match is in pre-order. `strict=True` requires one match.

```python
# pseudo-code
from wintestkit.finders import find_child, find_all_children

button = find_child(page, "WPFControlName", "Save", depth=20, strict=True)
matches = find_all_children(page, "DataContext.Status", "Ready", depth=20)
```

## Property aliases

Define your own names in `wintestkit.yaml`:

```yaml
property_aliases:
  OrderStatus: DataContext.Status
```

`Element("OrderStatus", "Ready")` uses that path. Targets must use written names without prefixes;
an alias cannot reuse a UIA or Spy name or form an alias chain. Aliases merge across configuration
layers; later definitions win. See [configuration](running-tests.md#configuration).
