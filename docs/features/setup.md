# Set up a project

A checklist in the sidebar takes you from an empty folder to an application you can test. After that, the same place
shows what your tests run with.

<img src="../images/setup-checklist.png" width="390" alt="The WinTestKit sidebar with all seven steps of the setup done">

## Why use it

- **Nothing to look up.** Each step says what is needed and has the button that does it.
- **Your files are safe.** Setup adds a first page, a flow, a test and instructions for
  [coding agents](coding-agents.md), and never replaces a file you have.
- **Problems are found early.** WinTestKit checks the machine before your first test does.
- **It keeps watching.** If something breaks later, such as a removed package, the sidebar says so and offers the fix.

## How to set up in VS Code

1. Install the **WinTestKit** extension and choose **Switch to Pre-Release Version**.
2. Open the folder for your tests, open the WinTestKit sidebar and choose **Enable for this workspace**.
3. Follow the steps: Python, the WinTestKit package, the machine, the project, your application, and how tests get it.
   If the Python you chose is shared with other projects, setup offers to create a `.venv` for this one.
4. Choose **Launch**, or start the application yourself if tests use the running one. When the last row says **You're set up**, choose **Inspect the app** to open the [Spy](spy.md).

## How to set up in a terminal

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install --pre "wintestkit[inspector]" pytest
wtk init --app "C:/Program Files/Contoso/Orders.exe"
wtk doctor
```

`wtk doctor` checks Windows, Python, the desktop, the rights of your application and the project. It says how to
solve what it finds.

## How to use the sidebar afterwards

| Tile | What you can do |
|---|---|
| **Python** | Choose another Python, or install and update WinTestKit |
| **Your application** | Start, close or restart it, or choose another one. Its companion programs are listed below it |
| **Testing tab runs** | Choose **Use the running app** or **Start a fresh copy for each test** |

The arrow under the tiles folds them into two short rows.

The checkbox with the Windows shield on **Launch** and **Restart** starts your application as administrator, also for the
tests you run from the Testing tab. VS Code has to be administrator for that. While it isn't, you see a
grey shield instead: click it to restart VS Code as administrator.

If your application opens windows from a second program, add that program as a **companion process**. The Spy then shows
its windows with yours, and it is closed together with your application.

## How to get help with a problem

Run **WinTestKit: Save Diagnostics…** from the Command Palette. It collects versions, settings and logs in a folder, and
lets you read and change everything before it makes a zip. Nothing is sent anywhere.

## Good to know

- You need Windows 10 or 11, Python 3.12 or later, and an unlocked desktop while tests run.
- If the application runs as administrator, VS Code or the terminal has to run as administrator too. The Windows shield
  after a name, in the sidebar and in the Spy, marks such an application.
- The extension and the Python package belong together. If the versions don't fit, the sidebar offers the update.

More: [the walkthrough in the README](../../README.md#get-started), [guided setup](../guide/vscode.md#guided-setup),
[troubleshooting](../guide/troubleshooting.md).
