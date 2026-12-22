"""Which element definitions of the project's pages resolve to a given UI Automation element.

The Spy view asks two questions: "which definitions point at the selected object?" (exact, one
object) and "which of these loaded tree nodes are defined at all?" (many objects, approximate cost
matters). Both are answered from one lazily built index:

* a **catalogue** of every definition reachable from the project's pages, built once per change to
  the project's files (it imports the pages, so it is not rebuilt per request). A *declaration* is
  one member written in the source; a *binding* is that member as one page reaches it under one
  path, with the locator, window and mount overrides in force there. Bindings are never merged
  into their declaration, because a component mounted twice is bound twice, differently;
* a **sound pre-filter** that compares a node's cheap, already-read properties with each
  definition's own properties, so only definitions that *can* match are ever resolved;
* a **resolution cache** that resolves each distinct (window, locator) once per UI epoch and keeps
  the runtime ids it found, so a node is "defined" when its id is in a candidate's id set.

A definition counts only when the engine's own resolver, in its strict single-match form, returns
exactly the node. Misses are cheap: diagnostics are switched off and relocation is never searched.
"""

from __future__ import annotations

import hashlib
import logging
import os
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from wintestkit import runtime
from wintestkit.binding_index import (
    BindingIndex,
    Facts,
    Paths,
    Prefilter,
    prefilter,
    read_facts,
)
from wintestkit.discovery import collector_paused
from wintestkit.engine.diagnose import quiet_diagnostics
from wintestkit.engine.resolve import shared_missing_scopes
from wintestkit.errors import (
    ElementTypeError,
    InspectorUnavailableError,
    LocatorError,
    WtkError,
)
from wintestkit.model import PageObject, Window, scope_window
from wintestkit.uia import win32

if TYPE_CHECKING:
    from wintestkit.config import WtkConfig
    from wintestkit.discovery import ChildPageEntry, PageEntry
    from wintestkit.targets import ModuleLoader
    from wintestkit.uia.element import ElementInfo

log = logging.getLogger("wintestkit.coverage")

#: Wall-clock budget of one ``covered_nodes`` call; the caller asks again for what is pending.
DEFAULT_BUDGET_SECONDS = 0.25
#: Page paths listed per definition (the rest are only counted).
MAX_PAGES_LISTED = 5
#: Bindings listed per match; ``pageCount`` stays exact and ``bindingsTruncated`` says when cut.
MAX_BINDINGS_LISTED = 200
#: Wall-clock budget of one :meth:`Coverage.evaluate` call (resolving definitions, not importing).
DEFAULT_EVALUATE_SECONDS = 10.0
#: Wall-clock budget of one :meth:`Coverage.definitions_of` call.
DEFAULT_DEFINITIONS_SECONDS = 4.0
#: The own values of this many controls are read in about the time of one search of a window.
READS_PER_SEARCH = 32
#: A cached resolution is trusted this long (seconds) before its controls are probed again.
PROBE_INTERVAL = 1.0
#: Controls kept per resolution to probe later; the id set itself always holds every id.
TRACKED_ELEMENTS = 8
#: Longest diagnostic message kept for a definition that did not resolve.
MAX_MESSAGE_CHARS = 200


@dataclass(frozen=True)
class _Override:
    """Where a mount writes the ``root=`` or ``window=`` that replaces a component's own."""

    keyword: str  # "root" | "window"
    file: str
    line: int  # 1-based
    #: Follows from the keyword's place, so it neither tells two overrides apart nor is hashed.
    range: dict[str, Any] | None = field(compare=False, hash=False)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"keyword": self.keyword, "file": self.file, "line": self.line}
        if self.range is not None:
            data["range"] = self.range
        return data


@dataclass(frozen=True)
class _Binding:
    """One (page, accessible path) pair: the declaration it reaches, as bound at that path.

    The declaration is shared by every path that reaches it. What differs from path to path is
    the effective locator (a mount may replace the component's root), the window it is searched
    in and where the mount writes the replacement, so those live here and never on the declaration.
    """

    page_class: type
    attribute: str  # dotted path through mounted components, e.g. ``address.street``
    page_id: str  # ``pages/main.py::Page``
    page_path: str  # ``Page.address.street``
    definition_id: str  # the shared declaration this path reaches
    kind: str  # "element" | "elements" | "window"
    locator: str  # the effective locator, in its written form
    window: str | None  # the effective window, in its written form
    override: _Override | None  # the mount keyword that replaces the root (else the window)
    window_override: _Override | None  # the window keyword, when a root override leads
    resolution_key: Any  # equal keys resolve identically, so they share one resolution
    prefilter: Prefilter

    @property
    def group_key(self) -> tuple[Any, ...]:
        """Paths with equal keys reach one declaration with one effective scope and locator."""
        return self.definition_id, self.resolution_key, self.override, self.window_override

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "path": self.page_path,
            "pageId": self.page_id,
            "locator": self.locator,
        }
        _put_scope(data, self.window, self.override, self.window_override)
        return data


def _put_scope(
    data: dict[str, Any],
    window: str | None,
    override: _Override | None,
    window_override: _Override | None,
) -> None:
    if window is not None:
        data["window"] = window
    if override is not None:
        data["override"] = override.to_dict()
    if window_override is not None:
        data["windowOverride"] = window_override.to_dict()


@dataclass(frozen=True)
class _Declaration:
    """What the editor needs to open one shared member (or a mount-only root)."""

    id: str
    qualname: str
    kind: str
    element_type: str | None
    file: str
    line: int  # 1-based
    range: dict[str, Any] | None


@dataclass
class Catalogue:
    bindings: list[_Binding] = field(default_factory=lambda: list[_Binding]())
    definitions: dict[str, _Declaration] = field(default_factory=lambda: dict[str, _Declaration]())
    errors: list[dict[str, str]] = field(default_factory=lambda: list[dict[str, str]]())
    #: Fingerprint of the sources the catalogue was built from (``inventory.source_revision``).
    revision: str = ""
    #: How to read the WPF properties the definitions ask for.
    paths: Paths = field(default_factory=lambda: Paths())

    @cached_property
    def index(self) -> BindingIndex[_Binding]:
        """The bindings by what they ask of a control (they are complete once this is used)."""
        return BindingIndex(self.bindings, self.paths)

    @cached_property
    def page_count(self) -> int:
        return len({binding.page_class for binding in self.bindings})


