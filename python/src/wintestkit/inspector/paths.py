"""Parse qualified managed paths without evaluating target code."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, cast

from wintestkit.errors import InvalidLocatorError

MANAGED_PREFIXES = ("type:", "clr:", "field:", "dp:", "wpf:")

#: The names ``wpf:`` reads: the migration text of an element and its same-type ordinal.
OBJECT_NAMES = (
    "Text",
    "NameText",
    "Ordinal",
    "OrdinalNo",
    "AutomationId",
    "ItemTexts",
    "SelectedIndices",
    "ItemText",
    "ItemSelected",
    "TabCaption",
    "ItemInformation",
    "ColumnHeader",
    "CellText",
)


@dataclass(frozen=True)
class PathSegment:
    kind: Literal["property", "field", "dependency", "type", "uia", "object"]
    name: str
    declaring_type: str | None = None
    member_key: str | None = None
    owner_type: str | None = None
    owner_assembly: str | None = None
    arguments: tuple[dict[str, str], ...] | None = None

    @classmethod
    def from_json(cls, value: object) -> PathSegment:
        if not isinstance(value, dict):
            raise ValueError("Invalid path segment")
        data = cast(dict[str, Any], value)
        kind = data.get("kind")
        if kind in ("property", "field"):
            required, allowed = {"kind", "name"}, {"kind", "name", "declaringType", "memberKey"}
            if kind == "property":
                allowed.add("arguments")
        elif kind == "dependency":
            required = {"kind", "name", "ownerType"}
            allowed = required | {"ownerAssembly"}
        elif kind in ("type", "uia", "object"):
            required = allowed = {"kind", "name"}
        else:
            raise ValueError("Invalid path segment kind")
        if kind == "object" and data.get("name") in {
            "ItemText",
            "ItemSelected",
            "TabCaption",
            "ItemInformation",
            "ColumnHeader",
            "CellText",
        }:
            allowed = allowed | {"arguments"}
        if not required <= data.keys() or not data.keys() <= allowed:
            raise ValueError("Invalid path segment fields")
        for key in allowed - {"kind", "arguments"}:
            if key in data and (
                not isinstance(data[key], str)
                or not 1
                <= len(data[key])
                <= (8192 if key in {"declaringType", "memberKey", "ownerType"} else 1024)
            ):
                raise ValueError("Invalid path segment string")
        if kind == "type" and data["name"] not in {
            "Name",
            "FullName",
            "AssemblyName",
            "AssemblyQualifiedName",
            "BaseTypes",
        }:
            raise ValueError("Invalid type metadata name")
        if kind == "object" and data["name"] not in OBJECT_NAMES:
            raise ValueError("Invalid object-tree name")
        if (
            kind == "uia"
            and not re.fullmatch(r"(?:selection|item)_name_(0|[1-9][0-9]{0,8})", data["name"])
            and data["name"]
            not in {
                "automation_id",
                "name",
                "class_name",
                "control_type",
                "supported_patterns",
                "value",
                "is_read_only",
                "toggle_state",
                "is_selected",
                "expand_state",
                "range_value",
                "document_text",
                "is_password",
                "selection_count",
                "item_count",
                "data_row_count",
            }
        ):
            raise ValueError("Invalid UIA name")
        raw_arguments: object = data.get("arguments")
        arguments: tuple[dict[str, str], ...] | None = None
        if raw_arguments is not None:
            items = cast("list[object]", raw_arguments) if isinstance(raw_arguments, list) else None
            if items is None or len(items) > 16:
                raise ValueError("Invalid path arguments")
            checked: list[dict[str, str]] = []
            for item in items:
                entry = cast("dict[str, object]", item) if isinstance(item, dict) else None
                text = entry.get("text") if entry is not None else None
                if (
                    entry is None
                    or set(entry) != {"kind", "text"}
                    or entry["kind"] not in ("value", "null", "enum")
                    or not isinstance(text, str)
                    or len(text) > 4096
                ):
                    raise ValueError("Invalid path arguments")
                checked.append({"kind": str(entry["kind"]), "text": text})
            arguments = tuple(checked)
        elif "arguments" in data:
            raise ValueError("Invalid path arguments")
        return cls(
            kind,
            data["name"],
            data.get("declaringType"),
            data.get("memberKey"),
            data.get("ownerType"),
            data.get("ownerAssembly"),
            arguments,
        )

    def to_json(self) -> dict[str, object]:
        result: dict[str, object] = {"kind": self.kind, "name": self.name}
        for key, value in (
            ("declaringType", self.declaring_type),
            ("memberKey", self.member_key),
            ("ownerType", self.owner_type),
            ("ownerAssembly", self.owner_assembly),
        ):
            if value is not None:
                result[key] = value
        if self.arguments is not None:
            result["arguments"] = list(self.arguments)
        return result


@dataclass(frozen=True)
class ManagedPath:
    canonical: str
    segments: tuple[PathSegment, ...]

    def to_json(self) -> list[dict[str, object]]:
        return [segment.to_json() for segment in self.segments]


def is_managed_key(key: str) -> bool:
    return key.startswith(MANAGED_PREFIXES)


def _split(text: str, separator: str, offset: int) -> list[str]:
    parts: list[str] = []
    part = ""
    index = 0
    in_attached = False
    while index < len(text):
        char = text[index]
        if char == "\\":
            if index + 1 >= len(text) or text[index + 1] not in (separator, "\\"):
                raise InvalidLocatorError(f"Invalid escape at position {offset + index}: {char!r}")
            index += 1
            part += text[index]
        elif char == "(" and separator == ".":
            if part or in_attached:
                raise InvalidLocatorError("Invalid attached property")
            in_attached = True
            part += char
        elif char == ")" and separator == ".":
            if not in_attached:
                raise InvalidLocatorError("Unbalanced attached property")
            in_attached = False
            part += char
        elif char == separator and not in_attached:
            if not part:
                raise InvalidLocatorError(f"Empty segment at position {offset + index}")
            parts.append(part)
            part = ""
        elif char in "():*" or char.isspace():
            raise InvalidLocatorError(f"Invalid character {char!r} at position {offset + index}")
        else:
            part += char
        index += 1
    if in_attached:
        raise InvalidLocatorError("Unbalanced attached property")
    if not part:
        raise InvalidLocatorError(f"Empty segment at position {offset + len(text)}")
    parts.append(part)
    for part in parts:
        if "(" in part or ")" in part:
            if not re.fullmatch(r"\((?:[A-Za-z_][\w]*\.)+[A-Za-z_][\w]*\)", part):
                raise InvalidLocatorError(f"Invalid attached property {part!r}")
            continue
        if part.isdecimal():
            raise InvalidLocatorError(f"Integer index {part!r} is not allowed")
        if ("[" in part or "]" in part) and not re.fullmatch(r"[^\[\]]+\[-?[0-9]{1,9}\]", part):
            raise InvalidLocatorError(f"Invalid indexer {part!r}")
    normalized: list[str] = []
    for part in parts:
        if part.startswith("Item[") and normalized and "[" not in normalized[-1]:
            normalized[-1] += part[4:]
        else:
            normalized.append(part)
    return normalized


def parse_managed_key(key: str) -> ManagedPath:
    try:
        return _parse_managed_key(key)
    except InvalidLocatorError as error:
        raise InvalidLocatorError(
            f"The property path isn't valid. Check it in the Spy.\nDetails: {error}; path: {key!r}"
        ) from error


def _parse_managed_key(key: str) -> ManagedPath:
    try:
        encoded = key.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InvalidLocatorError("Managed path contains invalid Unicode") from error
    if len(encoded) > 32768:
        raise InvalidLocatorError("Managed path exceeds 32768 UTF-8 bytes")
    if not is_managed_key(key):
        raise InvalidLocatorError("Unknown managed path prefix at position 0")
    prefix, body = key.split(":", 1)
    offset = len(prefix) + 1
    if prefix == "type":
        facet, marker, nested = body.partition("@")
        if facet not in {
            "Name",
            "FullName",
            "AssemblyName",
            "AssemblyQualifiedName",
            "BaseTypes",
            "Is",
        }:
            raise InvalidLocatorError(f"Invalid type name {facet!r} at position {offset}")
        if marker:
            if facet == "Is":
                raise InvalidLocatorError("type:Is cannot read a nested value")
            segments = [
                PathSegment("property", name)
                for name in _split(nested, ".", offset + len(facet) + 1)
            ]
            segments.append(PathSegment("type", facet))
        else:
            segments = [PathSegment("type", facet)]
    elif prefix == "wpf":
        if body not in OBJECT_NAMES:
            raise InvalidLocatorError(
                f"Invalid wpf: name {body!r} at position {offset}; "
                "use wpf:Text, wpf:NameText, wpf:Ordinal, wpf:OrdinalNo or wpf:AutomationId"
            )
        segments = [PathSegment("object", body)]
    elif prefix == "dp":
        if body.count("|") != 1 or body.count("::") != 1:
            raise InvalidLocatorError(f"Invalid dependency path delimiters at position {offset}")
        assembly, remainder = body.split("|", 1)
        owner, remainder = remainder.split("::", 1)
        first, _, nested = remainder.partition("/")
        for value in (assembly, owner, first):
            if not value:
                raise InvalidLocatorError(f"Empty dependency name at position {offset}")
            for char in value:
                if char in "|:/\\[]()*" or char.isspace():
                    raise InvalidLocatorError(
                        f"Invalid character {char!r} at position {key.index(char, offset)}"
                    )
        segments = [PathSegment("dependency", first, owner_type=owner, owner_assembly=assembly)]
        if "/" in remainder:
            start = len(key) - len(nested)
            segments.extend(PathSegment("property", name) for name in _split(nested, "/", start))
    else:
        names = _split(body, ".", offset)
        # clr: paths preserve binding syntax; (Namespace.Owner.Property) becomes
        # a dependency segment whose owner assembly is resolved by the agent.
        segments: list[PathSegment] = []
        for i, name in enumerate(names):
            if name.startswith("("):
                owner, member = name[1:-1].rsplit(".", 1)
                segments.append(PathSegment("dependency", member, owner_type=owner))
            else:
                segments.append(
                    PathSegment("field" if prefix == "field" and i == 0 else "property", name)
                )
    if len(segments) > 8:
        raise InvalidLocatorError("Managed path exceeds 8 segments")
    return ManagedPath(key, tuple(segments))
