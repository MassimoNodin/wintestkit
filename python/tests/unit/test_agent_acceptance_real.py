"""Opt-in owned WPF fixture smoke.

Requires Windows, WTK_INSPECTOR_REAL=1, an isolated interactive desktop, the built
net10 x64 fixture, matching inspector payload, and a usable .NET runtime. The test
starts and terminates only its own fixture process.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest
from live_dotnet import live_dotnet_root
from test_agent_acceptance import copy_example, files, run
from test_inspector_owned_integration import FIXTURE, PAYLOAD, _control

from wintestkit import runtime
from wintestkit.app import App
from wintestkit.commands import common
from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector.probe import identify
from wintestkit.uia import win32


def sources(root: Path) -> dict[str, bytes]:
    """The project's own files: no bytecode, and no object previews (an ignored cache)."""
    return {
        name: data
        for name, data in files(root).items()
        if "__pycache__" not in name and not name.startswith("object-previews/")
    }


pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("WTK_INSPECTOR_REAL") != "1",
    reason="requires explicitly enabled owned Windows fixture",
)


def test_owned_fixture_right_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = copy_example(tmp_path, "wpf-fixture-tests")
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
                # Wait for the window too: the agent can answer before it is shown.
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
        code, doc = run(root, capsys, "inspect", "--objects", "--name", "Scoped suggestion")
        assert code == 0 and doc["complete"]
        right = next(node for node in doc["results"] if "SuggestionRight" in str(node["ancestors"]))
        page = root / "pages.py"
        untouched = sources(root)
        # The example matches the button itself, so the right-hand mount is the one exact binding.
        code, doc = run(root, capsys, "locate", "--ref", right["ref"])
        assert code == 0 and doc["complete"] and doc["results"][0]["status"] == "exact"
        bindings = [b["target"] for entry in doc["results"][0]["exact"] for b in entry["bindings"]]
        assert bindings == ["pages.py::FixturePage.right.suggestion"]
        assert sources(root) == untouched
        # Loosened in this copy, the selector also matches the Text element WPF exposes inside
        # the button: it is reported as ambiguous, never as a verified match.
        original = page.read_text(encoding="utf-8")
        anchor = '    suggestion = Button(["ControlType", "Name"], ["Button", "Scoped suggestion"])'
        loose = '    suggestion = Button("Name", "Scoped suggestion")'
        assert original.count(anchor) == 1
        page.write_text(original.replace(anchor, loose), encoding="utf-8")
        code, doc = run(root, capsys, "locate", "--ref", right["ref"])
        assert code == 0 and doc["complete"] and doc["results"][0]["status"] == "ambiguous"
        page.write_text(original, encoding="utf-8")
        # The fixture has the same child in both boxes; make it undeclared in this copy.
        original = page.read_text(encoding="utf-8")
        page.write_text(original.replace(anchor, ""), encoding="utf-8")
        before = sources(root)
        code, doc = run(root, capsys, "locate", "--ref", right["ref"])
        assert code == 0 and doc["complete"] and not doc["results"][0]["exact"]
        best = doc["results"][0]["ownership"]["recommendations"][0]
        assert best["class"]["id"] == "pages.py::SuggestionBox"
        assert best["candidate"]["verified"]
        member = best["candidate"]["attributeName"]
        assert best["affects"] == [
            f"pages.py::FixturePage.left.{member}",
            f"pages.py::FixturePage.right.{member}",
        ]
        code, doc = run(root, capsys, "suggest", "--ref", right["ref"])
        assert code == 0 and doc["complete"]
        candidate = doc["results"][0]["ownership"]["recommendations"][0]["candidate"]
        assert candidate["verified"] and candidate["relativeTo"] == "pages.py::FixturePage.right"
        source = page.read_text(encoding="utf-8")
        root_line = '    root = Element("AutomationId", "SuggestionLeft")'
        assert source.count(root_line) == 1
        page.write_text(
            source.replace(root_line, root_line + f"\n    {member} = " + candidate["code"]),
            encoding="utf-8",
        )
        for side in ("left", "right"):
            code, doc = run(root, capsys, "check", f"pages.py::FixturePage.{side}.{member}")
            assert code == 0 and doc["complete"] and doc["results"][0]["status"] == "found"
            assert doc["results"][0]["matchCount"] == 1
        for command in ("lint", "duplicates"):
            code, doc = run(root, capsys, command)
            assert code == 0 and doc["complete"] and not doc["results"]
        after = sources(root)
        assert set(after) == set(before) and all(
            after[k] == before[k] for k in before if k != "pages.py"
        )
    finally:
        runtime.reset()
        if target.poll() is None:
            target.terminate()
        target.wait(timeout=5)
