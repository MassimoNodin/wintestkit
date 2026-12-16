"""Where a control belongs: reuse, repair, or which class should declare it.

:func:`recommend` takes a finished lookup (:mod:`wintestkit.live.lookup`) and joins the control's
live ancestors to the component roots and page windows of the runtime catalogue, in the same
backend and process. It recommends, in this order:

1. an existing intent method or definition that already reaches the control (reuse);
2. a component whose root does not resolve but that may hold the control (repair it first);
3. the nearest mounted component whose effective root resolves to an ancestor of the control
   (the new member goes in that shared class, so every mount of it gets it);
4. the page whose window holds the control.

The proposed locator is relative to the owning root. It is resolved in the selected mount and
compared with the control, and tried under the other mounts of the same class: a mount that
cannot be seen is ``unverified``, never failed. Ties, ancestors that contradict the mounts,
unreadable ancestors and roots that do not resolve are reported instead of picking a first hit.
An unmatched window never becomes advice to add a page.

Nothing is edited, clicked or highlighted. Resolution runs the project's page code, as the
lookup does.
"""

from __future__ import annotations

import inspect
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from wintestkit import runtime
from wintestkit.backends.element import WpfElement, uia_of
from wintestkit.coverage import DEFAULT_EVALUATE_SECONDS
from wintestkit.engine import suggest as suggest_engine
from wintestkit.engine.diagnose import quiet_diagnostics
from wintestkit.engine.locator import Locator
from wintestkit.engine.query import query_all
from wintestkit.engine.resolve import Scope, resolve_all, resolve_window
from wintestkit.errors import LocatorError, UIAError, WtkError
from wintestkit.model import PageObject, scope_window

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.coverage import Coverage
    from wintestkit.inventory import Inventory
    from wintestkit.live.inspection import InspectedNode
    from wintestkit.live.lookup import LookupCandidate, LookupResult

log = logging.getLogger("wintestkit.ownership")

#: Ancestors walked from the control to its window.
_MAX_ANCESTORS = 100
#: Mounts of one class that are tried with the proposed locator.
MAX_MOUNTS_CHECKED = 50
#: Paths named in one line of text; the rest are counted (the JSON lists them all).
_MAX_NAMED = 5

_UNCLEAR_PAGE = (
    "No page's window matches this window. Check the window locators of the existing pages first."
)
_PARTIAL_ANCESTORS = (
    "The control's ancestors could not all be read, so its component is unknown. Inspect the "
    "window again."
)


# -- result ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MountCheck:
    """The proposed locator tried under one mount of the owning class."""

    target: str  # "pages.py::FixturePage.right"
    label: str  # "right" (or "FixturePage.right" when several pages mount the class)
    selected: bool  # the control was found beneath this mount's root
    status: str  # "verified" | "unverified" | "absent" | "ambiguous"
    reason: str | None = None
    match_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mount": self.target,
            "selected": self.selected,
            "status": self.status,
            "reason": self.reason,
            "matchCount": self.match_count,
        }


@dataclass(frozen=True)
class Recommendation:
    """One thing to do about the control."""

    kind: str  # "intent" | "definition" | "repair" | "component" | "page"
    action: str  # "reuse" | "repair" | "add-member"
    confidence: str  # "high" | "medium" | "low"
    summary: str
    rationale: str
    #: ``shared-class`` (every mount and subclass gets the change), ``mount`` (one mount's
    #: keyword), ``page`` or ``None`` (nothing to change).
    change_scope: str | None = None
    owner: dict[str, Any] | None = None  # the class: id, name, source
    source: dict[str, Any] | None = None  # where to edit or read
    target: str | None = None  # the wtk target to reuse
    mount: dict[str, Any] | None = None
    candidate: dict[str, Any] | None = None
    affects: tuple[str, ...] = ()
    verification: tuple[MountCheck, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "action": self.action,
            "confidence": self.confidence,
            "summary": self.summary,
            "rationale": self.rationale,
            "changeScope": self.change_scope,
            "class": self.owner,
            "source": self.source,
            "target": self.target,
            "mount": self.mount,
            "candidate": self.candidate,
            "affects": list(self.affects),
            "verification": [check.to_dict() for check in self.verification],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class Ownership:
    """Where the control belongs, in the inspected state."""

    #: ``reuse``, ``repair``, ``extend`` (a component), ``add`` (a page) or ``unclear``.
    action: str
    #: Index of the recommendation to follow, or ``None`` when there is no single one.
    preferred: int | None
    message: str
    recommendations: tuple[Recommendation, ...] = ()
    ties: tuple[dict[str, Any], ...] = ()
    mismatches: tuple[dict[str, Any], ...] = ()
    containers: tuple[dict[str, Any], ...] = ()
    unavailable_roots: tuple[dict[str, Any], ...] = ()
    window: dict[str, Any] | None = None
    partial: dict[str, bool] = field(default_factory=lambda: {})

    @property
    def best(self) -> Recommendation | None:
        return None if self.preferred is None else self.recommendations[self.preferred]

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "preferred": self.preferred,
            "message": self.message,
            "recommendations": [item.to_dict() for item in self.recommendations],
            "ties": [dict(item) for item in self.ties],
            "mismatches": [dict(item) for item in self.mismatches],
            "containers": [dict(item) for item in self.containers],
            "unavailableRoots": [dict(item) for item in self.unavailable_roots],
            "window": self.window,
            "partial": dict(self.partial),
        }


