"""Reverse lookup: which definitions of the project point at a live control, and which nearly do.

One service answers the question for ``wtk locate``, ``wtk suggest`` and the MCP tools, on the
same catalogue the editor's ``inspect.definitions`` reads:

* :func:`lookup_target` / :func:`lookup_node`: which definitions point at a control;
* :func:`suggest_for_target`: the same lookup first, then (only when nothing should be reused or
  repaired) a verified new locator;
* :func:`validate_binding` / :func:`validate_locator`: whether one existing binding, or one
  constrained candidate locator, is exactly this control.

Given a live control the lookup returns, for the state the application is in now:

* **exact** matches: definitions whose strict, single-match resolution returns exactly this control,
  with every binding (accessible path, effective locator, window, scope and where a mount overrides
  the root or the window);
* **candidates**: definitions whose own properties fit the control but that did not resolve to it,
  each with the reason (it resolved to other controls, it is ambiguous, its root or window did not
  resolve, it did not resolve at all, the time budget ended first) and a bounded diagnostic. Static
  evidence from the offline inventory is added for definitions the runtime catalogue cannot bind
  (a page that does not import, a locator that could only be read statically);
* **search** facts: how many bindings fit, how many are pending or unresolved, whether every page
  loaded, and whether the answer is complete;
* on request, **ownership** (:mod:`wintestkit.live.ownership`): what to reuse or repair, else
  which component or page class should declare the control.

The answer is true of the inspected state only (process, window, backend, catalogue revision and
UI epoch are reported with it). A complete search without a verified match says exactly that:
*no verified match in this state*. It never says that the project has no selector for the control.
A cached answer is marked as cached and carries the epoch and revision it was made in.
"""

from __future__ import annotations

import copy
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, cast

from wintestkit import runtime
from wintestkit.coverage import (
    DEFAULT_EVALUATE_SECONDS,
    CandidateMatch,
    Coverage,
    Evaluation,
)
from wintestkit.engine import suggest as suggest_engine
from wintestkit.envelope import Diagnostic, Truncation
from wintestkit.errors import UIAError, WtkError
from wintestkit.live.inspection import InspectedNode
from wintestkit.live.refs import RefSyntaxError, TargetRef
from wintestkit.live.targets import Resolution, TargetSpec, resolve_target

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.backends.element import WpfElement
    from wintestkit.engine.locator import Locator, WindowLocator
    from wintestkit.inventory import Binding, Inventory
    from wintestkit.live.ownership import Ownership
    from wintestkit.uia.element import ElementInfo

log = logging.getLogger("wintestkit.lookup")

Status = Literal["exact", "candidate", "ambiguous", "unresolved", "unavailable", "stale", "partial"]

#: Candidate groups listed; the rest are only counted (``truncated`` says so).
DEFAULT_MAX_CANDIDATES = 50
#: Paths listed for one inventory-only candidate.
MAX_STATIC_PATHS = 20

#: Reasons that point at a definition that is probably meant for this control but is broken.
REPAIR_REASONS = frozenset(
    {
        "root-unresolved",
        "window-unresolved",
        "unresolved",
        "type-mismatch",
        "ambiguous",
        "not-loaded",
    }
)
#: Reasons that make the search incomplete (something could not be resolved or loaded).
INCOMPLETE_REASONS = frozenset({"pending", "not-loaded", "dynamic", "unavailable", "error"})
#: Properties that tie a broken definition to one control (a shared control type or class does not).
_IDENTIFYING = frozenset({"automationId", "name"})
#: Ancestors of a WPF object offered to the suggestion as scopes.
_MAX_ANCESTORS = 50

_RANK = {
    "ambiguous": 0,
    "root-unresolved": 1,
    "window-unresolved": 2,
    "type-mismatch": 3,
    "unresolved": 4,
    "not-loaded": 5,
    "dynamic": 6,
    "error": 7,
    "unavailable": 8,
    "pending": 9,
    "resolved-elsewhere": 10,
}

ABSENCE_NOTE = (
    "This describes the inspected state only (this process, window and screen now). It does not "
    "show that the project has no definition for the control: it may be reached from another "
    "window or screen, or by another page."
)


# -- paths in the output -------------------------------------------------------------------------


@lru_cache(maxsize=65536)
def project_path(file: str, root: Path) -> str:
    """``file`` relative to the project root (posix); a file outside it keeps only its name.

    Kept: a report over many controls names the same files again for each of them.
    """
    path = Path(file)
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return f"<outside project>/{PurePosixPath(file.replace(chr(92), '/')).name}"


