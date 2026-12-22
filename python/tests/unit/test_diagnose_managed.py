from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from wintestkit.backends.element import TargetElement, WpfElement
from wintestkit.engine.diagnose import (
    MAX_CANDIDATES,
    NOT_READ,
    _best_score,
    _name_similarity,
    _specified_property_count,
    compared_elements,
    diagnose_not_found,
    shared_comparisons,
)
from wintestkit.engine.locator import Locator
from wintestkit.errors import InspectorError
from wintestkit.inspector.models import ObjectRef, TypeInfo
from wintestkit.uia.element import ElementInfo


def test_managed_conditions_score_and_report_mismatches() -> None:
    info = ElementInfo(
        "explicit-id",
        "UIA name",
        "Button",
        "Button",
        "WPF",
        1,
        None,
        True,
        False,
        False,
        "",
        managed_values=(
            ("clr:Name", "target"),
            ("wpf:Text", "Save"),
            ("wpf:NameText", "Save"),
            ("type:Name", "Button"),
            ("type:FullName", "Fixture.Button"),
        ),
    )
    link = Locator(
        where=(
            ("clr:Name", "targt"),
            ("wpf:Text", "Save"),
            ("wpf:NameText", "Save"),
            ("type:Name", "Button"),
            ("type:FullName", "Fixture.Button"),
            ("wpf:AutomationId", "explicit-id"),
        )
    )
    score, mismatches = _best_score(link, info)
    assert score == 5
    assert _specified_property_count(link) == 6
    assert [(m.property, m.actual) for m in mismatches] == [("clr:Name", '"target"')]
    other = replace(info, managed_values=tuple((key, "other") for key, _ in info.managed_values))
    assert _name_similarity(link, info) > _name_similarity(link, other)


def _element(client: Any, number: int) -> WpfElement:
    kind = TypeInfo("Button", "Fixture.Button", "A", "B", ())
    return WpfElement(client, ObjectRef("session", str(number), 1, kind, "dispatcher"), 1)


class _Inspector:
    """Answers identity, text and state reads, and counts them."""

    def __init__(self, texts: bool = True) -> None:
        self.texts = texts
        self.reads: list[str] = []
        self.states: list[str] = []

    def read(self, object_id: str, generation: int, paths: Any, *, deadline: float) -> Any:
        self.reads.append(object_id)
        if not self.texts and len(paths) > 4:
            raise InspectorError("busy", code="timeout")
        known = {
            "class_name": "Button",
            "control_type": "Button",
            "Name": f"name{object_id}",
            "Text": "Save",
        }
        return [
            SimpleNamespace(value=SimpleNamespace(status="ok", scalar=known.get(path[0].name, "")))
            for path in paths
        ], "read"

    def state_get(self, ref: ObjectRef, *, timeout_ms: int, deadline: float) -> Any:
        self.states.append(ref.object_id)
        return SimpleNamespace(
            uia_runtime_id=(1, int(ref.object_id)),
            window_handle=123,
            bounds=SimpleNamespace(x=0, y=0, width=10, height=5),
            enabled=True,
            offscreen=False,
            focused=False,
        )


def test_candidates_are_compared_by_one_read_each_and_only_shown_ones_are_read_in_full() -> None:
    inspector = _Inspector()
    elements = [_element(inspector, number) for number in range(40)]
    link = Locator(where=(("clr:Name", "name33"),))
    diagnostic = diagnose_not_found(None, link, "root", link, diagnostic_elements=elements)
    assert sorted(map(int, inspector.reads)) == list(range(40))
    assert len(inspector.states) == len(diagnostic.candidates) == MAX_CANDIDATES
    best = diagnostic.candidates[0]
    assert dict(best.info.managed_values)["clr:Name"] == "name33"
    assert best.info.rect is not None and best.info.rect.width == 10
    assert best.info.is_enabled and best.info.runtime_id == "1.33"


def test_elements_missing_from_one_window_share_what_they_are_compared_with() -> None:
    inspector = _Inspector()
    found: list[str] = []

    def find() -> list[TargetElement]:
        found.append("search")
        return [_element(inspector, number) for number in range(40)]

    def closest(name: str) -> str:
        link = Locator(where=(("clr:Name", name),))
        elements = compared_elements(("window",), find)
        diagnostic = diagnose_not_found(None, link, "root", link, diagnostic_elements=elements)
        return dict(diagnostic.candidates[0].info.managed_values)["clr:Name"]

    with shared_comparisons():
        assert [closest(f"name{number}") for number in (7, 21, 39)] == ["name7", "name21", "name39"]
        assert len(found) == 1
        assert len(inspector.reads) == 40
    # Nothing is remembered outside a page check: the application moves on between two lookups.
    closest("name3")
    closest("name3")
    assert len(found) == 3
    assert len(inspector.reads) == 120


def test_an_element_that_vanished_is_not_shown() -> None:
    inspector = _Inspector()
    gone = {"33"}
    read_state = inspector.state_get

    def state_get(ref: ObjectRef, *, timeout_ms: int, deadline: float) -> Any:
        if ref.object_id in gone:
            raise InspectorError("gone", code="objectStale")
        return read_state(ref, timeout_ms=timeout_ms, deadline=deadline)

    inspector.state_get = state_get  # type: ignore[method-assign]
    elements = [_element(inspector, number) for number in range(40)]
    link = Locator(where=(("clr:Name", "name33"),))
    diagnostic = diagnose_not_found(None, link, "root", link, diagnostic_elements=elements)
    names = [dict(candidate.info.managed_values)["clr:Name"] for candidate in diagnostic.candidates]
    assert len(names) == MAX_CANDIDATES
    assert "name33" not in names


def test_a_known_element_whose_text_cannot_be_read_stays_a_candidate() -> None:
    inspector = _Inspector(texts=False)
    element = _element(inspector, 1)
    assert element.control_type == "Button"
    link = Locator(where=(("wpf:Text", "Save"),))
    diagnostic = diagnose_not_found(None, link, "root", link, diagnostic_elements=[element])
    assert [(m.property, m.actual) for m in diagnostic.candidates[0].mismatches] == [
        ("wpf:Text", NOT_READ)
    ]


def test_empty_diagnostic_has_no_closest_label() -> None:
    link = Locator(name="Missing", tree="objects", depth=30)
    diagnostic = diagnose_not_found(None, link, "window", link, diagnostic_elements=[])
    assert "closest:" not in diagnostic.message
    assert "first 200 objects within 12 levels" in diagnostic.message


def test_an_unread_wpf_text_is_a_mismatch_not_a_match() -> None:
    """A header whose text could not be read must not look like a full match of the locator."""
    header = ElementInfo(
        "",
        "Label (Wavelength nm)",
        "HeaderItem",
        "DataGridColumnHeader",
        "WPF",
        1,
        None,
        True,
        False,
        False,
        "",
        managed_values=(("type:Name", "DataGridColumnHeader"),),
    )
    link = Locator(where=(("type:Name", "DataGridColumnHeader"), ("wpf:NameText", "Force Through")))
    score, mismatches = _best_score(link, header)
    assert score == 1
    assert [(m.property, m.expected, m.actual) for m in mismatches] == [
        ("wpf:NameText", '"Force Through"', NOT_READ)
    ]
    # Without the WPF text, ranking falls back to the UI Automation name the user sees.
    intended = replace(header, name="Force Through")
    assert _name_similarity(link, intended) > _name_similarity(link, header)
    empty = replace(header, managed_values=(*header.managed_values, ("wpf:NameText", "")))
    assert [(m.property, m.actual) for m in _best_score(link, empty)[1]] == [("wpf:NameText", '""')]
