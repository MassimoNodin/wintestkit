"""Generate verified, editable locator suggestions for UI Automation elements."""

from __future__ import annotations

import json
import keyword
import logging
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, cast

from wintestkit.backends.element import TargetElement, WpfElement, uia_of
from wintestkit.engine.locator import Locator, Matcher, WindowLocator
from wintestkit.engine.names import written_name
from wintestkit.engine.query import query_all
from wintestkit.errors import WtkError

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.uia.element import ElementInfo, UIAElement

log = logging.getLogger("wintestkit.suggest")


class WindowSelectedError(WtkError):
    """The selected element is a top-level window, which has no element locator."""


def _typed_name(element: TargetElement) -> str:
    """The typed element (``Slider``, ``TextBox``) to declare, or ``Element`` when none fits."""
    from wintestkit import controls

    bound = controls.looks_like(element)
    return bound.__name__.removeprefix("Bound") if bound is not None else "Element"


def _fitting_name(element: TargetElement) -> str:
    """``_typed_name``, or ``Element`` when the typed declaration would fail its check in a test."""
    name = _typed_name(element)
    return name if name == "Element" or _fits_type(name, element) else "Element"


@dataclass(frozen=True)
class Suggestion:
    locator: Locator
    code: str
    attribute_name: str
    helpers: tuple[tuple[str, str, Locator], ...]
    unique: bool
    match_count: int
    strategy: str
    window: tuple[str, WindowLocator] | None = None
    #: The typed element the code declares (``Button``, ``TextBox``, ... or ``Element``).
    element_class: str = "Element"
    #: Whether resolving the locator now gives exactly the selected control (``None``: not
    #: checked). A unique match on another control is ``False``.
    verified: bool | None = None
    #: How many controls the locator matches before its ``index`` applies (``None``: unknown).
    candidate_matches: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "locator": self.locator.to_dict(),
            "code": self.code,
            "attributeName": self.attribute_name,
            "helpers": [
                {"attributeName": name, "code": code, "locator": locator.to_dict()}
                for name, code, locator in self.helpers
            ],
            "unique": self.unique,
            "matchCount": self.match_count,
            "strategy": self.strategy,
        }
        if self.window is not None:
            data["window"] = {"code": self.window[0], "locator": self.window[1].to_dict()}
        return data


def attribute_name_for(info: ElementInfo, locator: Locator | None = None) -> str:
    """A Python attribute name for the element, from its name, automation id, x:Name or type.

    A peerless WPF object (a Border in a template) has no name, automation id or control type,
    so the x:Name its locator uses, else its CLR type, names it instead of ``_1``.
    """
    x_name = next(
        (
            value
            for key, value in (locator.where if locator is not None and locator.where else ())
            if key == "clr:Name" and isinstance(value, str)
        ),
        "",
    )
    clr_type = (
        re.split(r"[.+]", info.class_name)[-1]
        if info.framework_id in ("WPF", "WinForms") and info.class_name
        else ""
    )
    source = (
        info.name
        or info.automation_id
        or x_name
        or (f"{info.control_type}_1" if info.control_type else f"{clr_type}_1" if clr_type else "")
    )
    source = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", source)
    source = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", source)
    name = re.sub(r"[^\w]+", "_", source, flags=re.UNICODE).strip("_").lower()
    if not name:
        name = (info.control_type or clr_type).lower() + "_1"
    if name == "_1":
        name = "element_1"
    if name[0].isdigit():
        name = "_" + name
    if not name.isidentifier():
        name = re.sub(r"[^a-z0-9_]", "_", name)
        if not name or not name.isidentifier():
            name = "element_1"
    if keyword.iskeyword(name):
        name += "_"
    return name


def _own_name(info: ElementInfo, private: bool, locator: Locator | None = None) -> str:
    """The attribute name of the selected control, without its name when that is withheld."""
    return attribute_name_for(replace(info, name="") if private else info, locator)


