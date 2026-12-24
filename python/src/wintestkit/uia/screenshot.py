# pyright: basic
"""Lossless WebP screen capture using GDI, with explicit PNG export."""

from __future__ import annotations

import ctypes
import math
from dataclasses import replace
from io import BytesIO
from pathlib import Path

from PIL import Image

from wintestkit.backends.element import TargetElement
from wintestkit.errors import EnvironmentNotReadyError
from wintestkit.uia import win32
from wintestkit.uia.element import Rect
from wintestkit.uia.png import encode_png
from wintestkit.uia.webp import encode_webp

DWMWA_EXTENDED_FRAME_BOUNDS = 9


def clip(rect: Rect, bounds: Rect) -> Rect | None:
    """Intersection of two rectangles, ``None`` when they do not overlap."""
    left, top = max(rect.left, bounds.left), max(rect.top, bounds.top)
    right, bottom = min(rect.right, bounds.right), min(rect.bottom, bounds.bottom)
    if right <= left or bottom <= top:
        return None
    return Rect(left, top, right - left, bottom - top)


def capture(rect: Rect) -> bytes:
    """Capture a screen rectangle (physical pixels, virtual-screen coordinates) as WebP bytes."""
    return _capture_bitmap(rect)


Pixels = tuple[int, int, bytes]
"""Width, height and RGB rows of an uncompressed capture."""


def _capture_bitmap(rect: Rect, hwnd: int | None = None, crop: Rect | None = None) -> bytes:
    return encode_webp(*_capture_pixels(rect, hwnd, crop))


