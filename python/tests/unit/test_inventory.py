"""The static inventory against the runtime: same pages, same paths, same scopes.

Trusted fixture projects are written to ``tmp_path`` and imported by the runtime's own loader as
the oracle; the inventory never imports anything.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from inventory_support import (
    describe_static_locator,
    isolated_modules,  # noqa: F401  (a fixture)
    runtime_view,
    static_window,
    write,
    write_project,
)

from wintestkit.engine.locator import Locator
from wintestkit.inventory import Binding, Inventory, build_inventory

REPOSITORY = Path(__file__).resolve().parents[3]
CALCULATOR = REPOSITORY / "examples" / "calculator-tests"
WPF_FIXTURE = REPOSITORY / "examples" / "wpf-fixture-tests"

pytestmark = pytest.mark.usefixtures("isolated_modules")


def assert_parity(inventory: Inventory, root: Path) -> dict[tuple[str, str], Binding]:
    """Every runtime (page, path) has exactly one static binding saying the same thing."""
    expected = runtime_view(root, sorted({root / page.file for page in inventory.pages.values()}))
    found = {(binding.page_id, binding.path): binding for binding in inventory.bindings}
    assert len(found) == len(inventory.bindings), "one binding per (page, path)"
    assert set(found) == set(expected)
    for key, runtime in expected.items():
        binding = found[key]
        where = f"{key[0]} {key[1]}"
        assert binding.definition_id == runtime.definition_id, where
        assert binding.kind == runtime.kind, where
        assert (
            binding.target == f"{key[0].partition('::')[0]}::{key[0].partition('::')[2]}.{key[1]}"
        )
        assert (
            describe_static_locator(binding.locator, binding.kind, binding.element_type)
            == runtime.locator
        ), where
        assert (binding.origin in ("mounted", "override")) == runtime.mounted, where
        if binding.kind != "window":
            has_own_window = "window" in binding.locator
            if not has_own_window or binding.scopes:
                assert static_window(binding.window) == runtime.window, where
            if binding.scopes:
                root = Locator.from_dict(dict(binding.scopes[-1].locator)).describe("Element")
                assert root == runtime.root, where
            elif not has_own_window:
                assert runtime.root is None, where
        if runtime.override_line is None:
            assert binding.origin != "override", where
        else:
            assert binding.origin == "override", where
            step = binding.window if binding.kind == "window" else binding.scopes[-1]
            assert step is not None and step.override is not None, where
            assert step.override.range.start.line == runtime.override_line, where
    return found


def definitions_of(inventory: Inventory, page: str) -> dict[str, str]:
    """``path -> definition id`` for one page."""
    return {binding.path: binding.definition_id for binding in inventory.bindings_for(page)}


# -- the examples ---------------------------------------------------------------------------------


def test_calculator_standard_page_reaches_the_shared_members() -> None:
    inventory = build_inventory(CALCULATOR)
    assert inventory.complete
    standard = "pages/standard.py::StandardPage"
    paths = definitions_of(inventory, standard)
    assert paths["result"] == "pages/calculator.py::CalculatorWindow.result"
    assert paths["operators.plus"] == "pages/components/operators.py::StandardOperators.plus"
    assert paths["window"] == "pages/calculator.py::CalculatorWindow.window"
    by_path = {binding.path: binding for binding in inventory.bindings_for(standard)}
    assert by_path["result"].origin == "inherited"
    assert by_path["operators.plus"].origin == "mounted"
    assert by_path["operators.plus"].element_type == "Button"
    assert by_path["operators.plus"].locator == {
        "automationId": "plusButton",
        "written": {"automationId": "AutomationId"},
    }
    assert [scope.path for scope in by_path["operators.plus"].scopes] == ["operators"]
    assert by_path["operators.plus"].via == (
        standard,
        "pages/components/operators.py::StandardOperators",
    )
    # StandardPage declares nothing: its window is the one CalculatorWindow declares.
    window = by_path["result"].window
    assert window is not None
    assert window.declared_by == "pages/calculator.py::CalculatorWindow.window"
    # The intent comes from the shared mode page, and through the mounted keypad.
    intents = {binding.path: binding for binding in inventory.intent_bindings_for(standard)}
    assert intents["add"].intent_id == "pages/calculator.py::CalculatorModePage.add"
    assert intents["add"].origin == "inherited"
    assert intents["number_pad.enter"].origin == "mounted"
    add = inventory.intents["pages/calculator.py::CalculatorModePage.add"]
    assert [(p.name, p.annotation, p.required) for p in add.parameters] == [
        ("first", "int", True),
        ("second", "int", True),
    ]
    assert add.returns == "None"
    assert add.summary is not None and add.summary.startswith("Calculate ``first + second``")
    assert inventory.pages["pages/standard.py::StandardPage"].summary == (
        "Standard mode has exactly the common keypad."
    )
    assert inventory.pages["pages/components/number_pad.py::NumberPad"].is_component
    assert not inventory.pages[standard].is_component


def test_calculator_matches_the_runtime() -> None:
    inventory = build_inventory(CALCULATOR)
    found = assert_parity(inventory, CALCULATOR)
    # Sanity against the investigation baseline: 34 declarations, 126 bindings.
    assert (len(inventory.definitions), len(found)) == (34, 126)


def test_wpf_fixture_mounts_keep_their_own_root() -> None:
    inventory = build_inventory(WPF_FIXTURE)
    assert inventory.complete
    found = assert_parity(inventory, WPF_FIXTURE)
    page = "pages.py::FixturePage"
    left_root, right_root = found[(page, "left.root")], found[(page, "right.root")]
    assert left_root.origin == "mounted" and right_root.origin == "override"
    assert left_root.definition_id == right_root.definition_id == "pages.py::SuggestionBox.root"
    assert left_root.locator["automationId"] == "SuggestionLeft"
    assert right_root.locator["automationId"] == "SuggestionRight"
    right_scope = found[(page, "right.suggestion")].scopes[-1]
    assert right_scope.locator["automationId"] == "SuggestionRight"
    assert right_scope.declared_by == "pages.py::SuggestionBox.root"
    assert right_scope.override is not None and right_scope.path == "right"
    left_scope = found[(page, "left.suggestion")].scopes[-1]
    assert left_scope.override is None and left_scope.locator["automationId"] == "SuggestionLeft"
    assert found[(page, "right.suggestion")].definition_id == (
        found[(page, "left.suggestion")].definition_id
    )
    assert len(inventory.bindings_of("pages.py::SuggestionBox.suggestion")) == 2
    mounts = {mount.name: mount for mount in inventory.pages[page].mounts}
    assert mounts["left"].root_override is None and mounts["right"].root_override is not None


# -- fixtures for the runtime comparison ----------------------------------------------------------

REVERSED = {
    "pages.py": """
    from wintestkit import Button, Element, Page, Window

    class SuggestionBox(Page):
        root = Element("AutomationId", "SuggestionLeft")
        suggestion = Button("Name", "Scoped suggestion")

    class FixturePage(Page):
        window = Window("Name", "Fixture")
        right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))
        left = SuggestionBox()
        other = SuggestionBox(root=Element("AutomationId", "SuggestionOther"), window=Window("Name", "Pop"))
    """
}


def test_declaration_order_does_not_change_what_each_mount_resolves(tmp_path: Path) -> None:
    write_project(tmp_path, REVERSED)
    inventory = build_inventory(tmp_path)
    found = assert_parity(inventory, tmp_path)
    page = "pages.py::FixturePage"
    assert found[(page, "right.suggestion")].scopes[-1].locator["automationId"] == (
        "SuggestionRight"
    )
    assert found[(page, "left.suggestion")].scopes[-1].locator["automationId"] == "SuggestionLeft"
    popup = found[(page, "other.suggestion")].window
    assert popup is not None and popup.override is not None
    assert popup.locator["window"]["title"] == "Pop"
    assert popup.declared_by is None  # the component declares no window of its own


def test_a_component_without_a_class_level_root_takes_the_mount_root(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Element, Page, Text, Window

            class Badge(Page):
                label = Text("AutomationId", "label")

            class Tray(Page):
                first = Badge(root=Element("AutomationId", "badge1"))
                second = Badge(root=Element("AutomationId", "badge2"))
                plain = Badge()

            class Screen(Page):
                window = Window("Name", "Main")
                tray = Tray()
                solo = Badge(root=Element("Name", "Solo"))
            """
        },
    )
    inventory = build_inventory(tmp_path)
    found = assert_parity(inventory, tmp_path)
    page = "pages.py::Screen"
    assert (page, "solo.root") in found and (page, "tray.plain.root") not in found
    solo = found[(page, "solo.root")]
    assert solo.origin == "override"
    assert solo.definition_id == "pages.py::Screen.solo.root"
    definition = inventory.definitions[solo.definition_id]
    assert definition.name == "solo.root" and definition.source.file == "pages.py"
    assert definition.source.range.start.line == solo.scopes[-1].override.range.start.line  # type: ignore[union-attr]
    # The mount's root= keyword is the edit destination.
    assert solo.scopes[-1].override is not None
    assert solo.scopes[-1].declared_by is None
    nested = found[(page, "tray.first.root")]
    assert nested.definition_id == "pages.py::Tray.first.root"
    assert found[(page, "tray.second.label")].scopes[-1].locator == {
        "automationId": "badge2",
        "written": {"automationId": "AutomationId"},
    }
    assert found[(page, "tray.plain.label")].scopes == ()


