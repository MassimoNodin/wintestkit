# Project settings

All settings on one page, with a clear line between what your team shares and what is only yours.

![The Project settings page: most values are the user's own, in blue. One follows Git, in red](../images/project-settings.png)

*Blue is yours, red comes from Git. The filled tab is the value in use.*

## Why use it

- **See where a value comes from.** Each setting shows your value and the team's, and which of them counts.
- **Try something without affecting others.** Use your own value on this machine, and go back to the team's with one click.
- **Paths stay out of Git.** Where the application is on your PC is saved in a file that Git ignores.
- **Plain words.** Each setting has a line that says what it does. You don't need to know the file format.
- **No surprises.** Nothing is written until you choose **Save**, and your comments in the files stay.

## How to change a setting

1. Choose the gear in the title of the WinTestKit sidebar.
2. Change the value. The page uses the side that is filled in.
3. Choose **Save**, or press **Ctrl+S**. **Discard** puts everything back.

## How to share a value with your team

1. Click the Git tab at the right edge of the setting. If the team has no value yet, it starts with yours.
2. Change it if needed, and save.
3. Commit `wintestkit.yaml`.

## How to use your own value instead of the team's

Click your tab, at the left edge of the setting. Your value now replaces the one from Git on this machine only. Click the
Git tab to follow the team again. WinTestKit remembers your value in case you want it back.

## The files behind it

| File | What is in it | In Git |
|---|---|---|
| `wintestkit.yaml` | What everyone shares, such as timeouts and when to take pictures | Yes |
| `wintestkit.local.yaml` | What is yours, such as the path of the application | No |

```yaml
launch: per-test
timeout: 10
screenshots: on-failure
replay: retain-on-failure
```

You can edit the files by hand. The page has links to both. A few settings can only be written there, such as
`app.elevated`: the last part of the page, **Only in YAML**, lists the ones your project uses, each with a link to its
line.

## Settings worth knowing

| Setting | Use it to |
|---|---|
| **How terminal and CI runs get the app** | Start a fresh copy for each test, or use the one that is running |
| **Input mode** | Use the real mouse, or act on controls without moving it |
| **When to take screenshots** | Keep pictures of failures, or of every step |
| **Slow motion** and **Flash elements during test runs** | Follow a test with your own eyes |
| **Inspector connections per process** | Let more than four windows and test runs look at one application |

## Good to know

- A path in `wintestkit.yaml` should start from the project folder. A full path only works on machines that have the file
  in the same place, and the page warns about it.
- Options on the command line and environment variables come before both files.

More: [configuration](../guide/running-tests.md#configuration), [the settings page](../guide/vscode.md#project-configuration).