def _render_matcher(value: Matcher) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    flags = [
        label
        for bit, label in (
            (re.I, "re.IGNORECASE"),
            (re.M, "re.MULTILINE"),
            (re.S, "re.DOTALL"),
            (re.X, "re.VERBOSE"),
            (re.A, "re.ASCII"),
        )
        if value.flags & bit
    ]
    suffix = ", " + " | ".join(flags) if flags else ""
    return f"re.compile({json.dumps(value.pattern, ensure_ascii=False)}{suffix})"


def _properties(loc: Locator) -> list[tuple[str, Any]]:
    fields = (
        ("automation_id", "AutomationId"),
        ("control_type", "ControlType"),
        ("name", "Name"),
        ("class_name", "ClassName"),
    )
    return [
        (name, value) for field, name in fields if (value := getattr(loc, field)) is not None
    ] + [(written_name(key), value) for key, value in loc.where]


def _value(value: Any) -> str:
    return (
        _render_matcher(cast(Matcher, value))
        if isinstance(value, (str, re.Pattern))
        else repr(value)
    )


def _pair(properties: list[tuple[str, Any]]) -> str:
    if len(properties) == 1:
        return f"{_value(properties[0][0])}, {_value(properties[0][1])}"
    names = ", ".join(_value(name) for name, _ in properties)
    values = ", ".join(_value(value) for _, value in properties)
    return f"[{names}], [{values}]"


def _render_call(kind: str, properties: list[tuple[str, Any]], parts: list[str]) -> str:
    result = f"{kind}({', '.join(parts)})"
    if len(result) > 100 and len(properties) > 1:
        names, values = _pair(properties).split("], [", 1)
        rest = ", ".join(parts[1:])
        return (
            f"{kind}(\n    {names}],\n    [{values}," + (f"\n    {rest}," if rest else "") + "\n)"
        )
    return result


def render_element_code(loc: Locator, within_attr: str | None = None, kind: str = "Element") -> str:
    properties = _properties(loc)
    parts = [_pair(properties)] if properties else []
    for key in ("index", "depth", "tree"):
        value = getattr(loc, key)
        if value is not None:
            parts.append(f"{key}={_value(value)}")
    if loc.any_of:
        parts.append(
            "any_of=[" + ", ".join(f"({_pair(_properties(alt))})" for alt in loc.any_of) + "]"
        )
    if loc.has is not None:
        parts.append(f"has={render_element_code(loc.has)}")
    if loc.within is not None:
        parts.append(f"within={within_attr or render_element_code(loc.within)}")
    if loc.window is not None:
        parts.append(f"window={render_window_code(loc.window)}")
    if loc.item is not None:
        raise ValueError(
            "Cannot create an element declaration for this item. Select an element instead."
        )
    return _render_call(kind, properties, parts)


def render_window_code(wl: WindowLocator) -> str:
    properties: list[tuple[str, Any]] = [
        (name, value)
        for name, value in (
            ("Name", wl.title),
            ("ClassName", wl.class_name),
            ("AutomationId", wl.automation_id),
        )
        if value is not None
    ]
    properties.extend((written_name(key), value) for key, value in wl.where)
    parts = [_pair(properties)] if properties else []
    for key in ("process", "index"):
        value = getattr(wl, key)
        if value is not None:
            parts.append(f"{key}={_value(value)}")
    return _render_call("Window", properties, parts)


def _usable_name(name: str) -> bool:
    return (
        bool(name.strip())
        and len(name) <= 60
        and re.search(r"\d{4,}|\d{1,2}[:/]\d{2}", name) is None
    )


def _candidates(element: UIAElement, private: bool = False) -> list[tuple[str, Locator]]:
    candidates: list[tuple[str, Locator]] = []
    if element.automation_id and not element.automation_id.isdecimal():
        candidates.append(
            (
                "automation_id",
                Locator(automation_id=element.automation_id, control_type=element.control_type),
            )
        )
    usable = not private and _usable_name(element.name)
    if usable:
        candidates.append(("name", Locator(control_type=element.control_type, name=element.name)))
    if element.class_name:
        candidates.append(
            (
                "class_name",
                Locator(
                    control_type=element.control_type,
                    class_name=element.class_name,
                    name=element.name if usable else None,
                ),
            )
        )
    return candidates