def _relativize(entry: Mapping[str, Any], root: Path) -> dict[str, Any]:
    """A copy of one ``inspect.definitions`` entry with project-relative files and targets."""
    data = copy.deepcopy(dict(entry))

    def fix(holder: dict[str, Any]) -> None:
        file = holder.get("file")
        if isinstance(file, str):
            holder["file"] = project_path(file, root)
        for key in ("override", "windowOverride"):
            inner: Any = holder.get(key)
            if isinstance(inner, dict):
                fix(cast("dict[str, Any]", inner))

    fix(data)
    bindings: list[dict[str, Any]] = data.get("bindings", [])
    for binding in bindings:
        fix(binding)
        page_id = str(binding.get("pageId", ""))
        path = str(binding.get("path", ""))
        if "::" in page_id:
            binding["target"] = f"{page_id.split('::', 1)[0]}::{path}"
    return data


# -- the result ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class LookupCandidate:
    """A definition that fits the control's properties but is not a verified match.

    ``source`` is ``catalogue`` (the runtime catalogue resolved it and it did not give this
    control) or ``inventory`` (only the offline inventory knows it). ``definition`` has the shape
    of an ``inspect.definitions`` entry with project-relative files.
    """

    reason: str
    source: str
    definition: dict[str, Any]
    fit: tuple[str, ...] = ()
    diagnostic: dict[str, Any] | None = None
    resolved_count: int | None = None
    contains_node: bool | None = None

    @property
    def repair(self) -> bool:
        """A broken or ambiguous definition that may be the one meant for this control."""
        if self.reason == "ambiguous" and self.contains_node is not None:
            return self.contains_node
        return self.reason in REPAIR_REASONS and bool(_IDENTIFYING & set(self.fit))

    @property
    def binding_count(self) -> int:
        return int(self.definition.get("pageCount", 0))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "reason": self.reason,
            "source": self.source,
            "definition": self.definition,
            "fit": list(self.fit),
            "repair": self.repair,
        }
        if self.diagnostic is not None:
            data["diagnostic"] = self.diagnostic
        if self.resolved_count is not None:
            data["resolvedCount"] = self.resolved_count
        if self.contains_node is not None:
            data["containsNode"] = self.contains_node
        return data


@dataclass(frozen=True)
class LookupState:
    """The state of the application an answer is true of."""

    backend: str
    process_id: int | None
    process_start: str | None
    window_title: str | None
    window_handle: int | None
    revision: str
    generation: int
    epoch: str
    resolutions: int
    fresh: bool
    cached: bool
    cache_age: float | None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "backend": self.backend,
            "process": {"id": self.process_id, "start": self.process_start},
            "window": {"title": self.window_title, "handle": self.window_handle},
            "catalogue": {
                "revision": self.revision,
                "generation": self.generation,
                "uiEpoch": self.epoch,
                "resolutions": self.resolutions,
            },
            "fresh": self.fresh,
            "cached": self.cached,
        }
        if self.cache_age is not None:
            data["cacheAgeSeconds"] = round(self.cache_age, 3)
        return data


@dataclass(frozen=True)
class Search:
    """What the search looked at, and whether it looked at everything."""

    complete: bool
    #: ``verified-match`` | ``no-verified-match`` | ``incomplete`` | ``not-searched``
    outcome: str
    considered: int = 0
    bindings: int = 0
    pending: int = 0
    unresolved: int = 0
    resolved_elsewhere: int = 0
    page_errors: tuple[dict[str, str], ...] = ()
    static_checked: bool = False
    static_only: int = 0
    note: str = ABSENCE_NOTE

    def to_dict(self) -> dict[str, Any]:
        return {
            "complete": self.complete,
            "outcome": self.outcome,
            "scope": "inspected-state",
            "considered": self.considered,
            "bindings": self.bindings,
            "pending": self.pending,
            "unresolved": self.unresolved,
            "resolvedElsewhere": self.resolved_elsewhere,
            "pageErrors": [dict(error) for error in self.page_errors],
            "staticChecked": self.static_checked,
            "staticOnly": self.static_only,
            "note": self.note,
        }


