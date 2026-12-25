# Command line and CI

Everything that matters works without VS Code: in a terminal, in a script and on a build server.

## Why use it

- **The same tests everywhere.** `wtk run` runs what the Testing view runs, with the same report.
- **A bad machine fails fast.** The desktop is checked first, so you don't wait an hour to learn that it was locked.
- **Results your build server can read.** JUnit XML for the overview, the HTML report for the details, and exit codes that
  tell a failed test from a machine that wasn't ready.
- **Still pytest.** `pytest` works too, and you can pass its options after `--`.

## How to run tests in a terminal

```powershell
wtk run                               # every test
wtk run tests/test_orders.py          # one file
wtk run -k saving -x                  # by name, stop at the first failure
wtk run --lf                          # only what failed last time
wtk run --replay retain-on-failure    # keep a recording of failed tests
wtk report --open                     # open the report
```

## How to work on pages in a terminal

| To do this | Run |
|---|---|
| Create a project | `wtk init --app PATH` |
| Check the machine | `wtk doctor` |
| Pick a control | `wtk spy` |
| Check a page | `wtk check pages/orders.py` |
| Outline a control | `wtk highlight pages/orders.py::OrdersPage.save` |
| Print what is on the screen | `wtk inspect` |

## How to run tests on a build server

1. Use a Windows machine that signs in by itself and never locks. Tests need a real desktop.
2. Run the build agent as a program in that session, not as a Windows service.
3. Add three steps to the pipeline: check the machine, run the tests, and keep the report even when tests fail.

```yaml
steps:
  - uses: actions/checkout@v4
  - uses: astral-sh/setup-uv@v6
  - run: uv sync --locked
  - run: uv run wtk doctor --agent
  - run: uv run wtk run --junit junit.xml
  - if: always()
    uses: actions/upload-artifact@v4
    with:
      name: ui-test-report
      path: |
        wtk-report/
        junit.xml
```

The [CI guide](../guide/ci.md) has the same for Azure DevOps and Jenkins, and explains how to prepare the machine.

| `wtk run` ends with | Meaning |
|---|---|
| 0 | All tests passed |
| 1 | Tests failed, or a test file can't be loaded |
| 2 | The command or the project settings are wrong |
| 3 | The machine wasn't ready |
| 4 | The run was interrupted, or WinTestKit itself failed |
| 5 | No tests were found |

## Good to know

- Closing a Remote Desktop window locks the machine, and tests then fail. The CI guide has the command that prevents it.
- Reports contain pictures of the application. Decide who may see them.

More: [running tests](../guide/running-tests.md), [command line](../guide/command-line.md), [CI](../guide/ci.md).