def _capture_pixels(rect: Rect, hwnd: int | None = None, crop: Rect | None = None) -> Pixels:
    width, height, bgra = _capture_bgrx(rect, hwnd, crop)
    rgb = bytearray(width * height * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    return width, height, bytes(rgb)


def _capture_bgrx(rect: Rect, hwnd: int | None = None, crop: Rect | None = None) -> Pixels:
    """Like :func:`_capture_pixels` but four bytes a pixel, blue first, as GDI renders them."""
    if rect.is_empty():
        raise ValueError("cannot capture an empty rectangle")
    width, height = rect.width, rect.height
    screen_dc = win32.GetDC(None)
    if not screen_dc:
        raise EnvironmentNotReadyError(
            "Couldn't capture the screen. Check that the app is visible and "
            "try again.\nDetails: could not get the screen device context."
        )
    memory_dc = None
    bitmap = None
    previous = None
    try:
        memory_dc = win32.CreateCompatibleDC(screen_dc)
        if not memory_dc:
            raise EnvironmentNotReadyError(
                "Couldn't capture the screen. Check that the app is visible and "
                "try again.\nDetails: could not create the capture device context."
            )
        bitmap = win32.CreateCompatibleBitmap(screen_dc, width, height)
        if not bitmap:
            raise EnvironmentNotReadyError(
                "Couldn't capture the screen. Check that the app is visible "
                "and try again.\nDetails: could not create the capture bitmap."
            )
        previous = win32.SelectObject(memory_dc, bitmap)
        if not previous or previous == ctypes.c_void_p(-1).value:
            previous = None
            raise EnvironmentNotReadyError(
                "Couldn't capture the screen. Check that the app is visible "
                "and try again.\nDetails: could not select the capture bitmap."
            )
        if hwnd is None:
            ok = win32.BitBlt(
                memory_dc,
                0,
                0,
                width,
                height,
                screen_dc,
                rect.left,
                rect.top,
                win32.SRCCOPY | win32.CAPTUREBLT,
            )
        else:
            clear = win32.gdi32.PatBlt
            clear.argtypes = [
                win32.HANDLE,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_ulong,
            ]
            clear.restype = ctypes.c_int
            if not clear(memory_dc, 0, 0, width, height, 0x00000042):
                raise EnvironmentNotReadyError(
                    "Couldn't capture the screen. Check that the app is visible and "
                    "try again.\nDetails: could not clear the window capture bitmap."
                )
            print_window = win32.user32.PrintWindow
            print_window.argtypes = [win32.HWND, win32.HANDLE, ctypes.c_uint]
            print_window.restype = ctypes.c_int
            ok = print_window(hwnd, memory_dc, 2)
        if not ok:
            raise EnvironmentNotReadyError(
                "Couldn't capture the window or screen. Check "
                "that the app is responding and try again."
            )
        header = win32.BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(win32.BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height  # top-down rows
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = win32.BI_RGB
        buffer = ctypes.create_string_buffer(width * height * 4)
        win32.SelectObject(memory_dc, previous)
        previous = None
        lines = win32.GetDIBits(
            memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), win32.DIB_RGB_COLORS
        )
        if lines != height:
            raise EnvironmentNotReadyError(
                "Couldn't capture the screen. Check that the app is visible and "
                "try again.\nDetails: could not read the captured screen bitmap."
            )
    finally:
        if previous is not None:
            win32.SelectObject(memory_dc, previous)
        if bitmap:
            win32.DeleteObject(bitmap)
        if memory_dc:
            win32.DeleteDC(memory_dc)
        win32.ReleaseDC(None, screen_dc)
    bgra = buffer.raw
    if crop is not None and (crop.width, crop.height) != (width, height):
        stride = width * 4
        bgra = b"".join(
            bgra[row * stride + crop.left * 4 : row * stride + crop.right * 4]
            for row in range(crop.top, crop.bottom)
        )
        width, height = crop.width, crop.height
    return width, height, bgra


def capture_screen() -> bytes:
    """Capture the whole virtual screen."""
    return encode_webp(*capture_screen_pixels())


def capture_screen_pixels() -> Pixels:
    """Capture uncompressed desktop pixels so replay can deduplicate before encoding."""
    return _capture_pixels(win32.virtual_screen_rect())


def capture_screen_frame() -> tuple[Rect, bytes]:
    """Like :func:`capture_screen_pixels`, with the screen rectangle the pixels came from."""
    rect = win32.virtual_screen_rect()
    width, height, rgb = _capture_pixels(rect)
    return Rect(rect.left, rect.top, width, height), rgb


def capture_screen_bgrx() -> tuple[Rect, bytes]:
    """The whole virtual screen as four bytes a pixel, blue first, as a video encoder takes it."""
    rect = win32.virtual_screen_rect()
    width, height, bgrx = _capture_bgrx(rect)
    return Rect(rect.left, rect.top, width, height), bgrx


def capture_element(el: TargetElement) -> bytes | None:
    """Capture an element's visible area; ``None`` if it has no on-screen rectangle."""
    rect = el.rect
    if rect is None:
        return None
    clipped = clip(rect, win32.virtual_screen_rect())
    return capture(clipped) if clipped is not None else None


def _visible_frame(hwnd: int, window: Rect) -> Rect | None:
    """The window's visible frame inside its rectangle, without the invisible resize borders."""
    bounds = win32.RECT()
    try:
        failed = win32.dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(bounds), ctypes.sizeof(bounds)
        )
    except OSError:
        return None
    if failed:
        return None
    visible = clip(
        Rect(bounds.left, bounds.top, bounds.right - bounds.left, bounds.bottom - bounds.top),
        window,
    )
    if visible is None:
        return None
    return Rect(visible.left - window.left, visible.top - window.top, visible.width, visible.height)


def window_frame(hwnd: int) -> Rect | None:
    """Where a window is seen on screen, without the invisible resize borders; ``None``: gone."""
    window = win32.window_rect(hwnd)
    visible = None if window is None else _visible_frame(hwnd, window)
    if window is None or visible is None:
        return window
    return replace(visible, left=window.left + visible.left, top=window.top + visible.top)


def _render_window(hwnd: int, rect: Rect, visible: Rect | None) -> Pixels:
    """Render a window in physical pixels, cropped to its visible frame.

    ``PrintWindow`` draws at the application's own size. When Windows stretches the window on
    screen, that is not the size of ``rect``, so the picture is stretched the same way: element
    rectangles are physical pixels and must land on what they name.
    """
    drawn = win32.drawn_window_size(hwnd)
    if drawn is None or drawn == (rect.width, rect.height) or 0 in drawn:
        return _capture_pixels(rect, hwnd, visible)
    width, height, rgb = _capture_pixels(Rect(rect.left, rect.top, *drawn), hwnd)
    area = visible or Rect(0, 0, rect.width, rect.height)
    across, down = width / rect.width, height / rect.height
    # Only whole pixels inside the frame: the invisible borders are black and stretching would
    # blend them into its edges.
    inside = (
        math.ceil(area.left * across),
        math.ceil(area.top * down),
        math.floor(area.right * across),
        math.floor(area.bottom * down),
    )
    with (
        Image.frombytes("RGB", (width, height), rgb) as image,
        image.crop(inside) as frame,
        frame.resize((area.width, area.height), Image.Resampling.BILINEAR) as shown,
    ):
        return shown.width, shown.height, shown.tobytes()


