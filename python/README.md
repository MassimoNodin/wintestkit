# WinTestKit

**UI tests for Windows desktop applications, written in Python and pytest.** WinTestKit tests
WPF applications from the inside: an agent reads the app's WPF object tree, so your tests reach
controls that Microsoft UI Automation can't see, such as custom-drawn controls and grid cells
without automation peers. Other windows, such as Win32 dialogs and message boxes, use UI
Automation. Each control is described once in a page class, and the application under test needs
no changes.

This is a pre-release: APIs can change between versions.

![VS Code with the WinTestKit Spy: a custom-drawn control picked in the app and its .NET Stage property](https://raw.githubusercontent.com/MassimoNodin/wintestkit/master/docs/images/vscode-spy.png)

## What you get

- **A pytest plugin.** The `app` fixture launches your application (or attaches to it) and closes
  it after each test. Actions wait until a control is ready, and `expect(...)` checks text,
  values, rows of a grid and any .NET property.
- **Page classes.** Describe windows and controls once, by AutomationId, name, class, .NET type
  (`ClrFullClassName`) or a property path such as `DataContext.Status`.
- **A report that explains failures.** The HTML report leads with what broke and the failing line
  of your test, lists the closest matches for an element it couldn't find, and keeps a
  screenshot and the UI trees from the moment of failure.
- **The whole application.** File Open dialogs, message boxes, apps made of several programs,
  WinForms controls and web pages hosted in WebView2 can all be used in the same test.
- **The `wtk` command line.** `init` creates a project, `doctor` checks the machine, `spy` picks
  controls, `check` and `highlight` verify locators against the running app, and `run` runs the
  suite with a report and JUnit XML.
- **A VS Code extension** (optional) with the Spy, CodeLens checks and the Testing view: search
  for **WinTestKit** in the Extensions view and choose the pre-release version.

## Install

You need Windows 10 or 11, Python 3.12 or later, and an interactive, unlocked desktop while tests
run.

```powershell
python -m pip install --pre "wintestkit[inspector]" pytest
wtk --version
```

The `inspector` extra installs the agent that reads WPF and WinForms applications. It must be the
same version as `wintestkit`, so pin both in your requirements, for example
`"wintestkit[inspector]==<version>"`. Add the `web` extra, `"wintestkit[inspector,web]"`, to test
web pages hosted in WebView2, and the `mcp` extra to let coding agents use WinTestKit through
`wtk mcp --stdio`.

## Start a project

```powershell
wtk init orders-tests --app "C:/Program Files/Contoso/Orders.exe"
cd orders-tests
wtk doctor
wtk run
```

`wtk init` creates a starter page that finds the app's main window by its process name, a smoke
test and the project settings, and leaves existing files in place. `wtk doctor` checks the
desktop, the elevation level and the agent before you run anything.

## A page and a test

```python
from wintestkit import Button, Element, Page, Text, TextBox, Window, expect


class OrdersPage(Page):
    window = Window("Name", "Contoso Orders")

    customer = TextBox("AutomationId", "CustomerBox")
    save = Button("AutomationId", "SaveButton")
    message = Text("AutomationId", "StatusText")
    # Custom-drawn, with no UI Automation peer: found through the WPF object tree.
    progress = Element("ClrFullClassName", "Contoso.Orders.Controls.OrderProgress")


def test_saving_an_order(app):
    page = OrdersPage(app)
    page.customer.type("Contoso Pharmacy")
    page.save.click()
    expect(page.message).to_have_text("Order 1042 saved")
    expect(page.progress).to_have_property("Stage", "Packing")
```

When a test fails, the report says what was looked for and what was there instead:

![The WinTestKit HTML report for a failed test, with the closest matching buttons](https://raw.githubusercontent.com/MassimoNodin/wintestkit/master/docs/images/report-failure.png)

## Documentation

- [Getting started](https://github.com/MassimoNodin/wintestkit#readme): installation and a first
  test suite, step by step.
- [Features](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/README.md): one page per
  feature, with its advantages and how to use it.
- [User guide](https://github.com/MassimoNodin/wintestkit/blob/master/docs/guide/index.md):
  pages, locators, actions, reports and common tasks.
- [Migrating an existing suite](https://github.com/MassimoNodin/wintestkit/blob/master/docs/guide/migrating-existing-suites.md)
  from a record-and-replay tool.
- [Changelog](https://github.com/MassimoNodin/wintestkit/blob/master/vscode/CHANGELOG.md).
