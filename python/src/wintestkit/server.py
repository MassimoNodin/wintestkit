"""Newline-delimited JSON-RPC for the editor, with serialized UI Automation requests."""

from __future__ import annotations

import base64
import binascii
import contextlib
import dataclasses
import hmac
import json
import logging
import math
import ntpath
import os
import platform
import queue
import re
import secrets
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Generator, Iterable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, cast

from wintestkit import __version__
from wintestkit.config import exe_name, load_config, sync_object_previews_ignore
from wintestkit.engine.parent_boxes import Member, ParentBoxes
from wintestkit.errors import (
    AppError,
    AppNotRunningError,
    ConfigError,
    ElevationError,
    EnvironmentNotReadyError,
    WtkError,
)
from wintestkit.page_boxes import PageBoxes
from wintestkit.protocol import PROTOCOL_VERSION

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.backends.element import TargetElement, WpfElement
    from wintestkit.config import WtkConfig
    from wintestkit.coverage import Coverage
    from wintestkit.engine.box_layout import Box
    from wintestkit.engine.spy import SpySession
    from wintestkit.inspector.client import InspectorClient
    from wintestkit.inspector.models import ObjectRef, ProcessFacts, ProcessIdentity
    from wintestkit.inspector.paths import PathSegment
    from wintestkit.targets import ModuleLoader
    from wintestkit.uia.element import ElementInfo, Rect, UIAElement
    from wintestkit.uia.native_window import NativeWindowReader

log = logging.getLogger("wintestkit.server")

#: How many matches of one ambiguous element the editor's comparison can ask for.
MAX_LISTED_MATCHES = 100
_PARAMS: dict[str, tuple[set[str], set[str]]] = {
    "initialize": ({"root"}, set()),
    "shutdown": (set(), set()),
    "discover": (set(), {"overrides"}),
    "app.status": (set(), set()),
    "app.launch": (set(), {"elevated"}),
    "app.close": (set(), set()),
    "app.processes": (set(), {"background"}),
    "element.highlight": ({"file", "qualname"}, {"durationMs"}),
    "element.check": ({"file", "qualname"}, {"maxMatches"}),
    "element.locate": ({"file", "qualname"}, {"tree"}),
    "page.check": ({"file", "page"}, set()),
    "page.presence": ({"pages"}, set()),
    "flow.run": ({"file", "name"}, {"arguments"}),
    "inspect.roots": (set(), {"includeOtherApps", "foregroundForProcessId"}),
    "inspect.refresh": (set(), {"includeOtherApps", "foregroundForProcessId"}),
    "inspect.managed.identify": ({"nodeId"}, set()),
    "inspect.managed.attach": ({"process"}, {"hostCapability"}),
    "inspect.managed.spySelect": ({"hostCapability"}, {"sessionId", "nodeId"}),
    "inspect.managed.spyPrepareInvoke": (
        {"hostCapability", "sessionId", "objectId", "generation", "memberKey", "arguments"},
        set(),
    ),
    "inspect.managed.spyInvoke": ({"hostCapability", "ticket"}, set()),
    "inspect.managed.status": ({"process"}, set()),
    "inspect.managed.detach": ({"sessionId"}, set()),
    "inspect.managed.keepalive": ({"sessionId"}, set()),
    "inspect.managed.resolve": ({"sessionId", "nodeId"}, set()),
    "inspect.managed.roots": ({"sessionId"}, {"pageSize", "pageToken"}),
    "inspect.managed.children": (
        {"sessionId", "objectId", "generation", "tree"},
        {"pageSize", "pageToken"},
    ),
    "inspect.managed.members": ({"sessionId", "objectId", "generation"}, {"pageSize", "pageToken"}),
    "inspect.managed.items": ({"sessionId", "objectId", "generation"}, {"pageSize", "pageToken"}),
    "inspect.managed.styling": ({"sessionId", "objectId", "generation"}, set()),
    "inspect.managed.resource": (
        {"sessionId", "objectId", "generation", "scope", "key", "keyKind"},
        {"index"},
    ),
    "inspect.managed.events": ({"sessionId", "objectId", "generation"}, {"pageSize", "pageToken"}),
    "inspect.managed.spyMethods": (
        {"sessionId", "objectId", "generation"},
        {"pageSize", "pageToken"},
    ),
    "inspect.managed.read": ({"sessionId", "objectId", "generation", "paths"}, set()),
    "inspect.managed.spyRead": ({"sessionId", "objectId", "generation", "paths"}, set()),
    "inspect.managed.bindings": ({"sessionId", "objectId", "generation", "memberKeys"}, set()),
    "inspect.managed.release": ({"sessionId", "objectIds"}, set()),
    "inspect.children": ({"nodeId"}, {"tree", "pageSize", "pageToken"}),
    "inspect.search": ({"nodeId", "text"}, {"tree"}),
    "inspect.properties": ({"nodeId"}, {"full", "includeAncestors", "include"}),
    "inspect.helper": ({"nodeId", "name", "arguments"}, set()),
    "inspect.highlight": ({"nodeId"}, {"durationMs", "bringToFront"}),
    "inspect.showParents": ({"nodeId"}, set()),
    "inspect.hideParents": (set(), set()),
    "inspect.emphasizeParent": (set(), {"nodeId"}),
    "inspect.showPageBoxes": (set(), {"foregroundForProcessId", "tree", "color"}),
    "inspect.colorPageBoxes": ({"color"}, set()),
    "inspect.hidePageBoxes": (set(), set()),
    "inspect.preview": ({"nodeId"}, set()),
    "inspect.actions": ({"nodeId"}, set()),
    "inspect.act": ({"nodeId", "action", "arguments"}, set()),
    "suggest.locator": ({"nodeId"}, set()),
    "inspect.definitions": ({"nodeId"}, set()),
    "inspect.coverage": ({"nodeIds"}, set()),
    "inspect.sessions": ({"processIds"}, set()),
    "spy.start": (set(), {"sessionId", "foregroundForProcessId", "tree", "includeOtherApps"}),
    "spy.repick": ({"x", "y"}, {"tree"}),
    "spy.stop": (set(), set()),
}


#: They take a turn when they arrive, so that hiding in the meantime counts.
_BOXES_METHODS = frozenset({"inspect.showParents", "inspect.showPageBoxes"})

MAX_COVERAGE_NODES = 500
MAX_PRESENCE_PAGES = 50
MAX_SESSION_PROCESSES = 500
MAX_INCLUDED_PROPERTIES = 64

# The automatic Properties read: each getter gets 250 ms, one request gets 2 s.
SPY_GETTER_LIMIT = 0.25
SPY_READ_BUDGET = 2.0
UIA_PROPERTIES_BUDGET = 2.0
#: What an object without a text of its own reports as its name: the .NET type of its content.
_TYPE_NAME = re.compile(r"(?:[A-Za-z_]\w*\.){2,}[A-Z]\w*(?::.*)?", re.DOTALL)
_UIA_TOO_SLOW = "Not read: UI Automation was too slow"
_UIA_RELATIONSHIPS = frozenset(
    {
        "LabeledBy",
        "SelectionSelection",
        "GridItemContainingGrid",
        "SelectionItemSelectionContainer",
        "TableRowHeaders",
        "TableColumnHeaders",
        "TableItemRowHeaderItems",
        "TableItemColumnHeaderItems",
        "LegacyIAccessibleSelection",
        "ControllerFor",
        "DescribedBy",
        "FlowsTo",
    }
)
_uia_reads_lock = threading.Condition()
_uia_reads: set[int] = set()


def _full_uia_properties(
    process_id: int,
    get_peer: Callable[[], Any],
    names: list[str],
    *,
    protect_password: bool = False,
    password_type: bool = False,
    patterns: list[str] | None = None,
) -> tuple[dict[str, str], list[dict[str, Any]], bool]:
    """Read on an MTA worker; a stalled provider cannot hold the caller or spawn more workers."""
    import comtypes  # type: ignore[import-untyped]

    from wintestkit.uia.constants import PATTERN_IDS, PROPERTY_IDS
    from wintestkit.uia.element import inspection_property

    names = list(dict.fromkeys(name for name in names if name in PROPERTY_IDS))
    lock = threading.Lock()
    done = threading.Event()
    descriptions: dict[str, dict[str, Any]] = {}
    password = [protect_password]
    peer_missing = [False]
    successful: set[str] = set()
    pattern_results: list[str] = []
    patterns_complete = [patterns is None]
    deadline = time.monotonic() + UIA_PROPERTIES_BUDGET

    def sensitive(name: str) -> bool:
        return "value" in name.lower() or name in ("Name", "HelpText")

    def read_patterns(peer: Any) -> None:
        for name, ident in PATTERN_IDS.items():
            if time.monotonic() >= deadline:
                return
            try:
                pattern = peer.raw.GetCurrentPattern(ident)
            except comtypes.COMError:
                continue
            if pattern:
                with lock:
                    pattern_results.append(name)
        with lock:
            patterns_complete[0] = True

    def work() -> None:
        try:
            from wintestkit.uia.com import ensure_com_initialized
            from wintestkit.uia.element import inspection_deadline

            ensure_com_initialized()
            inspection_deadline.value = deadline
            try:
                peer = get_peer()
            except Exception:
                peer_missing[0] = True
                return
            if time.monotonic() >= deadline:
                return
            if protect_password:
                try:
                    password[0] = bool(peer.get_property("IsPassword")) or password_type
                except Exception:
                    password[0] = True
            for name in sorted(names, key=lambda n: n in _UIA_RELATIONSHIPS):
                if name == "LegacyIAccessibleSelection":
                    continue
                if name in _UIA_RELATIONSHIPS and patterns is not None and not patterns_complete[0]:
                    read_patterns(peer)
                if time.monotonic() >= deadline:
                    break
                if password[0] and sensitive(name):
                    continue
                succeeded = False
                try:
                    description = inspection_property(name, peer.get_property(name))
                    succeeded = True
                except Exception as exc:
                    description = {
                        "name": name,
                        "typeName": "UIA",
                        "kind": "unavailable",
                        "status": str(exc)[:512],
                    }
                with lock:
                    descriptions[name] = description
                    if succeeded:
                        successful.add(name)
            if patterns is not None and not patterns_complete[0] and time.monotonic() < deadline:
                read_patterns(peer)
        except Exception:
            log.debug("UIA properties worker failed", exc_info=True)
        finally:
            with _uia_reads_lock:
                _uia_reads.discard(process_id)
                _uia_reads_lock.notify_all()
            done.set()

    with _uia_reads_lock:
        while process_id in _uia_reads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _uia_reads_lock.wait(remaining)
        start = process_id not in _uia_reads and time.monotonic() < deadline
        if start:
            _uia_reads.add(process_id)
    if start:
        threading.Thread(target=work, name="wtk-uia-properties", daemon=True).start()
        done.wait(max(0.0, deadline - time.monotonic()))
    with lock:
        snapshot = dict(descriptions)
        hidden = password[0]
        completed = set(successful)
        if patterns is not None:
            patterns.extend(pattern_results)
        patterns_read = patterns_complete[0]
    snapshot["LegacyIAccessibleSelection"] = {
        "name": "LegacyIAccessibleSelection",
        "typeName": "UIA",
        "kind": "unavailable",
        "status": "Not read: this property can block the application",
    }
    inspection = [
        snapshot.get(
            name, {"name": name, "typeName": "UIA", "kind": "unavailable", "status": _UIA_TOO_SLOW}
        )
        for name in names
        if not (hidden and sensitive(name))
    ]
    properties = {
        item["name"]: _summarize(item) for item in inspection if item["name"] in completed
    }
    if not patterns_read:
        inspection.append(
            {"name": "Patterns", "typeName": "UIA", "kind": "unavailable", "status": _UIA_TOO_SLOW}
        )
    return properties, inspection, peer_missing[0]


# Requests that wait on the inspected application's UI thread. They run on a small worker pool so
# that a long read never holds up the short requests (picker, roots, coverage, keepalive) the
# single ordered worker answers.
_APPLICATION_READS = frozenset(
    {
        "inspect.managed.read",
        "inspect.managed.spyRead",
        "inspect.managed.members",
        "inspect.managed.items",
        "inspect.managed.styling",
        "inspect.managed.resource",
        "inspect.managed.events",
        "inspect.managed.children",
        "inspect.managed.bindings",
        "inspect.managed.spyMethods",
        "inspect.search",
    }
)
_READ_WORKERS = 4
_MAX_QUEUED_INSPECTIONS = 128
_APPLICATION_SLOW = frozenset({"timeout", "dispatcherUnavailable", "busy"})
# Changing which processes are attached is the only managed work that is serialized.
_MANAGED_LIFECYCLE = frozenset(
    {"inspect.managed.attach", "inspect.managed.status", "inspect.managed.detach"}
)

#: Reads of process state that never wait for the application or for other requests.
_STATUS_READS = frozenset({"app.status", "inspect.sessions"})

# Windows that XAML apps (UWP, WinUI) create to show a popup: they turn visible while a tooltip,
# menu or flyout is open and hidden again afterwards, so they come and go in the roots list.
POPUP_SURFACE_CLASSES = frozenset(
    {"Xaml_WindowedPopupClass", "Microsoft.UI.Content.PopupWindowSiteBridge"}
)


_UIA_FRAMEWORKS = {"WPF": "wpf", "WinForm": "winforms", "WinForms": "winforms"}
_SUPPORTED_RUNTIMES = frozenset({"net48", "net8", "net10"})


def _ref_source(ref: Any) -> str:
    """The managed UI framework of an agent object: ``wpf`` or ``winforms``."""
    return "winforms" if ref.is_winforms else "wpf"


def _managed_node_id(ref: Any) -> str:
    """The node id of an agent object; the prefix tells WPF and WinForms objects apart."""
    return f"{_ref_source(ref)}:" + json.dumps(
        [ref.session_id, ref.object_id, ref.generation], separators=(",", ":")
    )


