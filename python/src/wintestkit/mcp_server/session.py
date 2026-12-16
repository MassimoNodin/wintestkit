"""The session-local table of control references.

An inspection returns controls with a portable ``ref`` (see :mod:`wintestkit.live.refs`) and, from
this server, a short ``sessionRef`` such as ``ctl-3f9a-12``. A session reference stands for one
control as it was found at one moment of the session. It is valid only while nothing that could
move the control happened since:

* **navigation**: a flow ran (:meth:`Session.bump` with ``"navigation"``);
* **source change**: a project source or configuration file changed since the control was found;
* **restart**: the application's processes are not the ones the control was found in.

Each of these raises the session's *generation*; a reference issued in an older generation is
answered ``stale`` with the reason and what to do, and is never silently re-pointed at a control
of the new state. Independently, every use is revalidated against the live application by
:func:`wintestkit.live.targets.resolve_ref` (process id and start time, window handle, runtime id
or object path, identity fingerprint), which reports ``stale``, ``recycled``, ``wrong-window``,
``expired`` or ``ambiguous`` itself.

The table is bounded (:data:`MAX_REFS`, least recently used evicted first) and each reference
expires (:data:`MAX_AGE_SECONDS` at most, never past the portable reference's own expiry). It
holds only text and numbers: no live element, no inspector handle, no value of any control.
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, replace

from wintestkit.live.refs import TargetRef
from wintestkit.mcp_server.failures import ToolFailure

#: The most references one session keeps; the least recently used is dropped first.
MAX_REFS = 512
#: The longest a reference lives, however often it is used (seconds).
MAX_AGE_SECONDS = 60 * 60
_REMEMBERED_EVICTIONS = 4 * MAX_REFS
_REMEMBERED_REASONS = 64

REASONS: dict[str, str] = {
    "navigation": "A flow ran after the control was inspected, so the screen may have changed.",
    "source-changed": "A project source or configuration file changed after the control was "
    "inspected.",
    "app-restarted": "The application was restarted or is another instance since the control was "
    "inspected.",
    "refreshed": "The session was reset.",
}

_INSPECT_AGAIN = (
    "Call inspect_window or find_controls again and use the new sessionRef; do not reuse this one."
)


@dataclass(frozen=True)
class RefEntry:
    """One issued reference: what the control was and when it was found."""

    id: str
    ref: TargetRef
    portable: str
    generation: int
    #: The project source revision when the control was found.
    revision: str
    issued: float
    #: When the entry stops being valid (wall clock, seconds since the epoch).
    expires: float

    @property
    def backend(self) -> str:
        return self.ref.backend


class Session:
    """The references one connection handed out, with their generation and expiry.

    Thread-safe: static tools run in parallel with the desktop worker.
    """

    def __init__(
        self,
        *,
        max_refs: int = MAX_REFS,
        max_age: float = MAX_AGE_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.max_refs = max_refs
        self.max_age = max_age
        self._clock = clock
        self._lock = threading.Lock()
        self._nonce = secrets.token_hex(2)
        self._counter = 0
        self._entries: OrderedDict[str, RefEntry] = OrderedDict()
        self._evicted: deque[str] = deque(maxlen=_REMEMBERED_EVICTIONS)
        self._generation = 0
        self._reasons: OrderedDict[int, str] = OrderedDict()
        self._revision: str | None = None
        self._identity: tuple[tuple[int, str | None], ...] | None = None

    # -- state --------------------------------------------------------------------------------

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def revision(self) -> str | None:
        """The project source revision last observed, or ``None`` before the first call."""
        with self._lock:
            return self._revision

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def bump(self, reason: str) -> int:
        """Invalidate every reference issued so far (``reason`` is a key of :data:`REASONS`)."""
        with self._lock:
            return self._bump(reason)

    def _bump(self, reason: str) -> int:
        self._generation += 1
        self._reasons[self._generation] = reason
        while len(self._reasons) > _REMEMBERED_REASONS:
            self._reasons.popitem(last=False)
        return self._generation

    def observe_revision(self, revision: str) -> bool:
        """Note the project's source revision; ``True`` when it changed and the generation rose.

        The first observation only records the baseline.
        """
        with self._lock:
            previous, self._revision = self._revision, revision
            if previous is not None and previous != revision:
                self._bump("source-changed")
                return True
            return False

    def observe_application(self, identity: tuple[tuple[int, str | None], ...]) -> bool:
        """Note the application's processes (process id and start time); ``True`` on a restart.

        Starting from an unknown state records the baseline; a different set of processes after
        a known one raises the generation.
        """
        with self._lock:
            previous, self._identity = self._identity, identity
            if previous is not None and previous != identity:
                self._bump("app-restarted")
                return True
            return False

    # -- references ---------------------------------------------------------------------------

    def issue(self, ref: TargetRef) -> str:
        """Remember ``ref`` and return its session id."""
        now = self._clock()
        with self._lock:
            self._counter += 1
            entry_id = f"ctl-{self._nonce}-{self._counter}"
            encoded = ref.encode()
            body = encoded.removeprefix("wtkref1.")
            payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            payload["sessionNonce"] = entry_id
            raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            portable = "wtkref1." + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
            self._entries[entry_id] = RefEntry(
                entry_id,
                ref,
                portable,
                self._generation,
                self._revision or "",
                now,
                min(float(ref.expires), now + self.max_age),
            )
            while len(self._entries) > self.max_refs:
                dropped, _ = self._entries.popitem(last=False)
                self._evicted.append(dropped)
            return entry_id

    def mark_navigated(self) -> None:
        """Invalidate references after an operation that may navigate."""
        self.bump("navigation")

    def lookup_ref(self, text: str) -> RefEntry:
        """Find an issued portable reference and apply the same generation rules."""
        with self._lock:
            entry_id = next(
                (key for key, value in reversed(self._entries.items()) if value.portable == text),
                None,
            )
        if entry_id is None:
            raise ToolFailure(
                "stale", "This reference is no longer available.", recovery=_INSPECT_AGAIN
            )
        return self.lookup(entry_id)

    def lookup(self, entry_id: str) -> RefEntry:
        """The entry of ``entry_id`` if it is still usable, else a :class:`ToolFailure`.

        Every unusable entry is answered ``stale``, with a message saying why: never issued by
        this session, evicted to make room, past its age limit, or issued before a generation
        change (``extra.staleReason``). A successful lookup marks the entry as recently used.
        """
        with self._lock:
            entry = self._entries.get(entry_id)
            if entry is None:
                if entry_id in self._evicted:
                    raise ToolFailure(
                        "stale",
                        "This sessionRef was dropped to make room for newer ones.",
                        recovery=_INSPECT_AGAIN,
                    )
                raise ToolFailure(
                    "stale",
                    "This sessionRef was not issued by this server session. References do not "
                    "survive a reconnect or restart of the server.",
                    recovery=_INSPECT_AGAIN,
                )
            if self._clock() >= entry.expires:
                del self._entries[entry_id]
                self._evicted.append(entry_id)
                raise ToolFailure(
                    "stale", "This sessionRef is too old to trust.", recovery=_INSPECT_AGAIN
                )
            if entry.generation != self._generation:
                reason = self._stale_reason(entry.generation)
                raise ToolFailure(
                    "stale",
                    f"This sessionRef is stale. {REASONS.get(reason, REASONS['refreshed'])}",
                    recovery=_INSPECT_AGAIN,
                    extra={"staleReason": reason, "generation": self._generation},
                )
            self._entries.move_to_end(entry_id)
            return entry

    def _stale_reason(self, issued_generation: int) -> str:
        """The reason of the first generation change after ``issued_generation``."""
        for generation in sorted(self._reasons):
            if generation > issued_generation:
                return self._reasons[generation]
        return "refreshed"

    def renew(self, entry_id: str, fresh: TargetRef) -> None:
        """Replace the stored reference with a freshly validated one (same session id)."""
        with self._lock:
            entry = self._entries.get(entry_id)
            if entry is not None:
                limit = entry.issued + self.max_age
                self._entries[entry_id] = replace(
                    entry, ref=fresh, expires=min(float(fresh.expires), limit)
                )
