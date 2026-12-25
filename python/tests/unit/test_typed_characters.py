"""Typed characters wait for the application: no real input is sent."""

import contextlib
from collections.abc import Iterator

import pytest

from wintestkit.uia import input, win32

APP_THREAD = 7


class Application:
    """Reads a typed character some polls after it was sent, as a busy window does."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, polls: int, thread: int) -> None:
        self.polls = polls
        self.thread = thread
        self.in_front = APP_THREAD
        self.unread: list[int] = []
        self.read: list[int] = []
        self.most_unread = 0
        self.slept: list[float] = []
        self.waiting = 0
        monkeypatch.setattr(input, "_send", self.send)
        monkeypatch.setattr(input.time, "sleep", self.slept.append)
        monkeypatch.setattr(win32, "shared_key_state", self.share)
        monkeypatch.setattr(win32, "foreground_thread", lambda: self.in_front)
        monkeypatch.setattr(win32, "GetKeyState", self.key_state)

    @contextlib.contextmanager
    def share(self) -> Iterator[int]:
        yield self.thread

    def send(self, events: list[win32.INPUT]) -> None:
        units = [
            event.ki.wScan
            for event in events
            if event.ki.dwFlags & win32.KEYEVENTF_UNICODE
            and not event.ki.dwFlags & win32.KEYEVENTF_KEYUP
        ]
        self.unread += units
        self.most_unread = max(self.most_unread, len(self.unread))
        self.waiting = self.polls

    def key_state(self, key: int) -> int:
        assert key == win32.VK_PACKET
        if self.unread:
            self.waiting -= 1
            if self.waiting < 0:
                self.read.append(self.unread.pop(0))
        return len(self.read) & 1


def test_a_character_is_sent_when_the_one_before_was_read(monkeypatch: pytest.MonkeyPatch) -> None:
    app = Application(monkeypatch, polls=3, thread=APP_THREAD)
    input.type_text("2026")
    assert app.read == [ord(char) for char in "2026"]
    assert app.most_unread == 1


def test_a_character_outside_the_basic_plane_is_two_that_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = Application(monkeypatch, polls=2, thread=APP_THREAD)
    input.type_text("\N{GRINNING FACE}")
    assert app.read == [0xD83D, 0xDE00]
    assert app.most_unread == 1


@pytest.mark.parametrize("reason", ["no shared state", "another window came to the front"])
def test_a_pause_stands_in_when_nothing_tells_what_was_read(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    shared = reason != "no shared state"
    app = Application(monkeypatch, polls=1000, thread=APP_THREAD if shared else 0)
    app.in_front = APP_THREAD + 1
    input.type_text("abc")
    assert app.unread == [ord(char) for char in "abc"]
    assert app.slept == [input._UNREAD_PAUSE_S] * 3 + [input.INPUT_SETTLE_S]
