"""Which page definitions resolve to a UI Automation node: exactness, soundness and cost."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeApp, FakeElement
from rpc_support import RpcElement, make_server, request

from wintestkit import coverage as coverage_module
from wintestkit.engine import query

PAGES = """
import re
from wintestkit import Button, Element, Page, Window


class Base(Page):
    window = Window('Name', "Demo")
    ok = Element(['ControlType', 'Name'], ["Button", "OK"])
    shared = Button('AutomationId', "Shared", validate=False)


class Main(Base):
    save = Button('AutomationId', "Save", validate=False)
    duplicate = Element('Name', "Dup")
    missing = Element('Name', "Nope")
    pattern = Element('Name', re.compile("^Pat"))
    where = Element('HelpText', "tip")


class Other(Base):
    pass
"""


class PropertyElement(RpcElement):
    """An element whose extra properties (``where=``) are readable, unlike ``RpcElement``'s."""

    def get_property(self, name: str) -> Any:
        return FakeElement.get_property(self, name)


def _project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any, dict[str, Any]]:
    server, output, _button = make_server(tmp_path, monkeypatch)
    (tmp_path / "page.py").write_text(PAGES, encoding="utf-8")
    request(server, output, "initialize", {"root": str(tmp_path)})
    assert isinstance(server.app, FakeApp)
    window = server.app.windows[0]
    window.children_list.clear()
    nodes: dict[str, FakeElement] = {
        "ok": RpcElement("Button", "OK"),
        "save": RpcElement("Button", "Other label", automation_id="Save"),
        "dup1": RpcElement("Text", "Dup"),
        "dup2": RpcElement("Text", "Dup"),
        "pattern": RpcElement("Text", "Pattern here"),
        "shared": RpcElement("Button", "Shared one", automation_id="Shared"),
        "tip": PropertyElement("Text", "Tip", properties={"HelpText": "tip"}),
        "unrelated": RpcElement("Text", "Nothing points here"),
    }
    for node in nodes.values():
        window.add(node)
    registered: dict[str, Any] = {"window": server._register(window)}
    for name, node in nodes.items():
        registered[name] = server._register(node)
    return server, output, registered


VSCODE_PAGE = """from wintestkit import Element, Page, Window


class MainPage(Page):
    window = Window(process="Code.exe", index=0)
    content = Element(depth=1, index=1)
"""


@pytest.mark.parametrize(
    "title",
    ["test - Visual Studio Code", "Different workspace - Visual Studio Code", "Visual Studio Code"],
)
def test_second_direct_child_definition_matches_for_any_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, title: str
) -> None:
    server, output, _ = make_server(tmp_path, monkeypatch)
    (tmp_path / "page.py").write_text(VSCODE_PAGE, encoding="utf-8")
    first = RpcElement("Pane")
    second = RpcElement("Pane", title, children=[RpcElement("Pane", "nested")])
    window = RpcElement("Window", title, children=[first, second])
    other = RpcElement(
        "Window",
        "Other workspace - Visual Studio Code",
        children=[RpcElement("Pane"), RpcElement("Pane", "other")],
    )
    server.app = FakeApp([window, other], process_name="Code.exe")
    request(server, output, "initialize", {"root": str(tmp_path)})
    selected = server._register(second)
    definitions = _definitions(server, output, selected)
    assert [definition["qualname"] for definition in definitions] == ["MainPage.content"]
    assert _definitions(server, output, server._register(first)) == []
    assert _definitions(server, output, server._register(second.children_list[0])) == []
    assert _definitions(server, output, server._register(other.children_list[1])) == []


def _definitions(server: Any, output: Any, node: dict[str, Any]) -> list[dict[str, Any]]:
    response = request(server, output, "inspect.definitions", {"nodeId": node["nodeId"]})
    return response["result"]["definitions"]  # type: ignore[no-any-return]


def test_coverage_epoch_ignores_process_enumeration_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coverage_module.win32, "top_level_windows", lambda pids: [])

    class App:
        def __init__(self) -> None:
            self.pids = [3, 1]

    app = App()
    original = coverage_module.Coverage._ui_epoch(app)
    app.pids = [1, 3]
    assert coverage_module.Coverage._ui_epoch(app) == original


def test_a_definition_is_listed_only_for_the_node_it_resolves_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    ok = _definitions(server, output, nodes["ok"])
    assert [d["qualname"] for d in ok] == ["Base.ok"]
    assert ok[0]["file"].endswith("page.py")
    assert ok[0]["line"] == 8
    assert ok[0]["kind"] == "element"
    assert ok[0]["range"]["start"]["line"] == 7
    assert [d["qualname"] for d in _definitions(server, output, nodes["save"])] == ["Main.save"]
    assert [d["qualname"] for d in _definitions(server, output, nodes["pattern"])] == [
        "Main.pattern"
    ]
    assert [d["qualname"] for d in _definitions(server, output, nodes["tip"])] == ["Main.where"]
    # Ambiguous (two matches) and missing definitions are not exact matches of anything.
    assert _definitions(server, output, nodes["dup1"]) == []
    assert _definitions(server, output, nodes["dup2"]) == []
    assert _definitions(server, output, nodes["unrelated"]) == []


