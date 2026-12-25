"""The common target grammar: one-shot queries and portable, freshly validated references."""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
from typing import Any

import pytest
from fakes import FakeApp, FakeElement, stabilize
from object_tree_fake import FakeApp as ObjectApp
from object_tree_fake import Node

from wintestkit.commands import common
from wintestkit.errors import WtkError
from wintestkit.live import inspection
from wintestkit.live.inspection import inspect_windows
from wintestkit.live.nodes import NodeFilter
from wintestkit.live.refs import REF_PREFIX, REF_TTL_SECONDS, TargetRef
from wintestkit.live.targets import (
    LiveTargetError,
    TargetSpec,
    add_target_arguments,
    resolve_target,
    target_from_args,
)

START = {"value": "2026-01-01T00:00:00Z"}


@pytest.fixture(autouse=True)
def _process(monkeypatch: pytest.MonkeyPatch) -> None:
    START["value"] = "2026-01-01T00:00:00Z"
    monkeypatch.setattr(inspection, "process_start", lambda pid: START["value"])


def _orders(
    *,
    save: tuple[str, str, str] = ("Save", "saveButton", "Button"),
    extra: bool = False,
    title: str = "Orders",
) -> FakeApp:
    """A fresh object graph of one application; identities depend only on its shape."""
    name, automation_id, class_name = save
    children = [
        FakeElement("Edit", "Customer", "customerName", "TextBox"),
        FakeElement("Button", name, automation_id, class_name),
        FakeElement("Button", "Cancel", "cancelButton", "Button"),
    ]
    if extra:
        children.insert(0, FakeElement("Text", "Banner", "banner", "TextBlock"))
    group = FakeElement("Group", "Details", "details", "GroupBox", children=children)
    window = stabilize(
        FakeElement("Window", title, "ordersWindow", "Window", children=[group]), 100
    )
    return FakeApp([window, stabilize(FakeElement("Window", "Other", "other", "Window"), 200)])


def _ref_of(app: FakeApp, **filters: Any) -> str:
    result = inspect_windows(app, [app.windows[0]], filters=NodeFilter(**filters))
    assert len(result.nodes) == 1
    return result.nodes[0].ref


def _resolve_ref(app: FakeApp, text: str, **kwargs: Any) -> Any:
    window = kwargs.pop("window", None)
    return resolve_target(app, TargetSpec(window=window, ref=TargetRef.decode(text)), **kwargs)


# -- references --------------------------------------------------------------------------------


def test_reference_round_trips_through_text_into_a_fresh_object_graph() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    assert isinstance(text, str) and text.startswith(REF_PREFIX)
    decoded = TargetRef.decode(text)
    assert decoded.encode() == text
    assert (decoded.pid, decoded.hwnd, decoded.backend) == (1, 100, "uia")
    assert decoded.start == "2026-01-01T00:00:00Z"
    assert decoded.rid == "42.100.4"
    assert decoded.node == ("Button", "saveButton", "Save", "Button", "")
    assert len(decoded.ancestors) == 2  # the window and the group

    fresh = _orders()  # another process's view: new objects, same identities
    resolved = _resolve_ref(fresh, text)
    assert resolved.status == "exact" and resolved.ok and resolved.code is None
    node = resolved.require()
    assert node.element in fresh.windows[0].children_list[0].children_list
    assert node.view.automation_id == "saveButton"
    assert TargetRef.decode(node.ref).fp == decoded.fp
    assert resolved.to_dict()["node"]["ref"] == node.ref


def test_reference_text_has_no_session_local_ids_or_secrets() -> None:
    secret = FakeElement("Edit", "hunter2", "pwdBox", "TextBox", properties={"IsPassword": True})
    window = stabilize(FakeElement("Window", "Login", children=[secret]), 100)
    app = FakeApp([window])
    text = inspect_windows(app, [window], filters=NodeFilter(automation_id="pwdBox")).nodes[0].ref
    raw = base64.urlsafe_b64decode(text[len(REF_PREFIX) :] + "==").decode()
    assert "hunter2" not in raw
    assert json.loads(raw)["node"][2] == ""  # the withheld name is not remembered


def test_stale_when_the_control_is_gone() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    gone = FakeApp([stabilize(FakeElement("Window", "Orders", "ordersWindow", "Window"), 100)])
    resolved = _resolve_ref(gone, text)
    assert resolved.status == "stale"
    assert "Inspect the window again" in (resolved.recovery or "")
    assert '--window "Orders"' in (resolved.recovery or "")
    with pytest.raises(LiveTargetError, match="Inspect the window again") as raised:
        resolved.require()
    assert raised.value.code == "stale"


