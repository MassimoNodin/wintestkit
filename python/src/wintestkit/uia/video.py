# pyright: basic
"""H.264 MP4 writing with Windows' own Media Foundation encoder, for whole-screen replays.

Frames arrive only when the screen changed, so the video has a variable frame rate: each frame
is stamped with its time and lasts until the next one. Every call must come from the thread that
created the writer.

Media Foundation ships with Windows, so this adds no package. PyAV would add about 80 MB, and its
bundled FFmpeg includes x264, which is GPL. The per-step pictures in the report stay stills,
because they must be exact and a video seek is not.
"""

from __future__ import annotations

import ctypes
import uuid
from ctypes import POINTER, WINFUNCTYPE, byref, c_int64, c_uint32, c_uint64, c_void_p, wintypes
from pathlib import Path
from typing import Any

_HRESULT = ctypes.HRESULT
_MF_VERSION = 0x00020070
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106: COM already set up on this thread another way
_TICKS = 10_000_000  # Media Foundation times are in 100 ns units

GRID = 30
"""Frames per second of the file. The encoder fills the gaps between frames by repeating the last
one, so each frame is given its own slot on this grid and appears exactly at its stored time."""

MAX_WIDTH, MAX_HEIGHT = 4096, 2304
"""The largest frame Windows' software H.264 encoder takes."""


class VideoUnavailable(Exception):
    """Media Foundation or its H.264 encoder isn't available, or refused this frame size."""


class _GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> _GUID:
        guid = cls()
        ctypes.memmove(guid.bytes, uuid.UUID(text).bytes_le, 16)
        return guid


def _video_format(fourcc: int) -> _GUID:
    return _GUID.of(f"{fourcc:08x}-0000-0010-8000-00aa00389b71")


