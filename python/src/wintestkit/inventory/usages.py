"""Where a page member is used, and what changing it would affect (``wtk usages``).

The target is ``FILE::Page.member[.member...]``: an element, a window, the root of a mounted
component (``FixturePage.right.root``) or an intent method. It is resolved to its declaration,
then the static inventory answers three questions without importing the project:

* which mounts does a change reach? A member declared in a shared component reaches every page path
  that mounts the component; a root a mount overrides reaches only that mount;
* which methods, flows, fixtures and tests use it directly (with the expression and source span)?
* which use it transitively, through the intents and functions that call those methods
  (each with its call chain)?

The answer says what it could not see. Parse failures, unresolved project imports, ``getattr`` on
a page object with a computed name and an unreadable page all leave ``complete`` false, so "no
uses" is never claimed on partial evidence.
"""

from __future__ import annotations

import difflib
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from wintestkit.envelope import Diagnostic, Truncation
from wintestkit.inventory.model import (
    Binding,
    Certainty,
    Definition,
    Intent,
    Inventory,
    Reference,
    SourceRef,
    Unknown,
)
from wintestkit.targets import InvalidTargetError, UnknownTargetError, parse_target

__all__ = [
    "DEFAULT_LIMIT",
    "DEFAULT_MAX_DEPTH",
    "ResolvedTarget",
    "UsageReport",
    "find_usages",
    "resolve_target",
]

DEFAULT_LIMIT = 500
DEFAULT_MAX_DEPTH = 8
_MAX_MOUNTS = 200

NodeKind = Literal["intent", "flow", "test", "fixture", "function", "module"]

# Inventory diagnostics that mean some code was not read, so a use may be missing.
_INCOMPLETE_CODES = frozenset(
    {
        "parse-error",
        "unresolved-base",
        "inconsistent-bases",
        "conditional-member",
        "unsupported-member",
        "path-budget",
    }
)


@dataclass(frozen=True)
class ResolvedTarget:
    """What ``FILE::Page.member`` names: one binding (or intent binding) and its declaration."""

    text: str
    canonical: str
    page_id: str
    path: str
    kind: Literal["element", "elements", "window", "intent"]
    definition: Definition | None
    intent: Intent | None
    binding: Binding | None
    scope: Literal["shared", "mount-override"]
    override: SourceRef | None

    @property
    def declaration_id(self) -> str:
        if self.definition is not None:
            return self.definition.id
        assert self.intent is not None
        return self.intent.id


@dataclass(frozen=True)
class _Step:
    """One link of a chain: ``from_id`` contains ``expression``, which reaches the next node."""

    from_id: str
    expression: str
    source: SourceRef
    certainty: Certainty
    basis: Literal["resolved", "name"]
    note: str | None = None

    def to_dict(self, kind: NodeKind) -> dict[str, Any]:
        data: dict[str, Any] = {
            "fromId": self.from_id,
            "fromKind": kind,
            "expression": self.expression,
            "source": self.source.to_dict(),
            "certainty": self.certainty,
        }
        if self.note is not None:
            data["note"] = self.note
        return data


@dataclass(frozen=True)
class _Use:
    kind: Literal["direct", "transitive"]
    chain: tuple[_Step, ...]
    path: str
    receiver: str

    @property
    def endpoint(self) -> str:
        return self.chain[-1].from_id

    @property
    def certainty(self) -> Certainty:
        return "definite" if all(s.certainty == "definite" for s in self.chain) else "uncertain"

    @property
    def basis(self) -> Literal["resolved", "name"]:
        return "name" if any(s.basis == "name" for s in self.chain) else "resolved"


