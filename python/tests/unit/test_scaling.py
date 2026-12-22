"""How the work of each analysis grows with a project.

A project four times as large may cost four times as much, never sixteen times. The tests count
Python function calls instead of measuring time, so they give the same answer on every computer.
"""

from __future__ import annotations

import ast
import contextlib
import cProfile
import gc
import io
import pstats
import random
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from inventory_support import write_project

from wintestkit import binding_index, discovery
from wintestkit.binding_index import UNKNOWN, BindingIndex, Fact, Facts, Prefilter
from wintestkit.cli import main
from wintestkit.config import load_config
from wintestkit.coverage import build_catalogue
from wintestkit.discovery import discover
from wintestkit.engine.locator import Locator
from wintestkit.inspector.paths import ManagedPath, PathSegment
from wintestkit.inventory import build_inventory
from wintestkit.inventory.duplicates import duplicates
from wintestkit.inventory.lint import lint
from wintestkit.inventory.query import FindQuery, find_document
from wintestkit.targets import ModuleLoader
from wintestkit.uia.element import ElementInfo

SMALL, LARGE = 10, 40


def project(root: Path, pages: int) -> Path:
    """Pages of six elements that share components, each with a test file of its own."""
    files = {"pyproject.toml": '[tool.wintestkit.app]\nprocess = "app.exe"\n'}
    for number in range(pages // 5):
        files[f"pages/box_{number}.py"] = f"""
            from wintestkit import Element, Page

            class Box{number}(Page):
                root = Element("AutomationId", "box{number}")
                first = Element("AutomationId", "box{number}-first")
                second = Element("Name", "Second", index=1)
            """
    for number in range(pages):
        box = number % (pages // 5)
        files[f"pages/page_{number}.py"] = f"""
            from pages.box_{box} import Box{box}
            from wintestkit import Button, Page, Window

            class Page{number}(Page):
                window = Window("AutomationId", "Main")
                box = Box{box}()
                save = Button("AutomationId", "page{number}-save")
                send = Button("Name", "Send {number}", index=1)
                other = Button("AutomationId", "page{number}-other")

                def submit(self) -> None:
                    self.save.click()
            """
        files[f"tests/test_page_{number}.py"] = f"""
            import pytest
            from pages.page_{number} import Page{number}

            @pytest.fixture
            def screen(app) -> Page{number}:
                return Page{number}(app)

            def test_submit(screen: Page{number}) -> None:
                screen.submit()
                screen.box.first.click()

            def test_send(screen: Page{number}) -> None:
                screen.send.click()
            """
    for folder in ("pages", "tests"):
        files[f"{folder}/__init__.py"] = ""
    return write_project(root, files)


def calls(work: Callable[[], Any]) -> int:
    profile = cProfile.Profile()
    profile.runcall(work)
    return pstats.Stats(profile, stream=io.StringIO()).total_calls  # type: ignore[attr-defined]


def _prepared_catalogue(root: Path) -> Callable[[], Any]:
    cfg = load_config(root)
    loader = ModuleLoader(cfg)
    build_catalogue(loader, cfg)  # imports the pages
    return lambda: build_catalogue(loader, cfg)


def _unused(root: Path) -> None:
    with contextlib.redirect_stdout(io.StringIO()):
        assert main(["--root", str(root), "unused", "--json"]) == 0


#: Each analysis: what prepares it for a project, giving the work to count.
WORK: dict[str, Callable[[Path], Callable[[], Any]]] = {
    "discover": lambda root: lambda: discover(root),
    "inventory": lambda root: lambda: build_inventory(root),
    "lint": lambda root: (lambda known: lambda: lint(known))(build_inventory(root)),
    "duplicates": lambda root: (lambda known: lambda: duplicates(known))(build_inventory(root)),
    "find": lambda root: (lambda known: lambda: find_document(known, FindQuery(text="page3-save")))(
        build_inventory(root)
    ),
    "unused": lambda root: lambda: _unused(root),
    "catalogue": _prepared_catalogue,
}


@pytest.mark.parametrize("name", WORK)
def test_work_grows_with_the_project_not_with_its_square(name: str, tmp_path: Path) -> None:
    counted: list[int] = []
    for pages in (SMALL, LARGE):
        root = project(tmp_path / str(pages), pages)
        work = WORK[name](root)
        counted.append(calls(work))
    growth = counted[1] / counted[0]
    assert growth < LARGE / SMALL * 1.35, f"{name}: {counted[0]} -> {counted[1]} calls"


def test_one_page_with_too_many_paths_leaves_the_others_complete(tmp_path: Path) -> None:
    fields = "\n".join(f'    f{number} = Element("Name", "{number}")' for number in range(30))
    files = {
        "wide.py": f"from wintestkit import Element, Page\n\nclass Wide(Page):\n{fields}\n",
        **{
            f"small_{number}.py": f"""
                from wintestkit import Element, Page

                class Small{number}(Page):
                    one = Element("Name", "one")
                """
            for number in range(29)
        },
    }
    inventory = build_inventory(write_project(tmp_path, files), path_budget=20)
    listed = Counter(binding.page_id.partition("::")[2] for binding in inventory.bindings)
    assert listed.pop("Wide") == 20
    assert listed == {f"Small{number}": 1 for number in range(29)}
    assert not inventory.complete
    assert [d.message for d in inventory.diagnostics if d.code == "path-budget"] == [
        "Wide has more than 20 paths; the rest of them are not listed."
    ]


def test_the_faster_tree_helpers_say_what_the_standard_ones_say() -> None:
    """Compared on this package's own sources."""
    package = Path(discovery.__file__).parent
    for file in (package / "discovery.py", package / "targets.py", package / "model.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        nodes = [node for node in ast.walk(tree) if not isinstance(node, ast.expr_context)]
        assert list(discovery.walk(tree)) == nodes
        statements = [node for node in nodes if isinstance(node, ast.stmt)]
        assert sorted(map(id, discovery.statements_in(tree))) == sorted(map(id, statements))
        for node in nodes:
            if isinstance(node, ast.expr):
                assert discovery.source_text(node) == ast.unparse(node)


def test_the_garbage_collector_is_left_as_it_was() -> None:
    assert gc.isenabled()
    with discovery.collector_paused(), discovery.collector_paused():
        assert not gc.isenabled()
    assert gc.isenabled()
    gc.disable()
    try:
        with discovery.collector_paused():
            pass
        assert not gc.isenabled()
    finally:
        gc.enable()


# -- the binding index -----------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class _Binding:
    kind: str
    prefilter: Prefilter


_PATHS = {
    "clr:Name": ManagedPath("clr:Name", (PathSegment("property", "Name"),)),
    "wpf:Text": ManagedPath("wpf:Text", (PathSegment("object", "Text"),)),
    "clr:Tag": ManagedPath("clr:Tag", (PathSegment("property", "Tag"),)),
}


def _info(automation_id: str, name: str, class_name: str, control_type: str) -> ElementInfo:
    return ElementInfo(
        automation_id, name, control_type, class_name, "WPF", 1, None, True, False, False, "1"
    )


def test_the_index_gives_every_binding_that_can_match_and_no_other() -> None:
    """Compared with trying each binding on each control, over random definitions and controls."""
    rng = random.Random(7)
    words = ["a", "b", "c", "d"]

    def maybe(values: list[Any], chance: float = 0.4) -> Any:
        return rng.choice(values) if rng.random() < chance else None

    matchers = [*words, re.compile("[ab]"), re.compile("c|d")]
    bindings = [
        _Binding(
            rng.choice(["element", "elements", "window"]),
            Prefilter(
                automation_id=maybe(matchers),
                name=maybe(matchers),
                class_name=maybe(matchers),
                control_type=maybe(words),
                unfiltered=rng.random() < 0.05,
                managed=tuple((key, rng.choice(words)) for key in _PATHS if rng.random() < 0.3),
            ),
        )
        for _ in range(400)
    ]
    index = BindingIndex(bindings, _PATHS)
    for _ in range(300):
        info = _info(*(rng.choice([*words, ""]) for _ in range(4)))
        facts: dict[str, Fact] = {
            key: rng.choice([*words, None, UNKNOWN]) for key in _PATHS if rng.random() < 0.8
        }
        kinds = rng.choice([("element", "elements"), ("window",)])
        expected = [b for b in bindings if b.kind in kinds and b.prefilter.accepts(info, facts)]
        assert index.possible(info, kinds, facts) == expected
        # The two halves of the answer for a group of controls never overlap or lose one.
        told = index.told(info, kinds, facts)
        untold = index.untold(kinds, index.unknown(facts))
        assert sorted([*told, *untold], key=index.order) == expected


def test_a_control_meets_only_the_bindings_filed_under_its_own_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compared: list[Prefilter] = []
    accepts = Prefilter.accepts

    def counted(self: Prefilter, info: ElementInfo, facts: Facts | None = None) -> bool:
        compared.append(self)
        return accepts(self, info, facts)

    monkeypatch.setattr(binding_index.Prefilter, "accepts", counted)
    for size in (100, 10_000):
        bindings = [
            _Binding(
                "element",
                Prefilter(automation_id=f"id{number}")
                if number % 2
                else Prefilter(managed=(("clr:Name", f"box{number}"),)),
            )
            for number in range(size)
        ]
        index = BindingIndex(bindings, _PATHS)
        compared.clear()
        info = _info("id7", "", "TextBox", "Edit")
        found = index.possible(info, ("element",), {"clr:Name": "box8"})
        assert found == [bindings[7], bindings[8]]
        assert len(compared) <= 3


def test_wpf_texts_of_a_definition_are_filed_and_the_rest_is_left_open() -> None:
    paths: dict[str, ManagedPath] = {}

    def filed(locator: Locator) -> Prefilter:
        return binding_index.prefilter(locator, window=False, paths=paths)

    named = filed(Locator(where=(("clr:Name", "Save"),), tree="objects"))
    assert named.managed == (("clr:Name", "Save"),)
    assert not named.is_open
    # A pattern can match any text, and a number is not compared as a text.
    assert filed(Locator(where=(("clr:Name", re.compile("S.*")),), tree="objects")).is_open
    # A definition found at application level may be a window node, which has a label of its own.
    assert filed(Locator(where=(("clr:Name", "Save"),), tree="objects", app_scope=True)).is_open