@dataclass(frozen=True)
class LookupResult:
    """The answer for one target: its status, exact matches, candidates and the state it is of."""

    status: Status
    #: ``target`` when the control itself could not be resolved, else ``definitions``.
    basis: str
    message: str
    target: dict[str, Any]
    resolution: Resolution | None = None
    node: InspectedNode | None = None
    exact: tuple[dict[str, Any], ...] = ()
    candidates: tuple[LookupCandidate, ...] = ()
    search: Search = field(default_factory=lambda: Search(False, "not-searched"))
    state: LookupState | None = None
    recovery: str | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    truncated: Truncation | None = None
    ownership: Ownership | None = None

    @property
    def complete(self) -> bool:
        return self.search.complete and self.truncated is None

    @property
    def repairs(self) -> tuple[LookupCandidate, ...]:
        """Candidates that should be repaired before a new definition is added."""
        return tuple(candidate for candidate in self.candidates if candidate.repair)

    @property
    def targets(self) -> tuple[str, ...]:
        """The ``wtk`` targets (``file::Page.path``) of every exact binding, in order."""
        found: list[str] = []
        for entry in self.exact:
            for binding in entry.get("bindings", ()):
                target = binding.get("target")
                if isinstance(target, str) and target not in found:
                    found.append(target)
        return tuple(found)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "basis": self.basis,
            "message": self.message,
            "target": self.target,
        }
        if self.resolution is not None:
            resolution = self.resolution.to_dict()
            resolution.pop("node", None)  # the control is listed once, under ``node``
            matches = resolution.pop("candidates", None)
            data["resolution"] = resolution
            if matches:
                data["matches"] = matches  # an ambiguous target: the controls to choose from
        if self.node is not None:
            data["node"] = self.node.to_dict()
        data["exact"] = [dict(entry) for entry in self.exact]
        data["candidates"] = [candidate.to_dict() for candidate in self.candidates]
        data["search"] = self.search.to_dict()
        if self.state is not None:
            data["state"] = self.state.to_dict()
        if self.ownership is not None:
            data["ownership"] = self.ownership.to_dict()
        if self.recovery is not None:
            data["recovery"] = self.recovery
        if self.truncated is not None:
            data["truncated"] = self.truncated.to_dict()
        if self.diagnostics:
            data["diagnostics"] = [diagnostic.to_dict() for diagnostic in self.diagnostics]
        return data


# -- the service ---------------------------------------------------------------------------------

_STALE = frozenset({"stale", "recycled", "expired", "wrong-window"})


def lookup_target(
    app: App,
    spec: TargetSpec,
    coverage: Coverage,
    *,
    inventory: Inventory | None = None,
    fresh: bool = True,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    ownership: bool = False,
) -> LookupResult:
    """Resolve ``spec`` against the live application now and look the control up.

    The control is always found afresh (a reference is re-validated, a query is run again).
    Definitions are resolved afresh too unless ``fresh`` is false, which lets a long-running caller
    reuse ``coverage``'s cache; such an answer is marked ``cached`` in its state. ``ownership``
    also says what to reuse or repair, else which class should declare the control.
    """
    with runtime.config_scope(coverage.cfg):
        resolution = resolve_target(app, spec)
        lookup = lookup_resolution(
            app,
            spec,
            resolution,
            coverage,
            inventory=inventory,
            fresh=fresh,
            max_seconds=max_seconds,
            max_candidates=max_candidates,
        )
        if not ownership:
            return lookup
        from wintestkit.live.ownership import recommend

        owner = recommend(app, lookup, coverage, inventory=inventory, max_seconds=max_seconds)
        return replace(lookup, ownership=owner)


def lookup_resolution(
    app: App,
    spec: TargetSpec,
    resolution: Resolution,
    coverage: Coverage,
    *,
    inventory: Inventory | None = None,
    fresh: bool = True,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
) -> LookupResult:
    """Look up the control a target resolved to; any other resolution is reported as it is."""
    target = spec.to_dict()
    if resolution.node is None or not resolution.ok:
        status: Status = (
            "stale"
            if resolution.status in _STALE
            else "unavailable"
            if resolution.status == "unavailable"
            else "partial"
            if resolution.status == "partial"
            else "ambiguous"
            if resolution.status == "ambiguous"
            else "unresolved"
        )
        return LookupResult(
            status=status,
            basis="target",
            message=resolution.message,
            target=target,
            resolution=resolution,
            recovery=resolution.recovery,
            diagnostics=_inspection_diagnostics(resolution),
        )
    return lookup_node(
        app,
        resolution.node,
        coverage,
        inventory=inventory,
        fresh=fresh,
        max_seconds=max_seconds,
        max_candidates=max_candidates,
        target=target,
        resolution=resolution,
    )


