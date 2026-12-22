"""Which definitions can match a control, found by the values they ask for.

A project binds many definitions and a control matches few of them. Trying each one costs a search
of the application's window, and even comparing each one with every control of a window takes the
product of the two. So the bindings are filed under one value they need (an automation id, a name,
a WPF property), and a control only meets the ones filed under its own values.

Everything here is *sound*: a binding is left out only when it certainly cannot resolve to the
control. What cannot be told (a regular expression, a value that cannot be read) stays in.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Protocol, cast

from wintestkit.engine.locator import Locator, WindowLocator, match_value
from wintestkit.errors import InspectorError, InvalidLocatorError, WtkError

if TYPE_CHECKING:
    from wintestkit.engine.managed import ManagedPath
    from wintestkit.inspector.client import InspectorClient
    from wintestkit.uia.element import ElementInfo

_IDENTITY = ("automation_id", "name", "class_name", "control_type")
#: One request takes this many controls and this many properties of each at most.
_BATCH = 32
_READ_SECONDS = 2.0


class _Unknown:
    """The value could not be told, so it rules nothing out."""


UNKNOWN: Final = _Unknown()
#: What the control's own WPF object says: a text, ``None`` for a value that is no text, or
#: :data:`UNKNOWN`.
Fact = str | None | _Unknown
#: What is known of a control's WPF properties, by key; a missing key is :data:`UNKNOWN`.
Facts = Mapping[str, Fact]
#: How to read each WPF property the definitions of a project ask for, by key (``clr:Name``).
Paths = dict[str, "ManagedPath"]


@dataclass(frozen=True)
class Prefilter:
    """The properties of a definition's final link that the control itself must satisfy.

    ``None`` fields are unconstrained. ``item`` locators (grid rows and cells) resolve to an element
    other than the one the link matches, so they are never filtered. ``managed`` holds the WPF
    properties the link compares with a plain text, by key (``clr:Name``).
    """

    automation_id: Any = None
    name: Any = None
    class_name: Any = None
    control_type: str | None = None
    unfiltered: bool = False
    managed: tuple[tuple[str, str], ...] = ()

    @property
    def is_open(self) -> bool:
        """Whether nothing at all is known to rule a control out."""
        return self.unfiltered or (not self.fit() and not self.managed)

    def fit(self) -> tuple[str, ...]:
        """The names of the properties this filter constrains (none for an unfiltered one)."""
        if self.unfiltered:
            return ()
        return tuple(
            name
            for name, value in (
                ("automationId", self.automation_id),
                ("name", self.name),
                ("className", self.class_name),
                ("controlType", self.control_type),
            )
            if value is not None
        )

    def accepts(self, info: ElementInfo, facts: Facts | None = None) -> bool:
        if self.unfiltered:
            return True
        return (
            (self.control_type is None or info.control_type == self.control_type)
            and (self.automation_id is None or match_value(self.automation_id, info.automation_id))
            and (self.name is None or match_value(self.name, info.name))
            and (self.class_name is None or match_value(self.class_name, info.class_name))
            and (not facts or self._fits(facts))
        )

    def _fits(self, facts: Facts) -> bool:
        return all(facts.get(key, UNKNOWN) in (UNKNOWN, text) for key, text in self.managed)


def prefilter(locator: Locator | WindowLocator, *, window: bool, paths: Paths) -> Prefilter:
    """The filter of a definition's locator; ``paths`` collects how to read its WPF properties."""
    if window:
        assert isinstance(locator, WindowLocator)
        return Prefilter(
            automation_id=locator.automation_id,
            name=locator.title,
            class_name=locator.class_name,
            unfiltered=locator.process is not None,
        )
    assert isinstance(locator, Locator)
    return Prefilter(
        automation_id=locator.automation_id,
        name=locator.name,
        class_name=locator.class_name,
        control_type=locator.control_type,
        unfiltered=locator.item is not None,
        managed=_managed_texts(locator, paths),
    )


