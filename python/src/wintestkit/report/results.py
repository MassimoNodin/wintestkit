"""Accumulate reports from the exact events emitted by the pytest controller."""

from __future__ import annotations

import copy
import json
import math
import os
import platform
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, cast

from wintestkit import __version__


def results_file(path: Path) -> Path:
    """``path``, or the ``results.json`` in it when it is a report's folder."""
    return path / "results.json" if path.is_dir() else path


def results_problem(path: Path, error: Exception) -> str:
    """Which results file couldn't be used, why, and what to do about it."""
    if isinstance(error, FileNotFoundError):
        return f"{path} doesn't exist. Run wtk run first, or pass the report's folder."
    if isinstance(error, OSError):
        return f"Couldn't open {path}: {error.strerror or error}."
    return (
        f"{path} isn't a results file of WinTestKit, or it is damaged. "
        "Run the tests again to write a new one."
    )


def load_results(path: Path, *, for_comparison: bool = False) -> dict[str, Any]:
    """Read version 1 persisted results, validating fields used by consumers."""
    data: Any = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("expected version 1 results object")
    data = cast("dict[str, Any]", data)
    if data.get("version") != 1:
        raise ValueError("expected version 1 results object")
    if not for_comparison:
        return data
    tests: Any = data.get("tests")
    if not isinstance(tests, list) or not _duration(data.get("duration")):
        raise ValueError("invalid results tests or duration")
    seen: set[str] = set()
    for item in cast("list[Any]", tests):
        if not isinstance(item, dict):
            raise ValueError("invalid test result")
        test = cast("dict[str, Any]", item)
        node_id: Any = test.get("id")
        if (
            not isinstance(node_id, str)
            or node_id in seen
            or test.get("outcome") not in ("passed", "failed", "error", "skipped")
            or not _duration(test.get("duration"))
        ):
            raise ValueError("invalid or duplicate test result")
        seen.add(node_id)
        error: Any = test.get("error")
        if error is not None:
            if not isinstance(error, dict):
                raise ValueError("invalid error information")
            error = cast("dict[str, Any]", error)
            if not isinstance(error.get("type"), str) or not isinstance(error.get("message"), str):
                raise ValueError("invalid error information")
        if "message" in test and not isinstance(test["message"], str):
            raise ValueError("invalid test message")
    return data