def lookup_node(
    app: App | None,
    node: InspectedNode,
    coverage: Coverage,
    *,
    inventory: Inventory | None = None,
    fresh: bool = True,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    max_candidates: int = DEFAULT_MAX_CANDIDATES,
    target: dict[str, Any] | None = None,
    resolution: Resolution | None = None,
) -> LookupResult:
    """Which definitions point at ``node`` now? (The caller holds the configuration scope.)"""
    spec_target = target if target is not None else {"backend": node.view.backend}
    element = node.element
    if element is None:
        return LookupResult(
            status="unavailable",
            basis="target",
            message="The control is no longer held by this process. Inspect it again.",
            target=spec_target,
            resolution=resolution,
            node=node,
        )
    try:
        info = _info_of(node)
        node_id = _node_id(node)
    except (WtkError, UIAError) as exc:
        return LookupResult(
            status="stale",
            basis="target",
            message="The control could not be read any more. Inspect the window again.",
            target=spec_target,
            resolution=resolution,
            node=node,
            diagnostics=(Diagnostic("unreadable", _first_line(str(exc)), "warning"),),
        )
    evaluation = coverage.evaluate(
        app, node_id, info, node=element, fresh=fresh, max_seconds=max_seconds
    )
    root = coverage.cfg.root.resolve()
    state = _state(node, evaluation, fresh=fresh)
    diagnostics: list[Diagnostic] = []
    if not evaluation.app_running:
        return LookupResult(
            status="unavailable",
            basis="target",
            message="The application is not running, so nothing can be resolved. Start it and "
            "inspect it again.",
            target=spec_target,
            resolution=resolution,
            node=node,
            state=state,
        )
    exact = tuple(_relativize(entry, root) for entry in evaluation.exact)
    candidates = [
        _candidate(item, root)
        for item in evaluation.candidates
        # A definition with no property to compare that resolved to other controls says nothing
        # about this one.
        if item.fit or item.reason != "resolved-elsewhere"
    ]
    static_checked = False
    static_only = 0
    if inventory is not None:
        if inventory.revision and evaluation.revision and inventory.revision != evaluation.revision:
            diagnostics.append(
                Diagnostic(
                    "inventory-stale",
                    "The project's files changed between the static inventory and the runtime "
                    "catalogue, so static-only evidence was left out. Run the command again.",
                )
            )
        else:
            static_checked = True
            extra = _static_candidates(inventory, coverage, info, root)
            static_only = sum(candidate.binding_count for candidate in extra)
            candidates.extend(extra)
            if not inventory.complete:
                diagnostics.append(
                    Diagnostic(
                        "inventory-incomplete",
                        "Some project files could not be read statically, so static-only "
                        "evidence may be missing.",
                        "info",
                    )
                )
    candidates.sort(key=_candidate_key)
    truncated: Truncation | None = None
    if len(candidates) > max_candidates:
        truncated = Truncation("limit", max_candidates, len(candidates))
        candidates = candidates[:max_candidates]
    for error in evaluation.errors:
        diagnostics.append(
            Diagnostic(
                "page-not-loaded",
                f"A page file could not be imported: {_first_line(error.get('message', ''))}",
                "warning",
                file=project_path(error["file"], root) if error.get("file") else None,
            )
        )
    if evaluation.pending:
        diagnostics.append(
            Diagnostic(
                "pending",
                f"{evaluation.pending} definitions were not resolved before the time budget "
                "ended. Run the command again, or raise --max-seconds.",
            )
        )
    search = _search(evaluation, candidates, exact, static_checked, static_only)
    status, message = _verdict(exact, candidates, search)
    return LookupResult(
        status=status,
        basis="definitions",
        message=message,
        target=spec_target,
        resolution=resolution,
        node=node,
        exact=exact,
        candidates=tuple(candidates),
        search=search,
        state=state,
        diagnostics=tuple(diagnostics),
        truncated=truncated,
    )


# -- helpers -------------------------------------------------------------------------------------


def _first_line(text: str) -> str:
    line = text.strip().split("\n", 1)[0].strip()
    return line if len(line) <= 200 else line[:199] + "…"


def _info_of(node: InspectedNode) -> ElementInfo:
    """The control's properties for matching (never shown): the live ones, so a withheld name of
    a sensitive control still lets a definition that names it be found."""
    return node.element.info()  # type: ignore[no-any-return]


def _node_id(node: InspectedNode) -> str:
    """The id definitions are resolved to: the UI Automation runtime id, else the object id."""
    if node.view.runtime_id:
        return node.view.runtime_id
    return str(node.element.runtime_id)


