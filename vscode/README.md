# WinTestKit for VS Code

Write, run and debug UI tests for **Windows desktop applications** in Python. WinTestKit
reads WPF applications from the inside through an injected agent, so the Spy and your tests
reach controls that UI Automation can't see; other windows use UI Automation. This extension
is the editor side of the [`wintestkit`](https://pypi.org/project/wintestkit/) Python package.

![The WinTestKit Spy: a custom-drawn control picked in the app, its .NET Stage property, and a page class checked against the running app](https://raw.githubusercontent.com/MassimoNodin/wintestkit/master/docs/images/vscode-spy.png)

The extension is a public **pre-release**: install it from the Marketplace and choose
**Switch to Pre-Release Version**. Expect changes between versions. It needs the matching
`wintestkit` Python package in your selected interpreter. Local VSIX build instructions are in
the repository release guide.

```python
from wintestkit import Element, Page, Window, expect

class MainPage(Page):
    window = Window("Name", "Contoso Orders")
    username = Element(["ControlType", "ClassName"], ["Edit", "TextBox"])
    sign_in = Element(["ControlType", "Name"], ["Button", "Sign in"])
    status = Element("AutomationId", "StatusText")

def test_sign_in(app):
    main = MainPage(app)
    main.username.type("admin")
    main.sign_in.click()
    expect(main.status).to_have_text("Welcome, admin")
```

## WPF inspection

Install `wintestkit[inspector]` in the selected Python environment for the default WPF backend.
In a trusted workspace, select an element in Spy and confirm attachment before reading managed
members. Injection is not zero-impact: getters execute application code and can hang the target;
timeouts do not stop them. Restart the target to unload the agent.

## Features

- **Test Target and YAML configuration.** See the application's icon, name and live status
  (including start-up progress) above Pages & Flows and use its gear to open a custom settings editor. Every setting is shown
  at once, grouped as **Application** (including the executable, with **Browse…**), **Test runs**,
  **Evidence** and **Debugging**, with a Git slot and a personal slot beside each value to follow
  Git, override it, or go back to the default. Shared defaults live in `wintestkit.yaml`; the executable may be a
  project-relative path there, while absolute paths and other machine-specific values stay in Git-ignored `wintestkit.local.yaml`. Changes wait for **Save** (or Ctrl+S) in a bar along
  the bottom of the page, and saving restarts the backend while the page waits; open raw YAML for settings the form does not show.

- **Highlight and check elements from the editor.** CodeLens actions above every `Element`
  definition flash the matching control on screen or report why it can't be found (no match,
  several matches, closest candidates). **Check All Elements** verifies a whole page at once;
  results appear in the gutter and as editor warnings.
- **Test Explorer.** Tests are discovered from your project and run with live progress,
  captured output, parameterized cases and failure details including expected/actual diffs.
  Run and Debug profiles are in the Testing view; debugging uses the Python Debugger with
  normal breakpoints.
- **Pages & Flows.** Search page, element, and flow names in each tab. Shares the sidebar with
  **Test Target**, with minimum section heights and independent scrolling. **Spy** lives in the
  separate **WinTestKit Spy** bottom panel. A **Page Tree | Flows** control remembers the
  selected tab. Browse pages with their child pages and elements nested by `within`
  containers, and reusable flow functions grouped by file; both are grouped by folder when they
  live in more than one. **Check open pages** ticks the pages open in the running app and the flows
  that start on one. **Recheck** looks again; the adjacent **Open** filter counts open pages and
  filters both tabs. **Clear checks** clears the ticks, the Open filter and saved element checks
  and highlights without affecting the unused scan. Jump to definitions,
  highlight/check page elements, or run flows that only need `app` inline. Use the beaker action in the view header to open VS Code's Testing view and run or debug tests.
  Select an element in **Page Tree** to see its most recent Check exists capture in the bottom-pinned
  **Preview** section. Switch between **Element** and **In App context**, or open the image to zoom
  and pan. Keyboard selection updates the preview too. Captures are not live; run Check exists again
  to refresh them. Empty states distinguish no selection from an element without a saved check image.
- **Spy.** Explore the live WPF or UI Automation tree. **Pick element** and **Refresh objects** stay in
  the Spy toolbar. Hold **Ctrl** and click a control, or press **Esc** to cancel. The Spy shows
  properties and supported patterns. **Generate suggested locator** (on request: it can take
  20 seconds or more in large apps) makes a locator, and **Add to page…** inserts it into a page
  class for you.
- **Reports.** Every run writes a self-contained HTML report with steps, screenshots and failure
  diagnostics. After a failing run, a notification opens it; **WinTestKit: Open Last Report** opens
  it any time.

### Spy object browser

The Spy displays the WPF visual tree for WPF windows and UI Automation for other windows. Use
**WPF tree** to switch between visual and logical trees; the choice is remembered per workspace.
WPF nodes show their type and `x:Name` (or AutomationId), with WPF/UIA source badges. Large trees
load in pages via **Load more**. When required, select **Attach** and confirm instrumentation; the
confirmation is remembered for that process run. A blocked inspector shows its error and guidance;
run `wtk doctor --agent` for diagnostics rather than falling back to UI Automation. The picker
uses the selected WPF tree mode. If attachment is required on a pick, confirm it and pick again;
Spy restarts the picker after a successful attachment. Picked nodes are revealed through their
ancestors, loading additional pages as necessary.

WPF Identity includes the CLR class, `x:Name`, AutomationId, peer name and control type. Managed
members are the primary property view; mapped UI Automation properties appear in a collapsed
secondary group. Suggested locators that could not be verified unique remain copyable and are
labelled unverified.

The Spy uses control-type icons, chevrons and dotted branch guides to make the live
hierarchy easier to navigate. A wide view places the object tree beside the inspector;
a narrow view stacks them vertically. Drag the divider, or focus it and use the
arrow keys, to resize the panes. Colours follow your VS Code theme.

Use **Filter loaded objects** to search names, control types, classes and automation
IDs. Filtering retains matching ancestors but only searches controls already loaded;
expand branches to load more. **Collapse all** clears the filter and closes branches.
A button at the right end of the toolbar switches between **Show Other Apps** (append other
desktop windows, the default) and **Show Only Selected App** (the current application's windows
only). **Pick element** picks from the same scope: a Ctrl+Click in an app the tree does not show
picks nothing and offers to show other apps. **Pick element** and **Refresh objects** stay in this toolbar.

The inspector groups properties into Identity, State, Geometry and Automation, with
every property under **All properties**, sorted by name, where nested values (arrays, UI
Automation elements) open in place. In the Properties view, pin a row to its Basic view with the pin
beside its name. The extension keeps your pins for you, outside VS Code settings and project files. Locator quality is
beside **Suggested locator**.
Selection first reads only the essential identity, state and geometry information and displays
it before locator generation finishes; the complete property list and supported patterns follow
on their own, with nothing to press. A control with a window handle also shows its **Win32
Window** facts (class, control ID, text, handle, decoded styles and more) right away.
Ancestor collection is reserved for revealing picked objects.

Root windows show their application's executable icon when Windows permits access
to the process, with control-type icons as a fallback. Icons load separately so the
object tree remains usable while they are retrieved. Loading indicators show the
current phases for connection, refresh, icon loading, expansion, inspection, picking
and application launch inside the existing pane headers, without shifting either
pane. Header bars count completed phases and are indeterminate before the first
phase completes. Expanding controls also show an inline loading indicator. Empty
panes explain missing projects, stopped apps, missing windows, filters with no
matches, unselected objects and loading or inspection failures. Existing content
stays visible during refresh; selecting another object replaces stale properties
with an in-place loading state. No estimated percentages are used for UI Automation calls.

Selecting an object inspects it without highlighting. Press **Highlight** in the
top-right corner to draw its outline. When **Bring window to front when highlighting**
is enabled, Spy also asks the Python backend to bring the control's owning application
window to the foreground before drawing its outline.
Child controls raise their containing window; minimized windows are restored. This
does not click the control or explicitly change its keyboard focus. Activation is
best-effort: if Windows denies it, highlighting still proceeds. CodeLens **Highlight**,
`wtk highlight` and `Element.highlight()` use the same foreground step. This requires the
updated Python package as well as the extension; after updating, run
**WinTestKit: Restart Server**.

## Requirements

- Windows 10 or 11 with an interactive, unlocked desktop while tests run.
- Python 3.12 or later, selected through the
  [Python extension](https://marketplace.visualstudio.com/items?itemName=ms-python.python)
  (installed automatically as a dependency).
- The `wintestkit` release shipped with the extension, or a later one in the same minor version, in that interpreter. If installed, `wintestkit-inspector` must match the core package.
- The application under test must run at the same elevation level as VS Code.

An older, newer or mismatched package blocks Spy and tests. The sidebar, the setup guide, the status bar and a one-time pop-up all describe the problem in the same short words and offer the same buttons: **Upgrade WinTestKit**, **Install WinTestKit**, **Update inspector**, **Update extension** or **Choose Python**. The versions and the interpreter path are under **Details**. Prereleases are accepted only on the prerelease channel.

## Quick start

1. Open a folder and select a Python interpreter.
2. Click **Initialize project** in the WinTestKit sidebar (or run `wtk init` in a terminal) to
   create `wintestkit.yaml`, a starter page and a smoke test. Then choose your application's
   executable in **Test Target**.
3. Run **WinTestKit: Launch App**, open the **Spy** view and pick controls to build your pages.
4. Use the **Highlight Element** CodeLens to confirm each locator.
5. Run tests from the Test Explorer or `wtk run` in a terminal.

WinTestKit detects projects containing `wintestkit.yaml` or a legacy `pyproject.toml`
`[tool.wintestkit]` table, including nested projects and multi-root workspaces.

The optional Spy tutorial is read-only: it selects the second direct child of the hosting
VS Code window and holds the object tree and selection fixed. Hover effects, tooltips,
scrolling, and tutorial navigation still work; normal Spy actions unlock when you leave.
The generated `pages/main.py` keeps the `MainPage` name and defines this VS Code pane as
`content`, so a fresh project's **Defined in pages** section shows a real match. Adapt
these example locators before using the starter tests with a different application.

## Commands

| Command | Description |
|---|---|
| WinTestKit: Launch App / Close App | Start or close the configured application |
| WinTestKit: Choose Companion Processes | Pick the other programs that belong to the application |
| WinTestKit: Open Last Report | Open the report of the last run in a panel, drawn from its `results.json` |
| Open in Report (Testing sidebar) | Open the newest retained report containing the clicked test, with that test selected |
| WinTestKit: Export Last Report as HTML | Save the report as one self-contained HTML file |
| WinTestKit: Open Setup Guide | Show the setup checklist in the sidebar again, after it was finished, skipped or closed |
| WinTestKit: Start Spy Tour | Start the optional Spy walkthrough in the bottom panel; it never starts by itself |
| WinTestKit: Enable / Disable for This Workspace | WinTestKit does nothing in a workspace until it is enabled there |
| WinTestKit: Check Setup | Re-run the checks behind the guided setup |
| WinTestKit: Open Report from a Previous Run… | Pick any earlier Testing-view run whose report is still stored |
| WinTestKit: Check Environment (doctor) | Run `wtk doctor` in a terminal |
| WinTestKit: Restart Server | Restart the per-project Python server |
| WinTestKit: Show Output | Show the WinTestKit log |

## Settings

| Setting | Default | Description |
|---|---|---|
| `wintestkit.pythonPath` | `""` | Python interpreter to use. Empty uses the Python extension's selection. |
| `wintestkit.server.logLevel` | `"info"` | Log level of the Python server (shown in **Show Output**). |

**Personal preferences:** On the WinTestKit Project settings page, these settings are yours only and saved in VS Code, not in project files. **Editor > CodeLens** offers All, Classes only or Off. **Debugging > Highlight duration (milliseconds)** defaults to 1500 (200-10000). **Reporting** controls **Reports to retain** (default 20) and **Open report on failure** (on by default). **Advanced > Additional run arguments** is a JSON array (default `[]`) used for Run and Debug. Arguments that change the report or event stream (`--report`, `--no-report`, `--no-html`, `--events` and their `--wtk-` forms) are rejected on the page; if already present, runs ignore them and say so in the run output.

Use **Flash elements during test runs** on the Project settings page (`highlight_actions` in `wintestkit.local.yaml`) to flash elements for VS Code Run and Debug and command-line runs.

The Spy view title bar's **Spy View Options** controls bringing the window to the front when highlighting, template parts, parent boxes, objects defined in pages, refresh counts, and reading WPF getters without asking. Turning on getter reads without asking first asks for consent; turn it off there or with **WinTestKit: Ask Before Spy Reads WPF Getters**. The menu also resets Basic view and starts or stops Spy tracing. Existing toolbar toggles still work. Use **WinTestKit: Start Spy Trace…** to choose a file and **WinTestKit: Stop Spy Trace** to stop; tracing stays on across restarts until stopped. Spy keeps your Basic view pins for you, outside VS Code settings and project files.

Choose **Don't Ask Again** on the Python test discovery prompt to remember that choice; **WinTestKit: Ask Again About Python Test Discovery** restores the prompt.

## Troubleshooting

- **Elements are not found while tests run from CI or RDP:** UI Automation needs an unlocked,
  interactive desktop. Run **Check Environment (doctor)** for a full list of checks.
- **Tests appear twice:** the Python extension's own pytest explorer is also enabled; accept the
  prompt to disable it for this workspace, or keep both.
- **Nothing happens after installing the package:** run **Restart Server**.

See the [user guide](https://github.com/MassimoNodin/wintestkit/tree/master/docs/guide) for
locator strategies, CI setup and migrating an existing suite.

## Development

Run `npm ci`, then `npm run build`, `npm run typecheck`, `npm run lint` and `npm test`. Use the
repository's **Run Extension** launch configuration for an Extension Development Host.
No example application is bundled. The end-to-end suite checks static discovery and CodeLens
against the Calculator example without launching an app; see the repository's
[development guide](https://github.com/MassimoNodin/wintestkit/blob/master/docs/development.md).

## Unused definition estimates

The Page Tree offers **Find unused definitions** as an on-demand static estimate. It asks VS Code's Python reference provider for each discovered definition (up to 300 per project). A result with no references beyond its declaration is marked **possibly unused (static estimate)**. After a scan, **Rescan** refreshes the estimate and the adjacent **Unused** filter shows the count and narrows the Page Tree to possible matches. Dynamic access, reflection, inheritance, mounted definitions, and providers with incomplete knowledge can produce false positives; results are not coverage and must not drive automatic removal. If the reference provider is unavailable or errors for a definition, that definition remains unknown and is not marked unused. Editing Python, changing discovery, or changing projects invalidates results.
