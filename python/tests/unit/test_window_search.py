"""The Spy's search of a whole window: what matches, where it says it is, and when it stops."""

import re
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeElement
from rpc_support import make_server, request

from wintestkit.errors import InspectorError, UIAError
from wintestkit.inspector.models import Locator, ObjectRef, TypeInfo
from wintestkit.inspector.paths import PathSegment
from wintestkit.live import window_search
from wintestkit.live.window_search import Found


class Agent:
    """A tree of objects: id -> (type, x:Name, AutomationId, text, parent id)."""

    def __init__(self, **objects: tuple[str, str, str, str, str]) -> None:
        self.objects = objects
        self.parents_asked = 0
        self.incomplete = False
        self.failing: set[str] = set()

    def ref(self, key: str) -> ObjectRef:
        kind = self.objects[key][0]
        bases = ("System.Windows.Interop.HwndHost",) if kind.endswith("Host") else ()
        return ObjectRef("s", key, 1, TypeInfo(kind, f"Demo.{kind}", "Demo", "", bases), "d")

    def query_find_all(self, locator: Any, **kwargs: Any) -> Any:
        locator = Locator.from_json(locator.to_json())  # what the agent would refuse fails here
        (predicate,) = locator.predicates
        if predicate.kind == "assignableTo":
            hits = [
                key for key in self.objects if predicate.full_name in self.ref(key).type.base_types
            ]
        else:
            segment = predicate.path[0]
            if segment.name in self.failing:
                raise InspectorError("Too slow", code="timeout")
            place = {"Name": 1, "automation_id": 2, "Text": 3, "name": 3}[segment.name]
            place = 0 if segment.kind == "type" else place
            hits = [
                key
                for key, value in self.objects.items()
                if re.search(predicate.pattern, value[place])
            ]
        found = hits[: locator.limit]
        return SimpleNamespace(
            matches=tuple(map(self.ref, found)),
            complete=not self.incomplete and len(found) == len(hits),
        )

    def parent(self, object_id: str, generation: int, **kwargs: Any) -> ObjectRef | None:
        assert kwargs["tree"] == "objects"
        self.parents_asked += 1
        above = self.objects[object_id][4]
        return self.ref(above) if above else None

    def read(self, object_id: str, generation: int, paths: Any, **kwargs: Any) -> Any:
        _, name, automation_id, text, _ = self.objects[object_id]
        values = {"Name": name, "Text": text, "automation_id": automation_id}
        return [
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=values[path[0].name]))
            for path in paths
        ], ""


def demo() -> Agent:
    return Agent(
        window=("Window", "", "", "Orders", ""),
        tabs=("TabControl", "", "", "", "window"),
        details=("TabItem", "", "detailsTab", "Details", "tabs"),
        grid=("Grid", "LayoutRoot", "", "", "details"),
        plain=("StackPanel", "", "", "", "grid"),
        save=("Button", "SaveButton", "btnSave", "Save", "plain"),
        saved=("TextBlock", "", "", "Saved at 10:42", "plain"),
    )


def search(agent: Any, text: str, **options: Any) -> window_search.SearchResult:
    return window_search.search_objects(agent, agent.ref("window"), text, tree="objects", **options)


def test_a_match_says_which_named_parents_it_is_in() -> None:
    agent = demo()
    result = search(agent, "SAVE")
    assert [item.element.object_id for item in result.found] == ["save", "saved"]
    # The id that matched goes along: the row in the tree doesn't show it.
    assert [item.automation_id for item in result.found] == ["btnSave", ""]
    # The tab control and the panel have nothing to be called by.
    assert result.found[0].path == ('Window "Orders"', 'TabItem "Details"', "Grid LayoutRoot")
    assert result.found[1].path == result.found[0].path
    assert result.complete
    # Both are in the same panel, whose parents are asked for once.
    assert agent.parents_asked == 7


@pytest.mark.parametrize("text", ["btnsave", "savebutton", "10:42", "button"])
def test_ids_names_texts_and_types_are_searched(text: str) -> None:
    assert search(demo(), text).found


def test_more_matches_than_the_limit_are_reported() -> None:
    result = search(demo(), "a", limit=2)
    assert len(result.found) == 2
    assert not result.complete


def test_a_part_that_cannot_be_searched_makes_the_result_incomplete() -> None:
    agent = demo()
    agent.failing = {"Text"}
    result = search(agent, "save")
    assert [item.element.object_id for item in result.found] == ["save", "saved"]
    assert not result.complete