def test_stale_when_the_window_closed_or_the_application_restarted() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    only_other = FakeApp([stabilize(FakeElement("Window", "Other", "other", "Window"), 200)])
    assert _resolve_ref(only_other, text).status == "stale"
    ref = TargetRef.decode(text)
    restarted = resolve_target(
        _orders(), TargetSpec(ref=dataclasses.replace(ref, pid=4242)), now=float(ref.issued)
    )
    assert restarted.status == "stale" and "restarted" in restarted.message


def test_recycled_when_the_process_id_has_a_new_start_time() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    START["value"] = "2026-01-02T00:00:00Z"
    resolved = _resolve_ref(_orders(), text)
    assert resolved.status == "recycled" and "different process" in resolved.message


def test_recycled_when_the_window_handle_belongs_to_another_process() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    app = _orders()
    app.windows[0].process_id = 2
    assert _resolve_ref(app, text).status == "recycled"


@pytest.mark.parametrize(
    "changed",
    [
        {"save": ("Save", "saveButton", "ToggleButton")},  # class changed at the same place
        {"save": ("Save as", "saveButton", "Button")},  # name changed
        {"save": ("Save", "saveAsButton", "Button")},  # automation id changed
    ],
)
def test_recycled_when_the_control_at_that_place_has_a_different_identity(
    changed: dict[str, Any],
) -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    resolved = _resolve_ref(_orders(**changed), text)
    assert resolved.status == "recycled"
    assert "different identity" in resolved.message


def test_recycled_when_an_ancestor_changed_kind() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    app = _orders()
    app.windows[0].children_list[0].class_name = "Expander"
    assert _resolve_ref(app, text).status == "stale"  # the path the reference follows is gone


def test_expired_after_the_time_to_live() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    ref = TargetRef.decode(text)
    assert ref.expires - ref.issued == REF_TTL_SECONDS
    late = _resolve_ref(_orders(), text, now=float(ref.expires))
    assert late.status == "expired" and "Inspect the window again" in (late.recovery or "")
    assert _resolve_ref(_orders(), text, now=float(ref.expires - 1)).ok


def test_wrong_window_when_another_window_was_selected() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    resolved = _resolve_ref(_orders(), text, window="Other")
    assert resolved.status == "wrong-window"
    assert '"Orders"' in resolved.message
    assert _resolve_ref(_orders(), text, window="Orders").ok


def test_ambiguous_when_two_controls_share_the_runtime_id() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    app = _orders()
    group = app.windows[0].children_list[0]
    twin = FakeElement("Button", "Save", "saveButton", "Button")
    twin.runtime_id = group.children_list[1].runtime_id
    group.add(twin)
    resolved = _resolve_ref(app, text)
    assert resolved.status == "ambiguous" and resolved.count == 2


def _walk(element: FakeElement) -> list[FakeElement]:
    found = [element]
    for child in element.children_list:
        found.extend(_walk(child))
    return found


def test_a_reference_survives_a_sibling_being_added() -> None:
    original = _orders()
    text = _ref_of(original, automation_id="saveButton")
    known = {e.automation_id: e.runtime_id for e in _walk(original.windows[0])}
    app = _orders(extra=True)
    for element in _walk(app.windows[0]):  # existing controls keep their runtime ids
        element.runtime_id = known.get(element.automation_id, "42.100.99")
    assert _resolve_ref(app, text).ok


def test_a_runtime_id_reused_by_another_control_is_recycled() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    resolved = _resolve_ref(_orders(extra=True), text)  # ids are renumbered by position
    assert resolved.status == "recycled"


@pytest.mark.parametrize(
    "text",
    ["", "not a ref", REF_PREFIX + "!!!", REF_PREFIX + base64.urlsafe_b64encode(b"[1]").decode()],
)
def test_malformed_references_are_usage_errors(text: str) -> None:
    parser = argparse.ArgumentParser()
    add_target_arguments(parser)
    with pytest.raises(common.CommandError) as raised:
        target_from_args(parser.parse_args(["--ref", text]))
    assert raised.value.code == common.EXIT_USAGE
    assert "Inspect the window again" in str(raised.value) or "reference" in str(raised.value)


def test_reference_from_another_version_is_rejected() -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    data = json.loads(base64.urlsafe_b64decode(text[len(REF_PREFIX) :] + "=="))
    data["v"] = 2
    changed = REF_PREFIX + base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    with pytest.raises(Exception, match="damaged or from another version"):
        TargetRef.decode(changed)


# -- one-shot queries ----------------------------------------------------------------------------


def test_query_resolves_exactly_one_control_and_returns_its_reference() -> None:
    app = _orders()
    resolved = resolve_target(
        app, TargetSpec(window="Orders", filter=NodeFilter(automation_id="saveButton"))
    )
    assert resolved.ok and resolved.count == 1
    node = resolved.require()
    assert node.view.name == "Save" and resolved.inspection is not None
    # the reference it returns resolves in a fresh graph
    assert _resolve_ref(_orders(), node.ref).ok


