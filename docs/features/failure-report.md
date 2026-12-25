# Failure report

Every run writes a report. When a test fails, it says what broke, on which line, and what was there instead.

![The report of a failed test: the failing step, the line of the test, what was looked for and the closest button](../images/report-failure.png)

*This test looks for a **Discard** button that the application doesn't have.*

## Why use it

- **The answer comes first.** What went wrong, the line of your test, and a picture of that moment are at the top.
- **You often don't need to run it again.** The report keeps the picture, the closest matches and the full tree of
  controls as they were.
- **Every step is there.** You can see how far the test got and how long each step took.
- **Easy to pass on.** It opens in any browser, without a server.

## How to read a failure

1. Open the report. In VS Code it opens by itself after a failure. In a terminal, run `wtk report --open`.
2. The overview lists the failures first. Choose one.
3. Read the **Summary**. **Open** beside **Where** takes you to the line of your test. When a control's name or ID is
   almost the one your locator asks for, **Closest** asks whether you meant that one.
4. If an element wasn't found, open **Candidates**. It compares what your locator wants with the controls that were there.

![Candidates: the closest button is Save order, and its name is not the Discard that the locator wants](../images/report-candidates.png)

5. If none of them is right, open **UI Tree** to see everything that was in the window. It marks where the test searched.

![UI Tree: the WPF objects of the window when the test failed, with the searched part and the candidates marked](../images/report-wpf-tree.png)

6. If you need to know how the application got there, open **Replay**. See [test replay](test-replay.md).

## How to look at a whole run

<img src="../images/run-overview.png" width="629" alt="The run overview: two failures with their reasons, and all eight tests with their times">

The overview lists every test with its time and every failure with its reason. **Copy rerun command** on a test gives you
the command to run it again.

If the run isn't complete, the top of the overview says why: a test file that couldn't be loaded, with the reason and
a link to the line, or after how many tests the run was stopped.

If you let failed tests run again, with `pytest-rerunfailures`, a test that passed on a later attempt is under
**Passed after a rerun**. Open it to compare its attempts: each has its own steps, pictures and output.

## How to share a report

- From VS Code: choose **Export HTML** at the top of the report.
- From a terminal or build server: the report is `wtk-report/index.html`.

Send the `artifacts` folder along with it. It has the pictures and recordings.

## Good to know

- **Pictures show what was on the screen**, including personal data. Look through a report before you share it.
- Pictures are taken when a test fails. To have one for every step, set **When to take screenshots** in
  [Project settings](project-settings.md).
- `wtk run --no-report` keeps nothing at all.
- To compare two runs, use `wtk compare` with their `results.json` files.

More: [report](../guide/running-tests.md#report), [reading diagnostics](../guide/locators-for-wpf.md#reading-diagnostics).
