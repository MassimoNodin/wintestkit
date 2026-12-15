"""Bounded screenshot recording, lifecycle and failure isolation."""

from __future__ import annotations

import threading
import time
from io import BytesIO
from pathlib import Path
from typing import ClassVar

import pytest
from PIL import Image

from wintestkit.replay import Captured, ReplayRecorder, ScreenFrame, VideoFrame, _encode_frame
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
def test_recording_stops_at_storage_limits(tmp_path: Path, limit: str) -> None:
    first = (1, 1, b"\xff\x00\x00")
    limits = {limit: 1 if limit == "max_frames" else len(_encode_frame(first))}
    frames = iter([first, (1, 1, b"\x00\x00\xff")])
    replay = ReplayRecorder(tmp_path, tmp_path, capture=lambda: next(frames), **limits)
    replay._sample()
    replay._sample()
    result = replay.stop()
    assert result["truncated"]
    assert len(result["frames"]) == 1
    saved = list((tmp_path / "replay").glob("*.webp"))
    assert len(saved) == 1
    assert replay._bytes == saved[0].stat().st_size


def test_oversized_first_frame_is_not_written(tmp_path: Path) -> None:
    replay = ReplayRecorder(
        tmp_path, tmp_path, max_bytes=1, capture=lambda: (1, 1, b"\xff\x00\x00")
    )
    replay._sample()
    result = replay.stop()
    assert result["truncated"]
    assert not result["frames"]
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

    def __init__(self, path: Path, width: int, height: int) -> None:
        if self.refuse:
            raise video.VideoUnavailable("no encoder")
        self.path, self.width, self.height = path, width, height
        self.added: list[tuple[int, float]] = []
        self.end: float | None = None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"mp4")
        self.made.append(self)

    def add(self, bgrx: bytes, time: float) -> float:
        self.added.append((len(bgrx), time))
        return round(time * 30) / 30

    def close(self, end: float | None = None) -> None:
        self.end = end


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
    writer.close(1.0)
    data = (tmp_path / "a.mp4").read_bytes()
    assert data[4:8] == b"ftyp"
    assert b"avc1" in data
    assert writer.frames == 3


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