@dataclass
class UsageReport:
    """The outcome of :func:`find_usages`; :meth:`results` and the extras are JSON data."""

    target: ResolvedTarget
    inventory: Inventory
    mounts: list[dict[str, Any]]
    mount_total: int
    uses: list[_Use]
    unknowns: list[Unknown]
    diagnostics: list[Diagnostic]
    complete: bool
    truncated: Truncation | None
    cycles: int
    kinds: dict[str, NodeKind] = field(default_factory=lambda: {})

    def results(self) -> list[dict[str, Any]]:
        inventory = self.inventory
        items: list[dict[str, Any]] = []
        for use in self.uses:
            first = use.chain[0]
            endpoint = use.endpoint
            kind = self.kinds[endpoint]
            item: dict[str, Any] = {
                "kind": use.kind,
                "certainty": use.certainty,
                "basis": use.basis,
                "from": {"id": first.from_id, "kind": self.kinds[first.from_id]},
                "source": first.source.to_dict(),
                "expression": first.expression,
                "path": use.path,
                "receiver": use.receiver or None,
                "mount": use.path.rpartition(".")[0] or None,
                "endpoint": {"id": endpoint, "kind": kind, "name": _name_of(endpoint)},
                "chain": [step.to_dict(self.kinds[step.from_id]) for step in use.chain],
            }
            location = _node_source(inventory, endpoint)
            if location is not None:
                item["endpoint"]["source"] = location.to_dict()
            items.append(item)
        return items

    def extras(self) -> dict[str, Any]:
        target = self.target
        direct = sum(1 for use in self.uses if use.kind == "direct")
        data: dict[str, Any] = {
            "target": {
                "input": target.text,
                "canonical": target.canonical,
                "kind": target.kind,
                "pageId": target.page_id,
                "path": target.path,
                "evidence": (
                    "unresolved"
                    if (target.binding is not None and target.binding.dynamic)
                    or (target.definition is not None and target.definition.dynamic)
                    else "candidate"
                ),
            },
            "declaration": (
                target.definition.to_dict()
                if target.definition is not None
                else target.intent.to_dict()
                if target.intent is not None
                else None
            ),
            "scope": target.scope,
            "override": target.override.to_dict() if target.override is not None else None,
            "impactedMounts": self.mounts,
            "impactedMountCount": self.mount_total,
            "unknowns": [unknown.to_dict() for unknown in self.unknowns],
            "counts": {
                "direct": direct,
                "transitive": len(self.uses) - direct,
                "definite": sum(1 for use in self.uses if use.certainty == "definite"),
                "uncertain": sum(1 for use in self.uses if use.certainty == "uncertain"),
                "cyclesCut": self.cycles,
            },
        }
        return data


# -- target resolution ----------------------------------------------------------------------------


def resolve_target(inventory: Inventory, text: str) -> ResolvedTarget:
    """Resolve ``FILE::Page.member[.member...]`` to its declaration.

    Raises a :class:`~wintestkit.targets.TargetError` that says what to write instead when the
    file, the page or the member does not exist, or when the name is a mounted component or a
    whole page rather than one member.
    """
    parsed = parse_target(text, inventory.root, require_qualname=True)
    try:
        rel = parsed.file.relative_to(inventory.root).as_posix()
    except ValueError:
        raise InvalidTargetError(
            f"{text!r} is outside the project. Use a file below {inventory.root.as_posix()}."
        ) from None
    parts = parsed.qualname.split(".")
    page_id: str | None = None
    split = 0
    for length in range(len(parts) - 1, 0, -1):  # the longest prefix that names a page
        candidate = f"{rel}::{'.'.join(parts[:length])}"
        if candidate in inventory.pages:
            page_id, split = candidate, length
            break
    if page_id is None:
        pages = sorted(page for page in inventory.pages if page.startswith(f"{rel}::"))
        if len(parts) == 1 and f"{rel}::{parts[0]}" in inventory.pages:
            raise InvalidTargetError(
                f"{text!r} names a whole page. Name one member, for example "
                f"{rel}::{parts[0]}.<member>."
            )
        hint = (
            f" Pages in {rel}: {', '.join(p.partition('::')[2] for p in pages[:8])}."
            if pages
            else f" {rel} has no pages."
        )
        raise UnknownTargetError(f"No page named {'.'.join(parts[:-1])} in {rel}.{hint}")
    path = ".".join(parts[split:])
    canonical = f"{page_id}.{path}"
    binding = next((b for b in inventory.bindings_for(page_id) if b.path == path), None)
    if binding is not None:
        definition = inventory.definitions[binding.definition_id]
        override = _override_of(binding)
        return ResolvedTarget(
            text=text,
            canonical=canonical,
            page_id=page_id,
            path=path,
            kind=binding.kind,
            definition=definition,
            intent=None,
            binding=binding,
            scope="mount-override" if binding.origin == "override" else "shared",
            override=override,
        )
    intent_binding = next(
        (b for b in inventory.intent_bindings_for(page_id) if b.path == path), None
    )
    if intent_binding is not None:
        return ResolvedTarget(
            text=text,
            canonical=canonical,
            page_id=page_id,
            path=path,
            kind="intent",
            definition=None,
            intent=inventory.intents[intent_binding.intent_id],
            binding=None,
            scope="shared",
            override=None,
        )
    known = sorted(
        {
            *(b.path for b in inventory.bindings_for(page_id)),
            *(b.path for b in inventory.intent_bindings_for(page_id)),
        }
    )
    inside = [item for item in known if item.startswith(path + ".")]
    if inside:
        raise InvalidTargetError(
            f"{path} is a mounted component, not one member. Name a member of it, "
            f"for example {page_id}.{inside[0]}."
        )
    close = difflib.get_close_matches(path, known, n=5, cutoff=0.5)
    hint = f" Did you mean {', '.join(close)}?" if close else ""
    raise UnknownTargetError(
        f"{page_id.partition('::')[2]} has no member {path}.{hint} "
        f"The page offers {len(known)} members."
    )


