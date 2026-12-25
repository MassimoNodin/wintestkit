"""Bounded, best-effort screenshot recording without cross-thread UI Automation."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import threading
import time
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from PIL import Image

from wintestkit.uia.webp import encode_webp

if TYPE_CHECKING:
    from wintestkit.uia.element import Rect
    from wintestkit.uia.video import H264Writer

Pixels = tuple[int, int, bytes]


class ScreenFrame(NamedTuple):
    """RGB rows and the screen rectangle (physical pixels) they were captured from.

    ``alpha`` marks the pixels no window covered (0) when the frame spans a window and popups
    that reach past it.
    """

    rect: Rect
    rgb: bytes
    alpha: bytes | None = None


class VideoFrame(NamedTuple):
    """Four bytes a pixel, blue first, and the screen rectangle: a frame for the video."""

    rect: Rect
    bgrx: bytes


Picture = bytes | Pixels | ScreenFrame
Captured = Picture | VideoFrame

log = logging.getLogger("wintestkit.replay")

#: How long an action waits for the picture taken before it, by recording scope. Past that the
#: action goes ahead and the replay says the picture is missing.
BEFORE_TIMEOUT = {"window": 0.25, "desktop": 0.5}
#: How soon after an action starts the recorder samples again, for the picture of its result.
AFTER_DELAY = 0.03


class _Before:
    """One action's request for the picture of the screen just before it."""

    __slots__ = ("captured_at", "done", "frame", "missing", "outside", "point")

    def __init__(self, point: tuple[int, int] | None) -> None:
        self.point = point
        self.done = False
        self.frame: int | None = None
        self.missing: str | None = None
        self.outside = False
        self.captured_at = 0.0


def _next_tick(due: float, started: float, now: float, interval: float) -> float:
    """When the next regular sample is due, after a sample that started at ``started``.

    Only a sample taken at ``due`` (or within a millisecond before it, as a timed wait can return)
    or later moves it on; a late one moves it to ``now`` rather than catching up. A sample asked
    for early leaves it alone.
    """
    if started < due - 0.001:
        return due
    return max(due + interval, now)