def capture_window(hwnd: int, expected_pid: int | None = None) -> bytes | None:
    """Render only the target HWND; never fall back to overlapping desktop pixels."""
    pixels = capture_window_pixels(hwnd, expected_pid)
    return encode_webp(*pixels) if pixels is not None else None


def capture_window_pixels(hwnd: int, expected_pid: int | None = None) -> Pixels | None:
    """Like :func:`capture_window` but uncompressed, so unchanged frames can skip encoding."""
    frame = capture_window_frame(hwnd, expected_pid)
    if frame is None:
        return None
    bounds, rgb = frame
    return bounds.width, bounds.height, rgb


def capture_window_frame(
    hwnd: int, expected_pid: int | None = None, *, trim_limit: int = 2
) -> tuple[Rect, bytes] | None:
    """Render one HWND, retaining the screen origin through frame cropping and black trim.

    ``trim_limit`` is how many pure-black outer rows and columns may be dropped.
    """
    if expected_pid is not None and win32.window_pid(hwnd) != expected_pid:
        return None
    if not win32.IsWindowVisible(hwnd) or win32.IsIconic(hwnd):
        return None
    get_rect = win32.user32.GetWindowRect
    get_rect.argtypes = [win32.HWND, ctypes.POINTER(win32.RECT)]
    get_rect.restype = ctypes.c_int
    bounds = win32.RECT()
    if not get_rect(hwnd, ctypes.byref(bounds)):
        return None
    rect = Rect(bounds.left, bounds.top, bounds.right - bounds.left, bounds.bottom - bounds.top)
    if rect.is_empty():
        return None
    visible = _visible_frame(hwnd, rect)
    width, height, rgb = _render_window(hwnd, rect, visible)
    if not get_rect(hwnd, ctypes.byref(bounds)):
        return None
    if rect != Rect(
        bounds.left, bounds.top, bounds.right - bounds.left, bounds.bottom - bounds.top
    ):
        return None
    if expected_pid is not None and win32.window_pid(hwnd) != expected_pid:
        return None
    trimmed, pixels = _trim_black_frame(width, height, rgb, trim_limit)
    if not win32.IsWindowVisible(hwnd) or win32.IsIconic(hwnd):
        return None
    return Rect(
        rect.left + (visible.left if visible else 0) + trimmed.left,
        rect.top + (visible.top if visible else 0) + trimmed.top,
        trimmed.width,
        trimmed.height,
    ), pixels


def owned_popups(hwnd: int, pid: int) -> list[int]:
    """Visible windows of process ``pid`` that ``hwnd`` owns, directly or through another popup.

    These are its drop-down lists, menus, tooltips and dialogs. Bottom of the z-order first.
    """
    found: list[int] = []
    for top in win32.top_level_windows({pid}):
        if top == hwnd:
            continue
        seen = {top}
        owner = win32.window_owner(top)
        while owner and owner not in seen:
            if owner == hwnd:
                found.append(top)
                break
            seen.add(owner)
            owner = win32.window_owner(owner)
    found.reverse()
    return found


def _see_through(hwnd: int) -> bool:
    return bool(int(win32.GetWindowLongW(hwnd, win32.GWL_EXSTYLE)) & win32.WS_EX_LAYERED)


AppFrame = tuple[Rect, bytes, bytes | None]
"""Screen rectangle, RGB rows and, when some of it is not covered by any window, an alpha mask."""


