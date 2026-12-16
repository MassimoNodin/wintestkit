"""Cross-process navigation tokens fail closed and prune expired state."""

import os
import time
from pathlib import Path

import pytest

from wintestkit.live import generations


def test_tokens_record_and_prune(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(generations, "root_override", tmp_path)
    assert generations.navigation_token(1, "start") == ""
    assert generations.record_navigation(1, "start")
    first = generations.navigation_token(1, "start")
    assert first and generations.record_navigation(1, "start")
    assert generations.navigation_token(1, "start") != first
    old = tmp_path / "old.token"
    old.write_text("old")
    past = time.time() - generations.PRUNE_AFTER_SECONDS - 1
    os.utime(old, (past, past))
    assert generations.record_navigation(2, "start")
    assert not old.exists()


def test_unreadable_token_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(generations, "root_override", tmp_path)
    assert generations.record_navigation(1, "start")
    token = next(tmp_path.glob("*.token"))
    token.write_bytes(b"\xff")
    with pytest.raises(generations.NavigationStateError):
        generations.navigation_token(1, "start")
