"""Failure artifacts: screenshots, a UI tree dump and a WPF object snapshot of a failed test."""

from __future__ import annotations

import difflib
import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from wintestkit import runtime
from wintestkit.errors import LocatorError, WtkError
from wintestkit.hidden_text import scrub

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.uia.element import ElementInfo, UIAElement

log = logging.getLogger("wintestkit.artifacts")

_MAX_ID_LENGTH = 120
TREE_MAX_DEPTH = 12
TREE_MAX_NODES = 3000
TREE_TEXT_MAX_BYTES = 512 * 1024
#: The newest baselines are always kept; older ones go once no passing run renewed them for a while.
BASELINE_MIN_KEPT = 500
BASELINE_DAYS = 30


def _stable_tree(text: str) -> str:
    """Drop volatile screen coordinates from UI tree text before it is persisted or compared."""
    return re.sub(r" \(-?\d+,-?\d+ \d+x\d+\)", "", text)


@dataclass
class ArtifactSet:
    """Files captured for one test."""

    directory: Path
    screenshots: list[Path] = field(default_factory=lambda: [])
    tree_dump: Path | None = None
    tree_diff: Path | None = None
    objects_snapshot: Path | None = None
    #: The title of the window in ``window.webp``.
    window_title: str | None = None
    #: Why there is no picture of the window, when that is worth telling.
    note: str | None = None

    @property
    def saved(self) -> bool:
        """Whether any file was captured."""
        return bool(self.screenshots or self.tree_dump or self.objects_snapshot)

    def add_screenshot(self, path: Path) -> None:
        if path not in self.screenshots:
            self.screenshots.append(path)