class _Placeholder:
    """Stands in for the application while definitions are bound but never resolved."""

    process_name = "placeholder.exe"


class _SnapshotApp:
    """Wraps an application so its processes and windows are listed once per batch.

    Process enumeration is shared across resolutions. Window enumeration remains live so a popup
    that appears during a wait can be found. Everything else is delegated to the wrapped app.
    """

    def __init__(self, app: Any) -> None:
        self._app = app
        self._pids: list[int] | None = None
        self._main: Any = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._app, name)

    @property
    def pids(self) -> list[int]:
        if self._pids is None:
            self._pids = list(self._app.pids)
        return self._pids

    def is_running(self) -> bool:
        return bool(self.pids)

    def top_level_windows(self) -> list[Any]:
        return list(self._app.top_level_windows())

    def main_window(self, timeout: float = 0.0) -> Any:
        if self._main is None:
            self._main = self._app.main_window(timeout)
        return self._main


def _range_dict(range_: Any) -> dict[str, Any]:
    return dict(range_.to_dict())


class _MountIndex:
    """Finds a mount's ``root=`` / ``window=`` keyword from the discovery data of the project.

    Discovery already reads every mount of every page class without importing it
    (:class:`wintestkit.discovery.ChildPageEntry`), with the range of each keyword argument, so the
    catalogue uses that one source of truth instead of parsing the page files again.
    """

    def __init__(self, pages: Iterable[PageEntry]) -> None:
        self._mounts: dict[tuple[str, str, str], ChildPageEntry] = {}
        for page in pages:
            for child in page.children:
                self._mounts[(_normal(page.file), page.qualname, child.name)] = child

    def keyword(
        self, declaring: type, attribute: str, keyword: str
    ) -> tuple[str, int, dict[str, Any]] | None:
        """File, 1-based line and range of ``keyword=...`` in ``attribute = Component(...)``."""
        module = sys.modules.get(declaring.__module__)
        file = getattr(module, "__file__", None)
        if not file:
            return None
        entry = self._mounts.get((_normal(file), declaring.__qualname__, attribute))
        if entry is None:
            return None
        override = entry.root if keyword == "root" else entry.window
        if override is None:
            return None
        range_ = _range_dict(override.range)
        return Path(file).as_posix(), int(range_["start"]["line"]) + 1, range_


@lru_cache(maxsize=65536)
def _normal(file: str) -> str:
    """A key for a file path that ignores case, separators and ``..`` (Windows paths)."""
    return os.path.normcase(os.path.abspath(file))


class _Mount:
    """One step of a path: the page object reached and the attribute that mounts it."""

    def __init__(self, page: PageObject, attribute: str | None, parent: PageObject | None) -> None:
        self.page = page
        self.attribute = attribute  # ``None`` for the page itself
        self.parent = parent


def _chain(page: PageObject, attribute: str) -> tuple[list[_Mount], str]:
    """The page objects along ``attribute`` (outermost first) and the final member name."""
    *components, last = attribute.split(".")
    chain = [_Mount(page, None, None)]
    node = page
    for part in components:
        child: PageObject = getattr(node, part)
        chain.append(_Mount(child, part, node))
        node = child
    return chain, last


def _bind(page: PageObject, attribute: str) -> tuple[list[_Mount], Any, bool]:
    """The bound target at ``attribute``, the page objects leading to it and whether it is a root
    written only by a mount.

    The target itself is ``page.bound_at(attribute)``; the flag marks a root that only the mount
    declares (no class-level ``root``), whose declaration is the mount's keyword.
    """
    chain, last = _chain(page, attribute)
    owner = chain[-1].page
    root, _window = owner.mount_overrides()
    mount_only = last == "root" and root is not None and type(owner).root is None
    return chain, page.bound_at(attribute), mount_only


class _Scopes:
    """Reads the effective window and the mount keywords behind one bound path."""

    def __init__(self, sources: _MountIndex) -> None:
        self._sources = sources

    def _keyword(self, mount: _Mount, keyword: str, written: Any) -> _Override | None:
        """The ``keyword=`` of ``mount``, else where the element or window itself was written."""
        if mount.attribute is None or mount.parent is None:
            return None
        declaring = next(
            (
                klass
                for klass in type(mount.parent).__mro__
                if isinstance(vars(klass).get(mount.attribute), PageObject)
            ),
            None,
        )
        found = (
            self._sources.keyword(declaring, mount.attribute, keyword)
            if declaring is not None
            else None
        )
        if found is not None:
            file, line, range_ = found
            return _Override(keyword, file, line, range_)
        source = getattr(written, "source", None)
        if not source:
            return None
        return _Override(keyword, Path(source[0]).as_posix(), int(source[1]), None)

    @staticmethod
    def _window_origin(chain: list[_Mount]) -> _Mount | None:
        """The mount whose ``window=`` decides the window, as ``model._scope`` walks outwards."""
        for mount in reversed(chain):
            root, window = mount.page.mount_overrides()
            if window is not None:
                return mount
            effective = root if root is not None else type(mount.page).root
            if effective is not None and effective.window is not None:
                return None
            if type(mount.page).window is not None:
                return None
        return None

    def effective(
        self, chain: list[_Mount], bound: Any, locator: Any, *, window: bool
    ) -> tuple[str | None, _Override | None, _Override | None]:
        """The effective window text and the mount keywords that shape this binding."""
        owner = chain[-1]
        root_override, window_override = owner.page.mount_overrides()
        if window:  # a window definition: the mount's window replaces the component's own
            if window_override is not None and bound.definition is type(owner.page).window:
                return None, self._keyword(owner, "window", window_override), None
            return None, None, None
        definition = bound.definition
        is_root = definition is root_override or definition is type(owner.page).root
        own_window = getattr(definition, "window", None)
        if own_window is not None and not is_root:
            return locator.window.describe() if locator.window is not None else None, None, None
        scope = scope_window(owner.page)
        text = scope.describe() if scope is not None else None
        root_written = (
            self._keyword(owner, "root", root_override) if root_override is not None else None
        )
        origin = self._window_origin(chain)
        window_written = (
            self._keyword(origin, "window", origin.page.mount_overrides()[1])
            if origin is not None
            else None
        )
        if root_written is not None:
            return text, root_written, window_written
        return text, window_written, None


