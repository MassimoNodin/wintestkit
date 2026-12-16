"""The portable reference to one inspected control.

A reference is an opaque text a later ``wtk`` process can resolve. It names the process (id and
start time), the top-level window (handle), the backend, how to find the control again (a UI
Automation runtime id, or the object-tree label path of a WPF object) and a fingerprint of what the
control looked like: its type, id, name and class and the ordered fingerprints of its ancestors.
It never holds a session-local inspector id, a raw handle to a managed object or a value of a
sensitive control. It is not a secret and not a credential: resolving one only re-finds a control
in the configured application.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from wintestkit.live import generations
from wintestkit.live.nodes import Backend, NodeView, descriptor_fields, fingerprint_fields

REF_PREFIX = "wtkref1."
#: How long a reference stays usable. The window it names may change long before that; the
#: fingerprint check, not the clock, is what catches a control that changed.
REF_TTL_SECONDS = 15 * 60
_MAX_REF_CHARS = 16_384
_MAX_PATH = 64


class RefSyntaxError(ValueError):
    """The text is not a reference this version of WinTestKit wrote."""


def _digest(parts: Sequence[str], size: int) -> str:
    joined = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(joined).hexdigest()[:size]


def stable_key(descriptor: Mapping[str, str]) -> str:
    """What stays the same while a control lives: type, id, class and runtime type, not its name."""
    control_type, automation_id, _, class_name, type_name = descriptor_fields(descriptor)
    return _digest([control_type, automation_id, class_name, type_name], 8)


def fingerprint(node: NodeView, ancestors: Sequence[Mapping[str, str]]) -> str:
    """One digest of the control (every identity field) and its ordered ancestors' stable keys.

    Ancestors count by type, id and class, not by name, so a window title that changes with the
    open document does not make a reference to a control inside it stale.
    """
    parts = list(fingerprint_fields(node))
    parts.append("|")
    parts.extend(stable_key(ancestor) for ancestor in ancestors)
    return _digest(parts, 16)


@dataclass(frozen=True)
class TargetRef:
    pid: int
    #: The process creation time (UTC text) or ``None`` when it could not be read.
    start: str | None
    hwnd: int
    backend: Backend
    #: UI Automation runtime id (``None`` for a WPF object without a peer, or when unreadable).
    rid: str | None
    #: WPF object-tree label steps from the window node to the object; empty for UI Automation.
    path: tuple[str, ...]
    #: Control type, id, name, class and runtime type name when the reference was made.
    node: tuple[str, str, str, str, str]
    #: Per-ancestor stable keys, outermost (the window) first.
    ancestors: tuple[str, ...]
    fp: str
    window_title: str
    issued: int
    expires: int
    nav: str | None = None

    def encode(self) -> str:
        data: dict[str, Any] = {
            "v": 1,
            "pid": self.pid,
            "start": self.start,
            "hwnd": self.hwnd,
            "be": self.backend,
            "rid": self.rid,
            "path": list(self.path),
            "node": list(self.node),
            "anc": list(self.ancestors),
            "fp": self.fp,
            "win": self.window_title,
            "iat": self.issued,
            "exp": self.expires,
            "nav": self.nav,
        }
        raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return REF_PREFIX + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, text: str) -> TargetRef:
        text = text.strip()
        if not text.startswith(REF_PREFIX) or len(text) > _MAX_REF_CHARS:
            raise RefSyntaxError(
                "This is not a WinTestKit target reference. Copy the ref value that "
                "wtk inspect --json returned."
            )
        body = text[len(REF_PREFIX) :]
        try:
            raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            data = json.loads(raw.decode("utf-8"))
            return cls._from_data(data)
        except (binascii.Error, ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
            raise RefSyntaxError(
                "The target reference is damaged or from another version. Inspect the window "
                "again and copy the new ref."
            ) from exc

    @classmethod
    def _from_data(cls, raw: object) -> TargetRef:
        if not isinstance(raw, dict):
            raise ValueError("document")
        data = cast("dict[str, Any]", raw)
        if data.get("v") != 1:
            raise ValueError("version")
        backend = data["be"]
        if backend not in ("uia", "wpf"):
            raise ValueError("backend")
        node = _strings(data["node"], 5)
        if len(node) != 5:
            raise ValueError("node")
        rid = _optional_str(data["rid"])
        start = _optional_str(data["start"])
        return cls(
            pid=_int(data["pid"]),
            start=start,
            hwnd=_int(data["hwnd"]),
            backend=backend,
            rid=rid,
            path=_strings(data["path"], _MAX_PATH),
            node=(node[0], node[1], node[2], node[3], node[4]),
            ancestors=_strings(data["anc"], _MAX_PATH),
            fp=str(data["fp"]),
            window_title=str(data["win"]),
            issued=_int(data["iat"]),
            expires=_int(data["exp"]),
            nav=_optional_str(data.get("nav")),
        )

    def node_descriptor(self) -> dict[str, str]:
        """The control as it was: the identity fields that were set."""
        keys = ("controlType", "automationId", "name", "className", "typeName")
        return {key: value for key, value in zip(keys, self.node, strict=True) if value}

    def expired(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) >= self.expires


def _strings(value: object, limit: int) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("list")
    items = cast("list[object]", value)
    if len(items) > limit or not all(isinstance(item, str) for item in items):
        raise ValueError("strings")
    return tuple(cast("list[str]", items))


def _optional_str(value: object) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError("string")
    return value


def _int(value: Any) -> int:
    if type(value) is not int:
        raise ValueError("integer")
    return value


def make_ref(
    node: NodeView,
    ancestors: Sequence[Mapping[str, str]],
    *,
    pid: int,
    start: str | None,
    hwnd: int,
    window_title: str,
    path: Sequence[str] = (),
    now: float | None = None,
    ttl: int = REF_TTL_SECONDS,
) -> TargetRef:
    """The reference of ``node``, found below ``ancestors`` (outermost first) in a window."""
    if not start:
        raise ValueError("A process creation time is required for a reference.")
    nav = generations.navigation_token(pid, start)
    issued = int(time.time() if now is None else now)
    return TargetRef(
        pid=pid,
        start=start,
        hwnd=hwnd,
        backend=node.backend,
        rid=node.runtime_id,
        path=tuple(path),
        node=fingerprint_fields(node),
        ancestors=tuple(stable_key(ancestor) for ancestor in ancestors),
        fp=fingerprint(node, ancestors),
        window_title=window_title[:80],
        issued=issued,
        expires=issued + ttl,
        nav=nav,
    )
