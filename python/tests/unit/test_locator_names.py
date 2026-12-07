from types import SimpleNamespace

import pytest

from wintestkit import Page, runtime
from wintestkit.config import load_config
from wintestkit.controls import Button
from wintestkit.engine.locator import Locator, WindowLocator, expand_alternatives
from wintestkit.engine.names import written_name
from wintestkit.engine.properties import SUPPORTED, normalize_where, resolve_where
from wintestkit.errors import InvalidLocatorError
from wintestkit.model import Element, Elements, Window


@pytest.mark.parametrize(
    ("written", "key", "value"),
    [
        ("ClrClassName", "type:Name", "Button"),
        ("ClrFullClassName", "type:FullName", "System.Button"),
        ("ClrInstanceOf", "type:Is", "System.Button"),
        ("DataContext.ClrClassName", "type:Name@DataContext", "Order"),
        ("DataContext.ClrFullClassName", "type:FullName@DataContext", "App.Order"),
        ("WPFControlName", "clr:Name", "OK"),
        ("WPFControlText", "wpf:Text", "OK"),
        ("WPFControlOrdinalNo", "wpf:Ordinal", 1),
        ("Value", "clr:Value", 3),
        ("ValueValue", "ValueValue", "3"),
        ("DataContext.Status", "clr:DataContext.Status", "Ready"),
        ("Rows[3].Value", "clr:Rows[3].Value", 3),
        ("_isDirty", "clr:_isDirty", True),
        ("(Grid.Row)", "clr:(Grid.Row)", 1),
        ("Parent.(Grid.Row)", "clr:Parent.(Grid.Row)", 1),
        ("(System.Windows.Controls.Grid.Row)", "clr:(System.Windows.Controls.Grid.Row)", 1),
    ],
)
def test_names(written, key, value):
    assert Element(written, value).locator().where == normalize_where({key: value}, {})


@pytest.mark.parametrize(
    ("written", "field"),
    [
        ("AutomationId", "automation_id"),
        ("Name", "name"),
        ("ClassName", "class_name"),
        ("ControlType", "control_type"),
    ],
)
def test_builtin(written, field):
    assert Element(written, "Button").locator() == Locator(**{field: "Button"})
    assert written_name(field) == written


def test_declarations_keep_written_names_without_affecting_equality():
    locator = Element(["Name", "DataContext.Status"], ["OK", "Ready"]).locator()
    assert locator.written == (("name", "Name"), ("clr:DataContext.Status", "DataContext.Status"))
    assert locator == Locator(name="OK", where=(("clr:DataContext.Status", "Ready"),))
    assert Window("Name", "Orders").locator.written == (("name", "Name"),)


def test_other_uia():
    for name, value in [("HelpText", "a"), ("IsEnabled", True), ("RangeValueValue", 1.0)]:
        assert name in SUPPORTED
        assert Element(name, value).locator().where == normalize_where({name: value}, {})


def test_alias_is_resolved_later(monkeypatch):
    element = Element("Caption", "Hello")
    monkeypatch.setattr(
        runtime, "get_config", lambda: SimpleNamespace(property_aliases={"Caption": "HelpText"})
    )
    locator = element.locator()
    assert resolve_where(locator.where, "test", written=locator.written)[0].spec.name == "HelpText"


@pytest.mark.parametrize("name", ["AutomationID", "Classname", "AutomatonId", "IsEnable"])
def test_typos(name):
    with pytest.raises(InvalidLocatorError, match="did you mean"):
        Element(name, "x")


@pytest.mark.parametrize("name", ["DataContext.Status", "Content", "Names"])
def test_non_typos(name):
    Element(name, "x")


@pytest.mark.parametrize(
    "name",
    [
        "clr:Value",
        "type:Name",
        "(Grid)",
        "(Grid.)",
        "(.Row)",
        "(Grid.Row",
        "Grid.Row)",
        "(Grid..Row)",
        "(Grid.Row)extra",
    ],
)
def test_rejected_names(name):
    with pytest.raises(InvalidLocatorError):
        Element(name, "x")


@pytest.mark.parametrize(
    ("names", "values"),
    [
        ("Name", ["x"]),
        (["Name"], "x"),
        (["Name"], []),
        ([], []),
        (["Name", "Name"], ["a", "b"]),
        ("", "a"),
    ],
)
def test_shape(names, values):
    with pytest.raises(InvalidLocatorError):
        Element(names, values)