def _state(node: InspectedNode, evaluation: Evaluation, *, fresh: bool) -> LookupState:
    start: str | None = None
    try:
        start = TargetRef.decode(node.ref).start if node.ref is not None else None
    except RefSyntaxError:
        start = None
    return LookupState(
        backend=node.view.backend,
        process_id=node.view.process_id or None,
        process_start=start,
        window_title=node.window.title,
        window_handle=node.window.handle or None,
        revision=evaluation.revision,
        generation=evaluation.generation,
        epoch=evaluation.epoch,
        resolutions=evaluation.resolutions,
        fresh=fresh,
        cached=evaluation.cached,
        cache_age=evaluation.cache_age,
    )


def _candidate(item: CandidateMatch, root: Path) -> LookupCandidate:
    return LookupCandidate(
        reason=item.reason,
        source="catalogue",
        definition=_relativize(item.match, root),
        fit=item.fit,
        diagnostic=item.failure.to_dict() if item.failure is not None else None,
        resolved_count=item.resolved_count,
        contains_node=item.contains_node,
    )


def _candidate_key(candidate: LookupCandidate) -> tuple[Any, ...]:
    definition = candidate.definition
    return (
        _RANK.get(candidate.reason, 99),
        str(definition.get("file", "")),
        int(definition.get("line", 0)),
        str(definition.get("id", "")),
        candidate.source,
    )


def _search(
    evaluation: Evaluation,
    candidates: Sequence[LookupCandidate],
    exact: Sequence[Mapping[str, Any]],
    static_checked: bool,
    static_only: int,
) -> Search:
    unresolved = sum(
        candidate.binding_count
        for candidate in candidates
        if candidate.source == "catalogue"
        and candidate.reason not in ("resolved-elsewhere", "pending")
    )
    elsewhere = sum(
        candidate.binding_count
        for candidate in candidates
        if candidate.reason == "resolved-elsewhere"
    )
    incomplete = not evaluation.complete or any(
        candidate.reason in INCOMPLETE_REASONS for candidate in candidates
    )
    outcome = "verified-match" if exact else "incomplete" if incomplete else "no-verified-match"
    note = ABSENCE_NOTE
    if incomplete:
        note = (
            "The search is incomplete (see pending, pageErrors and the candidates marked "
            "pending, not-loaded, dynamic or error), so a missing match proves nothing. "
            + ABSENCE_NOTE
        )
    return Search(
        complete=not incomplete,
        outcome=outcome,
        considered=evaluation.considered,
        bindings=evaluation.total,
        pending=evaluation.pending,
        unresolved=unresolved,
        resolved_elsewhere=elsewhere,
        page_errors=tuple(evaluation.errors),
        static_checked=static_checked,
        static_only=static_only,
        note=note,
    )


def _verdict(
    exact: Sequence[Mapping[str, Any]], candidates: Sequence[LookupCandidate], search: Search
) -> tuple[Status, str]:
    if exact:
        count = sum(int(entry.get("pageCount", 0)) for entry in exact)
        noun = "definition resolves" if len(exact) == 1 else "definitions resolve"
        return "exact", f"{len(exact)} {noun} to this control ({count} paths)."
    if any(c.reason == "ambiguous" and c.contains_node for c in candidates):
        return (
            "ambiguous",
            "A definition matches this control and others, so it is not a verified match. "
            "Make its locator more specific.",
        )
    if any(c.repair for c in candidates):
        return (
            "candidate",
            "No definition resolves to this control, but some that fit it are broken or "
            "unresolved here. Repair one of them before adding a new definition.",
        )
    if not search.complete:
        return (
            "partial",
            "No verified match was found, but the search is incomplete, so one may exist.",
        )
    return (
        "unresolved",
        "No definition resolves to this control in the inspected state (every page was scanned). "
        "This does not show that the project has none.",
    )


# -- static (inventory) evidence -------------------------------------------------------------------


def _regex_fits(want: Mapping[str, Any], actual: str) -> bool:
    flags = 0
    letters = str(want.get("flags", ""))
    for letter, bit in (("i", re.I), ("m", re.M), ("s", re.S), ("x", re.X)):
        if letter in letters:
            flags |= bit
    try:
        return re.search(str(want["regex"]), actual, flags) is not None
    except (re.error, KeyError):
        return True  # cannot tell: do not rule it out


