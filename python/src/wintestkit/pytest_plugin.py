"""pytest plugin: options, fixtures, application lifecycle, failure artifacts, event stream.

The plugin is loaded for every pytest run once ``wintestkit`` is installed, so it must stay
inert for projects that do not use WinTestKit: nothing heavy is imported at module level, and the
hook implementations live on a controller object that is only registered when the project has a
``[tool.wintestkit]`` table, a ``WTK_*`` environment variable is set, or a ``--wtk-*`` option was
passed.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import os
import re
import subprocess
import sys
import sysconfig
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from _pytest._code.code import ReprFileLocation, TerminalRepr

from wintestkit import __version__, hidden_text, runtime
from wintestkit import artifacts as artifact_files
from wintestkit.config import (
    ACTIONABILITY_MODES,
    INPUT_MODES,
    LAUNCH_MODES,
    SCREENSHOT_MODES,
    WtkConfig,
    choose_app_advice,
    find_project_root,
    load_config,
)
from wintestkit.errors import (
    AppError,
    AppNotRunningError,
    AttachNotRunningError,
    ConfigError,
    ElevationError,
    LocatorError,
    WaitTimeoutError,
    WtkError,
)
from wintestkit.events import EventSink, open_sink
from wintestkit.replay import ReplayRecorder
from wintestkit.report.html import write_report
from wintestkit.report.results import RunRecorder, prepare_directory

if TYPE_CHECKING:
    from wintestkit.app import App, Apps

log = logging.getLogger("wintestkit.pytest")

_MARKER_KEYS = {"launch", "timeout", "actionability", "elevated", "soft"}
_MAX_MESSAGE = 2000
_MAX_FRAMES = 6
_MAX_CODE = 200
_MAX_TARGET = 160
_ENV_VARS = (
    "WTK_APP_PATH",
    "WTK_LAUNCH",
    "WTK_TIMEOUT",
    "WTK_INPUT_MODE",
    "WTK_ACTIONABILITY",
    "WTK_SCREENSHOTS",
    "WTK_REPLAY",
    "WTK_REPLAY_FPS",
    "WTK_REPLAY_SCOPE",
    "WTK_REPLAY_MAX_FRAMES",
    "WTK_REPLAY_MAX_BYTES",
    "WTK_OBJECT_PREVIEWS",
)


_STANDARD_LIBRARY = Path(sysconfig.get_path("stdlib"))


def _in_standard_library(path: str) -> bool:
    """Whether ``path`` is one of Python's own files, such as ``contextlib.py``."""
    file = Path(path)
    return file.is_relative_to(_STANDARD_LIBRARY) and "site-packages" not in file.parts


class _PlainWtkRepr(TerminalRepr):
    """Show user locations and one copy of the error, without exception chains."""

    def __init__(self, excinfo: pytest.ExceptionInfo[BaseException], item: pytest.Item) -> None:
        self.message = str(excinfo.value)
        root = item.config.invocation_params.dir
        self.frames: list[tuple[str, int, str, str]] = []
        for entry in excinfo.traceback:
            if entry.frame.f_globals.get("__name__", "").startswith(
                ("wintestkit.", "_pytest.", "pytest.", "pluggy.")
            ) or _in_standard_library(str(entry.path)):
                continue
            try:
                path = os.path.relpath(entry.path, root)
            except ValueError:
                path = str(entry.path)
            try:
                source = str(entry.statement).strip()
            except Exception:
                source = ""
            self.frames.append((path, entry.lineno + 1, entry.name, source))
        if not self.frames:
            path, line, name = item.location
            self.frames = [(path, (line or 0) + 1, name, "")]
        path, line, _, _ = self.frames[-1]
        first = self.message.splitlines()[0] if self.message else type(excinfo.value).__name__
        self.reprcrash = ReprFileLocation(path, line, first)

    def toterminal(self, tw: Any) -> None:
        for path, line, name, source in self.frames:
            if source:
                tw.line(f"    {source}")
            tw.line(f"{path}:{line}: in {name}")
        for line in self.message.splitlines():
            tw.line(f"E       {line}")


def _funcarg(item: Any, name: str) -> Any:
    """A fixture value already set up for ``item`` (``None`` when not requested)."""
    funcargs: dict[str, Any] = getattr(item, "funcargs", None) or {}
    return funcargs.get(name)


def _marker_kwargs(node: Any, name: str) -> dict[str, Any]:
    """The arguments of a test's markers; the test's own come before its class's and file's."""
    markers: list[Any] = list(node.iter_markers(name))
    return {key: value for marker in reversed(markers) for key, value in marker.kwargs.items()}


def launch_app(
    config: WtkConfig,
    progress: Callable[[str], None] | None = None,
    *,
    elevated: bool | None = None,
) -> App:
    """Start the application described by ``[tool.wintestkit.app]``.

    A copy that is already running was not started by WinTestKit, so it is never closed or killed:
    the returned :class:`App` is attached to it and has ``launched == False``. Only with
    ``app.close_existing`` is it asked to close gracefully first; if it does not close (for example
    a save prompt), launching fails instead of force-killing it. ``progress`` reports the launch
    stages, and ``elevated`` says whether it runs as administrator (see :meth:`App.launch`).
    """
    from wintestkit.app import App
    from wintestkit.errors import AppNotRunningError
    from wintestkit.inspector.messages import friendly_app
    from wintestkit.uia import win32

    settings = config.app
    if settings is None or settings.path is None:
        raise ConfigError(
            f"No application is set to launch. {choose_app_advice(config.root)}", key="app.path"
        )
    name = settings.process or Path(settings.path).name
    if win32.pids_by_name(name):
        try:
            existing = App.attach(process=name, companions=settings.companions)
        except AppNotRunningError:
            pass  # It exited during discovery.
        else:
            if not settings.close_existing:
                return existing
            existing.close(timeout=settings.close_timeout)
            if existing.is_running():
                raise AppError(
                    f"{name} did not close. Resolve its prompt before launching it again."
                )
    try:
        return App.launch(
            settings.path,
            args=settings.args,
            cwd=settings.cwd,
            env=settings.env,
            process=settings.process,
            startup_timeout=settings.startup_timeout,
            progress=progress,
            owned_only=True,
            elevated=elevated,
            webview_debug_port=settings.webview_debug_port,
            companions=settings.companions,
        )
    except AppError:
        if settings.path.is_file():
            raise
        raise AppError(
            f"Couldn't find the program to start {friendly_app(name)}. "
            f"Check {config.place('app.path')}.\nDetails: searched {settings.path}."
        ) from None