def test_a_window_definition_matches_its_window_and_inherited_ones_group_their_pages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    (window_match,) = _definitions(server, output, nodes["window"])
    assert window_match["qualname"] == "Base.window"
    assert window_match["kind"] == "window"
    (shared,) = _definitions(server, output, nodes["shared"])
    assert shared["qualname"] == "Base.shared"
    assert sorted(shared["pages"]) == ["Base.shared", "Main.shared", "Other.shared"]
    assert shared["pageCount"] == 3


def test_coverage_equals_resolving_every_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    ids = [node["nodeId"] for node in nodes.values()]
    result = request(server, output, "inspect.coverage", {"nodeIds": ids})["result"]
    assert result["pending"] == []
    engine = server._coverage()
    truth: dict[str, set[str]] = {}
    snapshot = coverage_module._SnapshotApp(server.app)
    assert engine.catalogue is not None
    for entry in engine.catalogue.bindings:
        for node_id in engine._resolve(snapshot, entry):
            truth.setdefault(node_id, set()).add(entry.definition_id)
    expected = {node_id: len(defined) for node_id, defined in truth.items()}
    assert {n: c["count"] for n, c in result["covered"].items()} == expected
    assert nodes["unrelated"]["nodeId"] not in result["covered"]
    assert nodes["dup1"]["nodeId"] not in result["covered"]


def test_each_distinct_locator_is_resolved_once_and_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    engine = server._coverage()
    calls: list[str] = []
    original = engine._resolve

    def counting(app: Any, entry: Any) -> Any:
        calls.append(entry.page_path)
        return original(app, entry)

    monkeypatch.setattr(engine, "_resolve", counting)
    ids = [node["nodeId"] for node in nodes.values()]
    request(server, output, "inspect.coverage", {"nodeIds": ids})
    first = len(calls)
    assert engine.catalogue is not None
    distinct = {entry.resolution_key for entry in engine.catalogue.bindings}
    assert 0 < first < len(engine.catalogue.bindings)  # inherited elements share one resolution
    assert first <= len(distinct)
    request(server, output, "inspect.coverage", {"nodeIds": ids})
    assert len(calls) == first  # warm: nothing is resolved again
    request(server, output, "inspect.roots")  # a refresh forgets the resolutions
    request(server, output, "inspect.coverage", {"nodeIds": ids})
    assert len(calls) == 2 * first


@pytest.mark.parametrize("partial", [False, True])
def test_children_preserve_cached_resolutions_until_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, partial: bool
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    original_id = nodes["ok"]["nodeId"]
    initial = request(server, output, "inspect.coverage", {"nodeIds": [original_id]})["result"]
    assert original_id in initial["covered"]
    engine = server._coverage()
    catalogue = engine.catalogue
    epoch = engine._ui_epoch(server.app)
    window = server.app.windows[0]
    replacement = RpcElement("Button", "OK")
    window.children_list.clear()
    window.add(replacement)
    if partial:
        stale = window.add(RpcElement("Button", "stale"))

        def unavailable(*args: Any) -> Any:
            raise RuntimeError("stale child")

        monkeypatch.setattr(stale, "info", unavailable)
    assert engine._ui_epoch(server.app) == epoch
    response = request(server, output, "inspect.children", {"nodeId": nodes["window"]["nodeId"]})
    if partial:
        assert response["error"]["code"] == -32005
        children = response["error"]["data"]["nodes"]
    else:
        children = response["result"]
    assert [node["nodeId"] for node in children] == [replacement.runtime_id]
    assert engine._resolved
    assert engine.catalogue is catalogue
    request(server, output, "inspect.roots")
    assert engine._resolved == {}
    infos = {replacement.runtime_id: server.node_infos[replacement.runtime_id]}
    pending = engine.covered_nodes(server.app, infos, budget=0)
    assert pending == {"covered": {}, "pending": [replacement.runtime_id]}
    calls: list[str] = []
    original_resolve = engine._resolve

    def counting(app: Any, entry: Any) -> Any:
        calls.append(entry.page_path)
        return original_resolve(app, entry)

    monkeypatch.setattr(engine, "_resolve", counting)
    params = {"nodeIds": [original_id, replacement.runtime_id]}
    updated = request(server, output, "inspect.coverage", params)["result"]
    assert updated["pending"] == []
    assert replacement.runtime_id in updated["covered"]
    assert original_id not in updated["covered"]
    assert engine.catalogue is catalogue
    first = len(calls)
    assert first > 0
    assert request(server, output, "inspect.coverage", params)["result"] == updated
    assert len(calls) == first


