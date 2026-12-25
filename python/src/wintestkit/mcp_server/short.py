"""The short form of an answer: what an agent needs to choose its next step, and no more.

A window of a real application has hundreds of controls, and the full document spends about
1,000 characters on each. The short form is the default: controls and page elements become one
line each, keys that repeat what another key says are left out, and the answer stops at
:data:`MAX_CHARACTERS` with a sentence on how to narrow the question. ``detail: "full"`` returns
the document that the matching command prints with ``--json``.

It works on the finished, sanitized document, so nothing that was withheld can return.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, cast

#: The most characters the results of one answer may take. Clients cut or refuse longer ones.
MAX_CHARACTERS = 20_000
_MAX_NAME = 120
_MAX_TARGETS = 10
_IN_ANCESTORS = 2

#: The tools whose answers have a short form.
SHORTENED = (
    "coverage",
    "describe_page",
    "find_controls",
    "find_duplicates",
    "find_existing_definitions",
    "find_usages",
    "inspect_window",
    "list_flows",
    "search_definitions",
    "suggest_locator",
)

_CONTROL_LINES = (
    'Each line is one control: type, "name", #automationId, state and reference (ctl-…). '
    "Give the reference to get_control_properties for every property."
)
_NARROW_CONTROLS = (
    "Use find_controls with automationId, name, controlType or search, choose a window, or lower "
    "maxDepth to see the others."
)
_NARROW: dict[str, str] = {
    "inspect_window": _NARROW_CONTROLS,
    "find_controls": "Add a filter to see the others.",
    "coverage": "Choose a page, a window or a control to see the others.",
    "describe_page": "Use search_definitions with page and text to see the others.",
    "search_definitions": "Add page, component, type or kinds to see the others.",
}

#: Keys an agent can't use, or that repeat another key.
_DROPPED = frozenset({"ancestors", "coordinates", "nameRange", "rect", "runtimeId", "why"})
#: Flags that say something only when they are true.
_USUALLY_FALSE = frozenset(
    {
        "bindingsTruncated",
        "callersTruncated",
        "dynamic",
        "inherited",
        "isAsync",
        "offscreen",
        "overridden",
        "peerless",
    }
)
#: Flags that say something only when they are false.
_USUALLY_TRUE = frozenset({"definitionsComplete", "enabled", "visible"})
#: Top-level keys that repeat the question.
_ECHOED = frozenset({"query", "revision", "scope", "traversal"})


def shorten(name: str, doc: dict[str, Any]) -> dict[str, Any]:
    """The short form of the answer ``doc`` of the tool ``name``."""
    if name not in SHORTENED or doc.get("status") == "error":
        return doc
    if name in ("inspect_window", "find_controls"):
        return _controls(name, doc)
    if name == "coverage":
        return _coverage(doc)
    if name == "describe_page":
        return _page(doc)
    if name == "search_definitions":
        return _fitted(name, _envelope(doc, [_hit(item) for item in _dicts(doc["results"])]))
    return _fitted(name, _envelope(doc, [_compact(item) for item in _items(doc["results"])]))


# -- controls ------------------------------------------------------------------------------------


def _controls(name: str, doc: Mapping[str, Any]) -> dict[str, Any]:
    nodes = _dicts(doc["results"])
    filtered = any(value for value in _dict(doc.get("query")).values())
    found = [control_line(node) + _inside(node) for node in nodes]
    lines = found if filtered else _indented(nodes)
    answer = _envelope(doc, lines)
    answer["windows"] = [_window(item) for item in _dicts(doc.get("windows"))]
    answer["format"] = _CONTROL_LINES + ("" if filtered else " Indentation is nesting.")
    return _fitted(name, answer)


def _coverage(doc: Mapping[str, Any]) -> dict[str, Any]:
    nodes = _dicts(doc["results"])
    lines = [
        f"{line}  {_category(node)}" for line, node in zip(_indented(nodes), nodes, strict=True)
    ]
    answer = _envelope(doc, lines)
    answer["windows"] = [_window(item) for item in _dicts(doc.get("windows"))]
    answer["scope"] = _compact(doc.get("scope"))
    completeness = _dict(doc.get("completeness"))
    kept = {key: completeness.get(key) for key in ("pendingDefinitions", "pageErrors", "notes")}
    answer["completeness"] = {key: value for key, value in kept.items() if value}
    if not answer["completeness"]:
        del answer["completeness"]
    left = {key: value for key, value in _dict(doc.get("notInspected")).items() if value}
    if doc.get("leftOut"):
        left["windowAndTemplateParts"] = doc["leftOut"]
    if left:
        answer["notInspected"] = left
    else:
        answer.pop("notInspected", None)
    answer["format"] = _CONTROL_LINES + " Its coverage follows the reference."
    return _fitted("coverage", answer)


def control_line(node: Mapping[str, Any]) -> str:
    """``Button "Save" #btnSave ctl-48d6-264``."""
    kind = node.get("typeName") or node.get("controlType") or "Control"
    parts = [str(kind)]
    named = node.get("name") or node.get("text")
    if named:
        parts.append(f'"{_one_line(named)}"')
    if node.get("automationId"):
        parts.append(f"#{_one_line(node['automationId'])}")
    elif node.get("xName"):
        parts.append(f"x:Name={node['xName']}")
    elif not named and node.get("className") and node.get("className") != kind:
        parts.append(f"class={_one_line(node['className'])}")
    state = [
        text
        for text, applies in (
            ("disabled", node.get("enabled") is False),
            ("not visible", node.get("visible") is False),
            ("not in UI Automation", node.get("peerless") is True),
            ("text hidden", bool(node.get("redacted"))),
        )
        if applies
    ]
    if state:
        parts.append(f"({', '.join(state)})")
    parts.append(str(node.get("sessionRef") or "(no reference)"))
    return " ".join(parts)


