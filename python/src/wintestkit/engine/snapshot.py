"""A snapshot of an application's WPF object tree with the Spy's Basic-view properties.

Taken when a test fails, through the inspector session the test already has, so the report can
show what a ``WPFObject`` step or a ``tree="objects"`` locator searched: every object of the tree
with the rows the user pinned to the Spy's Basic view (the ``WPFControlText``, ``WPFControlName``,
label, size and state of each object, and so on).

Bounded and best effort: a time budget and an object cap stop the walk (the snapshot then says it
is truncated), and nothing here raises. Values are read the way the Spy reads them; the text of an
object named like a secret is never kept. Objects handed out for the walk are given back.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from wintestkit import labels
from wintestkit.hidden_text import scrub_data

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.inspector.client import InspectorClient
    from wintestkit.inspector.models import ManagedNode, ObjectRef
    from wintestkit.uia.element import ElementInfo

log = logging.getLogger("wintestkit.snapshot")

SNAPSHOT_VERSION = 1
#: The environment variable the editor sets to the user's Basic view (a JSON list of row keys).
PROPERTIES_ENV = "WTK_SNAPSHOT_PROPERTIES"
#: The Spy's Basic view until the user changes it (the extension's ``spy.basicProperties`` default).
DEFAULT_PROPERTIES: tuple[str, ...] = (
    "Standard/Enabled",
    "Standard/Height",
    "Standard/Label",
    "Standard/Parent",
    "Standard/Visible",
    "Standard/Width",
    ".NET/ClrClassName",
    ".NET/ClrFullClassName",
    ".NET/WPFControlName",
    ".NET/WinFormsControlName",
    ".NET/WPFControlOrdinalNo",
    ".NET/WPFControlText",
    ".NET/wItemCount",
    ".NET/wItemList",
    ".NET/wText",
    ".NET/WinFormsControlText",
    "Win32 Window/Window Class",
    "Win32 Window/Control ID",
    "Win32 Window/Text",
    "Win32 Window/Handle",
    "Win32 Window/Styles",
)
MAX_OBJECTS = 3000
TIME_BUDGET = 8.0  # the busiest screen measured (1,520 objects) took about 4.8 s
MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 1024
_TIMES = chr(0xD7)  # the multiplication sign the Spy writes between width and height
_MAX_PATHS = 32
_RELEASE_BATCH = 200
#: The runtime ID of a window's own element is this number and the window handle.
_WINDOW_ID = 42
_KEY = re.compile(r"^(Standard|Extended|\.NET|Win32 Window|UI Automation)/([^\x00-\x1f]{1,200})$")
_MEMBER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_SENSITIVE = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "credential",
    "connectionstring",
    "apikey",
    "privatekey",
)

# Rows read from the object itself, from its geometry and state, or from the walk.
_STANDARD = {
    "Label",
    "Parent",
    "FullName",
    "ChildCount",
    "Exists",
    "Enabled",
    "Visible",
    "VisibleOnScreen",
    "Height",
    "Width",
    "Left",
    "Top",
    "ScreenLeft",
    "ScreenTop",
}
_STATE_ROWS = {
    "Standard/Enabled",
    "Standard/Visible",
    "Standard/VisibleOnScreen",
    "Standard/Height",
    "Standard/Width",
    "Standard/Left",
    "Standard/Top",
    "Standard/ScreenLeft",
    "Standard/ScreenTop",
    "Extended/Bounds",
    "Extended/HasKeyboardFocus",
    "Extended/IsEnabled",
    "Extended/Visible",
    "Extended/WindowHandle",
}
_NET_ALIASES = {
    "ClrClassName",
    "ClrFullClassName",
    "WPFControlName",
    "WPFControlOrdinalNo",
    "WPFControlText",
    "WPFControlAutomationId",
    "WinFormsControlName",
    "WinFormsControlText",
}
_HELPERS = {
    "wItemCount",
    "wItemList",
    "wListSeparator",
    "wSelectedItem",
    "wText",
    "wIsDropDownOpened",
    "wTabCount",
    "wFocusedTab",
    "wRowCount",
    "wColumnCount",
    "wSelection",
    "wSelectionStart",
    "wSelectionEnd",
    "wLimit",
    "wExpanded",
    "wChecked",
    "wState",
    "wMin",
    "wMax",
    "wPosition",
    "wFocus",
    "wSelectedItems",
}
_EXTENDED_UIA = {"AutomationId": "automation_id", "Name": "name", "ControlType": "control_type"}
_EXTENDED_STATE = {"Bounds", "HasKeyboardFocus", "IsEnabled", "Visible", "WindowHandle"}
_WINDOW_ROWS = {
    "Window Class",
    "Control ID",
    "Text",
    "Handle",
    "Styles",
    "Raw Style",
    "Extended Styles",
    "Raw Extended Style",
    "Process ID",
    "Thread ID",
    "Owner Window",
    "Parent Window",
    "Window Visible",
    "Window Enabled",
    "Topmost",
}


def properties_from_env(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The Basic-view rows the editor passed, or the default rows when none (or invalid) were."""
    raw = (os.environ if env is None else env).get(PROPERTIES_ENV)
    if not raw:
        return DEFAULT_PROPERTIES
    try:
        value = json.loads(raw)
    except ValueError:
        log.warning("%s is not a JSON list; using the default Basic view", PROPERTIES_ENV)
        return DEFAULT_PROPERTIES
    if not isinstance(value, list):
        return DEFAULT_PROPERTIES
    keys = [key for key in value if isinstance(key, str) and _KEY.match(key)]  # pyright: ignore[reportUnknownVariableType]
    return tuple(dict.fromkeys(keys))[:256]


