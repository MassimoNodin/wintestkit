"""Why a flow stopped, as data: the ``failure`` of a failed flow run."""

from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from wintestkit.config import load_config
from wintestkit.targets import FlowFailure, FlowResult, ModuleLoader, run_flow

HEADER = """
from wintestkit.engine.diagnose import Diagnostic
from wintestkit.errors import (
    AmbiguousElementError,
    AppNotRunningError,
    ElementNotFoundError,
    ExpectationError,
    WindowNotFoundError,
)


def locator_error(cls, message, subject=None, matches=0, locator="Button AutomationId=PrintButton"):
    error = cls(Diagnostic("not_found", message, locator, "Window", matches))
    error.subject = subject
    return error
"""


def write_flow(root: Path, body: str, pages: str | None = None) -> Path:
    (root / "pyproject.toml").write_text("[tool.wintestkit]\n", encoding="utf-8")
    (root / "flows").mkdir(exist_ok=True)
    if pages is not None:
        (root / "flows" / "pages.py").write_text(dedent(pages).lstrip(), encoding="utf-8")
    file = root / "flows" / "tour.py"
    file.write_text(HEADER + dedent(body), encoding="utf-8")
    return file


def run(
    root: Path, file: Path, name: str = "tour", arguments: dict[str, Any] | None = None
) -> FlowResult:
    app = type("FakeApp", (), {"process_name": "notepad.exe"})()
    return run_flow(app, ModuleLoader(load_config(root)), file, name, arguments)


def failure_of(
    root: Path,
    body: str,
    pages: str | None = None,
    arguments: dict[str, Any] | None = None,
) -> FlowFailure:
    result = run(root, write_flow(root, body, pages), arguments=arguments)
    assert result.status == "failed"
    assert result.failure is not None
    return result.failure


PAGES = """
from wintestkit import Button, Page, Window


class NotepadWindow(Page):
    window = Window(title="Untitled - Notepad")
    print_button = Button(automation_id="PrintButton")
"""


def test_a_passing_flow_has_no_failure(tmp_path: Path) -> None:
    result = run(tmp_path, write_flow(tmp_path, "def tour(app):\n    pass\n"))
    assert result.status == "passed"
    assert result.failure is None
    assert "failure" not in result.to_dict()


def test_element_not_found(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(
                ElementNotFoundError,
                "No element has AutomationId PrintButton. Check its locator.\\nDetails: x",
                "NotepadWindow.print_button",
            )
        """,
        PAGES,
    )
    assert failure.kind == "element_not_found"
    assert failure.summary == "print_button wasn't found."
    assert failure.next == "No element has AutomationId PrintButton. Check its locator."
    assert failure.element == "NotepadWindow.print_button"
    assert failure.file == "flows/tour.py"
    assert failure.line == 18
    assert failure.page == {"name": "NotepadWindow", "file": "flows/pages.py", "line": 4}


def test_a_named_error_does_not_repeat_its_summary_in_the_next_step(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(
                ElementNotFoundError,
                "Couldn't find NotepadWindow.print_button in Notepad. Check its locator or open "
                "the Spy to see what's there.\\nDetails: y",
                "NotepadWindow.print_button",
            )
        """,
    )
    assert failure.next == "Check its locator or open the Spy to see what's there."
    assert failure.page is None  # no page file declares it


def test_element_not_found_without_a_subject_uses_the_locator(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(ElementNotFoundError, "Nothing matches.")
        """,
    )
    assert failure.summary == "Button AutomationId=PrintButton wasn't found."
    assert failure.element is None
    assert failure.page is None


def test_ambiguous(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(
                AmbiguousElementError, "Too many.", "StatusPage.status_field", matches=5
            )
        """,
    )
    assert failure.kind == "ambiguous"
    assert failure.summary == "status_field matches 5 elements."
    assert failure.next == "Narrow its locator."


def test_window_not_found(tmp_path: Path) -> None:
    named = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(WindowNotFoundError, "Gone.", "NotepadWindow.window")
        """,
    )
    assert named.kind == "window_not_found"
    assert named.summary == "The NotepadWindow window wasn't found."
    anonymous = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(
                WindowNotFoundError, "Couldn't find the window. Check that it's open.\\nDetails: z"
            )
        """,
    )
    assert anonymous.summary == "Couldn't find the window. Check that it's open."


