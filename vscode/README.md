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

## Features

Each feature has [a page of its own](https://github.com/MassimoNodin/wintestkit/tree/master/docs/features) that
shows it step by step.

**Look at your application**

- **[Spy](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/spy.md).** Hold **Ctrl** and click a control in the running application: the Spy opens its tree down
  to it, and **WinTestKit Properties** shows its values, a live picture and the actions a test can use on it.
  **Generate suggested locator** finds a locator and says whether it is unique, and **Add to page…** writes it into
  one of your pages, with the pages of the control's window first.
- **[Page boxes and parent boxes](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/boxes.md).** See on the application itself which controls your pages define, or
  what a control sits in.
- **[Inside WPF and WinForms](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/inside-your-app.md).** Find and check controls that UI Automation can't see, by
  their .NET type and properties.

**Write tests**

- **[Page classes](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/page-classes.md)**, **[actions and checks](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/actions-and-checks.md)** and
  **[web pages in your app](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/web-pages.md)**: what you write in the test files themselves.
- **[Checks in the editor](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/editor-checks.md).** Above every element are **Highlight element** and **Check
  exists**, and above every page class **Check all elements in this class exist**. An element that isn't found is
  underlined, with the closest controls and how they differ. One that moved to another window can be moved to the
  right page in one step.
- **[Page Tree and flows](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/page-tree-and-flows.md).** All your pages, elements and flows in the sidebar.
  **Check pages** says which pages are open now, **Find in Spy** opens an element in the Spy, and **Run** runs a flow.
  **Find unused definitions** lists definitions that nothing seems to use; it is an estimate, so look before you delete.

**Run them**

- **[Set up a project](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/setup.md).** A checklist takes you from an empty folder to a running application, and offers
  a `.venv` when the Python you chose is shared with other projects.
- **[Testing view and debugging](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/testing-view.md).** Run and debug tests in VS Code's Testing view, against a fresh
  copy of the application or the one that is running.
- **[Command line and CI](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/command-line-and-ci.md).** The same runs from a terminal or a build server.
- **[Project settings](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/project-settings.md).** One page for what the team shares in Git and what is only yours. It
  opens with the gear in the title of the WinTestKit sidebar. Nothing is written until you choose **Save**. The few
  settings that can only be written in YAML are listed at its end.

**Find out what went wrong**

- **[Failure report](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/failure-report.md).** Every run writes a report with the steps, pictures and what was found
  instead. It opens by itself after a failure; **WinTestKit: Open Last Report** opens it any time.
- **[Test replay](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/test-replay.md).** Watch the run again, with every action marked.

**Look after a suite**

- **[Keep a suite healthy](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/suite-upkeep.md)**, **[let a coding agent use it](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/coding-agents.md)**, or
  **[move an existing suite](https://github.com/MassimoNodin/wintestkit/blob/master/docs/features/moving-a-suite.md)** to WinTestKit.

### Reading WPF applications from the inside

For WPF windows, install `wintestkit[inspector]` in the Python environment. The Spy loads an inspector into the
application to read its own objects. Reading properties runs the application's own code, which can hang it, so the
Spy asks before it does that. Restart the application to unload the inspector.

## Requirements

- Windows 10 or 11 with an interactive, unlocked desktop while tests run.
- Python 3.12 or later, selected through the
  [Python extension](https://marketplace.visualstudio.com/items?itemName=ms-python.python)
  (installed automatically as a dependency).
- The `wintestkit` release shipped with the extension, or a later one in the same minor version, in that interpreter. If installed, `wintestkit-inspector` must match the core package.
- If the application under test runs as administrator, VS Code must run as administrator too.

An older, newer or mismatched package blocks Spy and tests. The sidebar, the setup guide, the status bar and a one-time pop-up all describe the problem in the same short words and offer the same buttons: **Upgrade WinTestKit**, **Install WinTestKit**, **Update inspector**, **Update extension** or **Choose Python**. The versions and the interpreter path are under **Details**. Prereleases are accepted only on the prerelease channel.

## Quick start

1. Open the folder for your tests, open the WinTestKit sidebar and choose **Enable for this workspace**.
2. Follow the checklist: Python, the WinTestKit package, this machine, the project, your application, and how tests
   get it.
3. Choose **Launch**, then **Inspect the app** to open the Spy. Pick controls and add them to your pages.
4. Choose **Highlight element** or **Check exists** above an element to try its locator.
5. Run tests from the Testing view, or with `wtk run` in a terminal.

WinTestKit detects projects containing `wintestkit.yaml` or a legacy `pyproject.toml`
`[tool.wintestkit]` table, including nested projects and multi-root workspaces.

**WinTestKit: Start Spy Tour** shows you around the Spy. Its example is the VS Code window itself, and the Spy's own
controls are off until you finish or close it.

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
| WinTestKit: Create .venv for This Project | Create a `.venv` in the project's folder, select it and install WinTestKit in it |
| WinTestKit: Check Setup | Re-run the checks behind the guided setup |
| WinTestKit: Open Report from a Previous Run… | Pick any earlier Testing-view run whose report is still stored |
| WinTestKit: Check Environment (doctor) | Run `wtk doctor` in a terminal |
| WinTestKit: Restart Server | Restart the per-project Python server; the status bar says when it is done |
| WinTestKit: Check Extension Updates | Say whether a newer version of the extension is available, and install it |
| WinTestKit: Open Project Settings | Open the **Project settings** page |
| WinTestKit: Refresh Page Tree / Refresh Spy Objects | Read the pages and flows, or the Spy's objects, again |
| WinTestKit: Show Output | Show the WinTestKit log |

## Settings

| Setting | Default | Description |
|---|---|---|
| `wintestkit.pythonPath` | `""` | Python interpreter to use. Empty uses the Python extension's selection. |
| `wintestkit.server.logLevel` | `"info"` | Log level of the Python server (shown in **Show Output**). |

**Personal preferences:** These settings on the Project settings page are yours only and saved in VS Code, not in project files. **Editor > CodeLens** offers All, Classes only or Off. **Debugging > Highlight duration (milliseconds)** defaults to 1500 (200-10000). **Reporting** controls **Reports to retain** (default 20) and **Open report on failure** (on by default). **Advanced > Additional run arguments** takes one argument per line (none by default) and is used for Run and Debug. Arguments that change the report or event stream (`--report`, `--no-report`, `--no-html`, `--events` and their `--wtk-` forms) are rejected on the page; if already present, runs ignore them and say so in the run output.

Use **Flash elements during test runs** on the Project settings page (`highlight_actions` in `wintestkit.local.yaml`) to flash elements for VS Code Run and Debug and command-line runs.

The Spy view title bar's **Spy View Options** controls bringing the window to the front when highlighting, template parts, parent boxes, page boxes, objects defined in pages, refresh counts, and reading property values without asking. Turning that on asks you to confirm first; turn it off there or with **WinTestKit: Ask Before Spy Reads Property Values**. The menu also resets Basic view and starts or stops Spy tracing. Existing toolbar toggles still work. Use **WinTestKit: Start Spy Trace…** to choose a file and **WinTestKit: Stop Spy Trace** to stop; tracing stays on across restarts until stopped. Spy keeps your Basic view pins for you, outside VS Code settings and project files.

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

See the repository's [development guide](https://github.com/MassimoNodin/wintestkit/blob/master/docs/development.md).