def supported(key: str) -> bool:
    """Whether a snapshot can capture the Basic-view row ``key`` for a WPF object."""
    match = _KEY.match(key)
    if match is None:
        return False
    group, name = match.groups()
    if group == "Standard":
        return name in _STANDARD
    if group == ".NET":
        return name in _NET_ALIASES or name in _HELPERS or bool(_MEMBER.match(name))
    if group == "Extended":
        return name in _EXTENDED_UIA or name in _EXTENDED_STATE or name == "ProcessId"
    if group == "Win32 Window":
        return name in _WINDOW_ROWS
    return False  # UI Automation rows need the object's automation peer one by one


@dataclass
class _Plan:
    """What to read for every object, from the rows asked for."""

    columns: list[str]
    skipped: list[str]
    state: bool
    helpers: bool
    item_list: bool
    window: bool
    members: list[str]
    uia: list[tuple[str, str]]

    @classmethod
    def of(cls, keys: Iterable[str]) -> _Plan:
        columns = [key for key in dict.fromkeys(keys) if supported(key)]
        skipped = [key for key in dict.fromkeys(keys) if not supported(key)]
        names = {key.split("/", 1)[1] for key in columns if key.startswith(".NET/")}
        members = sorted(n for n in names if n not in _NET_ALIASES and n not in _HELPERS)
        uia = [
            (key, _EXTENDED_UIA[key.split("/", 1)[1]])
            for key in columns
            if key.startswith("Extended/") and key.split("/", 1)[1] in _EXTENDED_UIA
        ]
        return cls(
            columns=columns,
            skipped=skipped,
            state=any(key in _STATE_ROWS for key in columns)
            or any(key.startswith("Win32 Window/") for key in columns),
            helpers=bool(names & _HELPERS),
            item_list=".NET/wItemList" in columns,
            window=any(key.startswith("Win32 Window/") for key in columns),
            members=members[: _MAX_PATHS - 8],
            uia=uia,
        )


@dataclass
class _Walk:
    """The running totals and limits of one snapshot."""

    plan: _Plan
    deadline: float
    max_objects: int
    objects: int = 0
    truncated: bool = False
    reason: str = ""
    errors: int = 0
    pending: list[Any] = field(default_factory=lambda: [])
    window_reader: Any = None
    clock: Callable[[], float] = time.monotonic
    #: The objects that a failed lookup listed: (session, object, generation) -> the runtime ID
    #: by which its diagnosis knows them.
    listed: dict[tuple[str, str, int], str] = field(default_factory=lambda: {})

    def out_of_budget(self) -> bool:
        if self.objects >= self.max_objects:
            self.truncated, self.reason = True, f"more than {self.max_objects} objects"
        elif self.clock() >= self.deadline:
            self.truncated, self.reason = True, "time budget used up"
        return self.truncated

    def call_deadline(self) -> float:
        """A request deadline (``time.monotonic``): at most 2 s and never past the budget."""
        left = max(0.05, self.deadline - self.clock())
        return time.monotonic() + min(2.0, left)


