import hashlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from technical_support import raises_technical

from wintestkit import __version__
from wintestkit.errors import InspectorUnavailableError
from wintestkit.inspector import payload


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "payload"
    root.mkdir()
    paths = ["x86.exe", "x64.exe", "net48.dll", "net8.dll", "net10.dll", "notice.txt"]
    for path in paths:
        (root / path).write_bytes(path.encode())
    manifest = {
        "schemaVersion": 1,
        "inspectorVersion": __version__,
        "protocolMajor": 2,
        "protocolMinor": 0,
        "sourceCommit": "a",
        "upstreamCommit": "b",
        "signed": False,
        "cells": [
            {"runtime": r, "architecture": a, "verified": False}
            for r in ("net48", "net8", "net10")
            for a in ("x86", "x64")
        ],
        "launchers": {"x86": paths[0], "x64": paths[1]},
        "agents": dict(zip(("net48", "net8", "net10"), paths[2:5], strict=True)),
        "files": [{"path": p, "sha256": hashlib.sha256(p.encode()).hexdigest()} for p in paths],
        "notices": [paths[5]],
    }

    def write():
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    write()
    monkeypatch.setattr(payload.resources, "files", lambda _: tmp_path)
    return SimpleNamespace(root=root, manifest=manifest, write=write)


def test_success_and_status(tree):
    result = payload.load_payload()
    result.verify()
    assert result.launcher_for("x86") == tree.root / "x86.exe"
    assert result.agent_for("net10") == tree.root / "net10.dll"
    status = payload.payload_status()
    assert status == {
        "installed": True,
        "version": __version__,
        "matches": True,
        "signed": False,
        "controller_architecture": payload.platform.machine(),
    }
    (tree.root / "x86.exe").write_bytes(b"tampered")
    with raises_technical(InspectorUnavailableError, "hash mismatch"):
        result.verify()
    assert payload.payload_status()["matches"] is False


def test_missing_package(monkeypatch):
    def missing(_):
        raise ModuleNotFoundError("missing")

    monkeypatch.setattr(payload.resources, "files", missing)
    with pytest.raises(InspectorUnavailableError) as exc:
        payload.load_payload()
    assert exc.value.code == "payloadMissing"
    assert payload.payload_status()["installed"] is False


def test_missing_manifest(tree):
    (tree.root / "manifest.json").unlink()
    with pytest.raises(InspectorUnavailableError):
        payload.load_payload()


def test_an_inspector_of_another_version_names_both_and_the_command(tree, tmp_path, monkeypatch):
    from wintestkit.config import load_config
    from wintestkit.doctor import _check_inspector  # pyright: ignore[reportPrivateUsage]

    tree.manifest["inspectorVersion"] = "0.3.0rc9"
    tree.write()
    title = f"The inspector is version 0.3.0rc9, but WinTestKit is {__version__}."
    step = f'Run pip install "wintestkit[inspector]=={__version__}".'
    with pytest.raises(InspectorUnavailableError) as raised:
        payload.load_payload()
    assert raised.value.code == "payloadMismatch"
    assert str(raised.value) == f"{title} {step}"
    check = _check_inspector(load_config(tmp_path))
    assert (check.status, check.detail, check.hint) == ("warn", title, step)


@pytest.mark.parametrize("change", ["unknown", "malformed", "version", "traversal", "absolute"])
def test_invalid_manifest(tree, change):
    if change == "unknown":
        tree.manifest["extra"] = 1
    if change == "malformed":
        tree.manifest["cells"] = []
    if change == "version":
        tree.manifest["inspectorVersion"] = "9.9.9"
    if change == "traversal":
        tree.manifest["files"][0]["path"] = "../escape"
    if change == "absolute":
        tree.manifest["files"][0]["path"] = "C:/escape"
    tree.write()
    with pytest.raises(InspectorUnavailableError):
        payload.load_payload()


