"""Inspect application windows and elements at physical screen coordinates."""

from __future__ import annotations

import argparse
import contextlib
import re
import sys
import time
from typing import TYPE_CHECKING, Any

from wintestkit.commands import common
from wintestkit.live.nodes import NodeFilter, matcher_text
from wintestkit.live.targets import add_filter_arguments, filter_from_args

if TYPE_CHECKING:
    from wintestkit.config import WtkConfig
    from wintestkit.live.inspection import InspectionResult
    from wintestkit.uia.element import UIAElement

_DESCRIPTION = """\
Inspect the application's UI Automation tree (default) or its WPF object tree (--objects).

Output
  text (default)     the tree as indented lines; --objects prints pasteable object labels
  --json             the nested tree document {info, children, properties?, truncated?}; with
                     --all-windows {windows: [...]}, with --managed also {managed: ...}; with
                     --at {element, ancestors, properties}. This shape is unchanged.
  --json with --objects, --nodes or any filter (--search, --automation-id, --name, --type,
  --class-name)
                     one agent document (version, command, status, complete, results,
                     diagnostics, truncated, continuation) whose results are a flat list of
                     controls with ordered ancestors, backend, state, geometry (screen pixels)
                     and a ref: an opaque, portable handle that other wtk processes can re-validate.
                     status is ok, empty (nothing matched, search complete) or partial (a limit
                     stopped the search or a window could not be inspected: see windows[].status
                     unavailable/unsupported). Password-like controls keep their identity but
                     their names and text are withheld.

Limits (all bound the walk itself): --depth, --max-nodes (controls read), --limit (controls
returned) and a 30 second time budget. Counts reconcile:
visited = emitted + filtered + unreadable + foreign.

Exit status: 0 the tree or the matching controls; 1 no control matched; 2 a usage error; 3 the
application or the inspector is not available.
"""


def _depth(value: str) -> int:
    try:
        depth = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "The depth is invalid. Enter a whole number from 0 to 50."
        ) from exc
    if not 0 <= depth <= 50:
        raise argparse.ArgumentTypeError(
            "The depth is out of range. Enter a whole number from 0 to 50."
        )
    return depth


def _max_nodes(value: str) -> int:
    try:
        count = int(value)
        if count < 1:
            raise ValueError
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "The node limit is invalid. Enter a positive whole number."
        ) from exc
    return count


def _limit(value: str) -> int:
    try:
        count = int(value)
        if count < 1:
            raise ValueError
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "The result limit is invalid. Enter a positive whole number."
        ) from exc
    return count


def _point(value: str) -> tuple[int, int]:
    parts = value.split(",")
    try:
        if len(parts) != 2:
            raise ValueError
        point = (int(parts[0]), int(parts[1]))
        if any(not -(2**31) <= coordinate < 2**31 for coordinate in point):
            raise ValueError
        return point
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "The point is invalid. Enter two whole-number coordinates as X,Y."
        ) from exc


def _title(value: str) -> str | re.Pattern[str]:
    if len(value) >= 2 and value.startswith("/") and value.endswith("/"):
        try:
            return re.compile(value[1:-1])
        except re.error as exc:
            raise argparse.ArgumentTypeError(
                "The window pattern is invalid. Check the pattern and try again."
            ) from exc
    return value


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "inspect",
        help="inspect the application UI Automation tree",
        description=_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--window",
        type=_title,
        metavar="TITLE|/REGEX/",
        help="the window to inspect (default: the main window; a filter without a match there "
        "searches the others too)",
    )
    selection.add_argument(
        "--all-windows", action="store_true", help="every window of the application"
    )
    selection.add_argument(
        "--at", type=_point, metavar="X,Y", help="the control at this point, in screen pixels"
    )
    parser.add_argument(
        "--depth",
        type=_depth,
        default=None,
        metavar="N",
        help="levels of the tree to read, 0 to 50 (default: 12; 8 with --objects)",
    )
    parser.add_argument(
        "--max-nodes",
        type=_max_nodes,
        default=2000,
        metavar="N",
        help="read at most N controls (default: 2000)",
    )
    parser.add_argument(
        "--limit",
        type=_limit,
        default=None,
        metavar="N",
        help="return at most N controls (default: the smaller of --max-nodes and 500)",
    )
    parser.add_argument("--objects", action="store_true", help="print object-tree labels")
    parser.add_argument(
        "--nodes",
        action="store_true",
        help="list controls with ancestors instead of printing the tree (implied by the filters)",
    )
    parser.add_argument(
        "--refs",
        action="store_true",
        help="also print the reference of each listed control, for the --ref of other commands "
        "(always part of --json)",
    )
    add_filter_arguments(parser)
    parser.add_argument("--json", action="store_true", help="print inspection data as JSON")
    parser.add_argument(
        "--managed", action="store_true", help="attach temporarily and list managed metadata"
    )
    parser.add_argument(
        "--read-managed",
        action="append",
        default=[],
        metavar="QUALIFIED_PATH",
        help="explicitly read a managed path (repeatable; requires --managed)",
    )
    parser.set_defaults(handler=run)