def _sensitive(name: str) -> bool:
    lowered = name.lower()
    return any(word in lowered for word in _SENSITIVE)


def _scalar(item: Any) -> Any:
    """A read value as JSON: its scalar, ``None`` when unreadable, or ``<Type>`` for an object."""
    value = item.value
    if value.status != "ok":
        return None
    scalar = getattr(value, "scalar", None)
    if isinstance(scalar, str):
        return scalar[:MAX_TEXT]
    if isinstance(scalar, bool | int | float) or scalar is None:
        if getattr(value, "kind", "") == "null":
            return None
        if scalar is not None:
            return scalar
    runtime_type = getattr(value, "runtime_type", "") or getattr(value, "declared_type", "")
    return f"<{runtime_type}>" if runtime_type else None


def _hex(value: int, width: int = 8) -> str:
    return "0x" + format(value & 0xFFFFFFFF, "X").rjust(width, "0")


def _handle(value: int | None) -> str:
    return f"{_hex(value)} ({value})" if value else "None"


def _styles(entries: Sequence[Mapping[str, Any]], unknown: int | None) -> str:
    parts = [str(entry["name"]) for entry in entries]
    if unknown:
        parts.append(_hex(unknown))
    return " | ".join(parts) if parts else "(none)"


def _window_rows(window: Mapping[str, Any]) -> dict[str, Any]:
    """The Spy's Win32 Window rows, formatted as it shows them."""
    control_id = window.get("controlId")
    return {
        "Window Class": window.get("className"),
        "Control ID": None if control_id is None else f"{control_id} ({_hex(control_id, 1)})",
        "Text": window.get("text"),
        "Handle": _handle(window.get("handle")),
        "Styles": _styles(window.get("styles", ()), window.get("unknownStyle")),
        "Raw Style": _hex(window.get("rawStyle", 0)),
        "Extended Styles": _styles(window.get("exStyles", ()), window.get("unknownExStyle")),
        "Raw Extended Style": _hex(window.get("rawExStyle", 0)),
        "Process ID": window.get("processId"),
        "Thread ID": window.get("threadId"),
        "Owner Window": _handle(window.get("owner")),
        "Parent Window": _handle(window.get("parent")),
        "Window Visible": window.get("visible"),
        "Window Enabled": window.get("enabled"),
        "Topmost": window.get("topmost"),
    }


@dataclass
class _Object:
    """What was read about one object, before its label is known."""

    managed: ManagedNode
    name: str = ""
    name_text: str | None = None
    values: dict[str, Any] = field(default_factory=lambda: {})


