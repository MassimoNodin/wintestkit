"""Translate public locator names into engine properties."""

from __future__ import annotations

from typing import Any

from wintestkit.engine.properties import BUILTIN_KWARGS, SUPPORTED, WhereValue, normalize_where
from wintestkit.errors import InvalidLocatorError
from wintestkit.inspector.paths import MANAGED_PREFIXES, parse_managed_key

Names = str | list[str] | tuple[str, ...]
Values = WhereValue | list[WhereValue] | tuple[WhereValue, ...]
Alternative = tuple[Names, Values]


_SPY = {
    "ClrClassName": "type:Name",
    "ClrFullClassName": "type:FullName",
    "ClrInstanceOf": "type:Is",
    "WPFControlName": "clr:Name",
    "WPFControlText": "wpf:Text",
    "WPFControlOrdinalNo": "wpf:Ordinal",
}
_KNOWN = (set(SUPPORTED) - {"Value"}) | set(_SPY)


def written_name(key: str) -> str:
    """Return the public spelling of an internal locator property."""
    special = {value: name for name, value in _SPY.items()}
    special.update(
        {
            **{field: name for name, field in BUILTIN_KWARGS.items()},
            "wpf:OrdinalNo": "WPFControlOrdinalNo",
            "wpf:AutomationId": "AutomationId",
            "Value": "ValueValue",
        }
    )
    if key in special:
        return special[key]
    for prefix, suffix in (
        ("type:Name@", ".ClrClassName"),
        ("type:FullName@", ".ClrFullClassName"),
    ):
        if key.startswith(prefix) and key[len(prefix) :]:
            return key[len(prefix) :] + suffix
    if key.startswith("clr:"):
        return key[4:]
    if ":" in key:
        raise ValueError(f"no bare equivalent for {key!r}")
    return key


def bare_name(name: str) -> str | None:
    """The written spelling of a prefixed internal key, or ``None`` when it has none yet."""
    try:
        return written_name(name)
    except ValueError:
        return None


def prefix_hint(name: str) -> str:
    """Tell how to write a prefixed internal key without its prefix."""
    bare = bare_name(name)
    if bare:
        return f"Use {bare!r} instead of {name!r}."
    return f"There is no bare name yet for {name!r}."


def is_reserved_name(name: str) -> bool:
    """Whether a written name already means a UIA or Spy property."""
    from wintestkit.uia.constants import PROPERTY_IDS

    return name in SUPPORTED or name in PROPERTY_IDS or name in _SPY


def alias_target(name: str) -> str:
    """Resolve the written target of a configured alias into the key locators resolve."""
    if name in SUPPORTED:  # the UIA properties, including their ``Value`` alias
        return name
    return resolve_name(name)


def _one_edit(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diffs = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
        return len(diffs) == 1 or (
            len(diffs) == 2
            and diffs[1] == diffs[0] + 1
            and a[diffs[0]] == b[diffs[1]]
            and a[diffs[1]] == b[diffs[0]]
        )
    if len(a) > len(b):
        a, b = b, a
    return any(a == b[:i] + b[i + 1 :] for i in range(len(b)))


def resolve_name(name: str) -> str:
    """Resolve a written name without loading configuration."""
    if not isinstance(name, str) or not name:  # pyright: ignore[reportUnnecessaryIsInstance]
        raise InvalidLocatorError("Use a non-empty property name.")
    if name.startswith(MANAGED_PREFIXES):
        raise InvalidLocatorError(
            f"Write property names without a prefix.\nDetails: {prefix_hint(name)}"
        )
    if name in BUILTIN_KWARGS:
        return BUILTIN_KWARGS[name]
    if name in SUPPORTED and name != "Value":
        return name
    if name in _SPY:
        return _SPY[name]
    for suffix, target in ((".ClrClassName", "Name"), (".ClrFullClassName", "FullName")):
        if name.endswith(suffix):
            key = f"type:{target}@{name[: -len(suffix)]}"
            parse_managed_key(key)
            return key
    if "." not in name and "[" not in name:
        for known in sorted(_KNOWN):
            if name.casefold() == known.casefold() or (
                len(name) >= 6 and _one_edit(name.casefold(), known.casefold())
            ):
                raise InvalidLocatorError(
                    f"Check the property name.\nDetails: {name!r}: did you mean {known!r}?"
                )
    key = "clr:" + name
    parse_managed_key(key)
    return key


def positional_properties(names: Names | None, values: Values | None) -> dict[str, Any]:
    """Validate a positional pair and return Locator keyword arguments."""
    if names is None and values is None:
        return {}
    if isinstance(names, str):
        if values is None or isinstance(values, list | tuple):
            raise InvalidLocatorError("Pass one value for one property name.")
        pairs = [(names, values)]
    elif isinstance(names, list | tuple) and isinstance(values, list | tuple):
        if not names or len(names) != len(values):
            raise InvalidLocatorError("Pass equally sized, non-empty lists of names and values.")
        pairs = list(zip(names, values, strict=True))
    else:
        raise InvalidLocatorError("Pass a name and value, or matching lists of names and values.")
    fields: dict[str, Any] = {}
    where: dict[str, WhereValue] = {}
    seen: set[str] = set()
    written: list[tuple[str, str]] = []
    for name, value in pairs:
        key = resolve_name(name)
        written.append((key, name))
        identity = SUPPORTED[key].uia_name if key in SUPPORTED else key
        if identity in seen:
            raise InvalidLocatorError(
                f"Set each property only once.\nDetails: {name!r} is repeated."
            )
        seen.add(identity)
        if key in BUILTIN_KWARGS.values():
            # Validate dedicated fields with the same rules as UIA where entries.
            original = next(k for k, v in BUILTIN_KWARGS.items() if v == key)
            normalized = normalize_where({original: value}, {})
            fields[key] = normalized[0][1]
        else:
            where[key] = value
    if where:
        fields["where"] = dict(normalize_where(where, {}))
    fields["written"] = tuple(written)
    return fields