def _ancestors(element: UIAElement) -> list[UIAElement]:
    ancestors: list[UIAElement] = []
    parent = element.parent()
    while parent is not None and len(ancestors) < 50:
        if parent.same_as(element) or any(parent.same_as(prior) for prior in ancestors):
            break
        ancestors.append(parent)
        parent = parent.parent()
    return ancestors


def _managed(elements: list[UIAElement], cfg: WtkConfig, keys: list[str]) -> list[dict[str, Any]]:
    """Own a short-lived registry, even when attach, reads, or the caller are interrupted."""
    from wintestkit import runtime
    from wintestkit.errors import InspectorLimitError, InspectorMappingError
    from wintestkit.inspector.paths import parse_managed_key
    from wintestkit.inspector.probe import current_identity
    from wintestkit.inspector.sessions import SessionRegistry

    paths = [parse_managed_key(key) for key in keys]
    if len(paths) > 32:
        raise common.CommandError(
            "Too many paths were requested. Request at most 32 at a time.", common.EXIT_USAGE
        )
    with runtime.config_scope(cfg):
        runtime.require_managed()
        registry = SessionRegistry(
            request_timeout=cfg.inspector.request_timeout,
            max_connections=cfg.inspector.max_connections,
            redact_names=cfg.inspector.redact_names,
            writes_allow=cfg.inspector.writes_allow,
        )
        try:
            results: list[dict[str, Any]] = []
            for element in elements:
                identity = current_identity(element.process_id)
                client = registry.attach(
                    identity,
                    target_hwnd=None,
                    deadline=time.monotonic() + cfg.inspector.attach_timeout,
                )
                runtime_id, hwnd = runtime.managed_element_identity(element)
                mapping = client.resolve(
                    runtime_id, hwnd, deadline=time.monotonic() + cfg.inspector.request_timeout
                )
                if mapping.status != "exact" or mapping.object_ref is None:
                    raise InspectorMappingError(
                        f"Managed mapping is unavailable: {mapping.status}", code="mappingFailed"
                    )
                reference = mapping.object_ref
                members = client.members(
                    reference.object_id,
                    reference.generation,
                    deadline=time.monotonic() + cfg.inspector.request_timeout,
                )
                member_pages = [members.to_json()]
                seen_tokens: set[str] = set()
                while members.next_token is not None:
                    token = members.next_token
                    if token in seen_tokens or len(member_pages) >= 256:
                        raise InspectorLimitError(
                            "Managed metadata pagination did not finish",
                            code="limitExceeded",
                            internal=True,
                        )
                    seen_tokens.add(token)
                    members = client.members(
                        reference.object_id,
                        reference.generation,
                        page_token=token,
                        deadline=time.monotonic() + cfg.inspector.request_timeout,
                    )
                    member_pages.append(members.to_json())
                result: dict[str, Any] = {
                    "process": identity.to_json(),
                    "session": client.session.to_json(),
                    "mapping": mapping.to_json(),
                    "members": member_pages[0],
                }
                if len(member_pages) > 1:
                    result["memberPages"] = member_pages
                if paths:
                    values, read_id = client.read(
                        reference.object_id,
                        reference.generation,
                        [path.segments for path in paths],
                        deadline=time.monotonic() + cfg.inspector.request_timeout,
                    )
                    result["read"] = {
                        "values": [value.to_json() for value in values],
                        "readId": read_id,
                    }
                results.append(result)
            return results
        finally:
            registry.close_all()


