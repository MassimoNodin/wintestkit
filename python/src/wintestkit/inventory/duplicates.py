"""Conservative, source-only comparison of effective selector bindings."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Mapping
from typing import Any, cast

from wintestkit.inventory.model import Binding, Inventory


def normalize(value: Any) -> Any:
    """Discard display-only spelling while preserving every semantic locator option."""
    if isinstance(value, Mapping):
        mapping = cast(Mapping[str, Any], value)
        return {k: normalize(v) for k, v in sorted(mapping.items()) if k != "written"}
    if isinstance(value, (list, tuple)):
        return [normalize(v) for v in cast(list[Any], value)]
    return value


def selector_key(binding: Binding) -> dict[str, Any]:
    return {
        "window": normalize(binding.window.locator) if binding.window else None,
        "roots": [normalize(scope.locator) for scope in binding.scopes],
        "kind": binding.kind,
        "locator": normalize(binding.locator),
    }


def duplicates(inventory: Inventory) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Group distinct declarations only when their effective selectors and scopes agree."""
    groups: dict[str, list[Binding]] = defaultdict(list)
    exclusions: list[dict[str, Any]] = []
    for binding in (*inventory.bindings, *inventory.component_bindings):
        if binding.kind == "window":
            continue
        if binding.dynamic or inventory.definitions[binding.definition_id].dynamic:
            exclusions.append(
                {
                    "target": binding.target,
                    "reason": "dynamic selector or scope; possible overlap is unknown",
                    "evidence": "unresolved",
                }
            )
            continue
        key = json.dumps(
            selector_key(binding),
            sort_keys=True,
            separators=(",", ":"),
        )
        groups[key].append(binding)
    results: list[dict[str, Any]] = []
    for key, bindings in sorted(groups.items()):
        declarations: dict[str, list[Binding]] = defaultdict(list)
        for binding in bindings:
            declarations[binding.definition_id].append(binding)
        if len(declarations) < 2:
            continue
        results.append(
            {
                "evidence": json.loads(key),
                "declarations": [
                    {
                        "definition": inventory.definitions[id_].to_dict(),
                        "paths": sorted({b.target for b in paths}),
                    }
                    for id_, paths in sorted(declarations.items())
                ],
            }
        )
    exclusions.sort(key=lambda item: (item["target"], item["reason"]))
    return results, exclusions, inventory.complete and not exclusions
