"""Live overlap analysis against fake windows and trusted temporary pages."""

import json
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_lookup import build_project

from wintestkit import runtime
from wintestkit.commands import common
from wintestkit.inventory import build_inventory
from wintestkit.live.live_duplicates import find_live_duplicates

PAGES = """
from wintestkit import Page, Element, Elements, Window
class Box(Page):
    root = Element("AutomationId", "SuggestionLeft")
    item = Element("Name", "Scoped suggestion")
class Home(Page):
    window = Window("Name", "Orders")
    left = Box()
    right = Box(root=Element("AutomationId", "SuggestionRight"))
    first = Element("AutomationId", "saveButton")
    second = Element("Name", "Save")
    collection = Elements("AutomationId", "saveButton")
    missing = Element("AutomationId", "missing")
    ambiguous = Element("Name", "Twice")
"""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yield build_project(tmp_path, monkeypatch, PAGES)
    runtime.reset()


def test_distinct_locators_containment_and_exclusions(project):
    result = find_live_duplicates(
        project.app, project.coverage(), inventory=build_inventory(project.root)
    )
    data = result.to_document()
    assert {item["kind"] for item in data["results"]} == {"duplicate", "containment"}
    group = next(item for item in data["results"] if item["kind"] == "containment")
    assert group["evidence"] == "exact"
    assert {x["definition"]["id"].split(".")[-1] for x in group["declarations"]} == {
        "first",
        "second",
        "collection",
    }
    assert group["node"]["name"] == "Save"
    assert group["node"]["ref"].startswith("wtkref1.")
    assert any(e["reason"] == "ambiguous" for e in data["exclusions"])
    assert any(e["reason"] == "unresolved" for e in data["exclusions"])
    assert str(project.root) not in json.dumps(data)


def test_aliases_and_separate_mounts_are_not_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pages = """
from wintestkit import Page, Element, Window
class Box(Page):
    root = Element("AutomationId", "SuggestionLeft")
    item = Element("Name", "Scoped suggestion")
class Home(Page):
    window = Window("Name", "Orders")
    left = Box()
    right = Box(root=Element("AutomationId", "SuggestionRight"))
class Derived(Home):
    pass
"""
    project = build_project(tmp_path, monkeypatch, pages)
    result = find_live_duplicates(project.app, project.coverage())
    assert not result.results
    runtime.reset()


def test_two_single_definitions_are_duplicates(project):
    source = project.root / "page.py"
    source.write_text(
        PAGES.replace('    collection = Elements("AutomationId", "saveButton")\n', ""),
        encoding="utf-8",
    )
    result = find_live_duplicates(project.app, project.coverage())
    assert result.results[0]["kind"] == "duplicate"
    assert len(result.results[0]["declarations"]) == 2


def test_budget_and_node_limit_are_partial(project):
    result = find_live_duplicates(project.app, project.coverage(), max_seconds=0)
    assert not result.complete
    assert result.truncation and result.truncation.reason == "timeout"
    assert result.completeness["pendingBindings"] > 0
    result = find_live_duplicates(project.app, project.coverage(), max_nodes=1)
    assert not result.complete
    assert result.truncation is not None


