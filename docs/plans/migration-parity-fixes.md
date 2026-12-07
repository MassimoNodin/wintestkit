# Migration parity fixes from the first production pilot

Status: implemented on `fix/migration-parity` (2026-12-08); see §10 for what was done, what was
measured live and what is still open. Code references in §2-§9 are to `master` at `1c82abcf`
(after #24, the property-list locators).

## 1. Source

A pilot ran WinTestKit 0.3.0rc3 against a production migrated suite and its application, on the
team's own test machine:

- **The suite:** Python flavour, 62 script units, about 17,800 lines, 115 enabled tests. It
  locates objects mostly with `FindChild` (441 calls) and `WPFObject` chains (148); its mapping
  file has 407 objects and 241 aliases. Calls to the source tool's API are concentrated in a page-object
  layer and an assertion wrapper (about 2,850 checks).
- **The application:** a large .NET Framework 4.8 WPF app, 64-bit. It uses a Ribbon, Xceed
  DataGrid and AvalonDock, Infragistics controls, a custom DataGrid, a WindowsFormsHost, Win32
  common dialogs and a second WPF process. Start-up takes 17 s.

**What already works.**
- Install from PyPI and `wtk doctor --agent` pass. The inspector attaches in about 0.5 s with
  Defender and Defender for Endpoint running.
- The importer reads the real mapping file: 35 pages, 401 elements, 24 TODOs.
- 66 object paths taken from the recorded logs resolved with the same steps and ordinals as
  recorded.
- Two ported tests pass, with valid JUnit output. Successful lookups take a median of 0.21 s.

This plan covers what must change in WinTestKit. Porting the suite is out of scope (§8).

## 2. Summary

| # | Fix | Severity | Size | Milestone |
|---|---|---|---|---|
| F1 | Key-string `!` / `~` modifiers are reversed | Blocker | S | rc4 |
| F2 | Elements found from an `App` cannot be walked further | Blocker | M | rc4 |
| F3 | Window nodes do not answer to `ClrFullClassName` | Blocker | S | rc4 |
| F4 | `Window()` steps miss Win32 child windows that UIA hides | Major | M | rc4 |
| F5 | Importer turns the source tool's internal `Id` / `Index` into .NET paths | Major | S | rc4 |
| F6 | Failed lookups and long label chains are slow on large screens | Major | M–L | rc5 |
| F7 | Grid cells cost about 1.2 s each | Major | M | rc5 |
| F8 | Managed calls and writes on nested objects with object arguments | Blocker for 23 of 115 tests | L, or docs only | after measuring |
| F9 | Ambiguity is hidden in `wtk check` and noisy in `find_child` | Major | S–M | rc5 |
| F10 | Launch once and reuse the app across tests | Major | S (recipe) / M (mode) | decision |
| F11 | Unexpected-window handling | Major | M | decision |
| S1–S9 | Small fixes (§5) | Minor | S each | rc4/rc5 |
| R1 | Sign the inspector payload | Adoption | S + certificate | when a certificate exists |
| D1–D8 | Documentation (§7) | — | S–M each | with the matching fix |

## 3. Correctness blockers (rc4)

### F1. Key-string modifiers are reversed

**Evidence.** In migrated suites `^` is Ctrl, `~` is Alt and `!` is Shift. The pilot suite closes
the application with `~[F4]`, and the recorded log confirms a graceful close. It extends a
multi-selection with `![Down]` and uses `[Hold]![F5]` as a held-modifier shortcut. WinTestKit
would send Shift+F4, Alt+Down and Alt+F5 without any error.

**Cause.** `_PREFIXES = {"^": 0x11, "!": 0x12, "~": 0x10}` in `python/src/wintestkit/keystrings.py:31`.
The tests encode the same mapping (`python/tests/unit/test_migration_keys.py:24-42`), and so do
the docs:
- `docs/guide/actions-and-assertions.md:151`, whose example `~1` means Shift+1;
- `docs/guide/migrating-existing-suites.md:249-262`;
- the skill reference `api.md`, in three copies synced by `scripts/sync_skill.py`.

**Fix.**
- Map `~` to `VK_MENU` and `!` to `VK_SHIFT`, and correct the tests, tables and examples.
- Before changing it, also confirm the capital-letter rule. The source tool types capital
  letters with an implicit Shift, while the guide says `^A` equals `^a`
  (`migrating-existing-suites.md:257`).
- Mark the change as breaking in the changelog: strings written to the current docs change
  meaning.

**Done when** `to_keys("~[F4]") == "Alt+F4"`, `to_keys("![Down]") == "Shift+Down"`, and
`[Hold]![F5]` holds Shift.

### F2. Elements found from an `App` cannot be walked further

**Evidence.** `find_child(app, …)` is the pilot suite's main lookup, with about 300 calls:
```python
grid = find_child(app, "WPFControlName", "OrdersGrid", 30)
grid.resolve_once()                   # works
grid.WPFObject("DataGridRow", "", 2)  # InvalidLocatorError: Cannot search WPF objects in this window...
grid.children()                       # []
find_child(app, "WPFControlName", "SomeButton", 20).full_name
# WtkError: ... was not found among its parent's children: it may have moved or closed ...
```
The same element found from its window works. `label`, `full_name` and `parent` fail in the same
way for `find_all_children(app, …)` results and for page elements with `tree="windows"`.

**Cause.** The `App` branch of `finders._search` sets `app_scope=True` but no `window`
(`python/src/wintestkit/finders.py:120-123`). A child step inherits a `within=` link that has no
window, so `Locator.for_uia` raises for `tree="objects"` (`engine/locator.py`, `for_uia`). Label
computation also cannot place the element under its window node.

**Fix.** Carry the window node an app-scoped link resolved in into its descendant links and into
label and parent computation. Either the bound element remembers the window of its match, or
`within=` an app-scoped link searches the object tree of whichever window holds the match.

**Tests.** Desktop tests on the WPF fixture: an app-scoped parent followed by `.WPFObject`,
`children()`, `parent`, `label` and `full_name`, compared with the same chain started from the
window.

**Done when** the results do not depend on whether the first lookup started from the `App` or
from the window.

### F3. Window nodes do not answer to `ClrFullClassName`

**Evidence.**
- The source tool reports a WPF window node with `ClrFullClassName = System.Windows.Interop.HwndSource`.
- The pilot suite's dialog helper, used 58 times across 14 test modules, combines it with the
  node's name:
  ```
  find_child(app, ["Name", "ClrFullClassName"],
             ['WPFObject("HwndSource: SettingsDialogWindow")', "System.Windows.Interop.HwndSource"], 20)
  -> 0 elements match
  ```
- `find_child(app, "ClrFullClassName", "System.Windows.Interop.HwndSource")` also finds nothing.

**Cause.** `_window_node_matches` (`engine/resolve.py:745`) accepts only the type name, the
ordinal and the text, and says "any other managed key cannot match it".

**Fix.**
- Let window nodes match `ClrFullClassName` (`type:FullName`) = `System.Windows.Interop.HwndSource`.
  Keep the `HwndSource: <x:Name>` form for `ClrClassName` and for labels. Confirm what the source
  tool reports as the node's `ClrClassName` before choosing.
- Check that a contradictory combination still raises the documented clash error instead of
  building a locator that can never match.

### F4. `Window()` steps miss Win32 child windows that UIA hides

**Evidence.** Every recorded path into a common file dialog's name box fails:
```
Window("#32770","Open",1).Window("ComboBoxEx32","",1).Window("ComboBox","",1).Window("Edit","",1)
-> the parent has no windows of class "ComboBoxEx32"; its children have the types "Button", "ComboBox", "DUIViewWndClassName", ...
```
UI Automation does not show `ComboBoxEx32` as a child. The importer's `tree="windows"` element
finds the same window, so the gap is specific to label steps.

**Cause.** `Window()` steps walk UIA children, as documented in `finders.window` and the
migration guide.

**Fix.**
- Resolve each `Window(cls, caption, index)` step against the direct HWND children in z-order,
  using `uia.win32.child_windows(hwnd, depth=1)` (`uia/win32.py:622`) with the class and caption
  read through Win32.
- Wrap the matched HWND as a UIA element (ElementFromHandle) for actions.
- Keep the 1-based per-class index, and update the guide sentence that says these steps use UI
  Automation.

**Done when** the path above reaches the Edit control on the Windows 10 and Windows 11 Open and
Save As dialogs.

### F5. Importer turns the source tool's internal `Id` / `Index` into .NET paths

**Evidence.** Six imported elements identified by `Id` or `Index` (including two
`WinFormsAdapter` nodes) never match, and the generated file has no TODO for them. Everything
mapped below them fails too.

**Cause.** `name_mapping._NO_EQUIVALENT` (`python/src/wintestkit/name_mapping.py:45`) lists only
`ObjectIdentifier` and `ObjectGroupIndex`. Every other name becomes a bare .NET path.

**Fix.** Treat `Id` and `Index` as source-tool properties: emit a TODO with the value, noting
that a real member of that name must be checked in the Spy. Write a TODO instead of a condition
that can never match.

## 4. Performance and capability (rc5)

### F6. Failed lookups and long label chains are slow on large screens

**Evidence.**
- On screens with grids and a Ribbon (several thousand objects), one 36-step recorded label chain
  that does not resolve took 28.4 s before failing, without any waiting.
- Each step cost about 0.5 s, against 0.04–0.2 s on a simple screen, and the application sat at
  about 90% of one core.
- Replaying six such chains ran for more than 6 minutes.
- Successful single lookups are fine: median 0.21 s, p90 0.51 s.

**Cause.** Not profiled yet. Candidates:
- one agent round trip per step;
- ancestors resolved again for each step;
- failure diagnostics that list children and near misses at every level;
- application-wide walks (`resolve._app_walk`) for deep `FindChild` searches.

**Fix.**
1. Add a large synthetic screen (5,000 or more objects, grids, a Ribbon) to the WPF fixture app.
2. Profile there.
3. Resolve a label chain in one agent request, and stop at the first step that has no match.
4. Compute diagnostics once, for the failing step only.
5. Reuse ancestor results within a single resolve.

**Proposed targets:** a failing 36-step chain fails in under 2 s, and a step costs under 0.1 s on
the synthetic screen.

### F7. Grid cells cost about 1.2 s each

**Evidence.** Reading `DataGridRow` and `DataGridCell` objects through `WPFObject` steps on the
custom DataGrid. The suite's helpers loop over header cells to find a column index, so one
assertion reads many cells.

**Fix.** Add a bulk read: one agent request returns the header and cell texts of a range. Expose
it through the existing grid API (`rows()`, `cell()`, `to_have_rows`) for object-tree grids.
Check virtualised rows.

### F8. Managed calls and writes on nested objects with object arguments

**Evidence.** The suite's main results grid is read and changed through .NET members (names
changed here):
- `GridApi.QueryCellText(1, column, row)`, where `column` and `row` are .NET objects taken from
  `VisibleColumns.Item[i]` and `VisibleRows.Item[i]`;
