"""Stdio and permission tests for the optional MCP server."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import wintestkit

pytest.importorskip("mcp")


def test_stdio_static_permissions_and_eof(tmp_path: Path) -> None:
    poison = tmp_path / "poison.py"
    marker = tmp_path / "imported"
    poison.write_text(f"open({str(marker)!r}, 'w').write('bad')\n", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-m", "wintestkit", "mcp", "--stdio", "--root", str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdin and process.stdout and process.stderr

    def request(message: dict[str, Any]) -> dict[str, Any]:
        assert process.stdin and process.stdout
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()
        return json.loads(process.stdout.readline())

    try:
        response = request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "fixture", "version": "1"},
                },
            }
        )
        assert response["result"]["serverInfo"]["version"] == wintestkit.__version__
        process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        process.stdin.flush()
        listed = request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {item["name"] for item in listed["result"]["tools"]}
        assert names == {
            "describe_page",
            "search_definitions",
            "find_usages",
            "find_duplicates",
            "lint",
            "list_flows",
        }
        denied = request(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "inspect_window",
                    "arguments": {},
                },
            }
        )
        assert denied["result"]["structuredContent"]["error"]["flag"] == "--allow-inspect"
        malformed = request(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "describe_page",
                    "arguments": {"target": 42},
                },
            }
        )
        assert malformed["result"]["structuredContent"]["error"]["code"] == "invalid-arguments"
        request(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "search_definitions",
                    "arguments": {"text": "poison"},
                },
            }
        )
        for index, (name, arguments) in enumerate(
            (
                ("find_usages", {"target": "poison.py::Page.field"}),
                ("find_duplicates", {}),
                ("lint", {}),
                ("list_flows", {}),
                ("find_duplicates", {"live": True}),
                ("find_existing_definitions", {"control": "invalid"}),
                ("suggest_locator", {"control": "invalid"}),
                ("validate_locator", {"target": "poison.py::Page.field"}),
                ("coverage", {}),
                ("run_flow", {"target": "poison", "arguments": {}}),
                ("find_controls", {"name": "x"}),
                ("get_control_properties", {"control": "invalid"}),
                ("list_open_pages", {}),
            ),
            10,
        ):
            result = request(
                {
                    "jsonrpc": "2.0",
                    "id": index,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
            )
            if name in {
                "find_existing_definitions",
                "suggest_locator",
                "validate_locator",
                "coverage",
                "run_flow",
                "find_controls",
                "get_control_properties",
                "list_open_pages",
            } or arguments.get("live"):
                assert result["result"]["structuredContent"]["error"]["code"] == "permission-denied"
        assert not marker.exists()
        process.stdin.close()
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        process.stderr.close()


def test_flow_prerequisites() -> None:
    process = subprocess.run(
        [sys.executable, "-m", "wintestkit", "mcp", "--stdio", "--allow-run-flow"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert process.returncode == 2
    assert "--trust-project" in process.stderr and "--allow-inspect" in process.stderr


def test_missing_sdk_hint(tmp_path: Path) -> None:
    import os

    (tmp_path / "sitecustomize.py").write_text(
        "import sys, importlib.abc\n"
        "class Block(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'mcp' or fullname.startswith('mcp.'):\n"
        "            raise ModuleNotFoundError('blocked')\n"
        "sys.meta_path.insert(0, Block())\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(tmp_path) + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.run(
        [sys.executable, "-m", "wintestkit", "mcp", "--stdio"],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert process.returncode == 3
    assert process.stderr.strip() == 'Install the MCP extra: pip install "wintestkit[mcp]"'


def test_project_print_does_not_corrupt_stdio(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\nbackend = 'uia'\n", encoding="utf-8"
    )
    (tmp_path / "pages.py").write_text(
        "print('project output')\n"
        "from wintestkit import Page, Window, Element\n"
        "class OrderPage(Page):\n"
        "    window = Window('Name', 'Orders')\n"
        "    save = Element('AutomationId', 'save')\n",
        encoding="utf-8",
    )
    script = """
import sys
sys.path.insert(0, sys.argv[2])
from fakes import FakeApp, FakeElement, stabilize
from wintestkit.engine import query
from wintestkit.live import inspection
inspection.process_start = lambda pid: "2026-01-01T00:00:00Z"
from wintestkit.mcp_server import server
from wintestkit.mcp_server.live import LiveContext
from wintestkit.mcp_server.permissions import Permissions
from pathlib import Path
query.make_condition = lambda **props: props
app = FakeApp([stabilize(FakeElement('Window', 'Orders', children=[FakeElement('Button', 'Save', 'save')]))])
class Context(LiveContext):
    def __init__(self, root, **options):
        super().__init__(root, lambda cfg: app, **options)
server.LiveContext = Context
server.serve(Path(sys.argv[1]), Permissions.from_flags(allow_inspect=True, trust_project=True))
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path), str(Path(__file__).parent)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdin and process.stdout and process.stderr

    def request(message: dict[str, Any]) -> dict[str, Any]:
        assert process.stdin and process.stdout
        process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()
        return json.loads(process.stdout.readline())

    try:
        request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "fixture", "version": "1"},
                },
            }
        )
        process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        process.stdin.flush()
        result = request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "validate_locator",
                    "arguments": {"target": "pages.py::OrderPage.save"},
                },
            }
        )
        assert result["result"]["structuredContent"]["passed"]
        process.stdin.close()
        assert process.wait(timeout=15) == 0
        assert "project output" in process.stderr.read()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
        process.stderr.close()


@pytest.mark.parametrize(
    ("tool", "arguments", "command"),
    [
        (
            "find_usages",
            {"target": "pages.py::OrderPage.save"},
            ["usages", "pages.py::OrderPage.save"],
        ),
        ("find_duplicates", {}, ["duplicates"]),
        ("lint", {"strict": True}, ["lint", "--strict"]),
        ("list_flows", {"text": "example"}, ["flow", "list", "example"]),
    ],
)
def test_offline_cli_parity(
    tmp_path: Path, tool: str, arguments: dict[str, Any], command: list[str]
) -> None:
    from wintestkit.mcp_server.registry import TOOLS

    (tmp_path / "pages.py").write_text(
        "from wintestkit import Page, Element\nclass OrderPage(Page):\n    save = Element('AutomationId', 'save')\n"
    )
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\nbackend = 'uia'\n")
    expected = subprocess.run(
        [sys.executable, "-m", "wintestkit", "--root", str(tmp_path), *command, "--json"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    document = json.loads(expected.stdout)
    actual = next(item for item in TOOLS if item.name == tool).handler(tmp_path, arguments)
    assert actual == document
