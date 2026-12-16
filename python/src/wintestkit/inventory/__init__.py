"""The static inventory: what the project's page objects offer, read from source alone.

``build_inventory(root)`` answers "what can I already call, where is it defined and how is it
scoped from this page?" without importing the project or touching an application. It lists, for
every page, each accessible path to an element, window or intent (including through mounted
components, inheritance and mount overrides), the definitions behind them, the project's flows
and the uses of members inside methods and flows. See :mod:`wintestkit.inventory.model` for the
data model and :mod:`wintestkit.inventory.build` for how it is derived.

Use :class:`InventoryCache` for a long-lived process: it rebuilds only when a source or config
file changed.
"""

from __future__ import annotations

from wintestkit.inventory.build import DEFAULT_PATH_BUDGET, build_inventory, source_revision
from wintestkit.inventory.cache import InventoryCache
from wintestkit.inventory.model import (
    Binding,
    Definition,
    FlowInfo,
    Intent,
    IntentBinding,
    Inventory,
    Mount,
    PageInfo,
    Parameter,
    Reference,
    ScopeStep,
    SourceRef,
)

__all__ = [
    "DEFAULT_PATH_BUDGET",
    "Binding",
    "Definition",
    "FlowInfo",
    "Intent",
    "IntentBinding",
    "Inventory",
    "InventoryCache",
    "Mount",
    "PageInfo",
    "Parameter",
    "Reference",
    "ScopeStep",
    "SourceRef",
    "build_inventory",
    "source_revision",
]