def _read(
    client: InspectorClient, managed: ManagedNode, walk: _Walk, pid: int, *, root: bool = False
) -> _Object:
    """Read one object's rows: one read, the state when asked, and the helpers of its type.

    A window (``root``) and an object that hosts a native window have the Win32 Window rows.
    """
    from wintestkit.engine.legacy_helpers import read_helpers
    from wintestkit.inspector.paths import PathSegment

    ref = managed.object_ref
    plan = walk.plan
    winforms = ref.is_winforms
    owner = (
        "System.Windows.Forms.ToolStripItem"
        if ref.is_winforms_item
        else "System.Windows.Forms.Control"
        if winforms
        else "System.Windows.FrameworkElement"
    )
    paths: list[tuple[PathSegment, ...]] = [
        (PathSegment("property", "Name", declaring_type=owner),),
        (PathSegment("object", "NameText"),),
        (PathSegment("object", "Text"),),
    ]
    if not winforms:
        paths += [(PathSegment("object", "OrdinalNo"),), (PathSegment("object", "AutomationId"),)]
    base = len(paths)
    paths += [(PathSegment("property", member),) for member in plan.members]
    paths += [(PathSegment("uia", name),) for _, name in plan.uia]
    found = _Object(managed)
    values = found.values
    values[".NET/ClrClassName"] = ref.type.name
    values[".NET/ClrFullClassName"] = ref.type.full_name
    values["Standard/Exists"] = True
    values["Extended/ProcessId"] = pid
    try:
        read, _ = client.read(ref.object_id, ref.generation, paths, deadline=walk.call_deadline())
        for item in read:
            if item.value.status == "ok" and getattr(item.value, "object_ref", None) is not None:
                walk.pending.append(item.value.object_ref)
        name = _scalar(read[0])
        found.name = name if isinstance(name, str) else ""
        secret = _sensitive(found.name)
        name_text, text = (None, None) if secret else (_scalar(read[1]), _scalar(read[2]))
        found.name_text = name_text if isinstance(name_text, str) else None
        values[".NET/WinFormsControlName" if winforms else ".NET/WPFControlName"] = found.name
        values[".NET/WinFormsControlText" if winforms else ".NET/WPFControlText"] = text
        if not winforms:
            values[".NET/WPFControlOrdinalNo"] = _scalar(read[3])
            values[".NET/WPFControlAutomationId"] = _scalar(read[4])
        for index, member in enumerate(plan.members):
            values[f".NET/{member}"] = _scalar(read[base + index])
        for index, (key, _) in enumerate(plan.uia):
            values[key] = _scalar(read[base + len(plan.members) + index])
    except Exception:
        walk.errors += 1
        log.debug("snapshot read failed for %s", ref.type.full_name, exc_info=True)
    if plan.helpers and not winforms and not _sensitive(found.name):
        try:
            helpers = read_helpers(SimpleNamespace(ref=ref, client=client), walk.call_deadline())
            if not plan.item_list:
                helpers.pop("wItemList", None)
            for name, value in helpers.items():
                if isinstance(value, str):
                    value = value[:MAX_TEXT]
                values[f".NET/{name}"] = value
        except Exception:
            walk.errors += 1
    if plan.state:
        try:
            state = client.state_get(ref, timeout_ms=2000, deadline=walk.call_deadline())
            bounds = state.bounds
            values.update(
                {
                    "Standard/Enabled": state.enabled,
                    "Standard/Visible": state.visible,
                    "Standard/VisibleOnScreen": not state.offscreen,
                    "Extended/IsEnabled": state.enabled,
                    "Extended/Visible": state.visible,
                    "Extended/HasKeyboardFocus": state.focused,
                    "Extended/WindowHandle": state.hosted_window_handle or state.window_handle,
                }
            )
            if bounds is not None:
                # Whole screen pixels, as WpfElement.rect and the Spy show them.
                left, top = round(bounds.x), round(bounds.y)
                width = round(bounds.x + bounds.width) - left
                height = round(bounds.y + bounds.height) - top
                values.update(
                    {
                        "Standard/Height": height,
                        "Standard/Width": width,
                        "Standard/ScreenLeft": left,
                        "Standard/ScreenTop": top,
                        "Extended/Bounds": f"{left}, {top}, {width} {_TIMES} {height}",
                    }
                )
            hwnd = state.hosted_window_handle or (state.window_handle if root else 0)
            if plan.window and hwnd:
                if walk.window_reader is None:
                    from wintestkit.uia.native_window import default_reader

                    walk.window_reader = default_reader()
                window = walk.window_reader.read(int(hwnd))
                if window is not None:
                    values.update({f"Win32 Window/{k}": v for k, v in _window_rows(window).items()})
        except Exception:
            walk.errors += 1
    return found


def _label_steps(objects: Sequence[_Object], *, window_nodes: bool) -> list[str]:
    """Each object's label step among its siblings, as ``WPFObject(...)`` code."""
    nodes = [
        labels.ObjectNode(
            labels.window_node_type(o.managed.object_ref.type.name, o.name)
            if window_nodes
            else o.managed.object_ref.type.name,
            o.name_text,
            "" if window_nodes else o.name,
        )
        for o in objects
    ]
    steps: list[str] = []
    for position in range(len(nodes)):
        try:
            steps.append(labels.format_step(labels.object_step(nodes, position)))
        except Exception:
            steps.append(f'WPFObject("{nodes[position].type_name}")')
    return steps


