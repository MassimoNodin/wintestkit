"""Unit tests for static discovery over generated project trees."""

import time
from pathlib import Path
from textwrap import dedent
from typing import Any

from wintestkit.discovery import discover, discover_file


def write(root: Path, rel: str, source: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source).lstrip("\n"), encoding="utf-8")
    return path


def ids(entries: Any) -> list[str]:
    return [e.id for e in entries]


def pos(entry: Any) -> tuple[int, int, int, int]:
    r = entry.range
    return (r.start.line, r.start.character, r.end.line, r.end.character)


# -- tests ----------------------------------------------------------------------------------------


def test_legacy_screen_base_is_not_discovered(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/legacy.py",
        "from wintestkit import Screen, Element\n"
        "class Legacy(Screen):\n"
        "    button = Element('Name', 'Save')\n",
    )
    result = discover(tmp_path)
    assert result.errors == ()
    assert result.pages == ()


def test_function_class_method_and_async_tests(tmp_path: Path) -> None:
    write(
        tmp_path,
        "tests/test_things.py",
        """
        import pytest

        def helper():
            pass

        def test_plain():
            pass

        async def test_async():
            pass

        class TestGroup:
            def test_method(self):
                pass

            def not_a_test(self):
                pass

            class TestNested:
                def test_deep(self):
                    pass

        class TestWithInit:
            def __init__(self):
                pass

            def test_ignored(self):
                pass

        class Helper:
            def test_not_collected(self):
                pass

        class TestEmpty:
            def helper(self):
                pass
        """,
    )
    result = discover(tmp_path)
    assert ids(result.tests) == [
        "tests/test_things.py::test_plain",
        "tests/test_things.py::test_async",
        "tests/test_things.py::TestGroup",
        "tests/test_things.py::TestGroup::test_method",
        "tests/test_things.py::TestGroup::TestNested",
        "tests/test_things.py::TestGroup::TestNested::test_deep",
    ]
    by_id = {t.id: t for t in result.tests}
    assert by_id["tests/test_things.py::TestGroup"].kind == "class"
    assert by_id["tests/test_things.py::TestGroup"].parent is None
    method = by_id["tests/test_things.py::TestGroup::test_method"]
    assert (method.kind, method.parent) == ("function", "tests/test_things.py::TestGroup")
    nested = by_id["tests/test_things.py::TestGroup::TestNested"]
    assert nested.parent == "tests/test_things.py::TestGroup"
    assert (
        by_id["tests/test_things.py::test_plain"].file
        == (tmp_path / "tests/test_things.py").resolve().as_posix()
    )
    assert result.errors == ()
    assert result.root == tmp_path.resolve().as_posix()
    assert result.version == 1


def test_ranges_and_name_ranges(tmp_path: Path) -> None:
    write(
        tmp_path,
        "test_ranges.py",
        """
        import pytest

        @pytest.mark.slow
        @pytest.mark.parametrize("x", [1, 2])
        def test_decorated(x):
            assert x

        class TestK:
            def test_m(self):
                pass
        """,
    )
    result = discover(tmp_path)
    decorated = next(t for t in result.tests if t.name == "test_decorated")
    assert pos(decorated) == (2, 0, 5, 12)  # from the first decorator to the end of the body
    assert (decorated.name_range.start.line, decorated.name_range.start.character) == (4, 4)
    assert decorated.name_range.end.character == 4 + len("test_decorated")
    klass = next(t for t in result.tests if t.name == "TestK")
    assert klass.name_range.start.character == 6
    method = next(t for t in result.tests if t.name == "test_m")
    assert method.range.start.character == 4
    assert method.name_range.start.character == 8


def test_parametrized_tests_are_known_to_have_cases(tmp_path: Path) -> None:
    write(
        tmp_path,
        "test_cases.py",
        """
        import pytest

        @pytest.mark.slow
        @pytest.mark.parametrize("x", [1, 2])
        def test_cases(x):
            pass

        @pytest.mark.slow
        def test_plain():
            pass

        @pytest.mark.parametrize("x", [1, 2])
        class TestEach:
            def test_method(self, x):
                pass

        class TestOne:
            def test_only(self):
                pass
        """,
    )
    tests = {entry.name: entry.to_dict().get("parametrized") for entry in discover(tmp_path).tests}
    assert tests == {
        "test_cases": True,
        "test_plain": None,
        "TestEach": None,
        "test_method": True,
        "TestOne": None,
        "test_only": None,
    }


def test_async_def_name_range(tmp_path: Path) -> None:
    write(tmp_path, "test_a.py", "async def test_x():\n    pass\n")
    entry = discover(tmp_path).tests[0]
    assert entry.range.start.character == 0
    assert entry.name_range.start.character == len("async def ")


def test_non_test_files_are_not_scanned_for_tests(tmp_path: Path) -> None:
    write(tmp_path, "helpers.py", "def test_looks_like_one():\n    pass\n")
    write(tmp_path, "tests/conftest.py", "def test_nope():\n    pass\n")
    write(tmp_path, "suffix_test.py", "def test_yes():\n    pass\n")
    assert ids(discover(tmp_path).tests) == ["suffix_test.py::test_yes"]