def test_the_text_of_a_secret_parent_is_left_out_of_the_path() -> None:
    agent = Agent(
        window=("Window", "", "", "Sign in", ""),
        box=("TextBox", "PasswordBox", "", "hunter2", "window"),
        icon=("Image", "Eye", "", "", "box"),
    )
    assert search(agent, "eye").found[0].path == ('Window "Sign in"', "TextBox PasswordBox")


@pytest.mark.parametrize(
    ("text", "matches", "other"),
    [
        ("a.b", "xA.Bx", "aXb"),
        ("(1) [x] a\\b c?", "(1) [X] A\\B C?", "1 x ab c"),
        ("été", "L'ÉTÉ", "ete"),
        ("#1 & ~2-3", "#1 & ~2-3", "#1 & 2-3"),
    ],
)
def test_text_is_matched_as_written_in_either_case(text: str, matches: str, other: str) -> None:
    predicate = window_search.text_predicate((PathSegment("object", "Text"),), text)
    assert type(predicate).from_json(predicate.to_json()) == predicate
    assert predicate.pattern is not None
    assert re.search(predicate.pattern, matches)
    assert not re.search(predicate.pattern, other)


def test_the_longest_text_fits_the_agents_pattern() -> None:
    text = "é" * window_search.MAX_TEXT
    predicate = window_search.text_predicate((PathSegment("object", "Text"),), text)
    assert type(predicate).from_json(predicate.to_json()) == predicate


def test_hosts_of_native_windows_are_found_except_the_winforms_one() -> None:
    agent = Agent(
        window=("Window", "", "", "Orders", ""),
        web=("WebHost", "Report", "", "", "window"),
    )
    hosts = window_search.hosts_of(agent, agent.ref("window"), tree="objects")
    assert [(host.element.object_id, host.path) for host in hosts] == [
        ("web", ('Window "Orders"',))
    ]


# -- through UI Automation ----------------------------------------------------------------------


def window_of(*children: FakeElement) -> list[Found]:
    return [Found(FakeElement("Window", "Demo", children=list(children)), ())]


def test_a_window_is_walked_in_tree_order() -> None:
    save = FakeElement("Button", "Save")
    group = FakeElement(
        "Group", "Address", "address", children=[FakeElement("Pane", children=[save])]
    )
    last = FakeElement("Text", "Not saved")
    result = window_search.walk_elements(window_of(group, last), "SAVE")
    assert [(item.element, item.path) for item in result.found] == [
        (save, ('Group "Address"',)),
        (last, ()),
    ]
    assert result.complete


def test_a_walk_stops_at_its_limit_and_its_time() -> None:
    rows = [FakeElement("Text", f"Row {number}") for number in range(5)]
    assert not window_search.walk_elements(window_of(*rows), "row", limit=4).complete
    assert window_search.walk_elements(window_of(*rows), "row", limit=5).complete
    ticks = iter(range(100))
    result = window_search.walk_elements(
        window_of(*rows), "row", seconds=3, clock=lambda: next(ticks)
    )
    assert len(result.found) == 5 and not result.complete


def test_an_element_that_closes_during_the_walk_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    gone, save = FakeElement("Pane", "Gone"), FakeElement("Button", "Save")

    def closed(*args: Any, **kwargs: Any) -> Any:
        raise UIAError("gone")

    monkeypatch.setattr(gone, "find_all", closed)
    result = window_search.walk_elements(window_of(gone, save), "save")
    assert [item.element for item in result.found] == [save]
    assert not result.complete


def test_the_request_returns_rows_the_spy_can_open(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, button = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    (window,) = request(server, output, "inspect.roots")["result"]
    ask = {"nodeId": window["nodeId"], "text": " ok "}
    result = request(server, output, "inspect.search", ask)["result"]
    assert result["complete"] is True
    assert [(item["node"]["nodeId"], item["path"]) for item in result["matches"]] == [
        (button.runtime_id, [])
    ]
    read = {"nodeId": button.runtime_id, "includeAncestors": True}
    assert request(server, output, "inspect.properties", read)["result"]["info"]["name"] == "OK"


@pytest.mark.parametrize(
    "change", [{"text": " "}, {"text": "x" * 101}, {"text": 5}, {"tree": "other"}, {"more": 1}]
)
def test_the_request_refuses_what_it_cannot_search(
    change: dict[str, Any], tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    request(server, output, "initialize", {"root": str(tmp_path)})
    answer = request(server, output, "inspect.search", {"nodeId": "1", "text": "ok", **change})
    assert answer["error"]["code"] == -32602
    answer = request(server, output, "inspect.search", {"nodeId": "none", "text": "ok"})
    assert answer["error"]["code"] == -32005
