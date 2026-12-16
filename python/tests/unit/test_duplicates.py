from pathlib import Path

from inventory_support import write_project

from wintestkit.inventory import build_inventory
from wintestkit.inventory.duplicates import duplicates


def test_duplicates_scope_and_dynamic(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element, Window
class Base(Page):
    one = Element("AutomationId", "same")
    two = Element(["AutomationId"], ["same"])
    dynamic = Element("AutomationId", get_id())
class Derived(Base):
    pass
class Other(Page):
    window = Window("Name", "other")
    three = Element("AutomationId", "same")
"""
        },
    )
    groups, exclusions, complete = duplicates(build_inventory(tmp_path))
    assert groups
    assert all(len({d["definition"]["id"] for d in g["declarations"]}) > 1 for g in groups)
    assert not any("Other.three" in str(g) for g in groups)
    assert any("dynamic" in e["target"] for e in exclusions)
    assert not complete


def test_distinct_roots_do_not_collide(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
class A(Page):
    root = Element("AutomationId", "a")
    first = Element("AutomationId", "same")
class B(Page):
    root = Element("AutomationId", "b")
    second = Element("AutomationId", "same")
class Home(Page):
    a = A()
    b = B()
"""
        },
    )
    groups, _, _ = duplicates(build_inventory(tmp_path))
    assert not groups


def test_windows_and_regex_flags(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
import re
from wintestkit import Page, Element, Window
class Home(Page):
    first_window = Window("Name", "first")
    second_window = Window("Name", "second")
    a = Element("Name", re.compile("hello", re.I), window=first_window)
    b = Element(["Name"], [re.compile("hello", re.IGNORECASE)], window=first_window)
    c = Element("Name", re.compile("hello", re.I), window=second_window)
    d = Element("Name", re.compile("hello"), window=first_window)
"""
        },
    )
    groups, _, _ = duplicates(build_inventory(tmp_path))
    assert len(groups) == 1
    ids = {d["definition"]["id"] for d in groups[0]["declarations"]}
    assert ids == {"pages.py::Home.a", "pages.py::Home.b"}
