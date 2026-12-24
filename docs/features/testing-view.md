# Testing view and debugging

Run your tests in the Testing view of VS Code, see the results beside the code, and stop inside a test to look around.

![The Testing view after a run: six tests passed and two failed, with the reason beside the line that failed](../images/testing-view.png)

## Why use it

- **Run what you need.** One test, one file, or only the tests that failed last time.
- **See it happen.** Results appear while the tests run, each with its time.
- **Read the reason in place.** The message is shown beside the line that failed.
- **Go straight to the report.** After a failure the [report](failure-report.md) opens by itself, and every run in the
  list keeps its own.
- **It is plain pytest.** Fixtures, markers and parameters work as you know them.

## How to run tests

1. Choose the beaker in the title of the WinTestKit sidebar, or open **Testing**.
2. Under **Testing tab runs** in the sidebar, choose how tests get the application:
   - **Use the running app**: quick, and good while you write a test.
   - **Start a fresh copy for each test**: every test starts clean.
3. Choose the play button beside a test, a file, or at the top for all of them.

You can also use the mark beside the test in the editor.

## How to debug a test

1. Click to the left of a line number to set a breakpoint, in a test, a page or a flow.
2. Point at the test and choose **Debug Test**.
3. When it stops, look at the variables and the application, then step on.

While you debug, WinTestKit waits up to an hour for controls, so a test doesn't fail because you were reading.

## How to look at an earlier run

Choose **WinTestKit: Open Report from a Previous Run…** from the Command Palette, or point at the test in the list and
choose **Open in Report**. The last 20 reports are kept. You can change that in [Project settings](project-settings.md).

## Good to know

- Don't use the mouse or keyboard while tests run. To see what a test does, look at its [replay](test-replay.md)
  afterwards.
- If each test is listed twice, the Python extension finds them too. WinTestKit offers to turn that off.
- Debug runs don't write a report.
- The choice under **Testing tab runs** is only for this view. A terminal or build server uses the project's `launch`
  setting.

More: [Test Explorer](../guide/vscode.md#test-explorer), [launch modes](../guide/running-tests.md#launch-modes).