@collector_paused()
def build_catalogue(loader: ModuleLoader, cfg: WtkConfig) -> Catalogue:
    """Import the project's pages and index every definition reachable from them.

    A definition is recorded once, however many paths reach it; each accessible path of each page
    gets its own binding carrying the locator, window and mount overrides in force at that path.
    """
    from wintestkit.discovery import discover
    from wintestkit.model import BoundWindow, Elements, kind_name
    from wintestkit.targets import TargetError

    catalogue = Catalogue()
    root = cfg.root.resolve()
    catalogue.revision = _source_revision(root)
    discovered = discover(root)
    ranges = {element.id: element.range for page in discovered.pages for element in page.elements}
    files = sorted({Path(page.file) for page in discovered.pages})
    placeholder = _Placeholder()  # never resolved: only used to build bound definitions
    mounted: set[type] = set()
    pages_by_file: dict[Path, dict[str, type]] = {}
    scopes = _Scopes(_MountIndex(discovered.pages))
    with runtime.config_scope(cfg):
        with loader.batch():
            for file in files:
                try:
                    pages_by_file[file] = dict(loader.pages_in(file))
                except TargetError as exc:
                    catalogue.errors.append({"file": file.as_posix(), "message": str(exc)})
        mounted = loader.mounted_components()
        for file, pages in pages_by_file.items():
            for page_name, page_class in pages.items():
                if page_class in mounted:
                    continue  # reached through the pages that mount it, under dotted paths
                page_id = f"{_relative(str(file), root)}::{page_name}"
                page = None
                for attribute in loader.element_names(page_class):
                    try:
                        if page is None:
                            page = page_class(placeholder)
                        chain, bound, mount_only = _bind(page, attribute)
                        definition = bound.definition
                        window = isinstance(bound, BoundWindow)
                        locator = bound.locator
                        window_text, override, window_override = scopes.effective(
                            chain, bound, locator, window=window
                        )
                        page_window = None if window else scope_window(chain[-1].page)
                    except Exception:  # a definition that cannot even be bound is not indexable
                        log.debug("skipping %s.%s", page_name, attribute, exc_info=True)
                        continue
                    owner = getattr(definition, "owner", None)
                    name = getattr(definition, "name", None)
                    source = getattr(definition, "source", None)
                    if owner is None or name is None or not source:
                        continue  # nothing declared to open (an undeclared window, say)
                    rel = _relative(source[0], root)
                    definition_id = f"{rel}::{owner.__qualname__}.{name}"
                    kind = (
                        "window"
                        if window
                        else "elements"
                        if isinstance(definition, Elements)
                        else "element"
                    )
                    if definition_id not in catalogue.definitions:
                        catalogue.definitions[definition_id] = _declaration(
                            definition_id,
                            f"{owner.__qualname__}.{name}",
                            kind,
                            definition,
                            Path(source[0]),
                            int(source[1]),
                            ranges.get(definition_id),
                            override=override if mount_only else None,
                        )
                    catalogue.bindings.append(
                        _Binding(
                            page_class=page_class,
                            attribute=attribute,
                            page_id=page_id,
                            page_path=f"{page_name}.{attribute}",
                            definition_id=definition_id,
                            kind=kind,
                            locator=locator.describe(kind_name(definition)),
                            window=window_text,
                            override=override,
                            window_override=window_override,
                            resolution_key=(
                                kind,
                                page_window,
                                locator,
                                type(definition),
                                getattr(definition, "validate", True),
                            ),
                            prefilter=prefilter(locator, window=window, paths=catalogue.paths),
                        )
                    )
    return catalogue


def _declaration(
    definition_id: str,
    qualname: str,
    kind: str,
    definition: Any,
    file_path: Path,
    line: int,
    range_: Any,
    *,
    override: _Override | None,
) -> _Declaration:
    """The record of one declaration.

    A root written only by a mount (``box = Box(root=Element(...))``) has no member to open: its
    declaration is the mount's ``root=`` keyword, which is also where its binding is edited.
    """
    if override is not None and override.keyword == "root":
        return _Declaration(
            definition_id,
            qualname,
            kind,
            type(definition).__name__,
            override.file,
            override.line,
            override.range,
        )
    return _Declaration(
        id=definition_id,
        qualname=qualname,
        kind=kind,
        element_type=None if isinstance(definition, Window) else type(definition).__name__,
        file=file_path.as_posix(),
        line=line,
        range=_range_dict(range_) if range_ is not None else None,
    )


def _source_revision(root: Path) -> str:
    """The fingerprint of the project's sources, or ``""`` when it cannot be read."""
    from wintestkit.inventory.build import source_revision

    try:
        return source_revision(root)
    except (OSError, ValueError):
        return ""


@lru_cache(maxsize=65536)
def _relative(file: str, root: Path) -> str:
    """``file`` relative to ``root`` (posix), or as it is outside it.

    Kept, because every binding asks it of its file and asking the disk where a file really is
    costs more than all the rest of a binding.
    """
    try:
        return Path(file).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return Path(file).as_posix()


# -- why a definition did not resolve --------------------------------------------------------------

_FAILURE_KINDS = {
    "not_found": "unresolved",
    "ambiguous": "ambiguous",
    "window_not_found": "window-unresolved",
    "within_failed": "root-unresolved",
    "index_out_of_range": "unresolved",
    "app_not_running": "unavailable",
}


def _bounded(text: str) -> str:
    """The first line of ``text``, cut to :data:`MAX_MESSAGE_CHARS`."""
    line = text.strip().split("\n", 1)[0].strip()
    return line if len(line) <= MAX_MESSAGE_CHARS else line[: MAX_MESSAGE_CHARS - 1] + "…"


@dataclass(frozen=True)
class Failure:
    """Why one definition did not resolve: a code, one bounded line and, when ambiguous, a count.

    ``kind`` is ``unresolved`` (nothing matched), ``ambiguous`` (more than one control matched),
    ``root-unresolved`` (the component's root, or another ``within`` scope, did not resolve),
    ``window-unresolved``, ``type-mismatch`` (a control matched but is not of the declared type),
    ``unavailable`` (the application, or a provider the definition needs, is not reachable) or
    ``error``. Only the first line of the engine's message is kept, and the text of an
    unexpected error is never kept at all.
    """

    kind: str
    message: str
    match_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind, "message": self.message}
        if self.match_count is not None:
            data["matchCount"] = self.match_count
        return data


