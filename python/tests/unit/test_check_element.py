"""``wtk check FILE::Page.element``: one element, checked in its own scope, never its siblings."""

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from fakes import FakeApp, FakeElement
from rpc_support import make_server, request

from wintestkit import targets
from wintestkit.cli import main
from wintestkit.commands import common
from wintestkit.config import load_config
from wintestkit.engine import query
from wintestkit.errors import AppNotRunningError

REAL_ATTACH = common.attach_app

PAGES = dedent(
    """
    from wintestkit import Element, Elements, Page, Window


    class StandardOperators(Page):
        root = Element("AutomationId", "operators")
        plus = Element("AutomationId", "plusButton")
        minus = Element("AutomationId", "minusButton")

        def click_plus(self):
            return self.plus


    class CalculatorModePage(Page):
        window = Window("Name", "Calculator")
        result = Element("AutomationId", "result")
        operators = StandardOperators()

        def add(self, first, second):
            return first + second


    class StandardPage(CalculatorModePage):
        rows = Elements("AutomationId", "row")
        twins = Element("AutomationId", "twin")
        gone = Element("AutomationId", "gone")
        label = "not an element"


    class SuggestionBox(Page):
        root = Element("AutomationId", "suggestionLeft")
        suggestion = Element("AutomationId", "suggestion")


    class Field(Page):
        root = Element("AutomationId", "field")
        value = Element("AutomationId", "value")


    class Form(Page):
        root = Element("AutomationId", "form")
        field = Field()


    class FixturePage(Page):
        window = Window("Name", "Fixture")
        left = SuggestionBox()
        right = SuggestionBox(root=Element("AutomationId", "suggestionRight"))
        form = Form()
    """
)


def calculator_window() -> FakeElement:
    """Calculator: ``+`` is there, ``-`` (the unrelated sibling of ``+``) is missing."""
    plus = FakeElement("Button", "Plus", automation_id="plusButton")
    operators = FakeElement("Group", "Operators", automation_id="operators", children=[plus])
    return FakeElement(
        "Window",
        "Calculator",
        children=[
            operators,
            FakeElement("Text", "0", automation_id="result"),
            *(FakeElement("ListItem", f"Row {n}", automation_id="row") for n in range(3)),
            FakeElement("Button", "Twin A", automation_id="twin"),
            FakeElement("Button", "Twin B", automation_id="twin"),
        ],
    )


def fixture_window() -> FakeElement:
    def box(box_id: str, name: str) -> FakeElement:
        edit = FakeElement("Edit", name, automation_id="suggestion")
        return FakeElement("Group", box_id, automation_id=box_id, children=[edit])

    value = FakeElement("Edit", "Field value", automation_id="value")
    field = FakeElement("Group", "field", automation_id="field", children=[value])
    form = FakeElement("Group", "form", automation_id="form", children=[field])
    return FakeElement(
        "Window",
        "Fixture",
        children=[
            box("suggestionLeft", "Left suggestion"),
            box("suggestionRight", "Right suggestion"),
            form,
        ],
    )


