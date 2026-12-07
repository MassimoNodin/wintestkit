"""Locator data model: how elements and windows are described.

``describe()`` output is used in errors, events, reports and the editor UI, so its format is
stable and mirrored by ``describeLocator()`` in the VS Code extension (see
``tests/contract/fixtures/describe_cases.json``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

from wintestkit.engine.properties import AsText, Where, normalize_where
from wintestkit.errors import InvalidLocatorError
from wintestkit.uia.constants import CONTROL_TYPES, normalize_control_type

Matcher = str | re.Pattern[str]
MatcherData = str | dict[str, str]

_FLAG_BITS = ((re.IGNORECASE, "i"), (re.MULTILINE, "m"), (re.DOTALL, "s"), (re.VERBOSE, "x"))
_FLAG_BY_LETTER = {letter: bit for bit, letter in _FLAG_BITS}


def match_value(matcher: Matcher, value: str) -> bool:
    """Strings match by equality, compiled patterns by ``re.search``."""
    if isinstance(matcher, str):
        return matcher == value
    return matcher.search(value) is not None


def _flag_letters(pattern: re.Pattern[str]) -> str:
    return "".join(letter for bit, letter in _FLAG_BITS if pattern.flags & bit)


def matcher_to_data(matcher: Matcher) -> MatcherData:
    """Convert a matcher to its protocol ``Matcher`` JSON shape."""
    if isinstance(matcher, str):
        return matcher
    data = {"regex": matcher.pattern}
    flags = _flag_letters(matcher)
    if flags:
        data["flags"] = flags
    return data


def matcher_from_data(data: Any) -> Matcher:
    """Inverse of :func:`matcher_to_data`."""
    if isinstance(data, str):
        return data
    if isinstance(data, Mapping):
        mapping = cast("Mapping[str, Any]", data)
        pattern = mapping.get("regex")
        if isinstance(pattern, str):
            flags = 0
            for letter in str(mapping.get("flags", "")):
                if letter not in _FLAG_BY_LETTER:
                    raise ValueError(f"unknown regex flag {letter!r} (expected a subset of 'imsx')")
                flags |= _FLAG_BY_LETTER[letter]
            return re.compile(pattern, flags)
    raise ValueError(f"invalid matcher: {data!r}")


def describe_matcher(matcher: Matcher) -> str:
    """Render a matcher as ``"text"`` or ``/pattern/flags``."""
    if isinstance(matcher, str):
        return json.dumps(matcher, ensure_ascii=False)
    return f"/{matcher.pattern}/{_flag_letters(matcher)}"


def _check_unknown_keys(kind: str, data: Mapping[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ValueError(f"unknown {kind} key(s): {', '.join(unknown)}")


Written = tuple[tuple[str, str], ...]

_LOCATOR_DATA_KEYS = {
    "automation_id": "automationId",
    "name": "name",
    "class_name": "className",
    "control_type": "controlType",
}
_WINDOW_DATA_KEYS = {"name": "title", "class_name": "className", "automation_id": "automationId"}


def _display_name(key: str) -> str:
    """The written spelling of an internal property key (the key itself when it has none)."""
    from wintestkit.engine.names import written_name

    try:
        return written_name(key)
    except ValueError:
        return key


def _value_text(value: Any) -> str:
    if isinstance(value, AsText):
        return f"AsText({json.dumps(value.text, ensure_ascii=False)})"
    if isinstance(value, str | re.Pattern):
        return describe_matcher(cast("Matcher", value))
    return json.dumps(value)


def describe_properties(properties: Sequence[tuple[str, Any]], written: Written) -> list[str]:
    """Render ``Name="OK"`` parts: written properties in declaration order, the rest after.

    ``properties`` are ``(internal key, value)`` pairs; ``written`` says how the declaration
    spelled each key. A property nobody wrote gets the public spelling of its key.
    """
    remaining = list(properties)
    parts: list[str] = []
    for key, name in written:
        for position, (candidate, value) in enumerate(remaining):
            if candidate == key:
                parts.append(f"{name}={_value_text(value)}")
                del remaining[position]
                break
    parts.extend(f"{_display_name(key)}={_value_text(value)}" for key, value in remaining)
    return parts


def written_to_data(written: Written, data_keys: Mapping[str, str]) -> dict[str, str]:
    """The ordered ``{property: written name}`` form that travels with serialized locators."""
    data: dict[str, str] = {}
    for key, name in written:
        data.setdefault(data_keys.get(key, key), name)
    return data


def written_from_data(data: Any, data_keys: Mapping[str, str]) -> Written:
    """Inverse of :func:`written_to_data`."""
    if not isinstance(data, Mapping):
        raise ValueError("written must be an object")
    internal = {value: key for key, value in data_keys.items()}
    pairs: list[tuple[str, str]] = []
    for key, name in cast("Mapping[Any, Any]", data).items():
        if not isinstance(key, str) or not isinstance(name, str) or not key or not name:
            raise ValueError("written maps property names to non-empty names")
        pairs.append((internal.get(key, key), name))
    return tuple(pairs)


def where_to_data(where: Where) -> dict[str, Any]:
    return {
        key: {"asText": value.text}
        if isinstance(value, AsText)
        else matcher_to_data(value)
        if isinstance(value, str | re.Pattern)
        else value
        for key, value in where
    }


def _where_value_from_data(value: Any) -> Any:
    if not isinstance(value, Mapping):
        return value
    mapping = cast("Mapping[str, Any]", value)
    if "asText" in mapping:
        _check_unknown_keys("asText matcher", mapping, {"asText"})
        return AsText(mapping["asText"])
    return matcher_from_data(mapping)


def where_from_data(data: Any) -> Where:
    if not isinstance(data, Mapping):
        raise ValueError("where must be an object")
    return normalize_where(
        {
            key: _where_value_from_data(value)
            for key, value in cast("Mapping[str, Any]", data).items()
        },
        {},
    )


def taken_properties(**values: tuple[str, Any]) -> dict[str, str]:
    return {key: value[0] for key, value in values.items() if value[1] is not None}


def _check_index(name: str, value: int | None, minimum: int = 0) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")


@dataclass(frozen=True, slots=True)
class WindowLocator:
    """Selects a top-level window of the application under test."""

    title: Matcher | None = None
    process: str | None = None
    class_name: Matcher | None = None
    automation_id: Matcher | None = None
    index: int | None = None
    where: Where = ()
    written: tuple[tuple[str, str], ...] = field(default=(), compare=False)

    def __post_init__(self) -> None:
        _check_index("window index", self.index)
        object.__setattr__(self, "where", normalize_where(dict(self.where), self.taken()))

    def taken(self) -> dict[str, str]:
        return taken_properties(
            Name=("title", self.title),
            ClassName=("class_name", self.class_name),
            AutomationId=("automation_id", self.automation_id),
        )

    def is_empty(self) -> bool:
        return (
            self.title is None
            and self.process is None
            and self.class_name is None
            and self.automation_id is None
            and self.index is None
            and not self.where
        )

    def describe(self, kind: str | None = None) -> str:
        """Written form, e.g. ``Window[Name="Orders", process="app.exe"]``."""
        properties = [
            (key, value)
            for key, value in (
                ("automation_id", self.automation_id),
                ("name", self.title),
                ("class_name", self.class_name),
            )
            if value is not None
        ]
        parts = describe_properties([*properties, *self.where], self.written)
        if self.process is not None:
            parts.append(f"process={json.dumps(self.process, ensure_ascii=False)}")
        if self.index is not None:
            parts.append(f"index={self.index}")
        return f"Window[{', '.join(parts)}]" if parts else "Window"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.where:
            data["where"] = where_to_data(self.where)
        if self.title is not None:
            data["title"] = matcher_to_data(self.title)
        if self.process is not None:
            data["process"] = self.process
        if self.class_name is not None:
            data["className"] = matcher_to_data(self.class_name)
        if self.automation_id is not None:
            data["automationId"] = matcher_to_data(self.automation_id)
        if self.index is not None:
            data["index"] = self.index
        if self.written:
            data["written"] = written_to_data(self.written, _WINDOW_DATA_KEYS)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> WindowLocator:
        _check_unknown_keys(
            "window locator",
            data,
            {"title", "process", "className", "automationId", "index", "where", "written"},
        )
        return cls(
            title=matcher_from_data(data["title"]) if "title" in data else None,
            process=data.get("process"),
            class_name=matcher_from_data(data["className"]) if "className" in data else None,
            automation_id=(
                matcher_from_data(data["automationId"]) if "automationId" in data else None
            ),
            index=data.get("index"),
            where=where_from_data(data["where"]) if "where" in data else (),
            written=written_from_data(data["written"], _WINDOW_DATA_KEYS)
            if "written" in data
            else (),
        )


@dataclass(frozen=True, slots=True)
class ItemSelector:
    """Selects a grid row or cell after the grid itself has been resolved."""

    kind: Literal["row", "cell"]
    row: int
    column: int | str | None = None

    def __post_init__(self) -> None:
        if self.kind not in ("row", "cell"):
            raise ValueError(f"item kind must be 'row' or 'cell', got {self.kind!r}")
        _check_index("row", self.row)
        if self.kind == "cell" and self.column is None:
            raise ValueError("a cell selector needs a column")
        if isinstance(self.column, int) and not isinstance(self.column, bool):
            _check_index("column", self.column)

    def describe(self) -> str:
        if self.kind == "row":
            return f"row({self.row})"
        column = (
            json.dumps(self.column, ensure_ascii=False)
            if isinstance(self.column, str)
            else self.column
        )
        return f"cell({self.row}, {column})"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind, "row": self.row}
        if self.column is not None:
            data["column"] = self.column
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ItemSelector:
        _check_unknown_keys("item selector", data, {"kind", "row", "column"})
        return cls(kind=data["kind"], row=data["row"], column=data.get("column"))


@dataclass(frozen=True, slots=True)
class Locator:
    """Describes one UI Automation element, optionally relative to a ``within`` ancestor."""

    automation_id: Matcher | None = None
    name: Matcher | None = None
    control_type: str | None = None
    class_name: Matcher | None = None
    index: int | None = None
    depth: int | None = None
    within: Locator | None = None
    window: WindowLocator | None = None
    item: ItemSelector | None = None
    where: Where = ()
    #: OR across alternative property groups; each alternative holds only property fields.
    any_of: tuple[Locator, ...] = ()
    #: Keep only matches that contain a descendant matching this locator.
    has: Locator | None = None
    #: ``"objects"`` searches the migration object tree of a WPF window: depth counts its levels,
    #: the first match is the pre-order one and ``index`` counts in that order. ``None`` is the UIA
    #: tree.
    tree: Literal["objects", "windows"] | None = None
    #: The same link as the UIA tree understands it, used when the target is not a WPF window. Only
    #: its properties, ``where``, ``index``, ``any_of`` and ``has`` count; it is not serialized.
    uia_form: Locator | None = None
    #: Checked on the element ``index`` picked, after it: a ``Window(cls, caption, index)`` counts
    #: the sibling windows of its class and then requires this caption. Runtime-only, like
    #: ``uia_form``; it is not serialized.
    name_after_index: Matcher | None = None
    app_scope: bool = False
    allow_empty: bool = False
    written: tuple[tuple[str, str], ...] = field(default=(), compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "where", normalize_where(dict(self.where), self.taken()))
        if self.tree not in (None, "objects", "windows"):
            raise ValueError(f"tree must be 'objects', 'windows' or None, got {self.tree!r}")
        if self.uia_form is not None and not isinstance(self.uia_form, Locator):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("uia_form must be a Locator")
        if self.control_type is not None:
            object.__setattr__(self, "control_type", normalize_control_type(self.control_type))
        _check_index("index", self.index)
        _check_index("depth", self.depth, minimum=1)
        object.__setattr__(self, "any_of", tuple(self.any_of))
        if self.any_of:
            if len(self.any_of) < 2:
                raise ValueError("any_of needs at least two alternatives")
            for alternative in self.any_of:
                alternative.check_alternative()
            # Fail at construction time when an alternative contradicts the locator itself.
            expand_alternatives(self)
        if self.has is not None:
            if not isinstance(self.has, Locator):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise TypeError(
                    "The required child is invalid. Use an element or locator.\n"
                    "Details: has= must be an Element or a Locator"
                )
            self.has.check_has()
        if self.is_empty() and self.index is None and not self.allow_empty:
            raise ValueError("locator needs at least one property")

    def check_has(self) -> None:
        """Raise unless this locator is a valid ``has`` child (properties, where, any_of, depth)."""
        if self.is_empty():
            raise ValueError(
                "The required child has no properties. Add a property to its locator.\n"
                "Details: has= needs at least one property"
            )
        extras = [
            name
            for name, value in (
                ("index", self.index),
                ("within", self.within),
                ("window", self.window),
                ("item", self.item),
                ("has", self.has),
            )
            if value is not None
        ]
        if extras:
            raise ValueError(
                "The required child has unsupported options. Remove those options.\n"
                f"Details: has= takes properties, where, any_of and depth, not {', '.join(extras)}"
            )

    def check_alternative(self) -> None:
        """Raise unless this locator is a valid ``any_of`` alternative (properties only)."""
        if self.is_empty():
            raise ValueError("any_of alternatives need at least one property")
        extras = [
            name
            for name, value in (
                ("index", self.index),
                ("depth", self.depth),
                ("tree", self.tree),
                ("within", self.within),
                ("window", self.window),
                ("item", self.item),
                ("any_of", self.any_of or None),
                ("has", self.has),
            )
            if value is not None
        ]
        if extras:
            raise ValueError(f"any_of alternatives take only properties, not {', '.join(extras)}")

    def is_empty(self) -> bool:
        """True when no property is given (only valid together with ``index``)."""
        return (
            self.automation_id is None
            and self.name is None
            and self.control_type is None
            and self.class_name is None
            and not self.where
            and not self.any_of
            and self.has is None
        )

    def taken(self) -> dict[str, str]:
        return taken_properties(
            Name=("name", self.name),
            ClassName=("class_name", self.class_name),
            AutomationId=("automation_id", self.automation_id),
            ControlType=("control_type", self.control_type),
        )

    def chain(self) -> list[Locator]:
        """The ``within`` chain, outermost first, ``self`` last."""
        links: list[Locator] = []
        node: Locator | None = self
        while node is not None:
            links.append(node)
            node = node.within
        links.reverse()
        return links

    def with_index(self, index: int) -> Locator:
        """The same locator choosing match ``index``, in the UIA form too when it has one."""
        uia = self.uia_form.with_index(index) if self.uia_form is not None else None
        return replace(self, index=index, uia_form=uia)

    def with_item(self, item: ItemSelector) -> Locator:
        return replace(self, item=item)

    def for_uia(self) -> Locator:
        """This link as the UIA tree searches it: ``uia_form`` if it has one, else itself."""
        __tracebackhide__ = True
        if self.uia_form is None:
            if self.tree == "objects":
                raise InvalidLocatorError(
                    'Cannot search WPF objects in this window. Remove tree="objects" '
                    "or use a WPF window.\n"
                    f"Details: tree={self.tree!r} searches the WPF object tree: "
                    "it needs a WPF window with "
                    "the inspector, not a UIA-only window or backend: uia"
                )
            return self
        return replace(
            self.uia_form,
            depth=self.depth,
            within=self.within,
            window=self.window,
            item=self.item,
            tree=None,
            uia_form=None,
        )

    def exact_props(self) -> dict[str, str | int]:
        """Properties usable directly in a UIA condition (string matchers and control type)."""
        props: dict[str, str | int] = {}
        if isinstance(self.automation_id, str):
            props["automation_id"] = self.automation_id
        if isinstance(self.name, str):
            props["name"] = self.name
        if isinstance(self.class_name, str):
            props["class_name"] = self.class_name
        if self.control_type is not None:
            props["control_type"] = CONTROL_TYPES[self.control_type]
        return props

    def regex_props(self) -> dict[str, re.Pattern[str]]:
        """Properties that must be filtered in Python because they are regular expressions."""
        props: dict[str, re.Pattern[str]] = {}
        if isinstance(self.automation_id, re.Pattern):
            props["automation_id"] = self.automation_id
        if isinstance(self.name, re.Pattern):
            props["name"] = self.name
        if isinstance(self.class_name, re.Pattern):
            props["class_name"] = self.class_name
        return props

    def _property_items(self, with_control_type: bool) -> list[tuple[str, Any]]:
        fields = [
            ("automation_id", self.automation_id),
            ("name", self.name),
            ("class_name", self.class_name),
        ]
        if with_control_type:
            fields.append(("control_type", self.control_type))
        return [*((key, value) for key, value in fields if value is not None), *self.where]

    def describe_properties(self) -> str:
        """The property fields alone, e.g. ``AutomationId="Ok", ControlType="Button"``."""
        return ", ".join(describe_properties(self._property_items(True), self.written))

    def describe_link(
        self,
        include_item: bool = True,
        include_index: bool = True,
        include_within: bool = False,
        kind: str | None = None,
    ) -> str:
        """Describe this locator in its written form, e.g. ``Button[Name="OK", index=1]``.

        ``kind`` is the element kind the caller knows (``Button``, ``ComboBox``); the generic
        ``Element`` and no kind fall back to the control type, then to ``Element``. The ``within``
        chain is left out unless ``include_within`` is set; the window prefix belongs to
        :meth:`describe`.
        """
        # The control type is the element kind: it names the link instead of being a property.
        parts = describe_properties(self._property_items(False), self.written)
        if include_index and self.index is not None:
            parts.append(f"index={self.index}")
        if self.name_after_index is not None:
            parts.append(f"name_after_index={describe_matcher(self.name_after_index)}")
        if self.depth is not None:
            parts.append(f"depth={self.depth}")
        if self.tree is not None:
            parts.append(f"tree={self.tree}")
        if self.any_of:
            alternatives = " | ".join(alt.describe_properties() for alt in self.any_of)
            parts.append(f"any_of=({alternatives})")
        if self.has is not None:
            parts.append(f"has={self.has.describe_link()}")
        if include_within and self.within is not None:
            parts.append(f"within={self.within.describe_link(include_within=True)}")
        head = kind if kind not in (None, "Element", "Elements") else self.control_type or "Element"
        text = f"{head}[{', '.join(parts)}]" if parts else head
        if include_item and self.item is not None:
            text += f" > {self.item.describe()}"
        return text

    def describe(self, kind: str | None = None) -> str:
        """Stable written form, e.g. ``Button[Name="OK", within=Group[Name="A"]]``."""
        text = self.describe_link(include_within=True, kind=kind)
        if self.window is not None:
            text = f"{self.window.describe()} >> {text}"
        return text

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.where:
            data["where"] = where_to_data(self.where)
        if self.automation_id is not None:
            data["automationId"] = matcher_to_data(self.automation_id)
        if self.name is not None:
            data["name"] = matcher_to_data(self.name)
        if self.control_type is not None:
            data["controlType"] = self.control_type
        if self.class_name is not None:
            data["className"] = matcher_to_data(self.class_name)
        if self.index is not None:
            data["index"] = self.index
        if self.depth is not None:
            data["depth"] = self.depth
        if self.tree is not None:
            data["tree"] = self.tree
        if self.within is not None:
            data["within"] = self.within.to_dict()
        if self.window is not None:
            data["window"] = self.window.to_dict()
        if self.item is not None:
            data["item"] = self.item.to_dict()
        if self.any_of:
            data["anyOf"] = [alternative.to_dict() for alternative in self.any_of]
        if self.has is not None:
            data["has"] = self.has.to_dict()
        if self.written:
            data["written"] = written_to_data(self.written, _LOCATOR_DATA_KEYS)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Locator:
        _check_unknown_keys(
            "locator",
            data,
            {
                "automationId",
                "name",
                "controlType",
                "className",
                "index",
                "depth",
                "tree",
                "within",
                "window",
                "item",
                "where",
                "anyOf",
                "has",
                "written",
            },
        )
        return cls(
            automation_id=matcher_from_data(data["automationId"])
            if "automationId" in data
            else None,
            name=matcher_from_data(data["name"]) if "name" in data else None,
            control_type=data.get("controlType"),
            class_name=matcher_from_data(data["className"]) if "className" in data else None,
            index=data.get("index"),
            depth=data.get("depth"),
            tree=data.get("tree"),
            within=cls.from_dict(data["within"]) if "within" in data else None,
            window=WindowLocator.from_dict(data["window"]) if "window" in data else None,
            item=ItemSelector.from_dict(data["item"]) if "item" in data else None,
            where=where_from_data(data["where"]) if "where" in data else (),
            any_of=tuple(cls.from_dict(alt) for alt in data.get("anyOf", ())),
            has=cls.from_dict(data["has"]) if "has" in data else None,
            written=written_from_data(data["written"], _LOCATOR_DATA_KEYS)
            if "written" in data
            else (),
        )


def is_window_node(link: Locator) -> bool:
    """Whether this link selects window nodes: an application-level object-tree step on the
    HwndSource type or ``"HwndSource: <root visual type>"``. Its only child is the root visual."""
    from wintestkit.labels import WINDOW_NODE_PREFIX

    return (
        link.app_scope
        and link.tree == "objects"
        and any(
            isinstance(value, str)
            and (
                (
                    key == "type:Name"
                    and (value == "HwndSource" or value.startswith(WINDOW_NODE_PREFIX))
                )
                or (key == "type:FullName" and value == "System.Windows.Interop.HwndSource")
            )
            for key, value in link.where
        )
    )


def any_of_from_pairs(data: Sequence[Any] | None) -> tuple[Locator, ...]:
    """Convert the ``any_of=[("AutomationId", "S"), (["Name", "HelpText"], [...])]`` argument.

    Each alternative is a ``(names, values)`` pair, written as a tuple or a two-item list.
    """
    __tracebackhide__ = True
    if data is None:
        return ()
    if isinstance(data, Mapping | str | bytes):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise TypeError("any_of= must be a list of (names, values) pairs")
    from wintestkit.engine.names import positional_properties

    alternatives: list[Locator] = []
    for item in data:
        pair = cast("Sequence[Any]", item)
        if not isinstance(item, tuple | list) or len(pair) != 2:
            raise TypeError(
                'any_of= alternatives must be (names, values) pairs: any_of=[("AutomationId", "S")]'
            )
        fields = positional_properties(pair[0], pair[1])
        where = fields.pop("where", {})
        alternatives.append(Locator(**fields, where=tuple(where.items())))
    return tuple(alternatives)


def _merge_value(label: str, own: Any, other: Any) -> Any:
    if own is None:
        return other
    if other is None or own == other:
        return own
    raise ValueError(
        f"any_of alternative conflicts with the locator on {label}: {own!r} vs {other!r}"
    )


def expand_alternatives(link: Locator) -> list[Locator]:
    """One locator per ``any_of`` alternative, own properties merged; ``[link]`` otherwise."""
    __tracebackhide__ = True
    if not link.any_of:
        return [link]
    expanded: list[Locator] = []
    for alternative in link.any_of:
        where = dict(link.where)
        for key, value in alternative.where:
            where[key] = _merge_value(f"where[{key!r}]", where.get(key), value)
        expanded.append(
            replace(
                link,
                automation_id=_merge_value(
                    "automation_id", link.automation_id, alternative.automation_id
                ),
                name=_merge_value("name", link.name, alternative.name),
                control_type=_merge_value(
                    "control_type", link.control_type, alternative.control_type
                ),
                class_name=_merge_value("class_name", link.class_name, alternative.class_name),
                where=tuple(where.items()),
                any_of=(),
                has=None,
                index=None,
                written=(*link.written, *alternative.written),
            )
        )
    return expanded
