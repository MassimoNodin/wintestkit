"""The application under test: launching, attaching, locating windows and closing."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import time
import weakref
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal, Protocol

from wintestkit.engine.diagnose import Diagnostic, diagnose_window
from wintestkit.engine.locator import WindowLocator
from wintestkit.errors import (
    ActionError,
    AppClosedError,
    AppError,
    AppNotRespondingError,
    AppNotRunningError,
    ElevationError,
    LaunchDeclinedError,
    UIAError,
    WindowNotFoundError,
)
from wintestkit.inspector.messages import friendly_app
from wintestkit.uia import element, patterns, win32
from wintestkit.uia.element import UIAElement

if TYPE_CHECKING:
    from wintestkit.model import BoundElement, BoundWindow
    from wintestkit.web import Connection, WebPage

log = logging.getLogger("wintestkit.app")

_POLL_INTERVAL = 0.1

CloseMethod = Literal["wm_close", "alt_f4"]
CloseOutcome = Literal["exited", "killed", "running"]


class _Process(Protocol):
    """The part of ``subprocess.Popen`` the application uses to follow a process it started."""

    pid: int

    def poll(self) -> int | None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


class _HandleProcess:
    """A process started through the shell (an elevated launch), followed by its handle."""

    def __init__(self, handle: int, pid: int) -> None:
        __tracebackhide__ = True
        self.pid = pid
        self._handle: int | None = handle
        self._code: int | None = None

    def poll(self) -> int | None:
        __tracebackhide__ = True
        if self._handle is not None:
            code = win32.process_exit_code(self._handle)
            if code is not None:
                self._code = code
                win32.CloseHandle(self._handle)
                self._handle = None
        return self._code

    def wait(self, timeout: float | None = None) -> int:
        __tracebackhide__ = True
        deadline = None if timeout is None else time.monotonic() + timeout
        while (code := self.poll()) is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(str(self.pid), timeout or 0.0)
            time.sleep(0.05)
        return code

    def terminate(self) -> None:
        __tracebackhide__ = True
        self.kill()

    def kill(self) -> None:
        __tracebackhide__ = True
        if self._handle is not None:
            win32.TerminateProcess(self._handle, 1)  # refused for a process we cannot touch


#: How long an application that WinTestKit started must be gone before a wait for something in it
#: ends early. One that was attached to is waited for in full: whoever started it may do so again.
_GONE_SECONDS = 2.0
#: How long a program that failed at once is given to be replaced by another one.
_FAILED_START_SECONDS = 2.0
#: An answer that took this long may not have come from the window itself.
_SLOW_ANSWER = 1.0
#: UI Automation gave up waiting for the window's thread.
_UIA_TIMEOUT = 0x80131505
#: Processes that outlive an application without going on with its work.
_NOT_SUCCESSORS = frozenset(
    {"conhost.exe", "crashpad_handler.exe", "msedgewebview2.exe", "werfault.exe"}
)
_KNOWN_EXIT_CODES = {
    0xE0434352: "an error in the app that nothing handled",
    0xC0000005: "a memory access error",
    0xC0000374: "damaged memory",
    0xC0000409: "a fatal error in the app",
    0xC00000FD: "a stack overflow",
    0xC0000135: "a missing DLL or .NET runtime",
}


def _exit_code_text(code: int) -> str:
    """``exit code 1``; a Windows error also in hexadecimal and, when it's common, in words."""
    __tracebackhide__ = True
    code &= 0xFFFFFFFF
    if code < 0x80000000:
        return f"exit code {code}"
    known = _KNOWN_EXIT_CODES.get(code)
    return f"exit code 0x{code:08X}" + (f" ({known})" if known else "")


#: Every launched or attached application, to tell the processes of several instances apart.
_APPS: weakref.WeakSet[App] = weakref.WeakSet()


def _same_exe(left: str, right: str) -> bool:
    """Whether two process names are the same exe; ``notepad`` and ``notepad.exe`` are."""
    __tracebackhide__ = True

    def full(name: str) -> str:
        __tracebackhide__ = True
        lowered = name.casefold()
        return lowered if lowered.endswith(".exe") else lowered + ".exe"

    return full(left) == full(right)


def _register(app: App) -> App:
    __tracebackhide__ = True
    from wintestkit import runtime

    runtime.register_app(app)
    return app


def _companion_processes(
    names: Sequence[str], baseline: frozenset[int] = frozenset()
) -> dict[str, list[int]]:
    """Each companion exe name (``Helper.exe``; ``Helper`` means the same) with its live processes
    outside ``baseline``, in process id order; empty when none runs."""
    __tracebackhide__ = True
    from wintestkit.config import exe_name

    found: dict[str, list[int]] = {name: [] for name in names}
    wanted = {exe_name(name).casefold(): name for name in names}
    if wanted:
        for pid, process in win32.list_processes():
            name = wanted.get(process.casefold())
            if name is not None and pid not in baseline:
                found[name].append(pid)
    for pids in found.values():
        pids.sort()
    return found


def _is_silent(hwnd: int, error: UIAError) -> bool:
    """Whether a window that couldn't be read is still open and just doesn't answer."""
    __tracebackhide__ = True
    if not win32.IsWindow(hwnd) or not win32.IsWindowVisible(hwnd):
        return False
    return (
        (error.hresult is not None and error.hresult & 0xFFFFFFFF == _UIA_TIMEOUT)
        or win32.is_hung_window(hwnd)
        or not win32.await_answer(hwnd, 200)
    )


def _companion_pids(names: Sequence[str]) -> set[int]:
    """Live processes of the companion exe names."""
    __tracebackhide__ = True
    return {pid for pids in _companion_processes(names).values() for pid in pids}


def _kill_processes(pids: Sequence[int]) -> None:
    """Terminate each process and its children."""
    __tracebackhide__ = True
    for pid in pids:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            check=False,
        )


def _running_name(process: str) -> str | None:
    """The exe name of ``process`` as it is running; a name without extension may be ``.exe``."""
    __tracebackhide__ = True
    candidates = [process] if process.casefold().endswith(".exe") else [process, process + ".exe"]
    return next((name for name in candidates if win32.pids_by_name(name)), None)