_MAJOR_TYPE = _GUID.of("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
_MEDIA_TYPE_VIDEO = _GUID.of("73646976-0000-0010-8000-00aa00389b71")
_SUBTYPE = _GUID.of("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
_FORMAT_H264 = _video_format(0x34363248)
_FORMAT_RGB32 = _video_format(22)
_AVG_BITRATE = _GUID.of("20332624-fb0d-4d9e-bd0d-cbf6786c102e")
_INTERLACE_MODE = _GUID.of("e2724bb8-e676-4806-b4b2-a8d6efb44ccd")
_FRAME_SIZE = _GUID.of("1652c33d-d6b2-4012-b834-72030849a37d")
_FRAME_RATE = _GUID.of("c459a2e8-3d2c-4e44-b132-fee5156c7bb0")
_PIXEL_ASPECT_RATIO = _GUID.of("c6376a1e-8d0a-4027-be45-6d9a0ad39bb6")
_DEFAULT_STRIDE = _GUID.of("644b4e48-1e02-4516-b0eb-c01ca9d49ac6")
_MPEG2_PROFILE = _GUID.of("ad76a80b-2d5c-4e0b-b375-64e520137036")
_HARDWARE_TRANSFORMS = _GUID.of("a634a91c-822b-41b9-a494-4de4643612b0")
_DISABLE_THROTTLING = _GUID.of("08b845d8-2b74-4afe-9d53-be16d2d5ae4f")
_RATE_CONTROL_MODE = _GUID.of("1c0608e9-370c-4710-8a58-cb6181c42423")
_QUALITY = _GUID.of("fcbf57a3-7ea5-4b0c-9644-69b40c39c391")
_GOP_SIZE = _GUID.of("95f31b26-95a4-41aa-9303-246a7fc6eef1")
_B_PICTURES = _GUID.of("8d390aac-dc5c-4200-b57f-814d04babab2")
_PROGRESSIVE = 2
_PROFILE_HIGH = 100
_RATE_CONTROL_QUALITY = 3

# Vtable slots. IMFAttributes follows IUnknown; IMFMediaType and IMFSample follow IMFAttributes.
_RELEASE = 2
_SET_UINT32, _SET_UINT64, _SET_GUID = 21, 22, 24
_BUFFER_LOCK, _BUFFER_UNLOCK, _BUFFER_SET_LENGTH = 3, 4, 6
_SAMPLE_SET_TIME, _SAMPLE_SET_DURATION, _SAMPLE_ADD_BUFFER = 36, 38, 42
_WRITER_ADD_STREAM, _WRITER_SET_INPUT, _WRITER_BEGIN = 3, 4, 5
_WRITER_WRITE, _WRITER_FINALIZE, _WRITER_STATISTICS = 6, 11, 13


class _Statistics(ctypes.Structure):
    """MF_SINK_WRITER_STATISTICS."""

    _fields_ = [
        ("cb", wintypes.DWORD),
        ("last_received", c_int64),
        ("last_encoded", c_int64),
        ("last_processed", c_int64),
        ("last_tick", c_int64),
        ("last_request", c_int64),
        ("received", c_uint64),
        ("encoded", c_uint64),
        ("processed", c_uint64),
        ("ticks", c_uint64),
        ("queued_bytes", wintypes.DWORD),
        ("processed_bytes", c_uint64),
        ("outstanding", wintypes.DWORD),
        ("rate_received", wintypes.DWORD),
        ("rate_encoded", wintypes.DWORD),
        ("rate_processed", wintypes.DWORD),
    ]


def _call(obj: c_void_p, slot: int, *args: object, types: tuple[Any, ...]) -> None:
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    WINFUNCTYPE(_HRESULT, c_void_p, *types)(table[slot])(obj, *args)


def _release(obj: c_void_p) -> None:
    if obj:
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
        WINFUNCTYPE(ctypes.c_ulong, c_void_p)(table[_RELEASE])(obj)


def _set(obj: c_void_p, key: _GUID, value: int | _GUID, *, wide: bool = False) -> None:
    if isinstance(value, _GUID):
        _call(obj, _SET_GUID, byref(key), byref(value), types=(POINTER(_GUID), POINTER(_GUID)))
    elif wide:
        _call(obj, _SET_UINT64, byref(key), c_uint64(value), types=(POINTER(_GUID), c_uint64))
    else:
        _call(obj, _SET_UINT32, byref(key), c_uint32(value), types=(POINTER(_GUID), c_uint32))


def _pair(high: int, low: int) -> int:
    return (high << 32) | low


class _Library:
    """The Media Foundation entry points, loaded on first use."""

    def __init__(self) -> None:
        try:
            plat = ctypes.WinDLL("mfplat")
            readwrite = ctypes.WinDLL("mfreadwrite")
            ole = ctypes.WinDLL("ole32")
        except OSError as exc:  # Windows N without the Media Feature Pack
            raise VideoUnavailable(f"Media Foundation isn't installed: {exc}") from exc
        self.startup = WINFUNCTYPE(_HRESULT, wintypes.ULONG, wintypes.DWORD)(("MFStartup", plat))
        self.shutdown = WINFUNCTYPE(_HRESULT)(("MFShutdown", plat))
        self.media_type = WINFUNCTYPE(_HRESULT, POINTER(c_void_p))(("MFCreateMediaType", plat))
        self.attributes = WINFUNCTYPE(_HRESULT, POINTER(c_void_p), c_uint32)(
            ("MFCreateAttributes", plat)
        )
        self.sample = WINFUNCTYPE(_HRESULT, POINTER(c_void_p))(("MFCreateSample", plat))
        self.buffer = WINFUNCTYPE(_HRESULT, wintypes.DWORD, POINTER(c_void_p))(
            ("MFCreateMemoryBuffer", plat)
        )
        self.sink_writer = WINFUNCTYPE(
            _HRESULT, wintypes.LPCWSTR, c_void_p, c_void_p, POINTER(c_void_p)
        )(("MFCreateSinkWriterFromURL", readwrite))
        self.co_initialize = ole.CoInitializeEx
        self.co_initialize.argtypes = [c_void_p, wintypes.DWORD]
        self.co_initialize.restype = ctypes.c_long
        self.co_uninitialize = ole.CoUninitialize


_library: _Library | None = None


def _mf() -> _Library:
    global _library
    if _library is None:
        _library = _Library()
    return _library


class H264Writer:
    """Write BGRX frames (top row first, as GDI captures them) to an H.264 MP4 file.

    A frame is written once the next one arrives, so it lasts until then; :meth:`close` gives the
    last frame the time up to ``end``.
    """

    def __init__(self, path: Path, width: int, height: int, *, quality: int = 80) -> None:
        if width <= 0 or height <= 0 or width % 2 or height % 2:
            raise VideoUnavailable(f"H.264 needs an even frame size, not {width}x{height}")
        if width > MAX_WIDTH or height > MAX_HEIGHT:
            raise VideoUnavailable(
                f"{width}x{height} is larger than the encoder's {MAX_WIDTH}x{MAX_HEIGHT}"
            )
        self.path = path
        self.width, self.height = width, height
        self.frames = 0
        self._writer = c_void_p()
        self._stream = wintypes.DWORD()
        self._pending: tuple[bytes, int] | None = None
        self._last_tick = -1
        self._closed = False
        mf = _mf()
        initialized = mf.co_initialize(None, 0)
        self._uninitialize = initialized >= 0
        if initialized < 0 and initialized != _RPC_E_CHANGED_MODE:
            raise VideoUnavailable(f"COM could not start (0x{initialized & 0xFFFFFFFF:08X})")
        try:
            mf.startup(_MF_VERSION, 0)
        except OSError as exc:
            self._end_com()
            raise VideoUnavailable(f"Media Foundation could not start: {exc}") from exc
        try:
            self._open(mf, quality)
        except OSError as exc:
            self._shutdown()
            path.unlink(missing_ok=True)
            raise VideoUnavailable(f"The H.264 encoder refused {width}x{height}: {exc}") from exc

    def _open(self, mf: _Library, quality: int) -> None:
        attributes, output, source, params = c_void_p(), c_void_p(), c_void_p(), c_void_p()
        try:
            mf.attributes(byref(attributes), 2)
            _set(attributes, _HARDWARE_TRANSFORMS, 0)  # the software encoder is faster here
            # Throttled: a frame waits while the encoder is behind instead of queueing, so memory
            # stays bounded (a whole screen is ~20 MB) and the recorder skips ticks instead.
            _set(attributes, _DISABLE_THROTTLING, 0)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            mf.sink_writer(str(self.path), None, attributes, byref(self._writer))
            size, rate, square = (
                _pair(self.width, self.height),
                _pair(GRID, 1),
                _pair(1, 1),
            )
            mf.media_type(byref(output))
            _set(output, _MAJOR_TYPE, _MEDIA_TYPE_VIDEO)
            _set(output, _SUBTYPE, _FORMAT_H264)
            _set(output, _AVG_BITRATE, 8_000_000)
            _set(output, _INTERLACE_MODE, _PROGRESSIVE)
            _set(output, _MPEG2_PROFILE, _PROFILE_HIGH)
            _set(output, _FRAME_SIZE, size, wide=True)
            _set(output, _FRAME_RATE, rate, wide=True)
            _set(output, _PIXEL_ASPECT_RATIO, square, wide=True)
            _call(
                self._writer,
                _WRITER_ADD_STREAM,
                output,
                byref(self._stream),
                types=(c_void_p, POINTER(wintypes.DWORD)),
            )
            mf.media_type(byref(source))
            _set(source, _MAJOR_TYPE, _MEDIA_TYPE_VIDEO)
            _set(source, _SUBTYPE, _FORMAT_RGB32)
            _set(source, _INTERLACE_MODE, _PROGRESSIVE)
            _set(source, _DEFAULT_STRIDE, self.width * 4)  # positive: top row first
            _set(source, _FRAME_SIZE, size, wide=True)
            _set(source, _FRAME_RATE, rate, wide=True)
            _set(source, _PIXEL_ASPECT_RATIO, square, wide=True)
            mf.attributes(byref(params), 4)
            _set(params, _RATE_CONTROL_MODE, _RATE_CONTROL_QUALITY)
            _set(params, _QUALITY, quality)
            _set(params, _GOP_SIZE, GRID)  # a key frame every second, so seeking stays quick
            # B-frames reorder frames, which shifts every frame one slot later in the file.
            _set(params, _B_PICTURES, 0)
            _call(
                self._writer,
                _WRITER_SET_INPUT,
                self._stream,
                source,
                params,
                types=(wintypes.DWORD, c_void_p, c_void_p),
            )
            _call(self._writer, _WRITER_BEGIN, types=())
        finally:
            for obj in (attributes, output, source, params):
                _release(obj)

    def add(self, bgrx: bytes, time: float) -> float:
        """Queue a frame shown from ``time`` seconds into the video; the time it is stored at.

        Times are rounded to :data:`GRID` and kept increasing, so the returned time is where a
        player finds this frame.
        """
        if self._closed:
            raise ValueError("the video is closed")
        if len(bgrx) != self.width * self.height * 4:
            raise ValueError(f"expected {self.width}x{self.height} BGRX pixels")
        tick = max(round(time * GRID), self._last_tick + 1)
        if self._pending is not None:
            self._write(*self._pending, tick)
        self._pending = (bgrx, tick)
        self._last_tick = tick
        return tick / GRID

    def _write(self, bgrx: bytes, tick: int, until: int) -> None:
        mf = _mf()
        buffer, sample = c_void_p(), c_void_p()
        try:
            mf.buffer(len(bgrx), byref(buffer))
            data = c_void_p()
            _call(
                buffer,
                _BUFFER_LOCK,
                byref(data),
                None,
                None,
                types=(POINTER(c_void_p), c_void_p, c_void_p),
            )
            ctypes.memmove(data, bgrx, len(bgrx))
            _call(buffer, _BUFFER_UNLOCK, types=())
            _call(buffer, _BUFFER_SET_LENGTH, wintypes.DWORD(len(bgrx)), types=(wintypes.DWORD,))
            mf.sample(byref(sample))
            _call(sample, _SAMPLE_ADD_BUFFER, buffer, types=(c_void_p,))
            _call(sample, _SAMPLE_SET_TIME, c_int64(tick * _TICKS // GRID), types=(c_int64,))
            length = max(1, until - tick) * _TICKS // GRID
            _call(sample, _SAMPLE_SET_DURATION, c_int64(length), types=(c_int64,))
            _call(
                self._writer,
                _WRITER_WRITE,
                self._stream,
                sample,
                types=(wintypes.DWORD, c_void_p),
            )
            self.frames += 1
        finally:
            _release(sample)
            _release(buffer)

    def encoded_bytes(self) -> int:
        """Bytes of video encoded so far. The file itself stays nearly empty until :meth:`close`."""
        if self._closed:
            return self.path.stat().st_size if self.path.exists() else 0
        stats = _Statistics()
        stats.cb = ctypes.sizeof(_Statistics)
        _call(
            self._writer,
            _WRITER_STATISTICS,
            self._stream,
            byref(stats),
            types=(wintypes.DWORD, POINTER(_Statistics)),
        )
        return int(stats.processed_bytes)

    def close(self, end: float | None = None) -> None:
        """Write the last frame, lasting until ``end`` seconds, and finish the file."""
        if self._closed:
            return
        self._closed = True
        try:
            if self._pending is not None:
                bgrx, tick = self._pending
                self._pending = None
                until = tick + 1 if end is None else max(tick + 1, round(end * GRID))
                self._write(bgrx, tick, until)
            _call(self._writer, _WRITER_FINALIZE, types=())
        finally:
            self._shutdown()

    def _shutdown(self) -> None:
        _release(self._writer)
        self._writer = c_void_p()
        _mf().shutdown()
        self._end_com()

    def _end_com(self) -> None:
        if self._uninitialize:
            self._uninitialize = False
            _mf().co_uninitialize()