# -- options and configuration --------------------------------------------------------------------

_OPTION_TO_KEY = {
    "wtk_launch": "launch",
    "wtk_timeout": "timeout",
    "wtk_app": "app.path",
    "wtk_input_mode": "input_mode",
    "wtk_actionability": "actionability",
    "wtk_screenshots": "screenshots",
    "wtk_highlight": "highlight_actions",
    "wtk_slowmo": "slow_mo_ms",
    "wtk_report": "report_dir",
    "wtk_replay": "replay",
    "wtk_replay_fps": "replay_fps",
    "wtk_replay_scope": "replay_scope",
}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("wintestkit", "WinTestKit UI test automation")
    group.addoption("--wtk-launch", choices=LAUNCH_MODES, help="how to get the application")
    group.addoption("--wtk-timeout", type=float, metavar="SECONDS", help="default auto-wait")
    group.addoption("--wtk-app", metavar="PATH", help="path of the application executable")
    group.addoption("--wtk-input-mode", choices=INPUT_MODES, help="default click strategy")
    group.addoption(
        "--wtk-actionability",
        choices=ACTIONABILITY_MODES,
        help="what actions wait for: the element to exist, or also to be enabled and visible",
    )
    group.addoption("--wtk-screenshots", choices=SCREENSHOT_MODES, help="when to capture screens")
    group.addoption(
        "--wtk-replay", choices=("off", "on", "retain-on-failure"), help="record a test replay"
    )
    group.addoption(
        "--wtk-replay-fps", type=float, help="target replay frames per second (up to 30)"
    )
    group.addoption("--wtk-replay-scope", choices=("window", "desktop"), help="replay capture area")
    group.addoption(
        "--wtk-highlight", action="store_true", default=None, help="flash elements before acting"
    )
    group.addoption("--wtk-slowmo", type=int, metavar="MS", help="pause after every action")
    group.addoption("--wtk-report", metavar="DIR", help="report directory")
    group.addoption(
        "--wtk-no-report",
        action="store_true",
        help="disable reports and automatic screenshots, replay, and object previews",
    )
    group.addoption(
        "--wtk-no-html", action="store_true", help="write results.json but not the HTML report"
    )
    group.addoption(
        "--wtk-ui-tree-diff", action="store_true", help="retain bounded per-test UI tree baselines"
    )
    group.addoption(
        "--wtk-events", metavar="URL", help="stream run events: tcp://HOST:PORT or file"
    )


def _overrides(config: pytest.Config) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    for option, key in _OPTION_TO_KEY.items():
        value = config.getoption(option, None)
        if value is not None:
            overrides[key] = value
    return overrides


def _load(config: pytest.Config) -> WtkConfig:
    try:
        options = {key: f"--{name.replace('_', '-')}" for name, key in _OPTION_TO_KEY.items()}
        return load_config(config.rootpath, _overrides(config), options=options)
    except ConfigError as exc:
        raise pytest.UsageError(str(exc)) from exc


def _is_wintestkit_run(config: pytest.Config) -> bool:
    return (
        bool(_overrides(config))
        or bool(config.getoption("wtk_no_report", False))
        or bool(config.getoption("wtk_events", None))
        or any(os.environ.get(name) for name in _ENV_VARS)
        or find_project_root(config.rootpath) is not None
    )


CONTROLLER_KEY = pytest.StashKey["_Controller"]()
_EXISTING_APP = pytest.StashKey["App"]()
_ADDED_PATHS = pytest.StashKey[list[str]]()


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    """Let tests and conftest files import from the folders in ``python_paths``, as checks do."""
    try:
        config = load_config(early_config.rootpath)
    except ConfigError:
        return  # reported by pytest_configure
    if not config.found:
        return
    paths = [str(path.resolve()) for path in config.python_paths]
    added = [path for path in paths if path not in sys.path]
    sys.path[:0] = added
    early_config.stash[_ADDED_PATHS] = added


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "wtk(launch=None, timeout=None, actionability=None, elevated=False, soft=False): override "
        "the WinTestKit launch mode, default timeout or action waiting for one test; elevated=True "
        "starts the application as administrator; soft=True makes every expect() failure soft "
        "(the test continues and fails at its end)",
    )
    if not _is_wintestkit_run(config):
        return  # not a WinTestKit project: stay inert
    controller = _Controller(config)
    config.stash[CONTROLLER_KEY] = controller
    config.pluginmanager.register(controller, "wintestkit-controller")


def pytest_unconfigure(config: pytest.Config) -> None:
    for path in config.stash.get(_ADDED_PATHS, None) or ():
        if path in sys.path:
            sys.path.remove(path)
    controller = config.stash.get(CONTROLLER_KEY, None)
    if controller is not None:
        controller.close()


# -- soft errors: the test carries on after them and fails when it ends ---------------------------
#
# These hooks cost nothing when no error was recorded, so they run for every project.


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    from wintestkit import soft

    soft.clear()


def _soft_marker(item: pytest.Item) -> bool:
    return bool(_marker_kwargs(item, "wtk").get("soft"))


def _finish_soft(failure: BaseException | None) -> None:
    """End of a phase: raise the soft errors, or list them on the failure the phase already has.

    A phase that was skipped or interrupted drops them: they belong to a test that did not finish.
    """
    __tracebackhide__ = True
    from wintestkit import soft

    found = soft.drain()
    if not found:
        return
    if failure is None:
        raise soft.SoftErrorsFailure(found)
    if isinstance(failure, Exception | pytest.fail.Exception):
        failure.add_note(soft.failure_message(found))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, Any, Any]:
    """Fail the test, with every soft error listed, when its body is done."""
    __tracebackhide__ = True
    from wintestkit import soft

    try:
        with soft.continue_on_error(_soft_marker(item)):
            result = yield
    except BaseException as exc:
        _finish_soft(exc)
        raise
    _finish_soft(None)
    return result


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(
    item: pytest.Item, nextitem: pytest.Item | None
) -> Generator[None, Any, Any]:
    """Also fail for errors recorded after the body, by fixture finalizers."""
    __tracebackhide__ = True
    try:
        result = yield
    except BaseException as exc:
        _finish_soft(exc)
        raise
    _finish_soft(None)
    return result


