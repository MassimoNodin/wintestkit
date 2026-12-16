"""Parse data-only candidate locators with the normal public property rules."""

from __future__ import annotations

import re
from typing import Any, cast

from wintestkit.engine.locator import Locator, matcher_from_data
from wintestkit.engine.names import is_reserved_name, positional_properties
from wintestkit.engine.properties import BUILTIN_KWARGS
from wintestkit.errors import InvalidLocatorError
from wintestkit.mcp_server.failures import ToolFailure

_ALIASES = {
    "automationId": "AutomationId",
    "name": "Name",
    "controlType": "ControlType",
    "className": "ClassName",
}
_OPTIONS = {"index", "depth"}
_MESSAGE = (
    "Use known UIA or Spy names (AutomationId, Name, ControlType, ClassName, HelpText, "
    "WPFControlName, WPFControlText), names/values lists, index or depth; "
    "matchers are literals or {regex, flags}."
)


def candidate_locator(data: dict[str, Any]) -> Locator:
    try:
        fields = dict(data)
        names = fields.pop("names", None)
        values = fields.pop("values", None)
        pairs: list[tuple[Any, Any]] = []
        if names is not None or values is not None:
            if isinstance(names, str):
                pairs.append((names, values))
            elif (
                isinstance(names, list)
                and isinstance(values, list)
                and len(cast(list[Any], names)) == len(cast(list[Any], values))
                and names
            ):
                pairs.extend(zip(cast(list[Any], names), cast(list[Any], values), strict=True))
            else:
                raise ValueError
        options = {key: fields.pop(key) for key in _OPTIONS if key in fields}
        if any(type(value) is not int or value < 0 for value in options.values()):
            raise ValueError
        for name, value in fields.items():
            pairs.append((_ALIASES.get(name, name), value))
        if not pairs or len(pairs) > 32:
            raise ValueError
        parsed_names: list[str] = []
        parsed_values: list[Any] = []
        for name, value in pairs:
            if not isinstance(name, str) or not (is_reserved_name(name) or name in BUILTIN_KWARGS):
                raise ValueError
            if isinstance(value, dict):
                mapping = cast(dict[str, Any], value)
                if (
                    set(mapping) - {"regex", "flags"}
                    or not isinstance(mapping.get("regex"), str)
                    or not isinstance(mapping.get("flags", ""), str)
                ):
                    raise ValueError
                if len(mapping["regex"]) > 4096 or len(mapping.get("flags", "")) > 4:
                    raise ValueError
                value = matcher_from_data(mapping)
            elif (isinstance(value, str) and len(value) > 4096) or not isinstance(
                value, (str, bool, int, float)
            ):
                raise ValueError
            parsed_names.append(name)
            parsed_values.append(value)
        return Locator(**positional_properties(parsed_names, parsed_values), **options)
    except (ValueError, TypeError, InvalidLocatorError, re.error) as exc:
        raise ToolFailure("invalid-arguments", _MESSAGE) from exc
