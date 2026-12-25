"""Lossless report images, screenshot capture defaults and explicit PNG export."""

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from wintestkit import artifacts, runtime
from wintestkit.engine import treedump
from wintestkit.uia import element, screenshot, win32
from wintestkit.uia.element import Rect
from wintestkit.uia.png import encode_png
from wintestkit.uia.webp import encode_webp

WIDTH, HEIGHT = 7, 12
PIXELS = bytes(range(WIDTH * HEIGHT * 3))


def assert_image(data: bytes, expected_format: str) -> None:
    with Image.open(BytesIO(data)) as image:
        assert image.format == expected_format
        assert image.size == (WIDTH, HEIGHT)
        assert image.convert("RGB").tobytes() == PIXELS


def test_capture_apis_default_to_lossless_webp(monkeypatch: pytest.MonkeyPatch) -> None:
    bounds = Rect(0, 0, WIDTH, HEIGHT)
    monkeypatch.setattr(win32, "virtual_screen_rect", lambda: bounds)
    monkeypatch.setattr(screenshot, "_capture_pixels", lambda *args: (WIDTH, HEIGHT, PIXELS))
    assert screenshot.capture_screen_pixels() == (WIDTH, HEIGHT, PIXELS)
    element = Mock(rect=bounds)
    for captured in (
        screenshot.capture(bounds),
        screenshot.capture_screen(),
        screenshot.capture_element(element),
    ):
        assert captured is not None
        assert_image(captured, "WEBP")


@pytest.mark.parametrize(
    ("source_format", "extension"),
    [("png", ".png"), ("png", ".WEBP"), ("webp", ".webp"), ("webp", ".PNG")],
)
def test_save_uses_extension_and_preserves_pixels(
    tmp_path: Path, source_format: str, extension: str
) -> None:
    encoder = encode_png if source_format == "png" else encode_webp
    captured = encoder(WIDTH, HEIGHT, PIXELS)
    path = tmp_path / "export" / f"capture{extension}"
    assert screenshot.save(captured, path) == path
    assert_image(path.read_bytes(), extension[1:].upper())
    if extension[1:].lower() == source_format:
        assert path.read_bytes() == captured


def test_save_rejects_unsupported_extension_without_writing(tmp_path: Path) -> None:
    path = tmp_path / "capture.jpg"
    with pytest.raises(ValueError, match=r"\.webp or \.png"):
        screenshot.save(encode_webp(WIDTH, HEIGHT, PIXELS), path)
    assert not path.exists()


@pytest.mark.parametrize("width,height,pixels", [(0, 1, b""), (1, 1, b"1234")])
def test_webp_rejects_invalid_pixels(width: int, height: int, pixels: bytes) -> None:
    with pytest.raises(ValueError):
        encode_webp(width, height, pixels)


def test_failure_and_step_artifacts_are_webp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = encode_webp(WIDTH, HEIGHT, PIXELS)
    app = Mock()
    app.main_window.return_value.native_window_handle = 42
    monkeypatch.setattr(screenshot, "capture_app_window", lambda hwnd: captured)
    monkeypatch.setattr(screenshot, "capture_screen", lambda: captured)
    monkeypatch.setattr(treedump, "dump", lambda *args, **kwargs: "Window")
    failure = artifacts.capture_failure(app, tmp_path)
    assert failure.screenshots == [tmp_path / "window.webp"]
    failure = artifacts.capture_failure(app, tmp_path, screenshots_desktop=True)
    assert failure.screenshots == [tmp_path / "window.webp", tmp_path / "desktop.webp"]
    assert failure.tree_dump == tmp_path / "tree.txt"
    step = artifacts.capture_step_screenshot(app, tmp_path, 3)
    assert step == tmp_path / "steps/3.webp"
    for path in [*failure.screenshots, step]:
        assert_image(path.read_bytes(), "WEBP")
    assert not list(tmp_path.rglob("*.png"))


def test_failure_artifacts_include_the_wpf_object_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.engine import snapshot
    from wintestkit.engine.diagnose import Candidate, Diagnostic
    from wintestkit.errors import ElementNotFoundError

    app = Mock()
    app.main_window.return_value.native_window_handle = 42
    near, listed = Mock(), []
    inner = Diagnostic("not_found", "", "", "", 0, (Candidate(near, 0, ()),))
    error = ElementNotFoundError(Diagnostic("within_failed", "", "", "", 0, within=inner))
    monkeypatch.setattr(screenshot, "capture_app_window", lambda hwnd: None)
    monkeypatch.setattr(treedump, "dump", lambda *args, **kwargs: "Window")
    taken: list[Path] = []

    def write(target: object, path: Path, *, candidates: list[object]) -> Path:
        assert target is app
        listed.append(candidates)
        taken.append(path)
        path.write_text("{}", encoding="utf-8")
        return path

    monkeypatch.setattr(snapshot, "write_snapshot", write)
    failure = artifacts.capture_failure(app, tmp_path)
    assert failure.objects_snapshot == tmp_path / "objects.json" == taken[0]
    artifacts.capture_failure(app, tmp_path, error=error)
    artifacts.capture_failure(app, tmp_path, error=AssertionError())
    assert listed == [[], [near], []]

    def broken(target: object, path: Path, *, candidates: object) -> Path:
        raise RuntimeError("inspector gone")

    monkeypatch.setattr(snapshot, "write_snapshot", broken)
    failure = artifacts.capture_failure(app, tmp_path)  # a failed snapshot never fails capture
    assert failure.objects_snapshot is None and failure.tree_dump == tmp_path / "tree.txt"


