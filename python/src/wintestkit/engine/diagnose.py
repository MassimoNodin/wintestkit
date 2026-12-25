"""Resolution diagnostics: explain why a locator matched zero or several elements."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any, Literal

from wintestkit.backends.element import TargetElement, WpfElement
from wintestkit.engine import relocate
from wintestkit.engine.locator import (
    Locator,
    WindowLocator,
    describe_matcher,
    expand_alternatives,
    match_value,
)
from wintestkit.engine.query import relaxed_descendants
from wintestkit.uia.element import ElementInfo, UIAElement

if TYPE_CHECKING:
    from wintestkit.app import App

DiagnosticKind = Literal[
    "not_found",
    "ambiguous",
    "window_not_found",
    "within_failed",
    "index_out_of_range",
    "app_not_running",
]

MAX_CANDIDATES = 5
MAX_RELOCATIONS = 5

_quiet: ContextVar[bool] = ContextVar("wintestkit_quiet_diagnostics", default=False)


def diagnostics_are_quiet() -> bool:
    __tracebackhide__ = True
    return _quiet.get()


@contextmanager
def quiet_diagnostics() -> Generator[None]:
    """Skip the expensive "closest candidates" scans of not-found diagnostics.

    For callers that only need to know whether a locator resolves (not why it does not), so a miss
    costs one search instead of one search plus a scan of every control in the window.
    """
    __tracebackhide__ = True
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


_listed: ContextVar[int] = ContextVar("wintestkit_listed_matches", default=MAX_CANDIDATES)


@contextmanager
def listing_matches(limit: int) -> Generator[None]:
    """List up to ``limit`` of the elements an ambiguous locator matches, not only the first."""
    __tracebackhide__ = True
    token = _listed.set(max(MAX_CANDIDATES, limit))
    try:
        yield
    finally:
        _listed.reset(token)


@dataclass
class _Comparisons:
    """The elements that missing ones were compared with, and what was read of them."""

    elements: dict[tuple[Any, ...], list[TargetElement]]
    #: By ``id``; the element is held so that its id stays its own.
    infos: dict[int, tuple[TargetElement, ElementInfo | None]]


_comparisons: ContextVar[_Comparisons | None] = ContextVar("wintestkit_comparisons", default=None)


@contextmanager
def shared_comparisons() -> Generator[None]:
    """Read the elements that a missing one is compared with once for all of a page check.

    Every element missing from the same window is compared with the same elements. Reading them
    takes far longer than comparing them.
    """
    __tracebackhide__ = True
    token = _comparisons.set(_Comparisons({}, {}))
    try:
        yield
    finally:
        _comparisons.reset(token)


def compared_elements(
    key: tuple[Any, ...], find: Callable[[], list[TargetElement]]
) -> list[TargetElement]:
    """The elements ``find`` gives, searched once per ``key`` within ``shared_comparisons``."""
    __tracebackhide__ = True
    shared = _comparisons.get()
    if shared is None:
        return find()
    if key not in shared.elements:
        shared.elements[key] = find()
    return shared.elements[key]


@dataclass(frozen=True)
class Mismatch:
    """One locator property that a candidate does not satisfy (display strings)."""

    property: str
    expected: str
    actual: str

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        return {"property": self.property, "expected": self.expected, "actual": self.actual}

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Mismatch:
        __tracebackhide__ = True
        return cls(d["property"], d["expected"], d["actual"])


@dataclass
class _PathBudget:
    deadline: float | None = None


@dataclass(frozen=True)
class Candidate:
    """An element that is close to (or matches) the locator."""

    info: ElementInfo
    score: int
    mismatches: tuple[Mismatch, ...]
    path: str | None = None
    _element: TargetElement | None = field(default=None, compare=False, repr=False)
    _budget: _PathBudget | None = field(default=None, compare=False, repr=False)

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        if self._element is not None and self._budget is not None:
            if self._budget.deadline is None:
                self._budget.deadline = relocate.new_deadline()
            path = relocate.candidate_path(self._element, self._budget.deadline)
            object.__setattr__(self, "path", path)
            object.__setattr__(self, "_element", None)
        result: dict[str, Any] = {
            "info": self.info.to_dict(),
            "score": self.score,
            "mismatches": [m.to_dict() for m in self.mismatches],
        }
        if self.path is not None:
            result["path"] = self.path
        return result

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Candidate:
        __tracebackhide__ = True
        return cls(
            ElementInfo.from_dict(d["info"]),
            d["score"],
            tuple(Mismatch.from_dict(m) for m in d["mismatches"]),
            d.get("path"),
        )

    def format(self, position: int) -> str:
        __tracebackhide__ = True
        info = self.info
        text = f"  {position}. {info.short() or '<unnamed element>'}"
        if info.class_name:
            text += f" [class={info.class_name}]"
        if info.rect is not None:
            r = info.rect
            text += f" at ({r.left},{r.top} {r.width}x{r.height})"
        if self.mismatches:
            details = "; ".join(
                f"{m.property}: expected {m.expected}, got {m.actual}" for m in self.mismatches
            )
            text += f" — {details}"
        return text


@dataclass(frozen=True)
class PageLocation:
    name: str
    file: str
    line: int

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        return {"name": self.name, "file": self.file, "line": self.line}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PageLocation:
        __tracebackhide__ = True
        return cls(data["name"], data["file"], data["line"])


@dataclass(frozen=True)
class Move:
    kind: Literal["element", "mount"]
    attribute: str
    owner: str
    file: str
    line: int
    end_line: int

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        return {
            "kind": self.kind,
            "attribute": self.attribute,
            "owner": self.owner,
            "file": self.file,
            "line": self.line,
            "endLine": self.end_line,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Move:
        __tracebackhide__ = True
        return cls(
            data["kind"],
            data["attribute"],
            data["owner"],
            data["file"],
            data["line"],
            data["endLine"],
        )


@dataclass(frozen=True)
class Relocation:
    """Where an element (or the root of its component) was found instead.

    ``same_window`` is true for a match in the window the element is declared for (it sits under a
    different container); otherwise the match is in another window and ``path`` starts with it.
    """

    kind: Literal["element", "component_root"]
    target: str
    window: str
    path: str
    same_window: bool = False
    page: PageLocation | None = None

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        data: dict[str, Any] = {
            "kind": self.kind,
            "target": self.target,
            "window": self.window,
            "path": self.path,
        }
        if self.same_window:
            data["sameWindow"] = True
        if self.page is not None:
            data["page"] = self.page.to_dict()
        return data

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Relocation:
        __tracebackhide__ = True
        return cls(
            d["kind"],
            d["target"],
            d["window"],
            d["path"],
            bool(d.get("sameWindow", False)),
            PageLocation.from_dict(d["page"]) if d.get("page") else None,
        )


@dataclass(frozen=True)
class Diagnostic:
    """Structured explanation of a failed resolution (mirrors the protocol ``Diagnostic``)."""

    kind: DiagnosticKind
    message: str
    locator: str
    searched_in: str
    match_count: int
    candidates: tuple[Candidate, ...] = ()
    within: Diagnostic | None = None
    relocations: tuple[Relocation, ...] = ()
    hint: str | None = None
    declared: str | None = None
    move: Move | None = None
    #: The first sentence when more is known than "couldn't find it"; ``{target}`` is the element.
    headline: str | None = field(default=None, compare=False)
    #: Waiting longer can't help once the lookup has failed like this for so many seconds.
    settled_after: float | None = field(default=None, compare=False)

    def to_dict(self) -> dict[str, Any]:
        __tracebackhide__ = True
        data: dict[str, Any] = {
            "kind": self.kind,
            "message": self.message,
            "locator": self.locator,
            "searchedIn": self.searched_in,
            "matchCount": self.match_count,
            "candidates": [c.to_dict() for c in self.candidates[: _listed.get()]],
        }
        if self.within is not None:
            data["within"] = self.within.to_dict()
        if self.relocations:
            data["relocations"] = [r.to_dict() for r in self.relocations[:MAX_RELOCATIONS]]
        if self.hint is not None:
            data["hint"] = self.hint
        if self.declared is not None:
            data["declared"] = self.declared
        if self.move is not None:
            data["move"] = self.move.to_dict()
        return data

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> Diagnostic:
        __tracebackhide__ = True
        return cls(
            kind=d["kind"],
            message=d["message"],
            locator=d["locator"],
            searched_in=d["searchedIn"],
            match_count=d["matchCount"],
            candidates=tuple(Candidate.from_dict(c) for c in d["candidates"]),
            within=cls.from_dict(d["within"]) if d.get("within") else None,
            relocations=tuple(Relocation.from_dict(r) for r in d.get("relocations", ())),
            hint=d.get("hint"),
            declared=d.get("declared"),
            move=Move.from_dict(d["move"]) if d.get("move") else None,
        )

    def relocation_lines(self) -> list[str]:
        """The "found elsewhere" explanation (empty unless a relocation search found something)."""
        __tracebackhide__ = True
        if not self.relocations:
            return [f"  hint: {self.hint}"] if self.hint else []
        lines: list[str] = []
        roots: dict[str, list[str]] = {}
        for found in self.relocations:
            if found.kind == "element" and found.same_window:
                lines.append(
                    f"  → found in the same window under a different container: {found.path}"
                )
            elif found.kind == "element":
                suffix = (
                    f" (the {found.page.name} page describes that window)" if found.page else ""
                )
                lines.append(f"  → found in another window: {found.path}{suffix}")
            else:
                suffix = (
                    f" (the {found.page.name} page describes that window)" if found.page else ""
                )
                roots.setdefault(found.target, []).append(found.window + suffix)
        for target, windows in roots.items():
            where = ", ".join(dict.fromkeys(windows))
            lines.append(f"  → the component root {target} was found in: {where}")
        if self.hint:
            lines.append(f"  hint: {self.hint}")
        if self.declared:
            lines.append(f"  declared: {self.declared}")
        return lines

    def format(self) -> str:
        """Multi-line human-readable text for the CLI, pytest failures and the editor."""
        __tracebackhide__ = True
        lines = [self.message, f"  Locator: {self.locator}", f"  Searched in: {self.searched_in}"]
        if self.candidates:
            lines.append("  Candidates:")
            lines.extend(c.format(i) for i, c in enumerate(self.candidates[:MAX_CANDIDATES], 1))
        lines.extend(self.relocation_lines())
        return "\n".join(lines)


def quote(value: str) -> str:
    """Display form of a string value (JSON-quoted, matching ``describe()`` output)."""
    __tracebackhide__ = True
    return json.dumps(value, ensure_ascii=False)


def _safe_info(element: TargetElement) -> ElementInfo | None:
    __tracebackhide__ = True
    try:
        return element.info()
    except Exception:
        return None


def _compared_info(element: TargetElement) -> ElementInfo | None:
    """What a locator is compared with; the rest of an element is only read once it is shown."""
    __tracebackhide__ = True
    shared = _comparisons.get()
    if shared is not None and id(element) in shared.infos:
        return shared.infos[id(element)][1]
    info: ElementInfo | None
    if isinstance(element, WpfElement):
        try:
            info = element.described()
            if not info.control_type:
                info = replace(info, control_type=element.ref.type.name)
        except Exception:
            info = None
    else:
        info = _safe_info(element)
    if shared is not None:
        shared.infos[id(element)] = element, info
    return info


def _shown_info(element: TargetElement, compared: ElementInfo) -> ElementInfo | None:
    __tracebackhide__ = True
    if not isinstance(element, WpfElement):
        return compared
    info = _safe_info(element)
    return info and replace(
        info, control_type=compared.control_type, managed_values=compared.managed_values
    )


def elements_below(root: UIAElement, control_type: str | None) -> list[TargetElement]:
    """Everything (of one control type when given) that a missing element is compared with."""
    __tracebackhide__ = True
    if _comparisons.get() is None:
        return list(relaxed_descendants(root, control_type))
    key = (root.native_window_handle, root.runtime_id, control_type)
    return compared_elements(key, lambda: list(relaxed_descendants(root, control_type)))


def _window_label(window: UIAElement) -> str:
    """Quoted title, or ``<class>`` for windows without one (popups, tool windows)."""
    __tracebackhide__ = True
    try:
        name = window.name
        return quote(name) if name else f"<{window.class_name or 'untitled'}>"
    except Exception:
        return "<gone>"


def diagnose_window(
    app: App,
    wl: WindowLocator,
    matches: Sequence[UIAElement],
    candidates: Sequence[UIAElement] | None = None,
    managed_types: Mapping[int, str] | None = None,
) -> Diagnostic:
    """Explain a window resolution failure.

    ``matches`` are the windows that satisfied the locator (none → not found, several →
    ambiguous). ``candidates`` are all windows that were examined (defaults to the app's windows).
    """
    __tracebackhide__ = True
    window_name = f" {wl.title!r}" if isinstance(wl.title, str) else ""
    if _quiet.get() and len(matches) <= 1:
        described = wl.describe()
        return Diagnostic(
            kind="window_not_found",
            message=(
                f"Couldn't find the{window_name} window. Check that it's open.\n"
                f"Details: {described}"
            ),
            locator=described,
            searched_in=f"Application {wl.process or app.process_name}",
            match_count=0,
        )
    try:
        examined = list(candidates) if candidates is not None else app.top_level_windows()
    except Exception:
        examined = []
    process = wl.process or app.process_name
    described = wl.describe()
    if len(matches) > 1:
        budget = _PathBudget()
        shown = tuple(
            Candidate(info, 4, (), _element=w, _budget=budget)
            for w in matches[: _listed.get()]
            if (info := _safe_info(w)) is not None
        )
        return Diagnostic(
            kind="ambiguous",
            message=(
                f"{len(matches)} windows match. Make the locator more specific.\n"
                f"Details: {described} for {process}; add index= to pick one"
            ),
            locator=described,
            searched_in=f"Application {process}",
            match_count=len(matches),
            candidates=shown,
        )
    titles = (
        ", ".join(
            _window_label(w)
            + (f" [{managed_types[id(w)]}]" if managed_types and id(w) in managed_types else "")
            for w in examined
        )
        or "none"
    )
    scored: list[tuple[int, Candidate]] = []
    for window in examined:
        info = _safe_info(window)
        if info is None:
            continue
        score, mismatches = _score_window(wl, info)
        scored.append((score, Candidate(info, score, mismatches)))
    scored.sort(key=lambda pair: -pair[0])
    return Diagnostic(
        kind="window_not_found",
        message=(
            f"Couldn't find the{window_name} window. Check that it's open.\n"
            f"Details: {described} for {process}; open windows: {titles}"
        ),
        locator=described,
        searched_in=f"Application {process}",
        match_count=0,
        candidates=tuple(c for _, c in scored[:MAX_CANDIDATES]),
    )


# WPF text values a diagnosis reads for every candidate; one it could not read is reported as such,
# not taken as matching.
_DIAGNOSED_TEXT = frozenset({"clr:Name", "wpf:Text", "wpf:NameText"})
NOT_READ = "(not read)"


def _link_checks(link: Locator, info: ElementInfo) -> list[tuple[str, Any, str | None]]:
    """``(property, expected, actual)`` for each property the link compares; ``actual`` is ``None``
    for a WPF text value that could not be read for this element."""
    __tracebackhide__ = True
    managed = dict(info.managed_values)
    managed["wpf:AutomationId"] = info.automation_id
    return [
        ("id", link.automation_id, info.automation_id),
        ("name", link.name, info.name),
        ("class", link.class_name, info.class_name),
        ("type", link.control_type, info.control_type),
        *(
            (key, value, managed.get(key))
            for key, value in link.where
            if isinstance(value, str | re.Pattern) and (key in managed or key in _DIAGNOSED_TEXT)
        ),
    ]


def _score_link(link: Locator, info: ElementInfo) -> tuple[int, tuple[Mismatch, ...]]:
    """Count the link's properties that ``info`` satisfies and describe the ones it does not."""
    __tracebackhide__ = True
    score = 0
    mismatches: list[Mismatch] = []
    for prop, expected, actual in _link_checks(link, info):
        if expected is None:
            continue
        if actual is None:
            mismatches.append(Mismatch(prop, describe_matcher(expected), NOT_READ))
            continue
        if prop == "type":
            ok = expected == actual
            expected_text, actual_text = str(expected), actual
        else:
            ok = match_value(expected, actual)
            expected_text, actual_text = describe_matcher(expected), quote(actual)
        if ok:
            score += 1
        else:
            mismatches.append(Mismatch(prop, expected_text, actual_text))
    return score, tuple(mismatches)


def _best_score(link: Locator, info: ElementInfo) -> tuple[int, tuple[Mismatch, ...]]:
    """``_score_link`` of the closest ``any_of`` alternative (the link itself without any_of)."""
    __tracebackhide__ = True
    best: tuple[int, tuple[Mismatch, ...]] | None = None
    for alternative in expand_alternatives(link):
        scored = _score_link(alternative, info)
        if best is None or scored[0] > best[0]:
            best = scored
    assert best is not None
    return best


def _name_similarity(link: Locator, info: ElementInfo) -> float:
    """Similarity (0..1) between the expected and actual name; 0 unless the name is a string."""
    __tracebackhide__ = True
    best = 0.0
    for alternative in expand_alternatives(link):
        ratios: list[float] = []
        for prop, expected, actual in _link_checks(alternative, info):
            if prop in {"class", "type"} or not isinstance(expected, str):
                continue
            if not actual and prop in {"wpf:Text", "wpf:NameText"}:
                # An unread or empty WPF text (a header holding an object, say): the UI Automation
                # name usually shows what the user sees.
                actual = info.name
            if actual:
                ratios.append(SequenceMatcher(None, expected.lower(), actual.lower()).ratio())
        if ratios:
            best = max(best, sum(ratios) / len(ratios))
    return best


def _specified_property_count(link: Locator) -> int:
    __tracebackhide__ = True
    return max(
        sum(
            value is not None
            for value in (
                alt.automation_id,
                alt.name,
                alt.class_name,
                alt.control_type,
            )
        )
        + sum(
            isinstance(value, str)
            and key
            in {
                "clr:Name",
                "wpf:AutomationId",
                "wpf:Text",
                "wpf:NameText",
                "type:Name",
                "type:FullName",
            }
            for key, value in alt.where
        )
        for alt in expand_alternatives(link)
    )


def _count_text(count: int) -> str:
    __tracebackhide__ = True
    return "1 element matches" if count == 1 else f"{count} elements match"


def diagnose_not_found(
    root: UIAElement | None,
    link: Locator,
    searched_in: str,
    full_locator: Locator,
    *,
    diagnostic_elements: Sequence[TargetElement] | None = None,
) -> Diagnostic:
    """Explain why ``link`` matched nothing under ``root`` and list the closest elements."""
    __tracebackhide__ = True
    if _quiet.get():
        return Diagnostic(
            kind="not_found",
            message=(
                f"Couldn't find the element. Check its locator or open the Spy "
                "to see what's there.\n"
                f"Details: locator {link.describe_link(include_item=False)}; "
                f"searched in {searched_in}"
            ),
            locator=full_locator.describe(),
            searched_in=searched_in,
            match_count=0,
        )
    scored: list[tuple[int, float, int, ElementInfo, tuple[Mismatch, ...]]] = []
    control_types = {alt.control_type for alt in expand_alternatives(link)}
    shared_type = control_types.pop() if len(control_types) == 1 else None
    try:
        descendants = (
            list(diagnostic_elements)
            if diagnostic_elements is not None
            else elements_below(root, shared_type)
            if root is not None
            else []
        )
    except Exception:
        descendants = []
    for order, element in enumerate(descendants):
        info = _compared_info(element)
        if info is None or not info.short().strip():
            continue
        score, mismatches = _best_score(link, info)
        if score >= 0:
            scored.append((score, _name_similarity(link, info), order, info, mismatches))
    # Score first, then how close the name is (so typos rank their intended target high), then
    # document order.
    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    shown: list[Candidate] = []
    for score, _, order, compared, mismatches in scored:
        if len(shown) == MAX_CANDIDATES:
            break
        if (info := _shown_info(descendants[order], compared)) is not None:
            shown.append(Candidate(info, score, mismatches))
    candidates = tuple(shown)
    filtered = next(
        (key for key, _ in link.where if key in {"clr:Name", "wpf:Text", "wpf:NameText"}), None
    )
    searched = f"{len(descendants)} elements"
    if diagnostic_elements is not None and link.tree == "objects":
        if filtered:
            kind = "named" if filtered == "clr:Name" else "text-bearing"
            depth = (
                f" within {link.depth} level{'' if link.depth == 1 else 's'}"
                if link.depth is not None
                else " at any depth"
            )
            searched = f"{len(descendants)} {kind} objects{depth} (first 200 at most)"
        else:
            searched += f" (first 200 objects within {min(link.depth or 12, 12)} levels at most)"
    message = (
        f"Couldn't find the element. Check its locator or open the Spy "
        "to see what's there.\n"
        f"Details: locator {link.describe_link(include_item=False)}; "
        f"searched in {searched_in}; "
        f"searched {searched}"
    )
    if candidates:
        best = candidates[0]
        names = [m.property for m in best.mismatches[:2]]
        hint = ""
        if len(names) == 1:
            hint = f" — {names[0]} differs"
        elif len(names) == 2:
            hint = f" — {names[0]} and {names[1]} differ"
        message += f" (closest: {best.info.short()}{hint})"
    return Diagnostic(
        kind="not_found",
        message=message,
        locator=full_locator.describe(),
        searched_in=searched_in,
        match_count=0,
        candidates=candidates,
    )


def _match_candidates(
    matches: Sequence[TargetElement], link: Locator, *, paths: bool = False
) -> tuple[Candidate, ...]:
    __tracebackhide__ = True
    full_score = _specified_property_count(link)
    budget = _PathBudget()
    return tuple(
        Candidate(
            info, full_score, (), _element=m if paths else None, _budget=budget if paths else None
        )
        for m in matches[: _listed.get()]
        if (info := _safe_info(m)) is not None
    )


def diagnose_ambiguous(
    matches: Sequence[TargetElement], link: Locator, searched_in: str, full_locator: Locator
) -> Diagnostic:
    """Explain why ``link`` matched several elements."""
    __tracebackhide__ = True
    described = link.describe_link(include_item=False)
    return Diagnostic(
        kind="ambiguous",
        message=(
            f"The locator matches {len(matches)} elements. Make its locator more specific.\n"
            f"Details: {described} in {searched_in}; add within= or index= to pick one"
        ),
        locator=full_locator.describe(),
        searched_in=searched_in,
        match_count=len(matches),
        candidates=_match_candidates(matches, link, paths=True),
    )


def diagnose_no_has_match(
    matched: Sequence[TargetElement], link: Locator, searched_in: str, full_locator: Locator
) -> Diagnostic:
    """Explain that elements matched ``link``'s properties but none contains its ``has=`` child."""
    __tracebackhide__ = True
    assert link.has is not None
    count = len(matched)
    noun = "1 element matched" if count == 1 else f"{count} elements matched"
    base = replace(link, has=None, index=None, item=None).describe_link()
    return Diagnostic(
        kind="not_found",
        message=(
            "Couldn't find an element with the required child. Check its locator or open the Spy.\n"
            f"Details: {noun} {base} in {searched_in}, "
            f"but none contains {link.has.describe_link(include_item=False)}"
        ),
        locator=full_locator.describe(),
        searched_in=searched_in,
        match_count=0,
        candidates=_match_candidates(matched, link),
    )


def diagnose_index_out_of_range(
    matches: Sequence[TargetElement], link: Locator, searched_in: str, full_locator: Locator
) -> Diagnostic:
    """Explain an ``index=`` that is beyond the number of matches."""
    __tracebackhide__ = True
    return Diagnostic(
        kind="index_out_of_range",
        message=(
            "The requested element is out of range. Check its position or open the Spy.\n"
            f"Details: index={link.index} is out of range: {_count_text(len(matches))} "
            f"{link.describe_link(include_item=False, include_index=False)} in {searched_in}"
        ),
        locator=full_locator.describe(),
        searched_in=searched_in,
        match_count=len(matches),
        candidates=_match_candidates(matches, link),
        headline=(
            f"{{target}} has only {count_of(len(matches), 'match', 'matches')}, "
            f"so there is none at index {link.index} (the first is 0)."
        ),
    )


def count_of(number: int, one: str, several: str) -> str:
    """``1 row``, ``2 rows``, ``no rows``."""
    __tracebackhide__ = True
    return f"{number or 'no'} {one if number == 1 else several}"


def diagnose_within_failed(link: Locator, inner: Diagnostic, full_locator: Locator) -> Diagnostic:
    """Wrap the failure of an ancestor link of ``full_locator``."""
    __tracebackhide__ = True
    headline = inner.headline
    if headline is not None and inner.kind != "app_not_running":
        # It says what is wrong with the ancestor, not with the element looked for.
        headline = headline.replace("{target}", link.describe_link(include_item=False))
    return Diagnostic(
        kind="within_failed",
        message=(
            "Couldn't find the element. Check its locator or open the Spy to see what's there.\n"
            f"Details: could not resolve {link.describe_link(include_item=False)} "
            f": {inner.message}"
        ),
        locator=full_locator.describe(),
        searched_in=inner.searched_in,
        match_count=inner.match_count,
        candidates=inner.candidates,
        within=inner,
        headline=headline,
        settled_after=inner.settled_after,
    )


def _score_window(wl: WindowLocator, info: ElementInfo) -> tuple[int, tuple[Mismatch, ...]]:
    __tracebackhide__ = True
    score = 0
    mismatches: list[Mismatch] = []
    checks = (
        ("title", wl.title, info.name),
        ("class", wl.class_name, info.class_name),
        ("id", wl.automation_id, info.automation_id),
    )
    for prop, matcher, actual in checks:
        if matcher is None:
            continue
        if match_value(matcher, actual):
            score += 1
        else:
            mismatches.append(Mismatch(prop, describe_matcher(matcher), quote(actual)))
    return score, tuple(mismatches)
