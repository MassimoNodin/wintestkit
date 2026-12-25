# Working with coding agents

Start with the test requirement and look for behavior that already exists. Adding no selectors is a
successful outcome. Run these commands from the test project; `--root DIR` before the command selects
another project. `wtk init --agents-md` optionally adds a pointer to the installed skill and this
guide in `AGENTS.md`. Existing instructions are preserved. `--force` updates only the marked block;
an incomplete or repeated marker is left alone.

## Find and reuse

1. Run `wtk flow list --json` and `wtk find TEXT --intent --json`. Look for a flow or an intent
   that already performs the required action. Listing and searching read source without importing it.
2. Run `wtk describe FILE::Page --json` to see inherited members, mounts, scopes and effective
   selectors. Search selectors with `wtk find --automation-id ID --json`, or use `--name`, `--type`,
   `--page`, `--component`, `--kind`, `--limit` and `--max-bindings`. Filters combine with AND.
   An empty query without a filter is an error. No hits in a complete search describe only the
   indexed source, not every possible dynamic definition.
3. If you need live evidence, put the app in the relevant state and use `wtk inspect --nodes --json`
   with `--window`, `--search`, `--automation-id`, `--name`, `--type` or `--class-name`. Add
   `--objects` for the WPF object tree, including controls without UI Automation peers. Pick a
   result's `ref`, then run `wtk locate --ref REF --json` to find existing definitions and
   `wtk suggest --ref REF --json` for reuse, repair or a verified suggestion. Both import project
   page files and read the running app. They do not edit source or click controls.
4. Prefer an existing intent or selector. Repair a broken root before adding a member. If a member
   is needed, follow the ownership recommendation and extend the nearest suitable component. Add a
   page selector only as a last resort. Review all affected mounts, including unverified ones.
5. Before changing a shared member, run `wtk usages FILE::Page.member --json` and review all affected mounts and callers. After editing, run `wtk check FILE::Page.member --json` for exactly that member, then check
   all other mounts and run affected tests. `check` imports project code and reads the app. It checks
   only the selected member, not its siblings.

Never guess IDs, add sleeps or arbitrary indexes, weaken shared selectors, or create duplicate
windows. A failed or partial lookup does not mean a selector is missing. Inspect the right state,
resolve ambiguity and review diagnostics before editing.

## Calculator: reuse an intent

From `python/` in the repository, these commands work without an app:

```powershell
uv run wtk --root ../examples/calculator-tests flow list --json
uv run wtk --root ../examples/calculator-tests find add --intent --json
uv run wtk --root ../examples/calculator-tests describe pages/standard.py::StandardPage --json
uv run wtk --root ../examples/calculator-tests find --automation-id plusButton --json
```

The page inherits `add` and mounts `operators.plus`; the selector is declared on
`StandardOperators`. A test of addition can use the existing `add` intent without a new selector.
`flow list` also identifies runnable flows; `wtk flow run flows/navigation.py::tour_calculator --json`
executes trusted project code and drives the app. Run it only when that navigation is intended.

## WPF fixture: inspect, locate, suggest and check

Use an isolated copy of `examples/wpf-fixture-tests` as the project, configured for its fixture app.
Start the fixture and show the relevant window. The following PowerShell sequence selects the
existing `FixtureControl`; it uses the reference returned by inspection. Run from the copy's parent
directory with WinTestKit installed:

```powershell
Copy-Item -Recurse wpf-fixture-tests wpf-fixture-work
wtk --root wpf-fixture-work describe pages.py::FixturePage --json
$inspection = wtk --root wpf-fixture-work inspect --objects --automation-id FixtureControl --json | ConvertFrom-Json
if (-not $inspection.complete -or $inspection.results.Count -ne 1) { throw 'Inspect again with narrower filters.' }
$ref = $inspection.results[0].ref
wtk --root wpf-fixture-work locate --ref $ref --json
wtk --root wpf-fixture-work suggest --ref $ref --json
```

Before selecting a reference, confirm `complete` is true and exactly one result was returned.
For this existing control, reuse `fixture_control`. To practice editing the copy without adding a
duplicate selector, add a comment and then validate it. Check the shared component's two mounts
and affected tests too:

```powershell
Add-Content wpf-fixture-work/pages.py '# Fixture control is reused.'
wtk --root wpf-fixture-work check pages.py::FixturePage.fixture_control --json
wtk --root wpf-fixture-work check pages.py::FixturePage.left.suggestion --json
wtk --root wpf-fixture-work check pages.py::FixturePage.right.suggestion --json
wtk --root wpf-fixture-work run
```

