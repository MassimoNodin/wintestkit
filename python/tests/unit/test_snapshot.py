"""The WPF object snapshot a failing test saves: what it reads, its labels, limits and file."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from wintestkit.engine import snapshot
from wintestkit.inspector.models import ObjectRef, TypeInfo

LISTBOX = ("System.Windows.Controls.ListBox", "System.Windows.Controls.ItemsControl")


class Obj:
    """One object of the fake app: its type, x:Name, texts and children."""

    def __init__(
        self,
        type_name: str,
        *children: Obj,
        name: str = "",
        text: str | None = "",
        bases: tuple[str, ...] = (),
        items: list[str] | None = None,
        hwnd: int = 0,
        extra: dict[str, Any] | None = None,
    ) -> None:
        self.type_name, self.children, self.name, self.text = type_name, list(children), name, text
        self.bases, self.items, self.hwnd, self.extra = bases, items, hwnd, extra or {}


def _value(scalar: Any, status: str = "ok", kind: str = "string") -> Any:
    return SimpleNamespace(
        status=status, scalar=scalar, kind=kind, runtime_type="", object_ref=None
    )


class FakeClient:
    """Answers the agent calls a snapshot makes, and counts them."""

    def __init__(self, *roots: Obj, slow: float = 0.0, clock: list[float] | None = None) -> None:
        self.roots_list = list(roots)
        self.objects: dict[str, Obj] = {}
        self.calls: dict[str, int] = {}
        self.released: list[str] = []
        self.slow, self.clock = slow, clock

    def _count(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1
        if self.clock is not None:
            self.clock[0] += self.slow

    def _node(self, obj: Obj) -> Any:
        object_id = f"o{len(self.objects) + 1}"
        self.objects[object_id] = obj
        full = obj.type_name if "." in obj.type_name else f"App.{obj.type_name}"
        info = TypeInfo(full.rsplit(".", 1)[-1], full, "A", "A", obj.bases)
        ref = ObjectRef("s", object_id, 1, info, "d")
        return SimpleNamespace(
            object_ref=ref,
            label=obj.type_name,
            has_visual_children=bool(obj.children),
            has_logical_children=False,
        )

    def roots(self, *, deadline: float) -> Any:
        self._count("roots")
        return SimpleNamespace(items=[self._node(obj) for obj in self.roots_list])

    def children(self, object_id: str, generation: int, tree: str, **_: Any) -> Any:
        assert tree == "objects"
        self._count("children")
        children = [self._node(child) for child in self.objects[object_id].children]
        return SimpleNamespace(items=children, complete=True, next_token=None)

    def read(self, object_id: str, generation: int, paths: Any, *, deadline: float) -> Any:
        self._count("read")
        obj = self.objects[object_id]
        values = []
        for path in paths:
            segment = path[0]
            key = (segment.kind, segment.name)
            if key == ("property", "Name"):
                value = _value(obj.name)
            elif key in (("object", "NameText"), ("object", "Text")):
                value = _value(obj.text) if obj.text is not None else _value(None, "redacted")
            elif key == ("object", "OrdinalNo"):
                value = _value(1, kind="integer")
            elif key == ("object", "ItemTexts") and obj.items is not None:
                import base64

                encoded = [base64.b64encode(item.encode()).decode() for item in obj.items]
                value = _value("\n".join(["0", *encoded]))
            elif segment.kind == "property" and len(path) == 2 and path[0].name == "Items":
                value = _value(len(obj.items or []), kind="integer")
            elif segment.kind == "property" and segment.name in obj.extra:
                value = _value(obj.extra[segment.name])
            else:
                value = _value("", "unavailable")
            values.append(SimpleNamespace(path=path, value=value))
        return tuple(values), "read"

    def state_get(self, ref: Any, *, timeout_ms: int, deadline: float) -> Any:
        self._count("state")
        obj = self.objects[ref.object_id]
        return SimpleNamespace(
            bounds=SimpleNamespace(x=10.4, y=20.0, width=100.0, height=30.6),
            enabled=True,
            visible=True,
            offscreen=False,
            focused=False,
            window_handle=99,
            hosted_window_handle=obj.hwnd or None,
        )

    def release_refs(self, refs: Any, *, deadline: float) -> None:
        self.released += [ref.object_id for ref in refs]


def app_tree() -> Obj:
    return Obj(
        "MainWindow",
        Obj(
            "Grid",
            Obj("TextBlock", text="Price"),
            Obj("TextBlock", text="Price"),
            Obj("TextBox", name="passwordInput", text="hunter2"),
            Obj("ListBox", name="choices", bases=LISTBOX, items=["A", "B"]),
            Obj("Custom", extra={"Status": "Ready"}),
        ),
        text="Main title",
    )


def by_label(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    columns = result["columns"]
    found: dict[str, dict[str, Any]] = {}

    def walk(node: dict[str, Any]) -> None:
        found[node["l"]] = dict(zip(columns, node["v"], strict=True))
        for child in node.get("c", []):
            walk(child)

    for process in result["processes"]:
        for root in process["roots"]:
            walk(root)
    return found


def test_each_object_has_the_basic_rows_labels_and_parents() -> None:
    client = FakeClient(app_tree())
    keys = [
        *snapshot.DEFAULT_PROPERTIES,
        ".NET/Status",
        "Standard/FullName",
        "UI Automation/HelpText",
    ]
    reader = SimpleNamespace(
        read=lambda hwnd: {"handle": hwnd, "className": "HwndWrapper", "styles": [], "rawStyle": 0}
    )
    result = snapshot.snapshot(
        [(client, 7, "Demo.exe")],  # type: ignore[list-item]
        keys,
        window_reader=reader,
    )
    assert result["objects"] == 7 and not result["truncated"]
    assert result["notCaptured"] == ["UI Automation/HelpText"]
    rows = by_label(result)
    window = rows['WPFObject("HwndSource: MainWindow", "Main title")']
    assert window["Standard/Parent"] == 'Process("Demo")'
    # A window has its own native window rows.
    assert window["Win32 Window/Handle"] == "0x00000063 (99)"
    assert (window["Win32 Window/Window Class"], window["Win32 Window/Styles"]) == (
        "HwndWrapper",
        "(none)",
    )
    # Siblings with the same type and text are told apart by their ordinal.
    first, second = (
        rows['WPFObject("TextBlock", "Price", 1)'],
        rows['WPFObject("TextBlock", "Price", 2)'],
    )
    assert first["Standard/Parent"] == second["Standard/Parent"] == 'WPFObject("Grid", "")'
    assert first["Standard/FullName"] == (
        'Sys.Process("Demo").WPFObject("HwndSource: MainWindow", "Main title").'
        'WPFObject("Grid", "").WPFObject("TextBlock", "Price", 1)'
    )
    assert (first["Standard/Width"], first["Standard/Height"], first["Standard/Enabled"]) == (
        100,
        31,
        True,
    )
    assert first["Win32 Window/Handle"] is None  # only windows and window hosts have them
    assert rows['WPFObject("choices")'][".NET/wItemList"] == "A|B"
    assert rows['WPFObject("choices")'][".NET/wItemCount"] == 2
    assert rows['WPFObject("Custom", "")'][".NET/Status"] == "Ready"


def test_the_text_of_an_object_named_like_a_secret_is_never_kept() -> None:
    client = FakeClient(app_tree())
    result = snapshot.snapshot([(client, 7, "Demo.exe")])  # type: ignore[list-item]
    assert "hunter2" not in json.dumps(result)
    assert by_label(result)['WPFObject("passwordInput")'][".NET/WPFControlText"] is None


def test_the_object_cap_and_time_budget_truncate_and_hand_back_every_object() -> None:
    client = FakeClient(app_tree())
    capped = snapshot.snapshot([(client, 7, "Demo.exe")], max_objects=3)  # type: ignore[list-item]
    assert (capped["objects"], capped["truncated"], capped["reason"]) == (
        3,
        True,
        "more than 3 objects",
    )
    grid = capped["processes"][0]["roots"][0]["c"][0]
    assert grid["more"] is True
    assert sorted(client.released) == sorted(client.objects)  # listed but unvisited ones too
    clock = [0.0]
    slow = FakeClient(app_tree(), slow=1.0, clock=clock)
    timed = snapshot.snapshot(
        [(slow, 7, "Demo.exe")],  # type: ignore[list-item]
        budget=3.0,
        clock=lambda: clock[0],
    )
    # Each call costs a second here: the budget stops the walk partway, not before it starts.
    assert timed["truncated"] and timed["reason"] == "time budget used up"
    assert 1 <= timed["objects"] < 7


@pytest.mark.parametrize("late", [True, False])
def test_children_that_could_not_be_listed_are_never_reported_as_none(late: bool) -> None:
    clock = [0.0]
    client = FakeClient(app_tree(), clock=clock)
    listed = client.children

    def children(object_id: str, *args: Any, **kwargs: Any) -> Any:
        if client.objects[object_id].type_name == "Grid":
            clock[0] += 10.0 if late else 0.0  # the request ran into the budget, or just failed
            raise RuntimeError("no answer")
        return listed(object_id, *args, **kwargs)

    client.children = children  # type: ignore[method-assign]
    result = snapshot.snapshot(
        [(client, 7, "Demo.exe")],  # type: ignore[list-item]
        ["Standard/Label", "Standard/ChildCount"],
        budget=5.0,
        clock=lambda: clock[0],
    )
    grid = result["processes"][0]["roots"][0]["c"][0]
    assert grid["more"] is True and "c" not in grid
    assert by_label(result)['WPFObject("Grid", "")']["Standard/ChildCount"] is None
    assert result["truncated"] is late
    assert result.get("errors", 0) == (0 if late else 1)


def test_an_object_without_children_is_complete_even_at_the_cap() -> None:
    result = snapshot.snapshot([(FakeClient(Obj("Window")), 7, "Demo.exe")], max_objects=1)  # type: ignore[list-item]
    window = result["processes"][0]["roots"][0]
    assert not result["truncated"] and "more" not in window


def test_only_the_rows_asked_for_are_read() -> None:
    client = FakeClient(app_tree())
    result = snapshot.snapshot(
        [(client, 7, "Demo.exe")],  # type: ignore[list-item]
        [".NET/WPFControlText", "Standard/Label"],
    )
    assert result["columns"] == [".NET/WPFControlText", "Standard/Label"]
    assert "state" not in client.calls  # no geometry or state rows: no state calls
    assert client.calls["read"] == result["objects"]


def test_properties_come_from_the_editor_or_default() -> None:
    assert snapshot.properties_from_env({}) == snapshot.DEFAULT_PROPERTIES
    chosen = json.dumps(["Standard/Enabled", "bad key", "Standard/Enabled", ".NET/Status"])
    assert snapshot.properties_from_env({snapshot.PROPERTIES_ENV: chosen}) == (
        "Standard/Enabled",
        ".NET/Status",
    )
    assert (
        snapshot.properties_from_env({snapshot.PROPERTIES_ENV: "{"}) == snapshot.DEFAULT_PROPERTIES
    )
    assert snapshot.properties_from_env({snapshot.PROPERTIES_ENV: "[]"}) == ()


def test_write_snapshot_uses_only_the_sessions_the_test_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(app_tree())
    app = SimpleNamespace(pids=[7], process_name="Demo.exe", companion_processes=lambda: {})
    monkeypatch.setattr(snapshot, "app_sessions", lambda _: [(client, 7, "Demo.exe")])
    path = snapshot.write_snapshot(app, tmp_path / "objects.json")  # type: ignore[arg-type]
    assert path is not None
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["version"] == 1 and saved["objects"] == 7
    monkeypatch.setattr(snapshot, "app_sessions", lambda _: [])
    assert snapshot.write_snapshot(app, tmp_path / "none.json") is None  # type: ignore[arg-type]
    assert not (tmp_path / "none.json").exists()


def test_app_sessions_never_attach(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit import runtime
    from wintestkit.inspector import probe

    known = object()
    registry = SimpleNamespace(get=lambda identity: known if identity == "id-7" else None)
    monkeypatch.setattr(runtime, "inspector_sessions", lambda: registry)
    monkeypatch.setattr(probe, "current_identity", lambda pid: f"id-{pid}")
    app = SimpleNamespace(
        pids=[7, 8], process_name="Demo.exe", companion_processes=lambda: {"Side.exe": [7, 9]}
    )
    assert snapshot.app_sessions(app) == [(known, 7, "Demo.exe")]  # type: ignore[arg-type]