def test_same_class_name_in_two_files_stays_distinct(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages/__init__.py": "",
            "pages/a.py": """
            from wintestkit import Button, Page, Window

            class MainPage(Page):
                window = Window("Name", "A")
                ok = Button("AutomationId", "okA")
            """,
            "pages/b.py": """
            from wintestkit import Button, Page, Window

            class MainPage(Page):
                window = Window("Name", "B")
                ok = Button("AutomationId", "okB")
                cancel = Button("AutomationId", "cancelB")
            """,
            "pages/c.py": """
            from pages import a
            from pages.b import MainPage as BMain

            class FromA(a.MainPage):
                extra = a.Button("AutomationId", "extraA")

            class FromB(BMain):
                pass
            """,
        },
    )
    inventory = build_inventory(tmp_path)
    assert inventory.complete
    found = assert_parity(inventory, tmp_path)
    assert {key[0] for key in found} == {
        "pages/a.py::MainPage",
        "pages/b.py::MainPage",
        "pages/c.py::FromA",
        "pages/c.py::FromB",
    }
    assert found[("pages/c.py::FromA", "ok")].definition_id == "pages/a.py::MainPage.ok"
    assert found[("pages/c.py::FromB", "ok")].definition_id == "pages/b.py::MainPage.ok"
    assert inventory.page_by_file_and_name("pages/a.py", "MainPage") is not None
    assert inventory.page_by_file_and_name("pages/b.py", "MainPage") != (
        inventory.page_by_file_and_name("pages/a.py", "MainPage")
    )
    assert len(inventory.bindings_of("pages/a.py::MainPage.ok")) == 2