def _unique_candidate(
    element: UIAElement, root: UIAElement, typed: bool = False, private: bool = False
) -> tuple[str, Locator] | None:
    """The first strategy that finds exactly ``element``.

    With ``typed`` the declaration names its control type (``ComboBox(...)``), so a locator that
    is still unique without the ``control_type`` filter is preferred: a typed element never needs
    one, and a custom control that reports ``Custom`` would not match it anyway.
    """
    for strategy, locator in _candidates(element, private):
        matches = query_all(root, locator)
        if len(matches) == 1 and matches[0].same_as(element):
            if typed and locator.control_type is not None:
                loose = replace(locator, control_type=None)
                found = query_all(root, loose)
                if len(found) == 1 and found[0].same_as(element):
                    return strategy, loose
            return strategy, locator
    return None


def _ancestors(element: UIAElement, top: UIAElement) -> list[UIAElement]:
    ancestors: list[UIAElement] = []
    parent = element.parent()
    for _ in range(5):
        if parent is None or parent.same_as(top) or parent.same_as(element):
            break
        if any(parent.same_as(prior) for prior in ancestors):
            break
        ancestors.append(parent)
        parent = parent.parent()
    return ancestors


def _stable_locator(
    element: UIAElement, top: UIAElement, helper_depth: int, private: bool = False
) -> tuple[str, Locator, tuple[tuple[str, str, Locator], ...]] | None:
    """``private`` keeps the element's own name (not its ancestors') out of the locator."""
    typed = helper_depth == 0 and _typed_name(element) != "Element"
    candidate = _unique_candidate(element, top, typed, private)
    if candidate is not None:
        return candidate[0], candidate[1], ()
    if helper_depth >= 2:
        return None
    for ancestor in _ancestors(element, top):
        if ancestor.control_type in ("Pane", "Custom") and not (
            ancestor.name or ancestor.automation_id
        ):
            continue
        scoped = _unique_candidate(element, ancestor, typed, private)
        if scoped is None:
            continue
        helper = _stable_locator(ancestor, top, helper_depth + 1)
        if helper is None:
            continue
        _, helper_locator, helpers = helper
        helper_name = attribute_name_for(ancestor.info())
        used = {name for name, _, _ in helpers} | {_own_name(element.info(), private)}
        while helper_name in used:
            helper_name += "_scope"
        prior_name = helpers[-1][0] if helpers else None
        helpers += ((helper_name, render_element_code(helper_locator, prior_name), helper_locator),)
        return "within", replace(scoped[1], within=helper_locator), helpers
    return None


def _top_window(element: UIAElement, app: App | None) -> UIAElement:
    windows = app.top_level_windows() if app is not None else []
    current = element
    seen: list[UIAElement] = []
    for _ in range(100):
        if any(current.same_as(window) for window in windows):
            return current
        if app is None and current.control_type == "Window":
            return current
        parent = current.parent()
        if parent is None or (parent.control_type == "Pane" and parent.name == "Desktop"):
            return current
        if any(parent.same_as(prior) for prior in seen) or parent.same_as(current):
            raise WtkError(
                "Couldn't find the element's window. Select it again.\nDetails: "
                "The accessibility tree contains a cycle."
            )
        seen.append(current)
        current = parent
    raise WtkError(
        "Couldn't find the element's window. Select it again.\nDetails: "
        "The ancestor chain exceeds 100 nodes."
    )