- rows are toggled with `VisibleRows.Item[i].set_IsIncluded(bool)`.

That is 220 call sites, used by 23 of the 115 tests.

**Cause.** `call(name, *args)` and `set_property(name, value)` (`model.py:1468`, `:1417`) act on
the element itself. Their arguments are limited to text, numbers, booleans, `Null` and `Enum`,
and `get()` returns values, never object references.

**Step 1 (measure).** The pilot did not reach this screen. Check whether the same cell texts can
be read as object-tree elements, using F7's bulk read, and rows selected with ordinary mouse
input. If they can, F8 becomes a documentation item.

**Step 2 (only if needed).** Allow calls and writes on a member path, with object references as
arguments, for example:
```python
col = el.get_ref("VisibleColumns.Item[0]")
row = el.get_ref("VisibleRows.Item[0]")
el.call("GridApi.QueryCellText", 1, col, row)
el.set_property("VisibleRows.Item[0].IsIncluded", True)
```
- The allowlist, redaction, audit and rate limits apply to each path's runtime type.
- Object references are session-scoped and expire with it.
- This needs work in the protocol (`wpf-inspector/protocol`), the agent and the client.

### F9. Ambiguity is hidden in `wtk check` and noisy in `find_child`

- **Hidden.** `wtk check` has an "ambiguous" status (`commands/check.py:23`), but the importer
  writes `index=0` on every element, so it never fires.
  - Fix: have `wtk check` report the match count even when an index picks one ("found, 1 of 3").
  - Alternatively, have the importer write "take the first" in a way `check` can recognise.