def _literal_fit(locator: Mapping[str, Any], info: ElementInfo) -> tuple[str, ...] | None:
    """The properties a declared literal locator constrains that the control satisfies, or ``None``
    when one of them rules the control out. A property that is not a plain text or regular
    expression is not held against the control."""
    window = info.control_type == "Window"
    inner: Any = locator.get("window")
    source = cast("Mapping[str, Any]", inner if window and isinstance(inner, dict) else locator)
    checks = (
        ("automationId", info.automation_id),
        ("title" if window else "name", info.name),
        ("className", info.class_name),
        ("controlType", info.control_type),
    )
    fit: list[str] = []
    for key, actual in checks:
        want: Any = source.get(key)
        if want is None:
            continue
        if isinstance(want, str):
            if want != actual:
                return None
        elif isinstance(want, Mapping) and "regex" in want:
            if not _regex_fits(want, actual):  # pyright: ignore[reportUnknownArgumentType]
                return None
        else:
            continue
        fit.append("name" if key == "title" else key)
    return tuple(fit)


def _static_candidates(
    inventory: Inventory, coverage: Coverage, info: ElementInfo, root: Path
) -> list[LookupCandidate]:
    """Definitions the offline inventory binds but the runtime catalogue does not."""
    known = coverage.known_paths()
    windows = info.control_type == "Window"
    groups: dict[tuple[Any, ...], list[Binding]] = {}
    fits: dict[tuple[Any, ...], tuple[str, ...]] = {}
    for binding in inventory.bindings:
        if (binding.page_id, binding.path) in known:
            continue
        if binding.kind == "window" and not windows:
            continue
        fit = _literal_fit(binding.locator, info)
        if fit is None:
            continue
        key = (
            binding.definition_id,
            repr(sorted(dict(binding.locator).items(), key=lambda item: item[0])),
            repr([dict(scope.locator) for scope in binding.scopes]),
            repr(dict(binding.window.locator) if binding.window is not None else None),
            binding.dynamic,
        )
        groups.setdefault(key, []).append(binding)
        fits[key] = fit
    found: list[LookupCandidate] = []
    for key, members in groups.items():
        first = members[0]
        definition = inventory.definitions.get(first.definition_id)
        data: dict[str, Any] = {
            "id": first.definition_id,
            "qualname": first.definition_id.split("::", 1)[-1],
            "kind": first.kind,
            "locator": dict(first.locator),
            "pageCount": len(members),
            "pages": [member.path for member in members[:MAX_STATIC_PATHS]],
            "bindings": [
                {
                    "path": member.path,
                    "pageId": member.page_id,
                    "target": member.target,
                }
                for member in members[:MAX_STATIC_PATHS]
            ],
            "bindingsTruncated": len(members) > MAX_STATIC_PATHS,
        }
        if first.element_type:
            data["elementType"] = first.element_type
        if definition is not None:
            data["file"] = definition.source.file
            data["line"] = definition.source.range.start.line + 1
            data["range"] = definition.source.range.to_dict()
        else:
            data["file"] = first.page_id.split("::", 1)[0]
            data["line"] = 1
        found.append(
            LookupCandidate(
                reason="dynamic" if first.dynamic else "not-loaded",
                source="inventory",
                definition=data,
                fit=fits[key],
            )
        )
    return found


def _inspection_diagnostics(resolution: Resolution) -> tuple[Diagnostic, ...]:
    inspection = resolution.inspection
    return tuple(inspection.diagnostics) if inspection is not None else ()


# -- suggesting a new locator --------------------------------------------------------------------

_EXISTING = "An existing definition resolves to this control. Reuse it."
_REPAIR = (
    "A definition that fits this control is broken or ambiguous here. Repair it before adding a "
    "new selector."
)
_REPAIR_ROOT = (
    "A component root that may hold this control does not resolve. Repair it before adding a new "
    "selector."
)


@dataclass(frozen=True)
class SuggestResult:
    """What to do about one control: reuse, repair or add.

    ``action`` is ``reuse``, ``repair``, ``add`` or ``none`` (nothing can be done with this target).
    ``reuse`` lists the bindings that already resolve to the control, ``repair`` the definitions to
    fix first and ``suggestion`` the generated selector (``engine.suggest.describe_suggestion``).
    """

    status: Status
    action: str
    message: str
    lookup: LookupResult
    reuse: tuple[dict[str, Any], ...] = ()
    repair: tuple[LookupCandidate, ...] = ()
    suggestion: dict[str, Any] | None = None
    #: Why no selector was generated (``existing`` or ``repair``); ``new=True`` overrides both.
    withheld: str | None = None
    ownership: Ownership | None = None

    @property
    def complete(self) -> bool:
        return self.lookup.complete

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "action": self.action,
            "message": self.message,
            "reuse": [dict(entry) for entry in self.reuse],
            "repair": [candidate.to_dict() for candidate in self.repair],
            "suggestion": self.suggestion,
        }
        if self.withheld is not None:
            data["withheld"] = self.withheld
        if self.ownership is not None:
            data["ownership"] = self.ownership.to_dict()
        data["lookup"] = self.lookup.to_dict()
        return data


