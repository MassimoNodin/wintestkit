# Keep a suite healthy

An application changes, and a suite grows. These tools find what no longer fits, before a test does.

## Why use them

- **Find out what a change will touch.** See every test that uses an element before you edit it.
- **Hear about a moved control, not just a missing one.** WinTestKit looks in the other windows and says where it went.
- **Remove what nobody needs.** Definitions that no code uses are listed for you.
- **Keep one name for one control.** Two definitions of the same control are found, so you can remove one.

None of these commands changes a file.

## How to find what broke after an update

1. Start the new version of the application and go to the page you want to check.
2. Check it:

```powershell
wtk check pages/orders.py
```

3. For an element that has moved to another window, the result says where it is and which line to move:

```text
No element matches Edit#Street in Window "Customer" (waited 5.0s)
  → found in another window: Window "Edit Customer" › Group #AddressBox "Address" › Edit #Street "Street"
  hint: move `address = AddressBox()` to EditCustomer (pages/customer.py)
```

In VS Code, a quick fix [moves the line for you](editor-checks.md#how-to-repair-an-element-that-moved). To check every
page in one go, use a [sweep](page-tree-and-flows.md#how-to-check-all-pages-in-one-go).

## How to change something many tests use

```powershell
wtk usages pages/orders.py::OrdersPage.save
```

It lists the tests, flows and pages that use the element, directly or through another function.

## How to tidy up

| To find | Run |
|---|---|
| Definitions that nothing uses | `wtk unused`, or **Find unused** in the Page Tree |
| Two definitions of the same control | `wtk duplicates` |
| Fragile locators, such as one that depends on a position | `wtk lint` |
| Controls on the screen that no page defines | `wtk coverage`, or [Page boxes](boxes.md) |

Add `wtk lint --strict` to your pipeline to stop new problems from getting in. It needs neither the application nor a desktop.

## Good to know

- **A test never uses a control from another window by itself.** WinTestKit tells you where the control went, and the
  test still fails. A test that repairs itself can click the wrong thing without anybody noticing.
- `wtk unused` is an estimate. Code that builds names while it runs can't be seen, so check before you delete.
- `wtk coverage` counts what is on the screen now, not the whole application.

More: [found in another window](../guide/troubleshooting.md#found-in-another-window),
[change impact and hygiene](../guide/coding-agents.md#change-impact-and-hygiene).
