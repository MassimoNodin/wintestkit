"""A long-lived view of the inventory that rebuilds only when the project changed."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from pathlib import Path

from wintestkit.inventory.build import DEFAULT_PATH_BUDGET, build_inventory, source_revision
from wintestkit.inventory.model import Inventory

__all__ = ["InventoryCache"]


class InventoryCache:
    """Keeps the last :class:`~wintestkit.inventory.model.Inventory` of one project.

    :meth:`get` returns the cached inventory while no scanned Python file (path, modification
    time, size), no project config file and no unsaved override changed, and builds a new one
    otherwise. One call builds at most once, so a command that asks several questions of the
    inventory should call ``get()`` once and keep the result. It is safe to share between
    threads.
    """

    def __init__(self, root: Path, *, path_budget: int = DEFAULT_PATH_BUDGET) -> None:
        self.root = root.resolve()
        self.path_budget = path_budget
        self._lock = threading.Lock()
        self._inventory: Inventory | None = None
        #: How many times the inventory was built (for tests and diagnostics).
        self.builds = 0

    def get(self, overrides: Mapping[Path, str] | None = None) -> Inventory:
        """The inventory for the project as it is now."""
        with self._lock:
            revision = source_revision(self.root, overrides)
            if self._inventory is None or self._inventory.revision != revision:
                self._inventory = build_inventory(
                    self.root, overrides=overrides, path_budget=self.path_budget
                )
                self.builds += 1
            return self._inventory

    def invalidate(self) -> None:
        """Forget the cached inventory; the next :meth:`get` builds a new one."""
        with self._lock:
            self._inventory = None
