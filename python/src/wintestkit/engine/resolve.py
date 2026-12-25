"""Locator resolution: turn a ``Locator`` into live UI Automation elements.

Resolution is strict (exactly one match unless ``index`` is given) and never cached: every action
resolves again so elements are never stale.
"""

from __future__ import annotations

import contextlib
import logging
import re
import time
from collections.abc import Callable, Generator
from contextvars import ContextVar
from dataclasses import dataclass, replace
from difflib import SequenceMatcher, get_close_matches
from typing import Any, cast

from wintestkit import labels, runtime
from wintestkit.app import App, shared_window_lists
from wintestkit.backends.element import TargetElement, WpfElement, uia_of
from wintestkit.engine.diagnose import (
    Diagnostic,
    compared_elements,
    count_of,
    diagnose_ambiguous,
    diagnose_index_out_of_range,
    diagnose_no_has_match,
    diagnose_not_found,
    diagnose_window,
    diagnose_within_failed,
    diagnostics_are_quiet,
    elements_below,
    quote,
    shared_comparisons,
)
from wintestkit.engine.locator import (
    ItemSelector,
    Locator,
    WindowLocator,
    describe_matcher,
    expand_alternatives,
    is_window_node,
    match_value,
)
from wintestkit.engine.managed import (
    ManagedCondition,
    diagnostic_query_budget,
    locator_deadline,
    query_budget,
)
from wintestkit.engine.properties import Condition, read, resolve_where
from wintestkit.engine.properties import matches as matches_property
from wintestkit.engine.property_read import property_matches
from wintestkit.engine.query import query_all, reject_managed
from wintestkit.engine.wpf_query import UnsupportedQuery, translate
from wintestkit.engine.wpf_resolve import (
    identity_value,
    is_winforms_element,
    managed_capable,
    matches_root,
    merge_unreadable,
    route,
    shared_routes,
    to_managed,
    winforms_form,
    with_unreadable,
    x_name,
)
from wintestkit.engine.wpf_resolve import query as wpf_query
from wintestkit.errors import (
    AmbiguousElementError,
    AppNotRunningError,
    ElementNotFoundError,
    InspectorDeadlineError,
    InspectorError,
    InspectorLimitError,
    InspectorUnavailableError,
    InvalidLocatorError,
    LocatorError,
    NoUiaPeerError,
    UIAError,
    WindowNotFoundError,
    WtkError,
    is_stale,
)
from wintestkit.inspector.models import WaitCondition
from wintestkit.uia import patterns, win32
from wintestkit.uia.element import UIAElement

__all__ = ["Scope", "query_all", "resolve", "resolve_all", "resolve_window"]

log = logging.getLogger(__name__)


@dataclass
class Scope:
    """Where a locator is resolved: an application and the window of its screen."""

    app: App
    window: WindowLocator | None = None


#: How long a grid must lack a column before a misspelt name is reported without waiting longer.
_MISSPELT_SECONDS = 3.0
#: How old a window may be within ``shared_windows``.
_WINDOW_SECONDS = 1.0
#: By application and locator: when the window was looked for, and it or why it was not found.
_found_windows: ContextVar[
    dict[tuple[int, WindowLocator | None], tuple[float, UIAElement | LocatorError]] | None
] = ContextVar("_found_windows", default=None)


@contextlib.contextmanager
def shared_windows() -> Generator[None]:
    """Within the block, find each window once a second instead of again for every element.

    For looking at many elements in a row without acting on the application. Finding a window and
    its WPF object takes about 7 ms, as long as finding an element in it.
    """
    __tracebackhide__ = True
    token = _found_windows.set({})
    try:
        with shared_routes():
            yield
    finally:
        _found_windows.reset(token)


def resolve_window(app: App, wl: WindowLocator | None) -> UIAElement:
    """Find the top-level window described by ``wl`` (``None``/empty → the main window)."""
    __tracebackhide__ = True
    shared = _found_windows.get()
    if shared is None:
        return _find_window(app, wl)
    key = (id(app), wl)
    known = shared.get(key)
    if known is None or time.monotonic() - known[0] >= _WINDOW_SECONDS:
        try:
            known = (time.monotonic(), _find_window(app, wl))
        except LocatorError as error:
            known = (time.monotonic(), error)
        shared[key] = known
    if isinstance(known[1], LocatorError):
        raise type(known[1])(known[1].diagnostic)
    return known[1]


@query_budget()
def _find_window(app: App, wl: WindowLocator | None) -> UIAElement:
    __tracebackhide__ = True
    if wl is None or wl.is_empty():
        return _main_window(app)
    constraints = resolve_where(wl.where, wl.describe(), wl.taken(), wl.written)
    uia = [c for c in constraints if isinstance(c, Condition)]
    managed = [c for c in constraints if not isinstance(c, Condition)]
    source = app
    if wl.process is not None and wl.process.lower() != app.process_name.lower():
        source = App.attach(process=wl.process)
    only_process = (
        wl.title is None
        and wl.class_name is None
        and wl.automation_id is None
        and wl.index is None
        and not constraints
    )
    if only_process:
        return _main_window(source)

    candidates = source.top_level_windows()

    def window_id_matches(window: UIAElement) -> bool:
        __tracebackhide__ = True
        if wl.automation_id is None:
            return True
        identifier = window.automation_id
        if (
            not identifier
            and window.framework_id == "WPF"
            and runtime.get_config().backend == "auto"
        ):
            root = route(window)
            if isinstance(root, WpfElement):
                identifier = identity_value(root, "automation_id")
        return identifier is not None and match_value(wl.automation_id, identifier)

    matches = [
        w
        for w in candidates
        if (wl.title is None or match_value(wl.title, w.name))
        and (wl.class_name is None or match_value(wl.class_name, w.class_name))
        and window_id_matches(w)
        and all(matches_property(c, read(w, c.spec)) for c in uia)
    ]
    managed_types: dict[int, str] = {}
    if managed:
        if runtime.get_config().backend == "uia":
            reject_managed(managed[0], matches[0] if matches else None)
        filtered: list[UIAElement] = []
        for window in matches:
            if window.framework_id == "WPF" or is_winforms_element(window):
                root = route(window) if window.framework_id == "WPF" else route(window, force=True)
                assert isinstance(root, WpfElement)
                managed_types[id(window)] = root.ref.type.full_name
                if matches_root(root, managed):
                    filtered.append(window)
        matches = filtered
    if wl.index is not None:
        if wl.index < len(matches):
            return matches[wl.index]
        raise _missing_window(source, wl, candidates, managed_types)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise _missing_window(source, wl, candidates, managed_types)
    raise AmbiguousElementError(diagnose_window(source, wl, matches, candidates))


