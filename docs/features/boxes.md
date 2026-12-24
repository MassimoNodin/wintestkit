# Page boxes and parent boxes

Draw boxes on the running application. **Page boxes** show which controls your pages define. **Parent boxes** show what
the selected control sits in. Both are buttons in the [Spy](spy.md), after the word **Show**.

## Page boxes

![The sample application with a red box around every control that its open pages define](../images/page-boxes.png)

*Every box is an element of the pages that are open. The **Cancel** button has no box: no page defines it yet.*

### Why use them

- **See what is missing.** A control without a box is one your pages don't define.
- **See what is wrong.** A box in the wrong place is a locator that finds something else.
- **No page to choose.** WinTestKit finds out which of your pages are open, and changes the boxes when you go to
  another page or open a dialog.
- **Get from the app to the code.** Move the mouse into a box to see its name, such as `OrdersPage.save`. **Ctrl**+click
  it to select it in the Spy.

### How to use them

1. Start your application and open the Spy.
2. Choose **Page boxes**. The line under the buttons says which pages are open and how many of their elements are on
   the screen. When you close a page or a dialog, its name leaves the line right away.
3. Use the application as usual. The boxes follow when you scroll, resize or open another page.
4. **Ctrl**+click a box to work on that element. VS Code comes to the front with it selected in the Spy, and
   the application doesn't get the click. **Defined in pages** then takes you to its line.
5. Save a page file after a change. The boxes show what it defines now.

![The Spy with Page boxes on: 15 of the 16 elements of OrdersPage are on screen](../images/page-boxes-toolbar.png)

If red is hard to see on your application, choose another color with the small color box in the button.

### While the boxes load

In a large window it can take a moment to find everything. You can see how far it is in two places:

- **In the Spy**, the line under the buttons and a thin bar above it count first your pages, to find the open one, and
  then its elements, such as "OrdersPage: 23 of 42 elements checked".
- **In your application**, a small label in the bottom right corner of the window you use shows the same bar. While you
  work in VS Code, it is in the application's uppermost window. It goes away when the boxes are there, and clicks go
  through it.

![The sample application while its boxes load: a label in the corner says Finding boxes 12 of 17](../images/page-boxes-loading.png)

*`OrdersPage` and `MainPage` have opened together here, so the count is for the 17 elements of both.*

Pages that stay open aren't counted again, and nothing is shown when it is quick. The label also stays away when a page
you go back to has all its boxes again at once, and in a window that is too small for it.

## Parent boxes

![The sample application with a colored, labeled box around the order progress control and each of its parents](../images/parent-boxes.png)

*The red box is the selected control. The others are its parents, up to the window.*

### Why use them

- **Understand the layout.** See where a panel starts and ends without reading the tree.
- **Choose a container.** Two identical buttons are easy to tell apart by the box they are in. Parent boxes show which
  container to use as `within=`.
- **Match the tree to the screen.** Each parent has the same color in the tree as in the application.

### How to use them

1. Select a control in the Spy, or pick one.
2. Choose **Parent boxes**.
3. Point at a colored row in the tree. Its box gets a thicker outline.
4. Select another object, and the boxes move to it.

![The Spy tree with a colored square after each object that has a box](../images/parent-boxes-spy.png)

Parents that are exactly the same size share one box, and its label lists them from the outside in.

## Good to know

- Only one kind is on at a time: turning on one turns the other off.
- Where page boxes lie inside each other, the smallest one under the mouse shows its name and takes the **Ctrl**+click.
- The boxes hide while you pick a control, while tests run, and while the Spy is hidden.
- An element has no page box when it isn't found, when its locator matches more than one control, or when it is scrolled
  out of view. [Check all](page-tree-and-flows.md) tells you which one it is.
- Parent boxes stay where they are when the application scrolls. Choose **Refresh objects** to update them.
- In a window with very many controls it can take up to about ten seconds before a page you open is noticed.
  **Refresh objects** looks at once.

More: [the Spy in the VS Code guide](../guide/vscode.md#spy).