#: How old a list of windows may be within ``shared_window_lists``.
_LISTED_SECONDS = 0.25
#: By ``id`` of the App: when its windows were listed, and the windows.
_listed_windows: ContextVar[dict[int, tuple[float, list[UIAElement]]] | None] = ContextVar(
    "_listed_windows", default=None
)


@contextmanager
def shared_window_lists() -> Generator[None]:
    """Within the block, one list of an application's windows serves the lookups of a moment.

    For looking at many elements in a row without acting on the application: listing its windows
    takes about 5 ms, which each lookup would otherwise spend two or three times.
    """
    __tracebackhide__ = True
    token = _listed_windows.set({})
    try:
        yield
    finally:
        _listed_windows.reset(token)


class App:
    """A running application under test: the set of processes sharing an exe name.

    Instances are created with :meth:`launch` or :meth:`attach`. A test can hold several: each
    one has its own processes, its own pages and its own inspector sessions. Instances of the
    same exe that were launched by this process do not see each other's processes.

    ``companions`` names other exes that belong to the application, such as a window it opens
    from a separate program (``app.companions`` in the settings). They are not searched for
    windows: a page reaches one with ``Window(..., process="Helper.exe")``. Closing or killing
    the application also closes or kills them; see :meth:`close`.
    """

    def __init__(
        self,
        process_name: str,
        *,
        launched: bool = False,
        popen: _Process | None = None,
        pinned_pid: int | None = None,
        by_name: bool = True,
        baseline: frozenset[int] = frozenset(),
        companions: Sequence[str] = (),
    ) -> None:
        __tracebackhide__ = True
        self.process_name = process_name
        #: Exe names of the programs that belong to the application besides its own.
        self.companions: tuple[str, ...] = tuple(companions)
        self._companion_baseline: frozenset[int] = frozenset()
        self._known_companion_pids: set[int] = set()
        self.launched = launched
        self._popen = popen
        self._pinned_pid = pinned_pid
        self._by_name = by_name
        self._baseline = baseline
        #: True when launch adopted a new window in a process that was already running.
        self.new_windows_only = False
        self._baseline_windows: frozenset[int] = frozenset()
        self._launch_time = 0.0
        self._known_pids: set[int] = set()
        self._inspector_identities: set[Any] = set()
        self._startup_complete = False
        #: Windows that were open but gave no answer when they were last listed, and since when.
        self._silent_windows: dict[int, float] = {}
        #: The window that closing the application closes; see :meth:`_note_main_window`.
        self._main_hwnd: int | None = None
        self._drivable: set[int] = set()
        self.elevated = False
        #: The WebView2 debugging port this launch opened (see :meth:`launch`); ``None`` otherwise.
        self.webview_debug_port: int | None = None
        self._web_connections: dict[int, Connection] = {}
        _APPS.add(self)

    # -- construction ---------------------------------------------------------------------------

    @classmethod
    def launch(
        cls,
        path: str | Path,
        args: Sequence[str] = (),
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        process: str | None = None,
        startup_timeout: float = 30.0,
        progress: Callable[[str], None] | None = None,
        owned_only: bool = False,
        elevated: bool | None = None,
        webview_debug_port: int | None = None,
        companions: Sequence[str] = (),
    ) -> App:
        """Start ``path`` and wait until it shows a main window.

        A bare executable name is searched in the current directory and then on PATH using
        PATHEXT. If a launcher exits before showing a window, a single new window belonging to
        a newly started process is followed; pass ``process=`` to disambiguate candidates.

        ``progress`` is called with ``"process"`` once the process has started and with
        ``"window"`` once it is waiting for the main window. Launch the same exe again with other
        ``args`` for a second instance; pass ``owned_only=True`` to follow only the process that
        was started, not every process of that exe name. If a launcher opens a new window in an
        existing process, ``new_windows_only`` is true and searches and closing use only windows
        opened after launch. A tab added to an existing window cannot be distinguished.

        ``elevated=True`` starts it with administrator rights. A runner that is already elevated
        starts it as usual (the child inherits the rights and ``env`` applies). Otherwise the
        shell's ``runas`` verb asks for consent on the secure desktop, which a test cannot answer:
        someone has to click it, or the runner has to be started elevated. A non-elevated runner
        cannot drive an elevated application (Windows blocks it, see :class:`ElevationError`),
        so that App is only a handle for waiting and for ``kill``/``close`` errors to say why.
        ``env`` cannot be passed to that kind of launch. ``elevated=False`` starts it with the
        signed-in user's normal rights, also from an elevated runner; a program that always asks
        for administrator rights still gets them there. Left out, it gets the runner's rights.

        ``webview_debug_port`` makes the application open that remote debugging port for its
        WebView2 content, which :meth:`web_page` then connects to. It adds
        ``--remote-debugging-port=<port>`` to ``WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`` and keeps
        what the variable already holds. The port listens on ``127.0.0.1`` only, but any process
        of this machine can drive the page while it is open, so use it for test runs. Leave it
        out for an application that passes the switch itself and give ``port=`` to
        :meth:`web_page`. It needs ``env``, so an elevated launch through the shell cannot take it.

        ``companions`` names the other exes that belong to the application (see :class:`App`).
        Copies of them that are already running before the launch are not the application's.
        """
        __tracebackhide__ = True
        exe = Path(path)
        if not exe.is_file():
            if exe.parent == Path(".") and not any(sep in str(path) for sep in ("/", "\\")):
                resolved = shutil.which(str(path))
                if resolved is None:
                    raise AppError(
                        f"Couldn't find the program to start {process or path}. Check its path.\n"
                        f"Details: searched {path} in the current folder and PATH."
                    )
                exe = Path(resolved)
            else:
                raise AppError(
                    f"Couldn't find the program to start {friendly_app(process or exe.name)}. "
                    f"Check its path.\nDetails: searched {exe}."
                )
        process_name = process or exe.name
        baseline = frozenset(win32.pids_by_name(process_name))
        companion_baseline = frozenset(_companion_pids(companions))
        runner_elevated = win32.current_process_is_elevated()
        through_shell = bool(elevated) and not runner_elevated
        environment: dict[str, str] = {**os.environ, **(env or {})}
        if webview_debug_port is not None:
            from wintestkit import web

            webview_debug_port = web.check_port(webview_debug_port)
            if through_shell:
                raise AppError(
                    "The web page debugging port can't be opened: Windows passes no environment "
                    "variables to an app that is started as administrator from a program that "
                    "isn't. Start VS Code or the terminal as administrator.\n"
                    "Details: alternatively set WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="
                    "--remote-debugging-port=<port> for "
                    "the whole session and pass port= to web_page()."
                )
            web.apply_debug_port(environment, webview_debug_port)
        popen: _Process
        baseline_windows = frozenset(win32.top_level_windows(visible_only=False))
        launch_time = time.time()
        if through_shell:
            popen = cls._start_elevated(exe, args, cwd, env)
        else:
            try:
                popen = cls._start(
                    [str(exe), *args],
                    str(cwd) if cwd is not None else None,
                    environment,
                    normal_rights=elevated is False and runner_elevated,
                )
            except OSError as exc:
                if getattr(exc, "winerror", None) == win32.ERROR_ELEVATION_REQUIRED:
                    raise ElevationError(
                        f"{friendly_app(process_name)} always runs as administrator, so WinTestKit "
                        "has to as well. Start VS Code or the terminal as administrator."
                    ) from exc
                raise AppError(
                    f"Couldn't start {friendly_app(process_name)}. Check the "
                    f"program path and try again.\nDetails: {exc}"
                ) from exc
        app = cls(
            process_name,
            launched=True,
            popen=popen,
            baseline=baseline,
            by_name=not owned_only,
            companions=companions,
        )
        app._companion_baseline = companion_baseline
        app._baseline_windows = baseline_windows
        app._launch_time = launch_time
        app.elevated = bool(elevated)
        app.webview_debug_port = webview_debug_port
        _register(app)
        log.info("launched %s (pid %d)%s", exe, popen.pid, " elevated" if elevated else "")
        if progress is not None:
            progress("process")
        if through_shell:
            # The window of an elevated process is out of reach (UIPI): only follow the process.
            if popen.poll() is not None:
                raise AppError(
                    f"{friendly_app(process_name)} closed right after it started. "
                    "Start it by hand to see why.\n"
                    f"Details: exit code {popen.poll()}."
                )
            log.warning(
                "%s runs elevated and this test runner does not: Windows blocks input, window "
                "messages and UI Automation towards it. Start the runner elevated to drive it.",
                process_name,
            )
            return app
        try:
            app._wait_for_startup(startup_timeout, progress)
        except BaseException:
            from wintestkit import runtime

            runtime.detach_inspector_pids([popen.pid])
            if popen.poll() is None:
                popen.terminate()
                try:
                    popen.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    popen.kill()
                    popen.wait()
            raise
        return app

    @classmethod
    def attach(
        cls, process: str | None = None, pid: int | None = None, *, companions: Sequence[str] = ()
    ) -> App:
        """Attach to a running application by exe name or process id. ``companions`` names the
        other exes that belong to it (see :class:`App`)."""
        __tracebackhide__ = True
        if pid is not None:
            names = {p: name for p, name in win32.list_processes()}
            if pid not in names:
                raise AppNotRunningError(
                    f"Couldn't find the app to attach to. Check "
                    f"that it is running.\nDetails: process id {pid}."
                )
            return _register(
                cls(process or names[pid], pinned_pid=pid, by_name=False, companions=companions)
            )
        if process is None:
            raise ValueError("attach() needs a process name or a pid")
        running = _running_name(process)
        if running is None:
            raise AppNotRunningError(
                f"Couldn't find {friendly_app(process)} running. Start it before attaching."
            )
        return _register(cls(running, companions=companions))

    @staticmethod
    def _start(
        command: list[str], cwd: str | None, env: dict[str, str], *, normal_rights: bool
    ) -> _Process:
        __tracebackhide__ = True
        if normal_rights:
            try:
                return _HandleProcess(
                    *win32.start_with_normal_rights(command, cwd or os.getcwd(), env)
                )
            except OSError as exc:
                # It always runs as administrator, and this runner may start it so.
                if getattr(exc, "winerror", None) != win32.ERROR_ELEVATION_REQUIRED:
                    raise
        return subprocess.Popen(command, cwd=cwd, env=env, creationflags=0)

    @staticmethod
    def _start_elevated(
        exe: Path, args: Sequence[str], cwd: str | Path | None, env: Mapping[str, str] | None
    ) -> _Process:
        __tracebackhide__ = True
        if env:
            raise AppError(
                "Windows passes no environment variables to an app that is started as "
                "administrator from a program that isn't. Start VS Code or the terminal as "
                "administrator."
            )
        try:
            handle, pid = win32.shell_execute(
                str(exe),
                subprocess.list2cmdline([str(arg) for arg in args]),
                str(cwd) if cwd is not None else os.getcwd(),
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) == win32.ERROR_CANCELLED:
                raise LaunchDeclinedError(
                    f"The permission prompt for {friendly_app(exe.name)} was "
                    f"declined, so it wasn't started."
                ) from exc
            raise AppError(
                f"Couldn't start {friendly_app(exe.name)} as administrator. Check "
                f"its permissions and try again.\nDetails: {exc}"
            ) from exc
        return _HandleProcess(handle, pid)

    def matches_process(self, name: str) -> bool:
        """Whether ``name`` (``notepad`` or ``notepad.exe``) is this application's exe."""
        __tracebackhide__ = True
        return _same_exe(self.process_name, name)

    # -- label steps: ``app.WPFObject("HwndSource: MainView", "Title*").Window("Edit")`` ---------

    def wpf_object(
        self,
        cls: str,
        text: str | int | None = None,
        index: int | None = None,
        *,
        strict: bool = False,
    ) -> BoundElement:
        """``WPFObject(cls, text, index)`` below the application: a window node.

        ``cls`` is ``"HwndSource: <label>"`` where ``<label>`` is the root visual's x:Name (its
        short type name when it has none); the type spelling of a window that has an x:Name
        resolves it too. ``text`` is the window title and ``index`` the 1-based position among the
        window nodes with that label. Chain the root visual and the objects below it:
        ``app.wpf_object("HwndSource: MainView").wpf_object("MainView")``.
        """
        __tracebackhide__ = True
        from wintestkit import finders

        return finders.wpf_object(self, cls, text, index, strict=strict)

    def window(
        self,
        cls: str,
        caption: str | int | None = "*",
        index: int | None = None,
        *,
        strict: bool = False,
    ) -> BoundElement:
        """``Window(cls, caption, index)``: a top-level window of the application."""
        __tracebackhide__ = True
        from wintestkit import finders

        return finders.window(self, cls, caption, index, strict=strict)

    #: The spelling of existing suites. An ``App`` also takes it because a ported chain starts at
    #: the process (``Sys.Process("x").WPFObject(...)``), which this object stands for.
    WPFObject = wpf_object
    Window = window

    # -- WebView2 content -----------------------------------------------------------------------

    def web_page(
        self,
        url: str | re.Pattern[str] = "*",
        *,
        port: int | None = None,
        timeout: float | None = None,
    ) -> WebPage:
        """The first page of the application's WebView2 content whose URL matches.

        ``url`` is a URL with ``*`` and ``?`` wildcards (``"*"`` is any page) or a compiled regex
        that is searched in it. It waits up to ``timeout`` seconds (default: the usual timeout)
        for the debugging port and for a matching page, and says which pages the port has when
        none matches. ``port`` defaults to the one given to :meth:`launch`, then to
        ``webview_debug_port`` in the configuration. Needs ``pip install "wintestkit[web]"``.

        The page is looked up again after a reload or when the application replaces its WebView.
        The connection is made on first use, kept for this application and port, and closed with
        the application or at the end of the test.
        """
        __tracebackhide__ = True
        from wintestkit import web

        return web.web_page(self, url, port=port, timeout=timeout)

    def web_pages(
        self,
        url: str | re.Pattern[str] = "*",
        *,
        port: int | None = None,
        timeout: float | None = None,
    ) -> list[WebPage]:
        """Every page of the WebView2 content whose URL matches (``"*"``: all), in browser order.

        It waits for the port to answer, not for pages: an empty list means there are none now.
        """
        __tracebackhide__ = True
        from wintestkit import web

        return web.web_pages(self, url, port=port, timeout=timeout)

    def close_web(self) -> None:
        """Close the connections made by :meth:`web_page`; the application is left running."""
        __tracebackhide__ = True
        if self._web_connections:
            from wintestkit import web

            web.close_app(self)

    #: The spelling of existing suites (``Sys.Process("x").Page("https://...")``).
    Page = web_page

    # -- state ----------------------------------------------------------------------------------

    @property
    def pids(self) -> list[int]:
        """Live process ids belonging to the application."""
        __tracebackhide__ = True
        found: set[int] = set()
        if self._by_name:
            found.update(
                set(win32.pids_by_name(self.process_name)) - self._baseline - self._peer_pids()
            )
        if self._pinned_pid is not None and self._pinned_pid in dict(win32.list_processes()):
            found.add(self._pinned_pid)
        if self._popen is not None and self._popen.poll() is None:
            found.add(self._popen.pid)
        self._known_pids.update(found)
        return sorted(found)

    def companion_processes(self) -> dict[str, list[int]]:
        """Each companion exe name (see :class:`App`) with its live processes, empty when none
        runs. For a launched application, copies that were running before the launch belong to
        someone else and are left out."""
        __tracebackhide__ = True
        found = _companion_processes(self.companions, self._companion_baseline)
        for pids in found.values():
            self._known_companion_pids.update(pids)
        return found

    def earlier_companion_processes(self) -> dict[str, list[int]]:
        """The companions :meth:`companion_processes` leaves out because they were running before
        this application was launched, and still are. Names without one are left out."""
        __tracebackhide__ = True
        if not self._companion_baseline:
            return {}
        found = _companion_processes(self.companions)
        earlier = {
            name: [pid for pid in pids if pid in self._companion_baseline]
            for name, pids in found.items()
        }
        return {name: pids for name, pids in earlier.items() if pids}

    @property
    def companion_pids(self) -> list[int]:
        """Live processes of all companion exes; see :meth:`companion_processes`."""
        __tracebackhide__ = True
        return sorted(pid for pids in self.companion_processes().values() for pid in pids)

    def companion_windows(self) -> list[UIAElement]:
        """Visible top-level windows of the companion processes, in z-order."""
        __tracebackhide__ = True
        pids = set(self.companion_pids)
        windows: list[UIAElement] = []
        for hwnd in win32.top_level_windows(pids) if pids else []:
            try:
                windows.append(element.from_handle(hwnd))
            except UIAError:
                continue  # the window closed while enumerating
        return windows

    def _peer_pids(self) -> set[int]:
        """Processes of the same exe that belong to another launched instance of it."""
        __tracebackhide__ = True
        peers: set[int] = set()
        for other in list(_APPS):
            if other is self or not other.launched or not other.matches_process(self.process_name):
                continue
            peers |= other._known_pids
            if other._popen is not None:
                peers.add(other._popen.pid)
            if other._pinned_pid is not None:
                peers.add(other._pinned_pid)
        if self._popen is not None:
            peers.discard(self._popen.pid)
        if self._pinned_pid is not None:
            peers.discard(self._pinned_pid)
        return peers

    def is_running(self) -> bool:
        __tracebackhide__ = True
        return bool(self.pids)

    def ensure_drivable(self) -> None:
        """Raise :class:`ElevationError` when the application runs elevated and the runner does not.

        Windows (UIPI) lets a process send input and window messages to another one, and use UI
        Automation on it, only when its own integrity level is at least as high. Without this
        check such a test fails with timeouts and unexplained "not found" errors.
        """
        __tracebackhide__ = True
        pids = [pid for pid in self.pids if pid not in self._drivable]
        if not pids:
            return
        if not win32.current_process_is_elevated():
            for pid in pids:
                if win32.process_is_elevated(pid):
                    raise ElevationError(
                        f"{friendly_app(self.process_name)} runs as administrator and WinTestKit "
                        "doesn't, so Windows blocks it. Start VS Code or the terminal as "
                        f"administrator.\nDetails: process id {pid}."
                    )
        self._drivable.update(pids)

    def top_level_windows(self) -> list[UIAElement]:
        """Visible top-level windows of the application in z-order (owned windows included).

        Uses ``EnumWindows`` rather than the UIA desktop root, whose children can take seconds to
        enumerate on machines with slow UIA providers.
        """
        __tracebackhide__ = True
        listed = _listed_windows.get()
        if listed is None:
            return self._list_windows()
        now = time.monotonic()
        read, windows = listed.get(id(self), (float("-inf"), []))
        if now - read >= _LISTED_SECONDS:
            windows = self._list_windows()
            listed[id(self)] = (time.monotonic(), windows)
        return list(windows)

    def _list_windows(self) -> list[UIAElement]:
        __tracebackhide__ = True
        pids = set(self.pids)
        if not pids:
            return []
        self.ensure_drivable()
        windows: list[UIAElement] = []
        handles = win32.top_level_windows(pids)
        self._note_main_window(handles)
        for hwnd in handles:
            if self.new_windows_only and hwnd in self._baseline_windows:
                continue
            window = self._answering_window(hwnd)
            if window is not None:
                windows.append(window)
        self._forget_closed_windows()
        return windows

    def _note_main_window(self, handles: Sequence[int]) -> None:
        """Remember the application's first window, for :meth:`close_gracefully`.

        Later windows come and go in front of it. When it has closed (a splash screen, a login),
        the next window that is alone takes its place.
        """
        __tracebackhide__ = True
        if self._main_hwnd in handles:
            return
        alone = [
            hwnd
            for hwnd in handles
            if win32.window_owner(hwnd) == 0
            and not (self.new_windows_only and hwnd in self._baseline_windows)
        ]
        if len(alone) == 1:
            self._main_hwnd = alone[0]
        elif self._main_hwnd is not None and not win32.IsWindow(self._main_hwnd):
            self._main_hwnd = None

    def _window_to_close(self, window: BoundWindow | None) -> int:
        """The window to close: the given one, else the application's first, else the front one."""
        __tracebackhide__ = True
        if window is not None:
            return int(window.resolve().native_window_handle)
        front = int(self.main_window().native_window_handle)
        main = self._main_hwnd
        return main if main is not None and win32.IsWindowVisible(main) else front

    def _answering_window(self, hwnd: int) -> UIAElement | None:
        """The window's element; ``None`` when it closed meanwhile or doesn't answer."""
        __tracebackhide__ = True
        since = self._silent_windows.get(hwnd)
        if since is not None and win32.is_hung_window(hwnd):
            return None  # asking again would only wait for another two seconds
        asked = time.monotonic()
        try:
            window = element.from_handle(hwnd)
        except UIAError as error:
            if _is_silent(hwnd, error):
                self._silent_windows.setdefault(hwnd, asked)
            else:
                self._silent_windows.pop(hwnd, None)
            return None
        # When the window's thread doesn't answer in time, UI Automation may describe the window
        # from outside, without its AutomationId and with nothing in it.
        slow = time.monotonic() - asked >= _SLOW_ANSWER
        if win32.is_hung_window(hwnd) or (slow and not win32.await_answer(hwnd, 200)):
            self._silent_windows.setdefault(hwnd, asked)
            return None
        self._silent_windows.pop(hwnd, None)
        return window

    def _forget_closed_windows(self) -> None:
        __tracebackhide__ = True
        for hwnd in list(self._silent_windows):
            if not win32.IsWindow(hwnd) or not win32.IsWindowVisible(hwnd):
                del self._silent_windows[hwnd]

    def not_responding(
        self, could_be: Callable[[int], bool] = lambda hwnd: True
    ) -> AppNotRespondingError | None:
        """The error for a window that wasn't found while one that ``could_be`` it (by handle)
        was open but didn't answer; ``None`` when every such window answered."""
        __tracebackhide__ = True
        since = [start for hwnd, start in self._silent_windows.items() if could_be(hwnd)]
        if not since:
            return None
        seconds = max(1, round(time.monotonic() - min(since)))
        return AppNotRespondingError(
            f"{friendly_app(self.process_name)} is open but hasn't responded for {seconds} s. "
            "It may be busy or hanging. Check what it's doing, or wait longer with timeout=."
        )

    def closed(self, looked_for: WindowLocator | None = None) -> AppClosedError | None:
        """The error for a window that wasn't found because the application has ended.

        ``None`` while a process of it or a companion runs, or one that it started and that may
        go on with its work (a launcher, an updater).
        """
        __tracebackhide__ = True
        if self.pids or self.companion_pids or self._successors():
            return None
        name = friendly_app(self.process_name)
        ended = "isn't running any more" if self.launched or self._known_pids else "isn't running"
        code = self._popen.poll() if self._popen is not None else None
        described = (looked_for or WindowLocator()).describe()
        return AppClosedError(
            Diagnostic(
                kind="app_not_running",
                message=(
                    f"{name} {ended}. Check whether it was closed or crashed.\nDetails: "
                    + (f"it ended with {_exit_code_text(code)}; " if code is not None else "")
                    + f"looking for {described}"
                ),
                locator=described,
                searched_in=f"Application {self.process_name}",
                match_count=0,
                headline=f"{name} {ended}, so {{target}} can't be found. "
                "Check whether it was closed or crashed.",
                settled_after=_GONE_SECONDS if self.launched else None,
            )
        )

    def _successors(self) -> dict[int, str]:
        """Running processes that the application started and that may carry on for it."""
        __tracebackhide__ = True
        started = win32.started_by(
            self._known_pids | ({self._popen.pid} if self._popen is not None else set()),
            self._launch_time,
        )
        return {pid: name for pid, name in started.items() if name.lower() not in _NOT_SUCCESSORS}

    def _wait_for_window_change(self, deadline: float) -> None:
        __tracebackhide__ = True
        from wintestkit import runtime

        waiter = runtime.inspector_sessions().event_waiter_for_pids(set(self.pids))
        if waiter is None:
            time.sleep(_POLL_INTERVAL)
        else:
            waiter.wait(
                max(0.0, deadline - time.monotonic()),
                fallback=0.5,
                matches=lambda event: event.kind in {"windowOpened", "windowClosed"},
            )

    def main_window(self, timeout: float = 0.0) -> UIAElement:
        """The first unowned top-level ``Window`` in z-order; polls up to ``timeout`` seconds."""
        __tracebackhide__ = True
        deadline = time.monotonic() + timeout
        while True:
            if not self.is_running():
                raise AppNotRunningError(
                    f"{friendly_app(self.process_name)} is not running. "
                    "Start it before looking for its window."
                )
            self.ensure_drivable()
            handles = win32.top_level_windows(set(self.pids))
            self._note_main_window(handles)
            for hwnd in handles:
                if self.new_windows_only and hwnd in self._baseline_windows:
                    continue
                if win32.window_owner(hwnd) != 0:
                    continue
                window = self._answering_window(hwnd)
                if window is None:
                    continue
                try:
                    if window.control_type == "Window":
                        if self._startup_complete:
                            from wintestkit.inspector.probe import current_identity

                            if (
                                not self._inspector_identities
                                or current_identity(window.process_id)
                                not in self._inspector_identities
                            ):
                                self._attach_window(window, time.monotonic() + max(timeout, 10.0))
                        return window
                except UIAError:
                    continue
            if time.monotonic() >= deadline:
                break
            self._wait_for_window_change(deadline)
        silent = self.not_responding(lambda hwnd: win32.window_owner(hwnd) == 0)
        if silent is not None:
            raise silent
        windows = self.top_level_windows()
        raise WindowNotFoundError(diagnose_window(self, WindowLocator(), [], windows))

    def wait_for_exit(self, timeout: float) -> bool:
        """Wait until no process of the application is left; ``False`` on timeout."""
        __tracebackhide__ = True
        deadline = time.monotonic() + timeout
        while self.is_running():
            if self.new_windows_only and not self.top_level_windows():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True

    # -- shutdown -------------------------------------------------------------------------------

    def _refuse_shell(self, action: str, force: bool) -> None:
        """Refuse to close the Windows shell: one process (explorer.exe) owns the desktop, the
        taskbar and every File Explorer window, so closing it would close all of them."""
        __tracebackhide__ = True
        if force or not _same_exe(self.process_name, "explorer.exe"):
            return
        raise ActionError(
            f"Cannot close {friendly_app(self.process_name)} without closing all its windows. "
            "Close the window you opened instead, or pass force=True."
        )

    def close(self, timeout: float = 10.0, *, force: bool = False) -> None:
        """Ask every window to close; force termination only for launched instances.

        Companion processes still running once the application has exited are then asked to close
        too, and killed after ``timeout`` only when the application was launched.

        An application attached to the Windows shell (``explorer.exe``) is refused, because it would
        close every shell window; ``force=True`` closes them all anyway.
        """
        __tracebackhide__ = True
        self._refuse_shell("close", force)
        self.close_web()
        self.detach_inspector()
        windows = self.top_level_windows()
        windows.sort(key=lambda w: 0 if win32.window_owner(w.native_window_handle) else 1)
        for window in windows:
            try:
                patterns.window_close(window)
            except (ActionError, UIAError):
                win32.PostMessageW(window.native_window_handle, win32.WM_CLOSE, 0, 0)
            time.sleep(0.05)
        if not self.wait_for_exit(timeout):
            if self.launched and not self.new_windows_only:
                log.warning("%s did not exit within %.1fs; killing it", self.process_name, timeout)
                self.kill()
            else:
                log.warning("%s did not exit within %.1fs", self.process_name, timeout)
        self._close_companions(timeout)

    def _close_companions(self, timeout: float) -> None:
        """Close the companions left once the application has gone (most exit with it)."""
        __tracebackhide__ = True
        pids = self.companion_pids
        if not pids:
            return
        for hwnd in win32.top_level_windows(set(pids)):
            win32.PostMessageW(hwnd, win32.WM_CLOSE, 0, 0)
        deadline = time.monotonic() + timeout
        while (pids := self.companion_pids) and time.monotonic() < deadline:
            time.sleep(0.05)
        if not pids:
            return
        names = ", ".join(self.companions)
        if self.launched and not self.new_windows_only:
            log.warning("%s did not exit within %.1fs; killing it", names, timeout)
            _kill_processes(pids)
        else:
            log.warning("%s did not exit within %.1fs", names, timeout)

    def request_close(
        self, method: CloseMethod = "wm_close", *, window: BoundWindow | None = None
    ) -> None:
        """Ask the main window to close and return at once, without waiting for the app to exit.

        The main window is the one the application showed first, also when another one is in front
        of it. ``window=main.window`` closes a window of your choice instead.

        ``"wm_close"`` posts ``WM_CLOSE`` to the main window, which works without the window being
        in front. ``"alt_f4"`` activates the window and presses Alt+F4, as a user would; it
        refuses when the window cannot be brought to the foreground, because the keys would go
        elsewhere. The application may answer with a prompt ("save changes?"); see
        :meth:`close_gracefully`.
        """
        __tracebackhide__ = True
        hwnd = self._window_to_close(window)
        log.info("asking %r of %s to close", win32.window_text(hwnd), self.process_name)
        self._post_close(hwnd, method)

    def _post_close(self, hwnd: int, method: CloseMethod) -> None:
        __tracebackhide__ = True
        if method == "wm_close":
            win32.PostMessageW(hwnd, win32.WM_CLOSE, 0, 0)
        elif method == "alt_f4":
            from wintestkit.uia import input as uia_input

            win32.bring_to_foreground(hwnd)
            foreground = win32.GetForegroundWindow()
            if not foreground or win32.window_pid(foreground) not in set(self.pids):
                raise ActionError(
                    f"The main window of {friendly_app(self.process_name)} could not be "
                    "brought to the "
                    "foreground, so Alt+F4 would go to another window. Use method='wm_close'."
                )
            uia_input.press("Alt+F4")
        else:
            raise ValueError(f"unknown close method {method!r}; use 'wm_close' or 'alt_f4'")

    def close_gracefully(
        self,
        *,
        method: CloseMethod = "wm_close",
        window: BoundWindow | None = None,
        on_prompt: Callable[[App], None] | None = None,
        prompt_timeout: float = 3.0,
        exit_timeout: float = 30.0,
        kill: bool = False,
        force: bool = False,
    ) -> CloseOutcome:
        """Close the application the way a user does, answering a prompt it raises, then wait.

        The main window is asked to close (``method`` and ``window``, see :meth:`request_close`);
        the step in the report names it. With
        ``on_prompt``, the call waits up to ``prompt_timeout`` seconds for a window that was not
        there before ("save changes?") and calls ``on_prompt(app)`` once it shows; the callback
        answers it with the usual pages and clicks. Then it waits up to ``exit_timeout`` seconds
        for every process to exit. With ``kill=True`` a process that is still there is killed.

        Returns ``"exited"`` (it closed by itself), ``"killed"`` or ``"running"`` (still there:
        nothing was forced), which a test usually asserts. Unlike :meth:`close` it asks the main
        window only and never force-kills unless told to, whoever launched the app.

        An application attached to the Windows shell (``explorer.exe``) is refused, because it would
        close every shell window; ``force=True`` allows it.
        """
        __tracebackhide__ = True
        from wintestkit import runtime

        self._refuse_shell("close_gracefully", force)
        args = {"method": method, "prompt_timeout": prompt_timeout, "exit_timeout": exit_timeout}
        with runtime.step("app.close", self.process_name, method, args) as record:
            self.close_web()
            hwnd = self._window_to_close(window)
            title = win32.window_text(hwnd)
            if title:
                record.args["window"] = title
            log.info("asking %r of %s to close", title, self.process_name)
            before = set(win32.top_level_windows(set(self.pids)))
            self._post_close(hwnd, method)
            if on_prompt is not None:
                prompted = self._wait_for_prompt(before, prompt_timeout)
                record.args["prompt"] = prompted
                if prompted:
                    on_prompt(self)
            outcome: CloseOutcome = "exited"
            if not self.wait_for_exit(exit_timeout):
                outcome = "running"
                if kill and not self.new_windows_only:
                    self.kill()
                    outcome = "killed" if not self.is_running() else "running"
            record.args["outcome"] = outcome
            if outcome != "running":
                self.detach_inspector()
            return outcome

    def _wait_for_prompt(self, before: set[int], timeout: float) -> bool:
        """Wait up to ``timeout`` seconds for a window that was not open before; ``False`` if the
        application exits or none shows."""
        __tracebackhide__ = True
        deadline = time.monotonic() + timeout
        while self.is_running():
            if set(win32.top_level_windows(set(self.pids))) - before:
                return True
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        return False

    def attach_inspector(self, timeout: float | None = None) -> None:
        """Connect the inspector to the application now.

        Tests need this only with ``inspector.attach: manual``; the other modes connect by
        themselves. Waits up to ``timeout`` seconds (default: ``inspector.attach_timeout``). The
        connection ends when the application closes, or with :meth:`detach_inspector`.
        """
        __tracebackhide__ = True
        from wintestkit import runtime
        from wintestkit.inspector.probe import current_identity

        if timeout is None:
            timeout = runtime.get_config().inspector.attach_timeout
        with runtime.step("app.attach_inspector", friendly_app(self.process_name), ""):
            deadline = time.monotonic() + timeout
            window = self.main_window(timeout=timeout)
            identity = current_identity(window.process_id)
            runtime.attach_managed(
                identity, deadline=deadline, target_hwnd=window.native_window_handle
            )
            self._inspector_identities.add(identity)

    def detach_inspector(self) -> None:
        """Release inspector sessions without closing the application."""
        __tracebackhide__ = True
        from wintestkit import runtime

        runtime.detach_inspector_pids(
            set(self.pids)
            | self._known_pids
            | set(self.companion_pids)
            | self._known_companion_pids
        )
        for identity in self._inspector_identities:
            runtime.detach_inspector(identity)
        self._inspector_identities.clear()

    def kill(self) -> None:
        """Forcefully terminate every process of the application (and their children).

        Every process of the exe name, whoever started it, so it also stops a helper that a test
        attached to by name (``finders.process("helper.exe").kill()``). Companion processes are
        killed too, except copies that were running before a launch.
        """
        __tracebackhide__ = True
        if self.new_windows_only:
            raise ActionError(
                f"Can't force-close {friendly_app(self.process_name)} "
                f"because the test only owns its new windows. "
                "Close those windows instead."
            )
        pids = self.pids
        _kill_processes([*pids, *self.companion_pids])
        self.wait_for_exit(5.0)
        if self._popen is not None:
            self._popen.poll()
        if pids and self.is_running():
            self.ensure_drivable()  # a refused kill of an elevated process says why
        self.close_web()
        self.detach_inspector()

    def __enter__(self) -> App:
        __tracebackhide__ = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        __tracebackhide__ = True
        if self.launched:
            if _same_exe(self.process_name, "explorer.exe"):
                log.warning("%s is the Windows shell; leaving its windows open", self.process_name)
                self.detach_inspector()
                return
            self.close()

    # -- internals ------------------------------------------------------------------------------

    def _wait_for_startup(
        self, startup_timeout: float, progress: Callable[[str], None] | None = None
    ) -> None:
        __tracebackhide__ = True
        assert self._popen is not None
        deadline = time.monotonic() + startup_timeout
        self._wait_for_input_idle(self._popen.pid, min(10.0, startup_timeout))
        if progress is not None:
            progress("window")
        seen_windows: dict[int, tuple[str, str]] = {}
        failed_since: float | None = None
        while True:
            exited = self._popen.poll() is not None
            new_pids: set[int] = set()
            if exited and not self.new_windows_only:
                new_pids = (
                    set(win32.pids_by_name(self.process_name)) - self._baseline - self._peer_pids()
                )
                if new_pids:
                    self._by_name = True
            if not self.new_windows_only and self._baseline:
                current_pids = set(self.pids)
                if not current_pids or not win32.top_level_windows(current_pids):
                    for hwnd in win32.top_level_windows(set(self._baseline)):
                        if hwnd not in self._baseline_windows:
                            self._pinned_pid = win32.window_pid(hwnd)
                            self._by_name = False
                            self.new_windows_only = True
                            break
            try:
                window = self.main_window()
                self._attach_window(window, deadline)
                return
            except AppNotRunningError:
                pass
            except (WindowNotFoundError, AppNotRespondingError):
                pass
            if exited and not new_pids and not self.new_windows_only and self._pinned_pid is None:
                names = dict(win32.list_processes())
                candidates: dict[int, list[tuple[str, str]]] = {}
                for hwnd in win32.top_level_windows():
                    if hwnd in self._baseline_windows:
                        continue
                    pid = win32.window_pid(hwnd)
                    name = names.get(pid, f"PID {pid}")
                    title = win32.window_text(hwnd)
                    seen_windows[hwnd] = (name, title)
                    started = win32.process_creation_time(pid)
                    if pid in names and started is not None and started > self._launch_time:
                        candidates.setdefault(pid, []).append((name, title))
                if len(candidates) > 1:
                    details = ", ".join(
                        f"{name} (pid {pid}, {title!r})"
                        for pid, windows in candidates.items()
                        for name, title in windows
                    )
                    raise AppError(
                        f"Found multiple apps with new windows for "
                        f"{friendly_app(self.process_name)}. Set app.process to choose one.\n"
                        f"Details: {details}."
                    )
                if candidates:
                    pid = next(iter(candidates))
                    self.process_name = names[pid]
                    self._pinned_pid = pid
                    self._by_name = False
                    continue
            code = self._popen.poll()
            if code and not new_pids and self._failed_at_once():
                failed_since = failed_since or time.monotonic()
                if time.monotonic() - failed_since >= _FAILED_START_SECONDS:
                    raise AppError(
                        f"{friendly_app(self.process_name)} closed right after it started. "
                        "Start it by hand to see why.\n"
                        f"Details: {_exit_code_text(code)}."
                    )
            else:
                failed_since = None
            if time.monotonic() >= deadline:
                if exited:
                    details = (
                        ", ".join(f"{name} ({title!r})" for name, title in seen_windows.values())
                        or "none"
                    )
                    raise AppError(
                        f"{friendly_app(self.process_name)} closed without showing "
                        f"a window. Check that it opens on its own. If another process shows "
                        f"its window, set app.process to that process.\n"
                        f"Details: waited {startup_timeout:g}s; new windows: {details}."
                    )
                raise AppError(
                    f"{friendly_app(self.process_name)} did not show a window. "
                    f"Check that the app started successfully.\n"
                    f"Details: waited {startup_timeout:g}s."
                )
            self._wait_for_window_change(deadline)

    def _failed_at_once(self) -> bool:
        """Whether nothing is left of a launch: no copy of the application that ran before it and
        may open its window, no program that it started and none of its companions."""
        __tracebackhide__ = True
        return not (
            self.new_windows_only
            or self._pinned_pid is not None
            or self._baseline
            or self.companion_pids
            or self._successors()
        )

    def _attach_window(self, window: UIAElement, deadline: float) -> None:
        __tracebackhide__ = True
        from wintestkit import runtime

        identity = runtime.attach_on_launch(window, deadline=deadline)
        self._startup_complete = True
        if identity is not None:
            for old in self._inspector_identities - {identity}:
                runtime.detach_inspector(old)
            self._inspector_identities = {identity}

    @staticmethod
    def _wait_for_input_idle(pid: int, timeout: float) -> None:
        __tracebackhide__ = True
        access = win32.PROCESS_QUERY_LIMITED_INFORMATION | win32.SYNCHRONIZE | 0x0400
        handle: Any = win32.OpenProcess(access, False, pid)
        if not handle:
            return
        try:
            win32.WaitForInputIdle(
                handle, int(timeout * 1000)
            )  # fails harmlessly for non-GUI launchers
        finally:
            win32.CloseHandle(handle)


