from pathlib import Path
from textwrap import dedent

from wintestkit.discovery import discover


def write(root: Path, relative: str, source: str) -> Path:
    file = root / relative
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(dedent(source).lstrip(), encoding="utf-8")
    return file


def test_discovers_public_module_functions_without_importing(tmp_path: Path) -> None:
    file = write(
        tmp_path,
        "flows/navigation.py",
        """
        raise RuntimeError("must not execute")

        @decorate
        def open_page():
            def nested(): pass

        async def tour(): pass
        def _private(): pass
        class Helper:
            def method(self): pass
    """,
    )
    result = discover(tmp_path)
    assert result.errors == ()
    assert [flow.id for flow in result.flows] == [
        "flows/navigation.py::open_page",
        "flows/navigation.py::tour",
    ]
    assert result.flows[0].file == file.as_posix()
    assert result.flows[0].name_range.start.line == 3
    assert result.flows[0].to_dict()["nameRange"]["start"] == {"line": 3, "character": 4}


def test_a_flow_comes_with_the_first_line_of_its_docstring(tmp_path: Path) -> None:
    write(
        tmp_path,
        "flows/orders.py",
        '''
        def select_items(app, names):
            """Selects several rows by their names.

            More about it.
            """

        def plain(app): pass

        def blank(app):
            """   """
    ''',
    )
    flows = [flow.to_dict() for flow in discover(tmp_path).flows]
    assert flows[0]["summary"] == "Selects several rows by their names."
    assert "summary" not in flows[1]
    assert "summary" not in flows[2]


def test_flow_directories_can_be_nested_and_respect_selection(tmp_path: Path) -> None:
    selected = write(tmp_path, "src/project/flows/account/login.py", "def login(): pass")
    write(tmp_path, "flows/navigation.py", "def navigate(): pass")
    write(tmp_path, "helpers.py", "def helper(): pass")
    write(tmp_path, ".venv/flows/ignored.py", "def ignored(): pass")
    result = discover(tmp_path, paths=[selected])
    assert [flow.name for flow in result.flows] == ["login"]
    assert len(discover(tmp_path).flows) == 2


def test_unsaved_flow_edits_and_syntax_errors(tmp_path: Path) -> None:
    file = write(tmp_path, "flows/navigation.py", "def original(): pass")
    edited = discover(tmp_path, overrides={file: "async def renamed(): pass"})
    assert [flow.name for flow in edited.flows] == ["renamed"]
    broken = discover(tmp_path, overrides={file: "def broken(:"})
    assert broken.flows == ()
    assert len(broken.errors) == 1


def test_flags_flows_whose_only_required_parameter_is_app(tmp_path: Path) -> None:
    write(
        tmp_path,
        "flows/navigation.py",
        """
        def tour(app): pass
        async def tour_async(app, speed=1): pass
        def open_page(app, page_type): pass
        def standalone(): pass
        def renamed(application): pass
        def keyword_only(*, app): pass
        def app_second(speed, app): pass
        def positional_only(app, page: str, /): pass
        def app_default(app=None): pass
        def flag_after(app, *, fast=False): pass
        def flag_required(app, *, fast): pass
    """,
    )
    runnable = {flow.name: flow.runnable for flow in discover(tmp_path).flows}
    assert runnable == {
        "tour": True,
        "tour_async": True,
        "open_page": False,
        "standalone": False,
        "renamed": False,
        "keyword_only": False,
        "app_second": False,
        "positional_only": False,
        "app_default": False,
        "flag_after": True,
        "flag_required": False,
    }


def test_discovers_typed_scalar_flow_parameters_and_safe_defaults(tmp_path: Path) -> None:
    write(
        tmp_path,
        "flows/navigation.py",
        'def tour(app, count: int, label: str = "home", fast: bool = False): pass',
    )
    flow = discover(tmp_path).flows[0]
    assert flow.runnable is True
    assert flow.to_dict()["parameters"] == [
        {"name": "count", "type": "int", "required": True},
        {"name": "label", "type": "str", "required": False, "default": "home"},
        {"name": "fast", "type": "bool", "required": False, "default": False},
    ]


def test_reads_the_page_a_flow_starts_on(tmp_path: Path) -> None:
    write(
        tmp_path,
        "pages/main.py",
        """
        from wintestkit import Page, Element

        class MainPage(Page):
            ok = Element("Name", "OK")

        class SettingsPage(MainPage):
            pass

        class NotAPage:
            pass
        """,
    )
    write(
        tmp_path,
        "flows/common.py",
        """
        from pages.main import SettingsPage

        def open_settings(app):
            return SettingsPage(app)
        """,
    )
    write(
        tmp_path,
        "flows/navigation.py",
        """
        from pages import main
        from pages.main import MainPage, NotAPage
        from flows.common import open_settings

        def typed(app, page: MainPage): pass
        def created(app):
            NotAPage()
            print(main.SettingsPage(app).ok)
        def nested_first(app):
            outer(MainPage(app))
        def through_helper(app):
            _start(app)
        def through_import(app):
            open_settings(app)
        def unknown(app, page_type):
            page_type(app)
        def _start(app):
            return MainPage(app)
        def recursive(app):
            recursive(app)
        """,
    )
    starts = {flow.name: flow.start_page for flow in discover(tmp_path).flows}
    assert starts == {
        "open_settings": "pages/main.py::SettingsPage",
        "typed": "pages/main.py::MainPage",
        "created": "pages/main.py::SettingsPage",
        "nested_first": "pages/main.py::MainPage",
        "through_helper": "pages/main.py::MainPage",
        "through_import": "pages/main.py::SettingsPage",
        "unknown": None,
        "recursive": None,
    }
    flow = next(flow for flow in discover(tmp_path).flows if flow.name == "typed")
    assert flow.to_dict()["startPage"] == "pages/main.py::MainPage"
    unknown = next(flow for flow in discover(tmp_path).flows if flow.name == "unknown")
    assert "startPage" not in unknown.to_dict()
