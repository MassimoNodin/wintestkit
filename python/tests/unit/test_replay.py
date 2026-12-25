"""Bounded screenshot recording, lifecycle and failure isolation."""

from __future__ import annotations

import threading
import time
from io import BytesIO
from pathlib import Path
from typing import ClassVar

import pytest
from PIL import Image

from wintestkit.replay import (
    Captured,
    ReplayRecorder,
    ScreenFrame,
    VideoFrame,
    _encode_frame,
    _next_tick,
)
from wintestkit.uia import screenshot, video
from wintestkit.uia.element import Rect
from wintestkit.uia.png import encode_png


@pytest.mark.parametrize("encoded_input", [False, True])
def test_webp_preserves_dimensions_and_every_rgb_pixel(encoded_input: bool) -> None:
    width, height = 31, 17
    pixels = bytes((index * 37 + index // 7) % 256 for index in range(width * height * 3))
    captured = encode_png(width, height, pixels) if encoded_input else (width, height, pixels)
    with Image.open(BytesIO(_encode_frame(captured))) as image:
        assert image.format == "WEBP"
        assert image.size == (width, height)
        assert image.convert("RGB").tobytes() == pixels


def test_frames_are_timestamped_deduplicated_and_portable(tmp_path: Path) -> None:
    first = encode_png(1, 1, b"\xff\x00\x00")
    second = encode_png(1, 1, b"\x00\x00\xff")
    frames = iter([first, first, second, first])
    replay = ReplayRecorder(tmp_path / "artifacts/test", tmp_path, capture=lambda: next(frames))
    for _ in range(4):
        replay._sample()
    result = replay.stop()
    assert len(result["frames"]) == 3
    assert [frame["time"] for frame in result["frames"]] == sorted(
        frame["time"] for frame in result["frames"]
    )
    assert result["duration"] >= result["frames"][-1]["time"]
    assert result["frames"][0]["path"] == "artifacts/test/replay/000000.webp"
    with Image.open(tmp_path / result["frames"][1]["path"]) as image:
        assert image.format == "WEBP"
        assert image.convert("RGB").tobytes() == b"\x00\x00\xff"
    assert replay.stop() is result


def test_unchanged_pixels_are_dropped_before_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    red, blue = b"\xff\x00\x00", b"\x00\x00\xff"
    frames = iter([(1, 1, red), (1, 1, red), (1, 1, blue)])
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: next(frames))
    calls = 0

    def encode(captured: bytes | tuple[int, int, bytes]) -> bytes:
        nonlocal calls
        calls += 1
        return _encode_frame(captured)

    monkeypatch.setattr("wintestkit.replay._encode_frame", encode)
    for _ in range(3):
        replay._sample()
    result = replay.stop()
    assert len(result["frames"]) == 2
    assert calls == 2
    with Image.open(tmp_path / result["frames"][1]["path"]) as image:
        assert image.tobytes() == blue


@pytest.mark.parametrize("limit", ["max_frames", "max_bytes"])
def test_recording_keeps_the_end_at_storage_limits(tmp_path: Path, limit: str) -> None:
    first = (1, 1, b"\xff\x00\x00")
    limits = {limit: 1 if limit == "max_frames" else len(_encode_frame(first))}
    frames = iter([first, (1, 1, b"\x00\x00\xff")])
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: next(frames), **limits)
    replay._sample()
    replay._sample()
    result = replay.stop()
    assert result["truncated"]
    assert len(result["frames"]) == 1
    [saved] = (tmp_path / "replay").glob("*.webp")
    assert replay._bytes == saved.stat().st_size
    with Image.open(saved) as image:
        assert image.tobytes() == b"\x00\x00\xff"  # the last picture, not the first
    assert result["limit"] == {
        "setting": f"replay_{limit}",
        "value": limits[limit],
        "missing": "start",
    }


def test_actions_keep_their_picture_when_older_ones_are_removed(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, max_frames=2)
    replay.frames = [{"time": n, "path": f"{n}.webp"} for n in range(2)]
    replay._sizes = [1, 1]
    replay.actions = [
        {"step": 1, "interaction": 0, "at": 0.1, "before": 0, "capturedAt": 0.1},
        {"step": 2, "interaction": 0, "at": 0.2, "before": 1, "capturedAt": 0.2},
    ]
    assert replay._make_room(1)
    first, second = replay.stop()["actions"]
    assert first == {"step": 1, "interaction": 0, "at": 0.1, "missing": "truncated"}
    assert second["before"] == 0


