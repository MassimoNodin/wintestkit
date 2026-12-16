"""Unit coverage for the shared JSON envelope contract."""

import json
from typing import Any

import pytest

from wintestkit import envelope
from wintestkit.commands import common
from wintestkit.errors import AppNotRunningError, ConfigError, WtkError
from wintestkit.targets import TargetError


@pytest.mark.parametrize(
    ("results", "complete", "status"),
    [([], True, "empty"), ([1], True, "ok"), ([], False, "partial")],
)
def test_status(results: list[int], complete: bool, status: str) -> None:
    doc = envelope.document("find", results=results, complete=complete)
    assert doc["status"] == status and doc["complete"] is complete


def test_truncation_and_error() -> None:
    doc = envelope.document("find", results=[1], truncated=envelope.Truncation("limit", 1, 2))
    assert doc["status"] == "partial" and doc["complete"] is False
    assert doc["truncated"] == {"reason": "limit", "limit": 1, "total": 2}
    error = envelope.error_document("find", code="usage", message="bad argument")
    assert error["status"] == "error" and error["complete"] is False
    assert error["error"] == {"code": "usage", "message": "bad argument"}


@pytest.mark.parametrize(
    ("exc", "exit_code", "error_code"),
    [
        (common.CommandError("bad", 2), 2, "usage"),
        (common.CommandError("unavailable", 3), 3, "environment"),
        (TargetError("bad target"), 2, "target"),
        (ConfigError("bad config"), 2, "config"),
        (AppNotRunningError("absent"), 3, "app-not-running"),
        (WtkError("failed"), 1, "failure"),
        (RuntimeError("private detail"), 4, "internal"),
        (KeyboardInterrupt(), 130, "cancelled"),
    ],
)
def test_exception_mapping(
    exc: BaseException, exit_code: int, error_code: str, capsys: Any
) -> None:
    def fail() -> Any:
        raise exc

    assert envelope.run_json("find", fail) == exit_code
    doc = json.loads(capsys.readouterr().out)
    assert doc["error"]["code"] == error_code
    if error_code == "internal":
        assert "private detail" not in doc["error"]["message"]
