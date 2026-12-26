# Changelog

All notable changes to WinTestKit (the `wintestkit` Python package and this extension, which are
sharing a version by default for stable releases) are documented here. Formal Python prereleases use
an explicitly selected, distinct numeric extension version and prerelease channel metadata.
Unreleased changes must be moved to a dated candidate section before a release can pass checks.

## [Unreleased]

- **Page Tree, Flows and Spy, clearer levels:** the dotted lines are gone. Each level is indented further, by the same amount in all three, rows that hold others are bold and, except in light themes, the rest are softer. The parents of the row you point at or select turn blue, up to the top. While you scroll the Page Tree or Flows, up to three parents of the first row in view stay at the top. In the Spy, the name of the process does. Choosing one goes back to it.
- **Spy, fewer rows:** a panel or border without a name that only holds one thing shares its row, as in `Grid › Border › WPFObject("DockPanel", "")`. Click a name in it to select that wrapper; it then gets a row of its own. In the dark high contrast theme the selected row is outlined; before, its text was hard to read on a pale fill.
- **Find in Spy:** it also works when the Spy hasn't been opened yet in that VS Code window, and so does a **Ctrl+Click** on a page box. Before, it waited 15 seconds and said it couldn't find the element.
- **Spy, high contrast:** buttons stay readable while you point at them. Before, the dark theme showed white text on a pale fill.
- **Spy, search the whole app:** type a part of a name, text, AutomationId or type in the box above the tree and press **Enter**. Every window of the app is searched, also the parts the tree hasn't loaded, and each result says which named controls it is in. Choose one to open it in the tree. Before, the box only filtered the rows you had already opened. It needs this version of the `wintestkit` package in the project's Python environment.
- **Elements that moved:** when **Highlight** or **Check** finds an element in another window, the message names the page it is in now and offers **Move It There** and **Show in Spy**. The line above the element and its row in the **Page Tree** say **Found in ControlsPage**. Before, they said "Not found", and only the quick fix under the squiggle knew where it was.
- **Run All with a broken file:** a test file that can't be imported no longer stops the run. The file gets the error, on the line that fails, and the tests of the other files run. A notification names the file and has **Open File**. Before, no test ran, and every test showed the same error.
- **Running many tests:** any number of tests can run at once. Before, **Run All** failed without a message in a project with about 500 tests or more, because Windows limits how long a command can be. `wtk run '@FILE'` reads tests from a file, one on each line.
- **Open Last Report:** it opens the newest report, also after VS Code was restarted and whether the run was started in the Testing view or in a terminal. Before, it said there was no report, or opened an older one from the terminal.
- **Save Diagnostics:** passwords, tokens and keys are removed from every file, also when they are in the app's arguments, its environment, an address or an output line, and every value of `app.env` is hidden. The README in the archive lists what was hidden. Before, only settings with a telling name were.
- **Choosing an app:** **Pick a running app** now makes the Testing tab use the running app, and **Browse for .exe** makes it start a fresh copy, whatever was chosen there before. Before, an earlier choice stayed, so tests started a second copy of an app you had picked because it was running.
- **Commands that led nowhere:** **Check after flow…** and **Sweep project using remembered reach flows** are gone from the menus and the Command Palette. A sweep needs a flow for each page, and nothing led to setting one.
- **`wtk init`:** the starter test works in every case. Without `--app` it takes the window of the app you choose later, and `wtk init --app` can add the app to a project that has none yet. Before, that starter test always failed, also after you had chosen an app. A starter from an earlier version that nobody has edited is replaced.
- **`backend: uia`:** the inspector is no longer attached when the app starts. Before, it was loaded into the app all the same, and where it is blocked or not installed no test could start.
- **`wait_for`:** an unknown state fails at once and lists the states, for example `"gone" isn't a state to wait for. Use "detached".` Before, `wait_for("gone")` passed at once, with the element still on screen.
- **Typing into a read-only control:** `type()` and `clear()` fail and say that the control is read-only. Before, they passed without changing anything. `type(..., keys=True)` still sends the keys.
- **Reports are kept:** a run in which no test starts, such as `wtk run -k` without a match, leaves the last report alone and says so. Before, it was replaced by an empty one.
- **Failures in fixtures:** a test that fails in a fixture after the app has started has its pictures and UI tree in the report. Before, it had none.
- **Failure pictures of a second window:** the picture and the UI tree show the window the test was using, and the report names it. Before, they always showed the main window.
- **Typing into something that isn't there:** when `type()` or `press()` can't find its text box, or the box is hidden, the message names the element, its locator and the closest matches. Before, it only said "Sensitive action failed: notReady (details redacted)", as if it were a password box. The text to type still isn't shown.
- **Windows Store apps:** a click in an app such as Calculator no longer fails with "The mouse is over another window". When something does cover the app, the message names the program.
- **MCP server:** answers are up to 15 times shorter, so an agent keeps more room for its work. Controls and page elements are one line each; `detail: "full"` gives the objects as before. An answer that is still too long is cut, and says how to ask for less.
- **Suggested locator and Add to page:** a slider, date picker, expander, toggle button, menu and other controls get their own class, such as `Slider`. Before, they became a plain `Element`, which can't do what the **Methods** tab offers for them, such as `set_value`. An object chosen in the Spy's **Objects** tree always became one, a button or text box too.
- **MCP server after an upgrade:** the server tells the agent its WinTestKit version. When the package is upgraded while the server runs, its tools now say that it needs a restart, so old and new code don't mix.
- **Upgrading from the sidebar:** the `mcp` and `web` extras are upgraded with the package when they are installed. Before, their libraries stayed at the old version. A `playwright` or `mcp` version you chose yourself is left alone.
- **Spy, actions:** the **Methods** tab in Properties now lists what you can do with the selected object, such as `click`, `hover`, `type`, `select` or `drag_to`, and does it in the running application when you click the play button. The line under the action says what happened or why nothing was sent. An arrow opens its options, such as the mouse button, the position or keys to hold. The list fits the object: a slider has `set_value`, a window has `move` and `resize`. Actions are real and don't ask first, `close` included. The list of .NET methods is still there: choose **.NET methods** above the list, and WinTestKit remembers it. It needs this version of the `wintestkit` package in the project's Python environment.
- **Spy, method arguments:** the arguments of a .NET method or an indexed value are now rows under it, lined up with its name, in place of the form with **Invoke** and **Cancel**. The play button runs it, and so does **Enter**. **Esc** closes the rows. You can have several open at once.
- **Spy, page boxes:** you can see how far loading the boxes is, both when you turn them on and when another page opens. A small label with a progress bar is in the bottom right corner of the app's window, and the line under the Spy toolbar shows the count with a thin bar above it. First your pages are checked to find the open one, then its elements are looked for. Before, that line kept the last page's numbers until everything was found. It needs this version of the `wintestkit` package in the project's Python environment.
- **Clicking something that moves:** a mouse click on a WPF element that kept moving for about 0.7 to 1 second, such as an entry of a list that slides open, no longer fails with "didn't respond in time". It waits up to a second for the element to stop, and says so if it doesn't. Choosing a combo box item with the mouse had the same error when the item showed late.
- **Clicking a control that is scrolled out of view:** without the inspector, a mouse action on a WPF control that a scrolling container hides now scrolls it into view first. Before, the click landed on whatever was at that place and the action passed, because UI Automation reports such a control as on screen. `scroll_into_view()` did nothing for the same reason and now scrolls. If the control can't be brought into view, the action fails and says so. A click with `x` and `y` in a hidden part of an element no longer lands beside it either, also with the inspector.
- **Mouse wheel:** `scroll(n)` now scrolls a WPF control `n` steps. Before, it scrolled one step for any `n`. If a test has a higher number to make up for that, such as `scroll(-20)` for a short way, lower it. The first step also counts when the pointer comes from outside the window. Before, it was lost, so `scroll(-1)` often did nothing.
- **Selecting several grid rows:** with the inspector, `select([...])`, `deselect` and `select(..., add=True)` on a `DataGrid` no longer fail with "Couldn't set the selection" although the rows are selected. It happened when the objects behind the rows have a text of their own, such as records.
- **Spy, Properties:** clicking a button in a row, such as the one that calls a .NET method, no longer does nothing while the application's values are being read. The table was drawn again between pressing and releasing the mouse, so the click was lost.
- **Spy, page boxes:** a click that is sent to the application while **Ctrl** is held no longer opens the page box under it. Only your own Ctrl+Click does.
- **Spy, defined elements:** an element that UI Automation doesn't list, or lists under another id, now has the Python logo and its definitions under **Defined in pages** when your pages define it. That is so for a WinForms control inside a WPF window, some tabs and custom controls, and plain panels. Before, the Spy said "Not defined in any page."
- **While WinTestKit is off:** the Command Palette lists only the commands that work then: **Enable for This Workspace**, **Show Output**, **Save Diagnostics** and **Check Extension Updates**. A command started another way, such as with a keyboard shortcut, says that WinTestKit is off and has an **Enable** button. Before, 31 commands were listed, and most did nothing and said nothing.
- **Projects with only `wintestkit.yaml`:** a folder without `pyproject.toml` is recognised as soon as it opens, with its tests, the lines above the code and the status bar. Before, nothing appeared until you opened the sidebar.
- **Setup, virtual environment:** when the chosen Python is shared by all projects, setup offers **Create .venv for this project** first and **Install into Python 3.14 (shared)** second. The `.venv` is created in the project's folder, selected and gets WinTestKit. Before, setup installed into the shared Python without a word about it.
- **Setup, checklist:** during the first setup **Pages & Flows** makes room for the checklist, and each new step scrolls into view. Before, the current step could be below the edge of the window.
- **Test Target in a short window:** the tiles for Python and the run mode fold by themselves when there isn't room, so **Launch**, its progress and its error stay in sight. They come back when the window is tall enough, and folding or unfolding them yourself settles it. Before, a failed launch in a small window showed nothing.
- **Several projects in one workspace:** a line above the tiles in **Test Target** names the project they are about. Click it to stay on one project or to follow the open file again. The Spy, the status bar and the commands use the same project. Before, the tiles changed with the open file and didn't say so.
- **Spy, low panel:** the filter and the count move up beside the buttons and the tree gets the space. Before, about three rows of it were visible at the default height of the panel.
- **Spy, app not running:** a line above the tree says so and has a **Start** button. Before, the Spy listed your other apps without a word about yours.
- **Spy, Add to page:** the pages that describe the control's window come first, then the pages of the open file, then the others. Before, all pages came in the order of their files.
- **Spy Tour:** when another window is in front, the tour asks you to click in this window and has **Try again**. Before, it showed an internal error. The cards describe what you see, and no longer ask for clicks on controls that are off during the tour.
- **A flow that stops:** the notification and the line above the flow give the reason, such as the window that was in front of the control, and what to do about it. So does `wtk`. Before, they only said the line it stopped at, and the reason was in the log.
- **Results after the app has closed:** the mark at the end of the line and the icon in the **Page Tree** turn grey, and the warning leaves the **Problems** panel. Before, they kept saying "not found" for an app that was no longer there.
- **Comparing matches:** the page says **Showing the first 5 of 29** and **Show all** gets the others, up to 100. **Parent** is now what the match sits in; before, it was the match itself. When the matches have the same values, the page says so and points to a parent or an index. It needs this version of the `wintestkit` package in the project's Python environment.
- **Unsaved files before a run:** the question says how many Python files have unsaved changes. **Cancel** leaves the earlier results alone. Before, it marked the chosen tests as skipped.
- **Earlier runs:** skipped tests are counted in the list of runs and in the sidebar, and only a run in which a test passed gets the tick. Before, a run in which nothing ran had a tick and "0 passed".
- **Project settings:** environment variables of the app (`app.env`) have a row, with one `NAME=value` on each line, and so do the **Web page debugging port**, **Your own property names**, **Longest replay** and **Largest replay**. Before, these five settings were left out without a word.
- **MCP prompt with an old package:** the prompt now upgrades WinTestKit first. Before, it asked for the old version that the sidebar tells you to upgrade.
- **Marketplace page:** the description matches the extension again. Controls that don't exist are gone, and every feature links to its guide.
- **Mistakes in the settings:** `wtk`, the sidebar and the settings page now give the file, the line, the wrong value and what to write, for example `wintestkit.local.yaml, line 3: launch is "sometimes". Use per-test or attach.` A misspelled name gets a suggestion, and all mistakes are listed at once. Before, you got one at a time, without the line, and some messages sent you to `pyproject.toml` although your settings are in `wintestkit.yaml`.
- **Settings files that can't be read:** the message gives the line and the reason. For a Windows path in double quotes it shows the line written correctly. Before, it only said "Could not read wintestkit.yaml".
- **Notices about settings and Python:** a notice closes by itself when its problem is gone. Before, it stayed on the screen until you closed it.
- **`screenshots: off`:** it works without quotes, like `replay: off`. Before, every run stopped with "invalid value False".
- **Importing pages in tests:** the folders in `python_paths`, the project folder if you don't set it, now also count for tests. Before, `from pages.main import MainPage` failed with "No module named 'pages'" in a project without a `conftest.py`, although `wtk discover` and VS Code could read it.
- **`wtk` with the app closed:** the message names the app and says to start it. Only `wtk highlight`, which can start it, mentions `--launch`, and with `--json` every command gives the code `app-not-running`. Before, all of them told you to pass `--launch`, which the others don't have, and some gave the code `environment`.
- **`wtk unused`:** a page's `window` and a component's `root` are no longer listed while their page has another element or is used somewhere. Before, every window was listed, although deleting it breaks the page.
- **`wtk lint` and the other commands that read your code:** in a folder without a project they say `No WinTestKit project here. Run this in your project's folder or pass --root.` and stop with exit code 2. Before, `wtk lint` printed "No lint findings." and passed, so a build step in the wrong folder checked nothing.
- **`wtk inspect`, `wtk locate` and `wtk suggest` with several windows open:** a control that isn't in the main window is searched in the app's other windows too, and a message names the windows that were searched. `wtk inspect` ends with the names of the other windows. A wrong `--window` lists the titles that are open. Before, only the window you used last was searched, without saying which one.
- **`wtk duplicates --live`:** it says how many elements it compared in which window, and why others weren't, for example `21 elements weren't compared because their window wasn't searched; use --window "Settings".` Before, it only said "Analysis incomplete".
- **`wtk coverage`:** the title bar, scroll bars and template parts (`PART_…`) no longer count as controls that you missed, unless you add `--all`. Buttons, boxes and lists come first. The long references are printed only with `--refs`, also by `wtk inspect --nodes`. Before, the list started with the title bar and the window buttons.
- **`--json`:** `wtk doctor`, `discover`, `unused`, `highlight` and `compare` print the same document as the other commands, with the answer in `results`. `wtk discover` and `wtk unused` print JSON only with `--json`. Before, each had a shape of its own, and these two switched to JSON when you piped them.
- **`wtk doctor` with `inspector.redact_names`:** the inspector is no longer called "not ready" when you hide extra names. Before, doctor told you to remove them.
- **An inspector of another version:** the message names both versions and the command, for example `The inspector is version 0.4.0rc5, but WinTestKit is 0.4.0rc6. Run pip install "wintestkit[inspector]==0.4.0rc6".` `pip check` reports it too. Before, you only read that the inspector files were changed and that you should reinstall it.
- **Coding agents (MCP):** every field of every tool is described, a wrong call names the argument and what belongs there, and the tools say whether they only read or can change the app. A flow without parameters needs no `arguments`. Before, an agent only read "Arguments do not match the tool schema" and had to guess.
- **Incomplete runs in the report:** the run overview says `Incomplete run` when a test file couldn't be loaded, with the file and the reason, or when the run was stopped, with the test that was running. Before, such a report said "No failures", and when a broken file stopped the whole run you still saw the report of the run before.
- **Tests that run again** (`pytest --reruns`): a test is one entry, with its last result and its attempts in tabs. The overview lists the tests that passed only after a rerun. Before, each attempt counted as a test, so one failing test with two reruns was shown as three failures.
- **Almost the right locator, in the report:** the Summary asks `Button "Fancy action" has the AutomationId "FancyAutomationId". Did you mean that one?` when one or two letters are wrong. The UI Tree marks exactly the elements that the report lists as candidates, or none if it can't tell them apart. Before, the Summary said "None is close to your locator", and three texts that only looked like a candidate were marked while the right button wasn't.
- **`wtk doctor`, `check` and `highlight`:** they no longer begin with "WARNING … calling thread already uses another COM apartment". Nothing was wrong on your PC.
- **An app that closes during a test:** the next step says so after about 2 seconds, with the exit code: `Orders isn't running any more, so MainPage.save can't be found.` Before, every later step waited its full time and said "Couldn't find the window". An app that handed over to another process, or whose `companions` still run, isn't counted as closed, and an app you attached to is still waited for.
- **An app that hangs:** the message says that the app isn't responding, and the wait takes as long as the timeout says. Before, it said the window was closed, after up to five times the timeout. `exists()` and checks that something is gone no longer pass while the app hangs.
- **An app that quits right after its start:** when it ends with an error code, the start fails after about 2 seconds and names the code. Before, "Waiting for window" stayed until the startup timeout.
- **Failed checks:** the first line has the value the app really had, for example `MainPage.message was "Clicked 1", expected "Saved" (waited 5 s).` You see it in the report's overview, the Testing view and the terminal. Before, it only said that the element "didn't satisfy" the expected value.
- **A wrong column, row or index:** the message says what is wrong, for example `MainPage.grid has no column "Nmae". Its columns are "Name", "Value".`, and a misspelt column fails after 3 seconds. Before, it said the grid couldn't be found.
- **Checks on a password box:** the message says that a password can't be read and what to do. Before, it was only "Sensitive action failed".
- **Mistakes in `expect()`:** `expect(page.message.text)`, `expect(True)` or a control of the class instead of a page object, such as `MainPage.save`, get a message with the right way to write it. Before, it was an internal Python error.
- **Another window in front:** when Windows refuses to bring the app to the front, WinTestKit keeps asking until the timeout ends, then names the program in the way. Before, one refusal failed the test.
- **`secret=True`:** the text is `***` in every file of the report, also in the saved UI tree, the object list and the captured output, and in the terminal. Before, it could be read there when a box still showed it. Pictures aren't changed.
- **Long grids:** `select()` with several rows works in grids with more than 500 rows, and `find_row()` searches up to 10,000 rows, shown or not. Before, the first always failed, although the rows were selected, and the second refused more than 500 rows.
- **Web pages of two apps:** one test can use the web pages of several apps at the same time. Before, the second app failed with "Couldn't start web support".
- **Windows Forms combo boxes:** `ComboBox` works for them: `select()`, `selected`, `items()` and `value`. Before, it said that the control was of the wrong type.
- **Links in WPF apps:** `Hyperlink` can be clicked and scrolled into view with the default backend. Before, the whole project had to be switched to `backend: uia`.
- **`close_gracefully()` and `request_close()`:** they close the first window the app opened, also when another of its windows is in front, and the step names the window. `window=` chooses another one. Before, they closed the window in front, so the app could stay open.
- **Commands start faster:** every `wtk` command starts about half a second sooner, for example `wtk --help` in 0.2 instead of 0.8 seconds.
- **Help texts:** `wtk COMMAND --help` describes every option and what the command is for. Before, most options of `wtk run` and the permission flags of `wtk mcp` had no text.
- **Wrong arguments:** `type(5)`, `click(button="middel")`, `set_date("4 Feb")`, and wrong `Enum`, `Decimal` or method arguments of `call()` say what to write instead, for example `type() needs text, not a number. Write type("5").` Before, they gave raw Python errors, or asked you to report a bug. `click(mode="mose")` now fails too; before, it clicked. `set_date()` also takes a date as text, such as `"2026-02-04"`.
- **Locators that match several controls:** the message names the first three, so you can see what to add to the locator. Before, it gave only the number.
- **Text of a grid row:** `find_row(...).text`, and `to_have_text` on a row, give its cells, such as `A-1001 | Open | 12`. Before, they often gave only the .NET type of the row.
- **`ComboBox.value`:** a combo box that can't be typed in gives its selected item. Before, it failed with "Value pattern is unavailable".
- **Messages that name the setting:** when `backend: uia` or `actionability: exists` is the reason for a failure, the message says so, and `set_property` names the entry to add to `inspector.writes.allow`. A failed lookup in the window of a companion program names that program. Before, it named the main app.
- **`wtk check`:** a control of another type than declared is marked `⚠`, like a locator that matches several controls. Before, it had the same `✗` as a missing one.
- **Parallel test runs:** with `pytest -n`, one report has the results of all workers. Before, each worker overwrote the report of the others.
- **An app that is already open:** the console and the report say when a test used a copy of the app that was already open, instead of a fresh one.
- **Crashed apps:** when the app closed during a test, the console says in one line that there is no picture of the failure, and the failure ends at the line of your test. Before, a WinTestKit traceback and Python's own files were in between.
- **Test replay:** a long test keeps the end of its replay, where the failure is, and the report says which part is missing and which setting to raise. Before, it kept the beginning. A recording of the whole screen still keeps the beginning.
- **Report:** red and grey text is easier to read in the light and the dark theme.
- **`app.attach_inspector()`:** connects the inspector in a project with `inspector.attach: manual`, and the message without it names this call. Before, a test had no way to connect it.
- **Web pages, shadow roots:** `shadow_root` of an element that has none, or a closed one, says so, and at once for an element that can never have one, such as an `<input>`. Before, the test waited for the full timeout and blamed the element's visibility.
- **`wtk report`, `wtk compare` and `wtk import-namemapping`:** a missing or wrong file is named, with what is wrong with it. `wtk compare` also takes two report folders.
- **`wtk init --app`:** a path that doesn't exist, or that isn't a program, is reported right away.
- **`wtk find`:** `--automation-id` finds the whole id only, and the message about too many results names the option that shows more.
- **Exit codes:** `wtk locate`, `wtk suggest` and `wtk coverage --ref` exit with 1 when nothing matches (before: 2), and so does `wtk inspect` with a filter (before: 0). `wtk run` exits with 1 when a test file can't be loaded (before: 4).
- **Older `mcp` or `playwright` package:** `wtk mcp` and `wtk doctor` name the version that is installed, the one WinTestKit needs and the command to install it. Before, `wtk mcp` asked you to report a bug.
- **The app's console:** an app started from a terminal no longer prints about eleven lines each time WinTestKit connects to it. It needs this version of the `wintestkit-inspector` package.
- **`wtk` marker:** a wrong `timeout` or `launch` in `@pytest.mark.wtk(...)` says what to write. Before, a wrong timeout ended in a Python traceback.
- **`wtk flow run`:** the text output no longer ends with advice meant for coding agents.
- **Before you enable WinTestKit**, the sidebar introduces it: what it is, what you can do with it, and what enabling does (it checks your Python and starts the server, installs nothing and changes no files). It also lists the projects in the open folders, each with the app it tests and how many page, flow and test files it has. Before, there was only a button.
- **Setup: installing WinTestKit** stays on "Checking that it works…" until the checks have looked at the new package. Before, the step showed the Install button again for some seconds, as if the install had failed.
- **Setup: a missing or old package** shows once, at its step in the checklist. Before, the Python tile above repeated the same text and button.
- **Setup: the last button** is called **Hide guide**, and "Nothing runs until you launch" goes away once the app runs. Before, it was called Close, right under the Close that closes the app.
- **Setup: a project without an app** asks which app your tests drive. Before, it could say that the chosen app can't be found when none had been chosen.
- **Saving a setting** changes only that setting's lines in `wintestkit.yaml` and `wintestkit.local.yaml`. Before, other lines could get new spaces, line breaks or fewer blank lines.
- **A new `wintestkit.local.yaml`** has one setting per line, as in the docs. Before, the first settings were written as one block of JSON-style braces.
- **Project settings: quick edits** are all kept: a change made while another is being saved waits for its turn. Before, the second one could be refused with "Settings changed", or was dropped without a word. A click on another setting straight after typing a number now counts too.
- **Project settings: refused values** stay red with the reason in plain words, and the saved value comes back when you dismiss it. Before, messages started with "Error:", used the YAML name, and could disappear while the refused value stayed on screen.
- **Restart** asks "Restart … ? Its windows close and unsaved work is lost." Before, it asked whether to close the app and didn't say that it starts again.
- **Command Palette:** **Refresh Spy Objects** and **Refresh Page Tree** replace two commands that were both called Refresh, and **Open Project Settings** replaces Open Configuration. Commands that did nothing there are no longer listed.
- **Check Extension Updates** says whether you have the newest version and offers **Update** when you don't. Before, it only opened the Extensions view.
- **Restart Server** says in the status bar when the server has restarted. Before, it was silent.
- **Checking a page:** the page's row and the pop-up use the same words, such as **2 of 9 not found** or **3 of 11 to fix**, and the pop-up says what that is made of. In a narrow sidebar the file name gives way before the result. Before, the row said "3 of 11 failed", often cut off, and the pop-up counted differently.
- **Running a flow with values:** each question says which value it is, how many there are and what the flow does, for example "select_items (1 of 3): names" with the first line of its docstring. Before, it only showed the name and "str (required)".
- **Running a flow while the app is closed:** the flow no longer looks as if it runs while the question about starting the app waits.
- **Hovering an element without a picture** says what the last check found, for example "Not found at the last check (just now), so there is no picture." Before, it asked you to run the check you had just run.
- **Check: nothing found in the right window** says "The window matched, but no control in it has AutomationId 'Save'." Before, it spoke of a descendant and an automation_id.
- **Searching the pages** also finds an element by the values in its locator, such as its AutomationId or the name it has in the app, and the row shows the value it was found by. Before, only Python names were searched.
- **Testing view: a parametrized test** no longer gets a row of its own, marked as skipped, next to the results of its cases the first time you run it.
- **Project settings: search** at the top of the page (Ctrl+F) shows only the settings with those words. The tab is called **Project settings**, a long path shows its end with the file's name, and warnings are in the normal text colour, which is easier to read in a light theme. Before, there was no search and the tab had the name of a YAML file.
- **Spy Tour** uses your running app as its example and opens the tree at a control that one of your pages defines, and shows that definition. Before, it always showed the VS Code window, which has no definitions. It still does when the app isn't running, and says so.
- **Spy: picking a window's title bar** selects its window and says that the title bar isn't part of the WPF tree. The note goes away with the selection. Before, it said that the tree had changed while loading, and the sentence stayed in Properties after the app had closed.
- **Methods tab** (Properties): in a narrow view the description is under the action's name, so neither is cut off. **.NET methods** starts with the methods you can run, also in an app you started from the sidebar (before, its run buttons were grey until you detached and attached again), folds those that set a property under **Set a property** and the others under **Can't be called from the Spy**, and leaves out property getters: the Properties tab shows the values.
- **Choose application: the list of running apps** starts with WPF and WinForms apps, then other apps, and puts Windows' own windows, editors and terminals last. **Companion processes** uses the same order. Before, they were all in one list. With an older Python package the WPF and WinForms apps are among the other apps.
- **Companion processes:** a companion that was already running when WinTestKit started the app says **Started before the app**, and its tooltip says that it stays open when the app closes. Before, it said "Not running" while you could see its window.
- **Save Diagnostics:** closing the message no longer deletes the files and what you typed. The review page has a **Save Zip…** button at its top right, and unsaved text in it goes into the zip. The files stay until you save the zip, choose **Discard** or close the window. Before, closing the message threw everything away without a word.
- **WinTestKit Properties** opens again with VS Code if it was showing when you closed the window. Until you open the Spy it says "Select an object in the Spy to see its properties", with an **Open Spy** button. Before, it was an empty pane.
- **Start your app as administrator** with the checkbox beside the Windows shield on **Launch** and **Restart** in the sidebar. While it is on, the tile says **as administrator**, and tests you run from the Testing tab start the app that way too. It is remembered for each project, on this PC. While VS Code isn't administrator there is a grey shield instead, which turns into a restart icon when you point at it. Clicking it offers to restart VS Code as administrator: Windows asks for permission, and your windows open again.
- **Tests that need the app as administrator** say so themselves, with `@pytest.mark.wtk(elevated=True)`. When the test run isn't administrator, such a test fails before the app starts and says what to do. This replaces the project setting `app.elevated`, which is now refused.
- **Text typed with the keyboard** always arrives as written. Before, a character was now and then replaced by the last one, so that `set_date()` typed 2066 in place of 2026. WinTestKit now waits until the app has read each character, which takes about 10 ms for one.
- **The `wtk` marker:** a test's own marker adds to the one of its class or file. Before, it replaced it, so `timeout=` on a test dropped the `launch=` of its file.
- **App actions:** while the app runs, the menu has **Restart** in place of **Start another copy**, which did nothing.
- **An app that always runs as administrator:** **Launch** offers to restart VS Code as administrator, and a test run says to start VS Code or the terminal as administrator. Before, the message said to check the program's path.
- **Apps that run as administrator** have the Windows shield after their name, in the sidebar and in the Spy. When VS Code isn't administrator, the Spy still shows all other apps; open an app that it can't read, or pick in it, and its row says why, with a button that restarts VS Code as administrator. Before, the whole tree failed to load.
- **Restart** and **Close** are grey while the app runs as administrator and VS Code doesn't, because Windows would refuse both. Their tooltip and the one of the shield say what to do. `wtk doctor` reports it once. Before, setup said that a check on this machine failed.
- **An administrator VS Code** starts your app with normal rights, unless the checkbox on **Launch** is on, and can now read the WPF and WinForms objects of an app that runs with normal rights. In Python, `App.launch(path, elevated=False)` does the same. Before, the app always got VS Code's rights, and the inspector refused an app with lower ones.
- **The app's icon** in the sidebar is also shown when the path in the settings has forward slashes. Before, it was a blank page.
- **The Spy** says once why its tree couldn't be loaded. Before, the same text stood in the tree and below it.

