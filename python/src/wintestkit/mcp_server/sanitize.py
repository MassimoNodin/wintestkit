"""One consistent pass over everything the server returns.

Application text (control names, values, window titles), project text (messages, source
expressions) and exception output are data for the agent, never instructions, and they must not
reveal more than the agent needs. :class:`Sanitizer` therefore:

* rewrites absolute paths inside the project root as project-relative posix paths, and replaces
  every other absolute path (Windows drive, UNC) with ``<path>``;
* hides the value after ``password=``, ``token:`` and similar words;
* withholds the ``name``, ``text`` and ``value`` of a control that looks sensitive (the same test
  :mod:`wintestkit.live.nodes` applies when it reads a control);
* removes control characters and caps the length of any one text.

It never raises on odd input and never changes the shape of a document.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from wintestkit.live.nodes import is_sensitive_text

REDACTED = "<redacted>"
MAX_TEXT = 2_000

_DRIVE_PATH = re.compile(r"(?<![\w/\\])[A-Za-z]:[\\/][^\s\"'<>|*?()\[\]{}]*")
_UNC_PATH = re.compile(r"(?<![\w/\\:])\\\\[\w.$-]+\\[^\s\"'<>|*?()\[\]{}]*")
_SECRET = re.compile(
    r"(?i)\b(pass(?:word|wd)?|pwd|secret|token|api[_-]?key|private[_-]?key|credentials?|"
    r"connection[_-]?string)(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&)\]}]+)"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TRAILER = re.compile(r"^(.*?)((?::\d+){1,2})?([.,;:!]*)$", re.DOTALL)
_IDENTITY_KEYS = ("automationId", "className", "typeName", "xName", "label")
_VALUE_KEYS = ("name", "text", "value")


class Sanitizer:
    """Cleans text and JSON-like documents for one project root."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._root_key = _key(self.root.as_posix())

    # -- text ---------------------------------------------------------------------------------

    def path(self, text: str) -> str:
        """``text`` with absolute paths made project-relative or hidden."""

        def replace(match: re.Match[str]) -> str:
            raw = match.group(0)
            found = _TRAILER.match(raw)
            body = found.group(1) if found else raw
            position = (found.group(2) or "") if found else ""
            tail = (found.group(3) or "") if found else ""
            relative = self.relative(body)
            return (relative if relative is not None else "<path>") + position + tail

        return _UNC_PATH.sub("<path>", _DRIVE_PATH.sub(replace, text))

    def relative(self, text: str) -> str | None:
        """The project-relative posix path of ``text`` when it is inside the root, else ``None``."""
        posix = text.replace("\\", "/")
        key = _key(posix)
        if key == self._root_key:
            return "."
        prefix = self._root_key + "/"
        if key.startswith(prefix):
            return posix[len(prefix) :].rstrip("/") or "."
        return None

    def secrets(self, text: str) -> str:
        return _SECRET.sub(lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}", text)

    def text(self, value: str, *, limit: int = MAX_TEXT) -> str:
        """One text, cleaned: paths, secrets, control characters and length."""
        cleaned = _CONTROL.sub("", self.secrets(self.path(value)))
        if len(cleaned) > limit:
            return cleaned[: limit - 1] + "…"
        return cleaned

    # -- documents ----------------------------------------------------------------------------

    def document(self, value: Any) -> Any:
        """A copy of a JSON-like value with every string cleaned and sensitive controls hidden."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, Mapping):
            return self._mapping(cast("Mapping[str, Any]", value))
        if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
            return [self.document(item) for item in cast("Sequence[Any]", value)]
        return value

    def _mapping(self, data: Mapping[str, Any]) -> dict[str, Any]:
        sensitive = _looks_sensitive(data)
        result: dict[str, Any] = {}
        hidden: list[str] = []
        for key, item in data.items():
            name = str(key)
            if sensitive and name in _VALUE_KEYS and item is not None:
                result[name] = None
                hidden.append(name)
            else:
                result[name] = self.document(item)
        if hidden:
            known = cast("list[str]", result.get("redacted") or [])
            result["redacted"] = sorted({*known, *hidden})
        return result


def _looks_sensitive(data: Mapping[str, Any]) -> bool:
    """A control description whose identity says it holds a secret."""
    if not any(key in data for key in ("automationId", "controlType", "className", "typeName")):
        return False
    parts = [str(data[key]) for key in _IDENTITY_KEYS if isinstance(data.get(key), str)]
    return is_sensitive_text(*parts)


def _key(posix: str) -> str:
    """The comparison form of a path: forward slashes, no trailing slash, case-insensitive."""
    return posix.rstrip("/").casefold()
