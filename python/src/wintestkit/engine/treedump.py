"""Dump a UI Automation subtree as text or JSON (for `wtk inspect` and failure artifacts)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from typing import Any

from wintestkit.engine.diagnose import quote
from wintestkit.engine.properties import inspection_values
from wintestkit.uia.element import ElementInfo, UIAElement


@dataclass
class TreeStats:
    """What a bounded walk did: filled in by :func:`dump`, :func:`dump_json` and the walker.

    ``visited`` counts the nodes the walk read. ``max_depth_reached`` is the deepest level it
    read. ``exhausted`` is ``True`` only when the node budget stopped it while nodes it had not
    read were still known to exist (a tree of exactly ``max_nodes`` nodes is not truncated).
    """

    visited: int = 0
    max_depth_reached: int = 0
    exhausted: bool = False


def _more_after(
    stack: list[tuple[int, Iterator[UIAElement]]], unexpanded: UIAElement | None
) -> bool:
    """Whether unread nodes remain: a pending sibling at any level or children of ``unexpanded``."""
    if any(next(siblings, None) is not None for _, siblings in stack):
        return True
    return unexpanded is not None and next(unexpanded.iter_children(), None) is not None


def _walk_elements(
    root: UIAElement,
    max_depth: int = 50,
    max_nodes: int = 5000,
    stats: TreeStats | None = None,
) -> Iterator[tuple[int, UIAElement]]:
    """Yield ``(depth, element)`` for ``root`` and its descendants in document order.

    Nodes at ``max_depth`` are yielded but not expanded; at most ``max_nodes`` are yielded and
    the walk stops reading as soon as that many are, so a wide or deep tree costs no more than
    the budget. ``stats`` (when given) is updated as the walk goes.
    """
    stack: list[tuple[int, Iterator[UIAElement]]] = [(0, iter((root,)))]
    yielded = 0
    #: The last node read when it would have been expanded but for the node budget.
    unexpanded: UIAElement | None = None
    while stack:
        if yielded >= max_nodes:
            if stats is not None:
                stats.exhausted = _more_after(stack, unexpanded)
            return
        depth, siblings = stack[-1]
        element = next(siblings, None)
        if element is None:
            stack.pop()
            continue
        yield depth, element
        yielded += 1
        if stats is not None:
            stats.visited = yielded
            stats.max_depth_reached = max(stats.max_depth_reached, depth)
        if depth >= max_depth:
            continue
        if yielded < max_nodes:
            stack.append((depth + 1, element.iter_children()))
        else:
            unexpanded = element
    if stats is not None:
        stats.exhausted = False


def walk(
    root: UIAElement, max_depth: int = 50, max_nodes: int = 5000
) -> Iterator[tuple[int, ElementInfo]]:
    """Yield bounded subtree descriptions in document order."""
    for depth, element in _walk_elements(root, max_depth, max_nodes):
        yield depth, element.info()


def format_node(info: ElementInfo) -> str:
    """One-line description: ``Button "Sign in" [class=Button] (412,233 80x24) id=X disabled``."""
    text = info.control_type
    if info.name:
        text += f" {quote(info.name)}"
    if info.class_name:
        text += f" [class={info.class_name}]"
    if info.rect is not None:
        r = info.rect
        text += f" ({r.left},{r.top} {r.width}x{r.height})"
    if info.automation_id:
        text += f" id={info.automation_id}"
    if not info.is_enabled:
        text += " disabled"
    if info.is_offscreen:
        text += " offscreen"
    return text


def dump(
    root: UIAElement,
    max_depth: int = 12,
    max_nodes: int = 3000,
    property_aliases: Mapping[str, str] | None = None,
    max_bytes: int | None = None,
    stats: TreeStats | None = None,
) -> str:
    """Indented text dump of a subtree (two spaces per level).

    At most ``max_nodes`` nodes are read; when more exist the last line says so.
    """
    lines: list[str] = []
    stats = stats if stats is not None else TreeStats()
    remaining = max_bytes

    def append_line(text: str) -> bool:
        nonlocal remaining
        if remaining is None:
            lines.append(text)
            return True
        separator = 1 if lines else 0
        available = max(0, remaining - separator)
        encoded = text[:available].encode("utf-8")
        clipped = encoded[:available].decode("utf-8", "ignore")
        if remaining >= separator:
            lines.append(clipped)
            remaining -= separator + len(clipped.encode("utf-8"))
        return len(encoded) <= available and remaining > 0 and len(text) <= available

    for depth, element in _walk_elements(root, max_depth, max_nodes, stats):
        info = element.info()
        if remaining is not None:
            info = replace(
                info,
                name=info.name[:remaining],
                class_name=info.class_name[:remaining],
                automation_id=info.automation_id[:remaining],
                control_type=info.control_type[:remaining],
            )
        if not append_line("  " * depth + format_node(info)):
            return "\n".join(lines)
        if property_aliases is not None:
            for key, value in inspection_values(element, property_aliases).items():
                if value != "" and not append_line("  " * (depth + 1) + f"{key}: {value}"):
                    return "\n".join(lines)
    if stats.exhausted:
        append_line(f"… (truncated at {max_nodes} nodes)")
    return "\n".join(lines)


def dump_json(
    root: UIAElement,
    max_depth: int = 12,
    max_nodes: int = 3000,
    property_aliases: Mapping[str, str] | None = None,
    stats: TreeStats | None = None,
) -> dict[str, Any]:
    """Nested ``{"info": ElementInfo, "children": [...]}`` dump of a subtree.

    At most ``max_nodes`` nodes are read: children are enumerated lazily, so the walk stops at
    the budget instead of listing every child of a wide node first. ``stats`` is filled in.
    """
    stats = stats if stats is not None else TreeStats()
    stats.visited = 0
    budget = max(max_nodes, 1)

    def build(element: UIAElement, depth: int) -> dict[str, Any]:
        stats.visited += 1
        stats.max_depth_reached = max(stats.max_depth_reached, depth)
        node: dict[str, Any] = {"info": element.info().to_dict(), "children": []}
        if property_aliases is not None:
            node["properties"] = inspection_values(element, property_aliases)
        if depth < max_depth:
            for child in element.iter_children():
                if stats.visited >= budget:
                    stats.exhausted = True
                    break
                node["children"].append(build(child, depth + 1))
        return node

    return build(root, 0)
