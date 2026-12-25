# Test replay

Watch a test again after it ran, with each click and key press marked where it happened.

![A replay paused just before a step types 14 into the quantity box. The box is outlined](../images/test-replay.png)

*The outline shows which control the step is about to use. The bar below has one part for each step.*

## Why use it

- **See what happened, not what should have.** A dialog that opened too early, or a list that was still empty, is easy to
  spot.
- **Find failures that don't come back.** A test that fails once a week on the build server leaves a recording.
- **Every action is marked.** You see the control as it was just before the action, and the result just after.
- **Your screen is yours again.** You don't have to watch a run to know what it did.

## How to record

- **In VS Code**, tests that you start from the Testing view are recorded already.
- **In a terminal or on a build server**, ask for it:

```powershell
wtk run --replay on                   # keep every recording
wtk run --replay retain-on-failure    # keep only those of failed tests
```

To always do this, set it for the project:

```yaml
replay: retain-on-failure
```

## How to watch

1. Open the test in the [report](failure-report.md) and choose **Replay**.
2. Choose a step on the left to start there, then **Play**. **Space** also starts and stops it.
3. Use the arrows beside **Interactions** to go from action to action.

| Choice | What it does |
|---|---|
| **Real time** | Plays at the pace of the test, with its waits |
| **Even steps** | Gives each step the same time, so a long wait doesn't take over |
| **Slow at actions** | Pauses a moment at each action |
| **0.5×** to **4×** | Plays slower or faster |

## Good to know

- It records your application's window and what belongs to it, such as menus and dialogs. Other programs in front of it
  are not in the picture. Use `--replay-scope desktop` when you do need the whole screen.
- **Passwords that are visible on the screen are visible in the recording.** Look before you share.
- Recording makes each action a little slower, usually by 10 to 30 milliseconds.
- A recording problem never fails a test. The report says when a recording is missing.
- Of a very long test, a window recording keeps the end, because that is where a test fails. The report says that the
  beginning is missing and which setting to raise.

More: [test replay in the guide](../guide/running-tests.md#test-replay).
