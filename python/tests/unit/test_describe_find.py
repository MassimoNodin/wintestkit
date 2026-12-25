"""``wtk describe`` and ``wtk find``: offline, reuse-first questions over the static inventory.

Trusted fixture projects are written to ``tmp_path``; the Calculator and WPF fixture examples are
read in place and never modified.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from inventory_support import write_project

from wintestkit.cli import main
from wintestkit.inventory import build_inventory
from wintestkit.inventory.query import FindQuery, QueryError, describe, find, resolve_page

REPOSITORY = Path(__file__).resolve().parents[3]
CALCULATOR = REPOSITORY / "examples" / "calculator-tests"
WPF_FIXTURE = REPOSITORY / "examples" / "wpf-fixture-tests"
STANDARD = "pages/standard.py::StandardPage"


def run(capsys: pytest.CaptureFixture[str], root: Path, *args: str) -> tuple[int, str, str]:
    capsys.readouterr()
    code = main(["--root", str(root), *args])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def run_json(
    capsys: pytest.CaptureFixture[str], root: Path, *args: str
) -> tuple[int, dict[str, Any]]:
    code, out, _ = run(capsys, root, *args, "--json")
    lines = out.splitlines()
    assert len(lines) == 1, "exactly one JSON document on stdout"
    return code, json.loads(lines[0])


def by_path(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["path"]: item for item in items}


# -- exit gate A ----------------------------------------------------------------------------------


def test_describe_standard_page_shows_inherited_mounted_and_intents(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, document = run_json(capsys, CALCULATOR, "describe", STANDARD)
    assert code == 0
    assert document["version"] == 1
    assert document["command"] == "describe"
    assert document["status"] == "ok" and document["complete"] is True
    assert document["target"] == STANDARD
    (page,) = document["results"]
    assert page["kind"] == "page" and page["id"] == STANDARD
    assert page["ancestry"] and [item["id"] for item in page["ancestry"]] == [
        "pages/calculator.py::CalculatorModePage",
        "pages/calculator.py::CalculatorWindow",
    ]

    selectors = by_path(page["selectors"])
    # StandardPage declares no element itself: everything is inherited or mounted.
    assert {item["origin"] for item in selectors.values()} <= {"inherited", "mounted"}
    result = selectors["result"]
    assert result["origin"] == "inherited"
    assert result["definition"]["id"] == "pages/calculator.py::CalculatorWindow.result"
    assert result["locator"]["automationId"] == "CalculatorResults"
    assert result["locatorText"] == 'Text[AutomationId="CalculatorResults"]'
    assert result["definition"]["source"]["file"] == "pages/calculator.py"

    plus = selectors["operators.plus"]
    assert plus["origin"] == "mounted"
    assert plus["target"] == f"{STANDARD}.operators.plus"
    assert plus["definition"]["id"] == "pages/components/operators.py::StandardOperators.plus"
    assert plus["definition"]["ownerId"] == "pages/components/operators.py::StandardOperators"
    assert plus["definition"]["locator"]["automationId"] == "plusButton"
    assert plus["overridden"] is False
    assert [scope["path"] for scope in plus["scopes"]] == ["operators"]
    assert plus["window"]["kind"] == "window"
    assert plus["callerCount"] >= 1
    assert any(caller["from"].endswith("CalculatorModePage.add") for caller in plus["callers"])

    intents = by_path(page["intents"])
    add = intents["add"]
    assert add["origin"] == "inherited"
    assert add["declaredBy"] == "pages/calculator.py::CalculatorModePage"
    assert add["signature"] == "add(first: int, second: int) -> None"
    assert [parameter["name"] for parameter in add["parameters"]] == ["first", "second"]
    assert [parameter["annotation"] for parameter in add["parameters"]] == ["int", "int"]
    assert add["summary"]
    assert intents["number_pad.enter"]["origin"] == "mounted"
    assert intents["number_pad.enter"]["declaredBy"].endswith("::NumberPad")

    window = page["window"]
    assert window["declaredOn"] == "pages/calculator.py::CalculatorWindow"
    assert window["inherited"] is True
    assert window["source"]["file"] == "pages/calculator.py"

    mounts = by_path(page["mounts"])
    assert set(mounts) == {"navigation", "number_pad", "operators", "display_controls"}
    assert mounts["operators"]["componentId"].endswith("::StandardOperators")
    assert (
        mounts["operators"]["rootOverride"] is None
        if "rootOverride" in mounts["operators"]
        else True
    )
    assert page["counts"]["selectors"] == len(page["selectors"])


def test_find_automation_id_points_at_the_reusable_binding(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, document = run_json(capsys, CALCULATOR, "find", "--automation-id", "plusButton")
    assert code == 0
    assert document["command"] == "find" and document["status"] == "ok"
    assert document["complete"] is True and document["totalHits"] == 1
    (hit,) = document["results"]
    assert hit["kind"] == "selector"
    assert hit["id"] == "pages/components/operators.py::StandardOperators.plus"
    assert hit["display"] == "StandardOperators.plus"
    assert hit["match"] == "exact"
    assert hit["why"][0]["field"] == "locator.automationId"
    assert hit["why"][0]["matchType"] == "exact" and hit["why"][0]["value"] == "plusButton"
    assert hit["definition"]["elementType"] == "Button"
    assert hit["definition"]["locator"]["automationId"] == "plusButton"
    targets = {binding["target"] for binding in hit["bindings"]}
    assert f"{STANDARD}.operators.plus" in targets
    assert "pages/scientific.py::ScientificPage.operators.plus" in targets
    assert hit["bindingCount"] == len(hit["bindings"]) == len(targets)
    assert hit["bindingsTruncated"] is False
    assert all(binding["origin"] == "mounted" for binding in hit["bindings"])
    assert hit["callerCount"] >= 1


def test_wpf_mounts_show_their_own_root_scope(capsys: pytest.CaptureFixture[str]) -> None:
    code, document = run_json(capsys, WPF_FIXTURE, "describe", "pages.py::FixturePage")
    assert code == 0
    (page,) = document["results"]
    selectors = by_path(page["selectors"])
    left, right = selectors["left.suggestion"], selectors["right.suggestion"]
    assert (
        left["definition"]["id"]
        == right["definition"]["id"]
        == "pages.py::SuggestionBox.suggestion"
    )
    assert left["scopes"][0]["locator"]["automationId"] == "SuggestionLeft"
    assert left["scopes"][0]["override"] is None
    assert right["scopes"][0]["locator"]["automationId"] == "SuggestionRight"
    assert right["scopes"][0]["override"]["file"] == "pages.py"
    assert right["scopes"][0]["text"] == 'Element[AutomationId="SuggestionRight"]'

    root = selectors["right.root"]
    assert root["origin"] == "override" and root["overridden"] is True
    assert root["definition"]["id"] == "pages.py::SuggestionBox.root"
    assert root["definition"]["locator"]["automationId"] == "SuggestionLeft"
    assert root["locator"]["automationId"] == "SuggestionRight"
    assert selectors["left.root"]["overridden"] is False

    mounts = by_path(page["mounts"])
    assert mounts["right"]["rootOverride"]["file"] == "pages.py"
    assert "rootOverride" not in mounts["left"]
    assert mounts["right"]["effectiveRoot"]["locator"]["automationId"] == "SuggestionRight"
    assert mounts["left"]["effectiveRoot"]["locator"]["automationId"] == "SuggestionLeft"

    code, out, _ = run(capsys, WPF_FIXTURE, "describe", "pages.py::FixturePage")
    assert code == 0
    right_line = next(line for line in out.splitlines() if "scope right" in line)
    assert 'Element[AutomationId="SuggestionRight"]' in right_line
    assert "mount override at pages.py:12" in right_line
    left_line = next(line for line in out.splitlines() if "scope left" in line)
    assert 'Element[AutomationId="SuggestionLeft"]' in left_line
    assert "override" not in left_line


def test_find_matches_the_effective_locator_of_a_mount_override(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, document = run_json(capsys, WPF_FIXTURE, "find", "--automation-id", "SuggestionRight")
    assert code == 0
    (hit,) = document["results"]
    assert hit["id"] == "pages.py::SuggestionBox.root"
    why = hit["why"][0]
    assert why["scope"] == "effective" and why["target"] == "pages.py::FixturePage.right.root"
    left = run_json(capsys, WPF_FIXTURE, "find", "--automation-id", "SuggestionLeft")[1]
    assert left["results"][0]["why"][0]["scope"] == "declared"


def test_describe_a_component_lists_relative_paths_and_who_mounts_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, document = run_json(capsys, WPF_FIXTURE, "describe", "SuggestionBox")
    assert code == 0
    (component,) = document["results"]
    assert component["kind"] == "component"
    assert sorted(by_path(component["selectors"])) == ["root", "suggestion"]
    assert component["window"] is None
    assert [site["target"] for site in component["mountedBy"]] == [
        "pages.py::FixturePage.left",
        "pages.py::FixturePage.right",
    ]
    assert component["mountedBy"][1]["rootOverride"]["file"] == "pages.py"


# -- targets --------------------------------------------------------------------------------------

TWO_HOMES = {
    "a/pages.py": """
        from wintestkit import Button, Page, Window

        class Home(Page):
            window = Window("Name", "A")
            first = Button("AutomationId", "firstA")
        """,
    "b/pages.py": """
        from wintestkit import Button, Page, Window

        class Home(Page):
            window = Window("Name", "B")
            second = Button("AutomationId", "secondB")

        class Settings(Page):
            apply = Button("AutomationId", "apply")
        """,
}


def test_equal_class_names_need_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, TWO_HOMES)
    code, document = run_json(capsys, tmp_path, "describe", "Home")
    assert code == 2 and document["status"] == "error"
    assert document["error"]["code"] == "ambiguous-target"
    assert document["choices"] == ["a/pages.py::Home", "b/pages.py::Home"]
    code, _, err = run(capsys, tmp_path, "describe", "Home")
    assert code == 2
    assert "a/pages.py::Home" in err and "b/pages.py::Home" in err

    code, document = run_json(capsys, tmp_path, "describe", "b/pages.py::Home")
    assert code == 0
    (page,) = document["results"]
    assert page["id"] == "b/pages.py::Home"
    assert sorted(by_path(page["selectors"])) == ["second", "window"]
    code, document = run_json(
        capsys, tmp_path, "describe", "a\\pages.py::Home"
    )  # Windows separators
    assert code == 0 and document["results"][0]["id"] == "a/pages.py::Home"
    code, document = run_json(
        capsys, tmp_path, "describe", str(tmp_path / "a" / "pages.py") + "::Home"
    )
    assert code == 0 and document["results"][0]["id"] == "a/pages.py::Home"
    # A name only one file defines needs no file.
    code, document = run_json(capsys, tmp_path, "describe", "Settings")
    assert code == 0 and document["results"][0]["id"] == "b/pages.py::Settings"


@pytest.mark.parametrize(
    "target",
    [
        "",
        "   ",
        "::Home",
        "a/pages.py::",
        "a/pages.py::Ho me",
        "../x.py::Home",
        "a/pages.py",
        "1abc",
    ],
)
def test_malformed_targets_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], target: str
) -> None:
    write_project(tmp_path, TWO_HOMES)
    code, document = run_json(capsys, tmp_path, "describe", target)
    assert code == 2
    assert document["status"] == "error" and document["error"]["code"] == "malformed-target"
    code, out, err = run(capsys, tmp_path, "describe", target)
    assert code == 2 and out == "" and err.startswith("wtk: ")


def test_unknown_and_member_targets_explain_what_to_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, TWO_HOMES)
    code, document = run_json(capsys, tmp_path, "describe", "b/pages.py::Setings")
    assert code == 2 and document["error"]["code"] == "target-not-found"
    assert "b/pages.py::Settings" in document["choices"]
    code, document = run_json(capsys, tmp_path, "describe", "b/pages.py::Settings.apply")
    assert code == 2 and document["error"]["code"] == "not-a-page"
    assert "b/pages.py::Settings" in document["error"]["message"]


def test_resolve_page_is_a_plain_function(tmp_path: Path) -> None:
    write_project(tmp_path, TWO_HOMES)
    inventory = build_inventory(tmp_path)
    assert resolve_page(inventory, "a/pages.py::Home").id == "a/pages.py::Home"
    with pytest.raises(QueryError) as caught:
        resolve_page(inventory, "Home")
    assert caught.value.code == "ambiguous-target" and len(caught.value.choices) == 2
    assert describe(inventory, "Settings")["id"] == "b/pages.py::Settings"


# -- find: scope, ranking, filters ----------------------------------------------------------------

SHARED = {
    "pages/shared.py": """
        from wintestkit import Button, Element, Page

        class Keypad(Page):
            root = Element("AutomationId", "Keypad")
            plus = Button("AutomationId", "plusKey")

            def press(self, key: str) -> None:
                '''Press one key.'''
                self.plus.click()
        """,
    "pages/screens.py": """
        from pages.shared import Keypad
        from wintestkit import Button, Page, Window

        class ScreenA(Page):
            window = Window("Name", "A")
            keypad = Keypad()
            only_a = Button("AutomationId", "onlyA")

        class ScreenB(Page):
            window = Window("Name", "B")
            keypad = Keypad()
            only_b = Button("AutomationId", "onlyB")
        """,
}


def test_page_and_component_filters_constrain_the_bindings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, SHARED)
    _, everything = run_json(capsys, tmp_path, "find", "plus", "--kind", "selector")
    (hit,) = everything["results"]
    assert hit["bindingCount"] == 2
    assert {b["pageId"] for b in hit["bindings"]} == {
        "pages/screens.py::ScreenA",
        "pages/screens.py::ScreenB",
    }

    _, scoped = run_json(
        capsys, tmp_path, "find", "plus", "--page", "ScreenA", "--kind", "selector"
    )
    (hit,) = scoped["results"]
    assert hit["bindingCount"] == 1
    assert [b["target"] for b in hit["bindings"]] == ["pages/screens.py::ScreenA.keypad.plus"]
    assert scoped["scope"] == {"page": "pages/screens.py::ScreenA", "component": None}

    # A definition the page does not reach disappears, not just its bindings.
    _, other = run_json(capsys, tmp_path, "find", "onlyB", "--page", "pages/screens.py::ScreenA")
    assert other["status"] == "empty" and other["results"] == []
    _, own = run_json(capsys, tmp_path, "find", "onlyB", "--page", "pages/screens.py::ScreenB")
    assert [h["id"] for h in own["results"]] == ["pages/screens.py::ScreenB.only_b"]

    _, through = run_json(capsys, tmp_path, "find", "--component", "Keypad", "--kind", "selector")
    assert {h["name"] for h in through["results"]} == {"root", "plus"}
    assert all(h["bindingCount"] == 2 for h in through["results"])
    assert all(".keypad." in b["target"] for h in through["results"] for b in h["bindings"])
    _, both = run_json(
        capsys, tmp_path, "find", "--component", "Keypad", "--page", "ScreenB", "--kind", "selector"
    )
    assert all(h["bindingCount"] == 1 for h in both["results"])
    assert {b["pageId"] for h in both["results"] for b in h["bindings"]} == {
        "pages/screens.py::ScreenB"
    }
    # Pages, flows and unrelated selectors fall outside a component scope.
    _, outside = run_json(capsys, tmp_path, "find", "--component", "Keypad")
    assert {h["kind"] for h in outside["results"]} <= {"selector", "component", "intent"}
    assert "pages/screens.py::ScreenA.only_a" not in {h["id"] for h in outside["results"]}

    code, document = run_json(capsys, tmp_path, "find", "plus", "--page", "Keypad")
    assert code == 2 and document["error"]["code"] == "not-a-page"
    code, document = run_json(capsys, tmp_path, "find", "plus", "--component", "ScreenA")
    assert code == 2 and document["error"]["code"] == "not-a-component"
    code, document = run_json(capsys, tmp_path, "find", "plus", "--page", "Nope")
    assert code == 2 and document["error"]["code"] == "target-not-found"
    code, document = run_json(capsys, tmp_path, "find", "plus", "--page", "bad target")
    assert code == 2 and document["error"]["code"] == "malformed-target"
    assert "--page" in document["error"]["message"]


def test_methods_are_found_with_their_paths_and_callers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, SHARED)
    _, document = run_json(capsys, tmp_path, "find", "--intent")
    (hit,) = document["results"]
    assert hit["kind"] == "intent" and hit["name"] == "press"
    assert hit["definition"]["signature"] == "press(key: str) -> None"
    assert [b["path"] for b in hit["bindings"]] == ["keypad.press", "keypad.press"]
    _, document = run_json(capsys, tmp_path, "find", "press one", "--intent")
    assert document["results"][0]["why"][0]["field"] == "summary"
    _, document = run_json(capsys, tmp_path, "find", "plus", "--intent")
    assert document["results"] == []


def test_ranking_is_exact_then_token_then_substring_with_stable_ties(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages/rank.py": """
                from wintestkit import Button, Page, Window

                class RankPage(Page):
                    window = Window()
                    lookup = Button("AutomationId", "x2")
                    ok_button = Button("AutomationId", "x1")
                    again = Button("AutomationId", "OkAgain")
                    ok = Button("AutomationId", "x3")
                """,
            "pages/rank2.py": """
                from wintestkit import Button, Page

                class OtherPage(Page):
                    ok = Button("AutomationId", "x4")
                """,
        },
    )
    outputs: list[str] = []
    for _ in range(2):
        code, out, _ = run(capsys, tmp_path, "find", "ok", "--json")
        assert code == 0
        outputs.append(out)
    assert outputs[0] == outputs[1], "same project, same answer"
    document = json.loads(outputs[0])
    ranked = [(h["name"], h["match"]) for h in document["results"]]
    assert ranked == [
        ("ok", "exact"),  # pages/rank.py: file, then range
        ("ok", "exact"),  # pages/rank2.py
        ("ok_button", "token"),  # declared before ``again`` (range order breaks the tie)
        ("again", "token"),  # automation id OkAgain has the word ok
        ("lookup", "substring"),
    ]
    assert [h["id"] for h in document["results"][:2]] == [
        "pages/rank.py::RankPage.ok",
        "pages/rank2.py::OtherPage.ok",
    ]
    assert document["results"][3]["why"][0]["field"] == "locator.automationId"
    assert document["results"][3]["why"][0]["value"] == "OkAgain"
    # An AutomationId given as a filter is the whole one.
    _, document = run_json(capsys, tmp_path, "find", "--automation-id", "OkAgain")
    assert [(h["name"], h["match"]) for h in document["results"]] == [("again", "exact")]
    _, document = run_json(capsys, tmp_path, "find", "--automation-id", "Ok")
    assert document["results"] == []


def test_filters_compose_with_and(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_project(
        tmp_path,
        {
            "pages/forms.py": """
                from wintestkit import Button, Page, Text, Window

                class FormPage(Page):
                    window = Window("Name", "Orders")
                    save = Button("Name", "Save order")
                    save_label = Text("Name", "Save order")
                    cancel = Button("AutomationId", "cancelButton", ["Name"], ["Cancel"])
                """,
        },
    )
    _, found = run_json(capsys, tmp_path, "find", "--name", "Save order")
    assert {h["name"] for h in found["results"]} == {"save", "save_label"}
    _, found = run_json(capsys, tmp_path, "find", "--name", "Save order", "--type", "button")
    assert [h["name"] for h in found["results"]] == ["save"]
    _, found = run_json(capsys, tmp_path, "find", "label", "--name", "Save order")
    assert [h["name"] for h in found["results"]] == ["save_label"]
    _, found = run_json(capsys, tmp_path, "find", "--type", "Window")
    assert [h["name"] for h in found["results"]] == ["window"]
    _, found = run_json(capsys, tmp_path, "find", "--name", "Orders", "--type", "Window")
    assert [h["name"] for h in found["results"]] == ["window"]  # the window title is its Name
    _, found = run_json(capsys, tmp_path, "find", "orders", "--kind", "page")
    assert [h["kind"] for h in found["results"]] == ["page"]  # found through its window title
    code, found = run_json(capsys, tmp_path, "find", "--name", "x", "--kind", "intent")
    assert code == 2 and found["error"]["code"] == "usage"


def test_limit_truncates_with_a_total(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_project(tmp_path, SHARED)
    code, document = run_json(capsys, tmp_path, "find", "a", "--limit", "2")
    assert code == 0
    assert len(document["results"]) == 2 and document["totalHits"] > 2
    assert document["status"] == "partial" and document["complete"] is False
    assert document["truncated"] == {"reason": "limit", "limit": 2, "total": document["totalHits"]}
    code, document = run_json(capsys, tmp_path, "find", "plus", "--max-bindings", "1")
    hit = document["results"][0]
    assert len(hit["bindings"]) == 1 and hit["bindingCount"] == 2 and hit["bindingsTruncated"]
    code, document = run_json(capsys, tmp_path, "find", "plus", "--limit", "0")
    assert code == 2 and document["error"]["code"] == "usage"


def test_flows_and_components_and_pages_are_searched(capsys: pytest.CaptureFixture[str]) -> None:
    _, document = run_json(capsys, CALCULATOR, "find", "open page", "--kind", "flow")
    (hit,) = document["results"]
    assert hit["kind"] == "flow" and hit["id"] == "flows/navigation.py::open_page"
    assert hit["definition"]["signature"].startswith("open_page(app: App, page_type")
    _, document = run_json(capsys, CALCULATOR, "find", "operators", "--kind", "component")
    assert [h["id"] for h in document["results"]] == [
        "pages/components/operators.py::StandardOperators"
    ]
    component = document["results"][0]
    assert component["bindingCount"] == len(component["bindings"]) >= 3
    _, document = run_json(capsys, CALCULATOR, "find", "ScientificPage", "--kind", "page")
    assert document["results"][0]["id"] == "pages/scientific.py::ScientificPage"
    assert document["results"][0]["match"] == "exact"
    # A member name ranks above a word appearing only in a summary.
    _, document = run_json(capsys, CALCULATOR, "find", "scientific", "--kind", "page")
    assert [h["id"] for h in document["results"]][:2] == [
        "pages/scientific.py::ScientificPage",
        "pages/calculator.py::CalculatorModePage",
    ]
    _, document = run_json(capsys, CALCULATOR, "find", "number_pad.enter")
    assert document["results"][0]["kind"] == "intent" and document["results"][0]["match"] == "exact"
    _, document = run_json(capsys, CALCULATOR, "find", "--page", STANDARD, "--kind", "page")
    assert [h["id"] for h in document["results"]] == [STANDARD]


# -- empty, none, partial -------------------------------------------------------------------------


def test_nothing_to_search_for_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, SHARED)
    for args in (["find"], ["find", ""], ["find", "   "]):
        code, document = run_json(capsys, tmp_path, *args)
        assert code == 2
        assert document["status"] == "error" and document["error"]["code"] == "usage"
        assert "Nothing to search for" in document["error"]["message"]
        code, out, err = run(capsys, tmp_path, *args)
        assert code == 2 and out == "" and "Nothing to search for" in err
    code, document = run_json(capsys, tmp_path, "find", "--kind", "bogus")
    assert code == 2 and "Unknown kind" in document["error"]["message"]


def test_no_hits_exit_0_with_status_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(tmp_path, SHARED)
    code, document = run_json(capsys, tmp_path, "find", "nothingLikeThis")
    assert code == 0
    assert document["status"] == "empty" and document["complete"] is True
    assert document["results"] == [] and document["totalHits"] == 0
    code, out, _ = run(capsys, tmp_path, "find", "nothingLikeThis")
    assert code == 0 and out.strip() == "No matches."


def test_unreadable_files_make_the_answer_partial_never_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            **SHARED,
            "pages/broken.py": "from wintestkit import Page\n\nclass Broken(Page:\n    pass\n",
        },
    )
    code, document = run_json(capsys, tmp_path, "find", "plus")
    assert code == 0
    assert document["status"] == "partial" and document["complete"] is False
    assert [h["name"] for h in document["results"]] == ["plus"]
    assert any(
        d["code"] == "parse-error" and d["file"] == "pages/broken.py"
        for d in document["diagnostics"]
    )

    code, document = run_json(capsys, tmp_path, "find", "missingControl")
    assert code == 0
    assert document["results"] == []
    assert document["status"] == "partial" and document["complete"] is False
    code, out, _ = run(capsys, tmp_path, "find", "missingControl")
    assert code == 0
    assert "incomplete" in out and "pages/broken.py" in out

    code, document = run_json(capsys, tmp_path, "describe", "pages/screens.py::ScreenA")
    assert code == 0 and document["status"] == "partial" and document["complete"] is False
    code, document = run_json(capsys, tmp_path, "describe", "pages/broken.py::Broken")
    assert code == 2 and document["error"]["code"] == "target-not-found"
    assert "may still exist" in document["error"]["message"]
    assert any(d["code"] == "parse-error" for d in document["diagnostics"])


# -- offline --------------------------------------------------------------------------------------


def test_nothing_is_imported_or_executed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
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

                class Poison(Page):
                    window = Window("Name", "Poison")
                    ok = Button("AutomationId", "ok")
                    factory = Button("AutomationId", boom())

                    @property
                    def shown(self) -> str:
                        return boom()

                    def action(self, value: int = boom()) -> None:
                        '''Does the thing.'''

                raise RuntimeError("importing this module is an error")
                """,
        },
    )
    before = set(sys.modules)
    code, document = run_json(capsys, tmp_path, "describe", "pages/poison.py::Poison")
    assert code == 0
    (page,) = document["results"]
    assert {"ok", "factory", "window"} <= set(by_path(page["selectors"]))
    assert by_path(page["selectors"])["factory"]["dynamic"] is True
    assert by_path(page["intents"])["action"]["signature"] == "action(value: int = boom()) -> None"
    code, found = run_json(capsys, tmp_path, "find", "action")
    assert code == 0 and found["results"][0]["kind"] == "intent"
    code, found = run_json(capsys, tmp_path, "find", "--automation-id", "ok")
    assert code == 0 and found["results"][0]["name"] == "ok"
    run(capsys, tmp_path, "describe", "Poison")
    run(capsys, tmp_path, "find", "ok")
    assert not sentinel.exists()
    assert "poison_marker" not in sys.modules
    assert not {
        name for name in set(sys.modules) - before if name.startswith(("pages", "conftest"))
    }