def test_custom_python_files_classes_and_functions(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pyproject.toml",
        """
        [tool.pytest.ini_options]
        python_files = ["check_*.py"]
        python_classes = ["Check"]
        python_functions = "verify_*"
        """,
    )
    write(
        tmp_path,
        "check_login.py",
        """
        def verify_login():
            pass

        def test_ignored():
            pass

        class CheckGroup:
            def verify_one(self):
                pass

        class TestIgnored:
            def verify_two(self):
                pass
        """,
    )
    write(tmp_path, "test_default.py", "def test_x():\n    pass\n")
    assert ids(discover(tmp_path).tests) == [
        "check_login.py::verify_login",
        "check_login.py::CheckGroup",
        "check_login.py::CheckGroup::verify_one",
    ]


def test_python_files_can_be_a_space_separated_string(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pyproject.toml",
        '[tool.pytest.ini_options]\npython_files = "a_*.py b_*.py"\n',
    )
    write(tmp_path, "a_x.py", "def test_a():\n    pass\n")
    write(tmp_path, "b_y.py", "def test_b():\n    pass\n")
    write(tmp_path, "c_z.py", "def test_c():\n    pass\n")
    assert ids(discover(tmp_path).tests) == ["a_x.py::test_a", "b_y.py::test_b"]