# -- the controller: per-run state and hook implementations ---------------------------------------


@dataclass
class _Run:
    """What is known about one test, accumulated over its setup/call/teardown phases."""

    nodeid: str
    reports: dict[str, pytest.TestReport] = field(default_factory=lambda: {})
    exceptions: dict[str, pytest.ExceptionInfo[BaseException]] = field(default_factory=lambda: {})
    artifacts: artifact_files.ArtifactSet | None = None
    tree_baseline: str | None = None
    step_screenshots: list[Path] = field(default_factory=lambda: [])
    replay: ReplayRecorder | None = None
    warnings: list[str] = field(default_factory=lambda: [])
    #: What the ``app`` fixture gave this test. pytest hands the fixtures over only when all of
    #: them have succeeded, so a test that fails in a later one can't be asked for it.
    app: Any = None
    #: A test that fails can run again (pytest-rerunfailures): the number of this attempt, and
    #: whether another one follows it.
    attempt: int = 1
    rerun: bool = False
    ended: bool = False
    #: Everything the attempts so far wrote: pytest hands it over again with the next one.
    written: dict[str, str] = field(default_factory=lambda: {})
    #: The name of the app when the test used a copy that was open before the run.
    already_open: str | None = None


@dataclass
class _Finished:
    nodeid: str
    outcome: str
    duration: float


