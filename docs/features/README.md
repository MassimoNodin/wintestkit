# WinTestKit features

One page per feature. Each page says what the feature is for, why you would use it, how to use it step by step, and
what to know before you rely on it. The pictures show a small sample application, *Contoso Orders*, and its tests.

New here? Start with [Set up a project](setup.md), then [the Spy](spy.md) and [page classes](page-classes.md).

## Look at your application

| Feature | What it does for you |
|---|---|
| [Spy](spy.md) | Pick a control in the running app, read its values and get a locator for it |
| [Page boxes and parent boxes](boxes.md) | See on the app itself which controls your pages define, or what a control sits in |
| [Inside WPF and WinForms](inside-your-app.md) | Find and check controls that UI Automation can't see, by their .NET type and properties |

## Write tests

| Feature | What it does for you |
|---|---|
| [Page classes](page-classes.md) | Describe each control once and reuse it in every test |
| [Actions and checks](actions-and-checks.md) | Click, type and check results without a single sleep |
| [Checks in the editor](editor-checks.md) | Try a locator from the line it is written on |
| [Page Tree and flows](page-tree-and-flows.md) | See all your pages, which of them are open now, and run a flow with one click |
| [Web pages in your app](web-pages.md) | Test WebView2 content in the same test as the windows around it |

## Run them

| Feature | What it does for you |
|---|---|
| [Set up a project](setup.md) | A checklist takes you from an empty folder to a running app |
| [Testing view and debugging](testing-view.md) | Run and debug tests in VS Code |
| [Command line and CI](command-line-and-ci.md) | Do the same from a terminal or a build server |
| [Project settings](project-settings.md) | Keep what the team shares apart from what is yours |

## Find out what went wrong

| Feature | What it does for you |
|---|---|
| [Failure report](failure-report.md) | Read what broke, where, and what was there instead |
| [Test replay](test-replay.md) | Watch the run again, with every action marked |

## Look after a suite

| Feature | What it does for you |
|---|---|
| [Keep a suite healthy](suite-upkeep.md) | Find moved, duplicate and unused definitions |
| [Coding agents](coding-agents.md) | Let an agent find and reuse what your suite already has |
| [Move an existing suite](moving-a-suite.md) | Bring name mappings and object labels along from another tool |

For every option and limit, see the [user guide](../guide/index.md).
