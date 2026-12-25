"""Shared deterministic server harness for unit and contract tests."""

import io
import json
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeApp, FakeElement

from wintestkit.engine import actions, overlay, query
from wintestkit.server import Server
from wintestkit.uia import win32
from wintestkit.uia.constants import TreeScope
from wintestkit.uia.native_window import NativeWindowReader, RawWindow


class RpcElement(FakeElement):
    def find_first(self, scope: TreeScope, condition: Any = None) -> FakeElement | None:
        matches = self.find_all(scope, condition)
        return matches[0] if matches else None

    def get_property(self, name: str) -> Any:
        return False if name == "IsPassword" else self.name if name == "Name" else [1, 2]


class FakeWindowBackend:
    """Every handle is a visible push button, so no test reads a real desktop window."""

    def read(self, hwnd: int) -> RawWindow | None:
        return RawWindow(
            class_name="Button",
            style=0x50010001,
            ex_style=0,
            text="OK",
            control_id=1,
            process_id=1,
            thread_id=2,
            parent=hwnd + 1000,
            rect=(10, 20, 90, 50),
            client_rect=(0, 0, 80, 30),
            visible=True,
            enabled=True,
            dpi=96,
        )


def make_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Server, io.BytesIO, RpcElement]:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n", encoding="utf-8"
    )
    (tmp_path / "page.py").write_text(
        "from wintestkit import Page, Element\n"
        "print('user module print')\n"
        "class Main(Page):\n"
        "    ok = Element(['ControlType', 'Name'], ['Button', 'OK'])\n",
        encoding="utf-8",
    )
    button = RpcElement("Button", "OK")
    window = RpcElement("Window", "Demo", children=[button])
    output = io.BytesIO()
    server = Server(output)
    server.app = FakeApp([window])
    server.window_reader = NativeWindowReader(FakeWindowBackend())
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    monkeypatch.setattr(overlay, "flash", lambda *args, **kwargs: None)
    monkeypatch.setattr(actions, "bring_to_front", lambda element: True)
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: False)
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: False)
    return server, output, button


def request(server: Server, output: io.BytesIO, method: str, params: Any = None) -> dict[str, Any]:
    server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": {} if params is None else params}
    )
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    output.seek(0)
    output.truncate()
    return next(message for message in reversed(messages) if "id" in message)