def _objects(app: Any, windows: list[UIAElement], depth: int, max_nodes: int) -> None:
    """Print known nodes in preorder; count omitted branches without walking them."""
    from wintestkit import labels
    from wintestkit.backends.element import WpfElement
    from wintestkit.engine import objects
    from wintestkit.live.inspection import object_roots

    pending: list[tuple[Any, labels.Step, int, bool]] = [
        (root.element, root.step, 0, root.window_node) for root in object_roots(app, windows)
    ]
    pending.reverse()
    shown = 0
    omitted = 0
    while pending and shown < max_nodes:
        element, step, level, window_node = pending.pop()
        runtime_type = (
            "System.Windows.Interop.HwndSource"
            if window_node
            else element.ref.type.full_name
            if isinstance(element, WpfElement)
            else element.class_name
        )
        print(f"{'  ' * level}{labels.format_step(step)}  # {runtime_type}")
        shown += 1
        if not isinstance(element, WpfElement):
            continue
        children = objects.children_of(app, element, window_node=window_node)
        if shown == max_nodes or level >= depth:
            omitted += len(children)
            continue
        steps = objects.child_steps(children)
        pending.extend(
            (child.element, child_step, level + 1, False)
            for child, child_step in reversed(list(zip(children, steps, strict=True)))
        )
    omitted += len(pending)
    if omitted:
        print(f"... at least {omitted} more objects not shown (raise --max-nodes or --depth)")


def _check_combinations(args: argparse.Namespace, filters: NodeFilter) -> None:
    """Reject option combinations that cannot work together (usage error, exit 2)."""
    lists_nodes = args.nodes or filters.active
    if args.objects and (args.at is not None or args.managed or args.read_managed):
        raise common.CommandError(
            "--objects cannot be combined with --at, --managed or --read-managed.",
            common.EXIT_USAGE,
        )
    if lists_nodes and (args.at is not None or args.managed or args.read_managed):
        raise common.CommandError(
            "--nodes, --search and the control filters cannot be combined with --at, --managed "
            "or --read-managed.",
            common.EXIT_USAGE,
        )
    if args.limit is not None and not (lists_nodes or args.objects):
        raise common.CommandError(
            "--limit applies to --nodes, --objects --json and the control filters.",
            common.EXIT_USAGE,
        )


def _select(app: Any, args: argparse.Namespace) -> list[UIAElement]:
    from wintestkit.live.inspection import WindowSelectionError, select_windows

    try:
        return select_windows(
            app, args.window, all_windows=args.all_windows, default_all=args.objects
        )
    except WindowSelectionError as exc:
        raise common.CommandError(str(exc)) from exc


def _name_other_windows(app: Any, windows: list[UIAElement]) -> None:
    """Tell a person who sees one window that the application has others."""
    from wintestkit.live.inspection import other_windows, window_context, window_titles
    from wintestkit.uia import win32

    shown = {window_context(window).handle for window in windows}
    others = [window_context(window) for window in other_windows(app, shown)]
    # A window that the shown one owns is part of its tree.
    titles = window_titles(
        (item.title for item in others if win32.window_owner(item.handle) not in shown),
        joined="and",
    )
    if titles:
        print(f"The app also has {titles}; pass --window or --all-windows.", file=sys.stderr)


def _quote(text: str) -> str:
    return text if re.fullmatch(r"[\w./:\\=-]+", text) else '"' + text.replace('"', '\\"') + '"'


def _command_line(args: argparse.Namespace, overrides: dict[str, int]) -> str:
    """The command that repeats this inspection, with some numeric options replaced."""
    parts = ["wtk"]
    if args.root:
        parts += ["--root", _quote(args.root)]
    parts.append("inspect")
    if args.objects:
        parts.append("--objects")
    if args.json:
        parts.append("--json")
    if args.nodes:
        parts.append("--nodes")
    if args.refs:
        parts.append("--refs")
    if args.all_windows:
        parts.append("--all-windows")
    if args.window is not None:
        parts += ["--window", _quote(matcher_text(args.window))]
    numeric = {
        "--depth": args.depth,
        "--max-nodes": args.max_nodes if args.max_nodes != 2000 else None,
        "--limit": args.limit,
    }
    numeric.update(overrides)
    for flag in ("--depth", "--max-nodes", "--limit"):
        if numeric[flag] is not None:
            parts += [flag, str(numeric[flag])]
    for flag, value in (
        ("--search", args.search),
        ("--automation-id", args.automation_id),
        ("--name", args.name),
        ("--type", args.type),
        ("--class-name", args.class_name),
    ):
        if value is not None:
            text = value if isinstance(value, str) else matcher_text(value)
            parts += [flag, _quote(text)]
    return " ".join(parts)