def reuse_entries(lookup: LookupResult) -> tuple[dict[str, Any], ...]:
    """One entry per binding that already resolves to the control."""
    found: list[dict[str, Any]] = []
    for definition in lookup.exact:
        for binding in definition.get("bindings", ()):
            entry: dict[str, Any] = {
                "target": binding.get("target"),
                "locator": binding.get("locator"),
                "definitionId": definition.get("id"),
                "kind": definition.get("kind"),
                "file": definition.get("file"),
                "line": definition.get("line"),
            }
            for key in ("elementType", "window", "override", "windowOverride"):
                value = binding.get(key, definition.get(key))
                if value is not None:
                    entry[key] = value
            found.append(entry)
    return tuple(found)


def _wpf_ancestors(element: WpfElement) -> tuple[WpfElement, ...]:
    found: list[WpfElement] = []
    try:
        parent = element.parent()
        while parent is not None and len(found) < _MAX_ANCESTORS:
            if any(parent.same_as(prior) for prior in (element, *found)):
                break
            found.append(parent)
            parent = parent.parent()
    except WtkError:
        log.debug("could not read every ancestor", exc_info=True)
    return tuple(found)


def suggest_for_target(
    app: App,
    spec: TargetSpec,
    coverage: Coverage,
    *,
    inventory: Inventory | None = None,
    new: bool = False,
    fresh: bool = True,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
) -> SuggestResult:
    """Look the target up, then generate a selector only when there is nothing to reuse or repair.

    ``new`` generates one anyway. A selector that belongs in a component is generated relative to
    the component's root (see ``ownership``). Nothing is edited, clicked or highlighted.
    """
    from wintestkit.live.ownership import recommend

    with runtime.config_scope(coverage.cfg):
        lookup = lookup_target(
            app,
            spec,
            coverage,
            inventory=inventory,
            fresh=fresh,
            max_seconds=max_seconds,
        )
        reuse = reuse_entries(lookup)
        repairs = lookup.repairs
        if lookup.basis == "target" or lookup.node is None:
            return SuggestResult(lookup.status, "none", lookup.message, lookup)
        owner = recommend(
            app,
            lookup,
            coverage,
            inventory=inventory,
            new=new,
            max_seconds=max_seconds,
        )
        if reuse and not new:
            return SuggestResult(
                "exact",
                "reuse",
                _EXISTING,
                lookup,
                reuse=reuse,
                withheld="existing",
                ownership=owner,
            )
        if not new and (repairs or (owner is not None and owner.action == "repair")):
            status: Status = "ambiguous" if lookup.status == "ambiguous" else "candidate"
            return SuggestResult(
                status,
                "repair",
                _REPAIR if repairs else _REPAIR_ROOT,
                lookup,
                repair=repairs,
                withheld="repair",
                ownership=owner,
            )
        result = _generate(app, lookup, lookup.node.element, reuse, repairs)
        return result if owner is None else _follow_owner(result, owner)


def _follow_owner(result: SuggestResult, owner: Ownership) -> SuggestResult:
    """Make the generated selector the one that goes where ``owner`` says.

    A control inside a component gets the locator relative to the component's root, not a second
    declaration on the page. When the owner is unclear the selector says so.
    """
    best = owner.best
    if (
        not result.reuse
        and best is not None
        and best.kind == "component"
        and best.candidate is not None
        and best.candidate["verified"]
        and best.owner is not None
    ):
        partial = [
            note
            for note in (result.suggestion or {}).get("fragility", ())
            if note["code"] == "partial-evidence"
        ]
        candidate = {**best.candidate, "fragility": [*best.candidate["fragility"], *partial]}
        return replace(
            result,
            status="exact",
            action="add",
            message=f"Add it to the component {best.owner['name']}, not to the page.",
            suggestion=candidate,
            ownership=owner,
        )
    suggestion = result.suggestion
    if suggestion is not None and owner.action == "unclear":
        note = {"code": "ownership-unclear", "severity": "warning", "message": owner.message}
        suggestion = {**suggestion, "fragility": [*suggestion["fragility"], note]}
    return replace(result, suggestion=suggestion, ownership=owner)