For a different observed control, re-inspect and repeat the sequence. If `suggest` recommends an
addition, review its locator, same-target verification, warnings, owning class and mount impacts
before editing the copy; check the new exact member and every affected mount. If the answer is
ambiguous, narrow the window and filters using observed properties. If a root is broken, repair
that root in its owning scope and recheck instead of adding a parallel selector. If a result is
partial, inspect diagnostics and limits, narrow the search or increase a relevant budget, and
repeat. If a reference is stale, expired, recycled or belongs to another window, inspect again and
use the new reference. Never choose the first of several matches.

## Results and limits

Agent JSON commands use one document with `version`, `command`, `status` (`ok`, `empty`,
`partial` or `error`), `complete`, `results` and `diagnostics`. Optional `truncated` explains a
limit, `continuation` gives a way to continue when available, and `error` gives a code and message.
Per-result evidence can be `exact`, `candidate`, `ambiguous`, `unavailable`, `unresolved`, `stale`
or `partial`. Exact means the strict resolver identified the selected control; a candidate alone
does not prove a match. Partial or unavailable evidence cannot prove absence.

Filtered `inspect --json`, `--nodes --json` and `--objects --json` return the agent document with
flat results and ordered ancestors. Unfiltered `inspect --json` retains its nested tree shape;
`--at X,Y` reports a point and ancestors. Coordinates are physical screen pixels. Inspect bounds
the walk with `--depth`, `--max-nodes`, `--limit` and a time budget; narrow the search or repeat
with appropriate limits when truncated. Without `--window`, a filter, `locate` or `suggest` that
finds nothing in the main window searches the app's other windows; `windows` lists those it read. `locate` and `suggest` use `--max-seconds`; pending work
makes their evidence incomplete. `coverage --json` imports pages and reads the app, categorizing
only inspected controls; `--page`, `--ref`, `--objects`, `--depth`, `--max-nodes`, `--budget` and
`--limit` scope or bound it. `--page` and `--ref` still read the whole window before narrowing, so
on a large window a scoped answer can come back partial; raise `--max-nodes` and repeat. Hidden and
unrealized controls are not proof of missing coverage. The title bar, scroll bars and template parts
(`PART_…`) that no definition reaches aren't counted: `leftOut` says how many there are, and `--all`
counts them.

References beginning `wtkref1.` are opaque and expire after 15 minutes. They are validated against
process, window and control identity, including fingerprints; wrong-window, recycled, disappeared
or stale controls are rejected. Re-inspect after navigation or any `flow run`. Do not treat an
editor node ID as a portable reference.

Every command with `--json` prints one document of the same shape: `version`, `command`, `status`
(`ok`, `empty`, `partial` or `error`), `complete`, `results` and `diagnostics`, plus `error` with a
`code` and a `message` when the command could not run. `status` says whether the command finished, not
whether a control was found or a check passed: read `results` and the exit code for that. Output is
JSON only with `--json`, also when it is piped.

Generally, agent commands exit 0 for a completed query, 1 when the control you asked for isn't there
or something else failed, 2 for invalid targets or usage, 3 for an unavailable app or environment and
4 for an internal error. `locate`, `suggest`, `coverage --ref` and `inspect` with a filter exit 1 when
nothing matches; offline searches such as `find` and `flow list` exit 0 with an empty list. `check` uses 0
for found, 1 for missing or ambiguous, 2 for invalid target and 3 for an app that is not running.
`flow run` uses 0 for passed, 1 for failure or timeout, 2 for invalid arguments, 3 for no app and
130 for cancellation. A timeout or cancellation stops the separate flow runner. The app stays open and may be mid-flow; the flow is never retried.


## Change impact and hygiene

These commands never edit source. `wtk usages FILE::Page.member --json` reads source without
imports and reports direct and transitive uses, certainty, call chains and affected mounts. A
mount-specific root override can affect only that mount; a shared member reaches all its mounts.
`wtk duplicates --json` compares source selectors in their effective scopes without importing the
project. `wtk duplicates --live --json` imports trusted page code and reads the running app; it
finds definitions resolving to the same control, not proof that deletion is safe. Two single
definitions on one control are a `duplicate` group; a collection that overlaps another definition
is a `containment` group. A WPF object counts through its UI Automation peer, and such groups say
`"identityBasis": "uia-peer"`. Definitions that could not be compared are listed in `exclusions`
with a reason, for example `unavailable` for a WPF object without a peer; check them before
treating a control as defined once.