def test_diamond_inheritance_follows_the_method_resolution_order(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Button, Page, Window

            class Base(Page):
                window = Window("Name", "Diamond")
                x = Button("AutomationId", "base-x")
                shared = Button("AutomationId", "base-shared")

            class Left(Base):
                x = Button("AutomationId", "left-x")
                y = Button("AutomationId", "left-y")

            class Right(Base):
                shared = Button("AutomationId", "right-shared")
                y = Button("AutomationId", "right-y")
                z = Button("AutomationId", "right-z")

            class Diamond(Left, Right):
                pass

            class Quiet(Left):
                def x(self) -> None:
                    '''Replaces the element of the same name.'''

            class Flipped(Right, Left):
                pass
            """
        },
    )
    inventory = build_inventory(tmp_path)
    assert inventory.complete
    found = assert_parity(inventory, tmp_path)
    diamond = definitions_of(inventory, "pages.py::Diamond")
    assert diamond["x"] == "pages.py::Left.x"
    assert diamond["y"] == "pages.py::Left.y"  # Left comes first in Diamond's MRO
    assert diamond["shared"] == "pages.py::Right.shared"
    assert definitions_of(inventory, "pages.py::Flipped")["y"] == "pages.py::Right.y"
    assert "x" not in definitions_of(inventory, "pages.py::Quiet")
    quiet = {b.path: b for b in inventory.intent_bindings_for("pages.py::Quiet")}
    assert quiet["x"].origin == "declared"
    assert inventory.pages["pages.py::Diamond"].mro == (
        "pages.py::Diamond",
        "pages.py::Left",
        "pages.py::Right",
        "pages.py::Base",
    )
    assert found[("pages.py::Diamond", "x")].origin == "inherited"


def test_repeated_and_nested_mounts_survive(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Element, Page, Text, Window

            class Cell(Page):
                root = Element("AutomationId", "cell")
                value = Text("AutomationId", "value")

            class Row(Page):
                root = Element("AutomationId", "row")
                first = Cell()
                second = Cell(root=Element("AutomationId", "cell2"))

                def total(self) -> int:
                    return 0

            class Grid(Page):
                window = Window("Name", "Grid")
                top = Row()
                bottom = Row(window=Window("Name", "Other"))
            """
        },
    )
    inventory = build_inventory(tmp_path)
    found = assert_parity(inventory, tmp_path)
    page = "pages.py::Grid"
    expected = {
        f"{row}.{rest}"
        for row in ("top", "bottom")
        for rest in ("root", "first.root", "first.value", "second.root", "second.value")
    } | {"window"}
    assert {key[1] for key in found if key[0] == page} == expected
    assert found[(page, "top.second.value")].via == (
        page,
        "pages.py::Row",
        "pages.py::Cell",
    )
    bottom = found[(page, "bottom.first.value")].window
    assert bottom is not None and bottom.locator["window"]["title"] == "Other"
    assert bottom.path == "bottom"
    top = found[(page, "top.first.value")].window
    assert top is not None and top.locator["window"]["title"] == "Grid" and top.path == ""
    assert {b.path for b in inventory.intent_bindings_for(page)} == {"top.total", "bottom.total"}
    # Row is a component here, so its standalone view exists too.
    assert {b.path for b in inventory.bindings_for("pages.py::Row")} >= {"first.value", "root"}


