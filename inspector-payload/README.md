# WinTestKit inspector

This package lets [WinTestKit](https://pypi.org/project/wintestkit/) read WPF and WinForms applications from the
inside while they are tested, so that tests reach controls Windows UI Automation can't see. Install it with the main
package:

```powershell
python -m pip install --pre "wintestkit[inspector]"
```

## What it does to an application

- **It is loaded only where you use WinTestKit.** The first command, test or Spy session that connects to an
  application you chose loads it into that process, and it stays there until the application closes. It isn't a
  service, doesn't start with Windows, and doesn't change the application's files.
- **It reads, and it carries out the actions of your tests.** It returns the controls and their properties, and clicks,
  types and selects when a test asks for it. Reading a property runs the application's own code for it. Setting a
  property directly, or calling a method the application doesn't mark as pure, works only for the entries a project
  lists under `inspector.writes.allow`.
- **It talks to WinTestKit on the same machine only**, over a named pipe that only the same Windows user can open. It
  opens no network connection.
- **The files aren't code-signed.** Security software may ask about them or block them. `wtk doctor` shows their
  state, and [security and endpoint protection](https://github.com/MassimoNodin/wintestkit/blob/master/docs/guide/managed-inspection.md#security-and-endpoint-protection)
  lists what a security team needs to allow.

To do without it, leave the extra out and set `backend: uia` in the project; tests then use UI Automation only.

The source is in [`wpf-inspector`](https://github.com/MassimoNodin/wintestkit/tree/master/wpf-inspector). WinTestKit is
MIT licensed. The loader comes from [Snoop](https://github.com/snoopwpf/snoopwpf) under the Microsoft Public License;
its notices are in the package under `payload/notices`.

## Building this package

Run `scripts/build_inspector.ps1` from the repository root before building the wheel. `scripts/bump_version.py`
updates its version together with the main package.

The source distribution has the inspector's sources and build scripts under `rebuild/`, because Hatch can't package
sibling folders. To build from it, copy `rebuild/wpf-inspector` and `rebuild/scripts` into a checkout of the same
version and run the build script there; it also needs the Python sources and the build tools.