def test_cli_app_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    from wintestkit.cli import main

    build_project(tmp_path, monkeypatch, PAGES)

    def fail(*args, **kwargs):
        raise common.CommandError("App is not running.", common.EXIT_ENVIRONMENT)

    monkeypatch.setattr(common, "attach_app", fail)
    assert main(["--root", str(tmp_path), "duplicates", "--live", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["status"] == "error"
    runtime.reset()


def test_fresh_resolution_after_node_changes(project):
    coverage = project.coverage()
    first = find_live_duplicates(project.app, coverage)
    assert first.results
    project.nodes["save"].name = "Changed"
    second = find_live_duplicates(project.app, coverage)
    assert not any(group["kind"] == "duplicate" for group in second.results)


def test_sensitive_node_name_and_locator_are_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pages = """
from wintestkit import Page, Element, Window
class Home(Page):
    window = Window("Name", "Orders")
    a = Element("AutomationId", "passwordBox")
    b = Element("Name", "hunter2")
"""
    project = build_project(tmp_path, monkeypatch, pages)
    result = find_live_duplicates(project.app, project.coverage())
    assert len(result.results) == 1
    assert result.results[0]["node"]["name"] is None
    assert "hunter2" not in json.dumps(result.to_document())
    runtime.reset()


def test_page_import_errors_are_excluded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    project = build_project(tmp_path, monkeypatch, PAGES + '\nraise RuntimeError("bad page")\n')
    result = find_live_duplicates(
        project.app, project.coverage(), inventory=build_inventory(project.root)
    )
    assert not result.complete
    assert any(entry["reason"] == "page-import-error" for entry in result.exclusions)
    runtime.reset()


def test_cli_live_json(project, capsys):
    from wintestkit.cli import main

    assert main(["--root", str(project.root), "duplicates", "--live", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["mode"] == "live"
    assert any(item["kind"] == "duplicate" for item in data["results"])


def _without_refs(monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    from wintestkit.live import generations, inspection

    if how == "process-start":
        monkeypatch.setattr(inspection, "process_start", lambda pid: None)
    else:

        def unreadable(pid: int, start: str) -> str:
            raise generations.NavigationStateError("cannot read the navigation state")

        monkeypatch.setattr(generations, "navigation_token", unreadable)


@pytest.mark.parametrize("how", ["process-start", "navigation-state"])
def test_controls_without_references_still_group(project, monkeypatch, how):
    _without_refs(monkeypatch, how)
    first = find_live_duplicates(project.app, project.coverage()).to_document()
    assert {item["kind"] for item in first["results"]} == {"duplicate", "containment"}
    assert all("ref" not in item["node"] for item in first["results"])
    assert any(d["code"] == "ref-unavailable" for d in first["diagnostics"])
    again = find_live_duplicates(project.app, project.coverage()).to_document()
    assert [g["kind"] for g in again["results"]] == [g["kind"] for g in first["results"]]


def test_cli_live_json_without_references(project, monkeypatch, capsys):
    from wintestkit.cli import main

    _without_refs(monkeypatch, "process-start")
    assert main(["--root", str(project.root), "duplicates", "--live", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert any(item["kind"] == "duplicate" for item in data["results"])


def test_unreadable_branch_makes_coverage_and_duplicates_partial(project, monkeypatch):
    from wintestkit.errors import UIAError
    from wintestkit.live.coverage_report import coverage_report

    def fail(*args, **kwargs):
        raise UIAError("unreadable")

    monkeypatch.setattr(project.nodes["refresh"], "info", fail)
    coverage = coverage_report(project.app, project.coverage())
    assert not coverage.complete
    assert coverage.to_document()["status"] == "partial"
    duplicates = find_live_duplicates(project.app, project.coverage())
    assert not duplicates.complete
    assert duplicates.to_document()["status"] == "partial"


# -- WPF objects reach the snapshot through their automation peer -------------------------------

MANAGED = """
class Managed(Page):
    window = Window("Name", "Orders")
    save_object = Element("WPFControlName", "saveObject")
    refresh_object = Element("WPFControlName", "refreshObject")
    refresh_again = Element("WPFControlName", "refreshAgain")
    peerless = Element("WPFControlName", "peerlessObject")
    gone = Element("WPFControlName", "goneObject")
    elsewhere = Element("WPFControlName", "elsewhereObject")
    rows = Elements("WPFControlName", "rowObject")
    rows_again = Elements("WPFControlName", "rowAgain")
    ninth = Element("WPFControlName", "ninthObject")
    secret = Element("WPFControlName", "secretObject")
"""


class _PeerClient:
    """A managed inspector whose objects map to automation peers (or to none)."""

    def __init__(self) -> None:
        self.peers: dict[str, tuple[int, ...]] = {}
        self.stale: set[str] = set()

    def state_get(self, ref: Any, *, timeout_ms: int, deadline: float) -> Any:
        from wintestkit.errors import InspectorError

        if ref.object_id in self.stale:
            raise InspectorError("The object is gone.", code="objectStale")
        return SimpleNamespace(
            bounds=None,
            visible_bounds=None,
            enabled=True,
            offscreen=False,
            focused=False,
            uia_runtime_id=self.peers.get(ref.object_id, ()),
            window_handle=0,
        )

    def read(self, object_id: str, generation: int, paths: Any, *, deadline: float) -> Any:
        value = SimpleNamespace(status="ok", scalar="")
        return tuple(SimpleNamespace(path=path, value=value) for path in paths), "read"

    def release(self, ids: Any, *, deadline: float) -> None:
        pass


def _wpf(
    client: _PeerClient,
    object_id: str,
    peer: Any = None,
    *,
    pid: int = 1,
    type_name: str = "Button",
    generation: int = 1,
) -> Any:
    from wintestkit.backends import WpfElement
    from wintestkit.inspector.models import ObjectRef, TypeInfo

    if peer is not None:
        client.peers[object_id] = tuple(int(part) for part in peer.runtime_id.split("."))
    info = TypeInfo(type_name, f"Fixture.{type_name}", "A", "A", ())
    return WpfElement(client, ObjectRef("session", object_id, generation, info, "dispatcher"), pid)  # type: ignore[arg-type]


def _route(monkeypatch: pytest.MonkeyPatch, routes: dict[str, Any]) -> None:
    """Resolve the named Managed definitions to the given controls (or raise the given error);
    a callable is called on every resolution."""
    from wintestkit.live import live_duplicates

    real = live_duplicates.resolve_binding

    def resolve(app: Any, binding: Any) -> tuple[Any, ...]:
        name = binding.page_path.rsplit(".", 1)[-1]
        if binding.page_path.startswith("Managed.") and name in routes:
            value = routes[name]
            if isinstance(value, BaseException):
                raise value
            return tuple(value() if callable(value) else value)
        if binding.page_path.startswith("Managed."):
            raise LookupError("not routed")
        return real(app, binding)

    monkeypatch.setattr(live_duplicates, "resolve_binding", resolve)


@pytest.fixture
def managed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    yield build_project(tmp_path, monkeypatch, PAGES + MANAGED)
    runtime.reset()


def _groups(result: Any, name: str) -> list[dict[str, Any]]:
    return [
        group
        for group in result.results
        if any(d["definition"]["id"].endswith(f".{name}") for d in group["declarations"])
    ]


def _reasons(result: Any) -> dict[str, str]:
    return {
        e["target"].rsplit(".", 1)[-1]: e["reason"]
        for e in result.exclusions
        if e.get("target", "").startswith("page.py::Managed.")
    }


def test_a_wpf_object_and_a_uia_definition_share_a_peer(managed, monkeypatch):
    client = _PeerClient()
    _route(monkeypatch, {"save_object": [_wpf(client, "o1", managed.nodes["save"])]})
    result = find_live_duplicates(managed.app, managed.coverage())
    (group,) = [g for g in _groups(result, "save_object") if g["kind"] == "duplicate"]
    names = {d["definition"]["id"].rsplit(".", 1)[-1] for d in group["declarations"]}
    assert names == {"first", "second", "save_object"}
    assert group["identityBasis"] == "uia-peer" and group["evidence"] == "exact"
    assert group["node"]["backend"] == "uia" and group["node"]["name"] == "Save"
    assert "peer" in group["explanation"]
    assert "o1" not in json.dumps(result.to_document())  # managed ids are never shown
    peered = _groups(result, "save_object")
    assert all("identityBasis" not in g for g in result.results if g not in peered)


def test_two_wpf_definitions_on_one_peer_are_duplicates(managed, monkeypatch):
    client = _PeerClient()
    target = managed.nodes["refresh"]
    _route(
        monkeypatch,
        {
            "refresh_object": [_wpf(client, "o2", target)],
            "refresh_again": [_wpf(client, "o2", target)],
        },
    )
    result = find_live_duplicates(managed.app, managed.coverage())
    (group,) = _groups(result, "refresh_again")
    names = {d["definition"]["id"].rsplit(".", 1)[-1] for d in group["declarations"]}
    assert names == {"refresh_object", "refresh_again"} and group["kind"] == "duplicate"


class _Leases:
    """Hands out an object under one handle while a wrapper for it lives, a new one after (as the
    agent does: a released object comes back with a new object ID and generation)."""

    def __init__(self, client: _PeerClient) -> None:
        self.client = client
        self.wrappers: dict[str, weakref.WeakSet[Any]] = {}
        self.issued = 0

    def hand_out(self, name: str, peer: Any) -> Any:
        alive = [w for w in self.wrappers.setdefault(name, weakref.WeakSet())]
        if alive:
            ref = alive[0].ref
            element = _wpf(self.client, ref.object_id, peer, generation=ref.generation)
        else:
            self.issued += 1
            element = _wpf(self.client, f"{name}:{self.issued}", peer, generation=self.issued)
        self.wrappers[name].add(element)
        return element


def test_one_object_resolved_twice_is_one_object(managed, monkeypatch):
    leases = _Leases(_PeerClient())
    target = managed.nodes["refresh"]
    _route(
        monkeypatch,
        {
            "refresh_object": lambda: [leases.hand_out("refresh", target)],
            "refresh_again": lambda: [leases.hand_out("refresh", target)],
        },
    )
    result = find_live_duplicates(managed.app, managed.coverage())
    (group,) = _groups(result, "refresh_again")
    names = {d["definition"]["id"].rsplit(".", 1)[-1] for d in group["declarations"]}
    assert names == {"refresh_object", "refresh_again"} and group["kind"] == "duplicate"
    assert "refresh_again" not in _reasons(result)
    assert leases.issued == 1  # the first resolution stayed leased while the second ran


def test_two_objects_claiming_one_peer_are_uncertain(managed, monkeypatch):
    client = _PeerClient()
    target = managed.nodes["refresh"]
    _route(
        monkeypatch,
        {
            "refresh_object": [_wpf(client, "o2", target)],
            "refresh_again": [_wpf(client, "o3", target)],
        },
    )
    result = find_live_duplicates(managed.app, managed.coverage())
    assert not _groups(result, "refresh_again")
    assert _reasons(result)["refresh_again"] == "partial" and not result.complete


def test_peerless_stale_and_foreign_objects_are_excluded(managed, monkeypatch):
    client = _PeerClient()
    gone = _wpf(client, "o5", managed.nodes["total"])
    _route(
        monkeypatch,
        {
            "peerless": [_wpf(client, "o4")],
            "gone": [gone],
            "elsewhere": [_wpf(client, "o6", managed.nodes["total"], pid=7)],
        },
    )
    gone.state()  # resolved while alive ...
    client.stale.add("o5")  # ... and gone when compared
    result = find_live_duplicates(managed.app, managed.coverage())
    reasons = _reasons(result)
    assert reasons["peerless"] == "unavailable"
    assert reasons["gone"] == "partial"
    assert reasons["elsewhere"] == "not-inspected"  # another process: never joined
    assert not result.complete and result.to_document()["status"] == "partial"


def test_a_moved_peer_is_uncertain(managed, monkeypatch):
    client = _PeerClient()
    moved = _wpf(client, "o7", managed.nodes["total"])
    _route(monkeypatch, {"gone": [moved]})
    moved.state()
    client.peers["o7"] = tuple(int(p) for p in managed.nodes["refresh"].runtime_id.split("."))
    result = find_live_duplicates(managed.app, managed.coverage())
    assert _reasons(result)["gone"] == "partial"


def test_repeated_snapshot_ids_are_uncertain(managed, monkeypatch):
    client = _PeerClient()
    managed.nodes["twice2"].runtime_id = managed.nodes["twice1"].runtime_id
    _route(monkeypatch, {"gone": [_wpf(client, "o8", managed.nodes["twice1"])]})
    result = find_live_duplicates(managed.app, managed.coverage())
    assert _reasons(result)["gone"] == "partial"


def test_every_member_of_a_long_collection_is_compared(managed, monkeypatch):
    client = _PeerClient()
    order = ["left", "right", "save", "twice1", "total", "refresh", "apply_filters", "password"]
    members = [_wpf(client, f"r{i}", managed.nodes[name]) for i, name in enumerate(order)]
    members.append(_wpf(client, "r9", managed.nodes["apply_totals"]))  # the ninth member
    _route(
        monkeypatch,
        {
            "rows": members,
            "rows_again": members[-2:],
            "ninth": [_wpf(client, "r9", managed.nodes["apply_totals"])],
        },
    )
    result = find_live_duplicates(managed.app, managed.coverage())
    groups = [g for g in _groups(result, "ninth") if g["kind"] == "containment"]
    assert len(groups) == 1 and groups[0]["node"]["name"] == "Apply"
    names = {d["definition"]["id"].rsplit(".", 1)[-1] for d in groups[0]["declarations"]}
    assert names == {"rows", "rows_again", "ninth"}
    # Two collections overlapping without a single definition still form a containment group.
    both = [
        g
        for g in result.results
        if {d["definition"]["id"].rsplit(".", 1)[-1] for d in g["declarations"]}
        == {"rows", "rows_again"}
    ]
    assert [g["kind"] for g in both] == ["containment"]


def test_a_sensitive_object_hides_the_control(managed, monkeypatch):
    client = _PeerClient()
    _route(
        monkeypatch,
        {"secret": [_wpf(client, "o9", managed.nodes["save"], type_name="PasswordBox")]},
    )
    result = find_live_duplicates(managed.app, managed.coverage())
    (group,) = [g for g in _groups(result, "secret") if g["kind"] == "duplicate"]
    assert group["node"]["name"] is None and "ref" not in group["node"]
    assert all(
        path["locator"] == "[redacted]" for d in group["declarations"] for path in d["paths"]
    )
    assert "Save" not in json.dumps(group)


def test_refused_managed_inspection_is_reported_once(managed, monkeypatch):
    from wintestkit.errors import InspectorUnavailableError

    denial = InspectorUnavailableError(runtime.MANAGED_NOT_ALLOWED, code="managedNotAllowed")
    _route(monkeypatch, {name: denial for name in ("save_object", "peerless", "rows")})
    result = find_live_duplicates(managed.app, managed.coverage())
    reasons = _reasons(result)
    assert {reasons[n] for n in ("save_object", "peerless", "rows")} == {"permission-denied"}
    denied = [d for d in result.diagnostics if d.code == "permission-denied"]
    assert len(denied) == 1 and "--allow-managed" in denied[0].message
    assert any(g["kind"] == "duplicate" for g in result.results)  # UI Automation still answers
    assert not result.complete


def test_stopping_mid_collection_keeps_verified_groups(managed, monkeypatch):
    client = _PeerClient()
    _route(
        monkeypatch,
        {"rows": [_wpf(client, f"s{i}", managed.nodes["save"]) for i in range(3)]},
    )
    calls = [0]

    def stop() -> bool:
        calls[0] += 1
        return calls[0] > 40

    result = find_live_duplicates(managed.app, managed.coverage(), stop=stop)
    assert not result.complete
    assert result.completeness["pendingBindings"] > 0 or any(
        e["reason"] == "partial" for e in result.exclusions
    )


def _live_text(project: Any, capsys: Any, *options: str) -> list[str]:
    from wintestkit.cli import main

    capsys.readouterr()
    assert main(["--root", str(project.root), "duplicates", "--live", *options]) == 0
    return capsys.readouterr().out.splitlines()


def test_the_text_says_what_was_compared_and_what_was_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    pages = """
from wintestkit import Page, Element, Window
class Home(Page):
    window = Window("Name", "Orders")
    save = Element("AutomationId", "saveButton")
    twice = Element("Name", "Twice")
class Settings(Page):
    window = Window("Name", "Other")
    ok = Element("Name", "OK")
"""
    from fakes import FakeElement

    project = build_project(tmp_path, monkeypatch, pages)
    other = FakeElement("Window", "Other", children=[FakeElement("Button", "OK")])
    other.native_window_handle = 900
    project.app.windows = [*project.app.windows[:1], other]
    lines = _live_text(project, capsys)
    assert lines == [
        'No duplicates among the 2 elements in "Orders".',
        "2 elements weren't compared because their window wasn't searched; use --window \"Other\".",
        "1 element wasn't compared because it matches more than one control.",
        "--json lists them.",
    ]
    result = find_live_duplicates(project.app, project.coverage())
    assert {item.get("window") for item in result.exclusions} == {"Other", None}
    runtime.reset()


def test_the_text_counts_overlaps(project: Any, capsys: Any) -> None:
    lines = _live_text(project, capsys)
    assert any(line.startswith("Duplicate: ") for line in lines)
    assert any(" overlaps among the " in line for line in lines)
