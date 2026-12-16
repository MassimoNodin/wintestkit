"""Intents, flows, references and the cache of the static inventory."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from inventory_support import write, write_project

from wintestkit.inventory import InventoryCache, build_inventory

SHOP = {
    "pages/__init__.py": "",
    "pages/home.py": '''
    from wintestkit import Element, Page, Text, Window

    class Cart(Page):
        root = Element("AutomationId", "cart")
        total = Text("AutomationId", "total")

        def add_item(self, name: str, quantity: int = 1, /, *rest: str, note: str | None = None, **extra: int) -> None:
            """Put an item in the cart.

            A second paragraph that is not part of the summary.
            """

        async def refresh(self):
            self.total.text

        def checkout(self) -> None:
            self.add_item("x")
            self._private()

        def _private(self) -> None:
            self.total.text

        @property
        def computed(self) -> str:
            return "x"

        @staticmethod
        def make(first, second=2) -> int:
            return 0

    class Home(Page):
        window = Window("Name", "Shop")
        cart = Cart()
        title = Text("AutomationId", "title")

        def open_cart(self) -> None:
            self.cart.add_item("y")
            self.title.click()

        def through_alias(self) -> None:
            basket = self.cart
            basket.total.text

        def reassigned(self) -> None:
            thing = self.cart
            thing = self.title
            thing.click()

    class Special(Home):
        title = Text("AutomationId", "special-title")

        def open_cart(self) -> None:
            """Open the cart on the special page."""
    ''',
    "flows/__init__.py": "",
    "flows/buy.py": '''
    from pages.home import Cart, Home, Special

    def buy(app, name: str = "pen"):
        """Buy one item."""
        page = Home(app)
        page.open_cart()
        page.cart.add_item(name)
        page.title.click()

    def typed(page: Home) -> None:
        page.cart.checkout()

    def maybe(app):
        page = Home(app)
        page = Special(app)
        page.open_cart()

    def direct(app):
        Cart.add_item(None, "z")
        Home(app).cart.total.text
    ''',
}


def test_intents_describe_signatures_and_where_they_come_from(tmp_path: Path) -> None:
    write_project(tmp_path, SHOP)
    inventory = build_inventory(tmp_path)
    assert inventory.complete
    add = inventory.intents["pages/home.py::Cart.add_item"]
    assert [(p.name, p.kind, p.annotation, p.default, p.required) for p in add.parameters] == [
        ("name", "positional-only", "str", None, True),
        ("quantity", "positional-only", "int", "1", False),
        ("rest", "var-positional", "str", None, False),
        ("note", "keyword-only", "str | None", "None", False),
        ("extra", "var-keyword", "int", None, False),
    ]
    assert add.returns == "None" and add.summary == "Put an item in the cart."
    assert add.source.file == "pages/home.py"
    assert add.source.range.start.line < add.source.name_range.start.line + 1  # type: ignore[union-attr]
    assert add.is_async is False and inventory.intents["pages/home.py::Cart.refresh"].is_async
    make = inventory.intents["pages/home.py::Cart.make"]
    assert [p.name for p in make.parameters] == ["first", "second"]  # no self for a static method
    assert make.decorators == ("staticmethod",)
    assert "pages/home.py::Cart.computed" not in inventory.intents
    assert "pages/home.py::Cart._private" not in inventory.intents

    special = {b.path: b for b in inventory.intent_bindings_for("pages/home.py::Special")}
    assert special["open_cart"].origin == "overridden"
    assert special["open_cart"].intent_id == "pages/home.py::Special.open_cart"
    assert inventory.intents["pages/home.py::Special.open_cart"].overrides == (
        "pages/home.py::Home.open_cart"
    )
    assert special["through_alias"].origin == "inherited"
    assert special["cart.add_item"].origin == "mounted"
    assert special["cart.add_item"].target == "pages/home.py::Special.cart.add_item"
    assert "cart._private" not in special
    home = {b.path: b.origin for b in inventory.intent_bindings_for("pages/home.py::Home")}
    assert home["open_cart"] == "declared"
    paths = [b.page_id for b in inventory.intent_bindings_of("pages/home.py::Cart.add_item")]
    assert paths == ["pages/home.py::Home", "pages/home.py::Special"]
    # The component on its own can be described too.
    assert {b.path for b in inventory.intent_bindings_for("pages/home.py::Cart")} >= {
        "add_item",
        "checkout",
    }


def test_flows_are_indexed_with_their_signatures(tmp_path: Path) -> None:
    write_project(tmp_path, SHOP)
    inventory = build_inventory(tmp_path)
    flows = {flow.name: flow for flow in inventory.flows}
    assert set(flows) == {"buy", "typed", "maybe", "direct"}
    buy = flows["buy"]
    assert buy.id == "flows/buy.py::buy" and buy.summary == "Buy one item."
    assert buy.start_page == "pages/home.py::Home" and buy.runnable
    assert [(p.name, p.default) for p in buy.parameters] == [("app", None), ("name", "'pen'")]
    assert flows["typed"].runnable is False  # needs a page, not just the app


def test_references_link_members_and_say_how_sure_they_are(tmp_path: Path) -> None:
    write_project(tmp_path, SHOP)
    inventory = build_inventory(tmp_path)

    def uses(target: str, origin: str | None = None) -> dict[tuple[str, str], str]:
        return {
            (ref.from_id.split("::")[1], ref.expression): ref.certainty
            for ref in inventory.references_to(f"pages/home.py::{target}")
            if origin is None or ref.from_id.endswith(origin)
        }

    # self.add_item(...) inside Cart links to the intent; the mounted call links through the mount.
    assert uses("Cart.add_item")[("Cart.checkout", "self.add_item")] == "definite"
    assert uses("Cart.add_item")[("Home.open_cart", "self.cart.add_item")] == "definite"
    # A subclass rebinds ``title``, so ``self.title`` in Home may be another definition.
    assert uses("Home.title")[("Home.open_cart", "self.title")] == "uncertain"
    assert uses("Special.title") == {}
    # Aliasing a mount through a local is followed.
    assert uses("Cart.total")[("Home.through_alias", "basket.total")] == "definite"
    # A local assigned twice is never certain.
    assert uses("Home.title")[("Home.reassigned", "self.title")] == "uncertain"
    assert uses("Cart.total")[("Cart.refresh", "self.total")] == "definite"
    # Flows: a constructed page is exactly that class; an annotated parameter may be a subclass.
    assert uses("Home.open_cart")[("buy", "page.open_cart")] == "definite"
    assert uses("Cart.add_item")[("buy", "page.cart.add_item")] == "definite"
    assert uses("Cart.checkout")[("typed", "page.cart.checkout")] == "definite"
    # A name assigned twice takes the last class, and the link is marked uncertain.
    assert uses("Special.open_cart")[("maybe", "page.open_cart")] == "uncertain"
    assert uses("Cart.add_item")[("direct", "Cart.add_item")] == "definite"
    assert uses("Cart.total")[("direct", "Home(app).cart.total")] == "definite"
    reference = next(
        ref
        for ref in inventory.references_to("pages/home.py::Cart.add_item")
        if ref.from_id.endswith("Home.open_cart")
    )
    assert reference.path == "cart.add_item"
    assert reference.source.file == "pages/home.py"
    assert reference.source.range.start.line == reference.source.range.end.line
    assert inventory.references_from("flows/buy.py::buy")


def test_calculator_flow_references_reach_the_navigation_intents() -> None:
    root = Path(__file__).resolve().parents[3] / "examples" / "calculator-tests"
    inventory = build_inventory(root)
    target = "pages/components/navigation.py::NavigationPane.open_standard"
    callers = {ref.from_id for ref in inventory.references_to(target)}
    assert callers == {"flows/navigation.py::<module>"}
    plus = "pages/components/operators.py::StandardOperators.plus"
    assert {ref.from_id for ref in inventory.references_to(plus)} == {
        "pages/calculator.py::CalculatorModePage.add",
        "tests/test_navigation.py::test_tour_returns_to_standard",
    }


def test_the_whole_inventory_is_json_data(tmp_path: Path) -> None:
    write_project(tmp_path, SHOP)
    data = build_inventory(tmp_path).to_dict()
    text = json.dumps(data)
    assert "pageId" in text and "definitionId" in text and "intentId" in text
    assert data["complete"] is True and data["revision"]
    assert str(tmp_path) not in text and "\\\\" not in text  # project-relative posix paths only


def test_a_condition_around_members_makes_the_inventory_incomplete(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            import sys
            from wintestkit import Button, Page

            class Maybe(Page):
                ok = Button("AutomationId", "ok")
                if sys.platform == "win32":
                    extra = Button("AutomationId", "extra")
            """
        },
    )
    inventory = build_inventory(tmp_path)
    assert not inventory.complete
    assert [b.path for b in inventory.bindings] == ["ok"]
    assert any(d.code == "conditional-member" for d in inventory.diagnostics)