def test_testpaths_restrict_tests_but_not_pages(tmp_path: Path) -> None:
    write(tmp_path, "pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    write(tmp_path, "tests/test_in.py", "def test_in():\n    pass\n")
    write(tmp_path, "other/test_out.py", "def test_out():\n    pass\n")
    write(
        tmp_path,
        "pages/main.py",
        "from wintestkit import Page\n\nclass Main(Page):\n    pass\n",
    )
    result = discover(tmp_path)
    assert ids(result.tests) == ["tests/test_in.py::test_in"]
    assert ids(result.pages) == ["pages/main.py::Main"]


def test_pytest_ini_is_honoured(tmp_path: Path) -> None:
    write(tmp_path, "pytest.ini", "[pytest]\npython_files = it_*.py\n")
    write(tmp_path, "it_works.py", "def test_x():\n    pass\n")
    write(tmp_path, "test_ignored.py", "def test_y():\n    pass\n")
    assert ids(discover(tmp_path).tests) == ["it_works.py::test_x"]


def test_excluded_directories(tmp_path: Path) -> None:
    for name in (
        ".venv",
        "venv",
        "env",
        ".git",
        "node_modules",
        "__pycache__",
        "build",
        "dist",
        ".tox",
        ".pytest_cache",
        ".pytest-trace-focused",
        ".custom",
        "site-packages",
    ):
        write(tmp_path, f"{name}/test_hidden.py", "def test_hidden():\n    pass\n")
    write(tmp_path, "pkg/.venv/test_deep.py", "def test_deep():\n    pass\n")
    write(tmp_path, "pkg/.custom/test_deep.py", "def test_deep():\n    pass\n")
    write(tmp_path, "wtk-report/test_report.py", "def test_report():\n    pass\n")
    write(tmp_path, "test_visible.py", "def test_visible():\n    pass\n")
    assert ids(discover(tmp_path).tests) == ["test_visible.py::test_visible"]


def test_hidden_directory_overrides_are_excluded(tmp_path: Path) -> None:
    result = discover(
        tmp_path,
        overrides={
            tmp_path / ".custom" / "test_hidden.py": "def test_hidden():\n    pass\n",
            tmp_path / "test_visible.py": "def test_visible():\n    pass\n",
        },
    )
    assert ids(result.tests) == ["test_visible.py::test_visible"]


def test_configured_report_dir_is_excluded(tmp_path: Path) -> None:
    write(tmp_path, "pyproject.toml", '[tool.wintestkit]\nreport_dir = "out/rep"\n')
    write(tmp_path, "out/rep/test_report.py", "def test_report():\n    pass\n")
    write(tmp_path, "out/test_keep.py", "def test_keep():\n    pass\n")
    assert ids(discover(tmp_path).tests) == ["out/test_keep.py::test_keep"]


def test_results_are_sorted_by_file_then_line(tmp_path: Path) -> None:
    write(tmp_path, "tests/test_b.py", "def test_two():\n    pass\n\ndef test_one():\n    pass\n")
    write(tmp_path, "tests/test_a.py", "def test_z():\n    pass\n")
    assert ids(discover(tmp_path).tests) == [
        "tests/test_a.py::test_z",
        "tests/test_b.py::test_two",
        "tests/test_b.py::test_one",
    ]


# -- pages --------------------------------------------------------------------------------------

MAIN_SCREEN = """
import re
from wintestkit import Element, Elements, Page, Window


class MainPage(Page):
    window = Window('Name', "WTK Demo")
    credentials = Element(['ControlType', 'Name'], ["Group", "Credentials"])
    username = Element(['ControlType', 'ClassName'], ["Edit", "TextBox"], within=credentials)
    sign_in: Element = Element(['ControlType', 'Name'], ["button", "Sign in"], timeout=5)
    items = Elements(['ControlType', 'Name'], ["ListItem", re.compile(r"^Item \\d+$", re.IGNORECASE | re.M)])
"""


def test_page_elements_and_locators(tmp_path: Path) -> None:
    write(tmp_path, "pages/main.py", MAIN_SCREEN)
    (page,) = discover(tmp_path).pages
    assert page.id == "pages/main.py::MainPage"
    assert page.name == "MainPage"
    assert page.qualname == "MainPage"
    assert page.bases == ("Page",)
    assert [e.name for e in page.elements] == [
        "window",
        "credentials",
        "username",
        "sign_in",
        "items",
    ]
    elements = {e.name: e for e in page.elements}

    window = elements["window"]
    assert window.kind == "window"
    assert window.id == "pages/main.py::MainPage.window"
    assert window.qualname == "MainPage.window"
    assert window.locator == {"window": {"title": "WTK Demo", "written": {"title": "Name"}}}
    assert window.dynamic is False

    assert elements["credentials"].kind == "element"
    group = {
        "controlType": "Group",
        "name": "Credentials",
        "written": {"controlType": "ControlType", "name": "Name"},
    }
    assert elements["credentials"].locator == group

    username = elements["username"]
    assert username.within_name == "credentials"
    assert username.locator == {
        "controlType": "Edit",
        "className": "TextBox",
        "within": group,
        "written": {"controlType": "ControlType", "className": "ClassName"},
    }
    assert username.dynamic is False

    sign_in = elements["sign_in"]  # AnnAssign; control type normalized; timeout ignored
    assert sign_in.locator == {
        "controlType": "Button",
        "name": "Sign in",
        "written": {"controlType": "ControlType", "name": "Name"},
    }
    assert sign_in.dynamic is False

    items = elements["items"]
    assert items.kind == "elements"
    assert items.locator == {
        "controlType": "ListItem",
        "name": {"regex": "^Item \\d+$", "flags": "im"},
        "written": {"controlType": "ControlType", "name": "Name"},
    }


def test_element_ranges(tmp_path: Path) -> None:
    write(tmp_path, "pages/main.py", MAIN_SCREEN)
    (page,) = discover(tmp_path).pages
    credentials = next(e for e in page.elements if e.name == "credentials")
    assert credentials.range.start.line == 6
    assert credentials.range.start.character == 4
    assert credentials.range.end.line == 6
    assert credentials.name_range.start.character == 4
    assert credentials.name_range.end.character == 4 + len("credentials")
    assert (page.range.start.line, page.name_range.start.character) == (4, 6)


def test_nested_within_chain_and_cycles(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/chain.py",
        """
        from wintestkit import Element, Page

        class Chain(Page):
            outer = Element(['ControlType', 'AutomationId'], ["Pane", "Outer"])
            middle = Element(['ControlType', 'Name'], ["Group", "Middle"], within=outer)
            inner = Element(['ControlType', 'Name'], ["Button", "Inner"], within=middle)
            loop_a = Element('Name', "A", within=loop_b)
            loop_b = Element('Name', "B", within=loop_a)
            missing = Element('Name', "M", within=nowhere)
        """,
    )
    (page,) = discover(tmp_path).pages
    elements = {e.name: e for e in page.elements}
    assert elements["inner"].locator == {
        "controlType": "Button",
        "name": "Inner",
        "within": {
            "controlType": "Group",
            "name": "Middle",
            "within": {
                "controlType": "Pane",
                "automationId": "Outer",
                "written": {"controlType": "ControlType", "automationId": "AutomationId"},
            },
            "written": {"controlType": "ControlType", "name": "Name"},
        },
        "written": {"controlType": "ControlType", "name": "Name"},
    }
    assert elements["inner"].dynamic is False
    assert elements["inner"].within_name == "middle"
    assert elements["loop_a"].dynamic is True  # cycle: cannot be resolved statically
    assert elements["loop_b"].dynamic is True
    assert elements["missing"].dynamic is True
    assert elements["missing"].within_name == "nowhere"


def test_page_inheritance_across_files(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/base.py",
        """
        from wintestkit import Element, Page

        class BasePage(Page):
            header = Element(['ControlType', 'Name'], ["Group", "Header"])
        """,
    )
    write(
        tmp_path,
        "pages/child.py",
        """
        from pages.base import BasePage
        import wintestkit

        class ChildPage(BasePage):
            title = Element('ControlType', "Text", within=header)

        class Other(wintestkit.Page):
            pass

        class NotAPage:
            pass

        class Grandchild(ChildPage):
            pass
        """,
    )
    result = discover(tmp_path)
    assert ids(result.pages) == [
        "pages/base.py::BasePage",
        "pages/child.py::ChildPage",
        "pages/child.py::Other",
        "pages/child.py::Grandchild",
    ]
    child = next(s for s in result.pages if s.name == "ChildPage")
    assert child.bases == ("BasePage",)
    title = child.elements[0]
    assert title.within_name == "header"
    assert title.locator["within"] == {
        "controlType": "Group",
        "name": "Header",
        "written": {"controlType": "ControlType", "name": "Name"},
    }  # from the base class
    assert next(s for s in result.pages if s.name == "Other").bases == ("wintestkit.Page",)


def test_nested_page_classes_have_dotted_qualnames(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/nested.py",
        """
        from wintestkit import Element, Page

        class Outer:
            class Inner(Page):
                button = Element(['ControlType', 'Name'], ["Button", "Go"])
        """,
    )
    (page,) = discover(tmp_path).pages
    assert page.id == "pages/nested.py::Outer.Inner"
    assert page.qualname == "Outer.Inner"
    assert page.name == "Inner"
    assert page.elements[0].qualname == "Outer.Inner.button"


def test_dynamic_arguments(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/dyn.py",
        """
        from wintestkit import Element, Page

        NAME = "x"

        class Dyn(Page):
            by_variable = Element(['ControlType', 'Name'], ["Button", NAME])
            by_fstring = Element(['ControlType', 'Name'], ["Button", f"Item {NAME}"])
            by_call = Element(['ControlType', 'Name'], ["Button", make_name()])
            by_unpack = Element("ControlType", "Button", **OPTIONS)
            literal_none = Element(['ControlType', 'Name'], ["Button", None])
            negative = Element('ControlType', "Button", index=-1)
            regex_dynamic = Element(['ControlType', 'Name'], ["Button", re.compile(PATTERN)])
            regex_bad_flags = Element(['ControlType', 'Name'], ["Button", re.compile("a", FLAGS)])
            unknown_keyword = Element('ControlType', "Button", whatever=1)
        """,
    )
    (page,) = discover(tmp_path).pages
    elements = {e.name: e for e in page.elements}
    for name in (
        "by_variable",
        "by_fstring",
        "by_call",
        "literal_none",
        "regex_dynamic",
        "regex_bad_flags",
    ):
        assert elements[name].dynamic is True, name
        assert elements[name].locator == {}, name  # a pair that is not literal is dropped whole
    assert elements["by_unpack"].dynamic is True
    assert elements["by_unpack"].locator == {
        "controlType": "Button",
        "written": {"controlType": "ControlType"},
    }
    assert elements["negative"].locator == {
        "controlType": "Button",
        "index": -1,
        "written": {"controlType": "ControlType"},
    }
    assert elements["unknown_keyword"].dynamic is True


def test_removed_property_keywords_make_a_declaration_dynamic(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/old.py",
        """
        from wintestkit import Button, Element, Elements, Page, Window

        class Old(Page):
            window = Window(title="Orders", process="app.exe")
            save = Button(automation_id="Save")
            panel = Element(name="Panel", index=1)
            rows = Elements("ControlType", "ListItem", where={"HelpText": "x"})
            kept = Button("AutomationId", "Kept", index=2)
        """,
    )
    (page,) = discover(tmp_path).pages
    elements = {e.name: e for e in page.elements}
    assert elements["window"].dynamic is True
    assert elements["window"].locator == {"window": {"process": "app.exe"}}
    assert elements["save"].dynamic is True
    assert elements["save"].locator == {}
    assert elements["panel"].dynamic is True
    assert elements["panel"].locator == {"index": 1}
    assert elements["rows"].dynamic is True
    assert elements["rows"].locator == {
        "controlType": "ListItem",
        "written": {"controlType": "ControlType"},
    }
    assert elements["kept"].dynamic is False
    assert elements["kept"].locator == {
        "automationId": "Kept",
        "index": 2,
        "written": {"automationId": "AutomationId"},
    }


def test_regex_flag_forms(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/rx.py",
        """
        import re
        from re import compile
        from wintestkit import Element, Page

        class Rx(Page):
            a = Element('Name', re.compile("a"))
            b = Element('Name', re.compile("b", re.I))
            c = Element('Name', re.compile("c", re.IGNORECASE | re.MULTILINE | re.DOTALL | re.VERBOSE))
            d = Element('Name', re.compile("d", flags=re.S | re.A))
            e = Element('Name', compile("e", re.X))
            f = Element(['ClassName', 'ControlType'], [re.compile("f", re.U), "Edit"])
        """,
    )
    (page,) = discover(tmp_path).pages
    names = {
        e.name: e.locator["name"] if "name" in e.locator else e.locator["className"]
        for e in page.elements
    }
    assert names["a"] == {"regex": "a"}
    assert names["b"] == {"regex": "b", "flags": "i"}
    assert names["c"] == {"regex": "c", "flags": "imsx"}
    assert names["d"] == {"regex": "d", "flags": "s"}
    assert names["e"] == {"regex": "e", "flags": "x"}
    assert names["f"] == {"regex": "f"}
    assert all(not e.dynamic for e in page.elements)


def test_window_references(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/dialogs.py",
        """
        from wintestkit import Element, Page, Window

        class Dialogs(Page):
            window = Window('Name', "Main")
            dialog = Window('Name', "Dialog", index=1)
            inline = Element('Name', "Save", window=Window('ClassName', "#32770"))
            named = Element('Name', "Cancel", window=dialog)
            unknown = Element('Name', "X", window=somewhere.window)
            process = Window('AutomationId', "W", process="DemoApp.exe")
        """,
    )
    (page,) = discover(tmp_path).pages
    elements = {e.name: e for e in page.elements}
    dialog = {"title": "Dialog", "index": 1, "written": {"title": "Name"}}
    assert elements["dialog"].locator == {"window": dialog}
    assert elements["inline"].locator == {
        "name": "Save",
        "window": {"className": "#32770", "written": {"className": "ClassName"}},
        "written": {"name": "Name"},
    }
    assert elements["inline"].window_name is None
    assert elements["named"].window_name == "dialog"
    assert elements["named"].locator["window"] == dialog
    assert elements["unknown"].dynamic is True
    assert elements["process"].locator == {
        "window": {
            "process": "DemoApp.exe",
            "automationId": "W",
            "written": {"automationId": "AutomationId"},
        }
    }


def test_within_ignores_the_referenced_elements_window(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/w.py",
        """
        from wintestkit import Element, Page, Window

        class W(Page):
            group = Element(['ControlType', 'Name'], ["Group", "G"], window=Window('Name', "Other"))
            button = Element('ControlType', "Button", within=group)
        """,
    )
    (page,) = discover(tmp_path).pages
    button = next(e for e in page.elements if e.name == "button")
    assert button.locator == {
        "controlType": "Button",
        "within": {
            "controlType": "Group",
            "name": "G",
            "written": {"controlType": "ControlType", "name": "Name"},
        },
        "written": {"controlType": "ControlType"},
    }


def test_non_element_assignments_are_ignored(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/misc.py",
        """
        from wintestkit import Element, Page

        class Misc(Page):
            timeout = 5
            helper = make_helper()
            a = b = Element('Name', "multi")
            ok = Element('Name', "ok")

            def method(self):
                inner = Element('Name', "in function")
        """,
    )
    (page,) = discover(tmp_path).pages
    assert [e.name for e in page.elements] == ["ok"]


# -- errors, overrides, paths ---------------------------------------------------------------------


def test_syntax_errors_are_reported_and_do_not_stop_discovery(tmp_path: Path) -> None:
    write(tmp_path, "tests/test_ok.py", "def test_ok():\n    pass\n")
    write(tmp_path, "tests/test_broken.py", "def test_broken(:\n    pass\n")
    result = discover(tmp_path)
    assert ids(result.tests) == ["tests/test_ok.py::test_ok"]
    (error,) = result.errors
    assert error.file == (tmp_path / "tests/test_broken.py").resolve().as_posix()
    assert error.line == 0
    assert error.message


def test_syntax_error_line_is_zero_based(tmp_path: Path) -> None:
    write(tmp_path, "test_late.py", "def test_fine():\n    pass\n\nx = (\n")
    (error,) = discover(tmp_path).errors
    assert error.line >= 3 - 1


def test_invalid_utf8_is_an_error_not_a_crash(tmp_path: Path) -> None:
    (tmp_path / "test_bad.py").write_bytes(b"def test_x():\n    s = '\xff\xfe'\n")
    result = discover(tmp_path)
    assert len(result.errors) == 1
    assert "UTF-8" in result.errors[0].message


def test_utf8_bom_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "test_bom.py").write_bytes(b"\xef\xbb\xbfdef test_bom():\n    pass\n")
    result = discover(tmp_path)
    assert ids(result.tests) == ["test_bom.py::test_bom"]
    assert result.errors == ()