class _Controller:
    """Hook implementations for one pytest run (registered only for WinTestKit projects)."""

    def __init__(self, config: pytest.Config) -> None:
        self.pytest_config = config
        self.config: WtkConfig = _load(config)
        runtime.set_config(self.config)
        runtime.clear_inspector_history()
        self.sink: EventSink | None = None
        events_url = config.getoption("wtk_events", None)
        if events_url and not hasattr(config, "workerinput"):
            try:
                self.sink = open_sink(events_url)
            except (OSError, ValueError) as exc:
                raise pytest.UsageError(
                    f"Couldn't open the event output. Check --wtk-events and try again.\n"
                    f"Details: {exc}"
                ) from exc
        #: A process of ``pytest -n``. It runs tests; the main process writes the report, from the
        #: events that each finished test carries over in its last pytest report.
        self.worker = hasattr(config, "workerinput")
        self.outbox: list[dict[str, Any]] = []
        self.items: dict[str, dict[str, Any]] = {}
        self.started = time.time()
        self.recorder = RunRecorder(self.config.report_dir)
        self.report_enabled = not config.getoption("wtk_no_report", False)
        self.write_html = not config.getoption("wtk_no_html", False)
        self.report_path: str | None = None
        self.report_started = False
        self.shared_app: Any = None  # from an ``app`` fixture that outlives one test
        self.runs: dict[str, _Run] = {}
        self.finished: list[_Finished] = []
        self.baselines_stored = False
        self.collect_errors: list[dict[str, Any]] = []
        self.current: pytest.Item | None = None
        self.restore_config: WtkConfig | None = None
        self.remove_listener = runtime.add_step_listener(self._on_step)
        self.remove_log_listener = runtime.add_log_listener(self._on_log)
        self.remove_interaction_listener = runtime.add_interaction_listener(self._on_interaction)

    def close(self) -> None:
        runtime.close_inspector_sessions()
        self.remove_listener()
        self.remove_log_listener()
        self.remove_interaction_listener()
        for run in self.runs.values():
            if run.replay is not None:
                run.replay.stop()
        if self.sink is not None:
            self.sink.close()
            self.sink = None

    # -- events ---------------------------------------------------------------------------------

    def pytest_report_header(self) -> list[str]:
        lines = [f"WinTestKit settings: {text}" for text in self.config.ignored]
        if self.config.inspector.enabled:
            state = (
                "off (backend: uia)"
                if self.config.backend == "uia"
                else self.config.inspector.attach
            )
            lines.append(f"WinTestKit managed inspector: {state}")
        return lines

    def _emit(self, event: dict[str, Any]) -> None:
        event = {**hidden_text.scrub_data(event), "time": time.time()}
        self.recorder.record(event)
        if self.worker and "id" in event and event["event"] != "test_start":
            self.outbox.append(event)
        if self.sink is not None:
            self.sink.emit(event)

    @staticmethod
    def _posix(path: str | Path) -> str:
        return Path(path).as_posix()

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        self.started = time.time()
        self._emit(
            {
                "event": "session_start",
                "root": self._posix(self.config.root),
                "command": subprocess.list2cmdline(
                    ["pytest", *self.pytest_config.invocation_params.args]
                ),
                "pid": os.getpid(),
                "wintestkitVersion": __version__,
            }
        )

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if not report.failed:
            return
        text = report.longreprtext.strip() if report.longreprtext else ""
        file = self.pytest_config.rootpath / report.nodeid.split("::", 1)[0]
        # pytest marks the lines of the exception with "E".
        message = re.sub(r"^E\s+", "", text.splitlines()[-1]) if text else "collection error"
        error: dict[str, Any] = {"file": self._posix(file), "message": message}
        line = _line_in(text, file.name)
        if line is not None:
            error["line"] = line
        self.collect_errors.append(error)

    @staticmethod
    def _parent_id(item: pytest.Item) -> str | None:
        if hasattr(item, "callspec"):
            return item.nodeid.split("[", 1)[0]
        if isinstance(item.parent, pytest.Class):
            return item.parent.nodeid
        return None

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        tests = [
            {
                "id": item.nodeid,
                "file": self._posix(item.path),
                "line": item.location[1] if item.location[1] is not None else 0,
                "name": item.name,
                "markers": sorted({marker.name for marker in item.iter_markers()}),
                "parent": self._parent_id(item),
            }
            for item in session.items
        ]
        if self.worker:
            self.items = {str(test["id"]): test for test in tests}
        self._emit({"event": "collected", "tests": tests, "errors": list(self.collect_errors)})

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node: Any, ids: list[str]) -> None:
        """``pytest -n``: the tests of a worker are known, and none of them has started yet."""
        self.recorder.collected = len(ids)  # every worker collects all of them
        if ids:
            self._start_report()

    def _start_report(self) -> None:
        """Clear the last report now that a test runs: a run without a result leaves it alone."""
        if self.report_enabled and not self.report_started and not self.worker:
            self.report_started = True
            prepare_directory(self.config.report_dir)

    def pytest_runtest_logstart(self, nodeid: str, location: tuple[str, int | None, str]) -> None:
        self._start_report()
        previous = self.runs.get(nodeid)
        if previous is not None and previous.rerun and not previous.ended:
            # Older versions of pytest-rerunfailures don't report the teardown of this attempt.
            self._end_test(previous)
        self._emit({"event": "test_start", "id": nodeid})

    def _on_step(self, record: runtime.StepRecord) -> None:
        test_id = runtime.current_test()
        if not test_id:
            return
        run = self.runs.get(test_id)
        if run is not None and run.replay is not None:
            self._refresh_replay_window(run.replay)
            run.replay.request_frame(record.seq)
        if (
            self.report_enabled
            and self.config.screenshots == "every-step"
            and self.current is not None
        ):
            app = self._app(self.current)
            directory = self._artifacts_dir(test_id)
            path = artifact_files.capture_step_screenshot(app, directory, record.seq)
            if path is not None:
                record.screenshot = artifact_files.relative_to_report(path, self.config.report_dir)
                run = self.runs.get(test_id)
                if run is not None:
                    run.step_screenshots.append(path)
        self._emit({"event": "step", "id": test_id, "step": record.to_dict()})

    def _on_interaction(self, record: runtime.StepRecord, entry: dict[str, Any]) -> None:
        test_id = runtime.current_test()
        run = self.runs.get(test_id) if test_id else None
        if run is None or run.replay is None:
            return
        # The window may have been replaced since the last step: find it before the picture.
        self._refresh_replay_window(run.replay)
        point: tuple[int, int] | None = None
        x, y, target = entry.get("x"), entry.get("y"), entry.get("target")
        if isinstance(x, int) and isinstance(y, int):
            point = (x, y)
        elif isinstance(target, dict):
            box = cast(dict[str, int], target)
            point = (box["left"] + box["width"] // 2, box["top"] + box["height"] // 2)
        run.replay.capture_before(record.seq, len(record.interactions) - 1, point)

    def _refresh_replay_window(self, replay: ReplayRecorder) -> None:
        if self.current is None or replay.scope != "window":
            return
        from wintestkit.uia import win32

        app = self._app(self.current)
        window = replay.window
        used = artifact_files.window_in_use() if app is not None else None
        if used is not None:
            if used != window:
                replay.set_window(used)
        elif window is None or not win32.IsWindow(window):
            self._replay_window(replay, app)

    def _artifacts_dir(self, nodeid: str) -> Path:
        """Where this attempt of the test keeps its files; the first uses the test's own folder."""
        directory = artifact_files.artifacts_dir(self.config.report_dir, nodeid)
        run = self.runs.get(nodeid)
        return directory / f"attempt-{run.attempt}" if run and run.attempt > 1 else directory

    def _app(self, item: pytest.Item) -> Any:
        """The app of a test, also while its fixtures are being set up or after one failed."""
        app = _funcarg(item, "app")
        if app is not None:
            return app
        run = self.runs.get(item.nodeid)
        if run is not None and run.app is not None:
            return run.app
        return self.shared_app if "app" in getattr(item, "fixturenames", ()) else None

    def _on_log(self, entry: dict[str, Any]) -> None:
        test_id = runtime.current_test()
        if not test_id:
            return
        run = self.runs.get(test_id)
        if run is not None and entry["level"] == "warning":
            run.warnings.append(entry["text"])
        self._emit({"event": "log", "id": test_id, "entry": entry})

    # -- per-test lifecycle ---------------------------------------------------------------------

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_setup(self, item: pytest.Item) -> None:
        self._start_report()
        runtime.begin_test(item.nodeid)
        self.current = item
        previous = self.runs.get(item.nodeid)
        run = _Run(item.nodeid)
        if previous is not None and previous.rerun:
            run.attempt = previous.attempt + 1
            run.written = previous.written
        self.runs[item.nodeid] = run
        if self.report_enabled and self.config.replay != "off":
            replay = ReplayRecorder(
                self._artifacts_dir(item.nodeid),
                self.config.report_dir,
                fps=self.config.replay_fps,
                scope=self.config.replay_scope,
                max_frames=self.config.replay_max_frames,
                max_bytes=self.config.replay_max_bytes,
            )
            self.runs[item.nodeid].replay = replay
            replay.start()
        settings = _marker_kwargs(item, "wtk")
        unknown = set(settings) - _MARKER_KEYS
        if unknown:
            raise ConfigError(
                f"The test has an unrecognised wtk setting. Check the marker arguments.\n"
                f"Details: unknown wtk marker argument(s): {', '.join(sorted(unknown))}; "
                f"allowed: {', '.join(sorted(_MARKER_KEYS))}"
            )
        _marker_elevated(settings.get("elevated"))
        timeout = _marker_timeout(settings.get("timeout"))
        actionability = settings.get("actionability")
        if actionability is not None and actionability not in ACTIONABILITY_MODES:
            raise ConfigError(
                f"The test has an invalid actionability setting. Check the wtk marker.\n"
                f"Details: invalid actionability {actionability!r} in the wtk marker; "
                f"allowed: {', '.join(ACTIONABILITY_MODES)}",
                key="actionability",
            )
        if timeout is not None or actionability is not None:
            current = runtime.get_config()
            self.restore_config = current
            changes: dict[str, Any] = {}
            if timeout is not None:
                changes["timeout"] = timeout
            if actionability is not None:
                changes["actionability"] = actionability
            runtime.set_config(dataclasses.replace(current, **changes))

    @staticmethod
    def _replay_window(replay: ReplayRecorder, app: Any) -> None:
        if app is None or replay.scope != "window":
            return
        try:
            used = artifact_files.window_in_use()
            replay.set_window(used or int(app.main_window().native_window_handle))
        except Exception as exc:
            log.debug("replay window not available: %s", exc)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_fixture_setup(
        self, fixturedef: pytest.FixtureDef[Any], request: pytest.FixtureRequest
    ) -> Generator[None, Any, None]:
        outcome = yield
        if fixturedef.argname != "app" or outcome.excinfo is not None:
            return
        app = outcome.get_result()
        if fixturedef.scope != "function":
            self.shared_app = app
        run = self.runs.get(self.current.nodeid) if self.current is not None else None
        if run is None:
            return
        run.app = app
        if run.replay is not None:
            self._replay_window(run.replay, app)

    def pytest_fixture_post_finalizer(self, fixturedef: pytest.FixtureDef[Any]) -> None:
        if fixturedef.argname == "app" and fixturedef.scope != "function":
            self.shared_app = None

    @pytest.hookimpl(trylast=True)
    def pytest_runtest_teardown(self, item: pytest.Item, nextitem: pytest.Item | None) -> None:
        runtime.end_test()
        if self.restore_config is not None:
            runtime.set_config(self.restore_config)
            self.restore_config = None

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(
        self, item: pytest.Item, call: pytest.CallInfo[None]
    ) -> Generator[None, Any, None]:
        outcome = yield
        report: pytest.TestReport = outcome.get_result()
        run = self.runs.setdefault(item.nodeid, _Run(item.nodeid))
        if run.warnings:
            report.user_properties = [
                *item.user_properties,
                ("wintestkit warnings", "\n".join(run.warnings)),
            ]
        if report.when == "setup" and run.replay is not None:
            self._replay_window(run.replay, self._app(item))
        if report.when == "call" and run.replay is not None:
            # Before teardown closes the app, so the last step still gets the screen it left.
            run.replay.flush()
        if call.excinfo is not None and isinstance(call.excinfo.value, WtkError):
            report.longrepr = _PlainWtkRepr(call.excinfo, item)
        if call.excinfo is not None:
            run.exceptions[report.when or "call"] = call.excinfo
            if report.failed and report.when in ("setup", "call"):
                self._report_unstepped_failure(item.nodeid, call)
        if report.failed and report.when != "teardown" and run.already_open is not None:
            report.sections.append(("wintestkit", already_open_notice(run.already_open)))
        hidden_text.scrub_report(report)
        tree_diff_enabled = bool(self.pytest_config.getoption("wtk_ui_tree_diff", False))
        evidence_enabled = self.report_enabled and self.config.screenshots != "off"
        if report.when == "call" and report.passed and tree_diff_enabled and evidence_enabled:
            run.tree_baseline = artifact_files.capture_tree_text(self._app(item))
        baseline = artifact_files.baseline_path(
            self.config.report_dir, repr(self.config.app), item.nodeid
        )
        if not evidence_enabled or not report.failed or report.when == "teardown":
            return
        directory = self._artifacts_dir(item.nodeid)
        captured = artifact_files.capture_failure(
            self._app(item),
            directory,
            screenshots_desktop=self.config.screenshots_desktop,
            error=call.excinfo.value if call.excinfo is not None else None,
        )
        if tree_diff_enabled and evidence_enabled and captured.tree_dump is not None:
            diff_path = directory / "tree-diff.txt"
            if artifact_files.write_tree_diff(baseline, captured.tree_dump, diff_path):
                captured.tree_diff = diff_path
        item.stash[ARTIFACTS_KEY] = captured
        if captured.note is not None:
            report.sections.append(("wintestkit", captured.note))
        if not captured.saved:
            return
        run.artifacts = captured
        names = ", ".join(path.name for path in captured.screenshots) or "none"
        report.sections.append(
            ("wintestkit", f"artifacts: {directory.as_posix()} (screenshots: {names})")
        )

    def _report_unstepped_failure(self, nodeid: str, call: pytest.CallInfo[None]) -> None:
        """List a failure no step reported (a lookup, a read, an ``assert``) as a failed step."""
        from wintestkit import soft

        assert call.excinfo is not None
        exc = call.excinfo.value
        if (
            runtime.current_test() != nodeid
            or isinstance(exc, soft.SoftErrorsFailure)
            or runtime.reported_by_step(exc)
        ):
            return
        frames = _project_frames(call.excinfo, self.config.root)
        action, target, locator = _failure_step(exc, frames[-1] if frames else None)
        waited = getattr(exc, "waited", 0.0)
        end = call.stop
        start = max(call.start, end - waited) if isinstance(waited, int | float) else end
        error = (
            exc.to_dict()
            if isinstance(exc, WtkError)
            else {"type": type(exc).__name__, "message": _message(exc)}
        )
        runtime.record_failure(action, target, locator, error, start=start, duration=end - start)

    def _record_from_worker(self, report: pytest.TestReport) -> None:
        """Take over a test that a process of ``pytest -n`` ran."""
        payload = getattr(report, _WORKER_EVENTS, None)
        if payload is not None:
            events: list[dict[str, Any]] = json.loads(payload)
        elif cast(str, report.when) == "???":  # the process ended while it ran this test
            file, line, _ = report.location
            test: dict[str, Any] = {
                "id": report.nodeid,
                "file": self._posix(self.pytest_config.rootpath / file),
                "line": line or 0,
                "name": report.nodeid.rpartition("::")[2],
                "markers": [],
                "parent": None,
            }
            events = [
                {"event": "collected", "tests": [test], "errors": []},
                {
                    "event": "test_end",
                    "id": report.nodeid,
                    "outcome": "failed",
                    "duration": report.duration,
                    "screenshots": [],
                    "message": str(report.longrepr),
                },
            ]
        else:
            return
        for event in events:
            if event["event"] == "test_end":
                self.finished.append(_Finished(event["id"], event["outcome"], event["duration"]))
            self._emit(event)

    @pytest.hookimpl(tryfirst=True)  # before pytest-xdist sends the report to the main process
    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if hasattr(report, "node"):
            self._record_from_worker(report)
            return
        run = self.runs.setdefault(report.nodeid, _Run(report.nodeid))
        run.reports[report.when or "call"] = report
        if report.outcome == _RERUN:
            run.rerun = True
        if report.when != "teardown":
            return
        self._end_test(run)
        if self.worker:
            # An attempt whose teardown isn't reported ends when the next one starts, after its last
            # report was sent. Its events wait here and go with the report of the next attempt.
            collected = {"event": "collected", "tests": [self.items[report.nodeid]], "errors": []}
            # Only this process knows what was typed as a secret, perhaps after an event with it.
            events = hidden_text.scrub_data([collected, *self.outbox])
            setattr(report, _WORKER_EVENTS, json.dumps(events, default=str))
            self.outbox.clear()

    def _end_test(self, run: _Run) -> None:
        run.ended = True
        nodeid = run.nodeid
        report = list(run.reports.values())[-1]
        outcome = _outcome(run)
        if (
            outcome == "passed"
            and self.report_enabled
            and self.config.screenshots != "off"
            and self.pytest_config.getoption("wtk_ui_tree_diff", False)
        ):
            baseline = artifact_files.baseline_path(
                self.config.report_dir, repr(self.config.app), nodeid
            )
            artifact_files.store_tree_text(run.tree_baseline, baseline)
            self.baselines_stored = self.baselines_stored or run.tree_baseline is not None
        run.tree_baseline = None
        duration = sum(r.duration for r in run.reports.values())
        if not run.rerun:
            self.finished.append(_Finished(nodeid, outcome, duration))
        # pytest accumulates captured sections on the item, so the teardown report already
        # contains the output of the setup and call phases.
        for stream, text in (
            ("stdout", report.capstdout),
            ("stderr", report.capstderr),
            ("log", report.caplog),
        ):
            own = text.removeprefix(run.written.get(stream, ""))
            run.written[stream] = text
            if own:
                self._emit({"event": "test_output", "id": nodeid, "stream": stream, "text": own})
        paths = (run.artifacts.screenshots if run.artifacts else []) + run.step_screenshots
        event: dict[str, Any] = {
            "event": "test_rerun" if run.rerun else "test_end",
            "id": nodeid,
            "outcome": outcome,
            "duration": duration,
            "screenshots": [self._posix(p) for p in paths],
        }
        if run.replay is not None:
            discard = self.config.replay == "retain-on-failure" and outcome not in (
                "failed",
                "error",
            )
            replay_result = run.replay.stop(discard=discard)
            if not discard:
                # The report draws each action in this colour.
                event["replay"] = {**replay_result, "color": self.config.replay_color}
        if outcome == "skipped":
            skipped = next((item for item in run.reports.values() if item.skipped), None)
            if skipped is not None:
                reason = skipped.longrepr
                event["message"] = str(reason[2] if isinstance(reason, tuple) else reason)
        exc = _failure_exception(run)
        if exc is not None:
            event["message"] = _message(exc)
            if isinstance(exc, WtkError):
                event["error"] = exc.to_dict()
        location = _location(run, self.config.root)
        if location is not None:
            event["location"] = location
        if run.artifacts is not None:
            event["artifactsDir"] = self._posix(run.artifacts.directory)
            if run.artifacts.window_title is not None:
                event["windowTitle"] = run.artifacts.window_title
            if run.artifacts.tree_diff is not None:
                event["treeDiff"] = self._posix(run.artifacts.tree_diff)
        self._emit(event)

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        if self.collect_errors and not self.pytest_config.option.collectonly:
            # A test file that can't be loaded is a result too, also when no test ran.
            self._start_report()
            if self.pytest_config.pluginmanager.hasplugin("dsession"):  # `pytest -n`
                errors = list(self.collect_errors)
                self._emit({"event": "collected", "tests": [], "errors": errors})
        counts = {"passed": 0, "failed": 0, "skipped": 0, "error": 0}
        for finished in self.finished:
            counts[finished.outcome] += 1
        event: dict[str, Any] = {
            "event": "session_end",
            "exitCode": int(exitstatus),
            "summary": {
                "total": len(self.finished),
                "passed": counts["passed"],
                "failed": counts["failed"],
                "skipped": counts["skipped"],
                "errors": counts["error"],
                "duration": time.time() - self.started,
            },
        }
        if self.report_started:
            event["reportPath"] = self._posix((self.config.report_dir / "index.html").resolve())
        junit = self.pytest_config.getoption("xmlpath", None)
        if junit:
            event["junitPath"] = self._posix(Path(str(junit)).resolve())
        self._emit(event)
        if self.report_started:
            results = hidden_text.scrub_data(self.recorder.results())
            write_report(self.config.report_dir, results, html=self.write_html)
            if self.baselines_stored:
                artifact_files.prune_baselines(self.config.report_dir)
            self.report_path = str(event["reportPath"])

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        if self.config.inspector.enabled:
            count = len(runtime.inspector_attached_processes())
            if count:
                apps = "app" if count == 1 else "apps"
                terminalreporter.write_line(f"WinTestKit inspector connected to {count} {apps}.")
        if self.report_path:
            label = "Report" if self.write_html else "Results"
            path = (
                self.report_path
                if self.write_html
                else str(Path(self.report_path).with_name("results.json"))
            )
            terminalreporter.write_line(f"{label}: {path}")
        elif (
            self.report_enabled
            and not self.pytest_config.option.collectonly
            and (self.config.report_dir / "results.json").is_file()
        ):
            terminalreporter.write_line("No test ran, so the report of the last run was kept.")


#: The attribute of a test's last pytest report that carries its events to the main process.
_WORKER_EVENTS = "_wintestkit_events"
ARTIFACTS_KEY = pytest.StashKey[artifact_files.ArtifactSet]()


#: What pytest-rerunfailures calls the outcome of a phase that failed, when the test runs again.
_RERUN: str = "rerun"


def _failed(report: pytest.TestReport) -> bool:
    return report.failed or report.outcome == _RERUN


def _marker_timeout(value: Any) -> float | None:
    """The ``timeout`` of a ``wtk`` marker, in seconds."""
    if value is None:
        return None
    try:
        seconds = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        seconds = math.nan
    if not math.isfinite(seconds) or seconds < 0:
        shown = f'"{value}"' if isinstance(value, str) else repr(value)
        raise ConfigError(
            f"The wtk marker's timeout must be a number of seconds, not {shown}.", key="timeout"
        )
    return seconds


def _marker_elevated(value: Any) -> bool:
    """The ``elevated`` of a ``wtk`` marker: whether the test needs the app as administrator."""
    if value is None or isinstance(value, bool):
        return bool(value)
    shown = f'"{value}"' if isinstance(value, str) else repr(value)
    raise ConfigError(
        f"The wtk marker's elevated must be True or False, not {shown}.", key="elevated"
    )


def already_open_notice(name: str) -> str:
    return (
        f"This test used a copy of {name} that was already open. Close it first, or set "
        "app.close_existing, to start clean."
    )


def _outcome(run: _Run) -> str:
    setup, call, teardown = (run.reports.get(name) for name in ("setup", "call", "teardown"))
    if setup is not None and _failed(setup):
        return "error"
    if setup is not None and setup.skipped:
        return "skipped"
    if call is None:
        return "skipped"
    if _failed(call):
        return "failed"
    if teardown is not None and _failed(teardown):
        return "error"
    return "skipped" if call.skipped else "passed"


def _failure_exception(run: _Run) -> BaseException | None:
    for phase in ("setup", "call", "teardown"):
        report = run.reports.get(phase)
        info = run.exceptions.get(phase)
        if report is not None and _failed(report) and info is not None:
            return info.value
    return None


def _message(exc: BaseException) -> str:
    text = str(exc) if isinstance(exc, AssertionError | WtkError) else repr(exc)
    return text if len(text) <= _MAX_MESSAGE else text[: _MAX_MESSAGE - 1] + "…"


def _line_in(traceback: str, file: str) -> int | None:
    """The last line of ``file``, counted from 0, that a collection traceback goes through."""
    name = re.escape(file)
    found = re.findall(rf'(?m)(?:^|[\\/]){name}:(\d+):|{name}", line (\d+)', traceback)
    return int(found[-1][0] or found[-1][1]) - 1 if found else None


def _first_line(text: str, limit: int = _MAX_TARGET) -> str:
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _statement(entry: Any) -> str:
    """The source of a traceback entry's statement on one line, or ``""`` when it is unavailable."""
    try:
        text = " ".join(part.strip() for part in str(entry.statement).splitlines() if part.strip())
    except Exception:
        return ""
    return text if len(text) <= _MAX_CODE else text[: _MAX_CODE - 1] + "…"


def _project_frames(info: pytest.ExceptionInfo[BaseException], root: Path) -> list[dict[str, Any]]:
    """The traceback frames in the project (not in wintestkit or site-packages), outermost first."""
    package_dir = Path(__file__).resolve().parent
    resolved_root = root.resolve()
    frames: list[dict[str, Any]] = []
    for entry in info.traceback:
        try:
            path = Path(str(entry.path)).resolve()
        except OSError:
            continue
        if "site-packages" in path.parts or package_dir in path.parents:
            continue
        if resolved_root not in path.parents:
            continue
        frame: dict[str, Any] = {"file": path.as_posix(), "line": entry.lineno}
        name = getattr(entry, "name", "")
        if isinstance(name, str) and name:
            frame["function"] = name
        code = _statement(entry)
        if code:
            frame["code"] = code
        frames.append(frame)
    return frames[-_MAX_FRAMES:]


def _failure_step(exc: BaseException, frame: dict[str, Any] | None) -> tuple[str, str, str]:
    """``(action, target, locator)`` of the step that stands for a failure outside any step."""
    if isinstance(exc, LocatorError):
        locator = exc.diagnostic.locator
        return "find", exc.subject or locator, locator
    if isinstance(exc, WaitTimeoutError):
        return "wait", _first_line(str(exc)), ""
    code = frame.get("code", "") if frame else ""
    if isinstance(exc, AssertionError):
        if code.startswith("assert "):
            return "assert", _first_line(code.removeprefix("assert ")), ""
        return "assert", _first_line(str(exc)) or "failed", ""
    detail = _first_line(str(exc))
    return "error", f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__, ""


def _location(run: _Run, root: Path) -> dict[str, Any] | None:
    """Where the failure happened in the project, and the project frames that led there.

    ``file`` and ``line`` are the deepest frame outside wintestkit and site-packages; ``frames``
    lists the project frames from the test function down to it.
    """
    for phase in ("setup", "call", "teardown"):
        report = run.reports.get(phase)
        info = run.exceptions.get(phase)
        if report is None or not _failed(report) or info is None:
            continue
        frames = _project_frames(info, root)
        if frames:
            return {**frames[-1], "frames": frames}
    return None


# -- fixtures -------------------------------------------------------------------------------------


def _effective_config(request: pytest.FixtureRequest) -> WtkConfig:
    controller = request.config.stash.get(CONTROLLER_KEY, None)
    if controller is not None:
        return controller.config
    config = _load(request.config)
    runtime.set_config(config)
    return config


@pytest.fixture(scope="session")
def wtk_config(request: pytest.FixtureRequest) -> WtkConfig:
    """The effective WinTestKit configuration."""
    return _effective_config(request)


@pytest.fixture
def app(request: pytest.FixtureRequest) -> Generator[App, None, None]:
    """The application under test, launched or attached according to the launch mode."""
    from wintestkit.app import App

    config = _effective_config(request)
    node: Any = request.node  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    settings = _marker_kwargs(node, "wtk")
    mode: Any = settings.get("launch", config.launch)
    if mode not in LAUNCH_MODES:
        raise ConfigError(
            f'The wtk marker has launch="{mode}", which doesn\'t exist. '
            f"Use {' or '.join(f'launch="{known}"' for known in LAUNCH_MODES)}.",
            key="launch",
        )
    name = _app_name(config)
    elevated = _marker_elevated(settings.get("elevated"))
    if elevated:
        _require_elevated_runner(name)
    if mode == "attach":
        if config.app is None:
            raise ConfigError(
                f"No application is set to attach to. {choose_app_advice(config.root)}", key="app"
            )
        with runtime.step("app.attach", config.app.process_name, config.app.process_name):
            try:
                attached = App.attach(
                    process=config.app.process_name, companions=config.app.companions
                )
            except AppNotRunningError:
                raise _AttachNotRunning(config.app.process_name) from None
            if elevated:
                _require_elevated_app(attached, name)
            _verify_started(attached, config)
        runtime.set_current_app(attached)
        try:
            yield attached
        finally:
            runtime.set_current_app(None)
            attached.close_web()
            attached.detach_inspector()
    else:
        with runtime.step("app.start", name, _app_path(config)) as record:
            launched = request.config.stash.get(_EXISTING_APP, None)
            if launched is not None and not launched.is_running():
                launched = None
                del request.config.stash[_EXISTING_APP]
            if launched is None:
                launched = launch_app(config, elevated=elevated or _requested_rights())
                if not launched.launched:
                    _announce(
                        request.config,
                        f"WinTestKit: attaching to the already-running {name} for this session "
                        "(set app.close_existing to launch a fresh copy instead).",
                    )
                    request.config.stash[_EXISTING_APP] = launched
                    request.session.addfinalizer(launched.detach_inspector)
            if not launched.launched:
                record.action = "app.attach"
                record.args["already_open"] = True
                _note_already_open(request.config, cast(pytest.Item, node), name)
                if elevated:
                    _require_elevated_app(launched, name)
            _verify_started(launched, config)
        runtime.set_current_app(launched)
        try:
            yield launched
        finally:
            runtime.set_current_app(None)
            if launched.launched:
                launched.close(timeout=config.app.close_timeout if config.app else 10.0)
            else:
                launched.close_web()


def _note_already_open(config: pytest.Config, item: pytest.Item, name: str) -> None:
    controller = config.stash.get(CONTROLLER_KEY, None)
    run = controller.runs.get(item.nodeid) if controller is not None else None
    if run is not None:
        run.already_open = name


def _announce(config: pytest.Config, message: str) -> None:
    """Print a line in the pytest output, even when output capture is on."""
    reporter: Any = config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line(message)
    else:
        print(message)


def _app_name(config: WtkConfig) -> str:
    settings = config.app
    if settings is None:
        return "the app"
    from wintestkit.inspector.messages import friendly_app

    return friendly_app(settings.process, str(settings.path) if settings.path else None)


def _app_path(config: WtkConfig) -> str:
    return str(config.app.path) if config.app and config.app.path else ""


def _verify_started(app: App, config: WtkConfig) -> None:
    """The application is running and has shown its main window."""
    __tracebackhide__ = True
    timeout = config.app.startup_timeout if config.app else 10.0
    deadline = time.monotonic() + timeout
    window = app.main_window(timeout=timeout)
    if not app.launched:
        app._attach_window(window, deadline)  # pyright: ignore[reportPrivateUsage]


def _requested_rights() -> bool | None:
    """How the editor's Testing tab wants the application started: ``WTK_APP_ELEVATED``.

    It holds what the sidebar's administrator checkbox says. Terminal and CI runs don't have it.
    """
    return {"1": True, "0": False}.get(os.environ.get("WTK_APP_ELEVATED", ""))


class _NotElevated(ElevationError, pytest.fail.Exception):
    """A test with ``elevated=True`` that can't have it, reported as just its message."""

    def __init__(self, message: str) -> None:
        ElevationError.__init__(self, message)
        pytest.fail.Exception.__init__(self, message, pytrace=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": "ElevationError", "message": self.message}


def _require_elevated_runner(name: str) -> None:
    """Checked before the start: a test can't answer the permission prompt, nor drive the app."""
    from wintestkit.uia import win32

    if not win32.current_process_is_elevated():
        raise _NotElevated(
            f"This test needs {name} as administrator, so the test run has to be administrator "
            "too. Start VS Code or the terminal as administrator and run it again."
        )


def _require_elevated_app(app: App, name: str) -> None:
    from wintestkit.uia import win32

    if any(win32.process_is_elevated(pid) is False for pid in app.pids):
        raise _NotElevated(
            f"This test needs {name} as administrator, but it is already open without those "
            "rights. Close it and run the test again."
        )


class _AttachNotRunning(AttachNotRunningError, pytest.fail.Exception):
    """Attach mode with the application not running, reported as just its message.

    The traceback of this setup failure would only point into WinTestKit's own fixture, so pytest
    is told to show the explanation alone. It stays a ``WtkError`` so the event stream carries
    its type and the editor can tell the user why nothing was launched.
    """

    def __init__(self, process: str) -> None:
        from wintestkit.inspector.messages import friendly_app

        name = friendly_app(process)
        message = f"{name} is not running. Start it or change the launch mode."
        AttachNotRunningError.__init__(self, message)
        pytest.fail.Exception.__init__(self, message, pytrace=False)

    def to_dict(self) -> dict[str, Any]:
        return {"type": "AttachNotRunningError", "message": self.message}


@pytest.fixture
def apps(request: pytest.FixtureRequest) -> Generator[Apps, None, None]:
    """Further applications of one test (a second app, Notepad, a dialog of the shell): launched
    or attached through it, they are closed or released when the test ends."""
    from wintestkit.app import Apps

    config = _effective_config(request)
    group = Apps(close_timeout=config.app.close_timeout if config.app else 10.0)
    try:
        yield group
    finally:
        group.close_all()


@pytest.fixture
def page(app: App) -> Callable[[type[Any]], Any]:
    """Factory binding a ``Page`` subclass to the application: ``page(MainPage)``."""

    def make(page_class: type[Any]) -> Any:
        return page_class(app)

    return make
