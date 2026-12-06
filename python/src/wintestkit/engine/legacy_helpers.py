"""Scalar legacy helper properties computed from WPF managed members."""

import base64
from contextlib import suppress
from typing import Any, cast

from wintestkit.inspector.paths import PathSegment

HELPER_NAMES = frozenset(
    {
        "wItemCount",
        "wItemList",
        "wSelectedItems",
        "wFocus",
        "wSelectedItem",
        "wIsDropDownOpened",
        "wTabCount",
        "wFocusedTab",
        "wRowCount",
        "wColumnCount",
        "wText",
        "wSelection",
        "wSelectionStart",
        "wSelectionEnd",
        "wLimit",
        "wExpanded",
        "wState",
        "wChecked",
        "wMin",
        "wMax",
        "wPosition",
        "wListSeparator",
    }
)

# Managed base types, parameter names, and the corresponding agent object key.
INDEXED_HELPERS = {
    "wItem": (("ComboBox", "ListBox"), ("Index",), "ItemText"),
    "wSelected": (("ListBox",), ("Index",), "ItemSelected"),
    "wTabCaption": (("TabControl",), ("Index",), "TabCaption"),
    "wItemInformation": (
        ("System.Windows.Controls.Primitives.MenuBase", "System.Windows.Controls.Ribbon.Ribbon"),
        ("Index",),
        "ItemInformation",
    ),
    "wColumn": (("DataGrid",), ("Index",), "ColumnHeader"),
    "wValue": (("DataGrid",), ("Row", "Column"), "CellText"),
}


def indexed_helpers(node: Any) -> list[dict[str, Any]]:
    types = {node.ref.type.full_name, *node.ref.type.base_types}
    return [
        {"name": name, "parameters": [{"name": arg, "type": "int"} for arg in args]}
        for name, (bases, args, _) in INDEXED_HELPERS.items()
        if any(
            (base if "." in base else "System.Windows.Controls." + base) in types for base in bases
        )
    ]


def read_indexed_helper(node: Any, name: str, arguments: object, deadline: float) -> dict[str, Any]:
    """Read a supported indexed helper through the agent."""
    from wintestkit.server import RpcError

    if name not in INDEXED_HELPERS:
        raise RpcError(
            -32602,
            "This helper is not available.",
            {
                "title": "This helper is not available.",
                "nextStep": "Choose another helper.",
                "actions": ["readAgain"],
            },
        )
    if name not in {item["name"] for item in indexed_helpers(node)}:
        raise RpcError(
            -32602,
            f"{name} does not work with this element.",
            {
                "title": f"{name} does not work with this element.",
                "nextStep": "Choose another element.",
                "actions": ["pickAgain"],
            },
        )
    _, parameters, key = INDEXED_HELPERS[name]
    values_in = cast("list[object]", arguments) if isinstance(arguments, list) else None
    if values_in is None or len(values_in) != len(parameters):
        quantity = "number" if len(parameters) == 1 else "numbers"
        message = f"{name} needs {len(parameters)} {quantity}: {', '.join(parameters)}."
        raise RpcError(
            -32602,
            message,
            {
                "title": message,
                "nextStep": "Enter the numbers and try again.",
                "actions": ["readAgain"],
            },
        )
    if any(type(arg) is not int for arg in values_in):
        message = f"{name} needs whole numbers."
        raise RpcError(
            -32602,
            message,
            {
                "title": message,
                "nextStep": "Enter whole numbers and try again.",
                "actions": ["readAgain"],
            },
        )
    segment = PathSegment(
        "object", key, arguments=tuple({"kind": "value", "text": str(arg)} for arg in values_in)
    )
    values, _ = node.client.read(
        node.ref.object_id, node.ref.generation, [(segment,)], deadline=deadline
    )
    value = values[0].value
    if value.status != "ok":
        return {"error": "Redacted" if value.status == "redacted" else value.message}
    return {"value": value.scalar}


