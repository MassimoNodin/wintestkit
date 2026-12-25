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


def test_wait_failure_first_line_is_plain() -> None:
    from wintestkit.engine.waits import wait_until
    from wintestkit.errors import WaitTimeoutError

    with pytest.raises(WaitTimeoutError) as caught:
        wait_until(lambda: None, 0, description='Page.save_button *[clr:Name="Save"] to exist')
    first = str(caught.value).splitlines()[0]
    assert first == "Page.save_button isn't there. Check its locator, or wait for it with timeout=."
    assert not re.search(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|[A-Za-z]+Pattern|[A-Za-z]+Error)\b|\*\[",
        first,
        re.IGNORECASE,
    )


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


@pytest.mark.parametrize("kind", ["not_found", "ambiguous"])
def test_locator_failure_first_line_names_element(kind: str) -> None:
    from types import SimpleNamespace

    from wintestkit.engine.diagnose import Diagnostic
    from wintestkit.engine.locator import Locator, WindowLocator
    from wintestkit.errors import AmbiguousElementError, ElementNotFoundError
    from wintestkit.model import BoundControl

    diagnostic = Diagnostic(kind, "technical details", "locator", 'Window "Orders - Main"', 2)
    error = (AmbiguousElementError if kind == "ambiguous" else ElementNotFoundError)(diagnostic)
    named = BoundControl.named_error(
        SimpleNamespace(
            qualname="Page.dialog",
            locator=Locator(name="Orders", window=WindowLocator(process="Demo.exe")),
            page=SimpleNamespace(app=SimpleNamespace(process_name="Demo.exe")),
        ),
        error,
    )
    first = str(named).splitlines()[0]
    assert "Page.dialog" in first
    assert "Demo" in first
    assert "Orders - Main" not in first
    assert not re.search(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|[A-Za-z]+Pattern|[A-Za-z]+Error)\b|\*\[|WPFObject\(",
        first,
        re.IGNORECASE,
    )
    assert named.diagnostic.kind == kind


def test_finder_failure_first_lines_are_plain() -> None:
    from wintestkit.engine.diagnose import diagnose_index_out_of_range, diagnose_no_has_match
    from wintestkit.engine.locator import Locator
    from wintestkit.errors import InvalidLocatorError

    indexed = Locator(name="Save", index=3)
    child = Locator(name="Save", has=Locator(name="Icon"))
    messages = [
        diagnose_index_out_of_range([], indexed, 'Window "Orders - Main"', indexed).message,
        diagnose_no_has_match([], child, 'Window "Orders - Main"', child).message,
    ]
    with pytest.raises(InvalidLocatorError) as caught:
        Locator(name="Save", tree="objects").for_uia()
    messages.append(str(caught.value))
    banned = re.compile(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|candidates|[A-Za-z]+Pattern|[A-Za-z]+Error)\b|\*\[",
        re.IGNORECASE,
    )
    for message in messages:
        first = message.splitlines()[0]
        assert len(first) <= 160
        assert not banned.search(first)
        assert "\nDetails: " in message


def test_label_and_path_failure_first_lines_are_plain() -> None:
    from wintestkit.engine.navigate import split_path
    from wintestkit.errors import InvalidLocatorError
    from wintestkit.inspector.paths import parse_managed_key
    from wintestkit.labels import LabelSyntaxError, parse_label

    for error, action in [
        (LabelSyntaxError, lambda: parse_label('WPFObject("Button"))')),
        (ActionError, lambda: split_path("Root||Child")),
        (InvalidLocatorError, lambda: parse_managed_key("clr:Bad..Path")),
    ]:
        with pytest.raises(error) as caught:
            action()
        message = str(caught.value)
        first = message.splitlines()[0]
        assert len(first) <= 160
        assert not re.search(
            r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|peer|hwnd|COM|PID|handle|candidates|[A-Za-z]+Pattern|[A-Za-z]+Error)\b|WPFObject\(",
            first,
            re.I,
        )
        assert "\nDetails: " in message


def test_property_and_web_failure_first_lines_are_plain() -> None:
    from wintestkit.engine.properties import normalize_where
    from wintestkit.errors import InvalidLocatorError
    from wintestkit.web import UrlMatcher, _check_choice

    failures = [
        (InvalidLocatorError, lambda: normalize_where({"type:Is": 1}, {})),
        (InvalidLocatorError, lambda: normalize_where({"clr:Name": []}, {})),
        (TypeError, lambda: UrlMatcher(42)),
        (ValueError, lambda: _check_choice(True, 1)),
    ]
    banned = re.compile(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|candidates|CDP|websocket|[A-Za-z]+Pattern|"
        r"[A-Za-z]+Error)\b|\*\[",
        re.IGNORECASE,
    )
    for error, action in failures:
        with pytest.raises(error) as caught:
            action()
        first = str(caught.value).splitlines()[0]
        assert len(first) <= 160
        assert not banned.search(first)


def test_inspector_and_web_argument_first_lines_are_plain() -> None:
    from wintestkit.errors import InspectorUnavailableError
    from wintestkit.inspector.bootstrap import _private_folder_error
    from wintestkit.inspector.payload import _mismatch
    from wintestkit.inspector.probe import _open
    from wintestkit.web import _check_choice, check_port

    failures = [
        (InspectorUnavailableError, lambda: _mismatch("bad manifest")),
        (InspectorUnavailableError, lambda: _private_folder_error("bad ACL")),
        (InspectorUnavailableError, lambda: _open(0)),
        (ValueError, lambda: check_port(0)),
        (ValueError, lambda: _check_choice(False, -1)),
    ]
    banned = re.compile(
        r"\b(?:UIA|agent|payload|session|node|runtime id|dispatcher|deadline|budget|"
        r"peer|hwnd|COM|PID|handle|manifest|staging|bootstrap|ACL|SID|reparse|"
        r"injector|mutex|CDP|websocket|[A-Za-z]+Error)\b",
        re.I,
    )
    for error, action in failures:
        with pytest.raises(error) as caught:
            result = action()
            if isinstance(result, BaseException):
                raise result
        first = str(caught.value).splitlines()[0]
        assert len(first) <= 160
        assert not banned.search(first)
