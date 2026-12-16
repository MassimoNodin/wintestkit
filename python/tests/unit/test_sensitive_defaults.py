"""Defaults of password-like parameters are never shown, and a run that relies on one withholds
the flow's output (its value is only known inside the flow)."""

from __future__ import annotations

import json
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from test_flow_cli import Project, project  # noqa: F401  (fixture)

from wintestkit.cli import main
from wintestkit.flows_service import DEFAULT_WITHHELD
from wintestkit.sensitive import REDACTED, is_sensitive_name

SECRETS = ("hunter2-default", "tok-default-9", "page-secret-1", "computed-key")

SECURE = dedent(
    '''
    import os

    KEY_SOURCE = "K"


    def sign_in(app, user: str = "admin", password: str = "hunter2-default", *,
                token="tok-default-9", api_key: str = os.environ.get(KEY_SOURCE, "computed-key"),
                note: str = "plain-note"):
        """Sign in with the stored account."""
        print(f"USING={password} {token} {api_key}")
        raise RuntimeError(f"rejected {password}")


    def required_secret(app, password: str, note: str = "plain-note"):
        print(f"NOTE={note}")
    '''
)

PAGE = dedent(
    """
    from wintestkit import Element, Page, Window


    class Login(Page):
        window = Window("Name", "Login")
        ok = Element("AutomationId", "ok")

        def log_in(self, user: str = "admin", password: str = "page-secret-1") -> None:
            self.ok.click()
    """
)


@pytest.fixture
def secure(project: Project) -> Project:  # noqa: F811
    (project.root / "flows" / "secure.py").write_text(SECURE, encoding="utf-8")
    (project.root / "pages" / "login.py").write_text(PAGE, encoding="utf-8")
    return project


def _no_secret(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text


def test_the_rule_matches_password_like_names() -> None:
    assert all(map(is_sensitive_name, ("password", "api_key", "accessToken", "PWD", "auth")))
    assert not any(map(is_sensitive_name, ("user", "note", "count")))


def test_flow_list_hides_sensitive_defaults(
    secure: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = secure.json(capsys, "list", "sign_in")
    assert code == 0
    flow = document["results"][0]
    _no_secret(json.dumps(document))
    parameters = {p["name"]: p for p in flow["parameters"]}
    assert parameters["password"]["default"] == REDACTED
    assert parameters["token"]["default"] == REDACTED
    assert parameters["api_key"]["default"] == REDACTED  # computed: the whole expression
    assert parameters["user"]["default"] == "'admin'"
    assert parameters["note"]["default"] == "'plain-note'"
    assert f"password: str = {REDACTED}" in flow["signature"]
    assert f"token={REDACTED}" in flow["signature"]
    required = secure.json(capsys, "list", "required_secret")[1]["results"][0]
    assert {p["name"]: p["default"] for p in required["parameters"]}["password"] is None
    code, text, _ = secure.run(capsys, "list", "sign_in")
    assert code == 0 and "sign_in" in text and "'admin'" in text
    _no_secret(text)


def test_find_and_describe_hide_sensitive_defaults(
    secure: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    for command in (["find", "sign_in"], ["find", "log_in"], ["describe", "pages/login.py::Login"]):
        capsys.readouterr()
        assert main(["--root", str(secure.root), *command, "--json"]) == 0
        out = capsys.readouterr().out
        _no_secret(out)
        assert REDACTED in out
        assert main(["--root", str(secure.root), *command]) == 0
        _no_secret(capsys.readouterr().out)


def test_a_rejected_run_does_not_show_sensitive_defaults(
    secure: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = secure.json(capsys, "run", "flows/secure.py::sign_in", "--arg", "bogus=1")
    assert code == 2
    _no_secret(json.dumps(document))
    code, out, err = secure.run(capsys, "run", "flows/secure.py::sign_in", "--arg", "bogus=1")
    assert code == 2
    _no_secret(out + err)
    assert secure.app.calls == []


def test_a_run_using_a_sensitive_default_withholds_output(
    secure: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = secure.json(capsys, "run", "flows/secure.py::sign_in")
    assert code == 1
    result = document["results"][0]
    _no_secret(json.dumps(document))
    assert result["status"] == "failed"
    assert result["output"]["text"] == DEFAULT_WITHHELD
    assert result["message"] == DEFAULT_WITHHELD
    code, out, err = secure.run(capsys, "run", "flows/secure.py::sign_in")
    _no_secret(out + err)


def test_supplying_every_sensitive_value_keeps_output_visible(
    secure: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    code, document = secure.json(
        capsys, "run", "flows/secure.py::required_secret", "--arg", "password=long-enough-1"
    )
    assert code == 0
    assert "NOTE=plain-note" in document["results"][0]["output"]["text"]


def test_mcp_tools_hide_sensitive_defaults(secure: Project) -> None:
    pytest.importorskip("mcp")
    from wintestkit.mcp_server.registry import TOOLS
    from wintestkit.mcp_server.sanitize import Sanitizer

    tools = {tool.name: tool for tool in TOOLS}
    calls: list[tuple[str, dict[str, Any]]] = [
        ("list_flows", {"text": "sign_in"}),
        ("search_definitions", {"text": "log_in"}),
        ("describe_page", {"target": "pages/login.py::Login"}),
    ]
    sanitizer = Sanitizer(secure.root)
    for name, arguments in calls:
        raw = tools[name].handler(secure.root, arguments)
        for document in (raw, sanitizer.document(raw)):
            text = json.dumps(document)
            _no_secret(text)
            assert REDACTED in text


def test_sensitive_defaults_in_the_inventory_stay_raw_for_validation(secure: Project) -> None:
    from wintestkit.flows_service import find_flow, validate_flow_arguments
    from wintestkit.inventory import build_inventory

    flow = find_flow(build_inventory(Path(secure.root)), "flows/secure.py::sign_in")
    check = validate_flow_arguments(flow, [])
    assert check.ok and check.defaults["password"] == "'hunter2-default'"