def test_composition():
    panel = Element("Name", "Panel")
    assert (
        panel.Button("Name", "OK").locator()
        == Button("Name", "OK", within=panel, depth=1).locator()
    )

    class Sample(Page):
        item = panel
        rows = Elements("Name", "row")

    bound = Sample(SimpleNamespace()).item
    assert bound.Button("Name", "OK").locator.name == "OK"
    collection = Sample(SimpleNamespace()).rows
    assert collection.filter("IsEnabled", True).locator.where == (("IsEnabled", True),)
    assert Window("Name", "Orders").locator == Window("Name", "Orders").locator
    assert Element(any_of=[("Name", "a"), (["Name", "HelpText"], ["b", "c"])]).locator().any_of
    assert Element("ControlType", "Group", has=Element("AutomationId", "Total")).locator().has
    with pytest.raises(InvalidLocatorError):
        Element(["Name", "Name"], ["x", "y"])
    with pytest.raises(InvalidLocatorError):
        Window("ControlType", "Button")


@pytest.mark.parametrize(
    ("key", "suggestion"),
    [
        ("type:Name@DataContext", "DataContext.ClrClassName"),
        ("type:FullName@DataContext", "DataContext.ClrFullClassName"),
        ("wpf:OrdinalNo", "WPFControlOrdinalNo"),
        ("wpf:AutomationId", "AutomationId"),
        ("clr:Name", "WPFControlName"),
    ],
)
def test_prefix_suggestions(key, suggestion):
    with pytest.raises(InvalidLocatorError, match=suggestion):
        Element(key, "x")


@pytest.mark.parametrize("key", ["field:X", "dp:X", "wpf:NameText"])
def test_prefix_without_bare_name(key):
    with pytest.raises(InvalidLocatorError, match="no bare name yet"):
        Element(key, "x")


@pytest.mark.parametrize(
    "alternatives",
    [
        [{"AutomationId": "S"}, {"Name": "x"}],
        [["AutomationId"], ["Name", "x"]],
        [("AutomationId", "S", "extra"), ("Name", "x")],
        "AutomationId",
    ],
)
def test_alternative_error_explains_shape(alternatives):
    with pytest.raises(TypeError, match=r"\(names, values\)"):
        Element(any_of=alternatives)


def test_alternative_may_be_a_two_item_list():
    pairs = [["AutomationId", "S"], (["Name", "HelpText"], ["a", "b"])]
    as_lists = Element(any_of=pairs).locator().any_of
    assert as_lists == Element(any_of=[tuple(pair) for pair in pairs]).locator().any_of
    assert len(as_lists) == 2


def declare(factory, *args, **kwargs):
    """Call a declaration with keywords the typed signatures (and the codemod) reject."""
    return factory(*args, **kwargs)


PANEL = Element("Name", "x")


@pytest.mark.parametrize(
    ("factory", "keywords", "removed"),
    [
        (Element, {"automation_id": "Save"}, "automation_id="),
        (Element, {"name": "Save"}, "name="),
        (Element, {"control_type": "Button"}, "control_type="),
        (Element, {"class_name": "Save"}, "class_name="),
        (Element, {"where": {"HelpText": "Save"}}, "where="),
        (Elements, {"name": "Save"}, "name="),
        (Button, {"automation_id": "Save"}, "automation_id="),
        (PANEL.Button, {"name": "OK"}, "name="),
        (PANEL.Elements, {"where": {"HelpText": "a"}}, "where="),
        (Window, {"title": "Orders"}, "title="),
        (Window, {"class_name": "Main"}, "class_name="),
        (Window, {"automation_id": "Main"}, "automation_id="),
        (Window, {"where": {"HelpText": "a"}}, "where="),
    ],
)
def test_removed_keywords_say_what_to_write(factory, keywords, removed):
    with pytest.raises(TypeError, match="takes property names and values as lists") as caught:
        declare(factory, **keywords)
    assert f"Details: {removed} was removed." in str(caught.value)


def test_removed_keyword_messages():
    with pytest.raises(TypeError) as caught:
        declare(Element, automation_id="Save")
    assert str(caught.value) == (
        'Element() takes property names and values as lists: Element("AutomationId", "Save").\n'
        "Details: automation_id= was removed."
    )
    with pytest.raises(TypeError) as caught:
        declare(Window, title="Orders")
    assert str(caught.value) == (
        'Window() takes property names and values as lists: Window("Name", "Orders").\n'
        "Details: title= was removed."
    )
    with pytest.raises(TypeError) as caught:
        declare(PANEL.Button, name="OK", automation_id="Ok")
    assert str(caught.value) == (
        'Button() takes property names and values as lists: parent.Button("Name", "OK").\n'
        "Details: name= and automation_id= were removed."
    )
    with pytest.raises(TypeError, match="unexpected keyword argument 'colour'"):
        declare(Element, "Name", "x", colour="red")


