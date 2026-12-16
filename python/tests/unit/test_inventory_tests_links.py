from pathlib import Path

from inventory_support import write_project

from wintestkit.inventory import build_inventory


def test_typed_test_and_poisonous_import(tmp_path: Path) -> None:
    marker = tmp_path / "executed"
    write_project(
        tmp_path,
        {
            "pages.py": f"""
from pathlib import Path
Path({str(marker)!r}).write_text("executed")
from wintestkit import Page, Element
class Home(Page):
    button = Element("AutomationId", "button")
""",
            "test_page.py": """
from pages import Home as Alias

def test_button(page: Alias):
    page.button.click()
""",
        },
    )
    inv = build_inventory(tmp_path)
    refs = inv.references_to("pages.py::Home.button")
    assert any(r.from_id.endswith("test_button") and r.certainty == "definite" for r in refs)
    assert not marker.exists()