def _window_owner(process_id: int, app: App | None) -> tuple[App | None, str | None]:
    """The application whose windows hold an element of ``process_id``, and the exe a window
    locator must name with ``process=``: ``None`` for the application under test.

    An element of another exe (a helper process the application starts, or any app picked while
    the Spy shows other apps) is searched among that exe's windows, as ``Window(process=...)``
    does when the test runs.
    """
    from wintestkit.app import App
    from wintestkit.errors import AppNotRunningError
    from wintestkit.uia import win32

    if app is not None and process_id in app.pids:
        return app, None
    name = dict(win32.list_processes()).get(process_id)
    if not name or (app is not None and app.matches_process(name)):
        return app, None
    try:
        return App.attach(process=name), name
    except AppNotRunningError:
        return app, None


def _window_locator(top: UIAElement, app: App | None, process: str | None = None) -> WindowLocator:
    window_locator = WindowLocator(title=top.name or None, process=process)
    windows = app.top_level_windows() if app is not None else [top]
    same_title = [window for window in windows if window.name == top.name]
    if top.class_name == "#32770" or len(same_title) > 1:
        window_locator = replace(window_locator, class_name=top.class_name or None)
    same_class = [window for window in same_title if window.class_name == top.class_name]
    if len(same_title) > 1 and len(same_class) > 1:
        position = next(index for index, window in enumerate(same_class) if window.same_as(top))
        window_locator = replace(window_locator, index=position)
    return window_locator


def _wpf_candidates(element: WpfElement) -> list[tuple[str, Locator]]:
    from wintestkit.engine.managed import operation_deadline
    from wintestkit.inspector.paths import PathSegment

    candidates: list[tuple[str, Locator]] = []
    automation_id = element.automation_id
    if automation_id and not automation_id.isdecimal() and _usable_name(automation_id):
        candidates.append(("automation_id", Locator(automation_id=automation_id)))
    try:
        values, _ = element.client.read(
            element.ref.object_id,
            element.ref.generation,
            [(PathSegment("property", "Name"),)],
            deadline=operation_deadline(2),
        )
        value = values[0].value
        if value.status == "ok" and isinstance(value.scalar, str) and _usable_name(value.scalar):
            candidates.append(
                (
                    "x_name",
                    Locator(
                        where=(("type:Is", element.ref.type.full_name), ("clr:Name", value.scalar))
                    ),
                )
            )
    except WtkError:
        pass
    candidates.append(
        (
            "type_name",
            Locator(
                name=element.name if _usable_name(element.name) else None,
                where=(("type:Is", element.ref.type.full_name),),
            ),
        )
    )
    return candidates