- **Noisy.** `find_child` reports each ambiguity twice, through `log.warning` and
  `warnings.warn` (`finders.py:182-183`). It also fires on almost every `WPFControlText` lookup,
  because a control and its own text block both match.
  - Fix: report it once.
  - Do not count a later match that is a descendant of the first match and has the same text.
    The source tool returns the first match in pre-order, so the outcome is unchanged.

### F10. Launch once and reuse the app across tests (decision)

**Evidence.**
- Start-up takes 17 s, which is about 33 minutes per run for 115 tests launched one by one.
- About 25 tests are numbered parts that continue from the previous part's state.
- The suite closes the application after a test only when a flag is set or the app is "dirty".

**Today.**
- `per-session` was removed (`config.py:260`).
- `per-test` attaches to a copy that is already running and never closes it, so a session
  fixture that launches first already gives reuse. This is undocumented and untested.
- The conditional close is the `close_when_done` fixture example in the migration guide.

**Options.**
- (a) Restore a session mode with a close hook.
- (b) Document and test the recipe: a session fixture plus per-test attach plus a conditional-close
  fixture, including the numbered-parts ordering.

Recommendation: (b), unless the reasons for removing `per-session` no longer hold.

### F11. Unexpected-window handling (decision)

**Evidence.** The source project handles unexpected windows by pressing Esc, then Enter, then
closing the window and clicking the focused control. The recorded logs show this firing.
WinTestKit has no equivalent, so actions blocked by a modal window fail.

