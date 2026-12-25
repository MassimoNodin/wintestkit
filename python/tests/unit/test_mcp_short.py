"""The short form of MCP answers: one line per control, a size limit, and the full document on ask."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import jsonschema
import pytest
from fakes import FakeApp, FakeElement
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from wintestkit.mcp_server.permissions import Permissions
from wintestkit.mcp_server.registry import LIVE_SCHEMAS, TOOLS
from wintestkit.mcp_server.server import create_server
from wintestkit.mcp_server.short import MAX_CHARACTERS, SHORTENED, control_line, shorten


def node(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ref": "wtkref1." + "x" * 400,
        "sessionRef": "ctl-1",
        "backend": "uia",
        "depth": 0,
        "controlType": "Button",
        "automationId": "",
        "name": "",
        "className": "Button",
        "enabled": True,
        "visible": True,
        "rect": {"left": 1, "top": 2, "right": 3, "bottom": 4},
        "runtimeId": "42.1",
        "ancestors": [],
    }
    return {**base, **fields}


def inspection(results: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "command": "inspect",
        "status": "ok",
        "complete": True,
        "results": results,
        "diagnostics": [],
        "backend": "uia",
        "query": {"name": None, "search": None},
        "windows": [{"title": "Orders", "handle": 5, "backend": "uia", "status": "ok"}],
        "traversal": {"visited": len(results)},
        **extra,
    }


@pytest.mark.parametrize(
    ("fields", "line"),
    [
        ({"name": "Save", "automationId": "btnSave"}, 'Button "Save" #btnSave ctl-1'),
        ({"name": "Save", "enabled": False}, 'Button "Save" (disabled) ctl-1'),
        ({"name": "Two\n lines", "visible": False}, 'Button "Two lines" (not visible) ctl-1'),
        ({"className": "OrderGrid"}, "Button class=OrderGrid ctl-1"),
        ({"xName": "PART_Ok", "typeName": "OkButton"}, "OkButton x:Name=PART_Ok ctl-1"),
        ({"name": None, "automationId": "pwd", "redacted": ["name"]}, None),
        ({"name": "Save", "sessionRef": None}, 'Button "Save" (no reference)'),
        ({"typeName": "TextBlock", "text": "Total", "peerless": True}, None),
    ],
)
def test_a_control_is_one_line(fields: dict[str, Any], line: str | None) -> None:
    shown = control_line(node(**fields))
    if line is not None:
        assert shown == line
    elif "redacted" in fields:
        assert shown == "Button #pwd (text hidden) ctl-1"
    else:
        assert shown == 'TextBlock "Total" (not in UI Automation) ctl-1'


def test_a_long_name_is_cut() -> None:
    shown = control_line(node(name="word " * 200))
    assert len(shown) < 150 and "…" in shown


def test_an_inspected_window_is_an_indented_list() -> None:
    doc = inspection(
        [
            node(controlType="Window", name="Orders", sessionRef="ctl-1"),
            node(controlType="Pane", automationId="main", depth=1, sessionRef="ctl-2"),
            node(name="Save", depth=2, sessionRef="ctl-3"),
        ]
    )
    short = shorten("inspect_window", doc)
    assert short["results"] == [
        'Window "Orders" ctl-1',
        "  Pane #main ctl-2",
        '    Button "Save" ctl-3',
    ]
    assert short["status"] == "ok" and short["complete"] is True
    assert "wtkref1" not in json.dumps(short)
    assert short["windows"] == [{"title": "Orders", "backend": "uia", "status": "ok"}]


def test_a_found_control_says_where_it_sits() -> None:
    ancestors = [
        {"controlType": "Window", "name": "Orders"},
        {"controlType": "TabItem", "name": "Details"},
        {"controlType": "Pane"},
        {"controlType": "Group", "automationId": "address"},
    ]
    doc = inspection(
        [node(name="Save", depth=4, ancestors=ancestors)], query={"name": "Save", "search": None}
    )
    assert shorten("find_controls", doc)["results"] == [
        'Button "Save" ctl-1  in TabItem "Details" > Group #address'
    ]


def test_a_long_answer_is_cut_and_says_how_to_narrow_it() -> None:
    doc = inspection([node(name=f"Row {n}", sessionRef=f"ctl-{n}") for n in range(2000)])
    short = shorten("inspect_window", doc)
    assert len(json.dumps(short["results"], ensure_ascii=False)) <= MAX_CHARACTERS + 2
    assert short["status"] == "partial" and short["complete"] is False
    assert short["truncated"] == {
        "reason": "max-characters",
        "limit": MAX_CHARACTERS,
        "total": 2000,
    }
    message = short["diagnostics"][-1]["message"]
    assert message.startswith(f"Only the first {len(short['results'])} of 2000 results are shown.")
    assert "find_controls" in message


def test_an_earlier_limit_stays_the_reason() -> None:
    doc = inspection(
        [node(name=f"Row {n}") for n in range(2000)],
        truncated={"reason": "max-nodes", "limit": 2000},
        status="partial",
        complete=False,
    )
    assert shorten("inspect_window", doc)["truncated"]["reason"] == "max-nodes"


def test_coverage_shows_the_definition_behind_each_control() -> None:
    doc = inspection(
        [
            node(
                name="Save",
                category="covered",
                definitions=[{"id": "pages/orders.py::Orders.save"}],
            ),
            node(name="Print", sessionRef="ctl-2", category="notCovered", related=[]),
        ],
        command="coverage",
        counts={"covered": 1, "notCovered": 1},
        notInspected={"unexpanded": 0, "virtualized": 3},
        completeness={"pageErrors": [], "notes": [], "pendingDefinitions": 0, "revision": "abc"},
        scope={"type": "windows"},
    )
    short = shorten("coverage", doc)
    assert short["results"] == [
        'Button "Save" ctl-1  covered: pages/orders.py::Orders.save',
        'Button "Print" ctl-2  notCovered',
    ]
    assert short["counts"] == {"covered": 1, "notCovered": 1}
    assert short["notInspected"] == {"virtualized": 3}
    assert "completeness" not in short


def test_an_error_keeps_its_whole_document() -> None:
    doc = {"version": 1, "command": "coverage", "status": "error", "error": {"code": "stale"}}
    assert shorten("coverage", doc) is doc
    other = {"status": "ok", "results": [node()]}
    assert shorten("get_control_properties", other) is other


def project(root: Path, elements: int) -> None:
    (root / "pyproject.toml").write_text("[tool.wintestkit]\nbackend = 'uia'\n", encoding="utf-8")
    lines = [f"    field_{n} = Element('AutomationId', 'field{n}')" for n in range(elements)]
    (root / "pages.py").write_text(
        "from wintestkit import Element, Page, Window\n\n\n"
        "class OrderPage(Page):\n"
        '    """One order."""\n\n'
        "    window = Window('Name', 'Orders')\n" + "\n".join(lines) + "\n\n"
        "    def fill(self, name: str) -> None:\n"
        '        """Fill the first field."""\n'
        "        self.field_0.type(name)\n",
        encoding="utf-8",
    )


def offline(root: Path, name: str, **arguments: Any) -> dict[str, Any]:
    tool = next(item for item in TOOLS if item.name == name)
    jsonschema.validate(arguments, tool.schema)
    return tool.handler(root, arguments)


def test_a_page_lists_its_elements_and_intents_on_lines(tmp_path: Path) -> None:
    project(tmp_path, 2)
    full = offline(tmp_path, "describe_page", target="pages.py::OrderPage")
    short = shorten("describe_page", full)
    page = short["results"][0]
    assert page["selectors"][0].startswith('field_0  Element[AutomationId="field0"]  pages.py:8')
    assert page["intents"] == [
        "fill(name: str) -> None  Fill the first field.  pages.py:11",
    ]
    assert page["source"] == "pages.py:4" and page["summary"] == "One order."
    assert len(json.dumps(short)) * 4 < len(json.dumps(full))


def test_describe_page_takes_a_limit(tmp_path: Path) -> None:
    project(tmp_path, 10)
    doc = offline(tmp_path, "describe_page", target="pages.py::OrderPage", limit=3)
    page = doc["results"][0]
    assert len(page["selectors"]) == 3 and page["counts"]["selectors"] == 11
    assert doc["truncated"] == {"reason": "limit", "limit": 3} and doc["status"] == "partial"


def test_a_page_with_too_many_elements_is_cut(tmp_path: Path) -> None:
    project(tmp_path, 500)
    short = shorten("describe_page", offline(tmp_path, "describe_page", target="OrderPage"))
    page = short["results"][0]
    assert 0 < len(page["selectors"]) < 501 and page["intents"]
    assert "search_definitions" in short["diagnostics"][-1]["message"]
    assert len(json.dumps(short, ensure_ascii=False)) < MAX_CHARACTERS + 1500


def test_search_names_the_definition_and_its_targets(tmp_path: Path) -> None:
    project(tmp_path, 2)
    short = shorten("search_definitions", offline(tmp_path, "search_definitions", text="field_1"))
    assert short["results"] == [
        {
            "kind": "selector",
            "id": "pages.py::OrderPage.field_1",
            "match": "exact",
            "locator": 'Element[AutomationId="field1"]',
            "source": "pages.py:9",
            "targets": ["pages.py::OrderPage.field_1"],
            "callerCount": 0,
        }
    ]


def test_every_shortened_tool_takes_a_detail() -> None:
    schemas = {tool.name: tool.schema for tool in TOOLS}
    schemas |= {name: item[1] for name, item in LIVE_SCHEMAS.items()}
    for name, schema in schemas.items():
        assert ("detail" in schema["properties"]) is (name in SHORTENED), name


def test_the_server_answers_short_unless_asked_for_everything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project(tmp_path, 2)
    window = FakeElement("Window", "Orders", children=[FakeElement("Button", "Save", "save")])
    server, close = create_server(
        tmp_path, Permissions.from_flags(allow_inspect=True), factory=lambda cfg: FakeApp([window])
    )

    async def run() -> None:
        async with (
            create_client_server_memory_streams() as (client, streams),
            anyio.create_task_group() as group,
        ):
            group.start_soon(server.run, *streams, server.create_initialization_options())
            async with ClientSession(*client) as session:
                await session.initialize()
                short = await session.call_tool("inspect_window", {})
                assert short.structured_content is not None
                assert short.structured_content["results"][1].startswith('  Button "Save" #save')
                assert json.loads(short.content[0].text) == short.structured_content  # type: ignore[union-attr]
                full = await session.call_tool("inspect_window", {"detail": "full"})
                assert full.structured_content is not None
                assert full.structured_content["results"][1]["automationId"] == "save"
                wrong = await session.call_tool("inspect_window", {"detail": "tiny"})
                assert wrong.structured_content is not None
                assert wrong.structured_content["error"]["code"] == "invalid-arguments"
            group.cancel_scope.cancel()

    try:
        anyio.run(run)
    finally:
        close()