def _suggest_wpf(
    element: WpfElement,
    app: App | None,
    ancestors: tuple[WpfElement, ...],
    private: bool = False,
) -> Suggestion:
    from wintestkit.engine.managed import query_budget
    from wintestkit.engine.resolve import Scope, resolve
    from wintestkit.engine.wpf_resolve import query, route
    from wintestkit.uia.element import from_handle

    owner, process = _window_owner(element.process_id, app)
    if owner is None:
        from wintestkit.app import App

        owner = App.attach(pid=element.process_id)
    if app is None:
        app = owner
    hwnd = element.state().window_handle
    if not hwnd:
        raise WtkError("Couldn't find the element's window. Select it again.")
    top = _top_window(from_handle(hwnd), owner)
    window = _window_locator(top, owner, process)
    element_class = _fitting_name(element)

    @query_budget()
    def build() -> Suggestion:
        root = route(top, force=True)
        assert isinstance(root, WpfElement)
        candidates = _wpf_candidates(element)
        if private:
            candidates = [
                (strategy, replace(locator, name=None) if locator.name is not None else locator)
                for strategy, locator in candidates
            ]
        fallback_strategy, fallback = candidates[0]
        count = 0

        def verified(locator: Locator) -> tuple[bool, int]:
            current = root
            for link in locator.chain():
                found = query(current, link, use_index=link.index is not None)
                if not found.complete:
                    return False, len(found)
                if link.index is not None:
                    if found.indexed:
                        current = found[0]
                    elif link.index < len(found):
                        current = found[link.index]
                    else:
                        return False, len(found)
                elif len(found) == 1:
                    current = found[0]
                else:
                    return False, len(found)
            if not current.same_as(element):
                return False, 1
            resolved = resolve(Scope(app, window), locator)
            return isinstance(resolved, WpfElement) and resolved.same_as(element), 1

        def result(
            strategy: str,
            locator: Locator,
            unique: bool,
            matches: int,
            helpers: tuple[tuple[str, str, Locator], ...] = (),
        ) -> Suggestion:
            name = _own_name(element.info(), private, locator)
            return Suggestion(
                locator,
                render_element_code(locator, helpers[-1][0] if helpers else None, element_class),
                name,
                helpers,
                unique,
                matches,
                strategy,
                (render_window_code(window), window),
                element_class=element_class,
                verified=unique,
            )

        for strategy, locator in candidates:
            try:
                ok, matches = verified(locator)
                if locator == fallback:
                    count = matches
                if ok:
                    return result(strategy, locator, True, 1)
            except Exception:
                continue
        for ancestor in ancestors:
            try:
                for _, parent_locator in _wpf_candidates(ancestor):
                    parent_matches = query(root, parent_locator)
                    if (
                        not parent_matches.complete
                        or len(parent_matches) != 1
                        or not parent_matches[0].same_as(ancestor)
                    ):
                        continue
                    helper_name = attribute_name_for(ancestor.info())
                    if helper_name == _own_name(element.info(), private):
                        helper_name += "_scope"
                    helpers = ((helper_name, render_element_code(parent_locator), parent_locator),)
                    for _, locator in candidates:
                        scoped = replace(locator, within=parent_locator)
                        ok, _ = verified(scoped)
                        if ok:
                            return result("within", scoped, True, 1, helpers)
            except Exception:
                continue
        base = candidates[-1][1]
        try:
            matches = query(root, base)
            if matches.complete:
                for position, match in enumerate(matches):
                    if match.same_as(element):
                        indexed = replace(base, index=position)
                        ok, _ = verified(indexed)
                        if ok:
                            return result("index", indexed, True, 1)
        except Exception:
            pass
        return result(fallback_strategy, fallback, False, count)

    return build()


def suggest_locator(
    el: TargetElement,
    app: App | None = None,
    *,
    ancestors: tuple[WpfElement, ...] = (),
    verify: bool = False,
    private: bool = False,
) -> Suggestion:
    """The best locator for ``el``.

    ``verify`` also resolves a UI Automation suggestion the way a test would and compares the
    result with ``el`` (``verified``, ``candidate_matches``); it needs the project's configuration
    scope. A WPF object-tree suggestion is always verified that way while it is built.
    ``private`` (a password or other sensitive control) keeps the control's name out of the
    locator and the attribute name.
    """
    if isinstance(el, WpfElement):
        return _suggest_wpf(el, app, ancestors, private)
    el = uia_of(el)
    owner, process = _window_owner(el.process_id, app)
    top = _top_window(el, owner)
    if top.same_as(el):
        raise WindowSelectedError("Select an element inside the window to generate its locator.")
    window_locator = _window_locator(top, owner, process)
    stable = _stable_locator(el, top, 0, private)
    if stable is not None:
        strategy, locator, helpers = stable
    else:
        root = top
        helpers = ()
        for ancestor in _ancestors(el, top):
            if not ancestor.name:
                continue
            helper = _stable_locator(ancestor, top, 1)
            if helper is None:
                continue
            _, helper_locator, helpers = helper
            helper_name = attribute_name_for(ancestor.info())
            while helper_name in {name for name, _, _ in helpers} | {_own_name(el.info(), private)}:
                helper_name += "_scope"
            prior_name = helpers[-1][0] if helpers else None
            helpers += (
                (helper_name, render_element_code(helper_locator, prior_name), helper_locator),
            )
            root = ancestor
            break
        base = Locator(control_type=el.control_type, class_name=el.class_name or None)
        matches = query_all(root, base)
        position = next((index for index, match in enumerate(matches) if match.same_as(el)), None)
        if position is None:
            raise WtkError("The selected element is no longer in its window. Select it again.")
        locator = replace(base, index=position, within=helpers[-1][2] if helpers else None)
        strategy = "index"
    within_name = helpers[-1][0] if helpers else None
    element_class = _fitting_name(el) if verify else _typed_name(el)
    verified: bool | None = None
    found_count: int | None = None
    if verify and owner is not None:
        verified, found_count = verify_locator(owner, window_locator, locator, el)
    match_count = found_count if found_count is not None and locator.index is None else 1
    return Suggestion(
        locator,
        render_element_code(locator, within_name, element_class),
        _own_name(el.info(), private),
        helpers,
        match_count == 1,
        match_count,
        strategy,
        (render_window_code(window_locator), window_locator),
        element_class=element_class,
        verified=verified,
        candidate_matches=found_count,
    )