def test_removed_keyword_on_filter():
    class Sample(Page):
        rows = Elements("Name", "row")

    with pytest.raises(TypeError) as caught:
        declare(Sample(SimpleNamespace()).rows.filter, name="Green")
    assert str(caught.value) == (
        'filter() takes property names and values as lists: items.filter("Name", "Green").\n'
        "Details: name= was removed."
    )


# -- written names: description, serialization and aliases ---------------------------------------


def test_describe_uses_the_written_names_in_declaration_order():
    assert (
        Element(["AutomationId", "DataContext.Status"], ["Save", "Ready"]).locator().describe()
        == 'Element[AutomationId="Save", DataContext.Status="Ready"]'
    )
    assert (
        Element(["DataContext.Status", "AutomationId"], ["Ready", "Save"]).locator().describe()
        == 'Element[DataContext.Status="Ready", AutomationId="Save"]'
    )
    assert Button("Name", "OK").locator().describe("Button") == 'Button[Name="OK"]'
    window = Window(["Name", "ClassName"], ["Orders", "Dialog"], process="app.exe", index=1)
    assert window.locator.describe() == (
        'Window[Name="Orders", ClassName="Dialog", process="app.exe", index=1]'
    )


def test_the_control_type_names_the_link_instead_of_listing():
    locator = Element(["ControlType", "Name"], ["Button", "OK"]).locator()
    assert locator.describe() == 'Button[Name="OK"]'


def test_unwritten_properties_use_the_public_spelling():
    locator = Locator(
        control_type="Button",
        name="OK",
        where=(("clr:DataContext.Status", "Ready"), ("type:Name", "Row"), ("wpf:Ordinal", 2)),
    )
    assert locator.describe() == (
        'Button[Name="OK", DataContext.Status="Ready", ClrClassName="Row", WPFControlOrdinalNo=2]'
    )


def test_search_options_stay_inside_the_brackets():
    toolbar = Locator(control_type="Group", name="Toolbar")
    locator = Locator(
        control_type="Button",
        automation_id="Save",
        index=2,
        depth=1,
        tree="objects",
        within=toolbar,
    )
    assert locator.describe() == (
        'Button[AutomationId="Save", index=2, depth=1, tree=objects, within=Group[Name="Toolbar"]]'
    )
    assert locator.describe_link() == 'Button[AutomationId="Save", index=2, depth=1, tree=objects]'
    assert Locator(index=1).describe() == "Element[index=1]"


def test_written_names_survive_serialization():
    locator = Element(["DataContext.Status", "AutomationId"], ["Ready", "Save"]).locator()
    data = locator.to_dict()
    assert data["written"] == {
        "clr:DataContext.Status": "DataContext.Status",
        "automationId": "AutomationId",
    }
    restored = Locator.from_dict(data)
    assert restored.written == locator.written
    assert restored.describe() == locator.describe()
    assert "written" not in Locator(name="x").to_dict()
    window = Window(["Name", "ClassName"], ["Orders", "Dialog"]).locator
    assert window.to_dict()["written"] == {"title": "Name", "className": "ClassName"}
    assert WindowLocator.from_dict(window.to_dict()).written == window.written


@pytest.mark.parametrize("written", [["Name"], {"name": ""}, {"": "Name"}, {"name": 3}])
def test_serialized_written_names_are_validated(written):
    with pytest.raises(ValueError, match="written"):
        Locator.from_dict({"name": "x", "written": written})


def test_a_bare_name_is_an_alias_only_when_it_was_written(monkeypatch):
    monkeypatch.setattr(
        runtime, "get_config", lambda: SimpleNamespace(property_aliases={"Caption": "HelpText"})
    )
    written = Element("Caption", "x").locator()
    assert resolve_where(written.where, "t", written=written.written)[0].spec.name == "HelpText"
    restored = Locator.from_dict(written.to_dict())
    assert resolve_where(restored.where, "t", written=restored.written)[0].spec.name == "HelpText"
    internal = Locator(where=(("clr:Caption", "x"),))
    assert resolve_where(internal.where, "t")[0].key == "clr:Caption"
    dotted = Element("Caption.Text", "x").locator()
    assert resolve_where(dotted.where, "t", written=dotted.written)[0].key == "clr:Caption.Text"