**Options.**
- (a) A configured, ordered strategy that runs when an action is blocked by a new modal window
  of the application under test, logged as a step.
- (b) A documented hook or fixture only.

Recommendation: (b) first, with a helper that reports which window blocked the action. Add (a)
if several suites need it.

## 5. Small fixes

| # | Fix | Where |
|---|---|---|
| S1 | Accept the `cmp`-prefixed condition names (`cmpEqual`, `cmpNotEqual`, `cmpContains`, `cmpLessOrEqual`, `cmpGreaterOrEqual`, …) | `engine/conditions.py:20` |
| S2 | `from_label(None, 'Sys.Process("x")')` with no further step raises a syntax error; return the `App` | `finders.from_label` |
| S3 | `wtk init` writes `{}` to `wintestkit.yaml`, while the README shows `launch` and `timeout`; write the defaults, commented | `commands/init.py:151` |
| S4 | A window node's `rect` mixes the client origin with the outer size: (0,23,1936×1048) against UIA's (-8,-8,1936×1048) | window-node geometry |
| S5 | Error messages: a missing member gives "no property with that name" without the name or the object; a not-found gives `<anonymous>` and should add the runtime "did you mean" from #24; fix empty segments ("in  in  in Pane"), "have no the searched member", and `to_have_property(<expected>)` without the property name | messages in `inspector/messages.py`, `expect.py` |
| S6 | `PytestAssertRewriteWarning: Module already imported so cannot be rewritten: wintestkit` on every run | pytest plugin import order |
| S7 | The failure artifact `desktop.webp` captures other applications on shared or company desktops; make it opt-in or limit it to the application's windows | report capture |
| S8 | `wtk inspect` shows peers only (unlabelled buttons), and `--managed` prints the root's members (about 17,600 lines) rather than a tree; add an object-tree view with labels, as in the Spy | `commands/inspect.py` |
| S9 | `find_child` / `find_all_children` reject the source tool's positional `refresh` argument (`TypeError`); add `find_child_ex(parent, props, values, depth, refresh, timeout)` | `finders.py` |

## 6. Distribution