# -- the cache ------------------------------------------------------------------------------------


def test_the_cache_rebuilds_only_when_a_source_or_config_file_changed(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        "pages.py",
        """
        from wintestkit import Button, Page

        class Home(Page):
            ok = Button("AutomationId", "ok")
        """,
    )
    write(tmp_path, "pyproject.toml", "")
    cache = InventoryCache(tmp_path)
    first = cache.get()
    assert cache.get() is first and cache.builds == 1

    # Same size, new modification time: still a change.
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    second = cache.get()
    assert second is not first and cache.builds == 2
    assert cache.get() is second

    path.write_text(path.read_text(encoding="utf-8") + "    other = Button('Name', 'x')\n", "utf-8")
    third = cache.get()
    assert [b.path for b in third.bindings] == ["ok", "other"] and cache.builds == 3

    write(tmp_path, "more.py", "from wintestkit import Page\nclass More(Page): pass\n")
    assert "more.py::More" in cache.get().pages and cache.builds == 4

    write(tmp_path, "wintestkit.yaml", "launch: attach\n")
    cache.get()
    assert cache.builds == 5
    assert cache.get() is cache.get() and cache.builds == 5

    unsaved = {path: "from wintestkit import Page\nclass Only(Page): pass\n"}
    assert "pages.py::Only" in cache.get(unsaved).pages and cache.builds == 6
    assert "pages.py::Home" in cache.get().pages and cache.builds == 7
    cache.invalidate()
    cache.get()
    assert cache.builds == 8


@pytest.mark.parametrize("budget", [1, 3])
def test_a_smaller_budget_lists_a_prefix_of_the_full_inventory(tmp_path: Path, budget: int) -> None:
    write_project(tmp_path, SHOP)
    full = build_inventory(tmp_path)
    limited = build_inventory(tmp_path, path_budget=budget)
    assert not limited.complete and limited.truncated is not None
    produced = len(limited.bindings) + len(limited.component_bindings)
    produced += len(limited.intent_bindings) + len(limited.component_intent_bindings)
    assert produced == budget
    assert len(limited.bindings) <= len(full.bindings)
