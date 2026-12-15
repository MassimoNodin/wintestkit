"""Bounded, best-effort screenshot recording without cross-thread UI Automation."""

from __future__ import annotations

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

Pixels = tuple[int, int, bytes]


class ScreenFrame(NamedTuple):
    """RGB rows and the screen rectangle (physical pixels) they were captured from.

    ``alpha`` marks the pixels no window covered (0) when the frame spans a window and popups
    that reach past it.
    """

    rect: Rect
    rgb: bytes
    alpha: bytes | None = None


Captured = bytes | Pixels | ScreenFrame

log = logging.getLogger("wintestkit.replay")


def _encode_frame(captured: Captured) -> bytes:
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
        self.truncated = False
        self.error: str | None = None
        self.window: int | None = None
        self.window_pid: int | None = None
        self._bytes = 0
        self._digest: bytes | None = None
        self._marks: list[int] = []
        self._taken: list[int] = []  # marks the sample in progress will place
        self._marks_lock = threading.Condition()
        self._samples = 0
        self._capture = capture or self._capture_window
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
            return ScreenFrame(*screenshot.capture_screen_frame())
        if self.window is None:
            return None
        frame = screenshot.capture_app_frame(self.window, self.window_pid)
        return ScreenFrame(*frame) if frame is not None else None

    def _sample(self) -> None:
        with self._marks_lock:
            marks, self._marks = self._marks, []
            self._taken = marks
        shown = False
        try:
            shown = self._sample_frame()
        finally:
            with self._marks_lock:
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
        if isinstance(captured, ScreenFrame):
            placed = captured.rect
            digest = hashlib.sha256(
                b"%d,%d,%d,%d," % (placed.left, placed.top, placed.width, placed.height)
                + captured.rgb
                + (captured.alpha or b"")
            ).digest()
        elif isinstance(captured, tuple):
            width, height, rgb = captured
            digest = hashlib.sha256(b"%d,%d," % (width, height) + rgb).digest()
        else:
            digest = hashlib.sha256(captured).digest()
        if digest == self._digest:
            return True
        encoded = _encode_frame(captured)
        if len(self.frames) >= self.max_frames or self._bytes + len(encoded) > self.max_bytes:
            self.truncated = True
            return False
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{len(self.frames):06d}.webp"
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
        self._bytes += len(encoded)
        self._digest = digest
        return True

    def _run(self) -> None:
        # Ticks keep a fixed cadence so capture time does not stretch the interval; a tick that
        # is already late is skipped rather than queued.
        due = time.monotonic()
        while not self._stop.is_set() and not self.truncated:
            self._wake.clear()
            try:
                self._sample()
            except Exception as exc:
                if self.error is None:
                    log.warning("replay capture failed: %s", exc)
                self.error = f"Screenshot capture failed: {exc}"
            finally:
                self._initial_sample_done.set()
            now = time.monotonic()
            due = max(due + self.interval, now)
            self._wake.wait(due - now)

    def stop(self, *, discard: bool = False) -> dict[str, Any]:
        if self._result is not None:
            return self._result
        deadline = time.monotonic() + 2
        if not discard and self._thread.ident is not None:
            self._initial_sample_done.wait(timeout=max(0.0, deadline - time.monotonic()))
        self._stop.set()
        self._wake.set()
        if self._thread.ident is not None:
            self._thread.join(timeout=max(0.0, deadline - time.monotonic()))
        duration = max(0.0, time.monotonic() - self.started)
        result: dict[str, Any] = {
            "startedAt": self.started_at,
            "duration": duration,
            "frames": list(self.frames),
            "truncated": self.truncated,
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
        self._result = result
        return result