def test_a_composition_cycle_is_cut_on_the_active_path_only(tmp_path: Path) -> None:
    # Not importable (forward references), which is fine: the inventory never imports.
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Button, Page, Window

            class Top(Page):
                window = Window("Name", "W")
                outer = Outer()

            class Outer(Page):
                inner = Inner()
                again = Leaf()

            class Inner(Page):
                back = Outer()
                leaf = Leaf()

            class Leaf(Page):
                ok = Button("AutomationId", "ok")
            """
        },
    )
    inventory = build_inventory(tmp_path)
    # Leaf is mounted twice and both mounts survive; only the repeat of Outer is cut.
    assert {b.path for b in inventory.bindings} == {
        "window",
        "outer.again.ok",
        "outer.inner.leaf.ok",
    }
    cuts = [d for d in inventory.diagnostics if d.code == "cyclic-composition"]
    assert cuts and {d.file for d in cuts} == {"pages.py"}


def test_dynamic_expressions_are_flagged_not_evaluated(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Button, Element, Page, Window

            ID = "x" + "y"

            def make_root():
                raise RuntimeError("never called")

            class Box(Page):
                root = Element("AutomationId", "box")
                ok = Button("AutomationId", ID)
                opts = Element(**{"name": "x"})
                fixed = Button("AutomationId", "fixed")

            class Page1(Page):
                window = Window("Name", "W")
                dynamic_root = Box(root=make_root())
                partly = Box(root=Element("AutomationId", ID))
                static = Box()
            """
        },
    )
    inventory = build_inventory(tmp_path)
    assert inventory.complete  # the set of pages and paths is fully known
    assert inventory.definitions["pages.py::Box.ok"].dynamic
    assert inventory.definitions["pages.py::Box.opts"].dynamic
    assert not inventory.definitions["pages.py::Box.fixed"].dynamic
    found = {b.path: b for b in inventory.bindings}
    assert found["dynamic_root.ok"].dynamic and found["dynamic_root.root"].dynamic
    assert found["partly.ok"].dynamic
    assert not found["static.fixed"].dynamic
    assert found["dynamic_root.root"].origin == "override"
    assert found["dynamic_root.root"].locator == {}
    assert any(d.code == "dynamic-locator" for d in inventory.diagnostics)
    assert {d.severity for d in inventory.diagnostics if d.code == "dynamic-locator"} == {"info"}