class Project:
    def __init__(self, root: Path, app: FakeApp) -> None:
        self.root = root
        self.app = app

    def run(self, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
        capsys.readouterr()
        code = main(["--root", str(self.root), "check", *args])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def json(self, capsys: pytest.CaptureFixture[str], target: str) -> tuple[int, dict[str, Any]]:
        code, out, _ = self.run(capsys, target, "--json")
        assert len(out.strip().splitlines()) == 1  # one document, nothing else on stdout
        return code, json.loads(out)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Project]:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\nbackend = 'uia'\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n",
        encoding="utf-8",
    )
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "__init__.py").write_text("", encoding="utf-8")
    (pages / "standard.py").write_text(PAGES, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    app = FakeApp([calculator_window(), fixture_window()])
    monkeypatch.setattr(common, "attach_app", lambda cfg, **kwargs: app)
    yield Project(tmp_path, app)
    for name in [name for name in sys.modules if name == "pages" or name.startswith("pages.")]:
        del sys.modules[name]


STANDARD = "pages/standard.py::"


def test_element_through_an_inherited_mounted_component_ignores_the_missing_sibling(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}StandardPage.operators.plus")
    assert code == 0
    assert document["command"] == "check" and document["status"] == "ok"
    assert document["complete"] is True and document["passed"] is True
    assert document["target"] == f"{STANDARD}StandardPage.operators.plus"
    assert document["targetKind"] == "element"
    [result] = document["results"]
    assert result["status"] == "found" and result["element"]["name"] == "Plus"
    assert result["qualname"] == "StandardPage.operators.plus" and result["matchCount"] == 1
    # The same page, checked as a whole, reports the unrelated missing control.
    code, document = project.json(capsys, f"{STANDARD}StandardPage")
    assert code == 1 and document["targetKind"] == "page" and document["passed"] is False
    broken = {r["qualname"] for r in document["results"] if r["status"] != "found"}
    assert "StandardPage.operators.minus" in broken


def test_element_text_output_is_one_line_and_a_short_summary(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = project.run(capsys, f"{STANDARD}StandardPage.operators.plus")
    lines = out.splitlines()
    assert code == 0 and len(lines) == 2
    assert lines[0].startswith("✓ StandardPage.operators.plus  ")
    assert "plusButton" in lines[0]
    assert lines[1] == "found"


def test_nested_mount_and_component_root(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}FixturePage.form.field.value")
    assert code == 0 and document["results"][0]["element"]["name"] == "Field value"
    code, document = project.json(capsys, f"{STANDARD}FixturePage.form.field")
    assert code == 0 and document["targetKind"] == "element"
    assert document["results"][0]["element"]["automationId"] == "field"


def test_root_overridden_mount_checks_under_its_own_root(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}FixturePage.right.suggestion")
    assert code == 0 and document["results"][0]["element"]["name"] == "Right suggestion"
    code, document = project.json(capsys, f"{STANDARD}FixturePage.left.suggestion")
    assert code == 0 and document["results"][0]["element"]["name"] == "Left suggestion"
    code, document = project.json(capsys, f"{STANDARD}FixturePage.right.root")
    assert code == 0 and document["results"][0]["element"]["automationId"] == "suggestionRight"
    code, document = project.json(capsys, f"{STANDARD}FixturePage.left.root")
    assert code == 0 and document["results"][0]["element"]["automationId"] == "suggestionLeft"


def test_window_target(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    code, document = project.json(capsys, f"{STANDARD}StandardPage.window")
    assert code == 0 and document["targetKind"] == "element"
    assert document["results"][0]["element"]["name"] == "Calculator"


def test_collection_keeps_its_semantics(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}StandardPage.rows")
    assert code == 0
    [result] = document["results"]
    assert result["status"] == "found" and result["matchCount"] == 3
    assert result["element"]["name"] == "Row 0"  # the collection resolves its first match
    code, out, _ = project.run(capsys, f"{STANDARD}StandardPage.rows")
    assert code == 0
    assert (
        out.splitlines()[0].endswith("(3 matches)") and out.splitlines()[1] == "found (3 matches)"
    )


def test_ambiguous_element_reports_the_match_count(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}StandardPage.twins")
    assert code == 1 and document["status"] == "ok" and document["passed"] is False
    [result] = document["results"]
    assert result["status"] == "ambiguous" and result["matchCount"] == 2
    code, out, _ = project.run(capsys, f"{STANDARD}StandardPage.twins")
    assert code == 1 and out.splitlines()[-1] == "ambiguous: 2 matches"


def test_missing_element_is_not_found_with_exit_one(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}StandardPage.gone")
    assert code == 1 and document["passed"] is False
    [result] = document["results"]
    assert result["status"] == "not_found" and result["matchCount"] == 0
    assert "gone" in result["message"] or "No element" in result["message"]
    code, out, _ = project.run(capsys, f"{STANDARD}StandardPage.gone")
    lines = out.splitlines()
    assert code == 1 and lines[0].startswith("✗ StandardPage.gone  ")
    assert lines[-1] == "not found"


@pytest.mark.parametrize(
    "qualname,message",
    [
        ("StandardPage.add", "add is a method of CalculatorModePage, not an element"),
        ("StandardPage.operators.click_plus", "click_plus is a method of StandardOperators"),
        ("StandardPage.label", "label is not an element of StandardPage"),
        ("StandardPage.result.deeper", "result is an element of StandardPage"),
    ],
)
def test_non_element_members_are_rejected_with_exit_two(
    project: Project, capsys: pytest.CaptureFixture[str], qualname: str, message: str
) -> None:
    code, document = project.json(capsys, f"{STANDARD}{qualname}")
    assert code == 2 and document["status"] == "error" and document["results"] == []
    assert document["error"]["code"] == "not-an-element"
    assert message.split(" of ")[0] in document["error"]["message"]
    code, out, err = project.run(capsys, f"{STANDARD}{qualname}")
    assert code == 2 and out == "" and message.split(" of ")[0] in err


def test_method_message_names_the_class_that_declares_it(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}StandardPage.operators.click_plus")
    assert code == 2
    assert (
        document["error"]["message"]
        == "click_plus is a method of StandardOperators, not an element"
    )


def test_unknown_page_and_element_name_what_exists(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = project.json(capsys, f"{STANDARD}Nope.plus")
    assert code == 2 and document["error"]["code"] == "unknown-target"
    assert "StandardPage" in document["error"]["message"]
    code, document = project.json(capsys, f"{STANDARD}StandardPage.operators.plu")
    assert code == 2 and document["error"]["code"] == "unknown-target"
    message = document["error"]["message"]
    assert "StandardOperators has no element 'plu'" in message
    assert "'plus'" in message and "minus" in message
    code, document = project.json(capsys, "pages/missing.py::StandardPage.result")
    assert code == 2 and document["error"]["code"] == "target"
    assert "file not found" in document["error"]["message"]


@pytest.mark.parametrize(
    "target", ["pages/standard.py::", "::StandardPage", "pages/standard.py::Standard Page.x"]
)
def test_malformed_target_syntax(
    project: Project, capsys: pytest.CaptureFixture[str], target: str
) -> None:
    code, document = project.json(capsys, target)
    assert code == 2 and document["status"] == "error" and document["complete"] is False
    assert document["error"]["code"] == "invalid-target" and document["results"] == []
    code, out, err = project.run(capsys, target)
    assert code == 2 and out == "" and "invalid target" in err


def test_bad_target_is_reported_before_the_application_is_needed(
    project: Project, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def absent(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("must not attach for a bad target")

    monkeypatch.setattr(common, "attach_app", absent)
    code, document = project.json(capsys, f"{STANDARD}StandardPage.add")
    assert code == 2 and document["error"]["code"] == "not-an-element"


def test_application_not_running_gives_one_document_and_exit_three(
    project: Project, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.app import App

    monkeypatch.setattr(common, "attach_app", REAL_ATTACH)  # the application is really missing

    def absent(**kwargs: Any) -> None:
        raise AppNotRunningError("Demo.exe is not running")

    monkeypatch.setattr(App, "attach", staticmethod(absent))
    for target in (f"{STANDARD}StandardPage.operators.plus", f"{STANDARD}StandardPage"):
        code, document = project.json(capsys, target)
        assert code == 3
        assert document["status"] == "error" and document["results"] == []
        assert document["error"]["code"] == "app-not-running"
        assert "isn't running. Start it and try again." in document["error"]["message"]
        assert document["target"] == target
    assert document["targetKind"] == "page"
    code, out, err = project.run(capsys, f"{STANDARD}StandardPage.operators.plus")
    assert code == 3 and out == "" and "isn't running" in err


def test_page_and_file_targets_keep_their_results_and_text(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    from wintestkit.commands.check import format_results, summary

    loader = targets.ModuleLoader(load_config(project.root))
    file = project.root / "pages" / "standard.py"
    expected = targets.check_page(project.app, loader, file, "FixturePage")  # type: ignore[arg-type]
    code, document = project.json(capsys, f"{STANDARD}FixturePage")
    assert code == 0 and document["targetKind"] == "page"
    assert document["target"] == f"{STANDARD}FixturePage"
    assert [r["qualname"] for r in document["results"]] == [r.qualname for r in expected]
    for item, result in zip(document["results"], expected, strict=True):
        wanted = result.to_dict()
        item.pop("durationMs"), wanted.pop("durationMs")
        assert item == wanted
    code, out, _ = project.run(capsys, f"{STANDARD}FixturePage")
    lines = out.splitlines()
    assert code == 0 and lines[-1] == summary(expected)
    assert lines[:-1] == format_results(expected).splitlines()
    code, document = project.json(capsys, "pages/standard.py")
    assert document["targetKind"] == "file" and document["target"] == "pages/standard.py"
    assert {r["qualname"].split(".")[0] for r in document["results"]} >= {"StandardPage"}
    assert code == 1  # the file holds a page with a missing control


def test_empty_page_file_is_still_a_usage_error(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    (project.root / "pages" / "empty.py").write_text("X = 1\n", encoding="utf-8")
    code, document = project.json(capsys, "pages/empty.py")
    assert code == 2 and document["error"]["code"] == "target"
    assert document["error"]["message"] == "empty.py defines no pages"


def test_cli_element_result_matches_the_editor_rpc(
    project: Project,
    capsys: pytest.CaptureFixture[str],
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, output, _ = make_server(tmp_path_factory.mktemp("rpc"), monkeypatch)
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    server.app = project.app  # type: ignore[assignment]
    request(server, output, "initialize", {"root": str(project.root)})
    for qualname in (
        "StandardPage.operators.plus",
        "StandardPage.rows",
        "StandardPage.twins",
        "StandardPage.gone",
        "FixturePage.right.suggestion",
        "FixturePage.right.root",
        "StandardPage.window",
    ):
        rpc = request(
            server, output, "element.check", {"file": "pages/standard.py", "qualname": qualname}
        )["result"]
        code, document = project.json(capsys, f"{STANDARD}{qualname}")
        [cli] = document["results"]
        assert cli["status"] == rpc["status"], qualname
        assert code == (0 if rpc["status"] == "found" else 1)
        assert cli.get("element") == rpc.get("element"), qualname
        assert cli.get("diagnostic") == rpc.get("diagnostic"), qualname
        assert cli.get("message") == rpc.get("message"), qualname
        if "diagnostic" in rpc:
            assert cli["matchCount"] == rpc["diagnostic"]["matchCount"], qualname
            assert rpc["diagnostic"]["locator"], qualname
        elif rpc["status"] == "found":
            assert cli["matchCount"] >= 1


def test_element_check_does_not_search_siblings_or_highlight(
    project: Project, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.engine import overlay

    searched: list[str] = []
    original = targets.resolve_bound

    def spy(bound: Any, *args: Any, **kwargs: Any) -> Any:
        searched.append(bound.qualname)
        return original(bound, *args, **kwargs)

    monkeypatch.setattr(targets, "resolve_bound", spy)
    monkeypatch.setattr(overlay, "flash", lambda *a, **k: pytest.fail("check must not highlight"))
    code, _ = project.json(capsys, f"{STANDARD}StandardPage.operators.plus")
    assert code == 0 and searched == ["StandardPage.operators.plus"]


def test_mount_supplied_root_is_checked_through_the_component(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    (project.root / "pages" / "mounts.py").write_text(
        dedent(
            """
            from wintestkit import Element, Page, Window


            class Box(Page):
                item = Element("AutomationId", "item")


            class Host(Page):
                window = Window("Name", "Host")
                box = Box(root=Element("AutomationId", "boxRoot"))
            """
        ),
        encoding="utf-8",
    )
    item = FakeElement("Edit", "Item", automation_id="item")
    box = FakeElement("Group", "Box", automation_id="boxRoot", children=[item])
    project.app.windows.append(FakeElement("Window", "Host", children=[box]))
    code, document = project.json(capsys, "pages/mounts.py::Host.box.item")
    assert code == 0 and document["results"][0]["element"]["name"] == "Item"
    code, document = project.json(capsys, "pages/mounts.py::Host.box")
    assert code == 0 and document["results"][0]["element"]["automationId"] == "boxRoot"
    # A root only the mount supplies can also be named outright: it is the override, not the window.
    code, document = project.json(capsys, "pages/mounts.py::Host.box.root")
    assert code == 0 and document["targetKind"] == "element"
    assert document["results"][0]["element"]["automationId"] == "boxRoot"
    assert document["results"][0]["qualname"] == "Host.box.root"


MOUNT_ONLY = dedent(
    """
    from wintestkit import Element, Page, Window


    class Box(Page):
        item = Element("AutomationId", "item")


    class Rooted(Page):
        root = Element("AutomationId", "classRoot")
        item = Element("AutomationId", "item")


    class Outer(Page):
        box = Box(root=Element("AutomationId", "innerRoot"))


    class Host(Page):
        window = Window("Name", "Host")
        box = Box(root=Element("AutomationId", "boxRoot"))
        bare = Box()
        rooted = Rooted()
        moved = Rooted(root=Element("AutomationId", "movedRoot"))
        outer = Outer()
    """
)


@pytest.fixture
def mount_only(project: Project) -> Project:
    (project.root / "pages" / "mounts.py").write_text(MOUNT_ONLY, encoding="utf-8")

    def group(automation_id: str, *children: FakeElement) -> FakeElement:
        return FakeElement(
            "Group", automation_id, automation_id=automation_id, children=list(children)
        )

    item = FakeElement("Edit", "Item", automation_id="item")
    project.app.windows.append(
        FakeElement(
            "Window",
            "Host",
            children=[
                group("boxRoot", item),
                group("classRoot", item),
                group("movedRoot", item),
                group("innerRoot", item),
            ],
        )
    )
    return project


MOUNTS = "pages/mounts.py::"


@pytest.mark.parametrize(
    ("qualname", "automation_id"),
    [
        ("Host.box.root", "boxRoot"),
        ("Host.outer.box.root", "innerRoot"),
        ("Host.rooted.root", "classRoot"),
        ("Host.moved.root", "movedRoot"),
    ],
)
def test_root_targets_find_the_roots_the_mount_or_class_declares(
    mount_only: Project, capsys: pytest.CaptureFixture[str], qualname: str, automation_id: str
) -> None:
    code, document = mount_only.json(capsys, f"{MOUNTS}{qualname}")
    assert code == 0 and document["targetKind"] == "element"
    [result] = document["results"]
    assert result["status"] == "found" and result["qualname"] == qualname
    assert result["element"]["automationId"] == automation_id  # never the main window
    assert result["element"]["name"] != "Host"


def test_a_component_with_no_root_at_all_keeps_the_plain_message(
    mount_only: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = mount_only.json(capsys, f"{MOUNTS}Host.bare.root")
    assert code == 2 and document["error"]["code"] == "unknown-target"
    message = document["error"]["message"]
    assert "Box declares no root of its own" in message
    assert "check the component itself (Host.bare)" in message


def test_unknown_names_below_a_mount_only_root_still_get_suggestions(
    mount_only: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = mount_only.json(capsys, f"{MOUNTS}Host.box.itme")
    assert code == 2 and document["error"]["code"] == "unknown-target"
    assert "Did you mean 'item'?" in document["error"]["message"]
    code, document = mount_only.json(capsys, f"{MOUNTS}Host.box.root.item")
    assert code == 2  # nothing can be addressed below a root


def test_resolve_target_and_the_editor_rpc_agree_for_a_mount_only_root(
    mount_only: Project,
    capsys: pytest.CaptureFixture[str],
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, output, _ = make_server(tmp_path_factory.mktemp("rpc"), monkeypatch)
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    server.app = mount_only.app  # type: ignore[assignment]
    request(server, output, "initialize", {"root": str(mount_only.root)})
    for qualname in ("Host.box.root", "Host.outer.box.root"):
        rpc = request(
            server, output, "element.check", {"file": "pages/mounts.py", "qualname": qualname}
        )["result"]
        _, document = mount_only.json(capsys, f"{MOUNTS}{qualname}")
        assert rpc["status"] == "found" and document["results"][0]["status"] == "found"
        assert document["results"][0]["element"] == rpc["element"]
        assert rpc["element"]["automationId"] in {"boxRoot", "innerRoot"}
        loader = targets.ModuleLoader(load_config(mount_only.root))
        direct = targets.resolve_target(
            mount_only.app,  # type: ignore[arg-type]
            loader,
            targets.Target(mount_only.root / "pages" / "mounts.py", qualname),
        )
        assert direct.status == "found" and direct.element is not None
        assert direct.element.automation_id == rpc["element"]["automationId"]


def test_element_names_list_mount_only_roots_like_the_inventory(mount_only: Project) -> None:
    from wintestkit.inventory import build_inventory

    file = mount_only.root / "pages" / "mounts.py"
    loader = targets.ModuleLoader(load_config(mount_only.root))
    runtime_names = loader.element_names(loader.get_page(targets.Target(file, "Host")))
    assert "box.root" in runtime_names and "outer.box.root" in runtime_names
    assert "bare.root" not in runtime_names  # a component with no root at all has none
    inventory = build_inventory(mount_only.root)
    static_names = [binding.path for binding in inventory.bindings_for("pages/mounts.py::Host")]
    assert sorted(runtime_names) == sorted(static_names)
