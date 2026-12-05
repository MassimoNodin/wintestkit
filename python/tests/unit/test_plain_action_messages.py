"""The first line of action failures is suitable for a test author."""

import re

import pytest

from wintestkit.engine import actions
from wintestkit.errors import ActionError
from wintestkit.uia import input, patterns


def test_action_failure_first_lines_are_plain() -> None:
    failures = [
        (ActionError, lambda: actions.parse_offset(1, None)),
        (ActionError, lambda: actions.parse_modifiers("Hyper")),
        (ValueError, lambda: input.parse_keys("")),
        (ValueError, lambda: patterns.scroll(None, "invalid", "invalid")),
    ]
    banned = re.compile(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|[A-Za-z]+Pattern|[A-Za-z]+Error)\b",
        re.IGNORECASE,
    )
    for error, action in failures:
        with pytest.raises(error) as caught:
            action()
        assert not banned.search(str(caught.value).splitlines()[0])


def test_other_failure_first_lines_are_plain(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit import keyboard, runtime
    from wintestkit.engine import dates, table

    monkeypatch.setattr(runtime, "known_apps", lambda: [])
    failures = [
        (lambda: keyboard._check_foreground(), "There's no app to send keys to."),
        (lambda: table._column_index(4, ["Name"], 1), "Column 4 is out of range."),
        (lambda: dates.parse_date("bad", "M/d/yyyy"), "Cannot read the date."),
    ]
    banned = re.compile(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|PATHEXT|UIPI|[A-Za-z]+Pattern|[A-Za-z]+Error)\b",
        re.IGNORECASE,
    )
    for action, expected in failures:
        with pytest.raises(ActionError) as caught:
            action()
        first = str(caught.value).splitlines()[0]
        assert first.startswith(expected)
        assert not banned.search(first)