def _managed_texts(locator: Locator, paths: Paths) -> tuple[tuple[str, str], ...]:
    """The WPF properties the final link compares with a text.

    A link that has another form for UI Automation may be searched without them, and one that can
    select a window node compares them with the node's own label, so those have none.
    """
    if not locator.where or locator.uia_form is not None or locator.tree == "windows":
        return ()
    if locator.app_scope and locator.tree == "objects":
        return ()
    from wintestkit.engine.managed import ManagedCondition
    from wintestkit.engine.properties import resolve_where

    try:
        constraints = resolve_where(
            locator.where, locator.describe_link(), locator.taken(), locator.written
        )
    except InvalidLocatorError:
        return ()
    found: list[tuple[str, str]] = []
    for item in constraints:
        if not isinstance(item, ManagedCondition) or type(item.value) is not str:
            continue
        # The inspector compares these two with more than the value it reads.
        if item.key != "type:Is" and item.path.segments[0].kind != "uia":
            paths.setdefault(item.key, item.path)
            found.append((item.key, item.value))
    return tuple(found)


# -- what the control says -------------------------------------------------------------------------


def read_facts(
    nodes: Sequence[tuple[ElementInfo, Any]], paths: Paths, deadline: float
) -> list[Facts]:
    """The own values of each control (properties, live control), read from its WPF object.

    The inspector compares a definition's text with exactly these values, so a different text
    rules the definition out. One request serves many controls; a property that only some types
    have is only asked of a control on its own. What is not read in time stays unknown.
    """
    reader = _Reader(paths, deadline)
    if paths:
        with suppress(WtkError, OSError):  # there may be no inspector to ask
            reader.read([(place, *node) for place, node in enumerate(nodes) if node[1] is not None])
    return [reader.found.get(place, {}) for place in range(len(nodes))]


def _is_frame(info: ElementInfo, node: Any) -> bool:
    """Whether a control is a piece Windows itself draws on the frame of a WPF window.

    That is its title bar and the buttons and menu on it. They have no window handle of their
    own and no WPF object, so none of the values a definition can ask for.
    """
    from wintestkit.engine.query import root_handle
    from wintestkit.uia.element import from_handle

    if info.framework_id not in ("", "Win32") or info.native_window_handle:
        return False
    handle = root_handle(node)
    return bool(handle) and from_handle(handle).framework_id == "WPF"


def _is_plain(path: ManagedPath) -> bool:
    """Whether every control has the property, so reading it cannot fail for want of it."""
    segments = path.segments
    return segments[0].kind in ("object", "type") or (
        len(segments) == 1 and segments[0].kind == "property" and segments[0].name == "Name"
    )


