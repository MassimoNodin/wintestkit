# WinTestKit user guide

WinTestKit automates UI tests for **Windows WPF applications**. You describe your application's
windows and controls as Python classes, write tests with pytest, and run them from the command
line, from CI or from VS Code. The default `backend: auto` uses an injected agent to find
and act on WPF objects in the WPF tree, including objects without UI Automation peers.
Non-WPF windows use UI Automation; `backend: uia` explicitly opts out of the WPF backend.
No application source changes or image matching are required.

This guide has every option and limit. For a shorter introduction to one feature, with its advantages and the steps
to use it, see the [feature pages](../features/README.md).

| Page | What it covers |
|---|---|
| [Getting started](getting-started.md) | Install, create a project, write and run the first test |
| [Working with coding agents](coding-agents.md) | Find and reuse existing flows, intents and selectors |
| [Pages and elements](pages-and-elements.md) | `Page`, `Window`, `Element`, `Elements`, `within`, organizing pages |
| [Locators for WPF](locators-for-wpf.md) | Strict matching, diagnostics, locator strategies, lists, grids, dialogs |
| [Property matching](property-matching.md) | Written property names, values, and find helpers |
| [Managed inspection](managed-inspection.md) | Agent attachment, managed properties, security and writes |
| [Actions and assertions](actions-and-assertions.md) | Every action, auto-waiting, `expect`, timeouts |
| [WebView2 content](webview2-content.md) | Pages, elements and shadow roots of web content hosted in the app (`wintestkit[web]`) |
| [Running tests](running-tests.md) | `wtk run`, launch modes, fixtures, reports, JUnit, exit codes |
| [Diagnostics](diagnostics.md) | Review and save a local troubleshooting bundle |
| [VS Code](vscode.md) | CodeLens, Test Explorer, debugging, Explorer (Pages, Flows, Tests), Spy |
| [CI](ci.md) | Running UI tests on a build agent |
| [Troubleshooting](troubleshooting.md) | `wtk doctor`, common failures, logs |
| [Migrating an existing suite](migrating-existing-suites.md) | Concept mapping and NameMapping migration |
| [Command line](command-line.md) | The `wtk` commands: set up a project, find and check controls, run tests, keep a suite tidy |

## Common tasks

| I want to... | See |
|---|---|
| Test a file Open dialog or a message box | [Dialogs and message boxes](locators-for-wpf.md#dialogs-and-message-boxes) |
| Find a control that has no AutomationId | [Applications without AutomationIds](locators-for-wpf.md#applications-without-automationids) |
| Test a custom or custom-drawn control | [Custom controls](pages-and-elements.md#custom-controls), [managed locators](managed-inspection.md#managed-locators) |
| Check a value that UI Automation doesn't show | [Reading values](managed-inspection.md#reading-values), [property conditions](actions-and-assertions.md#property-conditions) |
| Check the rows of a grid or a long list | [Virtualized lists and grids](locators-for-wpf.md#virtualized-lists-and-grids), [`expect`](actions-and-assertions.md#expect) |
| Open menus, combo boxes and tree items | [Popups, menus and combo boxes](locators-for-wpf.md#popups-menus-and-combo-boxes), [menus and trees](actions-and-assertions.md#menus-and-trees) |
| Test an app whose windows come from several programs | [Companion processes](running-tests.md#companion-processes) |
| Use several applications in one test | [Several applications in one test](migrating-existing-suites.md#several-applications-in-one-test) |
| Start each test from a known state | [Resetting state between tests](running-tests.md#resetting-state-between-tests), [reuse one application](running-tests.md#reuse-one-application-across-tests) |
| Log a failure and keep the test going | [Soft errors](actions-and-assertions.md#soft-errors) |
| Drive web pages hosted in the app | [WebView2 content](webview2-content.md) |
| Watch a failed run again | [Test replay](running-tests.md#test-replay) |
| Run tests on a build server | [CI](ci.md) |
| Move a suite from a record-and-replay tool | [Migrating an existing suite](migrating-existing-suites.md) |

Start with the [installation and first-test walkthrough](../../README.md). The
[`examples/calculator-tests`](../../examples/calculator-tests) project demonstrates pages,
reusable navigation flows and tests against Windows Calculator; no example app is bundled.
Other app-specific snippets in this guide are illustrative and must be adapted to your
application's window titles, controls and behavior.

## Requirements

- Windows 10 or 11 with an **interactive, unlocked desktop** while tests run.
- Python 3.12 or later.
- The application under test running at the same elevation level (administrator or not) as
  WinTestKit.