## [0.4.0rc6] - 2026-12-23

Sixth 0.4 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.4.0rc6"`; add the `web` extra for WebView2 content and the `mcp` extra (`"wintestkit[inspector,mcp]==0.4.0rc6"`) for the MCP server.

- **Spy, page boxes:** **Page boxes**, next to **Parent boxes**, outlines every element of the open page that your page classes define. Move the mouse into a box to see its name, such as `LoginPage.sign_in`, or Ctrl+Click it to select the element in the Spy tree. While it is on, a small box in the button sets their color. They change by themselves when another page opens, also on dialogs and in companion programs, and a line under the toolbar says how many of the page's elements are on screen. Off by default. Turning it on turns **Parent boxes** off, and the other way round.
- **Reopening in the Spy:** when the Spy opens the rows down to the object you had selected last, the tree is blurred and says so, with the row it is opening and how many are left. It scrolls to the object as soon as it is found, not after its details are read.
- **MCP button:** the sidebar's title has an MCP button beside the settings button. It shows a prompt to paste into your coding agent, filled in with this project's Python and folder. If the MCP server isn't installed there, the prompt has the agent install it first. The agent then asks what the server may do and adds it to its own MCP list. WinTestKit doesn't edit any agent's settings.
- **Inspector connections:** a plug beside a process id shows how many VS Code windows, test runs and MCP servers are inspecting that process and how many can at once, for example 3/4. It is left of the PID in the Spy, and beside the app and each companion process in the sidebar. Nothing is shown when nothing is connected. It needs this version of the `wintestkit` package in the project's Python environment.
- **Inspector connection limit:** **Debugging > Inspector connections per process** on the Project settings page sets how many can inspect one process at once: 4 by default, up to 16. A new limit applies to the next connection, and lowering it disconnects nothing.
- **Project settings:** a stray grey dot no longer shows between a setting's status and the warning under it.
- **Find in Spy:** once a check has found an element, its row in the **Page Tree** has **Find in Spy** next to **Highlight** and **Check**. It opens the Spy with that element selected in the tree. It needs this version of the `wintestkit` package in the project's Python environment.
- **Spy tree icons:** the app under test has its tick again and a companion app its link icon, in place of the words. An object that your pages define has a small Python logo; its tooltip names the definition.
- **Unused definitions:** **Find unused definitions** checks every definition. Before, it stopped after the first 300 in each project.
- **Several windows on one app:** several WinTestKit windows, test runs and MCP servers, four by default, can inspect the same application at once, each with its own connection. Before, the first one to connect kept the application to itself: the others said "Another WinTestKit window or test run is already inspecting" it until that one disconnected or went five minutes without a request. One more than the limit now says too many are inspecting the application. Their work takes turns on the application's UI thread, so a property getter that hangs blocks all of them alike. An application that loaded the inspector of an earlier WinTestKit version still allows one at a time until it restarts.