def test_overrides_win_over_disk_and_can_add_files(tmp_path: Path) -> None:
    on_disk = write(tmp_path, "test_disk.py", "def test_old():\n    pass\n")
    unsaved = tmp_path / "test_unsaved.py"
    result = discover(
        tmp_path,
        overrides={
            on_disk: "def test_new():\n    pass\n\ndef test_extra():\n    pass\n",
            unsaved: "def test_only_in_editor():\n    pass\n",
        },
    )
    assert ids(result.tests) == [
        "test_disk.py::test_new",
        "test_disk.py::test_extra",
        "test_unsaved.py::test_only_in_editor",
    ]


def test_override_with_a_syntax_error(tmp_path: Path) -> None:
    on_disk = write(tmp_path, "test_disk.py", "def test_old():\n    pass\n")
    result = discover(tmp_path, overrides={on_disk: "def test_new(:\n"})
    assert result.tests == ()
    assert len(result.errors) == 1


def test_paths_restrict_what_is_reported_but_not_inheritance(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/base.py",
        "from wintestkit import Page\n\nclass Base(Page):\n    pass\n",
    )
    child = write(
        tmp_path,
        "pages/child.py",
        "from pages.base import Base\n\nclass Child(Base):\n    pass\n",
    )
    write(tmp_path, "tests/test_a.py", "def test_a():\n    pass\n")
    result = discover(tmp_path, paths=[child])
    assert ids(result.pages) == ["pages/child.py::Child"]  # recognised through the unreported Base
    assert result.tests == ()
    folder = discover(tmp_path, paths=[tmp_path / "tests"])
    assert ids(folder.tests) == ["tests/test_a.py::test_a"]
    assert folder.pages == ()


