from pathlib import Path

from inventory_support import write_project

from wintestkit.inventory import build_inventory
from wintestkit.inventory.lint import lint


def test_lint_duplicate_and_index(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element, Elements
class Home(Page):
    one = Element("AutomationId", "same")
    two = Element("AutomationId", "same")
    positional = Element("AutomationId", "p", index=1)
    # Order is intentional.
    explained = Element("AutomationId", "q", index=1)
    collection = Elements("AutomationId", "r", index=1)
"""
        },
    )
    findings = lint(build_inventory(tmp_path))
    assert {f["ruleId"] for f in findings} >= {"WTK101", "WTK103"}
    positional = [f for f in findings if f["ruleId"] == "WTK103"]
    assert len(positional) == 1


def test_help_and_strict(tmp_path: Path) -> None:
    from wintestkit.cli import main

    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class Home(Page):
    one = Element("AutomationId", "one", index=1)
"""
        },
    )
    for command in ("usages", "duplicates", "lint"):
        assert main([command, "--help"]) == 0
    assert main(["--root", str(tmp_path), "lint"]) == 0
    assert main(["--root", str(tmp_path), "lint", "--strict"]) == 1


def test_inline_and_intent(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class Home(Page):
    button = Element("AutomationId", "button", depth=1)
    def activate(self):
        self.button.click()
""",
            "test_home.py": """
from wintestkit import find_child
from pages import Home
def test_page(page: Home):
    page.button.click()
    find_child(page, "AutomationId", "button")
""",
        },
    )
    findings = lint(build_inventory(tmp_path))
    assert {f["ruleId"] for f in findings} >= {"WTK102", "WTK104"}


def test_no_findings_prints_a_line(tmp_path, capsys):
    from wintestkit.cli import main

    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class Home(Page):
    one = Element("AutomationId", "one")
"""
        },
    )
    assert main(["--root", str(tmp_path), "lint"]) == 0
    assert "No lint findings." in capsys.readouterr().out