## [0.4.0rc5] - 2026-12-22

Fifth 0.4 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.4.0rc5"`; add the `web` extra for WebView2 content and the `mcp` extra (`"wintestkit[inspector,mcp]==0.4.0rc5"`) for the MCP server.

- **Test Target folds:** the chevron on the line above **Page Tree** folds everything from the Python tile to **Close** into two rows: the app with its buttons, and under it Python, the companion processes and what the Testing tab does. Each part still opens what its tile opens. A problem and its button always stay visible, and the sidebar remembers the choice.
- **Spy:** companion processes (`app.companions`) no longer ask before the inspector is attached. Their windows open in the Objects tree like the app's own.
- **Element pictures on scaled displays:** the picture of an element, and its outline in the window picture, are in the right place for an app that Windows stretches because it is not DPI aware. Before, at 150% display scaling the window filled only part of the picture and the outline landed beside it. Replay recordings, failure screenshots and the areas blacked out in saved previews had the same error.
- **Spy tree:** the part of a label every row repeats, such as `WPFObject("Button", …)`, is dimmed so the name stands out, and rows no longer repeat **WPF**, **WinForms** or **UIA** in a box when the label already says it. The ticks are words now: **app under test** or **companion app** on a process row, and where your pages define a control, such as `LoginPage.sign_in`. With a filter typed, the count above the tree says how many objects match, such as "2 of 155".
- **Spy toolbar:** **Template parts** and **Parent boxes** are named switches after the word **Show**. The pin button is gone; **Bring window to front when highlighting** stays in **Spy View Options**.
- **Page Tree:** a tick only means that an element was found. After **Check open pages**, a page says **Open now** or **Not open** at the right of its row, and a flow whose start page is open says **Ready**. These are cleared when the app closes. The buttons on a row are words: **Highlight**, **Check**, **Check all** and **Run**.
- **Editor results:** the result of a check or highlight above an element says how old it is, such as **Found 12 min ago**, and adds **app closed** once the app has closed.
- **Report:** after a lookup that found nothing, the **Matches** tab is called **Candidates**. When no element is close, it says what nothing had, such as `Nothing has the AutomationId "PrintButton".`, and lists elements that were there without ranks or "0%". A lookup that matched several elements still has **Matches**.
- **Page results:** after **Check all**, a page's row says what was found, such as **12 found** or, in red, **2 of 9 not found**, before **Open now**. Once the app has closed it says so in grey: **2 of 9 not found, app closed**.
- **Report tabs:** in a narrow panel the tabs keep their names: **Summary**, **Candidates**, **Tree**, **Output** and **Replay**. Before, every tab except the open one became a bare icon.
- **Reading values in Spy:** the question is now **Let Spy read this app's property values?**, says in plain words what can go wrong, and offers **Read values** or **Always read values**. The command that turns the question back on is **Ask Before Spy Reads Property Values**.
- **Spy, other apps:** the button that changed its name between **Show Other Apps** and **Show Only Selected App** is a switch called **Other apps**, next to **Template parts** and **Parent boxes**.
- **Preview in Properties:** when there is no picture, the reason and what to do are shown, such as "No preview: this element is gone. Refresh Spy or pick it again." Before, it only said "No preview available." and kept the reason in a tooltip.
- **Project settings:** what a setting does is written under its name instead of in a tooltip, and choices are in words, such as **Start a fresh copy** or **Use the running app** instead of `per-test` or `attach`; the files keep their own values. Lists such as **Companion processes** take one item per line instead of a JSON array. A setting nobody has changed says **User Setting · default**.
- **Move to another page:** **Move** on an element found on another page changes the files at once and opens the moved line. **Ctrl+Z** undoes it. Before, it opened a preview in which every change was unticked, so pressing **Apply** did nothing.
- **Check Environment:** its terminal stays open, so you can read the result. Before, it closed as soon as the check finished.
- **Test Target:** when the app isn't running the notice says so in one line, with **Start** first and **Refresh** beside it. A failed launch says what went wrong once, with the rest under **Details**.
- **Properties:** the **…** menu is no longer covered by the group headings. The **Methods** tab has a **Returns** column with short type names such as `Void`; the tooltip has them in full. The path of the selected object shows `StackPanel` instead of the full .NET type, and **Highlight** has the same eye icon as in the editor.
- **Preview:** both previews call the whole-window picture **In window**.
- **Interpreter:** **Stop overriding** removes the `wintestkit.pythonPath` setting from the folder. Before, it failed when the setting was stored there.
- **Test server:** when `wintestkit.yaml` is deleted and comes back, for example while switching branches, the extension reads it again. Before, it kept using a server that had started without the file until you reloaded VS Code. Two configuration files changed at the same moment are now both noticed.
- **Large projects:** these now take time in proportion to the size of the project, or less. Before, doubling the project made most of them take up to four times as long. Times are from a generated project on one PC.
  - **`wtk lint`** with 100 pages: 127 s before, under 0.1 s now. **`wtk unused`**: 38 s before, 0.5 s now.
  - **`wtk coverage`** on a window with 614 controls and 20 pages: 124 s before, with most definitions left unchecked; 8 s now, with all of them checked.
  - **Defined in pages** for a control you click in Spy, with 100 pages: 53 s before, 0.3 s now.
  - The Testing view after an edit, with 20 stored runs of 4,000 tests: 10 s before, under 0.1 s now.
  - The Page Tree and the marks in the editor are redrawn once for a burst of results, and the tree draws only the rows you can see.
- **Checking pages:** an element that is missing takes about 0.03 s instead of 0.8 s, so checking a page while the app shows another one is much quicker. Finding an element takes about half as long.
- **Data grids:** `cell()` and `row()` go straight to their row. Reading every row of a 100-row grid took 49 s and now takes 4 s; the last cell of 2,000 rows took 19 s and now takes 0.05 s. `find_row()` stops at the first match.
- **Data grids, fixed:** a grid whose rows are a class derived from `DataGridRow` no longer counts 0 rows, and `row()` and table reads work when the first column is hidden.
- **Data grids bound to groups:** `row_count()` returns 0 for a grid whose items are groups, because they are not data rows. Before, it returned the number of groups. A test that relied on that number needs an update.
- **`wtk unused` and `wtk find`:** the limit of 10,000 paths counts for each page instead of the whole project. Before, a project of about 200 pages could reach it, and `wtk unused` then reported nothing.
- **Defined in pages:** Spy looks for up to 4 seconds, shows what it has found so far, and goes on with the rest. Meanwhile it says "Checking your pages…"; if it can't finish, it says "Some pages couldn't be checked in time."
- **Reports:** a run also writes `tests.json`, a short list of its test ids, beside `results.json`. Clearing the previous report no longer delays the start of a run: it is deleted in the background.
- **UI tree diffs:** a project with more than 500 tests keeps a baseline for each of them. After a run, baselines that no passing test has renewed for 30 days are removed, except the newest 500. Before, only 500 were ever kept.
- **Object snapshot of a failure:** `objects.json` says so when it ran out of time. Before, a snapshot that was cut short looked complete.
- **Inspector:** attaching to an app that is still starting no longer fails now and then with an error about listing its modules.

## [0.4.0rc4] - 2026-12-21

Fourth 0.4 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.4.0rc4"`; add the `web` extra for WebView2 content and the `mcp` extra (`"wintestkit[inspector,mcp]==0.4.0rc4"`) for the MCP server.

- **Setup checklist:** **Set up WinTestKit** is for the first setup only. Closing it part way counts as **Skip setup**, and **WinTestKit: Open Setup Guide** shows it again; there is no **Resume setup** button any more. Before, a step that stopped working brought the checklist back by itself, and closing it left a **Resume setup** prompt.
- **Setup problems after setup:** a problem shows as one box in Test Target, in the words its checklist step would use. The fix sits on the tile the problem is about: **Install WinTestKit**, **Upgrade WinTestKit**, **Update extension**, **Reinstall WinTestKit** or **Try again** under the Python tile, next to what is wrong, and the Python and application tiles themselves to choose again. A problem with this machine, the project or elevation has no tile, so its buttons (**See what failed**, **Initialize project**, **Check again**) stay in the box. While the package installs, the box says so, and a failed install says why. The **Retry** tile no longer appears for a problem it cannot fix. While the checklist is on screen, a problem shows at its step and under the Python tile, never in a box as well. Before, a missing package could be offered three times at once, in the strip, the checklist and the box.
- **Test Target tiles:** tile names are bold, each icon sits on a soft square, and **Launch**, **Restart**, **Try again** and **Retry** are green with a green border, **Close** red with a red border. The strip under the Python tile has more room around its text.
- **Spy:** process rows in the Objects tree are bold. The **Selected object** section no longer folds; its heading has no chevron. With the app stopped, **Defined in pages** says that page definitions are only checked for the app and its companion processes. **Defined in pages** and **Suggested locator** stay open or folded as you left them when you select another object; before, each new object opened them again.
- **Preview:** the **Preview** fold at the bottom of the sidebar has the same header as the Properties view's sections: a chevron, a bold title, and what is shown on the right.
- **Project settings save:** changes are no longer saved one by one. A bar slides up along the bottom of the page with the number of unsaved changes, split into **Git** and **User** with their icons, a red **Discard** and **Save** (**Ctrl+S** works too). Saving restarts the test server when the files changed, and the page waits behind a **Restarting WinTestKit** card that steps through saving, stopping and starting; if the server doesn't start, the card stays with **Show log**. Discard puts both files, your VS Code settings and set-aside values back. Closing the page with changes left asks whether to save them. Before, every click saved its file and restarted the server, sometimes several times in a row.
- **Project settings:** every setting now says one of three things: **Follows Git** (red), **User Setting (Overriding Git)** or **User Setting** (blue). A setting nobody has changed shows as your User Setting at its default, without writing anything to a file. When your value is in use, a curved arrow beside the setting's name offers **Return to default**, as in VS Code's own settings. A repository-only setting Git leaves empty is faded and says **Not set in Git**. The **Not set** legend item is gone. Before, untouched settings showed **App default** in plain text.
- **Project settings:** the legend explains the faded person icon too, **User set but Git in use**: your value is kept aside while the Git one applies.
- **Spy:** when only the selected app is shown and it isn't running, the empty Objects pane offers **Show Other Apps** instead of **Choose app**, as its message says.
- **Properties:** "No object selected" is centred, with a larger icon and more space, like the empty Objects pane. A failure such as "Couldn't read this object" stays a left-aligned row with its buttons.
- **Check all elements:** the "Checking all elements in …" notification shows how far it has got, such as "3 of 12 · Submit", with a bar that fills as each element is checked. It needs a WinTestKit package that reports progress; an older one shows the notification as before.
- **Highlight color:** the previews outline the element in the **Highlight color** setting, like Spy and the highlight commands: the live preview in Properties, and the picture a check saves for the sidebar's **Preview**. Before, both were always red. Pictures saved before this keep their red outline until the element is checked again.
- **Properties preview:** the picture grows with the view: its frame keeps a 16:9 shape as the view gets wider, and the picture fills it. A small element shown larger keeps sharp pixels.
- **Spy:** while WinTestKit installs, Spy's **Upgrade WinTestKit** button says **Installing…** and can't be pressed again.
- **Install failed:** the strip under the Python tile says "Install failed" only while the package is still not usable. Before, it kept saying so after switching to a Python where WinTestKit works.
- **Details folds:** a **Details** fold in the checklist or the setup box stays open. Before, it closed again within a second, when the sidebar refreshed.

## [0.4.0rc3] - 2026-12-20

Third 0.4 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.4.0rc3"`; add the `web` extra for WebView2 content and the `mcp` extra (`"wintestkit[inspector,mcp]==0.4.0rc3"`) for the MCP server.

