# VS Code

## WPF inspection

The WPF Spy requires an enabled inspector, a trusted workspace
and consent before attaching to applications other than the configured app under test. Reads can execute target code. See [managed inspection](managed-inspection.md)
for installation, states and risks.

The **WinTestKit** extension (`wintestkit.wintestkit`) adds editor actions, Test Explorer
integration, an **Explorer** for the Page Tree and Flows, and a **Spy** in the bottom panel. It requires VS Code 1.106 or later, the
[Python extension](https://marketplace.visualstudio.com/items?itemName=ms-python.python) and the
`wintestkit` package in the selected interpreter. A guided setup in the sidebar walks you through
choosing the interpreter, installing the package and creating a project (see [Guided setup](#guided-setup)).

The extension starts one Python server per project in the background. The status bar shows
whether the application is running; click it for the same app actions as the application tile's menu
(named after the app, for example **Close calc…**), **Restart Server**,
**Open Last Report**, **Check Environment** and **Show Output**.

## Test Target

### Package compatibility

The extension requires the `wintestkit` release it shipped with, or a later one in the same minor version, and the same RPC protocol. If installed, `wintestkit-inspector` must match the core package. Prereleases are accepted on the prerelease channel; stable releases reject them.

An older, newer or mismatched package blocks Spy and test runs. The sidebar, the setup guide, the status bar and a one-time pop-up all describe the problem in the same short words and offer the same buttons: **Upgrade WinTestKit**, **Install WinTestKit**, **Update inspector**, **Update extension** or **Choose Python**. When the chosen Python is not a virtual environment, other projects may use it too, so the buttons say **(shared)** and **Create .venv for this project** is offered as well: it makes a `.venv` in the project's folder, selects it and installs WinTestKit there. A `.venv` that already exists is used as it is. The versions and the interpreter path are under **Details**. After a manual repair, use **Restart Server**; the status bar says when it is done.
**Update extension**, like **WinTestKit: Check Extension Updates**, asks the Marketplace for the newest version and says whether you have it. **Update** installs a newer one.

### Application controls

The **Test Target** section at the top of the sidebar is a row of tiles for the application under
test. The application's tile says whether it runs. The gear in the sidebar's title bar opens the settings.

When the workspace has several projects, a line above the tiles names the one they are about. It follows
the file in the editor; click it to stay on one project instead, or to follow the open file again. Spy, the
status bar and the commands work with the same project. The choice is remembered for the workspace.

The chevron on the line below the tiles folds them into two rows: the application with its buttons, and
under it the Python version, how many companion processes run and what the Testing tab does. Each part
does what its tile does, and its tooltip has the full names. Right-click a part for its tile's menu. A
package problem keeps its line and button while folded, and the tiles stay whole during the first setup.
When the tiles do not fit a short window they fold by themselves, so that the application's buttons, what
they are doing and why they failed stay in sight. Once you fold or unfold them yourself, your choice counts.

- **Application** (icon and the app's process name, such as `calc`; never its window title). Click it to browse for an executable
  to launch, use a running app (WPF and WinForms apps first, then other apps, and Windows' own windows, editors and terminals last),
  choose its companion processes, or open the settings. The choice is saved to `wintestkit.local.yaml`.
  While tests use the running app, the tile says **● Running** (in green) or **Not running**, and its menu button
  (**App actions**, the ≡ at the tile's right edge) lists, in this order: **Refresh**, **Close calc…**
  (only while it runs; it still warns that closing loses unsaved work), **Restart calc…** (while it runs) or
  **Start calc** (while it does not), **Restart calc as administrator…** or **Start calc as administrator…**, all four only
  when an executable is configured, **Choose another app** and **Companion processes** (only when the project has them).
- **Companion processes** (`app.companions`; see
  [companion processes](running-tests.md#companion-processes)) are listed under the application
  tile, one row each with the program's icon, its name and its process IDs, **Started before the app**
  (that copy isn't part of the app and stays open when the app closes), **Not running**, or
  nothing while the app itself is stopped. Click a row, or **Companion processes…** in the
  application menu, to tick programs from the running ones, including background processes
  without a window; programs already chosen stay listed even when they are not running, and one
  that runs without a window shows its process IDs and **no window**. The choice is saved to `wintestkit.local.yaml`, and removed from
  it when it matches what Git gives. The Project settings page has the same list as
  **Companion processes** in the Application section, with a **Choose…** button that opens the same
  picker and saves to the side the row edits.
- **Testing tab runs** controls tests started from VS Code's Testing tab. Choose **Use the running app**
  or **Start a fresh copy for each test**. The choice is saved in VS Code per project; until you choose,
  the project's `launch` setting applies. Terminal and CI runs continue to use `launch` in project settings.
- **Python interpreter** (first tile, with the package strip under it). Click to choose another interpreter.
  Development builds add a menu button (**Python actions**) with **Dev packages: …** and **Install remote package**
  (or **Install selected wheel**); the grid shows a repair button only when the package is broken.
- **Launch calc**, or **Restart** and **Close** while it runs, when each test starts a fresh copy. With `app.close_existing`, **Launch** first
  closes a copy that is already running, as a test run does. **Close** and **Restart** say so when the app
  stays open, for example behind a save prompt, instead of reporting it closed. When tests use the running app there
  are no Restart or Close tiles (they are in the app tile's menu). If the app is not running the section
  says **calc isn't running. Start it to run tests.** with **Start calc** as the main button and **Refresh**
  beside it. Without a configured executable there is only **Refresh**.

The checkbox with the Windows shield on **Launch calc** and **Restart** chooses whether the app starts as administrator.
While it is on, the tile says **as administrator**. VS Code has to be administrator for that: until then there is only a
grey shield. It turns into a restart icon when you point at it. Click it to restart VS Code as administrator, after a
question. All VS Code windows close and open again, running terminals stop, and Windows asks for permission. After the
restart the checkbox is on; click **Launch** when you are ready. If you choose No in the Windows prompt, VS Code opens
again as it was.

The checkbox is remembered for each project, on this PC only. It also counts for tests that you run from the Testing tab and
that start a fresh copy; runs in a terminal or CI don't read it, and a test that needs these rights asks for them itself
([as administrator](running-tests.md#as-administrator)). While it is off, an administrator VS Code starts the app with
normal rights. **WinTestKit: Launch App as Administrator** starts the app as administrator whatever the checkbox says, and
closes a running copy first. While the app runs, the folded tiles leave the checkbox out.

An app that runs as administrator has the shield after its name. If VS Code isn't administrator, Windows doesn't let
WinTestKit read or close that app: the shield's tooltip says so, and **Restart** and **Close** are grey. Close the app
yourself, or restart VS Code as administrator.

While the app starts, the tile that starts it says **Starting…** and what it waits for: **Starting process**,
**Waiting for app**, then **Waiting for window**. If the launch fails, the reason stays under
the tiles with **Try again** and a **Show output** link; how long it waited is under **Details**. The state updates automatically while VS Code
is focused, and app actions refresh the visible Spy.

## CodeLens

- Above every `Element` and `Window`: **Highlight** raises the control's owning window without activating it, then draws a frame.
  `wtk highlight` and `Element.highlight()` bring the window to the foreground. Highlighting
  supports WPF elements without UI Automation peers. When an element has no on-screen rectangle,
  its nearest ancestor with bounds is outlined and identified. **Check** resolves
  the control and shows the result in the gutter. A failed check becomes an editor warning with
  the full diagnostic (closest candidates and what differs).
- Above every `Page`: **Check all elements in this class** checks the whole page.
- Above every runnable flow (one whose only required parameter is `app`): **Run flow** runs it
  against the running application and shows **Running flow…**, **Flow passed** or **Flow failed**.
  If the application isn't running, you get an error instead of a launch prompt. Flows can take
  minutes; the request waits up to ten minutes.
  When a flow stops, the notice says where and why, for example `tour stopped at line 53:
  print_button wasn't found.`, with buttons that fit the problem: **Open definition** (the page
  that declares the missing element or window), **Open line**, **Start the app** or **Details**.
  Something in the way is named too: `tour stopped at line 53: A window "Print" of Orders.exe is in
  front of the control.`
  The lens reads `Flow failed at line 53: print_button wasn't found` and is followed by **Open
  definition** and **Run again**, and the line itself is marked `✕ stopped here: not found` until
  you run the flow again, edit that file or close it. A flow parameter is checked as you type it, so
  a flow never starts with a value of the wrong type.

Highlight and Check show progress and their latest result directly in the CodeLens: **Highlighting…** /
**Checking…**, then **Highlighted** / **Found**, **Not found**, **3 matches**, or **failed**, with how
long ago that was, such as **Found 12 min ago**. An element that is in another window now says where, such as
**Found in EditCustomer**, and the message has **Move It There** and **Show in Spy**. After the app closes the result also says **app closed**, the mark at the end of the line and the icon in the Page Tree turn grey, and the warning leaves the Problems panel. They stay that way until you check the element again. Testing another app clears the results.
Hover over a result for details; click it again to retry the same action. Highlight and Check keep
separate results, and Check All Elements updates each element's Check result. Results describe the
last attempt, not live app state. They stay when you close, save or edit a file and follow their
element if it moves; they are only cleared by reloading the window or the **Clear checks** icon
in the Page Tree or Flows toolbar. **Check all elements in this class** shows a spinner (**Checking all
elements…**) in its CodeLens and on the page's row in the Page Tree while it runs. The row then says
what was found, such as **12 found**, **2 of 9 not found** or, when locators need different repairs,
**3 of 11 to fix**. The pop-up starts with the same count and says what it is made of.

If the application isn't running, **Highlight** offers to launch it. Turn the CodeLens off with
**Editor > CodeLens** on the Project settings page.

## Element capture hovers

Click an element's **Check exists** CodeLens, or **Check all elements in this class**, to save
a capture of every single element that is uniquely found and safe to capture. Tests, flows and
**Highlight** do not save these images.

Hover over the element's name in its Python declaration to see its saved crop and how long ago it was
taken, such as **Saved** · 12 min ago. **Open full image** opens the crop in VS Code's image viewer; **Show in window**
opens its owning window with the element outlined. Python references also show the capture
when the Python language provider can resolve them to a single element declaration.
Viewing a capture does not contact the application or take another screenshot.

Run **Check exists** again to update an image after the UI or locator changes. A missing
capture shows instructions instead of an image. Legacy automatic test captures are not
displayed; check the element once to replace them. Captures are separate from reports and
remain available with the application closed. See
[Check Element captures](running-tests.md#check-element-captures) for storage and privacy controls.
Selecting an element in **Pages & Flows** opens its source; it does not switch Spy into a
saved/offline mode. Spy remains a live inspector.

## Test Explorer

WinTestKit tests appear in the Testing view, grouped by file, with parameterized cases as
children. Runs stream progress, captured output and failures live; assertion mismatches show an
expected/actual diff. Cancelling a run stops the whole test process tree. Runs of the same project
are queued.

**Run All** also runs when a test file can't be imported: that file gets the error, on the line that
fails, with **Open File** in the notification, and the tests of the other files run. Any number of
tests can be selected; a long selection is passed in a file.

After a run with failures the report opens in an editor panel on its run overview (the failures with
their reasons, every test with its duration, and the run's details), or a notification offers **Open Report**
and **Show Test Results**. **WinTestKit: Open Last Report** opens the latest report later, whether it is
of a run in the Testing view or in a terminal, and also after VS Code was restarted. The panel is
drawn straight from the run's `results.json`, so runs from the Testing view write no `index.html`.
Every run started from the Testing view keeps its own report in `<report dir>/runs/<run time>/`, so older
runs in the Test Results panel still have theirs. Hover over a WinTestKit test row and click
**Open Test Report for This Run** to open that run's report with the clicked test selected.
The Testing sidebar also offers **Open in Report** on hover when a stored report contains the test. It opens the newest retained report
containing that test, even when a newer partial run did not include it. On a file or test group,
it selects a failing test in that group, or the first matching test when none failed.
**WinTestKit: Open Report from a Previous Run…** lists stored runs, passing runs included.
A run's report is deleted when VS Code clears that run. **Clear All Results** also deletes retained
reports and their screenshots/replay frames after an editor reload, closes the deleted report's panel,
and removes its report actions and cached totals. Active runs and other workspaces' reports are preserved.
Terminal-generated reports and exported copies outside those run folders are not deleted. The oldest reports are deleted beyond
**Reporting > Reports to retain** on the Project settings page (default 20). (UI tree diffs, which keep their baselines in the report folder,
need a run from the terminal.)
**Export HTML** in the panel's header (or **WinTestKit: Export Last Report as HTML**) saves the report
as one self-contained HTML file, by default into the report folder where its screenshots and replay frames
are found; if you save it elsewhere, keep or copy the `artifacts` folder with it.
The Test Target section shows the last run's time and totals as a notice with a **View the Report**
link. Close it with the **×**; it also goes when VS Code clears that run's results or the window is
reloaded. Runs from the Testing view record a test replay by default (`--replay on`) unless the project,
the `WTK_REPLAY` environment variable or **Advanced > Additional run arguments** on the Project settings page choose a replay mode; set
`replay: off` in the project settings to turn this off. **Run with recording** keeps only the
replays of failed tests. All new report images use lossless WebP, including replay frames,
failure screenshots and step screenshots; existing PNG reports remain readable.
A test opens on its steps with the failing step selected (the first step for a test that passed), and
the selected step's **Summary**, **Candidates**, **UI Tree**, **Output** and **Replay** are tabs beside
the steps. **Candidates** lists the elements closest to what a failed lookup wanted; when none is close it
says so, and lists a few that were there. For a lookup that matched several elements it is called **Matches**. A source line or picture opened from the report opens as a tab in the report's own editor
group. The report uses the colours of your VS Code theme; a saved report opened in a browser has a
light/dark button in its header and remembers the choice.

### Debugging

The **Debug (no report)** profile in the Test Explorer runs the test under the
[Python Debugger](https://marketplace.visualstudio.com/items?itemName=ms-python.debugpy). Normal
breakpoints work in tests, pages and fixtures. Debug runs raise the default auto-wait to one
hour so a test paused at a breakpoint doesn't time out. Debug runs don't write a
report.

### Duplicate pytest explorer

The Python extension can also discover your tests with pytest, which shows every test twice.
WinTestKit offers to disable the Python extension's pytest discovery for the workspace; keeping
both is supported. Choose **Don't Ask Again** to stop the prompt. Use **WinTestKit: Ask Again About Python Test Discovery** to restore it.

## Explorer

**Test Target** and **Pages & Flows** share one WinTestKit sidebar view. Test Target
keeps at least 120px and Pages & Flows at least 160px; each section scrolls its own
content, and the sidebar scrolls when it is too short for both minimums.
**Spy** opens separately in the **WinTestKit Spy** bottom panel.
The **Page Tree** and **Flows** tabs switch the list, and the selected tab is remembered.

- **Page Tree** shows only pages that are not children of another page at the root,
  with spacing and dividers between root trees. Expand a page to reveal its elements
  and child pages; shared child pages appear under each parent, not again at the root.
  Elements remain nested under their `within` containers.
  Inline actions highlight/check elements or check a whole page; icons show the last check result.
  When pages are defined in more than one folder, they are grouped under a row per folder, such
  as `pages/dialogs` or `pages/components`, with the number of pages in it. Folders start
  collapsed and remember whether you opened them.
- **Flows** lists public, module-level Python functions (including async functions) under
  `flows/` directories, grouped by source file, and by folder when they live in more than one.
  Private helpers and class methods are omitted.
  Flows are ordinary Python helpers, not tests. A flow whose only required parameter is `app`
  (such as `tour_calculator(app)`) has a **Run Flow** button. It calls the flow with the running
  application, shows a spinner while it runs and a pass or fail icon afterwards, and reports an
  exception as a failed run. Flows that need other arguments have no Run button.

Once **Check**, **Check all** or **Highlight** has found an element, its row also has **Find in Spy** (**Spy** in a narrow sidebar). It opens the Spy
with that element selected in the tree. The element is looked up again in the running app, so if it is no longer on
screen a message says so. For a component's row under a page you checked, it is the one that page mounts.

The search box below the buttons searches each tab separately. In **Pages** it finds elements by
their Python name and by the values in their locator, such as an AutomationId; a row found by such a
value shows it. Matching rows keep their contents, and rows above a match open while searching. Press Escape to clear the search. Search
works together with the Open and Unused filters.

### Which pages are open

**Check open pages**, at the top of both tabs, looks once in the running app for every page and
writes **Open now** or **Not open** at the right of its row. A flow says **Ready** when the page it starts
on is open, so you can see which flows you can run from where the app is now. A folder row counts them
(`2 pages · 1 open`), so a collapsed folder still shows where they are. A tick in the tree only ever means
that an element was found. While it runs, **Stop 12/140** shows
progress. Stopping keeps the results so far. Hover a row to see what was found and when.

As results arrive, **Open** appears beside the check. Its count is the number of open pages,
even on **Flows**. Toggle it to show only open pages and flows that start on one. The filter
stays on when you switch tabs. Results are a snapshot: choose **Recheck** after the app moves on. They are cleared when the app closes.

On **Page Tree**, **Find unused definitions** adds an **Unused** filter with a count of possible
matches. Every definition is checked, however large the project; cancel a long scan in its notification.
Use the filter with **Open** to see only those matches on open pages. Choose **Rescan** to
refresh the estimate. In a narrow sidebar, the refresh icons stand in for **Recheck** and **Rescan**.

The **Clear checks** icon on the right clears which pages are open, the **Open** filter and saved **Check
exists** and **Highlight** results. It leaves the unused scan and its filter alone.

A page counts as open when its window is found and so is its anchor: its `root` for a component,
else the first element it declares, else its first mounted component that has a root. A page that
declares nothing of its own, such as one that only narrows a base page, uses its base page's
anchor, so it is open whenever the base page is. Collections (`Elements`) are never anchors,
because an empty list is normal on an open page. A mounted component's row under its page says
nothing of its own.

A page without an anchor is found by its window alone, but only if the page or its base page
declares that window. A class that reuses another page's window (`window = MainPage.window`), or
declares none, says nothing: finding that window says nothing about the class. Base classes that
only hold shared methods are usually written like this. Hover the row to see the reason. If such a
class is a page of its own, give it a `root` or an element to look for.

Each page costs one quick lookup without waiting. A page whose window is closed is answered in a
few milliseconds; a page inside a window that is open but does not show it takes a full search of
that window, which in a large WPF window can take over a second. Pages are checked five at a time,
so Highlight and Check exists still answer between batches.

A flow's start page is read from its code, without running it: a parameter typed as a page
(`def edit(app, page: SettingsPage)`), else the first page class the flow creates, else the first
one a helper it calls creates (a function in the same file or one it imports, two calls deep).
`open_page` in the Calculator example starts on `CalculatorWindow`, and `tour_calculator`,
which calls `open_page`, does too. A flow whose start page can't be read never says **Ready**.

When a flow takes values, **Run** asks for each in turn, with the flow's name, which of them it is
(*select_items (1 of 3): names*) and the first line of the flow's docstring.

Click an entry to open its definition. **Refresh Page Tree** in the sidebar's title reads the pages and flows again.
Entries are grouped by project in multi-project workspaces. Discovery updates while you type
without importing or running your code. Run and debug tests from VS Code's Testing view (Test Explorer).

## Spy

The optional Spy tutorial is a read-only walkthrough. Its example is your app when it is running: the
tree opens at a control that one of your pages defines, or at one with an AutomationId when they define
none. Without a running app the example is the VS Code window. Objects and Selected
object stay fixed while the guide is open. Hover effects, tooltips, scrolling, and tutorial
navigation remain available, but clicks and keyboard actions on Spy controls do nothing.
Normal interaction returns when you finish, close, or skip the tutorial.

Reloading the extension during the optional walkthrough restores it paused rather than replaying
blocking UI. Start it again with **WinTestKit: Start Spy Tour**. Spy never dims itself because
of the setup checklist.

Initialization keeps `pages/main.py` and `MainPage`, but their window targets the application you
configured (or whichever you choose later), not VS Code. Existing page
files are not overwritten. The walkthrough therefore shows the VS Code content pane without a
matching page definition under **Defined in pages**. If the VS Code window or its expected content
pane cannot be identified, the guide explains why instead of choosing another object.

The **Spy** view in the bottom panel, explores the live WPF tree for WPF windows, the live control
tree for WinForms windows (.NET Framework 4.8, .NET 8 and .NET 10; rows read `WinFormsObject("button1")`
and the Properties, Fields and Methods tabs work as for WPF objects)
and the UI Automation tree for other windows. WPF inspection requires an enabled inspector, a trusted
workspace; the configured app under test attaches automatically, while expanding another WPF app requests consent once per process run. Cancelling shows UI Automation children and an Attach action in the window properties. If the agent is blocked, Spy shows the error
and its fix rather than silently falling back to UI Automation. See [Managed inspection](managed-inspection.md).

- Expand windows and controls lazily. Selecting a control inspects it without highlighting.
  For WPF, Spy shows the **object tree**, the tree the Python library's labels are written against: the
  visual tree without the parts a control's template creates and the panels that hold items, whose visible
  descendants move up to the control that owns them, in visual order. A WPF window is a *window node*
  (`WPFObject("HwndSource: <x:Name of the root visual, else its type>", "<title>")`) whose only child is the
  root visual, and each popup is a window node of its own. Win32 windows read `Window("<class>", "<caption>")`.
  Use **Load more** for paged children.
- The box above the tree filters the rows that are loaded. **Enter**, or **Search the whole app** under the
  box, searches every window of the app and its companion processes for a part of an AutomationId, `x:Name`,
  text or type, whatever its case, and lists up to 100 objects with the named objects each one is in. Choose one to open it in the
  tree; **Back to the results** returns to the list. With **Other apps** on, a selected row of another app
  makes that app the one that is searched. WPF and WinForms windows are searched by the inspector, other
  windows and native content through UI Automation, for up to five seconds a window; the list says when
  there may be more. Objects that the app hasn't created yet, such as the content of a tab that was
  never opened, can't be found.
  Native HWND content appears under its WPF host. UI Automation-only elements elsewhere
  outside the WPF visual tree are omitted.
  Use the **Highlight** button in the top-right corner to draw its outline above every
  window. **Bring window to front when highlighting** in **Spy View Options** (off by default)
  also brings the control's window to the front, without
  taking keyboard focus from VS Code when using **Highlight**.
- **Labels are code.** A row's label is exactly what the Python library reads, so anything Spy shows can be
  pasted into code and resolves to the same object. The part every row repeats is dimmed so the name stands
  out. After the label, a control your pages already define shows where, such as `LoginPage.sign_in`. A lone argument is the object's `x:Name`; otherwise the
  label is the runtime type and the text (`WPFObject("Button", "Save")`, with `""` written out for an empty
  text), and an index (`WPFControlOrdinalNo`, the 1-based place among siblings of the same type) is added only when
  the type and text repeat among siblings. An unreadable text (redacted or a throwing getter) is told apart
  by the index alone. The Properties view shows the label as **Label**, the label chain from the process as
  **FullName** (`Sys.Process("app").WPFObject(...)...`, which `from_label` reads back) and the parent's label
  as **Parent**. The actions menu of the Properties view (the three dots) has **Copy label chain**, which
  copies the same chain as `Process("app.exe").WPFObject(...)...`, and **Copy as code**, which copies `from_label(app, '<chain>')`: one
  statement that works with the `app` of any test and gives the same object as the chain.
- **Template parts** (after **Show** in the toolbar, also in **Spy View Options**; off by
  default) shows the full WPF visual tree, template parts and items panels included, to inspect how a control
  is built. Labels read there are dotted and marked "not pasteable": the siblings and ordinals differ from the
  object tree the library searches, so the copy actions are off and the chain is only informative. Turn it
  off to copy labels again. UI Automation and WinForms rows keep their own labels, which the library does not read.
- **Parent boxes** (after **Template parts**, also in **Spy View Options**; off by
  default) outlines the selected object and each of its parents in the application, up to the window, each in
  its own colour with a label on the same colour. The selected object is always red, and the parents' colours
  start again after eight boxes. Selecting another object moves the boxes to it; turning the button off removes them.
  - Objects with the same bounds share one box, and its label lists them from the outermost to the innermost
    (`Border › Grid "Root" › ContentPresenter`). Labels never overlap: when space is short the text becomes
    `Border › … › ContentPresenter`, then `ContentPresenter +2`.
  - In the Spy tree, a square after the name shows the colour of the object's box. Objects that share a box
    have the same colour, and the square's tooltip gives the label in full. While the mouse is over a marked
    row, its box has a thicker outline and a larger label in the application.
  - The parents are the ones in the tree, so template parts get boxes only with **Template parts** on.
    Parents without an area on the screen are left out.
  - The boxes sit on the application's own window: windows in front of it cover them too, and they move and
    minimise with it. They hide while you pick, while tests run, and while the Spy and Properties views are hidden.
  - After scrolling or a layout change inside the application, the boxes stay where they were. Choose
    **Refresh objects** or select the object again to update them.
- **Page boxes** (after **Parent boxes**, also in **Spy View Options**; off by default) outlines every element of
  the open page that your page classes define. Move the mouse into a box to see its name, such as
  `LoginPage.sign_in`, with "Ctrl+Click to open in Spy" beside it. You don't have to choose the page: WinTestKit looks for the pages of the project that are
  open and changes the boxes when another one opens.
  - **Ctrl+Click** a box to select its element in the Spy tree. VS Code comes to the front, and the application
    does not get the click. When elements share a box, the first one in its name is selected.
  - While it is on, a small color box in the button changes the color of the boxes and names (red by default).
  - The line under the toolbar says which pages are open and how many of their elements are on screen, such as
    "LoginPage: 12 of 14 elements on screen". The rest were not found, matched more than one control, or are
    scrolled out of view or hidden.
  - When loading the boxes takes more than a moment, that line and a thin bar above it say how far it is: first how
    many of your pages were checked to find the open one, then how many of its elements were looked for, such as
    "OrdersPage: 23 of 42 elements checked". When several pages open together, it counts the elements of all of them.
    Pages that stay open are not counted: they have their boxes. A small label with the same bar is in the bottom right
    corner of the application's active window, or of its uppermost one while you use VS Code. It goes away
    when the boxes are there, and clicks go through it. It isn't shown when a page you go back to has all its boxes
    again at once, or in a window too small for it.
  - Where boxes lie inside each other, the name is that of the smallest box under the mouse. Elements with the same
    bounds share one box, and its name lists up to three of them. An `Elements` collection gets a box for each match,
    up to 100, named `ResultsPage.rows[0]`.
  - Elements of a mounted component are named after the page that mounts it (`LoginPage.address.street`), and
    inherited elements after the page that is open. A `Window` gets no box.
  - The boxes follow scrolling and layout changes within about half a second. When another page opens, its boxes
    appear a few at a time. In a window with very many controls it can take up to about ten seconds until the page
    is noticed, and longer while nobody uses the application; **Refresh objects** looks at once.
  - After you save a Python file, the boxes show what it defines now.
  - Like the parent boxes, they hide while you pick, while tests run, and while the Spy and Properties views are
    hidden. Only one kind is on at a time: turning on **Page boxes** turns off **Parent boxes**, and the other way round.
- The toolbar starts with **Pick element**, **Refresh objects**, **Collapse all** and, after **Show**, **Template parts**, **Parent boxes**, **Page boxes** and **Other apps**. **Pick
  element** (or `wtk spy` in a terminal): hold **Ctrl** and click a control in the application.
  The picker picks from what the tree shows: only the selected app's windows, or any app's
  while **Other apps** is on. A Ctrl+Click in another app picks nothing and a notification
  offers **Show Other Apps**, which widens the tree and the running picker to every app.
  A control picked in another program gets a suggested window with `process="<program>.exe"`.
  The WPF picker also finds elements without automation peers and popup content; a hit on a part of a control's
  template selects the control that owns it (with **Template parts** on it selects the part). If the tree
  changes during a pick, Spy reveals the closest available row and keeps the picked properties
  visible with a note. Reveal details are recorded in the WinTestKit output channel.
  **Esc** cancels. **Refresh objects** reloads the tree. **Pick element** and **Refresh objects**
  stay in the Spy toolbar.
- **Other apps** switches the tree scope, and the picker's with it. It is on when Spy starts. While your app is
  closed, a line above the tree says so and has a **Start** button.
  Turn it off to list (and pick from) only the current application's windows, followed by those of
  its [companion processes](running-tests.md#companion-processes). With it on, every other
  app's windows come after those. The application's own
  process row carries a tick, a companion's a link icon; hover the icon to read what it means. An object
  that one of your pages defines carries a small Python logo, and its tooltip names the
  definition, such as `LoginPage.sign_in`.
- An app that runs as administrator has the Windows shield after its name. If VS Code isn't administrator, Windows doesn't
  let the Spy read that app: its row starts folded, and opening it, or picking in the app, shows why and a button,
  **Restart VS Code as administrator**. All other apps work as usual.
- In a low panel the filter and the number of loaded objects move up beside the toolbar's buttons, which leaves
  the height to the tree.
- The selected object has one home at a time. While the **Properties** view (in the right sidebar by default) is open, Spy shows only the tree, at full width, and Properties shows the object above its tabs: its name, type and path, **Highlight**, **Defined in pages** (one row per file; click a row to open the definition; in a very large project the first matches show while it still says "Checking your pages…"), the **Suggested locator** with **Copy locator** and **Add to page…**, and a folded **Preview**. When Properties is closed or hidden, Spy shows the same section beside the tree, without the preview and the property tables, and ends it with **Open Properties**; if the view cannot be opened, Spy says so. Switching between the two never reads the object again. A process row has no path, Highlight, definitions or locator; a window row has Highlight and its matching page windows, but no element locator. You can drag the view elsewhere; VS Code remembers its location. If it was showing when you closed the window, it opens again with it, and has an **Open Spy** button until you open the Spy. The **suggested locator** is
  made only when you press **Generate suggested locator**, because it searches the whole window
  for each candidate and can take 20 seconds or more in a large application. A spinner shows
  while it runs, during which Spy cannot do anything else. The result is marked unique, or not
  unique with the number of matches. WPF suggestions are checked for uniqueness and resolved
  back to the selected object. If it fails, the button changes to **Try again**.
- **General** shows available identity, bounds and state. **WPF** shows the CLR type, `x:Name` and dependency properties; **.NET** shows managed members. **UI Automation** shows peer properties where a peer exists, and is the main data source for other applications.
  For UI Automation, **All properties** is one list, sorted alphabetically by name. A property that holds nested
  values, such as `RuntimeId`, `BoundingRectangle` or an element list like `ControllerFor`,
  shows an arrow and a count; click the arrow to open them in place. Nested rows are indented,
  tinted and marked with an arrow, and hovering a row shows its full path (for example
  `ControllerFor › 0 › BoundingRectangle`). Nesting can go several levels deep: a list of
  elements, each element, and the arrays inside it. Opening is remembered only for the
  selected object. UI Automation values are external values, not arbitrary .NET members.
- While Properties is closed, the **Objects** tree takes all the width the **Selected object** pane does not need. That
  pane keeps 260 px, or the width its header and the **Generate suggested locator** button
  measure when a larger font makes them wider. Drag the splitter between them (or focus it and
  use the left and right arrow keys) to give the selected object more room. The width you choose
  is remembered per workspace in VS Code's own storage, never in a project, and is kept within
  the window when it is resized. Double-click the splitter, or press **Home** while it has the
  focus, to return to the default and forget the stored width. When the panel is narrow the two
  panes stack and the splitter resizes their heights, which is not remembered.
- Which rows the Properties view shows when **Show all properties** is off (its Basic view) is
  yours to choose, with one pin per row. Point at a row that is not in the Basic view, or focus
  it, and a pin appears to the left of its name; click it to add the row to the Basic view, in its
  own group and in the group's usual order. A row that is in the Basic view always shows a filled,
  accent-coloured pin, in both views; click it to remove the row, whichever row it is, the
  built-in ones included. **Reset Basic view**, beside the **Show all properties** switch (or the
  **WinTestKit: Reset Spy Basic View** command), restores the default rows. The pins are keyed by
  group and row name, for example `Standard/Enabled`, `.NET/ClrClassName`,
  `Win32 Window/Window Class` or `UI Automation/HelpText`. The extension keeps the list for you;
  it applies to every project and is not written to VS Code settings or a project. At most 256 rows can be
  pinned. Standard, Extended, .NET members, Win32 Window and UI Automation rows can be pinned;
  the rows of bindings, styles, resources and events, the members nested under another value,
  fields and methods have no stable key and have no pin. A pinned UI Automation property is read
  with every selection.
- Spy keeps your selection through a reload. After **Refresh objects**, a server restart, or
  reloading VS Code, it expands the tree down to the object you had selected and selects it
  again. It finds the object by what it is, not by an id that changes on restart: the type,
  automation id, name and class of each object on its route from the window, plus its position
  among its siblings. It will not guess: if several objects fit equally well, or the object has
  closed or changed, a VS Code notification says it could not find it, nothing is selected, and
  the selection is forgotten so the message is not repeated. Changing **Other apps** is not
  a reload and clears the selection as before. The remembered selection is kept per workspace in
  VS Code's own storage, never in a project or its git repository.
- The **Preview** section in Properties starts folded; click it to open or close it, and VS Code remembers your choice. When open it shows
  just the element; **In window** switches to its whole window with the object outlined in red.
  Both fit the same fixed-size frame, however large or small the image, and the choice stays
  while you select other objects. It is a live capture taken when you select the object; the
  window is rendered without being brought forward. Every row has a preview: WPF and WinForms
  objects, UI Automation nodes and native Win32 windows are cropped from their window. A
  top-level window, and a **Process** row (its first titled, not minimized window), is
  shown whole as the element image. Click the image, or the button beside the
  toggle, to open the current view in VS Code’s built-in image viewer for zooming and panning;
  it is the only time an image is written to disk (see below). There is no image
  when the object has no on-screen rectangle, a process has no visible window, or the window is
  minimized, hidden or cannot be rendered; the section then says why, and what to do about it. Opening an image saves it to a private temporary folder, deletes it
  when its editor tab closes and removes the rest when VS Code shuts down; the viewer shows the
  capture at the size sent: the real size of the window or element, and only a capture over 7680 px
  on its longest edge is scaled down. Live previews need `wintestkit` 0.1.1 or newer in the project's
  environment. Unlike saved Check Element captures, a live preview is not screened for sensitive
  controls, so it can show whatever the window shows.
- The **Methods** tab in Properties lists the WinTestKit actions of the selected object and performs them in the
  running application: the play button of a row runs it, with real mouse and keyboard input where a test would use
  them. The object's own actions come first (`type` for a text box, `select` for a list), then those every object
  has. A window has its own list, such as `move`, `resize` and `close`. A row with an arrow has options: the mouse
  button, the position measured from the object's top left corner (its centre when left empty), keys to hold, and
  whether to use the mouse or a UI Automation pattern (**Default** is what your tests use). A name that ends in `…`
  needs a value, so running it without one opens its options. In a list or grid, separate items with commas; a number
  is a position counting from 0, and quotes make it a name (`"2026"`). For `drag_to`, **Pick element** picks the
  object to drop on with **Ctrl**+click, and the selection stays. Unlike in a test, nothing waits for the object:
  when it is disabled, hidden or outside its scrolled area, the row says so and nothing is sent. There is no
  confirmation, one action runs at a time, and none run while tests do. Actions work without the .NET inspector, and
  need `wintestkit` from the same release as the extension or newer in the project's environment.
- **.NET methods**, beside **WinTestKit actions** above that list, shows the methods of the object's .NET type. Each
  parameter has a field under the method, and VS Code asks before it calls one. The methods that set a property
  are folded under **Set a property**, and those that can't be called under **Can't be called from the Spy**.
  Getters are left out, because the Properties tab shows the values. The choice of list is remembered.
- Refresh keeps direct-child loading lazy and coalesces overlapping requests. If a control
  disappears during enumeration, surviving objects remain visible with an incomplete-result
  warning; refresh again when the application has settled.
- **Add to page…** (or **Add to another page…** for an object already defined) inserts the locator into an existing page or a new page file, adds
  imports, reuses an existing element as `within=` when it matches the container, and reveals the
  new line. The change stays unsaved so you can review it.

## Projects

Every folder with `wintestkit.yaml` or a `pyproject.toml` containing `[tool.wintestkit]` is a project, including
nested folders and multi-root workspaces. Each project has its own server, tests and elements.
The guided setup creates the starter files described in
[Getting started](getting-started.md).

With **Show all properties** off, the Properties sidebar shows its Basic view: exactly the rows pinned to it (see above), grouped under **Standard**, **Extended**, **.NET**, **Win32 Window** and **UI Automation**, and only for the rows the selected object has. By default these are Enabled, Height, Name, Parent, Visible and Width, for managed objects the short and full CLR class names, control name and text, and for WPF an ordinal among loaded siblings of the same type and text, and for a control with a window handle its class, control ID, text, handle and styles. With **Show all properties** on, it shows Standard, Win32 Window when available, Extended, an alphabetical .NET member list, Bindings, Style and template, Resources, Events and UI Automation when available. Expanded member values stay beneath their parent. Markers distinguish dependency, attached and static properties. There is no Description section: hover a row's name for a tooltip with what it adds, such as what a Standard row means or a member's declared, runtime and declaring types, and its kind. Fields and methods are grouped by instance or static membership. All section headings collapse, search hides empty sections, and collapsed headings are remembered. Automatic reads retain their five-second per-object budget; choose **Read remaining** to continue reading timed-out rows in batches, subject to the same getter limit. Click a row's name or value to copy it; a small green label beside the pointer says **Name copied** or **Value copied** and fades after about a second, and screen readers are told. Enter or Ctrl+C on a focused row copies its value and puts the label beside the cell. Use the arrow to expand a value, the refresh icon to read an eligible managed member again, or the play icon to read an indexed value or run a method. The actions button beside search offers detach, refresh metadata, and export metadata.

The inspector shows the essential properties first, then fills in the complete UI Automation
property list and supported patterns by itself; there is nothing to click. A control that owns a
window handle (Win32, MFC and WinForms controls, dialogs, top-level windows) also gets a
**Win32 Window** group: window class, control ID, text, handle, decoded window and extended
styles (with the raw values), process and thread, owner and parent, rectangles, visibility, state
and DPI. By default the Basic view shows the class, control ID, text, handle and styles;
with **Show all properties** on, it shows everything, and any row can be pinned to the Basic view. Such controls appear in the tree as `Window("Class", "text", index)`, with only
the arguments needed to tell siblings apart. Locator generation does not block the property display.

## Project Configuration

The **Test Target** section, above the Explorer, shows the application name and executable icon (with a
generic fallback). Use the gear to edit its settings. In multi-project workspaces,
it follows the active source file.
Its first tile is the **Python interpreter** the tests run with (its environment name, such as `.venv`,
and Python version), with a strip under it that says whether `wintestkit` is installed there: a green
version when it is, a red **Install** button when it is not, and an **Update to …** button when the
installed package is older than the one this extension expects. Click the tile to choose another
interpreter, the strip to install or update. If `wintestkit.pythonPath` is set, the tile offers to stop
overriding it.

### Guided setup

WinTestKit stays off in a workspace until you enable it there. Until then the WinTestKit sidebar shows what
WinTestKit is, one **Enable for this workspace** button with what it does, and a card for every project in
the open folders: its name, its folder, the application it tests with that application's icon, and how many
page, flow and test files it has. All of that comes from the files in the folders: no server starts, no
checks run and nothing is changed. Pressing the button starts the guided setup.

The guide is one checklist card in the sidebar, titled **Set up WinTestKit**, with how many of the seven
steps are done (such as `4 of 7`) on the right. The tiles above it stay as they are: nothing is dimmed or
locked. Every step is one row:

1. **Python**: the interpreter the tests run with. Done, it shows its environment and version
   (such as `.venv · 3.13.5`).
2. **WinTestKit**: the package in that Python. After an install the step stays on *Checking that it works…*
   until the checks have looked at it. Done, it shows its version.
3. **This machine can run UI tests**: the environment checks (the same checks as `wtk doctor`).
4. **Project**: **Initialize project** adds pages, flows and a smoke test without overwriting anything.
   Done, it shows the project name.
5. **Application**: *Which app do your tests drive?* with **Browse for .exe** and **Pick a running app**.
   Done, it shows the app's name.
6. **Testing tab runs**: whether tests started from the Testing tab use a fresh copy or the running app.
7. **First launch**: **Launch** (or, when tests use the running app, start it yourself) so WinTestKit can see it.

A step that passed collapses to a tick and its short value. Only the first step that is not done
expands, with a sentence about it and its buttons; the steps after it show an empty circle until their
turn. Until every step is done the checklist has the sidebar to itself: **Pages & Flows** comes back with
the last step, or with **Skip setup**. The card follows what the checks find: fixing a step moves it on, and a step that stops working
opens again. If Python or WinTestKit is the step in
front of you, its row says exactly what the package strip says (the same title, sentence and buttons),
and the versions and paths are under **Details**. **Skip setup** below the rows closes the guide without
doing the remaining steps.

The **Testing tab runs** row shows the current choice and offers **Continue** or the other mode.
The choice affects Testing tab runs; terminal and CI runs use the project's `launch` setting.

Setup never starts the application by itself: **Launch** only runs when you press it.

When every step is done the last row becomes **You're set up** with `7 of 7`, says whether the app is
running (*notepad is running. What next?* or *notepad isn't running yet.*), and offers **Inspect the app**
(opens Spy), **Open tests** (opens the first test file, or the project folder when there is none yet) and
**Hide guide** (the app stays open). The Spy tutorial never starts by itself.

The optional Spy tutorial starts with **WinTestKit: Start Spy Tour**. WinTestKit opens **WinTestKit Spy**
in the bottom panel and moves the tutorial there as a short card that floats over the panel beside the
part it explains. That part is lit, the rest of the panel is dulled, and an arrow points at it. A card in
the sidebar points the way, and **Show tutorial in bottom panel** reveals it again if you switch panel tabs.
Spy's own controls are off until you finish or close the tutorial. Its example is the VS Code window
itself: if another window is in front when the tutorial starts, the card asks you to click in the VS Code window,
and the tutorial goes on by itself.
The tutorial introduces Spy, picking controls, browsing objects and toolbar tools, inspecting
properties, copying locators and adding them to pages, finding existing definitions, organizing
pages and flows, and running tests and reviewing reports. **Back** and **Next** navigate without
changing the project; **Back** on the first card ends the tutorial. **Finish** closes
the tutorial. **Close** at the top of the card dismisses it without disabling WinTestKit. Return to the sidebar
after running a test to see its result and report link in Test Target.

The checklist is for the first setup only. Closing it part way counts as **Skip setup**, and neither
brings it back by itself: **WinTestKit: Open Setup Guide** shows it again, at the first step not done.

After the first setup, a problem shows as one box at the bottom of Test Target, in the same words the
checklist step would use. Its fix is on the tile it is about: **Install WinTestKit**, **Upgrade WinTestKit**,
**Update extension** or **Try again** sits under the Python tile, next to what is wrong; clicking the Python
tile chooses another Python, and clicking the application tile chooses the application again. A problem
with this machine or the project has no tile, so its buttons stay in the box. WinTestKit keeps checking what it set up, so the box appears when
a step that worked stops working (the interpreter is deleted, the package is uninstalled or too old, the
project's files are removed, or the application's executable is gone), and when a step WinTestKit cannot work without was skipped. While a box like
that is about Python, the package, this machine or the project, the sidebar shows only the interpreter
tile and the box. A notification names the problem once. A stopped application is not a problem.
**WinTestKit: Check Setup** looks again on demand.

While the checklist is on screen, a problem shows only at its step, never in a box or under the Python tile
as well.

**Disable for This Workspace** (in the Command Palette, or behind the **…** in the sidebar's title bar) returns the sidebar to the Enable button. The choice is remembered per workspace.

**Before each action, wait until the element** in **Test runs** offers **can be used** (`strict`, the
default) or **is there** (`exists`); see [auto-waiting](actions-and-assertions.md#auto-waiting).

The custom YAML editor is the **Project settings** page. It shows both files at once: values in
Git (the committed `wintestkit.yaml`, or `[tool.wintestkit]` in `pyproject.toml` below it) and
your own values (the ignored `wintestkit.local.yaml`, or VS Code for editor preferences). The
settings are shown at once, grouped as **Application** (starting with **Application executable** and
its **Browse…** button), **Test runs**, **Evidence**, **Reporting**, **Debugging**, **Editor** and
**Advanced**. A line under each setting's name says what it does. The page words choices plainly, such
as **Start a fresh copy** for `per-test`; the files keep their own values. A setting that takes a list,
such as **Companion processes**, has one item per line; **Environment variables** (`app.env`) has one
`NAME=value` per line. The file names in the header open them as raw YAML. The search box at the
top (Ctrl+F) shows only the settings with those words in their name, description, choices or YAML key.
A long path shows its end, and the whole path when you point at it.

**Your own property names** (`property_aliases`) has one `name=property` per line, and **Additional redacted
names** one word per line. For these two, both files count, and yours says **User Setting (Added to Git)**.
**Largest replay (MB)** is in megabytes; the files keep `replay_max_bytes` in bytes.

Each setting has two tabs on the edges of its card: yours (a person) on the left and Git (the Git
logo) on the right. The larger, filled tab is the value in use; an outlined tab holds a value that
is not in use; a dashed tab has no value; a dash means the setting can't be kept there. Under the
name, the setting says where its value comes from: **Follows Git**, **User Setting**, or **User
Setting (Overriding Git)** when yours replaces a Git value. A setting nobody has changed is your
**User Setting · default**; nothing is written to a file until you change it. Repository-only
settings say **Follows Git**, or **Not set in Git** and look faded when Git has no value. Git is
shown in red and your values in blue. When your value is in use, a curved arrow beside the
setting's name is **Return to default**: it puts your value back to the default. Where Git has a
value, yours stays in use at the default; click the Git slot to follow Git instead.

The control edits the side in use, with a red edge when it edits Git and a blue one when it
edits your value. A setting that only has its default is edited as your value (a repository-only
setting, in Git).

- Click the Git slot to follow Git. Your value is set aside, and comes back when you click your slot
  again. When Git has no value yet, it starts from the value in use. You can then edit Git's value
  in the row, which changes it for everyone.
- Click your slot to use your own value on this machine, starting from the value you set aside or
  from the value in use.
- Hover the slot in use to see what removing it leaves in use. Your value is removed at once and
  set aside; a Git value is removed from `wintestkit.yaml` after you confirm. A value from
  `pyproject.toml` or `wintestkit.local.toml` is edited here by setting one in the YAML file above it,
  and removed in that file.

When a slot has nothing to start from, such as the executable, the row waits for you to enter a
value. Emptying a text box removes your value (a list becomes empty); a Git value is only removed with the Git slot. Your
set-aside values are kept by VS Code for this workspace, not in project files.

Git takes the executable as a path relative to the project folder (**Browse…** stores it that way).
An absolute path is accepted too, for example when **Browse…** picks a file outside the project, but
the setting then shows a warning: it only works on machines that have the file in the same place, so
teammates and CI need their own value. The working directory and the personal debugging aids (Flash
elements during test runs, Highlight color and thickness, Slow motion) are yours only. Small
illustrations preview **Input mode**, **What a replay shows**, the replay action color and the highlight
color. Evidence includes **When to take screenshots**, replay recording mode (`replay`), replay FPS (greater
than 0 and no more than 30), what a replay shows (**App window** or **Whole desktop**), and the replay action color,
the outline drawn around the element each action used in the report's replay (blue by default).
Changes wait until you save. While there are any, a bar along the bottom of the page counts them,
for Git and for you (User), with **Discard** and **Save**; **Ctrl+S** also saves. Discard puts both
files and your VS Code settings back as they were. Closing the page with changes still waiting asks
whether to save them. Comments and other settings are preserved. When a save changes the files, the
test server restarts to use them: the page waits behind a **Restarting WinTestKit** card until the
server is ready, or shows **Show log** if it doesn't start. Saving also refreshes the Test Target
section. Invalid settings show actionable errors.

Executable paths, working directories, arguments and viewing preferences are edited in
ignored `wintestkit.local.yaml`; shareable defaults go in `wintestkit.yaml`. Missing files
and ignore rules are created without replacing existing configuration. Files already
tracked by Git are not automatically untracked. Environment and CLI options still override
file settings when running tests. See [configuration](running-tests.md#configuration).

## Extension Settings

| Setting | Default | Description |
|---|---|---|
| `wintestkit.pythonPath` | `""` | Python interpreter to use. Empty uses the Python extension's selection |
| `wintestkit.server.logLevel` | `"info"` | Log level of the Python server |

**Personal preferences:** On the WinTestKit Project settings page, these settings are yours only and saved in VS Code, not in project files. **Editor > CodeLens** offers All, Classes only or Off. **Debugging > Highlight duration (milliseconds)** defaults to 1500 (200-10000). **Reporting** controls **Reports to retain** (default 20) and **Open report on failure** (on by default). **Advanced > Additional run arguments** takes one argument per line (none by default) and is used for Run and Debug. Arguments that change the report or event stream (`--report`, `--no-report`, `--no-html`, `--events` and their `--wtk-` forms) are rejected on the page; if already present, runs ignore them and say so in the run output.

Use **Flash elements during test runs** on the Project settings page (`highlight_actions` in `wintestkit.local.yaml`) to flash elements for VS Code Run and Debug and command-line runs.

The Spy view title bar's **Spy View Options** controls bringing the window to the front when highlighting, template parts, parent boxes, page boxes, objects defined in pages, refresh counts, and reading property values without asking. Turning that on asks you to confirm first; turn it off there or with **WinTestKit: Ask Before Spy Reads Property Values**. The menu also resets Basic view and starts or stops Spy tracing. Existing toolbar toggles still work. Use **WinTestKit: Start Spy Trace…** to choose a file and **WinTestKit: Stop Spy Trace** to stop; tracing stays on across restarts until stopped. Spy keeps your Basic view pins for you, outside VS Code settings and project files.

Choose **Don't Ask Again** on the Python test discovery prompt to remember that choice; **WinTestKit: Ask Again About Python Test Discovery** restores the prompt.

Logs are in the **WinTestKit** output channel (**WinTestKit: Show Output**).

Flows with scalar `str`, `int`, `float`, or `bool` parameters can be run from their CodeLens. WinTestKit
prompts for required values, pre-fills defaults, validates input as a scalar, and skips the run if a
prompt is cancelled. Flow source expressions are never evaluated as input.

The WPF inspector session expires after five minutes without requests. Spy sends a keepalive while Spy or Properties is visible. If a session has expired, Spy attempts to reconnect and restore the selection and open visual-tree branches. Other applications require consent for each process run; attachment errors appear in the tree with a Retry action.

## Sharing diagnostics

Use [Save Diagnostics](diagnostics.md) to review and save a local troubleshooting bundle.