def test_a_file_that_does_not_parse_does_not_hide_the_others(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages/good.py": """
            from wintestkit import Button, Page

            class Good(Page):
                ok = Button("AutomationId", "ok")
            """,
            "pages/broken.py": "class Broken(Page:\n    pass\n",
        },
    )
    inventory = build_inventory(tmp_path)
    assert not inventory.complete
    assert "pages/good.py::Good" in inventory.pages
    assert [b.path for b in inventory.bindings_for("pages/good.py::Good")] == ["ok"]
    (error,) = [d for d in inventory.diagnostics if d.code == "parse-error"]
    assert error.file == "pages/broken.py" and error.severity == "error"
    assert error.range is not None and error.range["start"]["line"] == 0


def test_an_unresolvable_base_class_makes_the_inventory_incomplete(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from vendor_pages import SharedBase
            from wintestkit import Button, Page

            class Mine(SharedBase):
                ok = Button("AutomationId", "ok")
            """
        },
    )
    inventory = build_inventory(tmp_path)
    # Mine does not derive from a project page, so it is not a page at all.
    assert inventory.pages == {}
    write(
        tmp_path,
        "pages.py",
        """
        from vendor_pages import Shared
        from wintestkit import Button, Page

        class Mine(Shared, Page):
            ok = Button("AutomationId", "ok")
        """,
    )
    inventory = build_inventory(tmp_path)
    assert not inventory.complete
    assert any(d.code == "unresolved-base" for d in inventory.diagnostics)
    assert [b.path for b in inventory.bindings] == ["ok"]


def test_path_budget_exhaustion_is_reported_not_silent(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Button, Page

            class Big(Page):
                a = Button("AutomationId", "a")
                b = Button("AutomationId", "b")
                c = Button("AutomationId", "c")
                d = Button("AutomationId", "d")
            """
        },
    )
    full = build_inventory(tmp_path)
    assert full.complete and len(full.bindings) == 4 and full.truncated is None
    limited = build_inventory(tmp_path, path_budget=2)
    assert not limited.complete
    assert len(limited.bindings) == 2
    assert limited.truncated is not None
    assert limited.truncated.to_dict() == {"reason": "path-budget", "limit": 2}
    assert any(d.code == "path-budget" for d in limited.diagnostics)


def test_output_is_identical_from_run_to_run(tmp_path: Path) -> None:
    first = build_inventory(CALCULATOR).to_dict()
    second = build_inventory(CALCULATOR).to_dict()
    assert json.dumps(first, sort_keys=False) == json.dumps(second, sort_keys=False)
    paths = [(b.page_id, b.path) for b in build_inventory(CALCULATOR).bindings]
    assert paths == sorted(paths)

    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from wintestkit.inventory import build_inventory\n"
        "print(json.dumps(build_inventory(Path(sys.argv[1])).to_dict()))\n"
    )
    outputs: list[str] = []
    for seed in ("1", "2"):
        completed = subprocess.run(
            [sys.executable, "-c", script, str(CALCULATOR)],
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.append(completed.stdout)
    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0]) == first


def test_building_never_imports_or_executes_project_code(tmp_path: Path) -> None:
    sentinel = tmp_path / "SENTINEL"
    write_project(
        tmp_path,
        {
            "conftest.py": f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('conftest')\n",
            "pages/__init__.py": (
                f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('package')\n"
            ),
            "pages/poison.py": f"""
            import pathlib
            import sys
            from wintestkit import Button, Page, Window

            pathlib.Path({str(sentinel)!r}).write_text("module")
            sys.modules["poison_marker"] = object()

            def boom(*args, **kwargs):
                pathlib.Path({str(sentinel)!r}).write_text("called")
                raise RuntimeError("executed project code")

            @boom
            def decorated(cls):
                return cls

            class Poison(Page):
                window = Window("Name", "Poison")
                ok = Button("AutomationId", "ok")
                computed = boom()
                factory = Button("AutomationId", boom())

                @property
                def shown(self) -> str:
                    return boom()

                @boom
                def action(self, value: int = boom(), *, flag: bool = boom()) -> None:
                    '''Does the thing.'''

            raise RuntimeError("importing this module is an error")
            """,
        },
    )
    before = set(sys.modules)
    inventory = build_inventory(tmp_path)
    assert not sentinel.exists()
    assert "poison_marker" not in sys.modules
    assert {
        name for name in set(sys.modules) - before if name.startswith(("pages", "conftest"))
    } == (set())
    assert "pages/poison.py::Poison" in inventory.pages
    assert {b.path for b in inventory.bindings} == {"window", "ok", "factory"}
    assert inventory.definitions["pages/poison.py::Poison.factory"].dynamic
    action = inventory.intents["pages/poison.py::Poison.action"]
    assert [(p.name, p.kind, p.default) for p in action.parameters] == [
        ("value", "positional-or-keyword", "boom()"),
        ("flag", "keyword-only", "boom()"),
    ]
    assert action.decorators == ("boom",) and action.summary == "Does the thing."
    assert "pages/poison.py::Poison.shown" not in inventory.intents  # a property is not an intent


def test_unsaved_editor_contents_win_over_the_disk(tmp_path: Path) -> None:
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
    unsaved = path.read_text(encoding="utf-8") + '    cancel = Button("AutomationId", "cancel")\n'
    inventory = build_inventory(tmp_path, overrides={path: unsaved})
    assert [b.path for b in inventory.bindings] == ["cancel", "ok"]
    assert [b.path for b in build_inventory(tmp_path).bindings] == ["ok"]


def test_runtime_pages_are_the_classes_nobody_mounts(tmp_path: Path) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Button, Page, Window

            class Part(Page):
                ok = Button("AutomationId", "ok")

            class Whole(Page):
                window = Window("Name", "Whole")
                part = Part()

            class Subpart(Part):
                extra = Button("AutomationId", "extra")
            """
        },
    )
    inventory = build_inventory(tmp_path)
    assert_parity(inventory, tmp_path)
    assert inventory.pages["pages.py::Part"].is_component
    assert not inventory.pages["pages.py::Subpart"].is_component
    assert {b.page_id for b in inventory.bindings} == {"pages.py::Whole", "pages.py::Subpart"}
    assert {b.path for b in inventory.bindings_for("pages.py::Part")} == {"ok"}


