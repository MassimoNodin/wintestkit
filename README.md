<img src="assets/icon.svg" width="64" height="64" alt="">

# WinTestKit

**UI tests for Windows desktop applications, written in Python.** WinTestKit tests WPF
applications from the inside: an agent reads the app's WPF object tree, so your tests reach
controls that Microsoft UI Automation can't see, such as custom-drawn controls and grid cells
without automation peers. Other windows, such as Win32 dialogs and message boxes, use UI
Automation. Tests are plain pytest, each control is described once in a page class, and the
application under test needs no changes.

> **Pre-release (0.4):** WinTestKit is in active development, and APIs can change between
> versions. See the [changelog](vscode/CHANGELOG.md).

![VS Code with the WinTestKit Spy: a custom-drawn control picked in the app, its .NET Stage property, and a page class whose elements were all checked against the running app](docs/images/vscode-spy.png)

*Ctrl+Click a control in your app, and the Spy shows where it sits in the WPF object tree, its
.NET properties and a live picture. Here it picked `OrderProgress`, a custom-drawn control with
no UI Automation peer, and read its `Stage`. Above it, every element of the page class was looked
up in the running app, and the one locator that finds nothing is marked.*

[Features](#features) · [See it working](#see-it-working) · [How it works](#how-it-works) ·
[Get started](#get-started) · [User guide](docs/guide/index.md)

## Features

Each feature has its own page with its advantages, step-by-step instructions and limits.

### Look at your application

- **[Spy](docs/features/spy.md)**: hold **Ctrl** and click a control to see its place in the app, its
  properties and a locator that was tried. Add it to a page with one button.
- **[Page boxes and parent boxes](docs/features/boxes.md)**: draw a box on the app around every control
  your pages define, with its name when you point at it. Or show everything the selected control
  sits in.
- **[Inside WPF and WinForms](docs/features/inside-your-app.md)**: find custom-drawn controls and grid
  cells that UI Automation can't see, by .NET type or a property such as `DataContext.Status`, and
  check values that never appear on the screen.

![The sample app with a red box around every control its open pages define](docs/images/page-boxes.png)

*Page boxes: every box is an element of the pages that are open now. **Cancel** has none, so no page
defines it yet.*

### Write tests

- **[Page classes](docs/features/page-classes.md)**: describe each window and control once. When the app
  changes, you change one line.
- **[Actions and checks](docs/features/actions-and-checks.md)**: `click()`, `type()`, `select()` and
  `expect(...)` wait until the app is ready, so tests need no sleeps. Grids, trees, menus and dialogs
  included.
- **[Checks in the editor](docs/features/editor-checks.md)**: check or highlight an element from the line
  it is written on, and hover over its name to see its picture.
- **[Page Tree and flows](docs/features/page-tree-and-flows.md)**: see all pages, which of them are open
  now, and run a flow to bring the app to the page you need.
- **[Web pages in your app](docs/features/web-pages.md)**: use WebView2 content in the same test as the
  windows around it.

### Run them

- **[Set up a project](docs/features/setup.md)**: a checklist goes from an empty folder to a running app,
  and keeps an eye on it afterwards.
- **[Testing view and debugging](docs/features/testing-view.md)**: run tests in VS Code, read failures
  beside the line that failed, and stop at breakpoints.
- **[Command line and CI](docs/features/command-line-and-ci.md)**: do the same with `wtk` in a terminal or
  on a build server, with JUnit XML and clear exit codes.
- **[Project settings](docs/features/project-settings.md)**: one page for every setting, showing what comes
  from Git and what is only yours.

### Find out what went wrong

- **[Failure report](docs/features/failure-report.md)**: what broke, the line of your test, the closest
  matches, a picture and the full tree of controls at that moment.
- **[Test replay](docs/features/test-replay.md)**: watch the run again, with each click and key press marked
  on the control it used.

![A test replay paused just before a step types into the quantity box, with the box outlined](docs/images/test-replay.png)

*Test replay: the outline shows the control that the selected step is about to use.*

### Look after a suite

- **[Keep a suite healthy](docs/features/suite-upkeep.md)**: find controls that moved to another window,
  definitions nobody uses, duplicates, and every test a change will touch.
- **[Coding agents](docs/features/coding-agents.md)**: give an agent access to your pages, and to the
  running app if you allow it, so it reuses what your suite has.
- **[Move an existing suite](docs/features/moving-a-suite.md)**: bring name mappings, `WPFObject(...)`
  labels, `FindChild` and key strings along from a record-and-replay tool.

## See it working

A page class describes the controls a test needs. This one is for the sample order-entry app in
the screenshots:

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

The `app` fixture comes from WinTestKit's pytest plugin. It launches the application (or attaches
to a running copy) and closes it after the test if it started it.

**Highlight** (from the Spy, CodeLens or `wtk highlight`) outlines an element in the running app,
so you can confirm a locator before a test uses it:

<img src="docs/images/app-highlight.png" width="720" alt="The sample app with WinTestKit's red highlight around its custom-drawn order progress control">

When a test fails, the report explains it. This test looks for a **Discard** button that the app
doesn't have. The report opens on the failing step with the closest button, and its **Candidates** tab
compares each nearby button with what the test looked for:

![The WinTestKit HTML report for a failed test: the steps with the failing one selected, what broke, the failing line, the locator, and the closest matching button](docs/images/report-failure.png)

## How it works

```mermaid
flowchart LR
    subgraph project["Your test project"]
        tests["tests/*.py<br/>pytest tests"]
        pages["pages/*.py<br/>page classes"]
    end
    subgraph wtk["WinTestKit"]
        engine["Locators, waits,<br/>actions, expect"]
        output["HTML report, JUnit XML,<br/>screenshots, UI trees"]
        editor["VS Code extension<br/>Spy, CodeLens, Testing view"]
    end
    subgraph app["Your application, unchanged"]
        wpf["WPF and WinForms objects<br/>through an injected agent"]
        uia["Other windows and dialogs<br/>through UI Automation"]
        web["WebView2 pages<br/>through Playwright, optional"]
    end
    tests --> pages --> engine
    engine --> wpf
    engine --> uia
    engine --> web
    engine --> output
    editor --- engine
```

WinTestKit is a Python package with a pytest plugin and the `wtk` command line. The VS Code
extension is an optional front end for the same package. With the default `backend: auto`, WPF
windows are searched through the agent; `backend: uia` uses UI Automation only.

**It suits** teams testing in-house WPF line-of-business, laboratory or instrument software;
testers replacing a recorded suite with code they can review; and developers adding UI tests to
CI.

**Know the limits:** it runs on Windows 10 and 11 and needs an interactive, unlocked desktop while
tests run, so it can't run headless. The agent supports WPF and WinForms on .NET Framework 4.8,
.NET 8 and .NET 10, x86 and x64; see [compatibility](docs/guide/managed-inspection.md#compatibility).

## Get started

For agent-assisted test development and the optional MCP extra, see [working with coding agents](docs/guide/coding-agents.md).

This walkthrough takes you from installation to a basic test suite against **your own
application**. No example applications or application binaries are bundled. The
[Calculator example](examples/calculator-tests) demonstrates page models, reusable navigation
flows, fixtures and parametrized tests against Windows Calculator.

### 1. Prepare your machine

You need:

- Windows 10 or 11 with an interactive, unlocked desktop while inspecting or running UI tests.
- Python 3.12 or later.
- Your application's executable and any data or accounts needed for testing.
- VS Code with its Python extension if you want the visual Spy and Test Explorer.
- The application and WinTestKit running at the same elevation level. If the app runs as
  administrator, your terminal and VS Code must run as administrator too.

The commands below use PowerShell. Keep the test desktop available: locking the session can
prevent UI Automation, screenshots and mouse input from working.

### 2. Install the Python package

Create a folder and virtual environment for your tests:

```powershell
mkdir orders-tests
cd orders-tests
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install the prerelease packages from PyPI with pytest:

```powershell
.\.venv\Scripts\python.exe -m pip install --pre "wintestkit[inspector]" pytest
wtk --version
```

`wintestkit` and `wintestkit-inspector` must have the same exact version. Pin both in
requirements or a lock file, for example `"wintestkit[inspector]==<version>"`.
On machines where another test tool bundles Python, `python` on PATH may point to that
interpreter. Check `py -0p` and use the virtual environment's Python explicitly.

To work directly from a checkout instead, install the Python package in editable mode in
that same virtual environment:

```powershell
python -m pip install -e "C:\src\wintestkit\python" pytest
```

This installs no inspector, and tests of WPF applications stop without it. For that, also run
`scripts/build_inspector.ps1` (see [development](docs/development.md)) and install the
`inspector-payload` folder the same way.

If PowerShell blocks activation, you can use `.\.venv\Scripts\python.exe` and
`.\.venv\Scripts\wtk.exe` directly instead of activating the environment.

#### Install the VS Code extension (optional)

1. In VS Code, open **Extensions**, search for **WinTestKit** and choose **Install**, then
   **Switch to Pre-Release Version** to use the pre-release channel. To test a
   local build instead, choose **Install from VSIX...** and select the `.vsix` file.
2. Open your `orders-tests` folder.
3. Run **Python: Select Interpreter** and select `.venv\Scripts\python.exe`.
4. Make sure the Python package is installed in that interpreter, not just globally.
5. After updating the Python package, run **WinTestKit: Restart Server**.

The extension is a UI for the Python backend; installing the VSIX alone does not install
pytest or prepare your test environment.

### 3. Initialize a test project

From your test folder, point WinTestKit at the application you want to test:

```powershell
wtk init --app "C:/Program Files/Contoso/Orders.exe"
```

This creates a starter page, a smoke test and project settings without overwriting existing
files. In VS Code the guided setup in the WinTestKit sidebar does this for you.

Your project will look like this:

```text
orders-tests/
  .venv/
  pyproject.toml
  wintestkit.yaml
  wintestkit.local.yaml
  .gitignore
  pages/
    __init__.py
    main.py
  flows/
    __init__.py
    main.py
  tests/
    __init__.py
    test_smoke.py
  .claude/skills/       # teaches AI coding tools to write WinTestKit tests; delete it if you use none
```

Shared settings go in `wintestkit.yaml`:

```yaml
# Launch or attach for each test.
launch: per-test
# Default wait timeout in seconds.
timeout: 10
# Choose the backend automatically.
backend: auto
```

Machine-specific settings go in Git-ignored `wintestkit.local.yaml`:

```yaml
app:
  path: C:/Program Files/Contoso/Orders.exe
```

In VS Code, the gear in the title of the WinTestKit sidebar opens both files as one
[Project settings](docs/features/project-settings.md) page. `pyproject.toml` retains pytest configuration, and legacy
`[tool.wintestkit]` settings remain supported. Use your real executable path; relative paths
resolve from the project directory.
`per-test` starts a fresh app for every test and closes it afterwards, but it never closes or
kills a copy that was already running: it attaches to that copy instead (set `app.close_existing: true`
to close it gracefully first). Use `attach` to always use an application that is already running.
See [configuration and launch modes](docs/guide/running-tests.md).

Check the environment before continuing:

```powershell
wtk doctor
```

Review any failures before running tests. The [troubleshooting guide](docs/guide/troubleshooting.md)
covers desktop access, elevation, interpreter selection and locator problems.

### 4. Inspect your application's controls

Launch your application manually, or run **WinTestKit: Launch App** in VS Code.

In the **Spy** view, browse the object tree or use the picker to select a control in your
application. Inspect its properties and suggested locator, then insert or copy that locator
into your page class. Choose **Highlight** to outline the selected object in your application.
See [Spy](docs/features/spy.md) for the steps.

You can also inspect from the terminal:

```powershell
wtk spy
```

Hold **Ctrl** and click a control to pick it; press **Esc** to exit. `wtk inspect` prints the
configured application's UI Automation tree. The CLI Spy does not launch your app for you.

Choose the most stable property the control exposes, in this order:

1. `AutomationId`: stable and language-independent.
2. `ControlType` with `Name`: the visible label. It changes with the UI language and wording.
3. `ClassName`: the short WPF type (`TextBox`, `ComboBox`). Useful for unlabeled inputs.
4. Property names such as `ClrFullClassName` and `DataContext.Status`, or supported UIA properties.
5. `within=`: scope the search to a uniquely identifiable container.
6. `index=`: the n-th of several matches. Use it last, because it breaks when controls are reordered.

Locators are strict: if several controls match, WinTestKit fails immediately with
`AmbiguousElementError` instead of picking one, so narrow the locator. If nothing matches, the
error lists the closest candidates and how each differs.

### 5. Describe a page

Replace the generated `pages/main.py` with a model of your actual window and controls.
For an application with a login form, it might look like this:

```python
from wintestkit import Element, Page, Window


class MainPage(Page):
    window = Window("Name", "Contoso Orders")

    username = Element("AutomationId", "UsernameTextBox")
    password = Element("AutomationId", "PasswordTextBox")
    sign_in = Element(["ControlType", "Name"], ["Button", "Sign in"])
    status = Element("AutomationId", "StatusText")
```

**These names and IDs are illustrative.** Replace the title and locators with values from
Spy for your own application. Do not assume it exposes these AutomationIds.

#### Match other UI Automation properties

Pass one property name and value, or matching lists of names and values. All must match. Strings are exact; compiled regular expressions use `re.search`.

```python
import re
from wintestkit import Button, Element, Page, Window


class MainPage(Page):
    window = Window(["FrameworkId", "Name"], ["WPF", "Contoso Orders"])

    save = Button(["HelpText", "IsEnabled"], ["Save", True])
    address = Element("ItemStatus", re.compile(r"\.AddressBox$"))
```

A typed element such as `Button` does not add a `ControlType` filter to its locator. It finds the
control exactly as `Element` would, then checks that the match fits the type. Add
`ControlType` yourself when you want to filter on it.

`ClassName` is the short peer class name (`TextBox`), not the full .NET type. On the
default WPF backend, match the full CLR type directly, including its namespace:

```python
Element("ClrFullClassName", "Company.Controls.AddressBox")
```

See [property matching](docs/guide/property-matching.md) for managed paths, aliases and
Property-name find helpers. Managed keys require a WPF window and `backend: auto`.
Confirm values with `wtk inspect --at 400,300 --json` or Spy before matching.

With the application open, verify the locators:

```powershell
wtk highlight pages/main.py::MainPage.sign_in
wtk check pages/main.py
```

`wtk check` looks up every element of the page and marks each one it can't find with ✗. It ends
with a summary such as `25 found, 4 broken/moved` and exits with code 1 if any element is missing.

In VS Code, use the **Highlight** and **Check** CodeLens actions above your page elements.
**Highlight**, `wtk highlight` and `Element.highlight()` bring the owning window forward before
drawing the outline. If Windows denies that, the outline is still drawn.
See [pages and elements](docs/guide/pages-and-elements.md),
[locator strategies](docs/guide/locators-for-wpf.md) for nested controls, lists and dialogs, and
[property matching](docs/guide/property-matching.md) for property names and aliases.

### 6. Create a basic test suite

Keep the generated smoke test, updating its page or expectations if needed. Add
`tests/test_login.py` for a first interaction test:

```python
from wintestkit import expect

from pages.main import MainPage


def test_valid_login(app):
    main = MainPage(app)
    main.username.type("test-user")
    main.password.type("test-password")
    main.sign_in.click()
    expect(main.status).to_have_text("Welcome, test-user")
```

The `app` fixture comes from WinTestKit's pytest plugin. It launches or attaches to the app
using your project settings. Actions and assertions wait automatically; avoid fixed sleeps.
Use a dedicated test account and do not commit real credentials.

Add more `test_*.py` files under `tests/` and share reusable window/control definitions under
`pages/`. Tests should start from a known state: reset any state kept outside the app
(a database, files) through a fixture, because each test already gets a fresh process. See the
[Calculator tests](examples/calculator-tests) for fixture and parametrization patterns;
adapt their app-specific locators when targeting your own application.

### 7. Run tests and read the results

From the test project folder:

```powershell
wtk run
wtk run tests/test_login.py
wtk run --junit junit.xml
wtk report --open
```

Run one of the `wtk run` commands for the scope you want. Runs write an HTML report to
`wtk-report/index.html`. Failures include diagnostics and, when capture is possible,
screenshots and a UI tree dump. `--junit` also writes results for CI tools.

In VS Code, use the **Testing** view to run or debug tests and **WinTestKit: Open Last Report**
to open the latest report. If tests appear twice, disable the Python extension's pytest
discovery for this workspace or accept WinTestKit's prompt to do so.

## Next steps

- [Features](docs/features/README.md): one page per feature, with its advantages and how to use it.
- [User guide](docs/guide/index.md): actions, assertions, timeouts and advanced configuration,
  with a list of common tasks.
- [VS Code guide](docs/guide/vscode.md): Spy, CodeLens, settings and test debugging.
- [Migrating an existing suite](docs/guide/migrating-existing-suites.md): concept mapping and
  the NameMapping importer.
- [Command line](docs/guide/command-line.md): `wtk inspect`, `wtk spy`, `wtk highlight` and
  `wtk check` in detail.
- [CI guide](docs/guide/ci.md): run UI suites on an interactive Windows test machine.
- [Calculator example](examples/calculator-tests): pages, navigation flows and tests for Windows Calculator.
- [Development guide](docs/development.md): build, validate and package this repository.
- [Commit messages](docs/commit-messages.md): the format every commit uses.

Created in [T3 Code](https://t3.codes).