def _continuation(args: argparse.Namespace, result: InspectionResult) -> str | None:
    """The command that repeats a truncated inspection with more room, if one would help."""
    if result.truncation is None:
        return None
    if result.raise_option is not None:
        flag, value = result.raise_option
        return _command_line(args, {flag: value})
    if result.truncation.reason == "timeout":
        return _command_line(args, {})
    return None


def _node_line(node: Any) -> str:
    from wintestkit.engine import treedump
    from wintestkit.uia.element import ElementInfo

    view = node.view
    info = ElementInfo(
        view.automation_id,
        view.name or "",
        view.control_type or view.type_name or "",
        view.class_name,
        view.framework_id,
        view.process_id,
        view.rect,
        view.enabled,
        view.offscreen,
        False,
        view.runtime_id or "",
    )
    line = treedump.format_node(info)
    if view.label:
        line += f"  # {view.label}"
    return line


def _ancestor_text(ancestor: dict[str, str]) -> str:
    from wintestkit.engine.diagnose import quote

    kind = ancestor.get("controlType") or ancestor.get("typeName", "")
    name = ancestor.get("name")
    return f"{kind} {quote(name)}" if name else kind


def _print_nodes(result: InspectionResult, *, refs: bool) -> None:
    """The text form of a node list: one control per block, with where it sits (and its ref)."""
    from wintestkit.live.inspection import searched_windows

    for node in result.nodes:
        print(_node_line(node))
        place = " > ".join(_ancestor_text(ancestor) for ancestor in node.ancestors)
        if place:
            print(f"  in: {place}")
        if refs:
            print(f"  ref: {node.ref}")
    if not result.nodes and result.complete:
        print(f"No control matched in {searched_windows(result)}.")
    if result.advice is not None:
        print(f"... {result.advice}")


def _inspect_nodes(
    args: argparse.Namespace, filters: NodeFilter, cfg: WtkConfig
) -> InspectionResult:
    from wintestkit import runtime
    from wintestkit.live.inspection import WindowSelectionError, search_windows

    app = common.attach_app(cfg)
    depth = args.depth if args.depth is not None else (8 if args.objects else 12)
    with runtime.config_scope(cfg):
        try:
            return search_windows(
                app,
                args.window,
                all_windows=args.all_windows,
                default_all=args.objects,
                backend="wpf" if args.objects else "uia",
                filters=filters,
                max_depth=depth,
                max_nodes=args.max_nodes,
                max_results=args.limit,
            )
        except WindowSelectionError as exc:
            raise common.CommandError(str(exc)) from exc


def _agent_document(args: argparse.Namespace, filters: NodeFilter) -> tuple[dict[str, Any], int]:
    cfg = common.load(args)
    _check_combinations(args, filters)
    result = _inspect_nodes(args, filters, cfg)
    document = result.to_document("inspect", continuation=_continuation(args, result))
    return document, _nodes_exit_code(result)


def _nodes_exit_code(result: InspectionResult) -> int:
    """1 when the search ran and found no control, as ``wtk locate`` and ``wtk check`` answer."""
    if result.exit_code == common.EXIT_OK and not result.nodes:
        return common.EXIT_FAILURE
    return result.exit_code


def run(args: argparse.Namespace) -> int:
    from wintestkit import envelope

    filters = filter_from_args(args)
    if args.json and (args.objects or args.nodes or filters.active):
        return envelope.run_json("inspect", lambda: _agent_document(args, filters))
    if args.json:

        def body() -> tuple[dict[str, Any], int]:
            with contextlib.redirect_stdout(sys.stderr):
                result = _run_legacy(args, filters)
            assert isinstance(result, dict)
            return result, common.EXIT_OK

        return envelope.run_json("inspect", body)
    result = _run_legacy(args, filters)
    assert isinstance(result, int)
    return result