class _Reader:
    """Reads properties of WPF objects in as few requests as possible."""

    def __init__(self, paths: Paths, deadline: float) -> None:
        self._paths = paths
        self._deadline = deadline
        self.found: dict[int, dict[str, Fact]] = {}

    def read(self, nodes: Sequence[tuple[int, ElementInfo, Any]]) -> None:
        from wintestkit import runtime
        from wintestkit.backends.element import WpfElement
        from wintestkit.engine.managed import locator_deadline
        from wintestkit.engine.query import root_handle
        from wintestkit.engine.wpf_resolve import managed_capable, to_managed

        plain = [key for key in self._paths if _is_plain(self._paths[key])]
        others = [key for key in self._paths if key not in plain]
        clients: dict[int, InspectorClient] = {}
        groups: dict[int, list[tuple[int, tuple[int, ...], int | None]]] = {}
        for place, info, node in nodes:
            if not isinstance(node, WpfElement):
                if not managed_capable(node):
                    if _is_frame(info, node):
                        self.found[place] = dict.fromkeys(self._paths)
                    continue
                if len(nodes) == 1:
                    node = to_managed(node)
            if isinstance(node, WpfElement):
                if not node.ref.is_winforms:  # searched by its UI Automation properties
                    for keys in (plain, others) if len(nodes) == 1 else (plain,):
                        for part in _parts(keys):
                            self._object(node, place, part)
                continue
            if info.process_id not in clients:
                clients[info.process_id] = runtime.managed_client_for(
                    info.process_id, deadline=locator_deadline(), target_hwnd=root_handle(node)
                )
            runtime_id, handle = tuple(int(part) for part in info.runtime_id.split(".")), None
            if info.native_window_handle:
                runtime_id, handle = runtime.managed_element_identity(node)
            groups.setdefault(info.process_id, []).append((place, runtime_id, handle))
        for process_id, controls in groups.items():
            for some in _parts(controls):
                for part in _parts(plain):
                    self._controls(clients[process_id], some, part)

    def _late(self) -> bool:
        return time.monotonic() >= self._deadline

    def _object(self, node: Any, place: int, keys: Sequence[str]) -> None:
        from wintestkit.engine.managed import operation_deadline

        if self._late():
            return
        try:
            values, _ = node.client.read(
                node.ref.object_id,
                node.ref.generation,
                [self._paths[key].segments for key in keys],
                deadline=operation_deadline(_READ_SECONDS),
            )
        except InspectorError as error:
            if error.code != "memberNotFound":
                return
            if len(keys) == 1:
                self._note(place, keys[0], None)
            else:
                for half in _halves(keys):
                    self._object(node, place, half)
            return
        for key, item in zip(keys, values, strict=True):
            self._note(place, key, _fact(item.value))

    def _controls(
        self,
        client: InspectorClient,
        controls: Sequence[tuple[int, tuple[int, ...], int | None]],
        keys: Sequence[str],
    ) -> None:
        from wintestkit.engine.managed import operation_deadline

        if self._late():
            return
        try:
            results = client.read_batch(
                [(runtime_id, handle) for _, runtime_id, handle in controls],
                [self._paths[key] for key in keys],
                deadline=operation_deadline(_READ_SECONDS),
            )
        except InspectorError as error:
            if error.code == "memberNotFound" and len(controls) > 1:  # not all have them all
                for some in _halves(controls):
                    self._controls(client, some, keys)
            return
        for (place, _, _), result in zip(controls, results, strict=True):
            ref = result.mapping.object_ref
            if result.mapping.status != "exact" or ref is None or ref.is_winforms:
                continue
            for key, item in zip(keys, result.values, strict=True):
                self._note(place, key, _fact(item.value))

    def _note(self, place: int, key: str, fact: Fact) -> None:
        self.found.setdefault(place, {})[key] = fact


def _parts[T](items: Sequence[T]) -> list[Sequence[T]]:
    return [items[start : start + _BATCH] for start in range(0, len(items), _BATCH)]


def _halves[T](items: Sequence[T]) -> tuple[Sequence[T], Sequence[T]]:
    middle = len(items) // 2
    return items[:middle], items[middle:]


def _fact(value: Any) -> Fact:
    if value.status == "nullIntermediate":
        return None
    if value.status != "ok" or value.truncated_at is not None:
        return UNKNOWN
    if value.kind in ("string", "enum"):
        return value.scalar if isinstance(value.scalar, str) else UNKNOWN
    return None if value.kind in ("null", "boolean", "integer", "number") else UNKNOWN


# -- the index -------------------------------------------------------------------------------------


class Indexed(Protocol):
    """A binding as the index sees it."""

    @property
    def kind(self) -> str: ...
    @property
    def prefilter(self) -> Prefilter: ...