def test_only_candidates_that_can_match_are_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    engine = server._coverage()
    resolved: list[str] = []
    original = engine._resolve

    def counting(app: Any, entry: Any) -> Any:
        resolved.append(entry.page_path)
        return original(app, entry)

    monkeypatch.setattr(engine, "_resolve", counting)
    request(server, output, "inspect.coverage", {"nodeIds": [nodes["unrelated"]["nodeId"]]})
    # Only the definition made of a ``where=`` alone cannot be ruled out from the node's cheap
    # properties; every other definition names a different name, id, class or type.
    assert resolved == ["Main.where"]


def test_misses_do_not_scan_for_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)

    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("a miss must not scan the window for the closest candidates")

    monkeypatch.setattr(query, "relaxed_descendants", forbidden)
    monkeypatch.setattr("wintestkit.engine.diagnose.relaxed_descendants", forbidden)
    ids = [node["nodeId"] for node in nodes.values()]
    request(server, output, "inspect.coverage", {"nodeIds": ids})
    request(server, output, "inspect.definitions", {"nodeId": nodes["ok"]["nodeId"]})


def test_an_exhausted_budget_reports_the_unfinished_nodes_as_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, _output, nodes = _project(tmp_path, monkeypatch)
    engine = server._coverage()
    app = server._app()
    infos = {node["nodeId"]: server.node_infos[node["nodeId"]] for node in nodes.values()}
    result = engine.covered_nodes(app, infos, budget=0)
    assert result["covered"] == {}
    assert nodes["ok"]["nodeId"] in result["pending"]
    done = engine.covered_nodes(app, infos, budget=60)
    assert done["pending"] == []
    assert nodes["ok"]["nodeId"] in done["covered"]


def test_a_long_definitions_lookup_stops_in_time_and_goes_on_when_asked_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    whole = _definitions(server, output, nodes["ok"])
    assert whole
    engine = server._coverage()
    engine.invalidate()
    now = [100.0]
    looked_up: list[Any] = []
    ids = engine._ids

    def slow(app: Any, binding: Any, **options: Any) -> Any:
        looked_up.append(binding.resolution_key)
        now[0] += 1.0  # each lookup takes a second
        return ids(app, binding, **options)

    monkeypatch.setattr(engine, "_ids", slow)
    clock = SimpleNamespace(monotonic=lambda: now[0], time=lambda: now[0])
    monkeypatch.setattr(coverage_module, "time", clock)
    node_id = nodes["ok"]["nodeId"]
    pending: list[int] = []
    while not pending or pending[-1]:
        assert len(pending) < 20
        result = engine.definitions_of(
            server._app(), node_id, server.node_infos[node_id], max_seconds=1.0
        )
        pending.append(result["pending"])
    assert pending == list(range(len(looked_up) - 1, -1, -1))
    assert len(set(looked_up)) == len(looked_up) > 1
    assert result["definitions"] == whole


def test_editing_a_page_file_rebuilds_the_catalogue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    assert _definitions(server, output, nodes["unrelated"]) == []
    source = PAGES.replace(
        "missing = Element('Name', \"Nope\")", "extra = Element('Name', \"Nothing points here\")"
    )
    (tmp_path / "page.py").write_text(source, encoding="utf-8")
    assert server.loader is not None
    server.loader._last_scan = 0.0  # let the next scan see the edit now
    found = _definitions(server, output, nodes["unrelated"])
    assert [d["qualname"] for d in found] == ["Main.extra"]


def test_an_unimportable_page_is_reported_and_the_rest_still_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    (tmp_path / "broken.py").write_text(
        "from wintestkit import Page\nraise RuntimeError('boom')\nclass Broken(Page): pass\n",
        encoding="utf-8",
    )
    response = request(server, output, "inspect.definitions", {"nodeId": nodes["ok"]["nodeId"]})
    assert [d["qualname"] for d in response["result"]["definitions"]] == ["Base.ok"]