def _run_legacy(args: argparse.Namespace, filters: NodeFilter) -> int | dict[str, Any]:
    from wintestkit.engine import treedump
    from wintestkit.engine.properties import inspection_values
    from wintestkit.uia.element import from_point

    cfg = common.load(args)
    _check_combinations(args, filters)
    depth = args.depth if args.depth is not None else (8 if args.objects else 12)
    if args.read_managed and not args.managed:
        raise common.CommandError(
            "--read-managed needs the inspector. Add --managed and try again.", common.EXIT_USAGE
        )
    if args.nodes or filters.active:
        result = _inspect_nodes(args, filters, cfg)
        if not any(item.status == "ok" for item in result.windows):
            reasons = " ".join(str(item.reason) for item in result.windows)
            raise common.CommandError(reasons, result.exit_code)
        for item in result.windows:
            if item.status != "ok":
                print(f'wtk: window "{item.window.title}": {item.reason}', file=sys.stderr)
        _print_nodes(result, refs=args.refs)
        return _nodes_exit_code(result)
    if args.managed:
        from wintestkit import runtime

        with runtime.config_scope(cfg):
            runtime.require_managed()
    app = common.attach_app(cfg)
    if args.at is not None:
        element = from_point(*args.at)
        if element is None or element.process_id not in app.pids:
            raise common.CommandError(
                "No control from the application was found there. Choose another point."
            )
        if element.control_type == "Text":
            parent = element.parent()
            if parent is not None and parent.control_type == "Button":
                element = parent
        info = element.info(with_patterns=True)
        ancestors = [parent.info(with_patterns=True) for parent in _ancestors(element)]
        managed = _managed([element], cfg, args.read_managed) if args.managed else None
        if args.json:
            data = {
                "element": info.to_dict(),
                "ancestors": [parent.to_dict() for parent in ancestors],
                "properties": inspection_values(element, cfg.property_aliases),
            }
            if managed is not None:
                data["managed"] = managed[0]
            return data
        else:
            print(treedump.format_node(info))
            print("Patterns: " + (", ".join(info.patterns or ()) or "none"))
            for key, value in inspection_values(element, cfg.property_aliases).items():
                print(f"{key}: {value}")
            for depth, parent in enumerate(ancestors, start=1):
                print("  " * depth + treedump.format_node(parent))
            if managed is not None:
                print("Managed metadata:")
                common.print_json(managed[0], pretty=True)
        return common.EXIT_OK
    windows = _select(app, args)
    if args.objects:
        from wintestkit import runtime

        with runtime.config_scope(cfg):
            if any(window.framework_id == "WPF" for window in windows):
                runtime.require_managed()
                if cfg.backend != "auto":
                    raise common.CommandError(
                        "Object inspection needs the WPF inspector. Set backend to auto."
                    )
            _objects(app, windows, depth, args.max_nodes)
        return common.EXIT_OK
    managed = _managed(windows, cfg, args.read_managed) if args.managed else None
    if args.json:
        trees: list[dict[str, Any]] = []
        for window in windows:
            stats = treedump.TreeStats()
            tree = treedump.dump_json(
                window,
                max_depth=depth,
                max_nodes=args.max_nodes,
                property_aliases=cfg.property_aliases,
                stats=stats,
            )
            if stats.exhausted:
                tree["truncated"] = {"reason": "max-nodes", "limit": args.max_nodes}
            trees.append(tree)
        tree_data: dict[str, Any] = {"windows": trees} if args.all_windows else trees[0]
        if managed is not None:
            tree_data["managed"] = managed if args.all_windows else managed[0]
        return tree_data
    else:
        print(
            "\n\n".join(
                treedump.dump(
                    window,
                    max_depth=depth,
                    max_nodes=args.max_nodes,
                    property_aliases=cfg.property_aliases,
                )
                for window in windows
            )
        )
        if managed is not None:
            print("Managed metadata:")
            common.print_json(managed if args.all_windows else managed[0], pretty=True)
        if args.window is None and not args.all_windows:
            _name_other_windows(app, windows)
    return common.EXIT_OK