def _indented(nodes: Sequence[Mapping[str, Any]]) -> list[str]:
    depths = [int(node.get("depth") or 0) for node in nodes]
    top = min(depths, default=0)
    return [
        "  " * (depth - top) + control_line(node) for depth, node in zip(depths, nodes, strict=True)
    ]


def _inside(node: Mapping[str, Any]) -> str:
    """Where a found control sits: the nearest ancestors that can be told apart."""
    known = [
        item
        for item in _dicts(node.get("ancestors"))[1:]
        if item.get("name") or item.get("automationId")
    ][-_IN_ANCESTORS:]
    names = [
        f"{item.get('typeName') or item.get('controlType') or 'Control'} "
        + (f'"{_one_line(item["name"])}"' if item.get("name") else f"#{item['automationId']}")
        for item in known
    ]
    return f"  in {' > '.join(names)}" if names else ""


def _window(item: Mapping[str, Any]) -> dict[str, Any]:
    keys = ("title", "backend", "status", "reason")
    return {key: item[key] for key in keys if item.get(key)}


def _category(node: Mapping[str, Any]) -> str:
    category = str(node.get("category"))
    ids = [str(entry.get("id")) for entry in _dicts(node.get("definitions"))]
    if ids:
        return f"{category}: {', '.join(ids)}"
    related = [
        f"{entry.get('id')} ({entry['reason']})" if entry.get("reason") else str(entry.get("id"))
        for entry in _dicts(node.get("related"))
        if entry.get("id")
    ]
    return f"{category}, see {', '.join(related)}" if related else category


# -- pages and definitions -----------------------------------------------------------------------


def _page(doc: Mapping[str, Any]) -> dict[str, Any]:
    results: list[Any] = []
    for page in _dicts(doc["results"]):
        window = _dict(page.get("window"))
        short: dict[str, Any] = {
            "kind": page.get("kind"),
            "id": page.get("id"),
            "summary": page.get("summary"),
            "source": _place(page.get("source")),
            "bases": page.get("bases"),
            "window": window.get("text"),
            "counts": page.get("counts"),
            "mountedBy": [str(item.get("target")) for item in _dicts(page.get("mountedBy"))],
            "mounts": [_mount_line(item) for item in _dicts(page.get("mounts"))],
            "flows": [_flow_line(item) for item in _dicts(page.get("flows"))],
            "intents": [_intent_line(item) for item in _dicts(page.get("intents"))],
            "selectors": [_selector_line(item) for item in _dicts(page.get("selectors"))],
        }
        results.append({key: value for key, value in short.items() if value not in (None, "", [])})
    answer = _envelope(doc, results)
    left = MAX_CHARACTERS
    cut: list[str] = []
    for page in results:
        for key in ("mountedBy", "mounts", "flows", "intents", "selectors"):
            lines = cast("list[str]", page.get(key) or [])
            kept, left = _fit(lines, left)
            if len(kept) < len(lines):
                cut.append(f"{len(kept)} of {len(lines)} {key}")
                page[key] = kept
    if cut:
        _mark_cut(answer, f"Only {', '.join(cut)} are shown. {_NARROW['describe_page']}", None)
    return answer


def _selector_line(item: Mapping[str, Any]) -> str:
    definition = _dict(item.get("definition"))
    return _joined(
        item.get("path"),
        item.get("locatorText"),
        _place(definition.get("source")),
        _used(item.get("callerCount")),
    )


def _intent_line(item: Mapping[str, Any]) -> str:
    prefix, dot, name = str(item.get("path") or "").rpartition(".")
    return _joined(
        f"{prefix}{dot}{item.get('signature') or name}",
        _one_line(item.get("summary") or ""),
        _place(item.get("source")),
        _used(item.get("callerCount")),
    )


def _mount_line(item: Mapping[str, Any]) -> str:
    root = _dict(item.get("effectiveRoot")).get("text")
    return _joined(
        item.get("path"),
        item.get("componentId"),
        f"in {root}" if root else None,
        f"{item.get('selectorCount')} selectors",
    )


def _flow_line(item: Mapping[str, Any]) -> str:
    runnable = None if item.get("runnable") else "can't be run by itself"
    return _joined(item.get("id"), item.get("signature"), _place(item.get("source")), runnable)