def test_discover_file_analyses_one_file(tmp_path: Path) -> None:
    path = tmp_path / "tests" / "test_one.py"
    tests, pages, errors = discover_file(
        tmp_path,
        path,
        "from wintestkit import Element, Page\n"
        "class S(Page):\n"
        "    b = Element('Name', 'x')\n"
        "def test_a():\n"
        "    pass\n",
    )
    assert [t.id for t in tests] == ["tests/test_one.py::test_a"]
    assert [s.id for s in pages] == ["tests/test_one.py::S"]
    assert errors == []
    _, _, broken = discover_file(tmp_path, path, "def (:\n")
    assert len(broken) == 1


def test_utf16_columns_for_non_bmp_characters(tmp_path: Path) -> None:
    write(tmp_path, "test_emoji.py", 'x = "😀"; y = 1\n\ndef test_after_emoji():\n    pass\n')
    write(
        tmp_path,
        "pages.py",
        "from wintestkit import Element, Page\nclass S(Page):\n    e = Element('Name', \"😀\"); f = Element('Name', \"b\")\n",
    )
    result = discover(tmp_path)
    (page,) = result.pages
    first, second = page.elements
    assert first.range.start.character == 4
    # "    e = Element(name="😀"); " — the emoji counts as two UTF-16 code units
    assert (
        second.range.start.character
        == len("    e = Element('Name', \"😀\"); ".encode("utf-16-le")) // 2
    )