def _node(
    client: InspectorClient,
    found: _Object,
    label: str,
    chain: list[str],
    parent_label: str,
    origin: tuple[int, int] | None,
    walk: _Walk,
    pid: int,
) -> dict[str, Any]:
    """The snapshot node of one object, with its children read and labelled."""
    ref = found.managed.object_ref
    walk.pending.append(ref)
    values = found.values
    values["Standard/Label"] = label
    values["Standard/Parent"] = parent_label
    values["Standard/FullName"] = ".".join([*chain, label])
    left, top = values.get("Standard/ScreenLeft"), values.get("Standard/ScreenTop")
    if origin is None and isinstance(left, int) and isinstance(top, int):
        origin = (left, top)
    if origin is not None and isinstance(left, int) and isinstance(top, int):
        values["Standard/Left"], values["Standard/Top"] = left - origin[0], top - origin[1]
    node: dict[str, Any] = {"t": ref.type.name, "l": label}
    if found.name:
        node["n"] = found.name
    if found.name_text:
        node["x"] = found.name_text[:MAX_TEXT]
    if runtime_id := walk.listed.get((ref.session_id, ref.object_id, ref.generation)):
        node["r"] = runtime_id
    children, listed = _children(client, found.managed, walk)
    values["Standard/ChildCount"] = len(children) if listed else None
    if not listed:
        node["more"] = True
    if children:
        read: list[_Object] = []
        for child in children:
            if walk.out_of_budget():
                node["more"] = True
                break
            walk.objects += 1
            read.append(_read(client, child, walk, pid))
        # Listed but not visited: give their hand-outs back too.
        walk.pending.extend(child.object_ref for child in children[len(read) :])
        steps = _label_steps(read, window_nodes=False)
        built = [
            _node(client, child, step, [*chain, label], label, origin, walk, pid)
            for child, step in zip(read, steps, strict=True)
        ]
        if built:
            node["c"] = built
    node["v"] = [values.get(column) for column in walk.plan.columns]
    _release(client, walk, force=False)
    return node


def _children(
    client: InspectorClient, managed: ManagedNode, walk: _Walk
) -> tuple[list[ManagedNode], bool]:
    """An object's children and whether that is all of them."""
    if not (managed.has_visual_children or managed.has_logical_children):
        return [], True
    ref = managed.object_ref
    found: list[ManagedNode] = []
    token: str | None = None
    while not walk.out_of_budget():
        try:
            page = client.children(
                ref.object_id,
                ref.generation,
                "objects",
                page_size=200,
                page_token=token,
                deadline=walk.call_deadline(),
            )
        except Exception:
            if not walk.out_of_budget():  # the time ran out during the request
                walk.errors += 1
            break
        found.extend(page.items)
        token = page.next_token
        if page.complete or not token:
            return found, True
    return found, False


def _release(client: InspectorClient, walk: _Walk, *, force: bool) -> None:
    if not walk.pending or (not force and len(walk.pending) < _RELEASE_BATCH):
        return
    refs, walk.pending = walk.pending, []
    try:
        client.release_refs(refs, deadline=time.monotonic() + 2.0)
    except Exception:
        log.debug("snapshot release failed", exc_info=True)


def snapshot_process(
    client: InspectorClient, pid: int, process: str, walk: _Walk
) -> dict[str, Any]:
    """The object trees of one process: one per top-level WPF window, in window order."""
    roots = list(client.roots(deadline=walk.call_deadline()).items)
    read: list[_Object] = []
    for root in roots:
        if walk.out_of_budget():
            break
        walk.objects += 1
        read.append(_read(client, root, walk, pid, root=True))
    walk.pending.extend(root.object_ref for root in roots[len(read) :])
    steps = _label_steps(read, window_nodes=True)
    chain = ["Sys", f'Process("{process.removesuffix(".exe")}")'] if process else []
    parent = chain[-1] if chain else ""
    try:
        trees = [
            _node(client, found, step, chain, parent, None, walk, pid)
            for found, step in zip(read, steps, strict=True)
        ]
    finally:
        _release(client, walk, force=True)
    return {"pid": pid, "process": process, "roots": trees}


def _find_listed(
    sessions: Sequence[tuple[InspectorClient, int, str]],
    candidates: Iterable[ElementInfo],
    walk: _Walk,
) -> list[ObjectRef]:
    """Look up which object each candidate of a failed lookup is, into ``walk.listed``.

    Returns the references to hold during the walk: an object keeps its ID as long as one is held.
    """
    held: list[ObjectRef] = []
    for info in candidates:
        try:
            if info.runtime_id.startswith("wpf:"):  # an object without a UI Automation peer
                # wpf:SESSION:OBJECT:GENERATION, where the object's ID has colons of its own.
                session_id, _, rest = info.runtime_id.removeprefix("wpf:").partition(":")
                object_id, _, generation = rest.rpartition(":")
                walk.listed[session_id, object_id, int(generation)] = info.runtime_id
                continue
            client = next((c for c, pid, _ in sessions if pid == info.process_id), None)
            if client is None or not info.runtime_id:
                continue
            parts = tuple(int(part) for part in info.runtime_id.split("."))
            window = parts[1] if len(parts) == 2 and parts[0] == _WINDOW_ID else None
            ref = client.resolve(parts, window, deadline=walk.call_deadline()).object_ref
        except Exception:
            log.debug("no object for the candidate %s", info.runtime_id, exc_info=True)
            continue
        if ref is not None:
            walk.listed[ref.session_id, ref.object_id, ref.generation] = info.runtime_id
            held.append(ref)
    return held


