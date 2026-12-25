# Command line

These commands find and check controls from any terminal, without VS Code. Run `wtk --help` or
`wtk <command> --help` for every option. This page covers the commands for finding and checking
controls; [running tests](running-tests.md) covers `wtk run` and reports, and
[troubleshooting](troubleshooting.md) covers `wtk doctor`.

## Find and reuse existing code

See [working with coding agents](coding-agents.md) for a complete workflow, and for
[the document that every `--json` prints](coding-agents.md#results-and-limits).
`wtk describe FILE::Page --json`, `wtk find TEXT --json` and `wtk flow list --json` read
source offline without imports. `find` accepts `--automation-id`, `--name`, `--type`, `--page`,
`--component`, `--intent`, `--kind`, `--limit` and `--max-bindings`.

The commands that read source, such as `wtk lint` and `wtk find`, look for the project in the current
folder and the folders above it, or in the folder given with `--root`. In a folder without settings and
pages they stop with exit code 2 and "No WinTestKit project here", so a build step that runs in the
wrong folder fails.

`wtk inspect --nodes --json` returns live controls and references; add `--objects` for the WPF
tree or filter with `--window`, `--search`, `--automation-id`, `--name`, `--type` and
`--class-name`. `--depth`, `--max-nodes` and `--limit` bound inspection. Use a returned reference
with `wtk locate --ref REF --json` and `wtk suggest --ref REF --json` to find, repair or propose
definitions. Both import project pages and inspect the app, and each run resolves definitions
again; `--max-seconds` limits lookup and `suggest --new` requests a suggestion even when reuse is possible.
`wtk coverage --json` imports pages and reports coverage of inspected controls; `--page`, `--ref`,
`--objects`, `--depth`, `--max-nodes`, `--budget` and `--limit` scope or bound it. `--page` and
`--ref` still read the whole window first, so a large window can make a scoped answer partial.
Coverage leaves out the title bar, scroll bars and template parts (`PART_…`) that no definition
reaches; `--all` counts them too, and `leftOut` in the JSON says how many there are.

`wtk flow run FILE::name --arg NAME=VALUE --json` executes trusted project code and drives the
app. Re-inspect after running a flow. Defaults of password-like parameters are never shown, and a
run that relies on one withholds the flow's output. `wtk init --agents-md` optionally adds a marked skill and
guide pointer to `AGENTS.md`; `--force` updates the marked block while preserving other content.

`wtk usages FILE::Page.member --json` shows impact before a shared change. `wtk duplicates --json`
compares source; `--live` imports pages and compares the controls of one inspected window (a WPF
object through its UI Automation peer; see `exclusions` for what could not be compared). `wtk lint --strict` includes warnings
in its exit status, and `wtk unused --json` estimates unused definitions. `wtk mcp --stdio` serves
optional agent tools; see the guide for permissions and installation.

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
- `✗` marks an element that wasn't found. `⚠` marks one that needs a better definition: several
  controls match it, or the control is of another type than declared. The summary counts these as
  errors.
- Exit codes: 0 when everything was found, 1 for elements marked `✗` or `⚠`, 2 for an invalid target
  or configuration, and 3 when the app is not running.

Project Python files are reloaded when they change, so you can edit a page and check it again
without restarting anything.

## Inspect the application

`wtk inspect` prints the configured app's main window as a UI Automation tree. The main window is the
one that was used last, unless another window owns it; when the app has more windows, a line at the
end names them.

```powershell
wtk inspect --window "Contoso Orders" --depth 6
wtk inspect --all-windows --json
wtk inspect --at 400,300 --json
```

- `--window TITLE` or `--window /REGEX/` selects a window, and `--all-windows` inspects every
  window of the app. `--depth N` bounds the tree (0 to 50, default 12).
- With a filter, such as `--automation-id` or `--search`, and no `--window`, a control that isn't in
  the main window is searched in the app's other windows too. `wtk locate` and `wtk suggest` do the
  same. When nothing matches, the message names the windows that were searched.
- `--refs` adds the reference of each listed control, for the `--ref` option of other commands.
- Unfiltered `--json` prints a tree object, or a `windows` array with `--all-windows`.
  With `--nodes`, `--objects` or a filter it prints a flat agent document with references.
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