def _main_window(app: App) -> UIAElement:
    __tracebackhide__ = True
    try:
        return app.main_window()
    except AppNotRunningError:
        closed = app.closed()
        if closed is not None:
            raise closed from None
        raise


def _missing_window(
    app: App, wl: WindowLocator, candidates: list[UIAElement], managed_types: dict[int, str]
) -> WtkError:
    """Why no window matched: the application has ended, doesn't answer, or has no such window."""
    __tracebackhide__ = True

    def could_match(hwnd: int) -> bool:
        __tracebackhide__ = True
        return (wl.title is None or match_value(wl.title, win32.window_text(hwnd))) and (
            wl.class_name is None or match_value(wl.class_name, win32.window_class_name(hwnd))
        )

    silent = app.not_responding(could_match)
    if silent is not None:
        return silent
    closed = app.closed(wl) if not candidates else None
    if closed is not None:
        return closed
    return WindowNotFoundError(diagnose_window(app, wl, [], candidates, managed_types))


def _popup_matches(
    scope: Scope, window_root: TargetElement, link: Locator, *, use_index: bool = False
) -> list[TargetElement]:
    """Matches inside the app's popup windows (WPF context menus, drop-downs, tool tips)."""
    __tracebackhide__ = True
    found: list[TargetElement] = []
    total_count = 0
    unreadable: list[Any] = []
    for window in scope.app.top_level_windows():
        if window.class_name == "Popup" or window.control_type == "Menu":
            if window_root.same_as(window):
                continue
            if isinstance(window_root, WpfElement):
                popup = route(window, force=True)
                assert isinstance(popup, WpfElement)
                local_index = (
                    link.index - total_count if use_index and link.index is not None else None
                )
                popup_link = replace(link, index=local_index) if local_index is not None else link
                results = wpf_query(popup, popup_link, use_index=use_index, root_level=True)
                unreadable.append(results.unreadable)
                if results.indexed:
                    results.unreadable = merge_unreadable(unreadable)
                    return cast(list[TargetElement], results)
                if local_index is not None and local_index < len(results):
                    from wintestkit.engine.wpf_resolve import QueryMatches

                    selected = QueryMatches([results[local_index]])
                    selected.indexed = True
                    return cast(list[TargetElement], selected)
                found.extend(results)
                total_count += len(results)
                if use_index and not results.complete:
                    raise InspectorLimitError(
                        "Cannot determine the full popup match count within the query limit",
                        code="limitExceeded",
                        title="There are too many popup matches to count.",
                    )
            else:
                found.extend(query_all(window, link.for_uia()))
    if use_index and isinstance(window_root, WpfElement) and total_count != len(found):
        from wintestkit.engine.wpf_resolve import QueryMatches

        counted = QueryMatches(cast(list[WpfElement], found))
        counted.total_count = total_count
        counted.unreadable = merge_unreadable(unreadable)
        return cast(list[TargetElement], counted)
    if unreadable:
        from wintestkit.engine.wpf_resolve import QueryMatches

        combined = QueryMatches(cast(list[WpfElement], found))
        combined.unreadable = merge_unreadable(unreadable)
        return cast(list[TargetElement], combined)
    return found


def _query_root(root: TargetElement, link: Locator) -> TargetElement:
    """Map a UI Automation root when the link needs the managed object tree or properties."""
    __tracebackhide__ = True
    if managed_capable(root) and (
        (link.tree == "objects" and not is_winforms_element(root))
        or any(
            isinstance(condition, ManagedCondition)
            for condition in resolve_where(
                link.where, link.describe_link(), link.taken(), link.written
            )
        )
    ):
        return to_managed(cast(UIAElement, root))
    return root


def _without_mnemonics(text: str) -> str:
    """Window text as it is shown: ``&Open`` is "Open" and ``&&`` is a literal ampersand."""
    __tracebackhide__ = True
    return re.sub(r"&(.)", r"\1", text, flags=re.DOTALL).rstrip("&")


def _text_matches(text: str, compare: Callable[[str], bool]) -> bool:
    """Native window text matches as stored (``&Open``) or as shown (``Open``)."""
    __tracebackhide__ = True
    return compare(text) or ("&" in text and compare(_without_mnemonics(text)))


def _diagnostic_locator(link: Locator) -> Locator:
    __tracebackhide__ = True
    import re

    key = next(
        (key for key, _ in link.where if key in {"clr:Name", "wpf:Text", "wpf:NameText"}), None
    )
    return Locator(
        tree="objects",
        depth=link.depth if key else min(link.depth or 12, 12),
        where=((key, re.compile(".+")),) if key else (),
        allow_empty=True,
    )


def _compared_with(root: WpfElement, near: Locator) -> list[TargetElement]:
    """The elements to compare a missing one with; none when nobody asks why it is missing."""
    __tracebackhide__ = True
    if diagnostics_are_quiet():
        return []
    try:
        return compared_elements((*root.identity, near), lambda: list(wpf_query(root, near)))
    except WtkError:
        return []


def _window_query(
    root: TargetElement, link: Locator, *, include_root: bool = False
) -> list[TargetElement]:
    """Search HWND descendants, then convert matching handles to ordinary UIA peers."""
    __tracebackhide__ = True
    from wintestkit.uia.element import from_handle

    if link.any_of or link.has is not None:
        raise InvalidLocatorError(
            "Cannot search these windows with those options. Change the locator.\n"
            'Details: tree="windows" does not support any_of or has'
        )
    if link.automation_id is not None or link.control_type is not None:
        raise InvalidLocatorError(
            "Cannot search these windows with those properties. Change the locator.\n"
            'Details: tree="windows" accepts native window properties only'
        )
    fields = {
        "wndclass": "class_name",
        "wndcaption": "text",
        "controlid": "control_id",
        "wndstyle": "style",
        "wndexstyle": "ex_style",
        "wndprocessid": "process_id",
        "wndthreadid": "thread_id",
        "wndhandle": "handle",
        "wndparent": "parent",
        "wndowner": "owner",
        "visible": "visible",
        "enabled": "enabled",
        "isvisible": "visible",
        "isenabled": "enabled",
        "visibleonscreen": "visible",
    }
    for key, _ in link.where:
        if key.casefold() not in fields:
            raise InvalidLocatorError(
                "Cannot search these windows with that property. Change the locator.\n"
                f'Details: tree="windows" does not support property {key!r}'
            )
    node = uia_of(root)
    while node is not None and not node.native_window_handle:
        node = node.parent()
    if node is None:
        raise InvalidLocatorError(
            "Cannot search these windows from here. Choose a window to search within.\n"
            'Details: tree="windows" requires a scope with a native window handle'
        )
    backend = win32.Win32WindowBackend()
    found: list[TargetElement] = []
    name = link.name

    def name_matches(text: str) -> bool:
        __tracebackhide__ = True
        return name is None or match_value(name, text)

    handles = [] if link.depth == 0 else win32.child_windows(node.native_window_handle, link.depth)
    if include_root:
        handles = [node.native_window_handle, *handles]
    for hwnd in handles:
        raw = backend.read(hwnd)
        if raw is None:
            continue
        if link.class_name is not None and not match_value(link.class_name, raw.class_name):
            continue
        if not _text_matches(raw.text or "", name_matches):
            continue

        def matches(key: str, expected: Any, hwnd: int = hwnd, raw: Any = raw) -> bool:
            __tracebackhide__ = True
            field = fields[key.casefold()]
            actual = hwnd if field == "handle" else getattr(raw, field)
            if field == "control_id" and isinstance(expected, str) and expected.isdecimal():
                expected = int(expected)
            if field == "text" and isinstance(actual, str):
                return _text_matches(actual, lambda t: property_matches(t, expected))
            return actual is not None and property_matches(actual, expected)

        if all(matches(key, value) for key, value in link.where):
            found.append(from_handle(hwnd))
    return found


