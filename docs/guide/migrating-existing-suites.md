# Migrating an existing suite

This guide helps you migrate an existing **WPF desktop test suite** to WinTestKit, Python and pytest.

## Concept mapping

| Existing concept | WinTestKit |
|---|---|
| Project suite / project | A folder with `pyproject.toml` containing `[tool.wintestkit]` |
| Tested Applications | `[tool.wintestkit.app]` (`path`, `args`, `cwd`, `env`) and the launch mode |
| Name mapping and aliases | A `Page` per window and reusable `Page` components per movable box; page and component attributes name the controls |
| Key strings with `^`, `!`, `~`, `[Enter]` and `[Hold]` | `finders.send_keys(el, text)` / `keyboard.keys(text)` for the desktop form; see [keys](#keys) |
| Drag and drop | `element.drag_to(target)` / `drag_by(dx, dy)` |
| Positioned or modified mouse clicks | `click(x=..., y=..., modifiers=...)` and corresponding double/right/middle clicks; `-1` is the centre of an axis; `el.width` / `el.height` for computed offsets |
| Mouse wheel | `element.scroll(clicks, horizontal=False)` |
| `Drag(x, y, dx, dy, Shift)` | `element.drag(x, y, dx, dy, modifiers="Shift")` |
| `Activate()`, `Close()`, `Refresh()` | `element.activate()`, `element.close()`, `element.refresh()` (windows have them too) |
| Property checks with a condition | `finders.check_property(el, prop, condition, value)`; see [checks](#checks) |
| Soft failures: log an error and continue | `log.error(text)`, `soft=True`, `soft.continue_on_error()`; see [errors that do not stop the test](#errors-that-do-not-stop-the-test) |
| Global keys | `wintestkit.keyboard.press`, `type` and `hold`; the app must own the foreground |
| Menu path clicks | `Menu.click_path` / `element.open_context_menu().click_path` |
| Tree item paths | `TreeView.select`, `expand`, `collapse`, `items(path)` |
| Multi-select | `ListBox` / `DataGrid.select([...], add=...)`, `deselect`, `clear_selection` |
| Window position, size and activation | `window.move`, `resize`, `rect`, `activate`, `is_active` |
| Table checks | `expect(grid).to_have_rows(...)` |
| Extra control types | `Slider`, `ScrollBar`, `ProgressBar`, `DatePicker`, `Expander`, `ToggleButton`, `Hyperlink`, `ToolBar`, `StatusBar` |
| `FindChild` / `FindAllChildren` / `Find` calls | `wintestkit.finders.find_child`, `find_all_children`, `find`, or declared locators |
| `WPFObject(...)` / `Window(...)` call chains and `Sys.Process(...)` | `.WPFObject(...)` / `.Window(...)` on `App`, elements and windows (or `wpf_object`, `window`, `from_label`): see [object labels](#object-labels-wpfobject-and-window) |
| A `Name` property in `FindChild`, holding an object label | `find_child(parent, ["ClrClassName", "WPFControlText", "WPFControlOrdinalNo"], ["Button", "OK", 2], depth)` |
| Walking to an object's parent or children, and naming an object | `el.parent`, `el.children()`, `el.child_count`, `el.label`, `el.full_name` |
| `ClrClassName` | `Element("ClrClassName", "OrderWindow")` (managed short type name, of a WPF element or a WinForms control) |
| `<path>.ClrClassName` / `<path>.ClrFullClassName` | `Element("DataContext.ClrClassName", "OrderViewModel")`: the type of the value at the path |
| Numbers and booleans passed as strings | `AsText("15")`: compares the managed value's invariant text; the importer uses it for number-like strings |
| `Items.Item[0].Name` | `Items[0].Name` (both spellings are accepted) |
| `WndClass` | Native window class; searches the HWND tree |
| `ClassName` | `ClassName` (UIA peer class) |
| `WndCaption` | Native window caption; searches the HWND tree |
| `ControlId` | Native window control ID; searches the HWND tree |
| `WinFormsControlName` | `AutomationId`; the agent reads it as the control's `Name` on a WinForms control |
| Native members of a WinForms control (an int such as `SeriesCount`, a nested `Footer.Text`) | `el.get("SeriesCount")`, `el.get("Footer.Text")`, `Element("SeriesCount", 3)`: UI Automation locates the control and the agent reads it, also inside a `WindowsFormsHost` (see [WinForms controls](managed-inspection.md#winforms-controls)) |
| `FrameworkId` / `LocalizedControlType` | UIA properties |
| `VisibleOnScreen` | On-screen visibility condition |
| `ClrFullClassName` | `Element("ClrFullClassName", "Namespace.Type")`; `ClrInstanceOf` includes derived types |
| `WPFControlName` | `WPFControlName`: WPF x:Name |
| `WPFControlText` | `WPFControlText`, the text the element shows, on WPF windows; the UIA Name on other windows |
| `WPFControlOrdinalNo` | `WPFControlOrdinalNo`: 1-based position among siblings of the same runtime type, on WPF windows; a zero-based index over all matches on other windows |
| `Visible` / `Enabled` | `IsVisible` / `IsEnabled` |
| `ObjectIdentifier` | No direct equivalent: inspect and choose stable properties, not an invented ID |
| Conditional mapping (OR groups) | `any_of=[...]` |
| Required child objects | `has=Element(...)` |
| Wildcards | Use compiled regexes for locators and finders; label chains retain wildcards |
| Extended find / depth | `depth` counts [object-tree](#the-object-tree-model) levels on WPF windows (peer levels elsewhere); extended find uses descendant search |
| Direct property writes / method calls | Prefer UI actions; managed writes and calls are opt-in with an allowlist and audit (see [managed inspection](managed-inspection.md#writes-and-method-calls)) |
| Calls on nested objects, objects as arguments (e.g. `grid.Api.QueryCellText(1, column, row)`) | `row = grid.get_ref("VisibleRows.Item[0]")`, then `grid.call("Api.QueryCellText", 1, column, row)`; `set_property("A.B.Prop", value)` sets a nested property (see [nested objects](managed-inspection.md#nested-objects-and-object-arguments)) |
| Reading object properties (e.g. `obj.DataContext.Name`) | `el.get("DataContext.Name")` |
| `WaitProperty(prop, value, timeout_ms)` | `finders.wait_property(el, prop, value, timeout_ms)` returns `True`/`False`, see [waits](#waits); `el.wait_for_property(name, expected)` raises on timeout |
| Inspecting objects | The Spy (`wtk spy` or the VS Code Spy view) and `wtk inspect`; `wtk inspect --objects` prints pasteable object-tree label steps with runtime types (`--window`, `--depth`, `--max-nodes`) |
| Highlight on screen | `wtk highlight` or the **Highlight** CodeLens |
| Test routines / script routines | pytest test functions |
| Property checkpoints and region checks | `expect(...)` assertions; `finders.check_property` for the old names and conditions |
| Property and child waits | Automatic waiting in actions and `expect`; `wait_for()`, `exists()` |
| Auto-wait timeout | `timeout` setting, per-element `timeout=`, per-call `timeout=` |
| Event handlers (`OnUnexpectedWindow`, stop-test handlers, …) | pytest fixtures (setup and teardown); see [closing](#closing-an-application) |
| Test items / execution plan | Test files, folders and pytest markers (`wtk run -m smoke`) |
| Data-driven loops, data dictionaries | `@pytest.mark.parametrize`; see [delays, loops and variables](#delays-data-driven-loops-and-project-variables) |
| `Delay(ms)` | `time.sleep(ms / 1000)`, or better a wait for the condition |
| Project variables | Configuration, an environment variable or a pytest option, read by a fixture |
| The clipboard text | `clipboard.get_text()`, `set_text(text)`, `clear()`; see [clipboard](#clipboard) |
| Another application in the same test (a second app, Notepad, a dialog of the shell) | `apps.launch(...)` / `apps.attach(...)` and a page per `App`; see [several applications](#several-applications-in-one-test) |
| An elevated launch | `App.launch(path, elevated=True)`, `app.elevated` in the configuration; see [launch variants](#launch-variants) |
| Web content in a WebView2 (`Page(url)`, `FindElement`, `ShadowRoot(0)`, `QuerySelector`) | `app.web_page(url)` and its elements, with `wintestkit[web]`; see [WebView2 content](#webview2-content) |
| `Sys.Process(name)` / `Sys.WaitProcess(name, ms)` | `finders.process(name)` / `finders.wait_process(name, ms)` (and `finders.Sys`); see [processes](#processes-sysprocess-and-syswaitprocess) |
| Closing the app (Alt+F4, a prompt, a forced stop) | `app.request_close()`, `app.close_gracefully(on_prompt=...)`, `app.kill()`; see [closing](#closing-an-application) |
| Command-line runner | `wtk run` (or `pytest`) |
| Test log messages, warnings, errors, checkpoints and pictures | `log.message`, `log.warning`, `log.error`, `log.checkpoint`, `log.picture` |
| Log folders | Nested `step` contexts |
| Test log | The HTML report (`wtk-report/index.html`) and JUnit XML |
| Screenshots | `screenshots = "on-failure"` or `"every-step"` |

## What's different

- **Strict matching.** An existing mapping may resolve to the first of several
  matches. WinTestKit fails when a locator matches more than one element, so ambiguous mappings
  surface at the line that is wrong. Expect to add `within=` scopes while migrating.
- **UI Automation discovery.** There is no image-based or OCR recognition. Controls a screen reader can't
  see cannot be found by the UIA backend. The WPF backend can find peerless elements.
- **No recorder.** Use the Spy to build pages and write tests in Python; the editor
  completes element names from your pages.
- **Code review and version control.** Pages and tests are plain Python files that diff, review
  and merge like any other code.

First-match finders warn on ambiguity in the report and pytest; use identifying properties, scope, or `strict=True` instead. An explicit `WPFControlOrdinalNo` suppresses the warning.

## Utility objects of migrated suites

| Migrated utility | Python or WinTestKit counterpart |
|---|---|
| `aqFile.Exists`, `aqFile.Compare` | `os.path.exists`, `filecmp.cmp(a, b, shallow=False)`. `aqFile.Compare` returns `True` for identical files; check ported comparisons. |
| `aqFileSystem.Exists` and folder helpers | `pathlib.Path` methods such as `exists()` and `mkdir()` |
| `aqDateTime.Now`, `AddMilliseconds` | `datetime.datetime.now()` and `datetime.timedelta(milliseconds=...)` |
| `aqUtils.Delay` | `time.sleep()` takes seconds; prefer waits for application state. |
| `aqString`, `aqConvert` | String methods, `int()`, `float()` and f-strings |
| `Sys.UserName` | `getpass.getuser()` |
| `Project.Path` | A path relative to the test root, such as `pathlib.Path(__file__).parent` or pytest's `rootdir` |
| PDF text | `pypdf` |
| `Sys.OleObject["Shell.Application"].ShellExecute(..., "runas", ...)` | `App.launch(path, elevated=True)` |
| `Sys.Desktop.Keys("[Win]")` and typing a program name | `apps.launch("Orders.exe")`; keys target only the application under test. |
| `Sys.Clipboard` | `from wintestkit import clipboard`; use `clipboard.get_text()`, `set_text()` and `clear()` |

## Project settings

| Migrated setting | WinTestKit and pytest |
|---|---|
| Auto-wait timeout | Set `timeout` in `wintestkit.yaml` (seconds). |
| Stop on error or object-recognition error | Failures stop the test by default; use `soft` for checks that should continue and fail at the end. |
| Unexpected-window handling | Use the [unexpected-window fixture](#unexpected-windows) to report and close new windows. |
| Reuse an application across tests | Use the [session launcher recipe](running-tests.md#reuse-one-application-across-tests). |
| Rerun failed test items | Install `pytest-rerunfailures` and pass `-- --reruns 2` to `wtk run`. |
| Post a picture on error | Set `screenshots: on-failure`. |
| Execution plan and groups | Use test files and markers, selected with `wtk run -m <marker>`. Pass a test ID more than once to run it more than once; use `-- --keep-duplicates` for duplicate directory paths. Use `@pytest.mark.skip` for disabled items. |
| Existing routine names | Set `python_functions = ["test_*", "TC_*"]` in `[tool.pytest.ini_options]` in `pyproject.toml` to collect both patterns. |
| Numbered parts depending on order | Keep parts in the required order in a test file; pytest normally collects them in file order. Avoid order dependencies when possible. |
| Stop-test-case events | Use an autouse fixture with teardown; see the [close_when_done example](#closing-an-application). |

### Unexpected windows

WinTestKit never presses keys into unexpected windows on its own. Record the app's top-level
windows at test start and handle new ones explicitly. Adapt this sketch to your window wrappers
and your application's prompts; call the helper during a test if an action is refused.

```python
# pseudo-code
@pytest.fixture
def close_new_windows(app):
    before = {window.native_window_handle for window in app.top_level_windows()}

    def close_new():
        for window in app.top_level_windows():
            if window.native_window_handle not in before:
                log.warning(f"Closing unexpected window: {window.name}")
                app.window(window.class_name, window.name).close()  # asks it to close, like Esc

    yield close_new
    close_new()
```

Make the fixture autouse when every test should run this cleanup. Check the prompt before
choosing how to dismiss it, particularly when it may contain unsaved work.

## Suites already written in Python

Plain Python, data modules, pandas and csv code can usually stay. Replace injected globals such
as `Aliases`, `Log`, `Delay`, `Sys` and `Project` with imports and fixtures. Use
`find_child(obj, ...)` in place of `obj.FindChild(...)`, and `el.get("DataContext.Value")`
for native member paths. `find_child_ex` also accepts the migrated timeout argument;
`wait_property`, `send_keys` and `log` provide the corresponding wait, key and logging helpers.

Before:

```python
# pseudo-code
item = Aliases.Orders.FindChild("WPFControlName", "Status", 10)
Log.Message(item.DataContext.Value)
CheckProperty(item, "WPFControlText", cmpEqual, "Ready")
```

After (with `app` supplied by a fixture):

```python
# pseudo-code
from wintestkit import log
from wintestkit.finders import check_property, find_child

item = find_child(app, "WPFControlName", "Status", 10)
log.message(item.get("DataContext.Value"))
check_property(item, "WPFControlText", "cmpEqual", "Ready")
```

## The object-tree model

Existing suites search a particular tree, and `find_child`, `find_all_children`, `find` and the importer
reproduce it on WPF windows (`tree="objects"`, see [the object tree](managed-inspection.md#the-object-tree)):

- **Tree.** The WPF visual tree without the parts of control templates and items panels; their visible
  descendants move up to the nearest visible ancestor. A grid cell is a direct child of its row, a combo
  box item of its popup and a ribbon's tabs of the ribbon. Each popup is a root of its own.
- **Depth** counts levels of that tree. From an `App`, depth 1 is the window nodes (`HwndSource: <x:Name or type>`,
  the window title as text), depth 2 the root visuals and depth 3 their children. Window nodes match and report
  `ClrClassName` `HwndSource` as well as their label form, and `ClrFullClassName`
  `System.Windows.Interop.HwndSource`. From a window or a page
  without a root element, depth 1 is the root visual itself.
- **First match** is the depth-first pre-order one.
- **Ordinal** (`WPFControlOrdinalNo`) is the 1-based position among object-tree siblings of the same type,
  in visual order, whatever their text. It is a condition, not a global index. Window nodes count the window nodes
  of the same type.
- **Text** (`WPFControlText`) follows the element's class: `Text` for text blocks and text boxes, `Title` for
  a window, the first non-empty of `Content` and `Header` for headered content controls, `Header` for
  headered items controls, `Content` for other content controls and presenters, and `''` for anything
  else. An element value contributes its own text, and another object its `ToString()` when it overrides it.

These searches need the inspector on WPF windows. On a window that is not a WPF window
(a Win32 dialog) or with `backend: uia`, the same helper call keeps the UIA tree and the old mapping
(`WPFControlText` is the UIA Name, an ordinal a zero-based index). Declared locators opt in with
`Element(["WPFControlText", "WPFControlOrdinalNo"], [..., ...], tree="objects")`.


## Object labels: `WPFObject` and `Window`

Existing suites rarely search; they walk a chain of calls such as
`grid.WPFObject("DataGridRow", "", row).WPFObject("DataGridCell", "*", col)`. The Spy tree labels objects in the same
grammar, so a label copied from the Spy and the code of an existing suite are the same thing, and both work in Python.
The grammar and its meaning live in one module, `wintestkit.labels`; `wintestkit.finders` turns it into lazy elements.

The Spy shows the same object tree, with the same rules: the label of a row is the lone `x:Name` when no sibling shares
it, else the runtime type and the text (`""` for an empty text), plus the `WPFControlOrdinalNo` only when type and text repeat
among siblings. A WPF window is `HwndSource: <x:Name of the root visual>`, or `HwndSource: <root type>` when the root
visual has no x:Name. The Properties view of the Spy shows the label as **Name**, the chain from the process as
**FullName** and the parent's label as **Parent**, and its actions menu copies the chain (**Copy label chain**) or the
statement `from_label(app, '<chain>')` (**Copy as code**). The Spy's *Show template parts* option shows the full
visual tree instead; its labels are marked as not pasteable. The Spy and the library are held to one set of cases
(`python/tests/fixtures/label_conformance.json`), so the two cannot drift apart.

```python
# pseudo-code
from wintestkit.finders import from_label, window, wpf_object

main = app.WPFObject("HwndSource: MainView", "Orders*").WPFObject("MainView", "Orders*")
cell = main.WPFObject("DataGrid", "").WPFObject("DataGridRow", "", 2).WPFObject("DataGridCell", "*", 1)
combo_item = app.WPFObject("HwndSource: PopupRoot", "").WPFObject("PopupRoot", "").WPFObject("ComboBoxItem", "Two")
edit = app.Window("#32770", "Save As").Window("Edit", "", 1)
same = from_label(app, 'WPFObject("HwndSource: MainView", "Orders*").WPFObject("MainView", "Orders*")')
```

`wpf_object(parent, cls, text=None, index=None)`, `window(parent, cls, caption="*", index=None)` and
`from_label(parent, label)` are in `wintestkit.finders`. `parent` is an `App`, a page, a bound element or a bound
window. The same calls are methods of bound elements, bound windows and `App`, as `.wpf_object(...)` and `.window(...)`
and under the names of existing suites, `.WPFObject(...)` and `.Window(...)`. `App` takes the aliases too because a
ported chain starts at the process (`Sys.Process("x").WPFObject(...)`), which the `App` stands for. Every result is an
ordinary lazy bound element: it re-resolves on each use and supports actions, `expect`, `get()` and further finders.

**`WPFObject`** selects a *direct* object-tree child of its parent (see [the object tree](#the-object-tree-model)):

| Call | Selects |
|---|---|
| `WPFObject(name)` | the direct child whose x:Name (`FrameworkElement.Name`) is `name` |
| `WPFObject(cls, text, index)` | the `index`-th (1-based, `WPFControlOrdinalNo`) child of runtime type `cls`; `text` is checked too unless it is `""` or `"*"` |
| `WPFObject(cls, text)` | the first child of type `cls`, in object-tree order, whose text matches: `"*"` is any text, `""` empty text, anything else matches with `*` and `?` as wildcards |
| `WPFObject(cls, index)` | an integer second argument is the Spy form of an empty text: `WPFObject(cls, "", index)` |

`cls` is the runtime CLR short type name (`ClrClassName`). `"HwndSource: X"` as `cls` is a *window node*: a top-level
WPF window of the application whose root visual's x:Name is `X` (or, when that root visual has no x:Name, whose short type
name is `X`), with the window title as its text (wildcards allowed) and the index among the window nodes with the same
label. A window whose root type is `SettingsView` and whose x:Name is `SettingsViewWindow` is
`HwndSource: SettingsViewWindow`; the type spelling `HwndSource: SettingsView` still resolves it (the x:Name is
tried first, then the type; the index of the type spelling counts the windows of that root type). Labels are always
generated with the x:Name form. Window nodes are selected from an `App`; popups are window
nodes too (`"HwndSource: PopupRoot"`, text `""`). The only child of a window node is its root visual, so
`app.WPFObject("HwndSource: MainView", "T*").WPFObject("MainView", "T*")` is the root visual. A lone argument is always an
x:Name, never a type; use `("HwndSource: X", "*")` for a window of any title. Without an index the first match wins
without a warning (the call defines that); pass `strict=True` to fail when several children match. When nothing
matches, the error lists the parent's children of that type with their texts and ordinals.

**`Window(cls, caption, index)`** is a Win32 child window, or a top-level window when written from an `App`. `cls` is the
window class; `caption` the raw Win32 caption, mnemonic `&` removed, wildcards allowed, `"*"` by default (`""` is an
empty caption). `index` is 1-based among the sibling windows *of the same class* in child (z) order; the caption is
checked too unless it is `""` or `"*"`, and a mismatch is an error naming the window that was counted. `Window(cls, index)`
is `Window(cls, "", index)`. It follows the Win32 child-window tree and acts through UI Automation, so it works for Win32 dialogs and their
controls; it does not look inside a WPF window's object tree.

**`Process("name")`** and the prefix `Sys.Process("name")` start a label *string*: `from_label` uses the `parent` when it
is that application and otherwise attaches to the process by name (`parent` may then be `None`). Quotes may be single
or double, backslash escapes (`\"`, `\`, `\n`, `\uXXXX`) work, whitespace is free, and a mistake raises
`LabelSyntaxError` with the position of the problem and a caret under it.

**The `Name` property.** `find_child(parent, "Name", label_step, depth)` matches any object within `depth` whose own
label step matches, with the semantics above: `import re
find_child(app, ["ClrClassName", "WPFControlText"], ["HwndSource: MainView", re.compile(r"^Orders.*\Z", re.DOTALL)], 2)`.
It combines with other properties in a list (a clash such as `Name` with `ClrClassName` is an error). Only `WPFObject`
steps are accepted; use `window()` for a `Window` step.

**Navigation.** Bound elements know their neighbours, on the object tree for WPF and among child windows (windows with a
handle) otherwise:

| | |
|---|---|
| `el.parent` | the parent element, or `None` at the top; the parent of a root visual is its window node, and a window node has no parent |
| `el.children()` | the children as bound elements that re-resolve by their label step |
| `el.child_count` | how many children there are (a window node has one) |
| `el.label` | the element's own label step: the x:Name when no sibling shares it, else the type and text (an empty text is written `""`, as a lone argument would be an x:Name), plus the ordinal among same-type siblings only when needed (`WPFObject("ListBoxItem", "Beta", 2)`, `WPFObject("ListBoxItem", 3)`, `Window("Edit", "", 2)`) |
| `el.full_name` | the label chain from the process, `Process("x").WPFObject("HwndSource: …", "…").WPFObject(…)…`; `from_label` parses it back to the same element |

An unreadable text (redacted or a throwing getter) is addressed by the ordinal alone. More than 200 object-tree children
are not listed in one query; address the one you want with a label or `find_child`.

## Migrating FindChild

`find_child`, `find_all_children` and `find` use the same [property names](property-matching.md#property-names)
and values as declarations. Strings match exactly; use a compiled regular
expression for a pattern. Depth counts object-tree levels on WPF windows and the first match wins.

```python
# pseudo-code
import re
from wintestkit.finders import find_child

button = find_child(page, "WPFControlName", re.compile(r"^Fancy.*Id\Z", re.DOTALL), depth=20)
```

| Existing call | WinTestKit |
|---|---|
| `FindChild(props, values, depth, refresh)` | `find_child(parent, props, values, depth, refresh)`; `refresh` has no effect because elements re-resolve on every use. The same applies to `find_all_children` and `find`. |
| `FindChildEx(props, values, depth, refresh, timeout_ms)` | `find_child_ex(parent, props, values, depth, refresh, timeout_ms)` waits for the element, then returns it even if missing. Test it with `exists()`. `find_ex` includes the parent. |

`find_all_children` returns indexed, re-resolving results; reordering may change their identities.
An App search includes its top-level windows. See [property matching](property-matching.md).

## Operations of a migrated test

A migrated suite does a handful of things thousands of times: click, send keys, check a property, wait for one and keep going
after an error. Each has a counterpart; the ones that read like the old call are in `wintestkit.finders`.

### Actions

| Existing call | WinTestKit |
|---|---|
| `Click()` | `el.click()` |
| `Click(x, y)`: a point relative to the element | `el.click(x=x, y=y)` (physical pixels from the top-left) |
| `-1` for an axis: the centre | `-1` means the centre of that axis in every offset: `el.click(x=-1, y=-1)`, `el.click(x=-1, y=4)` |
| `Click(-1, -1, Shift)`: with a modifier key | `el.click(x=-1, y=-1, modifiers="Shift")`; combinations are `"Ctrl+Shift"` |
| `Click(width - 320, 40)`: computed from the size | `el.click(x=el.width - 320, y=40)`; `el.height` and `el.rect` also exist |
| `DblClick(...)` / `ClickR(...)` | `el.double_click(x=, y=, modifiers=)` / `el.right_click(x=, y=, modifiers=)` |
| `ClickItem(name)` on a combo box | `combo.select("name")` (a name, a 0-based index or a regex) |
| `SetText(text)` | `textbox.type(text)`: replaces the text, through the Value pattern when possible |
| `Drag(x, y, dx, dy, Shift)` | `el.drag(x, y, dx, dy, modifiers="Shift")`: from the point by the delta; `-1` is the centre. `drag_to(target)` drags to another element |
| `MouseWheel(n)` | `el.scroll(n)` (`x=`, `y=` to choose the point; positive is up). Check the sign of the migrated calls once against the application |
| `Activate()` | `el.activate()` for the window that holds the element (a window node, a control) and `window.activate()` |
| `Close()` | `el.close()` / `window.close()`; the request is posted and the call returns, so wait for the window to go with `expect(win).not_.to_exist()` |
| `Refresh()` | `el.refresh()`: looks the element up again and returns it. Bound elements never cache, so this is rarely needed |

### Keys

`obj.Keys(text)` is `finders.send_keys(obj, text)` (an element or a window); the desktop form `Sys.Desktop.Keys(text)` is
`keyboard.keys(text)`, which sends to the foreground window of the application under test. Both take the same grammar:
`^` Ctrl, `~` Alt, `!` Shift before a key, `[Name]` for named keys (`[Enter]`, `[Del]`, `[BS]`, `[Tab]`, `[Down]`, `[Win]`, `[F1]`..`[F24]`...),
doubled `^ ! ~ [` for the literal character, `[Hold]` and `[Release]` for modifiers that stay down, and everything else typed as text.

| String | Sends |
|---|---|
| `[Enter]`, `[Tab]`, `[Down]`, `[F5]`, `[F11]`, `[Win]` | that key |
| `[Del]`, `[BS]` | Delete, Backspace |
| `^a`, `^c`, `^e`, `^i`, `^n`, `^o`, `^p`, `^s`, `^t`, `^v` | Ctrl and that letter |
| `^A` | the same as `^a` (Ctrl+A): a capital after a modifier is the same key; add `!` for Shift |
| `![Down]`, `![Right]`, `![F8]` | Shift and that key |
| `~[F4]` | Alt+F4 |
| `^[Del]`, `^[F4]`, `^[Right]`, `^[Left]`, `^[Up]`, `^[Down]` | Ctrl and that key |
| `[Hold]![F5]` | holds Shift, presses F5, releases Shift at the end of the string |
| `[Hold]^[Hold]~[F8]` | holds Ctrl and Alt, presses F8, releases both at the end |
| `5`, `hello` | typed text |
| `hello[Enter]`, `^a[Del]new[Tab]`, `5[Tab]5[Tab]` | text and keys in order |

A modifier prefix applies to the next key only; `[Hold]` keeps modifiers down until `[Release]` or the end of the string, and
they are released even when sending fails. `[Hold]` may stand in front of the prefix (`[Hold]^`) or after it (`^[Hold]`).
`to_keys(text)` converts key-only strings to the `press()` form (`"Ctrl+Alt+F8"`) and a malformed string raises `ValueError`
before anything is sent.

### Checks

`finders.check_property(el, prop, condition, value, timeout=None, soft=False)` takes the property and condition names of
the old checks and runs them as an `expect` assertion, so a failure is a failed step with the property, the condition, the
expected and the actual value. It returns `True` when the check passed; a failure raises `AssertionError`, unless `soft=True`
(or the block is under `soft.continue_on_error()`), when it is recorded and `False` is returned. It waits like `expect` does
(`timeout=0` looks once).

Checks use written property names as described in [property names](property-matching.md#property-names).
For example, use `IsEnabled`, `IsVisible`, `IsChecked`, `Value` and `DataContext.Status`.

| Old condition | WinTestKit `op` |
|---|---|
| `equal`, `cmpEqual` | `"=="`; plain text, numbers and booleans are compared by value (`"True"` equals `True`, `"15"` equals 15) |
| `notEqual`, `cmpNotEqual` | `"!="` |
| `contains`, `cmpContains` | `"contains"`: text in text, or a member of a list (`wItemList` is text: substrings) |
| `lessOrEqual`, `greaterOrEqual`, `cmpLessOrEqual`, `cmpGreaterOrEqual` | `"<="`, `">="`: numbers (also numeric text) numerically, other text alphabetically |

`less`, `greater` and `notContains` also accept the `cmp` prefix. Condition names are case-insensitive.

`expect(el).to_have_property(name, expected, op=...)` takes the new names directly (see
[property conditions](actions-and-assertions.md#property-conditions)); `check_property` is the migration form of it.

```python
# pseudo-code
from wintestkit.finders import check_property

check_property(page.orders, "wItemCount", "greaterOrEqual", 3)
check_property(page.title, "WPFControlText", "contains", "Orders")
check_property(page.total, "DataContext.Total.OleValue", "lessOrEqual", "100", soft=True)
check_property(page.dialog, "Exists", "equal", False)
```

### Waits

`finders.wait_property(el, prop, value, timeout_ms=None, condition="equal") -> bool` is `WaitProperty`: it waits until the
property meets the condition and returns `True`, or `False` when the time passed first (600 000 ms is fine). It never
raises for a timeout and uses the property names above. `wait_property(el, "Exists", False, 5000)` waits for the element to go
away, `"Exists", True` for it to appear, `"Enabled", True`, `"VisibleOnScreen", True`, `"Visible", True` and `"wItemCount", n`
for those states. A missing element is simply not there yet, except for `Exists` and `VisibleOnScreen`, which answer for it.
The step is in the report with `matched` and the last value seen. Prefer `expect` where the suite fails on `False` anyway.

```python
# pseudo-code
from wintestkit.finders import wait_property

if wait_property(page.progress, "Exists", True, 2000):
    wait_property(page.progress, "Exists", False, 600_000)
```

### Errors that do not stop the test

An existing suite that runs "on error: continue" logs an error and goes on. WinTestKit does the same, and fails the test when it ends:

| Existing | WinTestKit |
|---|---|
| a log-error call | `log.error(text, **details)`: recorded, the test continues, then fails with every error listed |
| a passed-check log entry | `log.checkpoint(text)` |
| a check that fails without stopping | `check_property(..., soft=True)` or `expect(el, soft=True)...` |
| the whole run "on error: continue" | `soft.continue_on_error()` for a block, `@pytest.mark.wtk(soft=True)` for a test or module (`pytestmark`) |

The failure message lists the errors, numbered, and the report shows each as an error entry next to the failed steps.
Only assertions are soft: a click or lookup that fails still raises, because what follows would not mean anything.
See [soft errors](actions-and-assertions.md#soft-errors).

## Clipboard, processes, several apps and shutdown

A suite that drives more than one program, compares clipboard text and closes the application with
a key press needs a few more pieces. They are generic: none of them knows what is under test.

### Clipboard

```python
# pseudo-code
from wintestkit import clipboard

clipboard.set_text("Order 42")          # Unicode, stored exactly as given
assert clipboard.get_text() == "Order 42"
clipboard.clear()                       # the next get_text() raises ClipboardError
```

Each call is a report step (`clipboard.get_text`, `clipboard.set_text`, `clipboard.clear`) with the text
(shortened to 200 characters) and its length, so a comparison that fails shows what was on the
clipboard. `secret=True` keeps the text out of the report. Another process may hold the clipboard for a
moment (a clipboard manager, remote desktop); opening it is retried for `timeout` seconds (default 2) and then
fails with `ClipboardError` naming the holder when Windows says who it is. Reading when the clipboard
holds an image, files or nothing raises `ClipboardError("The clipboard holds no text...")` instead of
returning an empty string, so a missing copy is not mistaken for an empty value. Line breaks come back as
the application put them (usually `\r\n`).

### Several applications in one test

A test can launch or attach to any number of `App` objects. Each one has its own processes, its own pages and
its own inspector session (one per process), and finders, `from_label` and actions work on each:

```python
# pseudo-code
def test_export_opens_in_the_other_tool(app, apps):
    tool = apps.launch(TOOL_EXE, args=["--profile", "b"])       # a second WPF app
    viewer = apps.launch(NOTEPAD_EXE)                           # any app with a window
    print_dialog = apps.attach("explorer.exe")                  # a dialog owned by the shell
    MainPage(app).export.click()
    ToolPage(tool).import_button.click()
    expect(print_dialog.window("#32770", "Print*")).to_exist()
```

- The `apps` fixture (or `with Apps() as apps:`) closes what it launched and releases what it attached when the
  test ends. It reports each start as an `app.start` / `app.attach` step.
- A bare executable name is searched in the current directory and on PATH using PATHEXT. If a launcher exits, a single new window owned by a newly started process is followed. Pass `process=` when several processes could match.
- The same exe may be launched again with other `args`: launches through `Apps` (and `App.launch(...,
  owned_only=True)`) follow only the process they started, and instances launched by one test never see each
  other's processes. Without `owned_only`, a launcher that hands over to another process is followed by exe name.
- `from_label(None, 'Process("Tool.exe").WPFObject(...)')` and `finders.process("Tool.exe")` find a running app
  by name. A UIA-only target (the shell's Print dialog, Notepad, a WinForms tool) is driven through UI Automation;
  the inspector attaches only to WPF windows.
- `wintestkit.keyboard` sends keys when the foreground window belongs to *any* application the test launched,
  attached or bound a page to.
- Do not call `close()` on an `App` attached to `explorer.exe`: it would close every shell window. Close the dialog
  instead (`dialog.close()`), or just let the group release it.

### Launch variants

| Existing suite | WinTestKit |
|---|---|
| The same exe with different argument sets | `App.launch(path, args=[...])` once per set (see above); `[tool.wintestkit.app] args` for the main app |
| A launch with administrator rights | `App.launch(path, elevated=True)`, or `elevated: true` under `app:` in the configuration |

`elevated=True` uses the shell's `runas` verb and returns an `App` bound to the new process:

- If the **test runner is already elevated**, nothing is prompted: the child simply inherits the rights, `env` applies and the
  window is awaited as usual.
- Otherwise Windows shows the consent prompt on the **secure desktop**, which no test can click. Someone has to approve it, or the
  runner has to be started from an elevated terminal. A declined prompt raises `AppError` that says so. `env` cannot be passed to
  such a launch (the shell starts the process with the user's own environment).
- A **non-elevated runner cannot drive an elevated application**: Windows (UIPI) blocks input, window messages and UI
  Automation from a lower integrity level. WinTestKit detects it: finding windows, `main_window()`, `close()` and `kill()` of
  such an app raise `ElevationError`, whose message names the process and says to start the runner elevated, instead of timeouts
  and "not found" errors. The returned `App` is then only good for `is_running()`, `wait_for_exit()` and similar process queries.

### WebView2 content

A suite that drives web pages embedded in the application through the browser's debugging port
needs three things: the port opened, a page found by its address, and the elements in it. All are
generic and described in [WebView2 content](webview2-content.md); install `wintestkit[web]`.

| Existing suite | WinTestKit |
|---|---|
| The application started with WebView2 browser arguments that enable a debugging port | `App.launch(path, webview_debug_port=9223)`, or `webview_debug_port = 9223` under `[tool.wintestkit.app]`; it merges into `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` and keeps what is there. An application that passes the switch itself needs only `port=9223` in `web_page` |
| `Page("<url>")` (wildcards) | `app.web_page("<url>")`, or the spelling `app.Page("<url>")` after `Sys.Process("x.exe")` |
| A browser-level `Page("*")` with any URL | `app.web_page("*")` (the default): the first page |
| Enumerating pages (find-all of objects whose type is `Page`) | `app.web_pages()`: a list of the same wrappers; filter by URL or loop over it |
| `.FindElement("#id")` | `.find_element("#id")` (or `.FindElement`): waits, fails when nothing or several match; `first=True` / `nth=i` choose |
| `page.QuerySelector(css)` | `page.query_selector(css)` (or `.QuerySelector`): the first match or `None`, no wait unless `timeout=` |
| `.ShadowRoot(0).FindElement("[type='primary']").ShadowRoot(0)...` | The same chain with `.shadow_root(0).find_element(...)` (or the capitalised spellings); a plain selector reaches into open shadow roots as well |
| `SetText(text)`, `Click()` | `set_text(text)` (clears, then types), `click()` |

The capitalised spellings (`Page`, `FindElement`, `FindElements`, `QuerySelector`, `ShadowRoot`,
`Click`, `SetText`) are aliases of the snake_case methods, in the same way as `app.WPFObject(...)`,
so a ported chain reads as it did. Enumerating pages is `app.web_pages()` rather than a
find-all of `ObjectType == "Page"` on purpose: `finders.find_all_children` returns desktop
elements, and giving it a second return type for one property value would hide the difference
from type checkers and readers.

```python
# pseudo-code
def test_port(app):
    for page in app.web_pages():
        if "orders" in page.url:
            page.find_element("#orderForm").shadow_root(0).find_element("[type='primary']").click()
```

### Processes: `Sys.Process` and `Sys.WaitProcess`

| Existing suite | WinTestKit |
|---|---|
| `Sys.Process("x.exe")` / `Sys.Process(name_variable)` | `finders.process("x.exe")` or `finders.Sys.Process(...)`: the `App`; raises `AppNotRunningError` when no such process runs |
| `Sys.WaitProcess("x.exe", ms)` | `finders.wait_process("x.exe", ms)`: the `App`, or `None` after `ms`; `0` checks once; a report step with the outcome |
| `Sys.Process("x.exe").WPFObject(...)` | `finders.process("x.exe").wpf_object(...)`, or `from_label(None, 'Process("x.exe").WPFObject(...)')` |
| A forced stop of a helper (`taskkill /f`) | `finders.process("helper.exe").kill()`: every process of that exe and its children |

`"notepad"` and `"notepad.exe"` name the same process, in any case. `finders.Sys` exists so that ported code can keep its
`Sys.Process(...)` / `Sys.WaitProcess(...)` spelling (both capitalisations work); it adds nothing else. A process that is running
is not yet a process with a window: look for the window with a finder or `app.main_window(timeout)`.

### Closing an application

| Existing suite | WinTestKit |
|---|---|
| Alt+F4 on the main window | `app.request_close("alt_f4")` (activates the window and presses the keys; refuses if it cannot be brought forward) |
| `Close()` on the main window | `app.request_close()` (`WM_CLOSE`, no focus needed) |
| Wait up to 3 s for a "save changes" dialog, answer "No", wait up to 30 s for the exit | `app.close_gracefully(on_prompt=answer_no, prompt_timeout=3, exit_timeout=30)` |
| `taskkill` when it does not close | `close_gracefully(..., kill=True)`, or `app.kill()` |

`close_gracefully` returns `"exited"`, `"killed"` or `"running"` (nothing was forced), and is one `app.close` step:

```python
# pseudo-code
def answer_no(app):
    dialog = app.window("#32770", "Save*")
    dialog.window("Button", "&No").click()

assert main.close_gracefully(on_prompt=answer_no, prompt_timeout=3, exit_timeout=30) == "exited"
```

`on_prompt` is called once, when a window that was not open before the request appears (within `prompt_timeout`); it answers
it with the usual finders and clicks. `App.close()` (also what the `app` fixture does at the end of a test for an app it launched)
asks every window to close and kills a launched app that stays after `close_timeout`. An `App` attached to the Windows shell
(`explorer.exe`) is refused by `close()` and `close_gracefully()` with an error, because the shell owns the desktop, the taskbar
and every File Explorer window; pass `force=True` to close them all anyway. Leaving a `with` block does not close a shell.

A **stop-test event handler** ("close the app only when a flag is set or a watermark is not visible") is a fixture with a
teardown, which runs whatever the outcome of the test:

```python
# pseudo-code
@pytest.fixture
def keep_open(request):
    request.node.keep_open = False
    return lambda: setattr(request.node, "keep_open", True)

@pytest.fixture(autouse=True)
def close_when_done(request, app, main_page):
    yield
    if request.node.keep_open:
        return
    watermark_visible = main_page.watermark.exists(timeout=0)
    if not watermark_visible:
        app.close_gracefully(on_prompt=answer_no, kill=True)
```

Fixtures that take `app` are torn down before it, so the application is still there when the teardown runs (list `app` as a
parameter, as above). Nothing else is needed for the fixture to be the one that closes it: when `app` finishes it finds nothing left to
close.

### Idle sessions

The inspector agent drops a session that receives no request for five minutes. A test may legitimately idle that long (a long
`time.sleep`, a wait that only uses UI Automation). WinTestKit attaches again on the next managed lookup, automatically and
only for that case (an idle drop is recognised by the time since the last request); a process that exited, a detach and a
connection that failed while busy keep raising "explicitly attach again" (and `inspector.attach: manual` never attaches on its own).
It chose this over a keepalive thread because the agent has no ping: a keepalive would have to issue real inspector requests (work on
the target's UI thread) for the whole life of every session, to avoid a re-attach that costs a moment and only happens
after a real idle period. Bound elements re-resolve on every use, so tests are not affected; only an object a test kept from before
the drop (a raw `get` handle) must be read again.

### Delays, data-driven loops and project variables

| Existing suite | WinTestKit |
|---|---|
| `Delay(ms)` | `time.sleep(ms / 1000)`. Prefer a wait on the thing you wait for (`expect`, `wait_for`, `finders.wait_property`), which ends as soon as it is true |
| A data dictionary with a loop over its rows | `@pytest.mark.parametrize(...)`, one test per row (with `ids=` for readable names); keep large tables in a CSV/JSON file read once into the list |
| Project variables (a Boolean such as "close the app at the end") | `[tool.wintestkit]` / `wintestkit.yaml` for what WinTestKit reads, otherwise an environment variable read by a fixture (`os.environ.get("CLOSE_APP", "1") == "1"`) or a custom pytest option (`addoption` in `conftest.py`) |

## NameMapping importer

Run `wtk import-namemapping NameMapping.xml pages/imported.py`. The command reads the export
and generates an editable skeleton: a `Page` class per top-level window, with the window's `Window(...)`
and an `Element` for every mapped object below it, preserving the mapped parent relationships with
`within=`. It prints how many `# TODO` comments the output holds and writes warnings to stderr.
It does not yet convert OR groups; add `any_of` manually. It does not migrate actions or tests. Existing output is preserved; pass `--force` to replace it.

The export is an XML file whose root is `Root`. The importer reads these parts and ignores `Storages`:

- **Mapped objects** are the `Child` elements below `Nodes/Children`, nested through
  `Children/Child`. Each holds one `Properties` element of `Property Name` / `Value Value` pairs
  (the identifying value is the `Value` attribute); `Image` and `TypeInfo` are ignored. All
  properties of a node are combined with AND. `ExtendedFind="True"` searches all descendants
  (no `depth`); without it the node is a direct child (`depth=1`).
- **Values** follow `Type`: absent is a string, `0` an integer and `6` a boolean (`True`, in any case).
  `*` and `?` in a string are wildcards (compiled whole-value patterns); an empty string tests for empty text.
- **The top.** `Sys` is the system node and each `ProcessName` node below it a process; neither becomes
  an element. The process nodes name the applications (the generated module says which; with several
  processes each `Window` gets `process=`). The children of a process node are its top-level windows:
  `WndCaption` is the window's `Name`, `WndClass` its `ClassName`, `WinFormsControlName` its
  `AutomationId`, and `RootVisual.ClrClassName`, `RootVisual.ClrFullClassName` and `RootVisual.Name` describe
  the WPF root visual (the class-name keys below, and the automation id). Everything under a window is an element.
- **Aliases** are the `Child` elements nested directly in `LogicalNodes Name="Aliases"`; `Owner` is the
  `Key` of a mapped node. Tests use the alias names, so the generated attributes and page classes are named by
  alias, falling back to the mapped name for a node without one. An alias may point at a descendant of
  its alias parent's node: aliases skip mapped levels, so the skipped nodes are declared under their mapped
  names and `within=` follows the mapped tree. A node with several aliases is named by the first. An alias
  whose `Owner` matches no node is skipped with a warning.
- **Unknown** elements and attributes, malformed values and duplicate keys give warnings, not failures.

`WndCaption`, `WndClass`, and `ControlId` search native windows, including top-level
windows and child HWNDs. Do not combine them with managed properties such as `ClrClassName`;
find the window first, then search inside it with a separate call.

A type or name property (`ClrClassName`, `ClrFullClassName`, `RootVisual.*`, `WPFControlName`, `WndClass`, `WndCaption` and
their kin) that holds a value of a non-string type, such as the integer `0` that real exports store for the root visual of a
popup window, can never equal a type or a name. The importer emits a `# TODO` with the raw value instead of a locator property
that never matches; decide by hand what identifies that window.

`Id` and `Index` are source-tool identifiers; the importer emits TODOs so you can check in the Spy whether the control has members of those names.
`ObjectIdentifier` and `ObjectGroupIndex` have no WinTestKit equivalent and are emitted as `# TODO`
comments with their values; `FrameworkId`, `ClassName` and `LocalizedControlType` become UIA properties.

The importer writes the new property-name and value form. It converts wildcard values to compiled
whole-value regular expressions and number-like strings to `AsText` where needed. Review every
generated locator. `--managed-class-names` selects managed class names and the object tree.

Input is limited to 10 MiB. DTD/entity declarations and malformed XML are rejected. This parser
does not execute XML or resolve external entities. It reads properties only from each mapped
object's own `Properties`, avoiding ancestor/descendant property duplication. Files in other
shapes (for example `Item` or `MappedObject` elements) are not recognised.

## A migrated test

A test routine that signs in and checks the welcome text becomes a page and a test function:

```python
# pseudo-code
def test_invalid_login(main: MainPage) -> None:
    main.sign_in_as("admin", "wrong")
    expect(main.status).to_have_text("Invalid credentials")
```

A data-driven loop over a table becomes a parametrized test:

```python
# pseudo-code
@pytest.mark.parametrize(
    ("username", "password", "message"),
    [
        ("admin", "secret", "Welcome, admin"),
        ("admin", "nope", "Invalid credentials"),
        ("guest", "secret", "Invalid credentials"),
        ("", "", "Invalid credentials"),
    ],
)
def test_sign_in(username, password, message):
    pass
```

## Suggested order

1. Inventory windows and reusable boxes. Set `backend: auto` in shared `wintestkit.yaml`, put
   machine-specific paths in `wintestkit.local.yaml`, and run `wtk doctor`.
2. Import a starter with `wtk import-namemapping NameMapping.xml pages/imported.py --managed-class-names`.
   Inspect each window in Spy and split the skeleton into a `Page` per window and a component per
   movable box. Each component owns its `root`; mount it on multiple pages, using per-mount `root=`
   or `window=` overrides when necessary.
3. Open each relevant application state and run `wtk check pages/<window>.py`. Fix red results
   before migrating that page's tests. Relocation diagnostics search all windows and suggest moves;
   they never self-heal or change locators.
4. Rewrite repeated scripts as page/component intent methods and cross-window flows. Tests call
   those methods and use element paths only in `expect` assertions. Replace checkpoints with `expect`.
5. Repeat page by page. Compare with `backend: uia` where useful, but managed keys require
   `backend: auto` for WPF and cannot be compared directly under UIA. Run the suite and migrate CI
   to `wtk run` ([CI](ci.md)). Security software must allow the authorized agent attachment.
