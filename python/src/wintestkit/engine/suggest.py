"""Generate verified, editable locator suggestions for UI Automation elements."""

from __future__ import annotations

import json
import keyword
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


class WindowSelectedError(WtkError):
    """The selected element is a top-level window, which has no element locator."""


# The typed element (wintestkit.controls) declared for a control type; any other stays ``Element``.
TYPED_ELEMENT_FOR_CONTROL = {
    "Button": "Button",
    "CheckBox": "CheckBox",
    "ComboBox": "ComboBox",
    "DataGrid": "DataGrid",
    "Edit": "TextBox",
    "List": "ListBox",
    "ListItem": "ListItem",
    "RadioButton": "RadioButton",
    "Tab": "TabControl",
    "Text": "Text",
    "Tree": "TreeView",
}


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


def _candidates(element: UIAElement) -> list[tuple[str, Locator]]:
    candidates: list[tuple[str, Locator]] = []
    if element.automation_id and not element.automation_id.isdecimal():
        candidates.append(
            (
                "automation_id",
                Locator(automation_id=element.automation_id, control_type=element.control_type),
            )
        )
    usable = _usable_name(element.name)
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
    element: UIAElement, root: UIAElement, typed: bool = False
) -> tuple[str, Locator] | None:
    """The first strategy that finds exactly ``element``.

    With ``typed`` the declaration names its control type (``ComboBox(...)``), so a locator that
    is still unique without the ``control_type`` filter is preferred: a typed element never needs
    one, and a custom control that reports ``Custom`` would not match it anyway.
    """
    for strategy, locator in _candidates(element):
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
    element: UIAElement, top: UIAElement, helper_depth: int
) -> tuple[str, Locator, tuple[tuple[str, str, Locator], ...]] | None:
    typed = helper_depth == 0 and element.control_type in TYPED_ELEMENT_FOR_CONTROL
    candidate = _unique_candidate(element, top, typed)
    if candidate is not None:
        return candidate[0], candidate[1], ()
    if helper_depth >= 2:
        return None
    for ancestor in _ancestors(element, top):
        if ancestor.control_type in ("Pane", "Custom") and not (
            ancestor.name or ancestor.automation_id
        ):
            continue
        scoped = _unique_candidate(element, ancestor, typed)
        if scoped is None:
            continue
        helper = _stable_locator(ancestor, top, helper_depth + 1)
        if helper is None:
            continue
        _, helper_locator, helpers = helper
        helper_name = attribute_name_for(ancestor.info())
        used = {name for name, _, _ in helpers} | {attribute_name_for(element.info())}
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
    element: WpfElement, app: App | None, ancestors: tuple[WpfElement, ...]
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

    @query_budget()
    def build() -> Suggestion:
        root = route(top, force=True)
        assert isinstance(root, WpfElement)
        candidates = _wpf_candidates(element)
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
            name = attribute_name_for(element.info(), locator)
            return Suggestion(
                locator,
                render_element_code(locator, helpers[-1][0] if helpers else None),
                name,
                helpers,
                unique,
                matches,
                strategy,
                (render_window_code(window), window),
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
                    if helper_name == attribute_name_for(element.info()):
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
    el: TargetElement, app: App | None = None, *, ancestors: tuple[WpfElement, ...] = ()
) -> Suggestion:
    if isinstance(el, WpfElement):
        return _suggest_wpf(el, app, ancestors)
    el = uia_of(el)
    owner, process = _window_owner(el.process_id, app)
    top = _top_window(el, owner)
    if top.same_as(el):
        raise WindowSelectedError("Select an element inside the window to generate its locator.")
    window_locator = _window_locator(top, owner, process)
    stable = _stable_locator(el, top, 0)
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
            while helper_name in {name for name, _, _ in helpers} | {attribute_name_for(el.info())}:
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
    return Suggestion(
        locator,
        render_element_code(
            locator, within_name, TYPED_ELEMENT_FOR_CONTROL.get(el.control_type, "Element")
        ),
        attribute_name_for(el.info()),
        helpers,
        True,
        1,
        strategy,
        (render_window_code(window_locator), window_locator),
    )