def test_stopped_app_preserves_catalogue_without_resolving(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    running = request(server, output, "inspect.definitions", {"nodeId": nodes["ok"]["nodeId"]})[
        "result"
    ]
    assert running["appRunning"] is True
    app = server.app
    monkeypatch.setattr(server, "_app", lambda required=True: None)
    resolve = server._coverage()._resolve

    def unexpected_resolution(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Stopped-app inspection must not resolve locators")

    monkeypatch.setattr(server._coverage(), "_resolve", unexpected_resolution)
    stopped = request(server, output, "inspect.definitions", {"nodeId": nodes["ok"]["nodeId"]})[
        "result"
    ]
    assert stopped == {
        "definitions": [],
        "errors": [],
        "pageCount": running["pageCount"],
        "appRunning": False,
        "pending": 0,
    }
    assert stopped["pageCount"] > 0
    monkeypatch.setattr(server._coverage(), "_resolve", resolve)
    monkeypatch.setattr(server, "_app", lambda required=True: app)
    assert _definitions(server, output, nodes["ok"])


def test_stopped_app_loads_catalogue_before_any_live_inspection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    monkeypatch.setattr(server, "_app", lambda required=True: None)
    result = request(server, output, "inspect.definitions", {"nodeId": nodes["ok"]["nodeId"]})[
        "result"
    ]
    assert result["pageCount"] > 0
    assert result["appRunning"] is False
    assert result["definitions"] == []


def test_coverage_params_are_validated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, output, _nodes = _project(tmp_path, monkeypatch)
    for bad in ("x", [""], [1], ["a"] * 501):
        error = request(server, output, "inspect.coverage", {"nodeIds": bad})["error"]
        assert error["code"] == -32602
    assert request(server, output, "inspect.coverage", {"nodeIds": []})["result"] == {
        "covered": {},
        "pending": [],
    }


def test_definitions_reuse_resolutions_until_epoch_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, output, nodes = _project(tmp_path, monkeypatch)
    engine = server._coverage()
    calls: list[str] = []
    original = engine._resolve

    def counting(app: Any, entry: Any) -> Any:
        calls.append(entry.page_path)
        return original(app, entry)

    monkeypatch.setattr(engine, "_resolve", counting)
    params = {"nodeId": nodes["ok"]["nodeId"]}
    first = request(server, output, "inspect.definitions", params)["result"]
    count = len(calls)
    assert count > 0
    assert request(server, output, "inspect.definitions", params)["result"] == first
    assert len(calls) == count
    monkeypatch.setattr(engine, "_ui_epoch", lambda app: ("changed",))
    request(server, output, "inspect.definitions", params)
    assert len(calls) > count


# -- mounted components: identity of each binding ---------------------------------------------------

# Mirrors ``examples/wpf-fixture-tests/pages.py``: one component mounted twice, the right mount
# replacing the component's root. The line numbers below are asserted, so keep the layout.
FIXTURE_MOUNTS = """from wintestkit import Button, Element, Page, Window


class SuggestionBox(Page):
    root = Element("AutomationId", "SuggestionLeft")
    suggestion = Button("Name", "Scoped suggestion", validate=False)


class FixturePage(Page):
    window = Window("Name", "Demo")
    left = SuggestionBox()
    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))
    fixture_control = Button("AutomationId", "FixtureControl", validate=False)
"""


def _group(automation_id: str, label: str = "Scoped suggestion") -> RpcElement:
    return RpcElement("Group", automation_id=automation_id, children=[RpcElement("Button", label)])


def _mounted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    windows: list[RpcElement],
) -> tuple[Any, Any]:
    server, output, _button = make_server(tmp_path, monkeypatch)
    (tmp_path / "page.py").write_text(source, encoding="utf-8")
    server.app = FakeApp(windows)
    request(server, output, "initialize", {"root": str(tmp_path)})
    return server, output


def _register(server: Any, node: RpcElement) -> dict[str, Any]:
    return server._register(node)  # type: ignore[no-any-return]


def _line_of(source: str, text: str) -> int:
    """The 1-based line of the one line of ``source`` that contains ``text``."""
    lines = [number for number, line in enumerate(source.splitlines(), 1) if text in line]
    assert len(lines) == 1, (text, lines)
    return lines[0]


def _span(source: str, text: str) -> dict[str, Any]:
    """The 0-based protocol range of ``text``, which must occur once in ``source``."""
    assert source.count(text) == 1, text
    start = source.index(text)
    before = source[:start]
    line = before.count("\n")
    column = start - (before.rfind("\n") + 1)
    end = column + len(text)
    return {
        "start": {"line": line, "character": column},
        "end": {"line": line, "character": end},
    }


def test_each_mount_of_a_shared_component_reports_its_own_locator_and_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = _group("SuggestionLeft")
    right = _group("SuggestionRight")
    window = RpcElement("Window", "Demo", children=[left, right])
    server, output = _mounted(tmp_path, monkeypatch, FIXTURE_MOUNTS, [window])
    root_line = _line_of(FIXTURE_MOUNTS, 'root = Element("AutomationId", "SuggestionLeft")')
    suggestion_line = _line_of(FIXTURE_MOUNTS, "suggestion = Button")
    mount_line = _line_of(FIXTURE_MOUNTS, "right = SuggestionBox")
    keyword = 'root=Element("AutomationId", "SuggestionRight")'

    (left_root,) = _definitions(server, output, _register(server, left))
    assert left_root["qualname"] == "SuggestionBox.root"
    assert left_root["id"].endswith("page.py::SuggestionBox.root")
    assert left_root["locator"] == 'Element[AutomationId="SuggestionLeft"]'
    assert left_root["window"] == 'Window[Name="Demo"]'
    assert left_root["pages"] == ["FixturePage.left.root"]
    assert left_root["pageCount"] == 1
    assert left_root["line"] == root_line
    assert "override" not in left_root
    assert [b["path"] for b in left_root["bindings"]] == ["FixturePage.left.root"]
    assert left_root["bindingsTruncated"] is False

    (right_root,) = _definitions(server, output, _register(server, right))
    assert right_root["id"] == left_root["id"]  # one shared declaration ...
    assert right_root["file"] == left_root["file"]
    assert right_root["line"] == root_line  # ... edited at the component
    assert right_root["locator"] == 'Element[AutomationId="SuggestionRight"]'  # ... bound here
    assert right_root["window"] == 'Window[Name="Demo"]'
    assert right_root["pages"] == ["FixturePage.right.root"]
    assert right_root["override"] == {
        "keyword": "root",
        "file": right_root["file"],
        "line": mount_line,
        "range": _span(FIXTURE_MOUNTS, keyword),
    }
    assert right_root["bindings"] == [
        {
            "path": "FixturePage.right.root",
            "pageId": "page.py::FixturePage",
            "locator": 'Element[AutomationId="SuggestionRight"]',
            "window": 'Window[Name="Demo"]',
            "override": right_root["override"],
        }
    ]

    right_button = right.children_list[0]
    (suggestion,) = _definitions(server, output, _register(server, right_button))
    assert suggestion["qualname"] == "SuggestionBox.suggestion"
    assert suggestion["line"] == suggestion_line
    assert suggestion["pages"] == ["FixturePage.right.suggestion"]
    assert suggestion["locator"] == (
        'Button[Name="Scoped suggestion", within=Element[AutomationId="SuggestionRight"]]'
    )
    assert suggestion["override"] == right_root["override"]
    (left_suggestion,) = _definitions(server, output, _register(server, left.children_list[0]))
    assert left_suggestion["pages"] == ["FixturePage.left.suggestion"]
    assert left_suggestion["locator"] == (
        'Button[Name="Scoped suggestion", within=Element[AutomationId="SuggestionLeft"]]'
    )
    assert "override" not in left_suggestion


def test_declaration_order_does_not_decide_which_mount_describes_the_declaration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = FIXTURE_MOUNTS.replace(
        "    left = SuggestionBox()\n"
        '    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))\n',
        '    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))\n'
        "    left = SuggestionBox()\n",
    )
    assert source.index("right =") < source.index("left =")
    left = _group("SuggestionLeft")
    right = _group("SuggestionRight")
    window = RpcElement("Window", "Demo", children=[left, right])
    server, output = _mounted(tmp_path, monkeypatch, source, [window])
    (left_root,) = _definitions(server, output, _register(server, left))
    assert left_root["locator"] == 'Element[AutomationId="SuggestionLeft"]'
    assert left_root["pages"] == ["FixturePage.left.root"]
    assert "override" not in left_root
    (right_root,) = _definitions(server, output, _register(server, right))
    assert right_root["locator"] == 'Element[AutomationId="SuggestionRight"]'
    assert right_root["pages"] == ["FixturePage.right.root"]
    assert right_root["override"]["line"] == _line_of(source, "right = SuggestionBox")
    (right_suggestion,) = _definitions(server, output, _register(server, right.children_list[0]))
    assert right_suggestion["locator"].endswith('within=Element[AutomationId="SuggestionRight"]]')
    assert right_suggestion["pages"] == ["FixturePage.right.suggestion"]


def test_coverage_credits_a_node_only_for_the_bindings_that_resolve_to_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = _group("SuggestionLeft")
    right = _group("SuggestionRight")
    unrelated = RpcElement("Text", "Nothing points here")
    window = RpcElement("Window", "Demo", children=[left, right, unrelated])
    server, output = _mounted(tmp_path, monkeypatch, FIXTURE_MOUNTS, [window])
    nodes = {
        "left": left,
        "right": right,
        "left_button": left.children_list[0],
        "right_button": right.children_list[0],
        "unrelated": unrelated,
    }
    ids = {name: _register(server, node)["nodeId"] for name, node in nodes.items()}
    result = request(server, output, "inspect.coverage", {"nodeIds": list(ids.values())})["result"]
    assert result["pending"] == []
    covered = result["covered"]
    for name in ("left", "right"):
        assert covered[ids[name]] == {
            "count": 1,
            "bindingCount": 1,
            "first": "SuggestionBox.root",
        }
    for name in ("left_button", "right_button"):
        assert covered[ids[name]] == {
            "count": 1,
            "bindingCount": 1,
            "first": "SuggestionBox.suggestion",
        }
    assert ids["unrelated"] not in covered

    # With the right-hand box gone from the screen, its bindings resolve to nothing: the left
    # button is credited once, for the left path alone.
    window.children_list.remove(right)
    server.coverage.invalidate()  # the UI changed
    result = request(server, output, "inspect.coverage", {"nodeIds": [ids["left_button"]]})[
        "result"
    ]
    assert result["covered"] == {
        ids["left_button"]: {"count": 1, "bindingCount": 1, "first": "SuggestionBox.suggestion"}
    }
    (match,) = _definitions(server, output, {"nodeId": ids["left_button"]})
    assert match["pages"] == ["FixturePage.left.suggestion"]


NESTED = """from wintestkit import Button, Element, Page, Window


class Leaf(Page):
    root = Element("AutomationId", "LeafRoot")
    field = Button("Name", "Field", validate=False)


class Mid(Page):
    root = Element("AutomationId", "MidRoot")
    own = Button("Name", "Own", validate=False)
    first = Leaf()
    second = Leaf(root=Element("AutomationId", "LeafTwo"))


class Outer(Page):
    window = Window("Name", "Demo")
    one = Mid()
    two = Mid(root=Element("AutomationId", "MidTwo"))
"""


def _nested_tree() -> dict[str, RpcElement]:
    nodes = {
        "mid_one": _group("MidRoot", "Own"),
        "mid_two": _group("MidTwo", "Own"),
        "leaf_one": _group("LeafRoot", "Field"),
        "leaf_two": _group("LeafTwo", "Field"),
    }
    return nodes


def test_repeated_nested_components_keep_one_binding_per_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nodes = _nested_tree()
    window = RpcElement("Window", "Demo", children=list(nodes.values()))
    server, output = _mounted(tmp_path, monkeypatch, NESTED, [window])

    (mid_root,) = _definitions(server, output, _register(server, nodes["mid_two"]))
    assert mid_root["qualname"] == "Mid.root"
    assert mid_root["pages"] == ["Outer.two.root"]
    assert mid_root["locator"] == 'Element[AutomationId="MidTwo"]'
    assert mid_root["override"]["line"] == _line_of(NESTED, "two = Mid(")
    (own,) = _definitions(server, output, _register(server, nodes["mid_two"].children_list[0]))
    assert own["pages"] == ["Outer.two.own"]
    assert own["locator"] == 'Button[Name="Own", within=Element[AutomationId="MidTwo"]]'
    (first_own,) = _definitions(
        server, output, _register(server, nodes["mid_one"].children_list[0])
    )
    assert first_own["pages"] == ["Outer.one.own"]
    assert "override" not in first_own

    # Both Mid mounts reach the same Leaf root, whatever their own root: two paths, one group.
    (leaf_first,) = _definitions(server, output, _register(server, nodes["leaf_one"]))
    assert leaf_first["qualname"] == "Leaf.root"
    assert leaf_first["pages"] == ["Outer.one.first.root", "Outer.two.first.root"]
    assert leaf_first["pageCount"] == 2
    assert "override" not in leaf_first
    # The leaf mount that replaces the root is written once, in Mid, and shared by both paths.
    (leaf_second,) = _definitions(server, output, _register(server, nodes["leaf_two"]))
    assert leaf_second["locator"] == 'Element[AutomationId="LeafTwo"]'
    assert leaf_second["pages"] == ["Outer.one.second.root", "Outer.two.second.root"]
    assert leaf_second["override"]["line"] == _line_of(NESTED, "second = Leaf(")
    assert [b["path"] for b in leaf_second["bindings"]] == leaf_second["pages"]
    (field,) = _definitions(server, output, _register(server, nodes["leaf_two"].children_list[0]))
    assert field["pages"] == ["Outer.one.second.field", "Outer.two.second.field"]
    assert field["locator"] == 'Button[Name="Field", within=Element[AutomationId="LeafTwo"]]'


TWO_WINDOWS = """from wintestkit import Button, Page, Window


class Box(Page):
    window = Window("Name", "First")
    ok = Button("Name", "OK", validate=False)


class Shell(Page):
    first = Box()
    second = Box(window=Window("Name", "Second"))
"""


def test_identical_child_locators_in_two_windows_are_not_mixed_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_ok = RpcElement("Button", "OK")
    second_ok = RpcElement("Button", "OK")
    first = RpcElement("Window", "First", children=[first_ok])
    second = RpcElement("Window", "Second", children=[second_ok])
    server, output = _mounted(tmp_path, monkeypatch, TWO_WINDOWS, [first, second])

    (in_first,) = _definitions(server, output, _register(server, first_ok))
    assert in_first["qualname"] == "Box.ok"
    assert in_first["pages"] == ["Shell.first.ok"]
    assert in_first["window"] == 'Window[Name="First"]'
    assert "override" not in in_first
    (in_second,) = _definitions(server, output, _register(server, second_ok))
    assert in_second["qualname"] == "Box.ok"
    assert in_second["pages"] == ["Shell.second.ok"]
    assert in_second["window"] == 'Window[Name="Second"]'
    assert in_second["locator"] == in_first["locator"]  # same text, other window
    assert in_second["override"] == {
        "keyword": "window",
        "file": in_second["file"],
        "line": _line_of(TWO_WINDOWS, "second = Box"),
        "range": _span(TWO_WINDOWS, 'window=Window("Name", "Second")'),
    }
    # The window definition itself: shared declaration, the mount's window as the bound locator.
    (first_window,) = _definitions(server, output, _register(server, first))
    assert first_window["qualname"] == "Box.window"
    assert first_window["locator"] == 'Window[Name="First"]'
    assert first_window["pages"] == ["Shell.first.window"]
    (second_window,) = _definitions(server, output, _register(server, second))
    assert second_window["qualname"] == "Box.window"
    assert second_window["locator"] == 'Window[Name="Second"]'
    assert second_window["pages"] == ["Shell.second.window"]
    assert second_window["override"]["keyword"] == "window"
    assert second_window["line"] == _line_of(TWO_WINDOWS, 'window = Window("Name", "First")')


def test_two_pages_in_two_windows_share_a_component_without_sharing_a_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = """from wintestkit import Button, Page, Window


class Box(Page):
    ok = Button("Name", "OK", validate=False)


class FirstPage(Page):
    window = Window("Name", "First")
    box = Box()


class SecondPage(Page):
    window = Window("Name", "Second")
    box = Box()
"""
    first_ok = RpcElement("Button", "OK")
    second_ok = RpcElement("Button", "OK")
    first = RpcElement("Window", "First", children=[first_ok])
    second = RpcElement("Window", "Second", children=[second_ok])
    server, output = _mounted(tmp_path, monkeypatch, source, [first, second])
    (in_first,) = _definitions(server, output, _register(server, first_ok))
    (in_second,) = _definitions(server, output, _register(server, second_ok))
    assert (in_first["pages"], in_first["window"]) == (["FirstPage.box.ok"], 'Window[Name="First"]')
    assert (in_second["pages"], in_second["window"]) == (
        ["SecondPage.box.ok"],
        'Window[Name="Second"]',
    )
    ids = [_register(server, first_ok)["nodeId"], _register(server, second_ok)["nodeId"]]
    covered = request(server, output, "inspect.coverage", {"nodeIds": ids})["result"]["covered"]
    assert {key: value["bindingCount"] for key, value in covered.items()} == {
        ids[0]: 1,
        ids[1]: 1,
    }


INHERITED = """from wintestkit import Button, Element, Page, Window


class SuggestionBox(Page):
    root = Element("AutomationId", "SuggestionLeft")
    suggestion = Button("Name", "Scoped suggestion", validate=False)


class Base(Page):
    window = Window("Name", "Demo")
    left = SuggestionBox()


class Plain(Base):
    pass


class Moved(Base):
    left = SuggestionBox(root=Element("AutomationId", "SuggestionMoved"))
"""


def test_a_subclass_inherits_mounts_and_may_replace_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = _group("SuggestionLeft")
    moved = _group("SuggestionMoved")
    window = RpcElement("Window", "Demo", children=[shared, moved])
    server, output = _mounted(tmp_path, monkeypatch, INHERITED, [window])
    (inherited,) = _definitions(server, output, _register(server, shared))
    assert inherited["pages"] == ["Base.left.root", "Plain.left.root"]
    assert [b["pageId"] for b in inherited["bindings"]] == ["page.py::Base", "page.py::Plain"]
    assert "override" not in inherited
    (replaced,) = _definitions(server, output, _register(server, moved))
    assert replaced["pages"] == ["Moved.left.root"]
    assert replaced["locator"] == 'Element[AutomationId="SuggestionMoved"]'
    assert replaced["id"] == inherited["id"]
    assert replaced["override"]["line"] == _line_of(INHERITED, "left = SuggestionBox(root=")
    (replaced_button,) = _definitions(server, output, _register(server, moved.children_list[0]))
    assert replaced_button["pages"] == ["Moved.left.suggestion"]


COLLECTIONS = """from wintestkit import Element, Elements, Page, Window


class RowList(Page):
    root = Element("AutomationId", "RowsLeft")
    rows = Elements("ControlType", "ListItem")


class Orders(Page):
    window = Window("Name", "Demo")
    pending = RowList()
    archived = RowList(root=Element("AutomationId", "RowsArchive"))
"""


def test_elements_collections_are_bound_per_mount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pending_rows = [RpcElement("ListItem", "A"), RpcElement("ListItem", "B")]
    archived_rows = [RpcElement("ListItem", "C")]
    pending = RpcElement("List", automation_id="RowsLeft", children=pending_rows)
    archived = RpcElement("List", automation_id="RowsArchive", children=archived_rows)
    window = RpcElement("Window", "Demo", children=[pending, archived])
    server, output = _mounted(tmp_path, monkeypatch, COLLECTIONS, [window])
    (first,) = _definitions(server, output, _register(server, pending_rows[1]))
    assert first["kind"] == "elements"
    assert first["qualname"] == "RowList.rows"
    assert first["pages"] == ["Orders.pending.rows"]
    assert first["locator"].endswith('within=Element[AutomationId="RowsLeft"]]')
    assert "override" not in first
    (second,) = _definitions(server, output, _register(server, archived_rows[0]))
    assert second["pages"] == ["Orders.archived.rows"]
    assert second["locator"].endswith('within=Element[AutomationId="RowsArchive"]]')
    assert second["override"]["line"] == _line_of(COLLECTIONS, "archived = RowList")


MANY = """from wintestkit import Button, Element, Page, Window


class Cell(Page):
    root = Element("AutomationId", "Cell")
    ok = Button("Name", "OK", validate=False)


class Grid(Page):
    window = Window("Name", "Demo")
    c1 = Cell()
    c2 = Cell()
    c3 = Cell()
    c4 = Cell()
    c5 = Cell()
    c6 = Cell()
    c7 = Cell()
"""


def test_more_than_five_matching_paths_stay_retrievable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cell = _group("Cell", "OK")
    window = RpcElement("Window", "Demo", children=[cell])
    server, output = _mounted(tmp_path, monkeypatch, MANY, [window])
    (match,) = _definitions(server, output, _register(server, cell))
    expected = [f"Grid.c{n}.root" for n in range(1, 8)]
    assert match["pages"] == expected[:5]  # the preview
    assert match["pageCount"] == 7
    assert [b["path"] for b in match["bindings"]] == expected  # the full list
    assert match["bindingsTruncated"] is False
    # A listing past the bound is cut and says so; the count stays exact.
    monkeypatch.setattr(coverage_module, "MAX_BINDINGS_LISTED", 3)
    (cut,) = _definitions(server, output, _register(server, cell))
    assert [b["path"] for b in cut["bindings"]] == expected[:3]
    assert cut["bindingsTruncated"] is True
    assert cut["pageCount"] == 7
    ids = [_register(server, cell)["nodeId"]]
    covered = request(server, output, "inspect.coverage", {"nodeIds": ids})["result"]["covered"]
    assert covered[ids[0]] == {"count": 1, "bindingCount": 7, "first": "Cell.root"}


MOUNT_ONLY = """from wintestkit import Button, Element, Page, Window


class Box(Page):
    suggestion = Button("Name", "Scoped suggestion", validate=False)


class Plain(Page):
    window = Window("Name", "Demo")
    box = Box(root=Element("AutomationId", "PlainRoot"))
"""


def test_a_root_written_only_by_the_mount_has_its_keyword_as_declaration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = _group("PlainRoot")
    window = RpcElement("Window", "Demo", children=[box])
    server, output = _mounted(tmp_path, monkeypatch, MOUNT_ONLY, [window])
    (root,) = _definitions(server, output, _register(server, box))
    keyword = 'root=Element("AutomationId", "PlainRoot")'
    assert root["id"].endswith("page.py::Plain.box.root")
    assert root["qualname"] == "Plain.box.root"
    assert root["kind"] == "element"
    assert root["locator"] == 'Element[AutomationId="PlainRoot"]'
    assert root["pages"] == ["Plain.box.root"]
    assert root["line"] == _line_of(MOUNT_ONLY, "box = Box(")
    assert root["range"] == _span(MOUNT_ONLY, keyword)
    assert root["override"] == {
        "keyword": "root",
        "file": root["file"],
        "line": root["line"],
        "range": root["range"],
    }
    (suggestion,) = _definitions(server, output, _register(server, box.children_list[0]))
    assert suggestion["qualname"] == "Box.suggestion"
    assert suggestion["locator"] == (
        'Button[Name="Scoped suggestion", within=Element[AutomationId="PlainRoot"]]'
    )
    assert suggestion["override"] == root["override"]


UNICODE_MOUNT = """from wintestkit import Button, Element, Page, Window

SHARED = Element("AutomationId", "Süd 😀 shared")


class Box(Page):
    root = Element("AutomationId", "Own")
    ok = Button("Name", "OK", validate=False)


class Page1(Page):
    window = Window("Name", "Demo")
    named = Box(root=Element("AutomationId", "Süd 😀 mount")); marker = 1
    shared = Box(root=SHARED)
"""


def test_an_override_range_is_measured_in_protocol_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    named = _group("Süd 😀 mount", "OK")
    shared = _group("Süd 😀 shared", "OK")
    window = RpcElement("Window", "Demo", children=[named, shared])
    server, output = _mounted(tmp_path, monkeypatch, UNICODE_MOUNT, [window])
    (on_named,) = _definitions(server, output, _register(server, named))
    line = _line_of(UNICODE_MOUNT, "named = Box")
    text = UNICODE_MOUNT.splitlines()[line - 1]
    keyword = 'root=Element("AutomationId", "Süd 😀 mount")'
    start = text.index(keyword)
    # The emoji is two UTF-16 code units, the umlaut one: columns count the way the editor does.
    units = len(keyword.encode("utf-16-le")) // 2
    assert units == len(keyword) + 1
    assert on_named["override"]["line"] == line
    assert on_named["override"]["range"] == {
        "start": {"line": line - 1, "character": start},
        "end": {"line": line - 1, "character": start + units},
    }
    # A root passed by name is still the mount's keyword: that is where it is replaced.
    (on_shared,) = _definitions(server, output, _register(server, shared))
    shared_line = _line_of(UNICODE_MOUNT, "shared = Box")
    assert on_shared["override"]["line"] == shared_line
    assert on_shared["override"]["range"] == _span(UNICODE_MOUNT, "root=SHARED")
    assert on_shared["locator"] == 'Element[AutomationId="Süd 😀 shared"]'
