# Getting started

The [repository README](../../README.md) is the step-by-step installation and first-test guide.
Install the prerelease `wintestkit[inspector]` and pytest in a Python 3.12+ virtual
environment as shown in the README. Pin `wintestkit` and `wintestkit-inspector` to the same
exact version. `backend: auto` attaches an agent to WPF applications and uses UI Automation for non-WPF windows; see
[managed inspection](managed-inspection.md) for compatibility and security.
It covers:

1. Preparing Windows, Python and your application.
2. Installing the Python backend and optional VS Code extension.
3. Creating a test project with `wtk init --app "C:/Apps/Orders.exe"`.
4. Using Spy to find controls and build a page class.
5. Writing a pytest test with the `app` fixture and `expect` assertions.
6. Running the suite and reading its HTML report.

Project initialization creates or extends `.gitignore` without replacing existing rules.
It ignores `wintestkit.local.yaml`, `wintestkit.local.toml`, `.venv/`, `__pycache__/`,
`.pytest_cache/`, `.ruff_cache/`, `wtk-report/` and `wtk-results/`.
Rerunning initialization adds missing rules without duplicating them. The new
`wintestkit.yaml` contains the default launch mode, timeout and backend, ready to change. `--app` writes the executable path to ignored `wintestkit.local.yaml`.
Existing configuration is preserved. In VS Code, use the gear in **Test Target** to edit
these YAML files with the configuration form.

The starter page and test target the configured application: `pages/main.py` locates its window by the
process name of the executable (or `app.process`). Add `--args` to record launch arguments in
`wintestkit.local.yaml`, for example `wtk init --app "C:/Apps/Orders.exe" --args "/sandbox"`; every launch
then passes them. Without a usable `.exe` name, `wtk init` marks the window locator `TODO` and the
starter test fails with an explanation until you configure the app.
Ignore rules do not untrack files already committed to Git.

`wtk init` also writes the `wintestkit-tests` agent skill to `.claude/skills/wintestkit-tests/`. It teaches AI
coding tools (such as Claude Code) the page, component, flow and test conventions of these guides,
including migration of an existing suite. The canonical copy is `skills/wintestkit-tests` in the repository;
`wtk init --force` refreshes it.

Use your own application's executable, window titles and locators. No example applications
are bundled. The [Calculator example](../../examples/calculator-tests) provides page classes,
navigation flows and tests for Windows Calculator, which must be installed and opened separately.

After your first test, continue with [pages and elements](pages-and-elements.md),
[locator strategies](locators-for-wpf.md), [actions and assertions](actions-and-assertions.md),
and [running tests](running-tests.md).