def test_oversized_first_frame_is_not_written(tmp_path: Path) -> None:
    replay = ReplayRecorder(
        tmp_path, tmp_path, max_bytes=1, capture=lambda: (1, 1, b"\xff\x00\x00")
    )
    replay._sample()
    result = replay.stop()
    assert result["truncated"]
    assert not result["frames"]
    assert "larger than replay_max_bytes (1 bytes)" in result["error"]
    assert not (tmp_path / "replay").exists()


def test_successful_recording_can_be_discarded(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: (1, 1, b"\xff\x00\x00"))
    replay._sample()
    result = replay.stop(discard=True)
    assert result["frames"] == []
    assert not list((tmp_path / "replay").glob("*.webp"))


def test_no_window_does_not_capture_desktop(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: None)
    replay._sample()
    result = replay.stop()
    assert not result["frames"]
    assert "No visible application window" in result["error"]


def test_desktop_replay_deduplicates_before_webp_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = Rect(-1920, 0, 1, 1)
    monkeypatch.setattr(screenshot, "capture_screen_frame", lambda: (screen, b"\xff\x00\x00"))
    calls = 0

    def encode(captured: Captured) -> bytes:
        nonlocal calls
        calls += 1
        assert captured == ScreenFrame(screen, b"\xff\x00\x00")
        return _encode_frame(captured)

    monkeypatch.setattr("wintestkit.replay._encode_frame", encode)
    replay = ReplayRecorder(tmp_path, tmp_path, scope="desktop")
    replay._video_failed = True  # pictures, as when Windows has no H.264 encoder
    replay._sample()
    replay._sample()
    frames = replay.stop()["frames"]
    assert len(frames) == 1
    assert calls == 1
    assert (frames[0]["left"], frames[0]["top"], frames[0]["width"], frames[0]["height"]) == (
        -1920,
        0,
        1,
        1,
    )


def test_window_replay_records_popups_reaching_past_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[int, int | None]] = []

    def app_frame(hwnd: int, pid: int | None) -> tuple[Rect, bytes, bytes]:
        calls.append((hwnd, pid))
        return Rect(10, 20, 2, 1), b"\xff\x00\x00" * 2, b"\xff\x00"

    monkeypatch.setattr(screenshot, "capture_app_frame", app_frame)
    replay = ReplayRecorder(tmp_path, tmp_path)
    replay.window, replay.window_pid = 42, 100
    replay._sample()
    frames = replay.stop()["frames"]
    assert calls == [(42, 100)]
    assert [frames[0][key] for key in ("left", "top", "width", "height")] == [10, 20, 2, 1]
    with Image.open(tmp_path / frames[0]["path"]) as image:
        assert image.mode == "RGBA"
        assert [image.getpixel((x, 0))[3] for x in range(2)] == [255, 0]


class _Video:
    """Stands in for the H.264 writer: records what it was given."""

    made: ClassVar[list[_Video]] = []
    refuse = False
    final_size = 3  # bytes in the file once finished

    def __init__(self, path: Path, width: int, height: int) -> None:
        if self.refuse:
            raise video.VideoUnavailable("no encoder")
        self.path, self.width, self.height = path, width, height
        self.added: list[tuple[int, float]] = []
        self.end: float | None = None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")  # Media Foundation writes the file only as it finishes it
        self.made.append(self)

    def add(self, bgrx: bytes, time: float) -> float:
        self.added.append((len(bgrx), time))
        return round(time * 30) / 30

    def encoded_bytes(self) -> int:
        return len(self.added)

    def close(self, end: float | None = None) -> None:
        self.end = end
        self.path.write_bytes(bytes(self.final_size))


@pytest.fixture
def fake_video(monkeypatch: pytest.MonkeyPatch) -> type[_Video]:
    monkeypatch.setattr(_Video, "made", [])
    monkeypatch.setattr(video, "H264Writer", _Video)
    return _Video


