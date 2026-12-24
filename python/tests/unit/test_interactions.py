"""What a step did to the screen, recorded for the replay: no real input is sent."""

import itertools
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeElement

from wintestkit import runtime
from wintestkit.config import load_config
from wintestkit.engine import actions
from wintestkit.uia import input, patterns, win32
from wintestkit.uia.element import Rect


@pytest.fixture(autouse=True)
def fresh_runtime(tmp_path: Path) -> Iterator[None]:
    runtime.reset()
    runtime.set_config(load_config(tmp_path))
    yield
    runtime.reset()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Input batches that would have been sent (their sizes)."""
    batches: list[int] = []
    monkeypatch.setattr(input, "_send", lambda events: batches.append(len(events)))
    monkeypatch.setattr(input.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(input.win32, "await_answer", lambda hwnd, timeout: True)
    return batches


def interactions(record: runtime.StepRecord) -> list[dict[str, Any]]:
    return [{k: v for k, v in entry.items() if k != "time"} for entry in record.interactions]


def test_interactions_belong_to_the_running_step() -> None:
    heard: list[tuple[int, str]] = []
    runtime.add_interaction_listener(
        lambda record, entry: heard.append((record.seq, entry["kind"]))
    )
    runtime.record_interaction("click", x=1, y=2)  # no step: nothing to attach it to
    with runtime.step("click", "A.b", "") as record:
        runtime.note_target(5, 6, 7, 8)
        runtime.record_interaction("click", x=1, y=2, modifiers=None)
        runtime.record_interaction("keys", keys="Enter")
    assert interactions(record) == [
        {"kind": "click", "x": 1, "y": 2, "target": {"left": 5, "top": 6, "width": 7, "height": 8}},
        {"kind": "keys", "keys": "Enter"},  # the target was used by the click
    ]
    assert record.interactions[0]["time"] <= record.interactions[1]["time"]
    assert heard == [(1, "click"), (1, "keys")]
    assert record.to_dict()["interactions"] == record.interactions


def test_an_empty_target_is_not_noted() -> None:
    with runtime.step("click", "A.b", "") as record:
        runtime.note_target(5, 6, 0, 8)
        runtime.record_interaction("invoke")
    assert interactions(record) == [{"kind": "invoke"}]


def test_a_long_step_keeps_every_interaction() -> None:
    with runtime.step("drag", "A.b", "") as record:
        for x in range(250):
            runtime.record_interaction("hover", x=x, y=0)
    assert [entry["x"] for entry in record.interactions] == list(range(250))


def test_an_interaction_is_timed_when_its_input_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = itertools.count(100.0)
    monkeypatch.setattr(runtime.time, "time", lambda: float(next(clock)))
    heard: list[float] = []
    # A listener (the replay) may wait before the input goes out.
    runtime.add_interaction_listener(lambda record, entry: heard.append(entry["time"]))
    with runtime.step("click", "A.b", "") as record:
        runtime.record_interaction("click", x=1, y=2)
    assert record.interactions[0]["time"] > heard[0]


def test_an_element_off_screen_is_marked_hidden_not_pointed_at() -> None:
    with runtime.step("select", "A.b", "") as record:
        runtime.note_target(5, 6, 7, 8, hidden=True)
        runtime.record_interaction("select")
    assert interactions(record) == [{"kind": "select", "hidden": True}]


def test_keys_of_a_sensitive_step_are_never_stored() -> None:
    with runtime.step("press", "keyboard", "", {"keys": "x"}, secret=True) as secret:
        runtime.record_interaction("keys", keys="Ctrl+V")
    with runtime.step("press", "A.pin", "") as later:
        runtime.record_interaction("keys", keys="1 2 3 4")
        runtime.mark_sensitive()  # found to be a password field after the keys went out
    assert interactions(secret) == [{"kind": "keys"}]
    assert later.to_dict()["interactions"][0].keys() == {"time", "kind"}


def test_input_records_where_and_what_without_typed_text(sent: list[int]) -> None:
    with runtime.step("type", "A.b", "") as record:
        input.click(10, 20, button="right", count=2, modifiers=(0x11, 0x10))
        input.move_mouse(1, 2)
        input.scroll_wheel(3, 4, -2)
        input.drag(5, 6, 50, 60)
        input.press("Ctrl+A  Delete")
        input.type_text("hunter2")
    assert interactions(record) == [
        {
            "kind": "click",
            "x": 10,
            "y": 20,
            "button": "right",
            "count": 2,
            "modifiers": "Ctrl+Shift",
        },
        {"kind": "hover", "x": 1, "y": 2},
        {"kind": "scroll", "x": 3, "y": 4, "amount": -2},
        {"kind": "drag", "x": 5, "y": 6, "toX": 50, "toY": 60, "button": "left"},
        {"kind": "keys", "keys": "Ctrl+A Delete"},
        {"kind": "type", "chars": 7},
    ]
    assert sent


@pytest.mark.parametrize(
    ("keys", "recorded"),
    [
        (
            "Ctrl+S Alt+F4 Win+R Shift+Tab F5 Enter",
            {"keys": "Ctrl+S Alt+F4 Win+R Shift+Tab F5 Enter"},
        ),
        ("h u n t e r 2", {"count": 7}),  # spells a secret one key at a time
        ("Shift+A Enter", {"count": 2}),  # Shift still types a character
        ("space", {"count": 1}),
        ("Ctrl+Shift+period minus", {"count": 2}),
    ],
)
def test_key_presses_that_type_characters_are_only_counted(
    sent: list[int], keys: str, recorded: dict[str, object]
) -> None:
    with runtime.step("press", "keyboard", "") as record:
        input.press(keys)
    assert interactions(record) == [{"kind": "keys", **recorded}]


def test_actions_record_the_element_they_act_on(
    sent: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    control = FakeElement("Edit", rect=Rect(100, 200, 40, 20))
    control.has_keyboard_focus = True
    monkeypatch.setattr(actions, "bring_to_front", lambda element: True)
    monkeypatch.setattr(actions, "_top_level_hwnd", lambda element: 100)
    monkeypatch.setattr(win32, "IsWindow", lambda hwnd: True)
    monkeypatch.setattr(win32, "IsWindowEnabled", lambda hwnd: True)
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: 0)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: control.process_id)
    monkeypatch.setattr(win32, "GetForegroundWindow", lambda: 100)
    monkeypatch.setattr(win32, "WindowFromPoint", lambda point: 101)
    monkeypatch.setattr(win32, "root_window", lambda hwnd: 100)
    monkeypatch.setattr(actions.waits, "wait_for_state", lambda *args: None)
    monkeypatch.setattr(patterns, "has_pattern", lambda *args: False)
    monkeypatch.setattr(control, "set_focus", lambda: None, raising=False)
    target = {"left": 100, "top": 200, "width": 40, "height": 20}
    with runtime.step("click", "A.b", "") as clicked:
        actions.click(control, mode="mouse")
    with runtime.step("type", "A.b", "") as typed:
        actions.type_text(control, "sentinel")
    assert interactions(clicked) == [
        {"kind": "click", "x": 120, "y": 210, "button": "left", "count": 1, "target": target}
    ]
    assert interactions(typed) == [
        {"kind": "keys", "keys": "Ctrl+A Delete", "target": target},
        {"kind": "type", "chars": 8, "target": target},
    ]


def test_pattern_calls_are_recorded_with_the_element(monkeypatch: pytest.MonkeyPatch) -> None:
    class Pattern:
        def Invoke(self) -> None:
            calls.append("Invoke")

    calls: list[str] = []
    monkeypatch.setattr(patterns, "_pattern", lambda el, name: Pattern())
    button = FakeElement("Button", rect=Rect(1, 2, 3, 4))
    with runtime.step("click", "A.b", "") as record:
        patterns.invoke(button)
    assert calls == ["Invoke"]
    assert interactions(record) == [
        {"kind": "invoke", "target": {"left": 1, "top": 2, "width": 3, "height": 4}}
    ]


def test_key_strings_record_each_run_of_presses(sent: list[int]) -> None:
    from wintestkit.keystrings import parse_keys, play_keys

    with runtime.step("keys", "keyboard", "") as record:
        play_keys(parse_keys("^s[Enter]abc[Tab]"))
    with runtime.step("keys", "keyboard", "") as typed:
        play_keys(parse_keys("[Enter]!a[Tab]"))  # Shift+A types a character
    assert interactions(record) == [
        {"kind": "keys", "keys": "Ctrl+S Enter"},
        {"kind": "type", "chars": 3},
        {"kind": "keys", "keys": "Tab"},
    ]
    assert interactions(typed) == [{"kind": "keys", "count": 3}]


def test_scroll_focus_and_scroll_into_view_are_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    class Pattern:
        def Scroll(self, horizontal: object, vertical: object) -> None:
            pass

    monkeypatch.setattr(patterns, "_pattern", lambda el, name: Pattern())
    pane = FakeElement("Pane", rect=Rect(1, 2, 3, 4))
    hidden = FakeElement("ListItem", rect=Rect(1, 2, 3, 4))
    hidden.is_offscreen = True
    with runtime.step("scroll", "A.b", "") as record:
        patterns.scroll(pane, vertical="small_inc")
        actions.note_action(pane, "focus")
        actions.note_action(hidden, "scrollIntoView")
    rect = {"left": 1, "top": 2, "width": 3, "height": 4}
    assert interactions(record) == [
        {"kind": "scroll", "target": rect},
        {"kind": "focus", "target": rect},
        {"kind": "scrollIntoView", "hidden": True},
    ]