def read_helpers(node: Any, deadline: float) -> dict[str, Any]:
    """Read only helpers supported by the object's managed base types."""
    types = {node.ref.type.full_name, *node.ref.type.base_types}
    prefix = "System.Windows.Controls."

    def has(name: str) -> bool:
        return prefix + name in types

    members: dict[str, tuple[str, ...]] = {}
    result: dict[str, Any] = {}
    if has("ComboBox") or has("ListBox"):
        members["wItemCount"] = ("Items", "Count")
        result["wListSeparator"] = "|"
    if has("ComboBox"):
        members.update(
            wSelectedItem=("SelectedIndex",), wText=("Text",), wIsDropDownOpened=("IsDropDownOpen",)
        )
    if has("TabControl"):
        members.update(wTabCount=("Items", "Count"), wFocusedTab=("SelectedIndex",))
    if has("DataGrid"):
        members.update(wRowCount=("Items", "Count"), wColumnCount=("Columns", "Count"))
    if has("TextBox"):
        members.update(
            wText=("Text",),
            wSelection=("SelectedText",),
            wSelectionStart=("SelectionStart",),
            wSelectionEnd=("SelectionLength",),
            wLimit=("MaxLength",),
        )
    if has("Expander"):
        members["wExpanded"] = ("IsExpanded",)
    if has("RadioButton"):
        members["wChecked"] = ("IsChecked",)
    elif prefix + "Primitives.ToggleButton" in types:
        members["wState"] = ("IsChecked",)
    if prefix + "Primitives.RangeBase" in types:
        members.update(wMin=("Minimum",), wMax=("Maximum",), wPosition=("Value",))
    if has("ListBox"):
        members["wFocus"] = ("SelectedIndex",)
        members["_focusWithin"] = ("IsKeyboardFocusWithin",)
    if not members:
        return result
    # Object text performs the identity redaction check before exposing text members.
    text_names = {"wText", "wSelection"} & members.keys()
    paths = [tuple(PathSegment("property", part) for part in path) for path in members.values()]
    if text_names:
        paths.append((PathSegment("object", "Text"),))
    collection = has("ComboBox") or has("ListBox")
    values, _ = node.client.read(node.ref.object_id, node.ref.generation, paths, deadline=deadline)
    text_allowed = not text_names or values[len(members)].value.status == "ok"
    for (name, _), item in zip(members.items(), values, strict=False):
        value = item.value
        if value.status != "ok" or (name in text_names and not text_allowed):
            continue
        if value.kind not in ("integer", "number", "boolean", "string", "null"):
            continue
        result[name] = None if value.kind == "null" else value.scalar
    collection_values = values[:0]
    if collection:
        collection_paths = [(PathSegment("object", "ItemTexts"),)]
        if has("ListBox"):
            collection_paths.append((PathSegment("object", "SelectedIndices"),))
        with suppress(Exception):
            collection_values, _ = node.client.read(
                node.ref.object_id, node.ref.generation, collection_paths, deadline=deadline
            )
    if collection_values:
        item_value = collection_values[0].value
        if (
            item_value.status == "ok"
            and item_value.kind == "string"
            and isinstance(item_value.scalar, str)
        ):
            parts = item_value.scalar.split("\n")
            if parts[0] == "0":
                texts = [base64.b64decode(part).decode("utf-8") for part in parts[1:]]
                result["wItemList"] = "|".join(texts)
                if has("ListBox") and len(collection_values) > 1:
                    selected = collection_values[1].value
                    if (
                        selected.status == "ok"
                        and selected.kind == "string"
                        and isinstance(selected.scalar, str)
                    ):
                        indices = [int(index) for index in selected.scalar.split(",") if index]
                        if all(0 <= index < len(texts) for index in indices):
                            result["wSelectedItems"] = "|".join(texts[index] for index in indices)
    if has("ListBox") and not result.pop("_focusWithin", False):
        result["wFocus"] = -1
    if "wState" in result:
        result["wState"] = 2 if result["wState"] is None else int(result["wState"])
    if "wSelectionEnd" in result:
        if "wSelectionStart" in result:
            result["wSelectionEnd"] += result["wSelectionStart"]
        else:
            del result["wSelectionEnd"]
    return result