def _match_link(
    scope: Scope,
    root: TargetElement,
    link: Locator,
    full: Locator,
    first: bool,
    *,
    use_index: bool = False,
    root_level: bool = False,
) -> list[TargetElement]:
    """Matches of one link below ``root``.

    ``first`` marks the link right below the window (where popups are searched too);
    ``root_level`` makes an object-tree search count the root visual itself as depth 1, which
    is also what a link below a window node sees (the node's only child is its root visual).
    """
    __tracebackhide__ = True
    if link.tree == "windows":
        return _window_query(root, link)
    root = _query_root(root, link)
    if link.has is not None:
        return _match_has(
            scope, root, link, full, first, use_index=use_index, root_level=root_level
        )
    if link.any_of:
        return _match_alternatives(
            scope, root, link, full, first, use_index=use_index, root_level=root_level
        )
    matches: list[TargetElement]
    if isinstance(root, WpfElement):
        matches = cast(
            list[TargetElement],
            wpf_query(root, link, use_index=use_index, root_level=first or root_level),
        )
    else:
        matches = list(query_all(uia_of(root), link.for_uia()))
    if not matches and first and full.window is None and scope.window is None:
        popup_matches = _popup_matches(scope, root, link, use_index=use_index)
        unreadable = merge_unreadable(
            [getattr(matches, "unreadable", None), getattr(popup_matches, "unreadable", None)]
        )
        if popup_matches:
            matches = popup_matches
        if unreadable is not None:
            from wintestkit.engine.wpf_resolve import QueryMatches

            if not isinstance(matches, QueryMatches):
                matches = cast(list[TargetElement], QueryMatches(cast(list[WpfElement], matches)))
            cast(QueryMatches, matches).unreadable = unreadable
    return matches


#: At most this many candidates of one link are checked against its ``has=`` filter.
MAX_HAS_CANDIDATES = 200


class _HasMatches(list[TargetElement]):
    """Matches that passed a ``has=`` filter; ``prefiltered`` holds the ones before it."""

    prefiltered: list[TargetElement]
    unreadable: Any = None

    def __init__(self, kept: list[TargetElement], prefiltered: list[TargetElement]) -> None:
        __tracebackhide__ = True
        super().__init__(kept)
        self.prefiltered = prefiltered


class _IndexedMatches(list[TargetElement]):
    """The single element chosen by ``index`` from the union of ``any_of`` alternatives."""

    indexed = True
    unreadable: Any = None

    def __init__(
        self,
        selected: list[TargetElement],
        merged: list[TargetElement],
        prefiltered: list[TargetElement] | None = None,
    ) -> None:
        __tracebackhide__ = True
        super().__init__(selected)
        self.merged = merged
        #: Candidates before a ``has=`` filter (empty without one).
        self.prefiltered = prefiltered or []


def _contains(candidate: TargetElement, child: Locator) -> bool:
    """True when ``child`` (properties, where, any_of, depth) matches below ``candidate``."""
    __tracebackhide__ = True
    for alternative in expand_alternatives(child):
        candidate = _query_root(candidate, alternative)
        if isinstance(candidate, WpfElement):
            if len(wpf_query(candidate, alternative)):
                return True
        elif query_all(uia_of(candidate), alternative.for_uia()):
            return True
    return False


def _match_has(
    scope: Scope,
    root: TargetElement,
    link: Locator,
    full: Locator,
    first: bool,
    *,
    use_index: bool,
    root_level: bool = False,
) -> list[TargetElement]:
    """Matches of ``link`` that contain its ``has=`` child; ``index`` applies after filtering."""
    __tracebackhide__ = True
    assert link.has is not None
    base = replace(link, has=None, index=None)
    queried = _match_link(scope, root, base, full, first, root_level=root_level)
    unreadable = getattr(queried, "unreadable", None)
    candidates = list(queried)
    if len(candidates) > MAX_HAS_CANDIDATES:
        raise InspectorLimitError(
            "Too many elements matched to check their children. Make the locator more specific.\n"
            f"Details: has= query exceeded {MAX_HAS_CANDIDATES} candidates for local filtering; "
            "narrow the locator",
            code="limitExceeded",
            title="More than 200 elements match.",
        )
    kept = [candidate for candidate in candidates if _contains(candidate, link.has)]
    if use_index and link.index is not None:
        chosen = [kept[link.index]] if link.index < len(kept) else []
        result = _IndexedMatches(chosen, kept, candidates)
        result.unreadable = unreadable
        return result
    filtered = _HasMatches(kept, candidates)
    filtered.unreadable = unreadable
    return filtered


def _match_alternatives(
    scope: Scope,
    root: TargetElement,
    link: Locator,
    full: Locator,
    first: bool,
    *,
    use_index: bool,
    root_level: bool = False,
) -> list[TargetElement]:
    """Union of the matches of every ``any_of`` alternative, deduplicated, in alternative order."""
    __tracebackhide__ = True
    alternatives = expand_alternatives(link)
    merged: list[TargetElement] = []
    unreadable: list[Any] = []

    def collect(found: list[TargetElement]) -> None:
        __tracebackhide__ = True
        unreadable.append(getattr(found, "unreadable", None))
        for element in found:
            if not any(cast(Any, element).same_as(known) for known in merged):
                merged.append(element)

    for alternative in alternatives:
        searched = _query_root(root, alternative)
        if isinstance(searched, WpfElement):
            collect(
                cast(
                    list[TargetElement],
                    wpf_query(searched, alternative, root_level=first or root_level),
                )
            )
        else:
            collect(list(query_all(uia_of(searched), alternative.for_uia())))
    if not merged and first and full.window is None and scope.window is None:
        for alternative in alternatives:
            collect(_popup_matches(scope, root, alternative))
    if use_index and link.index is not None:
        chosen = [merged[link.index]] if link.index < len(merged) else []
        indexed = _IndexedMatches(chosen, merged)
        indexed.unreadable = merge_unreadable(unreadable)
        return indexed
    from wintestkit.engine.wpf_resolve import QueryMatches

    combined = QueryMatches(cast(list[WpfElement], merged))
    combined.unreadable = merge_unreadable(unreadable)
    return cast(list[TargetElement], combined)