@pytest.mark.parametrize(
    "raise_line",
    [
        'raise ExpectationError("Expected the title to be Foo.\\nDetails: it was Bar")',
        'assert False, "Expected the title to be Foo."\n    ',
    ],
)
def test_check_failed_uses_the_first_line(tmp_path: Path, raise_line: str) -> None:
    failure = failure_of(tmp_path, f"def tour(app):\n    {raise_line}\n")
    assert failure.kind == "check_failed"
    assert failure.summary == "Expected the title to be Foo."


def test_check_failed_is_shortened_at_a_word_boundary(tmp_path: Path) -> None:
    text = " ".join(["word"] * 60)
    failure = failure_of(tmp_path, f'def tour(app):\n    raise ExpectationError("{text}")\n')
    assert len(failure.summary) <= 121
    assert failure.summary.endswith("word…")


def test_a_bare_assertion_still_has_a_summary(tmp_path: Path) -> None:
    failure = failure_of(tmp_path, "def tour(app):\n    assert False\n")
    assert failure.kind == "check_failed"
    assert failure.summary == "A check failed."


def test_app_not_running(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path, 'def tour(app):\n    raise AppNotRunningError("The app is not running")\n'
    )
    assert failure.kind == "app_not_running"
    assert failure.summary == "notepad isn't running."
    assert failure.next == "Start notepad, then run the flow again."


@pytest.mark.parametrize(
    ("arguments", "summary"),
    [
        ({"repeat": "3"}, "repeat must be a whole number."),
        ({"label": 3}, "label must be text."),
        ({"ratio": 1}, "ratio must be a number."),
        ({"flag": "yes"}, "flag must be true or false."),
        ({"other": 1}, "other isn't a parameter of tour."),
        ({}, "repeat needs a value."),
    ],
)
def test_bad_arguments(tmp_path: Path, arguments: dict[str, Any], summary: str) -> None:
    file = write_flow(
        tmp_path,
        "def tour(app, repeat: int, label: str = '', ratio: float = 0.5, flag: bool = False):\n"
        "    pass\n",
    )
    if "repeat" not in arguments and summary != "repeat needs a value.":
        arguments = {"repeat": 1, **arguments}
    result = run(tmp_path, file, arguments=arguments)
    assert result.status == "failed"
    assert result.failure is not None
    assert result.failure.kind == "bad_argument"
    assert result.failure.summary == summary
    assert result.failure.file is None


def test_anything_else_names_the_flow_and_line_not_the_exception(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise ValueError("secret detail")
        """,
    )
    assert failure.kind == "other"
    assert failure.summary == "tour stopped at line 18."
    assert failure.next is None
    assert "ValueError" not in failure.summary
    assert "secret detail" not in failure.summary


def test_an_error_of_wintestkit_gives_its_first_sentence_and_the_next_step(tmp_path: Path) -> None:
    failure = failure_of(
        tmp_path,
        """
        from wintestkit.errors import ActionError

        def tour(app):
            raise ActionError(
                'A window "Print" of Orders.exe is in front of the control. '
                "Close it or handle it in a fixture.\\nDetails: window handle 0x1f."
            )
        """,
    )
    assert failure.kind == "other"
    assert failure.summary == (
        f"tour stopped at line {failure.line}: "
        'A window "Print" of Orders.exe is in front of the control.'
    )
    assert failure.next == "Close it or handle it in a fixture."


def test_a_long_reason_is_cut_after_argument_values_are_hidden(tmp_path: Path) -> None:
    body = """
        from wintestkit.errors import ActionError

        def tour(app, password: str):
            raise ActionError("word " * 17 + password + " more" * 20)
        """
    result = run(tmp_path, write_flow(tmp_path, body), arguments={"password": "hunter22 and 7"})
    assert result.failure is not None
    assert "hunter" not in result.failure.summary
    assert len(result.failure.summary) <= 121


def test_the_innermost_project_frame_wins(tmp_path: Path) -> None:
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows" / "helpers.py").write_text(
        "def boom():\n    raise ValueError('x')\n", encoding="utf-8"
    )
    failure = failure_of(
        tmp_path,
        """
        from flows.helpers import boom

        def tour(app):
            boom()
        """,
    )
    assert failure.file == "flows/helpers.py"
    assert failure.line == 2
    assert failure.summary == "tour stopped at line 2."


def test_a_page_defined_twice_is_left_out(tmp_path: Path) -> None:
    pages = PAGES + "\n\nclass Other(Page):\n    pass\n"
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows" / "again.py").write_text(
        "from wintestkit import Button, Page\n\n\nclass NotepadWindow(Page):\n"
        "    print_button = Button(automation_id='PrintButton')\n",
        encoding="utf-8",
    )
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(ElementNotFoundError, "No.", "NotepadWindow.print_button")
        """,
        pages,
    )
    assert failure.element == "NotepadWindow.print_button"
    assert failure.page is None


