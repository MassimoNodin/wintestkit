# Web pages in your app

Test the web pages that your application shows in a WebView2 control, in the same test as the windows around them.

```python
def test_sign_in(app):
    page = app.web_page("https://app.example/*")
    page.find_element("#userName").set_text("alice")
    page.find_element("#password").set_text("a-test-password")
    page.find_element("button[type=submit]").click()

    expect(OrdersPage(app).title).to_have_text("Order 1042")
```

## Why use it

- **One test for the whole path.** Sign in on a web page and carry on in a WPF window, without a second tool.
- **Selectors you know.** CSS, and also Playwright's `text=` and `role=`.
- **Nothing to download.** It connects to the WebView2 that is already running in your application.
- **Same behavior.** It waits for elements, insists on one match, and adds its steps to the report.

## How to set it up

1. Install the `web` extra:

```powershell
pip install --pre "wintestkit[inspector,web]"
```

2. Choose a port for the tests in `wintestkit.yaml`:

```yaml
app:
  webview_debug_port: 9223
```

3. Let WinTestKit start the application. It opens the port for that copy.

If your application opens a port itself, leave the setting out and write `app.web_page("*", port=9223)`.

## How to work with a page

| To do this | Write |
|---|---|
| Get a page by its address | `app.web_page("https://app.example/*")` |
| Fill in a field | `page.find_element("#name").set_text("Contoso")` |
| Click | `page.find_element("button.save").click()` |
| Read text | `page.find_element("#status").text` |
| Look at all rows | `page.find_elements("li.row")` |
| Look inside a web component | `page.find_element("#form").shadow_root().find_element("button")` |
| Use everything Playwright has | `page.playwright_page` |

## Good to know

- **While the port is open, any program on that machine can read and control the page**, also when you are signed in. Use
  it on test machines only, never in the version you ship.
- Text typed into a password field is left out of the report. Use `secret=True` for other fields.

More: [WebView2 content](../guide/webview2-content.md).