def safe_id(nodeid: str) -> str:
    """A file-system safe, collision-resistant name for a test id."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", nodeid)[:_MAX_ID_LENGTH]
    return f"{cleaned}-{hashlib.sha1(nodeid.encode('utf-8')).hexdigest()[:8]}"


def artifacts_dir(report_dir: Path, nodeid: str) -> Path:
    return report_dir / "artifacts" / safe_id(nodeid)


def relative_to_report(path: Path, report_dir: Path) -> str:
    """``path`` relative to the report directory with forward slashes."""
    try:
        return path.relative_to(report_dir).as_posix()
    except ValueError:
        return path.as_posix()


def window_in_use() -> int | None:
    """The top-level window the test last looked in; ``None`` when there is none or it closed.

    A dialog is drawn on the window that owns it, so for a dialog this is its owner.
    """
    window = runtime.window_in_use()
    if window is None:
        return None
    from wintestkit.uia import win32

    try:
        handle = window.native_window_handle
        handle = win32.root_window(handle) if handle else 0
        if not handle or not win32.IsWindow(handle) or not win32.IsWindowVisible(handle):
            return None
        seen = {handle}
        while (
            (owner := win32.window_owner(handle))
            and owner not in seen
            and win32.IsWindowVisible(owner)  # WPF gives some windows a hidden owner
            and win32.window_pid(owner) == win32.window_pid(handle)
        ):
            seen.add(owner)
            handle = owner
    except (OSError, WtkError):
        return None
    return handle


def evidence_window(app: App) -> UIAElement:
    """The window that shows what a test did: the one it last looked in, else the main window."""
    from wintestkit.uia import element

    handle = window_in_use()
    if handle is not None:
        try:
            return element.from_handle(handle)
        except WtkError:
            log.debug("the window in use closed", exc_info=True)
    return app.main_window()


def capture_step_screenshot(app: App | None, directory: Path, seq: int) -> Path | None:
    """Screenshot of the window the step was in, with its open popups, after step ``seq``.

    Never raises.
    """
    if app is None:
        return None
    try:
        from wintestkit.uia import screenshot

        image = screenshot.capture_app_window(evidence_window(app).native_window_handle)
        if image is None:
            return None
        return screenshot.save(image, directory / "steps" / f"{seq}.webp")
    except Exception:
        log.warning("could not capture the step screenshot", exc_info=True)
        return None


def _candidates(error: BaseException | None) -> list[ElementInfo]:
    """The elements that a failed lookup lists as candidates or matches."""
    diagnostic = error.diagnostic if isinstance(error, LocatorError) else None
    while diagnostic is not None and not diagnostic.candidates:
        diagnostic = diagnostic.within
    return [candidate.info for candidate in diagnostic.candidates] if diagnostic else []


def _has_closed(app: App) -> bool:
    try:
        return not app.is_running()
    except Exception:
        log.debug("could not tell whether the app is running", exc_info=True)
        return False


def capture_failure(
    app: App | None,
    directory: Path,
    *,
    screenshots_desktop: bool = False,
    error: BaseException | None = None,
) -> ArtifactSet:
    """Capture ``window.webp``, ``tree.txt`` and ``objects.json``, and optionally ``desktop.webp``.

    The picture and the tree are of the window the test last looked in (see
    :func:`evidence_window`).

    ``objects.json`` is the WPF object tree with the Spy's Basic-view rows, taken through the
    inspector sessions the test already has (none: no snapshot). The candidates of ``error``, a
    failed lookup, are marked in it.

    Every artifact is captured independently and best effort: one failing does not stop the
    others, and nothing here ever raises.
    """
    artifacts = ArtifactSet(directory)
    window: Any = None
    if app is not None and _has_closed(app):
        artifacts.note = "The app had closed, so there is no picture of the failure."
        app = None
    if app is not None:
        try:
            window = evidence_window(app)
            from wintestkit.uia import screenshot

            image = screenshot.capture_app_window(window.native_window_handle)
            if image is not None:
                artifacts.add_screenshot(screenshot.save(image, directory / "window.webp"))
                artifacts.window_title = scrub(str(window.name or "")) or None
        except Exception:
            log.warning("could not capture the window screenshot", exc_info=True)
    if screenshots_desktop:
        try:
            from wintestkit.uia import screenshot

            artifacts.add_screenshot(
                screenshot.save(screenshot.capture_screen(), directory / "desktop.webp")
            )
        except Exception:
            log.warning("could not capture the desktop screenshot", exc_info=True)
    if window is not None:
        try:
            from wintestkit.engine import treedump

            text = _stable_tree(
                treedump.dump(
                    window,
                    max_depth=TREE_MAX_DEPTH,
                    max_nodes=TREE_MAX_NODES,
                    max_bytes=TREE_TEXT_MAX_BYTES,
                )
            )
            tree_path = directory / "tree.txt"
            tree_path.parent.mkdir(parents=True, exist_ok=True)
            tree_path.write_text(scrub(text), encoding="utf-8")
            artifacts.tree_dump = tree_path
        except Exception:
            log.warning("could not dump the UI tree", exc_info=True)
    if app is not None:
        try:
            from wintestkit.engine import snapshot

            artifacts.objects_snapshot = snapshot.write_snapshot(
                app, directory / "objects.json", candidates=_candidates(error)
            )
        except Exception:
            log.warning("could not take the WPF object snapshot", exc_info=True)
    return artifacts


def capture_tree_text(app: App | None) -> str | None:
    """Return a bounded UI tree for an app, or ``None`` when it is unavailable."""
    if app is None:
        return None
    try:
        from wintestkit.engine import treedump

        text = treedump.dump(
            evidence_window(app),
            max_depth=TREE_MAX_DEPTH,
            max_nodes=TREE_MAX_NODES,
            max_bytes=TREE_TEXT_MAX_BYTES,
        )
        return scrub(_stable_tree(text))
    except Exception:
        log.warning("could not capture the UI tree baseline", exc_info=True)
        return None


def write_tree_diff(baseline: Path, current: Path, target: Path) -> bool:
    """Write a bounded unified diff between a previous passing tree and this failure."""
    try:
        with baseline.open("rb") as stream:
            before_bytes = stream.read(TREE_TEXT_MAX_BYTES + 1)
        with current.open("rb") as stream:
            after_bytes = stream.read(TREE_TEXT_MAX_BYTES + 1)
        if len(before_bytes) > TREE_TEXT_MAX_BYTES or len(after_bytes) > TREE_TEXT_MAX_BYTES:
            return False
        before, after = before_bytes.decode("utf-8"), after_bytes.decode("utf-8")
        diff = list(
            difflib.unified_diff(
                before.splitlines(),
                after.splitlines(),
                fromfile="last passing UI tree",
                tofile="failing UI tree",
                lineterm="",
            )
        )
        if not diff:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        encoded = ("\n".join(diff[:2000]) + "\n").encode("utf-8")[:TREE_TEXT_MAX_BYTES]
        target.write_bytes(encoded.decode("utf-8", "ignore").encode("utf-8"))
        return True
    except (OSError, UnicodeError):
        return False


def baseline_path(report_dir: Path, target: str, nodeid: str) -> Path:
    """Stable per-target and per-test baseline location; one file is retained per pair."""
    key = hashlib.sha256(f"{target}\0{nodeid}".encode()).hexdigest()
    return report_dir / "ui-tree-baselines" / f"{key}.txt"


def store_tree_text(text: str | None, path: Path) -> None:
    """Best-effort bounded baseline store; artifacts never turn a passing test into a failure."""
    try:
        if text is None:
            return
        encoded = text.encode("utf-8")[:TREE_TEXT_MAX_BYTES].decode("utf-8", "ignore").encode()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_bytes(encoded)
        os.replace(temporary, path)
    except Exception:
        log.warning("could not store the UI tree baseline", exc_info=True)


def prune_baselines(report_dir: Path) -> None:
    """Remove the baselines of tests that are gone: old ones, beyond the newest few hundred.

    Done once per run. A suite may have any number of tests that pass now and then, and a run of
    one test leaves the baselines of the others alone.
    """
    oldest = time.time() - BASELINE_DAYS * 24 * 60 * 60
    try:
        with os.scandir(report_dir / "ui-tree-baselines") as entries:
            files = [
                (entry.stat().st_mtime, entry.path)
                for entry in entries
                if entry.name.endswith(".txt")
            ]
        for stored, path in sorted(files, reverse=True)[BASELINE_MIN_KEPT:]:
            if stored < oldest:
                os.unlink(path)
    except OSError:
        log.debug("could not prune the UI tree baselines", exc_info=True)
