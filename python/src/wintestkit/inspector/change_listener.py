"""Hear of changes in all processes of an application at once, without asking for them."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Sequence

from wintestkit.errors import InspectorError
from wintestkit.inspector.client import InspectorClient
from wintestkit.inspector.event_waiter import EventWaiter

log = logging.getLogger("wintestkit.inspector.change_listener")

_KINDS = {"treeChanged", "windowOpened", "windowClosed"}
#: Seconds until a listener looks whether it is still wanted.
_CHECK = 1.0


class ChangeListener:
    """Tells whether any of the attached inspectors has reported a change.

    Each has a thread that takes its events off the queue as they come, so a burst of them is one
    change. The subscriptions are its own: a shared one would take events from a wait that needs
    them.
    """

    def __init__(self) -> None:
        self._changed = threading.Event()
        self._clients: tuple[InspectorClient, ...] = ()

    def listen_to(self, clients: Sequence[InspectorClient]) -> None:
        """Listen to these inspectors and to no others."""
        known, self._clients = self._clients, tuple(clients)
        for client in clients:
            if client not in known:
                threading.Thread(
                    target=self._listen, args=(client,), name="wtk-changes", daemon=True
                ).start()

    def wait(self, seconds: float) -> bool:
        """Wait for a change since the last one that was waited for; whether there was any."""
        if not self._changed.wait(seconds):
            return False
        self._changed.clear()
        return True

    def close(self) -> None:
        """Stop listening; the threads end within about a second."""
        self._clients = ()

    def _listen(self, client: InspectorClient) -> None:
        with EventWaiter(client, _KINDS) as waiter:
            while client in self._clients:
                try:
                    if waiter.wait(_CHECK, fallback=_CHECK) != "timeout":
                        self._changed.set()
                except InspectorError:
                    log.debug("No change events", exc_info=True)
                    time.sleep(_CHECK)