def test_query_matching_several_controls_is_ambiguous_with_the_count() -> None:
    resolved = resolve_target(_orders(), TargetSpec(filter=NodeFilter(control_type="Button")))
    assert resolved.status == "ambiguous" and resolved.count == 2
    assert not resolved.count_is_lower_bound
    assert len(resolved.candidates) == 2
    assert resolved.to_dict()["count"] == 2
    with pytest.raises(LiveTargetError) as raised:
        resolved.require()
    assert raised.value.code == "ambiguous"


def test_query_matching_nothing_is_not_found_only_when_the_search_was_complete() -> None:
    resolved = resolve_target(_orders(), TargetSpec(filter=NodeFilter(name="Delete")))
    assert resolved.status == "not-found" and resolved.count == 0
    assert resolved.message == (
        'No control matches in "Orders" or "Other". It may be off screen or not created yet.'
    )
    assert "wtk inspect --json --all-windows" in (resolved.recovery or "")
    named = resolve_target(_orders(), TargetSpec(window="Orders", filter=NodeFilter(name="Delete")))
    assert named.message == (
        'No control matches in "Orders". It may be off screen, in another window or not created yet.'
    )
    truncated = resolve_target(_orders(), TargetSpec(filter=NodeFilter(name="Delete")), max_nodes=2)
    assert truncated.status == "partial" and truncated.count_is_lower_bound
    assert "may" in truncated.message


def test_a_single_match_in_an_incomplete_search_is_not_claimed_unique() -> None:
    resolved = resolve_target(
        _orders(), TargetSpec(filter=NodeFilter(automation_id="customerName")), max_nodes=4
    )
    assert resolved.status == "partial" and resolved.count == 1
    assert resolved.candidates and resolved.node is None


def test_query_window_selection_errors() -> None:
    missing = resolve_target(
        _orders(), TargetSpec(window="Missing", filter=NodeFilter(name="Save"))
    )
    assert missing.status == "not-found"
    assert missing.message.startswith('No window is titled "Missing". Open windows: "Orders"')
    from wintestkit.live.nodes import parse_matcher

    many = resolve_target(
        _orders(),
        TargetSpec(window=parse_matcher("/./", "window"), filter=NodeFilter(name="Save")),
    )
    assert many.status == "ambiguous" and "More than one window title" in many.message


# -- argparse helpers ---------------------------------------------------------------------------


def _parse(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    add_target_arguments(parser)
    return parser.parse_args(list(argv))


def test_target_from_arguments() -> None:
    spec = target_from_args(
        _parse("--window", "/Ord/", "--automation-id", "saveButton", "--type", "button")
    )
    assert spec.ref is None and spec.backend == "uia"
    assert spec.filter.automation_id == "saveButton" and spec.filter.control_type == "Button"
    assert spec.to_dict()["window"] == "/Ord/"
    assert target_from_args(_parse("--search", "save", "--backend", "wpf")).backend == "wpf"
    by_ref = target_from_args(_parse("--ref", _ref_of(_orders(), automation_id="saveButton")))
    assert by_ref.ref is not None and by_ref.to_dict()["backend"] == "uia"


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--window", "Orders"],
        ["--ref", "x", "--name", "Save"],
        ["--ref", "x", "--backend", "uia"],
    ],
)
def test_target_arguments_must_name_one_control(argv: list[str]) -> None:
    with pytest.raises(common.CommandError) as raised:
        target_from_args(_parse(*argv))
    assert raised.value.code == common.EXIT_USAGE


