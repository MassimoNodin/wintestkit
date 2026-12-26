# Troubleshooting

## Spy diagnostics

Run **WinTestKit: Start Spy Trace…** and choose a file to record Spy messages as JSON lines. Tracing stays on across restarts until you run **WinTestKit: Stop Spy Trace**. You can also start or stop it from **Spy View Options**. [Save Diagnostics](diagnostics.md) can include the current or last trace. Traces can contain names, identifiers and values; review them before sharing.

## WPF and WinForms agent

For agent errors and supported targets, see the [state and error guide](managed-inspection.md#troubleshooting).
Run `wtk doctor`, and ask your security administrator about policy blocks rather than disabling protection.

A security policy that blocks the WPF agent makes WPF tests fail without a UIA fallback until
the agent is allow-listed. Run `wtk doctor --agent` to investigate, or explicitly configure
`backend: uia` to opt out. Set `input_mode: pattern` if real mouse input is unsuitable.
An asleep display can prevent WPF popups from opening; keep the display awake and the desktop
unlocked, especially on unattended runners. See [CI](ci.md).

## Start with `wtk doctor`

With the defaults `backend: auto`, `inspector.enabled: true`, and `inspector.attach: on-launch`, doctor checks the WPF agent on a running configured application using an authenticated hello, without reading application values. It reports the agent version, target framework, architecture and advertised features, or the error and a suggested fix. Doctor opens its own session next to any that other WinTestKit windows or test runs hold, and never detaches theirs. If the application has no room for it (as many sessions as `inspector.max_connections` allows, or an older WinTestKit version's inspector with a session of its own), doctor reports a pass with the PID, runtime and architecture it can identify. If the application is stopped, the check is skipped; `wtk doctor --agent` starts the configured application, checks it, and closes only that launched process. An already attached agent on that newly launched application or a missing WPF window fails the check. UIA-only and disabled-inspector configurations skip it. Quick pre-run checks never attach or launch.

```powershell
wtk doctor
wtk doctor --json
wtk doctor --agent
```

It exits with 3 if any check fails; warnings don't change the exit code. `wtk run` runs the three
checks marked *quick* before every run.

| Check | Fails or warns when | Fix |
|---|---|---|
| Windows 10 1809 or later | older Windows or not Windows | Update Windows |
| Python 3.12 or later | older Python | Install Python 3.12+ |
| Desktop is available *(quick)* | running as a service or in a non-interactive session | Run from a logged-on user session; see [CI](ci.md) |
| Desktop is unlocked *(quick)* | the workstation is locked, the screen saver or a UAC prompt is active | Unlock, keep the screen on, dismiss the prompt |
| Remote Desktop | warns in a Remote Desktop session | Don't minimize or disconnect the RDP window; use `tscon` ([CI](ci.md#remote-desktop)) |
| UI Automation is available *(quick)* | the UI Automation client can't be created | Check `comtypes` is installed and the session is interactive |
| Display scaling | warns when monitors use different scales | Use one scale for reproducible screenshots |
| WinTestKit configuration | a setting is wrong (fails), has no effect where it is, or there are no settings (warns) | The message names the file, the line and what to write; without settings, go to your project's folder or run `wtk init` |
| Application executable | `app.path` doesn't exist | Fix the path or build the application |
| Application is running | warns when it isn't | Nothing to do for `per-test`; start it for `attach` |
| Privilege level matches the application | the application is elevated and WinTestKit isn't | Run the terminal, VS Code or the CI agent as administrator |
| Python package files | warns when the comtypes wrapper cache can't be written | Install into a writable virtual environment |
| Optional packages | warns when `mcp` or `playwright` is installed in a version WinTestKit can't use | Run the `pip install` command it prints |
| Managed inspector | warns when the inspector is missing, incomplete or of another version | Install it with `pip install --pre "wintestkit[inspector]"` |
| WPF/WinForms inspector | the inspector can't be reached in the running application | Follow the fix it prints; see the [state and error guide](managed-inspection.md#troubleshooting) |

## Element not found

The failure message names the element and the application. Its details have the locator, the window that was searched, and
the closest element with the property that differs:

```text
Couldn't find Home.save_order in Orders. Check its locator or open the Spy to see what's there.
Details: locator Button[Name="Save Order"]; searched in Window "Customer"; searched 4 elements (closest: Button "Save order" — name differs) (waited 1.0s)
```

- Compare the locator with the closest candidate; names are case-sensitive and must match exactly
  unless you use a regular expression.
- Check you're searching the right window: elements of a dialog belong on a page whose `window`
  matches the dialog.
- The element might not exist yet or anymore: increase the timeout, or wait for the step that
  creates it.
- Items of virtualized lists and grids only exist once scrolled into view; use `select()`, `row()`,
  `cell()` or `find_row()` on the container ([Locators](locators-for-wpf.md#virtualized-lists-and-grids)).
- Open `tree.txt` in the failure artifacts, or use the Spy, to see what the UI tree actually
  contains.

## The application closed or isn't responding

`Orders isn't running any more …` means the application ended while the test was using it. Look at the exit code in the
message, the application's own log and the Windows event log. If it closes right after it was started, start it by
hand to see why.

`Orders is open but hasn't responded …` means its window didn't answer until the time was over. The application is busy or
stuck, and the locator isn't the cause. If the work only takes long, wait longer with `timeout=`.
See [when the application closes or stops responding](actions-and-assertions.md#when-the-application-closes-or-stops-responding).

## Found in another window

The most common breakage is a box, dialog or input that moved to a different window of the
application. Its own properties (class name, control name) still match; only its container
changed. When an element is not found, WinTestKit therefore looks for the element's own locator
(ignoring `within=` and the window) in every top-level window of the application, and says where
it found it. Nothing found there is ever used for the action: the test still fails. The lines about
the search itself are left out here (`…`):

```text
Couldn't find Home.address.street in Orders. Check its locator or open the Spy to see what's there.
…
  → found in another window: Window "Edit Customer" › Group #AddressBox "Address" › Edit #Street "Street" (the EditCustomer page describes that window)
  → the component root Home.address.root (AddressBox) was found in: Window "Edit Customer" (the EditCustomer page describes that window)
  hint: move `address = AddressBox()` to EditCustomer (pages/customer.py)
  declared: pages/components/address.py:9
```

- `found in another window` is the element itself, with its window and a short path of ancestors.
  It lists at most five matches.
- `the component root … was found in` appears for members of a [component](pages-and-elements.md#components):
  the whole box moved. Move the mount line (`address = AddressBox()`, shown as `hint`) to the page
  of that window, or give the mount `window=Window(...)`. Tests and the component stay as they
  are.
- `declared` points at the line that defines the element. When exactly one project page describes
  the destination window, the diagnostic names that page and its file; otherwise it leaves the
  destination page unspecified.
- If the element is found in the window it is declared for, but under a different container, the
  output says so and the window is not repeated in the path. The container locator is wrong, not
  the window:

  ```text
  Couldn't find Home.address.street in Orders. Check its locator or open the Spy to see what's there.
  …
    → found in the same window under a different container: Group #Other "Box" › Edit #Street "Street"
    hint: the component root locator no longer matches the container of this element — update `root` at pages/components/address.py:5
    declared: pages/components/address.py:9
  ```

  Update the component's `root` (or the element's `within=` chain) at the line named in the hint.
- For a single element that moved, declare it on the page for the new window or give it
  `window=`.
- The search runs once, after the normal wait has expired, and is limited to about two seconds,
  five matches and twenty windows. It also shows up in `wtk check`, in the editor and in the HTML
  report (`relocations` in the JSON diagnostic).
- In VS Code, a checked element that was found in another window shows `→ in EditCustomer` after
  its line, and the Problems list says where it was found. When the whole box moved, that mark and
  the problem sit on the mount line instead. The quick fix **Move address to EditCustomer** moves
  the line into that page's class, adds any import it needs, and opens it there. Both files stay
  unsaved, and **Ctrl+Z** undoes the move. It is offered only when exactly one page describes the
  window, and it stops if that page already has the name. Afterwards it tells you how many places
  still use the old name, with **Show uses**; it never edits them.
  **Show where it was found in the Spy** and **Check again** are offered too.

## Reading `wtk check` results

In `wtk check`, `✗` means the element was not found where it is declared: broken or moved. It is
always a failure and the exit code is 1; the last line summarizes it, for example
`25 found, 4 broken/moved`. If `found in …` lines follow, they say where the element went.
Otherwise it was not visible in the current app state, which does not prove it did not move. Put
the app into the state where the element should exist (open the dialog, pane or tab) and run
`wtk check` again, or use the Spy, before concluding the locator is wrong. All relocation searches
of one check run share a ten second budget.

## Ambiguous element

`Home.ok matches 2 elements in Orders. Make its locator more specific.` means the locator matches several controls.
Add a property, scope it with `within=`, or use `index=` as a last resort. See
[strict matching](locators-for-wpf.md#strict-matching).

## Timed out waiting for an element to be enabled or visible

By default (`actionability: strict`) actions wait for an existing element to be enabled and visible
and time out when it never is, with `isn't enabled after 10 s` or `stayed hidden for 10.0 s`. Check
for validation or a busy state, a window or popup covering the control, or an off-screen control in
a container that cannot scroll it into view. Under `actionability: exists` they fail immediately
instead; use `expect(...).to_be_enabled()` or `expect(...).to_be_visible()` to wait explicitly.

## Elevated applications

Windows blocks input and UI Automation from a process with lower privileges. If the application
runs as administrator, run your terminal, VS Code or CI agent as administrator too. In VS Code, the grey shield on
**Launch**, or the button under such an application in the Spy, restarts it as administrator. `wtk doctor`
checks this when the application is running.

## Display scaling (DPI)

WinTestKit is DPI-aware and handles any scale, including mixed scales across monitors. Screenshots
and mouse coordinates are only comparable between machines with the same resolution and scale,
so pin both on CI machines.

## Locked desktop and Remote Desktop

A locked workstation, active screen saver, UAC prompt or minimized or disconnected RDP window makes
UI Automation and input fail. See [CI](ci.md) for unattended setups.

## comtypes cache

`comtypes` generates Python wrappers for the UI Automation type library on first use and caches
them in its package directory. If that directory isn't writable (a system-wide Python), the first
run can fail or be slow; install WinTestKit into a virtual environment. If the cache is corrupt
after an interrupted first run, reinstall `comtypes` in the environment.

## Logs

- Command line: `wtk --log-level DEBUG run`, or set `WTK_LOG=DEBUG` for any process (including
  plain `pytest`).
- VS Code: the **WinTestKit** output channel (**WinTestKit: Show Output**) contains the
  extension's log and the Python server's log. Set `wintestkit.server.logLevel` to `debug` for
  more detail.
- Test output: captured stdout, stderr and logs of each test are in the HTML report and in the Test
  Explorer results.


### Inspector request timing

Set `WTK_INSPECTOR_TRACE` to a writable CSV file path before starting Python to append inspector request timings. Each headerless row contains the UTC completion timestamp, request method, duration in seconds, and outcome code. Request parameters, values, and response contents are never recorded. Tracing is disabled by default.

To print pasteable object-tree labels for the running application, use `wtk inspect --objects`.
Each line shows one label step and its runtime type. Join the indented steps with dots after
`Process("name")` to use the path with `from_label`. Use `--window TITLE` to select a window,
`--depth N` to change the default depth of 8, or `--max-nodes N` to change the default limit of
2000. A final line reports omitted branches when a limit is reached.