# -- live facts -----------------------------------------------------------------------------------


def _same(first: Any, second: Any) -> bool:
    try:
        if isinstance(second, WpfElement):
            return bool(second.same_as(first))
        return bool(first.same_as(second))
    except (WtkError, UIAError):
        return False


@dataclass(frozen=True)
class _Chain:
    ancestors: tuple[Any, ...]  # nearest first; the window is last when complete
    window: Any
    complete: bool

    def distance(self, element: Any) -> int | None:
        """How far above the control ``element`` is (``None``: not an ancestor)."""
        for position, ancestor in enumerate(self.ancestors, 1):
            if _same(ancestor, element):
                return position
        return None


def _window_by_identity(windows: Sequence[Any], node: InspectedNode) -> Any:
    handle = node.window.handle
    found = [w for w in windows if handle and w.native_window_handle == handle]
    if not found and node.window.title:
        found = [w for w in windows if w.name == node.window.title]
    return found[0] if len(found) == 1 else None


def _live_chain(app: App, node: InspectedNode) -> _Chain:
    windows: list[Any] = list(app.top_level_windows())
    current: Any = node.element
    top = next((w for w in windows if _same(current, w)), None)
    if top is not None:
        return _Chain((), top, True)
    found: list[Any] = []
    try:
        while len(found) < _MAX_ANCESTORS:
            parent: Any = current.parent()
            if parent is None:
                break
            if any(_same(parent, prior) for prior in (node.element, *found)):
                break
            found.append(parent)
            if any(_same(parent, window) for window in windows):
                return _Chain(tuple(found), parent, True)
            current = parent
        else:
            return _Chain(tuple(found), _window_by_identity(windows, node), False)
    except (WtkError, UIAError):
        log.debug("could not read every ancestor", exc_info=True)
        return _Chain(tuple(found), _window_by_identity(windows, node), False)
    window = _window_by_identity(windows, node)
    # The object tree simply ends at its window object.
    complete = isinstance(current, WpfElement) and window is not None
    return _Chain(tuple(found), window, complete)


# -- declarations ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Mounted:
    """A class reached from a page: the page itself (``path == ""``) or a mounted component."""

    page_class: type[PageObject]
    page_id: str
    path: str
    cls: type[PageObject]

    @property
    def target(self) -> str:
        return f"{self.page_id}.{self.path}" if self.path else self.page_id

    @property
    def label(self) -> str:
        name = self.page_id.split("::", 1)[-1]
        return f"{name}.{self.path}" if self.path else name

    def attribute(self, member: str) -> str:
        return f"{self.path}.{member}" if self.path else member


def _mounts(pages: Sequence[tuple[type[PageObject], str]]) -> list[_Mounted]:
    found: list[_Mounted] = []

    def walk(
        page_class: type[PageObject],
        page_id: str,
        cls: type[PageObject],
        path: str,
        active: tuple[type[PageObject], ...],
    ) -> None:
        found.append(_Mounted(page_class, page_id, path, cls))
        for name, child in sorted(cls.children().items()):
            child_class = type(child)
            if child_class not in active:
                inner = f"{path}.{name}" if path else name
                walk(page_class, page_id, child_class, inner, (*active, child_class))

    for page_class, page_id in pages:
        walk(page_class, page_id, page_class, "", (page_class,))
    return found


