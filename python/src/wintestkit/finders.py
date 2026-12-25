"""Translate property lists into WinTestKit locators.

The search helpers use the same lazy locators as page objects.
"""

from __future__ import annotations

import time
import warnings
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any, cast

from wintestkit import hidden_text, labels, log, model, runtime
from wintestkit.app import App
from wintestkit.backends.element import TargetElement, WpfElement, uia_of
from wintestkit.engine import actions, conditions, objects, pseudo, waits
from wintestkit.engine.diagnose import Diagnostic, diagnostics_are_quiet
from wintestkit.engine.locator import Locator, is_window_node
from wintestkit.engine.managed import diagnostic_query_budget
from wintestkit.engine.names import positional_properties
from wintestkit.engine.properties import AsText
from wintestkit.engine.resolve import Scope, resolve_all, resolve_window
from wintestkit.engine.wpf_resolve import route, wpf_capable
from wintestkit.errors import (
    AmbiguousElementError,
    AmbiguousMatchWarning,
    AppNotRunningError,
    ElementNotFoundError,
    InspectorError,
    InvalidLocatorError,
    LocatorError,
    UIAError,
    WaitTimeoutError,
    WtkError,
)
from wintestkit.expect import Expectation
from wintestkit.keystrings import KeySegment as KeySegment  # the key grammar lives in keystrings
from wintestkit.keystrings import parse_keys as parse_keys
from wintestkit.keystrings import play_keys
from wintestkit.keystrings import to_keys as to_keys
from wintestkit.model import (
    BoundControl,
    BoundElement,
    BoundElements,
    BoundWindow,
    Elements,
    PageObject,
)
from wintestkit.uia import input as keyboard  # noqa: F401  # pyright: ignore[reportUnusedImport]
from wintestkit.uia import win32
from wintestkit.uia.constants import PROPERTY_IDS


