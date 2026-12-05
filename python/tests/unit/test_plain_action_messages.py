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
