"""MCP transport with one serialized desktop worker and bounded offline concurrency.

A deadline stops waiting, not the underlying desktop call. Later calls queue until it finishes.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import Any, cast

import anyio
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    TextContent,
    ToolAnnotations,
)
from mcp.types import Tool as McpTool

from wintestkit import __version__
from wintestkit.inventory.query import QueryError
from wintestkit.live.refs import REF_PREFIX
from wintestkit.mcp_server.arguments import check_arguments
from wintestkit.mcp_server.failures import ToolFailure, from_exception, permission_denied
from wintestkit.mcp_server.live import LiveContext
from wintestkit.mcp_server.permissions import FLAGS, Capability, Permissions
from wintestkit.mcp_server.registry import INSTRUCTIONS, LIVE_SCHEMAS, TOOLS
from wintestkit.mcp_server.sanitize import Sanitizer
from wintestkit.mcp_server.short import shorten
from wintestkit.mcp_server.upgrade import check_version

_DEADLINE = 30.0


def _annotations(tool: str) -> ToolAnnotations:
    """Only a flow acts on the application; a client may ask the user before such a tool."""
    acts = tool == "run_flow"
    return ToolAnnotations(read_only_hint=not acts, destructive_hint=acts)


def create_server(
    root: Path,
    permissions: Permissions,
    *,
    factory: Callable[[Any], Any] | None = None,
    deadline: float = _DEADLINE,
) -> tuple[Server[Any], Callable[[], None]]:
    """Create a server; the caller must invoke its cleanup after the connection closes."""
    sanitizer = Sanitizer(root)
    registry = {item.name: item for item in TOOLS}
    context = (
        LiveContext(root, managed=permissions.managed)
        if factory is None
        else LiveContext(root, factory, managed=permissions.managed)
    )
    desktop = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wtk-mcp-desktop")
    static = ThreadPoolExecutor(max_workers=3, thread_name_prefix="wtk-mcp-static")

    def desktop_call(
        name: str, args: dict[str, Any], until: float, cancelled: Event
    ) -> dict[str, Any]:
        if cancelled.is_set():
            raise ToolFailure("cancelled", "The call was cancelled.")
        from wintestkit.uia.com import ensure_com_initialized

        ensure_com_initialized()
        if "control" in args:
            value = cast(str, args["control"])
            entry = (
                context.session.lookup_ref(value)
                if value.startswith(REF_PREFIX)
                else context.session.lookup(value)
            )
            if entry.backend == "wpf" and not permissions.managed:
                raise permission_denied(name, ("managed",), (FLAGS["managed"],))
        return context.call(name, args, until, cancelled)

    async def list_tools(_context: Any, _params: Any) -> ListToolsResult:
        items = [
            McpTool(
                name=t.name,
                description=t.description,
                input_schema=t.schema,
                annotations=_annotations(t.name),
            )
            for t in TOOLS
        ]
        for name, (description, schema, needs) in LIVE_SCHEMAS.items():
            if not permissions.missing(cast(tuple[Capability, ...], needs)):
                items.append(
                    McpTool(
                        name=name,
                        description=description,
                        input_schema=schema,
                        annotations=_annotations(name),
                    )
                )
        return ListToolsResult(tools=items)

    async def call_tool(_context: Any, params: CallToolRequestParams) -> CallToolResult:
        name = params.name
        tool = registry.get(name)
        live = LIVE_SCHEMAS.get(name)
        cancelled = Event()
        detail = "short"
        try:
            check_version()
            if tool is None and live is None:
                if name == "run_flow":
                    missing = permissions.missing(("inspect", "trust", "run-flow"))
                    if missing:
                        raise permission_denied(name, missing, tuple(FLAGS[c] for c in missing))
                raise ToolFailure("unknown-tool", "This tool is not available.")
            args = params.arguments or {}
            detail = args.get("detail", "short")
            if name == "find_duplicates" and args.get("live") is True:
                missing = permissions.missing(("inspect", "trust"))
                if missing:
                    raise permission_denied(name, missing, tuple(FLAGS[c] for c in missing))
                check_arguments(registry[name].schema, args, name)
                until = time.monotonic() + deadline
                future = desktop.submit(desktop_call, "live_duplicates", args, until, cancelled)
            elif live is not None:
                needs = cast(tuple[Capability, ...], live[2])
                missing = permissions.missing(needs)
                if missing:
                    raise permission_denied(name, missing, tuple(FLAGS[c] for c in missing))
                if args.get("backend") == "wpf" and not permissions.managed:
                    raise permission_denied(name, ("managed",), (FLAGS["managed"],))
                check_arguments(live[1], args, name)
                if name == "validate_locator" and "locator" in args and not permissions.managed:
                    from wintestkit.mcp_server.locator import candidate_locator

                    candidate = candidate_locator(args["locator"])
                    if any(key.startswith(("clr:", "wpf:", "type:")) for key, _ in candidate.where):
                        raise permission_denied(name, ("managed",), (FLAGS["managed"],))
                until = time.monotonic() + deadline
                future = desktop.submit(desktop_call, name, args, until, cancelled)
            else:
                assert tool is not None
                check_arguments(tool.schema, args, name)
                future = static.submit(tool.handler, root, args)
            with anyio.fail_after(deadline):
                doc = await asyncio.wrap_future(future)
        except ToolFailure as exc:
            doc = exc.document(name)
        except QueryError as exc:
            doc = exc.document(name)
        except TimeoutError:
            cancelled.set()
            doc = ToolFailure(
                "timeout",
                "The call exceeded its deadline.",
                recovery="Inspect the window again; earlier references may be stale."
                if name == "run_flow"
                else None,
            ).document(name)
        except asyncio.CancelledError:
            cancelled.set()
            doc = ToolFailure(
                "cancelled",
                "The call was cancelled.",
                recovery="Inspect the window again; earlier references may be stale."
                if name == "run_flow"
                else None,
            ).document(name)
        except ValueError:
            doc = ToolFailure(
                "invalid-arguments", "Check the filter or reference and try again."
            ).document(name)
        except Exception as exc:
            doc = from_exception(name, exc).document(name)
        doc = sanitizer.document(doc)
        if detail != "full":
            doc = shorten(name, doc)
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps(doc, ensure_ascii=False))],
            structured_content=doc,
            is_error=doc.get("status") == "error",
        )

    server: Server[Any] = Server(
        "wintestkit",
        version=__version__,
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )

    def close() -> None:
        # Cleanup runs on the same thread, after any in-flight desktop operation completes.
        desktop.submit(context.close).result()
        desktop.shutdown(wait=True, cancel_futures=True)
        static.shutdown(wait=True, cancel_futures=True)

    return server, close


def serve(root: Path, permissions: Permissions) -> None:
    anyio.run(_serve, root, permissions)


async def _serve(root: Path, permissions: Permissions) -> None:
    server, close = create_server(root, permissions)
    async with stdio_server() as (read_stream, write_stream):
        previous = sys.stdout
        sys.stdout = sys.stderr
        try:
            await server.run(read_stream, write_stream, server.create_initialization_options())
        finally:
            try:
                close()
            finally:
                sys.stdout = previous