def _rgb(frame: VideoFrame) -> ScreenFrame:
    rgb = bytearray(len(frame.bgrx) // 4 * 3)
    rgb[0::3] = frame.bgrx[2::4]
    rgb[1::3] = frame.bgrx[1::4]
    rgb[2::3] = frame.bgrx[0::4]
    return ScreenFrame(frame.rect, bytes(rgb))


def _even(frame: VideoFrame) -> VideoFrame:
    """Drop a last odd column or row: H.264 needs an even frame size."""
    rect = frame.rect
    width, height = rect.width - rect.width % 2, rect.height - rect.height % 2
    if (width, height) == (rect.width, rect.height):
        return frame
    stride = rect.width * 4
    bgrx = b"".join(frame.bgrx[row * stride : row * stride + width * 4] for row in range(height))
    return VideoFrame(type(rect)(rect.left, rect.top, width, height), bgrx)


def _encode_frame(captured: Picture) -> bytes:
    if isinstance(captured, ScreenFrame):
        return encode_webp(captured.rect.width, captured.rect.height, captured.rgb, captured.alpha)
    if isinstance(captured, tuple):
        return encode_webp(*captured)
    with Image.open(BytesIO(captured)) as source, source.convert("RGB") as image:
        return encode_webp(image.width, image.height, image.tobytes())


class ReplayRecorder:
    """Capture on one worker, dropping missed ticks rather than queueing screenshots.

    Frames captured with their screen rectangle record it (``left``, ``top``, ``width``,
    ``height``) so a report can place clicks and targets on them. A step that asks for a frame
    when it ends (:meth:`request_frame` with its number) is listed in ``after`` of the first
    frame sampled after that request: the screen as it was right after the step.

    Whole-screen recordings are H.264 video when Windows can encode it: each frame's ``path`` is
    the video and ``offset`` the second it appears at. A new video starts when the screen size
    changes. Without an encoder, frames are WebP pictures as for window recordings.

    Each action of a step calls :meth:`capture_before` just before its input or pattern call. That
    waits for a sample that started after the call, so the picture shows the screen as it was when
    the action was sent, and lists the action in ``actions`` with the index of that frame
    (``before``) or the reason there is none (``missing``).

    A recording of pictures that reaches a limit makes room by removing its oldest ones, because a
    test fails at its end. Video can't be shortened at its start, so there the recording stops.
    """

    def __init__(
        self,
        directory: Path,
        report_dir: Path,
        *,
        fps: float = 5,
        scope: str = "window",
        max_frames: int = 3000,
        max_bytes: int = 104857600,
        capture: Callable[[], Captured | None] | None = None,
    ) -> None:
        self.directory = directory / "replay"
        self.report_dir = report_dir
        self.interval = 1 / fps
        self.scope = scope
        self.max_frames = max_frames
        self.max_bytes = max_bytes
        self.started_at = time.time()
        self.started = time.monotonic()
        self.frames: list[dict[str, Any]] = []
        self.truncated = False  # part of the test is missing from the recording
        self._full = False  # nothing more can be recorded
        self._limit: tuple[str, int] | None = None  # the setting that was reached, and its value
        self._dropped = 0  # pictures removed from the start to make room for later ones
        self._sizes: list[int] = []  # of the pictures in ``frames``; 0 for a moment of a video
        self.error: str | None = None
        self.window: int | None = None
        self.window_pid: int | None = None
        self._bytes = 0
        self._digest: bytes | None = None
        self._marks: list[int] = []
        self._taken: list[int] = []  # marks the sample in progress will place
        self._marks_lock = threading.Condition()
        self._samples = 0
        self.actions: list[dict[str, Any]] = []
        self._requests: list[_Before] = []
        self._stalled_at: int | None = None  # samples done when a request last timed out
        self._soon: float | None = None  # when to sample for the result of the last action
        self._last_rect: Rect | None = None
        self._last_alpha: bytes | None = None
        self._video: H264Writer | None = None
        self._last_video: VideoFrame | None = None
        self._video_start = 0.0
        self._video_failed = False
        self._closed_video_bytes = 0
        self._capture = capture or self._capture_window
        self._clock: Callable[[], float] = time.monotonic
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._initial_sample_done = threading.Event()
        self._thread = threading.Thread(target=self._run, name="wtk-replay", daemon=True)
        self._result: dict[str, Any] | None = None

    def start(self) -> None:
        self._thread.start()

    def set_window(self, window: int) -> None:
        from wintestkit.uia import win32

        self.window = window
        self.window_pid = win32.window_pid(window)
        self.request_frame()

    def request_frame(self, step: int | None = None) -> None:
        """Sample soon; ``step`` (a step number) is marked on the frame that sample shows."""
        if step is not None:
            with self._marks_lock:
                self._marks.append(step)
        self._wake.set()

    def capture_before(
        self, step: int, interaction: int, point: tuple[int, int] | None = None
    ) -> None:
        """Wait for a picture of the screen taken now, before an action sends its input.

        ``step`` and ``interaction`` (its position in the step's interactions) name the action;
        ``point`` is where it acts, to tell whether the picture covers it. A sample already
        running when this is called cannot answer it: it may have started before the screen
        reached its last state. Waits at most :data:`BEFORE_TIMEOUT`; after a timeout, later
        actions don't wait again until the recorder has finished a sample.
        """
        request = _Before(point)
        timeout = BEFORE_TIMEOUT.get(self.scope, BEFORE_TIMEOUT["window"])
        with self._marks_lock:
            if self._thread.ident is None or not self._thread.is_alive() or self._stop.is_set():
                request.missing = "stopped"
            elif self._full:
                request.missing = "truncated"
            elif self._stalled_at is not None and self._stalled_at == self._samples:
                request.missing = "timeout"
            else:
                self._requests.append(request)
                self._wake.set()
                deadline = time.monotonic() + timeout
                while not request.done and not self._stop.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not self._thread.is_alive():
                        break
                    self._marks_lock.wait(remaining)
                if not request.done:
                    # A sample finishing later must not answer it.
                    with contextlib.suppress(ValueError):
                        self._requests.remove(request)
                    if self._full:
                        request.missing = "truncated"
                    elif self._stop.is_set() or not self._thread.is_alive():
                        request.missing = "stopped"
                    else:
                        request.missing = "timeout"
                        self._stalled_at = self._samples
                else:
                    self._stalled_at = None
            entry: dict[str, Any] = {
                "step": step,
                "interaction": interaction,
                "at": round(max(0.0, time.monotonic() - self.started), 4),
            }
            if request.frame is not None:
                entry["before"] = request.frame
                entry["capturedAt"] = round(request.captured_at, 4)
                if request.outside:
                    entry["outside"] = True
            else:
                entry["missing"] = request.missing or "noFrame"
            self.actions.append(entry)
            if request.missing != "stopped":
                self._soon = self._clock() + AFTER_DELAY
        self._wake.set()

    def _answer(self, requests: list[_Before], shown: bool, failed: bool) -> None:
        """Give the requests a sample claimed the frame it left last, or why there is none."""
        captured_at = max(0.0, time.monotonic() - self.started)
        for request in requests:
            request.done = True
            if shown and self.frames:
                request.frame = self._dropped + len(self.frames) - 1
                request.captured_at = captured_at
                request.outside = not self._covers(request.point)
            else:
                request.missing = "error" if failed else "truncated" if self._full else "noFrame"

    def _covers(self, point: tuple[int, int] | None) -> bool:
        """Whether the last picture shows ``point``: inside it and on a window it captured."""
        rect = self._last_rect
        if point is None or rect is None:
            return True
        x, y = point[0] - rect.left, point[1] - rect.top
        if not (0 <= x < rect.width and 0 <= y < rect.height):
            return False
        alpha = self._last_alpha
        return alpha is None or alpha[y * rect.width + x] != 0

    def flush(self, timeout: float = 1.0) -> None:
        """Wait up to ``timeout`` seconds for the frame shown after the steps that asked for one.

        Called when the test body ends, while its window is still open, so the last step gets
        the screen it left. Gives up as soon as a sample captures nothing (the window is gone).
        """
        if self._thread.ident is None or self._stop.is_set():
            return
        deadline = time.monotonic() + timeout
        with self._marks_lock:
            if not self._marks and not self._taken:
                return
            samples = self._samples
            self._wake.set()
            while (
                (self._marks or self._taken)
                and self._samples < samples + 2
                and not self._stop.is_set()
            ):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not self._thread.is_alive():
                    return
                self._marks_lock.wait(remaining)

    def _capture_window(self) -> Captured | None:
        from wintestkit.uia import screenshot

        if self.scope == "desktop":
            if self._video_failed:
                return ScreenFrame(*screenshot.capture_screen_frame())
            return VideoFrame(*screenshot.capture_screen_bgrx())
        if self.window is None:
            return None
        frame = screenshot.capture_app_frame(self.window, self.window_pid)
        return ScreenFrame(*frame) if frame is not None else None

    def _sample(self) -> None:
        with self._marks_lock:
            marks, self._marks = self._marks, []
            self._taken = marks
            # Claimed before the capture starts, so the picture is newer than each request.
            requests, self._requests = self._requests, []
        shown = failed = False
        try:
            shown = self._sample_frame()
        except BaseException:
            failed = True
            raise
        finally:
            with self._marks_lock:
                self._answer(requests, shown, failed)
                if marks and shown and self.frames:
                    self.frames[-1].setdefault("after", []).extend(marks)
                elif marks:
                    # Nothing was captured this time: the next frame is the first one after them.
                    self._marks[:0] = marks
                self._taken = []
                self._samples += 1
                self._marks_lock.notify_all()

    def _sample_frame(self) -> bool:
        """Capture once; whether the last frame now shows the screen as it was captured."""
        timestamp = max(0.0, time.monotonic() - self.started)
        captured = self._capture()
        if not captured or self._stop.is_set():
            return False
        placed: Rect | None = None
        if isinstance(captured, VideoFrame):
            # A whole screen is tens of megabytes: comparing it with the last one is far quicker
            # than hashing it.
            if captured == self._last_video:
                return True
            self._last_rect, self._last_alpha = captured.rect, None
            if self._video_failed:
                self._last_video = None
            else:
                shown = self._add_to_video(_even(captured), timestamp)
                if shown is not None:
                    if shown:
                        self._last_video = captured
                    return shown
            captured = _rgb(captured)  # no encoder: this and later frames are pictures
        if isinstance(captured, ScreenFrame):
            placed = captured.rect
            self._last_rect, self._last_alpha = captured.rect, captured.alpha
            digest = hashlib.sha256(
                b"%d,%d,%d,%d," % (placed.left, placed.top, placed.width, placed.height)
                + captured.rgb
                + (captured.alpha or b"")
            ).digest()
        elif isinstance(captured, tuple):
            self._last_rect = self._last_alpha = None
            width, height, rgb = captured
            digest = hashlib.sha256(b"%d,%d," % (width, height) + rgb).digest()
        else:
            self._last_rect = self._last_alpha = None
            digest = hashlib.sha256(captured).digest()
        if digest == self._digest:
            return True
        encoded = _encode_frame(captured)
        if not self._make_room(len(encoded)):
            return False
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{self._dropped + len(self.frames):06d}.webp"
        path.write_bytes(encoded)
        if self._stop.is_set():
            path.unlink(missing_ok=True)
            return False
        frame: dict[str, Any] = {
            "time": timestamp,
            "path": path.relative_to(self.report_dir).as_posix(),
        }
        if placed is not None:
            frame.update(left=placed.left, top=placed.top, width=placed.width, height=placed.height)
        self.frames.append(frame)
        self._sizes.append(len(encoded))
        self._bytes += len(encoded)
        self._digest = digest
        return True

    def _reached(self, setting: str) -> None:
        self.truncated = True
        value = self.max_frames if setting == "replay_max_frames" else self.max_bytes
        self._limit = self._limit or (setting, value)

    def _make_room(self, size: int) -> bool:
        """Remove the oldest pictures until one of ``size`` bytes fits; whether it does."""
        if size > self.max_bytes:
            self._reached("replay_max_bytes")
            self._full = True
            if not self.frames:
                self.error = (
                    f"One picture of the app is larger than replay_max_bytes ({self.max_bytes:,} "
                    "bytes), so nothing was recorded. Raise replay_max_bytes."
                )
            return False
        while True:
            if len(self.frames) >= self.max_frames:
                self._reached("replay_max_frames")
            elif self._used_bytes() + size > self.max_bytes:
                self._reached("replay_max_bytes")
            else:
                return True
            if not self.frames or "offset" in self.frames[0]:
                self._full = True
                return False
            oldest = self.frames.pop(0)
            self._bytes -= self._sizes.pop(0)
            self._dropped += 1
            with contextlib.suppress(OSError):
                (self.report_dir / oldest["path"]).unlink(missing_ok=True)

    def _add_to_video(self, frame: VideoFrame, timestamp: float) -> bool | None:
        """Add a changed frame to the video: whether it was recorded, ``None`` without a video."""
        from wintestkit.uia.video import H264Writer, VideoUnavailable

        if len(self.frames) >= self.max_frames:
            self._reached("replay_max_frames")
            self._full = True
            return False
        rect, video = frame.rect, self._video
        if video is None or (video.width, video.height) != (rect.width, rect.height):
            self._close_video(timestamp)
            try:
                video = H264Writer(
                    self.directory / f"{len(self.frames):06d}.mp4", rect.width, rect.height
                )
            except VideoUnavailable as exc:
                log.info("whole-screen replay is saved as pictures: %s", exc)
                self._video_failed = True
                return None
            self._video, self._video_start = video, timestamp
        try:
            offset = video.add(frame.bgrx, timestamp - self._video_start)
        except OSError as exc:
            log.warning("replay video failed, saving pictures instead: %s", exc)
            self._close_video(timestamp)
            self._video_failed = True
            return None
        self.frames.append(
            {
                "time": timestamp,
                "path": video.path.relative_to(self.report_dir).as_posix(),
                "offset": round(offset, 4),
                "left": rect.left,
                "top": rect.top,
                "width": rect.width,
                "height": rect.height,
            }
        )
        self._sizes.append(0)
        if self._used_bytes() > self.max_bytes:
            self._reached("replay_max_bytes")
            self._full = True
        return True

    def _used_bytes(self) -> int:
        """Bytes saved so far: pictures, finished videos and what the open video has encoded.

        The encoder holds up to about a second of frames before it reports them, so a video can
        end slightly over the limit; :meth:`_close_video` marks the recording truncated then.
        """
        encoded = 0
        if self._video is not None:
            with contextlib.suppress(OSError):
                encoded = self._video.encoded_bytes()
        return self._bytes + self._closed_video_bytes + encoded

    def _close_video(self, end: float) -> None:
        video, self._video = self._video, None
        if video is None:
            return
        try:
            video.close(end - self._video_start)
        except OSError as exc:
            log.warning("could not finish the replay video: %s", exc)
            self.error = self.error or f"The replay video could not be finished: {exc}"
        with contextlib.suppress(OSError):
            self._closed_video_bytes += video.path.stat().st_size
        if self._used_bytes() > self.max_bytes:
            self._reached("replay_max_bytes")
            self._full = True

    def _placed(self, action: dict[str, Any]) -> dict[str, Any]:
        """``action`` with the place of its picture among the ones that were kept."""
        before = action.get("before")
        if before is None or not self._dropped:
            return action
        if before >= self._dropped:
            return {**action, "before": before - self._dropped}
        kept = {
            key: value
            for key, value in action.items()
            if key not in ("before", "capturedAt", "outside")
        }
        return {**kept, "missing": "truncated"}

    def _run(self) -> None:
        # Ticks keep a fixed cadence so capture time does not stretch the interval; a tick that
        # is already late is skipped rather than queued. A sample asked for between ticks (an
        # interaction, a step ending) leaves the next tick where it was.
        due = self._clock()
        try:
            while not self._stop.is_set() and not self._full:
                self._wake.clear()
                started = self._clock()
                try:
                    self._sample()
                except Exception as exc:
                    if self.error is None:
                        log.warning("replay capture failed: %s", exc)
                    self.error = f"Screenshot capture failed: {exc}"
                finally:
                    self._initial_sample_done.set()
                now = self._clock()
                due = _next_tick(due, started, now, self.interval)
                soon = self._soon
                if soon is not None and started >= soon:
                    self._soon = soon = None
                wake = due if soon is None else min(due, soon)
                self._wake.wait(max(0.0, wake - now))
        finally:
            # The encoder belongs to this thread, so the video is finished here.
            self._close_video(max(0.0, time.monotonic() - self.started))

    def stop(self, *, discard: bool = False) -> dict[str, Any]:
        if self._result is not None:
            return self._result
        deadline = time.monotonic() + 2
        if not discard and self._thread.ident is not None:
            self._initial_sample_done.wait(timeout=max(0.0, deadline - time.monotonic()))
        self._stop.set()
        self._wake.set()
        with self._marks_lock:
            self._marks_lock.notify_all()
        if self._thread.ident is not None:
            self._thread.join(timeout=max(0.0, deadline - time.monotonic()))
        else:
            self._close_video(max(0.0, time.monotonic() - self.started))  # sampled on this thread
        duration = max(0.0, time.monotonic() - self.started)
        result: dict[str, Any] = {
            "startedAt": self.started_at,
            "duration": duration,
            "frames": list(self.frames),
            "actions": [self._placed(action) for action in self.actions],
            "truncated": self.truncated,
        }
        if self._limit is not None:
            setting, value = self._limit
            result["limit"] = {
                "setting": setting,
                "value": value,
                "missing": "start" if self._dropped else "end",
            }
        error = self.error
        if self._thread.is_alive():
            error = "Screenshot capture did not stop within two seconds; recording is incomplete."
        if not self.frames and error is None:
            error = (
                "No visible application window was available for recording."
                if self.scope == "window"
                else "No desktop frame was available for recording."
            )
        if error:
            result["error"] = error
        if discard:
            for frame in self.frames:
                try:
                    (self.report_dir / frame["path"]).unlink(missing_ok=True)
                except OSError as exc:
                    log.warning("could not discard replay frame: %s", exc)
            result["frames"] = []
            result["actions"] = []
        self._result = result
        return result