# -- text and help --------------------------------------------------------------------------------


def test_text_output_is_grouped_and_has_locations(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(capsys, CALCULATOR, "describe", STANDARD)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert lines[0].startswith(f"{STANDARD}  (page)  pages/standard.py:6")
    headings = [line for line in lines if line and not line.startswith(" ")]
    order = [
        next(i for i, line in enumerate(headings) if line.startswith(name))
        for name in ("Window", "Selectors", "Methods", "Mounts")
    ]
    assert order == sorted(order)
    assert any(
        line.startswith('  operators.plus  Button[AutomationId="plusButton"]  [mounted]')
        for line in lines
    )
    assert any(
        "declared on StandardOperators.plus (pages/components/operators.py:13)" in line
        for line in lines
    )
    assert any(
        line.startswith("  add(first: int, second: int) -> None  [inherited]") for line in lines
    )
    assert any("declared on CalculatorModePage (pages/calculator.py:30)" in line for line in lines)

    code, out, _ = run(capsys, CALCULATOR, "find", "--automation-id", "plusButton")
    assert code == 0
    assert out.splitlines()[0] == "1 match"
    assert 'StandardOperators.plus  Button[AutomationId="plusButton"]' in out
    assert f"{STANDARD}.operators.plus" in out
    assert "pages/components/operators.py:13" in out


def test_help_says_offline_and_imports_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert main(["--help"]) == 0
    overview = capsys.readouterr().out
    for command in ("describe", "find"):
        line = next(item for item in overview.splitlines() if item.strip().startswith(command))
        assert "offline" in line and "imports nothing" in line
    for command, mentions in (
        ("describe", ["FILE::Page", "Offline", "No project code is imported", "status 2"]),
        (
            "find",
            [
                "--automation-id",
                "--page",
                "--component",
                "--intent",
                "--limit",
                "Offline",
                "No project code is imported",
                "empty",
                "partial",
                "status 2",
                "exact",
                "substring",
            ],
        ),
    ):
        assert main([command, "--help"]) == 0
        text = capsys.readouterr().out
        for needle in mentions:
            assert needle in text, f"{command} --help lacks {needle!r}"


def test_the_query_functions_work_without_the_cli(tmp_path: Path) -> None:
    write_project(tmp_path, SHARED)
    inventory = build_inventory(tmp_path)
    result = find(inventory, FindQuery(text="plus", page="ScreenA", kinds=("selector",)))
    assert result.total == 1 and result.truncated is None
    (hit,) = result.hits
    assert hit.to_dict()["bindings"][0]["target"] == "pages/screens.py::ScreenA.keypad.plus"
    with pytest.raises(QueryError) as caught:
        find(inventory, FindQuery())
    assert caught.value.code == "usage"
    once = json.dumps(describe(inventory, "ScreenA"), sort_keys=True)
    assert once == json.dumps(describe(inventory, "ScreenA"), sort_keys=True)


def test_dynamic_values_do_not_prove_absence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages/dynamic.py": """
        from wintestkit import Page, Element
        ID = "known"
        ID = make_id()
        class Dynamic(Page):
            field = Element("AutomationId", ID)
            label = Element("Name", f"{ID}")
    """
        },
    )
    _, doc = run_json(capsys, tmp_path, "find", "known")
    assert doc["status"] == "partial" and not doc["complete"] and not doc["results"]
    assert any("AutomationId" in d["message"] for d in doc["diagnostics"])
    _, doc = run_json(capsys, tmp_path, "describe", "pages/dynamic.py::Dynamic")
    assert not doc["complete"]
    assert by_path(doc["results"][0]["selectors"])["field"]["evidence"] == "unresolved"


def test_dynamic_name_does_not_affect_id_filter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages/dynamic.py": """
        from wintestkit import Page, Element
        NAME = get_name()
        class Dynamic(Page):
            field = Element("Name", NAME)
    """
        },
    )
    _, doc = run_json(capsys, tmp_path, "find", "--automation-id", "missing")
    assert doc["status"] == "empty" and doc["complete"]
    _, doc = run_json(capsys, tmp_path, "find", "--name", "known")
    assert doc["status"] == "partial" and not doc["complete"]
    _, doc = run_json(capsys, tmp_path, "duplicates")
    assert doc["status"] == "partial" and doc["exclusions"]
    _, doc = run_json(capsys, tmp_path, "lint")
    assert doc["status"] == "partial" and doc["exclusions"]


def test_computed_values_resolve_and_reassignments_stay_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "constants.py": 'IMPORTED = "remote"\n',
            "pages.py": """
from wintestkit import Page, Element
from constants import IMPORTED
import constants as const
ID = "known"
CHANGING = "first"
CHANGING = "second"
class Home(Page):
    VALUE = "class-value"
    field = Element("AutomationId", ID)
    imported = Element("AutomationId", IMPORTED)
    imported_attribute = Element("AutomationId", const.IMPORTED)
    class_value = Element("Name", Home.VALUE)
    self_value = Element("Name", self.VALUE)
    combined = Element("Name", f"hello {ID}" + "!")
    unknown = Element("Name", CHANGING)
""",
        },
    )
    _, doc = run_json(capsys, tmp_path, "find", "known")
    assert {h["name"] for h in doc["results"]} >= {"field", "combined"}
    _, doc = run_json(capsys, tmp_path, "find", "--automation-id", "zzz")
    assert doc["complete"] and doc["status"] == "empty"
    _, doc = run_json(capsys, tmp_path, "describe", "pages.py::Home")
    selectors = by_path(doc["results"][0]["selectors"])
    assert selectors["field"]["locator"]["automationId"] == "known"
    assert selectors["imported"]["locator"]["automationId"] == "remote"
    assert selectors["imported_attribute"]["locator"]["automationId"] == "remote"
    assert selectors["class_value"]["locator"]["name"] == "class-value"
    assert selectors["self_value"]["locator"]["name"] == "class-value"
    assert selectors["combined"]["locator"]["name"] == "hello known!"
    assert selectors["unknown"]["dynamic"]
    _, doc = run_json(capsys, tmp_path, "find", "--name", "unknown-value")
    diagnostics = [d for d in doc["diagnostics"] if d["code"] == "dynamic-locator"]
    assert not doc["complete"] and len(diagnostics) == 1
    assert "Name is computed" in diagnostics[0]["message"]


def test_multiword_query_ranks_name_and_keeps_zero_word_query_empty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": '''
from wintestkit import Page
class Home(Page):
    def add(self):
        """Calculate a result."""
    def unrelated(self):
        """Add an entry."""
'''
        },
    )
    _, doc = run_json(capsys, tmp_path, "find", "add two numbers")
    assert doc["results"][0]["name"] == "add"
    assert doc["results"][0]["match"] == "partial-words"
    _, doc = run_json(capsys, tmp_path, "find", "unmatched words here")
    assert doc["results"] == [] and doc["status"] == "empty"


def test_mixed_property_list_preserves_known_value_and_filters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
NAME = get_name()
class Home(Page):
    field = Element(["AutomationId", "Name"], ["known", NAME])
"""
        },
    )
    _, doc = run_json(capsys, tmp_path, "find", "--automation-id", "known")
    assert doc["complete"] and [h["name"] for h in doc["results"]] == ["field"]
    _, doc = run_json(capsys, tmp_path, "find", "--automation-id", "known", "--name", "missing")
    assert not doc["complete"] and doc["status"] == "partial"
    assert len([d for d in doc["diagnostics"] if d["code"] == "dynamic-locator"]) == 1


