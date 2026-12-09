# Command line

These commands find and check controls from any terminal, without VS Code. Run `wtk --help` or
`wtk <command> --help` for every option. This page covers the commands for finding and checking
controls; [running tests](running-tests.md) covers `wtk run` and reports, and
[troubleshooting](troubleshooting.md) covers `wtk doctor`.

## Check and highlight page elements

`wtk highlight` and `wtk check` take a target: a page file, a page class or one element.

```powershell
wtk highlight pages/main.py::MainPage.sign_in --duration 1000
wtk check pages/main.py::MainPage --json
```

- `highlight` resolves immediately by default; `--timeout S` makes it wait up to S seconds for
  the element. It brings the owning window to the foreground before drawing the outline. If
  Windows denies that, the outline is still drawn.
- `--launch` starts the configured app only if it is not running, and closes only an app that the
  same command launched.
- `check` resolves every declared element without waiting. Hidden menu items, collapsed content
  and unrealized items in virtualized lists can legitimately fail until the UI shows them.
- Exit codes: 0 when everything was found, 1 for elements that could not be resolved, 2 for an
  invalid target or configuration, and 3 when the app is not running.

Project Python files are reloaded when they change, so you can edit a page and check it again
without restarting anything.

## Inspect the application

`wtk inspect` prints the configured app's main window as a UI Automation tree.

```powershell
wtk inspect --window "Contoso Orders" --depth 6
wtk inspect --all-windows --json
wtk inspect --at 400,300 --json
```

- `--window TITLE` or `--window /REGEX/` selects a window, and `--all-windows` inspects every
  window of the app. `--depth N` bounds the tree (0 to 50, default 12).
- `--json` prints a tree object, or a `windows` array with `--all-windows`.
- `--at X,Y` reports the element at a point and its ancestors, nearest first, with their supported
  patterns. Coordinates are physical screen pixels; write `--at=-100,200` for a negative one. A
  point outside the configured app fails without inspecting another process. `--at` and the window
  options can't be combined.

## Pick locators in a terminal

`wtk spy` highlights the control under the mouse in the configured application.

```powershell
wtk spy
```

Ctrl+Click picks a control without activating it and prints its window, any helpers it needs and
an element declaration to paste into a page. Esc or Ctrl+C exits and removes the hooks and the
overlay. `--all-processes` lets you pick from other applications too. `wtk spy` does not launch
the app or change elevation, and it needs an unlocked desktop.

Suggested locators are checked against the picked element before they are shown. They prefer
stable IDs, then names and classes, then a scoping ancestor, and use a position (`index=`) only
as a last resort, because positions break when the UI is reordered.
