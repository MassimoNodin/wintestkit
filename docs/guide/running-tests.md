# Running tests

## `wtk run`

`wtk run` runs pytest with the WinTestKit plugin from the project root. It first runs the quick
environment checks of `wtk doctor` (skip them with `--no-env-check`).

```powershell
wtk run                                   # every test
wtk run tests/test_login.py               # one file
wtk run tests/test_login.py::test_valid_login
wtk run -k login -x                       # pytest keyword filter, stop at the first failure
wtk run --lf                              # re-run the last failures
wtk run --launch per-test --timeout 20    # override configuration for this run
wtk run '@selection.txt'                  # the tests and files listed in a file, one on each line
wtk run --junit junit.xml --report out/report
wtk run --replay retain-on-failure --replay-fps 5 --replay-scope window
wtk run -- -p no:cacheprovider --maxfail=3  # raw pytest arguments after --
```

| Option | Meaning |
|---|---|
| `TESTS` | Test ids or paths, or `@FILE`: a UTF-8 file with one on each line, for more than a command line holds |
| `--launch {per-test,attach}` | How to get the application (see below) |
| `--timeout SECONDS` | Default auto-wait |
| `--actionability {exists,strict}` | Before actions, wait for the element to exist, be enabled and be visible (`strict`, default), or only to exist (`exists`) |
| `--app PATH` | Application executable |
| `--input-mode {pattern,mouse}` | Default click strategy |
| `--screenshots {off,on-failure,every-step}` | When to capture screenshots |
| `--highlight` | Flash each element before acting |
| `--slowmo MS` | Pause after every action (for watching a run) |
| `--report DIR` / `--no-report` | Report directory / disable reports and automatic capture artifacts |
| `--no-html` | Write `results.json` but not `index.html` (the VS Code Testing view uses this) |
| `--junit PATH` | Also write JUnit XML |
| `--events URL` | Stream run events (see below) |
| `--replay {off,on,retain-on-failure}` | Record continuous screenshot replays; off by default |
| `--replay-fps FPS` | Sampling rate, greater than 0 and at most 30 (default 15) |
| `--replay-scope {window,desktop}` | Capture the application window (default) or opt into the full desktop |
| `--wtk-ui-tree-diff` | Opt into UI tree diff evidence against prior passing baselines (pytest flag) |
| `-k EXPR`, `-m EXPR`, `-x`, `--lf` | As in pytest |

Plain `pytest` works the same way: the plugin activates in projects with `wintestkit.yaml`
or a legacy `[tool.wintestkit]` table, with matching `--wtk-*` options. Run
`pytest --help` to see them.

## Configuration

Shared settings live in `wintestkit.yaml`; machine overrides live in ignored
`wintestkit.local.yaml`. The Test Target gear opens their custom YAML editor.
Precedence, highest first: CLI, environment, local YAML, local TOML, shared YAML,
legacy `[tool.wintestkit]` in `pyproject.toml`, defaults. Local TOML uses that same table.

Shared `wintestkit.yaml` (commit this):

```yaml
launch: per-test
timeout: 10
actionability: strict
backend: auto
input_mode: mouse
inspector:
  enabled: true
  attach: on-launch
screenshots: on-failure
report_dir: wtk-report
python_paths: ["."]
app:
  process: Orders.exe
  companions: [OrdersViewer.exe]   # optional; see Companion processes
  startup_timeout: 30
  close_timeout: 10
  close_existing: false
  webview_debug_port: 9223   # optional; see WebView2 content
```

`backend: auto` selects the WPF tree for WPF windows and UI Automation for other windows.
The enabled inspector attaches when the first WPF window appears by default; set
`inspector.attach: on-demand` to attach on the first managed query, or `manual` to attach
only when the test calls `app.attach_inspector()`. After a restart it reattaches when the new window is used. Install `wintestkit[inspector]`
or select `backend: uia` to opt out; the agent is then not used at all. Agent failures never silently fall
back to UI Automation. Security software blocking the agent causes WPF tests to fail until
the agent is allow-listed; run `wtk doctor --agent` to diagnose it. Set `backend: uia` to
opt out and use UI Automation. `input_mode: mouse` sends real input by default on both
backends; set `input_mode: pattern` to opt out or override `mode` on individual actions.
`python_paths` lists the folders your tests, checks, flows and the Spy import from, relative to the
project directory; with pages in `src/pages`, use `python_paths: [src]`. The default is the project
directory itself.