def test_resolved_constant_duplicates_and_usages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
ID = "same"
class Home(Page):
    first = Element("AutomationId", ID)
    second = Element("AutomationId", "same")
"""
        },
    )
    _, doc = run_json(capsys, tmp_path, "duplicates")
    assert doc["complete"] and len(doc["results"]) == 1
    _, doc = run_json(capsys, tmp_path, "lint")
    assert doc["complete"] and any(item["ruleId"] == "WTK101" for item in doc["results"])
    _, doc = run_json(capsys, tmp_path, "usages", "pages.py::Home.first")
    assert doc["complete"] and doc["target"]["evidence"] == "candidate"


def test_computed_or_rebound_module_names_stay_unknown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_project(
        tmp_path,
        {
            "pages.py": """
from wintestkit import Page, Element
ID = "first"
if condition:
    ID = "second"
VALUE = "first"
(VALUE := "second")
class Home(Page):
    field = Element("AutomationId", ID)
    label = Element("Name", VALUE)
"""
        },
    )
    _, doc = run_json(capsys, tmp_path, "find", "--automation-id", "first")
    assert doc["status"] == "partial" and not doc["results"]
    assert len([d for d in doc["diagnostics"] if d["code"] == "dynamic-locator"]) == 1
    _, doc = run_json(capsys, tmp_path, "find", "--name", "first")
    assert doc["status"] == "partial" and not doc["results"]


def test_a_list_cut_by_the_limit_is_not_called_incomplete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    buttons = "\n".join(f'    b{i} = Button("AutomationId", "p{i}_i{9 - i}")' for i in range(9))
    write_project(
        tmp_path,
        {"pages/many.py": f"from wintestkit import Button, Page\n\nclass Many(Page):\n{buttons}\n"},
    )
    code, out, _ = run(capsys, tmp_path, "find", "--type", "Button", "--limit", "2")
    assert code == 0 and out.startswith("9 matches")
    assert "Showing the first 2 of 9 matches. Use --limit to see more" in out
    assert "Incomplete" not in out
    # p7_i2 has the same words as p2_i7, but it is another AutomationId.
    code, out, _ = run(capsys, tmp_path, "find", "--automation-id", "P7_i2")
    assert out.startswith("1 match") and "b7" in out