def test_whole_screen_replay_is_video_with_a_new_file_per_screen_size(
    tmp_path: Path, fake_video: type[_Video]
) -> None:
    odd = VideoFrame(Rect(-10, 0, 3, 2), bytes(range(24)))
    wide = VideoFrame(Rect(0, 0, 4, 2), bytes(32))
    captures = iter([odd, odd, wide])
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: next(captures))
    for _ in range(3):
        replay._sample()
    frames = replay.stop()["frames"]
    assert [(frame["path"], frame["offset"]) for frame in frames] == [
        ("replay/000000.mp4", 0.0),
        ("replay/000001.mp4", 0.0),
    ]
    # H.264 needs an even size, so the last odd column is dropped.
    assert [frames[0][key] for key in ("left", "top", "width", "height")] == [-10, 0, 2, 2]
    first, second = fake_video.made
    assert first.added == [(2 * 2 * 4, 0.0)]
    assert first.end is not None and second.end is not None


def test_whole_screen_replay_falls_back_to_pictures_without_an_encoder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_video: type[_Video]
) -> None:
    monkeypatch.setattr(fake_video, "refuse", True)
    screen = Rect(0, 0, 1, 1)
    monkeypatch.setattr(screenshot, "capture_screen_bgrx", lambda: (screen, b"\x00\x00\xff\x00"))
    monkeypatch.setattr(screenshot, "capture_screen_frame", lambda: (screen, b"\x00\xff\x00"))
    replay = ReplayRecorder(tmp_path, tmp_path, scope="desktop")
    replay._sample()
    replay._sample()
    frames = replay.stop()["frames"]
    assert [frame["path"] for frame in frames] == ["replay/000000.webp", "replay/000001.webp"]
    assert all("offset" not in frame for frame in frames)
    with Image.open(tmp_path / frames[0]["path"]) as image:
        assert image.convert("RGB").tobytes() == b"\xff\x00\x00"  # blue-first bytes, red pixel


def test_finished_video_over_the_byte_limit_marks_the_recording_truncated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_video: type[_Video]
) -> None:
    monkeypatch.setattr(fake_video, "final_size", 50)
    captures = iter([VideoFrame(Rect(0, 0, 2, 2), bytes(16))])
    replay = ReplayRecorder(tmp_path, tmp_path, max_bytes=40, capture=lambda: next(captures))
    replay._sample()
    assert not replay.truncated  # one byte encoded so far: under the limit
    result = replay.stop()
    assert result["truncated"]
    assert len(result["frames"]) == 1


def test_pictures_after_a_video_count_the_video_against_the_byte_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_video: type[_Video]
) -> None:
    # The encoder takes the first screen size, then refuses the next (it is too large).
    monkeypatch.setattr(fake_video, "final_size", 30)
    made = 0

    def writer(path: Path, width: int, height: int) -> _Video:
        nonlocal made
        made += 1
        if made > 1:
            raise video.VideoUnavailable("too large")
        return _Video(path, width, height)

    monkeypatch.setattr(video, "H264Writer", writer)
    picture = _encode_frame(ScreenFrame(Rect(0, 0, 4, 2), bytes(24)))
    captures = iter(
        [VideoFrame(Rect(0, 0, 2, 2), bytes(16)), VideoFrame(Rect(0, 0, 4, 2), bytes(32))]
    )
    replay = ReplayRecorder(
        tmp_path, tmp_path, max_bytes=30 + len(picture) - 1, capture=lambda: next(captures)
    )
    replay._sample()
    replay._sample()  # the video is finished (30 bytes); the picture would pass the limit
    result = replay.stop()
    assert result["truncated"]
    assert [frame["path"] for frame in result["frames"]] == ["replay/000000.mp4"]


def test_real_encoder_writes_an_mp4(tmp_path: Path) -> None:
    try:
        writer = video.H264Writer(tmp_path / "a.mp4", 64, 48)
    except video.VideoUnavailable as exc:
        pytest.skip(f"no H.264 encoder here: {exc}")
    assert [writer.add(bytes([n * 40] * 4) * 64 * 48, t) for n, t in enumerate((0, 0.01, 0.5))] == [
        0.0,
        pytest.approx(1 / 30),
        0.5,
    ]
    assert writer.encoded_bytes() >= 0
    writer.close(1.0)
    data = (tmp_path / "a.mp4").read_bytes()
    assert data[4:8] == b"ftyp"
    assert b"avc1" in data
    assert writer.frames == 3


def test_next_tick_ignores_samples_asked_for_between_ticks() -> None:
    assert _next_tick(1.0, 0.5, 0.6, 0.2) == 1.0  # an early, requested sample
    assert _next_tick(1.0, 1.0, 1.05, 0.2) == 1.2  # the regular tick
    assert _next_tick(1.0, 1.5, 1.6, 0.2) == 1.6  # late: skip ahead rather than catch up


