from wintestkit.inspector.paths import PathSegment, parse_managed_key


def test_all_object_values_are_accepted() -> None:
    for name in (
        "Text",
        "NameText",
        "Ordinal",
        "OrdinalNo",
        "AutomationId",
        "ItemTexts",
        "SelectedIndices",
    ):
        assert parse_managed_key("wpf:" + name).segments == (PathSegment("object", name),)
