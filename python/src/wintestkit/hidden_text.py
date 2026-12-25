"""Texts that a test typed with ``secret=True``, kept out of everything a run writes.

A step leaves such a text out of its own record. The application may still show it (a token in an
ordinary text box), so the UI tree of a failure, the message of a check or the output of the test
can hold it too. Everything that is written goes through :func:`scrub` or :func:`scrub_data`.

The texts stay known until the process ends: a login typed in a session fixture may still be on
the screen when the last test fails.
"""

from __future__ import annotations

import html
import json
import re
import threading
from collections.abc import Callable
from typing import Any, cast

REDACTED = "***"
#: A shorter text is replaced only where it stands alone: "7" isn't part of "17".
_ALONE = 4
#: Long values are shown cut off. This many characters at their start give them away already.
_START = 16

_lock = threading.Lock()
_texts: set[str] = set()
_pattern: re.Pattern[str] | None = None
_starts: dict[str, str] = {}

#: Keys of events and results whose values identify something and hold nothing that was typed.
_KEPT_KEYS = frozenset(
    {
        "action",
        "artifactsDir",
        "backend",
        "color",
        "event",
        "file",
        "id",
        "junitPath",
        "kind",
        "objectsSnapshot",
        "outcome",
        "path",
        "reportPath",
        "root",
        "screenshot",
        "screenshots",
        "status",
        "stream",
        "treeDiff",
        "treeDump",
        "type",
        "uiTree",
    }
)


def hide(text: str) -> None:
    """Keep ``text`` out of what is written from now on."""
    global _pattern, _starts
    __tracebackhide__ = True
    parts = {text, text.strip(), *(line.strip() for line in text.splitlines())}
    with _lock:
        new = {part for part in parts if part} - _texts
        if not new:
            return
        _texts.update(new)
        written = {form for part in _texts for form in _written_forms(part)}
        longest_first = sorted(written, key=len, reverse=True)
        _pattern = re.compile("|".join(_whole(form) for form in longest_first))
        _starts = {form[:_START]: form for form in longest_first if len(form) > _START}


def hide_keys(keys: str) -> None:
    """The same for a key string (``"1 2 3 4 Enter"``): the characters end up side by side."""
    __tracebackhide__ = True
    hide(keys)
    hide("".join(key for key in keys.split() if len(key) == 1))


def hide_key_segments(text: str) -> None:
    """The same for a migrated key string (``"hunter2[Enter]"``)."""
    __tracebackhide__ = True
    from wintestkit.keystrings import parse_keys

    hide(text)
    for segment in parse_keys(text):
        if segment.kind == "text":
            hide(segment.text)


def forget() -> None:
    """Forget every text (for the unit tests)."""
    global _pattern, _starts
    __tracebackhide__ = True
    with _lock:
        _texts.clear()
        _pattern, _starts = None, {}


def _written_forms(text: str) -> set[str]:
    """How the text reads in a file: as it is, or escaped by JSON, ``repr`` or HTML."""
    __tracebackhide__ = True
    escaped = {
        json.dumps(text, ensure_ascii=False)[1:-1],
        json.dumps(text)[1:-1],
        repr(text)[1:-1],
        html.escape(text),
        html.escape(text, quote=False),
    }
    return {text, *escaped}


def _whole(form: str) -> str:
    __tracebackhide__ = True
    quoted = re.escape(form)
    return quoted if len(form) >= _ALONE else rf"(?<!\w){quoted}(?!\w)"


def scrub(text: str) -> str:
    """``text`` with every hidden text replaced by ``***``."""
    __tracebackhide__ = True
    pattern = _pattern
    if pattern is None or not text:
        return text
    text = pattern.sub(REDACTED, text)
    for start, form in _starts.items():
        position = text.find(start)
        while position >= 0:
            same = len(start)
            while same < len(form) and text[position + same : position + same + 1] == form[same]:
                same += 1
            text = text[:position] + REDACTED + text[position + same :]
            position = text.find(start, position + len(REDACTED))
    return text


def scrub_data[T](value: T) -> T:
    """Data for a file or an event with every hidden text in it replaced."""
    __tracebackhide__ = True
    return value if _pattern is None else cast("T", _scrubbed(value))


def _scrubbed(value: Any) -> Any:
    __tracebackhide__ = True
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        entries = cast("dict[Any, Any]", value)
        return {
            key: item if key in _KEPT_KEYS and not isinstance(item, dict) else _scrubbed(item)
            for key, item in entries.items()
        }
    if isinstance(value, list | tuple):
        items = [_scrubbed(item) for item in cast("list[Any]", value)]
        return tuple(items) if isinstance(value, tuple) else items
    if isinstance(value, int | float) and not isinstance(value, bool):
        # A number that was typed: it may be read back as one.
        return REDACTED if len(str(value)) >= _ALONE and str(value) in _texts else value
    return value


def scrub_report(report: Any) -> None:
    """Replace the hidden texts in a pytest report: the failure, its source lines, the output."""
    __tracebackhide__ = True
    if _pattern is None:
        return
    report.sections = [(name, scrub(content)) for name, content in report.sections]
    failure: Any = report.longrepr
    if isinstance(failure, str | tuple):
        report.longrepr = _scrubbed(cast("Any", failure))
    elif failure is not None:
        _scrub_object(failure, set())


def _scrub_object(value: Any, seen: set[int]) -> None:
    """The strings of pytest's description of a failure, in place, so that it keeps its look."""
    __tracebackhide__ = True
    if id(value) in seen:
        return
    seen.add(id(value))
    attributes: dict[str, Any] = getattr(value, "__dict__", {})
    for name, item in list(attributes.items()):
        if name != "path":
            attributes[name] = _scrub_part(item, lambda each: _scrub_object(each, seen))


def _scrub_part(item: Any, visit: Callable[[Any], None]) -> Any:
    __tracebackhide__ = True
    if isinstance(item, str):
        return scrub(item)
    if isinstance(item, list | tuple):
        parts = [_scrub_part(part, visit) for part in cast("list[Any]", item)]
        return tuple(parts) if isinstance(item, tuple) else parts
    if hasattr(item, "__dict__") and type(item).__module__.startswith(("_pytest.", "wintestkit.")):
        visit(item)
    return item
