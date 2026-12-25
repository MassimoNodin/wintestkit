"""What a test typed with ``secret=True`` stays out of every file, event and message."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from wintestkit import artifacts, hidden_text
from wintestkit.engine import snapshot, treedump
from wintestkit.hidden_text import hide, hide_key_segments, hide_keys, scrub, scrub_data
from wintestkit.uia import screenshot


@pytest.fixture(autouse=True)
def forgotten() -> Iterator[None]:
    hidden_text.forget()
    yield
    hidden_text.forget()


def test_nothing_changes_while_nothing_is_hidden() -> None:
    data = {"text": "hunter2"}
    assert scrub("hunter2") == "hunter2"
    assert scrub_data(data) is data


@pytest.mark.parametrize("secret", ["hunter2", 'a"b\\c<d>&é', "line one\nline two", "it's"])
def test_a_text_is_replaced_however_it_is_written(secret: str) -> None:
    import html

    hide(secret)
    for written in (
        secret,
        json.dumps(secret),
        json.dumps(secret, ensure_ascii=False),
        repr(secret),
        html.escape(secret),
    ):
        shown = scrub(f"value={written}.")
        assert "***" in shown
        for part in ("hunter2", "a", "line one", "line two", "it"):
            assert part not in shown.replace("value", "")


def test_each_line_of_a_text_is_hidden_by_itself() -> None:
    hide("first line\nsecond line")
    assert scrub("Edit 'second line'") == "Edit '***'"


def test_a_text_that_was_cut_off_is_hidden_too() -> None:
    hide("0123456789abcdefghijklmnopqrstuvwxyz")
    assert scrub('Text "0123456789abcdefghij…"') == 'Text "***…"'
    assert scrub("0123456789") == "0123456789"  # too short to say it is the same text


def test_a_short_text_is_replaced_only_where_it_stands_alone() -> None:
    hide("7")
    assert scrub("7 of 17 (7)") == "*** of 17 (***)"


def test_keys_are_hidden_as_the_text_they_make() -> None:
    hide_keys("4 7 1 1 Enter")
    hide_key_segments("^ahunter2[Enter]")
    assert scrub("PIN 4711, hunter2") == "PIN ***, ***"


def test_names_that_identify_something_stay_as_they_are() -> None:
    hide("test_login")
    hide("1234")
    event = {
        "event": "test_end",
        "id": "test_login",
        "message": "test_login",
        "step": {"action": "type", "args": {"value": 1234, "items": ("1234", 12345, True)}},
    }
    assert scrub_data(event) == {
        "event": "test_end",
        "id": "test_login",
        "message": "***",
        "step": {"action": "type", "args": {"value": "***", "items": ("***", 12345, True)}},
    }


def test_the_files_of_a_failure_do_not_hold_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hide("s3cret token")
    window = SimpleNamespace(name="Login s3cret token", native_window_handle=0)
    monkeypatch.setattr(artifacts, "evidence_window", lambda app: window)
    monkeypatch.setattr(screenshot, "capture_app_window", lambda hwnd: object())
    monkeypatch.setattr(screenshot, "save", lambda image, path: path)
    monkeypatch.setattr(treedump, "dump", lambda *a, **k: 'Edit #Token "s3cret token"\n')
    monkeypatch.setattr(snapshot, "app_sessions", lambda app: [object()])
    monkeypatch.setattr(
        snapshot,
        "snapshot",
        lambda *a, **k: {"processes": [{"roots": [{"Text": "s3cret token"}]}]},
    )
    app: Any = object()
    captured = artifacts.capture_failure(app, tmp_path)
    assert captured.window_title == "Login ***"
    baseline = artifacts.capture_tree_text(app)
    assert baseline is not None and "s3cret" not in baseline
    written = [path.read_text(encoding="utf-8") for path in tmp_path.iterdir() if path.is_file()]
    assert len(written) == 2
    assert all("***" in text and "s3cret" not in text for text in written)


def test_a_report_keeps_its_look_without_it() -> None:
    try:
        token = "s3cret token"
        raise ValueError(f"wrong token {token}")
    except ValueError:
        info = pytest.ExceptionInfo.from_current()
    hide("s3cret token")
    failure = info.getrepr(showlocals=True)
    report = SimpleNamespace(
        longrepr=failure, sections=[("Captured stdout call", "typed s3cret token")]
    )
    hidden_text.scrub_report(report)
    assert report.longrepr is failure
    assert "s3cret" not in str(failure) and "wrong token ***" in str(failure)
    assert failure.reprcrash is not None and "s3cret" not in failure.reprcrash.message
    assert report.sections == [("Captured stdout call", "typed ***")]