def _duration(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def environment() -> dict[str, Any]:
    screen = {"width": 0, "height": 0, "scale": 1.0}
    if os.name == "nt":
        import ctypes

        user32 = ctypes.windll.user32
        screen = {
            "width": user32.GetSystemMetrics(0),
            "height": user32.GetSystemMetrics(1),
            "scale": user32.GetDpiForSystem() / 96,
        }
    return {
        "python": platform.python_version(),
        "wintestkit": __version__,
        "windows": platform.version(),
        "machine": platform.node(),
        "screen": screen,
    }


_DISCARDED = ".discarded-"


def prepare_directory(directory: Path) -> None:
    """Remove only owned outputs; never follow a linked artifact directory.

    The artifacts of a large suite are tens of thousands of files, so they are moved aside and
    deleted while the tests run. The process does not end before that is done.
    """
    directory.mkdir(parents=True, exist_ok=True)
    discarded = [path for path in directory.glob(f"{_DISCARDED}*") if path.is_dir()]
    for name in ("index.html", "results.json", "tests.json", "artifacts"):
        target = directory / name
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            if target.is_junction():
                target.rmdir()
            else:
                aside = directory / f"{_DISCARDED}{uuid.uuid4().hex[:8]}"
                try:
                    target.rename(aside)
                except OSError:  # a file in it is open
                    shutil.rmtree(target)
                else:
                    discarded.append(aside)
    if discarded:
        threading.Thread(target=_delete, args=(discarded,), name="wintestkit-cleanup").start()


def _delete(directories: list[Path]) -> None:
    for directory in directories:
        shutil.rmtree(directory, ignore_errors=True)


def _nothing_yet() -> dict[str, Any]:
    """What is known about an attempt before it runs."""
    return {
        "outcome": "skipped",
        "duration": 0.0,
        "steps": [],
        "screenshots": [],
        "stdout": "",
        "stderr": "",
        "log": [],
        "capturedLog": "",
    }


_IDENTITY = frozenset({"id", "file", "absoluteFile", "line", "markers", "name", "attempts"})


class RunRecorder:
    """One event-driven source of truth for persisted results."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory.resolve()
        self.tests: dict[str, dict[str, Any]] = {}
        self.completed: list[str] = []
        self.started = 0.0
        self.finished = 0.0
        self.summary: dict[str, Any] = {}
        #: Test files that couldn't be loaded, the tests that were due, and how the run ended.
        self.collect_errors: list[dict[str, Any]] = []
        self.collected: int | None = None
        self.running: str | None = None
        self.exit_code: int | None = None
        self.root: str | None = None
        self.command: str | None = None

    def _relative(self, path: str) -> str:
        return Path(os.path.relpath(Path(path).resolve(), self.directory)).as_posix()

    def record(self, event: dict[str, Any]) -> None:
        kind = event["event"]
        if kind == "session_start":
            self.started = event["time"]
            self.root = event.get("root")
            self.command = event.get("command")
        elif kind == "collected":
            # `pytest -n` sends an event for each attempt of a test and one for the errors, so each
            # of them only adds to what is known.
            self.collected = max(self.collected or 0, len(event["tests"]))
            self.collect_errors += [
                {
                    **error,
                    "file": self._relative(error["file"]),
                    "absoluteFile": str(Path(error["file"]).resolve()),
                }
                for error in event.get("errors", [])
            ]
            for item in event["tests"]:
                if item["id"] in self.tests:
                    continue
                self.tests[item["id"]] = {
                    "id": item["id"],
                    "file": self._relative(item["file"]),
                    "absoluteFile": str(Path(item["file"]).resolve()),
                    "line": item["line"],
                    "markers": copy.deepcopy(item.get("markers", [])),
                    "name": item["name"],
                    **_nothing_yet(),
                }
        elif kind == "test_start":
            self.running = event["id"]
        elif kind in ("step", "log", "test_output", "test_end", "test_rerun"):
            test = self.tests.get(event["id"])
            if test is None:
                return
            if kind == "step":
                step = copy.deepcopy(event["step"])
                if "screenshot" in step:
                    path = Path(step["screenshot"])
                    step["screenshot"] = (
                        self._relative(str(path)) if path.is_absolute() else path.as_posix()
                    )
                test["steps"].append(step)
            elif kind == "log":
                test["log"].append(copy.deepcopy(event["entry"]))
            elif kind == "test_output":
                key = "capturedLog" if event["stream"] == "log" else event["stream"]
                test[key] += event["text"]
            else:
                if kind == "test_end":
                    self.running = None
                    self.completed.append(event["id"])
                for key in ("outcome", "duration", "message", "error", "location"):
                    if key in event:
                        test[key] = copy.deepcopy(event[key])
                if "location" in test:
                    location = test["location"]
                    for frame in [location, *location.get("frames", [])]:
                        frame["absoluteFile"] = str(Path(frame["file"]).resolve())
                        frame["file"] = self._relative(frame["file"])
                test["screenshots"] = [self._relative(path) for path in event["screenshots"]]
                if "replay" in event:
                    replay = copy.deepcopy(event["replay"])
                    for frame in replay["frames"]:
                        path = Path(frame["path"])
                        frame["path"] = (
                            self._relative(str(path)) if path.is_absolute() else path.as_posix()
                        )
                    test["replay"] = replay
                if "artifactsDir" in event:
                    tree = Path(event["artifactsDir"]) / "tree.txt"
                    if tree.is_file():
                        test["treeDump"] = self._relative(str(tree))
                    objects = Path(event["artifactsDir"]) / "objects.json"
                    if objects.is_file():
                        test["objectsSnapshot"] = self._relative(str(objects))
                if "windowTitle" in event:
                    test["windowTitle"] = event["windowTitle"]
                if "treeDiff" in event and Path(event["treeDiff"]).is_file():
                    test["treeDiff"] = self._relative(event["treeDiff"])
                if kind == "test_rerun":
                    # The test stays one entry: this attempt moves aside for the next one.
                    attempt = {key: test.pop(key) for key in list(test) if key not in _IDENTITY}
                    test.setdefault("attempts", []).append(attempt)
                    test.update(_nothing_yet())
        elif kind == "session_end":
            self.finished = event["time"]
            self.summary = copy.deepcopy(event["summary"])
            self.exit_code = event.get("exitCode")

    def results(self) -> dict[str, Any]:
        results: dict[str, Any] = {
            "version": 1,
            "startedAt": self.started,
            "finishedAt": self.finished,
            "duration": max(0.0, self.finished - self.started),
            "environment": environment(),
            "summary": self.summary,
            "root": self.root,
            "command": self.command,
            "tests": [self.tests[test_id] for test_id in self.completed],
        }
        if self.exit_code is not None:
            results["exitCode"] = self.exit_code
        if self.collected is not None:
            results["collected"] = self.collected
        if self.collect_errors:
            results["collectErrors"] = self.collect_errors
        if self.running is not None:
            results["stoppedIn"] = self.running
        return results
