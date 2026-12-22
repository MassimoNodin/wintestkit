"""Window recordings never fall back to desktop capture."""

from io import BytesIO
from typing import Any
from unittest.mock import Mock

import pytest
from PIL import Image

from wintestkit.errors import EnvironmentNotReadyError
from wintestkit.uia import screenshot, win32
from wintestkit.uia.element import Rect


def test_window_capture_uses_window_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: True)
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: False)

    def bounds(hwnd: int, pointer: Any) -> int:
        pointer._obj.left, pointer._obj.top = 10, 20
        pointer._obj.right, pointer._obj.bottom = 110, 100
        return 1

    monkeypatch.setattr(win32.user32, "GetWindowRect", bounds)

    def frame(hwnd: int, attribute: int, pointer: Any, size: int) -> int:
        # The visible frame sits inside the invisible resize borders.
        visible = pointer._obj
        visible.left, visible.top, visible.right, visible.bottom = 17, 20, 103, 93
        return 0

    dwm = Mock()
    dwm.DwmGetWindowAttribute = frame
    monkeypatch.setattr(win32, "dwmapi", dwm)
    calls: list[tuple[Rect, int | None, Rect | None]] = []

    def pixels(rect: Rect, hwnd: int | None = None, crop: Rect | None = None):
        calls.append((rect, hwnd, crop))
        return 1, 1, b"\x00\x00\x00"

    monkeypatch.setattr(screenshot, "_capture_pixels", pixels)
    assert screenshot.capture_window(42) == screenshot.encode_webp(1, 1, b"\x00\x00\x00")
    assert calls == [(Rect(10, 20, 100, 80), 42, Rect(7, 0, 86, 73))]


def test_window_drawn_smaller_than_shown_is_stretched_to_screen_pixels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Not DPI aware at 150%: the application draws 100x80, the screen shows 150x120.
    monkeypatch.setattr(win32, "drawn_window_size", lambda hwnd: (100, 80))
    drawn = Image.new("RGB", (100, 80), (32, 32, 32))
    drawn.paste((255, 0, 0), (40, 60, 60, 70))
    calls: list[tuple[Rect, int | None]] = []

    def pixels(rect: Rect, hwnd: int | None = None, crop: Rect | None = None):
        calls.append((rect, hwnd))
        return 100, 80, drawn.tobytes()

    monkeypatch.setattr(screenshot, "_capture_pixels", pixels)
    rect, visible = Rect(10, 20, 150, 120), Rect(12, 0, 126, 108)
    width, height, rgb = screenshot._render_window(42, rect, visible)
    assert calls == [(Rect(10, 20, 100, 80), 42)]
    assert (width, height) == (126, 108)
    shown = Image.frombytes("RGB", (width, height), rgb)
    # The red box is at 60,90 to 90,105 on screen, less the 12 px invisible border.
    assert shown.getpixel((63, 97)) == (255, 0, 0)
    assert shown.getpixel((40, 60)) == (32, 32, 32)
    assert shown.getpixel((120, 104)) == (32, 32, 32)


def test_stretching_keeps_the_invisible_borders_out_of_the_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Measured at 150%: black borders of 8 drawn pixels at the sides and 7 at the bottom, while
    # the visible frame starts 11 screen pixels (7.3 drawn ones) in.
    monkeypatch.setattr(win32, "drawn_window_size", lambda hwnd: (1400, 970))
    drawn = Image.new("RGB", (1400, 970))
    drawn.paste((192, 192, 192), (8, 0, 1392, 963))
    monkeypatch.setattr(screenshot, "_capture_pixels", lambda *args: (1400, 970, drawn.tobytes()))
    width, height, rgb = screenshot._render_window(
        42, Rect(2733, -1560, 2100, 1455), Rect(11, 0, 2078, 1444)
    )
    assert (width, height) == (2078, 1444)
    assert rgb == b"\xc0" * (2078 * 1444 * 3)


def test_black_border_hairline_is_trimmed_but_content_is_kept() -> None:
    black, grey = b"\x00\x00\x00", b"\x20\x20\x20"
    # Black on the left, right and bottom edges, as a rendered window leaves them.
    rows = [black + grey * 3 + black] * 3 + [black * 5]
    width, height, rgb = screenshot.trim_black_edges(5, 4, b"".join(rows))
    assert (width, height, rgb) == (3, 3, grey * 9)
    plain = grey * 20
    assert screenshot.trim_black_edges(5, 4, plain) == (5, 4, plain)