@pytest.mark.parametrize(
    "argv", [["--type", "Gizmo"], ["--name", "/[/"], ["--automation-id", "/(/"]]
)
def test_invalid_filter_values_are_rejected_by_the_parser(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        _parse(*argv)


# -- WPF object tree ------------------------------------------------------------------------------


def _wpf_app(monkeypatch: pytest.MonkeyPatch, *, save_text: str = "Save", extra: bool = False):
    from wintestkit.engine import wpf_resolve

    children = [
        Node("TextBlock", "Customer", "label"),
        Node("Button", save_text, "saveButton"),
        Node("Button", "Cancel"),
    ]
    if extra:
        children.insert(1, Node("Button", "Cancel"))
    fake = ObjectApp(monkeypatch, Node("Grid", "", "", *children))
    monkeypatch.setattr(wpf_resolve, "route", fake.route)
    monkeypatch.setattr(inspection, "require_wpf_provider", lambda: None)
    return fake


def _wpf_ref(fake: ObjectApp, **filters: Any) -> str:
    result = inspect_windows(fake.app, fake.windows, backend="wpf", filters=NodeFilter(**filters))
    assert len(result.nodes) == 1
    return result.nodes[0].ref


def test_wpf_reference_resolves_a_peerless_object_in_a_fresh_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = _wpf_ref(_wpf_app(monkeypatch), automation_id="saveButton")
    ref = TargetRef.decode(text)
    assert ref.backend == "wpf" and ref.rid is None
    assert [step.split("(")[0] for step in ref.path] == ["WPFObject"] * 3
    fresh = _wpf_app(monkeypatch)
    resolved = resolve_target(fresh.app, TargetSpec(ref=ref))
    assert resolved.status == "exact"
    node = resolved.require()
    assert fresh.inspector.node_of(node.element).name == "saveButton"
    assert node.view.peerless


def test_wpf_reference_rejects_changed_and_ambiguous_objects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = _wpf_ref(_wpf_app(monkeypatch), automation_id="saveButton")
    ref = TargetRef.decode(text)
    # the object keeps its x:Name but is now another kind of control: same path, new identity
    changed = _wpf_app(monkeypatch)
    changed.windows[0].root.children[1].type_name = "ToggleButton"
    assert resolve_target(changed.app, TargetSpec(ref=ref)).status == "recycled"
    # the object is gone
    gone = _wpf_app(monkeypatch)
    gone.windows[0].root.children.pop(1)
    assert resolve_target(gone.app, TargetSpec(ref=ref)).status == "stale"
    # a twin appeared: the label step that named one object now names two
    cancel = TargetRef.decode(_wpf_ref(_wpf_app(monkeypatch), search="cancel"))
    twin = resolve_target(_wpf_app(monkeypatch, extra=True).app, TargetSpec(ref=cancel))
    assert twin.status == "ambiguous" and twin.count == 2

    # the provider went away
    def disabled() -> None:
        raise WtkError("Set inspector.enabled to true to use managed inspection")

    app = _wpf_app(monkeypatch).app
    monkeypatch.setattr(inspection, "require_wpf_provider", disabled)
    off = resolve_target(app, TargetSpec(ref=ref))
    assert off.status == "unavailable" and off.recovery is None


def test_reference_requires_process_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    text = _ref_of(_orders(), automation_id="saveButton")
    ref = TargetRef.decode(text)
    assert (
        resolve_target(_orders(), TargetSpec(ref=dataclasses.replace(ref, start=None))).status
        == "unavailable"
    )
    monkeypatch.setattr(inspection, "process_start", lambda pid: None)
    result = resolve_target(_orders(), TargetSpec(ref=ref))
    assert result.status == "unavailable" and "elevation" in result.message


@pytest.mark.parametrize("matches", [0, 1, 2])
def test_reference_budget_exhaustion_never_claims_absence_or_uniqueness(matches: int) -> None:
    app = _orders()
    text = _ref_of(app, automation_id="saveButton")
    ref = dataclasses.replace(TargetRef.decode(text), rid=None)
    group = app.windows[0].children_list[0]
    group.children_list = [
        FakeElement("Button", "Save", "saveButton", "Button") for _ in range(matches)
    ]
    group.children_list.append(FakeElement("Button", "Other", "other", "Button"))
    result = resolve_target(app, TargetSpec(ref=ref), max_nodes=2 + matches)
    assert result.status == "partial" and result.count == matches and result.count_is_lower_bound


def test_navigation_invalidates_reference_and_unreadable_state_fails_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from wintestkit.live import generations

    monkeypatch.setattr(generations, "root_override", tmp_path)
    ref = TargetRef.decode(_ref_of(_orders(), automation_id="saveButton"))
    assert resolve_target(_orders(), TargetSpec(ref=ref)).ok
    assert generations.record_navigation(ref.pid, ref.start or "")
    result = resolve_target(_orders(), TargetSpec(ref=ref))
    assert result.status == "stale" and "flow" in result.message

    def fail(pid: int, start: str) -> str:
        raise generations.NavigationStateError("unreadable")

    monkeypatch.setattr(generations, "navigation_token", fail)
    assert resolve_target(_orders(), TargetSpec(ref=ref)).status == "unavailable"
    inspected = inspect_windows(_orders(), [_orders().windows[0]])
    assert all(node.ref is None for node in inspected.nodes)
    assert any(d.code == "ref-unavailable" for d in inspected.diagnostics)


def test_wpf_reference_node_budget_is_partial(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _wpf_app(monkeypatch)
    ref = TargetRef.decode(_wpf_ref(fake, automation_id="saveButton"))
    result = resolve_target(fake.app, TargetSpec(ref=ref), max_nodes=2)
    assert result.status == "partial" and "2 controls" in result.message