def test_a_burst_of_requests_does_not_delay_the_regular_ticks(tmp_path: Path) -> None:
    clock = [0.0]
    requests = [0.05, 0.1, 0.15]  # three interactions in quick succession
    samples: list[float] = []
    replay = ReplayRecorder(tmp_path, tmp_path, fps=5, capture=lambda: None)

    class Wake:
        def set(self) -> None:
            pass

        def clear(self) -> None:
            pass

        def wait(self, timeout: float) -> bool:
            # Sleep until the timeout, or until the next request comes in first.
            if requests and requests[0] < clock[0] + timeout:
                clock[0] = requests.pop(0)
                return True
            clock[0] += timeout
            return False

    def sample() -> None:
        samples.append(round(clock[0], 3))
        if len(samples) == 8:
            replay._stop.set()

    replay._clock = lambda: clock[0]
    replay._wake = Wake()  # type: ignore[assignment]
    replay._sample = sample  # type: ignore[method-assign]
    replay._run()
    assert samples == [0.0, 0.05, 0.1, 0.15, 0.2, 0.4, 0.6, 0.8]


def test_background_capture_failure_is_best_effort(tmp_path: Path) -> None:
    attempted = threading.Event()

    def capture() -> bytes:
        attempted.set()
        raise OSError("desktop locked")

    replay = ReplayRecorder(tmp_path, tmp_path, capture=capture)
    replay.start()
    assert attempted.wait(2)
    result = replay.stop()
    assert "desktop locked" in result["error"]
    assert not replay._thread.is_alive()


def test_stop_waits_for_first_inflight_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = threading.Event()
    release = threading.Event()

    def capture() -> tuple[int, int, bytes]:
        entered.set()
        assert release.wait(2)
        return (1, 1, b"\xff\x00\x00")

    replay = ReplayRecorder(tmp_path, tmp_path, capture=capture)
    replay.start()
    assert entered.wait(2)
    initial_sample_done = getattr(replay, "_initial_sample_done", None)
    if initial_sample_done is None:
        original_join = replay._thread.join

        def release_then_join(timeout: float | None = None) -> None:
            release.set()
            original_join(timeout)

        monkeypatch.setattr(replay._thread, "join", release_then_join)
    else:
        original_wait = initial_sample_done.wait

        def release_then_wait(timeout: float | None = None) -> bool:
            release.set()
            return original_wait(timeout)

        monkeypatch.setattr(initial_sample_done, "wait", release_then_wait)
    result = replay.stop()
    assert len(result["frames"]) == 1
    assert "error" not in result


def test_background_capture_continues_between_actions(tmp_path: Path) -> None:
    captured = threading.Event()
    samples = 0

    def capture() -> tuple[int, int, bytes]:
        nonlocal samples
        samples += 1
        if samples == 3:
            captured.set()
        return (1, 1, bytes([samples % 256, 0, 0]))

    replay = ReplayRecorder(tmp_path, tmp_path, fps=30, capture=capture)
    replay.start()
    assert captured.wait(2)
    result = replay.stop()
    assert len(result["frames"]) >= 2
    assert not replay._thread.is_alive()


def test_background_encoding_failure_is_best_effort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempted = threading.Event()

    def encode(captured: bytes | tuple[int, int, bytes]) -> bytes:
        attempted.set()
        raise OSError("WebP encoder failed")

    monkeypatch.setattr("wintestkit.replay._encode_frame", encode)
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: (1, 1, b"\xff\x00\x00"))
    replay.start()
    assert attempted.wait(2)
    result = replay.stop()
    assert "WebP encoder failed" in result["error"]
    assert not result["frames"]
    assert not replay._thread.is_alive()


def test_a_frame_finished_after_stop_is_discarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: (1, 1, b"\xff\x00\x00"))

    def encode_while_stopping(captured: bytes | tuple[int, int, bytes]) -> bytes:
        replay._stop.set()
        return _encode_frame(captured)

    monkeypatch.setattr("wintestkit.replay._encode_frame", encode_while_stopping)
    replay._sample()
    result = replay.stop()
    assert result["frames"] == []
    assert not list((tmp_path / "replay").glob("*.webp"))