def _property_text(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _summarize(description: dict[str, Any]) -> str:
    """One line for a described property, as the flat property map shows it."""
    children = cast("list[dict[str, Any]]", description.get("children", []))
    if description["kind"] == "array" and children:
        if all(child["kind"] == "scalar" for child in children):
            return ", ".join(_property_text(child.get("value")) for child in children)
        return f"{len(children)} items"
    if description["kind"] == "object" and children:
        named = {child["name"]: child.get("value") for child in children}
        label = " ".join(
            part
            for part in (
                named.get("ControlType"),
                f'"{named["Name"]}"' if named.get("Name") else None,
            )
            if part
        )
        return label or "element"
    return _property_text(description.get("value", description.get("status", "")))


def _is_popup_surface(window: UIAElement) -> bool:
    try:
        return window.class_name in POPUP_SURFACE_CLASSES
    except Exception:
        return False  # the window closed while reading it; registering it reports the failure


def _spy_invocation_error(exc: WtkError) -> str:
    from wintestkit.errors import InspectorError

    if isinstance(exc, InspectorError):
        audit: object = exc.details.get("audit")
        reason = cast("dict[str, object]", audit).get("reason") if isinstance(audit, dict) else None
        message = exc.details.get("invocationMessage")
        if reason in {"invocationFailed", "unsupported"} and isinstance(message, str) and message:
            return message[:1024]
        if exc.code == "writeRateExceeded":
            return "Too many calls; wait a moment."
        if exc.code == "timeout" or reason == "timeout":
            return "The call did not finish in time."
        return {
            "writeDenied": "The call was denied.",
            "invalidParams": "The call arguments are invalid.",
            "busy": "The inspector is busy; try again.",
        }.get(exc.code, str(exc))
    return "The inspector could not complete the call."


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        technical = message
        friendly: tuple[str, str, list[str]] | None = None
        if message.startswith("unknown node id"):
            friendly = (
                "This element changed since the tree was loaded.",
                "Refresh the Spy tree.",
                ["refresh"],
            )
        elif message in {"Spy selection unavailable", "Spy ticket unavailable"}:
            friendly = ("The Spy selection changed.", "Pick the element again.", ["pickAgain"])
        elif message == "No element at the requested screen point":
            friendly = ("There's no element at that spot.", "Pick another spot.", ["pickAgain"])
        elif message == "Locator suggestions are not available for WinForms yet":
            friendly = (
                "WinForms elements don't get suggested locators yet.",
                "Choose another element.",
                ["pickAgain"],
            )
        elif message == "some elements are unavailable":
            friendly = (
                "Some elements are no longer available.",
                "Refresh the Spy tree.",
                ["refresh"],
            )
        elif message == "This helper needs a WPF object.":
            friendly = ("This works only on WPF elements.", "Choose a WPF element.", ["pickAgain"])
        elif code in {-32600, -32601, -32602} and data is None:
            friendly = (
                "Something went wrong inside WinTestKit.",
                "Save diagnostics and report it.",
                ["saveDiagnostics", "details"],
            )
        if friendly is not None:
            title, next_step, actions = friendly
            message = title
            original_data: dict[str, Any] = (
                cast("dict[str, Any]", data) if isinstance(data, dict) else {}
            )
            data = {
                **original_data,
                "code": "requestFailed",
                "title": title,
                "nextStep": next_step,
                "actions": actions,
                "details": {"technical": technical},
            }
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


@dataclasses.dataclass
class _SpyTarget:
    element: Any
    node: dict[str, Any] | None = None
    extra: dict[str, Any] = dataclasses.field(default_factory=lambda: dict[str, Any]())

    @property
    def rect(self) -> Any:
        return self.element.rect

    def same_as(self, other: Any) -> bool:
        if not isinstance(other, _SpyTarget) or self.extra != other.extra:
            return False
        if self.node is not None or other.node is not None:
            return (
                self.node is not None
                and other.node is not None
                and self.node["nodeId"] == other.node["nodeId"]
            )
        return bool(self.element.same_as(other.element))


class _AppProcesses:
    """The picker's filter while the Spy shows only the selected app: its processes and its
    companions' (``app.companions``), and no others.

    The processes are read again, at most once a second, when an unknown one is asked about, so
    an app that restarts or starts while the picker runs (or a companion it opens) can be picked
    without restarting the picker. Only the picker's worker thread calls it.
    """

    REREAD_SECONDS = 1.0

    def __init__(
        self, app: App | None, process_name: str | None, companions: tuple[str, ...] = ()
    ) -> None:
        self._app = app
        self._process_name = process_name
        self._companions = companions
        self._running = False
        self._pids = self._group(app)
        self._read = time.monotonic()

    @property
    def running(self) -> bool:
        """Whether the selected app had a process when last read."""
        return self._running

    def _group(self, app: App | None) -> frozenset[int]:
        own = app.pids if app is not None else []
        self._running = bool(own)
        return frozenset([*own, *app.companion_pids]) if app is not None and own else frozenset()

    def __call__(self, pid: int) -> bool:
        if pid in self._pids:
            return True
        now = time.monotonic()
        if now - self._read >= self.REREAD_SECONDS:
            self._read = now
            self._pids = self._current()
        return pid in self._pids

    def _current(self) -> frozenset[int]:
        from wintestkit.app import App

        app = self._app if self._app is not None and self._app.is_running() else None
        if app is None and self._process_name:
            with contextlib.suppress(AppNotRunningError):
                app = App.attach(process=self._process_name, companions=self._companions)
        self._app = app
        return self._group(app)


def _invalid_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON constant: {value}")


class _LogForwarder(logging.Handler):
    def __init__(self, server: Server) -> None:
        super().__init__(logging.getLogger("wintestkit").getEffectiveLevel())
        self.server = server

    def emit(self, record: logging.LogRecord) -> None:
        self.server.notify(
            "log", {"level": record.levelname.lower(), "message": record.getMessage()}
        )


class Server:
    def __init__(self, output: BinaryIO, *, spy_host_capability: str | None = None) -> None:
        self.output = output
        self._spy_host_capability: bytes | None = None
        if spy_host_capability is not None:
            try:
                decoded = base64.b64decode(spy_host_capability, validate=True)
                if (
                    len(decoded) != 32
                    or base64.b64encode(decoded).decode("ascii") != spy_host_capability
                ):
                    raise ValueError("invalid capability")
                self._spy_host_capability = decoded
            except (ValueError, binascii.Error):
                raise ValueError("invalid Spy host capability") from None
        self.cfg: WtkConfig | None = None
        self.loader: ModuleLoader | None = None
        self.app: App | None = None
        # Ownership is deliberately independent of the configured launch mode. The server can
        # attach to a process it did not start.
        self._owned_app_pids: set[int] | None = None
        self._app_state_lock = threading.Lock()
        self._owned_app_identities: set[ProcessIdentity] = set()
        self.nodes: OrderedDict[str, TargetElement] = OrderedDict()
        self._wpf_windows: set[str] = set()
        self._root_cache: dict[int, dict[str, Any]] = {}
        self.node_infos: dict[str, ElementInfo] = {}
        self._wpf_parents: dict[str, str] = {}
        self._wpf_descriptions: dict[str, dict[str, Any]] = {}
        self._wpf_text: dict[str, str | None] = {}
        # The tree the Spy last asked for: ``objects`` hides template parts, ``visual`` shows them.
        self._spy_tree = "visual"
        # Whether the agent can show a WinForms process's tree, by process id, for one refresh.
        self._winforms_support: dict[int, bool] = {}
        self.coverage: Coverage | None = None
        # Reads the HWND facts of selected nodes; tests substitute a fake backend.
        self.window_reader: NativeWindowReader | None = None
        self.spy: SpySession | None = None
        self._parent_boxes = ParentBoxes()
        self._page_boxes = PageBoxes()
        #: The editor's window, which a Ctrl+Click on a page box brings to the front.
        self._host_window: int | None = None
        self._write_lock = threading.Lock()
        self._node_lock = threading.Lock()
        self._spy_lock = threading.RLock()
        self._stopping = threading.Event()
        # Per thread: set once every caller of the request being handled has cancelled it.
        self._request_scope = threading.local()
        self._spy_epoch = 0
        self._managed_lock = threading.RLock()
        self._managed_rpc_lock = threading.RLock()
        self._managed_clients: dict[str, InspectorClient] = {}
        self._managed_objects: dict[str, dict[str, int]] = {}
        # The hand-outs behind managed_objects: the references the VS Code spy was given. They
        # keep the agent's counted hand-outs alive until the spy releases them (or refreshes).
        self._managed_holds: dict[str, dict[str, list[ObjectRef]]] = {}
        self._spy_selection: tuple[InspectorClient, ObjectRef] | None = None
        self._spy_retained_node: TargetElement | None = None
        self._spy_ticket: (
            tuple[str, float, InspectorClient, ObjectRef, str, list[dict[str, object]]] | None
        ) = None

    def _clear_managed_spy(self) -> None:
        with self._managed_lock:
            self._spy_selection = None
            self._spy_retained_node = None
            self._spy_ticket = None

    def _verify_spy_host(self, value: Any) -> None:
        try:
            if not isinstance(value, str):
                raise ValueError
            decoded = base64.b64decode(value, validate=True)
            if len(decoded) != 32 or base64.b64encode(decoded).decode("ascii") != value:
                raise ValueError
        except (ValueError, binascii.Error):
            raise RpcError(-32000, "Spy host access denied") from None
        if self._spy_host_capability is None or not hmac.compare_digest(
            self._spy_host_capability, decoded
        ):
            raise RpcError(-32000, "Spy host access denied")

    def _write(self, message: dict[str, Any]) -> None:
        encoded = (json.dumps(message, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        with self._write_lock:
            self.output.write(encoded)
            self.output.flush()

    def _highlight_color(self) -> str:
        """The colour every outline uses: on screen, in Spy and in previews."""
        return self.cfg.highlight_color if self.cfg is not None else "#FF0000"

    def notify(self, method: str, params: dict[str, Any]) -> None:
        if not self._stopping.is_set():
            self._write({"jsonrpc": "2.0", "method": method, "params": params})

    def _error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        error: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        self._write({"jsonrpc": "2.0", "id": request_id, "error": error})

    def _params(self, method: str, params: Any) -> dict[str, Any]:
        if method not in _PARAMS:
            raise RpcError(-32601, "method not found")
        required, optional = _PARAMS[method]
        if not isinstance(params, dict):
            raise RpcError(-32602, "invalid params")
        params = cast("dict[str, Any]", params)
        if method in {
            "inspect.managed.spySelect",
            "inspect.managed.spyPrepareInvoke",
            "inspect.managed.spyInvoke",
        } or (method == "inspect.managed.attach" and "hostCapability" in params):
            self._verify_spy_host(params.get("hostCapability"))
            if method == "inspect.managed.spySelect":
                self._clear_managed_spy()
        if not required <= params.keys() or params.keys() - required - optional:
            raise RpcError(-32602, "invalid params")
        if method.startswith("inspect.managed.") or method == "inspect.children":
            self._managed_params(params)
            if method == "inspect.managed.spySelect" and (
                ("sessionId" in params) != ("nodeId" in params)
            ):
                raise RpcError(-32602, "invalid managed parameters")
            if (
                method == "inspect.children"
                and "tree" not in params
                and ("pageSize" in params or "pageToken" in params)
            ):
                raise RpcError(-32602, "paging requires tree")
            return params
        for key, value in params.items():
            if key in ("x", "y") and method == "spy.repick":
                if type(value) is not int:
                    raise RpcError(-32602, f"{key} must be an integer")
            elif key == "durationMs":
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int | float)
                    or not math.isfinite(value)
                    or value < 0
                ):
                    raise RpcError(-32602, "durationMs must be a finite nonnegative number")
            elif key == "maxMatches":
                if type(value) is not int or not 1 <= value <= MAX_LISTED_MATCHES:
                    raise RpcError(-32602, f"maxMatches must be 1 to {MAX_LISTED_MATCHES}")
            elif key == "foregroundForProcessId":
                if type(value) is not int or value <= 0:
                    raise RpcError(-32602, "foregroundForProcessId must be a positive integer")
            elif key in (
                "full",
                "includeAncestors",
                "includeOtherApps",
                "bringToFront",
                "background",
                "elevated",
            ):
                if not isinstance(value, bool):
                    raise RpcError(-32602, f"{key} must be a boolean")
            elif key == "tree":
                if value not in ("visual", "logical", "objects"):
                    raise RpcError(-32602, "tree must be visual, logical or objects")
            elif key == "nodeIds":
                if (
                    not isinstance(value, list)
                    or len(cast("list[Any]", value)) > MAX_COVERAGE_NODES
                    or any(
                        not isinstance(item, str) or not item for item in cast("list[Any]", value)
                    )
                ):
                    raise RpcError(
                        -32602, f"nodeIds must list at most {MAX_COVERAGE_NODES} nonempty strings"
                    )
            elif key == "processIds":
                if (
                    not isinstance(value, list)
                    or len(cast("list[Any]", value)) > MAX_SESSION_PROCESSES
                    or any(type(item) is not int or item < 1 for item in cast("list[Any]", value))
                ):
                    raise RpcError(
                        -32602,
                        f"processIds must list at most {MAX_SESSION_PROCESSES} positive integers",
                    )
            elif key == "pages":
                if (
                    not isinstance(value, list)
                    or not 0 < len(cast("list[Any]", value)) <= MAX_PRESENCE_PAGES
                    or any(
                        not isinstance(item, dict)
                        or set(cast("dict[str, Any]", item)) != {"file", "page"}
                        or any(
                            not isinstance(text, str) or not text
                            for text in cast("dict[str, Any]", item).values()
                        )
                        for item in cast("list[Any]", value)
                    )
                ):
                    raise RpcError(
                        -32602,
                        f"pages must list 1 to {MAX_PRESENCE_PAGES} objects with a file and a page",
                    )
            elif key == "include":
                if (
                    not isinstance(value, list)
                    or len(cast("list[Any]", value)) > MAX_INCLUDED_PROPERTIES
                    or any(
                        not isinstance(item, str) or not item or len(item) > 64
                        for item in cast("list[Any]", value)
                    )
                ):
                    raise RpcError(
                        -32602,
                        f"include must list at most {MAX_INCLUDED_PROPERTIES} property names",
                    )
            elif key == "arguments":
                if method == "inspect.helper":
                    if not isinstance(value, list) or any(
                        type(arg) is not int for arg in cast("list[object]", value)
                    ):
                        raise RpcError(-32602, "invalid params")
                    continue
                if not isinstance(value, dict):
                    of = "action" if method == "inspect.act" else "flow"
                    raise RpcError(-32602, f"{of} arguments must be an object")
            elif key == "text":
                from wintestkit.live.window_search import MAX_TEXT

                if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
                    raise RpcError(-32602, f"text must be 1 to {MAX_TEXT} characters")
            elif key == "overrides":
                if not isinstance(value, dict):
                    raise RpcError(-32602, "overrides must map paths to source strings")
                value = cast("dict[Any, Any]", value)
                if any(
                    not isinstance(path, str) or not isinstance(source, str)
                    for path, source in value.items()
                ):
                    raise RpcError(-32602, "overrides must map paths to source strings")
            elif not isinstance(value, str) or not value:
                raise RpcError(-32602, f"{key} must be a nonempty string")
        return params

    @staticmethod
    def _managed_params(params: dict[str, Any]) -> None:
        from wintestkit.inspector.models import (
            ProcessIdentity,
            identifier_value,
            integer_value,
            key_value,
        )

        try:
            for key, value in params.items():
                if key == "process":
                    ProcessIdentity.from_json(value)
                elif key in {"sessionId", "objectId", "pageToken"}:
                    identifier_value(value)
                elif key == "nodeId":
                    if not isinstance(value, str) or not value:
                        raise ValueError("invalid node ID")
                elif key == "generation":
                    integer_value(value, 1)
                elif key == "pageSize":
                    integer_value(value, 1, 200)
                elif key == "tree":
                    if value not in ("visual", "logical", "objects"):
                        raise ValueError("invalid tree")
                elif key == "scope":
                    if value not in ("local", "application"):
                        raise ValueError("invalid resource scope")
                elif key == "keyKind":
                    if value not in ("string", "type", "componentResourceKey", "other"):
                        raise ValueError("invalid resource key kind")
                elif key == "key":
                    from wintestkit.inspector.models import string_value

                    string_value(value, 1024, empty=True)
                elif key == "index":
                    integer_value(value, 0, 2**31 - 1)
                elif key == "memberKey":
                    from wintestkit.inspector.models import string_value

                    string_value(value, 8192)
                elif key == "arguments":
                    from wintestkit.inspector.client import validate_spy_arguments

                    validate_spy_arguments(value)
                elif key == "ticket":
                    identifier_value(value)
                elif key in {"paths", "memberKeys", "objectIds"}:
                    maximum = 256 if key == "objectIds" else 32
                    if not isinstance(value, list) or not (
                        1 <= len(cast("list[Any]", value)) <= maximum
                    ):
                        raise ValueError("invalid managed array")
                    if (
                        key == "paths"
                        and len(
                            json.dumps(value, ensure_ascii=False).encode(
                                "utf-8", errors="surrogatepass"
                            )
                        )
                        > 1_048_576
                    ):
                        raise ValueError("managed paths request too large")
                    for item in cast("list[Any]", value):
                        if key == "paths":
                            continue  # Read handlers validate paths independently.
                        elif key == "memberKeys":
                            key_value(item)
                        else:
                            identifier_value(item)
        except (ValueError, TypeError, OverflowError, UnicodeError) as exc:
            raise RpcError(-32602, "invalid managed parameters") from exc

    def handle(self, request: Any, response_ids: list[Any] | None = None) -> None:
        if not isinstance(request, dict):
            self._error(None, -32600, "invalid request")
            return
        request = cast("dict[str, Any]", request)
        valid_id = (
            "id" not in request
            or request["id"] is None
            or (isinstance(request["id"], str | int) and not isinstance(request["id"], bool))
        )
        if (
            not valid_id
            or request.get("jsonrpc") != "2.0"
            or not isinstance(request.get("method"), str)
        ):
            self._error(None, -32600, "invalid request")
            return
        request_id = request.get("id")
        notification = "id" not in request
        method = request["method"]
        ids = response_ids if response_ids is not None else [request_id]

        def error(_id: Any, code: int, message: str, data: Any = None) -> None:
            for response_id in ids:
                self._error(response_id, code, message, data)

        try:
            if self.cfg is None and method not in ("initialize", "shutdown"):
                raise RpcError(-32600, "not initialized")
            params = self._params(method, request.get("params", {}))
            if method == "inspect.properties" and params.get("full", False):
                from wintestkit.uia.com import ensure_com_initialized

                ensure_com_initialized()
            arrived = "_boxesTurn" if method in _BOXES_METHODS else "_spyEpoch"
            result = self.dispatch(method, params, request.get(arrived))
            if not notification and (not self._stopping.is_set() or method == "shutdown"):
                for response_id in ids:
                    self._write({"jsonrpc": "2.0", "id": response_id, "result": result})
        except Exception as exc:
            if notification or self._stopping.is_set():
                return
            if method == "inspect.managed.spyInvoke" and isinstance(exc, WtkError):
                error(request_id, -32000, _spy_invocation_error(exc))
                return
            from wintestkit.errors import is_stale

            if method in {
                "inspect.properties",
                "inspect.children",
                "inspect.highlight",
                "inspect.showParents",
                "inspect.preview",
                "inspect.actions",
                "inspect.act",
                "spy.repick",
            } and is_stale(exc):
                title = "This element is gone (its window may have closed)."
                error(
                    request_id,
                    -32005,
                    title,
                    {
                        "code": "elementGone",
                        "title": title,
                        "nextStep": "Refresh the Spy tree or pick the element again.",
                        "actions": ["refresh", "pickAgain"],
                    },
                )
            elif isinstance(exc, RpcError):
                error(request_id, exc.code, exc.message, exc.data)
            elif isinstance(exc, WtkError):
                from wintestkit.errors import InspectorError
                from wintestkit.targets import TargetError

                code = (
                    -32001
                    if isinstance(exc, ConfigError)
                    else -32002
                    if isinstance(exc, AppNotRunningError)
                    else -32003
                    if isinstance(exc, TargetError)
                    else -32004
                    if isinstance(exc, EnvironmentNotReadyError)
                    else -32603
                )
                data = exc.to_dict()
                if isinstance(exc, InspectorError):
                    raw_params = request.get("params")
                    process = (
                        cast("dict[str, Any]", raw_params).get("process")
                        if isinstance(raw_params, dict)
                        else None
                    )
                    raw_pid = (
                        cast("dict[str, Any]", process).get("pid")
                        if isinstance(process, dict)
                        else None
                    )
                    pid = raw_pid if type(raw_pid) is int else None
                    data.update(self._inspector_failure(exc.code, exc, pid))
                error(
                    request_id,
                    code,
                    data["message"] if isinstance(exc, InspectorError) else str(exc),
                    data,
                )
            else:
                if method.startswith("inspect.managed."):
                    log.error("Managed RPC request failed (%s)", type(exc).__name__)
                    error(request_id, -32603, "internal error")
                else:
                    log.exception("RPC request failed")
                    error(request_id, -32603, "internal error", {"message": str(exc)})

    @staticmethod
    def _raise_for_highlight(element: TargetElement) -> TargetElement:
        """Raise without activation, restoring minimized windows before reading bounds."""
        from wintestkit.engine.actions import raise_without_activating, window_is_minimized

        if element.rect is not None or window_is_minimized(element):
            raise_without_activating(element)
            return element.as_live()
        return element

    def _flash(self, rect: Rect | None, params: dict[str, Any]) -> None:
        from wintestkit.engine import overlay
        from wintestkit.errors import ActionError

        if rect is None or rect.is_empty():
            raise ActionError("Element has no on-screen rectangle to highlight")
        color = overlay.parse_color(self.cfg.highlight_color if self.cfg is not None else "#FF0000")
        thickness = self.cfg.highlight_thickness if self.cfg is not None else 3
        overlay.flash(
            rect, int(params.get("durationMs", 1500)), color=color, thickness=thickness, block=False
        )

    def _highlight(
        self, element: TargetElement, params: dict[str, Any], *, raise_window: bool = False
    ) -> dict[str, Any]:
        from wintestkit.engine.highlight import outline

        if raise_window:
            element = self._raise_for_highlight(element)
        rect, ancestor = outline(element)
        self._flash(rect, params)
        return (
            {"outlinedAncestor": ancestor.info().short(), "outlinedTarget": element.info().short()}
            if ancestor is not None
            else {}
        )

    def _show_parents(self, node_id: str, turn: int | None) -> dict[str, Any]:
        """Outline an object and its parents up to the window, until hidden or shown for another."""
        if turn is None:
            turn = self._parent_boxes.take_turn()
        try:
            members, window = self._parent_members(node_id)
            thickness = self.cfg.highlight_thickness if self.cfg is not None else 3

            def described(boxes: Iterable[Box]) -> list[dict[str, Any]]:
                return [box.to_dict() for box in boxes]

            def changed(boxes: tuple[Box, ...]) -> None:
                # Another size can combine other objects, which moves the colours.
                self.notify("inspect.parentBoxes", {"nodeId": node_id, "boxes": described(boxes)})

            shown = self._parent_boxes.show(turn, members, window, thickness, changed)
            return {"boxes": described(shown or ())}
        except Exception:
            # What is still on screen belongs to the object selected before.
            self._parent_boxes.hide(turn)
            raise

    def _show_page_boxes(self, turn: int | None, params: dict[str, Any]) -> None:
        """Box the elements of the open page until hidden; ``inspect.pageBoxes`` says which."""
        from wintestkit import page_boxes
        from wintestkit.uia import win32

        assert self.cfg is not None and self.loader is not None
        if turn is None:
            turn = self._page_boxes.take_turn()

        if "foregroundForProcessId" in params:
            # Known for certain only while the editor is in front, so an earlier answer counts too.
            host = win32.host_window(params["foregroundForProcessId"])
            self._host_window = host or self._host_window
        if "color" in params:
            self._page_boxes.recolor(params["color"])

        def changed(state: page_boxes.BoxesState) -> None:
            self.notify("inspect.pageBoxes", state.to_dict())

        try:
            app = self._app(required=False)
            pages = self._page_boxes.pages_of(self.loader) if app is not None else []
        except Exception:
            self._page_boxes.hide(turn)
            raise
        if app is not None:
            opened = partial(self._open_page_box, params.get("tree", "visual"))
            self._page_boxes.show(turn, app, self.cfg, pages, changed, opened)
        elif self._page_boxes.hide(turn):
            changed(page_boxes.BoxesState(message=page_boxes.CLOSED))

    def _open_page_box(self, tree: str, name: str, element: TargetElement) -> None:
        """Bring the editor to the front and tell it which object's box was Ctrl+Clicked."""
        from wintestkit.uia import win32

        if self._host_window is not None:
            try:
                win32.bring_to_foreground(self._host_window)
            except Exception:
                log.exception("Could not bring the editor to the front")
        self._spy_tree = tree  # also for the objects above it, which the editor asks for next
        opened: dict[str, Any] = {"name": name}
        try:
            opened["node"] = self._tree_node(element)
        except Exception:  # it can have left the application since it was boxed
            log.info("The clicked element could not be described", exc_info=True)
        self.notify("inspect.pageBoxOpened", opened)

    def _parent_members(self, node_id: str) -> tuple[list[Member], int]:
        """The object and its parents as the Spy tree shows them, window first, and their HWND."""
        from wintestkit.backends.element import WpfElement
        from wintestkit.engine.box_layout import Name
        from wintestkit.uia import win32

        def member(element: TargetElement, node: dict[str, Any], member_id: str) -> Member:
            info, identity = node["info"], node.get("identity", {})
            text = info["name"]
            if not text or _TYPE_NAME.fullmatch(text):
                text = identity.get("xName") or info["automationId"] or ""
            name = Name(info["controlType"] or "Element", text)
            return Member(name, element, node_id=member_id)

        # UI Automation objects hosted in a WPF window hang below the WPF object that hosts them.
        members: list[Member] = []
        seen: set[str] = set()
        base_id = node_id
        with self._node_lock:
            node = self.nodes.get(base_id)
            while node is not None and not isinstance(node, WpfElement) and base_id not in seen:
                seen.add(base_id)
                parent_id = self._wpf_parents.get(base_id)
                parent = self.nodes.get(parent_id) if parent_id else None
                if parent_id is None or parent is None:
                    break
                hosted = {"info": self.node_infos[base_id].to_dict()}
                members.append(member(node, hosted, base_id))
                base_id, node = parent_id, parent
        if isinstance(node, WpfElement):
            if not node.is_alive():
                raise RpcError(-32005, "unknown node id")
            hwnd = int(node.state().window_handle or 0)
            ancestors = self._wpf_ancestors(node, base_id, hwnd)
            with self._node_lock:
                described = self._wpf_descriptions.get(base_id)
                described = described or {"info": node.info().to_dict()}
                members.append(member(node, described, base_id))
                for ancestor in reversed(ancestors):
                    element = self.nodes.get(ancestor["nodeId"])
                    if element is not None:
                        members.append(member(element, ancestor, ancestor["nodeId"]))
            window = win32.root_window(hwnd) if hwnd else 0
        else:
            members = []
            window = 0
            current: UIAElement | None = self._node(node_id)
            while current is not None and len(members) < 100:
                info = current.info()
                member_id = node_id
                if members:  # the tree knows an object without a runtime id by its place
                    member_id = info.runtime_id or self._positional_id(current) or ""
                members.append(member(current, {"info": info.to_dict()}, member_id))
                hwnd = current.native_window_handle
                if hwnd and win32.root_window(hwnd) == hwnd:
                    window = hwnd  # the tree lists every top-level window as a root
                    break
                current = current.parent()
        if not window:
            raise RpcError(-32005, "the element has no window")
        members[0] = dataclasses.replace(members[0], selected=True)
        members.reverse()
        return members, window

    def _app(self, required: bool = True) -> App | None:
        from wintestkit.app import App

        if self.app is not None and self.app.is_running():
            return self.app
        with self._app_state_lock:
            self.app = None
            self._owned_app_pids = None
            self._owned_app_identities.clear()
        if self.cfg is not None and self.cfg.app is not None:
            with contextlib.suppress(AppNotRunningError):
                self.app = App.attach(
                    process=self.cfg.app.process_name, companions=self.cfg.app.companions
                )
        if self.app is None and required:
            raise AppNotRunningError("App is not running. Start it or call app.launch.")
        return self.app

    @staticmethod
    def _app_windows(app: App) -> list[UIAElement]:
        """The application's windows, also of one that runs as administrator beside a WinTestKit
        that doesn't: Windows still names those, and refuses only what is in them."""
        try:
            return list(app.top_level_windows())
        except ElevationError:
            from wintestkit.errors import UIAError
            from wintestkit.uia import element, win32

            windows: list[UIAElement] = []
            for hwnd in win32.top_level_windows(set(app.pids)):
                with contextlib.suppress(UIAError):  # the window closed while enumerating
                    windows.append(element.from_handle(hwnd))
            return windows

    def _inspector_failure(
        self, code: str, failure: Any = None, pid: int | None = None
    ) -> dict[str, Any]:
        from wintestkit.inspector.hints import inspector_error_hint
        from wintestkit.inspector.messages import friendly_app, inspector_message

        app = failure.app if failure is not None else "the application"
        if pid is not None:
            try:
                from wintestkit.inspector.probe import identify

                facts = identify(pid)
                configured = (
                    self.cfg.app.process_name
                    if self.cfg and self.cfg.app and self._is_app_under_test(facts)
                    else None
                )
                app = friendly_app(executable=configured or facts.executable)
            except Exception:
                pass
        title, step, actions = inspector_message(code, app)
        details: dict[str, Any] = failure.details if failure is not None else {}
        if failure is not None:
            # One code can cover several situations; the failure words its own.
            failure.set_app(app)
            title, step, actions = failure.title, failure.next_step, failure.actions
        if details.get("reason"):
            step = inspector_error_hint(code, details, app=app)
        result: dict[str, Any] = {
            "code": code,
            "title": title,
            "nextStep": step,
            "actions": actions,
            "app": app,
            "hint": step,
            "message": " ".join(part for part in (title, step) if part),
            "details": details,
        }
        if pid is not None:
            result["pid"] = pid
        return result

    def _is_app_under_test(self, facts: ProcessFacts) -> bool:
        """Match launched identities or the configured application executable."""
        if facts.identity in self._owned_app_identities:
            return True
        cfg = self.cfg
        if cfg is None or cfg.app is None:
            return False
        executable = ntpath.normcase(ntpath.normpath(facts.executable))
        name = ntpath.basename(executable).removesuffix(".exe")
        configured_name = ntpath.basename(cfg.app.process_name).lower().removesuffix(".exe")
        if name != configured_name:
            return False
        if cfg.app.path is not None:
            path = cfg.app.path
            if not path.is_absolute():
                path = (cfg.root / path).resolve()
            configured = ntpath.normcase(ntpath.normpath(str(path)))
            if executable != configured:
                return False
        return True

    def _is_companion(self, facts: ProcessFacts) -> bool:
        """Match the exe names in ``app.companions``: they belong to the application under test."""
        if self.cfg is None or self.cfg.app is None:
            return False
        name = exe_name(ntpath.basename(facts.executable)).casefold()
        return any(exe_name(item).casefold() == name for item in self.cfg.app.companions)

    def _coverage(self) -> Coverage:
        from wintestkit.coverage import Coverage

        assert self.cfg is not None and self.loader is not None
        if self.coverage is None:
            self.coverage = Coverage(self.loader, self.cfg)
        return self.coverage

    @staticmethod
    def _signature(element: UIAElement) -> tuple[Any, ...]:
        """What tells siblings apart when UI Automation cannot compare elements reliably."""
        rect = element.rect
        return (
            element.control_type,
            element.name,
            element.automation_id,
            element.class_name,
            None if rect is None else (rect.left, rect.top, rect.width, rect.height),
            element.is_offscreen,
        )

    def _positional_id(self, element: UIAElement) -> str | None:
        """Key for an element without a runtime id: its path of sibling positions below the
        nearest ancestor that has one, written the way ``inspect.children`` writes it.

        ``CompareElements`` cannot tell such elements apart reliably (a menu's items all compare
        equal), so siblings are matched by their properties first. Siblings that are identical in
        every property resolve to the first of them.
        """
        from wintestkit.uia.constants import TreeScope
        from wintestkit.uia.element import ElementEnumerationError

        path: list[int] = []
        current = element
        for _ in range(64):
            parent = current.parent()
            if parent is None:
                return None
            try:
                siblings: list[UIAElement | None] = list(
                    parent.as_live().find_all(TreeScope.Children, cached=True)
                )
            except ElementEnumerationError as exc:
                siblings = exc.elements
            wanted = self._signature(current)
            twins = [
                (index, sibling)
                for index, sibling in enumerate(siblings)
                if sibling is not None and self._signature(sibling) == wanted
            ]
            if not twins:
                return None
            position = next((i for i, sibling in twins if sibling.same_as(current)), twins[0][0])
            path.append(position)
            with contextlib.suppress(Exception):
                parent_id = parent.runtime_id
                if parent_id:
                    return parent_id + "".join(f"~{index}" for index in reversed(path))
            current = parent
        return None

    def _register(
        self, element: UIAElement, fallback_id: str | None = None, locate: bool = True
    ) -> dict[str, Any]:
        """Remember ``element`` under its node id and describe it for the editor.

        With ``locate=False`` an element that has no runtime id is only described, with an empty
        node id and without being remembered: finding its place among its siblings is slow, and a
        hover hint does not need it.
        """
        from wintestkit.uia.constants import TreeScope

        info = element.info()
        if not info.runtime_id and not fallback_id and not locate:
            return {"nodeId": "", "info": info.to_dict(), "hasChildren": False, "source": "uia"}
        if not info.runtime_id:
            # Some providers (TeamViewer's custom-drawn content) return an empty runtime id. A node
            # needs a key, so its place under the parent stands in for it: stable between refreshes
            # as long as the siblings keep their order. A caller that does not know the parent
            # (the picker, the ancestors of a picked object) has it worked out.
            fallback_id = fallback_id or self._positional_id(element)
            if fallback_id is None:
                raise RpcError(-32005, "element has no runtime id")
            info = dataclasses.replace(info, runtime_id=fallback_id)
        with self._node_lock:
            self.nodes[info.runtime_id] = element
            self.node_infos[info.runtime_id] = info
            self.nodes.move_to_end(info.runtime_id)
            if len(self.nodes) > 5000:
                evicted, old_node = self.nodes.popitem(last=False)
                self.node_infos.pop(evicted, None)
                self._wpf_text.pop(evicted, None)
                self._wpf_windows.discard(evicted)
                self._release_tree_node(old_node)
        return {
            "nodeId": info.runtime_id,
            "info": info.to_dict(),
            "hasChildren": element.find_first(TreeScope.Children) is not None,
            "source": "uia",
        }

    def _with_window(self, result: dict[str, Any], node: Any) -> dict[str, Any]:
        """Adds the native window facts when ``node`` owns an HWND (never fails the request)."""
        from wintestkit.backends.element import WpfElement

        try:
            if isinstance(node, WpfElement) and (
                _ref_source(node.ref) == "winforms" or self._is_hwnd_host(node.ref)
            ):
                hwnd = (
                    int(node.state().hosted_window_handle or 0)
                    if self._is_hwnd_host(node.ref)
                    else node.managed_window_handle
                )
            else:
                hwnd = int(node.native_window_handle or 0)
            if not hwnd and isinstance(node, WpfElement) and _ref_source(node.ref) == "winforms":
                hwnd = node.managed_window_handle
            if hwnd:
                if self.window_reader is None:
                    from wintestkit.uia.native_window import default_reader

                    self.window_reader = default_reader()
                window = self.window_reader.read(hwnd)
                if window is not None:
                    result["window"] = window
        except Exception:
            log.debug("native window facts unavailable", exc_info=True)
        return result

    def _known_process_id(self, node_id: str, node: TargetElement) -> int:
        """The process id recorded when the node was listed, else a live read.

        A live UIA read goes through the provider, which blocks for UIA's timeout while the
        application's UI thread is busy.
        """
        with self._node_lock:
            info = self.node_infos.get(node_id)
        return info.process_id if info is not None and info.process_id else node.process_id

    def _window_process_id(self, node_id: str) -> int | None:
        """The process of a listed top-level window, from Win32 instead of the UIA provider."""
        from wintestkit.uia import win32

        with self._node_lock:
            info = self.node_infos.get(node_id)
        hwnd = info.native_window_handle if info is not None else 0
        if not hwnd or info is None or win32.window_pid(hwnd) != info.process_id:
            return None
        return info.process_id

    def _node(self, node_id: str) -> UIAElement:
        with self._node_lock:
            node = self.nodes.get(node_id)
            if node is not None:
                self.nodes.move_to_end(node_id)
        from wintestkit.backends.element import WpfElement

        if isinstance(node, WpfElement):
            raise RpcError(-32005, "unknown node id: method does not yet support WPF nodes")
        if node is None or not node.is_alive():
            raise RpcError(-32005, "unknown node id")
        return cast("UIAElement", node.as_live())

    def _live_node(self, node_id: str) -> TargetElement | None:
        """The object behind a node id, read afresh; ``None`` when it is gone."""
        with self._node_lock:
            node = self.nodes.get(node_id)
            if node is not None:
                self.nodes.move_to_end(node_id)
        return node.as_live() if node is not None and node.is_alive() else None

    def _live_actions(self, node_id: str) -> dict[str, Any]:
        """What the user can do with an object, for ``inspect.actions``."""
        from wintestkit import live_actions, runtime

        if node_id.startswith("process:"):
            return {"type": "Process", "groups": []}
        element = self._live_node(node_id)
        if element is None:
            raise RpcError(-32005, "unknown node id")
        assert self.cfg is not None
        with runtime.config_scope(self.cfg):
            return live_actions.describe(element)

    def _perform_action(self, node_id: str, action: str, arguments: Any) -> dict[str, Any]:
        """Perform an action on an object as a test would, for ``inspect.act``."""
        from wintestkit import live_actions, runtime
        from wintestkit.live import generations

        element = self._live_node(node_id)
        if element is None:
            raise RpcError(-32005, "unknown node id")
        assert self.cfg is not None
        try:
            with runtime.config_scope(self.cfg):
                outcome = live_actions.perform(
                    element, action, cast("dict[str, Any]", arguments), self._live_node
                )
        except live_actions.InvalidArguments as error:
            # Something the user entered: the Spy shows why, like any other failed action.
            outcome = live_actions.Outcome(0, str(error), acted=False)
        if outcome.acted:
            app = self._app(False)
            if app is not None:
                # The action drove the app: references made before it must not resolve any more.
                generations.record_app_navigation(app)
        return outcome.to_dict()

    def _release_tree_node(self, node: TargetElement) -> None:
        from wintestkit.backends.element import WpfElement

        if isinstance(node, WpfElement):
            # Called with the node lock held after removal from the tree.
            with self._managed_lock:
                protected = any(
                    isinstance(other, WpfElement)
                    and (other.ref.session_id, other.ref.object_id)
                    == (node.ref.session_id, node.ref.object_id)
                    for other in self.nodes.values()
                ) or bool(
                    self._spy_selection
                    and (self._spy_selection[1].session_id, self._spy_selection[1].object_id)
                    == (node.ref.session_id, node.ref.object_id)
                )
                if (
                    protected
                    and self._spy_selection
                    and (self._spy_selection[1].session_id, self._spy_selection[1].object_id)
                    == (node.ref.session_id, node.ref.object_id)
                ):
                    self._spy_retained_node = node
                if not protected:
                    self._managed_objects.get(node.ref.session_id, {}).pop(node.ref.object_id, None)
                    self._managed_holds.get(node.ref.session_id, {}).pop(node.ref.object_id, None)
            if not protected:
                node.release()

    def _sensitive_names(self, names: tuple[str | None, ...]) -> bool:
        """Whether a name marks an object whose text must not be read for a label."""
        assert self.cfg is not None
        sensitive = (
            "password",
            "passwd",
            "pwd",
            "secret",
            "token",
            "credential",
            "connectionstring",
            "apikey",
            "privatekey",
            *self.cfg.inspector.redact_names,
        )
        return any(
            rule.lower() in name.lower() for rule in sensitive for name in names if rule and name
        )

    def _wpf_label_data(
        self, client: Any, ref: Any, names: tuple[str | None, ...], deadline: float
    ) -> tuple[str | None, int | None]:
        """The ``wpf:Text`` (``None`` when unreadable) and ``wpf:Ordinal`` of an object.

        These are the two values a Spy label is made of, read the way a label step selects them. A
        WinForms control has neither key: its text is the control text and it has no ordinal.
        """
        from wintestkit.inspector.paths import PathSegment

        if ref.is_winforms:
            return self._wpf_control_text(client, ref, names, deadline), None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, None
        sensitive = self._sensitive_names(names)
        paths = [(PathSegment("object", "Ordinal"),)]
        if not sensitive:
            paths.append((PathSegment("object", "Text"),))
        try:
            values, _ = client.read(
                ref.object_id,
                ref.generation,
                paths,
                deadline=time.monotonic() + min(0.5, remaining),
            )
        except Exception:
            log.debug("Unable to read WPF label data", exc_info=True)
            return None, None
        if len(values) != len(paths):
            return None, None
        ordinal_value = values[0].value
        ordinal = (
            ordinal_value.scalar
            if ordinal_value.status == "ok"
            and isinstance(ordinal_value.scalar, int)
            and not isinstance(ordinal_value.scalar, bool)
            else None
        )
        text = None
        if not sensitive:
            text_value = values[1].value
            if text_value.status == "ok" and isinstance(text_value.scalar, str):
                text = text_value.scalar
        return text, ordinal

    def _wpf_name_text(
        self, client: Any, ref: Any, names: tuple[str | None, ...], deadline: float
    ) -> str | None:
        """Read label text without invoking an object value's ToString override."""
        from wintestkit.inspector.paths import PathSegment

        if ref.is_winforms or self._sensitive_names(names) or deadline <= time.monotonic():
            return None
        try:
            values, _ = client.read(
                ref.object_id,
                ref.generation,
                [(PathSegment("object", "NameText"),)],
                deadline=min(deadline, time.monotonic() + 0.5),
            )
            value = values[0].value
            return value.scalar if value.status == "ok" and isinstance(value.scalar, str) else None
        except Exception:
            log.debug("Unable to read WPF name text", exc_info=True)
            return None

    def _wpf_control_text(
        self, client: Any, ref: Any, names: tuple[str | None, ...], deadline: float
    ) -> str | None:
        """Read only the bounded text members used by the WinForms tree labels."""
        from wintestkit.inspector.paths import PathSegment

        if self._sensitive_names(names):
            return None
        members = {
            "TextBlock": ("Text",),
            "TextBox": ("Text",),
            "ListBoxItem": ("Content",),
            "Button": ("Content",),
            "CheckBox": ("Content",),
            "RadioButton": ("Content",),
            "Label": ("Content",),
            "ContentControl": ("Content",),
            "TabItem": ("Header", "Content"),
            "MenuItem": ("Header",),
            "Expander": ("Header",),
            "GroupBox": ("Header",),
            "Window": ("Title",),
        }
        text = None
        for member in ("Text",) if ref.is_winforms else members.get(ref.type.name, ()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                values, _ = client.read(
                    ref.object_id,
                    ref.generation,
                    [[PathSegment("property", member)]],
                    deadline=time.monotonic() + min(0.25, remaining),
                )
                value = values[0].value
                if value.status == "ok" and isinstance(value.scalar, str):
                    if value.scalar:
                        return value.scalar
                    text = ""
            except Exception:
                log.debug("Unable to read WPF tree text", exc_info=True)
        return text

    def _read_indexed_helper(self, node: Any, params: dict[str, Any]) -> dict[str, Any]:
        from wintestkit.engine.legacy_helpers import read_indexed_helper

        if node.ref.is_winforms:
            raise RpcError(-32602, "This helper needs a WPF object.")
        assert self.cfg is not None
        return read_indexed_helper(
            node,
            params["name"],
            params["arguments"],
            time.monotonic() + self.cfg.inspector.request_timeout,
        )

    def _wpf_properties(
        self, node: Any, params: dict[str, Any], peer: UIAElement | None = None
    ) -> dict[str, Any]:
        """Describe a WPF object; ``peer`` is its known UIA element, if any.

        Window roots pass the UIA element they were listed from, because a
        window's WPF peer can report a runtime ID that differs from the HWND
        provider's ID that UIA clients see.
        """
        from wintestkit.engine.properties import SUPPORTED
        from wintestkit.errors import NoUiaPeerError
        from wintestkit.inspector.paths import PathSegment
        from wintestkit.uia.constants import PROPERTY_IDS
        from wintestkit.uia.element import ElementInfo, inspection_property

        assert self.cfg is not None
        source = _ref_source(node.ref)
        winforms = source == "winforms"
        name_owner = (
            "System.Windows.Forms.ToolStripItem"
            if node.ref.is_winforms_item
            else "System.Windows.Forms.Control"
            if winforms
            else "System.Windows.FrameworkElement"
        )
        paths = [
            (PathSegment("property", "Name", declaring_type=name_owner),),
            *(
                [(PathSegment("object", "AutomationId"),), (PathSegment("object", "OrdinalNo"),)]
                if not winforms
                else []
            ),
            *((PathSegment("uia", name),) for name in ("automation_id", "name", "control_type")),
        ]
        deadline = time.monotonic() + self.cfg.inspector.request_timeout
        values, _ = node.client.read(
            node.ref.object_id,
            node.ref.generation,
            paths,
            deadline=deadline,
        )
        ordinal_value = values[2].value if not winforms else None
        if not winforms:
            values = values[:2] + values[3:]
        identity = [
            item.value.scalar
            if item.value.status == "ok" and isinstance(item.value.scalar, str)
            else ""
            for item in values
        ]
        if winforms:
            x_name, automation_id, peer_name, control_type = identity
            attached_id = ""
        else:
            x_name, attached_id, automation_id, peer_name, control_type = identity
        state = node.state()
        if winforms and not state.window_handle:
            state = node.state()
        info = ElementInfo(
            automation_id,
            peer_name,
            # A peerless object (a Border in a template) has no UIA control type; the Spy tree
            # names it by its CLR type, so the Selected object header does too.
            control_type or node.ref.type.name,
            node.ref.type.full_name,
            "WinForms" if winforms else "WPF",
            node.process_id,
            node.rect,
            state.enabled,
            state.offscreen,
            state.focused,
            params["nodeId"],
        )
        properties = {
            "ClrFullClassName": node.ref.type.full_name,
            # The name given to the object: x:Name in WPF, the Name property in WinForms.
            "ControlName" if winforms else "x:Name": x_name,
            "AutomationId": automation_id,
            "Name": peer_name,
            "ControlType": control_type,
            "Bounds": str(state.bounds.to_json() if state.bounds is not None else ""),
            "Visible": _property_text(state.visible),
            "IsEnabled": _property_text(state.enabled),
            "HasKeyboardFocus": _property_text(state.focused),
            "ProcessId": str(node.process_id),
            "WindowHandle": str(
                (
                    state.hosted_window_handle
                    if self._is_hwnd_host(node.ref)
                    else state.window_handle
                )
                or ""
            ),
        }
        if self._is_hwnd_host(node.ref):
            properties["TopLevelWindowHandle"] = str(state.window_handle or "")
        if not winforms:
            properties["WPFControlAutomationId"] = attached_id
            if ordinal_value is not None and ordinal_value.status == "ok":
                properties["WPFControlOrdinalNo"] = ordinal_value.scalar
        with self._node_lock:
            text_cached = params["nodeId"] in self._wpf_text
            text = self._wpf_text.get(params["nodeId"])
        if not text_cached:
            text = self._wpf_label_data(
                node.client,
                node.ref,
                (node.ref.type.full_name, x_name, automation_id),
                time.monotonic() + 0.5,
            )[0]
            with self._node_lock:
                self._wpf_text[params["nodeId"]] = text
        if text is not None:
            properties["WinFormsControlText" if winforms else "WPFControlText"] = text
        from wintestkit.engine.legacy_helpers import indexed_helpers

        if not winforms:
            from wintestkit.engine.legacy_helpers import read_helpers
            from wintestkit.errors import InspectorError

            try:
                properties.update(read_helpers(node, deadline))
            except InspectorError:
                log.debug("Legacy helper properties unavailable", exc_info=True)
        inspection = [inspection_property(name, value) for name, value in properties.items()]
        result: dict[str, Any] = {
            "info": info.to_dict(),
            "properties": properties,
            "inspection": inspection,
            "ancestors": [],
            "source": source,
            "uiaMapped": False,
        }
        if not winforms and (helpers := indexed_helpers(node)):
            result["indexedHelpers"] = helpers
        if params.get("includeAncestors", False):
            result["ancestors"] = self._wpf_ancestors(node, params["nodeId"], state.window_handle)
        if params.get("full", False) and (peer is not None or state.uia_runtime_id):
            result["uiaMapped"] = True
            names = list(PROPERTY_IDS)
            names.extend(params.get("include", ()))
            uia_properties, uia_inspection, peer_missing = _full_uia_properties(
                node.process_id,
                lambda: peer if peer is not None else node.as_uia(),
                names,
                protect_password=True,
                password_type=node.ref.type.name == "PasswordBox",
            )
            if peer_missing:
                result["uiaMapped"] = False
            else:
                result["uia"] = {"properties": uia_properties, "inspection": uia_inspection}
            return result
        if peer is None and state.uia_runtime_id:
            try:
                peer = node.as_uia()
            except NoUiaPeerError:
                log.debug("WPF object has no reachable UIA peer", exc_info=True)
        if peer is not None:
            result["uiaMapped"] = True
            try:
                password = (
                    bool(peer.get_property("IsPassword")) or node.ref.type.name == "PasswordBox"
                )
            except Exception:
                password = True
            names = (
                list(PROPERTY_IDS)
                if params.get("full", False)
                else [spec.uia_name for spec in SUPPORTED.values()]
            )
            names.extend(params.get("include", ()))
            uia_properties: dict[str, str] = {}
            uia_inspection: list[dict[str, Any]] = []
            for name in dict.fromkeys(names):
                if name not in PROPERTY_IDS:
                    continue
                if password and ("value" in name.lower() or name in ("Name", "HelpText")):
                    continue
                try:
                    description = inspection_property(name, peer.get_property(name))
                    uia_properties[name] = _summarize(description)
                except Exception as exc:
                    description = {
                        "name": name,
                        "typeName": "UIA",
                        "kind": "unavailable",
                        "status": str(exc)[:512],
                    }
                uia_inspection.append(description)
            result["uia"] = {"properties": uia_properties, "inspection": uia_inspection}
        return result

    def _wpf_ancestors(self, node: Any, node_id: str, hwnd: int | None) -> list[dict[str, Any]]:
        """Repair a partial managed path before returning its root-to-parent descriptions."""
        from wintestkit.backends.element import WpfElement
        from wintestkit.uia import element as uia_element
        from wintestkit.uia import win32

        def walk() -> tuple[list[dict[str, Any]], str, Any, bool]:
            descriptions: list[dict[str, Any]] = []
            current_id, current = node_id, node
            seen = {node_id}
            with self._node_lock:
                if node_id in self._wpf_windows:
                    return descriptions, current_id, current, True
                while len(descriptions) < 100:
                    parent_id = self._wpf_parents.get(current_id)
                    if not parent_id or parent_id in seen:
                        break
                    description = self._wpf_descriptions.get(parent_id)
                    parent = self.nodes.get(parent_id)
                    info = self.node_infos.get(parent_id)
                    if description is None and info is not None:
                        description = {
                            "nodeId": parent_id,
                            "info": info.to_dict(),
                            "hasChildren": True,
                            "source": _ref_source(node.ref),
                        }
                    if description is None:
                        break
                    descriptions.append(description)
                    if parent_id in self._wpf_windows:
                        return descriptions, parent_id, parent, True
                    if not isinstance(parent, WpfElement):
                        break
                    seen.add(parent_id)
                    current_id, current = parent_id, parent
            return descriptions, current_id, current, False

        ancestors, current_id, current, complete = walk()
        if not complete and hwnd:
            assert self.cfg is not None
            deadline = time.monotonic() + self.cfg.inspector.request_timeout
            try:
                window = uia_element.from_handle(win32.root_window(int(hwnd)))
                root = self._with_process_name(self._register(window))
                root["source"] = self._managed_kind(window) or _ref_source(node.ref)
                with self._node_lock:
                    self._wpf_windows.add(root["nodeId"])
                    self._wpf_descriptions[root["nodeId"]] = root
                seen = {current.ref.object_id}
                objects = self._spy_tree == "objects"

                def parent_of(target: Any) -> Any:
                    extra: dict[str, Any] = {"tree": "objects"} if objects else {}
                    return node.client.parent(
                        target.object_id, target.generation, deadline=deadline, **extra
                    )

                ref = parent_of(current.ref)
                for _ in range(63):
                    if ref is None:
                        # The top managed element is the root visual: its parent is the window row.
                        with self._node_lock:
                            self._wpf_parents[current_id] = root["nodeId"]
                        if root["source"] == "wpf" and isinstance(current, WpfElement):
                            self._describe_window_node(root, node.client, current.ref, None)
                        break
                    if ref.object_id in seen:
                        raise ValueError("cycle in managed parent chain")
                    seen.add(ref.object_id)
                    self._remember_managed(node.client.session.session_id, ref.to_json())
                    parent_id = _managed_node_id(ref)
                    if time.monotonic() >= deadline:
                        raise TimeoutError("parent lookup deadline expired")
                    next_ref = None
                    if ref.is_winforms:
                        # A form is represented by the window row itself, not by a tree row.
                        next_ref = parent_of(ref)
                        if next_ref is None:
                            with self._node_lock:
                                self._wpf_parents[current_id] = root["nodeId"]
                            break
                    with self._node_lock:
                        known = (
                            isinstance(self.nodes.get(parent_id), WpfElement)
                            and parent_id in self._wpf_descriptions
                        )
                    if not known:
                        self._wpf_describe(
                            node.client,
                            ref,
                            self._wpf_root_identity(node.client, ref),
                            True,
                            self._spy_tree,
                            node.process_id,
                            root["nodeId"],
                            deadline,
                        )
                    with self._node_lock:
                        self._wpf_parents[current_id] = parent_id
                        current_id, current = parent_id, self.nodes[parent_id]
                    ref = next_ref if ref.is_winforms else parent_of(ref)
                else:
                    raise ValueError("managed parent chain exceeds 64 levels")
            except Exception:
                log.warning("Unable to recover WPF ancestors for node %s", node_id, exc_info=True)
            ancestors, _, _, _ = walk()
        return list(reversed(ancestors))

    def _managed_kind(self, element: UIAElement) -> str | None:
        """``wpf`` or ``winforms`` when the agent can show this window's tree, else None."""
        if self.cfg is None or self.cfg.backend != "auto":
            return None
        kind = _UIA_FRAMEWORKS.get(element.framework_id)
        if kind != "winforms":
            return kind
        # A WinForms window is only taken over from UI Automation when the agent can attach to
        # its process; an unsupported runtime keeps the plain UI Automation tree.
        pid = element.process_id
        supported = self._winforms_support.get(pid)
        if supported is None:
            try:
                from wintestkit.inspector.probe import identify

                facts = identify(pid)
                supported = bool(
                    facts.winforms_loaded
                    and facts.runtime in _SUPPORTED_RUNTIMES
                    and facts.architecture in ("x86", "x64")
                )
            except Exception:
                log.debug("WinForms process probe failed", exc_info=True)
                supported = False
            self._winforms_support[pid] = supported
        return "winforms" if supported else None

    def _wpf_enabled(self, element: UIAElement) -> bool:
        return self._managed_kind(element) is not None

    def _mark_roots(self, nodes: list[dict[str, Any]]) -> None:
        from wintestkit.uia import win32

        names = dict(win32.list_processes())
        for item in nodes:
            name = names.get(item["info"].get("processId"))
            if name:
                item["info"]["processName"] = name
            pid = item["info"].get("processId")
            if pid and win32.process_is_out_of_reach(pid):
                # Windows lets nothing in it be read, so there is nothing more to ask about it.
                item["info"]["administrator"] = "blocked"
                continue
            if pid and win32.process_is_elevated(pid):
                item["info"]["administrator"] = "readable"
            node_id = item["nodeId"]
            with self._node_lock:
                node = self.nodes.get(node_id)
            kind = None
            if node is not None:
                with contextlib.suppress(Exception):
                    kind = self._managed_kind(cast("UIAElement", node))
            if kind is not None:
                item["source"] = kind
                self._wpf_windows.add(node_id)
        self._describe_window_nodes(nodes)

    @staticmethod
    def _is_hwnd_host(ref: Any) -> bool:
        return "System.Windows.Interop.HwndHost" in (ref.type.full_name, *ref.type.base_types)

    def _hosted_children(self, node: Any) -> list[Any]:
        from wintestkit.uia.constants import TreeScope

        try:
            return list(node.as_uia().find_all(TreeScope.Children, cached=True))
        except Exception:
            log.debug("Unable to map hosted HWND children", exc_info=True)
            return []

    def _hosted_nodes(
        self, children: list[Any], parent_id: str, offset: int
    ) -> list[dict[str, Any]]:
        nodes = self._register_nodes(children, parent_id=parent_id, start_index=offset)
        with self._node_lock:
            for item in nodes:
                self._wpf_parents[item["nodeId"]] = parent_id
                self._wpf_descriptions[item["nodeId"]] = item
        return nodes

    def _registered_hosted_hit(self, element: Any, process_id: int) -> _SpyTarget | None:
        """Match a UIA hit to a known host, preserving the tree's sibling-based IDs."""
        from wintestkit.backends.element import WpfElement
        from wintestkit.uia.constants import TreeScope

        with self._node_lock:
            registered = [
                (node, self._wpf_descriptions.get(node_id))
                for node_id, node in self.nodes.items()
                if node_id in self._wpf_parents and not isinstance(node, WpfElement)
            ]
            hosts = [
                (node_id, node)
                for node_id, node in self.nodes.items()
                if isinstance(node, WpfElement)
                and node.process_id == process_id
                and self._is_hwnd_host(node.ref)
            ]
        for node, description in registered:
            try:
                if description is not None and node.same_as(element):
                    return _SpyTarget(element, description)
            except Exception:
                log.debug("Unable to compare registered hosted HWND", exc_info=True)
        for host_id, host in hosts:
            try:
                peer = host.as_uia()
                current = element
                chain: list[Any] = []
                for _ in range(100):
                    if current is None or current.same_as(peer):
                        break
                    chain.append(current)
                    current = current.parent()
                if current is None or not current.same_as(peer) or not chain:
                    continue
                parent = peer
                description = None
                for part in reversed(chain):
                    siblings = parent.find_all(TreeScope.Children, cached=True)
                    index = next(i for i, sibling in enumerate(siblings) if sibling.same_as(part))
                    description = self._hosted_nodes([part], host_id, index)[0]
                    host_id = description["nodeId"]
                    parent = part
                if description is not None:
                    return _SpyTarget(element, description)
            except Exception:
                log.debug("Unable to match registered hosted HWND", exc_info=True)
        return None

    def _spy_resolve(self, element: Any, x: int, y: int, pick: bool, tree: str) -> _SpyTarget:
        from wintestkit import runtime
        from wintestkit.backends.element import WpfElement
        from wintestkit.inspector.models import ManagedNode
        from wintestkit.inspector.probe import current_identity
        from wintestkit.uia import element as uia_element
        from wintestkit.uia import win32
        from wintestkit.uia.element import ElementInfo

        fallback = _SpyTarget(element)
        try:
            process_id = getattr(element, "process_id", None)
            if process_id is not None:
                hosted_hit = self._registered_hosted_hit(element, process_id)
                if hosted_hit is not None:
                    return hosted_hit
            hwnd = int(win32.WindowFromPoint(win32.POINT(x, y)) or 0)
            if not hwnd:
                return fallback
            root_hwnd = win32.root_window(hwnd)
            window = uia_element.from_handle(root_hwnd)
            if not self._wpf_enabled(window):
                return fallback
            assert self.cfg is not None
            identity = current_identity(window.process_id)
            with runtime.config_scope(self.cfg):
                registry = runtime.inspector_sessions()
                client = registry.get(identity)
                if client is None:
                    status = registry.status(identity)
                    if status.state == "faulted" and status.error:
                        fallback.extra = {
                            "blocked": self._inspector_failure(
                                status.error,
                                registry.failure(identity)
                                if hasattr(registry, "failure")
                                else None,
                                identity.pid,
                            )
                        }
                    else:
                        fallback.extra = {"attachRequired": True, "process": identity.to_json()}
                    return fallback
                deadline = time.monotonic() + self.cfg.inspector.request_timeout
                hit = client.hit_test(
                    root_hwnd,
                    x,
                    y,
                    include_path=pick,
                    timeout_ms=max(1, int(self.cfg.inspector.request_timeout * 1000)),
                    deadline=deadline,
                    tree="objects" if tree == "objects" else None,
                )
                if hit is None:
                    log.debug("WPF Spy hit test missed at %s, %s", x, y)
                    fallback.extra = {"source": "uia"}
                    return fallback
                entries = hit.path if pick else (ManagedNode(hit.handle, "", False, False),)
                if not entries or entries[-1].object_ref != hit.handle:
                    raise ValueError("hit test returned an incomplete path")
                with self._managed_lock:
                    self._managed_clients[client.session.session_id] = client
                parent_id: str | None = None
                description: dict[str, Any] = {}
                target: Any = None
                for entry in entries:
                    ref = entry.object_ref
                    self._remember_managed(client.session.session_id, ref.to_json())
                    node_id = _managed_node_id(ref)
                    identity_data: dict[str, Any] = {"type": ref.type.full_name}
                    if entry.identity is not None:
                        if entry.identity.x_name:
                            identity_data["xName"] = entry.identity.x_name
                        if entry.identity.automation_id:
                            identity_data["automationId"] = entry.identity.automation_id
                    if entry.identity is not None and entry.identity.sibling_index is not None:
                        identity_data["siblingIndex"] = entry.identity.sibling_index
                    text, ordinal = self._wpf_label_data(
                        client,
                        ref,
                        (
                            ref.type.full_name,
                            identity_data.get("xName"),
                            identity_data.get("automationId"),
                        ),
                        deadline,
                    )
                    info = ElementInfo(
                        identity_data.get("automationId", ""),
                        (text or "")[:100],
                        ref.type.name,
                        ref.type.full_name,
                        "WinForms" if ref.is_winforms else "WPF",
                        window.process_id,
                        None,
                        True,
                        False,
                        False,
                        node_id,
                    )
                    target = WpfElement(client, ref, window.process_id)
                    description = {
                        "nodeId": node_id,
                        "info": info.to_dict(),
                        "hasChildren": (
                            entry.has_logical_children
                            if tree == "logical"
                            else entry.has_visual_children
                        )
                        or (self._is_hwnd_host(ref) and bool(self._hosted_children(target))),
                        "source": _ref_source(ref),
                        "identity": identity_data,
                    }
                    if text is not None:
                        description["wpfText"] = text
                    if ordinal is not None:
                        description["wpfOrdinal"] = ordinal
                    name_text = self._wpf_name_text(
                        client,
                        ref,
                        (
                            ref.type.full_name,
                            identity_data.get("xName"),
                            identity_data.get("automationId"),
                        ),
                        deadline,
                    )
                    if name_text is not None:
                        description["wpfNameText"] = name_text
                    with self._node_lock:
                        self._wpf_text[node_id] = text
                        self.nodes[node_id] = target
                        self.node_infos[node_id] = info
                        self.nodes.move_to_end(node_id)
                        if parent_id is not None:
                            self._wpf_parents[node_id] = parent_id
                        elif pick:
                            self._wpf_parents.pop(node_id, None)
                        self._wpf_descriptions[node_id] = description
                        if len(self.nodes) > 5000:
                            evicted, old = self.nodes.popitem(last=False)
                            self.node_infos.pop(evicted, None)
                            self._wpf_text.pop(evicted, None)
                            self._wpf_windows.discard(evicted)
                            self._release_tree_node(old)
                    parent_id = node_id
                if pick:
                    root_description = self._with_process_name(self._register(window))
                    root_description["source"] = self._managed_kind(window) or "wpf"
                    if root_description["source"] == "wpf":
                        # The window node: the root visual is its only child.
                        self._describe_window_node(
                            root_description,
                            client,
                            entries[0].object_ref,
                            entries[0].identity,
                        )
                    with self._node_lock:
                        self._wpf_windows.add(root_description["nodeId"])
                        self._wpf_descriptions[root_description["nodeId"]] = root_description
                        self._wpf_parents[_managed_node_id(entries[0].object_ref)] = (
                            root_description["nodeId"]
                        )
                if self._is_hwnd_host(hit.handle):
                    # Only accept UIA hits below this host's peer, never its siblings.
                    try:
                        peer = target.as_uia()
                        current = element
                        chain: list[Any] = []
                        for _ in range(100):
                            if current is None or current.same_as(peer):
                                break
                            chain.append(current)
                            current = current.parent()
                        if current is not None and current.same_as(peer) and chain:
                            if pick:
                                host_id = description["nodeId"]
                                from wintestkit.uia.constants import TreeScope

                                uia_parent = peer
                                for part in reversed(chain):
                                    siblings = uia_parent.find_all(TreeScope.Children, cached=True)
                                    index = next(
                                        i
                                        for i, sibling in enumerate(siblings)
                                        if sibling is not None and sibling.same_as(part)
                                    )
                                    description = self._hosted_nodes([part], host_id, index)[0]
                                    host_id = description["nodeId"]
                                    uia_parent = part
                            else:
                                description = self._register(element, locate=False)
                            return _SpyTarget(element, description)
                    except Exception:
                        log.debug("Unable to resolve hosted HWND hit", exc_info=True)
                # Fetch geometry here so failures still fall back for this event.
                _ = target.rect
                return _SpyTarget(
                    target,
                    description,
                    {"innerElement": hit.inner_element} if pick and hit.inner_element else {},
                )
        except Exception:
            log.debug("WPF Spy hit test failed", exc_info=True)
            fallback.extra = {"source": "uia"}
            return fallback

    def _tree_node(self, element: TargetElement) -> dict[str, Any]:
        """The Spy tree's row for an element a page definition resolved to.

        The definition can resolve through UI Automation while the tree lists the window's own
        objects, or the other way round, so the element is described the way its tree lists it.
        ``inspect.properties`` with ``includeAncestors`` finds the rows above it.
        """
        from wintestkit.backends.element import WpfElement
        from wintestkit.uia import element as uia_element
        from wintestkit.uia import win32

        if isinstance(element, WpfElement):
            hwnd = element.managed_window_handle
            if element.ref.is_winforms and hwnd and win32.root_window(hwnd) == hwnd:
                # A form is represented by the window row itself.
                return self._tree_node(uia_element.from_handle(hwnd))
            return self._managed_tree_node(element)
        peer = cast("UIAElement", element).as_live()
        hwnd = peer.native_window_handle
        if hwnd and win32.root_window(hwnd) == hwnd:
            return self._register(peer)
        if self._wpf_enabled(peer):
            try:
                managed = self._managed_object(peer)
            except Exception:
                log.debug("No managed object for the located element", exc_info=True)
            else:
                if managed is not None:
                    return self._managed_tree_node(managed)
        # Content of a hosted native window is listed below the object that hosts it.
        hosted = self._registered_hosted_hit(peer, peer.process_id)
        if hosted is not None and hosted.node is not None:
            return hosted.node
        return self._register(peer)

    def _managed_object(self, peer: UIAElement) -> WpfElement | None:
        """The object behind a UI Automation element, when the inspector is attached to its app."""
        from wintestkit import runtime
        from wintestkit.backends.element import WpfElement
        from wintestkit.inspector.probe import current_identity

        assert self.cfg is not None
        with runtime.config_scope(self.cfg):
            client = runtime.inspector_sessions().get(current_identity(peer.process_id))
            if client is None:
                return None
            rid, hwnd = runtime.managed_element_identity(peer)
            deadline = time.monotonic() + self.cfg.inspector.request_timeout
            mapping = client.resolve(rid, hwnd, deadline=deadline)
        if mapping.status != "exact" or mapping.object_ref is None:
            return None
        return WpfElement(client, mapping.object_ref, peer.process_id)

    def _managed_tree_node(self, element: WpfElement) -> dict[str, Any]:
        """Describe an object that was not listed from its parent; its parent is left unknown."""
        assert self.cfg is not None
        client, ref = element.client, element.ref
        with self._managed_lock:
            self._managed_clients[client.session.session_id] = client
        node = self._wpf_describe(
            client,
            ref,
            self._wpf_root_identity(client, ref),
            True,
            self._spy_tree,
            element.process_id,
            "",
            time.monotonic() + self.cfg.inspector.request_timeout,
        )
        with self._node_lock:
            self._wpf_parents.pop(node["nodeId"], None)
        return node

    @staticmethod
    def _with_process_name(item: dict[str, Any]) -> dict[str, Any]:
        """The executable name of a window row: a label chain starts with Process(...)."""
        from wintestkit.uia import win32

        with contextlib.suppress(Exception):
            name = dict(win32.list_processes()).get(item["info"].get("processId"))
            if name:
                item["info"]["processName"] = name
        return item

    def _describe_window_node(
        self, item: dict[str, Any], client: Any, ref: Any, identity: Any | None
    ) -> None:
        """Describe a window row as a window node: its label comes from its root visual.

        ``ref`` is the root visual. The row keeps its UIA identity; ``windowNode`` tells the tree
        to label it ``HwndSource: <x:Name or type>`` with the visual's text as the window title.
        """
        known = identity if identity is not None else self._wpf_root_identity(client, ref)
        x_name = known.x_name or ""
        text, _ = self._wpf_label_data(
            client, ref, (ref.type.full_name, x_name, ""), time.monotonic() + 1.0
        )
        item["windowNode"] = True
        item["hasChildren"] = True
        item["identity"] = {"type": ref.type.full_name, **({"xName": x_name} if x_name else {})}
        if text is not None:
            item["wpfText"] = text
        else:
            item.pop("wpfText", None)

    def _describe_window_nodes(self, nodes: list[dict[str, Any]]) -> None:
        """Window nodes for the WPF roots of attached processes; others keep their Win32 label."""
        from wintestkit import runtime
        from wintestkit.backends.element import WpfElement
        from wintestkit.inspector.probe import current_identity

        assert self.cfg is not None
        if not self.cfg.inspector.enabled:
            return
        budget = time.monotonic() + 3.0
        for item in nodes:
            if item.get("source") != "wpf" or time.monotonic() >= budget:
                continue
            with self._node_lock:
                window = self.nodes.get(item["nodeId"])
            if window is None or isinstance(window, WpfElement):
                continue
            try:
                with runtime.config_scope(self.cfg):
                    client = runtime.inspector_sessions().get(current_identity(window.process_id))
                    if client is None:
                        continue
                    rid, hwnd = runtime.managed_element_identity(cast("UIAElement", window))
                    mapping = client.resolve(rid, hwnd, deadline=time.monotonic() + 1.0)
                    if mapping.status == "exact" and mapping.object_ref is not None:
                        self._describe_window_node(item, client, mapping.object_ref, None)
            except Exception:
                log.debug("Unable to describe the window node of %s", item["nodeId"], exc_info=True)

    def _wpf_root_identity(self, client: Any, ref: Any) -> Any:
        """The identity of a window's root visual: its x:Name, which names the window node."""
        from types import SimpleNamespace

        from wintestkit.inspector.paths import PathSegment

        name = ""
        try:
            values, _ = client.read(
                ref.object_id,
                ref.generation,
                [(PathSegment("property", "Name"),)],
                deadline=time.monotonic() + 1.0,
            )
            value = values[0].value
            if value.status == "ok" and isinstance(value.scalar, str):
                name = value.scalar
        except Exception:
            log.debug("Unable to read the root visual's x:Name", exc_info=True)
        return SimpleNamespace(x_name=name, automation_id="", sibling_index=None)

    def _wpf_describe(
        self,
        client: Any,
        ref: Any,
        identity: Any,
        has_children: bool,
        tree: str,
        process_id: int,
        parent_id: str,
        deadline: float,
    ) -> dict[str, Any]:
        """Register a managed object listed below ``parent_id`` and describe it for the tree.

        The description carries what a label is made of: the type, the x:Name, ``wpf:Text`` and
        ``wpf:Ordinal``.
        """
        from wintestkit.backends.element import WpfElement
        from wintestkit.uia.element import ElementInfo

        text, ordinal = self._wpf_label_data(
            client,
            ref,
            (
                ref.type.full_name,
                identity.x_name if identity else "",
                identity.automation_id if identity else "",
            ),
            deadline,
        )
        self._remember_managed(client.session.session_id, ref.to_json())
        identity_data: dict[str, Any] = {"type": ref.type.full_name}
        if identity is not None:
            if identity.x_name:
                identity_data["xName"] = identity.x_name
            if identity.automation_id:
                identity_data["automationId"] = identity.automation_id
            if identity.sibling_index is not None:
                identity_data["siblingIndex"] = identity.sibling_index
        node_id = _managed_node_id(ref)
        info = ElementInfo(
            identity_data.get("automationId", ""),
            (text or "")[:100],
            ref.type.name,
            ref.type.full_name,
            "WinForms" if ref.is_winforms else "WPF",
            process_id,
            None,
            True,
            False,
            False,
            node_id,
        )
        element = WpfElement(client, ref, process_id)
        with self._node_lock:
            self.nodes[node_id] = element
            self.node_infos[node_id] = info
            self.nodes.move_to_end(node_id)
            if len(self.nodes) > 5000:
                evicted, evicted_node = self.nodes.popitem(last=False)
                self.node_infos.pop(evicted, None)
                self._wpf_text.pop(evicted, None)
                self._wpf_windows.discard(evicted)
                self._release_tree_node(evicted_node)
        description: dict[str, Any] = {
            "nodeId": node_id,
            "info": info.to_dict(),
            "hasChildren": has_children
            or (self._is_hwnd_host(ref) and bool(self._hosted_children(element))),
            "source": _ref_source(ref),
            "identity": identity_data,
        }
        if ref.is_winforms:
            try:
                from wintestkit.uia.win32 import hosted_adapter_index

                adapter_index = hosted_adapter_index(element.managed_window_handle)
                if adapter_index is not None:
                    description["adapterIndex"] = adapter_index
            except Exception:
                log.debug("Unable to identify hosted adapter", exc_info=True)
        if text is not None:
            description["wpfText"] = text
        if ordinal is not None:
            description["wpfOrdinal"] = ordinal
        name_text = self._wpf_name_text(
            client,
            ref,
            (
                ref.type.full_name,
                identity_data.get("xName", ""),
                identity_data.get("automationId", ""),
            ),
            deadline,
        )
        if name_text is not None:
            description["wpfNameText"] = name_text
        with self._node_lock:
            self._wpf_parents[node_id] = parent_id
            self._wpf_descriptions[node_id] = description
            self._wpf_text[node_id] = text
        return description

    def _attached_window(
        self, node: TargetElement, node_id: str
    ) -> tuple[Any, ObjectRef, int] | dict[str, Any]:
        """The inspector's client and root object of a window row, or why there is none."""
        from wintestkit import runtime
        from wintestkit.errors import InspectorError
        from wintestkit.inspector.probe import current_identity

        assert self.cfg is not None
        process_id = self._known_process_id(node_id, node)
        identity = current_identity(process_id)
        registry = runtime.inspector_sessions()
        client = registry.get(identity)
        if client is None:
            session = registry.status(identity)
            if session.state == "faulted" and session.error:
                failure = registry.failure(identity) if hasattr(registry, "failure") else None
                return {"blocked": self._inspector_failure(session.error, failure, process_id)}
            return {"attachRequired": True, "process": identity.to_json()}
        rid, hwnd = runtime.managed_element_identity(cast("UIAElement", node))
        try:
            mapping = client.resolve(
                rid, hwnd, deadline=time.monotonic() + self.cfg.inspector.request_timeout
            )
        except InspectorError as error:
            return {"blocked": self._inspector_failure(error.code, error, process_id)}
        if mapping.status != "exact" or mapping.object_ref is None:
            raise RpcError(-32005, "unknown node id: WPF window mapping is not exact")
        return client, mapping.object_ref, process_id

    def _search_window(self, node_id: str, text: str, tree: str | None) -> dict[str, Any]:
        """The objects of a window row that ``text`` names or types, with their named parents.

        ``tree`` asks for the inspector's objects, as in ``inspect.children``; without it, or for
        a window the inspector does not show, the window is read through UI Automation.
        """
        from wintestkit import runtime
        from wintestkit.backends.element import WpfElement
        from wintestkit.live import window_search
        from wintestkit.uia.com import ensure_com_initialized

        ensure_com_initialized()
        assert self.cfg is not None
        with self._node_lock:
            window = self.nodes.get(node_id)
            managed = tree is not None and node_id in self._wpf_windows
        if window is None or isinstance(window, WpfElement):
            raise RpcError(-32005, "unknown node id")
        text = text.strip()
        matches: list[dict[str, Any]] = []
        if not managed or tree is None:
            result = window_search.walk_elements([window_search.Found(window, ())], text)
            for item in result.found:
                with contextlib.suppress(Exception):  # it closed meanwhile
                    matches.append({"node": self._register(item.element), "path": [*item.path]})
            return {"matches": matches, "complete": result.complete}
        with runtime.config_scope(self.cfg):
            attached = self._attached_window(window, node_id)
            if isinstance(attached, dict):
                return attached
            client, root, process_id = attached
            result = window_search.search_objects(client, root, text, tree=tree)
            complete = result.complete
            self._spy_tree = tree
            for item in result.found:
                node = self._tree_node(WpfElement(client, item.element, process_id))
                if item.automation_id and "identity" in node:
                    node["identity"]["automationId"] = item.automation_id
                matches.append({"node": node, "path": [*item.path]})
            hosts = [
                window_search.Found(peer, host.path)
                for host in window_search.hosts_of(client, root, tree=tree)
                if (peer := self._hosted_window(client, host.element, process_id)) is not None
            ]
            left = window_search.DEFAULT_LIMIT - len(matches)
            if hosts:
                hosted = window_search.walk_elements(hosts, text, limit=left)
                complete = complete and hosted.complete
                for item in hosted.found:
                    with contextlib.suppress(Exception):
                        matches.append(
                            {"node": self._tree_node(item.element), "path": [*item.path]}
                        )
        return {"matches": matches, "complete": complete}

    def _hosted_window(self, client: Any, host: ObjectRef, process_id: int) -> UIAElement | None:
        """The native window an object shows, with the object known so that its rows are found."""
        from wintestkit.backends.element import WpfElement

        element = WpfElement(client, host, process_id)
        try:
            peer = element.as_uia()
            self._managed_tree_node(element)
        except Exception:
            log.debug("Unable to read a hosted window", exc_info=True)
            return None
        return peer

    def _wpf_children(
        self, node: TargetElement, tree: str, page_size: int, page_token: str | None, parent_id: str
    ) -> Any:
        from wintestkit import runtime
        from wintestkit.backends.element import WpfElement

        assert self.cfg is not None
        self._spy_tree = tree
        with runtime.config_scope(self.cfg):
            if not self.cfg.inspector.enabled:
                return {"blocked": self._inspector_failure("inspectorDisabled")}
            if isinstance(node, WpfElement):
                client, ref = node.client, node.ref
                process_id = node.process_id
            else:
                window = self._attached_window(node, parent_id)
                if isinstance(window, dict):
                    return window
                client, ref, process_id = window
                self._remember_managed(client.session.session_id, ref.to_json())
            with self._managed_lock:
                self._managed_clients[client.session.session_id] = client
            output: list[dict[str, Any]] = []
            with self._node_lock:
                parent_info = self.node_infos.get(parent_id)
                if parent_info is not None and parent_id not in self._wpf_descriptions:
                    self._wpf_descriptions[parent_id] = {
                        "nodeId": parent_id,
                        "info": parent_info.to_dict(),
                        "hasChildren": True,
                        "source": _ref_source(ref),
                    }
            host = isinstance(node, WpfElement) and self._is_hwnd_host(ref)
            if host and page_token is not None and page_token.startswith("uia:"):
                from wintestkit.errors import InspectorError

                token = page_token[4:]
                if not token.isascii() or not token.isdecimal():
                    raise InspectorError("invalid page token", code="invalidPageToken")
                offset = int(token)
                hosted = self._hosted_children(node)
                if offset >= len(hosted):
                    raise InspectorError("invalid page token", code="invalidPageToken")
                end = offset + page_size
                result = {"nodes": self._hosted_nodes(hosted[offset:end], parent_id, offset)}
                if end < len(hosted):
                    result["nextPageToken"] = f"uia:{end}"
                return result
            if not isinstance(node, WpfElement) and not ref.is_winforms:
                # A WPF window row is a window node: its only child is the root visual.
                root = self._wpf_root_identity(client, ref)
                probe = client.children(
                    ref.object_id,
                    ref.generation,
                    cast("Any", tree),
                    page_size=1,
                    deadline=time.monotonic() + self.cfg.inspector.request_timeout,
                )
                self._remember_managed(client.session.session_id, ref.to_json())
                return {
                    "nodes": [
                        self._wpf_describe(
                            client,
                            ref,
                            root,
                            probe.items != (),
                            tree,
                            process_id,
                            parent_id,
                            time.monotonic() + 5.0,
                        )
                    ]
                }
            page = client.children(
                ref.object_id,
                ref.generation,
                cast("Any", tree),
                page_size=page_size,
                page_token=page_token,
                deadline=time.monotonic() + self.cfg.inspector.request_timeout,
            )
            text_deadline = time.monotonic() + 5.0
            for child in page.items:
                has_children = (
                    child.has_logical_children if tree == "logical" else child.has_visual_children
                )
                output.append(
                    self._wpf_describe(
                        client,
                        child.object_ref,
                        child.identity,
                        has_children,
                        tree,
                        process_id,
                        parent_id,
                        text_deadline,
                    )
                )
            result: dict[str, Any] = {"nodes": output}
            if page.next_token is not None:
                result["nextPageToken"] = page.next_token
            elif host:
                hosted = self._hosted_children(node)
                remaining = max(0, page_size - len(output))
                output.extend(self._hosted_nodes(hosted[:remaining], parent_id, 0))
                if remaining < len(hosted):
                    result["nextPageToken"] = f"uia:{remaining}"
            return result

    @contextlib.contextmanager
    def _holding_hand_outs(self) -> Generator[None]:
        """Keep the object references a managed request returned, for the spy that receives them.

        The agent counted each hand-out. Left alone, a reference would give its hand-out back as
        soon as the response had been serialised, while the spy still holds the handle; so the
        server holds the references until the spy releases them. A request that fails returns
        nothing to the spy, so its references are simply dropped.
        """
        from wintestkit.inspector.handouts import collect_hand_outs

        with collect_hand_outs() as handed:
            yield
        if handed:
            with self._managed_lock:
                for ref in handed:
                    self._managed_holds.setdefault(ref.session_id, {}).setdefault(
                        ref.object_id, []
                    ).append(ref)

    def _remember_managed(self, session_id: str, value: Any) -> None:
        """Remember only handles actually returned by this authenticated session."""
        if isinstance(value, list):
            for item in cast("list[Any]", value):
                self._remember_managed(session_id, item)
        elif isinstance(value, dict):
            item = cast("dict[str, Any]", value)
            if {"sessionId", "objectId", "generation", "type", "dispatcherId"} <= item.keys():
                if item["sessionId"] != session_id:
                    from wintestkit.errors import InspectorUnavailableError

                    raise InspectorUnavailableError(
                        "Inspector returned an object from another session",
                        code="sessionStale",
                        internal=True,
                    )
                with self._managed_lock:
                    self._managed_objects.setdefault(session_id, {})[item["objectId"]] = item[
                        "generation"
                    ]
            for child in item.values():
                self._remember_managed(session_id, child)

    def _managed_client(self, session_id: str) -> InspectorClient:
        from wintestkit import runtime
        from wintestkit.errors import InspectorUnavailableError

        with self._managed_lock:
            client = self._managed_clients.get(session_id)
        if client is None or runtime.inspector_sessions().get(client.session.process) is not client:
            lost_app = None
            if client is not None:
                from wintestkit.inspector.messages import process_app

                lost_app = process_app(client.session.process.pid)
            with self._managed_lock:
                if self._spy_selection and self._spy_selection[1].session_id == session_id:
                    self._clear_managed_spy()
                self._managed_clients.pop(session_id, None)
                self._managed_objects.pop(session_id, None)
                self._managed_holds.pop(session_id, None)
            lost = InspectorUnavailableError(
                "Inspector session is no longer attached", code="sessionStale"
            )
            if lost_app is not None:
                lost.set_app(lost_app)
            raise lost
        return client

    @staticmethod
    def _wpf_node_gone(node: Any) -> bool:
        """True when a live session reports the element gone.

        A closed session (detached, or its process exited) cannot answer, so its nodes keep their
        process id: Attach identifies the selected node to open a new session.
        """
        from wintestkit.errors import InspectorUnavailableError

        if node.client.session.state != "ready":
            return False
        try:
            return not node.is_alive()
        except InspectorUnavailableError as error:
            if error.code in ("sessionStale", "notAttached"):
                return False
            raise

    def _release_managed_objects(self) -> None:
        """Invalidate server-held leases on refresh without detaching the session."""
        assert self.cfg is not None
        from wintestkit.backends.element import WpfElement

        with self._node_lock:
            for node_id, node in list(self.nodes.items()):
                if isinstance(node, WpfElement):
                    node.release()
                    del self.nodes[node_id]
                    self.node_infos.pop(node_id, None)
            self._wpf_windows.clear()
            self._wpf_parents.clear()
            self._wpf_descriptions.clear()
            self._wpf_text.clear()
        with self._managed_lock:
            if isinstance(self._spy_retained_node, WpfElement):
                self._spy_retained_node.release()
            self._clear_managed_spy()
            self._managed_objects = {}
            holds, self._managed_holds = self._managed_holds, {}
            clients = dict(self._managed_clients)
        # Dropped nodes give their own hand-outs back when they are collected; the spy's are
        # released here, by count, so the next selection starts from nothing.
        for session_id, held in holds.items():
            client = clients.get(session_id)
            if client is None:
                continue
            with contextlib.suppress(WtkError):
                client.release_refs(
                    [ref for refs in held.values() for ref in refs],
                    deadline=time.monotonic() + self.cfg.inspector.request_timeout,
                )

    def _dispatch_managed(self, method: str, params: dict[str, Any]) -> Any:
        from wintestkit import runtime
        from wintestkit.errors import InspectorUnavailableError
        from wintestkit.inspector.models import ProcessIdentity, parse_path
        from wintestkit.inspector.probe import current_identity, identify

        assert self.cfg is not None
        with runtime.config_scope(self.cfg), self._holding_hand_outs():
            if method == "inspect.managed.detach":
                session_id = params["sessionId"]
                with self._managed_lock:
                    if self._spy_selection and self._spy_selection[1].session_id == session_id:
                        self._clear_managed_spy()
                    client = self._managed_clients.pop(session_id, None)
                    self._managed_objects.pop(session_id, None)
                    self._managed_holds.pop(session_id, None)
                if client is not None:
                    client.close()
                return {"detached": True}
            if method == "inspect.managed.identify":
                from wintestkit.backends.element import WpfElement

                with self._node_lock:
                    selected = self.nodes.get(params["nodeId"])
                if isinstance(selected, WpfElement):
                    if self._wpf_node_gone(selected):
                        raise RpcError(-32005, "unknown node id")
                    pid = selected.process_id
                else:
                    pid = self._window_process_id(params["nodeId"])
                    if pid is None:
                        pid = self._node(params["nodeId"]).process_id
                facts = identify(pid)
                return {
                    "process": facts.identity.to_json(),
                    "executable": facts.executable,
                    "runtime": facts.runtime,
                    "architecture": facts.architecture,
                    "wpfLoaded": facts.wpf_loaded,
                    "winformsLoaded": facts.winforms_loaded,
                    "appUnderTest": self._is_app_under_test(facts) or self._is_companion(facts),
                }
            runtime.require_managed()
            if method in {"inspect.managed.attach", "inspect.managed.status"}:
                identity = ProcessIdentity.from_json(params["process"])
                registry = runtime.inspector_sessions()
                if method == "inspect.managed.attach":
                    options = {"spy_invoke": True} if "hostCapability" in params else {}
                    client = runtime.attach_managed(
                        identity,
                        deadline=time.monotonic() + self.cfg.inspector.attach_timeout,
                        **options,
                    )
                    session = client.session
                    if session.state != "ready":
                        from wintestkit.errors import InspectorUnavailableError

                        raise InspectorUnavailableError(
                            f"Inspector attachment ended in state {session.state}",
                            code=session.error or "attachFailed",
                        )
                else:
                    session = registry.status(identity)
                    if session.state == "faulted" and session.error:
                        from wintestkit.errors import InspectorUnavailableError

                        raise InspectorUnavailableError(
                            "Inspector session is faulted", code=session.error
                        )
                    client = registry.get(identity) if session.state == "ready" else None
                if client is not None:
                    with self._managed_lock:
                        self._managed_clients[client.session.session_id] = client
                return session.to_json()
            if method.startswith("inspect.managed.spy") and method in {
                "inspect.managed.spySelect",
                "inspect.managed.spyPrepareInvoke",
                "inspect.managed.spyInvoke",
            }:
                if method == "inspect.managed.spySelect":
                    return self._dispatch_spy_invoke(method, params)
                with self._managed_lock:
                    return self._dispatch_spy_invoke(method, params)
            session_id = params["sessionId"]
            client = self._managed_client(session_id)
            deadline = time.monotonic() + self.cfg.inspector.request_timeout
            if method == "inspect.managed.keepalive":
                # An empty release touches no application objects or property getters.
                client.release([], deadline=deadline)
                result = {"alive": True}
            elif method == "inspect.managed.resolve":
                from wintestkit.backends.element import WpfElement

                with self._node_lock:
                    selected = self.nodes.get(params["nodeId"])
                if isinstance(selected, WpfElement):
                    # A detached session's node is stale, not dead: check that first.
                    if selected.ref.session_id != session_id:
                        raise InspectorUnavailableError(
                            "Selected element belongs to another session", code="objectStale"
                        )
                    if self._wpf_node_gone(selected):
                        raise RpcError(-32005, "unknown node id")
                    node = selected
                else:
                    node = self._node(params["nodeId"])
                if current_identity(node.process_id) != client.session.process:
                    raise InspectorUnavailableError(
                        "Selected element belongs to another process identity", code="processReused"
                    )
                if isinstance(node, WpfElement):
                    result = {
                        "status": "exact",
                        "process": client.session.process.to_json(),
                        "object": node.ref.to_json(),
                        "source": _ref_source(node.ref),
                    }
                else:
                    runtime_id, hwnd = runtime.managed_element_identity(node)
                    result = client.resolve(runtime_id, hwnd, deadline=deadline).to_json()
            elif method == "inspect.managed.roots":
                result = client.roots(
                    page_size=params.get("pageSize"),
                    page_token=params.get("pageToken"),
                    deadline=deadline,
                ).to_json()
            else:
                object_id = cast("str", params.get("objectId", ""))
                with self._managed_lock:
                    handles = self._managed_objects.get(session_id, {})
                    if object_id and handles.get(object_id) != params["generation"]:
                        raise InspectorUnavailableError(
                            "Object is not held by this session", code="objectStale"
                        )
                    if method == "inspect.managed.release" and any(
                        item not in handles for item in params["objectIds"]
                    ):
                        raise InspectorUnavailableError(
                            "Object is not held by this session", code="objectStale"
                        )
                if method == "inspect.managed.children":
                    result = client.children(
                        object_id,
                        params["generation"],
                        params["tree"],
                        page_size=params.get("pageSize"),
                        page_token=params.get("pageToken"),
                        deadline=deadline,
                    ).to_json()
                elif method == "inspect.managed.members":
                    result = client.members(
                        object_id,
                        params["generation"],
                        page_size=params.get("pageSize"),
                        page_token=params.get("pageToken"),
                        deadline=deadline,
                    ).to_json()
                elif method == "inspect.managed.items":
                    result = client.items(
                        object_id,
                        params["generation"],
                        page_size=params.get("pageSize"),
                        page_token=params.get("pageToken"),
                        deadline=deadline,
                    ).to_json()
                elif method == "inspect.managed.styling":
                    result = client.styling(
                        object_id, params["generation"], deadline=deadline
                    ).to_json()
                elif method == "inspect.managed.resource":
                    result = client.resource(
                        object_id,
                        params["generation"],
                        scope=params["scope"],
                        key=params["key"],
                        key_kind=params["keyKind"],
                        index=params.get("index"),
                        deadline=deadline,
                    ).to_json()
                elif method == "inspect.managed.events":
                    result = client.events(
                        object_id,
                        params["generation"],
                        page_size=params.get("pageSize"),
                        page_token=params.get("pageToken"),
                        deadline=deadline,
                    ).to_json()
                elif method == "inspect.managed.spyMethods":
                    result = client.spy_methods(
                        object_id,
                        params["generation"],
                        page_size=params.get("pageSize"),
                        page_token=params.get("pageToken"),
                        deadline=deadline,
                    ).to_json()
                elif method in {"inspect.managed.spyRead", "inspect.managed.read"}:
                    valid: list[tuple[PathSegment, ...]] = []
                    indices: list[int] = []
                    merged: list[Any] = [None] * len(params["paths"])
                    for index, path in enumerate(params["paths"]):
                        try:
                            valid.append(parse_path(path))
                            indices.append(index)
                        except (ValueError, TypeError, OverflowError, UnicodeError):
                            merged[index] = {
                                "path": path,
                                "value": {
                                    "status": "error",
                                    "kind": "unavailable",
                                    "declaredType": "",
                                    "runtimeType": "",
                                    "errorMessage": "This path is invalid or too long to read.",
                                },
                            }
                    if valid:
                        if method == "inspect.managed.spyRead":
                            read_result = self._spy_read(
                                client, object_id, params["generation"], valid, deadline
                            )
                        else:
                            values, read_id = client.read(
                                object_id, params["generation"], valid, deadline=deadline
                            )
                            read_result = {
                                "values": [value.to_json() for value in values],
                                "readId": read_id,
                            }
                        for index, value in zip(indices, read_result["values"], strict=True):
                            merged[index] = value
                        read_id = read_result["readId"]
                    else:
                        read_id = secrets.token_hex(16)
                    result = {"values": merged, "readId": read_id}
                elif method == "inspect.managed.bindings":
                    bindings = client.bindings(
                        object_id, params["generation"], params["memberKeys"], deadline=deadline
                    )
                    result = {"bindings": [binding.to_json() for binding in bindings]}
                elif method == "inspect.managed.release":
                    from wintestkit.backends.element import WpfElement

                    with self._node_lock, self._managed_lock:
                        protected = {
                            node.ref.object_id
                            for node in self.nodes.values()
                            if isinstance(node, WpfElement) and node.ref.session_id == session_id
                        }
                        if self._spy_selection and self._spy_selection[1].session_id == session_id:
                            protected.add(self._spy_selection[1].object_id)
                            if self._spy_selection[1].object_id in params["objectIds"]:
                                self._spy_ticket = None
                        ids = [item for item in params["objectIds"] if item not in protected]
                        held = self._managed_holds.get(session_id, {})
                        refs = [ref for item in ids for ref in held.pop(item, [])]
                        for item in ids:
                            self._managed_objects.get(session_id, {}).pop(item, None)
                    # Outside the locks: a busy target can take the whole request timeout. Only
                    # what the spy was handed is given back, so a wrapper that holds the same
                    # object keeps its own hand-out.
                    released = client.release_refs(refs, deadline=deadline).released if refs else 0
                    result = {"releasedCount": released}
                else:
                    raise RpcError(-32601, "method not found")
            self._remember_managed(session_id, result)
            return result

    @staticmethod
    def _spy_read(
        client: InspectorClient,
        object_id: str,
        generation: int,
        paths: list[tuple[Any, ...]],
        deadline: float,
    ) -> dict[str, Any]:
        """Read the getters of one object for the Properties sidebar's automatic read.

        Every getter gets ``SPY_GETTER_LIMIT``; the whole request gets ``SPY_READ_BUDGET``. The
        properties go to the application as one batched request. If that batch runs into its
        limit, a getter hangs or the application is busy, so the properties are read again one by
        one: the slow ones answer "timeout" for their own row and the rest still arrive. Fields
        are always read one by one, the inspector has no batched field read.
        """
        from wintestkit.errors import InspectorDeadlineError, InspectorError
        from wintestkit.inspector.models import PathValue, Value

        def slow(error: InspectorError) -> bool:
            """The application did not answer in time: a hung getter or a busy UI thread."""
            return isinstance(error, InspectorDeadlineError) or error.code in _APPLICATION_SLOW

        budget = min(deadline, time.monotonic() + SPY_READ_BUDGET)
        values: dict[int, PathValue] = {}
        read_id = ""
        stalled = False

        def timeout(index: int) -> PathValue:
            return PathValue(paths[index], Value("timeout", "unavailable", "", ""))

        def one(index: int) -> PathValue:
            nonlocal stalled
            if stalled or time.monotonic() >= budget:
                return timeout(index)
            single = (
                client.spy_field_read
                if len(paths[index]) == 1 and paths[index][0].kind == "field"
                else client.read
            )
            limit = min(budget, time.monotonic() + SPY_GETTER_LIMIT)
            try:
                found, _ = single(object_id, generation, [paths[index]], deadline=limit)
            except InspectorError as error:
                if not slow(error):
                    raise
                stalled = error.code in {"timeout", "dispatcherUnavailable"} and error.details.get(
                    "reason"
                ) in {"workTimeout", "earlierWorkRunning"}
                return timeout(index)
            return found[0]

        batched = [
            index
            for index, path in enumerate(paths)
            if not (len(path) == 1 and path[0].kind == "field")
        ]
        if len(batched) > 1 and time.monotonic() < budget:
            limit = min(budget, time.monotonic() + SPY_GETTER_LIMIT + 0.02 * len(batched))
            try:
                found, read_id = client.read(
                    object_id, generation, [paths[index] for index in batched], deadline=limit
                )
                values.update(zip(batched, found, strict=True))
            except InspectorError as error:
                if not slow(error):
                    raise
                stalled = error.code in {"timeout", "dispatcherUnavailable"} and error.details.get(
                    "reason"
                ) in {"workTimeout", "earlierWorkRunning"}
        for index in range(len(paths)):
            if index not in values:
                values[index] = one(index)
        return {
            "values": [values[index].to_json() for index in range(len(paths))],
            "readId": read_id or secrets.token_hex(16),
        }

    def _dispatch_spy_invoke(self, method: str, params: dict[str, Any]) -> Any:
        from wintestkit.inspector.client import validate_spy_arguments
        from wintestkit.inspector.models import ObjectRef

        assert self.cfg is not None
        if method == "inspect.managed.spySelect":
            if "sessionId" not in params:
                return {"canInvoke": False}
            mapping = self._dispatch_managed(
                "inspect.managed.resolve",
                {"sessionId": params["sessionId"], "nodeId": params["nodeId"]},
            )
            client = self._managed_client(params["sessionId"])
            if mapping.get("status") == "exact" and "object" in mapping:
                ref = ObjectRef.from_json(mapping["object"])
                if ref.session_id != params["sessionId"]:
                    raise RpcError(-32000, "Spy selection unavailable")
                with self._managed_lock:
                    if (
                        self._managed_objects.get(ref.session_id, {}).get(ref.object_id)
                        != ref.generation
                    ):
                        raise RpcError(-32000, "Spy selection unavailable")
                    if not self._spy_selection or (
                        self._spy_selection[1].session_id,
                        self._spy_selection[1].object_id,
                    ) != (ref.session_id, ref.object_id):
                        self._spy_retained_node = None
                    self._spy_selection = (client, ref)
            return {
                "canInvoke": self._spy_selection is not None
                and bool(getattr(client, "_spy_invoke_available", False)),
                "mapping": mapping,
            }
        selection = self._spy_selection
        if selection is None:
            raise RpcError(-32000, "Spy selection unavailable")
        client, ref = selection
        if (
            self._managed_client(ref.session_id) is not client
            or not getattr(client, "_spy_invoke_available", False)
            or self._managed_objects.get(ref.session_id, {}).get(ref.object_id) != ref.generation
        ):
            self._clear_managed_spy()
            raise RpcError(-32000, "Spy selection unavailable")
        if method == "inspect.managed.spyPrepareInvoke":
            self._spy_ticket = None
            if (params["sessionId"], params["objectId"], params["generation"]) != (
                ref.session_id,
                ref.object_id,
                ref.generation,
            ):
                raise RpcError(-32000, "Spy selection unavailable")
            ticket = secrets.token_urlsafe(32)
            self._spy_ticket = (
                ticket,
                time.monotonic() + 30,
                client,
                ref,
                params["memberKey"],
                validate_spy_arguments(params["arguments"]),
            )
            return {"ticket": ticket}
        ticket_state = self._spy_ticket
        self._spy_ticket = None
        if (
            ticket_state is None
            or not hmac.compare_digest(ticket_state[0], params["ticket"])
            or time.monotonic() >= ticket_state[1]
            or ticket_state[2] is not client
            or ticket_state[3] != ref
        ):
            raise RpcError(-32000, "Spy ticket unavailable")
        deadline = time.monotonic() + self.cfg.inspector.request_timeout
        invoke_method = "_spy_invoke"
        audit, result, text = getattr(client, invoke_method)(
            ref,
            ticket_state[4],
            ticket_state[5],
            timeout_ms=min(2000, max(1, int(self.cfg.inspector.request_timeout * 1000))),
            deadline=deadline,
        )
        response = {"audit": audit.to_json(), "result": result.to_json()}
        if text is not None:
            response["text"] = text
        self._remember_managed(ref.session_id, response)
        return response

    def stop_spy(self, expected_epoch: int | None = None) -> None:
        with self._spy_lock:
            if expected_epoch is not None and expected_epoch != self._spy_epoch:
                return
            self._spy_epoch += 1
            session, self.spy = self.spy, None
        if session is not None:
            session.stop()

    def _register_nodes(
        self,
        elements: list[UIAElement] | list[UIAElement | None],
        errors: list[dict[str, Any]] | None = None,
        source_indices: list[int] | None = None,
        parent_id: str | None = None,
        start_index: int = 0,
    ) -> list[dict[str, Any]]:
        from wintestkit.uia import win32

        nodes: list[dict[str, Any]] = []
        names = dict(win32.list_processes())
        errors = list(errors or [])
        for index, element in enumerate(elements):
            if element is None:
                continue
            try:
                fallback_id = None if parent_id is None else f"{parent_id}~{index + start_index}"
                node = self._register(element, fallback_id)
                name = names.get(node["info"].get("processId"))
                if name:
                    node["info"]["processName"] = name
                nodes.append(node)
            except Exception as exc:
                errors.append(
                    {
                        "index": source_indices[index] if source_indices is not None else index,
                        "message": str(exc),
                    }
                )
        if errors:
            raise RpcError(
                -32005,
                "some elements are unavailable",
                {"nodes": nodes, "complete": False, "errors": errors},
            )
        return nodes

    def _app_status(
        self,
        app: App | None,
        pids: list[int],
        windows: list[UIAElement] | None = None,
        companions: dict[str, list[int]] | None = None,
    ) -> dict[str, Any]:
        """``pids`` are the application's own processes; its companions are reported apart."""
        with self._app_state_lock:
            running = set(pids)
            owned = (
                bool(running)
                and self._owned_app_pids is not None
                and running <= self._owned_app_pids
            )
            if (
                app is self.app
                and self._owned_app_pids is not None
                and not running.intersection(self._owned_app_pids)
            ):
                self._owned_app_pids = None
                self._owned_app_identities.clear()
        status: dict[str, Any] = {"running": bool(pids), "pids": pids, "owned": owned}
        if app is not None and app.companions and pids:
            if companions is None:
                companions = app.companion_processes()
            earlier = app.earlier_companion_processes()
            status["companions"] = [
                {"process": name, "pids": found}
                | ({"earlierPids": earlier[name]} if name in earlier else {})
                for name, found in companions.items()
            ]
        if app is not None:
            if windows is None:
                with contextlib.suppress(WtkError):
                    status["mainWindowTitle"] = app.main_window().name
            else:
                from wintestkit.uia import win32

                for window in windows:
                    try:
                        if window.control_type == "Window" and not win32.window_owner(
                            window.native_window_handle
                        ):
                            status["mainWindowTitle"] = window.name
                            break
                    except Exception:
                        continue
        return status

    @staticmethod
    def _inspector_sessions(pids: list[int], allowed: int) -> dict[str, Any]:
        """The processes among ``pids`` that WinTestKit is inspecting, with their session counts.

        ``allowed`` is ``inspector.max_connections``. An agent that takes fewer sessions than that
        reports its own limit.
        """
        from wintestkit.errors import InspectorError
        from wintestkit.inspector import probe

        sessions: list[dict[str, int]] = []
        for pid in dict.fromkeys(pids):
            try:
                count, limit = probe.agent_sessions(pid)
            except InspectorError:
                continue  # the count is a detail: a process that can't be read shows none
            if count:
                sessions.append({"processId": pid, "count": count, "limit": min(limit, allowed)})
        return {"sessions": sessions}

    def dispatch(self, method: str, params: dict[str, Any], arrived: int | None = None) -> Any:
        """Answer one request. ``arrived`` is the picker's epoch, or the boxes' turn, at the time
        the request was received.
        """
        from wintestkit.targets import ModuleLoader, Target, check_page, resolve_target

        if method == "shutdown":
            from wintestkit import runtime

            with self._managed_rpc_lock, self._managed_lock:
                runtime.reset()
                self._clear_managed_spy()
                self._managed_clients.clear()
                self._managed_objects.clear()
                self._managed_holds.clear()
            self.stop_spy()
            self._parent_boxes.hide()
            self._page_boxes.hide()
            self._stopping.set()
            return None
        if method == "initialize":
            if self.cfg is not None:
                raise RpcError(-32600, "already initialized")
            cfg = load_config(Path(params["root"]))
            loader = ModuleLoader(cfg)
            if cfg.found and cfg.object_previews and (cfg.root / "object-previews").is_dir():
                sync_object_previews_ignore(cfg.root, cfg.object_previews_share)
            settings: dict[str, Any] = {
                "found": cfg.found,
                "launch": cfg.launch,
                "timeout": cfg.timeout,
                "reportDir": str(cfg.report_dir),
                "inspectorEnabled": cfg.inspector.enabled,
            }
            if cfg.app is not None:
                app_settings: dict[str, Any] = {
                    "path": str(cfg.app.path) if cfg.app.path is not None else "",
                    "process": cfg.app.process_name,
                }
                if cfg.app.companions:
                    app_settings["companions"] = list(cfg.app.companions)
                settings["app"] = app_settings
            self.cfg, self.loader = cfg, loader
            if self._spy_host_capability is not None:
                from wintestkit import runtime

                # Starting the app connects before the Spy does, and the Spy uses that connection.
                runtime.serve_spy()
            managed_available = False
            try:
                from wintestkit.inspector.payload import load_payload

                load_payload().verify()
                managed_available = True
            except Exception:
                pass
            return {
                "protocolVersion": PROTOCOL_VERSION,
                "wintestkitVersion": __version__,
                "python": platform.python_version(),
                "config": settings,
                # spyScope: spy.start takes includeOtherApps and reports spy.outOfScope.
                # parentBoxes: inspect.showParents, inspect.emphasizeParent, inspect.hideParents.
                # pageBoxes: inspect.showPageBoxes, inspect.colorPageBoxes, inspect.hidePageBoxes,
                # inspect.pageBoxOpened.
                # inspectorSessions: inspect.sessions.
                # liveActions: inspect.actions, inspect.act.
                "capabilities": {
                    "managedInspector": managed_available,
                    "spyScope": True,
                    "parentBoxes": True,
                    "pageBoxes": True,
                    "inspectorSessions": True,
                    "liveActions": True,
                },
            }
        if self.cfg is None or self.loader is None:
            raise RpcError(-32600, "not initialized")
        if method.startswith("inspect.managed."):
            # Only changing the attachment is serialized. Reading an object, the keepalive and the
            # rest must never queue behind a slow attach or another read.
            if method in _MANAGED_LIFECYCLE:
                with self._managed_rpc_lock:
                    return self._dispatch_managed(method, params)
            return self._dispatch_managed(method, params)
        if method == "spy.stop":
            self.stop_spy()
            return None
        if method == "inspect.hideParents":
            self._parent_boxes.hide()
            return None
        if method == "inspect.emphasizeParent":
            self._parent_boxes.emphasize(params.get("nodeId"))
            return None
        if method == "inspect.showParents":
            return self._show_parents(params["nodeId"], arrived)
        if method == "inspect.hidePageBoxes":
            self._page_boxes.hide()
            return None
        if method == "inspect.showPageBoxes":
            self._show_page_boxes(arrived, params)
            return None
        if method == "inspect.colorPageBoxes":
            self._page_boxes.recolor(params["color"])
            return None
        if method == "inspect.sessions":
            return self._inspector_sessions(
                params["processIds"], self.cfg.inspector.max_connections
            )
        if method == "discover":
            from wintestkit.discovery import discover

            overrides = {Path(path): source for path, source in params.get("overrides", {}).items()}
            return discover(self.cfg.root, overrides=overrides).to_dict()
        if method == "app.status":
            # Status is read concurrently with the ordered worker; do not mutate app state.
            from wintestkit.app import App

            app = self.app
            if app is not None and not app.is_running():
                app = None
            if app is None and self.cfg.app is not None:
                with contextlib.suppress(AppNotRunningError):
                    app = App.attach(
                        process=self.cfg.app.process_name, companions=self.cfg.app.companions
                    )
            pids = app.pids if app is not None else []
            status = self._app_status(app, pids, [])
            from wintestkit.uia import win32

            status["elevated"] = win32.current_process_is_elevated()
            if pids:
                # Without administrator rights, Windows can refuse even this question about an
                # application that has them.
                refused = not status["elevated"]
                rights = [win32.process_is_elevated(pid) for pid in pids]
                status["appElevated"] = any(refused if has is None else has for has in rights)
                # GetWindowText reads another process's caption without messaging its UI thread,
                # so a hung app still reports its title here.
                for hwnd in win32.top_level_windows(set(pids)):
                    title = "" if win32.window_owner(hwnd) else win32.window_text(hwnd)
                    if title:
                        status["mainWindowTitle"] = title
                        break
            return status
        if method == "app.launch":
            # With app.close_existing, launch_app closes a running copy first, as a test run does;
            # attaching to that copy here would skip it.
            replacing = self.cfg.app is not None and self.cfg.app.close_existing
            app = None if replacing else self._app(False)
            if app is None:
                from wintestkit.pytest_plugin import launch_app

                app = launch_app(
                    self.cfg,
                    progress=lambda stage: self.notify("app.starting", {"stage": stage}),
                    elevated=params.get("elevated"),
                )
                if replacing:
                    with self._node_lock:
                        self.nodes.clear()
                        self.node_infos.clear()
                with self._app_state_lock:
                    self.app = app
                    self._owned_app_pids = (set(app.pids) or None) if app.launched else None
                from wintestkit.inspector.probe import current_identity

                self._owned_app_identities.clear()
                if app.launched:
                    for pid in app.pids:
                        with contextlib.suppress(Exception):
                            self._owned_app_identities.add(current_identity(pid))
            return {"pids": app.pids}
        if method == "app.processes":
            from wintestkit.uia import win32

            # background also lists processes without a window, such as a hidden companion.
            listed = (
                win32.running_processes()
                if params.get("background")
                else win32.windowed_processes()
            )
            frameworks = win32.process_frameworks()
            listing: list[dict[str, Any]] = []
            for name, pids, title in listed:
                process = {"name": name, "pids": pids, "windowTitle": title}
                framework = next((frameworks[pid] for pid in pids if pid in frameworks), None)
                if framework is not None:
                    process["framework"] = framework
                listing.append(process)
            return {"processes": listing}
        if method == "app.close":
            app = self._app(False)
            if app is not None:
                app.close(timeout=self.cfg.app.close_timeout if self.cfg.app is not None else 10)
                if app.is_running():
                    # Only an app WinTestKit launched is killed; one it attached to can stay open
                    # behind a prompt, and a restart would then attach to it again.
                    raise AppError(
                        f"{app.process_name} did not close. Resolve its prompt and try again."
                    )
                with self._app_state_lock:
                    self.app = None
                    self._owned_app_pids = None
                    self._owned_app_identities.clear()
                with self._node_lock:
                    self.nodes.clear()
                    self.node_infos.clear()
            return None
        if method == "flow.run":
            from wintestkit.live import generations
            from wintestkit.targets import TargetError, run_flow

            app = self._app()
            assert app is not None
            file = (self.cfg.root / Path(params["file"])).resolve()
            arguments = params.get("arguments", {})
            if not isinstance(arguments, dict):
                raise RpcError(-32602, "flow arguments must be an object")
            flow_arguments = cast("dict[str, Any]", arguments)
            try:
                result = run_flow(app, self.loader, file, params["name"], flow_arguments)
            except TargetError:
                raise  # the flow was not found or cannot be called: it never ran
            except BaseException:
                generations.record_app_navigation(app)
                raise
            # The flow drove the app: references made before it must not resolve any more.
            generations.record_app_navigation(app)
            return result.to_dict()
        if method == "page.presence":
            from wintestkit.targets import page_presence

            app = self._app()
            assert app is not None
            pages = [
                ((self.cfg.root / Path(item["file"])).resolve(), item["page"])
                for item in params["pages"]
            ]
            cancelled: threading.Event | None = getattr(self._request_scope, "cancelled", None)
            results = page_presence(
                app, self.loader, pages, cancelled.is_set if cancelled is not None else None
            )
            if cancelled is not None and cancelled.is_set():
                raise RpcError(-32800, "request cancelled")
            return {"results": [r.to_dict() for r in results]}
        if method in ("element.highlight", "element.check", "element.locate", "page.check"):
            app = self._app()
            assert app is not None
            file = Path(params["file"])
            file = (self.cfg.root / file).resolve()
            if method == "page.check":
                # How far the check has got, so the editor can show it while a long page runs.
                def checking(done: int, total: int, qualname: str) -> None:
                    self.notify(
                        "page.checkProgress",
                        {
                            "file": params["file"],
                            "page": params["page"],
                            "done": done,
                            "total": total,
                            "element": qualname,
                        },
                    )

                return {
                    "results": [
                        result.to_dict()
                        for result in check_page(
                            app, self.loader, file, params["page"], capture=True, progress=checking
                        )
                    ]
                }
            if method == "element.check":
                from wintestkit.engine.diagnose import MAX_CANDIDATES, listing_matches

                with listing_matches(params.get("maxMatches", MAX_CANDIDATES)):
                    return resolve_target(
                        app, self.loader, Target(file, params["qualname"]), timeout=0, capture=True
                    ).to_dict()
            result = resolve_target(app, self.loader, Target(file, params["qualname"]), timeout=0)
            response = result.to_dict()
            if method == "element.locate":
                if result.status == "found" and result.uia is not None:
                    self._spy_tree = params.get("tree", "visual")
                    response["node"] = self._tree_node(result.uia)
                return response
            if result.status == "found":
                if result.uia is not None:
                    response.update(self._highlight(result.uia, params, raise_window=True))
                else:
                    self._flash(result.element.rect if result.element is not None else None, params)
            return response
        if method == "inspect.coverage":
            from wintestkit.backends.element import WpfElement
            from wintestkit.backends.mapping import map_runtime_ids
            from wintestkit.coverage import DEFAULT_BUDGET_SECONDS

            app = self._app(False)
            if app is None:
                return {"covered": {}, "pending": []}
            with self._node_lock:
                infos = {
                    node_id: self.node_infos[node_id]
                    for node_id in params["nodeIds"]
                    if node_id in self.node_infos
                }
                selected_nodes = {node_id: self.nodes.get(node_id) for node_id in infos}
            aliases: dict[str, list[str]] = {
                node_id: [node_id]
                for node_id, selected_node in selected_nodes.items()
                if not isinstance(selected_node, WpfElement)
            }
            elements: dict[str, Any] = {node_id: selected_nodes[node_id] for node_id in aliases}
            groups: dict[int, list[tuple[int, ...]]] = {}
            unresolved: list[tuple[str, WpfElement, tuple[int, tuple[int, ...]]]] = []
            peerless: list[tuple[str, WpfElement]] = []

            def ask_about(node_id: str, element: WpfElement, info: ElementInfo) -> None:
                infos[info.runtime_id] = info
                elements[info.runtime_id] = element
                aliases.setdefault(info.runtime_id, []).append(node_id)

            for node_id, selected_node in selected_nodes.items():
                if not isinstance(selected_node, WpfElement):
                    continue
                del infos[node_id]
                state = selected_node.state()
                if selected_node.unmapped or not state.window_handle or not state.uia_runtime_id:
                    peerless.append((node_id, selected_node))
                    continue
                key = (state.window_handle, state.uia_runtime_id)
                peer = selected_node.cached_uia
                if peer is not None:
                    try:
                        if not peer.is_alive() or peer.runtime_id != ".".join(map(str, key[1])):
                            peer = None
                    except Exception:
                        peer = None
                if peer is None:
                    selected_node.cached_uia = None
                    groups.setdefault(key[0], []).append(key[1])
                    unresolved.append((node_id, selected_node, key))
                    continue
                ask_about(node_id, selected_node, peer.info())
            mapped = map_runtime_ids(groups) if groups else {}
            for node_id, selected_node, key in unresolved:
                peer = mapped.get(key)
                if peer is None:
                    # Searching the window again for each call costs more than all the rest. Should
                    # a peer appear later, the answer is the same: it has the id asked about here.
                    selected_node.unmapped = True
                    peerless.append((node_id, selected_node))
                    continue
                selected_node.cached_uia = peer
                ask_about(node_id, selected_node, peer.info())
            # UI Automation has no element for these (a panel), or lists it under another id (a
            # hosted control, a tab), so they are asked about as the inspector sees them. That is
            # a request for each the first time: what is not read in time is left for the next call.
            unread: list[str] = []
            deadline = time.monotonic() + DEFAULT_BUDGET_SECONDS
            for index, (node_id, selected_node) in enumerate(peerless):
                if index and time.monotonic() >= deadline:
                    unread = [node_id for node_id, _ in peerless[index:]]
                    break
                try:
                    info = selected_node.info()
                except (WtkError, OSError):
                    log.debug("Unable to read %s for its definitions", node_id, exc_info=True)
                    continue
                ask_about(node_id, selected_node, info)
            result = self._coverage().covered_nodes(app, infos, elements=elements)
            result["covered"] = {
                alias: value
                for key, value in result["covered"].items()
                for alias in aliases.get(key, [key])
            }
            result["pending"] = [
                alias for key in result["pending"] for alias in aliases.get(key, [key])
            ] + unread
            return result
        if method in ("inspect.roots", "inspect.refresh"):
            self._winforms_support.clear()
            if self.coverage is not None:
                self.coverage.invalidate()
            app = self._app(False)
            own_pids = list(app.pids) if app is not None else []
            windows = self._app_windows(app) if app is not None else []
            companions = app.companion_processes() if app is not None and own_pids else {}
            status = (
                self._app_status(app, own_pids, windows, companions)
                if method == "inspect.refresh"
                else None
            )
            # The selected app is the application with its companions: their windows follow its own.
            companion_pids = sorted(pid for found in companions.values() for pid in found)
            pids = own_pids + companion_pids
            if companion_pids:
                from wintestkit.errors import UIAError
                from wintestkit.uia import element, win32

                for hwnd in win32.top_level_windows(set(companion_pids)):
                    try:
                        windows.append(element.from_handle(hwnd))
                    except UIAError:
                        continue  # the window closed while enumerating
            if "foregroundForProcessId" in params:
                from wintestkit.uia import element, win32

                hwnd = win32.foreground_window_for_process(params["foregroundForProcessId"])
                if hwnd is None:
                    raise RpcError(
                        -32001,
                        "Focus the VS Code window hosting WinTestKit, "
                        "then reopen the Spy tutorial.",
                    )
                nodes = self._register_nodes([element.from_handle(hwnd)])
                self._mark_roots(nodes)
                return {"nodes": nodes, "status": status} if status is not None else nodes
            include_other = params.get("includeOtherApps", False)
            roots: list[UIAElement | None]
            if not include_other:
                roots = list(windows)
                source_indices = list(range(len(roots)))
            else:
                from wintestkit.errors import UIAError
                from wintestkit.uia import element, win32

                desktop: list[UIAElement | None] = []
                for hwnd in win32.desktop_windows():
                    if win32.window_pid(hwnd) == os.getpid():
                        continue  # this server's own outlines are not part of any application
                    try:
                        desktop.append(element.from_handle(hwnd))
                    except UIAError:
                        continue  # the window closed while enumerating
                if app is None:
                    roots = desktop
                    source_indices = list(range(len(roots)))
                else:
                    roots = list(windows)
                    source_indices = list(range(len(roots)))
                    seen: set[str] = set()
                    for root in windows:
                        with contextlib.suppress(Exception):
                            seen.add(root.runtime_id)
                    for index, window in enumerate(desktop):
                        if window is None:
                            continue
                        try:
                            runtime_id = window.runtime_id
                            if not runtime_id or runtime_id in seen or window.process_id in pids:
                                continue
                        except Exception:
                            roots.append(window)
                            source_indices.append(index)
                            continue
                        seen.add(runtime_id)
                        roots.append(window)
                        source_indices.append(index)
            partial_error: RpcError | None = None
            partial_data: dict[str, Any] = {}
            try:
                nodes = self._register_nodes(
                    [
                        root if root is not None and not _is_popup_surface(root) else None
                        for root in roots
                    ],
                    source_indices=source_indices,
                )
            except RpcError as error:
                raw_data: object = error.data
                data: dict[str, Any] = (
                    cast("dict[str, Any]", raw_data) if isinstance(raw_data, dict) else {}
                )
                if "nodes" not in data:
                    raise
                partial_error, partial_data = error, data
                nodes = cast("list[dict[str, Any]]", data["nodes"])
            self._mark_roots(nodes)
            from wintestkit.uia import win32

            live_handles: set[int] = set(win32.top_level_windows(set(pids))) if pids else set()
            current_handles = {n["info"].get("nativeWindowHandle") for n in nodes}
            for hwnd, cached in list(self._root_cache.items()):
                pid = cached["info"].get("processId")
                # Windows hides a hung window behind a ghost copy, so a hung one is kept while
                # its handle still belongs to the process; a closed or hidden window is dropped.
                kept = hwnd in live_handles or (
                    win32.window_pid(hwnd) == pid and win32.is_hung_window(hwnd)
                )
                if pid not in pids or not kept:
                    del self._root_cache[hwnd]
                elif hwnd not in current_handles:
                    nodes.append(cached)
            for node in nodes:
                hwnd = node["info"].get("nativeWindowHandle")
                if hwnd in live_handles:
                    self._root_cache[hwnd] = node
            if partial_error is not None:
                partial_data["nodes"] = nodes
                raise partial_error
            return {"nodes": nodes, "status": status} if status is not None else nodes
        if method == "spy.repick":
            from wintestkit.engine.spy import element_at

            x, y = params["x"], params["y"]
            if any(type(value) is not int for value in (x, y)):
                raise RpcError(-32602, "x and y must be integers")
            tree = params.get("tree", "visual")
            if tree not in ("visual", "logical", "objects"):
                raise RpcError(-32602, "invalid tree")
            self._spy_tree = tree
            element = element_at(x, y)
            if element is None:
                raise RpcError(-32005, "No element at the requested screen point")
            target = self._spy_resolve(element, x, y, True, tree)
            node = target.node if target.node is not None else self._register(target.element)
            return {"node": node, "point": {"x": x, "y": y}, **target.extra}
        if method == "spy.start":
            from wintestkit.engine.overlay import parse_color
            from wintestkit.engine.spy import SpySession
            from wintestkit.uia import win32

            app = self._app(False)
            # The picker follows the Spy's scope: any app when it shows other apps, else only the
            # selected app's processes. A client that does not say keeps the earlier behaviour:
            # the app's processes while it runs, any process otherwise.
            include_other = params.get("includeOtherApps")
            scope: _AppProcesses | None = None
            process_filter: Callable[[int], bool] | None
            if include_other is None:
                pids = frozenset([*app.pids, *app.companion_pids]) if app is not None else None
                process_filter = None if pids is None else pids.__contains__
            elif include_other:
                process_filter = None
            else:
                app_config = self.cfg.app if self.cfg else None
                scope = _AppProcesses(
                    app,
                    app_config.process_name if app_config else None,
                    app_config.companions if app_config else (),
                )
                process_filter = scope
            epoch = self._spy_epoch
            session_params = {"sessionId": params["sessionId"]} if "sessionId" in params else {}
            host_window = (
                win32.foreground_window_for_process(params["foregroundForProcessId"])
                if "foregroundForProcessId" in params
                else None
            )

            def publish(method: str, element: Any, locate: bool = True) -> None:
                with self._spy_lock:
                    if epoch != self._spy_epoch or self.spy is not session:
                        return
                target = element if isinstance(element, _SpyTarget) else _SpyTarget(element)
                node = (
                    target.node
                    if target.node is not None
                    else self._register(target.element, locate=locate)
                )
                with self._spy_lock:
                    if epoch == self._spy_epoch and self.spy is session:
                        if method == "spy.picked" and host_window is not None:
                            try:
                                win32.bring_to_foreground(host_window)
                            except Exception:
                                log.exception("Could not reactivate the element picker host window")
                        self.notify(method, {"node": node, **session_params, **target.extra})

            def hover(element: UIAElement) -> None:
                publish("spy.hover", element, locate=False)

            def pick(element: UIAElement) -> None:
                publish("spy.picked", element)

            def reject(pid: int) -> None:
                from wintestkit.inspector.messages import friendly_app

                name = dict(win32.list_processes()).get(pid, "")
                with self._spy_lock:
                    if epoch != self._spy_epoch or self.spy is not session:
                        return
                    if host_window is not None:
                        try:
                            win32.bring_to_foreground(host_window)
                        except Exception:
                            log.exception("Could not reactivate the element picker host window")
                    self.notify(
                        "spy.outOfScope",
                        {
                            **session_params,
                            "processId": pid,
                            "app": friendly_app(executable=name) if name else "",
                            "appRunning": scope is not None and scope.running,
                        },
                    )

            def blocked(pid: int) -> None:
                with self._spy_lock:
                    if epoch != self._spy_epoch or self.spy is not session:
                        return
                    if host_window is not None:
                        try:
                            win32.bring_to_foreground(host_window)
                        except Exception:
                            log.exception("Could not reactivate the element picker host window")
                    self.notify("spy.blocked", {**session_params, "processId": pid})

            def cancel() -> None:
                with self._spy_lock:
                    if epoch != self._spy_epoch or self.spy is not session:
                        return
                    self.notify("spy.cancelled", session_params)
                self.stop_spy(expected_epoch=epoch)

            with self._spy_lock:
                if self._stopping.is_set() or (arrived is not None and arrived != self._spy_epoch):
                    return None
                if self.spy is None:
                    epoch = self._spy_epoch

                    def resolve(element: UIAElement, x: int, y: int, picked: bool) -> _SpyTarget:
                        target = self._spy_resolve(
                            element, x, y, picked, params.get("tree", "visual")
                        )
                        if picked:
                            target.extra["point"] = {"x": x, "y": y}
                        return target

                    options: dict[str, Any] = {"resolve": resolve}
                    if scope is not None:
                        options["on_reject"] = reject
                    if not win32.current_process_is_elevated():
                        options["on_blocked"] = blocked
                    session = SpySession(
                        hover,
                        pick,
                        cancel,
                        process_filter,
                        color=parse_color(self.cfg.highlight_color if self.cfg else "#FF0000"),
                        thickness=self.cfg.highlight_thickness if self.cfg else 3,
                        **options,
                    )
                    self.spy = session
                    try:
                        session.start()
                    except Exception:
                        self.spy = None
                        self._spy_epoch += 1
                        raise
            return None
        if method == "inspect.search":
            return self._search_window(params["nodeId"], params["text"], params.get("tree"))
        if method == "inspect.children":
            from wintestkit.backends.element import WpfElement

            with self._node_lock:
                tree_node = self.nodes.get(params["nodeId"])
            if "tree" in params and (
                isinstance(tree_node, WpfElement)
                or (tree_node is not None and params["nodeId"] in self._wpf_windows)
            ):
                return self._wpf_children(
                    tree_node,
                    params["tree"],
                    params.get("pageSize", 200),
                    params.get("pageToken"),
                    params["nodeId"],
                )
        if method == "inspect.actions":
            return self._live_actions(params["nodeId"])
        if method == "inspect.act":
            return self._perform_action(params["nodeId"], params["action"], params["arguments"])
        from wintestkit.backends.element import WpfElement

        with self._node_lock:
            selected = self.nodes.get(params["nodeId"])
        if (
            method in ("inspect.properties", "inspect.helper")
            and selected is not None
            and params["nodeId"] in self._wpf_windows
        ):
            # Roots retain their UIA identity for window enumeration and locators.  Once
            # attached, resolve that identity to the Window object for its properties.
            from wintestkit import runtime
            from wintestkit.errors import InspectorError
            from wintestkit.inspector.probe import current_identity

            assert self.cfg is not None
            try:
                with runtime.config_scope(self.cfg):
                    client = runtime.inspector_sessions().get(current_identity(selected.process_id))
                    if client is not None:
                        rid, hwnd = runtime.managed_element_identity(cast("UIAElement", selected))
                        mapping = client.resolve(
                            rid,
                            hwnd,
                            deadline=time.monotonic() + self.cfg.inspector.request_timeout,
                        )
                        if mapping.status == "exact" and mapping.object_ref is not None:
                            ref = mapping.object_ref
                            if method == "inspect.helper":
                                return self._read_indexed_helper(
                                    WpfElement(client, ref, selected.process_id), params
                                )
                            return self._with_window(
                                self._wpf_properties(
                                    WpfElement(client, ref, selected.process_id),
                                    params,
                                    cast("UIAElement", selected).as_live(),
                                ),
                                selected,
                            )
            except InspectorError:
                log.debug("WPF window properties unavailable; using UIA", exc_info=True)
        if isinstance(selected, WpfElement) and method in (
            "inspect.highlight",
            "inspect.preview",
            "inspect.properties",
            "inspect.helper",
        ):
            if not selected.is_alive():
                raise RpcError(-32005, "unknown node id")
            wpf_node = selected.as_live()
            if method == "inspect.properties":
                return self._with_window(self._wpf_properties(wpf_node, params), wpf_node)
            if method == "inspect.helper":
                return self._read_indexed_helper(wpf_node, params)
            if method == "inspect.preview":
                from wintestkit.live_preview import capture_live_preview

                return capture_live_preview(wpf_node, outline=self._highlight_color())
            return self._highlight(wpf_node, params, raise_window=params.get("bringToFront", False))
        if isinstance(selected, WpfElement) and method in (
            "inspect.definitions",
            "suggest.locator",
        ):
            from wintestkit.errors import NoUiaPeerError

            if not selected.is_alive():
                raise RpcError(-32005, "unknown node id")
            if method == "suggest.locator":
                from wintestkit import runtime
                from wintestkit.engine.suggest import (
                    WindowSelectedError,
                    suggest_locator,
                    unsupported_reason,
                )

                reason = unsupported_reason(selected)
                if reason is not None:
                    raise RpcError(-32006, reason)
                wpf_ancestors: list[WpfElement] = []
                with self._node_lock:
                    parent_id = self._wpf_parents.get(params["nodeId"])
                    seen = {params["nodeId"]}
                    while parent_id and parent_id not in seen and len(seen) < 100:
                        seen.add(parent_id)
                        parent = self.nodes.get(parent_id)
                        if isinstance(parent, WpfElement):
                            wpf_ancestors.append(parent)
                        parent_id = self._wpf_parents.get(parent_id)
                try:
                    assert self.cfg is not None
                    with runtime.config_scope(self.cfg):
                        return suggest_locator(
                            selected, self._app(False), ancestors=tuple(wpf_ancestors)
                        ).to_dict()
                except WindowSelectedError as exc:
                    raise RpcError(-32006, str(exc)) from exc
            try:
                peer = selected.as_live().as_uia()
            except NoUiaPeerError:
                # Definitions are compared by the element's own id, not by the id of its tree row.
                info = selected.info()
                return self._coverage().definitions_of(
                    self._app(False), info.runtime_id, info, node=selected
                )
            if method == "inspect.definitions":
                return self._coverage().definitions_of(
                    self._app(False), peer.runtime_id, peer.info(), node=selected
                )
        if method == "inspect.helper":
            if selected is None:
                raise RpcError(-32005, "unknown node id")
            raise RpcError(-32602, "This helper needs a WPF object.")
        if method == "inspect.properties" and params["nodeId"].startswith("process:"):
            from wintestkit.uia.process_info import read_process

            try:
                pid = int(params["nodeId"].removeprefix("process:"))
                if pid < 0:
                    raise ValueError
            except ValueError as exc:
                raise RpcError(-32602, "Invalid process id") from exc
            from wintestkit.uia import win32

            processes = win32.list_processes()
            image_name = dict(processes).get(pid, "")
            peers = [
                (win32.process_creation_time(other), other)
                for other, name in processes
                if name.lower() == image_name.lower()
            ]
            peers = sorted((started, other) for started, other in peers if started is not None)
            index = next((i for i, (_, other) in enumerate(peers, 1) if other == pid), None)
            process = read_process(pid)
            process["Index"] = {"value": index}
            return {
                "info": {
                    "controlType": "Process",
                    "name": "",
                    "processId": pid,
                    "automationId": "",
                    "className": "",
                    "frameworkId": "",
                    "rect": None,
                    "isEnabled": True,
                    "isOffscreen": False,
                    "hasKeyboardFocus": False,
                    "runtimeId": "",
                },
                "properties": {},
                "ancestors": [],
                "process": process,
            }
        if method == "inspect.preview" and params["nodeId"].startswith("process:"):
            from wintestkit.live_preview import capture_process_preview

            try:
                pid = int(params["nodeId"].removeprefix("process:"))
            except ValueError:
                return {"reason": "No preview: this app is no longer running. Refresh Spy."}
            return capture_process_preview(pid)
        node = self._node(params["nodeId"])
        if method == "inspect.definitions":
            app = self._app(False)
            return self._coverage().definitions_of(app, params["nodeId"], node.info(), node=node)
        if method == "inspect.children":
            from wintestkit.uia.constants import TreeScope
            from wintestkit.uia.element import ElementEnumerationError

            try:
                children = node.find_all(TreeScope.Children, cached=True)
            except ElementEnumerationError as exc:
                return self._register_nodes(exc.elements, exc.errors, parent_id=params["nodeId"])
            if "tree" not in params:
                return self._register_nodes(children, parent_id=params["nodeId"])
            from wintestkit.errors import InspectorError

            token = params.get("pageToken")
            if token is not None and (
                not token.isascii() or not token.isdecimal() or token.startswith("0")
            ):
                raise InspectorError("invalid page token", code="invalidPageToken")
            offset = int(token) if token is not None else 0
            end = offset + params.get("pageSize", 200)
            if params["nodeId"] in self._wpf_parents:
                page_nodes = self._hosted_nodes(children[offset:end], params["nodeId"], offset)
            else:
                page_nodes = self._register_nodes(
                    children[offset:end], parent_id=params["nodeId"], start_index=offset
                )
            page_result: dict[str, Any] = {"nodes": page_nodes}
            if end < len(children):
                page_result["nextPageToken"] = str(end)
            return page_result
        if method == "inspect.highlight":
            return self._highlight(node, params, raise_window=params.get("bringToFront", False))
        if method == "inspect.preview":
            from wintestkit.live_preview import capture_live_preview

            return capture_live_preview(
                node,
                whole_window=params["nodeId"] in self._wpf_windows,
                outline=self._highlight_color(),
            )
        if method == "suggest.locator":
            from wintestkit.engine.suggest import WindowSelectedError, suggest_locator

            try:
                return suggest_locator(node, self._app(False)).to_dict()
            except WindowSelectedError as exc:
                raise RpcError(-32006, str(exc)) from exc
        if method == "inspect.properties":
            from wintestkit.engine.properties import SUPPORTED, inspection_values
            from wintestkit.uia.constants import PROPERTY_IDS
            from wintestkit.uia.element import inspection_property

            properties: dict[str, str] = {}
            inspection: list[dict[str, Any]] = []
            full = params.get("full", False)

            def read_property(name: str) -> None:
                try:
                    description = inspection_property(name, node.get_property(name))
                    inspection.append(description)
                    properties[name] = _summarize(description)
                except Exception as exc:
                    from wintestkit.errors import is_stale

                    if is_stale(exc):
                        raise
                    inspection.append(
                        {
                            "name": name,
                            "typeName": "UIA",
                            "kind": "unavailable",
                            "status": str(exc)[:512],
                        }
                    )

            patterns: list[str] = []
            if full:
                properties, inspection, _ = _full_uia_properties(
                    self._known_process_id(params["nodeId"], node),
                    lambda: node,
                    list(PROPERTY_IDS),
                    protect_password=True,
                    patterns=patterns,
                )
            if not full:
                values = inspection_values(node, self.cfg.property_aliases, base=())
                inspection.extend(inspection_property(key, value) for key, value in values.items())
                properties.update({key: _property_text(value) for key, value in values.items()})
                # Properties the user pinned to the default list are read with every selection.
                for name in dict.fromkeys(params.get("include", ())):
                    if name in PROPERTY_IDS and name not in properties:
                        read_property(name)
            for alias, target in self.cfg.property_aliases.items():
                if target not in SUPPORTED:
                    continue  # managed aliases never trigger reads in the UIA properties view
                property_name = SUPPORTED[target].uia_name if full else target
                if property_name in properties:
                    properties[alias] = properties[property_name]
            ancestors: list[dict[str, Any]] = []
            parent = node.parent() if params.get("includeAncestors", False) else None
            hosted_parent = self._wpf_parents.get(params["nodeId"])
            seen = {params["nodeId"]}
            while hosted_parent and len(ancestors) < 100:
                registered = self._wpf_descriptions.get(hosted_parent)
                if registered is None or hosted_parent in seen:
                    break
                seen.add(hosted_parent)
                ancestors.append(registered)
                hosted_parent = self._wpf_parents.get(hosted_parent)
            if ancestors:
                parent = None
            while parent is not None and len(ancestors) < 100:
                registered = self._register(parent)
                if registered["nodeId"] in seen:
                    break
                seen.add(registered["nodeId"])
                ancestors.append(registered)
                parent = parent.parent()
            info = node.info(with_patterns=False)
            if full:
                info = dataclasses.replace(info, patterns=tuple(patterns))
            if not info.runtime_id:
                info = dataclasses.replace(info, runtime_id=params["nodeId"])
            return self._with_window(
                {
                    "info": info.to_dict(),
                    "properties": properties,
                    "ancestors": list(reversed(ancestors)),
                    "inspection": inspection,
                },
                node,
            )
        raise RpcError(-32601, "method not found")

    def serve(self, source: BinaryIO) -> int:
        requests: queue.Queue[Any] = queue.Queue()
        finished = object()
        reads = ThreadPoolExecutor(max_workers=_READ_WORKERS, thread_name_prefix="wtk-rpc-read")
        statuses = ThreadPoolExecutor(max_workers=2, thread_name_prefix="wtk-rpc-status")
        picker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wtk-rpc-picker")
        pending_lock = threading.Lock()
        pending: dict[str, dict[str, Any]] = {}
        queued: dict[Any, dict[str, Any]] = {}
        # The ids the worker is answering now, and the event a cancel of all of them sets.
        running_ids: set[Any] = set()
        running_cancelled = threading.Event()

        def work() -> None:
            nonlocal running_cancelled
            while not self._stopping.is_set():
                entry = requests.get()
                if entry is finished:
                    break
                cancelled = threading.Event()
                with pending_lock:
                    key = entry["key"]
                    if key is not None:
                        pending.pop(key, None)
                    ids = entry["ids"]
                    for request_id in ids:
                        queued.pop(request_id, None)
                    running_ids.clear()
                    running_ids.update(ids)
                    running_cancelled = cancelled
                # Cancelled queued requests receive no response: the client stopped waiting.
                if ids or not entry["has_id"]:
                    self._request_scope.cancelled = cancelled
                    try:
                        self.handle(entry["request"], ids if entry["has_id"] else None)
                    finally:
                        self._request_scope.cancelled = None
                with pending_lock:
                    running_ids.clear()

        worker = threading.Thread(target=work, name="wtk-rpc-worker", daemon=True)
        previous_stdout = sys.stdout
        sys.stdout = sys.stderr
        handler = _LogForwarder(self)
        logger = logging.getLogger("wintestkit")
        logger.addHandler(handler)
        worker.start()
        try:
            for line in source:
                try:
                    request = json.loads(line.decode("utf-8"), parse_constant=_invalid_constant)
                except (ValueError, UnicodeError):
                    self._error(None, -32700, "parse error")
                    continue
                # The same request as a typed mapping, None when it is not a JSON object.
                message = cast("dict[str, Any]", request) if isinstance(request, dict) else None
                if message is not None and message.get("method") in (
                    "spy.stop",
                    "shutdown",
                    "inspect.hideParents",
                    "inspect.emphasizeParent",
                    "inspect.hidePageBoxes",
                ):
                    self.handle(request)
                    if self._stopping.is_set():
                        break
                elif (
                    message is not None
                    and message.get("jsonrpc") == "2.0"
                    and message.get("method") == "$/cancelRequest"
                    and "id" not in message
                ):
                    params: object = message.get("params")
                    cancel_id = (
                        cast("dict[str, Any]", params).get("id")
                        if isinstance(params, dict)
                        else None
                    )
                    if isinstance(cancel_id, str | int) and not isinstance(cancel_id, bool):
                        with pending_lock:
                            entry = queued.pop(cancel_id, None)
                            if entry is not None:
                                entry["ids"].remove(cancel_id)
                            elif cancel_id in running_ids:
                                # Work that checks the event stops early; the rest finishes unseen.
                                running_ids.discard(cancel_id)
                                if not running_ids:
                                    running_cancelled.set()
                elif (
                    message is not None
                    and message.get("method") in _STATUS_READS
                    and self.cfg is not None
                ):
                    statuses.submit(self.handle, request)
                elif message is not None and message.get("method") == "spy.start":
                    message["_spyEpoch"] = self._spy_epoch
                    picker.submit(self.handle, request)
                elif message is not None and message.get("method") in _APPLICATION_READS:
                    reads.submit(self.handle, request)
                else:
                    method = message.get("method") if message is not None else None
                    if message is not None:
                        message["_spyEpoch"] = self._spy_epoch
                        if method in _BOXES_METHODS:
                            # Taken on arrival: it overtakes the ones waiting or still reading.
                            parents = method == "inspect.showParents"
                            boxes = self._parent_boxes if parents else self._page_boxes
                            message["_boxesTurn"] = boxes.take_turn()
                    request_id = message.get("id") if message is not None else None
                    valid_id = isinstance(request_id, str | int) and not isinstance(
                        request_id, bool
                    )
                    has_id = message is not None and "id" in message
                    key = None
                    if (
                        method == "inspect.children"
                        and valid_id
                        and message is not None
                        and message.get("jsonrpc") == "2.0"
                    ):
                        key = json.dumps(
                            message.get("params", {}), sort_keys=True, separators=(",", ":")
                        )
                    with pending_lock:
                        entry = pending.get(key) if key is not None else None
                        if entry is not None and request_id not in queued:
                            entry["ids"].append(request_id)
                            queued[request_id] = entry
                        elif (
                            isinstance(method, str)
                            and method.startswith("inspect.")
                            and requests.qsize() >= _MAX_QUEUED_INSPECTIONS
                        ):
                            if has_id:
                                self._error(
                                    request_id, -32000, "server busy: inspection queue is full"
                                )
                        else:
                            queued_entry: dict[str, Any] = {
                                "request": request,
                                "key": key,
                                "ids": [request_id] if has_id else [],
                                "has_id": has_id,
                            }
                            if key is not None:
                                pending[key] = queued_entry
                            if valid_id:
                                queued[request_id] = queued_entry
                            requests.put(queued_entry)
            requests.put(finished)
            self.stop_spy()
            worker.join(timeout=5 if self._stopping.is_set() else None)
            statuses.shutdown(wait=True)
        finally:
            from wintestkit import runtime

            runtime.close_inspector_sessions()
            self._clear_managed_spy()
            self._stopping.set()
            self.stop_spy()
            self._parent_boxes.hide()
            self._page_boxes.hide()
            requests.put(finished)
            picker.shutdown(wait=True)
            reads.shutdown(wait=False, cancel_futures=True)
            statuses.shutdown(wait=True)
            logger.removeHandler(handler)
            sys.stdout = previous_stdout
        return 0