def suggest_within(
    element: TargetElement, scope: TargetElement, *, private: bool = False
) -> Suggestion | None:
    """The best locator for ``element`` searched beneath ``scope`` (a component's root or a
    window): the declaration to add to the class that owns that scope.

    ``None`` when ``element`` cannot be found beneath ``scope``. ``verified`` is left unset: the
    caller resolves the locator under each mount of the owning class. Needs the project's
    configuration scope.
    """
    if isinstance(element, WpfElement):
        return _wpf_within(element, scope, private)
    el = uia_of(element)
    top = uia_of(scope)
    stable = _stable_locator(el, top, 0, private)
    if stable is not None:
        strategy, locator, helpers = stable
    else:
        base = Locator(control_type=el.control_type, class_name=el.class_name or None)
        matches = query_all(top, base)
        position = next((index for index, match in enumerate(matches) if match.same_as(el)), None)
        if position is None:
            return None
        strategy, locator, helpers = "index", replace(base, index=position), ()
    element_class = _fitting_name(el)
    return Suggestion(
        locator,
        render_element_code(locator, helpers[-1][0] if helpers else None, element_class),
        _own_name(el.info(), private),
        helpers,
        True,
        1,
        strategy,
        element_class=element_class,
    )


def _wpf_within(element: WpfElement, scope: TargetElement, private: bool) -> Suggestion | None:
    from wintestkit.engine.managed import query_budget
    from wintestkit.engine.wpf_resolve import query, route

    @query_budget()
    def build() -> Suggestion | None:
        root = scope if isinstance(scope, WpfElement) else route(uia_of(scope), force=True)
        if not isinstance(root, WpfElement):
            return None
        element_class = _fitting_name(element)
        candidates = _wpf_candidates(element)
        if private:
            candidates = [(strategy, replace(loc, name=None)) for strategy, loc in candidates]

        def described(strategy: str, locator: Locator) -> Suggestion:
            name = _own_name(element.info(), private, locator)
            code = render_element_code(locator, None, element_class)
            return Suggestion(
                locator, code, name, (), True, 1, strategy, element_class=element_class
            )

        for strategy, locator in candidates:
            found = query(root, locator)
            if found.complete and len(found) == 1 and found[0].same_as(element):
                return described(strategy, locator)
        base = candidates[-1][1]
        found = query(root, base)
        if found.complete:
            for position, match in enumerate(found):
                if match.same_as(element):
                    return described("index", replace(base, index=position))
        return None

    return build()


def _fits_type(element_class: str, element: TargetElement) -> bool:
    """Whether the control passes the check a typed declaration makes on every resolution."""
    from wintestkit import controls
    from wintestkit.uia import patterns

    declared = getattr(controls, f"Bound{element_class}")
    try:
        if declared.required_patterns:
            return all(
                any(patterns.has_pattern(element, name) for name in spec.split("|"))
                for spec in declared.required_patterns
            )
        accepted = declared.accepted_control_types
        return not accepted or element.control_type in accepted
    except Exception:
        log.debug("could not check the control against %s", element_class, exc_info=True)
        return True


