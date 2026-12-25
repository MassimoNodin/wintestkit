"""What the MCP server tells an agent about its tools, and about a call with a wrong argument."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")
import anyio
from fakes import FakeApp
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from wintestkit.mcp_server.permissions import Permissions
from wintestkit.mcp_server.server import create_server

_ALL = Permissions.from_flags(
    allow_inspect=True, trust_project=True, allow_managed=True, allow_run_flow=True
)


def _ask(root: Path, question: Callable[[ClientSession, Any], Awaitable[None]]) -> None:
    server, close = create_server(root, _ALL, factory=lambda cfg: FakeApp([]))

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await question(session, await session.initialize())
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()


def _error(root: Path, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []

    async def question(session: ClientSession, _greeting: Any) -> None:
        result = await session.call_tool(tool, arguments)
        assert result.is_error and result.structured_content is not None
        errors.append(result.structured_content["error"])

    _ask(root, question)
    return errors[0]


def _project(root: Path) -> Path:
    (root / "wintestkit.yaml").write_text("backend: uia\n", encoding="utf-8")
    return root


def test_every_argument_is_described_and_only_a_flow_acts(tmp_path: Path) -> None:
    async def question(session: ClientSession, greeting: Any) -> None:
        assert "search_definitions" in greeting.instructions
        tools = (await session.list_tools()).tools
        assert len(tools) == 15
        for tool in tools:
            for name, field in tool.input_schema["properties"].items():
                assert field.get("description", "").endswith("."), f"{tool.name} {name}"
            assert tool.annotations is not None
            acts = tool.name == "run_flow"
            assert tool.annotations.read_only_hint is not acts, tool.name
            assert tool.annotations.destructive_hint is acts, tool.name
            assert "ref" not in tool.input_schema["properties"], tool.name

    _ask(tmp_path, question)


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        (
            "find_usages",
            {},
            '"target" is missing. Give the page member as FILE::Page.member, such as '
            "pages/main.py::MainPage.save.",
        ),
        (
            "find_controls",
            {"automationID": "save"},
            'find_controls has no argument "automationID". Did you mean "automationId"?',
        ),
        (
            "lint",
            {"file": "pages.py"},
            'lint has no argument "file". It takes "strict".',
        ),
        (
            "list_open_pages",
            {"window": "Orders"},
            'list_open_pages takes no arguments; leave "window" out.',
        ),
        (
            "inspect_window",
            {"maxDepth": 99, "backend": "win32"},
            '"backend" has to be uia or wpf. "maxDepth" has to be a whole number from 0 to 50.',
        ),
        (
            "search_definitions",
            {"kinds": ["selector", "button"]},
            '"kinds[1]" has to be selector, component, page, intent or flow.',
        ),
        (
            "validate_locator",
            {"control": "ctl-1"},
            'Give "target", or "control" and "locator", not both.',
        ),
        (
            "run_flow",
            {"target": "tour", "arguments": {"rows": [1]}},
            '"arguments.rows" has to be text, a number, true or false.',
        ),
        ("describe_page", {"target": 42}, '"target" has to be text of at most 4096 characters.'),
    ],
)
def test_a_wrong_argument_is_named(
    tmp_path: Path, tool: str, arguments: dict[str, Any], message: str
) -> None:
    error = _error(_project(tmp_path), tool, arguments)
    assert (error["code"], error["message"]) == ("invalid-arguments", message)
    assert " ".join(item["message"] for item in error["details"]) == message


def test_a_flow_without_parameters_needs_no_arguments(tmp_path: Path) -> None:
    error = _error(_project(tmp_path), "run_flow", {"target": "tour"})
    assert error["code"] == "unknown-flow"


@pytest.mark.parametrize(
    ("tool", "arguments"), [("search_definitions", {"text": "save"}), ("lint", {})]
)
def test_a_folder_without_a_project_is_named(
    tmp_path: Path, tool: str, arguments: dict[str, Any]
) -> None:
    error = _error(tmp_path, tool, arguments)
    assert error["code"] == "no-project"
    assert error["recovery"] == "Start the server with --root and the project's folder."
