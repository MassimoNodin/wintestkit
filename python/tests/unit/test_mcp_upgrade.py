"""The MCP server notices that WinTestKit was upgraded while it runs."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

from mcp.types import CallToolRequestParams

import wintestkit
from wintestkit.mcp_server import upgrade
from wintestkit.mcp_server.permissions import Permissions
from wintestkit.mcp_server.server import create_server


def _call(root: Path, name: str) -> dict[str, Any]:
    server, close = create_server(root, Permissions.from_flags())
    try:
        handler = server.get_request_handler("tools/call")
        assert handler is not None
        params = CallToolRequestParams(name=name, arguments={})
        result = asyncio.run(handler.handler(None, params))  # type: ignore[arg-type]
        return result.structured_content
    finally:
        close()


def test_reads_the_version_of_the_installed_source() -> None:
    assert upgrade.installed_version() == wintestkit.__version__


@pytest.mark.parametrize("name", ["list_flows", "inspect_window"])
def test_every_tool_asks_for_a_restart_after_an_upgrade(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "__init__.py"
    source.write_text('__version__ = "99.0.0"\n', encoding="utf-8")
    monkeypatch.setattr(wintestkit, "__file__", str(source))
    error = _call(tmp_path, name)["error"]
    assert error["code"] == "restart-required"
    assert f"from {wintestkit.__version__} to 99.0.0" in error["message"]
    assert "Restart" in error["recovery"]


def test_answers_while_the_version_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(wintestkit, "__file__", str(tmp_path / "missing.py"))
    (tmp_path / "wintestkit.yaml").write_text("", encoding="utf-8")
    assert "error" not in _call(tmp_path, "list_flows")