def verify_locator(
    app: App, window: WindowLocator | None, locator: Locator, element: TargetElement
) -> tuple[bool | None, int | None]:
    """Resolve ``locator`` the way a test would and compare the result with ``element``.

    The first value is ``True`` only when the strict single-match resolution returns the very same
    control (a unique match on a different control is ``False``) and ``None`` when the check could
    not be made. The second is how many controls match before the locator's ``index`` applies.
    """
    from wintestkit.engine.diagnose import quiet_diagnostics
    from wintestkit.engine.resolve import Scope, resolve, resolve_all

    scope = Scope(app, window)
    try:
        with quiet_diagnostics():
            found = resolve(scope, locator)
            if isinstance(element, WpfElement):
                verified = element.same_as(cast("UIAElement", found))
            else:
                verified = bool(found.same_as(cast("UIAElement", element)))
    except WtkError:
        verified = False
    except Exception:
        log.debug("could not verify the generated locator", exc_info=True)
        return None, None
    try:
        with quiet_diagnostics():
            matches: int | None = len(resolve_all(scope, replace(locator, index=None)))
    except Exception:
        matches = None
    return verified, matches


def unsupported_reason(element: TargetElement) -> str | None:
    """Why a locator cannot be suggested for ``element``, or ``None`` when it can."""
    if isinstance(element, WpfElement) and element.ref.is_winforms:
        return "Locator suggestions are not available for WinForms yet"
    return None


# -- what an agent needs next to the locator -----------------------------------------------------

# Names the page class already uses; an element declared under one would shadow it.
_RESERVED_ATTRIBUTES = frozenset(
    {"window", "root", "app", "check", "declared", "elements", "children", "bound_at"}
)


def page_attribute_name(suggestion: Suggestion) -> str:
    """The attribute to declare: the suggestion's name, renamed when a page already uses it."""
    name = suggestion.attribute_name
    return name + "_control" if name in _RESERVED_ATTRIBUTES else name


def _classes_in(*code: str) -> set[str]:
    """The names of wintestkit's element classes that the generated code uses."""
    from wintestkit import controls

    known = {*controls.__all__, "Element", "Window"}
    return {name for text in code for name in re.findall(r"\b([A-Z][A-Za-z]+)\(", text)} & known


def required_imports(*code: str) -> list[str]:
    """The import lines the given pieces of generated code need."""
    used = _classes_in(*code)
    lines: list[str] = []
    if any("re." in text for text in code):
        lines.append("import re")
    if used:
        lines.append("from wintestkit import " + ", ".join(sorted(used)))
    return lines


def _indent(text: str, prefix: str = "    ") -> str:
    return "\n".join(prefix + line if line else line for line in text.split("\n"))


def render_snippet(suggestion: Suggestion) -> str:
    """The declarations to paste into a page class: the scope helpers, then the element."""
    lines = [f"{name} = {code}" for name, code, _ in suggestion.helpers]
    lines.append(f"{page_attribute_name(suggestion)} = {suggestion.code}")
    return "\n".join(_indent(line) for line in lines)


def render_page_module(suggestion: Suggestion, class_name: str = "SuggestedPage") -> str:
    """A complete page module with the window, the helpers and the element (for trying it out)."""
    code = [suggestion.code, *(helper[1] for helper in suggestion.helpers)]
    window_code = suggestion.window[0] if suggestion.window is not None else None
    if window_code is not None:
        code.append(window_code)
    imports = required_imports(*code)
    imports = [line for line in imports if not line.startswith("from wintestkit")]
    classes = sorted(_classes_in(*code) | {"Page"})
    imports.append("from wintestkit import " + ", ".join(classes))
    body: list[str] = []
    if window_code is not None:
        body.append(_indent(f"window = {window_code}"))
    body.append(render_snippet(suggestion))
    return "\n".join([*imports, "", "", f"class {class_name}(Page):", *body, ""])


def uses_name(suggestion: Suggestion) -> bool:
    """Whether the locator, or one of its scope helpers, matches on the control's name."""
    links = [suggestion.locator, *(helper[2] for helper in suggestion.helpers)]
    return any(
        link.name is not None or any(key.endswith("Name") for key, _ in link.where)
        for chain in links
        for link in chain.chain()
    )


