# pyright: basic
"""Click-through outlines drawn around UI elements."""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.wintypes
import itertools
import logging
import math
import queue
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from types import TracebackType
from typing import Any, ClassVar, Self

from wintestkit.engine.box_layout import (
    Box,
    Label,
    Level,
    box_at,
    combine,
    lone_labels,
    page_boxes,
    place_labels,
)
from wintestkit.errors import EnvironmentNotReadyError
from wintestkit.uia import win32
from wintestkit.uia.element import Rect
from wintestkit.uia.screenshot import clip, window_frame

log = logging.getLogger("wintestkit.overlay")

RED = 0x000000FF  # COLORREF is 0x00BBGGRR
_MAGENTA = 0x00FF00FF  # colour key: painted magenta pixels are fully transparent


def parse_color(text: str) -> int:
    """Convert ``#RRGGBB`` to a COLORREF; magenta is nudged because it is the transparent key."""
    value = int(text.lstrip("#"), 16)
    color = ((value & 0xFF) << 16) | (value & 0xFF00) | (value >> 16)
    return color + 0x100 if color == _MAGENTA else color


_WM_SHOW = win32.WM_APP + 1
_WM_HIDE = win32.WM_APP + 2
_WM_CLOSE = win32.WM_APP + 3
_WM_UPDATE = win32.WM_APP + 4

_REQUESTS = (_WM_SHOW, _WM_HIDE, _WM_CLOSE, _WM_UPDATE)

_class_counter = itertools.count(1)
_REQUEST_TIMEOUT = 2.0


