"""Compatibility translations remain available to migration tools."""

import re

import pytest

from wintestkit import AsText
from wintestkit.engine.legacy_names import legacy_property


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("WndClass", "Dialog", [("ClassName", "Dialog")]),
        ("WinFormsControlName", "Save", [("AutomationId", "Save")]),
        ("ControlId", 42, [("AutomationId", "42")]),
        ("WndCaption", "&Yes && No", [("Name", "Yes & No")]),
        ("Enabled", "False", [("IsEnabled", False)]),
        ("Visible", "true", [("IsVisible", True)]),
        ("WPFControlOrdinalNo", "2", [("WPFControlOrdinalNo", 2)]),
        ("DataContext.Count.OleValue", "42", [("DataContext.Count", AsText("42"))]),
        ("datacontext.item.clrclassname", "Button", [("datacontext.item.ClrClassName", "Button")]),
        (
            "Name",
            'WPFObject("Button", "OK", 2)',
            [("ClrClassName", "Button"), ("WPFControlText", "OK"), ("WPFControlOrdinalNo", 2)],
        ),
    ],
)
def test_legacy_translations(name, value, expected):
    assert legacy_property(name, value) == expected


def test_legacy_all_text_and_wildcards():
    assert legacy_property("DataContext.Status", "Ready", all_text=True) == [
        ("DataContext.Status", AsText("Ready"))
    ]
    pattern = legacy_property("WPFControlText", "a.[x]+(b)\\?*")[0][1]
    assert isinstance(pattern, re.Pattern)
    assert pattern.fullmatch("a.[x]+(b)\\?anything")
    assert not pattern.fullmatch("aX[x]+(b)\\?anything")
    single = legacy_property("WPFControlText", "caf??")[0][1]
    assert single.search("caf??")
    assert not single.search("caf??\n")