**R1. Sign the inspector payload.**
- `wtk doctor` reports "The inspector is a prerelease build and isn't signed."
- `scripts/build_inspector.ps1` already supports `-Sign` with `WTK_SIGN_CERT_THUMBPRINT`, but
  `ci.yml:115` and `desktop.yml:48` build without it, and the release publishes that build.
- Defender did not block it in the pilot, but AppLocker, WDAC and security reviews will.
- **User action:** obtain a code-signing certificate.
- **Then:** sign in the release path, verify signatures in `check_inspector_install.ps1`, and
  update the doctor message.

## 7. Documentation

| # | Change |
|---|---|
| D1 | README install section (`README.md:40-64`) still describes a local 0.1.1 wheel and a "0.1 prerelease". Replace it with `py -3.12 -m pip install --pre "wintestkit[inspector]"`, explain that both packages are pinned to the same exact version, and warn that on machines with the source tool installed `python` on PATH may be that tool's bundled Python 3.11 |
| D2 | Key tables and examples, together with F1 |
| D3 | A table of utilities in plain Python: `aqFile.Exists` / `Compare` (`os.path.exists`, `filecmp.cmp(shallow=False)`), `aqFileSystem`, `aqDateTime` (`datetime`), `aqUtils.Delay`, `Sys.UserName` (`getpass.getuser()`), `Project.Path` (paths relative to the test root), PDF text (`pypdf`), a `Shell.Application` "runas" launch (`App.launch(elevated=True)`), and a Start-menu launch (`apps.launch`) |
| D4 | Project settings and their counterparts: auto-wait timeout, stop on error and on object-recognition error, unexpected windows (F11), rerun count (`pytest-rerunfailures`), picture on error, the execution plan (groups, disabled items, numbered parts, keeping routine names with `python_functions`), stop-test events |
| D5 | Python-flavoured source suites: the guide's examples are JavaScript-style (`p.FindChild(...)`, `true`); show the Python form, the closest to the target |
| D6 | CI: a Jenkins section next to GitHub Actions and Azure DevOps, and the command-line runner flags mapped to `wtk run --junit` and its exit codes |
| D7 | A security note for IT: what is loaded into the application and for how long, the local-only connection limited to the user, what is read or written, allow-listing for Defender, AppLocker and WDAC, and the signing status (R1) |
| D8 | Versioning and support while in release candidates: what may break (#24 did), how breaking changes are announced, exact pins |

**Open decision.** The guide stopped naming the source tool (`9870328d`). Teams searching by that
name will not find the migration guide; decide whether to name it again.

## 8. Out of scope until porting starts

- **A compatibility layer for the source tool's object API:**
  - methods on `App` and elements (`FindChild`, `FindAllChildren`, `Click`, `DblClick`, `ClickR`,
    `Keys`, `SetText`, `Exists`, `WaitProperty`, …);
  - .NET members read as attributes (`el.DataContext.Value`);
  - a `CheckProperty` that takes values;
  - the `cmp*` and `sk*` constants and the `Log` / `Delay` globals.

  In the pilot suite this would save rewriting about 1,480 mechanical lines and about 420 lines
  of member access.
- Problems in the pilot suite itself (a stale mapping of the main window, undefined helpers,
  order-dependent imports, tests writing into checked-in files). These are reported to the team
  separately.

## 9. Verification

After rc4 and again after rc5, repeat the pilot on the team's machine: replay the recorded label
paths, run `wtk check` per screen, run the call-chain trials and the two ported tests. Then cover
what the first pass did not reach:
- the analysis and standards screens (F7, F8);
- web content in the compliance mode;
- the simulator mode and the second application;
- the WinForms chart inside the WindowsFormsHost;
- an elevated launch;
- save prompts;
- large virtualised grids;
- `UIAObject` steps.

## 10. Status (2026-12-08)

All items were implemented on `fix/migration-parity`. They were checked with unit tests (Python,
C#, extension) and with a live re-run of the pilot against the production application, using the
branch's Python package with the published 0.3.0rc3 agent.

| # | Outcome | Live result (pilot application) |
|---|---|---|
| F1 | Done: `~` is Alt, `!` is Shift | `~[F4]` closed the application |
| F2 | Already fixed on master by #24 (a search from the App no longer switches to the UIA form); regression tests added | `label`, `full_name`, `parent`, `children()` and `WPFObject` work on elements found from the App |
| F3 | Done: window nodes match and report `HwndSource` / `System.Windows.Interop.HwndSource`; a search by either exact class returns the window node | The dialog helper's `Name` + `ClrFullClassName` lookup resolves |
| F4 | Done: `Window()` steps and native labels follow the Win32 child-window tree | The recorded file-dialog path resolves to the name box (0.04 s) |
| F5 | Done: `Id` / `Index` become TODOs | 6 TODOs instead of conditions that never match |
| F6 | Done: no UIA scans on success, one walk per failure, bounded diagnostics ranked by x:Name, text and type | Failing 36-step chain 17 s -> 0.1 s (1,442 -> 63 requests); resolving 24-step chain 427 -> 70 ms; deep read 428 -> 72 ms |
| F7 | Not needed: the per-cell cost was F6's overhead | Grid cell read 527 -> 67 ms |
| F8 | Done: object-handle call arguments in the agent; `get_ref`, `ManagedObject`, dotted `call` / `set_property` in Python | `get_ref` works with the old agent; calls with object arguments need the new agent (not yet run live) |
| F9 | Done: `wtk check` shows "1 of N matches; index k picks it"; one ambiguity warning per lookup | Confirmed |
| F10 | Done as a tested recipe (session launcher + `per-test` attach); `per-session` stays removed | Not exercised live |
| F11 | Done: refused input names the window in front (title only for the application's own windows); input to a window disabled by a modal dialog is refused and names the dialog, also an ownerless one | Confirmed for covered and uncovered targets behind an ownerless modal dialog |
| F12 | Done: hidden members resolve to the most-derived declaration (agent) | Needs the new agent (not yet run live) |
| S1-S9 | Done, except: S2 raises a clear error instead of returning the App (return type); S8 counts omitted branches, not every hidden object | S1, S2, S5, S6, S8, S9 confirmed |
| R1 | Done: releases sign when the certificate secrets exist | Needs a certificate (user action) |
| D1-D8 | Done (the naming decision stays open) | — |

**Found by the live re-runs and fixed afterwards** (each confirmed live in a later run):
- `WndCaption`, `WndClass` and `ControlId` in `find_child` were read as .NET paths since #24. They now
  match native windows only (a caption finds the Win32 dialog, not WPF buttons with that text);
  combining them with managed properties is an error.
- A `Name` label value with a wildcard title produced a regex the agent rejects (the suite's
  main-window helper failed); the two ported tests pass again.
- An App-level miss said "index out of range" without candidates.
- Long failure texts repeated themselves: a failing 36-step chain's message went from ~7.4 KB to
  937 characters.
- A click on a window disabled by a modal dialog silently succeeded; it now fails and names the
  dialog, also when the dialog has no owner window.

**Behaviour changes to know when upgrading:**
- An App-level `find_child` counts object-tree levels (rc3 used fewer UIA levels for some searches), so tuned depths may need raising.
- Failure reports no longer include a desktop screenshot unless `screenshots_desktop` is set.
- Key strings swap `!` and `~`.

**Still open:**
- Live runs of the agent-side changes (F8 object arguments, F12, S4 window frame) and of the repository's own live suites. The pilot machine lacks the .NET SDK band that `wpf-inspector/global.json` pins.
- Closest candidates for an App-level x:Name or text typo: the unit tests rank the intended object
  first, but live the named-object query returned 73 objects without the intended one, all scored 0
  (document order). Likely causes to check: the candidates carry no UIA state, so the batched
  x:Name reads are skipped, and the agent query's named filter or traversal covers fewer objects than
  expected. Window-scoped misses list the failing step's siblings correctly.
- Plain `*` / `?` in `find_child` string values stay exact (the #24 decision: regexes, or label chains, for patterns); migrated `FindChild` calls with wildcards need a regex.
- A window node whose root visual is not a `Window` reports the root visual's bounds.
