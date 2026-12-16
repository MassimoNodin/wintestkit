"""Opt-in owned WPF fixture: live duplicates and MCP validation reach WPF objects through their
automation peers.

Requires Windows, WTK_INSPECTOR_REAL=1, an isolated interactive desktop, the built net10 x64
fixture, matching inspector payload, and a usable .NET runtime. The test starts and terminates
only its own fixture process.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from live_dotnet import live_dotnet_root
from test_agent_acceptance import copy_example, run
from test_inspector_owned_integration import FIXTURE, PAYLOAD, _control

from wintestkit import runtime
from wintestkit.app import App
from wintestkit.commands import common
from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector.probe import identify
from wintestkit.uia import win32

pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("WTK_INSPECTOR_REAL") != "1",
    reason="requires explicitly enabled owned Windows fixture",
)

FANCY = '    fancy = Button(\n        ["AutomationId", "ClrInstanceOf", "DataContext.Label"],'
AGAIN = '    fancy_again = Button("AutomationId", "FancyAutomationId")\n'
# With backend "uia" nothing goes through the inspector, so the refusal does not apply.
PLAIN = """

class PlainPage(Page):
    window = Window("Name", "WinTestKit WPF Fixture")
    fixture_control = Button("AutomationId", "FixtureControl")
"""


def test_owned_fixture_wpf_duplicates_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = copy_example(tmp_path, "wpf-fixture-tests")
    page = root / "pages.py"
    source = page.read_text(encoding="utf-8")
    assert source.count(FANCY) == 1
    page.write_text(source.replace(FANCY, AGAIN + FANCY), encoding="utf-8")
    uia_root = copy_example(tmp_path / "uia", "wpf-fixture-tests")
    settings = uia_root / "pyproject.toml"
    text = settings.read_text(encoding="utf-8")
    assert text.count('backend = "auto"') == 1
    settings.write_text(text.replace('backend = "auto"', 'backend = "uia"'), encoding="utf-8")
    plain_page = uia_root / "pages.py"
    plain_page.write_text(plain_page.read_text(encoding="utf-8") + PLAIN, encoding="utf-8")
    monkeypatch.syspath_prepend(str(PAYLOAD))
    environment = os.environ.copy()
    environment["DOTNET_ROOT_X64"] = live_dotnet_root()
    environment["DOTNET_MULTILEVEL_LOOKUP"] = "0"
    target = subprocess.Popen(
        [str(FIXTURE / "WinTestKit.Fixture.exe")],
        cwd=FIXTURE,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            assert target.poll() is None
            try:
                facts = identify(target.pid)
                if (
                    facts.wpf_loaded
                    and facts.runtime == "net10"
                    and win32.top_level_windows({target.pid})
                ):
                    _control(target.pid)
                    break
            except (OSError, InspectorUnavailableError):
                pass
            assert time.monotonic() < deadline
            time.sleep(0.1)
        app = App.attach(pid=target.pid)
        monkeypatch.setattr(common, "attach_app", lambda cfg, **kwargs: app)

        # The managed definition and the UI Automation one reach the same button.
        code, doc = run(root, capsys, "duplicates", "--live")
        assert code == 0, doc
        groups = [
            group
            for group in doc["results"]
            if {d["definition"]["id"].rsplit(".", 1)[-1] for d in group["declarations"]}
            == {"fancy", "fancy_again"}
        ]
        assert [g["kind"] for g in groups] == ["duplicate"], json.dumps(doc, indent=1)
        assert groups[0]["identityBasis"] == "uia-peer"
        assert not any(e.get("target", "").endswith(".fancy") for e in doc["exclusions"]), doc[
            "exclusions"
        ]

        pytest.importorskip("mcp")
        from wintestkit.mcp_server.failures import ToolFailure
        from wintestkit.mcp_server.live import LiveContext

        def call(context: LiveContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
            return context.call(name, args, time.monotonic() + 30, Event())

        fancy = {"target": "pages.py::FixturePage.fancy"}
        granted = LiveContext(root, lambda cfg: app, managed=True)
        (evidence,) = call(granted, "validate_locator", fancy)["results"]
        assert evidence["status"] == "found" and evidence.get("sessionRef"), evidence
        assert granted.session.lookup(evidence["sessionRef"]).ref.backend == "wpf"
        found = call(granted, "find_existing_definitions", {"control": evidence["sessionRef"]})
        targets = [b["target"] for e in found["results"][0]["exact"] for b in e["bindings"]]
        assert "pages.py::FixturePage.fancy" in targets
        granted.close()
        refused = LiveContext(root, lambda cfg: app)
        with pytest.raises(ToolFailure) as denied:
            call(refused, "validate_locator", fancy)
        assert denied.value.code == "permission-denied"
        # With backend "auto" a WPF window resolves through the inspector, so even a plain
        # AutomationId definition on this page needs --allow-managed.
        with pytest.raises(ToolFailure) as denied:
            call(refused, "validate_locator", {"target": "pages.py::FixturePage.fixture_control"})
        assert denied.value.code == "permission-denied"
        refused.close()
        uia = LiveContext(uia_root, lambda cfg: app)
        (plain,) = call(uia, "validate_locator", {"target": "pages.py::PlainPage.fixture_control"})[
            "results"
        ]
        assert plain["status"] == "found", plain  # backend "uia": the refusal does not apply
        uia.close()
    finally:
        runtime.reset()
        if target.poll() is None:
            target.terminate()
        target.wait(timeout=5)