def test_windows_collections_children_and_custom_controls_match_the_runtime(
    tmp_path: Path,
) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
            from wintestkit import Button, Element, Elements, Page, Window
            from wintestkit.model import BoundControl

            class DatePicker(Element[BoundControl]):
                pass

            class Popup(Page):
                window = Window("Name", "Popup default")
                root = Element("AutomationId", "popup", window=Window("Name", "Root window"))
                ok = Button("AutomationId", "ok")
                items = Elements("ControlType", "ListItem", depth=2, within=root)

            class Plain(Page):
                window = Window("Name", "Plain default")
                label = Button("AutomationId", "label")

            class Main(Page):
                window = Window("Name", "Main")
                popup = Popup()
                moved = Popup(window=Window("Name", "Moved"))
                plain = Plain()
                shifted = Plain(window=Window("Name", "Shifted"))
                date = DatePicker("AutomationId", "date")
                floating = Button("AutomationId", "float", window=Window("Name", "Floating"))
                named = Button("AutomationId", "named", window=window)
                rows = Elements("ControlType", "ListItem")
                panel = Element("AutomationId", "panel")
                inner = panel.Button("AutomationId", "innerButton")
            """
        },
    )
    inventory = build_inventory(tmp_path)
    assert inventory.complete
    found = assert_parity(inventory, tmp_path)
    page = "pages.py::Main"
    assert found[(page, "date")].element_type == "DatePicker"
    assert found[(page, "rows")].kind == "elements"
    assert found[(page, "popup.items")].kind == "elements"
    assert found[(page, "inner")].locator["depth"] == 1
    floating = found[(page, "floating")]
    assert floating.scopes == () and floating.window is not None
    assert floating.window.locator["window"]["title"] == "Floating"
    named = found[(page, "named")].window
    assert named is not None and named.declared_by == "pages.py::Main.window"
    moved = found[(page, "moved.window")]
    assert moved.origin == "override" and moved.window is not None
    assert moved.window.override is not None and moved.window.declared_by == (
        "pages.py::Popup.window"
    )
    assert found[(page, "plain.window")].origin == "mounted"
    assert found[(page, "shifted.label")].window.locator["window"]["title"] == "Shifted"  # type: ignore[union-attr]
    popup_ok = found[(page, "popup.ok")].window
    assert popup_ok is not None and popup_ok.locator["window"]["title"] == "Root window"
    assert popup_ok.declared_by == "pages.py::Popup.root"
