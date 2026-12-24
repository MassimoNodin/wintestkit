"""Frame boundaries and strict decoding."""

import struct

import pytest

from wintestkit.inspector.transport import MemoryTransport, read_frame, write_frame


def test_frame_roundtrip() -> None:
    transport = MemoryTransport()
    write_frame(transport, {"id": 1}, 1.0)
    assert read_frame(MemoryTransport(transport.written), 1.0) == {"id": 1}


@pytest.mark.parametrize("data", [b"\x01", struct.pack("<I", 9) + b"{}"])
def test_eof(data: bytes) -> None:
    with pytest.raises(EOFError):
        read_frame(MemoryTransport(data), 1.0)


def test_oversize() -> None:
    with pytest.raises(ValueError):
        read_frame(MemoryTransport(struct.pack("<I", 1_048_577)), 1.0)


def test_duplicate_keys() -> None:
    data = b'{"a":1,"a":2}'
    with pytest.raises(ValueError):
        read_frame(MemoryTransport(struct.pack("<I", len(data)) + data), 1.0)


@pytest.mark.parametrize(
    "data",
    [b"", b"\xff", b'{"x":NaN}', b'{"x":1e999}', b'{"x":"\\ud800"}', b"[" * 33 + b"0" + b"]" * 33],
)
def test_invalid_json_or_depth(data: bytes) -> None:
    with pytest.raises((ValueError, UnicodeError)):
        read_frame(MemoryTransport(struct.pack("<I", len(data)) + data), 1.0)


def test_depth_limit_accepts_32_containers() -> None:
    data = b"[" * 32 + b"0" + b"]" * 32
    assert read_frame(MemoryTransport(struct.pack("<I", len(data)) + data), 1.0)


def _read(data: bytes) -> object:
    return read_frame(MemoryTransport(struct.pack("<I", len(data)) + data), 1.0)


@pytest.mark.parametrize(
    ("data", "value"),
    [
        (b'{"x":"' + b"[{" * 40 + b'"}', {"x": "[{" * 40}),
        (b"[" + b"[]," * 200 + b"{}]", [*([[]] * 200), {}]),
        (rb'{"x":"\ud83d\ude00"}', {"x": "\U0001f600"}),
        (rb'{"x":"\\ud800"}', {"x": r"\ud800"}),
    ],
    ids=["brackets in a text", "wide but shallow", "surrogate pair", "escaped backslash"],
)
def test_replies_that_only_look_suspicious_are_read(data: bytes, value: object) -> None:
    assert _read(data) == value


@pytest.mark.parametrize(
    "data",
    [
        b'{"a":[{"b":1,"b":2}]}',
        b'{"a":' * 33 + b"1" + b"}" * 33,
        b"[" * 100_000 + b"]" * 100_000,
        b"[" + b"[]," * 50 + b"[" * 32 + b"]" * 32 + b"]",
        rb'{"\ude00":1}',
        b'{"x":-Infinity}',
        b'{"x":-1e999}',
        b'{"x":1} 2',
    ],
    ids=[
        "duplicate key inside",
        "nested objects",
        "far too deep",
        "one deep branch",
        "surrogate in a key",
        "infinity",
        "number out of range",
        "second value",
    ],
)
def test_malformed_replies_are_refused(data: bytes) -> None:
    with pytest.raises(ValueError):
        _read(data)


@pytest.mark.parametrize("value", [float("nan"), {"x": [float("inf")]}, "\ud800", {"\udc00": 1}])
def test_malformed_requests_are_not_sent(value: object) -> None:
    transport = MemoryTransport()
    with pytest.raises(ValueError):
        write_frame(transport, value, 1.0)
    assert transport.written == b""