`wtk lint --json` reads source offline and reports rule IDs, severity and suggested remediation;
`wtk lint --strict` also exits 1 for warnings (errors exit 1 either way). `wtk unused --json` is
an offline, conservative estimate, not permission to delete. Review usages and dynamic access.
Run lint and duplicates after changes, then check the affected mounts and tests.

Computed selector or scope values may be unknown to the static index. Check diagnostics and
`complete`; unreadable source, unsupported dynamic values, limits, unreadable live branches and
pending work can make answers partial. Narrow the search, fix access or increase the relevant
budget and repeat. A partial result cannot establish absence or uniqueness.

## Running flows

`wtk flow list --json` reads source; it does not run a flow. `wtk flow run FILE::name --json`
executes trusted project code once in a separate process and can change the app. Use `--arg
NAME=VALUE` for arguments and `--timeout SECONDS` for a deadline. Timeout or cancellation stops
the runner; the app stays running and may be mid-flow. No automatic retry is made. Sensitive
values are redacted; captured output is withheld when very short secrets cannot be safely
redacted. Defaults of parameters named like passwords, tokens or keys show as `<redacted>` in
`flow list`, `find` and `describe`, and a run that leaves such a parameter at its default withholds
the flow's output. Re-inspect before using earlier refs: a flow changes the navigation token. If recording
the token fails, the result warns that automatic invalidation failed; discard earlier refs anyway.

## MCP for coding agents

MCP is optional. In VS Code, the MCP button in the title of the WinTestKit sidebar (**WinTestKit: Set
Up MCP for a Coding Agent**) shows a prompt for your agent. Copy it into the agent's chat: the agent
installs the server if it is missing, asks which permissions it should have, and adds it to its own
MCP list. The prompt holds the paths of this PC, so keep that entry out of Git.

To set it up yourself, install with `pip install "wintestkit[mcp]"`; add `--pre` while installing a
prerelease. From a project, start `wtk mcp --stdio`; `wtk mcp --stdio --root DIR` selects a
project explicitly. In the client configuration, use the full path of your project's Python, so that
the server is the version your tests use; a plain `wtk` is whichever one is first on `PATH`:

```json
{
  "mcpServers": {
    "wintestkit": {
      "command": "C:\\path\\to\\project\\.venv\\Scripts\\python.exe",
      "args": ["-m", "wintestkit", "mcp", "--stdio", "--root", "C:\\path\\to\\project"]
    }
  }
}
```

The server is part of the `wintestkit` package and reports that version to the client. If the package
is upgraded while the server runs, every tool call answers `restart-required` until you restart it.
Upgrading from VS Code also upgrades the library the server runs on.

With no permission flags, only static read-only tools are available. A trusted project can run
code; this is not a sandbox. `--allow-managed` grants inspection as well as WPF object-tree access.
`--allow-run-flow` requires inspection and `--trust-project`. WPF-backed live operations also
require `--allow-managed`, including when a reference names a WPF control. Without it, definitions
that need the WPF inspector are refused even when the project's own pages or a flow run through
`run_flow` use them: `validate_locator` answers `permission-denied`, `find_duplicates` lists them in
`exclusions` as `permission-denied`, and the other live tools report them as unavailable. With
`backend: auto` every definition in a WPF window resolves through the inspector, so all of them need
`--allow-managed`; with `backend: uia`, or in other windows, definitions are answered as usual.
Tools are exposed only when their required permissions are granted.

| MCP tool | Required startup flags | CLI equivalent |
|---|---|---|
| `describe_page` | none | `wtk describe` |
| `search_definitions` | none | `wtk find` |
| `find_usages` | none | `wtk usages` |
| `find_duplicates` | none; live: `--allow-inspect`, `--trust-project` | `wtk duplicates` / `wtk duplicates --live` |
| `lint` | none | `wtk lint` |
| `list_flows` | none | `wtk flow list` |
| `inspect_window`, `find_controls`, `get_control_properties` | `--allow-inspect` | `wtk inspect` |
| `validate_locator` | `--allow-inspect`, `--trust-project` | `wtk check` for an existing binding; `wtk suggest` for a candidate |
| `list_open_pages` | `--allow-inspect`, `--trust-project` | `wtk check` for a selected page |
| `find_existing_definitions` | `--allow-inspect`, `--trust-project` | `wtk locate` |
| `suggest_locator` | `--allow-inspect`, `--trust-project` | `wtk suggest` |
| `coverage` | `--allow-inspect`, `--trust-project` | `wtk coverage` |
| `run_flow` | `--allow-inspect`, `--trust-project`, `--allow-run-flow` | `wtk flow run` |