def _failure(error: BaseException) -> Failure:
    if isinstance(error, LocatorError):
        diagnostic = error.diagnostic
        kind = _FAILURE_KINDS.get(diagnostic.kind, "unresolved")
        count = diagnostic.match_count if kind == "ambiguous" else None
        return Failure(kind, _bounded(str(error)), count)
    if isinstance(error, ElementTypeError):
        return Failure("type-mismatch", _bounded(str(error)))
    if isinstance(error, InspectorUnavailableError):
        return Failure("unavailable", _bounded(str(error)))
    if isinstance(error, WtkError):
        return Failure("error", _bounded(str(error)))
    return Failure("error", "The definition could not be resolved.")


def resolve_binding(app: Any, binding: _Binding) -> tuple[Any, ...]:
    """Every control ``binding`` resolves to now, with the engine's strict semantics.

    A single definition gives one control or raises (not found, ambiguous); a collection gives
    all its matches. Raises what resolving raises.
    """
    with quiet_diagnostics():
        _chain_to, bound, _mount_only = _bind(binding.page_class(app), binding.attribute)
        if binding.kind == "elements":
            return tuple(bound.resolve_all())
        return (bound.resolve_once(),)


@dataclass(frozen=True)
class CandidateMatch:
    """A definition whose own properties fit a node but that did not resolve to exactly it.

    ``reason`` is ``resolved-elsewhere`` (it resolved to other controls), ``pending`` (the time
    budget ended before it was resolved) or the kind of its :class:`Failure`. ``match`` has the
    shape of an entry of ``inspect.definitions`` (the shared declaration and the paths that reach
    it the same way). ``contains_node`` says, for ``ambiguous``, whether the node is among the
    matches.
    """

    reason: str
    match: dict[str, Any]
    failure: Failure | None = None
    resolved_count: int | None = None
    contains_node: bool | None = None
    #: The properties of the definition that the node satisfies (its evidence for fitting).
    fit: tuple[str, ...] = ()

    def order(self) -> tuple[Any, ...]:
        """The order candidates are listed in."""
        return (self.match["file"], self.match["line"], self.match["id"], self.reason)


@dataclass(frozen=True)
class Evaluation:
    """Everything the catalogue says about one node in the current state of the application.

    ``exact`` holds the definitions whose strict resolution is the node (the entries of
    ``inspect.definitions``); ``candidates`` those that fit its properties but did not. ``pending``
    counts the candidate bindings the time budget left unresolved: while it is above zero the
    answer is incomplete. ``cached`` is true when some resolution was served from the cache
    rather than made now; ``revision`` and ``epoch`` identify the state the answer is true of.

    ``common`` is only filled by :meth:`Coverage.evaluate_nodes`: the candidates that would fit
    any control and could not be told (pending, unavailable, failed). Nodes share the tuple.
    """

    exact: tuple[dict[str, Any], ...] = ()
    candidates: tuple[CandidateMatch, ...] = ()
    common: tuple[CandidateMatch, ...] = ()
    considered: int = 0
    total: int = 0
    pending: int = 0
    errors: tuple[dict[str, str], ...] = ()
    app_running: bool = True
    cached: bool = False
    cache_age: float | None = None
    revision: str = ""
    generation: int = 0
    epoch: str = ""
    resolutions: int = 0
    page_count: int = 0

    @property
    def complete(self) -> bool:
        """Every candidate was resolved and every page imported."""
        return self.pending == 0 and not self.errors and self.app_running


@dataclass(frozen=True)
class BatchEvaluation:
    """:class:`Evaluation` of many nodes against one state of the application.

    ``nodes`` follows the order of the nodes asked about. Its entries may share match
    dictionaries, so copy one before changing it.
    """

    nodes: tuple[Evaluation, ...] = ()
    total: int = 0
    errors: tuple[dict[str, str], ...] = ()
    app_running: bool = True
    revision: str = ""
    epoch: str = ""


@dataclass
class _Pass:
    """One evaluation of one or more controls: each definition is probed and listed only once."""

    deadline: float
    #: Resolution keys already resolved or probed.
    seen: set[Any] = field(default_factory=lambda: set[Any]())
    #: Projected matches, by the bindings they were built from.
    matches: dict[tuple[int, ...], dict[str, Any]] = field(
        default_factory=lambda: dict[tuple[int, ...], dict[str, Any]]()
    )
    #: The controls each ambiguous resolution key matches (``None``: they cannot be listed).
    listed: dict[Any, tuple[Any, ...] | None] = field(
        default_factory=lambda: dict[Any, tuple[Any, ...] | None]()
    )
    #: When the oldest resolution served from the cache was made.
    oldest: float | None = None


#: One control to evaluate: its runtime id, its properties and the live control.
_Node = tuple[str, "ElementInfo", Any]


class _Tally:
    """Collects what became of the bindings that may be one control (see :class:`Evaluation`)."""

    def __init__(self) -> None:
        self.exact: dict[Any, list[_Binding]] = {}
        self.other: dict[Any, tuple[str, list[_Binding], Failure | None, int | None]] = {}
        self.contains: dict[Any, bool | None] = {}
        self.pending = 0

    def hit(self, binding: _Binding) -> None:
        self.exact.setdefault(binding.group_key, []).append(binding)

    def miss(
        self, binding: _Binding, reason: str, failure: Failure | None, count: int | None
    ) -> Any:
        slot = (binding.group_key, reason)
        self.other.setdefault(slot, (reason, [], failure, count))[1].append(binding)
        self.pending += reason == "pending"
        return slot