def test_an_alias_can_name_a_managed_path(monkeypatch):
    monkeypatch.setattr(
        runtime,
        "get_config",
        lambda: SimpleNamespace(property_aliases={"OrderStatus": "clr:DataContext.Status"}),
    )
    locator = Element("OrderStatus", "Ready").locator()
    condition = resolve_where(locator.where, "t", written=locator.written)[0]
    assert condition.key == "clr:DataContext.Status"
    assert condition.alias == "OrderStatus"


def test_an_alias_in_an_any_of_alternative_resolves(monkeypatch):
    monkeypatch.setattr(
        runtime, "get_config", lambda: SimpleNamespace(property_aliases={"Caption": "HelpText"})
    )
    locator = Element("Name", "x", any_of=[("Caption", "a"), ("AutomationId", "b")]).locator()
    first = expand_alternatives(locator)[0]
    assert resolve_where(first.where, "t", written=first.written)[0].spec.name == "HelpText"
    assert first.describe_link() == 'Element[Name="x", Caption="a"]'


def test_a_filter_keeps_the_written_order():
    class Sample(Page):
        rows = Elements("Name", "row")

    narrowed = Sample(SimpleNamespace()).rows.filter(
        ["DataContext.Status", "AutomationId"], ["A", "b"]
    )
    assert narrowed.locator.describe() == (
        'Element[Name="row", DataContext.Status="A", AutomationId="b"]'
    )


def test_alias_targets_are_written_names(tmp_path):
    aliases = {
        "OrderStatus": "DataContext.Status",
        "Caption": "HelpText",
        "Kind": "ClrClassName",
        "Title": "Name",
        "Contents": "Value",
    }
    config = load_config(tmp_path, overrides={"property_aliases": aliases})
    assert config.property_aliases == {
        "OrderStatus": "clr:DataContext.Status",
        "Caption": "HelpText",
        "Kind": "type:Name",
        "Title": "Name",
        "Contents": "Value",
    }


def test_a_prefixed_alias_target_names_the_bare_equivalent(tmp_path):
    from wintestkit.errors import ConfigError

    with pytest.raises(ConfigError) as caught:
        load_config(
            tmp_path, overrides={"property_aliases": {"OrderStatus": "clr:DataContext.Status"}}
        )
    assert str(caught.value) == (
        "The setting property_aliases is invalid: 'OrderStatus' targets 'clr:DataContext.Status', "
        "which has a prefix. Use 'DataContext.Status' instead. Check the setting and try again."
    )
    with pytest.raises(ConfigError, match="Use 'ClrClassName' instead"):
        load_config(tmp_path, overrides={"property_aliases": {"Kind": "type:Name"}})


@pytest.mark.parametrize(
    "alias", ["HelpText", "ClrClassName", "WPFControlText", "Name", "ProcessId"]
)
def test_an_alias_cannot_shadow_a_uia_or_spy_name(tmp_path, alias):
    from wintestkit.errors import ConfigError

    with pytest.raises(ConfigError) as caught:
        load_config(tmp_path, overrides={"property_aliases": {alias: "ItemStatus"}})
    assert str(caught.value) == (
        f"The setting property_aliases is invalid: '{alias}' is a UI Automation or Spy property "
        "name and cannot be used as an alias. Check the setting and try again."
    )


class KindPage(Page):
    save = Button("AutomationId", "Save")
    rows = Elements("Name", "row")
    plain = Element(["ControlType", "Name"], ["Edit", "x"])


def test_a_bound_target_leads_with_its_element_kind():
    page = KindPage(SimpleNamespace())
    assert repr(page.save) == '<BoundButton KindPage.save Button[AutomationId="Save"]>'
    assert repr(KindPage.save) == '<Button KindPage.save Button[AutomationId="Save"]>'
    assert repr(page.rows) == '<BoundElements KindPage.rows Element[Name="row"]>'
    assert repr(page.plain) == '<BoundElement KindPage.plain Edit[Name="x"]>'


def test_find_child_locators_keep_the_written_names():
    from wintestkit.finders import to_locator

    locator = to_locator(["WPFControlName", "DataContext.Status"], ["save", "Ready"], depth=2)
    assert locator.written == (
        ("clr:Name", "WPFControlName"),
        ("clr:DataContext.Status", "DataContext.Status"),
    )
    assert locator.uia_form is not None
    assert locator.uia_form.written == (
        ("automation_id", "AutomationId"),
        ("clr:DataContext.Status", "DataContext.Status"),
    )
    assert locator.describe() == (
        'Element[WPFControlName="save", DataContext.Status="Ready", depth=2, tree=objects]'
    )
