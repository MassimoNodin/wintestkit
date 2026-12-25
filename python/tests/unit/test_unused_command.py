from __future__ import annotations

import json
import os
from pathlib import Path

from wintestkit.cli import main


def _project(root: Path) -> None:
    (root / "pyproject.toml").write_text(
        '[tool.wintestkit.app]\nprocess="app.exe"\n', encoding="utf-8"
    )
    (root / "pages").mkdir()
    (root / "pages" / "main.py").write_text(
        "from wintestkit import Element, Page\n"
        "class Base(Page):\n"
        "    base = Element('Name', 'base')\n"
        "class Child(Base):\n"
        "    used = Element('Name', 'used')\n"
        "    unused = Element('Name', 'unused')\n"
        "class Mounted(Page):\n"
        "    child = Child()\n"
        "    own = Element('Name', 'own')\n"
        "class Orphan(Page):\n"
        "    abandoned = Element('Name', 'abandoned')\n",
        encoding="utf-8",
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_main.py").write_text(
        "def test_it(page):\n    page.used.click()\n", encoding="utf-8"
    )
    (root / "node_modules").mkdir()
    (root / "node_modules" / "ignored.py").write_text("bad syntax !!!", encoding="utf-8")


def test_cli_reports_only_static_unused_and_accounts_for_inheritance_mounts(tmp_path, capsys):
    _project(tmp_path)
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    names = {entry["name"] for entry in result["results"]}
    assert "abandoned" in names and "own" in names
    assert "base" not in names and "child" not in names and "used" not in names
    assert result["estimate"] is True
    assert not result["diagnostics"]


def test_syntax_or_encoding_errors_suppress_markers_safely(tmp_path, capsys):
    _project(tmp_path)
    (tmp_path / "flows").mkdir()
    (tmp_path / "flows" / "broken.py").write_bytes(b"\xff\xfe")
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["diagnostics"]
    assert result["results"] == []


def test_literal_dynamic_references_are_not_marked_unused(tmp_path, capsys):
    _project(tmp_path)
    (tmp_path / "tests" / "test_dynamic.py").write_text(
        'def test_it(page):\n    getattr(page, "abandoned").click()\n', encoding="utf-8"
    )
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert "abandoned" not in {entry["name"] for entry in result["results"]}


def test_unreadable_directory_suppresses_positive_findings(tmp_path, capsys, monkeypatch):
    _project(tmp_path)
    walk = os.walk

    def inaccessible_walk(root, *args, **kwargs):
        if callback := kwargs.get("onerror"):
            callback(PermissionError(13, "permission denied", str(tmp_path / "tests")))
        yield from walk(root, *args, **kwargs)

    monkeypatch.setattr("wintestkit.commands.unused.os.walk", inaccessible_walk)
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["diagnostics"]
    assert result["results"] == []


def test_unknown_dynamic_access_and_unresolved_import_suppress_unused(tmp_path, capsys):
    _project(tmp_path)
    path = tmp_path / "tests" / "test_dynamic.py"
    path.write_text("def test_it(page, name):\n    getattr(page, name)\n", encoding="utf-8")
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["results"] == []
    assert result["status"] == "partial" and not result["complete"]
    path.write_text("from pages.main import missing\n", encoding="utf-8")
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == []


def test_window_and_root_are_used_by_the_other_elements_of_their_page(tmp_path, capsys):
    _project(tmp_path)
    (tmp_path / "pages" / "windows.py").write_text(
        "from wintestkit import Element, Page, Window\n"
        "class Orders(Page):\n"
        "    window = Window('AutomationId', 'Orders')\n"
        "    forgotten = Element('Name', 'forgotten')\n"
        "class Address(Page):\n"
        "    root = Element('AutomationId', 'Address')\n"
        "    street = Element('Name', 'street')\n"
        "class OnlyOpened(Page):\n"
        "    window = Window('AutomationId', 'About')\n"
        "class NeverOpened(Page):\n"
        "    window = Window('AutomationId', 'Old')\n",
        encoding="utf-8",
    )
    (tmp_path / "tests" / "test_about.py").write_text(
        "from pages.windows import OnlyOpened\n"
        "def test_about(app):\n    OnlyOpened(app).expect_open()\n",
        encoding="utf-8",
    )
    assert main(["--root", str(tmp_path), "unused", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)["results"]
    listed = [(item["name"], item["line"]) for item in found if "windows" in item["file"]]
    # Only the window of the page that has nothing else, and that nobody names, is reported.
    assert listed == [("forgotten", 4), ("street", 7), ("window", 11)]