def test_a_base_page_that_declares_the_element_is_the_page(tmp_path: Path) -> None:
    pages = """
    from wintestkit import Button, Page, Window


    class Base(Page):
        ok_button = Button(automation_id="Ok")


    class Child(Base):
        window = Window(title="Child")
    """
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(ElementNotFoundError, "No.", "Child.ok_button")
        """,
        pages,
    )
    assert failure.page == {"name": "Base", "file": "flows/pages.py", "line": 4}


def test_a_mounted_component_leads_to_the_component(tmp_path: Path) -> None:
    pages = """
    from wintestkit import Button, Page, Window


    class Dialog(Page):
        ok_button = Button(automation_id="Ok")


    class Main(Page):
        window = Window(title="Main")
        dialog = Dialog()
    """
    failure = failure_of(
        tmp_path,
        """
        def tour(app):
            raise locator_error(ElementNotFoundError, "No.", "Main.dialog.ok_button")
        """,
        pages,
    )
    assert failure.page is not None
    assert failure.page["name"] == "Dialog"


def test_argument_values_never_reach_the_failure(tmp_path: Path) -> None:
    body = """
        def tour(app, password: str, count: int = 1):
            raise ExpectationError("Typed hunter22 but the field kept hunter22 text")
        """
    result = run(
        tmp_path, write_flow(tmp_path, body), arguments={"password": "hunter22", "count": 1}
    )
    assert result.failure is not None
    assert "hunter22" not in str(result.failure.to_dict())
    assert result.failure.summary == "Typed [hidden] but the field kept [hidden] text"


def test_a_secret_in_the_subject_or_next_step_is_hidden(tmp_path: Path) -> None:
    body = """
        def tour(app, name: str):
            raise locator_error(
                ElementNotFoundError, "No element named Alice-Smith.", "Page.Alice-Smith"
            )
        """
    result = run(tmp_path, write_flow(tmp_path, body), arguments={"name": "Alice-Smith"})
    assert result.failure is not None
    assert "Alice-Smith" not in str(result.failure.to_dict())


def test_the_message_for_the_log_is_unchanged(tmp_path: Path) -> None:
    result = run(
        tmp_path,
        write_flow(tmp_path, 'def tour(app):\n    raise ValueError("late")\n'),
    )
    assert result.message is not None
    assert result.message.startswith("ValueError: late (")


def test_to_dict_shape_matches_the_schema(tmp_path: Path) -> None:
    schema_dir = Path(__file__).resolve().parents[3] / "schemas"
    import json

    rpc = json.loads((schema_dir / "rpc.schema.json").read_text(encoding="utf-8"))
    common = json.loads((schema_dir / "common.schema.json").read_text(encoding="utf-8"))
    from referencing import Registry, Resource

    registry = Registry().with_resources(
        [
            ("rpc.schema.json", Resource.from_contents(rpc)),
            ("common.schema.json", Resource.from_contents(common)),
        ]
    )
    result = run(
        tmp_path,
        write_flow(
            tmp_path,
            """
            def tour(app):
                raise locator_error(ElementNotFoundError, "No.", "NotepadWindow.print_button")
            """,
            PAGES,
        ),
    )
    data = result.to_dict()
    assert set(data) == {"status", "durationMs", "message", "failure"}
    validator = Draft202012Validator(
        {"$ref": "rpc.schema.json#/$defs/FlowRunResult"}, registry=registry
    )
    validator.validate(data)
    assert data["failure"]["page"]["name"] == "NotepadWindow"