class _Project:
    """The catalogue's pages and mounts, and where their classes are written."""

    def __init__(self, coverage: Coverage, inventory: Inventory | None) -> None:
        self.root = coverage.cfg.root.resolve()
        self.inventory = inventory
        catalogue = coverage.catalogue
        assert catalogue is not None
        self.catalogue = catalogue
        pages: dict[str, type[PageObject]] = {}
        #: (page id, path of the root) -> (definition id, mount keyword replacing the root)
        self.roots: dict[tuple[str, str], tuple[str, dict[str, Any] | None]] = {}
        for binding in catalogue.bindings:
            page_class = cast("type[PageObject]", binding.page_class)
            pages.setdefault(binding.page_id, page_class)
            attribute = binding.attribute
            if binding.kind == "element" and attribute.rsplit(".", 1)[-1] == "root":
                override = binding.override
                self.roots[(binding.page_id, attribute)] = (
                    binding.definition_id,
                    self.place(override.file, override.line, override.keyword)
                    if override is not None and override.keyword == "root"
                    else None,
                )
        self.pages = sorted(((cls, page_id) for page_id, cls in pages.items()), key=lambda p: p[1])
        self.mounts = _mounts(self.pages)

    def relative(self, file: str) -> str:
        from wintestkit.live.lookup import project_path

        return project_path(file, self.root)

    def place(self, file: str, line: int, keyword: str | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {"file": self.relative(file), "line": line}
        if keyword is not None:
            data["keyword"] = keyword
        return data

    def declaration(self, definition_id: str) -> dict[str, Any] | None:
        found = self.catalogue.definitions.get(definition_id)
        return None if found is None else self.place(found.file, found.line)

    def class_info(self, cls: type) -> dict[str, Any]:
        module = sys.modules.get(cls.__module__)
        file = getattr(module, "__file__", None)
        if not file:
            return {"id": cls.__qualname__, "name": cls.__qualname__, "source": None}
        class_id = f"{self.relative(Path(file).as_posix())}::{cls.__qualname__}"
        source: dict[str, Any] | None = None
        page = self.inventory.pages.get(class_id) if self.inventory is not None else None
        if page is not None:
            source = self.place(file, page.source.range.start.line + 1)
        else:
            try:
                source = self.place(file, inspect.getsourcelines(cls)[1])
            except (OSError, TypeError):
                source = None
        return {"id": class_id, "name": cls.__qualname__, "source": source}

    def mount_info(self, mounted: Sequence[_Mounted]) -> dict[str, Any] | None:
        """The selected mount: its path, where it is written and the root= that replaces."""
        first = next((item for item in mounted if item.path), None)
        if first is None:
            return None
        parent_path, _, name = first.path.rpartition(".")
        parent = next(
            (
                item.cls
                for item in self.mounts
                if item.page_id == first.page_id and item.path == parent_path
            ),
            first.page_class,
        )
        declared: dict[str, Any] | None = None
        if self.inventory is not None:
            page = self.inventory.pages.get(str(self.class_info(parent)["id"]))
            for mount in page.mounts if page is not None else ():
                if mount.name == name:
                    declared = {
                        "file": mount.source.file,
                        "line": mount.source.range.start.line + 1,
                    }
        return {
            "path": first.path,
            "targets": [item.target for item in mounted],
            "declaredAt": declared,
            "rootOverride": self.roots.get((first.page_id, first.attribute("root")), ("", None))[1],
        }


# -- resolving roots and windows -------------------------------------------------------------------


@dataclass(frozen=True)
class _Root:
    """A component root resolved now in the control's window."""

    mounted: _Mounted
    element: Any
    distance: int | None


@dataclass(frozen=True)
class _Broken:
    """A component root that should be in the control's window but does not resolve."""

    mounted: _Mounted
    reason: str
    message: str


class _Resolver:
    def __init__(self, app: App, project: _Project) -> None:
        self.app = app
        self.project = project
        self._windows: dict[Any, Any] = {}

    def window(self, locator: Any) -> Any:
        if locator not in self._windows:
            try:
                with quiet_diagnostics():
                    self._windows[locator] = resolve_window(self.app, locator)
            except WtkError:
                self._windows[locator] = None
        return self._windows[locator]

    def page(self, mounted: _Mounted) -> tuple[PageObject, PageObject]:
        """A fresh page and the page object at the mount's path."""
        page = mounted.page_class(self.app)
        node: PageObject = page
        for part in mounted.path.split(".") if mounted.path else ():
            node = cast("PageObject", getattr(node, part))
        return page, node

    def root(self, mounted: _Mounted) -> tuple[Any, Scope, Locator]:
        """The bound root of one mount: ``(element or error, window scope, root locator)``."""
        page, node = self.page(mounted)
        scope = Scope(self.app, scope_window(node))
        bound: Any = page.bound_at(mounted.attribute("root"))
        with quiet_diagnostics():
            locator = cast("Locator", bound.locator)
            try:
                found: Any = bound.resolve_once()
            except WtkError as error:
                found = error
        return found, scope, locator


def _failure_reason(error: WtkError) -> str:
    if isinstance(error, LocatorError):
        return str(error.diagnostic.kind).replace("_", "-")
    return "error"


def _first_line(text: str) -> str:
    line = text.strip().split("\n", 1)[0].strip()
    return line if len(line) <= 200 else line[:199] + "…"


# -- proposing and verifying ----------------------------------------------------------------------


def _under(locator: Locator, root: Locator) -> Locator:
    """``locator`` (and its own scope helpers) searched beneath ``root``."""
    within = root if locator.within is None else _under(locator.within, root)
    return replace(locator, within=within)


def _free_name(cls: type, name: str) -> str:
    if not hasattr(cls, name):
        return name
    number = 2
    while hasattr(cls, f"{name}_{number}"):
        number += 1
    return f"{name}_{number}"


def _propose(
    element: Any, scope_element: Any, cls: type, *, private: bool
) -> suggest_engine.Suggestion | None:
    if suggest_engine.unsupported_reason(element) is not None:
        return None
    try:
        suggestion = suggest_engine.suggest_within(element, scope_element, private=private)
    except (WtkError, UIAError):
        log.debug("could not generate a relative locator", exc_info=True)
        return None
    if suggestion is None:
        return None
    name = _free_name(cls, suggest_engine.page_attribute_name(suggestion))
    return replace(suggestion, attribute_name=name)


def _check_selected(
    resolver: _Resolver,
    mounted: _Mounted,
    label: str,
    locator: Locator,
    scope: Scope,
    element: Any,
) -> MountCheck:
    same, count = suggest_engine.verify_locator(resolver.app, scope.window, locator, element)
    if same:
        status, reason = "verified", None
    elif count is not None and count > 1 and locator.index is None:
        status, reason = "ambiguous", "several-matches"
    else:
        status, reason = "unverified", "not-the-same-control"
    return MountCheck(mounted.target, label, True, status, reason, count)


def _check_other(
    resolver: _Resolver, mounted: _Mounted, label: str, relative: Locator
) -> MountCheck:
    """Whether an equivalent control is beneath another mount of the same class."""

    def unverified(reason: str) -> MountCheck:
        return MountCheck(mounted.target, label, False, "unverified", reason)

    if (mounted.page_id, mounted.attribute("root")) not in resolver.project.roots:
        return unverified("no-root")
    try:
        root, scope, root_locator = resolver.root(mounted)
        if isinstance(root, WtkError):
            reason = _failure_reason(root)
            return unverified("window-not-open" if reason == "window-not-found" else "not-found")
        if root.info().is_offscreen:
            return unverified("hidden")
        locator = _under(relative, replace(root_locator, window=None))
        with quiet_diagnostics():
            found = resolve_all(scope, replace(locator, index=None))
        count = len(found)
        if relative.index is not None:
            status = "verified" if count > relative.index else "absent"
        else:
            status = "absent" if count == 0 else "verified" if count == 1 else "ambiguous"
        if status == "verified" and count == 1 and found[0].info().is_offscreen:
            return unverified("hidden")
    except Exception:
        log.debug("could not check %s", mounted.target, exc_info=True)
        return unverified("could-not-check")
    return MountCheck(mounted.target, label, False, status, None, count)


_REASONS = {
    "hidden": "hidden",
    "not-found": "not found or hidden",
    "window-not-open": "window not open",
    "no-root": "no root",
    "could-not-check": "could not be checked",
    "not-the-same-control": "resolves to another control",
    "several-matches": "several matches",
    "not-checked": "not checked",
}


def _join(words: Sequence[str]) -> str:
    if len(words) > _MAX_NAMED:
        words = [*words[:_MAX_NAMED], f"{len(words) - _MAX_NAMED} more"]
    if len(words) < 2:
        return "".join(words)
    return f"{', '.join(words[:-1])} and {words[-1]}"


def _checks_text(checks: Sequence[MountCheck]) -> str:
    parts: list[str] = []
    ordered = sorted(checks, key=lambda c: (not c.selected, c.target))
    for check in ordered[:_MAX_NAMED]:
        if check.status == "verified":
            parts.append(f"verified under {check.label}")
        elif check.status == "absent":
            parts.append(f"not present under {check.label}")
        else:
            why = _REASONS.get(check.reason or "", check.status)
            parts.append(f"{check.status} under {check.label} ({why})")
    if len(ordered) > _MAX_NAMED:
        parts.append(f"{len(ordered) - _MAX_NAMED} more mounts")
    return ", ".join(parts)


def _place_text(place: dict[str, Any] | None) -> str:
    return f" ({place['file']}:{place['line']})" if place else ""


def _verified_candidate(
    suggestion: suggest_engine.Suggestion, check: MountCheck, relative_to: str
) -> dict[str, Any]:
    verified = check.status == "verified"
    suggestion = replace(
        suggestion,
        verified=verified,
        unique=verified,
        match_count=1 if verified else check.match_count or 0,
        candidate_matches=check.match_count,
    )
    described = suggest_engine.describe_suggestion(suggestion)
    described["relativeTo"] = relative_to
    return described


# -- reuse and repair -----------------------------------------------------------------------------


def _reuse(
    project: _Project, lookup: LookupResult
) -> tuple[list[Recommendation], list[Recommendation]]:
    """``(intent methods, definitions)`` that already reach the control."""
    intents: list[Recommendation] = []
    definitions: list[Recommendation] = []
    seen: set[str] = set()
    inventory = project.inventory
    for entry in lookup.exact:
        definition_id = str(entry.get("id", ""))
        bindings: list[dict[str, Any]] = entry.get("bindings", [])
        targets = [str(binding["target"]) for binding in bindings]
        place = (
            {"file": entry["file"], "line": entry["line"]}
            if "file" in entry and "line" in entry
            else None
        )
        definitions.append(
            Recommendation(
                "definition",
                "reuse",
                "high",
                f"Reuse {_join(targets)}, declared at {entry.get('file')}:{entry.get('line')}.",
                "It resolves to exactly this control now.",
                source=place,
                target=targets[0] if targets else None,
                affects=tuple(targets),
            )
        )
        if inventory is None:
            continue
        reached = {(str(b.get("pageId")), str(b["target"]).split("::", 1)[-1]) for b in bindings}
        for reference in inventory.references_to(definition_id):
            intent = inventory.intents.get(reference.from_id)
            if intent is None or not reference.path:
                continue
            for binding in inventory.intent_bindings_of(intent.id):
                prefix = binding.path.rpartition(".")[0]
                path = f"{prefix}.{reference.path}" if prefix else reference.path
                page = binding.page_id.split("::", 1)[-1]
                if (binding.page_id, f"{page}.{path}") not in reached:
                    continue
                if binding.target in seen:
                    continue
                seen.add(binding.target)
                where = {"file": intent.source.file, "line": intent.source.range.start.line + 1}
                intents.append(
                    Recommendation(
                        "intent",
                        "reuse",
                        "high" if reference.certainty == "definite" else "medium",
                        f"Reuse {page}.{binding.path}(){_place_text(where)}; it uses this control.",
                        "An existing method already works with this control: call it instead of "
                        "the selector when it does what the test needs.",
                        source=where,
                        target=binding.target,
                    )
                )
    intents.sort(key=lambda item: (item.confidence != "high", item.target or ""))
    return intents, definitions


def _root_repair(project: _Project, broken: _Broken) -> Recommendation:
    mounted = broken.mounted
    definition_id, override = project.roots[(mounted.page_id, mounted.attribute("root"))]
    owner = project.class_info(mounted.cls)
    if override is not None:
        place, scope = override, "mount"
        what = f"the root= of {mounted.label}"
        rationale = "This mount replaces the component's root, so only this mount needs the fix."
    else:
        place, scope = project.declaration(definition_id), "shared-class"
        what = f"{owner['name']}.root"
        rationale = "The class declares the root, so the fix applies to every mount of it."
    return Recommendation(
        "repair",
        "repair",
        "medium",
        f"Repair {what}{_place_text(place)} before adding a selector: it does not resolve here "
        f"({broken.reason}).",
        rationale,
        change_scope=scope,
        owner=owner,
        source=place,
        target=f"{mounted.target}.root",
        mount=project.mount_info([mounted]),
    )


def _definition_repair(project: _Project, candidate: LookupCandidate) -> Recommendation:
    definition = candidate.definition
    bindings: list[dict[str, Any]] = definition.get("bindings", [])
    first: dict[str, Any] = bindings[0] if bindings else {}
    key = "windowOverride" if candidate.reason == "window-unresolved" else "override"
    override: dict[str, Any] | None = first.get(key)
    place = override or (
        {"file": definition["file"], "line": definition["line"]}
        if "file" in definition and "line" in definition
        else None
    )
    return Recommendation(
        "repair",
        "repair",
        "medium",
        f"Repair {definition.get('qualname')}{_place_text(place)} before adding a selector "
        f"({candidate.reason}).",
        "It fits this control but does not resolve to it alone.",
        change_scope="mount" if override else "shared-class",
        source=place,
        target=first.get("target"),
        affects=tuple(str(binding.get("target")) for binding in bindings),
    )


def _may_hold(resolver: _Resolver, broken: _Broken, intermediates: Sequence[Any]) -> bool:
    """Whether the control could be inside the component whose root does not resolve.

    True when another member of the component is found beneath one of the control's unclaimed
    ancestors, or when there is nothing to compare.
    """
    if not intermediates:
        return False
    try:
        _page, node = resolver.page(broken.mounted)
        members = [name for name in type(node).elements() if name != "root"]
    except Exception:
        log.debug("could not list the members of %s", broken.mounted.target, exc_info=True)
        return True
    compared = False
    for name in members:
        try:
            page = broken.mounted.page_class(resolver.app)
            with quiet_diagnostics():
                locator = cast("Locator", page.bound_at(broken.mounted.attribute(name)).locator)
                own = replace(locator, within=None, window=None, index=None)
                for ancestor in intermediates:
                    if query_all(uia_of(ancestor), own):
                        return True
            compared = True
        except Exception:
            log.debug("could not compare %s", name, exc_info=True)
    return not compared


# -- the service ----------------------------------------------------------------------------------


def recommend(
    app: App,
    lookup: LookupResult,
    coverage: Coverage,
    *,
    inventory: Inventory | None = None,
    new: bool = False,
    max_seconds: float = DEFAULT_EVALUATE_SECONDS,
) -> Ownership | None:
    """Where the looked-up control belongs; ``None`` when there is no control to place.

    ``new`` also proposes a new member when something can already be reused or repaired.
    """
    node = lookup.node
    if lookup.basis != "definitions" or node is None or node.element is None:
        return None
    with runtime.config_scope(coverage.cfg):
        if coverage.catalogue is None:
            return None
        project = _Project(coverage, inventory)
        partial = {
            "ancestors": False,
            "roots": bool(project.catalogue.errors),
            "search": not lookup.search.complete,
            "intents": inventory is None or not inventory.complete,
        }
        intents, definitions = _reuse(project, lookup)
        reuse = [*intents, *definitions]
        if reuse and not new:
            return Ownership("reuse", 0, reuse[0].summary, tuple(reuse), partial=partial)
        try:
            return _place(app, project, lookup, node, reuse, partial, new, max_seconds)
        except (WtkError, UIAError) as error:
            log.debug("could not work out the owner", exc_info=True)
            partial["ancestors"] = True
            return Ownership(
                "reuse" if reuse else "unclear",
                0 if reuse else None,
                reuse[0].summary
                if reuse
                else f"The owner could not be worked out. {_first_line(str(error))}",
                tuple(reuse),
                partial=partial,
            )


def _place(
    app: App,
    project: _Project,
    lookup: LookupResult,
    node: InspectedNode,
    reuse: list[Recommendation],
    partial: dict[str, bool],
    new: bool,
    max_seconds: float,
) -> Ownership:
    deadline = time.monotonic() + max_seconds
    resolver = _Resolver(app, project)
    chain = _live_chain(app, node)
    partial["ancestors"] = not chain.complete
    element: Any = node.element

    # Component roots in the control's window.
    roots: list[_Root] = []
    broken: list[_Broken] = []
    for mounted in project.mounts:
        if (mounted.page_id, mounted.attribute("root")) not in project.roots:
            continue
        if time.monotonic() >= deadline:
            partial["roots"] = True
            break
        try:
            _page, component = resolver.page(mounted)
            window = resolver.window(scope_window(component))
            if window is None or chain.window is None or not _same(chain.window, window):
                continue
            found, _scope, _locator = resolver.root(mounted)
        except Exception:
            log.debug("could not resolve the root of %s", mounted.target, exc_info=True)
            partial["roots"] = True
            continue
        if isinstance(found, WtkError):
            message = _first_line(str(found))
            for text in (str(project.root), project.root.as_posix()):
                message = message.replace(text, ".")
            broken.append(_Broken(mounted, _failure_reason(found), message))
        elif found.info().process_id == node.view.process_id:
            roots.append(_Root(mounted, found, chain.distance(found)))

    containers = sorted(
        (root for root in roots if root.distance), key=lambda r: (r.distance, r.mounted.target)
    )
    mismatches = _mismatches(roots, containers)
    nearest = [root for root in containers if root.distance == containers[0].distance]

    # Roots that do not resolve but could hold the control: repair them first.
    claimed = [root.element for root in roots]
    limit = (nearest[0].distance or 1) - 1 if nearest else len(chain.ancestors)
    intermediates = [
        ancestor
        for ancestor in chain.ancestors[:limit]
        if not _same(ancestor, chain.window) and not any(_same(ancestor, c) for c in claimed)
    ]
    blocking = [
        item
        for item in broken
        if (
            not nearest
            or any(
                item.mounted.page_id == root.mounted.page_id
                and item.mounted.path.startswith(f"{root.mounted.path}.")
                for root in nearest
            )
        )
        and _may_hold(resolver, item, intermediates)
    ]

    repairs: list[Recommendation] = []
    blamed: list[_Broken] = []
    if not reuse or new:
        blamed = list(blocking)
        for candidate in lookup.repairs:
            culprits = (
                [
                    item
                    for item in broken
                    for binding in candidate.definition.get("bindings", ())
                    if str(binding.get("target", "")).startswith(
                        f"{item.mounted.page_id}.{item.mounted.path}."
                        if item.mounted.path
                        else f"{item.mounted.page_id}."
                    )
                ]
                if candidate.reason == "root-unresolved"
                else []
            )
            if culprits:
                blamed.extend(item for item in culprits if item not in blamed)
            else:
                repairs.append(_definition_repair(project, candidate))
        repairs = [*(_root_repair(project, item) for item in blamed), *repairs]

    unavailable = tuple(
        {
            "class": project.class_info(item.mounted.cls)["name"],
            "path": item.mounted.target,
            "reason": item.reason,
            "message": item.message,
            "repairAt": project.roots[(item.mounted.page_id, item.mounted.attribute("root"))][1]
            or project.declaration(
                project.roots[(item.mounted.page_id, item.mounted.attribute("root"))][0]
            ),
            "mayHoldControl": item in blocking or item in blamed,
        }
        for item in broken
    )
    held = tuple(
        {
            "class": root.mounted.cls.__qualname__,
            "path": root.mounted.target,
            "distance": root.distance,
        }
        for root in containers
    )

    owners, window_info = _owning_pages(resolver, project, chain, node)
    ties: list[dict[str, Any]] = []
    extends: list[Recommendation] = []
    unclear: str | None = None
    repair_blocks = bool(repairs) and not new

    if repair_blocks:
        pass  # no new declaration until the broken one is repaired
    elif nearest:
        classes = sorted(
            {root.mounted.cls for root in nearest}, key=lambda c: str(project.class_info(c)["id"])
        )
        if len(classes) > 1:
            names = [cls.__qualname__ for cls in classes]
            ties.append(
                {
                    "kind": "component",
                    "classes": names,
                    "message": f"{_join(names)} are equally near the control. Choose the one "
                    "whose purpose it belongs to.",
                }
            )
        for cls in classes:
            extends.append(
                _extend(
                    resolver,
                    lookup,
                    element,
                    cls,
                    [root for root in nearest if root.mounted.cls is cls],
                    unsettled=bool(ties or mismatches),
                    partial=partial,
                    deadline=deadline,
                )
            )
    elif not chain.complete:
        unclear = _PARTIAL_ANCESTORS
    elif not owners:
        unclear = _UNCLEAR_PAGE
    else:
        if len(owners) > 1:
            names = [mounted.cls.__qualname__ for mounted in owners]
            ties.append(
                {
                    "kind": "page",
                    "classes": names,
                    "message": f"{_join(names)} use this window. Choose the page whose purpose "
                    "the control belongs to.",
                }
            )
        for owner in owners:
            extends.append(
                _add_to_page(
                    resolver,
                    element,
                    chain.window,
                    owner,
                    lookup,
                    unsettled=bool(ties or mismatches),
                    partial=partial,
                )
            )

    if repair_blocks and not reuse and len(blamed) > 1:
        names = [f"{item.mounted.label}.root" for item in blamed]
        ties.append(
            {
                "kind": "repair",
                "classes": sorted({item.mounted.cls.__qualname__ for item in blamed}),
                "message": f"Any of {_join(names)} may be the root for this control. Check "
                "which one should hold it and repair that.",
            }
        )
    recommendations = [*reuse, *repairs, *extends]
    preferred: int | None = 0 if recommendations else None
    if not reuse and (ties or (mismatches and not repairs)):
        preferred = None
    if preferred is not None:
        best = recommendations[preferred]
        action = {"component": "extend", "page": "add", "repair": "repair"}.get(best.kind, "reuse")
        message = best.summary
    else:
        action = "repair" if repair_blocks else "unclear"
        message = (
            ties[0]["message"]
            if ties
            else mismatches[0]["message"]
            if mismatches
            else unclear or "No owner could be found for this control."
        )
    return Ownership(
        action,
        preferred,
        message,
        tuple(recommendations),
        tuple(ties),
        tuple(mismatches),
        held,
        unavailable,
        window_info,
        partial,
    )


def _mismatches(roots: Sequence[_Root], containers: Sequence[_Root]) -> list[dict[str, Any]]:
    """Where the live nesting contradicts how the classes mount each other."""
    found: list[dict[str, Any]] = []
    for inner in containers:
        for outer in roots:
            if (
                outer.mounted.page_id != inner.mounted.page_id
                or outer.mounted.path == inner.mounted.path
            ):
                continue
            mounts_inner = not outer.mounted.path or inner.mounted.path.startswith(
                f"{outer.mounted.path}."
            )
            if mounts_inner and (outer.distance is None or outer.distance < (inner.distance or 0)):
                found.append(
                    {
                        "code": "nesting",
                        "paths": [outer.mounted.target, inner.mounted.target],
                        "message": f"{inner.mounted.label} is mounted inside "
                        f"{outer.mounted.label}, but on screen its root is not inside that root. "
                        "Check both roots.",
                    }
                )
    for position, first in enumerate(containers):
        for second in containers[position + 1 :]:
            a, b = first.mounted, second.mounted
            if (
                a.page_id == b.page_id
                and a.cls is b.cls
                and first.distance != second.distance
                and not a.path.startswith(f"{b.path}.")
                and not b.path.startswith(f"{a.path}.")
            ):
                found.append(
                    {
                        "code": "sibling-mounts",
                        "paths": [a.target, b.target],
                        "message": f"The control is inside both {a.label} and {b.label}, which "
                        "are separate mounts of one component. Check their roots.",
                    }
                )
    return found


def _owning_pages(
    resolver: _Resolver, project: _Project, chain: _Chain, node: InspectedNode
) -> tuple[list[_Mounted], dict[str, Any]]:
    """Pages whose window is the control's window; declared windows beat the main-window default."""
    declared: list[_Mounted] = []
    default: list[_Mounted] = []
    for mounted in project.mounts:
        if mounted.path or chain.window is None:
            continue
        try:
            locator = scope_window(mounted.page_class(resolver.app))
            window = resolver.window(locator)
        except Exception:
            log.debug("could not read the window of %s", mounted.target, exc_info=True)
            continue
        if window is not None and _same(chain.window, window):
            (default if locator is None else declared).append(mounted)
    owners = declared or default
    return owners, {
        "title": node.window.title,
        "matched": bool(owners),
        "pages": [mounted.page_id for mounted in owners],
    }


def _extend(
    resolver: _Resolver,
    lookup: LookupResult,
    element: Any,
    cls: type[PageObject],
    selected: list[_Root],
    *,
    unsettled: bool,
    partial: dict[str, bool],
    deadline: float,
) -> Recommendation:
    """Add a member to the component class ``cls``, verified in the selected mount."""
    project = resolver.project
    owner = project.class_info(cls)
    mounts = sorted(
        (item for item in project.mounts if issubclass(item.cls, cls)), key=lambda m: m.target
    )
    several_pages = len({item.page_id for item in mounts}) > 1

    def label(item: _Mounted) -> str:
        return item.label if several_pages or not item.path else item.path

    chosen = {root.mounted.target: root for root in selected}
    first = selected[0].mounted
    node = lookup.node
    private = node is not None and "name" in node.view.redacted
    suggestion = _propose(element, selected[0].element, cls, private=private)
    checks: list[MountCheck] = []
    candidate: dict[str, Any] | None = None
    warnings: list[str] = []
    if suggestion is None:
        warnings.append("No locator relative to the component's root could be generated.")
    else:
        for index, item in enumerate(mounts):
            root = chosen.get(item.target)
            if root is not None:
                _found, scope, root_locator = resolver.root(item)
                full = _under(suggestion.locator, replace(root_locator, window=None))
                checks.append(_check_selected(resolver, item, label(item), full, scope, element))
            elif index >= MAX_MOUNTS_CHECKED or time.monotonic() >= deadline:
                checks.append(
                    MountCheck(item.target, label(item), False, "unverified", "not-checked")
                )
            else:
                checks.append(_check_other(resolver, item, label(item), suggestion.locator))
        picked = next(check for check in checks if check.target == first.target)
        candidate = _verified_candidate(suggestion, picked, first.target)
    verified = any(check.selected and check.status == "verified" for check in checks)
    absent = [check.label for check in checks if check.status == "absent"]
    if absent:
        here = _join([label(root.mounted) for root in selected])
        warnings.append(
            f"The control appears specific to {here}: it is not under {_join(absent)}. Add it to "
            f"{owner['name']} only if every mount should declare it."
        )
    ambiguous = [c.label for c in checks if not c.selected and c.status == "ambiguous"]
    if ambiguous:
        warnings.append(f"The locator matches several controls under {_join(ambiguous)}.")
    affects = tuple(
        f"{item.target}.{suggestion.attribute_name}" if suggestion else item.target
        for item in mounts
    )
    confidence = (
        "low"
        if unsettled or not verified
        else "medium"
        if absent or ambiguous or partial["ancestors"] or partial["search"] or partial["roots"]
        else "high"
    )
    code = f" as {suggestion.code}" if suggestion else ""
    scope_text = f"; {_checks_text(checks)}" if checks else ""
    summary = (
        f"Add to {owner['name']}{_place_text(owner['source'])}{code}; affects "
        f"{_join([item.label for item in mounts])}{scope_text}."
    )
    shared = (
        "A new member belongs to the shared class, so every mount of it gets it."
        if len(mounts) > 1
        else "This is the only mount of the class."
    )
    return Recommendation(
        "component",
        "add-member",
        confidence,
        summary,
        f"{owner['name']} is the nearest component whose root holds the control. {shared}",
        change_scope="shared-class",
        owner=owner,
        source=owner["source"],
        mount=project.mount_info([root.mounted for root in selected]),
        candidate=candidate,
        affects=affects,
        verification=tuple(checks),
        warnings=tuple(warnings),
    )


def _add_to_page(
    resolver: _Resolver,
    element: Any,
    window: Any,
    owner_mount: _Mounted,
    lookup: LookupResult,
    *,
    unsettled: bool,
    partial: dict[str, bool],
) -> Recommendation:
    """Add a member to the page whose window holds the control."""
    project = resolver.project
    cls = owner_mount.cls
    owner = project.class_info(cls)
    node = lookup.node
    private = node is not None and "name" in node.view.redacted
    pages = [item for item in project.mounts if not item.path and issubclass(item.cls, cls)]
    warnings: list[str] = []
    candidate: dict[str, Any] | None = None
    checks: tuple[MountCheck, ...] = ()
    # A page with a root of its own searches beneath it, so a control outside it cannot go there.
    rooted = (owner_mount.page_id, "root") in project.roots
    suggestion = None if rooted else _propose(element, window, cls, private=private)
    if rooted:
        warnings.append(
            f"{owner['name']} has a root that does not hold this control, so a plain member "
            "there would not find it."
        )
    elif suggestion is None:
        warnings.append("No locator could be generated for this control.")
    else:
        scope = Scope(resolver.app, scope_window(owner_mount.page_class(resolver.app)))
        check = _check_selected(
            resolver, owner_mount, owner_mount.label, suggestion.locator, scope, element
        )
        checks = (check,)
        candidate = _verified_candidate(suggestion, check, owner_mount.target)
    verified = bool(checks) and checks[0].status == "verified"
    confidence = (
        "low"
        if unsettled or not verified
        else "medium"
        if partial["search"] or partial["roots"]
        else "high"
    )
    code = f" as {suggestion.code}" if suggestion else ""
    state = "; verified" if verified else "; not verified"
    return Recommendation(
        "page",
        "add-member",
        confidence,
        f"Add to {owner['name']}{_place_text(owner['source'])}{code}{state}.",
        "No component root on this window holds the control, and the page uses this window.",
        change_scope="page",
        owner=owner,
        source=owner["source"],
        candidate=candidate,
        affects=tuple(
            f"{item.target}.{suggestion.attribute_name}" if suggestion else item.target
            for item in pages
        ),
        verification=checks,
        warnings=tuple(warnings),
    )
