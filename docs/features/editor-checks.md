# Checks in the editor

Try a locator against the running application, from the line where it is written.

![A page class with results above each element. The mouse is on save, and the hover shows its picture](../images/editor-hover.png)

*Each element says whether it was found, and how long ago. Hover over a name to see the control's picture.*

## Why use them

- **Know before you run.** Find out whether a locator works without starting a test.
- **See it, don't imagine it.** **Highlight** draws a frame around the control in the application.
- **Get the reason.** An element that isn't found is underlined, and the message lists the closest controls and how they
  differ.
- **Read code faster.** The picture of a control tells you more than `StatusCombo` does.
- **Repair a move in one step.** When a control has moved to another window, WinTestKit says where it is and offers to
  move the line to the right page.

## How to check a page

1. Start your application and open the window the page describes.
2. Open the page file. Above the class, choose **Check all elements in this class**.
3. Look for **Not found**. Hover over the result to read why.
4. Correct the locator and click the result to check that element again.

To check one element, choose **Check exists** above it. To see it, choose **Highlight element**.

## How to get the picture of a control

**Check exists** saves a picture of each control it finds. Hover over the element's name to see it. **Open full image**
shows it larger, and **Show in window** shows where in the window it is.

Pictures stay on your PC unless you choose to share them in the project's settings. You can also turn them off there.

## How to repair an element that moved

1. Check the element. If it is in another window, the result above it says so, such as **Found in EditCustomer**, and a
   message offers **Move It There**.
2. Choose **Move It There**. The line goes to the page of that window, with its imports. **Show in Spy** shows the
   element where it is now instead.
3. Look at both files, then save. **Ctrl+Z** undoes the move.

If the message has gone, put the cursor on the element, press **Ctrl+.** and choose the fix that starts with **Move**.
Moving is offered when exactly one of your pages describes the window the element moved to. WinTestKit then says how
many places still use the old name. It doesn't change them for you.

## Without VS Code

```powershell
wtk check pages/orders.py::OrdersPage
wtk highlight pages/orders.py::OrdersPage.save
```

## Good to know

- A result says what was true when you checked, not what is true now. That is why it shows its age.
- Something can be missing because it isn't on the screen at the moment, such as an item in a closed menu. Open it
  and check again before you change the locator.
- Pictures can show what was on the screen, including personal data. Password boxes are blacked out.
- To show fewer of these lines, or none, use **Editor > CodeLens** in [Project settings](project-settings.md).

More: [CodeLens](../guide/vscode.md#codelens), [found in another window](../guide/troubleshooting.md#found-in-another-window).
