# Move an existing suite

Coming from a record-and-replay tool? You can bring your object names, labels and way of checking along, and move one
test at a time.

## Why move

- **Tests become plain Python.** You can review, compare and merge them, and use any library.
- **Names survive.** A NameMapping file becomes page classes that keep your aliases.
- **The old way of finding things still works.** `WPFObject(...)` chains, `FindChild` and key strings such as
  `^a[Del]` have a direct match, so you can port a test first and improve it later.
- **Clear errors.** An element that matches two controls is reported, instead of using the first one.

## How to start

1. [Set up a project](setup.md) for the same application.
2. Turn the NameMapping file into pages:

```powershell
wtk import-namemapping NameMapping.xml pages/imported.py --managed-class-names
```

3. Look for `# TODO` in the new file. These are the parts you have to decide on.
4. Open the application, and check the pages one window at a time with `wtk check pages/imported.py`.
5. Move one short test, run it, and carry on from there.

## What becomes what

| You have | You write |
|---|---|
| Name mapping and aliases | [Page classes](page-classes.md) |
| `WPFObject("Button", "Save", 1)` | The same call, on the app, a window or an element |
| `FindChild(...)` | `find_child(...)` from `wintestkit.finders`, or an element in a page |
| Key strings, such as `^a[Del]Hello[Enter]` | `keyboard.keys("^a[Del]Hello[Enter]")` |
| Property checkpoints | `expect(...).to_have_property(...)` |
| `Delay(1000)` | Usually nothing: actions and `expect` wait |
| A loop over a table | `@pytest.mark.parametrize` |
| Errors that don't stop the test | `soft.continue_on_error()` or `log.error(...)` |

A chain that you copied works as it is:

```python
from wintestkit.finders import from_label


def test_save(app):
    window = 'WPFObject("HwndSource: Window", "Contoso Orders").WPFObject("Window", "Contoso Orders")'
    save = from_label(app, window + '.WPFObject("Toolbar").WPFObject("SaveButton")')
    save.click()
```

The [Spy](spy.md) shows these labels too. **Copy label chain** in the menu of Properties gives you the chain of the
selected object.

## Good to know

- There is no recorder and no image recognition. Use the Spy to find controls, and write the tests.
- Expect some mappings to match more than one control. Add `within=` to say which one you mean.
- The importer creates pages, not tests, and leaves an existing file alone unless you add `--force`.
- `WPFObject` chains depend on the layout of a window. For a control you use often, an element in a page lasts longer.

More: [migrating an existing suite](../guide/migrating-existing-suites.md), with every operation and its match.
