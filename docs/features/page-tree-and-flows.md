# Page Tree and flows

The WinTestKit sidebar lists every page and flow of your project, and knows which of them fit what the application shows
right now.

<img src="../images/page-tree.png" width="390" alt="The Page Tree: two pages are open now, and one of the 17 elements of OrdersPage was not found">

## Why use it

- **Find things.** Search all pages, elements and flows by name, and click one to open its line.
- **Know where you are.** **Check pages** marks each page **Open now** or **Not open**.
- **Check a whole page.** **Check all** looks for every element and says how many are missing.
- **Skip the clicking.** Run a flow to bring the application to the page you want to work on.

## How to see which pages are open

1. Start your application.
2. Choose **Check pages** at the top of the Page Tree.
3. Choose **Open** to list only the open pages.
4. After you go to another page in the application, choose the refresh button beside it to look again.

## How to check a page

1. Point at the page and choose **Check all**. A tick means found, a red cross means not found.
2. Point at an element for more: **Highlight** outlines it in the application, **Check** looks again, and **Find in Spy**
   selects it in the [Spy](spy.md).
3. Open **Preview** at the bottom to see the picture that was saved when it was found.

## How to run a flow

A flow is a Python function in `flows/` that takes the application somewhere, or does something you often need:

```python
def open_customers(app: App) -> CustomersPage:
    """Show the list of customers."""
    page = CustomersPage(app)
    page.navigation.customers.select()
    return page
```

Tests call it like any other function. You can run it yourself as well:

1. Open **Flows** in the sidebar. **Ready** means the page it starts on is open.
2. Point at the flow and choose **Run**, or choose **Run flow** above the function in the editor.
3. If it asks for values, such as a quantity, type them in.

![The Flows list beside the code of the flows, with Run flow above each function](../images/flows.png)

If the flow stops, the line where it stopped is marked, and the message says which element wasn't found.

## How to check all pages in one go

1. For each page, choose **Check after flow…** and pick the flow that opens it. WinTestKit remembers it.
2. Under **Testing tab runs**, choose **Start a fresh copy for each test**.
3. Run **Sweep project using remembered reach flows** from the Command Palette.

It runs the flows one after the other, checks each page, and writes the result to `wtk-report/project-sweep.md`.

## Good to know

- WinTestKit reads your pages without running them, so the list is there before the application starts.
- A page counts as open when its window is there and its `root`, or else its first element, is found.
- A flow uses the application for real. Run it where its changes do no harm.

More: [the sidebar in the VS Code guide](../guide/vscode.md#explorer).