def test_line_boundaries_follow_python_not_str_splitlines(tmp_path: Path) -> None:
    # \x0c (form feed) is a str.splitlines() boundary but not a Python line boundary.
    (tmp_path / "test_ff.py").write_bytes(b"x = 1\x0c\ndef test_after_ff():\n    pass\n")
    (test,) = discover(tmp_path).tests
    assert test.range.start.line == 1


def test_performance_of_500_files(tmp_path: Path) -> None:
    sources: dict[Path, str] = {}
    for i in range(500):
        sources[tmp_path / "tests" / f"test_{i:03}.py"] = dedent(
            f"""
            from wintestkit import Element, Page

            class Page{i}(Page):
                a = Element(["ControlType", "Name"], ["Button", "A{i}"])
                b = Element("ControlType", "Edit", within=a)

            def test_one_{i}():
                pass

            class TestK{i}:
                def test_two(self):
                    pass
            """
        )
    # Analysis alone (contents in memory, so no file system noise such as antivirus scans of
    # freshly written files): the 500-file target is one second.
    started = time.perf_counter()
    result = discover(tmp_path, overrides=sources)
    analysis = time.perf_counter() - started
    assert len(result.tests) == 500 * 3
    assert len(result.pages) == 500
    assert analysis < 1.0, f"discovery of 500 files took {analysis:.2f}s"

    for path, text in sources.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    discover(tmp_path)  # fills the parse cache
    started = time.perf_counter()
    warm = discover(tmp_path)
    assert len(warm.tests) == 500 * 3
    assert time.perf_counter() - started < 1.0  # parsed trees come from the cache


# -- typed elements -------------------------------------------------------------------------------


def test_built_in_typed_elements_report_their_type(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/typed.py",
        """
        from wintestkit import Button, ComboBox, Element, Elements, Page, Text, Window

        class Typed(Page):
            window = Window('Name', "Demo")
            plain = Element('AutomationId', "P")
            many = Elements('ControlType', "ListItem")
            save = Button('AutomationId', "Save", timeout=3)
            country = ComboBox('AutomationId', "Country", validate=False)
            caption: Text = Text('Name', "Caption", within=plain)
        """,
    )
    (page,) = discover(tmp_path).pages
    by_name = {e.name: e for e in page.elements}
    assert {n: e.element_type for n, e in by_name.items()} == {
        "window": None,
        "plain": "Element",
        "many": "Elements",
        "save": "Button",
        "country": "ComboBox",
        "caption": "Text",
    }
    assert by_name["save"].kind == "element"
    assert by_name["save"].locator == {
        "automationId": "Save",
        "written": {"automationId": "AutomationId"},
    }
    assert by_name["country"].dynamic is False  # validate= is not a locator property
    assert by_name["caption"].locator == {
        "name": "Caption",
        "within": {"automationId": "P", "written": {"automationId": "AutomationId"}},
        "written": {"name": "Name"},
    }
    assert "elementType" not in by_name["window"].to_dict()
    assert by_name["save"].to_dict()["elementType"] == "Button"


