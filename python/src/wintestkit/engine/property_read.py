"""Read test-facing UIA and managed properties."""

import re
from typing import Any, cast

from wintestkit import runtime
from wintestkit.backends.element import TargetElement, WpfElement
from wintestkit.engine.managed import operation_deadline
from wintestkit.engine.properties import AsText, text_matches
from wintestkit.engine.wpf_resolve import managed_capable, to_managed
from wintestkit.errors import ActionError, InspectorError, InvalidLocatorError
from wintestkit.inspector.models import Value
from wintestkit.inspector.paths import is_managed_key, parse_managed_key
from wintestkit.uia.element import UIAElement


def read_property(element: TargetElement, name: str, *, target: Any = None) -> Any:
    try:
        return _read_property(element, name, target=target)
    except InspectorError as error:
        if error.code == "memberNotFound" and target is not None:
            from wintestkit.model import describe_target

            error.set_title(f"{describe_target(target)} has no property {name!r}.")
        raise


def _read_property(element: TargetElement, name: str, *, target: Any = None) -> Any:
    bound = target
    config = runtime.get_config()
    target = config.property_aliases.get(name, name)
    from wintestkit.engine.legacy_helpers import HELPER_NAMES, read_helpers
    from wintestkit.engine.locator import is_window_node
    from wintestkit.model import BoundControl

    if isinstance(bound, BoundControl) and is_window_node(bound.locator):
        key = {"ClrClassName": "type:Name", "ClrFullClassName": "type:FullName"}.get(target, target)
        if key == "type:Name":
            return "HwndSource"
        if key == "type:FullName":
            return "System.Windows.Interop.HwndSource"

    if target in HELPER_NAMES and managed_capable(element) and not isinstance(element, WpfElement):
        element = to_managed(cast(UIAElement, element))
    if target in HELPER_NAMES and isinstance(element, WpfElement):
        helpers = read_helpers(element, operation_deadline(config.inspector.request_timeout))
        if target in helpers:
            return helpers[target]
        raise ActionError(
            f"Couldn't read this property. Check that it is "
            f"available.\nDetails: Legacy helper {target!r} is unavailable."
        )
    from wintestkit.engine.names import resolve_name
    from wintestkit.uia.constants import PROPERTY_IDS

    if target not in PROPERTY_IDS and not is_managed_key(target):
        target = resolve_name(target)
    if not is_managed_key(target):
        return element.get_property(target)
    if managed_capable(element):
        # A grid row or cell comes from UI Automation: read it through its WPF object.
        element = to_managed(cast(UIAElement, element))
    if config.backend == "uia":
        raise InvalidLocatorError(
            f"Cannot read {target!r} because backend is set to uia. Set backend: auto to read the "
            "properties of WPF and WinForms objects.",
            code="managedKeyNeedsWpf",
        )
    if not isinstance(element, WpfElement):
        raise InvalidLocatorError(
            "Cannot read this property from this window. Use a WPF or WinForms window.\n"
            f"Details: Managed key {target!r} requires the WPF backend; "
            f"backend: {config.backend}, window framework: {element.framework_id}. "
            "Use backend: auto with a WPF window or a WinForms window.",
            code="managedKeyNeedsWpf",
        )
    path = parse_managed_key(target)
    if target == "type:Is":
        raise InvalidLocatorError(
            "The type filter cannot be read as a property. Use it to find an "
            "element instead.\nDetails: type:Is is a locator predicate."
        )
    values, _ = element.client.read(
        element.ref.object_id,
        element.ref.generation,
        [path.segments],
        deadline=operation_deadline(config.inspector.request_timeout),
    )
    return to_python(values[0].value)


def to_python(value: Value) -> Any:
    if value.status == "redacted":
        runtime.mark_sensitive()
        raise ActionError("This property is hidden. Use a property that can be read.")
    if value.status not in ("ok", "truncated"):
        detail = value.status
        if value.status == "exception" and value.message:
            detail += f": {value.message}"
            if value.error_message:
                detail += f": {value.error_message}"
        raise ActionError(
            f"Couldn't read this property. Check that it is available.\nDetails: {detail}"
        )
    if value.kind == "integer":
        return int(cast(int | str, value.scalar))
    if value.kind == "number":
        return float(cast(int | float | str, value.scalar))
    if value.kind in ("null", "string", "boolean", "enum"):
        return value.scalar
    if value.kind == "type" and value.type_info is not None:
        return value.type_info.full_name
    return value.runtime_type


def property_matches(actual: Any, expected: Any) -> bool:
    if isinstance(expected, AsText):
        return text_matches(expected, actual)
    if isinstance(expected, re.Pattern):
        return (
            isinstance(actual, str) and cast(re.Pattern[str], expected).search(actual) is not None
        )
    return actual == expected