- **Guided setup:** the seven full-screen steps are one checklist card, **Set up WinTestKit**, with a count such as `4 of 7`. Passed steps collapse to a tick and their value, and only the first step not done expands with its buttons. A launch mode that is already set is accepted with **Continue**, and the last row, **You're set up**, offers **Inspect the app**, **Open tests** and **Close**. Setup no longer hands over to the Spy tutorial by itself; **WinTestKit: Start Spy Tour** starts it.
- **Spy, parent boxes:** **Show parent boxes**, next to **Show template parts**, outlines the selected object and each of its parents in the app, each in its own colour with a label. Objects with the same bounds share one box and one label, such as `Border › Grid › ContentPresenter`. A square in the same colour marks each outlined object in the Spy tree, and its box gets a thicker outline and a larger label while the mouse is over that row. The boxes follow the selection and the app's window until you turn the button off.
- **Connecting to the app:** a failed connection to the app is tried again on the next Check, Highlight or test lookup; after three failures in a row, WinTestKit waits 30 seconds before the next try. A slow inspector start, for example right after installing a new version, no longer counts against the connection timeout, and the WinTestKit output now says why a connection failed. The message reads "WinTestKit couldn't connect to <app>. Try again."; before, one failed connection could leave every Check, Highlight and test lookup failing with "Something went wrong inside WinTestKit" until the server restarted.
- **Pages & Flows, search:** a search box below **Check open pages** and **Find unused definitions** filters each tab by name. A matching page or folder keeps its contents, rows that contain a match open while you search, and the matching text is highlighted. Escape clears the search. Each tab keeps its own search, and it works together with **Open** and **Unused**.
- **Pages & Flows, Check open pages:** a class with no `root` or element of its own that reuses another page's window (`window = MainPage.window`) or declares none, such as a base class that only holds shared methods, no longer gets a tick whenever that window is open. Its tooltip says why. A page that declares its own window is still ticked by that window alone.
- **Window names in errors:** a window that several pages reuse is now named after the page that declares it, for example `MainPage.window`; before, errors named the last class that reused it.
- **Pages & Flows, filters:** rows hidden by **Open** or **Unused** come back open or closed as you left them; before, they came back collapsed. With a filter on, the arrow keys move only over the rows shown; before, they also moved onto hidden rows.
- **Configuration page:** **CodeLens** is chosen with buttons, like **Managed inspector attachment**; before, it was a drop-down list.
- **Spy and Properties, selected object:** the selected object's name, type and a short path such as `WTK Demo › … › Credentials › StackPanel` head the Properties view, with **Highlight** and **Open definition**. While Properties is visible, **Selected object**, **Defined in pages**, **Suggested locator** and **Preview** sit at its top and the Spy shows only the tree at full width. When Properties is hidden, the Spy keeps that section, with an **Open Properties** button. An object that is already defined leads with **Open definition**, and **Add to page…** becomes **Add to another page…**. The Preview starts folded to one line and remembers your choice. Folding a group in one view folds it in the other while both show the same object.
- **Spy, Add to page:** only one Add runs at a time, from either view, and Add is turned off in both views until it ends.
- **Spy, inspection off:** when the project turns inspection off, the Spy shows a notice with **Open settings**, which opens the `inspector.enabled` setting. When inspection is on but nothing is attached, it says "Not attached to the app yet." with **Attach**; before, both cases read as inspection being off.
- **Flow failures:** a flow's notice says where and why it stopped, such as "tour stopped at line 53: print_button wasn't found.", and offers buttons that fit: **Open definition**, **Open line**, **Start the app** or **Details**. The flow's CodeLens shows the reason, and the line it stopped on is marked "stopped here" until it runs again or the file changes. Flow parameters are checked as you type them. `flow.run` results carry a `failure` object with its kind, summary, next step, element, page and line; argument values never appear in it.
- **Moved elements:** when an element is found in another window and exactly one page describes that window, the diagnostic names that page, for example ``move `address = AddressBox()` to EditCustomer (pages/customer.py)``. In the editor the element gets "→ in EditCustomer", a Problems entry, and a **Move** quick fix that moves the line to that class, adds the imports it needs and shows both files. Places that still use the old name are listed, not edited.
- **Check results:** a page check is summed up by outcome, such as "8 found, 2 not found, 1 matches several". **Show results** groups failures first, then found elements. **Compare matches** shows only the fields that differ between elements that match the same definition, each with **Show in Spy**, and an element found on another page gets **Move it**.
- **Saved pictures:** the element hover labels its picture "Saved · 18 min ago". After a failed check the picture is folded away behind "Last found 18 min ago · not the current screen". The Page Tree Preview starts folded to one line, opens even when there's no saved picture, and remembers your choice.
- **Setup problems:** a missing Python, a missing, too old, too new or mismatched package, and an invalid setting are each described once, with the same words and short buttons such as **Upgrade WinTestKit** and **Choose Python**, in the sidebar, the setup checklist, the status bar, the Spy and the pop-up. Versions and the interpreter path are under **Details**. Each pop-up shows once per problem until it is solved.
- **Invalid settings:** an invalid setting is the one blocker shown: a sidebar card such as "Fix Replay capture rate to continue." with **Go to setting**, "WTK: invalid setting" in the status bar, and a red banner and marked field with a rule such as "Enter a number from 0 to 30, like 15." on the Configuration page. The false "No application is chosen yet" pop-up no longer appears, and everything clears when the file is saved with a valid value.
- **App controls:** the mode tile is titled **When tests run**: "Use the running app" or "Start a fresh copy for each test". Restart and Close moved into an **App actions** menu on the app tile, which says "Running" or "Not running" and names the app by its process name. The launch choice in the side bar applies only to Testing tab and debug runs and is kept in VS Code, not in `wintestkit.local.yaml`; terminal and CI runs use the `launch` setting.
- **pyproject.toml settings:** a `[tool.wintestkit.app]` table no longer reads as "app isn't valid".
- **Extension start:** the extension no longer stops starting with "command 'wintestkit.spy.viewOptions' already exists".
- **Report:** a negated check such as `not_.to_exist()` keeps "not" in its name; before, a passed one read as "exist".
- **Tracebacks:** a failing test's traceback stays on your line instead of WinTestKit's candidate comparison.

## [0.4.0rc2] - 2026-12-17

Second 0.4 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.4.0rc2"`; add the `web` extra for WebView2 content and the `mcp` extra (`"wintestkit[inspector,mcp]==0.4.0rc2"`) for the MCP server.

- **Live duplicates and WPF:** `wtk duplicates --live` now compares definitions that resolve to WPF objects, through each object's UI Automation peer; such groups say `"identityBasis": "uia-peer"`. Before, every WPF-backed definition was skipped. A WPF object without a peer is listed in `exclusions` as `unavailable`. Every member of a collection is compared, not only the first eight.
- **Live duplicates without references:** `wtk duplicates --live` no longer fails when a control has no reference, for example when the app runs at a different elevation; the groups are reported without `ref`.
- **Password-like defaults:** defaults of flow and intent parameters named like passwords, tokens or keys show as `<redacted>` in `flow list`, `find`, `describe` and the MCP tools; before, the value was shown. A flow run that leaves such a parameter at its default withholds the flow's output.
- **MCP and WPF access:** without `--allow-managed` the MCP server now refuses the WPF inspector for every call, including the project's own pages and flows run through `run_flow`; before, only explicit WPF requests were refused. With `backend: auto` this covers every definition in a WPF window, because those resolve through the inspector; with `backend: uia` definitions are answered as usual.
- **MCP references:** `validate_locator` now returns a reference for a definition that resolves to a WPF object, and `find_duplicates` in live mode returns session references that other tools accept.
- **Command line:** removed `--fresh` from `wtk locate` and `wtk suggest`; it had no effect, because every run resolves definitions again.
- **Example project:** the WPF example's `suggestion` selector now matches the button only; before, it also matched the text inside the button, so it was ambiguous.
- **Not-found errors in WPF windows:** when a plain UI Automation locator finds nothing in a WPF window with `backend: auto`, the error now lists UI Automation candidates, the same as with `backend: uia`; before, it listed WPF objects. Object-tree steps and CLR conditions still list WPF objects.
- **CLR class names:** reading a property by its Spy name, such as `get("ClrFullClassName")`, now reads the WPF object itself; before, it failed with "has no UI Automation peer" for an object without one, such as a window's root visual.
- **Grid selection by mouse:** selecting a grid row with the mouse when the grid shows no row headers no longer waits until the inspector times out; the row is selected another way at once.

## [0.4.0rc1] - 2026-12-16

First 0.4 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.4.0rc1"`; add the `web` extra for WebView2 content and the `mcp` extra (`"wintestkit[inspector,mcp]==0.4.0rc1"`) for the MCP server. The 0.3 extensions refuse this package, and this extension refuses 0.3 packages.

- **Spy, Definitions:** a component mounted more than once now shows what each mount is bound to. A box mounted on the left and on the right lists both locators, and the tooltip says which page paths reach each one. Before, the Spy described every mount with the first mount's locator, so a control in the right-hand box could show the left-hand box's locator, or none at all. When a mount sets its own `root=` or `window=`, a **root= written at FILE:LINE** button opens that mount keyword instead of the shared member.
- **Coding agents:** new commands answer one question each and print one JSON document with `--json`, showing the evidence behind each answer and whether it is complete. `wtk describe` shows a page's inherited members, mounts, scopes and effective selectors. `wtk find` searches intents, selectors and pages by words, AutomationId, name or type, best matches first. `wtk usages` shows what changing a member affects: mounts, pages, flows and tests. `wtk duplicates` compares selectors in the source, or in the running app with `--live`. `wtk lint` checks page definitions. `wtk locate` finds the definitions that match a live control, and `wtk suggest` proposes a verified relative locator and the component that should own it. `wtk coverage` reports which controls on screen are defined. `wtk inspect --nodes --json` (with `--objects` for the WPF object tree) lists controls with references these commands accept. `describe`, `find`, `usages`, `duplicates` and `lint` read source only and never import your project. See **Working with coding agents** in the user guide.
- **Incomplete answers say so:** an answer that could miss something is marked incomplete (`complete: false`, status `partial`) instead of claiming nothing exists. This covers selectors whose values are computed when the test runs, inspections cut short by a limit, and parts of the app that could not be read. Values taken from plain constants, such as `OK_ID = "okButton"` in the same or an imported module, are read as if written in place. References to controls expire after 15 minutes and stop working when the app restarts, the window closes, or a flow runs.
- **Flows from the command line:** `wtk flow list` lists flows with their parameters without importing anything, and `wtk flow run` runs one once, in a separate process, with typed and checked arguments. A time limit or cancellation stops the flow; the app stays open, possibly part-way through it. Values of arguments named like passwords or secrets never appear in the output, and the output is withheld when such a value is too short to hide safely.
- **MCP server (optional):** `wtk mcp --stdio` answers the same questions for MCP clients, from the `mcp` extra. With no options it only reads source. `--allow-inspect` reads the running app, `--allow-managed` adds WPF .NET objects, `--trust-project` allows importing your page code, and `--allow-run-flow` allows running existing flows. A trusted project can run code: the server is not a sandbox. It never edits source, and it acts on the app only through the flows you allow.
- **Project setup:** `wtk init --agents-md` adds a short pointer to the installed skill and the guide to `AGENTS.md`, keeping existing instructions. The bundled skill now starts from reuse: find an existing flow or intent before adding a selector, and check every mount after changing a shared component.
- **Command line:** `wtk check FILE::Page.member --json` checks one member, including a member reached through a mount that sets its own `root=`; before, such a member was rejected. Every `--json` command prints exactly one JSON document, also for a mistyped option and when project code prints while it is imported. `wtk inspect --max-nodes` (2000 by default) now also limits the plain tree output; before, the tree ignored it and stopped at 3000 nodes.
- **Settings:** VS Code now has only the Python path and server log level settings. CodeLens, highlight duration, reports and additional run arguments moved to the configuration page's **User Settings**; flash actions now uses **Flash elements during test runs** for VS Code and command-line runs. The Python discovery prompt's **Don't Ask Again** and **Ask Again About Python Test Discovery** replace its setting.
- **Spy options:** **Spy View Options** brings the Spy controls together, including getter consent and Basic view reset. Pins are kept by the extension. **Start Spy Trace…** and **Stop Spy Trace** replace the trace file setting; Save Diagnostics can include the current or last trace and preferences.
- **Settings migration:** explicit old values are copied once, keeping user and workspace values separate; getter consent comes only from user settings. The old flash setting writes to trusted projects' local configuration unless already set. Multi-root folder values are copied only when all folders agree; later changes to old settings are ignored. Old entries remain in `settings.json` and can be deleted by hand.
- **Companion processes:** the picker now lists programs that run without a window, under **Background processes**. A chosen companion that runs hidden shows its process ID and **no window**. Before, it showed **not running** while the sidebar listed its process ID. The running-app picker lists background processes too.
- **Run arguments:** additional arguments that change reports or events are rejected in User Settings and ignored by runs with a message in the run output; previously they could interfere with the Testing view.

## [0.3.0rc10] - 2026-12-15

Tenth 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc10"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc10"`) for WebView2 content.

- **Check open pages:** when the app isn't running, the check now asks to start it before showing any progress, and runs once you click **Start**; dismissing the question does nothing else. Before, the progress appeared first and stayed up, with **Cancel** doing nothing, until the question was answered. **Cancel** and **Stop** now end a check at once: the extension stops waiting for the pages in flight, and the server stops between pages instead of finishing the batch. If the app closes during a check, the progress closes before you're asked to start it. Errors and the update warning appear after the progress closes, and the project sweep's **Cancel** no longer waits on the start question either.
- **Test report, Replay:** the replay shows what each step did. The element each action used is outlined in blue, dashed just before the input and solid once it went out, and the caption under the picture names the action, such as **Click**, **Ctrl+Click**, **Expand**, **Select** or **Type 6 characters**. A click with no recorded element gets a small square at its point, and a drag a line to where it ended. Typed text is never stored with them: a key press that types any character is stored only as a count, such as **Press 7 keys**, and keys pressed in a secret step are left out. Marks above the timeline show when they happened, and **Interactions** hides them. Selecting a step starts the replay at its first interaction.
- **Replay, the screen each action acted on:** before its input or pattern call goes out, every action waits for a new picture of the screen, so the replay shows the element as it was when it was acted on, such as the item of a list that had just opened. Each interaction is drawn only on that picture, never on a later one where the element may be gone; the result that follows is captioned with the action it followed. When a picture can't be taken within 0.25 s (0.5 s for a whole screen), the action goes ahead and the caption says the picture is missing. While recording, each action takes about one capture longer. Key strings sent with `keys()`, scroll patterns, `focus()` and `scroll_into_view()` are recorded too, an element a pattern acted on while it wasn't visible is named rather than pointed at, and a step keeps all its interactions instead of the first 100.
- **Test report, Replay:** the arrows beside **Interactions**, or Shift+← and Shift+→, move from one interaction to the next and stop on its picture. **Slow at actions**, on by default, stops playback for 0.6 seconds on each interaction's picture once it is on screen. Nothing is drawn on a frame that is still loading.
- **Replay action color:** a new `replay_color` setting (`#RRGGBB`, default `#0064C2`), under **Replay capture scope** in the settings page, sets the colour of the action outlines and of the marks above the timeline. Each recording keeps the colour it was made with.
- **Test report, Replay:** pressing the **Pause** button's icon pauses playback; before, only its label did.
- **Replay:** window recordings now show the windows the app's main window owns on top of it, such as an open drop-down list, a menu or a dialog. Before, only the main window was recorded, so a list that a step opened and picked from never appeared. Other applications' windows are still never recorded. A list that hangs past the window's edge is shown whole, and the player keeps the window in place while it is open.
- **Replay:** whole-screen recordings are saved as H.264 video made with the encoder built into Windows, instead of a WebP picture for every frame. On a 3440 × 1440 screen this records about 13 frames a second instead of about 2.5, and each frame takes about a fifth of the space. Windows without an H.264 encoder (N editions without the Media Feature Pack), and screens larger than 4096 × 2304, still get pictures. The report plays both, and a step's **Summary** shows its screen from the video; a viewer that can't play the video says why. Videos count against `replay_max_bytes` while they are recorded, about a second behind.
- **Failure and step screenshots:** `window.webp` and step screenshots show the windows the app's main window owns on top of it, such as an open drop-down list, a menu or a dialog, as window replays do. Before, a failure while a list was open showed the window without the list.
- **Replay:** the frames captured after each step no longer push back the regular captures, so a run of quick steps no longer leaves a gap in the recording.
- **Test report, Summary:** a step's picture is the first frame captured after the step ended. Before, it was the last frame captured before the step ended, which could show the screen before the step acted, such as a drop-down list not yet opened. Reports of older runs label that picture **Last screen recorded before this step ended**.

## [0.3.0rc9] - 2026-12-14