class BindingIndex[B: Indexed]:
    """The bindings of a catalogue, each filed under one value it needs.

    ``facts`` is what is known of a control's own WPF properties (see :func:`read_facts`). For a
    group of controls the answer comes in two parts: :meth:`told` for each of them and
    :meth:`untold`, which is the same for every control with the same :meth:`unknown` keys.
    """

    def __init__(self, bindings: Sequence[B], paths: Paths) -> None:
        self._bindings = bindings
        self.paths = paths
        self._identity: dict[str, dict[str, list[int]]] = {name: {} for name in _IDENTITY}
        self._managed: dict[str, dict[str, list[int]]] = {}
        #: By the property they are filed under: those that also constrain something else, which
        #: can still speak against a control whose value is not known, and those that do not.
        self._mixed: dict[str, list[int]] = {}
        self._bare: dict[str, list[int]] = {}
        self._patterns: list[int] = []
        self._open: list[int] = []
        self._order = {id(binding): position for position, binding in enumerate(bindings)}
        uses = Counter(pair for binding in bindings for pair in binding.prefilter.managed)
        for position, binding in enumerate(bindings):
            self._shelf(binding.prefilter, position, uses).append(position)

    def _shelf(
        self, wanted: Prefilter, position: int, uses: Mapping[tuple[str, str], int]
    ) -> list[int]:
        if wanted.is_open:
            return self._open
        for name in _IDENTITY[:2]:  # an id or a name tells far more than a class or a type
            value = getattr(wanted, name)
            if isinstance(value, str):
                return self._identity[name].setdefault(value, [])
        if wanted.managed:
            # The value fewest others share tells most, if it can be read at all.
            key, text = min(
                wanted.managed, key=lambda pair: (not _is_plain(self.paths[pair[0]]), uses[pair])
            )
            alone = len(wanted.managed) == 1 and not wanted.fit()
            (self._bare if alone else self._mixed).setdefault(key, []).append(position)
            return self._managed.setdefault(key, {}).setdefault(text, [])
        for name in _IDENTITY[2:]:
            value = getattr(wanted, name)
            if isinstance(value, str):
                return self._identity[name].setdefault(value, [])
        return self._patterns

    def order(self, binding: B) -> int:
        """The binding's place in the catalogue."""
        return self._order[id(binding)]

    def unknown(self, facts: Facts) -> frozenset[str]:
        """The keys bindings are filed under whose value at the control is not known."""
        return frozenset(key for key in self._managed if facts.get(key, UNKNOWN) is UNKNOWN)

    def possible(self, info: ElementInfo, kinds: Collection[str], facts: Facts) -> list[B]:
        """Every binding that may resolve to the control, in catalogue order."""
        rest = self.untold(kinds, self.unknown(facts))
        return sorted([*self.told(info, kinds, facts), *rest], key=self.order)

    def told(self, info: ElementInfo, kinds: Collection[str], facts: Facts) -> list[B]:
        """The bindings of :meth:`possible` that something about the control speaks for."""
        positions = list(self._patterns)
        for name, shelf in self._identity.items():
            positions += shelf.get(cast(str, getattr(info, name)), ())
        for key, texts in self._managed.items():
            fact = facts.get(key, UNKNOWN)
            if isinstance(fact, str):
                positions += texts.get(fact, ())
            elif fact is not None:
                positions += self._mixed.get(key, ())
        listed = self._listed(positions, kinds)
        return [binding for binding in listed if binding.prefilter.accepts(info, facts)]

    def untold(self, kinds: Collection[str], unknown: Iterable[str]) -> list[B]:
        """The rest of them: nothing the control shows speaks for or against one."""
        bare = (position for key in unknown for position in self._bare.get(key, ()))
        return self._listed([*self._open, *bare], kinds)

    def managed(self) -> list[B]:
        """The bindings that reading a control's WPF properties can rule out."""
        return [
            self._bindings[position]
            for shelf in (self._bare, self._mixed)
            for positions in shelf.values()
            for position in positions
        ]

    def _listed(self, positions: Iterable[int], kinds: Collection[str]) -> list[B]:
        found = (self._bindings[position] for position in sorted(positions))
        return [binding for binding in found if binding.kind in kinds]