A wrong setting stops the run, and the message says which one, where, and what to write instead:

```text
The settings have 2 problems:
- wintestkit.local.yaml, line 3: launch is "sometimes". Use per-test or attach.
- wintestkit.local.yaml, line 4: timeot is an unknown setting. Did you mean timeout?
```

Write Windows paths without quotes or in single quotes. In double quotes, YAML reads `\` as the start
of a special character, such as `\n` for a new line.

Local `wintestkit.local.yaml` (do not commit this):

```yaml
app:
  path: C:/Program Files/Contoso/Orders.exe
  args: ["--no-splash"]
  cwd: C:/Program Files/Contoso
highlight_actions: false
highlight_color: "#FF0000"   # outline colour, quoted because # starts a YAML comment
highlight_thickness: 3       # outline thickness in pixels (1 to 20)
slow_mo_ms: 0
```

Prefer a path relative to the project directory (for example `bin/Debug/Orders.exe`) for `app.path`
in shared YAML. An absolute path there is accepted, but it only works on machines that have the file
in exactly that place, so teammates and CI fail to start the application unless they override it in
local YAML; the VS Code Configuration page warns about it. Keep machine-specific paths in local YAML.
Legacy paths remain supported; move machine-specific ones from `pyproject.toml` to local YAML. Keep secrets out of shared
configuration; `app.env` sets environment variables for the application, as text values, and belongs in local YAML when
one of them is a secret.
Relative paths resolve from the project directory. Environment variables include
`WTK_APP_PATH`, `WTK_LAUNCH`, `WTK_TIMEOUT`, `WTK_BACKEND`, `WTK_ACTIONABILITY`, `WTK_INPUT_MODE`,
`WTK_SCREENSHOTS`, `WTK_SCREENSHOTS_DESKTOP`, `WTK_REPLAY`,
`WTK_REPLAY_FPS`, `WTK_REPLAY_SCOPE`, and `WTK_OBJECT_PREVIEWS`; `WTK_LOG`
sets the log level of the `wintestkit` logger (`DEBUG`, `INFO`, …).
Replay limits are configurable with `replay_max_frames` (default 3000) and `replay_max_bytes`
(default 104857600), including environment overrides `WTK_REPLAY_MAX_FRAMES` and
`WTK_REPLAY_MAX_BYTES`. Capture is best-effort, and a part of a long test is missing past these limits. Window capture
is the privacy-conscious default; desktop capture is opt-in and may include unrelated on-screen
content. Keep tracing off unless needed.

## Launch modes

The `app` fixture provides the application under test:

| Mode | Behaviour |
|---|---|
| `per-test` (default; **Launch for tests** in the Test Target view) | Launch a fresh app for each test and close it afterwards. If an instance is already running, WinTestKit attaches to it for the whole session, says so once in the output, and leaves it running. The report shows the step "Attach to …, which was already open" and says so at a failed test |
| `attach` | Attach to an already running instance (`app.process`, or the exe name of `app.path`); never launch or close it |

WinTestKit never closes or kills an application instance it did not start. To start every test from a
fresh copy instead, set `app.close_existing: true`: a running copy is then asked to close gracefully
(waiting up to `close_timeout`) before the launch. If it does not close, for example because it asks to
save, the run fails with that message and the copy keeps running. Only an instance that WinTestKit
launched is force-killed when its own graceful close is blocked. Every launch passes `app.args`
(record them with `wtk init --app PATH --args "..."`).

`app.webview_debug_port` opens the remote debugging port of the application's WebView2 content for a launch and is the
port `app.web_page()` connects to; see [WebView2 content](webview2-content.md), including its security note.
Further applications of one test (a second app, Notepad) are started in the test with the `apps` fixture; see
[several applications](migrating-existing-suites.md#several-applications-in-one-test).

### Parallel runs

UI tests share one desktop, mouse and keyboard, so run them one after the other. For a project's
other tests you can use `pytest -n` of the pytest-xdist plugin; the report then holds the tests of
all its processes.

### Companion processes

Some applications open part of their UI from a second program: a window that looks like part of
the app but belongs to another .exe. List those programs in `app.companions`, by exe name
(`OrdersViewer.exe`; `OrdersViewer` means the same, paths are refused). They then belong to the
application under test:

- With **Other apps** off, the Spy lists their windows after the app's own and picks from them.
- The Test Target view lists them under the application tile with their process IDs. One that was
  already running before WinTestKit launched the app says **Started before the app**.
- Closing the app (the fixture's teardown in `per-test` mode, **Close** in the Test Target view,
  `app.close()`) asks the companions that are still running to close too. Only the companions of
  an app that WinTestKit launched are killed when they do not close, and copies that were already
  running before that launch are left alone. `app.kill()` kills them with the app.

Companion windows are not searched by a `Window` without `process=`, so a locator never changes
meaning when a companion is added. A page reaches a companion's window by naming its program, as
the Spy's suggested locator does:

```python
# pseudo-code
class OrdersViewerPage(Page):
    window = Window("Name", "Order viewer", process="OrdersViewer.exe")