def _override_of(binding: Binding) -> SourceRef | None:
    if binding.origin != "override":
        return None
    for scope in reversed(binding.scopes):
        if scope.override is not None:
            return scope.override
    if binding.window is not None:
        return binding.window.override
    return None


# -- the search -----------------------------------------------------------------------------------


def _name_of(node_id: str) -> str:
    return node_id.partition("::")[2] or node_id


def _node_kind(
    inventory: Inventory, node_id: str, flows: set[str], tests: dict[str, str]
) -> NodeKind:
    if node_id in inventory.intents:
        return "intent"
    if node_id in flows:
        return "flow"
    if node_id in tests:
        return "test" if tests[node_id] == "test" else "fixture"
    if node_id.endswith("::<module>"):
        return "module"
    return "function"


def _node_source(inventory: Inventory, node_id: str) -> SourceRef | None:
    intent = inventory.intents.get(node_id)
    if intent is not None:
        return intent.source
    for flow in inventory.flows:
        if flow.id == node_id:
            return flow.source
    for item in inventory.tests:
        if item.id == node_id:
            return item.source
    return None


def _step(reference: Reference, note: str | None = None, *, force_uncertain: bool = False) -> _Step:
    return _Step(
        from_id=reference.from_id,
        expression=reference.expression,
        source=reference.source,
        certainty="uncertain" if force_uncertain else reference.certainty,
        basis=reference.basis,
        note=note,
    )


def _reaches_override(inventory: Inventory, reference: Reference, binding: Binding) -> bool:
    """Whether a use reaches the mount whose root this binding replaces."""
    if reference.receiver_id:
        for candidate in inventory.bindings_for(reference.receiver_id):
            if (
                candidate.path == reference.path
                and candidate.definition_id == binding.definition_id
                and candidate.origin == "override"
                and _override_of(candidate) == _override_of(binding)
            ):
                return True
    return False


def _mounts(inventory: Inventory, target: ResolvedTarget) -> tuple[list[dict[str, Any]], int]:
    """Every page path that reaches the declaration, with where its locator comes from."""
    bindings = inventory.bindings_of(target.declaration_id)
    if target.definition is None:
        intents = inventory.intent_bindings_of(target.declaration_id)
        rows = [
            {
                "target": item.target,
                "pageId": item.page_id,
                "path": item.path,
                "mount": item.path.rpartition(".")[0] or None,
                "origin": item.origin,
            }
            for item in intents
        ]
        return rows[:_MAX_MOUNTS], len(rows)
    rows: list[dict[str, Any]] = []
    for item in bindings:
        if target.scope == "mount-override" and _override_of(item) != target.override:
            continue
        overridden = item.origin == "override"
        override = _override_of(item)
        rows.append(
            {
                "target": item.target,
                "pageId": item.page_id,
                "path": item.path,
                "mount": item.path.rpartition(".")[0] or None,
                "origin": item.origin,
                "locatorFrom": "mount-override" if overridden else "declaration",
                # An edit to the declared locator changes this path only when it is not replaced.
                "changesWithDeclaration": not overridden,
                "override": override.to_dict() if overridden and override is not None else None,
                "window": item.window.to_dict() if item.window is not None else None,
                "scopes": [scope.to_dict() for scope in item.scopes],
                "locator": dict(item.locator),
                "evidence": "unresolved" if item.dynamic else "candidate",
            }
        )
    return rows[:_MAX_MOUNTS], len(rows)


def _direct_references(inventory: Inventory, target: ResolvedTarget) -> list[Reference]:
    found = list(inventory.references_to(target.declaration_id))
    if target.scope != "mount-override" or target.binding is None:
        return found
    binding = target.binding
    kept: list[Reference] = []
    for reference in found:
        if reference.basis == "name":
            if reference.path == binding.path:  # the spelling matches this mount's path
                kept.append(reference)
        elif reference.path == binding.path and _reaches_override(inventory, reference, binding):
            kept.append(reference)
        elif (
            reference.receiver_id
            and reference.path == "root"
            and _is_component_use(inventory, reference, binding)
        ):
            kept.append(reference)  # the component's own code reads its root: every mount
    return kept


def _is_component_use(inventory: Inventory, reference: Reference, binding: Binding) -> bool:
    page = inventory.pages.get(reference.receiver_id)
    return page is not None and page.id in binding.via


