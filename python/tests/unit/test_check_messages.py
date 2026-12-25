from types import SimpleNamespace

import pytest

from wintestkit.engine.diagnose import Candidate, Diagnostic
from wintestkit.engine.locator import Locator
from wintestkit.errors import ElementNotFoundError, InspectorUnavailableError
from wintestkit.targets import resolve_bound
from wintestkit.uia.element import ElementInfo


def test_missing_has_part_and_three_candidates() -> None:
    candidates = tuple(
        Candidate(
            ElementInfo(
                name=f"Name{i}",
                automation_id=f"Id{i}",
                control_type="Button",
                class_name="",
                framework_id="",
                process_id=0,
                rect=None,
                is_enabled=True,
                is_offscreen=False,
                has_keyboard_focus=False,
                runtime_id=(),
            ),
            0,
            (),
        )
        for i in range(4)
    )
    diagnostic = Diagnostic("not_found", "nothing", "x", "window", 0, candidates)

    def fail(timeout: float) -> None:
        raise ElementNotFoundError(diagnostic)

    result = resolve_bound(SimpleNamespace(resolve=fail, locator=Locator(automation_id="Wrong")), 0)
    assert (
        result.message
        == "The window matched, but no control in it has AutomationId 'Wrong'. Nearest: 'Id0' (Name0), 'Id1' (Name1), 'Id2' (Name2)."
    )


@pytest.mark.parametrize("code", ["inspectorDisabled", "alreadyAttached"])
def test_inspector_failure(code: str) -> None:
    def fail(timeout: float) -> None:
        raise InspectorUnavailableError("failure", code=code)

    result = resolve_bound(
        SimpleNamespace(resolve=fail, locator=Locator(where=(("clr:Name", "x"),))), 0
    )
    expected = InspectorUnavailableError("failure", code=code)
    assert result.message == str(expected)
    assert result.hint == expected.next_step and result.hint in result.message
    assert result.code == code and result.actions == expected.actions
    assert code not in result.message and "failure" not in result.message
    assert result.to_dict()["actions"] == expected.actions


def test_element_check_text_formats() -> None:
    from wintestkit.commands.check import element_summary, format_element
    from wintestkit.targets import CheckResult, ElementCheck

    found = ElementCheck(CheckResult("found", 0, qualname="P.rows", locator="Rows", match_count=3))
    assert format_element(found) == "✓ P.rows  Rows (1 of 3 matches; index None picks it)"
    collection = ElementCheck(found.result, collection=True)
    assert format_element(collection) == "✓ P.rows  Rows (3 matches)"
    assert element_summary(collection) == "found (3 matches)"
    assert element_summary(found) == "found"
    twins = ElementCheck(CheckResult("ambiguous", 0, qualname="P.t", match_count=2))
    assert element_summary(twins) == "ambiguous: 2 matches"
    assert element_summary(ElementCheck(CheckResult("ambiguous", 0))) == "ambiguous"
    assert element_summary(ElementCheck(CheckResult("not_found", 0))) == "not found"
    assert element_summary(ElementCheck(CheckResult("not_responding", 0))) == (
        "application not responding"
    )
    assert element_summary(ElementCheck(CheckResult("error", 0))) == "error"