def test_user_defined_element_types_are_resolved_statically(tmp_path: Path) -> None:
    write(
        tmp_path,
        "controls/date.py",
        """
        from wintestkit import BoundControl, Element

        class BoundDatePicker(BoundControl):
            pass

        class DatePicker(Element[BoundDatePicker]):
            pass

        class FancyDatePicker(DatePicker):
            pass
        """,
    )
    write(
        tmp_path,
        "controls/__init__.py",
        "from controls.date import DatePicker as DatePicker, FancyDatePicker\n",
    )
    write(
        tmp_path,
        "pages/booking.py",
        """
        import controls
        from controls import FancyDatePicker
        from controls.date import DatePicker
        from wintestkit import Page, Window

        class NotAnElement:
            pass

        class Booking(Page):
            window = Window('Name', "Booking")
            start = DatePicker('AutomationId', "Start")
            end = FancyDatePicker("AutomationId", "End", within=start)
            third = controls.DatePicker('Name', "Third")
            other = NotAnElement()
            unknown = Mystery("Name", "x")
        """,
    )
    result = discover(tmp_path)
    assert result.errors == ()
    page = next(p for p in result.pages if p.name == "Booking")
    by_name = {e.name: e for e in page.elements}
    assert set(by_name) == {"window", "start", "end", "third"}
    assert by_name["start"].element_type == "DatePicker"
    assert by_name["start"].kind == "element"
    assert by_name["end"].element_type == "FancyDatePicker"
    assert by_name["end"].locator == {
        "automationId": "End",
        "within": {"automationId": "Start", "written": {"automationId": "AutomationId"}},
        "written": {"automationId": "AutomationId"},
    }
    assert by_name["end"].dynamic is False
    assert by_name["third"].element_type == "DatePicker"


def test_a_user_subclass_of_a_built_in_type_and_of_elements(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/own.py",
        """
        from wintestkit import ComboBox, Elements, Page, Window

        class StateCombo(ComboBox):
            pass

        class Rows(Elements):
            pass

        class Own(Page):
            window = Window('Name', "Own")
            state = StateCombo("AutomationId", "State")
            rows = Rows("ControlType", "ListItem")
        """,
    )
    (page,) = discover(tmp_path).pages
    by_name = {e.name: e for e in page.elements}
    assert (by_name["state"].kind, by_name["state"].element_type) == ("element", "StateCombo")
    assert (by_name["rows"].kind, by_name["rows"].element_type) == ("elements", "Rows")


def test_a_component_mount_is_not_mistaken_for_an_element(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/mount.py",
        """
        from wintestkit import Button, Element, Page, Window

        class Box(Page):
            root = Element('ClassName', "Box")
            ok = Button('Name', "OK")

        class Home(Page):
            window = Window('Name', "Home")
            box = Box()
        """,
    )
    result = discover(tmp_path)
    home = next(p for p in result.pages if p.name == "Home")
    assert [e.name for e in home.elements] == ["window"]
    assert [c.name for c in home.children] == ["box"]
    box = next(p for p in result.pages if p.name == "Box")
    assert {e.name: e.element_type for e in box.elements} == {"root": "Element", "ok": "Button"}


def test_object_tree_option_is_a_literal_locator_key(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/tree.py",
        """
        from wintestkit import Element, Page

        class Tree(Page):
            literal = Element('AutomationId', "a", tree="objects")
            other = Element('AutomationId', "b", tree="uia")
        """,
    )
    result = discover(tmp_path)
    assert result.errors == ()
    elements = {e.name: e for e in result.pages[0].elements}
    assert elements["literal"].locator == {
        "automationId": "a",
        "tree": "objects",
        "written": {"automationId": "AutomationId"},
    }
    assert not elements["literal"].dynamic
    assert elements["other"].dynamic


def test_discovery_of_generated_positional_locators(tmp_path: Path) -> None:
    from wintestkit.engine.locator import Locator, WindowLocator
    from wintestkit.engine.suggest import render_element_code, render_window_code

    window = render_window_code(WindowLocator(title="Orders", process="app.exe"))
    button = render_element_code(Locator(name="Save", where=(("type:Name@DataContext", "Order"),)))
    write(
        tmp_path,
        "pages/generated.py",
        f"from wintestkit import Page, Window, Element\nclass Orders(Page):\n    window = {window}\n    save = {button}\n",
    )
    (page,) = discover(tmp_path).pages
    elements = {element.name: element for element in page.elements}
    assert elements["window"].locator == {
        "window": {"title": "Orders", "process": "app.exe", "written": {"title": "Name"}}
    }
    assert elements["save"].locator["name"] == "Save"
    assert elements["save"].locator["where"] == {"type:Name@DataContext": "Order"}
    assert not elements["save"].dynamic


# -- component mounts -----------------------------------------------------------------------------

MOUNTS = """
from wintestkit import Button, Element, Page, Window

class Box(Page):
    root = Element("AutomationId", "left")
    ok = Button("Name", "OK")

class Bare(Page):
    label = Button("Name", "Label")

class Main(Page):
    window = Window("Name", "Main")
    plain = Box()
    right = Box(root=Element("AutomationId", "right", within=window_panel))
    popup = Bare(window=Window("Name", "Popup", process="app.exe"))
    both = Bare(root=Button("Name", "Both"), window=Window("Name", "Both window"))
    unknown = Bare(root=make_root(), window=some_window)
    odd = Bare(1, flavour="x")
"""