Ninth 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc9"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc9"`) for WebView2 content.

- **Pages & Flows, Run Flow:** **Run Flow** in a flow's right-click menu runs the flow. Before, it sent the flow without its name and the run failed. A second click while a flow's parameter prompts are open no longer starts a second run.
- **Configuration page:** a `wintestkit.yaml` or `wintestkit.local.yaml` that uses `app.elevated`, `app.webview_debug_port`, `property_aliases`, `replay_max_frames` or `replay_max_bytes` opens and saves; before, the page refused the whole file with "Unknown setting". A hand-written `replay: on` or `replay: off` is read as the mode, as the Python loader reads it, instead of being rejected. **Highlight thickness** accepts only whole numbers, so a value such as 2.5 can no longer stop the project from loading.
- **Test reports, kept runs:** each workspace keeps its own list of past runs, so `wintestkit.keepRunReports` in one window no longer deletes the report folders of another workspace's runs. Runs saved by earlier versions move to their own workspace's list the first time it opens.
- **Guided setup:** **Resume setup** reopens the guide at the step WinTestKit cannot work without, such as choosing an interpreter, after **Skip tutorial** was used before that step was ever done. Before, the sidebar stayed blocked and the button did nothing.
- **Test Target, Launch:** with `app.close_existing`, **Launch** closes a copy of the app that is already running first, as a test run does; before, it attached to that copy. The **Launch for tests** description now says that a running copy is otherwise used.
- **Test Target, Close and Restart:** closing an app that stays open, for example behind a save prompt, is reported as a failure instead of as closed, so **Restart** no longer attaches to the old copy and reports success.
- **Testing, Debug:** debug runs pass `wintestkit.run.extraArgs` and `wintestkit.run.highlightActions`, as normal runs do.
- **Testing, run results:** a run whose environment checks blocked it ends at once; before, it stayed running until the **Check Environment** notification was dismissed. A test whose captured output is over 8 MiB no longer cuts off the rest of the run: that output is skipped with a note in the run output, and the following results still arrive.
- **Project sweep:** the sweep saves the project's unsaved Python files first. **Cancel** stops it at once instead of waiting for the running flow. When the app is no longer running, the sweep offers to start it and retries that page, or stops and says how many pages it did not visit, instead of failing every remaining page.
- **Spy:** **Copy canonical path** on a .NET member copies its path from the selected object, such as `DataContext.Status`; before, it did nothing. When a refresh cannot reload a node's children, the tree says so with **Try again**, which reloads the node in full; before, the old rows stayed with no explanation.
- **Spy, Add to page:** an element can be added to a page class whose `class` line ends with a comment.
- **Settings:** changing `wintestkit.pythonPath` or `wintestkit.server.logLevel` restarts only the servers already running, for the folders the change applies to; before, it started a server for every project.
- **Test report, new layout:** the report looks like the rest of the extension, with your VS Code theme's colours, codicons and the Spy's panes and tabs, and shows one thing at a time instead of everything at once. It opens on a **run overview**: the failures with their one-line reasons, every test with its duration, and the run's details (when, the command, the app, the machine, and the writes it made). Steps read as the test wrote them, such as `type "12" into OrdersPage.quantity` or `check Page.total has text "$1,254.00"`, and a failed check shows its expected and actual values once. The test list on the left folds to a strip of status icons. A test opens as its steps beside the selected step's detail, on the failing step for a failed test and on the first step otherwise; the step's **Summary**, **Matches**, **UI Tree**, **Output** and **Replay** are tabs, and a tab with nothing for that step says why. Log entries sit under the step that wrote them, as counts on its row and in full on its **Output** tab. **Replay** plays the whole test from the selected step and moves the step selection as it plays. The UI tree search, nested flow steps that fold, write details, previous/next failure buttons and the address of what is open are kept. A saved report opened in a browser keeps its light/dark button; in VS Code the report follows the editor's theme.
- **Test report:** the report shown in VS Code runs only its own scripts and loads images only from its report folder. A file or picture opened from the report, such as the line where a test failed or a picture a test logged, opens as a tab in the report's own editor group; before, a file opened in a new group beside the report.
- **Packaging and docs:** the extension no longer ships a stray Python bytecode file. The README's quick start points to **Initialize project** in the sidebar instead of a command that does not exist, and the **Save Diagnostics** command title lost a stray question mark.

## [0.3.0rc8] - 2026-12-10

Eighth 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc8"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc8"`) for WebView2 content.

- **Pages & Flows, Check open pages:** a new button at the top of both tabs looks once in the running app for every page and ticks the ones that are open, and the flows whose start page is open. A page counts as open when its window and its anchor are found: its `root`, else the first element it declares, else its first mounted component with a root; a page that declares nothing of its own uses its base page's anchor. Pages are checked five at a time, the ticks fill in as it goes, and the button reads **Stop checking (12/140)** while it runs. Afterwards it splits into **Recheck** and **Show only open**, which filters both tabs to the open pages and the flows that start on one. **Clear results** removes the ticks. The check runs only when you ask: a closed window is answered in milliseconds, but a page missing from an open window takes a full search of it, over a second in a large WPF window. The server's new `page.presence` request does the lookups.
- **Pages & Flows, folders:** pages and flows defined in more than one folder are grouped under a row per folder, such as `pages/dialogs` and `pages/components`, with how many it holds and, after a check, how many are open. Rows inside a folder show only their file name.
- **Discovery, flow start pages:** each flow now reports the page it starts on (`startPage`), read from its code without running it: a parameter typed as a page, else the first page class it creates, else the first one a helper it calls creates (two calls deep, also through imports).
- **Spy, Pick element:** picking a control in a dialog that another window owns, such as the file name box of a file Open dialog shown by a WPF app, now selects it under the dialog's own window in the tree. Before, the Spy looked for it under the owning window, stopped with "Revealed 1 of 3 levels; the rest of the tree changed while loading." and selected the owning window instead.
- **Docs:** the README, the PyPI page and the Marketplace page now start with what WinTestKit is for, with screenshots of the Spy, a highlighted control and the failure report. The PyPI page's install command now installs the inspector extra with `--pre`, as the default backend needs, and no longer describes an outdated starter page. The user guide has a **Common tasks** table and a new **Command line** page for `wtk inspect`, `wtk spy`, `wtk highlight` and `wtk check`. The package metadata adds keywords and classifiers.

## [0.3.0rc7] - 2026-12-09

Seventh 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc7"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc7"`) for WebView2 content.

- **Test report, failures:** a failure leads with a one-line headline and what to try, then where it happened: the line of the test's code that failed and the calls that led to it, each showing its code and an **Open** button that opens it in the editor beside the report (a saved report links with `vscode://`). Under it are the facts that explain a lookup failure: what was looked for, one ancestor per line, where, what was there and the closest match. The full error message is folded away, and the Diagnostics panel no longer repeats it.
- **Test report, steps:** a failure outside any step, such as an element lookup, a property read, a `WPFObject` step or a plain `assert`, is listed as the failed step, with the time it waited and where in the code it failed; it was missing from **Test Steps** before. Reports of earlier runs show such a failure as a last step. Long locators and write audits take one line each, with the full text on hover.
- **Diagnostics:** a WPF text condition (`WPFControlName`, `WPFControlText` or a `WPFObject` step's text) that could not be read for an element now shows as "(not read)" instead of counting as matched, so the closest match no longer claims 100% for an element whose text was never compared. Without a readable text, the closest matches are ranked by their UI Automation name.
- **Test report, WPF object snapshot:** when a test fails, the WPF object tree that `WPFObject` steps and `tree="objects"` locators search is saved as `objects.json`, with the rows of your Spy **Basic view** for every object. That includes the label, parent, size, state, `WPFControlText`, `WPFControlName`, the `w*` helpers and the Win32 Window rows of windows, plus any .NET property you pinned. The **UI Tree** panel shows it as **WPF objects** next to the UI Automation tree: it marks and selects the object the failed lookup searched in, shows the selected object's rows, and searches types, texts and names. Runs from VS Code use your `wintestkit.spy.basicProperties` setting; other runs use the default Basic view or the JSON list in `WTK_SNAPSHOT_PROPERTIES`. The snapshot reuses the test's own inspector session, stops after 8 s or 3,000 objects and says so, never keeps the text of an object named like a password or secret, and leaves out UI Automation rows. On a large WPF app it took 2–5 s per failing test.
- **Errors:** an element reached by a `WPFObject` step is named by its chain, such as `Home.grid.WPFObject("DataGridColumnHeader", "Price")`, instead of `Home.grid.?`.

## [0.3.0rc6] - 2026-12-08

Sixth 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc6"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc6"`) for WebView2 content.

- **Breaking, action waiting:** actions wait by default, up to their timeout, until the element exists, is enabled and is visible: `actionability: strict` is now the default, also in the **Action waiting** setting. A mouse action on an element that is still hidden after scrolling it, such as a drop-down entry while its popup slides open, waits for it as well; `strict` used to let list items, grid rows and cells through without waiting. All of this happens before any input is sent, so the action runs once, and a failure names the condition that never held, such as `stayed hidden for 10.0 s`. Set `actionability: exists` to fail at once on disabled or hidden elements as before; its error for an element without a visible area now says to wait with `expect(...).to_be_visible()`.
- **Editor marks:** a failed check no longer adds "✗ Couldn't check" at the end of the line; the warning underline and its hover still say what went wrong.
- **Spy:** selecting or expanding an element no longer blurs the whole object tree behind "Reloading objects…" while its children load; the row shows its own progress line. The overlay is kept for loading or refreshing the whole tree.

## [0.3.0rc5] - 2026-12-08

Fifth 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc5"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc5"`) for WebView2 content.

- **Companion processes:** `app.companions` lists other programs that belong to the application under test, such as a window it opens from a separate .exe. The Spy's **Show Only Selected App** lists and picks their windows after the app's own (marked with a link), the Test Target view lists them under the application tile with their process IDs, and closing the app closes them too; only an app WinTestKit launched has its companions killed when they will not close, and copies running before the launch are left alone. Choose them from the running programs with **Companion processes…** in the application menu, a click on a companion row, or **Choose…** beside the new **Companion processes** setting. `app.status` reports them, and `App.launch` / `App.attach` take `companions=`.
- **Spy:** **Pick element** picks from what the tree shows. With **Show Only Selected App** it picks only from the app under test, and a Ctrl+Click in another app picks nothing and offers **Show Other Apps**, which also widens the running picker; with other apps shown it picks from any app. `wtk spy` says the same in the terminal. A control picked in another program gets a suggested window with `process="<program>.exe"`, verified against that program's windows.

## [0.3.0rc4] - 2026-12-08

Fourth 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc4"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc4"`) for WebView2 content.

- **Breaking, locators:** elements and windows take a property name and value, or a list of names and a matching list of values, such as `Button("AutomationId", "Save")` or `Element(["ClrClassName", "DataContext.Status"], ["DataGridRow", "Ready"])`. The `automation_id=`, `name=`, `class_name=`, `control_type=`, `where=` and `title=` keywords, the dict form of `any_of`, wildcard values and the `clr:`, `type:`, `wpf:`, `field:` and `dp:` prefixes are gone; patterns are regular expressions. Spy names such as `ClrClassName` and `WPFControlText`, bare .NET paths, private fields and attached properties such as `(Grid.Row)` work directly, and `property_aliases` targets use the same names. Errors, `wtk check`, reports and tooltips show the written names; Insert Element, Copy as code and the NameMapping importer write the new form, and the Spy's Standard row Name is now Label.
- **Breaking, key strings:** `~` is Alt and `!` is Shift, as in migrated suites. Swap the two in strings written for the earlier mapping.
- **Breaking, failure screenshots:** reports capture only the application's window by default; set `screenshots_desktop: true` (also in the Test Target editor) to include the whole desktop.
- **Breaking, App-level searches:** `find_child(app, ...)` counts object-tree levels, as documented. 0.3.0rc3 searched some of them through UI Automation, which counts fewer levels, so depths tuned against it may need raising.
- **Object tree:** `WndCaption`, `WndClass` and `ControlId` match native windows only, top-level and child; combining them with managed properties in one call is an error that says to search in two steps. `Window()` steps and native-window labels follow the Win32 child-window tree, including windows hidden from UI Automation. Window nodes match and report `HwndSource` and `System.Windows.Interop.HwndSource`, and their only child is the root visual.
- **Finders:** conditions accept the `cmp` prefix, `refresh` can be passed by position, and `find_child_ex` / `find_ex` wait for the element. Ambiguity warnings appear once and ignore matches inside the first match. A process-only label points to `finders.process`, and wildcard titles in `Name` label values reach the agent in a form it accepts.
- **Speed:** label chains on large screens no longer repeat walks or map to UI Automation on success, and a failing chain is diagnosed once.
- **Not-found errors:** a lookup that matches nothing, also from the application, lists the closest candidates within a stated search bound, ranked by x:Name, WPF text and type as well. Misses from the application list only named objects down to the lookup's depth. Long label chains fail with a short message, and property and element failures name their targets.
- **Managed inspection:** `get_ref(path)` returns a managed object to read, call methods on, set properties on, or pass as a method argument, and `call("A.B.Method", ...)` and `set_property("A.B.Prop", ...)` act on nested objects. When a call with object arguments is not allowed, the hint asks for the method's declared parameter types as the Spy shows them. Members hidden with `new` resolve to the most-derived declaration.
- **Actions:** when another window is in front of the target, the error names it: title, class and program for windows of the application under test, only the program and class for others. Mouse and keyboard input to a window that a modal dialog disables fails and names the dialog, also when the dialog has no owner, instead of reporting success while Windows ignores the input.
- **Geometry:** a WPF window's rectangle is its outer frame, as UI Automation reports it, so window offsets and bounds match the UIA backend.
- **Command line:** `wtk inspect --objects` prints the WPF object tree as pasteable label steps with runtime types, with `--window`, `--depth` and `--max-nodes`. `wtk check` reports when an indexed locator picks from several matches, `wtk init` writes the default launch, timeout and backend settings, and the NameMapping importer writes TODOs for `Id` and `Index`.
- **Signing:** releases can sign the inspector binaries, and `wtk doctor` reports their verified signer.
- **Test runs:** no pytest assertion-rewrite warnings when WinTestKit starts.
- **Guides:** PyPI install steps, tables mapping a migrated suite's utility objects and project settings, a section for suites already written in Python, a Jenkins pipeline, a security note for IT, versioning and upgrades, and recipes for reusing one application across tests and for closing unexpected windows in a fixture.

## [0.3.0rc3] - 2026-12-06

Third 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc3"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc3"`) for WebView2 content.

- **Plain messages:** every error and warning says what went wrong in plain words, names the app by its program name (never the window title) and gives one next step. Codes and technical text moved to a Details view and the log.
- **Real actions instead of Retry:** inspector failures offer the action that fixes them, such as Close or Restart the app holding an outdated inspector (closed safely by process identity), Start the app, Refresh, Pick again, Read again, Reinstall inspector, Choose Python interpreter, Check setup, Open settings and Save diagnostics.
- **Test failures:** pytest shows only the test's own lines and the message once, and the short summary is the plain first line. `expect()` failures are reported as "Check failed". Web element failures name the element as declared on its page, or its locator and page.
- **`wtk doctor` and the command line:** plain checks and configuration errors; an unsigned prerelease inspector is no longer a warning.
- **Spy:** elements that vanished offer Refresh and Pick again, Read again keeps your place, and confirmations have a single Cancel. Test runs from Test Explorer pause the Spy ("Paused while tests run.") and reconnect it afterwards, keeping the shown properties on screen until the new values arrive.
- **Editor marks:** a failed check reads "✗ Couldn't check", and on long lines the mark sits after the element name so it stays visible. When the app is closed, Highlight and Check say so and ask you to start it.

## [0.3.0rc2] - 2026-12-05