def snapshot(
    sessions: Sequence[tuple[InspectorClient, int, str]],
    keys: Iterable[str] = DEFAULT_PROPERTIES,
    *,
    candidates: Iterable[ElementInfo] = (),
    budget: float = TIME_BUDGET,
    max_objects: int = MAX_OBJECTS,
    clock: Callable[[], float] = time.monotonic,
    window_reader: Any = None,
) -> dict[str, Any]:
    """Snapshot the WPF object trees reachable through ``sessions`` (client, pid, process name).

    ``candidates`` are the elements that a failed lookup listed. The object of each carries its
    runtime ID (``r``), and ``candidates`` in the result names those whose object is known.

    ``window_reader`` reads a native window's facts (``uia.native_window``; the real one when
    ``None``).
    """
    plan = _Plan.of(keys)
    started = clock()
    walk = _Walk(plan, started + budget, max_objects, window_reader=window_reader, clock=clock)
    processes: list[dict[str, Any]] = []
    held = _find_listed(sessions, candidates, walk)
    for client, pid, process in sessions:
        if walk.out_of_budget():
            break
        try:
            processes.append(snapshot_process(client, pid, process, walk))
        except Exception:
            walk.errors += 1
            log.debug("snapshot of process %s failed", pid, exc_info=True)
    del held
    result: dict[str, Any] = {
        "version": SNAPSHOT_VERSION,
        "columns": plan.columns,
        "objects": walk.objects,
        "seconds": round(clock() - started, 3),
        "truncated": walk.truncated,
        "processes": processes,
    }
    if walk.truncated:
        result["reason"] = walk.reason
    if walk.listed:
        result["candidates"] = list(walk.listed.values())
    if plan.skipped:
        result["notCaptured"] = plan.skipped
    if walk.errors:
        result["errors"] = walk.errors
    return result


def app_sessions(app: App) -> list[tuple[InspectorClient, int, str]]:
    """The inspector sessions the test already has with the app and its companions.

    Never attaches: a second session to a process is refused, and attaching costs seconds.
    """
    from wintestkit import runtime
    from wintestkit.inspector.probe import current_identity

    registry = runtime.inspector_sessions()
    named: list[tuple[int, str]] = [(pid, app.process_name) for pid in app.pids]
    try:
        for exe, pids in app.companion_processes().items():
            named += [(pid, exe) for pid in pids]
    except Exception:
        log.debug("companion processes unavailable", exc_info=True)
    sessions: list[tuple[InspectorClient, int, str]] = []
    seen: set[int] = set()
    for pid, process in named:
        if pid in seen:
            continue
        seen.add(pid)
        try:
            client = registry.get(current_identity(pid))
        except Exception:
            continue
        if client is not None:
            sessions.append((client, pid, process))
    return sessions


def write_snapshot(
    app: App,
    path: Path,
    keys: Iterable[str] | None = None,
    *,
    candidates: Iterable[ElementInfo] = (),
    budget: float = TIME_BUDGET,
    max_objects: int = MAX_OBJECTS,
) -> Path | None:
    """Write ``path`` (JSON) for an app with inspector sessions; ``None`` when there are none."""
    sessions = app_sessions(app)
    if not sessions:
        return None
    result = snapshot(
        sessions,
        properties_from_env() if keys is None else keys,
        candidates=candidates,
        budget=budget,
        max_objects=max_objects,
    )
    if not any(process["roots"] for process in result["processes"]):
        return None
    text = json.dumps(scrub_data(result), ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text.encode("utf-8")) > MAX_BYTES:
        log.warning("the object snapshot is larger than %d bytes; not saved", MAX_BYTES)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
