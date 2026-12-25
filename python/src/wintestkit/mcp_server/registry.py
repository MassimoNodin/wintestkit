"""Registry for the implemented MCP tools."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from wintestkit.mcp_server.short import SHORTENED
from wintestkit.mcp_server.tools.duplicates import duplicates
from wintestkit.mcp_server.tools.flows import flows
from wintestkit.mcp_server.tools.lint import lint
from wintestkit.mcp_server.tools.static import describe, search
from wintestkit.mcp_server.tools.usages import usages


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[Path, dict[str, Any]], dict[str, Any]]


_STRING = {"type": "string", "maxLength": 4096}
_BASE_TOOLS = (
    Tool(
        "describe_page",
        "Describe a page or component from source without importing project code. "
        "limit is the most selectors and the most intents to list.",
        {
            "type": "object",
            "properties": {
                "target": _STRING,
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
        describe,
    ),
    Tool(
        "search_definitions",
        "Search definitions and intents from source without importing project code.",
        {
            "type": "object",
            "properties": {
                **{
                    key: _STRING
                    for key in ("text", "automationId", "name", "type", "page", "component")
                },
                "kinds": {
                    "type": "array",
                    "items": {"enum": ["selector", "component", "page", "intent", "flow"]},
                    "maxItems": 5,
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "maxBindings": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "additionalProperties": False,
        },
        search,
    ),
)


_OFFLINE_TOOLS = (
    *_BASE_TOOLS,
    Tool(
        "find_usages",
        "Find source usages offline.",
        {
            "type": "object",
            "properties": {"target": _STRING},
            "required": ["target"],
            "additionalProperties": False,
        },
        usages,
    ),
    Tool(
        "find_duplicates",
        "Find duplicate selectors offline; live mode requires trust and inspection.",
        {
            "type": "object",
            "properties": {"live": {"type": "boolean"}},
            "additionalProperties": False,
        },
        duplicates,
    ),
    Tool(
        "lint",
        "Lint source offline.",
        {
            "type": "object",
            "properties": {"strict": {"type": "boolean"}},
            "additionalProperties": False,
        },
        lint,
    ),
    Tool(
        "list_flows",
        "List flows offline without executing them.",
        {"type": "object", "properties": {"text": _STRING}, "additionalProperties": False},
        flows,
    ),
)


# Live calls share these bounded schemas; permissions are checked again for each call.
_FILTERS: dict[str, Any] = {
    **{
        key: _STRING
        for key in ("window", "automationId", "name", "controlType", "className", "search")
    },
    "backend": {"enum": ["uia", "wpf"]},
    "maxNodes": {"type": "integer", "minimum": 1, "maximum": 10000},
    "maxDepth": {"type": "integer", "minimum": 0, "maximum": 50},
    "maxResults": {"type": "integer", "minimum": 1, "maximum": 500},
}
LIVE_SCHEMAS: dict[str, tuple[str, dict[str, Any], tuple[str, ...]]] = {
    "inspect_window": (
        "Inspect the configured application's window. WPF requires --allow-managed. "
        "A timed-out or cancelled desktop call keeps running; later desktop calls wait for it.",
        {"type": "object", "properties": _FILTERS, "additionalProperties": False},
        ("inspect",),
    ),
    "find_controls": (
        "Find controls in the configured window; provide a filter. WPF requires --allow-managed.",
        {"type": "object", "properties": _FILTERS, "additionalProperties": False},
        ("inspect",),
    ),
    "get_control_properties": (
        "Read actionable properties for an inspected control; WPF requires --allow-managed.",
        {
            "type": "object",
            "properties": {"ref": _STRING},
            "required": ["ref"],
            "additionalProperties": False,
        },
        ("inspect",),
    ),
    "validate_locator": (
        "Validate an existing element binding. Imports and runs project code; "
        "trust is not a sandbox.",
        {
            "type": "object",
            "properties": {"target": _STRING},
            "required": ["target"],
            "additionalProperties": False,
        },
        ("inspect", "trust"),
    ),
    "list_open_pages": (
        "List open pages. Imports and runs project code; trust is not a sandbox.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        ("inspect", "trust"),
    ),
}


_CONTROL = {
    "type": "object",
    "properties": {"control": _STRING, "new": {"type": "boolean"}},
    "required": ["control"],
    "additionalProperties": False,
}
LIVE_SCHEMAS.update(
    {
        "find_existing_definitions": (
            "Find definitions and ownership for a control. "
            "Imports project code; trust is not a sandbox.",
            _CONTROL,
            ("inspect", "trust"),
        ),
        "suggest_locator": (
            "Suggest a locator for a control. Imports project code; trust is not a sandbox.",
            _CONTROL,
            ("inspect", "trust"),
        ),
        "coverage": (
            "Measure coverage. Imports project code; trust is not a sandbox.",
            {
                "type": "object",
                "properties": {
                    "window": _STRING,
                    "page": _STRING,
                    "control": _STRING,
                    "backend": {"enum": ["uia", "wpf"]},
                    "maxNodes": {"type": "integer", "minimum": 1, "maximum": 10000},
                    "maxDepth": {"type": "integer", "minimum": 0, "maximum": 50},
                    "budget": {"type": "number", "minimum": 0, "maximum": 600},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                },
                "additionalProperties": False,
            },
            ("inspect", "trust"),
        ),
        "run_flow": (
            "Run a flow once; it changes state and executes project code. Trust is not a sandbox.",
            {
                "type": "object",
                "properties": {
                    "target": _STRING,
                    "arguments": {
                        "type": "object",
                        "additionalProperties": {
                            "type": ["string", "integer", "number", "boolean"]
                        },
                    },
                },
                "required": ["target", "arguments"],
                "additionalProperties": False,
            },
            ("inspect", "trust", "run-flow"),
        ),
    }
)

LIVE_SCHEMAS["validate_locator"] = (
    LIVE_SCHEMAS["validate_locator"][0],
    {
        "type": "object",
        "properties": {
            "target": _STRING,
            "control": _STRING,
            "locator": {
                "type": "object",
                "minProperties": 1,
                "maxProperties": 32,
            },
        },
        "oneOf": [
            {
                "required": ["target"],
                "not": {"anyOf": [{"required": ["control"]}, {"required": ["locator"]}]},
            },
            {"required": ["control", "locator"], "not": {"required": ["target"]}},
        ],
        "additionalProperties": False,
    },
    ("inspect", "trust"),
)

_DETAIL = {
    "enum": ["short", "full"],
    "default": "short",
    "description": "short: what you need to choose the next step. full: every field, which can be "
    "very long.",
}


def _with_detail(schema: dict[str, Any]) -> dict[str, Any]:
    return {**schema, "properties": {**schema["properties"], "detail": _DETAIL}}


TOOLS = tuple(
    replace(tool, schema=_with_detail(tool.schema)) if tool.name in SHORTENED else tool
    for tool in _OFFLINE_TOOLS
)
for _name in SHORTENED:
    if _name in LIVE_SCHEMAS:
        _text, _schema, _needs = LIVE_SCHEMAS[_name]
        LIVE_SCHEMAS[_name] = (_text, _with_detail(_schema), _needs)