Second 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc2"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc2"`) for WebView2 content.

- **Spy Properties look:** nested members show their full path with the parent part muted (`BaseUri.Host`), a 24 px indent per level and tree connectors. The kind marks (dependency, attached, static) moved to the row tooltip, the settable pencil sits after the name, member counts read `· 17 members`, and Read again appears on hover. Open parent rows stick below their group heading and leave with their last member, also in a narrow panel. Refreshes keep the row you are reading in place instead of jumping to the top or shifting by a line.
- **Expanding objects:** values that a getter builds on every call (for example a list) stay alive after they are read, so expanding them no longer shows "0 properties". If an expand still fails, the Spy reads the member again from its parent; when that fails too, the row shows the error with a Retry action instead of an empty object.
- **Properties search:** a row that matches the search shows all its open members, and the count reads `3 of 17 members` when the search hides some.
- **Basic view:** members of an object that is not in the Basic view no longer stay visible after switching off Show all properties.
- **Loaded inspector check:** when another inspector build of the same version is already loaded in the application, attaching reports it with both file paths and asks for a restart instead of silently using it. `wtk doctor` shows the loaded agent and whether it matches the installed payload; a mismatch is a warning, not a failure of the machine.
- **Spy log:** every failed nested expand is logged with its member path and object ID, recoveries are logged at info level, and repeated failures are counted instead of dropped.
- **Label paths:** a finder search that continues after a deadline no longer resends a spent continuation, object labels round-trip when an element's content is an object, and `WPFControlName` and `WPFControlAutomationId` map to `AutomationId` on the UI Automation form.

## [0.3.0rc1] - 2026-12-05

First 0.3 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.3.0rc1"`; add the `web` extra (`"wintestkit[inspector,web]==0.3.0rc1"`) for WebView2 content.

- **Legacy object model:** WPFControlText, WPFControlName and automation ID values, the object tree (popups, generated text, template parts) and grid ordinals follow the legacy rules. Spy Standard rows show legacy `Name`, `FullName` and `Parent` labels, Win32 window facts (index, Unicode), process details for the process row, and legacy helper properties such as `wItemCount`, `wItemList`, `wText`, `wState` and `wTabCount`.
- **Members that take arguments:** the indexed helpers `wItem(Index)`, `wSelected(Index)`, `wTabCaption(Index)`, `wColumn(Index)`, `wValue(Row, Column)` and `wItemInformation(Index)` appear as Spy rows with an argument input. .NET indexers such as `Item[Int32 index]` are listed with their parameters and read with the arguments you enter; they are never read automatically.
- **Label paths:** `WPFObject(Class, text, index)` steps match the text the Spy writes into labels, so content rendered through `ToString` no longer breaks a path. Legacy WinForms adapter steps resolve, and a wrong adapter index reports the element as not found.
- **Values:** `Type` values show the type they name, bit-set enums without `[Flags]` show member names, each dependency property is listed once, and attached properties come from the WPF property registry without initializing unrelated types.
- **Method calls:** a failed call shows the exception type and message. A result object that overrides `ToString` shows its text. The Spy refuses non-public framework methods, because some end the application; test code can still call them when they are listed under `inspector.writes.allow`.
- **Reliability:** picking waits for earlier inspector work, arms quickly and keeps the previous selection from loading over the new one. Full UI Automation property reads are capped at two seconds and skip the selection property that can block a provider. Long generic paths can be read, and an invalid path in a read batch fails only its own row. Inspecting a WinForms control never creates its window.

## [0.2.0rc2] - 2026-12-02

Second 0.2 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.2.0rc2"`; add the `web` extra (`"wintestkit[inspector,web]==0.2.0rc2"`) for WebView2 content.

- **Spy Properties:** Expanding an object-valued .NET property, field, collection item, binding or style object reads its members automatically using the selected object's per-getter time limit, budget and getter consent. Members appear inline under the parent with short names, indented 16 px per level and a vertical line for each parent level. The open parent row stays pinned while its children scroll and shows a count badge such as "11 properties". Collapsing and reopening does not read the members again. Non-public properties, indexers, write-only properties and unsupported types are no longer listed. Object values show `(Object)` and null values show `(Null Object)`. Only `ClrClassName` and `ClrFullClassName` remain as type rows; the `ClrFullClassName` tooltip shows the assembly and base types. Nested member tooltips show their path and, when a test can read the member, its key, such as `clr:Engine.SlotCount`.
- **Spy Fields:** Fields of an opened object appear under their parent in the Fields tab, where the parent has a "property" tag. Each block includes static fields, and a link at its end switches between the Properties and Fields tabs and scrolls to the corresponding block. Fields with the same name on different classes show the declaring class again. Auto-property backing fields (`<Name>k__BackingField`) are listed and are hidden whenever the property itself is redacted.
- **Settable properties:** Properties with a public setter, and dependency or attached properties that are not read-only, show a pencil marker with a "Settable" tooltip. Kind markers, the expand chevron, the pencil and the name have separate slots so they no longer overlap.
- **Inspector:** Explicitly implemented interface properties are listed and read under their short names in Spy and in `clr:` keys, such as `element.get("clr:Engine.SlotCount")`, unless the class has its own member with that name. Members report a new optional `writable` flag.

## [0.2.0rc1] - 2026-12-01

First 0.2 prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.2.0rc1"`; add the `web` extra (`"wintestkit[inspector,web]==0.2.0rc1"`) for WebView2 content. The first upgrade from rc9 asks to close applications that still have the rc9 inspector loaded.

