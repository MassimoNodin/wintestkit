"""Bootstrap cleanup is best-effort and never removes leftover files."""

import logging
import os
import time
import uuid
from pathlib import Path

import pytest

from wintestkit.inspector import bootstrap


def test_cleanup_retries_and_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    directory = tmp_path / "session"
    directory.mkdir()
    path = directory / "settings.json"
    path.write_text("x")
    calls = {"unlink": 0, "rmdir": 0}
    original_unlink = Path.unlink

    def unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self == path:
            calls["unlink"] += 1
            raise PermissionError("sharing violation")
        original_unlink(self, *args, **kwargs)

    def rmdir(self: Path) -> None:
        calls["rmdir"] += 1
        raise OSError(145, "directory not empty")

    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(Path, "rmdir", rmdir)
    monkeypatch.setattr(bootstrap.time, "sleep", lambda _: None)
    with caplog.at_level(logging.WARNING):
        bootstrap.Bootstrap("id", "pipe", path, directory, tmp_path, "token").cleanup()
    assert calls == {"unlink": 10, "rmdir": 10}
    assert "sharing violation" in caplog.text and "directory not empty" in caplog.text


def test_cleanup_reparse_is_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "settings"
    path.write_text("x")

    def reject(*args: object) -> None:
        raise ValueError("reparse point")

    monkeypatch.setattr(bootstrap, "_no_reparse", reject)
    bootstrap.Bootstrap("id", "pipe", path, tmp_path, tmp_path, "token").cleanup()
    assert path.exists() and "reparse point" in caplog.text


def test_sweep_only_removes_old_empty_uuid_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, full, young, reparse = (tmp_path / str(uuid.uuid4()) for _ in range(4))
    named = tmp_path / "other"
    for folder in (old, full, young, reparse, named):
        folder.mkdir()
    (full / "file").write_text("x")
    for folder in (old, full, reparse, named):
        os.utime(folder, (time.time() - 700, time.time() - 700))
    original = bootstrap._no_reparse

    def check(path: Path, root: Path) -> None:
        if path == reparse:
            raise ValueError("reparse")
        original(path, root)

    monkeypatch.setattr(bootstrap, "_no_reparse", check)
    bootstrap._sweep(tmp_path, tmp_path)
    assert not old.exists()
    assert all(p.exists() for p in (full, young, reparse, named))
