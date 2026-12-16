from pathlib import Path

from inventory_support import write_project

from wintestkit.inventory import build_inventory
from wintestkit.inventory.usages import find_usages, resolve_target


def test_mounts_and_partial_import(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class Box(Page):
    root = Element("AutomationId", "left")
    child = Element("AutomationId", "child")
class Home(Page):
    left = Box()
    right = Box(root=Element("AutomationId", "right"))
""",
            "test_use.py": """
from pages import Home, missing

def test_it(page: Home):
    page.left.child.click()
""",
        },
    )
    inv = build_inventory(tmp_path)
    report = find_usages(inv, resolve_target(inv, "pages.py::Home.left.child"))
    assert {row["path"] for row in report.mounts} == {"left.child", "right.child"}
    assert not report.complete
    assert any(x.endpoint.endswith("test_it") for x in report.uses)
    root = find_usages(inv, resolve_target(inv, "pages.py::Home.right.root"))
    assert [row["path"] for row in root.mounts] == ["right.root"]


def test_transitive_chain_cycle_and_limit(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class Home(Page):
    button = Element("AutomationId", "button")
    def click(self):
        self.button.click()
        self.loop()
    def loop(self):
        self.click()
""",
            "flows/__init__.py": "",
            "flows/action.py": """
from pages import Home
def go(page: Home):
    page.click()
""",
            "test_action.py": """
from flows.action import go
from pages import Home
def test_go(page: Home):
    go(page)
""",
        },
    )
    inv = build_inventory(tmp_path)
    target = resolve_target(inv, "pages.py::Home.button")
    report = find_usages(inv, target)
    assert any(use.endpoint.endswith("test_go") and len(use.chain) >= 3 for use in report.uses)
    assert report.cycles > 0
    limited = find_usages(inv, target, limit=1)
    assert not limited.complete and len(limited.uses) <= 1


def test_unknown_dynamic_receiver_is_partial(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class Home(Page):
    button = Element("AutomationId", "button")
""",
            "test_dynamic.py": """
def test_dynamic(page, name):
    getattr(page, name).click()
""",
        },
    )
    inv = build_inventory(tmp_path)
    report = find_usages(inv, resolve_target(inv, "pages.py::Home.button"))
    assert not report.complete
    assert any(u.kind == "dynamic-access" for u in report.unknowns)


def test_dynamic_mount_is_unresolved(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
ROOT = Element("AutomationId", "other")
class Box(Page):
    root = Element("AutomationId", "default")
    child = Element("AutomationId", "child")
class Home(Page):
    box = Box(root=ROOT)
"""
        },
    )
    inv = build_inventory(tmp_path)
    binding = next(b for b in inv.bindings if b.target.endswith("Home.box.child"))
    assert binding.dynamic
    assert binding.scopes[0].locator != {"automationId": "default"}
    report = find_usages(inv, resolve_target(inv, "pages.py::Home.box.child"))
    assert not report.complete
    assert next(m for m in report.mounts if m["path"] == "box.child")["evidence"] == "unresolved"


def test_unpacked_mount_arguments_do_not_inherit_default_root(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
OPTIONS = {}
class Box(Page):
    root = Element("AutomationId", "default")
    child = Element("AutomationId", "child")
class Home(Page):
    box = Box(**OPTIONS)
"""
        },
    )
    inv = build_inventory(tmp_path)
    binding = next(b for b in inv.bindings if b.target.endswith("Home.box.child"))
    assert binding.dynamic
    assert binding.scopes[0].locator == {}