def test_child_pages_keep_the_root_and_window_a_mount_writes(tmp_path: Path) -> None:
    write(tmp_path, "pages.py", MOUNTS)
    main = next(p for p in discover(tmp_path).pages if p.name == "Main")
    children = {child.name: child for child in main.children}
    # A mount with arguments the runtime would reject or that are not read stays out, as before.
    assert set(children) == {"plain", "right", "popup", "both", "unknown"}
    assert children["plain"].root is None and children["plain"].window is None
    assert "root" not in children["plain"].to_dict()

    right = children["right"].root
    assert right is not None and right.keyword == "root"
    assert right.element_type == "Element" and right.dynamic  # ``within=`` names an unknown element
    assert right.locator["automationId"] == "right"
    line = children["right"].range.start.line
    assert (right.range.start.line, right.range.end.line) == (line, line)
    text = dedent(MOUNTS).lstrip("\n").splitlines()[line]
    assert text[right.range.start.character : right.range.end.character].startswith("root=Element(")
    assert text[right.range.start.character : right.range.end.character].endswith("window_panel)")

    popup = children["popup"].window
    assert popup is not None and popup.keyword == "window" and not popup.dynamic
    assert popup.locator == {
        "window": {"title": "Popup", "process": "app.exe", "written": {"title": "Name"}}
    }
    assert popup.element_type is None

    both = children["both"]
    assert both.root is not None and both.root.element_type == "Button"
    assert both.root.locator["name"] == "Both"
    assert both.window is not None and both.window.locator["window"]["title"] == "Both window"

    unknown = children["unknown"]
    assert unknown.root is not None and unknown.root.dynamic and unknown.root.locator == {}
    assert unknown.window is not None and unknown.window.dynamic
    data = children["right"].to_dict()
    assert set(data["root"]) == {"range", "locator", "dynamic", "elementType"}


def test_mounts_are_found_through_bases_and_aliases(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/base.py",
        """
        from wintestkit import Element, Page

        class Part(Page):
            root = Element("AutomationId", "part")

        Alias = Part

        class Shell(Page):
            first = Alias()
        """,
    )
    write(
        tmp_path,
        "pages/main.py",
        """
        from pages import base
        from pages.base import Alias as Renamed
        from wintestkit import Element

        class Main(base.Shell):
            second = Renamed(root=Element("AutomationId", "second"))
        """,
    )
    main = next(p for p in discover(tmp_path).pages if p.name == "Main")
    assert [(c.name, c.page_id) for c in main.children] == [
        ("first", "pages/base.py::Part"),
        ("second", "pages/base.py::Part"),
    ]
    assert main.children[1].root is not None


def test_modules_below_a_configured_python_path_resolve_by_their_import_name(
    tmp_path: Path,
) -> None:
    write(tmp_path, "wintestkit.yaml", "python_paths: [src]\n")
    write(
        tmp_path,
        "src/shop/pages.py",
        "from wintestkit import Button, Page\nclass Base(Page):\n    ok = Button('Name', 'OK')\n",
    )
    write(
        tmp_path,
        "tests/pages.py",
        "from shop.pages import Base\nclass Child(Base):\n    pass\n",
    )
    pages = {page.id: page for page in discover(tmp_path).pages}
    assert set(pages) == {"src/shop/pages.py::Base", "tests/pages.py::Child"}


def test_any_of_and_has_are_read_as_literal_locators(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages.py",
        """
        import re
        from wintestkit import Element, Page

        class Items(Page):
            either = Element("ControlType", "Button", any_of=[("AutomationId", "a"), (["Name", "ControlType"], ["b", "Text"])])
            holder = Element("ControlType", "Group", has=Element("AutomationId", "inner", index=1))
            lonely = Element("ControlType", "Group", any_of=[("AutomationId", "only")])
            computed = Element("ControlType", "Group", any_of=[(NAME, "x"), ("Name", "y")])
            unknown_has = Element("ControlType", "Group", has=lookup())
        """,
    )
    (page,) = discover(tmp_path).pages
    elements = {e.name: e for e in page.elements}
    assert elements["either"].locator["anyOf"] == [
        {"automationId": "a", "written": {"automationId": "AutomationId"}},
        {
            "name": "b",
            "controlType": "Text",
            "written": {"name": "Name", "controlType": "ControlType"},
        },
    ]
    assert not elements["either"].dynamic
    assert elements["holder"].locator["has"]["automationId"] == "inner"
    assert elements["holder"].locator["has"]["index"] == 1
    assert not elements["holder"].dynamic
    for name in ("lonely", "computed", "unknown_has"):
        assert elements[name].dynamic, name
        assert "anyOf" not in elements[name].locator and "has" not in elements[name].locator
