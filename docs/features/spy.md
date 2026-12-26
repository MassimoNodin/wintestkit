# Spy

Look inside your running application, pick a control, and get a locator you can put in a page.

![The Spy in VS Code: the order progress control is selected in the object tree, and Properties shows its picture and its Stage](../images/vscode-spy.png)

*The Spy is the panel at the bottom. What you select there is shown in **WinTestKit Properties** on the right: here a
custom-drawn control, its live picture, and the value of its `Stage`.*

## Why use it

- **Point instead of guessing.** Hold **Ctrl** and click a control in the app. The Spy opens the tree down to it.
- **See what UI Automation misses.** WPF and WinForms windows show the application's own objects, so custom-drawn controls
  are there too. Other windows show what UI Automation knows about them.
- **Get a locator that was tried.** The Spy searches the window with the locator it suggests, and says whether it finds
  only this control.
- **Reuse what you have.** An object that your pages already define carries a small Python logo. Hover over it to see
  the name, such as `OrdersPage.progress`.
- **Read the real values.** Properties, fields and methods of the .NET object, its bindings, and a live picture.
- **Try an action before you write it.** Click, type into or drag the selected control from Properties, the way a test
  would.

## How to pick a control and add it to a page

1. Start your application and open **WinTestKit Spy** in the bottom panel of VS Code.
2. Choose **Pick element**.
3. Hold **Ctrl** and click the control in your application. Press **Esc** if you change your mind.
4. In **WinTestKit Properties**, open **Suggested locator** and choose **Generate suggested locator**.
5. Choose **Add to page…** and pick a page, or a new file. The pages of the control's window come first. The line is added with its imports, but not saved, so you
   can look at it first. **Copy locator** copies it instead.

<img src="../images/spy-suggested-locator.png" width="296" alt="The suggested locator in WinTestKit Properties, marked as a unique locator, with Copy locator and Add to another page">

## How to find a control by its name

1. Type a part of its name, text, AutomationId or type in the box above the tree. That filters the rows that are loaded.
2. Press **Enter** to search the whole app, all its windows included.
3. Choose a result. Each one says which named controls it is in. The tree opens down to it.

Only what the app has created so far can be found. If a screen hasn't been open yet, open it first.

## How to select a panel that shares a row

A panel or border without a name that only holds one thing shares its row, as in `Grid › Border › WPFObject("DockPanel", "")`.
Click `Grid` or `Border` in it to select that one. It then gets a row of its own.

## How to read a value for a check

1. Select the control and search its **Properties**, for example for `Stage`.
2. Click the name, then the value, to copy each of them.
3. Use them in a test:

```python
expect(page.progress).to_have_property("Stage", "Packing")
```

Rows you need often can be pinned: point at a row and click the pin to its left. **Show all properties** switches
between your pinned rows and everything.

## How to try an action on a control

1. Select the control and open **Methods** in **WinTestKit Properties**. It lists the actions a test can use on that
   kind of control, such as `click`, `type` or `select`.
2. Click the play button of an action. It happens in your application at once.
3. To aim a click, hold keys or enter a value, open the arrow to the left of the action first. An action that can't
   run without a value, such as `type…`, opens its options by itself.

The line under the action says what happened, or why nothing was sent, for example because the control is disabled.
**.NET methods**, above the list, shows the methods of the control's own .NET type instead.

## How to see where a control is already defined

Select the control and open **Defined in pages** in Properties. Click a row to open that line. To go the other way,
from a page to the app, use **Find in Spy** in the [Page Tree](page-tree-and-flows.md).

## What the buttons do

| Button | What it does |
|---|---|
| **Pick element** | Pick with **Ctrl**+click |
| **Refresh objects** | Read the tree again after the application changed |
| **Template parts** | Also show the parts a WPF control is built from |
| **Parent boxes**, **Page boxes** | Draw boxes on the application; see [boxes](boxes.md) |
| **Other apps** | List and pick from other applications as well, or only from yours |
| **Highlight** (in Properties) | Outline the selected control in the application |

## Without VS Code

```powershell
wtk spy
```

Hold **Ctrl** and click a control to print a declaration you can paste into a page. **Esc** ends it.

## Good to know

- Finding a locator that is unique can take 20 seconds or more in a large application, so it only starts when you ask.
- Reading properties runs your application's own code. The Spy asks before it does that.
- Actions are real: they move your mouse, and `close` closes the window. The Spy does not ask first.
- Several VS Code windows and test runs can look at the same application at once. The plug beside the process shows how
  many are connected, such as `1/4`.

More: [the Spy in the VS Code guide](../guide/vscode.md#spy), [managed inspection](../guide/managed-inspection.md).