def test_window_capture_keeps_whole_window_without_dwm_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dwm = Mock()
    dwm.DwmGetWindowAttribute = lambda *args: 1
    monkeypatch.setattr(win32, "dwmapi", dwm)
    assert screenshot._visible_frame(42, Rect(10, 20, 100, 80)) is None


def test_reused_window_handle_does_not_capture_another_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: 200)
    assert screenshot.capture_window(42, expected_pid=100) is None


@pytest.mark.parametrize("minimized", [False, True])
def test_hidden_or_minimized_window_returns_no_frame(
    monkeypatch: pytest.MonkeyPatch, minimized: bool
) -> None:
    monkeypatch.setattr(win32, "IsWindowVisible", lambda hwnd: minimized)
    monkeypatch.setattr(win32, "IsIconic", lambda hwnd: minimized)
    assert screenshot.capture_window(42) is None


def test_owned_popups_follow_the_owner_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    # Topmost first: 5 is owned by 4, which the main window 1 owns; 3 is another top-level window
    # of the app, 2 belongs to another owner, and 6 and 7 own each other.
    owners = {5: 4, 4: 1, 2: 9, 6: 7, 7: 6}
    monkeypatch.setattr(win32, "top_level_windows", lambda pids: [5, 4, 3, 2, 1, 6])
    monkeypatch.setattr(win32, "window_owner", lambda hwnd: owners.get(hwnd, 0))
    assert screenshot.owned_popups(1, 100) == [4, 5]


def _solid(rect: Rect, value: int) -> tuple[Rect, bytes]:
    return rect, bytes([value]) * (rect.width * rect.height * 3)


def _rows(*rows: list[int]) -> bytes:
    return b"".join(bytes([value] * 3) for row in rows for value in row)


def test_app_frame_paints_popups_over_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    shots = {1: _solid(Rect(0, 0, 4, 3), 10), 4: _solid(Rect(1, 1, 2, 1), 20)}
    calls: list[tuple[int, int | None, int]] = []

    def frame(hwnd: int, pid: int | None = None, *, trim_limit: int = 2) -> tuple[Rect, bytes]:
        calls.append((hwnd, pid, trim_limit))
        return shots[hwnd]

    monkeypatch.setattr(screenshot, "capture_window_frame", frame)
    monkeypatch.setattr(screenshot, "owned_popups", lambda hwnd, pid: [4])
    monkeypatch.setattr(screenshot, "_see_through", lambda hwnd: False)
    assert screenshot.capture_app_frame(1, 100) == (
        Rect(0, 0, 4, 3),
        _rows([10] * 4, [10, 20, 20, 10], [10] * 4),
        None,
    )
    assert calls == [(1, 100, 2), (4, 100, 2)]


def test_app_frame_grows_to_cover_a_popup_past_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shots = {1: _solid(Rect(0, 0, 4, 3), 10), 5: _solid(Rect(3, 2, 2, 2), 30)}
    monkeypatch.setattr(screenshot, "capture_window_frame", lambda hwnd, pid, **_: shots[hwnd])
    monkeypatch.setattr(screenshot, "owned_popups", lambda hwnd, pid: [5])
    monkeypatch.setattr(screenshot, "_see_through", lambda hwnd: False)
    rect, rgb, alpha = screenshot.capture_app_frame(1, 100) or (None, b"", None)
    assert rect == Rect(0, 0, 5, 4)
    assert rgb == _rows([10] * 4 + [0], [10] * 4 + [0], [10, 10, 10, 30, 30], [0, 0, 0, 30, 30])
    assert alpha == bytes([255] * 4 + [0] + [255] * 4 + [0] + [255] * 5 + [0, 0, 0, 255, 255])