def test_inflight_capture_cannot_write_after_stop(tmp_path: Path) -> None:
    entered = threading.Event()
    release = threading.Event()

    def capture() -> bytes:
        entered.set()
        release.wait(5)
        return encode_png(1, 1, b"\xff\x00\x00")

    replay = ReplayRecorder(tmp_path, tmp_path, capture=capture)
    replay.start()
    assert entered.wait(2)
    try:
        result = replay.stop()
        assert "two seconds" in result["error"]
    finally:
        release.set()
        replay._thread.join(2)
    assert not list(tmp_path.rglob("*.webp"))


def test_discard_file_error_does_not_break_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: (1, 1, b"\xff\x00\x00"))
    replay._sample()

    def denied(*args: object, **kwargs: object) -> None:
        raise PermissionError("file locked")

    monkeypatch.setattr(Path, "unlink", denied)
    assert replay.stop(discard=True)["frames"] == []


def test_placed_frames_keep_their_screen_rectangle(tmp_path: Path) -> None:
    red = b"\xff\x00\x00"
    shots = iter(
        [
            ScreenFrame(Rect(10, 20, 1, 1), red),
            ScreenFrame(Rect(10, 20, 1, 1), red),
            ScreenFrame(Rect(-5, 20, 1, 1), red),
        ]
    )
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: next(shots))
    for _ in range(3):
        replay._sample()
    frames = replay.stop()["frames"]
    # The same pixels somewhere else are a new frame: clicks are drawn relative to it.
    assert [(f["left"], f["top"], f["width"], f["height"]) for f in frames] == [
        (10, 20, 1, 1),
        (-5, 20, 1, 1),
    ]


def test_a_step_is_marked_on_the_first_frame_sampled_after_it(tmp_path: Path) -> None:
    red, blue = (1, 1, b"\xff\x00\x00"), (1, 1, b"\x00\x00\xff")
    replay: ReplayRecorder

    def step_ends_during_capture() -> tuple[int, int, bytes]:
        replay.request_frame(3)
        return blue

    shots = iter([red, red, None, step_ends_during_capture, red])
    replay = ReplayRecorder(
        tmp_path, tmp_path, capture=lambda: shot() if callable(shot := next(shots)) else shot
    )
    replay._sample()
    replay.request_frame(1)
    replay._sample()  # unchanged: the existing frame shows the screen after step 1
    replay.request_frame(2)
    replay._sample()  # nothing captured: step 2 waits for the next frame
    replay._sample()  # step 3 ends while this frame is being captured
    replay._sample()
    frames = replay.stop()["frames"]
    assert [frame.get("after") for frame in frames] == [[1], [2], [3]]


def test_flush_waits_for_the_frame_after_the_last_step(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, fps=0.2, capture=lambda: (1, 1, b"\xff\x00\x00"))
    replay.start()
    assert replay._initial_sample_done.wait(2)
    replay.request_frame(7)
    replay.flush(timeout=2)  # the next tick is 5 s away: the request wakes the worker
    assert replay.stop()["frames"][-1]["after"] == [7]


def test_flush_gives_up_when_nothing_can_be_captured(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, fps=30, capture=lambda: None)
    replay.start()
    replay.request_frame(1)
    started = time.monotonic()
    replay.flush(timeout=5)
    assert time.monotonic() - started < 2
    replay.stop()


# -- the picture before each action ---------------------------------------------------------------

RED, GREEN, BLUE = b"\xff\x00\x00", b"\x00\xff\x00", b"\x00\x00\xff"


def _color(tmp_path: Path, frame: dict[str, object]) -> bytes:
    with Image.open(tmp_path / str(frame["path"])) as image:
        return bytes(image.convert("RGB").getpixel((0, 0)))  # type: ignore[arg-type]


class _Screen:
    """A one-pixel screen an action changes the moment it is sent."""

    def __init__(self, color: bytes) -> None:
        self.color = color

    def capture(self) -> tuple[int, int, bytes]:
        return (1, 1, self.color)


def test_an_action_is_shown_against_the_screen_before_its_input(tmp_path: Path) -> None:
    screen = _Screen(RED)
    replay = ReplayRecorder(tmp_path, tmp_path, fps=0.2, capture=screen.capture)
    replay.start()
    assert replay._initial_sample_done.wait(2)
    screen.color = GREEN  # a list opens: no regular tick will catch it for five seconds
    replay.capture_before(4, 0, None)
    screen.color = BLUE  # the click picks from the list and it closes at once
    deadline = time.monotonic() + 2
    while len(replay.frames) < 3 and time.monotonic() < deadline:
        time.sleep(0.01)
    result = replay.stop()
    (action,) = result["actions"]
    assert action["step"] == 4 and action["interaction"] == 0
    assert _color(tmp_path, result["frames"][action["before"]]) == GREEN
    assert action["capturedAt"] <= action["at"]
    # The result is sampled soon after, without waiting for the next tick. Frames are taken by
    # index, as the player does: on a coarse clock they can share the action's timestamp.
    after = result["frames"][action["before"] + 1 :]
    assert after and _color(tmp_path, after[0]) == BLUE


