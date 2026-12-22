"""Bounded framing and strict JSON for the inspector pipe."""

from __future__ import annotations

import json
import math
import re
import struct
from typing import Any, Protocol, cast

MAX_FRAME_BYTES = 1_048_576
MAX_JSON_DEPTH = 32


class ByteTransport(Protocol):
    def read_exact(self, size: int, deadline: float) -> bytes: ...
    def write(self, data: bytes, deadline: float) -> None: ...
    def close(self) -> None: ...


# A surrogate can only reach a parsed string through an escape such as "\\ud83d": UTF-8 has none.
_SURROGATE_ESCAPE = re.compile(r"\\u[dD][89a-fA-F]")


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        seen: set[str] = set()
        for key, _ in pairs:
            if key in seen:
                raise ValueError(f"Duplicate JSON key: {key}")
            seen.add(key)
    return result


def _float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Non-finite JSON number")
    return value


def _constant(name: str) -> Any:
    raise ValueError(name)


_DECODER = json.JSONDecoder(object_pairs_hook=_object, parse_float=_float, parse_constant=_constant)


def _check_depth(value: Any) -> None:
    """Refuse more than ``MAX_JSON_DEPTH`` nested objects and arrays, one level at a time."""
    level: list[Any] = [value] if isinstance(value, (dict, list)) else []
    depth = 0
    while level:
        depth += 1
        if depth > MAX_JSON_DEPTH:
            raise ValueError("JSON depth exceeds 32")
        level = [
            child
            for node in level
            for child in (
                cast(dict[str, Any], node).values()
                if isinstance(node, dict)
                else cast(list[Any], node)
            )
            if isinstance(child, (dict, list))
        ]


def _encoded(value: object) -> bytes:
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except ValueError:
        raise ValueError("Non-finite JSON number") from None
    try:
        return text.encode()
    except UnicodeEncodeError:
        raise ValueError("Invalid Unicode string") from None


def _decoded(text: str) -> Any:
    try:
        value = _DECODER.decode(text)
    except RecursionError:
        raise ValueError("JSON depth exceeds 32") from None
    # Nesting takes an opening bracket per level, so a small reply cannot be too deep.
    if text.count("[") + text.count("{") > MAX_JSON_DEPTH:
        _check_depth(value)
    if _SURROGATE_ESCAPE.search(text):
        _encoded(value)
    return value


def read_frame(transport: ByteTransport, deadline: float) -> Any:
    header = transport.read_exact(4, deadline)
    if len(header) != 4:
        raise EOFError("EOF in frame header")
    size = struct.unpack("<I", header)[0]
    if not 0 < size <= MAX_FRAME_BYTES:
        raise ValueError("Invalid frame size")
    payload = transport.read_exact(size, deadline)
    if len(payload) != size:
        raise EOFError("EOF in frame payload")
    return _decoded(payload.decode("utf-8"))


def write_frame(transport: ByteTransport, value: object, deadline: float) -> None:
    _check_depth(value)
    payload = _encoded(value)
    if len(payload) > MAX_FRAME_BYTES:
        raise ValueError("Frame exceeds maximum size")
    transport.write(struct.pack("<I", len(payload)) + payload, deadline)


class MemoryTransport:
    """In-memory transport for tests, with a separate write buffer."""

    def __init__(self, data: bytes = b"") -> None:
        self.data = data
        self.written = b""
        self.closed = False

    def read_exact(self, size: int, deadline: float) -> bytes:
        result, self.data = self.data[:size], self.data[size:]
        return result

    def write(self, data: bytes, deadline: float) -> None:
        self.written += data

    def close(self) -> None:
        self.closed = True
