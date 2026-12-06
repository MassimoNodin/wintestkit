"""Translate old-suite finder properties for migration tools."""

from __future__ import annotations

import re
from typing import Any

from wintestkit import labels
from wintestkit.engine.names import resolve_name
from wintestkit.engine.properties import AsText
from wintestkit.errors import InvalidLocatorError

LEGACY_NAMES = {
    "wpfcontrolname": "WPFControlName",
    "wpfcontrolautomationid": "AutomationId",
    "controlid": "AutomationId",
    "winformscontrolname": "AutomationId",
    "clrfullclassname": "ClrFullClassName",
    "clrclassname": "ClrClassName",
    "wndclass": "ClassName",
    "classname": "ClassName",
    "wndcaption": "Name",
    "frameworkid": "FrameworkId",
    "localizedcontroltype": "LocalizedControlType",
    "visibleonscreen": "VisibleOnScreen",
    "wpfcontroltext": "WPFControlText",
    "wpfcontrolordinalno": "WPFControlOrdinalNo",
    "visible": "IsVisible",
    "enabled": "IsEnabled",
    "name": "Name",
    "exists": "Exists",
}


def legacy_property(name: str, value: Any, *, all_text: bool = False) -> list[tuple[str, Any]]:
    """Convert one legacy property, including label steps and legacy value coercions."""
    key = name.casefold()
    if key == "exists":
        if value is True:
            return []
        raise ValueError("Exists is not literal True")
    if key == "name":
        if not isinstance(value, str):
            raise ValueError("Name label is not a literal string")
        spec = labels.step_spec(labels.parse_step(value))
        if not isinstance(spec, labels.ObjectSpec):
            raise ValueError("Name requires a WPFObject step")
        if spec.name is not None:
            return [("WPFControlName", _wildcard(spec.name))]
        pairs: list[tuple[str, Any]] = [("ClrClassName", spec.cls)]
        if spec.text is not None:
            pairs.append(("WPFControlText", _wildcard(spec.text)))
        if spec.index is not None:
            pairs.append(("WPFControlOrdinalNo", spec.index))
        return pairs
    canonical = LEGACY_NAMES.get(key, name)
    if key.endswith(".olevalue"):
        canonical = name[:-9]
    for suffix, spelling in (
        (".clrclassname", ".ClrClassName"),
        (".clrfullclassname", ".ClrFullClassName"),
    ):
        if canonical.casefold().endswith(suffix):
            canonical = canonical[: -len(suffix)] + spelling
    if key == "wndcaption" and isinstance(value, str):
        value = labels.strip_mnemonic(value)
    if (
        key in {"visible", "enabled", "visibleonscreen"}
        and isinstance(value, str)
        and value.casefold() in {"true", "false"}
    ):
        value = value.casefold() == "true"
    if key == "controlid" and isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if (
        key == "wpfcontrolordinalno"
        and isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
    ):
        value = int(value)
    value = _wildcard(value)
    try:
        resolved = resolve_name(canonical)
    except (ValueError, InvalidLocatorError):
        resolved = ""
    if (
        isinstance(value, str)
        and resolved.startswith("clr:")
        and (
            all_text
            or not value
            or value.casefold() in {"true", "false"}
            or re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value)
        )
    ):
        value = AsText(value)
    return [(canonical, value)]


def _wildcard(value: Any) -> Any:
    if isinstance(value, str) and ("*" in value or "?" in value):
        return re.compile(
            "^"
            + "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in value)
            + r"\Z",
            re.DOTALL,
        )
    return value