class Coverage:
    """Answers "which definitions resolve to this node?" with a shared resolution cache."""

    def __init__(self, loader: ModuleLoader, cfg: WtkConfig) -> None:
        self.loader = loader
        self.cfg = cfg
        self.catalogue: Catalogue | None = None
        self._generation = -1
        self._epoch: tuple[Any, ...] | None = None
        self._resolved: dict[Any, frozenset[str]] = {}
        #: The controls (a few) behind each resolution, to notice one that no longer exists.
        self._elements: dict[Any, tuple[Any, ...]] = {}
        #: The keys resolved since the current :meth:`evaluate` call started.
        self._made: set[Any] = set()
        #: Why a resolution found nothing, by resolution key.
        self._failures: dict[Any, Failure] = {}
        self._resolved_at: dict[Any, float] = {}
        self._probed: dict[Any, float] = {}
        #: The WPF property values of the controls :meth:`covered_nodes` was asked about.
        self._facts: dict[str, Facts] = {}
        #: What a :meth:`definitions_of` that ran out of time has resolved, and for which control.
        self._unfinished: tuple[str, set[Any]] | None = None
        #: Incremented whenever resolutions are discarded; part of the state a result is true of.
        self._resolution_generation = 0

    # -- freshness ------------------------------------------------------------------------------

    def invalidate(self) -> None:
        """Forget every resolution (the UI changed, the application navigated or was refreshed).

        The catalogue is kept; it only depends on the project's files.
        """
        self._forget()
        self._epoch = None

    def _forget(self) -> None:
        self._resolved.clear()
        self._elements.clear()
        self._failures.clear()
        self._resolved_at.clear()
        self._probed.clear()
        self._facts.clear()
        self._unfinished = None
        self._resolution_generation += 1

    def _ensure_fresh(self, app: Any, *, sources: bool = False) -> None:
        """Rebuild what the project's files or the running application made out of date.

        ``sources`` also compares the files' fingerprint with the catalogue's, which stats every
        file; the editor's hot paths leave it off and rely on the loader's own throttled scan.
        """
        self.loader.refresh()
        if sources and self.catalogue is not None:
            from wintestkit.inventory.build import source_revision

            try:
                changed = bool(self.catalogue.revision) and (
                    source_revision(self.cfg.root.resolve()) != self.catalogue.revision
                )
            except (OSError, ValueError):
                changed = False
            if changed:
                self.loader.refresh(force=True)
                self._generation = -1  # rebuild below even if the loader saw nothing new
        if self.catalogue is None or self._generation != self.loader.generation:
            self._generation = self.loader.generation
            self.catalogue = build_catalogue(self.loader, self.cfg)
            self._forget()
        epoch = self._ui_epoch(app) if app is not None else None
        if epoch != self._epoch:
            self._epoch = epoch
            self._forget()

    @staticmethod
    def _ui_epoch(app: Any) -> tuple[Any, ...]:
        """What invalidates resolutions on its own: other processes (or the same pid, restarted)
        or other (real) windows."""
        pids = tuple(sorted(app.pids))
        windows = frozenset(
            hwnd
            for hwnd in win32.top_level_windows(set(pids))
            if win32.window_class_name(hwnd) not in _TRANSIENT_WINDOW_CLASSES
        )
        starts = tuple(win32.process_creation_time(pid) for pid in pids)
        return pids, windows, starts

    def epoch_token(self) -> str:
        """A short text that changes whenever the resolutions are discarded or the epoch moves."""
        digest = hashlib.sha1(repr(self._epoch).encode(), usedforsecurity=False).hexdigest()
        return f"{self._resolution_generation}.{digest[:8]}"

    def _usable(self, key: Any, *, force: bool = False, misses_expire: bool = False) -> bool:
        """Whether the cached resolution of ``key`` may still be used.

        A resolution holds the controls it found. When one of them no longer exists the UI was
        rebuilt under an unchanged epoch (a control replaced inside the same window), so every
        resolution is dropped. Probing costs a call per control, so it is repeated at most once per
        :data:`PROBE_INTERVAL` per resolution unless ``force`` is set.

        A resolution that found nothing holds no control to probe: with ``misses_expire`` (a query
        about one control, which may have just appeared) it is only trusted for that interval.
        """
        if key not in self._resolved:
            return False
        now = time.monotonic()
        age = time.time() - self._resolved_at.get(key, 0.0)
        if misses_expire and not self._resolved[key] and age >= PROBE_INTERVAL:
            return False
        if not force and now - self._probed.get(key, 0.0) < PROBE_INTERVAL:
            return True
        self._probed[key] = now
        for element in self._elements.get(key, ()):
            try:
                alive = bool(element.is_alive())
            except Exception:
                alive = False
            if not alive:
                self._forget()
                return False
        return True

    # -- resolution -----------------------------------------------------------------------------

    def _resolve(self, app: Any, binding: _Binding) -> frozenset[str]:
        """The runtime ids ``binding`` resolves to now (empty when it does not resolve).

        What it found, or why it found nothing, is remembered under the binding's resolution key.
        """
        key = binding.resolution_key
        self._failures.pop(key, None)
        self._elements.pop(key, None)
        try:
            found = resolve_binding(app, binding)
            self._elements[key] = found[:TRACKED_ELEMENTS]
            return frozenset(element.runtime_id for element in found)
        except WtkError as error:
            self._failures[key] = _failure(error)
            return frozenset()
        except Exception as error:
            log.debug("could not resolve %s", binding.page_path, exc_info=True)
            self._failures[key] = _failure(error)
            return frozenset()

    def _ids(self, app: Any, binding: _Binding, *, misses_expire: bool = False) -> frozenset[str]:
        key = binding.resolution_key
        if not self._usable(key, misses_expire=misses_expire):
            self._resolved[key] = self._resolve(app, binding)
            self._made.add(key)
            self._resolved_at[key] = time.time()
            self._probed[key] = time.monotonic()
        return self._resolved[key]

    # -- queries --------------------------------------------------------------------------------

    def _asks(self, nodes: int) -> bool:
        """Whether to ask each of ``nodes`` controls for its own WPF property values.

        A definition that asks for one costs a search of the whole window unless the controls'
        own values rule it out, and reading those costs a request for every few controls.
        """
        assert self.catalogue is not None
        limit = nodes / READS_PER_SEARCH
        unresolved: set[Any] = set()
        for binding in self.catalogue.index.managed():
            if binding.resolution_key not in self._resolved:
                unresolved.add(binding.resolution_key)
                if len(unresolved) > limit:
                    return True
        return False

    @staticmethod
    def _kinds(info: ElementInfo) -> tuple[str, ...]:
        # A window definition can only resolve to a top-level window.
        return (
            ("element", "elements", "window")
            if info.control_type == "Window"
            else (
                "element",
                "elements",
            )
        )

    def definitions_of(
        self,
        app: Any,
        node_id: str,
        info: ElementInfo,
        *,
        node: Any = None,
        max_seconds: float = DEFAULT_DEFINITIONS_SECONDS,
    ) -> dict[str, Any]:
        """Every definition that resolves to exactly ``node_id`` in the current epoch.

        Only the bindings whose own resolution is the node are projected. Paths join one match only
        when they reach the same declaration with the same effective scope and locator, so a
        match's ``locator`` is true of every path it lists.

        ``node`` is the live control, whose own values rule most definitions out. No definition is
        resolved after ``max_seconds``: ``pending`` counts the ones left, and asking again for the
        same control goes on from there.
        """
        with runtime.config_scope(self.cfg):
            snapshot = _SnapshotApp(app) if app is not None else None
            self._ensure_fresh(snapshot)
            assert self.catalogue is not None
            catalogue = self.catalogue
            grouped: dict[tuple[Any, ...], list[_Binding]] = {}
            pending: set[Any] = set()
            if app is not None:
                deadline = time.monotonic() + max_seconds
                resumed = self._unfinished is not None and self._unfinished[0] == node_id
                settled = self._unfinished[1] if resumed and self._unfinished else set[Any]()
                facts = self._facts_of(info, node, deadline)
                with shared_missing_scopes():
                    for binding in catalogue.index.possible(info, self._kinds(info), facts):
                        key = binding.resolution_key
                        if key not in settled or key not in self._resolved:
                            if key in pending:
                                continue
                            if not self._usable(key, misses_expire=True):
                                if time.monotonic() >= deadline:
                                    pending.add(key)
                                    continue
                                self._ids(snapshot, binding, misses_expire=True)
                            settled.add(key)
                        if node_id in self._resolved[key]:
                            grouped.setdefault(binding.group_key, []).append(binding)
                self._unfinished = (node_id, settled) if pending else None
            matches = [
                self._match(catalogue.definitions[members[0].definition_id], members)
                for members in grouped.values()
            ]
            return {
                "definitions": sorted(matches, key=lambda m: (m["file"], m["line"], m["id"])),
                "errors": catalogue.errors,
                "pageCount": catalogue.page_count,
                "appRunning": app is not None,
                "pending": len(pending),
            }

    def _facts_of(self, info: ElementInfo, node: Any, deadline: float) -> Facts:
        assert self.catalogue is not None
        return read_facts([(info, node)], self.catalogue.paths, deadline)[0]

    def evaluate(
        self,
        app: Any,
        node_id: str,
        info: ElementInfo,
        *,
        node: Any = None,
        fresh: bool = False,
        max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    ) -> Evaluation:
        """What the catalogue says about one node: exact matches and why the others did not match.

        The node is described by its runtime id (``node_id``), its properties (``info``) and, when
        the caller has it, the live control (``node``: a peerless WPF object is recognised by
        identity, not by id text). Resolutions are made now (``fresh``) or taken from the cache
        when they are still trustworthy: the epoch is unchanged, the sources are unchanged and
        every control a cached resolution found still exists. Nothing is resolved after
        ``max_seconds``; those candidates are reported ``pending`` and the answer is incomplete.
        """
        with runtime.config_scope(self.cfg):
            snapshot = _SnapshotApp(app) if app is not None else None
            self._ensure_fresh(snapshot, sources=True)
            assert self.catalogue is not None
            catalogue = self.catalogue
            if app is None:
                return Evaluation(
                    total=len(catalogue.bindings),
                    errors=tuple(catalogue.errors),
                    app_running=False,
                    revision=catalogue.revision,
                    generation=self._generation,
                    epoch=self.epoch_token(),
                    page_count=catalogue.page_count,
                )
            if fresh:
                self._forget()
            self._made.clear()
            mark = self._resolution_generation

            facts = self._facts_of(info, node, time.monotonic() + max_seconds)
            possible = catalogue.index.possible(info, self._kinds(info), facts)

            def scan() -> Evaluation:
                run = _Pass(time.monotonic() + max_seconds)
                with shared_missing_scopes():
                    tally = self._scan(snapshot, node_id, node, possible, run)
                return self._evaluation(tally, len(possible), run)

            result = scan()
            if self._resolution_generation != mark:
                # A control vanished while the scan used the cache: the first pass mixed old and
                # new resolutions, so make the second from scratch.
                result = scan()
            return result

    def evaluate_nodes(
        self,
        app: Any,
        nodes: Sequence[tuple[str, ElementInfo, Any]],
        *,
        fresh: bool = False,
        max_seconds: float = DEFAULT_EVALUATE_SECONDS,
    ) -> BatchEvaluation:
        """What the catalogue says about each of ``nodes`` (runtime id, properties, control).

        Each definition is resolved at most once for the whole batch and nothing is resolved after
        ``max_seconds``: a node with an unresolved candidate reports it ``pending``. The budget
        covers resolving, not importing the pages.
        """
        with runtime.config_scope(self.cfg):
            snapshot = _SnapshotApp(app) if app is not None else None
            self._ensure_fresh(snapshot, sources=True)
            assert self.catalogue is not None
            catalogue = self.catalogue
            if app is None:
                return BatchEvaluation(
                    total=len(catalogue.bindings),
                    errors=tuple(catalogue.errors),
                    app_running=False,
                    revision=catalogue.revision,
                    epoch=self.epoch_token(),
                )
            if fresh:
                self._forget()

            def scan_all() -> tuple[Evaluation, ...]:
                self._made.clear()
                run = _Pass(time.monotonic() + max_seconds)
                with shared_missing_scopes():
                    return self._scan_all(snapshot, nodes, run)

            mark = self._resolution_generation
            found = scan_all()
            if self._resolution_generation != mark:
                found = scan_all()  # a control vanished during the first pass, as in evaluate
            return BatchEvaluation(
                nodes=found,
                total=len(catalogue.bindings),
                errors=tuple(catalogue.errors),
                revision=catalogue.revision,
                epoch=self.epoch_token(),
            )

    def _settle(self, app: Any, binding: _Binding, run: _Pass) -> bool:
        """Resolve ``binding`` unless that is still known; ``False`` when no time is left to."""
        key = binding.resolution_key
        if key in run.seen and key in self._resolved:
            return True  # resolved or probed earlier in this pass
        if self._usable(key, force=True, misses_expire=True):
            stamp = self._resolved_at.get(key)
            if stamp is not None and key not in self._made:
                run.oldest = stamp if run.oldest is None else min(run.oldest, stamp)
        elif time.monotonic() >= run.deadline:
            return False
        else:
            self._resolved.pop(key, None)  # an expired miss is resolved again
            self._ids(app, binding)
        run.seen.add(key)
        return True

    def _outcome(self, key: Any) -> tuple[str, Failure | None, int | None]:
        """What a resolution says about a control it did not find: reason, failure and count."""
        ids = self._resolved[key]
        failure = self._failures.get(key)
        if ids:
            return "resolved-elsewhere", None, len(ids)
        if failure is not None:
            return failure.kind, failure, failure.match_count
        return "unresolved", None, None

    def _matched(self, app: Any, binding: _Binding, run: _Pass) -> tuple[Any, ...] | None:
        """The controls an ambiguous definition matches, listed once in a pass."""
        key = binding.resolution_key
        if key not in run.listed:
            run.listed[key] = self._ambiguous_matches(app, binding)
        return run.listed[key]

    def _scan(
        self, app: Any, node_id: str, node: Any, bindings: Iterable[_Binding], run: _Pass
    ) -> _Tally:
        """What became of each of ``bindings`` for one control."""
        tally = _Tally()
        for binding in bindings:
            if not self._settle(app, binding, run):
                tally.miss(binding, "pending", None, None)
                continue
            key = binding.resolution_key
            if self._is_node(key, node_id, node):
                tally.hit(binding)
                continue
            reason, failure, count = self._outcome(key)
            slot = tally.miss(binding, reason, failure, count)
            if reason == "ambiguous" and slot not in tally.contains:
                found = self._matched(app, binding, run)
                tally.contains[slot] = self._contains(found, node_id, node)
        return tally

    def _scan_all(self, app: Any, nodes: Sequence[_Node], run: _Pass) -> tuple[Evaluation, ...]:
        """:meth:`_scan` for many controls, without comparing each of them with each definition.

        A control meets only the definitions its own values speak for. The others fit every
        control alike: each is resolved once and handed to the controls it found.
        """
        assert self.catalogue is not None
        index = self.catalogue.index
        asks = self._asks(len(nodes))
        asked = [(info, node if asks else None) for _, info, node in nodes]
        facts = read_facts(asked, self.catalogue.paths, run.deadline)
        tallies: list[_Tally] = []
        considered: list[int] = []
        alike: dict[tuple[tuple[str, ...], frozenset[str]], list[int]] = {}
        for place, ((node_id, info, node), known) in enumerate(zip(nodes, facts, strict=True)):
            kinds = self._kinds(info)
            told = index.told(info, kinds, known)
            tallies.append(self._scan(app, node_id, node, told, run))
            considered.append(len(told))
            alike.setdefault((kinds, index.unknown(known)), []).append(place)
        common: list[tuple[CandidateMatch, ...]] = [()] * len(nodes)
        for (kinds, unknown), places in alike.items():
            untold = index.untold(kinds, unknown)
            shared = self._scan_alike(app, untold, _Places(nodes, places), tallies, run)
            candidates = self._candidates(shared, run)
            for place in places:
                common[place] = candidates
                considered[place] += len(untold)
                tallies[place].pending += shared.pending
        return tuple(
            self._evaluation(tally, count, run, common=candidates)
            for tally, count, candidates in zip(tallies, considered, common, strict=True)
        )

    def _scan_alike(
        self,
        app: Any,
        bindings: Iterable[_Binding],
        places: _Places,
        tallies: Sequence[_Tally],
        run: _Pass,
    ) -> _Tally:
        """Resolve definitions that fit every control and note them at the ones they found.

        Returns what is worth knowing at all the others: that a definition could not be told.
        """
        shared = _Tally()
        for binding in bindings:
            if not self._settle(app, binding, run):
                shared.miss(binding, "pending", None, None)
                continue
            key = binding.resolution_key
            hits = places.of(self._resolved[key], self._elements.get(key, ()))
            for place in hits:
                tallies[place].hit(binding)
            reason, failure, count = self._outcome(key)
            if reason in ("unavailable", "error"):
                shared.miss(binding, reason, failure, count)
            elif reason == "ambiguous":
                found = self._matched(app, binding, run)
                if found is None:
                    shared.contains[shared.miss(binding, reason, failure, count)] = None
                    continue
                for place in places.of((element.runtime_id for element in found), found):
                    slot = tallies[place].miss(binding, reason, failure, count)
                    tallies[place].contains[slot] = True
        return shared

    def _candidates(self, tally: _Tally, run: _Pass) -> tuple[CandidateMatch, ...]:
        return tuple(
            sorted(
                (
                    CandidateMatch(
                        reason,
                        self._projected(members, run),
                        failure,
                        count if reason == "resolved-elsewhere" else None,
                        tally.contains.get(slot),
                        members[0].prefilter.fit(),
                    )
                    for slot, (reason, members, failure, count) in tally.other.items()
                ),
                key=CandidateMatch.order,
            )
        )

    def _projected(self, members: list[_Binding], run: _Pass) -> dict[str, Any]:
        assert self.catalogue is not None
        built = tuple(id(member) for member in members)
        if built not in run.matches:
            declaration = self.catalogue.definitions[members[0].definition_id]
            run.matches[built] = self._match(declaration, members)
        return run.matches[built]

    def _evaluation(
        self,
        tally: _Tally,
        considered: int,
        run: _Pass,
        *,
        common: tuple[CandidateMatch, ...] = (),
    ) -> Evaluation:
        assert self.catalogue is not None
        catalogue = self.catalogue
        exact = sorted(
            (self._projected(members, run) for members in tally.exact.values()),
            key=lambda m: (m["file"], m["line"], m["id"]),
        )
        return Evaluation(
            exact=tuple(exact),
            candidates=self._candidates(tally, run),
            common=common,
            considered=considered,
            total=len(catalogue.bindings),
            pending=tally.pending,
            errors=tuple(catalogue.errors),
            app_running=True,
            cached=run.oldest is not None,
            cache_age=None if run.oldest is None else max(0.0, time.time() - run.oldest),
            revision=catalogue.revision,
            generation=self._generation,
            epoch=self.epoch_token(),
            resolutions=len(self._resolved),
            page_count=catalogue.page_count,
        )

    def _is_node(self, key: Any, node_id: str, node: Any) -> bool:
        """Whether the resolution under ``key`` is the node (by id, or by identity for a WPF
        object, whose id text depends on how the object was handed out)."""
        if node_id in self._resolved[key]:
            return True
        if node is None:
            return False
        from wintestkit.backends.element import WpfElement

        if not isinstance(node, WpfElement):
            return False
        for element in self._elements.get(key, ()):
            try:
                if element.same_as(node):
                    return True
            except Exception:
                log.debug("could not compare a resolved control", exc_info=True)
        return False

    def _ambiguous_matches(self, app: Any, binding: _Binding) -> tuple[Any, ...] | None:
        """The controls an ambiguous definition matches; ``None`` when they cannot be listed."""
        from wintestkit.engine.resolve import Scope, resolve_all

        try:
            with quiet_diagnostics():
                chain, bound, _mount_only = _bind(binding.page_class(app), binding.attribute)
                scope = Scope(app, scope_window(chain[-1].page))
                return tuple(resolve_all(scope, bound.locator))
        except Exception:
            log.debug("could not list the matches of %s", binding.page_path, exc_info=True)
            return None

    @staticmethod
    def _contains(found: tuple[Any, ...] | None, node_id: str, node: Any) -> bool | None:
        """Whether the node is among the controls ``found`` (``None``: unknown)."""
        if found is None:
            return None
        from wintestkit.backends.element import WpfElement

        for element in found:
            if element.runtime_id == node_id:
                return True
            if isinstance(node, WpfElement):
                try:
                    if element.same_as(node):
                        return True
                except Exception:
                    log.debug("could not compare a matched control", exc_info=True)
        return False

    def known_paths(self) -> frozenset[tuple[str, str]]:
        """The ``(page id, path)`` of every binding the runtime catalogue holds."""
        if self.catalogue is None:
            return frozenset()
        return frozenset(
            (binding.page_id, binding.attribute) for binding in self.catalogue.bindings
        )

    @staticmethod
    def _match(declaration: _Declaration, members: list[_Binding]) -> dict[str, Any]:
        """One match: the shared declaration and the bindings that reach it the same way."""
        first = members[0]
        data: dict[str, Any] = {
            "id": declaration.id,
            "qualname": declaration.qualname,
            "kind": declaration.kind,
            "locator": first.locator,
            "file": declaration.file,
            "line": declaration.line,
            "pages": [binding.page_path for binding in members[:MAX_PAGES_LISTED]],
            "pageCount": len(members),
            "bindings": [binding.to_dict() for binding in members[:MAX_BINDINGS_LISTED]],
            "bindingsTruncated": len(members) > MAX_BINDINGS_LISTED,
        }
        _put_scope(data, first.window, first.override, first.window_override)
        if declaration.element_type:
            data["elementType"] = declaration.element_type
        if declaration.range is not None:
            data["range"] = declaration.range
        return data

    def covered_nodes(
        self,
        app: Any,
        nodes: dict[str, ElementInfo],
        budget: float = DEFAULT_BUDGET_SECONDS,
        *,
        elements: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """For each node id, how many definitions resolve to it, resolving as little as possible.

        ``count`` is the distinct declarations and ``bindingCount`` the accessible paths whose own
        resolution is the node; a path that resolves elsewhere is not counted. ``elements`` holds
        the live controls, whose own values rule most definitions out.

        Stops starting new resolutions once ``budget`` seconds are spent; the node ids it could
        not finish are returned as ``pending`` so the caller can ask again.
        """
        with runtime.config_scope(self.cfg):
            snapshot = _SnapshotApp(app) if app is not None else None
            self._ensure_fresh(snapshot)
            # The budget covers resolving definitions, not importing the pages to index them.
            deadline = time.monotonic() + budget
            assert self.catalogue is not None
            index = self.catalogue.index
            hits: dict[str, list[_Binding]] = {}
            pending: dict[str, None] = {}
            alike: dict[tuple[tuple[str, ...], frozenset[str]], list[str]] = {}

            def ids(binding: _Binding) -> frozenset[str] | None:
                key = binding.resolution_key
                if not self._usable(key):
                    if time.monotonic() >= deadline:
                        return None
                    self._ids(snapshot, binding)
                return self._resolved[key]

            new = [node_id for node_id in nodes if node_id not in self._facts]
            if new and self._asks(len(new)):
                live = elements or {}
                asked = [(nodes[node_id], live.get(node_id)) for node_id in new]
                facts_read = read_facts(asked, index.paths, deadline)
                in_time = time.monotonic() < deadline
                self._facts.update(
                    (node_id, facts)
                    for node_id, facts in zip(new, facts_read, strict=True)
                    if facts or in_time  # the others are asked next time
                )
            with shared_missing_scopes():
                for node_id, info in nodes.items():
                    kinds = self._kinds(info)
                    facts = self._facts.get(node_id, {})
                    for binding in index.told(info, kinds, facts):
                        found = ids(binding)
                        if found is None:
                            pending[node_id] = None
                        elif node_id in found:
                            hits.setdefault(node_id, []).append(binding)
                    alike.setdefault((kinds, index.unknown(facts)), []).append(node_id)
                # The rest fit every control alike: each is resolved once for all of them.
                for (kinds, unknown), node_ids in alike.items():
                    wanted = set(node_ids)
                    for binding in index.untold(kinds, unknown):
                        found = ids(binding)
                        if found is None:
                            pending.update(dict.fromkeys(node_ids))
                            continue
                        for node_id in found & wanted:
                            hits.setdefault(node_id, []).append(binding)
            covered: dict[str, Any] = {}
            for node_id in nodes:
                if node_id not in hits:
                    continue
                bindings = sorted(hits[node_id], key=index.order)
                covered[node_id] = {
                    "count": len({binding.definition_id for binding in bindings}),
                    "bindingCount": len(bindings),
                    "first": self.catalogue.definitions[bindings[0].definition_id].qualname,
                }
            return {"covered": covered, "pending": [node for node in nodes if node in pending]}


class _Places:
    """Finds the places in a list of controls that a resolution reached."""

    def __init__(self, nodes: Sequence[_Node], places: Iterable[int]) -> None:
        from wintestkit.backends.element import WpfElement

        self._by_id: dict[str, list[int]] = {}
        #: A WPF object is recognised by identity: its id text depends on how it was handed out.
        self._by_object: dict[Any, list[int]] = {}
        for place in places:
            node_id, _info, node = nodes[place]
            self._by_id.setdefault(node_id, []).append(place)
            if isinstance(node, WpfElement):
                self._by_object.setdefault(node.identity, []).append(place)

    def of(self, ids: Iterable[str], elements: Iterable[Any]) -> list[int]:
        found = {place for one in ids for place in self._by_id.get(one, ())}
        if self._by_object:
            for element in elements:
                found.update(self._by_object.get(getattr(element, "identity", None), ()))
        return sorted(found)


# Popup/helper windows that come and go with tooltips and menus must not invalidate resolutions.
_TRANSIENT_WINDOW_CLASSES = frozenset(
    {"Xaml_WindowedPopupClass", "Microsoft.UI.Content.PopupWindowSiteBridge", "tooltips_class32"}
)
