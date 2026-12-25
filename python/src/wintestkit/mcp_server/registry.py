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


#: What the server tells an agent once, when it connects.
INSTRUCTIONS = """\
WinTestKit describes and checks the page objects, flows and UI tests of a Windows desktop \
application.

Start with the source: search_definitions finds what exists and describe_page shows what a page \
offers. Neither needs the application. A page, member or flow is named by file and name, such as \
pages/main.py::MainPage.save; the answers give these names, so copy them from there.

The live tools read the application that the project's settings name. It has to run already. \
inspect_window and find_controls end each control with a reference (ctl-…): pass it as control to \
the other tools. Take a new reference after a flow, a restart or a change to the source.

Tools that need a permission the user has not given are not listed. An error says what was wrong \
and what to do next."""


def _string(description: str) -> dict[str, Any]:
    return {"type": "string", "maxLength": 4096, "description": description}


def _whole(description: str, minimum: int, maximum: int) -> dict[str, Any]:
    return {
        "type": "integer",
        "minimum": minimum,
        "maximum": maximum,
        "description": description,
    }


def _switch(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


_MATCHED = "Matches the whole text, or a regular expression written as /pattern/."
_BASE_TOOLS = (
    Tool(
        "describe_page",
        "Describe a page or component from source without importing project code.",
        {
            "type": "object",
            "properties": {
                "target": _string(
                    "The page or component as FILE::Page, such as pages/main.py::MainPage, or only "
                    "its class name."
                ),
                "limit": _whole("The most selectors and the most intents to list.", 1, 500),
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
                "text": _string("What to look for in names, paths, locators and descriptions."),
                "automationId": _string("Only selectors with this AutomationId."),
                "name": _string("Only selectors with this Name (the label on the control)."),
                "type": _string("Only selectors of this element type, such as Button."),
                "page": _string("Only what this page reaches: FILE::Page or a class name."),
                "component": _string(
                    "Only what is reached through this component: FILE::Component or a class name."
                ),
                "kinds": {
                    "type": "array",
                    "items": {"enum": ["selector", "component", "page", "intent", "flow"]},
                    "maxItems": 5,
                    "description": "The kinds to list; leave it out for all. An intent is a "
                    "method of a page.",
                },
                "limit": _whole("The most hits to list (50 when left out).", 1, 500),
                "maxBindings": _whole(
                    "The most paths to list for each hit (25 when left out).", 1, 500
                ),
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
            "properties": {
                "target": _string(
                    "The page member as FILE::Page.member, such as pages/main.py::MainPage.save."
                )
            },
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
            "properties": {
                "live": _switch(
                    "true compares what the definitions find in the running application. false "
                    "or left out compares the source."
                )
            },
            "additionalProperties": False,
        },
        duplicates,
    ),
    Tool(
        "lint",
        "Lint source offline.",
        {
            "type": "object",
            "properties": {"strict": _switch("true counts a warning as a failure too.")},
            "additionalProperties": False,
        },
        lint,
    ),
    Tool(
        "list_flows",
        "List flows offline without executing them.",
        {
            "type": "object",
            "properties": {
                "text": _string(
                    "Only flows with all these words in the name, file, description, parameters or "
                    "start page."
                )
            },
            "additionalProperties": False,
        },
        flows,
    ),
)


# Live calls share these bounded schemas; permissions are checked again for each call.
_BACKEND = {
    "enum": ["uia", "wpf"],
    "description": "uia reads what Windows shows of every application (used when left out). wpf "
    "reads the objects of a WPF application and needs --allow-managed.",
}
_MAX_NODES = _whole("The most controls to read (2000 when left out).", 1, 10000)
_MAX_DEPTH = _whole("How many levels below the window to read (20 when left out).", 0, 50)
_CONTROL = _string(
    "The reference that inspect_window or find_controls gave the control, such as ctl-48d6-264."
)
_FILTERS: dict[str, Any] = {
    "window": _string(
        "The title of the window: the whole title, or a regular expression written as /pattern/. "
        "Left out, it is the main window; a filter that finds nothing there searches the others."
    ),
    "automationId": _string(f"The AutomationId of the control. {_MATCHED}"),
    "name": _string(f"The name of the control, usually its label. {_MATCHED}"),
    "controlType": _string("The control type, such as Button, Edit, CheckBox or DataItem."),
    "className": _string(f"The class name of the control. {_MATCHED}"),
    "search": _string(
        "Text that appears anywhere in the type, AutomationId, name, class name or text of the "
        "control."
    ),
    "backend": _BACKEND,
    "maxNodes": _MAX_NODES,
    "maxDepth": _MAX_DEPTH,
    "maxResults": _whole("The most controls to answer (500 when left out).", 1, 500),
}
_ELEMENT = _string(
    "An element of a page as FILE::Page.member, such as pages/main.py::MainPage.save."
)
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
            "properties": {"control": _CONTROL},
            "required": ["control"],
            "additionalProperties": False,
        },
        ("inspect",),
    ),
    "validate_locator": (
        "Validate an existing element binding. Imports and runs project code; "
        "trust is not a sandbox.",
        {
            "type": "object",
            "properties": {"target": _ELEMENT},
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


LIVE_SCHEMAS.update(
    {
        "find_existing_definitions": (
            "Find definitions and ownership for a control. "
            "Imports project code; trust is not a sandbox.",
            {
                "type": "object",
                "properties": {"control": _CONTROL},
                "required": ["control"],
                "additionalProperties": False,
            },
            ("inspect", "trust"),
        ),
        "suggest_locator": (
            "Suggest a locator for a control. Imports project code; trust is not a sandbox.",
            {
                "type": "object",
                "properties": {
                    "control": _CONTROL,
                    "new": _switch(
                        "true writes a new selector, also when a definition could be reused."
                    ),
                },
                "required": ["control"],
                "additionalProperties": False,
            },
            ("inspect", "trust"),
        ),
        "coverage": (
            "Show which controls of a window have a definition and which don't. "
            "Imports project code; trust is not a sandbox.",
            {
                "type": "object",
                "properties": {
                    "window": _string(
                        "The title of the window: the whole title, or a regular expression "
                        "written as /pattern/. Left out, it is the main window."
                    ),
                    "page": _string(
                        "Only the controls of this page, as FILE::Page, such as "
                        "pages/main.py::MainPage."
                    ),
                    "control": {
                        **_CONTROL,
                        "description": "Only this control and what is in it: the reference that "
                        "inspect_window or find_controls gave it, such as ctl-48d6-264.",
                    },
                    "all": _switch(
                        "true counts the parts of the window frame, scroll bars and control "
                        "templates too."
                    ),
                    "backend": _BACKEND,
                    "maxNodes": _MAX_NODES,
                    "maxDepth": _MAX_DEPTH,
                    "budget": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 600,
                        "description": "How many seconds to look for definitions (10 when left "
                        "out). What is left then is pending.",
                    },
                    "limit": _whole(
                        "The most controls to list (500 when left out); the counts stay complete.",
                        1,
                        500,
                    ),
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
                    "target": _string(
                        "The flow as FILE::name, such as flows/tour.py::tour, or only its name. "
                        "list_flows gives them."
                    ),
                    "arguments": {
                        "type": "object",
                        "description": "The values of the flow's parameters by name, such as "
                        '{"count": 2}. Leave it out for a flow without parameters.',
                        "additionalProperties": {
                            "type": ["string", "integer", "number", "boolean"]
                        },
                    },
                },
                "required": ["target"],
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
            "target": _ELEMENT,
            "control": {
                **_CONTROL,
                "description": f"{_CONTROL['description']} Give it with locator, to try one that "
                "is not in the project yet.",
            },
            "locator": {
                "type": "object",
                "description": "What the control has to match, such as "
                '{"automationId": "btnSave"}. Properties are automationId, name, controlType, '
                "className, HelpText and Spy names; a value is text or "
                '{"regex": "…", "flags": "i"}. index and depth are numbers.',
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