The server explains itself to the agent: a short text on where to start, one line about every
argument, and which tools only read. Only `run_flow` acts on the application, so a client that asks
before such a tool asks for that one. A call with a wrong argument answers which one and how to give
it, such as `"target" is missing. Give the page member as FILE::Page.member, such as
pages/main.py::MainPage.save.`

Answers are short by default, so that one look at a window doesn't fill the agent's context. A
control is one line, such as `Button "Save" #btnSave ctl-48d6-264`: its type, name, automation ID,
state and reference. `describe_page` lists each selector and intent on one line in the same way, and
takes a `limit`. An answer stops at 20,000 characters; it is then `partial`, and the diagnostic
`answer-cut` says how to narrow the question. For every property of one control, use
`get_control_properties`. For the whole document that the CLI prints with `--json`, pass
`detail: "full"`.

`sessionRef` identifies a control only in the current server session. The server accepts only
references it issued in this session (a `sessionRef` or the `ref` it returned with one); a
`wtkref1.` ref from `wtk inspect` or an earlier session is `stale`. A portable ref can be passed
between CLI processes and revalidated; neither is a persistent identifier. Every tool takes a
reference as `control`.
`validate_locator` returns a reference when it finds exactly one live control or WPF object, and otherwise sets
`referenceUnavailable`. Both can become
stale before the 15-minute limit after source or application changes. A restart, vanished window,
recycled process or control, or flow navigation requires a fresh inspection.

Calls have a deadline. Cancelling or timing out a desktop inspection stops waiting but the desktop
call can continue; later desktop calls wait for it. A flow runner is stopped on timeout or
cancellation, leaving the app open. Inspect again before continuing. The coding agent writes the
test code; WinTestKit does not edit it.

### Errors and recovery

| Error or result | What to do |
|---|---|
| `permission-denied` | Restart the server with the required flag shown in `error.flag`, if the project and action are trusted. |
| `invalid-arguments` | Correct the arguments that the message names; `error.details` lists each one. |
| `no-project` | Start the server with `--root` and the project's folder. |
| `timeout`, `cancelled` | Wait for any continuing desktop call; inspect again, especially after a flow. |
| `busy` | Wait for the earlier desktop operation to finish, then retry. |
| `shutting-down` | Restart the server and inspect again. |
| `expired`, `stale`, `recycled` | Inspect again in this session and use the new reference. References from `wtk inspect` or an earlier session are `stale` here. |
| `wrong-window` | Select the original window or inspect the intended window again. |
| `ambiguous` | Narrow the window and filters using observed properties. |
| `not-found` | Check the app state, window and filters; inspect again. |
| `partial` | Read diagnostics, narrow the search or increase the applicable limit; do not infer absence. |
| `unavailable`, `app-not-running`, `no-app-configured`, `environment` | Check app configuration, running state, backend and inspector availability. |
| `invalid-target`, `unknown-target`, `not-an-element`, `outside-project` | Choose a valid project-local target of the required kind. |
| `not-runnable` | Choose a runnable flow from `wtk flow list --runnable`. |
| `project-error`, `config`, `failure`, `internal` | Review the reported diagnostic and project configuration; correct the cause and retry. |

## WPF fixture: extend a component

Work in a copy of `examples/wpf-fixture-tests`, with the fixture window showing the target control.
This example describes the decision for an observed control under the right suggestion box; use
its observed filters and the returned ref, not a guessed ID. Replace the angle-bracket
placeholders before running these commands:

```powershell
wtk describe pages.py::FixturePage --json
wtk find suggestion --json
wtk inspect --objects --search <observed-text> --json
wtk locate --ref <ref> --json
wtk suggest --ref <ref> --json
wtk usages pages.py::FixturePage.right.suggestion --json
```

Review the exact matches, root repair candidates, nearest component, and both left and right mounts.
If there is no reusable definition and the verified suggestion belongs on `SuggestionBox`, write the
member in that component yourself, using the observed locator. Check each mount in its visible state,
including any unverified mount, and run the affected tests and hygiene checks:

```powershell
wtk check pages.py::FixturePage.right.suggestion --json
wtk check pages.py::FixturePage.left.suggestion --json
wtk lint --json
wtk duplicates --json
wtk run
```

Replace `suggestion` with the new member name for both checks when extending the component. If a
mount is hidden, report it as unverified and inspect it when visible; do not treat it as a failure or
a confirmed match.