def _relevant_unknowns(
    inventory: Inventory, target: ResolvedTarget, mounts: list[dict[str, Any]]
) -> list[Unknown]:
    pages = {target.page_id, *(str(row["pageId"]) for row in mounts)}
    reachable: set[str] = set(pages)
    for page_id in pages:
        for binding in inventory.bindings_for(page_id):
            reachable.update(binding.via)
    found: list[Unknown] = []
    for unknown in inventory.unknowns:
        if (
            unknown.kind == "dynamic-access"
            and unknown.receiver_id
            and unknown.receiver_id not in reachable
        ):
            continue
        found.append(unknown)
    return found


def find_usages(
    inventory: Inventory,
    target: ResolvedTarget,
    *,
    limit: int = DEFAULT_LIMIT,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> UsageReport:
    """Direct and transitive uses of ``target`` with the mounts it reaches and what is unknown."""
    mounts, mount_total = _mounts(inventory, target)
    flows = {flow.id for flow in inventory.flows}
    tests = {item.id: item.kind for item in inventory.tests}
    direct = _direct_references(inventory, target)
    uses: list[_Use] = []
    truncated: Truncation | None = None
    cycles = 0
    queue: deque[tuple[str, tuple[_Step, ...], str]] = deque()
    for reference in direct:
        if len(uses) >= limit:
            truncated = Truncation("limit", limit)
            break
        step = _step(reference)
        uses.append(_Use("direct", (step,), reference.path, reference.receiver_id))
        queue.append((reference.from_id, (step,), reference.path))
    exhausted = False
    while queue:
        node, chain, path = queue.popleft()
        if len(chain) > max_depth:
            exhausted = True
            continue
        callers: list[tuple[Reference, str | None]] = [
            (ref, None) for ref in inventory.references_to(node)
        ]
        intent = inventory.intents.get(node)
        base = intent.overrides if intent is not None else None
        hops = 0
        while base is not None and hops < max_depth:  # callers of the method this one replaces
            callers.extend(
                (ref, f"calls {_name_of(base)}, which {_name_of(node)} replaces in a subclass")
                for ref in inventory.references_to(base)
            )
            base_intent = inventory.intents.get(base)
            base = base_intent.overrides if base_intent is not None else None
            hops += 1
        on_chain = {step.from_id for step in chain}
        for reference, note in callers:
            if reference.from_id in on_chain:  # a call cycle: the chain already includes it
                cycles += 1
                continue
            step = _step(reference, note, force_uncertain=note is not None)
            use = _Use("transitive", (*chain, step), path, reference.receiver_id)
            if len(uses) >= limit:
                truncated = Truncation("limit", limit)
                queue.clear()
                break
            uses.append(use)
            queue.append((reference.from_id, use.chain, path))
    if mount_total > len(mounts) and truncated is None:
        truncated = Truncation("mount-limit", _MAX_MOUNTS, mount_total)
    if exhausted and truncated is None:
        truncated = Truncation("max-depth", max_depth)
    uses.sort(
        key=lambda use: (
            use.kind != "direct",
            len(use.chain),
            use.chain[-1].source.file,
            use.chain[-1].source.range.start.line,
            use.chain[-1].source.range.start.character,
            use.chain[0].source.file,
            use.chain[0].source.range.start.line,
            use.chain[0].source.range.start.character,
            use.chain[0].from_id,
        )
    )
    kinds: dict[str, NodeKind] = {}
    for use in uses:
        for step in use.chain:
            kinds[step.from_id] = _node_kind(inventory, step.from_id, flows, tests)
    unknowns = _relevant_unknowns(inventory, target, mounts)
    diagnostics: list[Diagnostic] = []
    for item in inventory.diagnostics:
        if item.code in _INCOMPLETE_CODES:
            diagnostics.append(item)
    dynamic_mounts = (
        any(row.get("evidence") == "unresolved" for row in mounts)
        or bool(target.binding and target.binding.dynamic)
        or bool(target.definition and target.definition.dynamic)
    )
    complete = inventory.complete and not unknowns and truncated is None and not dynamic_mounts
    if not complete:
        reasons: list[str] = []
        if not inventory.complete:
            reasons.append("part of the project could not be read")
        if unknowns:
            reasons.append(f"{len(unknowns)} place(s) could not be followed")
        if dynamic_mounts:
            reasons.append("a locator or scope is dynamic")
        if truncated is not None:
            reasons.append(f"the search stopped at its {truncated.reason} limit")
        diagnostics.append(
            Diagnostic(
                "incomplete-search",
                "Uses may be missing: " + "; ".join(reasons) + ". "
                "Do not treat the absence of a use as proof that the member is unused.",
                "warning",
            )
        )
    return UsageReport(
        target=target,
        inventory=inventory,
        mounts=mounts,
        mount_total=mount_total,
        uses=uses,
        unknowns=unknowns,
        diagnostics=diagnostics,
        complete=complete,
        truncated=truncated,
        cycles=cycles,
        kinds=kinds,
    )