def _matcher(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    pattern = labels.wildcard_regex(value)
    return value if pattern is None else pattern


def to_locator(props: str | Sequence[str], values: Any, *, depth: int | None = None) -> Locator:
    """Build an object-tree locator with a UIA fallback from shared locator names."""
    positional_properties(props, values)  # type: ignore[arg-type]  # validate the original shape
    names = [props] if isinstance(props, str) else list(props)
    raw_values = [values] if isinstance(props, str) else list(values)
    window_names = {"wndcaption", "wndclass", "controlid"}
    if any(name.casefold() in window_names for name in names):
        native = window_names | {"visible", "enabled", "visibleonscreen"}
        if any(name.casefold() not in native for name in names):
            raise InvalidLocatorError(
                "Cannot combine native window properties with other properties. "
                "Search in two steps."
            )
        return Locator(
            where=tuple(zip(names, raw_values, strict=True)), depth=depth, tree="windows"
        )
    if len(names) == len(raw_values):
        expanded_names: list[str] = []
        expanded_values: list[Any] = []
        from wintestkit.engine.legacy_names import LEGACY_NAMES, legacy_property

        for name, value in zip(names, raw_values, strict=True):
            if name.casefold() == "name" and not (
                isinstance(value, str) and value.startswith("WPFObject(")
            ):
                pairs = [(name, value)]
            elif name.casefold() in LEGACY_NAMES:
                pairs = legacy_property(name, value, wildcards=False)
            else:
                pairs = [(name, value)]
            expanded_names.extend(pair[0] for pair in pairs)
            expanded_values.extend(pair[1] for pair in pairs)
        names, raw_values = expanded_names, expanded_values
    fields = positional_properties(names, raw_values)
    fallback_names = list(names)
    fallback_values = list(raw_values)
    for i, name in enumerate(names):
        if name == "WPFControlName":
            fallback_names[i] = "AutomationId"
            if isinstance(fallback_values[i], AsText):
                fallback_values[i] = fallback_values[i].text
        elif name == "WPFControlText":
            fallback_names[i] = "Name"
        elif name == "WPFControlOrdinalNo":
            value = fallback_values[i]
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise InvalidLocatorError("WPFControlOrdinalNo must be a positive integer.")
            fallback_values[i] = value - 1
            fallback_names[i] = "__index__"
    index = None
    if "__index__" in fallback_names:
        i = fallback_names.index("__index__")
        index = fallback_values.pop(i)
        fallback_names.pop(i)
    uia_fields = positional_properties(fallback_names, fallback_values) if fallback_names else {}
    for entry in (fields, uia_fields):
        if "where" in entry:
            entry["where"] = tuple(entry["where"].items())
    uia = Locator(**uia_fields, index=index, allow_empty=not uia_fields and index is None)
    return Locator(**fields, depth=depth, tree="objects", uia_form=uia, allow_empty=not fields)


def _name_conditions(value: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:  # pyright: ignore[reportUnusedFunction]
    """What a ``Name`` label step adds: ``where`` entries of the object-tree form, ``where``
    entries of the UIA form and its locator fields."""
    if not isinstance(value, str):
        raise ValueError('Name takes a label step such as \'WPFObject("Button", "OK", 2)\'')
    spec = labels.step_spec(labels.parse_step(value))
    if not isinstance(spec, labels.ObjectSpec):
        raise ValueError("Name takes a WPFObject step; use window() to find a Window step")
    if spec.name is not None:
        both = {"clr:Name": _matcher(spec.name)}
        return both, dict(both), {}
    where: dict[str, Any] = {"type:Name": spec.cls}
    uia_fields: dict[str, Any] = {}
    if spec.index is not None:
        where["wpf:Ordinal"] = spec.index
        uia_fields["index"] = spec.index - 1  # a zero-based index into all UIA results
    if spec.text is not None:
        where["wpf:NameText"] = _matcher(spec.text)
        uia_fields["name"] = _matcher(spec.text)
    return where, {"type:Name": spec.cls}, uia_fields


Parent = BoundControl | BoundWindow | PageObject | Scope | App


def _search(parent: Parent, locator: Locator) -> BoundElements:
    if isinstance(parent, App):
        page = PageObject(parent)
        root = None
        locator = replace(locator, app_scope=True)
    elif isinstance(parent, BoundWindow):
        page = parent.page
        root = None
        locator = replace(locator, window=parent.locator)
    elif isinstance(parent, BoundControl):
        page = parent.page
        root = parent.locator
    elif isinstance(parent, PageObject):
        page = parent
        definition = cast(Any, parent)._effective_root()
        root = (
            cast(Any, model)._element_locator(parent, definition)
            if definition is not None
            else None
        )
    else:
        page = PageObject(parent.app)
        root = None
        locator = replace(locator, window=parent.window)
    if root is not None:
        locator = replace(locator, within=replace(root, window=None), window=root.window)
    definition = Elements("AutomationId", "__finders_search__")
    return BoundElements(page, definition, locator)


def _explicit_ordinal(locator: Locator) -> bool:
    """Whether the properties name an ordinal, which already picks one of several matches."""
    return (
        locator.index is not None
        or any(key == "wpf:Ordinal" for key, _ in locator.where)
        or (locator.uia_form is not None and locator.uia_form.index is not None)
    )


def _first(locator: Locator) -> Locator:
    """The locator with index 0 unless the ordinal already chose, in both of its forms."""
    first = replace(locator, index=0) if locator.index is None else locator
    uia = first.uia_form
    if uia is not None and uia.index is None:
        first = replace(first, uia_form=replace(uia, index=0))
    return first


def _independent_match_count(candidates: list[Any]) -> int:
    """Count matches outside the first match's subtree, with a bounded parent walk."""
    if len(candidates) < 2:
        return len(candidates)
    first = candidates[0]
    count = 1
    remaining = 64
    for candidate in candidates[1:]:
        current = candidate
        descendant = False
        while remaining > 0:
            remaining -= 1
            try:
                current = current.parent()
            except (InspectorError, LocatorError, UIAError):
                break
            if current is None:
                break
            if first.same_as(current):
                descendant = True
                break
        if not descendant:
            count += 1
    return count


class _FirstElement(BoundElement):
    def __init__(self, page: Any, definition: Any, locator: Locator, *, warn: bool) -> None:
        super().__init__(page, definition, locator)
        self._warn_ambiguity = warn
        self._warned_tests: set[str | None] = set()

    def _warn(self, count: int) -> None:
        test_id = runtime.current_test()
        if self._warn_ambiguity and count > 1 and test_id not in self._warned_tests:
            self._warned_tests.add(test_id)
            message = (
                f"find_child matched {count} elements for {model.describe_target(self)}; using the "
                "first. Use a more robust mapping: add identifying properties, scope it with "
                "within=, or pass strict=True."
            )
            log._report_warning(message)  # pyright: ignore[reportPrivateUsage]
            warnings.warn(message, AmbiguousMatchWarning, stacklevel=3)

    def resolve_once(self) -> Any:
        if self._warn_ambiguity and runtime.current_test() not in self._warned_tests:
            candidates = resolve_all(cast(Any, model)._scope(self.page), self.locator)
            if candidates:
                element = candidates[0]
                runtime.record_backend(element)
                if self.definition.validate:
                    self.check_type(element)
                self._warn(_independent_match_count(candidates))
                return element
        return super().resolve_once()


def find_child(
    parent: BoundControl | PageObject | Scope | App,
    props: str | Sequence[str],
    values: Any,
    depth: int | None = 1,
    refresh: bool = True,
    *,
    strict: bool = False,
) -> BoundElement:
    """Find a descendant lazily; depth 1 means direct children, None unlimited.

    ``refresh`` is accepted for migration; bound elements re-resolve on every use.

    On WPF windows the search runs in the object tree (see ``to_locator``): depth counts its
    levels, and from an application depth 1 is the window nodes and depth 2 the root visuals.
    From a window or a page without a root element, depth 1 is the window's root visual itself.
    By default the first match in pre-order wins; strict requires one match. An explicit
    WPFControlOrdinalNo is a grid column display position or same-type sibling position;
    matches that
    share it are still ordered, so the first of them wins.
    """
    locator = to_locator(props, values, depth=depth)
    result = _search(parent, locator)
    searched = result.locator
    if not strict:
        searched = _first(searched)
    return _FirstElement(
        result.page,
        result.definition,
        searched,
        warn=not strict and not _explicit_ordinal(result.locator),
    )


def find_all_children(
    parent: BoundControl | PageObject | Scope | App,
    props: str | Sequence[str],
    values: Any,
    depth: int | None = 1,
    refresh: bool = True,
) -> list[BoundElement]:
    """Snapshot matching descendants as indexed, re-resolving bound elements.

    ``refresh`` has no effect: bound elements re-resolve on every use.
    Changes in tree order after this call can change what an index identifies.
    """
    result = _search(parent, to_locator(props, values, depth=depth))
    return [result.nth(index) for index in range(len(result.resolve_all()))]


class _FindElement(_FirstElement):
    def __init__(
        self, parent: BoundControl, descendant: BoundElement, locator: Locator, *, strict: bool
    ) -> None:
        super().__init__(
            descendant.page,
            descendant.definition,
            descendant.locator,
            warn=not strict and not _explicit_ordinal(locator),
        )
        self.strict = strict
        self.container = parent
        self.match_locator = locator

    def resolve_once(self) -> Any:
        target = self.container.resolve_once()
        # A parent found at application level may be in any window: search where it was found.
        locator = replace(
            self.match_locator,
            depth=None,
            index=None,
            window=self.container.locator.window,
            app_scope=self.container.locator.app_scope,
        )
        candidates = resolve_all(cast(Any, model)._scope(self.container.page), locator)
        if any(cast(Any, target).same_as(candidate) for candidate in candidates):
            descendants = resolve_all(cast(Any, model)._scope(self.page), self.locator)
            if self.strict and descendants:
                raise AmbiguousElementError(
                    Diagnostic(
                        "ambiguous",
                        "The parent and its descendants both match. Add identifying properties.",
                        model.describe_target(self),
                        "parent and descendants",
                        1 + len(descendants),
                    )
                )
            self._warn(_independent_match_count([target, *descendants]))
            return target
        return super().resolve_once()


def find(
    parent: BoundControl | PageObject | Scope | App,
    props: str | Sequence[str],
    values: Any,
    depth: int | None = 1,
    refresh: bool = True,
    *,
    strict: bool = False,
) -> BoundElement:
    """Find the parent or its descendants, defaulting to a depth of 1.

    ``refresh`` has no effect: bound elements re-resolve on every use.
    A bound parent is included. A Page or Scope without an element root starts at its window; on a
    WPF window the root visual is depth 1 of the object tree, so it can match; elsewhere the
    window itself cannot be included by the descendant resolver.
    """
    child = find_child(parent, props, values, depth, refresh, strict=strict)
    if isinstance(parent, PageObject):
        root = cast(Any, parent)._effective_root()
        if root is not None:
            parent = BoundElement(parent, root, cast(Any, model)._element_locator(parent, root))
    if isinstance(parent, BoundControl):
        return _FindElement(parent, child, to_locator(props, values, depth=depth), strict=strict)
    return child


def find_child_ex(
    parent: BoundControl | PageObject | Scope | App,
    props: str | Sequence[str],
    values: Any,
    depth: int | None = 1,
    refresh: bool = True,
    timeout_ms: float = 0,
    *,
    strict: bool = False,
) -> BoundElement:
    """Wait for a descendant and return its lazy element even if it is missing."""
    result = find_child(parent, props, values, depth, refresh, strict=strict)
    wait_property(result, "Exists", True, timeout_ms)
    return result


def find_ex(
    parent: BoundControl | PageObject | Scope | App,
    props: str | Sequence[str],
    values: Any,
    depth: int | None = 1,
    refresh: bool = True,
    timeout_ms: float = 0,
    *,
    strict: bool = False,
) -> BoundElement:
    """Wait for the parent or a descendant, returning its lazy element if missing."""
    result = find(parent, props, values, depth, refresh, strict=strict)
    wait_property(result, "Exists", True, timeout_ms)
    return result


# -- label steps: WPFObject(...) and Window(...) -------------------------------------------------
#
# The grammar and its semantics are defined in ``wintestkit.labels``; this section turns a step
# into a lazy, re-resolving element and walks the tree for ``parent``, ``children`` and labels.

#: How many siblings a not-found message lists.
_LISTED = 10


def _app_of(parent: Parent) -> App:
    if isinstance(parent, App):
        return parent
    if isinstance(parent, Scope | PageObject):
        return parent.app
    return cast(App, parent.page.app)


def _quoted(text: str | None) -> str:
    return labels.quote(text) if text is not None else "(unreadable)"


def _ordinals(names: list[str]) -> list[int]:
    seen: dict[str, int] = {}
    result: list[int] = []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        result.append(seen[name])
    return result


class _StepElement(BoundElement):
    """The element a ``WPFObject`` or ``Window`` step selects below its parent.

    It resolves like any bound element; when the step finds nothing the error also lists the
    parent's children of the same type with their texts and ordinals, which is what a label is
    written from.
    """

    def __init__(
        self,
        page: Any,
        definition: Any,
        locator: Locator,
        *,
        origin: Parent | BoundControl | None = None,
        spec: labels.ObjectSpec | labels.WindowSpec | None = None,
    ) -> None:
        super().__init__(page, definition, locator)
        self.origin = origin
        self.spec = spec

    def _unnamed(self) -> bool:
        """Whether the test has no name for this element (it was not declared on a page)."""
        __tracebackhide__ = True
        name = BoundElement.qualname.fget(self)  # type: ignore[attr-defined]
        return self.spec is not None and (name.endswith(".?") or name == "<anonymous>")

    @property
    def qualname(self) -> str:
        """``Home.grid.WPFObject("DataGridColumnHeader", "Price")``: the steps under their parent.

        A long chain of steps keeps its first and last two (``A.….Y.Z``).
        """
        __tracebackhide__ = True
        name = super().qualname
        if not self._unnamed():
            return name
        steps: list[str] = []
        node: Any = self
        while isinstance(node, _StepElement) and node._unnamed():
            assert node.spec is not None
            steps.insert(0, labels.format_step(labels.make_step(node.spec)))
            node = node.origin
        parent = getattr(node, "qualname", None)
        if not isinstance(parent, str) or parent == "<anonymous>":
            parent = name[:-2] if name.endswith(".?") else None
        if len(steps) > 3:
            steps = [steps[0], "…", *steps[-2:]]
        return ".".join([parent.removesuffix(".root"), *steps] if parent else steps)

    def named_error(self, error: LocatorError) -> LocatorError:
        named = super().named_error(error)
        for name in ("failed_parent", "failed_link", "failed_window_node", "failed_candidates"):
            if hasattr(error, name):
                setattr(named, name, getattr(error, name))
        return named

    def resolve_once(self) -> Any:
        __tracebackhide__ = True
        try:
            return super().resolve_once()
        except ElementNotFoundError as error:
            failed_link = getattr(error, "failed_link", None)
            step = self
            while failed_link is not None and step.locator != failed_link:
                if not isinstance(step.origin, _StepElement):
                    break
                step = step.origin
            listing = step._siblings_text(error)
            if listing:
                # The headline already names this step when the test has no name for it.
                named = step is self and self._unnamed()
                diagnostic = replace(
                    error.diagnostic,
                    message=(
                        f"{error.diagnostic.message}; "
                        f"failed step {labels.format_step(labels.make_step(step.spec))}; {listing}"
                        if step.spec is not None and not named
                        else f"{error.diagnostic.message}; {listing}"
                    ),
                )
                replacement = ElementNotFoundError(diagnostic)
                replacement.subject = error.subject
                raise replacement from None
            raise

    def _siblings_text(self, error: ElementNotFoundError) -> str | None:
        if self.origin is None or self.spec is None or diagnostics_are_quiet():
            return None
        parent = getattr(error, "failed_parent", None)
        if parent is None and isinstance(self.origin, _StepElement):
            return None
        try:
            with diagnostic_query_budget(), runtime.existing_sessions_only():
                candidates = getattr(error, "failed_candidates", None)
                children = (
                    [objects.Child(child, objects.read_node(child)) for child in candidates]
                    if candidates is not None and not getattr(error, "failed_window_node", False)
                    else objects.uia_children(uia_of(parent))
                    if parent is not None and isinstance(self.spec, labels.WindowSpec)
                    else objects.children_of(
                        _app_of(self.origin),
                        parent,
                        window_node=getattr(error, "failed_window_node", False),
                    )
                    if parent is not None
                    else objects.top_level_windows(_app_of(self.origin))
                    if isinstance(self.spec, labels.WindowSpec) and isinstance(self.origin, App)
                    else _children_of_parent(
                        self.origin, native=isinstance(self.spec, labels.WindowSpec)
                    )
                )
        except WtkError:
            return None
        nodes = [child.node for child in children]
        spec = self.spec
        same: list[str]
        if isinstance(spec, labels.WindowSpec):
            windows = [n for n in nodes if isinstance(n, labels.WindowNode)]
            ordinals = _ordinals([n.class_name for n in windows])
            same = [
                f"#{ordinals[i]} {_quoted(n.caption)}"
                for i, n in enumerate(windows)
                if n.class_name == spec.cls
            ]
            kind = f"windows of class {labels.quote(spec.cls)}"
            present = sorted({n.class_name for n in windows})
        else:
            objs = [n for n in nodes if isinstance(n, labels.ObjectNode)]
            ordinals = _ordinals([n.type_name for n in objs])
            if spec.name is not None:
                same = [labels.quote(n.name) for n in objs if n.name]
                kind = "children with an x:Name"
            else:
                same = [
                    f"#{ordinals[i]} {_quoted(n.text)}"
                    for i, n in enumerate(objs)
                    if n.type_name == spec.cls
                ]
                kind = f"children of type {labels.quote(spec.cls or '')}"
            present = sorted({n.type_name for n in objs})
        if not same:
            shown = ", ".join(labels.quote(t) for t in present[:_LISTED]) or "none"
            return f"the parent has no {kind}; its children have the types {shown}"
        more = f" (+{len(same) - _LISTED} more)" if len(same) > _LISTED else ""
        return f"{kind}: {', '.join(same[:_LISTED])}{more}"


def _origin(parent: Parent) -> Parent:
    """The parent as the walk needs it: a page with a root element stands for that root."""
    if isinstance(parent, PageObject):
        root = cast(Any, parent)._effective_root()
        if root is not None:
            return BoundElement(parent, root, cast(Any, model)._element_locator(parent, root))
    return parent


def _children_of_parent(parent: Parent, *, native: bool = False) -> list[objects.Child]:
    """The children of whatever a step is written below: the application, an element, a window."""
    __tracebackhide__ = True
    if isinstance(parent, App):
        return objects.children_of(parent, None)
    if isinstance(parent, BoundControl):
        node = is_window_node(parent.locator)
        resolved = parent.resolve_once()
        if native:
            return objects.uia_children(uia_of(resolved))
        return objects.children_of(_app_of(parent), resolved, window_node=node)
    app = _app_of(parent)
    if isinstance(parent, BoundWindow):
        window_locator = parent.locator
    elif isinstance(parent, PageObject):
        window_locator = cast(Any, model).scope_window(parent)
    else:
        window_locator = parent.window
    window = resolve_window(app, window_locator)
    runtime.note_window(window)
    root = route(window)
    # On a WPF window the root visual is the (only) child of the window node.
    if native:
        return objects.uia_children(uia_of(root))
    return objects.children_of(app, root, window_node=isinstance(root, WpfElement))


def _object_locator(spec: labels.ObjectSpec, *, strict: bool) -> Locator:
    where: list[tuple[str, Any]] = []
    if spec.name is not None:
        where.append(("clr:Name", _matcher(spec.name)))
    else:
        where.append(("type:Name", spec.cls))
        if spec.index is not None:
            where.append(("wpf:Ordinal", spec.index))
        if spec.text is not None:
            where.append(("wpf:NameText", _matcher(spec.text)))
    # An ordinal already picks one child; otherwise the first match, in object-tree order, wins.
    index = 0 if spec.index is None and not strict else None
    return Locator(where=tuple(where), tree="objects", depth=1, index=index)


def _window_locator(spec: labels.WindowSpec, *, strict: bool, native: bool = False) -> Locator:
    if spec.index is not None:
        index: int | None = spec.index - 1
    else:
        index = None if strict else 0
    caption = _matcher(spec.caption) if spec.caption is not None else None
    return Locator(
        class_name=spec.cls,
        tree="windows" if native else None,
        name=caption if spec.index is None else None,
        name_after_index=caption if spec.index is not None else None,
        depth=1,
        index=index,
    )


def _bind(parent: Parent, locator: Locator, spec: labels.ObjectSpec | labels.WindowSpec) -> Any:
    origin = _origin(parent)
    result = _search(origin, locator)
    return _StepElement(result.page, result.definition, result.locator, origin=origin, spec=spec)


def _object_step(parent: Parent, spec: labels.ObjectSpec, *, strict: bool = False) -> Any:
    __tracebackhide__ = True
    at_app = isinstance(parent, App)
    if at_app and not spec.is_window_node:
        raise ValueError(
            "From an application WPFObject selects a window node: its type is "
            f'"{labels.WINDOW_NODE_PREFIX}<root visual type>" and the title is the second '
            'argument ("*" for any); chain the objects below it. A lone argument is an x:Name'
        )
    if spec.is_window_node and not at_app:
        raise ValueError("A window node can only be selected from an application")
    return _bind(parent, _object_locator(spec, strict=strict), spec)


def _window_step(parent: Parent, spec: labels.WindowSpec, *, strict: bool = False) -> Any:
    __tracebackhide__ = True
    return _bind(
        parent, _window_locator(spec, strict=strict, native=not isinstance(parent, App)), spec
    )


def wpf_object(
    parent: Parent,
    cls: str,
    text: str | int | None = None,
    index: int | None = None,
    *,
    strict: bool = False,
) -> BoundElement:
    """``WPFObject(cls, text, index)``: a direct object-tree child of ``parent``.

    ``cls`` is the runtime CLR short type name. With ``index`` (1-based) it is the ``index``-th
    child of that type (``wpf:Ordinal``) and the text is checked unless it is ``""`` or ``"*"``.
    Without it the first child of that type whose text matches wins: ``"*"`` is any text, ``""``
    empty text, anything else matches with ``*`` and ``?`` as wildcards. ``wpf_object(parent,
    name)`` alone selects by x:Name, and an integer ``text`` is ``text=""`` with that index.
    ``cls="HwndSource: <root visual x:Name or type>"`` is a window node, selected from an ``App``
    (its text is the window title); the node's child is the root visual itself.

    The result is a lazy bound element that re-resolves on every use. Without an index it takes
    the first match; ``strict=True`` fails when several children match. When nothing matches the
    error lists the parent's children of that type with their texts and ordinals.
    """
    __tracebackhide__ = True
    spec = labels.object_spec(cls, text, index)
    return cast(BoundElement, _object_step(parent, spec, strict=strict))


def window(
    parent: Parent,
    cls: str,
    caption: str | int | None = "*",
    index: int | None = None,
    *,
    strict: bool = False,
) -> BoundElement:
    """``Window(cls, caption, index)``: a Win32 child window of ``parent``, or a top-level window.

    ``cls`` is the window class. ``caption`` is the raw Win32 caption (mnemonic ``&`` removed,
    wildcards allowed, ``"*"`` by default). ``index`` is 1-based among the sibling windows of the
    same class in child/z order; the caption is checked too unless it is ``""`` or ``"*"``.
    Without an index the first window of that class whose caption matches wins. Steps follow
    the Win32 child-window tree and act through UI Automation. A parent without its own HWND
    uses its nearest enclosing HWND.
    """
    __tracebackhide__ = True
    spec = labels.window_spec(cls, caption, index)
    return cast(BoundElement, _window_step(parent, spec, strict=strict))


def _apply(parent: Parent, step: labels.Step) -> Any:
    spec = labels.step_spec(step)
    if isinstance(spec, labels.ObjectSpec):
        return _object_step(parent, spec)
    return _window_step(parent, spec)


def _chain(parent: Parent, steps: Sequence[labels.Step]) -> Any:
    result: Any = parent
    pos = 0
    while pos < len(steps):
        step = steps[pos]
        if (
            step.kind == labels.WINFORMS_OBJECT
            and len(step.args) == 3
            and isinstance(step.args[0], str)
            and step.args[0].casefold() == "winformsadapter"
        ):
            if pos + 1 == len(steps) or steps[pos + 1].kind != labels.WINFORMS_OBJECT:
                raise ValueError(
                    "The Spy label isn't valid. Copy it again from the Spy.\n"
                    f"Details: {step}: adapter step must be followed by a WinForms control step"
                )
            adapter = labels.step_spec(step)
            spec = labels.step_spec(steps[pos + 1])
            assert isinstance(adapter, labels.ObjectSpec) and isinstance(spec, labels.ObjectSpec)
            locator = replace(_object_locator(spec, strict=True), depth=None)
            matches = _search(_origin(result), locator)
            candidates = matches.resolve_all()
            indexes = [
                win32.hosted_adapter_index(candidate.managed_window_handle)
                if isinstance(candidate, WpfElement) and candidate.ref.is_winforms
                else None
                for candidate in candidates
            ]
            selected = [
                i for i, index in enumerate(indexes) if index is not None and index == adapter.index
            ]
            if len(selected) != 1:
                message = (
                    "Couldn't find the element. Check its locator or open the Spy "
                    "to see what's there.\n"
                    f"Details: {step}: adapter index {adapter.index}; found indexes {indexes}; "
                    f"expected exactly one match, found {len(selected)}"
                )
                raise ElementNotFoundError(
                    Diagnostic("not_found", message, str(step), str(result), len(selected))
                )
            result = matches.nth(selected[0])
            pos += 2
        else:
            result = _apply(result, step)
            pos += 1
    return result


def from_label(parent: Parent | None, label: str) -> BoundElement:
    """Resolve a whole label chain below ``parent``, e.g. the text of a Spy label.

    ``'WPFObject("A").WPFObject("B", "x", 2).Window("Edit")'`` is
    ``parent.wpf_object("A").wpf_object("B", "x", 2).window("Edit")``. Quotes may be single or
    double, escapes are the usual backslash ones and whitespace is free; a mistake raises
    :class:`wintestkit.labels.LabelSyntaxError` with its position. A leading ``Process("name")``
    or ``Sys.Process("name")`` starts at the application of that name: ``parent`` is used when it
    is (in) that application and may be ``None`` (the process is then attached by name).
    """
    __tracebackhide__ = True
    parsed = labels.parse_label(label)
    if parsed.process is not None and not parsed.steps:
        raise ValueError(
            f"The label names only the application. Use finders.process({parsed.process!r}) "
            "or the app fixture for it."
        )
    start: Any = parent
    if parsed.process is not None:
        current = _app_of(parent) if parent is not None else None
        if current is not None and current.matches_process(parsed.process):
            start = current
        else:
            start = process(parsed.process)
    elif parent is None:
        raise ValueError(
            "Cannot follow the Spy label. Provide a starting element or copy the full label.\n"
            f"Details: from_label needs a parent unless the label starts with Process(...): {label}"
        )
    return cast(BoundElement, _chain(start, parsed.steps))


# -- processes: Sys.Process(name) and Sys.WaitProcess(name, ms) -----------------------------------
#
# A migrated suite starts at a process: ``Sys.Process("x.exe").WPFObject(...)``. These return the
# ``App`` that stands for it. They work for any process with a window, also one this test did not
# start (a second application, Notepad, a dialog owned by the shell): the App is found by exe name
# and drives its windows through UI Automation, or through the inspector for a WPF one.

_PROCESS_POLL = 0.1


def process(name: str) -> App:
    """``Sys.Process(name)``: the :class:`~wintestkit.app.App` of a running process.

    ``name`` is the exe name; ``"notepad"`` and ``"notepad.exe"`` are the same. Raises
    :class:`~wintestkit.errors.AppNotRunningError` when no process of that name is running; use
    :func:`wait_process` to wait for one. Every call returns a fresh ``App`` bound to the processes
    running now. Closing or killing it affects the processes of that exe only, never other apps.
    """
    __tracebackhide__ = True
    if not isinstance(name, str) or not name.strip():  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValueError(f"invalid process name: {name!r}")
    return App.attach(process=name.strip())


def wait_process(name: str, timeout_ms: float = 0) -> App | None:
    """``Sys.WaitProcess(name, ms)``: wait up to ``timeout_ms`` for a process; ``None`` if none.

    ``0`` (the default) looks once and returns at once. It never raises for a missing process, and
    it is one report step with the name, the time allowed and whether the process was found. The
    process is running, which is not the same as having a window yet: look for the window with a
    finder or ``app.main_window(timeout)``.
    """
    __tracebackhide__ = True
    if not isinstance(name, str) or not name.strip():  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValueError(f"invalid process name: {name!r}")
    budget = max(0.0, timeout_ms / 1000)
    args = {"name": name, "timeout_ms": round(budget * 1000)}
    with runtime.step("wait_process", name, "", args) as record:
        deadline = time.monotonic() + budget
        while True:
            try:
                found = App.attach(process=name.strip())
            except AppNotRunningError:
                found = None
            if found is not None or time.monotonic() >= deadline:
                break
            time.sleep(_PROCESS_POLL)
        record.args["found"] = found is not None
    return found


class _Sys:
    """``Sys``: the system node of a migrated suite, so ported code reads as it did.

    ``Sys.Process("x.exe")`` and ``Sys.WaitProcess("x.exe", 5000)`` are :func:`process` and
    :func:`wait_process`; the snake_case names work too.
    """

    def process(self, name: str) -> App:
        __tracebackhide__ = True
        return process(name)

    def wait_process(self, name: str, timeout_ms: float = 0) -> App | None:
        __tracebackhide__ = True
        return wait_process(name, timeout_ms)

    Process = process
    WaitProcess = wait_process

    def __repr__(self) -> str:
        return "Sys"


Sys = _Sys()


# -- navigation: parent, children, label, full_name ---------------------------------------------


def _anchor(bound: BoundControl) -> tuple[App, TargetElement, bool]:
    __tracebackhide__ = True
    return _app_of(bound), bound.resolve(), is_window_node(bound.locator)


def label_of(bound: BoundControl) -> str:
    """The element's own label: the arguments that tell it apart from its siblings."""
    __tracebackhide__ = True
    app, element, node = _anchor(bound)
    step = objects.own_step(app, element, window_node=node)
    if isinstance(element, WpfElement) and element.ref.is_winforms:
        step = labels.Step(labels.WINFORMS_OBJECT, step.args)
        parent = objects.parent_of(app, element)
        if not (isinstance(parent, WpfElement) and parent.ref.is_winforms):
            index = win32.hosted_adapter_index(element.managed_window_handle)
            if index is not None:
                adapter = labels.Step(labels.WINFORMS_OBJECT, ("WinFormsAdapter", "", index))
                return f"{labels.format_step(adapter)}.{labels.format_step(step)}"
    return labels.format_step(step)


def full_name_of(bound: BoundControl) -> str:
    """The label chain from the process, which :func:`from_label` parses back to this element."""
    __tracebackhide__ = True
    app, element, node = _anchor(bound)
    steps = objects.label_chain(app, element, window_node=node)
    if not node:
        current = element
        position = len(steps) - 1
        while position >= 0:
            parent = objects.parent_of(app, current)
            if isinstance(current, WpfElement) and current.ref.is_winforms:
                steps[position] = labels.Step(labels.WINFORMS_OBJECT, steps[position].args)
                if not (isinstance(parent, WpfElement) and parent.ref.is_winforms):
                    index = win32.hosted_adapter_index(current.managed_window_handle)
                    if index is not None:
                        steps.insert(
                            position,
                            labels.Step(labels.WINFORMS_OBJECT, ("WinFormsAdapter", "", index)),
                        )
            if parent is None:
                break
            current = parent
            position -= 1
    return labels.format_label(labels.Label(app.process_name, tuple(steps)))


def parent_of(bound: BoundControl) -> BoundElement | None:
    """The parent in the object tree (WPF) or the enclosing window (UIA); ``None`` at the top.

    The parent of a WPF root visual is its window node, and a window node has no parent.
    """
    __tracebackhide__ = True
    app, element, node = _anchor(bound)
    if node:
        return None
    steps = objects.label_chain(app, element)
    return cast(BoundElement, _chain(app, steps[:-1])) if len(steps) > 1 else None


def children_of(bound: BoundControl) -> list[BoundElement]:
    """The children as bound elements that re-resolve by their label step below ``bound``."""
    __tracebackhide__ = True
    children = _children_of_parent(bound)
    return [cast(BoundElement, _apply(bound, step)) for step in objects.child_steps(children)]


def child_count_of(bound: BoundControl) -> int:
    __tracebackhide__ = True
    return len(_children_of_parent(bound))


def send_keys(
    target: model.BoundControl | model.BoundWindow,
    text: str,
    *,
    secret: bool = False,
    timeout: float | None = None,
) -> None:
    """Focus a bound target and send a migration key string as one report step."""
    segments = parse_keys(text)
    classifier = actions.PasswordClassifier()
    if secret:
        hidden_text.hide_key_segments(text)
    if isinstance(target, model.BoundControl):
        secret = secret or model.is_password_locator(target.locator)
    with runtime.step(
        "send_keys", target.qualname, model.describe_target(target), {"keys": text}, secret=True
    ) as record:

        def send(element: Any) -> None:
            nonlocal secret
            record.sensitive = True
            secret = secret or classifier.is_password(element)
            record.set_arguments({"keys": text}, secret=secret or isinstance(element, WpfElement))
            record.sensitive = secret
            if isinstance(target, model.BoundWindow):
                actions.activate_for_keys(element)  # keys go to whatever has focus in the window
            elif isinstance(element, WpfElement):
                actions.focus(element)

                def mark_password() -> None:
                    nonlocal secret
                    secret = True
                    record.set_arguments({"keys": text}, secret=True)

                with actions.wpf_input_guard(element, mark_password):
                    play_keys(segments)
                record.set_arguments({"keys": text}, secret=secret)
                return
            else:
                element = uia_of(element)
                actions.focus(element)
                cast(Any, actions)._keyboard_target(element)
            play_keys(segments)

        if isinstance(target, model.BoundControl):
            try:
                target.perform(timeout, send)
            except WtkError as error:
                model.reveal_unmet(record, secret, classifier, error)
                raise
        else:
            send(cast(Any, target)._resolve_for_input(timeout, record, secret))


# -- property checks and waits of migrated suites -------------------------------------------------
#
# Existing suites check a property by an old name and a condition name (``Exists``, ``wItemCount``,
# ``lessOrEqual``...) and wait for one with ``WaitProperty``. These helpers translate the names and
# run the check as an ``expect`` assertion, so a failure is reported like one.

# The old names whose property does not depend on the kind of element.
_PROPERTY_NAMES = {
    "exists": "exists",
    "visibleonscreen": "visible_on_screen",
    "wtext": "text",
    "witemlist": "item_list",
    "witemcount": "item_count",
    "childcount": "child_count",
    "wndcaption": "name",
    "winformscontrolname": "AutomationId",
    "controlid": "AutomationId",
    "wndclass": "ClassName",
    "classname": "ClassName",
    "frameworkid": "FrameworkId",
    "localizedcontroltype": "LocalizedControlType",
    "clrclassname": "type:Name",
    "clrfullclassname": "type:FullName",
    "wpfcontrolordinalno": "wpf:OrdinalNo",
}

# The old names that mean a managed property on a WPF element and a UIA reading on any other.
_PROPERTY_BY_KIND = {
    "wpfcontrolname": ("clr:Name", "AutomationId"),
    "wpfcontrolautomationid": ("wpf:AutomationId", "AutomationId"),
    "wpfcontroltext": ("wpf:Text", "name"),
    "enabled": ("clr:IsEnabled", "enabled"),
    "isenabled": ("clr:IsEnabled", "enabled"),
    "visible": ("clr:IsVisible", "visible_on_screen"),
    "isvisible": ("clr:IsVisible", "visible_on_screen"),
    "ischecked": ("clr:IsChecked", "checked"),
    "value": ("clr:Value", "value"),
}


def map_property(name: str, *, wpf: bool = True) -> str:
    """The property a migrated name stands for: what ``expect(...).to_have_property`` reads.

    ``WPFControlName`` and ``WPFControlAutomationId`` read their WPF properties on WPF
    and UIA AutomationId elsewhere. ``WPFControlText`` is ``wpf:Text`` on a WPF element
    (``wpf=True``) and the UIA name on any other; ``Exists`` is ``exists``;
    ``VisibleOnScreen`` ``visible_on_screen``; ``wText`` ``text``;
    ``wItemList`` ``item_list`` (the items, one per line); ``wItemCount`` ``item_count``;
    ``ChildCount`` ``child_count``; ``WndCaption`` ``name``; ``Enabled``/``IsEnabled``,
    ``Visible``/``IsVisible``, ``IsChecked`` and ``Value`` their managed property on WPF
    (``clr:IsEnabled``...) and a UIA reading elsewhere; the locator names (``WPFControlName``,
    ``ClassName``, ``ClrClassName``...) their readable form. A trailing ``.OleValue`` is dropped,
    a name with a ``:`` is taken as it is, and every other name, with or without a path
    (``DataContext.Name``), is the managed property ``clr:<name>``.
    """
    if not isinstance(name, str) or not name.strip():  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValueError(f"invalid property name: {name!r}")
    text = name.strip()
    if ":" in text:
        return text
    if text.casefold() == "olevalue":
        raise ValueError("OleValue must follow a property path")
    if text.casefold().endswith(".olevalue"):
        text = text[: -len(".OleValue")]
    key = text.casefold()
    from wintestkit.engine.legacy_helpers import HELPER_NAMES

    helper = next((name for name in HELPER_NAMES if name.casefold() == key), None)
    if helper is not None and wpf and key not in {"wtext", "witemlist", "witemcount"}:
        return helper
    if key in _PROPERTY_NAMES:
        return _PROPERTY_NAMES[key]
    if key in _PROPERTY_BY_KIND:
        managed, other = _PROPERTY_BY_KIND[key]
        return managed if wpf else other
    if ":" in text or text in pseudo.PSEUDO:
        return text
    return f"clr:{text}"


def _legacy_reader(prop: str) -> Callable[[Any, TargetElement | None], Any]:
    """Read ``prop`` from whatever element is found, mapping its name for that kind of element."""
    map_property(prop)  # validate the name once

    def read(target: Any, element: TargetElement | None) -> Any:
        __tracebackhide__ = True
        wpf = element is None or isinstance(element, WpfElement) or wpf_capable(element)
        key = map_property(prop, wpf=wpf)
        if isinstance(element, WpfElement):
            from wintestkit.engine.legacy_helpers import HELPER_NAMES

            key = next((name for name in HELPER_NAMES if name.casefold() == prop.casefold()), key)
        if not wpf and key.startswith("clr:") and key[4:] in PROPERTY_IDS:
            key = key[4:]  # a UIA property of a window that is not WPF, by its own name
        try:
            return pseudo.read_any(target, element, key)
        except InspectorError as error:
            if error.code == "memberNotFound":
                error.set_title(f"{model.describe_target(target)} has no property {prop!r}.")
            raise

    return read


def _allows_missing(prop: str) -> bool:
    return map_property(prop) in pseudo.ALLOW_MISSING


def check_property(
    target: BoundControl | BoundWindow,
    prop: str,
    condition: str,
    value: Any,
    *,
    timeout: float | None = None,
    soft: bool = False,
) -> bool:
    """A migrated property check: ``prop`` of ``target`` must meet ``condition`` against ``value``.

    ``prop`` is an old property name (see :func:`map_property`) and ``condition`` an old condition
    name or a symbol: ``equal``, ``notEqual``, ``contains``, ``lessOrEqual``, ``greaterOrEqual``
    (also ``less``, ``greater``, ``notContains``, ``==``, ``!=``, ``<=``...). Numbers and booleans
    may be given as text: ``"15"`` equals 15 and ``"True"`` equals True, and order compares
    numerically.

    The check is an ``expect`` assertion: it waits up to ``timeout`` seconds (default: the usual
    timeout; ``0`` looks once), and a failure is a failed step in the report with the expected
    value, the actual one and the condition. It raises ``AssertionError``, unless ``soft`` (or
    ``soft.continue_on_error()``) records it so that the test carries on and fails at its end;
    the result is then ``False``. ``True`` means the check passed.
    """
    __tracebackhide__ = True
    expectation = Expectation(target, timeout, soft=soft)
    return cast(Any, expectation)._property(
        prop,
        value,
        condition,
        reader=_legacy_reader(prop),
        lenient=True,
        allow_missing=_allows_missing(prop),
    )


def wait_property(
    target: BoundControl | BoundWindow,
    prop: str,
    value: Any,
    timeout_ms: float | None = None,
    *,
    condition: str = "equal",
) -> bool:
    """Wait until ``prop`` of ``target`` equals ``value`` (or meets ``condition``): ``True`` when
    it did, ``False`` when ``timeout_ms`` passed first; it never raises for a timeout.

    ``prop`` is an old property name (see :func:`map_property`): ``wait_property(el, "Exists",
    False, 5000)`` waits for the element to disappear and ``wait_property(el, "wItemCount", 3,
    600_000)`` for a list to hold three items. A missing element is just not there yet, except for
    ``Exists`` and ``VisibleOnScreen``, which have an answer for it. ``None`` waits for the usual
    timeout.
    """
    __tracebackhide__ = True
    op = conditions.parse_condition(condition)
    read = _legacy_reader(prop)
    allow_missing = _allows_missing(prop)
    budget = cast(Any, target)._timeout(None) if timeout_ms is None else max(0.0, timeout_ms / 1000)
    secret = isinstance(target, BoundControl) and model.is_password_locator(target.locator)
    classifier = actions.PasswordClassifier()
    args = {"name": prop, "expected": value, "condition": op, "timeout_ms": round(budget * 1000)}
    latest: list[Any] = []
    with runtime.step(
        "wait_property", target.qualname, model.describe_target(target), args, secret=secret
    ) as record:

        def poll() -> bool | None:
            __tracebackhide__ = True
            nonlocal secret
            element: TargetElement | None = None
            try:
                element = target.resolve_once()
            except AmbiguousElementError:
                if map_property(prop) != "exists":
                    raise
                latest[:] = [True]  # several matches still exist
                return True if conditions.compare(True, value, op, lenient=True) else None
            except LocatorError:
                pass
            except UIAError as exc:
                if not exc.element_gone:
                    raise
            if element is None and not allow_missing:
                return None
            try:
                if element is not None:
                    record.sensitive = True
                    secret = secret or classifier.is_password(element)
                    record.set_arguments(args, secret=secret)
                actual = read(target, element)
            except UIAError as exc:
                if not exc.element_gone:
                    raise
                return None
            latest[:] = [actual]
            try:
                return True if conditions.compare(actual, value, op, lenient=True) else None
            except conditions.ComparisonError:
                return None

        try:
            waits.wait_until(
                poll, budget, description=f"{target.qualname} property {prop}", retry_on=()
            )
            matched = True
        except WaitTimeoutError:
            matched = False
        record.args["matched"] = matched
        if not matched and latest and not secret:
            record.args["last"] = runtime.redact_details({"last": latest[0]})["last"]
    return matched