def _frame(rect: Rect, thickness: int) -> Iterator[Rect]:
    """The four bars of an outline drawn inside ``rect``."""
    t = max(1, min(thickness, (rect.width + 1) // 2, (rect.height + 1) // 2))
    yield Rect(rect.left, rect.top, rect.width, t)
    yield Rect(rect.left, rect.bottom - t, rect.width, t)
    yield Rect(rect.left, rect.top, t, rect.height)
    yield Rect(rect.right - t, rect.top, t, rect.height)


class _OverlayWindow:
    """A click-through window running on its own thread with a message loop.

    All public methods are thread-safe. The window never takes focus and never intercepts input.
    """

    _styles = (
        win32.WS_EX_LAYERED
        | win32.WS_EX_TRANSPARENT
        | win32.WS_EX_TOOLWINDOW
        | win32.WS_EX_NOACTIVATE
    )

    _thread_name = "wtk-overlay"

    def __init__(self) -> None:
        self._requests: queue.Queue[tuple[int, Any, threading.Event]] = queue.Queue()
        self._ready = threading.Event()
        self._failure: str | None = None
        self._closed = False
        self._thread_id = 0
        self._hwnd = 0
        self._class_name = f"WtkOverlay{next(_class_counter)}"
        self._wndproc = win32.WNDPROC(self._window_proc)  # keep a reference alive
        self._brushes: dict[int, Any] = {}
        self._visible = False
        self._thread = threading.Thread(target=self._run, name=self._thread_name, daemon=True)
        self._thread.start()
        if not self._ready.wait(5.0):
            raise EnvironmentNotReadyError("The highlight could not start. Try again.")
        if self._failure:
            raise EnvironmentNotReadyError(
                f"The highlight could not start. Try again.\nDetails: {self._failure}"
            )

    # -- public API -----------------------------------------------------------------------------

    def hide(self) -> None:
        self._request(_WM_HIDE, None)

    def close(self) -> None:
        """Destroy the window and stop the thread (idempotent)."""
        if self._closed:
            return
        self._closed = True
        self._request(_WM_CLOSE, None, wait=False)
        self._thread.join(timeout=_REQUEST_TIMEOUT)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def hwnd(self) -> int:
        return self._hwnd

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    # -- what an overlay draws, on the overlay thread -------------------------------------------

    def _created(self, hwnd: Any) -> None:
        """Set up the new window."""

    def _place(self, hwnd: Any, content: Any) -> None:
        """Show the content of a request."""
        raise NotImplementedError

    def _paint(self, hwnd: Any, hdc: Any) -> None:
        """Draw the window when Windows asks for it."""

    def _update(self, hwnd: Any) -> None:
        """Draw what has changed since the window was shown."""

    def _tick(self, hwnd: Any) -> None:
        """Answer the window's timer."""

    def _ending(self) -> None:
        """Release what the overlay holds: its thread is about to end."""

    def _fill(self, hdc: Any, rect: Rect, color: int) -> None:
        if color not in self._brushes:
            self._brushes[color] = win32.CreateSolidBrush(color)
        box = win32.RECT(rect.left, rect.top, rect.right, rect.bottom)
        win32.FillRect(hdc, ctypes.byref(box), self._brushes[color])

    def _set_visible(self, hwnd: Any, visible: bool) -> None:
        if visible != self._visible:
            self._visible = visible
            win32.ShowWindow(hwnd, win32.SW_SHOWNOACTIVATE if visible else win32.SW_HIDE)

    # -- cross-thread requests ------------------------------------------------------------------

    def _request(self, message: int, content: Any, wait: bool = True) -> None:
        if self._closed and message != _WM_CLOSE:
            return
        done = threading.Event()
        self._requests.put((message, content, done))
        if not win32.PostThreadMessageW(self._thread_id, message, 0, 0):
            return  # the thread is gone
        if wait:
            done.wait(_REQUEST_TIMEOUT)

    # -- overlay thread -------------------------------------------------------------------------

    def _window_proc(self, hwnd: Any, message: int, wparam: Any, lparam: Any) -> int:
        if message == win32.WM_PAINT:
            paint = win32.PAINTSTRUCT()
            hdc = win32.BeginPaint(hwnd, ctypes.byref(paint))
            try:
                self._paint(hwnd, hdc)
            finally:
                win32.EndPaint(hwnd, ctypes.byref(paint))
            return 0
        if message == win32.WM_TIMER:
            self._tick(hwnd)
            return 0
        if message == win32.WM_DESTROY:
            win32.PostQuitMessage(0)
            return 0
        return win32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _run(self) -> None:
        self._thread_id = win32.GetCurrentThreadId()
        hinstance = win32.GetModuleHandleW(None)
        registered = False
        # With text input the window gets a hidden second one, and Windows then puts only that one
        # above a window that is always on top.
        win32.ImmDisableIME(0)
        try:
            wndclass = win32.WNDCLASSEXW()
            wndclass.cbSize = ctypes.sizeof(win32.WNDCLASSEXW)
            wndclass.lpfnWndProc = self._wndproc
            wndclass.hInstance = hinstance
            wndclass.lpszClassName = self._class_name
            if not win32.RegisterClassExW(ctypes.byref(wndclass)):
                self._failure = f"RegisterClassExW failed ({ctypes.get_last_error()})"
                return
            registered = True
            hwnd = win32.CreateWindowExW(
                self._styles,
                self._class_name,
                None,
                win32.WS_POPUP,
                0,
                0,
                1,
                1,
                None,
                None,
                hinstance,
                None,
            )
            if not hwnd:
                self._failure = f"CreateWindowExW failed ({ctypes.get_last_error()})"
                return
            self._hwnd = int(hwnd)
            self._created(hwnd)
            # Force creation of this thread's message queue before announcing readiness, so
            # PostThreadMessageW from other threads cannot fail.
            message = win32.MSG()
            win32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)
            self._ready.set()
            self._pump(hwnd)
        finally:
            if not self._ready.is_set():
                self._ready.set()
            self._ending()
            for brush in self._brushes.values():
                win32.DeleteObject(brush)
            if registered:
                win32.UnregisterClassW(self._class_name, hinstance)

    def _pump(self, hwnd: Any) -> None:
        message = win32.MSG()
        while win32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.hWnd is None and message.message in _REQUESTS:
                self._handle(hwnd, message.message)
                continue
            win32.TranslateMessage(ctypes.byref(message))
            win32.DispatchMessageW(ctypes.byref(message))

    def _handle(self, hwnd: Any, message: int) -> None:
        try:
            kind, content, done = self._requests.get_nowait()
        except queue.Empty:
            return
        try:
            assert kind == message
            if kind == _WM_SHOW and content is not None:
                self._place(hwnd, content)
            elif kind == _WM_HIDE:
                win32.ShowWindow(hwnd, win32.SW_HIDE)
            elif kind == _WM_CLOSE:
                win32.DestroyWindow(hwnd)
            elif kind == _WM_UPDATE:
                self._update(hwnd)
        finally:
            done.set()


class Overlay(_OverlayWindow):
    """A topmost rectangle outline."""

    _styles = _OverlayWindow._styles | win32.WS_EX_TOPMOST

    def __init__(self, color: int = RED, thickness: int = 3) -> None:
        self._color = color
        self._thickness = thickness
        super().__init__()

    def show(self, rect: Rect) -> None:
        """Show (or move) the outline inside ``rect`` in screen coordinates."""
        self._request(_WM_SHOW, rect)

    def _created(self, hwnd: Any) -> None:
        win32.SetLayeredWindowAttributes(hwnd, _MAGENTA, 0, win32.LWA_COLORKEY)

    def _place(self, hwnd: Any, content: Rect) -> None:
        win32.SetWindowPos(
            hwnd,
            win32.HWND_TOPMOST,
            content.left,
            content.top,
            content.width,
            content.height,
            win32.SWP_NOACTIVATE | win32.SWP_SHOWWINDOW,
        )
        win32.InvalidateRect(hwnd, None, True)

    def _paint(self, hwnd: Any, hdc: Any) -> None:
        client = win32.RECT()
        win32.GetClientRect(hwnd, ctypes.byref(client))
        area = Rect(0, 0, client.right, client.bottom)
        self._fill(hdc, area, _MAGENTA)
        for bar in _frame(area, self._thickness):
            self._fill(hdc, bar, self._color)


# -- the boxes of an object and its parents --------------------------------------------------------

_WHITE = 0x00FFFFFF
_BLACK = 0x00000000
#: White text needs at least this contrast (WCAG), which every colour of the parents' boxes has.
_READABLE = 3.0
_WH_MOUSE_LL = 14
_LLMHF_INJECTED = 0x1
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_FONT_PIXELS = 12
_LABEL_PADDING = (5, 2)
#: Beside the name of the box under the mouse.
_HINT = "Ctrl+Click to open in Spy"
#: How much heavier the outline and the text of the box under the mouse are.
_EMPHASIS_LINE = 2
_EMPHASIS_TEXT = 1.25
#: How often the overlay looks where its window is.
_FOLLOW_MS = 30
#: A window that has kept its place this long has finished moving.
_SETTLED = 0.25


@dataclass(frozen=True, slots=True)
class Picture:
    """Boxes and labels in screen pixels, drawn for a window that was at ``anchor``."""

    boxes: tuple[Box, ...]
    labels: tuple[Label, ...]
    #: Where each label goes while its box is emphasized, when its text is larger.
    emphasized: tuple[Rect, ...]
    thickness: int
    scale: float
    window: int
    anchor: Rect
    #: Only the box under the mouse has its label; it is drawn heavier too.
    on_hover: bool = False

    @property
    def bounds(self) -> Rect:
        rects = [item.rect for item in (*self.boxes, *self.labels)] + [*self.emphasized]
        left, top = min(rect.left for rect in rects), min(rect.top for rect in rects)
        right, bottom = max(rect.right for rect in rects), max(rect.bottom for rect in rects)
        return Rect(left, top, right - left, bottom - top)


def text_color(background: int) -> int:
    """White, or black on a colour so light that white could hardly be read."""
    channels = [(background >> shift & 0xFF) / 255 for shift in (0, 8, 16)]
    linear = [
        each / 12.92 if each <= 0.04045 else ((each + 0.055) / 1.055) ** 2.4 for each in channels
    ]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return _WHITE if 1.05 / (luminance + 0.05) >= _READABLE else _BLACK


def _only_ctrl() -> bool:
    """Whether Ctrl is down without Shift or Alt, whose clicks are left to the application."""
    down = [
        bool(win32.GetAsyncKeyState(key) & 0x8000)
        for key in (win32.VK_CONTROL, win32.VK_SHIFT, win32.VK_MENU)
    ]
    return down == [True, False, False]


@contextlib.contextmanager
def _label_font(hdc: Any, scale: float, weight: int = win32.FW_SEMIBOLD) -> Iterator[None]:
    font = win32.CreateFontW(
        -round(_FONT_PIXELS * scale),
        *(0, 0, 0),
        weight,
        *(0, 0, 0),
        win32.DEFAULT_CHARSET,
        *(0, 0),
        win32.CLEARTYPE_QUALITY,
        0,
        "Segoe UI",
    )
    previous = win32.SelectObject(hdc, font)
    try:
        yield
    finally:
        win32.SelectObject(hdc, previous)
        win32.DeleteObject(font)


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def draw_boxes(
    levels: Sequence[Level],
    window: int,
    anchor: Rect,
    thickness: int,
    *,
    page_color: str | None = None,
) -> Picture:
    """Lay out the boxes of ``levels``, which were read while the window was at ``anchor``.

    With ``page_color`` the levels are elements of a page rather than an object and its parents: all
    boxes have that colour, and each shows its label only while the mouse is inside it.
    """
    on_hover = page_color is not None
    monitor = win32.monitor_rect(window)
    scale = win32.monitor_scale(window)
    if win32.IsZoomed(window):
        # A maximized window reaches past its monitor, where an outline would not be seen.
        clipped = ((level, clip(level.rect, monitor)) for level in levels)
        levels = [replace(level, rect=rect) for level, rect in clipped if rect is not None]
        area = monitor
    else:
        area = monitor if clip(anchor, monitor) == anchor else win32.virtual_screen_rect()
    boxes = combine(levels) if page_color is None else page_boxes(levels, page_color)
    horizontal, vertical = (round(padding * scale) for padding in _LABEL_PADDING)
    hdc = win32.CreateCompatibleDC(None)

    def measure(text: str) -> tuple[int, int]:
        size = ctypes.wintypes.SIZE()
        win32.GetTextExtentPoint32W(hdc, text, _utf16_length(text), ctypes.byref(size))
        return size.cx + 2 * horizontal, size.cy + 2 * vertical

    try:
        if on_hover:
            with _label_font(hdc, scale * _EMPHASIS_TEXT, win32.FW_NORMAL):
                hint, _ = measure(_HINT)
            with _label_font(hdc, scale * _EMPHASIS_TEXT):
                labels = lone_labels(
                    boxes, area, measure, thickness=thickness, scale=scale, hint=hint
                )
            emphasized = [label.rect for label in labels]
        else:
            with _label_font(hdc, scale):
                labels = place_labels(boxes, area, measure, thickness=thickness, scale=scale)
            with _label_font(hdc, scale * _EMPHASIS_TEXT):
                emphasized = [_grown(label.rect, *measure(label.text), area) for label in labels]
    finally:
        win32.DeleteDC(hdc)
    return Picture(
        tuple(boxes), tuple(labels), tuple(emphasized), thickness, scale, window, anchor, on_hover
    )


def _grown(rect: Rect, width: int, height: int, area: Rect) -> Rect:
    """``rect`` at a larger size, around the same middle line and still on the screen."""
    left = min(rect.left, area.right - width)
    top = min(rect.top - (height - rect.height) // 2, area.bottom - height)
    return Rect(max(left, area.left), max(top, area.top), width, height)


class BoxesOverlay(_OverlayWindow):
    """Boxes and labels that stay directly above one application window.

    Unlike :class:`Overlay` it is not topmost: windows in front of the application cover it. It
    moves with the window and hides while the window is hidden, minimized or being resized.

    A Ctrl+Click in a box can open what the box stands for; the application does not get that click.
    """

    _thread_name = "wtk-boxes"
    #: The windows of all of them: several can belong above the same application window.
    _open: ClassVar[set[int]] = set()

    def __init__(self) -> None:
        self._picture: Picture | None = None
        self._on_moved: Callable[[], None] = lambda: None
        self._on_open: Callable[[tuple[str, ...]], None] | None = None
        self._mouse_proc = win32.HOOKPROC(self._mouse_event)  # keep a reference alive
        self._mouse_hook: Any = None
        self._swallow_up = False
        self._position: Rect | None = None
        self._position_since = 0.0
        self._asked = False
        self._emphasized: str | None = None
        self._hovered: int | None = None
        self._drawn: int | None = None
        super().__init__()

    def _created(self, hwnd: Any) -> None:
        self._open.add(self._hwnd)

    def close(self) -> None:
        self._open.discard(self._hwnd)
        super().close()

    def show(
        self,
        picture: Picture,
        on_moved: Callable[[], None],
        on_open: Callable[[tuple[str, ...]], None] | None = None,
    ) -> None:
        """Draw ``picture``; ``on_moved`` is called each time its window has settled elsewhere.

        ``on_open`` gets the ids of the box that was Ctrl+Clicked, when its label shows on hover.
        Both run on the overlay's thread, so they must return at once.
        """
        self._request(_WM_SHOW, (picture, on_moved, on_open))

    def emphasize(self, node_id: str | None) -> None:
        """Draw the box of this object heavier, or none; returns at once.

        Requests that come faster than the boxes can be drawn are skipped, except the last one.
        """
        self._emphasized = node_id
        self._request(_WM_UPDATE, None, wait=False)

    def _place(self, hwnd: Any, content: tuple[Picture, Any, Any]) -> None:
        self._picture, self._on_moved, self._on_open = content
        self._position, self._asked = None, False
        self._hovered = self._box_under_mouse(self._picture, self._picture.anchor)
        if self._picture.boxes:
            self._render(hwnd, self._picture)
        self._tick(hwnd)
        win32.SetTimer(hwnd, 1, _FOLLOW_MS, None)

    def _update(self, hwnd: Any) -> None:
        picture = self._picture
        if picture is not None and picture.boxes and self._emphasized_box(picture) != self._drawn:
            self._render(hwnd, picture, in_place=True)

    def _box_under_mouse(self, picture: Picture, position: Rect) -> int | None:
        """The box the mouse is in while its window, now at ``position``, is what it points at."""
        point = win32.POINT()
        if not picture.on_hover or not win32.GetCursorPos(ctypes.byref(point)):
            return None
        return self._box_at(picture, position, point)

    @staticmethod
    def _box_at(picture: Picture, position: Rect, point: Any) -> int | None:
        # Cheaper than asking for the window, and the answer most of the time.
        left, top = position.left - picture.anchor.left, position.top - picture.anchor.top
        box = box_at(picture.boxes, point.x - left, point.y - top)
        if box is None:
            return None
        hit = int(win32.WindowFromPoint(point) or 0)
        return box if hit and win32.root_window(hit) == picture.window else None

    def _emphasized_box(self, picture: Picture) -> int | None:
        if picture.on_hover:
            return self._hovered
        node_id = self._emphasized
        if not node_id:
            return None
        return next((i for i, box in enumerate(picture.boxes) if node_id in box.node_ids), None)

    def _render(self, hwnd: Any, picture: Picture, in_place: bool = False) -> None:
        """Replace the window's whole content, size and position at once, so nothing flickers.

        With ``in_place`` it stays where it is: its window may have moved since ``anchor``.
        """
        bounds = picture.bounds
        emphasized = self._drawn = self._emphasized_box(picture)

        def local(rect: Rect) -> Rect:
            return replace(rect, left=rect.left - bounds.left, top=rect.top - bounds.top)

        screen = win32.GetDC(None)
        hdc = win32.CreateCompatibleDC(screen)
        bitmap = win32.CreateCompatibleBitmap(screen, bounds.width, bounds.height)
        previous = win32.SelectObject(hdc, bitmap)
        try:
            self._fill(hdc, Rect(0, 0, bounds.width, bounds.height), _MAGENTA)
            boxes, labels = list(enumerate(picture.boxes)), list(enumerate(picture.labels))
            # The emphasized box and label are drawn last, over the others.
            for index, box in sorted(boxes, key=lambda each: each[0] == emphasized):
                line = picture.thickness * (_EMPHASIS_LINE if index == emphasized else 1)
                for bar in _frame(local(box.rect), line):
                    self._fill(hdc, bar, parse_color(box.color))
            win32.SetBkMode(hdc, win32.BKMODE_TRANSPARENT)
            with _label_font(hdc, picture.scale):
                for _, label in labels:
                    if label.box != emphasized and not picture.on_hover:
                        self._write(hdc, local(label.rect), label, picture.scale)
            with _label_font(hdc, picture.scale * _EMPHASIS_TEXT):
                for index, label in labels:
                    if label.box == emphasized:
                        self._write(hdc, local(picture.emphasized[index]), label, picture.scale)
            win32.UpdateLayeredWindow(
                hwnd,
                screen,
                None if in_place else ctypes.byref(win32.POINT(bounds.left, bounds.top)),
                ctypes.byref(ctypes.wintypes.SIZE(bounds.width, bounds.height)),
                hdc,
                ctypes.byref(win32.POINT(0, 0)),
                _MAGENTA,
                None,
                win32.ULW_COLORKEY,
            )
        finally:
            win32.SelectObject(hdc, previous)
            win32.DeleteObject(bitmap)
            win32.DeleteDC(hdc)
            win32.ReleaseDC(None, screen)

    def _write(self, hdc: Any, rect: Rect, label: Label, scale: float) -> None:
        horizontal, vertical = (round(padding * scale) for padding in _LABEL_PADDING)
        color = parse_color(label.color)
        self._fill(hdc, rect, color)
        win32.SetTextColor(hdc, text_color(color))
        win32.TextOutW(
            hdc,
            rect.left + horizontal,
            rect.top + vertical,
            label.text,
            _utf16_length(label.text),
        )
        if label.hint:
            with _label_font(hdc, scale * _EMPHASIS_TEXT, win32.FW_NORMAL):
                left = rect.right - label.hint + horizontal
                win32.TextOutW(hdc, left, rect.top + vertical, _HINT, _utf16_length(_HINT))

    def _tick(self, hwnd: Any) -> None:
        self._hovered = None
        self._follow(hwnd)
        self._watch_clicks()

    def _follow(self, hwnd: Any) -> None:
        """Stay above the window, and emphasize the box under the mouse."""
        picture = self._picture
        if picture is None:
            return
        window = picture.window
        if win32.IsIconic(window) or not win32.IsWindowVisible(window) or win32.is_cloaked(window):
            self._set_visible(hwnd, False)
            return
        position = win32.window_rect(window)
        if position is None:
            return
        if position != self._position:
            self._position, self._position_since = position, time.monotonic()
            self._asked = False  # what is being read since the last call may be out of date
        anchor = picture.anchor
        # The boxes move with the window, but a new size lays its content out again.
        same_size = (position.width, position.height) == (anchor.width, anchor.height)
        if picture.boxes and same_size:
            bounds = picture.bounds
            win32.SetWindowPos(
                hwnd,
                None,
                bounds.left + position.left - anchor.left,
                bounds.top + position.top - anchor.top,
                0,
                0,
                win32.SWP_NOSIZE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE,
            )
            win32.place_above(hwnd, window, self._open)
            self._set_visible(hwnd, True)
            self._hovered = self._box_under_mouse(picture, position)
            self._update(hwnd)
        else:
            self._set_visible(hwnd, False)
        settled = time.monotonic() - self._position_since >= _SETTLED
        if position != anchor and settled and not self._asked:
            self._asked = True
            self._on_moved()

    # -- opening what a box stands for ----------------------------------------------------------

    def _watch_clicks(self) -> None:
        """Hook the mouse while Ctrl is down over a box, and only then.

        Everything the mouse does on the desktop waits for a hook, so there is usually none.
        """
        wanted = self._on_open is not None and self._hovered is not None and _only_ctrl()
        if wanted and self._mouse_hook is None:
            module = win32.GetModuleHandleW(None)
            hook = win32.SetWindowsHookExW(_WH_MOUSE_LL, self._mouse_proc, module, 0)
            self._mouse_hook = hook or None
        elif not wanted and not self._swallow_up:
            self._unhook()

    def _unhook(self) -> None:
        if self._mouse_hook is not None:
            win32.UnhookWindowsHookEx(self._mouse_hook)
            self._mouse_hook = None

    def _ending(self) -> None:
        self._unhook()

    def _mouse_event(self, code: int, message: int, address: int) -> int:
        if code >= 0 and message == _WM_LBUTTONDOWN:
            event = ctypes.cast(address, ctypes.POINTER(win32.MSLLHOOKSTRUCT)).contents
            # A click that a program sends (an action of the Spy, a test) is for the application.
            injected = bool(event.flags & _LLMHF_INJECTED)
            self._swallow_up = not injected and self._open_at(event.pt)
            if self._swallow_up:
                return 1
        elif code >= 0 and message == _WM_LBUTTONUP and self._swallow_up:
            self._swallow_up = False  # the application never saw the button go down
            return 1
        return int(win32.CallNextHookEx(self._mouse_hook, code, message, address))

    def _open_at(self, point: Any) -> bool:
        """Open the box at a point that was just clicked; whether there is one."""
        picture, position = self._picture, self._position
        if picture is None or position is None or self._on_open is None or not _only_ctrl():
            return False
        box = self._box_at(picture, position, point)
        if box is None:
            return False
        try:
            self._on_open(picture.boxes[box].node_ids)
        except Exception:
            log.exception("The clicked box could not be opened")
        return True


# -- how far loading the boxes is ------------------------------------------------------------------

#: All in pixels at 100 % scaling: the size of the label, the space inside it, where the text and
#: the bar begin, the height of the bar, and the space to the window's right and bottom edge.
_PROGRESS_SIZE = (224, 42)
_PROGRESS_PADDING = 12
_PROGRESS_TEXT_TOP = 5
_PROGRESS_BAR = (30, 4)
_PROGRESS_MARGIN = (12, 10)
_PROGRESS_BACK = 0x00222222
_PROGRESS_TRACK = 0x00555555
_PROGRESS_FILL = 0x00FF9A4C  # COLORREF is 0x00BBGGRR


class ProgressLabel(_OverlayWindow):
    """A line of text and a bar in the bottom right corner of an application window.

    Like :class:`BoxesOverlay` it moves with the window, windows in front of the application cover
    it, and it hides with the window. It is above the boxes. Clicks go to the application.
    """

    _thread_name = "wtk-progress"

    def __init__(self) -> None:
        self._window = 0
        self._scale = 1.0
        self._text = ""
        self._share = 0.0
        self._size = (0, 0)
        super().__init__()

    def _created(self, hwnd: Any) -> None:
        BoxesOverlay._open.add(self._hwnd)

    def close(self) -> None:
        BoxesOverlay._open.discard(self._hwnd)
        super().close()

    def show(self, window: int, text: str, share: float) -> None:
        """Show ``text`` in a corner of ``window``, with ``share`` (0 to 1) of the bar filled."""
        self._request(_WM_SHOW, (window, text, min(max(share, 0.0), 1.0)))

    @staticmethod
    def fits(window: int) -> bool:
        """Whether ``window`` is large enough to show it."""
        frame, scale = window_frame(window), win32.monitor_scale(window)
        (width, height), (right, bottom) = _PROGRESS_SIZE, _PROGRESS_MARGIN
        return (
            frame is not None
            and frame.width >= (width + right) * scale
            and frame.height >= (height + bottom) * scale
        )

    def _place(self, hwnd: Any, content: tuple[int, str, float]) -> None:
        self._window, self._text, self._share = content
        self._scale = win32.monitor_scale(self._window)
        self._render(hwnd)
        self._tick(hwnd)
        win32.SetTimer(hwnd, 1, _FOLLOW_MS, None)

    def _tick(self, hwnd: Any) -> None:
        window = self._window
        position = window_frame(window) if win32.IsWindowVisible(window) else None
        if position is None or win32.IsIconic(window) or win32.is_cloaked(window):
            self._set_visible(hwnd, False)
            return
        if win32.monitor_scale(window) != self._scale:
            self._scale = win32.monitor_scale(window)
            self._render(hwnd)
        width, height = self._size
        right, bottom = (round(margin * self._scale) for margin in _PROGRESS_MARGIN)
        left, top = position.right - right - width, position.bottom - bottom - height
        if left < position.left or top < position.top:
            self._set_visible(hwnd, False)  # the window is too small for it
            return
        flags = win32.SWP_NOSIZE | win32.SWP_NOZORDER | win32.SWP_NOACTIVATE
        win32.SetWindowPos(hwnd, None, left, top, 0, 0, flags)
        win32.place_above(hwnd, self._topmost_boxes())
        self._set_visible(hwnd, True)

    def _topmost_boxes(self) -> int:
        """The uppermost of the boxes that belong to the window, or the window itself."""
        highest = self._window
        above = int(win32.GetWindow(highest, win32.GW_HWNDPREV) or 0)
        while above in BoxesOverlay._open:
            if above != self._hwnd:
                highest = above
            above = int(win32.GetWindow(above, win32.GW_HWNDPREV) or 0)
        return highest

    def _render(self, hwnd: Any) -> None:
        """Draw it with smooth corners: each pixel has its own opacity."""
        scale = self._scale
        screen = win32.GetDC(None)
        hdc = win32.CreateCompatibleDC(screen)
        bitmap = previous = None
        try:
            padding = round(_PROGRESS_PADDING * scale)
            with _label_font(hdc, scale * _EMPHASIS_TEXT, win32.FW_NORMAL):
                extent = ctypes.wintypes.SIZE()
                length = _utf16_length(self._text)
                win32.GetTextExtentPoint32W(hdc, self._text, length, ctypes.byref(extent))
            width = max(round(_PROGRESS_SIZE[0] * scale), extent.cx + 2 * padding)
            height = round(_PROGRESS_SIZE[1] * scale)
            header = win32.BITMAPINFOHEADER()
            header.biSize = ctypes.sizeof(win32.BITMAPINFOHEADER)
            header.biWidth, header.biHeight = width, -height  # the first row is the top one
            header.biPlanes, header.biBitCount = 1, 32
            address = ctypes.c_void_p()
            bitmap = win32.CreateDIBSection(
                hdc, ctypes.byref(header), win32.DIB_RGB_COLORS, ctypes.byref(address), None, 0
            )
            if not bitmap or not address.value:
                return
            previous = win32.SelectObject(hdc, bitmap)
            whole = Rect(0, 0, width, height)
            top, thickness = (max(1, round(each * scale)) for each in _PROGRESS_BAR)
            track = Rect(padding, top, width - 2 * padding, thickness)
            filled = replace(track, width=round(track.width * self._share))
            self._fill(hdc, whole, _PROGRESS_BACK)
            self._fill(hdc, track, _PROGRESS_TRACK)
            self._fill(hdc, filled, _PROGRESS_FILL)
            win32.SetBkMode(hdc, win32.BKMODE_TRANSPARENT)
            win32.SetTextColor(hdc, _WHITE)
            with _label_font(hdc, scale * _EMPHASIS_TEXT, win32.FW_NORMAL):
                win32.TextOutW(hdc, padding, round(_PROGRESS_TEXT_TOP * scale), self._text, length)
            win32.GdiFlush()
            pixels = (ctypes.c_ubyte * (width * height * 4)).from_address(address.value)
            pixels[3::4] = b"\xff" * (width * height)  # drawing leaves the opacity at 0
            _round_corners(pixels, width, filled, thickness / 2, _PROGRESS_TRACK)
            _round_corners(pixels, width, track, thickness / 2, _PROGRESS_BACK)
            _round_corners(pixels, width, whole, 4 * scale, None)
            blend = win32.BLENDFUNCTION(0, 0, 255, win32.AC_SRC_ALPHA)
            win32.UpdateLayeredWindow(
                hwnd,
                screen,
                None,
                ctypes.byref(ctypes.wintypes.SIZE(width, height)),
                hdc,
                ctypes.byref(win32.POINT(0, 0)),
                0,
                ctypes.byref(blend),
                win32.ULW_ALPHA,
            )
            self._size = (width, height)
        finally:
            if previous:
                win32.SelectObject(hdc, previous)
            if bitmap:
                win32.DeleteObject(bitmap)
            win32.DeleteDC(hdc)
            win32.ReleaseDC(None, screen)


def _round_corners(pixels: Any, stride: int, rect: Rect, radius: float, behind: int | None) -> None:
    """Blend the corners of ``rect`` into the colour ``behind`` it, or into nothing (``None``).

    ``pixels`` has four bytes (blue, green, red, opacity) for each pixel, ``stride`` pixels a row.
    """
    size = min(math.ceil(radius), rect.width // 2, rect.height // 2)
    steps = (0.125, 0.375, 0.625, 0.875)
    under = (0, 0, 0, 0)
    if behind is not None:
        under = (behind >> 16 & 0xFF, behind >> 8 & 0xFF, behind & 0xFF, 0xFF)
    for y, x in itertools.product(range(size), repeat=2):
        inside = sum(
            math.hypot(radius - x - right, radius - y - down) <= radius
            for right, down in itertools.product(steps, repeat=2)
        )
        share = inside / len(steps) ** 2
        for column in {rect.left + x, rect.right - 1 - x}:
            for row in {rect.top + y, rect.bottom - 1 - y}:
                start = (row * stride + column) * 4
                for each in range(4):
                    own = pixels[start + each]
                    pixels[start + each] = round(own * share + under[each] * (1 - share))


def flash(
    rect: Rect,
    duration_ms: int = 1500,
    *,
    color: int = RED,
    thickness: int = 3,
    blink: bool = True,
    block: bool = False,
    after: Callable[[], None] | None = None,
) -> None:
    """Outline ``rect`` for ``duration_ms`` (blinking three times unless ``blink=False``).

    With ``block=False`` this returns immediately and the outline is managed by a daemon thread.
    ``after`` is called once the outline is gone, even if it could not be shown.
    """

    def run() -> None:
        try:
            with Overlay(color, thickness) as overlay:
                if not blink:
                    overlay.show(rect)
                    time.sleep(duration_ms / 1000)
                    return
                step = duration_ms / 1000 / 6
                for _ in range(3):
                    overlay.show(rect)
                    time.sleep(step)
                    overlay.hide()
                    time.sleep(step)
        except EnvironmentNotReadyError:
            log.warning("could not show the highlight overlay", exc_info=True)
        finally:
            if after is not None:
                after()

    if block:
        run()
    else:
        threading.Thread(target=run, name="wtk-flash", daemon=True).start()