```

In Python, `app.companions`, `app.companion_processes()` (each name with its process IDs),
`app.companion_pids` and `app.companion_windows()` read them; `App.launch(..., companions=[...])`
and `App.attach(..., companions=[...])` set them.

The Test Target view offers exactly these two choices, and the setting it saves is the only one that decides how the app is obtained: **Attach** (use the app that is
running) and **Launch for tests** (WinTestKit starts the app and closes it when the tests finish).

Override the mode for one test with a marker:

```python
# pseudo-code
@pytest.mark.wtk(launch="per-test")
def test_first_start_shows_the_welcome_page(app): ...
```

### As administrator

A test that needs the application as administrator says so with its marker. A whole file does it with `pytestmark`:

```python
# pseudo-code
@pytest.mark.wtk(elevated=True)
def test_changes_a_machine_setting(app): ...

pytestmark = pytest.mark.wtk(elevated=True)
```

The test run has to be administrator too: start VS Code, the terminal or the CI agent as administrator. Otherwise the test
fails before the application starts, and says so. Windows would ask for permission where no test can answer, and it
doesn't let a program without these rights read or use one that has them.

- Every application that such a test run starts is administrator too, also for tests without `elevated=True`. Runs from VS
  Code's Testing tab follow the checkbox on [Launch](vscode.md#test-target) instead: while it is off, the application starts with
  normal rights, except for tests with `elevated=True`.
- If the application is already open without administrator rights, the test fails and asks you to close it.
- It isn't a project setting, because it depends on the test. Another application of a test takes it from
  `apps.launch(path, elevated=True)`; see [launch variants](migrating-existing-suites.md#launch-variants).

### Resetting state between tests

When WinTestKit launches the application, each test gets a fresh instance. An existing instance is shared, so tests may need a reset. If your application keeps state
outside the process (a database, files, a server), put the reset in an autouse fixture; for
example, using the application's own **File > Reset**:

```python
# pseudo-code
@pytest.fixture(autouse=True)
def reset_app(main: MainPage) -> None:
    """Start every test from a clean app, including any state kept outside the process."""
    main.menu_file.click()
    main.menu_reset.click()
    expect(main.status).to_have_text("Ready")
```

Other options: close open dialogs and navigate home, restore test data through an API or
database, or `attach` to a running app when you need to inspect it by hand.

## Reuse one application across tests

With `launch: per-test` and `app.close_existing: false`, the `app` fixture attaches to an
already running copy and leaves it open. Start and own that copy with session fixtures. The
function fixture starts it again if an earlier test closed it, before `app` is set up:

```python
# pseudo-code
import pytest
from wintestkit import App, load_config

@pytest.fixture(scope="session", autouse=True)
def shared_launcher():
    settings = load_config().app
    assert settings is not None and settings.path is not None
    owned = []

    def ensure_running():
        if not owned or not owned[-1].is_running():
            owned.append(App.launch(settings.path, args=settings.args, cwd=settings.cwd,
                                    env=settings.env, process=settings.process))
        return owned[-1]

    ensure_running()
    yield ensure_running
    for application in reversed(owned):
        application.close(timeout=settings.close_timeout)

@pytest.fixture(autouse=True)
def ensure_shared_app(shared_launcher):
    shared_launcher()