def test_failed_window_capture_does_not_prevent_desktop_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(hwnd: int) -> bytes:
        raise OSError("window unavailable")

    monkeypatch.setattr(screenshot, "capture_app_window", unavailable)
    monkeypatch.setattr(screenshot, "capture_screen", lambda: encode_webp(WIDTH, HEIGHT, PIXELS))
    monkeypatch.setattr(treedump, "dump", lambda *args, **kwargs: "Window")
    assert artifacts.capture_step_screenshot(Mock(), tmp_path, 1) is None
    failure = artifacts.capture_failure(Mock(), tmp_path, screenshots_desktop=True)
    assert failure.screenshots == [tmp_path / "desktop.webp"]
    assert_image(failure.screenshots[0].read_bytes(), "WEBP")


class Windows:
    """Top-level windows by handle: who owns them, whose they are and whether they show."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.owner: dict[int, int] = {}
        self.pid: dict[int, int] = {}
        self.hidden: set[int] = set()
        monkeypatch.setattr(win32, "root_window", lambda hwnd: hwnd)
        monkeypatch.setattr(win32, "IsWindow", lambda hwnd: hwnd in self.pid)
        monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: hwnd not in self.hidden)
        monkeypatch.setattr(win32, "window_owner", lambda hwnd: self.owner.get(hwnd, 0))
        monkeypatch.setattr(win32, "window_pid", lambda hwnd: self.pid[hwnd])

    def add(self, hwnd: int, owner: int = 0, *, pid: int = 7, hidden: bool = False) -> Any:
        self.owner[hwnd], self.pid[hwnd] = owner, pid
        if hidden:
            self.hidden.add(hwnd)
        return SimpleNamespace(native_window_handle=hwnd, name=f"Window {hwnd}")


def test_the_evidence_is_of_the_window_the_test_looked_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    windows = Windows(monkeypatch)
    front, used = windows.add(1), windows.add(2)
    app = SimpleNamespace(main_window=lambda: front)
    pictured: list[int] = []

    def capture(hwnd: int) -> bytes:
        pictured.append(hwnd)
        return encode_webp(WIDTH, HEIGHT, PIXELS)

    monkeypatch.setattr(screenshot, "capture_app_window", capture)
    monkeypatch.setattr(
        element, "from_handle", lambda hwnd: SimpleNamespace(native_window_handle=hwnd, name="Used")
    )
    monkeypatch.setattr(treedump, "dump", lambda window, **_: window.name)
    runtime.begin_test("test_ui.py::test_one")
    try:
        assert artifacts.capture_failure(app, tmp_path / "a").window_title == "Window 1"
        runtime.note_window(used)
        failure = artifacts.capture_failure(app, tmp_path / "b")
        assert failure.window_title == "Used"
        assert failure.tree_dump is not None
        assert failure.tree_dump.read_text(encoding="utf-8") == "Used"
        with runtime.same_window():  # looking elsewhere for an explanation changes nothing
            runtime.note_window(front)
        assert artifacts.capture_step_screenshot(app, tmp_path / "b", 1) is not None
        assert pictured == [1, 2, 2]
        del windows.pid[2]  # it closed
        assert artifacts.evidence_window(app) is front
    finally:
        runtime.end_test()
    runtime.note_window(used)  # no test is running
    assert runtime.window_in_use() is None


def test_a_dialog_is_shown_on_the_window_that_owns_it(monkeypatch: pytest.MonkeyPatch) -> None:
    windows = Windows(monkeypatch)
    windows.add(1)
    windows.add(5, hidden=True)
    windows.add(6, pid=8)
    runtime.begin_test("test_ui.py::test_one")
    try:
        for window, shown in (
            (windows.add(2, owner=1), 1),
            (windows.add(3, owner=5), 3),  # WPF gives a window outside the taskbar a hidden owner
            (windows.add(4, owner=6), 4),  # another program's window is never pictured
        ):
            runtime.note_window(window)
            assert artifacts.window_in_use() == shown
    finally:
        runtime.end_test()