def _wpf_id_hint(
    scope: Scope, root: WpfElement, window_root: UIAElement, expected: str
) -> str | None:
    __tracebackhide__ = True
    from wintestkit.engine import diagnose, relocate
    from wintestkit.inspector.paths import PathSegment

    if diagnose.diagnostics_are_quiet():
        return None
    deadline = relocate.new_deadline()
    best: tuple[float, str, str, bool] | None = None
    try:
        windows = [
            window_root,
            *(
                window
                for window in scope.app.top_level_windows()[: relocate.MAX_WINDOWS]
                if not window.same_as(window_root)
            ),
        ]
        with diagnostic_query_budget(), query_budget(deadline), runtime.existing_sessions_only():
            seen: set[str] = set()
            for window in windows:
                if time.monotonic() >= deadline:
                    break
                try:
                    managed = route(window)
                except WtkError:
                    continue
                if not isinstance(managed, WpfElement):
                    continue
                width = max(2, len(expected) // 3)
                fragments = [
                    expected[start : start + width] for start in range(0, len(expected), width)
                ]
                pattern = re.compile(
                    "|".join(re.escape(fragment) for fragment in fragments if fragment),
                    re.IGNORECASE,
                )
                candidates = wpf_query(managed, Locator(automation_id=pattern))
                candidates.extend(wpf_query(managed, Locator(where=(("clr:Name", pattern),))))
                for element in candidates:
                    if time.monotonic() >= deadline:
                        break
                    values, _ = element.client.read(
                        element.ref.object_id,
                        element.ref.generation,
                        [
                            (PathSegment("uia", "automation_id"),),
                            (PathSegment("property", "Name"),),
                        ],
                        deadline=deadline,
                    )
                    if values[0].value.status not in {"ok", "unavailable"}:
                        continue
                    for position, item in enumerate(values):
                        value = item.value
                        if value.status != "ok" or not isinstance(value.scalar, str):
                            continue
                        candidate = value.scalar
                        if not candidate or candidate in seen:
                            continue
                        seen.add(candidate)
                        score = SequenceMatcher(None, expected.lower(), candidate.lower()).ratio()
                        if score >= 0.6 and (best is None or score > best[0]):
                            best = (
                                score,
                                candidate,
                                window.name,
                                position == 1
                                and values[0].value.status == "ok"
                                and bool(values[0].value.scalar)
                                and values[0].value.scalar != candidate,
                            )
    except WtkError:
        pass
    if best is None:
        return None
    location = f" in window {quote(best[2])}" if best[2] else ""
    key = "WPFControlName" if best[3] else "AutomationId"
    return f"did you mean Element({quote(key)}, {quote(best[1])}){location}?"


def _named_after_index(
    element: TargetElement, link: Locator, index: int, searched_in: str, full: Locator
) -> TargetElement:
    """The element an index picked, if its name is the one the link requires after the pick.

    A ``Window(cls, caption, index)`` counts the sibling windows of its class first; the caption
    must then match the window that was counted.
    """
    __tracebackhide__ = True
    expected = link.name_after_index
    if expected is None:
        return element
    name = element.name
    if link.tree == "windows" and element.native_window_handle:
        from wintestkit.uia import win32

        raw = win32.Win32WindowBackend().read(element.native_window_handle)
        if raw is not None:
            name = raw.text or ""
    if _text_matches(name, lambda text: match_value(expected, text)):
        return element
    raise ElementNotFoundError(
        Diagnostic(
            kind="not_found",
            message=(
                "Couldn't find the element. Check its locator or open the Spy "
                "to see what's there.\n"
                f"Details: {element.info().short()} is number {index + 1} "
                "among its siblings of that "
                f"class, but its name does not match {describe_matcher(expected)}"
            ),
            locator=full.describe(),
            searched_in=searched_in,
            match_count=0,
        )
    )


def _resolve_link(
    scope: Scope,
    root: TargetElement,
    link: Locator,
    searched_in: str | Callable[[], str],
    full: Locator,
    first: bool,
    window_root: UIAElement | Callable[[], UIAElement],
    root_level: bool = False,
) -> TargetElement:
    __tracebackhide__ = True
    matches = _match_link(scope, root, link, full, first, use_index=True, root_level=root_level)
    # A migrated locator carries its ordinal as an index only in the UIA form, which is also how a
    # WinForms control is searched, through the agent or not.
    if link.tree == "windows":
        index = link.index
        native_tree = True
    elif is_winforms_element(root):
        native_tree = False
        index = winforms_form(link).index
    elif isinstance(root, WpfElement):
        native_tree = False
        index = link.index
    else:
        native_tree = False
        index = link.for_uia().index
    if index is not None and link.name_after_index is None:
        if getattr(matches, "indexed", False) and matches:
            return matches[0].as_live()
        if not getattr(matches, "indexed", False) and index < len(matches):
            return matches[index].as_live()
    if index is None and len(matches) == 1:
        return matches[0].as_live()
    searched_in = searched_in() if callable(searched_in) else searched_in
    if native_tree:
        searched_in += " in the native window tree"
    if index is not None:
        if getattr(matches, "indexed", False):
            if matches:
                return _named_after_index(matches[0].as_live(), link, index, searched_in, full)
            # An empty indexed result may still have matches before the index or has= filter.
            merged = cast(_IndexedMatches, matches).merged
            prefiltered = cast(_IndexedMatches, matches).prefiltered
            if not merged and prefiltered:
                raise ElementNotFoundError(
                    diagnose_no_has_match(prefiltered, link, searched_in, full)
                )
            if merged:
                raise ElementNotFoundError(
                    with_unreadable(
                        diagnose_index_out_of_range(merged, link, searched_in, full),
                        getattr(matches, "unreadable", None),
                    )
                )
        elif matches and index >= len(matches):
            raise ElementNotFoundError(
                with_unreadable(
                    diagnose_index_out_of_range(matches, link, searched_in, full),
                    getattr(matches, "unreadable", None),
                )
            )
        elif matches:
            return _named_after_index(matches[index].as_live(), link, index, searched_in, full)
    if len(matches) == 1:
        return matches[0].as_live()
    if not matches and link.has is not None and getattr(matches, "prefiltered", None):
        raise ElementNotFoundError(
            diagnose_no_has_match(cast(_HasMatches, matches).prefiltered, link, searched_in, full)
        )
    if not matches:
        diagnostic_root: UIAElement | None = None
        candidates: list[WpfElement] | None = None
        if isinstance(root, WpfElement) and link.tree is None and not link.where:
            # Ordinary UIA locators should report the same UIA candidates on either backend.
            with contextlib.suppress(NoUiaPeerError):
                diagnostic_root = (
                    (window_root() if callable(window_root) else window_root)
                    if first
                    else uia_of(root)
                )
        if isinstance(root, WpfElement) and diagnostic_root is None:
            near = Locator(tree="objects", depth=min(link.depth or 12, 12), allow_empty=True)
            candidates = cast(list[WpfElement], _compared_with(root, near)[:200])
        elif not isinstance(root, WpfElement):
            try:
                diagnostic_root = uia_of(root)
            except NoUiaPeerError:
                diagnostic_root = window_root() if callable(window_root) else window_root
        if link.tree == "windows":
            diagnostic = Diagnostic(
                kind="not_found",
                message=(
                    "Couldn't find the element. Check its locator or open the Spy.\n"
                    f"Details: No element matches {link.describe()} in the native window tree"
                ),
                locator=full.describe(),
                searched_in=searched_in,
                match_count=0,
            )
        else:
            diagnostic = diagnose_not_found(
                diagnostic_root, link, searched_in, full, diagnostic_elements=candidates
            )
        if isinstance(root, WpfElement) and isinstance(link.automation_id, str):
            hint = _wpf_id_hint(
                scope,
                root,
                window_root() if callable(window_root) else window_root,
                link.automation_id,
            )
            if hint:
                diagnostic = replace(diagnostic, hint=hint)
        error = ElementNotFoundError(
            with_unreadable(diagnostic, getattr(matches, "unreadable", None))
        )
        if candidates is not None:
            cast(Any, error).failed_candidates = candidates
        raise error
    raise AmbiguousElementError(diagnose_ambiguous(matches, link, searched_in, full))


#: Chains found missing during one page check: (window, links so far) -> the not-found error.
_missing_links: ContextVar[dict[tuple[Any, ...], ElementNotFoundError] | None] = ContextVar(
    "_missing_links", default=None
)


@contextlib.contextmanager
def shared_missing_scopes() -> Generator[None]:
    """Search a missing scope root once for every element inside it, within the block.

    A page check of a component that is not on screen would otherwise walk the whole window
    again for each of its elements (about 1.5 s each in a large WPF window) to rediscover that
    its root is missing. Only failures are remembered, and only inside the block; so are the
    elements that the missing ones are compared with. A list of the windows serves for a moment.
    """
    __tracebackhide__ = True
    token = _missing_links.set({})
    try:
        with shared_comparisons(), shared_window_lists():
            yield
    finally:
        _missing_links.reset(token)


@dataclass(frozen=True)
class _NodeOrdinals:
    """A window node's place among the application's window nodes, in window order.

    ``generated`` counts the nodes with the same generated label (x:Name, else type), which is the
    ordinal of a generated label. ``by_type`` counts the nodes with the same root type, which is
    what the type spelling of a step has always meant.
    """

    generated: int
    by_type: int


def _window_node_matches(
    link: Locator,
    root: WpfElement,
    managed: list[ManagedCondition],
    name: str,
    ordinals: _NodeOrdinals,
) -> bool:
    """Whether the window node (the HwndSource level above a root visual) matches the managed keys.

    A window node is labelled ``HwndSource: <root visual x:Name>``, or ``HwndSource: <root visual
    type>`` without an x:Name; a step may use either spelling, the x:Name first. Its text is the
    window title and its ordinal is its place among the application's window nodes with the same
    label (with the type spelling: with the same root type). Its CLR type is HwndSource.
    """
    __tracebackhide__ = True
    rest: list[ManagedCondition] = []
    ordinal = ordinals.generated
    for condition in managed:
        if condition.key == "type:Name":
            if property_matches("HwndSource", condition.value) or (
                name
                and property_matches(
                    labels.window_node_type(root.ref.type.name, name), condition.value
                )
            ):
                continue
            if not property_matches(labels.window_node_type(root.ref.type.name), condition.value):
                return False
            ordinal = ordinals.by_type
    for condition in managed:
        if condition.key in ("wpf:Ordinal", "wpf:OrdinalNo"):
            if not property_matches(ordinal, condition.value):
                return False
        elif condition.key in ("wpf:Text", "wpf:NameText"):
            rest.append(condition)
        elif condition.key == "type:FullName":
            if not property_matches("System.Windows.Interop.HwndSource", condition.value):
                return False
        elif condition.key == "type:Is":
            types = (
                "System.Windows.Interop.HwndSource",
                "System.Windows.PresentationSource",
                "System.Windows.Threading.DispatcherObject",
                "System.Object",
            )
            if not any(
                property_matches(candidate, condition.value)
                for full_name in types
                for candidate in (full_name, full_name.rsplit(".", 1)[-1])
            ):
                return False
        elif condition.key != "type:Name":
            return False
    return not rest or matches_root(root, rest)


class _Distinct:
    """The elements seen so far, by what tells two of a kind apart."""

    def __init__(self) -> None:
        __tracebackhide__ = True
        self._wpf: dict[tuple[str, str, int], WpfElement] = {}
        self._uia: dict[str, UIAElement] = {}
        #: Those without a runtime ID; only a comparison tells them apart.
        self._nameless: list[UIAElement] = []

    def add(self, element: TargetElement) -> bool:
        """Whether ``element`` was not seen before."""
        __tracebackhide__ = True
        if isinstance(element, WpfElement):
            peers = (*self._uia.values(), *self._nameless)
            if element.identity in self._wpf or any(map(element.same_as, peers)):
                return False
            self._wpf[element.identity] = element
            return True
        peer = cast(UIAElement, element)
        if any(other.same_as(peer) for other in self._wpf.values()):
            return False
        try:
            runtime_id = peer.runtime_id
        except UIAError:
            runtime_id = ""
        if not runtime_id:
            if any(map(peer.same_as, (*self._uia.values(), *self._nameless))):
                return False
            self._nameless.append(peer)
            return True
        if runtime_id in self._uia or any(map(peer.same_as, self._nameless)):
            return False
        self._uia[runtime_id] = peer
        return True


def _app_walk(scope: Scope, locator: Locator, final_all: bool) -> list[TargetElement]:
    """Search top-level windows and their descendants in window order.

    The default trees count windows as depth 1. The object tree puts a window node (the HwndSource
    level) at depth 1, the root visual at depth 2 and the root visual's object-tree children at 3.
    """
    __tracebackhide__ = True
    found: list[TargetElement] = []
    forms: set[bool] = set()
    unreadable: list[Any] = []
    readiness_errors: list[InspectorUnavailableError] = []
    diagnostic_elements: list[TargetElement] = []
    diagnostic_roots: list[TargetElement] = []
    node_ordinals: dict[str, int] = {}
    type_ordinals: dict[str, int] = {}
    distinct = _Distinct()
    windows = scope.app.top_level_windows()
    if locator.tree == "objects" and locator.uia_form is None:
        # Only a WPF window has an object tree; other windows of the application (a native
        # dialog, a splash screen) hold no candidates for this link.
        auto = runtime.get_config().backend == "auto"
        wpf_windows = [window for window in windows if auto and window.framework_id == "WPF"]
        if windows and not wpf_windows:
            locator.for_uia()  # raises the object-tree error
        windows = wpf_windows
    for window in windows:
        if locator.tree == "windows":
            native_link: Locator = replace(
                locator, depth=None if locator.depth is None else max(0, locator.depth - 1)
            )
            found.extend(_window_query(window, native_link, include_root=True))
            continue
        wpf_window = window.framework_id == "WPF" and runtime.get_config().backend == "auto"
        link = locator if wpf_window else locator.for_uia()
        if wpf_window and locator.tree is None:
            uia_link = locator.for_uia()
            uia_constraints = resolve_where(
                uia_link.where, uia_link.describe_link(), uia_link.taken(), uia_link.written
            )
            if all(isinstance(c, Condition) for c in uia_constraints):
                link = uia_link
        forms.add(wpf_window and link is locator)
        constraints = resolve_where(link.where, link.describe_link(), link.taken(), link.written)
        managed = [c for c in constraints if not isinstance(c, Condition)]
        uia = [c for c in constraints if isinstance(c, Condition)]
        # A WinForms window is searched through the agent only when the link has managed keys.
        winforms = (
            bool(managed)
            and not wpf_window
            and runtime.get_config().backend == "auto"
            and is_winforms_element(window)
        )
        if managed and not (wpf_window or winforms):
            continue
        try:
            root = (
                (route(window, force=True) if winforms else route(window))
                if managed or link.tree == "objects"
                else window
            )
        except InspectorUnavailableError as error:
            readiness_errors.append(error)
            continue
        objects = link.tree == "objects"
        diagnostic_roots.append(root)
        node_name = ""
        ordinals = _NodeOrdinals(0, 0)
        if isinstance(root, WpfElement) and objects:
            node_name = x_name(root)
            key = labels.window_node_type(root.ref.type.name, node_name)
            node_ordinals[key] = node_ordinals.get(key, 0) + 1
            type_name = root.ref.type.name
            type_ordinals[type_name] = type_ordinals.get(type_name, 0) + 1
            ordinals = _NodeOrdinals(node_ordinals[key], type_ordinals[type_name])

        def root_matches(
            root: TargetElement,
            window: UIAElement,
            node: bool,
            link: Locator = link,
            managed: list[ManagedCondition] = managed,
            uia: list[Condition] = uia,
            node_name: str = node_name,
            ordinals: _NodeOrdinals = ordinals,
        ) -> bool:
            __tracebackhide__ = True
            for name in ("automation_id", "name", "class_name", "control_type"):
                expected = getattr(link, name)
                if expected is not None:
                    actual = (
                        identity_value(root, name)
                        if isinstance(root, WpfElement)
                        else getattr(root, name)
                    )
                    if actual is None or not match_value(expected, actual):
                        return False
            if managed:
                if not isinstance(root, WpfElement):
                    return False
                if node:
                    if not _window_node_matches(link, root, managed, node_name, ordinals):
                        return False
                elif not matches_root(root, managed):
                    return False
            return all(
                matches_property(
                    c, read(root if c.spec.name == "VisibleOnScreen" else window, c.spec)
                )
                for c in uia
            )

        depth = link.depth
        candidates: list[TargetElement] = []
        if objects:
            # Window node, then the root visual it holds, then the root visual's descendants.
            if root_matches(root, window, True):
                candidates.append(root)
            if (depth is None or depth >= 2) and root_matches(root, window, False):  # pyright: ignore[reportGeneralTypeIssues]
                candidates.append(root)
            levels = None if depth is None else depth - 2
            if (levels is None or levels >= 1) and isinstance(root, WpfElement):
                child = replace(link, depth=levels, index=None, app_scope=False)
                found_below = wpf_query(root, child)
                unreadable.append(getattr(found_below, "unreadable", None))
                candidates.extend(found_below)
        else:
            if root_matches(root, window, False):
                candidates.append(root)
            if depth is None or depth > 1:
                child = replace(
                    link, depth=None if depth is None else depth - 1, index=None, app_scope=False
                )
                if isinstance(root, WpfElement):
                    found_below = wpf_query(root, child)
                    unreadable.append(getattr(found_below, "unreadable", None))
                    candidates.extend(found_below)
                else:
                    candidates.extend(
                        _window_query(root, child)
                        if child.tree == "windows"
                        else query_all(root, child)
                    )
        found.extend(candidate for candidate in candidates if distinct.add(candidate))
    readiness = ""
    if readiness_errors:
        readiness = "; inspector unavailable: " + "; ".join(
            str(error) for error in readiness_errors
        )
    if final_all:
        return [element.as_live() for element in found]
    # The index of the form the windows were searched with; WPF windows win in a mixed application.
    index = locator.for_uia().index if forms == {False} else locator.index
    if index is not None and found:
        if index < len(found):
            return [
                _named_after_index(found[index].as_live(), locator, index, "application", locator)
            ]
        raise ElementNotFoundError(
            with_unreadable(
                replace(
                    diagnose_index_out_of_range(found, locator, "application", locator),
                    message=diagnose_index_out_of_range(
                        found, locator, "application", locator
                    ).message
                    + readiness,
                ),
                merge_unreadable(unreadable),
            )
        )
    if len(found) > 1:
        raise AmbiguousElementError(diagnose_ambiguous(found, locator, "application", locator))
    if not found:
        for diagnostic_root in diagnostic_roots:
            if len(diagnostic_elements) >= 200 or diagnostics_are_quiet():
                break
            try:
                if isinstance(diagnostic_root, WpfElement) and locator.depth == 1:
                    nearby: list[TargetElement] = [diagnostic_root]
                elif isinstance(diagnostic_root, WpfElement):
                    nearby = _compared_with(diagnostic_root, _diagnostic_locator(locator))
                else:
                    nearby = elements_below(uia_of(diagnostic_root), None)
                diagnostic_elements.extend(nearby[: 200 - len(diagnostic_elements)])
            except WtkError:
                pass
        diagnostic = diagnose_not_found(
            None, locator, "application", locator, diagnostic_elements=diagnostic_elements
        )
        raise ElementNotFoundError(
            with_unreadable(
                replace(diagnostic, message=diagnostic.message + readiness),
                merge_unreadable(unreadable),
            )
        )
    return [found[0].as_live()]


def _hosting_window(scope: Scope, element: TargetElement) -> UIAElement:
    """The top-level window that holds an element found at application level.

    It is only needed for the diagnostics and hints of the links below the element; when it
    cannot be found the application's main window stands in for it.
    """
    __tracebackhide__ = True
    try:
        peer = uia_of(element)
    except NoUiaPeerError:
        return resolve_window(scope.app, None)
    try:
        windows = scope.app.top_level_windows()
        node: UIAElement | None = peer
        while node is not None:
            for window in windows:
                if window.same_as(node):
                    return window
            node = node.parent()
    except WtkError:
        pass
    return peer


def _walk(scope: Scope, locator: Locator, final_all: bool) -> list[TargetElement]:
    __tracebackhide__ = True
    if locator.app_scope:
        return _app_walk(scope, locator, final_all)
    links = locator.chain()
    # A link found at application level (a dialog, a popup, any window's descendant) anchors the
    # links below it: they resolve inside that element, whatever the page's own window is.
    anchored = max((index for index, link in enumerate(links) if link.app_scope), default=-1)
    root: TargetElement
    if anchored >= 0:
        anchor = links[anchored]
        try:
            root = _app_walk(scope, replace(anchor, within=None), False)[0]
        except LocatorError as exc:
            wrapped = type(exc)(diagnose_within_failed(anchor, exc.diagnostic, locator))
            if isinstance(exc, ElementNotFoundError):
                cast(Any, wrapped).failed_link = anchor
            raise wrapped from None
        anchor_root = root

        def hosting_window() -> UIAElement:
            __tracebackhide__ = True
            return _hosting_window(scope, anchor_root)

        window_root = hosting_window
        context_roots: list[TargetElement] = [root]
        context_suffix = "application"
        node_anchor = is_window_node(anchor)
    else:
        node_anchor = False
        window_root = resolve_window(scope.app, locator.window or scope.window)
        runtime.note_window(window_root)
        root = route(window_root)
        context_roots = [window_root]
        context_suffix = ""

    def searched_in() -> str:
        __tracebackhide__ = True
        parts = [element.info().short() for element in reversed(context_roots)]
        parts = [part for i, part in enumerate(parts) if part and (i == 0 or part != parts[i - 1])]
        if len(parts) > 8:
            parts = [*parts[:3], f"... ({len(parts) - 6} ancestors)", *parts[-3:]]
        return " in ".join(part for part in (*parts, context_suffix) if part)

    missing = _missing_links.get()
    window_key = (
        (
            (root.ref.session_id, root.ref.object_id, root.ref.generation)
            if isinstance(root, WpfElement)
            else (root.native_window_handle, root.runtime_id)
        )
        if missing is not None and anchored >= 0
        else (
            (window_root.native_window_handle, window_root.runtime_id)
            if missing is not None and not callable(window_root)
            else ()
        )
    )
    for position, link in enumerate(links):
        if position <= anchored:
            continue
        last = position == len(links) - 1
        first = position == 0
        # The only child of a window node is its root visual: the link below it starts there.
        below_node = node_anchor and position == anchored + 1
        if last and final_all:
            return [
                m.as_live()
                for m in _match_link(scope, root, link, locator, first, root_level=below_node)
            ]
        key = (*window_key, *(item.describe_link() for item in links[: position + 1]))
        try:
            known = missing.get(key) if missing is not None else None
            if known is not None:
                raise ElementNotFoundError(known.diagnostic)
            try:
                element = _resolve_link(
                    scope, root, link, searched_in, locator, first, window_root, below_node
                )
            except ElementNotFoundError as exc:
                if missing is not None:
                    missing[key] = exc
                raise
        except LocatorError as exc:
            if isinstance(exc, ElementNotFoundError):
                cast(Any, exc).failed_parent = root
                cast(Any, exc).failed_link = link
                cast(Any, exc).failed_window_node = below_node or (first and link.tree == "objects")
            if last:
                raise
            wrapped = type(exc)(diagnose_within_failed(link, exc.diagnostic, locator))
            if isinstance(exc, ElementNotFoundError):
                if hasattr(exc, "failed_candidates"):
                    cast(Any, wrapped).failed_candidates = cast(Any, exc).failed_candidates
                cast(Any, wrapped).failed_parent = root
                cast(Any, wrapped).failed_link = link
                cast(Any, wrapped).failed_window_node = below_node or (
                    first and link.tree == "objects"
                )
            raise wrapped from None
        if last:
            if link.item is None:
                return [element]
            return [_apply_item(element, link, searched_in(), locator)]
        context_roots.append(element)
        root = element
    raise AssertionError("a locator chain always has at least one link")  # pragma: no cover


def _again_if_stale[T](lookup: Callable[[], T]) -> T:
    """Run a lookup; if a handle it used went stale, run it once more from the locator.

    A lookup resolves its window and every link below it from scratch, so running it again
    re-resolves the scope root and each link on fresh handles. It only reads, so repeating it is
    safe; one repeat suffices, because a second stale handle in a row is a real failure, which
    the caller's own polling reports with the element diagnostic instead of hiding.
    """
    __tracebackhide__ = True
    try:
        return lookup()
    except (InspectorError, UIAError) as error:
        if not is_stale(error):
            raise
        log.debug("A handle went stale during a lookup; resolving it again from its locator")
    return lookup()


def wait_link(scope: Scope, locator: Locator, state: str) -> tuple[bool, TargetElement | None]:
    """Try an agent wait for one bounded chunk; return (eligible, element)."""
    __tracebackhide__ = True
    return _again_if_stale(lambda: _wait_link(scope, locator, state))


def _wait_link(scope: Scope, locator: Locator, state: str) -> tuple[bool, TargetElement | None]:
    __tracebackhide__ = True
    links = locator.chain()
    link = links[-1]
    if (
        any(candidate.app_scope for candidate in links)
        or state not in ("attached", "visible", "enabled")
        or link.item is not None
    ):
        return False, None
    if any(candidate.any_of or candidate.has is not None for candidate in links):
        # One wire query cannot express alternatives or has= filters: poll normally.
        return False, None
    try:
        constraints = resolve_where(link.where, link.describe_link(), link.taken(), link.written)
        # Probe translation before resolving the window; unsupported filters keep polling.
        translate(link, tuple(constraints), None, root_level=len(links) == 1)
    except UnsupportedQuery:
        return False, None
    if runtime.get_config().backend == "auto" and locator_deadline() - time.monotonic() <= 0.2:
        with diagnostic_query_budget():
            return True, resolve(scope, locator)
    window = resolve_window(scope.app, locator.window or scope.window)
    runtime.note_window(window)
    root = route(window)
    if not isinstance(root, WpfElement) or "waits" not in root.client.session.features:
        return False, None
    searched_in = window.info().short()
    for position, outer in enumerate(links[:-1]):
        try:
            root = _resolve_link(scope, root, outer, searched_in, locator, position == 0, window)
        except LocatorError as exc:
            raise type(exc)(diagnose_within_failed(outer, exc.diagnostic, locator)) from None
        searched_in = " in ".join(part for part in (root.info().short(), searched_in) if part)
    if not isinstance(root, WpfElement):
        return False, None
    deadline = locator_deadline()
    remaining = deadline - time.monotonic()
    if remaining <= 0.2:
        with diagnostic_query_budget():
            return True, resolve(scope, locator)
    wire = replace(
        translate(link, tuple(constraints), root.ref, root_level=len(links) == 1), index=link.index
    )
    # Outer links and implicit popup search must be revisited at the polling cadence.
    chunk_ms = 100 if len(links) > 1 or (locator.window is None and scope.window is None) else 2000
    try:
        result = root.client.wait_until(
            WaitCondition("exists" if state == "attached" else state, wire),
            timeout_ms=max(1, min(chunk_ms, int((remaining - 0.15) * 1000))),
            deadline=deadline,
        )
    except InspectorDeadlineError as error:
        if error.code != "limitExceeded" or error.busy or time.monotonic() >= deadline:
            raise
        return True, resolve(scope, locator)
    if result.satisfied and result.handle is not None:
        # Normal resolution enforces ambiguity, popup and index semantics.
        resolved = _resolve_link(scope, root, link, searched_in, locator, len(links) == 1, window)
        if isinstance(resolved, WpfElement) and resolved.ref == result.handle:
            return True, WpfElement(root.client, result.handle, root.process_id)
        return True, resolved
    # Resolve normally to preserve last-error diagnostics and popup fallback.
    element = _resolve_link(scope, root, link, searched_in, locator, len(links) == 1, window)
    return True, element


@query_budget()
def resolve(scope: Scope, locator: Locator) -> TargetElement:
    """Resolve ``locator`` to exactly one live element, or raise a ``LocatorError``."""
    __tracebackhide__ = True
    return _again_if_stale(lambda: _walk(scope, locator, final_all=False)[0])


@query_budget()
def resolve_all(scope: Scope, locator: Locator) -> list[TargetElement]:
    """All matches of the locator's final link (``index`` and ``item`` ignored); may be empty."""
    __tracebackhide__ = True
    return _again_if_stale(lambda: _walk(scope, locator, final_all=True))


# -- grid rows and cells --------------------------------------------------------------------------


def _item_error(
    message: str, searched_in: str, full: Locator, count: int, headline: str
) -> ElementNotFoundError:
    __tracebackhide__ = True
    return ElementNotFoundError(
        Diagnostic(
            kind="index_out_of_range",
            message=message,
            locator=full.describe(),
            searched_in=searched_in,
            match_count=count,
            headline=headline,
        )
    )


def _missing_column(column: str, headers: list[str]) -> tuple[str, float | None]:
    """The first sentence for a column that isn't there, and when to stop waiting for it.

    A grid may still be adding its columns, so only what is clearly a misspelt name of one that
    is there ends the wait early.
    """
    __tracebackhide__ = True
    if not headers:
        return f"{{target}} has no column {quote(column)}. It has no columns with a name.", None
    names = ", ".join(quote(name) for name in headers)
    said = f"{{target}} has no column {quote(column)}. Its columns are {names}."
    close = get_close_matches(column.casefold(), [name.casefold() for name in headers], 1, 0.7)
    digits = re.sub(r"\D", "", column)
    typo = bool(close) and re.sub(r"\D", "", close[0]) == digits
    return said, _MISSPELT_SECONDS if typo else None


def _apply_item(
    element: TargetElement, link: Locator, searched_in: str, full: Locator
) -> TargetElement:
    __tracebackhide__ = True
    item: ItemSelector | None = link.item
    if item is None:
        return element
    from wintestkit.engine.actions import (
        grid_data_rows,
        grid_header_index,
        grid_headers,
        grid_visible_columns,
    )

    data_rows = grid_data_rows(element, item.row + 1)
    grid_target = element
    element = uia_of(element)
    rows, columns = len(data_rows), patterns.grid_size(element)[1]
    columns_shown = columns
    short = element.info().short()
    if item.row >= rows:
        raise _item_error(
            f"row={item.row} is out of range: {short} has {rows} rows",
            searched_in,
            full,
            rows,
            f"{{target}} has {count_of(rows, 'row', 'rows')}, "
            f"so there is no row {item.row} (the first is 0).",
        )
    if item.kind == "row":
        row = data_rows[item.row].element
        return row.as_live()

    column = item.column
    if isinstance(column, str):
        column_index = grid_header_index(grid_target, column)
        if column_index is None:
            headers = grid_headers(grid_target)
            listed = ", ".join(headers) or "none"
            headline, settled_after = _missing_column(column, [name for name in headers if name])
            raise ElementNotFoundError(
                Diagnostic(
                    kind="not_found",
                    message=f"No column {quote(column)} in {short} (columns: {listed})",
                    locator=full.describe(),
                    searched_in=searched_in,
                    match_count=0,
                    headline=headline,
                    settled_after=settled_after,
                )
            )
        column = column_index
    else:
        assert column is not None
        visible = grid_visible_columns(grid_target)
        column = visible[column] if 0 <= column < len(visible) else columns
        columns_shown = len(visible)
    assert column is not None
    if column >= columns:
        raise _item_error(
            f"column={item.column} is out of range: {short} has {columns_shown} columns",
            searched_in,
            full,
            columns_shown,
            f"{{target}} has {count_of(columns_shown, 'column', 'columns')}, "
            f"so there is no column {item.column} (the first is 0).",
        )
    return data_rows[item.row].cell(column).as_live()