```

The function fixture requests the session fixture as well. Ensure no copy is already running
before the session starts. Use the
[conditional close fixture](migrating-existing-suites.md#closing-an-application) to close a dirty
app after a test; the next test starts a replacement. Keep numbered parts that depend on earlier
state in one file, in order: pytest normally runs a file's tests in definition order.

## Fixtures and markers

| Fixture | Scope | Provides |
|---|---|---|
| `app` | test | The `App` under test, according to the launch mode |
| `page` | test | A factory: `page(MainPage)` returns `MainPage(app)` |
| `wtk_config` | session | The effective `WtkConfig` |

`@pytest.mark.wtk(launch=..., timeout=..., actionability=..., elevated=..., soft=...)` overrides the launch mode,
default timeout or action waiting for one test; `elevated=True` starts the application
[as administrator](#as-administrator); `soft=True` lets the test continue after a failed `expect`
(see [soft errors](actions-and-assertions.md#soft-errors)). For example, `@pytest.mark.wtk(actionability="exists")`
makes actions on disabled or hidden elements fail at once instead of waiting. The marker overrides the project setting for that test, and a test's own marker comes before the one of its class or file;
otherwise actionability follows the configuration precedence above. Use ordinary pytest markers and paths to organize suites (`wtk run -m smoke`,
`wtk run tests/orders`).

## Report

Every run in which a test starts writes `wtk-report/index.html` (or `--report DIR`) and prints its path:

```text
Report: C:/work/orders-tests/wtk-report/index.html
```

A run without tests, for example because nothing matches `-k` or a file can't be imported, says so and keeps the
report of the last run.

The report is a single HTML file that opens from disk without a server. It has summary chips that
filter by outcome, a search box, and per test: the failure message and location, the resolution
diagnostic, every step with its duration (the failed step is highlighted), screenshots, a link to
the UI tree dump and captured stdout, stderr and logs. A failure outside any step, such as an
element lookup or a plain `assert`, is listed as the failed step, and the failure names the line of
your code where it happened and the calls that led there, each with a button that opens it in the
editor. Failure artifacts are stored under
`wtk-report/artifacts/<test>/` (`window.webp`, `tree.txt`, `objects.json`). Set `screenshots_desktop: true` to also capture
`desktop.webp`, which includes all applications visible on the desktop. `window.webp` and step
screenshots show the window the test was using when it failed, else the app's main window, with the
windows it owns on top, such as an open drop-down
list, menu or dialog, as window replays do; where one reaches past that window the picture
grows to include it, and the part no window covers is transparent. The report names the window when it
isn't the main one. A test that fails in a fixture has its pictures and UI tree too. Failure and step
screenshots, like replay frames, use lossless WebP with unchanged pixels and dimensions.
Older PNG reports remain readable. Results are also saved
as `wtk-report/results.json`; `tests.json` beside it lists only the ids of the tests.

`results.json` also says whether the run was complete: `exitCode` is pytest's exit code, `collected` is
how many tests were due, `collectErrors` lists the test files that couldn't be loaded, each with its
message and line, and `stoppedIn` is the test that was running when the run was stopped. Its schema is
[results.schema.json](../../schemas/results.schema.json).

### Tests that run again

`pytest-rerunfailures` runs a failed test again (`wtk run -- --reruns 2`). The report has one entry for
such a test, with the outcome of its last attempt, such as **Passed after 1 rerun**. The overview lists
the tests that passed only after a rerun, and the test's page switches between the attempts, each with
its own steps, pictures, replay and output. In `results.json`, `attempts` holds the earlier ones, oldest
first; the files of later attempts are in `attempt-2`, `attempt-3` and so on inside the test's artifact
folder. The event stream ends an attempt that runs again with `test_rerun` instead of `test_end`.

### WPF objects of a failure

For a WPF application with an inspector session, a failure also saves `objects.json`: the WPF
object tree (the tree `WPFObject` steps and `tree="objects"` locators search) with the rows of your
Spy **Basic view** for every object, such as `WPFControlText`, `WPFControlName`, the label, size
and state. The failing step's **UI Tree** tab shows it as **WPF objects**, marks the object the failed
lookup searched in and the candidates it listed, and shows the selected object's rows. In the file,
`candidates` has the `runtimeId` of each candidate whose object is known, and that object has the same
ID as `r`; in the UI Automation tree, a candidate is only marked when nothing else looks like it.

Runs started from VS Code use your saved Spy Basic view rows; other runs use the default Basic view, or
the JSON list of row keys in the `WTK_SNAPSHOT_PROPERTIES` environment variable. The snapshot reuses the
test's inspector session (it never attaches one), stops after 8 seconds or 3,000 objects and then says it
is truncated, never keeps the text of an object named like a password or secret, and leaves out UI
Automation rows.

`wtk run --no-report` (plain pytest: `--wtk-no-report`) disables automatic failure
and step screenshots, UI tree evidence, replays and saved-object previews, as well
as report output. It does not delete older artifacts, suppress test stdout or
explicit event/JUnit outputs, or prevent screenshots explicitly requested by your
own test code. `--no-html` only suppresses HTML and is not a privacy switch.
With reports enabled, failure capture can include the whole desktop, including
when a failing test has no `app` fixture; keep reports private and review them.

WinTestKit clears only the files it created in the report directory (`index.html`,
`results.json`, `tests.json`, `artifacts/`) when the first test starts, or when a test file can't be
loaded. A run without any result keeps the last report. To regenerate `index.html` from
`results.json`, or open it:

```powershell
wtk report --open
wtk report out/report
```

For external tools that require PNG, import `Path` from `pathlib` and `screenshot` from
`wintestkit.uia`, then explicitly export with
`screenshot.save(screenshot.capture_screen(), Path("desktop.png"))`.

Capture functions return WebP bytes by default. `screenshot.save` writes the format selected by
the `.webp` or `.png` filename extension, converting losslessly when needed.

## Test replay

Record a continuous, timestamped screenshot recording of the app's window, played back in the report's **Replay** tab (the `replay` options control it):

```powershell
wtk run --replay on
wtk run --replay retain-on-failure --replay-fps 5
wtk report --open
```

Or save the settings in shared or local YAML:

```yaml
replay: "retain-on-failure"
replay_fps: 15
replay_scope: window
replay_color: "#0064C2"   # outline colour for each action in the replay, quoted because # starts a YAML comment
replay_max_frames: 3000
replay_max_bytes: 104857600
```

Select a step and open its **Replay** tab, or click the screenshot on its **Summary**, to play the
whole test from that step; the step list follows along as it plays. Playback runs on the
recording's own clock, so the replay keeps the pace of the real run, including waits where the
screen does not change; the speed can be set from 0.5× to 4×. With **Real time** each step's
segment on the timeline is as long as the step took, so the playhead moves at a constant speed;
**Even steps** gives every step the same width and plays each one for a second at 1×. Drag or click
the timeline, or use the arrow keys to move between steps, and Space to play or pause. This is a
visual replay, not an interactive UI Automation snapshot.

The replay also shows what each step did. A click is drawn where it happened, with an outline
around the element it clicked and a label such as **Click**, **Right-click** or **Ctrl+Click**;
drags, scrolls and hovers are drawn the same way. Steps that use no mouse are labelled on the
element they changed: **Expand**, **Select**, **Toggle**, **Set value**, **Press Ctrl+S** or
**Type 6 characters**, **Focus** or **Scroll into view**. The typed text itself is never stored
with the interaction: a key press that types any character, such as `press("h u n t e r 2")`, is
stored only as a count (**Press 7 keys**), and keys pressed in a secret step are left out. Every
interaction of a step is kept, however many there are.

Each interaction is shown against a picture of the screen taken for it: before its input or
pattern call goes out, the action waits until the recorder has taken a new picture, one started
after the action asked, so it shows the element as it was when it was acted on: an item in a list
that has just opened, a menu entry, a field before it was typed into. The picture is taken after
the action has found its element and waited for it to be ready, and before any input is sent.
The interaction is drawn only on that picture, as an outline around its element (a small square
at the point for a click with no element), dashed from the moment it was taken and solid once the
input went out. The caption names the action: **before Click**, then **Click**; when the next
recorded picture (the result) appears, the outline goes and the caption reads **after Click**. Small marks above the timeline show when interactions
happened, and **Interactions** turns them all off. Selecting a step starts the replay at its first
interaction.

When an interaction has no picture of its own, the caption says so and nothing is drawn: the
recorder took longer than 0.25 seconds (0.5 seconds for a whole-screen recording) to take it, the
recording had reached its size limit, or nothing could be captured. The action still runs; a
missing picture never stops or fails a test. After a timeout, later actions don't wait again
until the recorder has caught up. An element a pattern acts on while it isn't visible (an item of
a closed list, or one still sliding into view, for example) is named in the caption rather than
pointed at, and so is an action whose point isn't on any window in the picture. The picture shows what was on the
screen when it was taken: if the application hadn't finished drawing the element yet, the
replay shows that too.

Waiting for these pictures makes each action a little slower while recording: about the time one
capture takes, typically 10–30 ms for a window and 80–100 ms for a whole screen. Rapid sequences
run slightly slower when a replay is recorded than when it isn't.

The arrows beside **Interactions**, or Shift+← and Shift+→, move from one interaction to the next
and stop on its picture. **Slow at actions**, on by default, stops playback for 0.6 seconds on each
interaction's picture once it is on screen, and slows playback near each interaction so that
other short-lived frames stay up for at least 0.3 seconds. While a frame is still loading, nothing
is drawn on it. If the viewer can't play a whole-screen video, the **Replay** tab says why; open
the report's `index.html` in a web browser to watch it.

A step's **Summary** shows the first frame captured after the step ended, labelled **Screen after
this step**. A recording from an older version has no such frame; its picture is the last frame
captured before the step ended and is labelled that way, since it can show the screen before the
step acted.

Recording is off by default for `pytest` and `wtk run` (runs started from the VS Code Testing view
turn it on unless a replay mode is set) and independent of the existing screenshots setting. A background
worker targets 15 frames per second, plus a picture before each action and one shortly after it. It keeps
only changed frames as lossless WebP images (`replay/*.webp`), preserving their original pixels
and dimensions. Whole-screen recordings are saved as H.264 video instead (`replay/*.mp4`), made
with the encoder built into Windows, because a whole screen takes far longer to save as a
picture. A new video file starts when the screen size changes. When Windows has no H.264 encoder
(N editions without the Media Feature Pack), or the screen is larger than 4096 × 2304 pixels,
whole-screen frames are saved as WebP images too. Older PNG recordings remain readable; failure
and step screenshots also use WebP.
The worker drops missed sampling ticks rather than building a queue. At the per-test frame or
byte limit a window recording removes its oldest pictures, because a test fails at its end; a
whole-screen recording stops. A video's size is only known about a second behind, so a
whole-screen recording can pass the byte limit by about a second of video. The report says
which part of the test is missing, and which setting to raise.
Capture failures do not change the test outcome. Passing and skipped replays are deleted in
`retain-on-failure` mode; failed tests and setup/teardown errors retain them.

Window mode renders the application's main window, and the windows it owns on top of it, without
copying overlapping desktop windows. Owned windows include open drop-down lists, menus, tooltips
and dialogs. Each window is rendered on its own, so another application's window that covers the
app never appears. When a popup reaches past the main window, the frame grows to include it, and
the part no window covers is left empty. The player keeps the window in place while that happens.
Minimized or closed windows may have no frames, and applications that do not support window
rendering can produce blank frames. A window that the main window doesn't own, such as a second
top-level window, isn't included. Choose `--replay-scope desktop` explicitly when you need to see
everything on the screen and focus changes. That records the entire virtual desktop, including
other applications, and on a large or high-resolution desktop it records fewer frames per second,
because copying the whole screen takes longer. All replays can contain visible
passwords or other sensitive data; screenshot pixels are not redacted. Review artifacts before
sharing them. `--no-report` disables recording. Copy the whole report directory, including
`artifacts/`, when moving or sharing a recording; `wtk report` can regenerate the player from
saved results but cannot create frames for an older run.

## Check Element captures

Click a declared element's, collection's or window's **Check exists** CodeLens in VS Code to save
two images after a successful lookup: a clean crop and its owning application window with the
object outlined in red. Only that object is checked and captured. Test runs, flows,
discovery, Spy inspection, **Highlight**, and whole-page checks do not update these images.
Hover over the name in Python to see the saved crop and its age, with links to open the full
crop or the element in its window. After a failed check or highlight, the hover folds the picture and offers
**Show saved picture** instead. In the Page Tree, select an element and open **Preview** to
see its saved crop; the panel starts folded and remembers your choice. Viewing an image never
takes another capture. When there is no picture, the hover and the Page Tree panel say why: the last
check didn't find the element, the picture couldn't be saved, or none was taken yet.

- **Windows:** the crop is the whole window and the context is the same window without an
  outline, so **Show in window** is not offered. Password and sensitive controls are blacked
  out in both images (a window is never saved when its controls cannot all be checked).
- **Collections** (`Elements`): the first match is captured, with its window context outlined.
  The manifest records the match count (`matchCount`) and the editor says the image is the
  first of N matches. Item-index locators (`rows[2]`) are not captured.

Capture is best-effort and never changes the check result. Password or sensitive targets,
unavailable windows, and untrustworthy or partially visible bounds are skipped. Capture uses
the owning window rather than a desktop screenshot, without bringing it forward. It may be
unavailable for applications whose windows cannot be captured reliably.

A bounded privacy scan checks the target subtree and skips sensitive targets. Recognized password
and sensitive controls are blacked out in the window image. For a window of an application with an
attached .NET inspector, the inspector finds every WPF `PasswordBox` in the window and that is
sufficient for the context image; the UI Automation scan for sensitive names then blacks out what
it finds within its budget (4096 elements or 4 seconds) without dropping the context when it runs
out. Without an inspector the whole-window UI Automation scan must finish within that budget, or
the saved context is limited to the element crop. The latest skip or context limitation is logged
and stored in `status.json`; the editor displays the reason when no capture exists. WPF elements
without an automation peer can be captured using their inspector bounds. These checks cannot detect
all secrets in application pixels. Derived grid rows and cells do not replace the declared grid image.

The latest published pair and its manifest live under `object-previews/` in the project root,
keyed by the declaring page member. This is separate from `wtk-report/`: clearing reports
does not remove saved-object images. Copy this directory with the page source when moving or
sharing the project. A new capture deletes the pair it replaces; one an open reader still holds
is removed the next time that element is captured.

Images can contain sensitive application data, including other controls in the window image.
Review them before committing or sharing the project. Disable future capture in shared
`wintestkit.yaml` or machine-specific `wintestkit.local.yaml`:

```yaml
object_previews: false
```

The environment override is `WTK_OBJECT_PREVIEWS=false`. Disabling capture does not delete
existing images; remove `object-previews/` separately if they must not be retained.

Whether the images are committed is one decision for the whole repository, so it lives only in
the shared `wintestkit.yaml` (a machine's own file cannot change it) and stays off until
`object_previews` is on:

```yaml
object_previews: true
object_previews_share: true   # default false
```

With `object_previews_share` off, WinTestKit adds `object-previews/` to `.gitignore` the first time
it saves a capture, so images stay on each machine. Turning it on removes that exact line (a rule
you wrote differently, such as `/object-previews/`, is left alone and must be removed by hand).
Images Git already tracks stay tracked when sharing is turned off; run
`git rm -r --cached object-previews` to stop tracking them. In VS Code, **Share Check Element
captures in the repository** is under Evidence on the Project settings page. It is kept in Git only,
and is disabled until **Save Check Element captures** is on in Git (or left at its default).

A failed check or skipped capture keeps the previous pair. Treat it as a saved reference,
not proof of the current UI. Run **Check exists** again after changing a locator or screen.
Older automatic test captures are ignored by the hover until an explicit check replaces them.

## UI tree diff evidence

Enable with `pytest --wtk-ui-tree-diff`. On successful tests, WinTestKit captures a bounded main
window tree and keeps one baseline per test ID and configured app target. Later failures for that
same pair write a text diff to `tree-diff.txt` in the test's artifacts and record it as `treeDiff`
in `results.json`; the HTML report does not display it. Baselines are capped at 512 KiB each, and
after each run those that no passing test renewed for 30 days are removed, except the newest 500.
Screen coordinates are removed before comparison; names, AutomationIds, classes, and hierarchy
remain.

Capture is disabled with `--wtk-no-report` or `--wtk-screenshots=off`, and is opt-in by default.
Baseline capture and writes are best-effort, so they do not fail a passing test. Keep the local
report directory private: tree text can contain application labels or identifiers.

The comparison covers the bounded main window, not a selected failing container. It requires a
prior passing run of the same test and target and is a structural text diff, not a semantic or
visual assertion. There may be no useful diff when a test has no `app` fixture or the UIA tree is
unavailable.

## Comparing UIA and auto runs

To check that a suite behaves the same on both backends, run it twice from the suite project
directory with identical tests and configuration.
Use an unlocked, awake display and keep the desktop free; ensure security software permits the
inspector agent, and check prerequisites with `uv run wtk doctor --agent`. Keep both reports
outside the test tree or in separate directories: a run replaces owned files in its report directory.
In PowerShell:

```powershell
$env:WTK_BACKEND = "uia"
uv run wtk run --report .wtk-uia --replay retain-on-failure
$env:WTK_BACKEND = "auto"
uv run wtk run --report .wtk-auto --replay retain-on-failure
Remove-Item Env:WTK_BACKEND
uv run wtk compare .wtk-uia/results.json .wtk-auto/results.json --baseline-uia
```

`WTK_BACKEND` overrides local and shared configuration for each process. Preserve any prior value
and restore it instead of removing it if needed. A failing UIA run is expected when tests use
managed property names. `--baseline-uia` marks the `InvalidLocatorError` that managed property
names raise under the UIA backend as **expected under uia**; these baseline failures are not auto regressions. Fixes can include them.
Regressions are baseline passes that fail or error in auto and yield exit code 1. Still-failing,
only-in-one, and other outcome changes need review too: a passing exit code alone does not prove
suite parity. Durations show each matched test and wall-clock total; `SLOWDOWN` means at least
50% and one second slower, not necessarily a regression. Use `--json` for machine-readable output.

For a regression, share both `results.json` files, the auto HTML report (`uv run wtk report
.wtk-auto`), and its failure replay and artifacts. Use `wtk check` and Spy to inspect the failing
locator and include the relevant output. Review evidence for sensitive data before sharing it.

## JUnit XML

`wtk run --junit junit.xml` (pytest's `--junitxml`) writes JUnit XML for CI systems.

## Versions and upgrades

While releases are release candidates, minor releases may break APIs. Check the changelog for
entries marked **Breaking**, and pin exact versions in requirements or lock files. Upgrade the
Python package and VS Code extension together; `wintestkit` and `wintestkit-inspector` must match
exactly. The extension checks the installed Python package against its supported version range and
release channel, checks that the inspector version matches, and checks the backend protocol version.
Upgrade with `pip install -U --pre "wintestkit[inspector]"`: without `[inspector]` the inspector stays
at its old version, which `wtk doctor` and `pip check` report.
It reports incompatible versions and suggests an update or compatible package.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | All tests passed |
| 1 | Some tests failed, or a test file can't be loaded |
| 2 | Usage or configuration error |
| 3 | The environment is not ready (see `wtk doctor`) |
| 4 | Interrupted or internal error |
| 5 | No tests were collected |

## Events

`--events` streams the run as newline-delimited JSON, either to a TCP listener
(`--events tcp://127.0.0.1:5000`) or to a file (`--events events.ndjson`). VS Code uses this to
update the Test Explorer live. The events are `session_start`, `collected`, `test_start`, `step`,
`test_output`, `test_end` and `session_end`; their exact shapes are defined by
[`schemas/events.schema.json`](../../schemas/events.schema.json). `session_end` includes the run
summary and the paths of the report and JUnit file.

When an indexed WPF locator requires Python-side filtering beyond the first 200 raw matches,
WinTestKit checks at most 50 more indexed candidates. The inspector protocol has no offset
paging for `findAll`; if this bound is reached, narrow the locator to reduce the candidate set.

### Launchers and shared processes

A launcher may exit after starting another process, or open a new window in an already running
process. `App.launch` and `apps.launch` follow a newly started process with the requested exe
name (use `process=` when it differs from the launcher). If a new window appears in an existing
process instead, `app.new_windows_only` is `True`: window searches and closing are limited to
windows opened after launch, and the shared process is never killed by close. A tab added to an
existing window cannot be distinguished from content that was already there.

Setting `replay_scope: desktop` explicitly records the whole desktop, including other applications.
