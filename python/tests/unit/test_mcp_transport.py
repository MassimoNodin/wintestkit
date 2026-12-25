"""Real stdio transport lifecycle with an injected fake application."""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

_SCRIPT = r"""
import sys, time
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[2])
from fakes import FakeApp, FakeElement, stabilize
from wintestkit.engine import query
from wintestkit.live import inspection, generations
from wintestkit.mcp_server import server
from wintestkit.mcp_server.live import LiveContext
from wintestkit.mcp_server.permissions import Permissions
from wintestkit import flows_service
query.make_condition = lambda **props: props
inspection.process_start = lambda pid: '2026-01-01T00:00:00Z'
generations.root_override = Path(sys.argv[1]) / 'nav'
app = FakeApp([stabilize(FakeElement('Window', 'Orders', children=[FakeElement('Button', 'Save', 'save')]))])
class Context(LiveContext):
    def __init__(self, root, **options): super().__init__(root, lambda cfg: app, **options)
    def inspect(self, name, args, deadline, cancelled):
        if args.get('search') == 'slow': time.sleep(0.6)
        return super().inspect(name, args, deadline, cancelled)
server.LiveContext = Context
original = server.create_server
def create(root, permissions): return original(root, permissions, deadline=0.2)
server.create_server = create
def run(app, loader, flow, check, *, timeout, cancel=None, managed_denial=None):
    return SimpleNamespace(passed=True, to_dict=lambda: {'invalidated': {'references': True, 'reinspect': 'inspect_window'}})
flows_service.run_flow = run
server.serve(Path(sys.argv[1]), Permissions.from_flags(allow_inspect=True, trust_project=True, allow_run_flow=True))
"""


class Client:
    def __init__(self, root: Path) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", _SCRIPT, str(root), str(Path(__file__).parent)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self.process.stdin and self.process.stdout
        self.lines: queue.Queue[str] = queue.Queue()
        threading.Thread(
            target=lambda: [self.lines.put(line) for line in self.process.stdout], daemon=True
        ).start()
        self.send(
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
        assert "result" in self.read()
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, payload: dict[str, Any]) -> None:
        assert self.process.stdin
        self.process.stdin.write(json.dumps(payload) + "\n")
        self.process.stdin.flush()

    def read(self) -> dict[str, Any]:
        return json.loads(self.lines.get(timeout=15))

    def call(self, ident: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.send(
            {
                "jsonrpc": "2.0",
                "id": ident,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        return self.read()

    def close(self) -> None:
        assert self.process.stdin and self.process.stdout and self.process.stderr
        self.process.stdin.close()
        try:
            assert self.process.wait(timeout=15) == 0
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process.stdout.close()
            self.process.stderr.close()


def test_stdio_timeout_and_navigation(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\nbackend = 'uia'\n")
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows" / "tour.py").write_text("def tour(app):\n    pass\n")
    client = Client(tmp_path)
    try:
        node = client.call(2, "inspect_window", {"detail": "full"})["result"]["structuredContent"][
            "results"
        ][0]
        timed = client.call(3, "find_controls", {"search": "slow"})
        assert timed["result"]["structuredContent"]["error"]["code"] == "timeout"
        time.sleep(0.7)
        result = client.call(4, "run_flow", {"target": "flows/tour.py::tour", "arguments": {}})
        assert result["result"]["structuredContent"]["passed"]
        for index, ref in enumerate((node["sessionRef"], node["ref"]), 5):
            stale = client.call(index, "get_control_properties", {"control": ref})["result"][
                "structuredContent"
            ]
            assert (
                stale["error"]["code"] == "stale"
                and "inspect" in stale["error"]["recovery"].lower()
            )
    finally:
        client.close()
    second = Client(tmp_path)
    try:
        stale = second.call(2, "get_control_properties", {"control": node["sessionRef"]})["result"][
            "structuredContent"
        ]
        assert stale["error"]["code"] == "stale"
    finally:
        second.close()


def test_stdio_cancellation_keeps_server_alive(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\nbackend = 'uia'\n")
    client = Client(tmp_path)
    try:
        client.send(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "find_controls", "arguments": {"search": "slow"}},
            }
        )
        time.sleep(0.05)
        client.send(
            {
                "jsonrpc": "2.0",
                "method": "notifications/cancelled",
                "params": {"requestId": 2, "reason": "test"},
            }
        )
        # The SDK intentionally suppresses a response to a peer-cancelled request.
        time.sleep(0.7)
        assert client.lines.empty()
        assert client.call(3, "inspect_window", {})["result"]["structuredContent"]["results"]
    finally:
        client.close()