def _generate(
    app: App,
    lookup: LookupResult,
    element: Any,
    reuse: tuple[dict[str, Any], ...],
    repairs: tuple[LookupCandidate, ...],
) -> SuggestResult:
    def nothing(status: Status, message: str) -> SuggestResult:
        return SuggestResult(status, "none", message, lookup, reuse=reuse, repair=repairs)

    reason = suggest_engine.unsupported_reason(element)
    if reason is not None:
        return nothing("unavailable", f"{reason}.")
    from wintestkit.backends.element import WpfElement

    try:
        ancestors = _wpf_ancestors(element) if isinstance(element, WpfElement) else ()
        private = lookup.node is not None and "name" in lookup.node.view.redacted
        suggestion = suggest_engine.suggest_locator(
            element, app, ancestors=ancestors, verify=True, private=private
        )
    except suggest_engine.WindowSelectedError as exc:
        return nothing("unresolved", str(exc))
    except (WtkError, UIAError) as exc:
        return nothing("unresolved", f"No selector could be generated. {_first_line(str(exc))}")
    evidence: list[str] = []
    if not lookup.search.complete:
        evidence.append(
            "The search for existing definitions is incomplete, so one may already exist."
        )
    if reuse:
        evidence.append(
            "An existing definition already resolves to this control; this would duplicate it."
        )
    if repairs:
        evidence.append("A definition that fits this control needs repair; this may duplicate it.")
    described = suggest_engine.describe_suggestion(suggestion, evidence=" ".join(evidence) or None)
    if suggestion.verified:
        status: Status = "exact"
        message = "A new selector was generated and resolves to this control."
    elif not suggestion.unique:
        status = "ambiguous"
        message = "No unique selector was found. Do not use the generated one as it is."
    else:
        status = "candidate"
        message = "A selector was generated but it could not be verified against this control."
    return SuggestResult(
        status, "add", message, lookup, reuse=reuse, repair=repairs, suggestion=described
    )


# -- validating one definition or candidate ------------------------------------------------------


@dataclass(frozen=True)
class Validation:
    """Whether one binding, or one candidate locator, is exactly the selected control."""

    status: Status
    message: str
    same_target: bool | None = None
    match_count: int | None = None
    lookup: LookupResult | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "status": self.status,
            "message": self.message,
            "sameTarget": self.same_target,
        }
        if self.match_count is not None:
            data["matchCount"] = self.match_count
        if self.lookup is not None:
            data["lookup"] = self.lookup.to_dict()
        return data


def validate_binding(lookup: LookupResult, target: str) -> Validation:
    """Judge the binding ``target`` (``file::Page.path``) against a finished lookup."""
    if lookup.basis == "target":
        return Validation(lookup.status, lookup.message, lookup=lookup)
    if target in lookup.targets:
        return Validation("exact", "The binding resolves to this control.", True, lookup=lookup)
    for candidate in lookup.candidates:
        bindings = candidate.definition.get("bindings", ())
        if any(binding.get("target") == target for binding in bindings):
            status: Status = (
                "ambiguous"
                if candidate.reason == "ambiguous"
                else "candidate"
                if candidate.reason in {"dynamic", "not-loaded", "pending"}
                else "unresolved"
            )
            return Validation(
                status,
                f"The binding does not resolve to this control ({candidate.reason}).",
                False if candidate.reason == "resolved-elsewhere" else None,
                candidate.resolved_count,
                lookup=lookup,
            )
    if not lookup.search.complete:
        return Validation(
            "partial",
            "The binding was not found, but the search is incomplete.",
            lookup=lookup,
        )
    return Validation(
        "unresolved",
        "No binding of that name fits this control: check the name, or its declared properties "
        "do not match.",
        False,
        lookup=lookup,
    )


def validate_locator(
    app: App,
    node: InspectedNode,
    locator: Locator,
    coverage: Coverage,
    *,
    window: WindowLocator | None = None,
) -> Validation:
    """Resolve a constrained candidate locator strictly and compare it with the selected control.

    ``window`` defaults to the title of the window the control was found in.
    """
    from wintestkit.engine.locator import WindowLocator

    if node.element is None:
        return Validation("stale", "The control is no longer held. Inspect the window again.")
    with runtime.config_scope(coverage.cfg):
        scope = window or WindowLocator(title=node.window.title or None)
        same, count = suggest_engine.verify_locator(app, scope, locator, node.element)
    if same:
        return Validation("exact", "The locator resolves to this control.", True, count)
    if count is not None and count > 1 and locator.index is None:
        return Validation("ambiguous", f"The locator matches {count} controls.", False, count)
    if same is None:
        return Validation("unavailable", "The locator could not be resolved here.", None, count)
    return Validation("unresolved", "The locator does not resolve to this control.", False, count)
