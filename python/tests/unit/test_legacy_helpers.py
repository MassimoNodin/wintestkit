"""Tests for managed legacy helper derivations."""

from types import SimpleNamespace

import pytest

from wintestkit.engine.legacy_helpers import indexed_helpers, read_helpers, read_indexed_helper


def node(type_name, values, *bases):
    class Client:
        def read(self, object_id, generation, paths, *, deadline):
            result = []
            for path in paths:
                key = ".".join(segment.name for segment in path)
                value = values.get(key)
                status = "redacted" if value == "REDACTED" else "ok"
                kind = (
                    "null"
                    if value is None
                    else "boolean"
                    if isinstance(value, bool)
                    else "integer"
                    if isinstance(value, int)
                    else "string"
                )
                result.append(
                    SimpleNamespace(value=SimpleNamespace(status=status, kind=kind, scalar=value))
                )
            return result, ""

    ref = SimpleNamespace(
        object_id="1",
        generation=1,
        type=SimpleNamespace(full_name="System.Windows.Controls." + type_name, base_types=bases),
    )
    return SimpleNamespace(ref=ref, client=Client())


def test_combo_helpers_and_redaction():
    combo = node(
        "ComboBox", {"Items.Count": 3, "SelectedIndex": 1, "Text": "value", "IsDropDownOpen": True}
    )
    assert read_helpers(combo, 1) == {
        "wItemCount": 3,
        "wListSeparator": "|",
        "wSelectedItem": 1,
        "wText": "value",
        "wIsDropDownOpened": True,
    }
    combo = node("ComboBox", {"Items.Count": 1, "Text": "REDACTED"})
    assert "wText" not in read_helpers(combo, 1)


def test_selection_and_nullable_state():
    text = node(
        "TextBox",
        {
            "Text": "abc",
            "SelectedText": "b",
            "SelectionStart": 1,
            "SelectionLength": 1,
            "MaxLength": 5,
        },
    )
    assert read_helpers(text, 1)["wSelectionEnd"] == 2
    toggle = node(
        "CheckBox", {"IsChecked": None}, "System.Windows.Controls.Primitives.ToggleButton"
    )
    assert read_helpers(toggle, 1)["wState"] == 2


def test_list_helpers():
    values = {
        "Items.Count": 2,
        "ItemTexts": "0\nYWxwaGE=\nYmV0YQ==",
        "SelectedIndices": "1",
        "SelectedIndex": 1,
        "IsKeyboardFocusWithin": True,
    }
    helpers = read_helpers(node("ListBox", values), 1)
    assert helpers["wItemList"] == "alpha|beta"
    assert helpers["wSelectedItems"] == "beta"
    assert helpers["wFocus"] == 1
    values["IsKeyboardFocusWithin"] = False
    assert read_helpers(node("ListBox", values), 1)["wFocus"] == -1
    values["ItemTexts"] = "1\nYWxwaGE="
    assert "wItemList" not in read_helpers(node("ListBox", values), 1)


def test_indexed_helper_catalog():
    cases = [
        ("ComboBox", ["wItem"]),
        ("ListBox", ["wItem", "wSelected"]),
        ("TabControl", ["wTabCaption"]),
        ("DataGrid", ["wColumn", "wValue"]),
        ("TextBox", []),
    ]
    for control, names in cases:
        entries = indexed_helpers(node(control, {}))
        assert [entry["name"] for entry in entries] == names, control
        for entry in entries:
            parameters = ["Row", "Column"] if entry["name"] == "wValue" else ["Index"]
            assert entry["parameters"] == [{"name": name, "type": "int"} for name in parameters]


def test_item_information_catalog_and_read():
    for base in (
        "System.Windows.Controls.Primitives.MenuBase",
        "System.Windows.Controls.Ribbon.Ribbon",
    ):
        target = node("Custom", {"ItemInformation": "type : caption"}, base)
        assert [entry["name"] for entry in indexed_helpers(target)] == ["wItemInformation"]
        assert read_indexed_helper(target, "wItemInformation", [0], 123) == {
            "value": "type : caption"
        }


def test_indexed_helper_reads():
    cases = [
        ("ComboBox", "wItem", [1], "ItemText", "hello"),
        ("ListBox", "wSelected", [0], "ItemSelected", True),
        ("TabControl", "wTabCaption", [2], "TabCaption", "tab"),
        ("DataGrid", "wColumn", [3], "ColumnHeader", "header"),
        ("DataGrid", "wValue", [0, 1], "CellText", "cell"),
    ]
    for control, name, args, key, result in cases:
        target = node(control, {})

        def read(object_id, generation, paths, *, deadline, key=key, args=args, result=result):
            assert object_id == "1" and generation == 1 and deadline == 123
            assert [segment.to_json() for segment in paths[0]] == [
                {
                    "kind": "object",
                    "name": key,
                    "arguments": [{"kind": "value", "text": str(arg)} for arg in args],
                }
            ]
            return [SimpleNamespace(value=SimpleNamespace(status="ok", scalar=result))], ""

        target.client.read = read
        assert read_indexed_helper(target, name, args, 123) == {"value": result}, name


def test_indexed_helper_errors_and_validation():
    target = node("ListBox", {})
    for status, message, expected in [
        ("error", "Index 5 is out of range (0?3).", "Index 5 is out of range (0?3)."),
        ("redacted", None, "Redacted"),
    ]:
        target.client.read = lambda *a, status=status, message=message, **k: (
            [SimpleNamespace(value=SimpleNamespace(status=status, message=message))],
            "",
        )
        assert read_indexed_helper(target, "wItem", [5], 1) == {"error": expected}
    from wintestkit.server import RpcError

    for name, args in [
        ("unknown", [1]),
        ("wValue", [1, 2]),
        ("wItem", []),
        ("wItem", [True]),
        ("wItem", ["1"]),
    ]:
        with pytest.raises(RpcError) as exc:
            read_indexed_helper(target, name, args, 1)
        assert exc.value.code == -32602


def test_other_scalar_helpers():
    assert read_helpers(node("TabControl", {"Items.Count": 3, "SelectedIndex": 2}), 1) == {
        "wTabCount": 3,
        "wFocusedTab": 2,
    }
    assert read_helpers(node("DataGrid", {"Items.Count": 4, "Columns.Count": 2}), 1) == {
        "wRowCount": 4,
        "wColumnCount": 2,
    }
    assert read_helpers(node("Expander", {"IsExpanded": True}), 1) == {"wExpanded": True}
    assert read_helpers(node("RadioButton", {"IsChecked": False}), 1) == {"wChecked": False}
    base = "System.Windows.Controls.Primitives.RangeBase"
    assert read_helpers(node("Slider", {"Minimum": 0, "Maximum": 10, "Value": 5}, base), 1) == {
        "wMin": 0,
        "wMax": 10,
        "wPosition": 5,
    }
