"""MCP, CLI and editor parity on the same fake application."""

from __future__ import annotations

import json
import time
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from rpc_support import request
from test_lookup import build_project

pytest.importorskip("mcp")

from wintestkit.cli import main
from wintestkit.mcp_server.live import LiveContext


def test_live_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = build_project(tmp_path, monkeypatch)
    context = LiveContext(tmp_path, lambda cfg: project.app)
    stop = Event()

    def mcp(name: str, args: dict[str, Any]) -> dict[str, Any]:
        return context.call(name, args, time.monotonic() + 30, stop)

    def cli(*args: str) -> dict[str, Any]:
        capsys.readouterr()
        main(["--root", str(tmp_path), *args, "--json"])
        return json.loads(capsys.readouterr().out)

    try:
        inspected = mcp("find_controls", {"automationId": "saveButton"})
        node = inspected["results"][0]
        control = node["sessionRef"]
        portable = context.entry(control).ref.encode()
        found = mcp("find_existing_definitions", {"control": control})
        locate = cli("locate", "--ref", portable)

        def bindings(doc: dict[str, Any]) -> set[tuple[str, str, str, str]]:
            return {
                (entry["id"], b["pageId"], b["path"], b["locator"])
                for entry in doc["results"][0]["exact"]
                for b in entry["bindings"]
            }

        assert bindings(found) == bindings(locate)
        request(project.server, project.output, "initialize", {"root": str(tmp_path)})
        registered = project.server._register(project.nodes["save"])
        rpc = request(
            project.server, project.output, "inspect.definitions", {"nodeId": registered["nodeId"]}
        )["result"]
        rpc_bindings = {
            (entry["id"], b["pageId"], b["path"], b["locator"])
            for entry in rpc["definitions"]
            for b in entry["bindings"]
        }
        assert bindings(found) == rpc_bindings
        target = "page.py::FixturePage.save"
        checked = mcp("validate_locator", {"target": target})["results"][0]
        cli_check = cli("check", target)["results"][0]
        rpc_check = request(
            project.server,
            project.output,
            "element.check",
            {"file": "page.py", "qualname": "FixturePage.save"},
        )["result"]
        for key in ("status", "element", "message"):
            assert checked.get(key) == cli_check.get(key) == rpc_check.get(key)
        suggestion = mcp("suggest_locator", {"control": control})["results"][0]
        cli_suggestion = cli("suggest", "--ref", portable)["results"][0]
        for key in ("status", "action", "message", "reuse", "repair"):
            assert suggestion.get(key) == cli_suggestion.get(key)
        coverage = mcp("coverage", {})
        cli_coverage = cli("coverage")
        for key in ("counts", "denominator", "peerless", "hidden"):
            assert coverage[key] == cli_coverage[key]
        duplicates = mcp("live_duplicates", {})
        cli_duplicates = cli("duplicates", "--live")
        for key in ("mode", "results", "exclusions"):
            assert duplicates[key] == cli_duplicates[key]
    finally:
        context.close()
