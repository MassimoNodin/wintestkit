"""Plain inspector messages and diagnostic preservation."""

import re

import pytest

from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector.client import _response
from wintestkit.inspector.hints import inspector_error_hint
from wintestkit.inspector.messages import CATALOGUE, friendly_app, inspector_message


@pytest.mark.parametrize("code", CATALOGUE)
def test_catalogue_is_plain(code: str) -> None:
    title, step, actions = inspector_message(code, "Orders")
    banned = r"\b(?:agent|payload|session|handle|pipe|bootstrap|ACL|SID|mapping|dispatcher|deadline|stale|hello|UIA|CLR|node|token|generation|identity|budget)\b|runtime ID"
    assert not re.search(banned, title + " " + step, re.IGNORECASE)
    assert len(title + " " + step) <= 140
    assert actions


def test_friendly_app_names() -> None:
    assert friendly_app("Orders", "Other.exe") == "Orders"
    assert friendly_app("Demo.EXE") == "Demo"
    assert friendly_app(executable=r"C:\Apps\Calculator.exe") == "Calculator"
    assert friendly_app() == "the application"
    assert inspector_message("processExited", "Orders")[0] == "Orders has closed."
    assert inspector_message("processExited")[0] == "The application has closed."


def test_agent_message_is_diagnostic_only() -> None:
    _, _, error = _response(
        {"id": 1, "error": {"code": "accessDenied", "message": "technical details"}}
    )
    assert error is not None
    assert error.details["technical"] == "technical details"
    assert "technical" not in str(error)
    assert error.title == "Windows didn't allow WinTestKit to inspect the application."


def test_unavailable_and_fallback_hint_are_plain() -> None:
    error = InspectorUnavailableError("technical text", code="processExited")
    assert str(error) == "The application has closed. Start it again to keep inspecting."
    assert error.to_dict()["details"]["technical"] == "technical text"
    assert inspector_error_hint("unrecognised") == "Save diagnostics and report it."


def test_server_failure_fields() -> None:
    from wintestkit.server import Server

    server = Server.__new__(Server)
    server.cfg = None
    error = InspectorUnavailableError("technical detail", code="processExited")
    data = server._inspector_failure(error.code, error)
    assert data["title"] == error.title
    assert data["nextStep"] == data["hint"] == error.next_step
    assert data["actions"] == ["startApp"]
    assert data["app"] == "the application"
    assert data["details"]["technical"] == "technical detail"


BANNED = re.compile(
    r"\b(?:agent|payload|session|handle|pipe|bootstrap|ACL|SID|PID|mapping|dispatcher|deadline"
    r"|stale|hello|UIA|CLR|node|token|generation|identity|budget)\b|runtime ID",
    re.IGNORECASE,
)
TECHNICAL = re.compile(r"[A-Za-z]:\|0x[0-9a-f]+|\.exe|\.dll|error \d+|exit code|\bms\b", re.I)


def _overrides() -> list[tuple[str, str, int, str]]:
    """Every plain text a raise site passes as ``title=``, ``next_step=`` or a message override."""
    import ast
    from pathlib import Path

    import wintestkit

    found: list[tuple[str, str, int, str]] = []
    for path in Path(wintestkit.__file__).parent.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg in ("title", "next_step") and isinstance(
                    keyword.value, ast.Constant
                ):
                    found.append((path.name, keyword.arg, node.lineno, str(keyword.value.value)))
    return found


def test_catalogue_covers_every_protocol_code() -> None:
    from wintestkit.inspector.models import ERROR_CODES

    assert not ERROR_CODES - set(CATALOGUE)
    for code in ERROR_CODES - {"invalidParams", "internalError", "attachFailed"}:
        assert inspector_message(code)[0] != inspector_message("internalError")[0], code


def test_raise_site_overrides_are_plain() -> None:
    overrides = _overrides()
    assert len(overrides) > 10
    for file, argument, line, text in overrides:
        rendered = text.replace("{app}", "Orders")
        where = f"{file}:{line} {argument}"
        assert not BANNED.search(rendered), where
        assert not TECHNICAL.search(rendered), where
        assert rendered[-1] in ".?", where


def test_catalogue_text_has_no_technical_details() -> None:
    for code in CATALOGUE:
        title, step, _ = inspector_message(code, "Orders")
        assert not TECHNICAL.search(title + step), code
        assert title.endswith("."), code
        assert not step or step.endswith("."), code


def test_internal_errors_use_the_generic_message() -> None:
    from wintestkit.errors import InspectorLimitError

    error = InspectorLimitError("Batch too large", code="limitExceeded", internal=True)
    assert str(error) == "Something went wrong inside WinTestKit. Save diagnostics and report it."
    assert error.actions == ["saveDiagnostics", "details"]
    assert error.code == "limitExceeded" and error.details["technical"] == "Batch too large"


def test_app_name_follows_the_error_through_copies() -> None:
    from wintestkit.errors import InspectorError

    error = InspectorError("technical", code="processExited")
    assert str(error).startswith("The application has closed.")
    error.set_app("Orders")
    assert str(error) == "Orders has closed. Start it again to keep inspecting."
    copy = error.copy_with_message("more technical")
    assert str(copy) == str(error) and copy.app == "Orders"
    assert copy.details["technical"] == "more technical"
    custom = InspectorError(
        "t", code="invalidParams", title="{app} rejected it.", next_step="Retry."
    )
    custom.set_app("Orders")
    assert str(custom) == "Orders rejected it. Retry."
    custom.set_next_step("Try something else.")
    assert str(custom) == "Orders rejected it. Try something else."


def test_registry_attach_names_the_application(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.inspector import messages, sessions
    from wintestkit.inspector.models import ProcessIdentity

    identity = ProcessIdentity(42, "2026-01-01T00:00:00Z")

    def fail(*args: object, **kwargs: object) -> None:
        raise InspectorUnavailableError("gone", code="processExited")

    monkeypatch.setattr(sessions.SessionRegistry, "_attach", fail)
    monkeypatch.setattr(messages, "process_app", lambda pid: "Orders")
    registry = sessions.SessionRegistry()
    with pytest.raises(InspectorUnavailableError) as caught:
        registry.attach(identity, target_hwnd=None, deadline=0)
    assert str(caught.value) == "Orders has closed. Start it again to keep inspecting."


def test_failure_keeps_a_known_application_name() -> None:
    from wintestkit.server import Server

    server = Server.__new__(Server)
    server.cfg = None
    error = InspectorUnavailableError("gone", code="processExited", app="Orders")
    data = server._inspector_failure(error.code, error)
    assert data["app"] == "Orders" and data["title"] == "Orders has closed."
