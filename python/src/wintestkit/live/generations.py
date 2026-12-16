"""Navigation tokens: invalidate portable references after a flow drives the application.

A portable reference (``wtkref1.``) carries the navigation token of its process at the moment it
was made. Running a flow (from the command line, the MCP server or the editor) records a fresh
token for every process of the application, so a reference made before the run no longer matches
and resolves as ``stale``, even in another ``wtk`` invocation and even when the flow left an
indistinguishable control at the same place.

Tokens live in one small file per process identity (process id and creation time) under the
user's local application data, so concurrent invocations never rewrite a shared file. A process
that never ran a flow has the empty token. Files of processes older than two days are pruned when a
new token is recorded.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from wintestkit.app import App

log = logging.getLogger(__name__)

#: Files untouched for longer than this are removed when a new token is recorded.
PRUNE_AFTER_SECONDS = 2 * 24 * 60 * 60

#: Tests point this at a temporary directory.
root_override: Path | None = None


class NavigationStateError(OSError):
    """The navigation token of a process could not be read, so a reference cannot be trusted."""


def state_root() -> Path:
    """The directory that holds the navigation token files."""
    if root_override is not None:
        return root_override
    base = os.environ.get("LOCALAPPDATA")
    parent = Path(base) / "WinTestKit" if base else Path(tempfile.gettempdir()) / "WinTestKit"
    return parent / "navigation"


def _token_file(pid: int, start: str) -> Path:
    key = hashlib.sha256(f"{pid}|{start}".encode()).hexdigest()[:24]
    return state_root() / f"{key}.token"


def navigation_token(pid: int, start: str) -> str:
    """The current token of a process; ``""`` when no flow has run against it.

    Raises :class:`NavigationStateError` when the token file exists but cannot be read.
    """
    path = _token_file(pid, start)
    try:
        return path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as exc:
        raise NavigationStateError(f"cannot read the navigation state in {path.parent}") from exc


def record_navigation(pid: int, start: str) -> bool:
    """Give the process a fresh token, invalidating every reference made before.

    Returns ``False`` when the token could not be written; callers must then tell the user that
    earlier references were not invalidated automatically.
    """
    path = _token_file(pid, start)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=".nav-", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(secrets.token_hex(8))
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    except OSError:
        log.warning("could not record navigation for process %s", pid, exc_info=True)
        return False
    _prune(path.parent, keep=path)
    return True


def record_app_navigation(app: App) -> bool:
    """Record navigation for every process of ``app`` after a flow drove it.

    Returns ``False`` when a process id, start time or token could not be read or written, so
    earlier references were not all invalidated. Never raises.
    """
    from wintestkit.live.inspection import app_pids, process_start

    try:
        pids = app_pids(app)
        if not pids:
            return False
        recorded = True
        for pid in sorted(pids):
            start = process_start(pid)
            if start is None or not record_navigation(pid, start):
                recorded = False
        return recorded
    except Exception:
        log.warning("could not record navigation after a flow", exc_info=True)
        return False


def _prune(directory: Path, *, keep: Path) -> None:
    cutoff = time.time() - PRUNE_AFTER_SECONDS
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry == keep:
            continue
        try:
            if entry.stat().st_mtime < cutoff:
                entry.unlink()
        except OSError:
            continue
