from dataclasses import replace

from wintestkit.engine.diagnose import (
    NOT_READ,
    _best_score,
    _name_similarity,
    _specified_property_count,
)
from wintestkit.engine.locator import Locator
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


def test_diagnostic_batches_managed_values_and_preserves_ranking() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from wintestkit.backends.element import WpfElement
    from wintestkit.engine.diagnose import diagnose_not_found
    from wintestkit.inspector.models import ObjectRef, TypeInfo

    client = MagicMock()
    elements = []
    for i in range(4):
        ref = ObjectRef(
            "session", str(i), 1, TypeInfo("Button", "Fixture.Button", "A", "B", ()), "dispatcher"
        )
        element = WpfElement(client, ref, 1)
        element._state = SimpleNamespace(uia_runtime_id=(i + 1,), window_handle=123)
        element._identity = {
            "automation_id": "",
            "name": "",
            "class_name": "Button",
            "control_type": "Button",
        }
        element._state.bounds = None
        element._state.enabled = True
        element._state.offscreen = False
        element._state.focused = False
        elements.append(element)

    def read_batch(requests, paths, *, deadline):
        return [
            SimpleNamespace(
                mapping=SimpleNamespace(status="exact", object_ref=element.ref),
                values=tuple(
                    SimpleNamespace(value=SimpleNamespace(status="ok", scalar=value))
                    for value in (f"name{i}", "Save", "Save")
                ),
            )
            for i, element in enumerate(elements)
        ]

    client.read_batch.side_effect = read_batch
    link = Locator(where=(("clr:Name", "name3"),))
    diagnostic = diagnose_not_found(None, link, "root", link, diagnostic_elements=elements)
    assert client.read_batch.call_count == 1
    assert len(client.read_batch.call_args.args[0]) == 4
    assert dict(diagnostic.candidates[0].info.managed_values)["clr:Name"] == "name3"


def test_failed_batch_keeps_diagnostic_and_uses_one_deadline() -> None:
    import time
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from wintestkit.backends.element import WpfElement
    from wintestkit.engine.diagnose import diagnose_not_found
    from wintestkit.inspector.models import ObjectRef, TypeInfo

    client = MagicMock()
    ref = ObjectRef("session", "one", 1, TypeInfo("Button", "Button", "A", "B", ()), "dispatcher")
    element = WpfElement(client, ref, 1)
    element._state = SimpleNamespace(
        uia_runtime_id=(1,),
        window_handle=1,
        bounds=None,
        enabled=True,
        offscreen=False,
        focused=False,
    )
    element._identity = {
        "automation_id": "",
        "name": "",
        "class_name": "Button",
        "control_type": "Button",
    }

    def fail(requests, paths, *, deadline):
        assert deadline <= time.monotonic() + 1
        raise TimeoutError("busy")

    client.read_batch.side_effect = fail
    link = Locator(where=(("wpf:Text", "Save"),))
    started = time.monotonic()
    diagnostic = diagnose_not_found(None, link, "root", link, diagnostic_elements=[element])
    assert time.monotonic() - started < 1
    assert diagnostic.candidates
    assert client.read_batch.call_count == 1


def test_empty_diagnostic_has_no_closest_label() -> None:
    from wintestkit.engine.diagnose import diagnose_not_found
    from wintestkit.engine.locator import Locator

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