def test_junction_rejected(tree, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    junction = tree.root / "junction"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(target)], capture_output=True
    )
    if result.returncode:
        pytest.skip("Creating a Windows junction is not permitted")
    tree.manifest["files"][0]["path"] = "junction/file"
    tree.write()
    with raises_technical(InspectorUnavailableError, "reparse"):
        payload.load_payload()


def test_real_staged_payload(monkeypatch):
    package = Path(__file__).resolve().parents[3] / "inspector-payload/src/wintestkit_inspector"
    if not (package / "payload/manifest.json").is_file():
        pytest.skip("No staged inspector payload")
    monkeypatch.setattr(payload.resources, "files", lambda _: package)
    payload.load_payload().verify()


def test_staging_reuses_and_detects_partial_payload(tree, tmp_path, monkeypatch):
    monkeypatch.setattr(payload.sys, "prefix", str(tmp_path / "environment"))
    original = payload.load_payload()
    staged = payload.stage_payload(original, "x64", "net48")
    assert staged.root != tree.root
    assert staged.agent_for("net48").read_bytes() == (tree.root / "net48.dll").read_bytes()
    assert payload.stage_payload(original, "x64", "net48").root == staged.root
    staged.agent_for("net48").unlink()
    with pytest.raises(InspectorUnavailableError):
        staged.verify()
    replacement = payload.stage_payload(original, "x64", "net48")
    assert replacement.root == staged.root
    replacement.verify()


def test_staging_falls_back_when_prefix_unwritable(tree, tmp_path, monkeypatch):
    prefix = tmp_path / "blocked"
    prefix.write_text("not a directory")
    monkeypatch.setattr(payload.sys, "prefix", str(prefix))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    staged = payload.stage_payload(payload.load_payload(), "x64", "net48")
    assert staged.root.is_relative_to(tmp_path / "local" / "WinTestKit" / "inspector")
    staged.verify()


def test_staging_rejects_tampered_source(tree, tmp_path, monkeypatch):
    monkeypatch.setattr(payload.sys, "prefix", str(tmp_path / "environment"))
    original = payload.load_payload()
    original.agent_for("net48").write_bytes(b"changed")
    with raises_technical(InspectorUnavailableError, "hash mismatch"):
        payload.stage_payload(original, "x64", "net48")


def test_stage_only_selected_directories_and_reuses(tree, tmp_path, monkeypatch):
    for key, path in list(tree.manifest["launchers"].items()):
        new = f"launchers/{key}/{path}"
        (tree.root / new).parent.mkdir(parents=True, exist_ok=True)
        (tree.root / path).rename(tree.root / new)
        tree.manifest["launchers"][key] = new
        next(e for e in tree.manifest["files"] if e["path"] == path)["path"] = new
    for key, path in list(tree.manifest["agents"].items()):
        new = f"agents/{key}/{path}"
        (tree.root / new).parent.mkdir(parents=True, exist_ok=True)
        (tree.root / path).rename(tree.root / new)
        tree.manifest["agents"][key] = new
        next(e for e in tree.manifest["files"] if e["path"] == path)["path"] = new
    tree.write()
    monkeypatch.setattr(payload.sys, "prefix", str(tmp_path / "env"))
    original = payload.load_payload()
    for path in (
        tree.manifest["launchers"]["x86"],
        tree.manifest["agents"]["net8"],
        tree.manifest["agents"]["net10"],
    ):
        (tree.root / path).unlink()
    staged = payload.stage_payload(original, "x64", "net48")
    original.launcher_for("x64").unlink()
    original.agent_for("net48").unlink()
    assert payload.stage_payload(original, "x64", "net48").root == staged.root
    assert not (staged.root / tree.manifest["launchers"]["x86"]).exists()


def test_replace_race_reuses_valid_destination(tree, tmp_path, monkeypatch):
    monkeypatch.setattr(payload.sys, "prefix", str(tmp_path / "env"))
    original = payload.load_payload()
    real_replace = payload.os.replace

    def race(source, destination):
        real_replace(source, destination)
        raise PermissionError("another process published the file")

    monkeypatch.setattr(payload.os, "replace", race)
    staged = payload.stage_payload(original, "x64", "net48")
    staged.verify()