def test_app_window_picture_keeps_popups_and_clears_what_no_window_covers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shots = {1: _solid(Rect(0, 0, 4, 3), 10), 5: _solid(Rect(3, 2, 2, 2), 30)}
    pids: list[int | None] = []

    def frame(hwnd: int, pid: int | None = None, **_: object) -> tuple[Rect, bytes]:
        pids.append(pid)
        return shots[hwnd]

    monkeypatch.setattr(screenshot, "capture_window_frame", frame)
    monkeypatch.setattr(screenshot, "owned_popups", lambda hwnd, pid: [5])
    monkeypatch.setattr(screenshot, "_see_through", lambda hwnd: False)
    monkeypatch.setattr(win32, "window_pid", lambda hwnd: 100)
    encoded = screenshot.capture_app_window(1)
    assert encoded is not None
    with Image.open(BytesIO(encoded)) as image:
        assert image.size == (5, 4)
        assert image.mode == "RGBA"
        assert image.getpixel((4, 3)) == (30, 30, 30, 255)  # the popup, past the window
        assert image.getpixel((4, 0))[3] == 0  # beside the window, above the popup
        assert image.getpixel((0, 0)) == (10, 10, 10, 255)
    assert pids == [None, 100]  # the popup must belong to the window's process
    monkeypatch.setattr(screenshot, "owned_popups", lambda hwnd, pid: [])
    with Image.open(BytesIO(screenshot.capture_app_window(1) or b"")) as image:
        assert (image.size, image.mode) == ((4, 3), "RGB")  # no popup: as before
    monkeypatch.setattr(screenshot, "capture_window_frame", lambda hwnd, pid, **_: None)
    assert screenshot.capture_app_window(1) is None


def test_see_through_popups_lose_their_clear_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []

    def frame(hwnd: int, pid: int | None = None, *, trim_limit: int = 2) -> tuple[Rect, bytes]:
        calls.append((hwnd, trim_limit))
        if hwnd == 6:
            raise EnvironmentNotReadyError("closed while being captured")
        return _solid(Rect(0, 0, 2, 2), 10 if hwnd == 1 else 0)

    monkeypatch.setattr(screenshot, "capture_window_frame", frame)
    monkeypatch.setattr(screenshot, "owned_popups", lambda hwnd, pid: [5, 6])
    monkeypatch.setattr(screenshot, "_see_through", lambda hwnd: True)
    # The see-through popup trims every black edge, so all black means nothing is drawn yet.
    assert screenshot.capture_app_frame(1, 100) == (*_solid(Rect(0, 0, 2, 2), 10), None)
    assert calls == [(1, 2), (5, 1 << 16), (6, 1 << 16)]


def test_webp_alpha_marks_uncovered_pixels() -> None:
    encoded = screenshot.encode_webp(2, 1, b"\xff\x00\x00\x00\x00\xff", b"\xff\x00")
    with Image.open(BytesIO(encoded)) as image:
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (255, 0, 0, 255)
        assert image.getpixel((1, 0))[3] == 0
    with pytest.raises(ValueError, match="alpha"):
        screenshot.encode_webp(2, 1, bytes(6), b"\xff")


@pytest.mark.parametrize("failure", ["dc", "bitmap", "select", "blit", "clear", "print", "read"])
def test_capture_failure_releases_gdi_resources(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(win32, "GetDC", Mock(return_value=10))
    monkeypatch.setattr(
        win32, "CreateCompatibleDC", Mock(return_value=0 if failure == "dc" else 20)
    )
    monkeypatch.setattr(
        win32, "CreateCompatibleBitmap", Mock(return_value=0 if failure == "bitmap" else 30)
    )

    def select(device: Any, bitmap: Any) -> int:
        calls.append(("select", bitmap))
        return 0 if failure == "select" else 40

    monkeypatch.setattr(win32, "SelectObject", select)
    monkeypatch.setattr(win32, "BitBlt", Mock(return_value=0 if failure == "blit" else 1))
    monkeypatch.setattr(win32.gdi32, "PatBlt", Mock(return_value=0 if failure == "clear" else 1))
    monkeypatch.setattr(
        win32.user32, "PrintWindow", Mock(return_value=0 if failure == "print" else 1)
    )
    monkeypatch.setattr(win32, "GetDIBits", Mock(return_value=0))
    monkeypatch.setattr(win32, "DeleteObject", lambda bitmap: calls.append(("delete", bitmap)))
    monkeypatch.setattr(win32, "DeleteDC", lambda device: calls.append(("delete_dc", device)))
    monkeypatch.setattr(win32, "ReleaseDC", lambda hwnd, device: calls.append(("release", device)))

    with pytest.raises(EnvironmentNotReadyError):
        screenshot._capture_bitmap(Rect(0, 0, 2, 2), 42 if failure in {"clear", "print"} else None)

    if failure == "dc":
        assert calls == [("release", 10)]
    elif failure == "bitmap":
        assert calls == [("delete_dc", 20), ("release", 10)]
    elif failure == "select":
        assert calls == [("select", 30), ("delete", 30), ("delete_dc", 20), ("release", 10)]
    else:
        assert calls == [
            ("select", 30),
            ("select", 40),
            ("delete", 30),
            ("delete_dc", 20),
            ("release", 10),
        ]
