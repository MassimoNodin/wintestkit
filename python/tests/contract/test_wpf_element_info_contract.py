"""WPF element info stays within the shared wire contract."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from wintestkit.backends.element import WpfElement
from wintestkit.inspector.models import ObjectRef, TypeInfo
from wintestkit.uia.element import ElementInfo


def test_wpf_info_matches_element_info_schema(validate):
    ref = ObjectRef(
        "session", "one", 1, TypeInfo("Button", "Fixture.Button", "A", "B", ()), "dispatcher"
    )
    element = WpfElement(MagicMock(), ref, 1)
    element._identity = {
        "automation_id": "id",
        "name": "Save",
        "class_name": "Button",
        "control_type": "Button",
    }
    element._state = SimpleNamespace(
        uia_runtime_id=(1,), bounds=None, enabled=True, offscreen=False, focused=False
    )
    info = element.info()
    assert info.managed_values
    wire = info.to_dict()
    validate("common.schema.json", "ElementInfo", wire)
    assert "managedValues" not in wire
    assert not ElementInfo.from_dict(
        {**wire, "managedValues": {"clr:Name": "ignored"}}
    ).managed_values