def fragility(suggestion: Suggestion, *, evidence: str | None = None) -> list[dict[str, str]]:
    """What can make the suggested locator stop matching, one entry per concern."""

    def note(code: str, message: str, severity: str = "warning") -> dict[str, str]:
        return {"code": code, "severity": severity, "message": message}

    notes: list[dict[str, str]] = []
    strategy = suggestion.strategy
    locator = suggestion.locator
    if strategy == "index" or locator.index is not None:
        notes.append(
            note(
                "index-fallback",
                "The locator picks the control by position among similar controls, so it breaks "
                "when controls are added, removed or reordered. Prefer an automation id.",
            )
        )
    if strategy in ("name", "x_name") or (
        locator.automation_id is None and locator.name is not None and strategy != "index"
    ):
        notes.append(
            note(
                "name-only",
                "The locator relies on the control's name or text, which changes with the "
                "language, the data or a rewording.",
            )
        )
    if strategy == "class_name":
        notes.append(
            note(
                "class-name",
                "The locator relies on the control's class name, which says little about which "
                "control it is.",
            )
        )
    if strategy == "type_name":
        notes.append(
            note(
                "type-name",
                "The locator relies on the control's runtime type, which many controls share.",
            )
        )
    if suggestion.helpers:
        notes.append(
            note(
                "scoped",
                f"The locator is relative to {len(suggestion.helpers)} scope "
                f"element{'s' if len(suggestion.helpers) > 1 else ''}; they must resolve first.",
                "info",
            )
        )
    if not suggestion.unique:
        notes.append(
            note(
                "not-unique",
                f"The locator matches {suggestion.match_count} controls, not one. Do not use it "
                "as it is.",
            )
        )
    if suggestion.verified is False:
        notes.append(
            note(
                "unverified",
                "Resolving the locator did not give the selected control. Do not use it as it is.",
            )
        )
    elif suggestion.verified is None:
        notes.append(
            note("unchecked", "The locator could not be resolved here to check it.", "info")
        )
    if evidence is not None:
        notes.append(note("partial-evidence", evidence))
    return notes


def describe_suggestion(suggestion: Suggestion, *, evidence: str | None = None) -> dict[str, Any]:
    """One generated candidate for an agent: the typed snippet and everything to judge it by.

    ``evidence`` says why the surrounding evidence is partial (a search that stopped at a limit),
    which is reported as a fragility rather than hidden.
    """
    code = [suggestion.code, *(helper[1] for helper in suggestion.helpers)]
    window: dict[str, Any] | None = None
    if suggestion.window is not None:
        window = {
            "code": suggestion.window[0],
            "snippet": f"    window = {suggestion.window[0]}",
            "locator": suggestion.window[1].to_dict(),
            "note": "Declare it only when the page has no window yet.",
        }
        code.append(suggestion.window[0])
    verified = suggestion.verified
    return {
        "strategy": suggestion.strategy,
        "locator": suggestion.locator.to_dict(),
        "elementClass": suggestion.element_class,
        "attributeName": page_attribute_name(suggestion),
        "code": suggestion.code,
        "snippet": render_snippet(suggestion),
        "imports": required_imports(*code),
        "parentChain": [
            {"attributeName": name, "code": helper_code, "locator": locator.to_dict()}
            for name, helper_code, locator in suggestion.helpers
        ],
        "window": window,
        "matchCount": suggestion.match_count,
        "candidateMatches": suggestion.candidate_matches,
        "unique": suggestion.unique,
        "verified": verified is True,
        "verification": {
            "method": "resolve-and-compare",
            "sameTarget": verified,
            "note": (
                "Resolving the locator returned the selected control."
                if verified
                else "Resolving the locator did not return the selected control."
                if verified is False
                else "The locator could not be resolved here."
            ),
        },
        "fragility": fragility(suggestion, evidence=evidence),
    }