def capture_app_frame(hwnd: int, expected_pid: int | None = None) -> AppFrame | None:
    """Render a window with the popups it owns (drop-down lists, menus, dialogs) on top.

    Only windows of the same process are rendered, each on its own, so another app's windows
    never appear. When a popup reaches past the window the frame grows to cover it, and the
    mask marks the area no window covers (255 where a window is, 0 elsewhere).

    Windows Graphics Capture's ``IncludeSecondaryWindows`` is not used instead: it needs Windows 11
    24H2, and it silently drops an open list whenever another app's window overlaps the main one.
    """
    base = capture_window_frame(hwnd, expected_pid)
    if base is None:
        return None
    pid = expected_pid if expected_pid is not None else win32.window_pid(hwnd)
    layers = [base]
    for popup in owned_popups(hwnd, pid):
        # A see-through popup (WPF draws its shadow that way) renders its clear margin as black:
        # PrintWindow gives no alpha. Shadows flatten to black too, so the margin is whole rows
        # and columns at the edges and trimming them leaves what is actually drawn.
        see_through = _see_through(popup)
        try:
            shot = capture_window_frame(popup, pid, trim_limit=1 << 16 if see_through else 2)
        except (EnvironmentNotReadyError, OSError, ValueError):
            continue  # it closed while being captured
        if shot is not None and any(shot[1]):
            layers.append(shot)
    if len(layers) == 1:
        return base[0], base[1], None
    return _compose(layers)


def capture_app_window(hwnd: int, expected_pid: int | None = None) -> bytes | None:
    """Like :func:`capture_window`, with the popups the window owns drawn on top.

    Where a popup reaches past the window, the picture grows to cover it and the area no window
    covers is transparent.
    """
    frame = capture_app_frame(hwnd, expected_pid)
    if frame is None:
        return None
    rect, rgb, alpha = frame
    return encode_webp(rect.width, rect.height, rgb, alpha)


def _compose(layers: list[tuple[Rect, bytes]]) -> AppFrame:
    """Paint each layer over the ones before it on one canvas covering all of them."""
    left = min(rect.left for rect, _ in layers)
    top = min(rect.top for rect, _ in layers)
    right = max(rect.right for rect, _ in layers)
    bottom = max(rect.bottom for rect, _ in layers)
    union = Rect(left, top, right - left, bottom - top)
    canvas = bytearray(union.width * union.height * 3)
    covered = layers[0][0] == union
    mask = None if covered else bytearray(union.width * union.height)
    for rect, rgb in layers:
        x, row = rect.left - left, rect.width * 3
        for y in range(rect.height):
            at = (rect.top - top + y) * union.width + x
            canvas[at * 3 : at * 3 + row] = rgb[y * row : (y + 1) * row]
            if mask is not None:
                mask[at : at + rect.width] = b"\xff" * rect.width
    return union, bytes(canvas), bytes(mask) if mask is not None else None


def trim_black_edges(width: int, height: int, rgb: bytes, limit: int = 2) -> Pixels:
    """Drop up to ``limit`` outer rows and columns that are pure black.

    A rendered window keeps a hairline of the invisible border on some edges; real content is
    almost never pure black along a whole edge, so this only removes that remnant.
    """
    bounds, pixels = _trim_black_frame(width, height, rgb, limit)
    return bounds.width, bounds.height, pixels


def _trim_black_frame(width: int, height: int, rgb: bytes, limit: int = 2) -> tuple[Rect, bytes]:
    stride = width * 3

    def row_black(y: int) -> bool:
        return not any(rgb[y * stride : (y + 1) * stride])

    def column_black(x: int) -> bool:
        return not any(rgb[y * stride + x * 3 + c] for y in range(top, bottom) for c in range(3))

    top, bottom = 0, height
    while top < min(limit, bottom - 1) and row_black(top):
        top += 1
    while height - bottom < limit and bottom - 1 > top and row_black(bottom - 1):
        bottom -= 1
    left, right = 0, width
    while left < min(limit, right - 1) and column_black(left):
        left += 1
    while width - right < limit and right - 1 > left and column_black(right - 1):
        right -= 1
    if (left, top, right, bottom) == (0, 0, width, height):
        return Rect(0, 0, width, height), rgb
    trimmed = b"".join(
        rgb[y * stride + left * 3 : y * stride + right * 3] for y in range(top, bottom)
    )
    return Rect(left, top, right - left, bottom - top), trimmed


def save(image: bytes, path: Path) -> Path:
    """Save to ``.webp`` (lossless) or explicitly export to ``.png`` without changing pixels."""
    path = Path(path)
    formats = {".webp": "WEBP", ".png": "PNG"}
    target_format = formats.get(path.suffix.lower())
    if target_format is None:
        raise ValueError("screenshot path must end in .webp or .png")
    with Image.open(BytesIO(image)) as source:
        if source.format != target_format:
            with source.convert("RGB") as pixels:
                encoder = encode_webp if target_format == "WEBP" else encode_png
                image = encoder(pixels.width, pixels.height, pixels.tobytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(image)
    return path