def test_a_sample_already_running_cannot_answer_an_action(tmp_path: Path) -> None:
    screen = _Screen(RED)
    entered, release = threading.Event(), threading.Event()
    calls = 0

    def capture() -> tuple[int, int, bytes]:
        nonlocal calls
        calls += 1
        if calls == 2:
            entered.set()
            assert release.wait(2)
            return (1, 1, RED)  # started before the screen reached its last state
        return screen.capture()

    replay = ReplayRecorder(tmp_path, tmp_path, fps=0.2, capture=capture)
    replay.start()
    assert replay._initial_sample_done.wait(2)
    replay.request_frame()
    assert entered.wait(2)
    screen.color = GREEN
    waiter = threading.Thread(target=replay.capture_before, args=(1, 0, None))
    waiter.start()
    deadline = time.monotonic() + 2
    while not replay._requests and time.monotonic() < deadline:
        time.sleep(0.001)
    release.set()
    waiter.join(2)
    result = replay.stop()
    (action,) = result["actions"]
    assert _color(tmp_path, result["frames"][action["before"]]) == GREEN


def test_a_late_picture_never_answers_an_action_that_gave_up(tmp_path: Path) -> None:
    stuck, release = threading.Event(), threading.Event()
    calls = 0

    def capture() -> tuple[int, int, bytes]:
        nonlocal calls
        calls += 1
        if calls == 2:
            stuck.set()
            assert release.wait(5)
        return (1, 1, bytes([calls, 0, 0]))

    replay = ReplayRecorder(tmp_path, tmp_path, fps=0.2, capture=capture)
    replay.start()
    assert replay._initial_sample_done.wait(2)
    started = time.monotonic()
    replay.capture_before(1, 0, None)
    assert stuck.is_set()
    assert 0.2 <= time.monotonic() - started < 1
    started = time.monotonic()
    replay.capture_before(1, 1, None)  # the recorder is still stuck: don't wait again
    assert time.monotonic() - started < 0.1
    release.set()
    deadline = time.monotonic() + 2
    while replay._samples < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    replay.capture_before(2, 0, None)  # it moved on: wait again
    result = replay.stop()
    assert [action.get("missing") for action in result["actions"]] == ["timeout", "timeout", None]
    assert "before" in result["actions"][2]


def test_an_action_says_when_the_picture_does_not_show_where_it_acts(tmp_path: Path) -> None:
    # A window 2x1 wide with a popup area no window covered (alpha 0) on the right.
    frame = ScreenFrame(Rect(10, 10, 2, 1), RED + RED, b"\xff\x00")
    replay = ReplayRecorder(tmp_path, tmp_path, fps=0.2, capture=lambda: frame)
    replay.start()
    assert replay._initial_sample_done.wait(2)
    replay.capture_before(1, 0, (10, 10))
    replay.capture_before(1, 1, (11, 10))  # on the uncovered area
    replay.capture_before(1, 2, (50, 50))  # outside the picture
    replay.capture_before(1, 3, None)  # no point: nothing to check
    result = replay.stop()
    assert [action.get("outside", False) for action in result["actions"]] == [
        False,
        True,
        True,
        False,
    ]


def test_actions_without_a_recording_say_why(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: (1, 1, RED))
    replay.capture_before(1, 0, None)  # never started
    started = ReplayRecorder(tmp_path / "b", tmp_path, fps=30, capture=lambda: None)
    started.start()
    started.capture_before(2, 0, None)  # nothing can be captured
    assert [a["missing"] for a in replay.stop()["actions"]] == ["stopped"]
    assert [a["missing"] for a in started.stop()["actions"]] == ["noFrame"]


def test_a_discarded_recording_drops_its_actions(tmp_path: Path) -> None:
    replay = ReplayRecorder(tmp_path, tmp_path, fps=0.2, capture=lambda: (1, 1, RED))
    replay.start()
    replay.capture_before(1, 0, None)
    result = replay.stop(discard=True)
    assert result["frames"] == [] and result["actions"] == []