class Apps:
    """The applications a test starts or attaches to besides the main one, released together.

    Use it through the ``apps`` fixture, or as a context manager: everything launched through it is
    closed (and killed when it will not close) and everything attached is released, last first,
    when the test ends. Each application has its own pages and inspector sessions::

        def test_two_apps(app, apps):
            helper = apps.launch(HELPER_EXE, args=["--port", "9"])
            viewer = apps.attach("explorer.exe")
            main = MainPage(app)
            tool = ToolPage(helper)
    """

    def __init__(self, close_timeout: float = 10.0) -> None:
        __tracebackhide__ = True
        self.close_timeout = close_timeout
        self._apps: list[App] = []

    def launch(
        self,
        path: str | Path,
        args: Sequence[str] = (),
        *,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        process: str | None = None,
        startup_timeout: float = 30.0,
        owned_only: bool = True,
        elevated: bool | None = None,
        webview_debug_port: int | None = None,
        companions: Sequence[str] = (),
    ) -> App:
        """:meth:`App.launch` as a report step. ``owned_only`` defaults to ``True`` so that two
        launches of the same exe (with different ``args``) never see each other's processes."""
        __tracebackhide__ = True
        from wintestkit import runtime

        with runtime.step("app.start", process or Path(path).name, str(path)):
            app = App.launch(
                path,
                args,
                cwd=cwd,
                env=env,
                process=process,
                startup_timeout=startup_timeout,
                owned_only=owned_only,
                elevated=elevated,
                webview_debug_port=webview_debug_port,
                companions=companions,
            )
        self._apps.append(app)
        return app

    def attach(
        self, process: str | None = None, pid: int | None = None, *, companions: Sequence[str] = ()
    ) -> App:
        """:meth:`App.attach` as a report step; the application is only released at the end."""
        __tracebackhide__ = True
        from wintestkit import runtime

        with runtime.step("app.attach", process or f"pid {pid}", process or ""):
            app = App.attach(process=process, pid=pid, companions=companions)
        self._apps.append(app)
        return app

    def close_all(self) -> None:
        """Close what was launched, release what was attached; every one is tried, the first
        failure is raised at the end."""
        __tracebackhide__ = True
        failure: BaseException | None = None
        while self._apps:
            app = self._apps.pop()
            try:
                if app.launched:
                    app.close(timeout=self.close_timeout)
                else:
                    app.close_web()
                    app.detach_inspector()
            except Exception as exc:
                log.warning("could not close %s: %s", app.process_name, exc)
                failure = failure or exc
        if failure is not None:
            raise failure

    def __enter__(self) -> Apps:
        __tracebackhide__ = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        __tracebackhide__ = True
        self.close_all()