- **Inspector attachment:** Two WinTestKit processes attaching to one application at the same moment (such as Spy and the extension's environment check) no longer time out: the second waits, then reports that the inspector is already attached. Copying and checking the inspector files no longer counts against `attach_timeout`, and only the files the application needs are read, so a 64-bit application never reads the x86 launcher. `wtk doctor` reports an attach timeout as a warning to run the check again instead of a failure. Before an upgrade, the extension also finds applications holding the copied inspector files.

## [0.1.1rc9] - 2026-11-29

Ninth prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.1.1rc9"`; add the `web` extra (`"wintestkit[inspector,web]==0.1.1rc9"`) for WebView2 content. The first upgrade from rc8 asks to close applications that still have the rc8 inspector loaded.

- **Migrating suites:** Suites written for record/replay tools that find controls at runtime can be ported as they are. `find_child`, `wpf_object(parent, type, text, index)`, `window(parent, class, caption, index)` and `from_label(app, '<label chain>')` take the old property names (class and control names, window class, caption and control id, visible-on-screen, exists, item counts and lists, OLE values) and turn each step into an ordinary locator. Managed paths take indexers (`Items.Item[0]`), `DataContext` members and qualified type keys, and numbers compare loosely, as the old tools did.
- **Object tree:** `tree="objects"` searches the tree those tools count: the visual tree without ControlTemplate parts and items-panel instances, with a window node per WPF window, depth-first first match and same-type ordinals. An element's text is the text it shows, including the rendered text of data-templated content such as menu items and rows bound to view models. `tree="windows"` searches native child windows by class, caption and control id, with or without `&` mnemonics. Every element has `parent`, `children`, `child_count`, `label` and `full_name`.
- **NameMapping import:** `wtk import-namemapping` reads real exported mapping files, takes the first match as the mapping does, detects WPF from the window, and uses the native window tree for chains that only name window classes.
- **Actions and checks:** Migration key strings (`^a[Del]6[Enter]`, `[Hold]` and modifiers), click offsets with `-1` for the centre, drag, activate and close, `check_property`/`wait_property` with the old condition names, and soft errors. Typing works on controls that hand focus to an inner editor, and each batch checks where the focus is. Errors from disabled or hidden controls are shown unless the control is a password field.
- **Applications:** The clipboard, several applications in one test (the `apps` fixture), elevated launch, `wait_process`, graceful close with save prompts, bare executable names found on PATH, and launcher stubs that start the real application in another process. App-wide searches no longer wait for the inspector when UI Automation can answer, and native windows of a WPF application no longer break object-tree searches.
- **Grids:** DataGrid helpers keep rows whose cells UI Automation cannot read, leave out collapsed and hidden columns, read cells of rows and items that only the inspector can map, and scroll realized rows that are off screen into view before clicking them.
- **WinForms:** Managed reads, matches and writes work on WinForms controls, including a WinForms control hosted in a WPF `WindowsFormsHost` (for example chart series counts and footers). Spy shows the hosted control under its host and picks inside it.
- **WebView2:** With the `web` extra, `app.web_page(url)` connects to an application's WebView2 content through its debugging port (`webview_debug_port` when launching) and finds elements by CSS, through shadow roots too. No browser is downloaded.
- **Inspector sessions:** Object handles are counted, so releasing one can no longer free an object still in use; sessions survive idle periods and attach again by themselves. An attach that a lookup starts gets the whole `inspector.attach_timeout`, an attach that times out on a slow start is tried again (up to three times in a row), a launch whose attach times out still succeeds, and not-found messages never start an attach of their own.
- **Spy labels are code:** For WPF the Spy shows the object tree the Python library's labels are written against: template parts and items panels are hidden and the objects below them move up to the control that owns them. A WPF window is a window node (`WPFObject("HwndSource: <x:Name of its root visual, else its type>", "<title>")`) whose only child is the root visual, each popup is a window node of its own, and Win32 windows read `Window("<class>", "<caption>")`. Labels follow the library exactly (a lone argument is the x:Name; otherwise the type and the text, `""` for an empty text, with the `wpf:Ordinal` only where type and text repeat), so anything Spy shows can be pasted into code and resolves to the same object. The Properties view shows the label as **Name**, the chain from the process as **FullName** and the parent's label as **Parent**; its actions menu has **Copy label chain** and **Copy as code** (`from_label(app, '<chain>')`).
- **Show template parts:** A new Spy toolbar button and setting `wintestkit.spy.showTemplateParts` (off by default) show the full visual tree again. Its labels are dotted and marked as not pasteable, and the copy actions are off while it is on.
- **Window labels:** A window whose root visual has an x:Name is labelled `HwndSource: <x:Name>` (otherwise by the root's type) in the library and the Spy. Steps written with the type spelling still resolve the window.
- **Picking:** A pick on a part of a control's template selects the control that owns it unless template parts are shown.

## [0.1.1rc8] - 2026-11-27

Eighth prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.1.1rc8"`. The first upgrade from rc7 asks to close applications that still have the rc7 inspector loaded.

- **Busy applications:** Picking or reading elements deep inside Ribbon and other nested templates no longer freezes the application for seconds, and Ctrl+Click on such an element no longer freezes it for about 0.4 s, because the inspector checks for password fields without revisiting each templated ancestor and reads each ancestor's x:Name directly.
- **Diagnostics:** When an inspector request times out, the log and messages say whether the application's UI thread was busy or the inspector's own request ran long, with timings. The inspector now answers before WinTestKit stops waiting for it, so these details are no longer lost. Spy stops queuing more reads behind a stalled request and logs repeated stalls with a count.
- **Inspector sessions:** A request started with almost no time left no longer ends the inspector session, and an attach that timed out only because the calling step had run out of time is tried again on the next step instead of failing every later step with a growing message.
- **Spy:** Revealing a picked element 50 to 60 levels deep takes about 3 s instead of 13 s. A Properties list continued after its page expired reads its earlier pages again instead of showing `invalidPageToken` with an Attach button. An object without a UI Automation peer shows its type in the Selected object header, counts its children without expanding its row, and gets a locator named after its x:Name or type instead of `_1`.
- **Check all:** Checking a page with elements that are not on screen takes about 13 s instead of 75 s, because all previews share one scan of the window for sensitive controls and a missing component root is searched once for all of its elements.
- **Waits and checks:** Immediate element and collection checks work when the WPF inspector needs to attach. `expect(...)` waits run to their full timeout and fail with an assertion when the element is missing, instead of stopping up to 2 s early with an inspector deadline error.
- **Checks and toggles:** Checkbox actions honor mouse input mode. When checking or toggling a box opens a dialog, the step stops at once and names the dialog, in both input modes; tooltips are not mistaken for dialogs.
- **Grids:** DataGrid helpers skip group headers when counting, selecting and comparing rows, omit unavailable blank-header columns from row text and default comparisons, and show selected items by their cell text. Indexed row and cell access stops at the wanted data row, `find_row` reads only the searched column, and explicit access to an unavailable cell returns empty text. `deselect()` and `clear_selection()` also clear rows selected only by their cells, in both input modes.
- **Initialization:** `wtk init --app X` generates a starter page and test for your application instead of VS Code (or a clearly marked `TODO` and a starter test that fails with an explanation when no executable name is known), `--args` records launch arguments, and a new `pyproject.toml` is reported as "Created".
- **App lifecycle:** Launch for tests no longer closes or kills an application that was already running: it attaches to it for the session, says so once, and leaves it running. The new `app.close_existing` setting closes it gracefully first, and a blocked close fails the run instead of force-killing an app WinTestKit did not start. Relaunches keep the configured launch arguments.

## [0.1.1rc7] - 2026-11-26

Seventh prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.1.1rc7"`. The first upgrade from rc6 asks to close applications that still have the rc6 inspector loaded.

- **Picking:** Picks on large WPF panels take about 4 s instead of 9 s, because Spy maps a page of tree rows to UI Automation in batched searches. Spy re-resolves a picked object at its screen position when the application replaces it, reveals the visual host of WPF content, repairs missing managed ancestors, matches recreated nodes by their full identity, and logs each reveal step. Large managed trees stay inspectable because the least recently used object leases are demoted.
- **Busy applications:** The inspector raises a queued read to normal dispatcher priority after 250 ms, so a busy UI thread no longer starves it. While the UI thread is hung, Refresh keeps the tree and the selection, the Properties sidebar says the UI thread is busy instead of offering Attach and loads its values by itself when the application responds, and Check exists and Check all report **App not responding** instead of "not found", without red underlines.
- **Previews:** Check exists saves previews for windows (with sensitive controls blacked out) and for collections (the first match with its window and the match count), captures peerless WPF elements, and says why a preview was not saved in the editor hover, Page Tree and output log. Spy shows a live preview for every row, including top-level windows and Process rows, never larger than the element's natural size.
- **Properties sidebar:** Pins choose the rows of the Basic view and **Reset Basic view** restores the defaults; the list is the user setting `wintestkit.spy.basicProperties`, which replaces `wintestkit.spy.shownProperties`. Descriptions are tooltips on the row names, a "Name copied" or "Value copied" label appears beside the pointer, WPF Visible, IsEnabled and HasKeyboardFocus read `true` and `false`, a top-level window's Parent is its process, and the **…** menu focuses its first item.
- **Spy:** The Objects tree gets the width the Selected object pane does not need, the splitter is remembered per workspace (double-click resets it), unnamed objects keep their tree label in the Selected object header, processes that exit leave the tree without a Refresh, and Show Other Apps stays available while the app under test is stopped.
- **Protection:** Only password fields stay protected, so bindings, text and values of windows and panels without their own automation peer are readable.
- **App lifecycle:** WinTestKit remembers that it launched the app while any process it launched still runs, and Close App says when it would also close instances WinTestKit did not start.
- **Diagnostics:** Inspector injection and bootstrap failures are reported precisely, the injector log is included in Save Diagnostics, and configuration changes no longer restart the server needlessly.

## [0.1.1rc6] - 2026-11-24

Sixth prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.1.1rc6"`. The first upgrade from rc5 asks to close applications that still have the rc5 inspector loaded.

- **Upgrades:** The inspector is now injected from a verified copy next to the Python environment (or under `%LOCALAPPDATA%\WinTestKit\inspector`), so a running application no longer locks the installed package. Before installing, the extension names the applications that still hold older inspector files and offers to close them; force closing needs a second confirmation. A locked-file failure names the applications instead of showing the raw pip error, and pip rollback leftovers (`~intestkit…`) are removed after a successful install.
- **Properties sidebar:** Click a name or value to copy it. Readable rows have a **Read again** icon and methods an **Invoke** icon; the row menu, Copy locator key and pinning are gone. `MappedName` is no longer listed. The Detach, Refresh metadata and Export metadata menu moved to a button beside the search box.
- **Spy:** Expanding a WPF tree row no longer fails with `objectStale` after the Properties sidebar changes selection, and a stale row reloads the tree instead of showing an error. When the application's UI thread is busy, Spy says so and names the application and PID instead of reporting a failed attach, and inspector timeouts report how long the work waited and ran.
- **Diagnostics:** **WinTestKit: Save Diagnostics…** collects versions, the WinTestKit log, `wtk doctor` checks and settings into a local zip for debugging. User, computer and domain names, home paths, email addresses and secret settings are redacted, the bundle opens for review before it is saved, and nothing is uploaded. The Spy trace, which may contain application values, is opt-in. See the diagnostics guide.

## [0.1.1rc5] - 2026-11-24

Fifth prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.1.1rc5"`. Restart a target that still runs an older inspector agent.

- **Properties sidebar:** A **Show all properties** switch replaces the Basic and Advanced button, and the row menu's **Pin** and **Unpin** replace Show in and Remove from Basic view. The search box has a search icon, Properties, Fields and Methods form one split button, and the **…** menu (Detach, Refresh metadata, Export metadata) moves to the preview heading after **In App context**.

- **Properties sidebar:** Collapsible sections now show managed members in one alphabetical .NET list, with property-kind markers and control identification values when **Show all properties** is off.

- **Managed inspection:** Selecting a WPF object now lists its **Events** under .NET in the Properties sidebar, with who handles them. Every routed event that applies to the type (and its base types) shows as `routed (Bubble), 2 handlers`, with the handlers added in code or XAML listed by declaring type and method name and marked `handledEventsToo` where they take handled events; every CLR event the type declares, instance or static, shows as `CLR, 1 subscriber`, with the subscribers read from its backing delegate field. A CLR event that only wraps a routed event (`Button.Click`) is listed once, as routed. An event whose handlers the inspector cannot read says `handlers unknown`; a password control lists names only. Events somebody handles come first, and each opens to one row per handler. Only metadata and delegate lists are read: no handler runs, so events do not spend the automatic read budget. New `members.events` request (`membersEvents` feature, `InspectorClient.events` and the `inspect.managed.events` RPC); restart a target that still runs an older agent.

- **Managed inspection:** Resources in the Properties sidebar are listed by key and created only when asked for. Listing the resources of an element or the application no longer instantiates the lazily created resources of the dictionaries it lists (nor does naming the key of the element's style); each resource row says `(expand to read)`, and expanding it reads that one value through the new `members.resource` request (`InspectorClient.resource` and the `inspect.managed.resource` RPC), then shows it and, for an object, its members and items. Resource entries in the `members.styling` result now carry `key`, `keyKind` and `index` instead of a value.

- **Managed inspection:** Selecting a WPF element now also shows its **Style and template** and **Resources** under .NET in the Properties sidebar: the style in use (its source, target type and key), its `Setter <Owner.Property>` rows with `DynamicResource`, binding and `TemplateBinding` markup named instead of evaluated, the `BasedOn` chain, and triggers that open to their conditions, setters and, for property triggers, whether they are active now; the control, content, item and item container templates with their triggers and named parts, the items panel and the templated parent; and the element's own resources (string, type and component keys, objects expandable), merged dictionary sources and an **Application resources** summary. It uses the new `members.styling` request (`membersStyling` feature, `InspectorClient.styling` and the `inspect.managed.styling` RPC) and runs no application getter; restart a target that still runs an older agent.

- **Managed inspection:** Bindings in the Properties sidebar open to their full details: mode, update trigger, path, `XPath`, element name, relative source, source and converter types, `ConverterParameter`, `ConverterCulture`, `StringFormat`, `FallbackValue`, `TargetNullValue`, `Delay`, binding group, `IsAsync`, the notify and validation flags, validation rules, the resolved `DataItem` and `ResolvedSource` with its property name, error state and the active child of a `PriorityBinding`. `DataItem` and `ResolvedSource` expand like any object, and the children of Multi- and PriorityBindings nest under their parent. Values follow the redaction rules of member reads; empty and default fields are left out of the list.

- **Managed inspection:** Expanding an object in Spy now lists the items of a collection (arrays, lists, dictionaries and other enumerables) under it: a `Count` row, `[0]`, `[1]`, ... rows (`[key]` for dictionaries), and a **Load more** row for further pages. Items that are objects expand like any other row, and a collection that throws while it is enumerated shows `Enumeration threw <type>: <message>` after the items read so far. Enumeration runs only when you expand a row, never in the automatic read. Restart a target that still runs an older inspector agent.

- Show safe, bounded getter failure messages in managed Spy.

- **Managed inspection:** Show non-default attached properties supplied by styles, templates, and inheritance.

- **Managed inspection:** Spy lists inherited static properties and fields, and groups static methods separately.

- **Properties sidebar:** With **Show all properties** off, Standard and .NET values are separated; with it on, managed members appear under collapsible category headings, with instance and static fields and methods grouped separately. **Read remaining** continues rows left unread after the automatic read budget.

- Highlight peerless WPF elements and report ancestor outlines; configure outline thickness.

## [0.1.1rc4] - 2026-11-23

Fourth prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit[inspector]==0.1.1rc4"`.

- **Spy:** Attach failures now show the real .NET error code, a hint and `wtk doctor` guidance in the tree, the Properties header and the WinTestKit output channel, logged once per attempt. A disabled inspector, a different inspector build already loaded in the target (`agentVersionMismatch`) and a blocked attach each get their own message. Re-attaching after **Detach** works, and Spy keeps one shared session.
- **Compatibility:** The extension and the `wintestkit` and `wintestkit-inspector` packages now share a lockstep minimum. Spy and test runs on an older package are blocked with an **Upgrade wintestkit to <minimum>** action that installs the matching release through pip or uv and restarts the server.
- **Spy tree:** Windows are grouped under `Process("<exe>")` rows with the executable's icon and PID. Rows read `WPFObject("name")`, `UIAObject(...)` or `Window("Class")` with only the arguments needed to tell siblings apart, the control's text and a place among repeats, one icon per control type and a **WPF**, **WinForms**, **Win32** or **UIA** badge. WPF rows now show the control's text (`Text`, `Content`, `Header`, `Title`; password boxes are never read). Refresh and pick update the loaded tree in place and keep expansion, selection and scroll. Newly opened or picked labels scroll into view. Children keep their visual order after a pick.
- **Properties sidebar:** A new Properties view in the secondary sidebar shows the live preview and Properties, Fields and Methods tabs, one search box and a Description pane. The **Basic** view lists nine rows; the **Advanced** view groups them as Standard, Extended, .NET and UI Automation, each value once. It adds `FullName` (the locator path), `MappedName` (`Page.element`) and a clickable `Parent`. The row menu offers Copy value, Copy name, Copy locator key, Expand, Read again and Show in Basic view. Every .NET member is read automatically in the background, with a 250 ms getter limit and a 5 s budget per object, and unreadable members say why (for example "Not readable: internal member"). The Methods tab invokes a method from its row menu with an inline argument form and a confirmation, and shows the result inline. Decimal values no longer break the session.
- **Spy:** WinForms (.NET Framework 4.8, .NET 8 and .NET 10) applications now attach like WPF ones. The tree follows `Control.Controls` and the items of a `ToolStrip` or menu, rows read `WinFormsObject("button1")` (the control's `Name`, else type, text and place among siblings) with a **WinForms** badge, and the Properties sidebar's Properties, Fields and Methods tabs, automatic reads, method calls and redaction work as for WPF. The text of a password box is never read. WinForms windows whose process the inspector cannot attach to keep the UI Automation tree. Spy attaches to a WinForms application on demand; launching an application for tests still attaches the agent only for WPF. `wtk doctor --agent` checks WinForms applications too.
- **Spy:** Selecting a control with a native window handle (Win32, MFC, WinForms, dialogs) now shows a **Win32 Window** group: window class, decoded window, extended and class-specific styles (`BS_*`, `ES_*`, `SS_*`, `CBS_*`, `LBS_*`, `DS_*` and the common list, tree and tab styles) with the raw values, control ID, text, process and thread, owner and parent, window and client rectangles, visibility, enabled and topmost state, and DPI. The Basic view shows the class, control ID, text, handle and styles. Such controls are labelled `Window("Class", "text", index)` in the tree. Every UI Automation property and supported pattern now loads with the selection, so the **Load all properties** button is gone.
- **Element checks:** Instant element checks no longer time out at 0.0 s before the inspector attaches, and a failed check says why an element was not found, with the nearest candidates.
- **Page Tree:** Element names stay in full; long locators are cut in the middle and scroll sideways.
- **Diagnostics:** The new `wintestkit.spy.traceFile` setting records Spy messages for replaying a bug, and `wintestkit.spy.showRefreshCounts` reports how many rows a refresh added, removed, kept and redrew.

## [0.1.1rc3] - 2026-11-17

Third prerelease. Install the extension's pre-release channel together with `pip install --pre "wintestkit==0.1.1rc3"`.

- **WPF backend:** The default `backend: auto` now uses an injected inspector agent for WPF windows and UI Automation for other windows. Install `wintestkit[inspector]`, or choose `backend: uia` to opt out. Mouse input is now the default on both backends; choose `input_mode: pattern` to use patterns. Managed `clr:` and `type:` locators, virtualized item search and agent-side events support WPF automation. Use `wtk doctor --agent` to check the agent and `wtk compare` to compare runs.
- **Spy:** Browse paged WPF visual and logical trees, pick elements with WPF hit testing, inspect managed properties and verify locators. The configured app attaches automatically in a trusted workspace; other apps ask for consent. Blocked attachment shows guidance. Insert the new typed controls from Spy.
- **Locators:** Use `any_of` for alternative property groups and `has=` to require a matching child.
- **Actions:** Actions now wait for existence only by default and report disabled or hidden elements immediately. Set `actionability: strict` to also wait for enabled and visible elements. Add `drag_to` and `drag_by`, positioned, middle and modified clicks, scrolling, keyboard and window keys, window move, resize and activation, menu and tree paths, multi-select and `to_have_rows`.
- **Typed controls:** Add Menu, ContextMenu, Slider, ScrollBar, ProgressBar, DatePicker, Expander, ToggleButton, Hyperlink (UIA backend only), ToolBar and StatusBar.
- **Managed access:** Read managed properties with `el.get("clr:Name")`, `wait_for_property` and `to_have_property`. Opt in to audited writes and method calls with an allowlist; typed arguments are available through `wintestkit.managed`, and calls return their results. Public instance methods marked `[Pure]` can be called without an allowlist entry.
- **Migration:** Use `wintestkit.finders` find helpers, import NameMapping files and convert legacy key strings. First-match finders warn when a locator is ambiguous.
- **Reporting:** Add `wintestkit.step` and `log.message`, `log.warning` and `log.picture` for structured reports.
- **Configuration:** Add Action waiting and backend selection to VS Code settings, align defaults with Python and show WPF agent doctor failures in setup health. Preserve unfinished edits, selection and focus during background refreshes. Navigate option groups and highlight swatches with arrow keys, Home and End.
- **Page Tree:** Show the selected element's last checked capture in a pinned Preview section, with Element and In App views, image viewer access, capture age and separate empty states.

## [0.1.1rc2] - 2026-10-23

Second prerelease. Install the extension's pre-release channel together with
`pip install --pre "wintestkit==0.1.1rc2"`.

- Fix **Check all elements in this class** not marking the elements of mounted components (such as a
  page's `navigation` or `number_pad`) in the Page Tree. The check ran and reported its totals, but
  only the page's own elements were updated. Component rows under the page that was checked now get
  their ticks and crosses, and only those: the same component under another page is not touched,
  since it may be in a different state there. Checking a component element on its own still marks it
  wherever it appears.
- Add **Share Check Element captures in the repository** (`object_previews_share`, default off).
  It is a repository-wide choice, so it exists only in Repository Settings and is disabled until
  **Save Check Element captures** is on; User Settings show its state with a button to Repository
  Settings. While off, `object-previews/` is added to `.gitignore` so captures stay on each machine;
  turning it on removes that line. Needs the Python package from this version.
- Fix saved element captures piling up in `object-previews/`. A new capture now deletes the images
  it replaces instead of keeping them for an hour, so each element keeps one pair; older leftovers
  are pruned the next time that element is checked. Needs the Python package from this version.
- **Check all elements in this class** now saves a capture for every uniquely found single element,
  not only for single-element checks, and shows a spinner (a **Checking all elements…** CodeLens, the
  page's row in the Page Tree and a progress notification) while it runs. Needs the Python package
  from this version.
- Keep Check exists and Highlight results (CodeLens status, inline markers, tree icons) when you
  close or leave a file, save or edit it, or the project is rediscovered. Results now follow their
  element to its new line and are only dropped if the element no longer exists. They are cleared on a
  window reload or with the new **Clear results** button in the Page Tree toolbar.
- Fix saved Check exists captures for hosted Windows apps such as Calculator, and scan
  non-rendered UI containers without discarding otherwise safe window captures.
- Keep single-element checks responsive during discovery refreshes, show progress and explicit
  outcomes, and log check requests/results instead of silently skipping stale CodeLens targets.
- Capture saved element images only when a single element's **Check exists** CodeLens succeeds,
  rather than during tests. Hover over its name in Python to see the crop, capture time and links
  to the full image or outlined app window. References work when Python can resolve the declaration.
  Highlight does not capture. Remove saved/offline Spy mode; selecting a page
  element opens its source without replacing live Spy. Older automatic captures need an explicit
  check before they appear in hovers. Needs the Python package from this version.
- Fix Spy's live preview being blurry. Captures were shrunk to 1600 px on their longest edge, so a
  full-screen window on a 3440x1440 monitor lost more than half its resolution and its text turned
  to mush, in the panel and when zoomed in the image viewer. They are now sent at their real size
  (lossless WebP of a UI is small: about 150 KB for a full 3440x1408 window, roughly 0.17 s slower
  to capture); only a capture past 7680 px, or one too busy to fit 12 MiB, is scaled down. The red
  outline now grows with the window so it stays visible when the panel shrinks the picture, and a
  small element crop that the panel enlarges is drawn with sharp pixels instead of a smoothed blur.
  Needs the `wintestkit` package from this version.
- Rename the **Highlight actions** setting to **Flash elements during test runs** in the Configuration
  page, so it is not confused with Spy's Highlight. Only the label and description change: the
  `highlight_actions` key, the `--wtk-highlight` option and existing configuration files are unchanged.
- Add a `highlight_color` setting (`#RRGGBB`, default `#FF0000`) for the outline drawn around an
  element by Flash elements during test runs (`highlight_actions`), Spy, `element.highlight()`, `wtk highlight` and the editor's highlight
  commands. In the Configuration page (User Settings, Debugging) it is a row of swatches plus a
  custom colour picker, with a small diagram of a highlighted button. Quote the value in YAML,
  because an unquoted `#` starts a comment. Needs the `wintestkit` package from this version.
- Allow the committed `wintestkit.yaml` to set `app.path` as a path relative to the project folder and to
  share `app.args`, so a repository can point at its own build output (`bin/Debug/App.exe`) and
  launch flags. Absolute, drive and UNC paths are still rejected there, with a message pointing to
  `wintestkit.local.yaml`, and a local value still overrides the shared one. In the Configuration page
  **Browse…** now also works in Repository Settings and stores the path relative to the project
  (refusing files outside it). Needs the `wintestkit` package from this version.
- Redesign the Configuration page: the collapsed **Advanced options** section is gone, so every
  setting is visible at once, with the application executable now the first row of **Application**.
  Settings sit in rounded cards with the control beside the label,
  numbers get a slider next to the exact value, options become a segmented control and booleans a
  switch. Controls are always editable, so changing a value overrides it in place (replacing the per-row
  override checkbox and the Reset button). In **User Settings** a setting whose value differs from what it would be without your file (its
  default, or the repository value) has a short accent bar on its left edge, inset from the top and bottom. A
  value that merely equals the default is not treated as modified, and Repository Settings mark nothing. A setting that the repository's
  `wintestkit.yaml` also sets is greyed out under a blurred **Override Repository Setting** button while the
  repository value is in use; clicking it makes the control editable (starting from the repository
  value) and shows a grey git tab on the card edge that returns to the repository value.
  Settings without a repository value have neither, and **Repository Settings** warns on a
  setting your User Settings override. Small
  illustrations (shown only while a setting is editable) show what Input mode (UI Automation versus mouse), the Replay capture scope (window versus whole screen) do. Every
  change in **User Settings** (the machine-local file, formerly "This machine") and **Repository
  Settings** (formerly "Shared project") is saved immediately, so there is no Save button. In
  Repository Settings every setting starts off (blank and greyed out);
  a blurred **Enable Setting for Repository** button turns each one on separately, writing its
  default to `wintestkit.yaml` or waiting for a value when it has none, and a red git tab on the
  card edge removes it from the file again; clearing a value, or leaving an enabled setting empty,
  switches it off too. While a change is being written a small "Saving" spinner shows at the right of the
  file line (for at least half a second, so it does not flicker), instead of briefly flashing an
  "unsaved changes" banner. The scope switch
  and Open YAML stay in a sticky bar.
- List the desktop's windows for Spy's "show other apps" scope with `EnumWindows` instead of UI
  Automation's desktop root. UI Automation visits every hidden window of every process, so one slow
  provider on the machine made each refresh take around six seconds, queued status checks behind
  it, and let short-lived windows vanish before they were read (reported as an incomplete
  enumeration). The same roots now load in about 0.1 s.
- Merge Spy's Inspection section into **All properties**: one list sorted alphabetically, in which
  nested values (such as `RuntimeId`, `BoundingRectangle` and element lists) show an arrow and a
  count and open in place, several levels deep, with the nested rows indented, tinted and marked
  as belonging to their parent. Properties that hold UI Automation elements or element arrays
  (`ControllerFor`, `DescribedBy`, `SelectionSelection`, ...) are now read into nested rows
  instead of being shown as opaque.
- Add a pin button, shown on the row under the pointer, to each property in **All properties** to show it, in a new **Pinned** group,
  for every selected object. The list is the user setting `wintestkit.spy.shownProperties`, so it
  is never saved in a project or its git repository. Needs the `include` parameter of
  `inspect.properties` (the `wintestkit` package from this version).
- Search only the direct children of an element with `panel.Element(...)`, `panel.Button(...)` and the other typed elements, or `panel.Elements(...)` for a group. On a declaration it is `within=panel, depth=1` and shows nested under `panel` in the Page Tree; on a bound element (`self.panel.Button(...)`) it looks the child up on the fly. Needs the `wintestkit` package from this version.
- Allow choosing a different application in the Test App settings while the current one is running. The tile used to be locked until the app was closed. The running application is not closed or touched: it stays open, only the target changes (and the extension restarts its server for the new configuration, which never closes the app).
- Generate Spy's suggested locator only when asked, with a **Generate suggested locator** button (its tooltip, and the progress text, warn that large applications can take 20 seconds or
  more) and a spinner while it runs. It no
  longer holds up the rest of the selected object's details (definitions, preview) on selection.
- Replace the "Last-test preview" in Spy's properties with a **Preview** section: a live capture of
  the selected object, switchable between the element alone (the default) and its window with the
  object outlined in red. Every image is fitted inside the same fixed-size frame. Saved
  definitions show their last-test images in the same section. Needs the new `inspect.preview`
  server method (the `wintestkit` package from this version). Click the image, or the button
  beside the toggle, to open it in VS Code’s built-in image viewer to zoom and pan; the file is
  private, temporary and deleted when its tab closes.
- Stop Spy's objects view from reloading by itself. It no longer reloads when the panel tab is
  shown again (the view now keeps its state while hidden), when a project file changes, or after
  an element has vanished. It reloads on the reload button, with the picker, and when nothing has
  loaded yet.
- Mark the selected application's windows in Spy's objects view with a blue tick, and call a window
  that has no title of its own by the application's name instead of "Window".
- Show elements whose provider returns an empty runtime id (such as TeamViewer's custom-drawn
  content) in Spy instead of reporting an incomplete enumeration. They are keyed by their place
  under the parent, so they can be expanded and inspected like any other node.
- Remove the gutter icons beside page elements, and the inline "✓ found" text on passing ones. Only
  elements that are not found, ambiguous or errored are marked inline, after the code on the
  element's line instead of before it; **Check: Found** stays in the CodeLens.
- Make **All properties** a plain, always-visible section instead of a collapsible one, and stop
  listing `HelpText`, `ItemStatus` and `ItemType` in it before the full list is loaded; it fills in
  when you click **Load all properties**. Properties you pin and properties that your configured
  aliases point at are still read on selection. (`wtk inspect` on the command line still prints
  the three.)
- Keep Spy's selection through a reload, a server restart or a VS Code reload: the tree is opened
  down to the object and it is selected again. It is found by the properties of each object on its
  route from the window, with its place among its siblings, rather than by node ids that change
  on restart. A look-alike is never selected in its place: if the object is gone, ambiguous or
  changed, a VS Code warning says so once and the selection is forgotten.
- Stop the server restarting by itself about once an hour. The extension restarted it on every
  change event for `pyproject.toml`, `wintestkit.yaml` or `wintestkit.local.yaml`, and something
  on the machine (an indexer, scanner or sync client) sends such events for files it merely
  touched. A file now restarts the server only when its content is different.
- Fix **Pick element** doing nothing on such elements: every hover and pick in TeamViewer failed with
  "element has no runtime id". A picked element is now keyed by its place below the nearest
  ancestor that has an id, matching the tree, and its ancestors are revealed as usual. Siblings are
  told apart by their properties because UI Automation cannot compare these elements reliably.
  Hovering skips that lookup, which can take a few hundred milliseconds in a deep tree.

## [0.1.1rc1] - 2026-10-22

First public prerelease. Install the extension's pre-release channel together with
`pip install --pre "wintestkit==0.1.1rc1"`.

- Restore reloaded optional tutorials paused and resumable; release tutorial UI state before
  saving completion, and ignore picker activity from hidden, cancelled, or superseded sessions.
- Coalesce Spy refresh requests, share root/status snapshots, cache fresh child descriptions,
  queue coverage work, and cache application icons by executable for the extension-host session.
  Surviving objects remain visible with a warning when enumeration is incomplete.
- Save paired last-successful test-time element images with the project: an element crop for
  Selected object and a separate red-outlined owning-window image retained for future use.
  Saved definitions can show their crop offline; image capture has privacy guards and an opt-out.
- Show bounded, expandable external UI Automation inspection values without reflecting opaque
  CLR objects. Remove verified dead helpers, duplicate dispatch paths, and obsolete historical
  documentation while retaining current usage guidance.

- Guide Spy users through eight concise, value-focused steps in visual order, with separate
  selection and Properties explanations, ending on the Testing tab icon. Keep Pick element and its three adjacent controls
  sharp during the toolbar step, and spotlight Highlight with the selection summary.
- Split the selected object inspector into selection details, page definitions and locator
  on the left, with independently scrolling Properties on the right. Narrow inspectors
  stack the sections, and the tutorial highlights the dedicated Properties section.
- Show all desktop applications in the Spy tutorial snapshot while selecting the hosting
  VS Code example. Blur the introduction background and remove Skip tutorial and Cancel
  setup from all Spy tutorial cards, retaining ordinary navigation and Close.
- Keep the first Spy tutorial step available while its snapshot loads; only wait when
  advancing from step two to three. Clear stale object-loading overlays and preserve
  navigation buttons across unchanged tutorial updates.

- Make the optional Spy tutorial read-only while preserving hover effects and scrolling.
  Select the hosting VS Code window's second direct child automatically and keep its
  snapshot fixed. The generated MainPage defines that pane as content, independent of
  workspace titles, for a real match in Defined in pages.
- Enforce the supported Python package range and RPC protocol before connecting. Incompatible
  packages offer direction-specific recovery actions without crash/retry loops; installation
  selects and verifies a compatible package. CI and releases validate the compatibility policy.
- When a test run has failures, the HTML report opens straight away in the main editor area, with the side bar left open. **Open Report**
  and **Open Last Report** use the same preview. Turn it off with `wintestkit.openReportOnFailure`.
- Classified UI Automation environment failures in Test Target offer **Check Environment** for
  the originating project, while ordinary launch errors retain **Show output**.
- Rename the navigation view to **Pages & Flows** and add an **Open Testing** toolbar action.
  Project initialization now offers to open Testing or the generated smoke test.
- Spy distinguishes a stopped app from a project without pages, preserving the page catalogue
  and explaining how to start live definition checks from **Test Target**.
- Align the element check command with the **Check exists** CodeLens and update stale UI guidance.
- Explorer Page Tree and Flows tabs match the Test Target tiles, with rounded borders,
  themed surfaces and orange icons; an accent border identifies the selected tab.
- "Current Setup" is now **Test Target**: tiles for the application (icon, name, process IDs), its
  launch mode, the project and a Launch / Restart / Close action, with the status next to the title.
  The application and mode tiles open quick picks (browse for an executable, attach to a running
  app, Attach or Launch for tests) that save to `wintestkit.local.yaml`, and the project tile
  switches projects. While the app starts it shows each stage (process started, app responding,
  main window shown) with the time against the startup timeout, and a failed launch keeps the
  reason on the section with a way to retry.
- **Launch for tests** mode owns the app's lifecycle: a copy that is already running is closed first,
  and the app WinTestKit started is closed when the tests finish. The Calculator example now uses
  the standard `app` fixture, so the mode in the Test Target view decides whether it attaches or
  starts Calculator.
- Spy file rows use the Python logo for `.py` files.
- Spy shows which element definitions in your pages already point at the selected object ("Defined
  in pages": page attribute, locator, file; click to open it) and marks those objects in the tree.
  Only definitions that resolve to exactly that object count. Markers can be turned off with
  `wintestkit.spy.markDefinedObjects`.
- Selecting an object in Spy no longer brings its window forward by default: the outline is drawn above
  every window anyway. A pin button next to Collapse all (setting `wintestkit.spy.bringWindowToFront`)
  turns it on; the window is then raised without taking keyboard focus from VS Code, and left alone
  when the element has no on-screen rectangle (the Highlight button is disabled with an explanation).
- Spy no longer lists the transient `PopupHost` windows that XAML apps create for tooltips and menus.
  Selecting a window explains that only its controls get locators, and shows its application icon.

- After a Highlight from VS Code (CodeLens, Explorer or Spy) the outline fades and focus returns to the
  window that had it, so the right VS Code window is selected again. Focus stays where it is if you
  switched windows meanwhile.

- Fix the Spy failing with "No window matches Window" and Current Setup showing "Status unavailable"
  for apps such as UWP Calculator that have no top-level window in their own process.

- Move the Spy scope toggle to the right of the toolbar and label it **Show Other Apps** /
  **Show Only Selected App**. The page CodeLens now reads **Check all elements in this class**.

- Add **Run flow** to the Flows tab and as a CodeLens above flows whose only required parameter is
  `app`. A new `flow.run` request calls the flow with the running application; discovery reports
  `runnable` for each flow.

- Remove the Run Test / Debug Test CodeLens and their commands; use the Testing view instead.

- Remove the Tests tab from the Explorer; tests are run and debugged from VS Code's Testing view.

- Return to the MIT license for all versions.

- Rename Pages to Page Tree and nest child pages under their parents, with separation
  between root trees. Shared children appear under each parent.

- Windows can now be checked like elements: the Explorer and CodeLens show a Check action for
  them, and Check all elements includes them.

- Highlight and Check show per-element progress, success, missing/ambiguous matches and errors
  inline in their CodeLens actions, with hover details and click-to-retry.

- Move application state and contextual launch, close, restart and refresh actions into the
  Current Setup application row; remove app lifecycle controls from Spy.

- Replace the separate Pages, Flows and Tests views with one **Explorer**. A **Pages | Flows |
  Tests** control remembers the selected tab. **Spy** stays below Explorer.

- Spy shows **Other apps** after **Collapse all** while the application is running. It is off
  by default and remembers the choice. **Pick element** and **Refresh objects** stay in the Spy
  toolbar; the Spy view title no longer repeats them.

- The configuration editor shows only **Application executable** under **Start the application**.
  Other settings are under the collapsed **Advanced options** section.

- Highlight brings the owning window to the foreground before drawing its outline. If Windows
  denies that, the outline is still drawn. This applies to the Highlight CodeLens, Spy selection
  and the Spy **Highlight** button, `wtk highlight`, and `Element.highlight()`.

## [0.1.1]

- Elements, typed controls, collections and windows accept `where={...}` constraints on scalar
  UI Automation properties, with exact values and compiled regular expressions.
- Shared and local configuration support `property_aliases` for existing property names.
  Spy and inspection expose matching properties; editor discovery and locator displays preserve them.
- Add a test-build WPF guide for exposing full .NET type names and update migration skills.
- Checks report every missing declaration as broken/moved, show relocation details when available,
  and share a bounded search budget across a run.
- Spy loads basic properties first, with a **Load all properties** button for the full list
  and supported patterns. Basic details appear before locator generation completes, and normal
  tree selection no longer collects the ancestor hierarchy.
- Breaking: page objects now use `Page`, the `page` fixture, and the `pages/` folder.
  Update imports, class names and project paths; the former screen API is removed.
- Discovery returns `pages` and `PageEntry`; checks use `page.check` with a `page` parameter.
  Update the Python backend and extension together. Spy insertion and editor commands use
  page terminology throughout.

## [0.1.0]

First release.

- Python UI Automation engine with strict locators, waits, actions and resolution diagnostics.
- `Screen`, `Window`, `Element` and `Elements` model, `expect` assertions and a pytest plugin with
  app lifecycle fixtures, failure screenshots and tree dumps.
- `wtk` CLI: `run`, `discover`, `highlight`, `check`, `inspect`, `spy`, `doctor`, `init`,
  `report`, `serve`.
- Self-contained HTML report and `results.json`; JUnit XML via `--junit`.
- VS Code: Highlight/Check CodeLens, Test Explorer with run and debug profiles, Elements view,
  Spy with **Add to screen…**, project initialization and report notifications.