def _hit(item: Mapping[str, Any]) -> dict[str, Any]:
    definition = _dict(item.get("definition"))
    bindings = _dicts(item.get("bindings"))
    short: dict[str, Any] = {
        "kind": item.get("kind"),
        "id": item.get("id"),
        "match": item.get("match"),
        "locator": definition.get("locatorText"),
        "signature": definition.get("signature"),
        "summary": definition.get("summary"),
        "source": _place(definition.get("source")),
        "targets": [
            str(binding["target"]) for binding in bindings[:_MAX_TARGETS] if binding.get("target")
        ],
        "targetCount": item.get("bindingCount") if len(bindings) > _MAX_TARGETS else None,
        "callerCount": item.get("callerCount"),
    }
    return {key: value for key, value in short.items() if value not in (None, "", [])}


# -- every other document ------------------------------------------------------------------------


def _compact(value: Any) -> Any:
    """``value`` without empty values, defaults and keys that repeat another key."""
    if isinstance(value, Mapping):
        return _compact_dict(cast("Mapping[str, Any]", value))
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_compact(item) for item in cast("Sequence[Any]", value)]
    return value


def _compact_dict(data: Mapping[str, Any]) -> Any:
    place = _place(data)
    if place is not None and set(data) <= {"file", "range", "nameRange"}:
        return place
    result: dict[str, Any] = {}
    for key, item in data.items():
        if (
            key in _DROPPED
            or (item is False and key in _USUALLY_FALSE)
            or (item is True and key in _USUALLY_TRUE)
            or (key == "ref" and data.get("sessionRef"))
            or (key == "locator" and isinstance(item, Mapping) and _says_locator(data))
            or (key == "chain" and isinstance(item, Sequence) and len(cast(Any, item)) < 2)
        ):
            continue
        if key == "range" and place is not None:
            result["line"] = int(place.rpartition(":")[2])
            continue
        short = _compact(item)
        if short is None or short == "" or short == [] or short == {}:
            continue
        result[key] = short
    return result


def _says_locator(data: Mapping[str, Any]) -> bool:
    return bool(data.get("locatorText") or data.get("text"))


def _place(source: Any) -> str | None:
    """``pages/orders.py:12`` for a file with a range, whose lines count from 0."""
    data = _dict(source)
    start = _dict(_dict(data.get("range")).get("start"))
    if not isinstance(data.get("file"), str) or not isinstance(start.get("line"), int):
        return None
    return f"{data['file']}:{start['line'] + 1}"


# -- length --------------------------------------------------------------------------------------


def _envelope(doc: Mapping[str, Any], results: list[Any]) -> dict[str, Any]:
    """The document around the results: always its standard keys, others only with a value."""
    answer: dict[str, Any] = {}
    for key, value in doc.items():
        if key == "results":
            answer[key] = results
        elif key in ("version", "command", "status", "complete", "diagnostics", "passed"):
            answer[key] = _compact(value)
        elif key not in _ECHOED and key not in _DROPPED:
            short = _compact(value)
            if short is not None and short != "" and short != [] and short != {}:
                answer[key] = short
    answer["detail"] = "short"
    return answer


def _fitted(name: str, answer: dict[str, Any]) -> dict[str, Any]:
    """``answer`` with as many results as fit in :data:`MAX_CHARACTERS`."""
    results = cast("list[Any]", answer["results"])
    kept, _ = _fit(results, MAX_CHARACTERS, at_least=1)
    if len(kept) < len(results):
        answer["results"] = kept
        how = _NARROW.get(name, "Narrow the question to see the others.")
        text = f"Only the first {len(kept)} of {len(results)} results are shown. {how}"
        _mark_cut(answer, text, len(results))
    return answer


def _fit(items: list[Any], left: int, *, at_least: int = 0) -> tuple[list[Any], int]:
    for position, item in enumerate(items):
        left -= len(json.dumps(item, ensure_ascii=False)) + 2
        if left < 0 and position >= at_least:
            return items[:position], 0
    return items, max(0, left)


def _mark_cut(answer: dict[str, Any], message: str, total: int | None) -> None:
    truncated: dict[str, Any] = {"reason": "max-characters", "limit": MAX_CHARACTERS}
    if total is not None:
        truncated["total"] = total
    answer.setdefault("truncated", truncated)
    answer["complete"] = False
    if answer.get("status") == "ok":
        answer["status"] = "partial"
    answer["diagnostics"] = [
        *answer.get("diagnostics", []),
        {"code": "answer-cut", "severity": "warning", "message": message},
    ]


# -- small helpers -------------------------------------------------------------------------------


def _dict(value: Any) -> Mapping[str, Any]:
    return cast("Mapping[str, Any]", value) if isinstance(value, Mapping) else {}


def _items(value: Any) -> list[Any]:
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return list(cast("Sequence[Any]", value))
    return []


def _dicts(value: Any) -> list[Mapping[str, Any]]:
    return [_dict(item) for item in _items(value)]


def _one_line(value: Any) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= _MAX_NAME else text[: _MAX_NAME - 1] + "…"


def _used(count: Any) -> str | None:
    if not count:
        return None
    return "used once" if count == 1 else f"used {count} times"


def _joined(*parts: Any) -> str:
    return "  ".join(str(part) for part in parts if part)
