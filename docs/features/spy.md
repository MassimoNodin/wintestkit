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

## How to pick a control and add it to a page

1. Start your application and open **WinTestKit Spy** in the bottom panel of VS Code.
2. Choose **Pick element**.
3. Hold **Ctrl** and click the control in your application. Press **Esc** if you change your mind.
4. In **WinTestKit Properties**, open **Suggested locator** and choose **Generate suggested locator**.
5. Choose **Add to page…** and pick a page, or a new file. The line is added with its imports, but not saved, so you
   can look at it first. **Copy locator** copies it instead.

<img src="../images/spy-suggested-locator.png" width="296" alt="The suggested locator in WinTestKit Properties, marked as a unique locator, with Copy locator and Add to another page">

## How to read a value for a check

1. Select the control and search its **Properties**, for example for `Stage`.
2. Click the name, then the value, to copy each of them.
3. Use them in a test:

```python
expect(page.progress).to_have_property("Stage", "Packing")
```

Rows you need often can be pinned: point at a row and click the pin to its left. **Show all properties** switches
between your pinned rows and everything.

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
- Several VS Code windows and test runs can look at the same application at once. The plug beside the process shows how
  many are connected, such as `1/4`.

More: [the Spy in the VS Code guide](../guide/vscode.md#spy), [managed inspection](../guide/managed-inspection.md).
