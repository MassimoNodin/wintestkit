"""Phase 1 live query gate, against the owned .NET 10 fixture."""

import os
import re
import statistics
import subprocess
import time
from dataclasses import replace

import pytest
from live_dotnet import live_dotnet_root
from test_inspector_owned_integration import FIXTURE, PAYLOAD, _control

from wintestkit import runtime
from wintestkit.app import App
from wintestkit.config import load_config
from wintestkit.engine.actions import click
from wintestkit.engine.locator import Locator, WindowLocator
from wintestkit.engine.properties import resolve_where
from wintestkit.engine.resolve import Scope, resolve, resolve_all
from wintestkit.engine.wpf_query import translate
from wintestkit.errors import (
    ActionError,
    AmbiguousElementError,
    ElementNotFoundError,
    InspectorError,
    InspectorUnavailableError,
    InvalidLocatorError,
)
from wintestkit.inspector.handouts import owner_of
from wintestkit.inspector.models import Scope as WireScope
from wintestkit.inspector.probe import identify
from wintestkit.uia import win32

pytestmark = pytest.mark.skipif(
    os.name != "nt" or os.environ.get("WTK_INSPECTOR_REAL") != "1",
    reason="requires explicitly enabled owned Windows fixture",
)


@pytest.fixture
def owned(tmp_path, monkeypatch, request):
    runtime.reset()
    monkeypatch.syspath_prepend(str(PAYLOAD))
    env = os.environ.copy()
    env["DOTNET_ROOT_X64"] = live_dotnet_root()
    env["DOTNET_MULTILEVEL_LOOKUP"] = "0"
    target = subprocess.Popen(
        [str(FIXTURE / "WinTestKit.Fixture.exe")]
        + (
            ["--scenario", "openLarge"]
            if "large" in request.node.name
            else ["--scenario", "openVirtualItems"]
            if "virtual_items" in request.node.name
            else ["--scenario", "openSliding"]
            if "sliding" in request.node.name
            else ["--scenario", "openPopup"]
            if "popup" in request.node.name
            else []
        ),
        cwd=FIXTURE,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        until = time.monotonic() + 30
        while True:
            assert target.poll() is None
            try:
                facts = identify(target.pid)
                if facts.wpf_loaded and len(win32.top_level_windows({target.pid})) >= (
                    2 if "large" in request.node.name else 1
                ):
                    _control(target.pid)
                    break
            except (OSError, InspectorUnavailableError):
                pass
            assert time.monotonic() < until
            time.sleep(0.1)
        yield Scope(App.attach(pid=target.pid)), tmp_path
    finally:
        runtime.reset()
        if target.poll() is None:
            target.terminate()
        target.wait(timeout=5)


def config(path, mode):
    return load_config(path, {"inspector.enabled": True, "inspector.attach": "on-demand"})


def test_virtual_items_realization(owned):
    from wintestkit.inspector.models import ItemMatch

    scope, path = owned
    with runtime.config_scope(config(path, "agent")):
        deadline = time.monotonic() + 10
        while True:
            windows = [
                window
                for window in scope.app.top_level_windows()
                if window.automation_id == "VirtualItemsWindow"
            ]
            if windows:
                break
            assert time.monotonic() < deadline
            time.sleep(0.1)
        root = windows[0]
        client = runtime.managed_client_for(
            root.process_id, deadline=deadline, target_hwnd=root.native_window_handle
        )
        rid, hwnd = runtime.managed_element_identity(root)
        mapping = client.resolve(rid, hwnd, deadline=deadline)
        assert mapping.object_ref is not None
        for automation_id in ("VirtualItemsList", "VirtualItemsGrid"):
            locator = Locator(automation_id=automation_id)
            constraints = resolve_where(locator.where, locator.describe_link(), locator.taken())
            wire = replace(
                translate(locator, constraints, mapping.object_ref),
                scope=WireScope("object", mapping.object_ref),
            )
            container = client.query_find(
                wire, timeout_ms=2000, deadline=time.monotonic() + 5
            ).match
            result = client.act_realize_item(
                container,
                ItemMatch("index", index=4999),
                max_items=5000,
                timeout_ms=2000,
                deadline=time.monotonic() + 5,
            )
            state = client.state_get(result.handle, timeout_ms=2000, deadline=time.monotonic() + 5)
            assert state.bounds is not None and state.bounds.width > 0 and state.bounds.height > 0
            assert not state.offscreen


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_backend_parity(owned, backend, monkeypatch):
    from wintestkit.expect import expect
    from wintestkit.model import Element, Elements, Page

    scope, path = owned

    class FixturePage(Page):
        button = Element("AutomationId", "FancyAutomationId")
        effect = Element("AutomationId", "ActionEffect")
        missing = Element("AutomationId", "NeverAppears")
        duplicates = Elements("AutomationId", "Duplicate")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        cases = [
            Locator(automation_id="FancyAutomationId"),
            Locator(name="Fancy action", control_type="Button"),
            Locator(class_name="Button", automation_id="FancyAutomationId"),
            Locator(control_type="Button", automation_id="FancyAutomationId"),
            Locator(automation_id=re.compile("^FancyAutomationId$")),
            Locator(automation_id="NestedButton", within=Locator(automation_id="ParityGroup")),
        ]
        if backend == "auto":
            cases.append(Locator(automation_id="FancyAutomationId", where=(("clr:Tag", "fancy"),)))
        cases.extend(
            [
                Locator(automation_id=re.compile("Fancy(?=AutomationId)"), class_name="Button"),
                Locator(automation_id="FancyAutomationId", where=(("Name", "Fancy action"),)),
                Locator(automation_id="FancyAutomationId", where=(("IsEnabled", True),)),
                Locator(automation_id="FancyAutomationId", depth=20),
            ]
        )
        for locator in cases:
            assert len(resolve_all(scope, locator)) == 1
        assert len(resolve_all(scope, Locator(automation_id="Duplicate"))) == 2
        assert resolve(scope, Locator(automation_id="Duplicate", index=1)).name == "Duplicate"
        assert not resolve_all(scope, Locator(automation_id="NeverAppears"))
        with pytest.raises(AmbiguousElementError):
            resolve(scope, Locator(automation_id="Duplicate"))
        for state in ("attached", "visible", "enabled", "stable"):
            page.button.wait_for(state, timeout=5)
        for state in ("detached", "hidden"):
            page.missing.wait_for(state, timeout=5)
        expect(page.button, timeout=5).to_exist()
        expect(page.button, timeout=5).to_be_visible()
        expect(page.button, timeout=5).to_be_enabled()
        expect(page.button, timeout=5).not_.to_be_disabled()
        expect(page.missing, timeout=5).not_.to_exist()
        expect(page.duplicates, timeout=5).to_have_count(2)
        expect(page.button, timeout=5).to_have_text("Fancy action")
        expect(page.button, timeout=5).to_contain_text("Fancy")
        target = resolve(scope, Locator(automation_id="FancyAutomationId"))
        if backend == "auto":
            monkeypatch.setattr(
                target, "as_uia", lambda: pytest.fail("pattern action mapped to UIA")
            )
        assert click(target) == "invoke"
        expect(page.effect, timeout=5).to_have_text("Clicked 1")


def test_default_backend_and_mouse_input(owned):
    from wintestkit.controls import Button, Text
    from wintestkit.expect import expect
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        button = Button("AutomationId", "FancyAutomationId")
        effect = Text("AutomationId", "ActionEffect")

    records = []
    remove = runtime.add_step_listener(records.append)
    try:
        with runtime.config_scope(load_config(path)):
            page = FixturePage(scope.app)
            page.button.click()
            expect(page.effect, timeout=5).to_have_text("Clicked 1")
        record = next(record for record in records if record.action == "click")
        assert record.backend == "wpf"
        assert record.args["mode"] == "mouse"
        assert record.args["strategy"] == "mouse"
    finally:
        remove()


def test_positioned_and_modified_mouse_actions(owned):
    from wintestkit.controls import Button, ListBox, Text
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        button = Button("AutomationId", "FancyAutomationId")
        effect = Text("AutomationId", "ActionEffect")
        pointer = Element("AutomationId", "ParityPointer")
        pointer_effect = Element("AutomationId", "ParityInteractionEffect")
        rows = ListBox("AutomationId", "ParityList")

    records = []
    remove = runtime.add_step_listener(records.append)
    try:
        with runtime.config_scope(load_config(path)):
            page = FixturePage(scope.app)
            page.button.click(x=5, y=5)
            expect(page.effect, timeout=5).to_have_text("Clicked 1")
            page.button.click(modifiers="Ctrl")
            expect(page.effect, timeout=5).to_have_text("Clicked 2")
            page.pointer.double_click(x=10, y=5, modifiers="Shift")
            expect(page.pointer_effect, timeout=5).to_have_text("Double clicked")
            page.rows.scroll(-3)
            page.rows.scroll(3)
        clicks = [record for record in records if record.action == "click"]
        assert clicks[0].args["x"] == 5 and clicks[0].args["strategy"] == "mouse"
        assert clicks[1].args["modifiers"] == "Ctrl"
        assert [record.action for record in records].count("scroll") == 2
    finally:
        remove()


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase3_typed_button_click(owned, backend, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import Button, Text
    from wintestkit.expect import expect
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        button = Button("AutomationId", "FancyAutomationId")
        effect = Text("AutomationId", "ActionEffect")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        if backend == "auto":
            monkeypatch.setattr(
                WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
            )
        assert page.button.click() is None
        expect(page.effect, timeout=5).to_have_text("Clicked 1")


def test_phase2_duplicate_order_matches(owned):
    from wintestkit.backends.element import uia_of

    scope, path = owned
    results = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            matches = resolve_all(scope, Locator(automation_id="Duplicate"))
            results.append([uia_of(element).runtime_id for element in matches])
    assert len(results[0]) == 2
    assert results[0] == results[1]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_existing_expectations_and_input(owned, backend, mode, monkeypatch):
    from wintestkit.controls import TextBox
    from wintestkit.expect import expect
    from wintestkit.model import Element, Elements, Page

    scope, path = owned

    class FixturePage(Page):
        button = Element("AutomationId", "FancyAutomationId")
        source = TextBox("AutomationId", "BindingSource")
        duplicates = Elements("AutomationId", "Duplicate")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        expect(page.button, timeout=5).not_.to_be_hidden()
        expect(page.button, timeout=5).not_.to_have_text("wrong")
        expect(page.button, timeout=5).not_.to_contain_text("wrong")
        expect(page.button, timeout=5).to_have_property("IsEnabled", True)
        expect(page.button, timeout=5).not_.to_have_property("Name", "wrong")
        expect(page.duplicates, timeout=5).not_.to_have_count(3)
        expect(page.source, timeout=5).to_have_value("source")
        expect(page.source, timeout=5).not_.to_have_value("wrong")
        from wintestkit.backends.element import WpfElement

        with monkeypatch.context() as guard:
            if backend == "auto":
                guard.setattr(
                    WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                )
            page.source.type("parity")
            expect(page.source, timeout=5).to_have_value("parity")
            page.source.clear()
        expect(page.source, timeout=5).to_have_value("")


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_typed_selection_parity(owned, backend, mode, monkeypatch):
    from wintestkit.controls import CheckBox, ComboBox, ListBox, RadioButton
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        checkbox = CheckBox("AutomationId", "ParityCheck")
        radio = RadioButton("AutomationId", "ParityRadio")
        combo = ComboBox("AutomationId", "ParityCombo")
        listing = ListBox("AutomationId", "ParityList")
        expander = Element("AutomationId", "ParityExpander")
        expanded_content = Element("AutomationId", "ParityExpandedContent")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        from wintestkit.backends.element import WpfElement

        with monkeypatch.context() as guard:
            if backend == "auto":
                guard.setattr(
                    WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                )
            page.checkbox.check()
            expect(page.checkbox, timeout=5).to_be_checked()
            page.checkbox.uncheck()
            expect(page.checkbox, timeout=5).not_.to_be_checked()
            page.checkbox.toggle()
            expect(page.checkbox, timeout=5).to_be_checked()
            page.radio.select()
            expect(page.radio, timeout=5).to_be_selected()
        for selection, expected in (
            ("Alpha", "Alpha"),
            (re.compile("^Beta$"), "Beta"),
            (2, "Gamma"),
        ):
            page.combo.select(selection)
            assert page.combo.selected == expected
        for selection, expected in (("Beta", "Beta"), (0, "Alpha")):
            page.listing.select(selection)
            assert page.listing.selected_items() == [expected]
        with monkeypatch.context() as guard:
            if backend == "auto":
                guard.setattr(
                    WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                )
            page.expander.expand()
            expect(page.expanded_content, timeout=5).to_be_visible()
            page.expander.collapse()
            expect(page.expanded_content, timeout=5).not_.to_be_visible()


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase3_typed_selection(owned, backend, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import ComboBox, ListBox, ListItem, TabControl, Text, TreeView
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        combo = ComboBox("AutomationId", "ParityCombo")
        listing = ListBox("AutomationId", "ParityList")
        item = ListItem(["Name", "ControlType"], ["Beta", "ListItem"], within=listing)
        tree = TreeView("AutomationId", "ParityTree")
        tabs = TabControl("AutomationId", "ParityTabs")
        effect = Text("AutomationId", "ActionEffect")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        if backend == "auto":
            monkeypatch.setattr(
                WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
            )
        assert page.combo.items() == ["Alpha", "Beta", "Gamma"]
        assert page.listing.items() == ["Alpha", "Beta", "Gamma"]
        assert page.effect.text == "Ready"
        for item, expected in (("Alpha", "Alpha"), (re.compile("^Beta$"), "Beta"), (2, "Gamma")):
            page.combo.select(item)
            assert page.combo.selected == expected
        for item, expected in (("Beta", "Beta"), (0, "Alpha")):
            page.listing.select(item)
            assert page.listing.selected_items() == [expected]
        assert page.item.select() is None
        assert page.item.is_selected()
        page.tree.select("Tree Alpha")
        assert page.tree.selected_items() == ["Tree Alpha"]
        page.tabs.select("Tab Beta")
        assert page.tabs.selected_items() == ["Tab Beta"]


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_column_only_grid_mouse_selection(owned, backend, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import DataGrid
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        grid = DataGrid("AutomationId", "ParityColumnOnlyGrid")

    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode="mouse")):
        if backend == "auto":
            monkeypatch.setattr(
                WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
            )
        page = FixturePage(scope.app)
        page.grid.select("Column Beta")
        assert page.grid.selected_items() == ["Column Beta"]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_item_not_found_messages_match(owned, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import ComboBox, DataGrid, ListBox, TabControl, TreeView
    from wintestkit.errors import ElementNotFoundError
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        combo = ComboBox("AutomationId", "ParityCombo")
        listing = ListBox("AutomationId", "ParityList")
        grid = DataGrid("AutomationId", "ParityGrid")
        tree = TreeView("AutomationId", "ParityTree")
        tabs = TabControl("AutomationId", "ParityTabs")

    page = FixturePage(scope.app)
    messages = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):  # noqa: SIM117
            with monkeypatch.context() as guard:
                if backend == "auto":
                    guard.setattr(
                        WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                    )
                errors = []
                for control in (page.combo, page.listing, page.grid, page.tree, page.tabs):
                    with pytest.raises(ElementNotFoundError) as error:
                        control.select("Absent", timeout=5)
                    errors.append(re.sub(r"[0-9.]+s", "<time>", str(error.value)))
                messages.append(errors)
    assert messages[0] == messages[1]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
@pytest.mark.parametrize("control_id", ["VirtualItemsList", "VirtualItemsGrid"])
def test_phase3_virtual_items_selection(owned, backend, mode, control_id, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import DataGrid, ListBox
    from wintestkit.model import Page, Window

    scope, path = owned
    scope = Scope(scope.app, WindowLocator(automation_id="VirtualItemsWindow"))

    class FixturePage(Page):
        window = Window("AutomationId", "VirtualItemsWindow")
        listing = ListBox("AutomationId", "VirtualItemsList")
        grid = DataGrid("AutomationId", "VirtualItemsGrid")

    page = FixturePage(scope.app)
    control = page.listing if control_id == "VirtualItemsList" else page.grid
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):  # noqa: SIM117
        with monkeypatch.context() as guard:
            if backend == "auto":
                guard.setattr(
                    WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                )
            times = []
            for _ in range(3):
                control.select(0, timeout=10)
                start = time.monotonic()
                control.select("Item 4999", timeout=10)
                times.append(time.monotonic() - start)
                from wintestkit.engine import waits

                assert waits.wait_until(
                    lambda: control.selected_items() or None, 2, description="item selection"
                ) == ["Item 4999"]
                items = resolve_all(
                    scope,
                    Locator(
                        name="Item 4999",
                        control_type="ListItem" if control_id == "VirtualItemsList" else "DataItem",
                        within=Locator(automation_id=control_id),
                    ),
                )
                assert any(item.rect is not None and not item.is_offscreen for item in items)
                from wintestkit.engine.actions import ensure_visible

                ensure_visible(items[0])
                assert not items[0].as_live().is_offscreen
            print(f"{backend} {mode} {control_id}: median {statistics.median(times):.3f}s")


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_keyboard_menu_pointer_and_grid_parity(owned, backend, mode, monkeypatch):
    from wintestkit.controls import DataGrid, TextBox
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        source = TextBox("AutomationId", "BindingSource")
        menu = Element("AutomationId", "ParityMenu")
        menu_item = Element("AutomationId", "ParityMenuItem")
        context_item = Element("AutomationId", "ParityContextItem")
        pointer = Element("AutomationId", "ParityPointer")
        effect = Element("AutomationId", "ParityInteractionEffect")
        grid = DataGrid("AutomationId", "ParityGrid")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        page.source.focus()
        page.source.press("Ctrl+A Backspace h e l l o")
        expect(page.source, timeout=5).to_have_value("hello")
        page.menu.click()
        page.menu_item.click()
        expect(page.effect, timeout=5).to_have_text("Menu clicked")
        from wintestkit.backends import WpfElement

        with monkeypatch.context() as guard:
            if backend == "auto":
                guard.setattr(
                    WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                )
            page.menu.hover()  # Move away so MouseEnter fires on the pointer target.
            page.pointer.hover()
            expect(page.effect, timeout=5).to_have_text("Hovered")
            page.pointer.double_click()
            expect(page.effect, timeout=5).to_have_text("Double clicked")
            page.pointer.right_click()
        page.context_item.click()
        expect(page.effect, timeout=5).to_have_text("Context clicked")
        assert "First" in page.grid.row(0).text
        assert page.grid.cell(0, 0).text == "First"
        assert page.grid.cell(1, 1).text == "Two"


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_typed_failed_expectations_match(owned, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import (
        Button,
        CheckBox,
        ComboBox,
        DataGrid,
        ListBox,
        ListItem,
        RadioButton,
        TabControl,
        Text,
        TextBox,
        TreeView,
    )
    from wintestkit.expect import expect
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        button = Button("AutomationId", "FancyAutomationId")
        source = TextBox("AutomationId", "BindingSource")
        checkbox = CheckBox("AutomationId", "ParityCheck")
        radio = RadioButton("AutomationId", "ParityRadio")
        combo = ComboBox("AutomationId", "ParityCombo")
        listing = ListBox("AutomationId", "ParityList")
        item = ListItem(["Name", "ControlType"], ["Beta", "ListItem"], within=listing)
        grid = DataGrid("AutomationId", "ParityGrid")
        tree = TreeView("AutomationId", "ParityTree")
        tabs = TabControl("AutomationId", "ParityTabs")
        text = Text("AutomationId", "ActionEffect")

    page = FixturePage(scope.app)
    messages = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
            resolve(scope, Locator(automation_id="FixtureControl"))
            with monkeypatch.context() as guard:
                if backend == "auto":
                    guard.setattr(
                        WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                    )
                errors = []
                for name in (
                    "button",
                    "source",
                    "checkbox",
                    "radio",
                    "combo",
                    "listing",
                    "item",
                    "grid",
                    "tree",
                    "tabs",
                    "text",
                ):
                    with pytest.raises(AssertionError) as error:
                        expect(getattr(page, name), timeout=0.2).to_be_disabled()
                    errors.append(re.sub(r"after [0-9.]+s", "after <time>", str(error.value)))
                messages.append(errors)
    assert messages[0] == messages[1]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_grid_access_parity(owned, mode):
    from wintestkit.controls import DataGrid
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        grid = DataGrid("AutomationId", "ParityGrid")

    page = FixturePage(scope.app)
    results = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
            results.append(
                (
                    page.grid.row_count(),
                    page.grid.column_count(),
                    page.grid.row(0).text,
                    page.grid.cell(0, 0).text,
                    page.grid.cell(1, 1).text,
                    page.grid.find_row("Name", "Second").text,
                )
            )
    assert results[0] == results[1]
    assert results[0][0:2] == (2, 2)
    assert "First" in results[0][2]
    assert results[0][3:5] == ("First", "Two")
    assert "Second" in results[0][5]


def test_phase2_error_diagnostics_match(owned):
    from wintestkit.errors import LocatorError

    scope, path = owned
    locators = [
        Locator(automation_id="NeverAppears"),
        Locator(name="Never appears"),
        Locator(automation_id="Duplicate"),
        Locator(name="Duplicate", control_type="Button"),
        Locator(automation_id="Duplicate", index=10),
        Locator(name="Duplicate", control_type="Button", index=10),
        Locator(automation_id="NestedButton", within=Locator(automation_id="NeverAppears")),
        Locator(automation_id="NestedButton", within=Locator(name="Never appears")),
    ]
    messages = []
    for backend in ("uia", "auto"):
        results = []
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            for locator in locators:
                with pytest.raises(LocatorError) as error:
                    resolve(scope, locator)
                results.append((type(error.value), str(error.value)))
        messages.append(results)
    assert messages[0] == messages[1]


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_predicates_backend_parity(owned, backend):
    scope, path = owned
    predicates = [
        ("type:FullName", "WinTestKit.Fixture.FixtureControl"),
        ("clr:DataContext.Customer.Address.City", "Sydney"),
        ("field:PublicField", "public field"),
        ("dp:WinTestKit.Fixture|WinTestKit.Fixture.FixtureControl::DefaultValue", "default"),
        ("clr:CoercedValue", 10),
        ("IsEnabled", True),
        ("Name", re.compile("fixture control", re.IGNORECASE)),
        ("Name", re.compile("^Fixture control$", re.MULTILINE)),
        ("Name", re.compile("Fixture.*control", re.DOTALL)),
        ("Name", re.compile("Fixture(?= control)")),
    ]
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        for key, value in predicates:
            locator = Locator(automation_id="FixtureControl", where=((key, value),))
            if backend == "uia" and ":" in key:
                with pytest.raises(InvalidLocatorError, match="backend: auto"):
                    resolve_all(scope, locator)
                continue
            assert len(resolve_all(scope, locator)) == 1, key


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_popup_backend_parity(owned, backend):
    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        assert resolve(scope, Locator(automation_id="PopupContent")).name == "Popup content"


def test_auto_backend_smoke(owned):
    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        assert (
            resolve(scope, Locator(automation_id="FixtureControl")).automation_id
            == "FixtureControl"
        )
        assert (
            resolve(
                scope, Locator(automation_id="FancyAutomationId", where=(("clr:Tag", "fancy"),))
            ).automation_id
            == "FancyAutomationId"
        )
        assert (
            resolve(
                scope,
                Locator(automation_id="NestedButton", within=Locator(automation_id="ParityGroup")),
            ).automation_id
            == "NestedButton"
        )
        peerless = resolve(
            scope, Locator(where=(("type:Is", "WinTestKit.Fixture.PeerlessMarker"),))
        )
        assert peerless.runtime_id.startswith("wpf:")
        assert click(resolve(scope, Locator(automation_id="FancyAutomationId"))) == "invoke"


def test_parity_and_features(owned):
    scope, path = owned
    where = (("type:FullName", "WinTestKit.Fixture.FixtureControl"),)
    cases = [
        Locator(automation_id="FixtureControl", where=where),
        Locator(automation_id="FixtureControl", name="Fixture control", where=where),
        Locator(name="Fixture control", where=where),
        Locator(automation_id="FixtureControl", class_name="Button", where=where),
        Locator(automation_id="FixtureControl", control_type="Button", where=where),
        Locator(automation_id=re.compile("^Fixture"), where=where),
        Locator(automation_id="FixtureControl", where=(("clr:LocalValue", "local"),)),
        Locator(automation_id="FixtureControl", where=(("clr:DefaultValue", "default"),)),
        Locator(automation_id="FixtureControl", where=(("clr:Overridden", "fixture"),)),
        Locator(
            automation_id="FixtureControl",
            where=(("clr:DataContext.Customer.Address.City", "Sydney"),),
        ),
        Locator(
            automation_id="FixtureControl", where=(("clr:DataContext.Label", re.compile("^fix")),)
        ),
        Locator(automation_id="FixtureControl", where=(("field:PublicField", "public field"),)),
        Locator(
            automation_id="FixtureControl",
            where=(
                (
                    "dp:WinTestKit.Fixture|WinTestKit.Fixture.FixtureControl::DefaultValue",
                    "default",
                ),
            ),
        ),
        Locator(automation_id="FancyAutomationId", where=(("clr:Tag", "fancy"),)),
        Locator(
            automation_id="Duplicate", where=(("type:FullName", "System.Windows.Controls.Button"),)
        ),
        Locator(
            automation_id="Duplicate",
            index=1,
            where=(("type:FullName", "System.Windows.Controls.Button"),),
        ),
        Locator(
            automation_id="NestedButton",
            where=(("clr:Tag", "nested"),),
            within=Locator(automation_id="ParityGroup"),
        ),
    ]
    for locator in cases:
        with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
            found = (
                [resolve(scope, locator)]
                if locator.index is not None
                else resolve_all(scope, locator)
            )
            assert found
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        fancy = resolve(
            scope,
            Locator(
                automation_id="FancyAutomationId",
                where=(("type:Is", "System.Windows.Controls.Button"),),
            ),
        )
        assert fancy.automation_id == "FancyAutomationId"
        assert not resolve_all(
            scope, Locator(automation_id="FancyXName", where=(("clr:Tag", "fancy"),))
        )
        assert resolve_all(
            scope, Locator(where=(("type:Is", "WinTestKit.Fixture.PeerlessMarker"),))
        )
        assert click(fancy) == "invoke"
        assert resolve(scope, Locator(automation_id="ActionEffect")).name == "Clicked 1"
        assert click(fancy, mode="pattern") == "invoke"
        assert resolve(scope, Locator(automation_id="ActionEffect")).name == "Clicked 2"


def test_hit_test_button_real(owned):
    from wintestkit.backends import WpfElement

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        target = resolve(
            scope,
            Locator(
                automation_id="FancyAutomationId",
                where=(("type:Is", "WinTestKit.Fixture.FancyButton"),),
            ),
        )
        assert isinstance(target, WpfElement)
        state = target.client.state_get(target.ref, timeout_ms=2000, deadline=time.monotonic() + 5)
        assert state.bounds is not None and state.window_handle is not None
        bounds = state.bounds
        hit = target.client.hit_test(
            state.window_handle,
            bounds.x + bounds.width / 2,
            bounds.y + bounds.height / 2,
            timeout_ms=2000,
            deadline=time.monotonic() + 5,
        )
        assert hit is not None
        hit = hit.handle
        assert (
            target.client.state_get(hit, timeout_ms=2000, deadline=time.monotonic() + 5).handle
            == hit
        )
        pending = [target.ref]
        found = False
        while pending:
            current = pending.pop()
            if current == hit:
                found = True
                break
            page = target.client.children(
                current.object_id, current.generation, "visual", deadline=time.monotonic() + 5
            )
            assert page.complete
            pending.extend(node.object_ref for node in page.items)
        assert found


def test_hit_test_peerless_real(owned):
    from wintestkit.backends import WpfElement

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        target = resolve(
            scope, Locator(where=(("type:Is", "WinTestKit.Fixture.PeerlessClickTarget"),))
        )
        assert isinstance(target, WpfElement)
        state = target.client.state_get(target.ref, timeout_ms=2000, deadline=time.monotonic() + 5)
        assert state.bounds is not None and state.window_handle is not None
        bounds = state.bounds
        hit = target.client.hit_test(
            state.window_handle,
            bounds.x + bounds.width / 2,
            bounds.y + bounds.height / 2,
            timeout_ms=2000,
            include_path=True,
            deadline=time.monotonic() + 5,
        )
        assert hit is not None
        assert hit.path is not None and hit.path[-1].object_ref == target.ref
        hit = hit.handle
        assert hit == target.ref
        assert (
            target.client.state_get(hit, timeout_ms=2000, deadline=time.monotonic() + 5).handle
            == target.ref
        )


def test_hit_test_context_menu_real(owned):
    from wintestkit.backends import WpfElement
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        pointer = Element("AutomationId", "ParityPointer")

    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        FixturePage(scope.app).pointer.right_click()
        target = resolve(scope, Locator(automation_id="ParityContextItem"))
        assert isinstance(target, WpfElement)
        state = target.client.state_get(target.ref, timeout_ms=2000, deadline=time.monotonic() + 5)
        assert state.bounds is not None and state.window_handle is not None
        bounds = state.bounds
        hit = target.client.hit_test(
            state.window_handle,
            bounds.x + bounds.width / 2,
            bounds.y + bounds.height / 2,
            timeout_ms=2000,
            deadline=time.monotonic() + 5,
            include_path=True,
        )
        assert hit is not None and hit.path
        assert hit.path[-1].object_ref == hit.handle
        assert any(node.object_ref == target.ref for node in hit.path)


def test_popup_parity(owned):
    scope, path = owned
    locator = Locator(
        automation_id="PopupContent", where=(("type:FullName", "System.Windows.Controls.Button"),)
    )
    with runtime.config_scope(config(path, "agent")):
        assert resolve_all(scope, locator)


def test_large_latency(owned):
    scope, path = owned
    with runtime.config_scope(config(path, "agent")):
        root = next(w for w in scope.app.top_level_windows() if w.automation_id == "LargeWindow")
        client = runtime.managed_client_for(
            root.process_id, deadline=time.monotonic() + 10, target_hwnd=root.native_window_handle
        )
        rid, hwnd = runtime.managed_element_identity(root)
        mapping = client.resolve(rid, hwnd, deadline=time.monotonic() + 10)
        assert mapping.object_ref is not None
        checks = []
        for label, target in (("unique", "Large1499"), ("missing", "NotPresent")):
            locator = Locator(
                automation_id=target, where=(("type:FullName", "WinTestKit.Fixture.LargeButton"),)
            )
            constraints = resolve_where(locator.where, locator.describe_link(), locator.taken())
            wire = replace(
                translate(locator, constraints, mapping.object_ref),
                scope=WireScope("object", mapping.object_ref),
            )
            samples = []
            outcomes = []
            for _ in range(30):
                start = time.perf_counter()
                try:
                    result = client.query_find(wire, timeout_ms=2000, deadline=time.monotonic() + 5)
                    elapsed = (time.perf_counter() - start) * 1000
                    outcomes.append("match")
                    owner = owner_of(result.match)
                    assert owner is not None
                    owner.detach()
                    client.release([(result.match.object_id, 1)], deadline=time.monotonic() + 2)
                except InspectorError as error:
                    elapsed = (time.perf_counter() - start) * 1000
                    outcomes.append(error.code)
                samples.append(elapsed)
            median = statistics.median(samples)
            p95 = sorted(samples)[28]
            print(
                f"QUERY_FIND {label} median={median:.2f}ms p95={p95:.2f}ms outcomes={outcomes}",
                flush=True,
            )
            checks.append((median, set(outcomes), label))
        owner = owner_of(mapping.object_ref)
        assert owner is not None
        owner.detach()
        client.release([(mapping.object_ref.object_id, 1)], deadline=time.monotonic() + 2)
        for median, outcomes, label in checks:
            assert outcomes == ({"match"} if label == "unique" else {"notFound"})
            assert median <= 100


def test_large_wpf_query_has_no_uia_candidate_cap(owned):
    scope, path = owned
    large = WindowLocator(automation_id="LargeWindow")
    shared = Locator(
        control_type="Button",
        where=(("type:FullName", "WinTestKit.Fixture.LargeButton"),),
        window=large,
    )
    unique = replace(shared, where=(*shared.where, ("clr:Key", "Large 1499")))
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        assert resolve(scope, unique).automation_id == "Large1499"
        with pytest.raises(AmbiguousElementError):
            resolve(scope, shared)


def test_large_mapping_latency(owned):
    scope, path = owned
    locator = Locator(automation_id="Large100", window=WindowLocator(automation_id="LargeWindow"))
    root = next(w for w in scope.app.top_level_windows() if w.automation_id == "LargeWindow")
    assert win32.raise_window(root.native_window_handle)
    samples = []
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        for _ in range(10):
            start = time.perf_counter()
            element = resolve(scope, locator)
            assert not element.is_offscreen
            assert element.as_uia().runtime_id == element.runtime_id
            samples.append((time.perf_counter() - start) * 1000)
    print(
        f"WPF_RESOLVE_AS_UIA median={statistics.median(samples):.2f}ms p95={sorted(samples)[-1]:.2f}ms samples={samples}",
        flush=True,
    )


def test_auto_backend_waits_for_delayed_appearance(owned, monkeypatch):
    import ctypes
    import json
    import threading

    from wintestkit.expect import expect
    from wintestkit.inspector.client import InspectorClient
    from wintestkit.inspector.pipe import WindowsPipe, _api
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        dynamic = Element("AutomationId", "Dynamic73")

    page = FixturePage(scope.app)
    calls = []
    original = InspectorClient.wait_until

    def recorded(self, condition, *, timeout_ms, deadline):
        calls.append(condition.kind)
        return original(self, condition, timeout_ms=timeout_ms, deadline=deadline)

    monkeypatch.setattr(InspectorClient, "wait_until", recorded)

    def appear():
        time.sleep(0.5)
        handle = _api().CreateFileW(
            rf"\\.\pipe\WinTestKit.Fixture.{scope.app.pids[0]}",
            0xC0000000,
            0,
            None,
            3,
            0x40000000,
            None,
        )
        assert handle != ctypes.c_void_p(-1).value
        pipe = WindowsPipe(handle)
        try:
            deadline = time.monotonic() + 2
            pipe.write(
                json.dumps({"cmd": "scenario", "name": "addDynamic", "value": 73}).encode() + b"\n",
                deadline,
            )
            while pipe.read_exact(1, deadline) != b"\n":
                pass
        finally:
            pipe.close()

    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        resolve(scope, Locator(automation_id="FixtureControl"))
        thread = threading.Thread(target=appear)
        thread.start()
        page.dynamic.wait_for("attached", timeout=10)
        thread.join()
        expect(page.dynamic, timeout=5).to_exist()
        expect(page.dynamic, timeout=5).to_be_enabled()
        assert "exists" in calls and "enabled" in calls


def test_auto_expect_missing_message_matches_uia(owned):
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        missing = Element("AutomationId", "NeverAppears")

    page = FixturePage(scope.app)
    messages = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            resolve(scope, Locator(automation_id="FixtureControl"))
            with pytest.raises(AssertionError) as error:
                expect(page.missing, timeout=2).to_exist()
            messages.append(str(error.value))
    assert messages[0] == messages[1]

    from wintestkit.errors import LocatorError

    diagnostics = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            with pytest.raises(LocatorError) as error:
                page.missing.wait_for("attached", timeout=2)
            diagnostics.append(str(error.value))
    assert diagnostics[0] == diagnostics[1]


@pytest.mark.parametrize("method", ["to_exist", "to_be_visible"])
def test_negated_expect_present_message_matches_uia(owned, method):
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        present = Element("AutomationId", "FixtureControl")

    page = FixturePage(scope.app)
    messages = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            resolve(scope, Locator(automation_id="FixtureControl"))
            with pytest.raises(AssertionError) as error:
                getattr(expect(page.present, timeout=1).not_, method)()
            messages.append(str(error.value))
    assert messages[0] == messages[1]


@pytest.mark.parametrize(
    ("target", "method", "args", "truth"),
    [
        ("button", "to_exist", (), True),
        ("missing", "to_exist", (), False),
        ("button", "to_be_visible", (), True),
        ("missing", "to_be_visible", (), False),
        ("button", "to_be_hidden", (), False),
        ("missing", "to_be_hidden", (), True),
        ("button", "to_be_enabled", (), True),
        ("disabled", "to_be_enabled", (), False),
        ("button", "to_be_disabled", (), False),
        ("disabled", "to_be_disabled", (), True),
        ("checkbox", "to_be_checked", (), False),
        ("checkbox", "to_be_checked", (), True),
        ("radio", "to_be_selected", (), False),
        ("radio", "to_be_selected", (), True),
        ("button", "to_have_text", ("Fancy action",), True),
        ("button", "to_have_text", ("wrong",), False),
        ("button", "to_contain_text", ("Fancy",), True),
        ("button", "to_contain_text", ("wrong",), False),
        ("source", "to_have_value", ("source",), True),
        ("source", "to_have_value", ("wrong",), False),
        ("button", "to_have_property", ("IsEnabled", True), True),
        ("button", "to_have_property", ("IsEnabled", False), False),
        ("duplicates", "to_have_count", (2,), True),
        ("duplicates", "to_have_count", (3,), False),
    ],
)
def test_phase2_expect_matrix_messages_match(owned, target, method, args, truth):
    from wintestkit.expect import expect
    from wintestkit.model import Element, Elements, Page

    scope, path = owned

    class FixturePage(Page):
        button = Element("AutomationId", "FancyAutomationId")
        missing = Element("AutomationId", "NeverAppears")
        disabled = Element("AutomationId", "ParityDisabled")
        checkbox = Element("AutomationId", "ParityCheck")
        radio = Element("AutomationId", "ParityRadio")
        source = Element("AutomationId", "BindingSource")
        duplicates = Elements("AutomationId", "Duplicate")

    page = FixturePage(scope.app)
    if truth and target in ("checkbox", "radio"):
        with runtime.config_scope(replace(config(path, "agent"), backend="uia")):
            click(resolve(scope, getattr(page, target).locator))
    messages = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            resolve(scope, Locator(automation_id="FixtureControl"))
            for negate in (False, True):
                assertion = expect(getattr(page, target), timeout=0.5)
                if negate:
                    assertion = assertion.not_
                call = getattr(assertion, method)
                if truth != negate:
                    call(*args)
                else:
                    with pytest.raises(AssertionError) as error:
                        call(*args)
                    messages.append(re.sub(r"after [0-9.]+s", "after <time>", str(error.value)))
    assert messages[0] == messages[1]


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_phase2_predicate_edges(owned, backend):
    scope, path = owned
    matches = [
        ("clr:CoercedValue", 10),
        ("clr:IsEnabled", True),
        ("clr:Flags", 3),
        ("clr:Flags", "One, Two"),
        ("clr:DataContext.Customer.Address.City", "Sydney"),
        ("Name", re.compile("fixture CONTROL", re.IGNORECASE)),
        ("Name", re.compile("^fixture control$", re.IGNORECASE)),
    ]
    misses = [
        ("clr:NoSuchMember", "anything"),
        ("clr:DataContext.Customer.NoSuchMember", "anything"),
        ("Name", re.compile("^control", re.IGNORECASE)),
    ]
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        for key, value in matches:
            if backend == "uia" and ":" in key:
                with pytest.raises(InvalidLocatorError, match="backend: auto"):
                    resolve_all(
                        scope, Locator(automation_id="FixtureControl", where=((key, value),))
                    )
                continue
            assert (
                len(
                    resolve_all(
                        scope, Locator(automation_id="FixtureControl", where=((key, value),))
                    )
                )
                == 1
            )
        for key, value in misses:
            if backend == "uia" and ":" in key:
                with pytest.raises(InvalidLocatorError, match="backend: auto"):
                    resolve_all(
                        scope, Locator(automation_id="FixtureControl", where=((key, value),))
                    )
                continue
            assert not resolve_all(
                scope, Locator(automation_id="FixtureControl", where=((key, value),))
            )
        if backend == "auto":
            throwing = Locator(automation_id="FixtureControl", where=(("clr:Throwing", "x"),))
            assert not resolve_all(scope, throwing)
            with pytest.raises(ElementNotFoundError, match="exception"):
                resolve(scope, throwing)


def _fixture_scenario(pid, name, value):
    import ctypes
    import json

    from wintestkit.inspector.pipe import WindowsPipe, _api

    pipe_name = rf"\\.\pipe\WinTestKit.Fixture.{pid}"
    api = _api()
    give_up = time.monotonic() + 5
    while True:
        handle = api.CreateFileW(pipe_name, 0xC0000000, 0, None, 3, 0x40000000, None)
        if handle != ctypes.c_void_p(-1).value or time.monotonic() >= give_up:
            break
        if ctypes.get_last_error() == 231:  # ERROR_PIPE_BUSY
            api.WaitNamedPipeW(pipe_name, 100)
        else:
            time.sleep(0.05)
    assert handle != ctypes.c_void_p(-1).value
    pipe = WindowsPipe(handle)
    try:
        deadline = time.monotonic() + 2
        pipe.write(
            json.dumps({"cmd": "scenario", "name": name, "value": value}).encode() + b"\n", deadline
        )
        line = bytearray()
        while not line.endswith(b"\n"):
            line.extend(pipe.read_exact(1, deadline))
        assert json.loads(line) == {"ok": True}
    finally:
        pipe.close()


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_disabled_action_messages_match(owned, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.controls import Button
    from wintestkit.errors import WaitTimeoutError
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        disabled = Button("AutomationId", "ParityDisabled")

    page = FixturePage(scope.app)
    messages = []
    for backend in ("uia", "auto"):
        strict = replace(
            config(path, "agent"), backend=backend, input_mode=mode, actionability="strict"
        )
        with runtime.config_scope(strict):  # noqa: SIM117
            with monkeypatch.context() as guard:
                if backend == "auto":
                    guard.setattr(
                        WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                    )
                with pytest.raises(WaitTimeoutError) as error:
                    page.disabled.click(timeout=2.0)
                messages.append(re.sub(r"[0-9.]+s", "<time>", str(error.value)))
    assert messages[0] == messages[1]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_exists_actionability_fails_at_once_on_a_disabled_button(owned, mode):
    from wintestkit.controls import Button
    from wintestkit.errors import ActionError
    from wintestkit.model import Page

    scope, path = owned

    class FixturePage(Page):
        disabled = Button("AutomationId", "ParityDisabled")

    page = FixturePage(scope.app)
    with runtime.config_scope(
        replace(config(path, "agent"), input_mode=mode, actionability="exists")
    ):
        started = time.monotonic()
        with pytest.raises(ActionError, match="is disabled; actions no longer wait for enabled"):
            page.disabled.click(timeout=10.0)
        assert time.monotonic() - started < 5.0


def test_sliding_drop_down_entry_is_waited_for_then_clicked_once(owned):
    """The top entry of a drop-down that slides open shows last: strict waits for it, exists not."""
    from wintestkit import expect
    from wintestkit.controls import Button, Text
    from wintestkit.errors import ActionError
    from wintestkit.finders import find_child
    from wintestkit.model import Page, Window

    scope, path = owned

    class SlidingPage(Page):
        window = Window("AutomationId", "SlidingWindow")
        opener = Button("AutomationId", "SlideOpener")
        result = Text("AutomationId", "SlideResult")

    page = SlidingPage(scope.app)
    top = find_child(
        scope.app, ["ClrClassName", "WPFControlText"], ["ListBoxItem", "Top choice"], 20
    )
    base = replace(config(path, "agent"), input_mode="mouse")
    with runtime.config_scope(replace(base, actionability="exists")):
        page.opener.click()  # the list slides down for 3 s; the top entry shows in the last 0.7 s
        with pytest.raises(ActionError, match="has no visible area"):
            top.click()
        expect(page.result).to_have_text("Nothing chosen")
    with runtime.config_scope(base):
        assert runtime.get_config().actionability == "strict"
        page.opener.click()  # slides again from the top
        started = time.monotonic()
        top.click()
        waited = time.monotonic() - started
        expect(page.result).to_have_text("Chose Top choice")
    assert 1.5 < waited < 10.0  # it waited for the slide instead of failing or clicking early


def test_phase2_disabled_waits_match(owned):
    from wintestkit.errors import WaitTimeoutError
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        disabled = Element("AutomationId", "ParityDisabled")

    page = FixturePage(scope.app)
    messages = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            resolve(scope, Locator(automation_id="FixtureControl"))
            with pytest.raises(WaitTimeoutError) as error:
                page.disabled.wait_for("enabled", timeout=0.5)
            messages.append(re.sub(r"[0-9.]+s", "<time>", str(error.value)))
            _fixture_scenario(scope.app.pids[0], "enableDelayed", 500)
            page.disabled.wait_for("enabled", timeout=5)
            _fixture_scenario(scope.app.pids[0], "enableDelayed", 60000)
            time.sleep(0.1)
    assert messages[0] == messages[1]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_readonly_typing_parity(owned, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        field = Element("AutomationId", "ParityReadOnly")

    page = FixturePage(scope.app)
    outcomes = []
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):  # noqa: SIM117
            with monkeypatch.context() as guard:
                if backend == "auto":
                    guard.setattr(
                        WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                    )
                records = []
                remove = runtime.add_step_listener(records.append)
                try:
                    try:
                        page.field.type("changed", keys=mode == "mouse", timeout=5)
                        outcome = ("success", records[-1].args.get("strategy"))
                    except Exception as error:
                        outcome = (type(error).__name__, str(error))
                finally:
                    remove()
                outcomes.append((outcome, page.field.text))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][1] == "read only"


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_password_parity_and_redaction(owned, mode, monkeypatch, caplog):
    import logging

    from wintestkit.backends.element import WpfElement
    from wintestkit.model import Element, Page

    scope, path = owned
    secret = "ParitySecret987"

    class FixturePage(Page):
        password = Element("AutomationId", "PasswordBox")

    page = FixturePage(scope.app)
    outcomes = []
    caplog.set_level(logging.DEBUG)
    for backend in ("uia", "auto"):
        with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):  # noqa: SIM117
            with monkeypatch.context() as guard:
                if backend == "auto":
                    guard.setattr(
                        WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                    )
                records = []
                remove = runtime.add_step_listener(records.append)
                try:
                    page.password.type(secret, keys=mode == "mouse", timeout=5)
                    results = []
                    for getter in (lambda: page.password.text, lambda: page.password.value):
                        try:
                            results.append(("value", getter()))
                        except Exception as error:
                            assert secret not in str(error)
                            results.append((type(error).__name__, str(error)))
                    page.password.clear(timeout=5)
                finally:
                    remove()
                assert secret not in repr([record.args for record in records])
                assert secret not in repr(results)
                outcomes.append(results)
    assert secret not in caplog.text
    assert outcomes[0] == outcomes[1]


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_phase3_hidden_actions_parity(owned, mode, monkeypatch):
    from wintestkit.backends.element import WpfElement
    from wintestkit.errors import WtkError
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        hidden = Element("AutomationId", "ParityHiddenInput")

    page = FixturePage(scope.app)
    outcomes = []
    for backend in ("uia", "auto"):
        strict = replace(
            config(path, "agent"), backend=backend, input_mode=mode, actionability="strict"
        )
        with runtime.config_scope(strict):  # noqa: SIM117
            with monkeypatch.context() as guard:
                if backend == "auto":
                    guard.setattr(
                        WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
                    )
                errors = []
                for action in (
                    lambda: page.hidden.click(timeout=2),
                    lambda: page.hidden.type("Contoso", timeout=2),
                ):
                    start = time.monotonic()
                    with pytest.raises(WtkError) as error:
                        action()
                    assert time.monotonic() - start < 5
                    errors.append(
                        (
                            type(error.value).__name__,
                            re.sub(r"[0-9.]+s", "<time>", str(error.value)),
                        )
                    )
                outcomes.append(errors)
    for action in range(2):
        assert outcomes[0][action][0] == "ElementNotFoundError", "UIA omits collapsed descendants"
        assert outcomes[1][action][0] == "WaitTimeoutError"
        assert "to be visible" in outcomes[1][action][1]
    assert "Contoso" not in repr(outcomes)


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
def test_peerless_mouse_click(owned, monkeypatch, mode):
    from wintestkit.backends import WpfElement

    scope, path = owned
    locator = Locator(where=(("type:Is", "WinTestKit.Fixture.PeerlessClickTarget"),))
    with (
        runtime.config_scope(replace(config(path, "agent"), backend="uia")),
        pytest.raises(InvalidLocatorError, match="backend: auto"),
    ):
        resolve_all(scope, locator)
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        target = resolve(scope, locator)
        assert target.runtime_id.startswith("wpf:")
        monkeypatch.setattr(
            WpfElement, "as_uia", lambda self: pytest.fail("unexpected UIA mapping")
        )
        if mode == "pattern":
            from wintestkit.errors import UIAError

            with pytest.raises(UIAError, match="supported_patterns: unavailable"):
                click(target, mode=mode)
            return
        assert click(target, mode=mode) == "mouse"
        assert (
            resolve(scope, Locator(automation_id="ParityInteractionEffect")).name
            == "Peerless clicked"
        )


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_partly_scrolled_mouse_parity(owned, backend, mode):
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        button = Element("AutomationId", "ParityClippedButton")
        effect = Element("AutomationId", "ActionEffect")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        page.button.click(mode=mode)
        expect(page.effect, timeout=5).to_have_text("Clipped clicked")


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_background_window_mouse_and_keyboard(owned, backend):
    from wintestkit.controls import TextBox
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        button = Element("AutomationId", "FancyAutomationId")
        effect = Element("AutomationId", "ActionEffect")
        source = TextBox("AutomationId", "BindingSource")

    page = FixturePage(scope.app)
    # A native top-level window avoids creating multiple Tcl interpreters in one run.
    hwnd = win32.CreateWindowExW(
        0,
        "STATIC",
        "WinTestKit foreground helper",
        0x10CF0000,
        100,
        100,
        200,
        100,
        None,
        None,
        None,
        None,
    )
    assert hwnd
    try:
        with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
            assert win32.bring_to_foreground(hwnd)
            assert win32.GetForegroundWindow() == hwnd
            page.button.click(mode="mouse")
            expect(page.effect, timeout=5).to_have_text("Clicked 1")
            assert win32.bring_to_foreground(hwnd)
            assert win32.GetForegroundWindow() == hwnd
            page.source.focus()
            page.source.press("Ctrl+A Backspace h i")
            expect(page.source, timeout=5).to_have_value("hi")
    finally:
        win32.DestroyWindow(hwnd)


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_busy_dispatcher_state_and_wait(owned, backend):
    from wintestkit.engine.waits import wait_until

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        target = resolve(scope, Locator(automation_id="FixtureControl"))
        pid = target.process_id
        for attempt in range(2):
            _fixture_scenario(pid, "sleepDispatcher", 0)
            deadline = time.monotonic() + 2
            while _control(pid).get("dispatcher.sleeping", 0) < attempt + 1:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            if attempt == 0:
                assert target.is_enabled
            else:
                assert wait_until(lambda: target.is_enabled, 3, description="enabled")


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_ensure_visible_scrolled(owned, backend, mode):
    from wintestkit.engine.actions import _in_view, ensure_visible

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        target = resolve(scope, Locator(automation_id="RichText"))
        # WPF's UIA provider reports this clipped descendant as on-screen.
        assert target.as_live().is_offscreen == (backend == "auto")
        ensure_visible(target)
        assert not target.as_live().is_offscreen
        if backend == "uia":
            assert _in_view(target.as_live())


@pytest.mark.parametrize("mode", ["pattern", "mouse"])
@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_ensure_visible_virtual_items_cached(owned, backend, mode):
    from wintestkit.engine import waits
    from wintestkit.engine.actions import ensure_visible

    scope, path = owned
    waits.wait_until(
        lambda: any(w.automation_id == "VirtualItemsWindow" for w in scope.app.top_level_windows()),
        10,
        description="virtual items window",
    )
    scope = Scope(scope.app, WindowLocator(automation_id="VirtualItemsWindow"))
    with runtime.config_scope(replace(config(path, "agent"), backend=backend, input_mode=mode)):
        items = resolve_all(
            scope,
            Locator(control_type="ListItem", within=Locator(automation_id="VirtualItemsList")),
        )
        offscreen = [item for item in items if item.as_live().is_offscreen]
        assert offscreen, f"No off-screen cached item among {len(items)} realized items"
        target = offscreen[0]
        ensure_visible(target)
        assert not target.as_live().is_offscreen


def test_xname_lookup_probe(owned):
    from wintestkit.engine.suggest import suggest_locator
    from wintestkit.finders import find_child, to_locator
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        by_id = Element("AutomationId", "OnlyXName")
        by_name = Element("WPFControlName", "OnlyXName")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        target = resolve(scope, Locator(where=(("clr:Name", "OnlyXName"),)))
        suggestion = suggest_locator(target, scope.app)
        print("XNAME SUGGESTION", suggestion.strategy, suggestion.code)
        cases = [
            ("Element automation_id", lambda: page.by_id.resolve(timeout=2)),
            ("Element clr:Name", lambda: page.by_name.resolve(timeout=2)),
            ("to_locator", lambda: resolve(scope, to_locator("WPFControlName", "OnlyXName"))),
            (
                "find_child",
                lambda: find_child(page, "WPFControlName", "OnlyXName", 20).resolve(timeout=2),
            ),
            ("Spy suggestion", lambda: resolve(scope, suggestion.locator)),
        ]
        assert suggestion.strategy == "x_name"
        for label, operation in cases:
            start = time.monotonic()
            found = operation()
            assert found.same_as(target), label
            print(f"XNAME {label}: {time.monotonic() - start:.3f}s success")


def test_peerless_name_and_not_found_hint(owned):
    from wintestkit.errors import ElementNotFoundError
    from wintestkit.finders import to_locator

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        named = resolve(scope, Locator(automation_id="PeerlessMarkerName"))
        assert resolve(scope, to_locator("WPFControlName", "PeerlessMarkerName")).same_as(named)
        with pytest.raises(ElementNotFoundError) as error:
            resolve(scope, Locator(automation_id="PeerlessMarkerNamu"))
        assert (
            'did you mean Element("AutomationId", "PeerlessMarkerName")'
            in error.value.diagnostic.format()
        )


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_finders_find_helpers(owned, backend):
    from wintestkit.expect import expect
    from wintestkit.finders import find_all_children, find_child
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        effect = Element("AutomationId", "ActionEffect")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        resolve(scope, Locator(automation_id="FancyAutomationId"))
        assert find_child(page, "AutomationId", "FancyAutomationId", 20).exists(timeout=5)
        if backend == "auto":
            assert find_child(
                page,
                ["AutomationId", "ClrFullClassName"],
                ["FancyAutomationId", re.compile(r"^.*Button$")],
                20,
            ).exists(timeout=5)
        assert not find_child(page, "AutomationId", "NestedButton", 1).exists(timeout=5)
        assert find_child(page, "AutomationId", "NestedButton", 20).exists(timeout=5)
        assert len(find_all_children(page, "AutomationId", "Duplicate", 20)) == 2
        find_child(page, "AutomationId", "FancyAutomationId", 20).click()
        expect(page.effect, timeout=5).to_have_text("Clicked 1")


def test_managed_property_reads_real(owned):
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        fancy = Element("AutomationId", "FancyAutomationId")
        peerless = Element("ClrInstanceOf", "WinTestKit.Fixture.PeerlessMarker")

    page = FixturePage(scope.app)
    with runtime.config_scope(config(path, "agent")):
        assert page.fancy.get("clr:DataContext.Label") == "fixture"
        assert page.peerless.get("type:FullName") == "WinTestKit.Fixture.PeerlessMarker"
        expect(page.fancy, timeout=5).to_have_property("clr:DataContext.Label", re.compile("fix"))
        page.peerless.wait_for_property("type:FullName", re.compile("PeerlessMarker"), timeout=5)


def _runtime_ids(matches):
    from wintestkit.backends.element import uia_of

    return [uia_of(element).runtime_id for element in matches]


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_any_of_resolves_through_either_alternative(owned, backend):
    scope, path = owned
    fancy = Locator(automation_id="FancyAutomationId")
    missing = Locator(automation_id="NoSuchAutomationId")
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        expected = _runtime_ids([resolve(scope, fancy)])
        for alternatives in ((fancy, missing), (missing, fancy)):
            locator = Locator(any_of=alternatives)
            assert _runtime_ids([resolve(scope, locator)]) == expected


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_any_of_ambiguity_across_alternatives(owned, backend):
    scope, path = owned
    locator = Locator(
        any_of=(Locator(automation_id="FancyAutomationId"), Locator(automation_id="ParityGroup"))
    )
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        assert len(resolve_all(scope, locator)) == 2
        with pytest.raises(AmbiguousElementError):
            resolve(scope, locator)
        picked = _runtime_ids([resolve(scope, replace(locator, index=0))])
        assert picked == _runtime_ids([resolve(scope, Locator(automation_id="FancyAutomationId"))])


@pytest.mark.parametrize("backend", ["uia", "auto"])
def test_has_picks_the_group_containing_the_nested_button(owned, backend):
    scope, path = owned
    nested = Locator(automation_id="NestedButton")
    with runtime.config_scope(replace(config(path, "agent"), backend=backend)):
        parity = _runtime_ids([resolve(scope, Locator(automation_id="ParityGroup"))])
        groups = Locator(control_type="Group", has=nested)
        assert set(parity) <= set(_runtime_ids(resolve_all(scope, groups)))
        unique = Locator(automation_id="ParityGroup", has=nested)
        assert _runtime_ids([resolve(scope, unique)]) == parity
        wrong = Locator(automation_id="ParityGroup", has=Locator(automation_id="Duplicate"))
        with pytest.raises(ElementNotFoundError, match="none contains"):
            resolve(scope, wrong)


def _main_window_page(scope):
    from wintestkit.controls import TextBox
    from wintestkit.model import Page, Window

    class MainWindowPage(Page):
        window = Window()
        source = TextBox("AutomationId", "BindingSource")

    return MainWindowPage(scope.app)


def test_window_press_and_type_reach_the_focused_control(owned):
    from wintestkit.expect import expect

    scope, path = owned
    page = _main_window_page(scope)
    with runtime.config_scope(config(path, "agent")):
        page.window.activate()
        assert page.window.is_active()
        page.source.focus()
        page.source.press("Ctrl+A Backspace")
        page.window.type("abc")
        expect(page.source, timeout=5).to_have_value("abc")
        page.window.press("Backspace")
        expect(page.source, timeout=5).to_have_value("ab")


def test_keyboard_module_sends_to_the_app_foreground_window(owned):
    from wintestkit import keyboard
    from wintestkit.expect import expect

    scope, path = owned
    page = _main_window_page(scope)
    runtime.set_current_app(scope.app)
    with runtime.config_scope(config(path, "agent")):
        page.window.activate()
        page.source.focus()
        page.source.press("Ctrl+A Backspace")
        keyboard.type("xyz")
        expect(page.source, timeout=5).to_have_value("xyz")
        with keyboard.hold("Shift"):
            keyboard.press("Home")


def test_window_move_resize_and_rect(owned):
    scope, path = owned
    page = _main_window_page(scope)
    with runtime.config_scope(config(path, "agent")):
        page.window.restore()
        page.window.move(60, 70)
        page.window.resize(900, 650)
        deadline = time.monotonic() + 5
        while page.window.rect.width != 900 and time.monotonic() < deadline:
            time.sleep(0.05)
        rect = page.window.rect
        assert (rect.width, rect.height) == (900, 650)
        assert (rect.left, rect.top) == (60, 70)
        page.window.maximize()
        with pytest.raises(ActionError, match=r"Call restore\(\) first"):
            page.window.move(0, 0)
        page.window.restore()


def test_window_node_and_root_rect_match_uia_when_maximized(owned):
    scope, path = owned
    page = _main_window_page(scope)
    with runtime.config_scope(config(path, "agent")):
        page.window.maximize()
        try:
            node = scope.app.WPFObject("HwndSource: MainWindow", "WinTestKit WPF Fixture")
            root = node.WPFObject("MainWindow", "WinTestKit WPF Fixture")
            with runtime.config_scope(replace(config(path, "agent"), backend="uia")):
                expected = page.window.rect
            assert node.rect == expected
            assert root.rect == expected
        finally:
            page.window.restore()


def test_peerless_agent_parent_real(owned):
    from wintestkit.backends import WpfElement

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        target = resolve(
            scope, Locator(where=(("type:Is", "WinTestKit.Fixture.PeerlessClickTarget"),))
        )
        assert isinstance(target, WpfElement)
        parent = target.parent()
        assert isinstance(parent, WpfElement)
        assert parent.ref != target.ref
        assert parent.state().handle == parent.ref


def test_live_getter_error_message(owned):
    from wintestkit.backends import WpfElement
    from wintestkit.inspector.paths import PathSegment

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="auto")):
        target = resolve(
            scope,
            Locator(
                automation_id="FixtureControl",
                where=(("type:Is", "WinTestKit.Fixture.FixtureControl"),),
            ),
        )
        assert isinstance(target, WpfElement)
        values, _ = target.client.read(
            target.ref.object_id,
            target.ref.generation,
            [[PathSegment("property", "Throwing")]],
            deadline=time.monotonic() + 5,
        )
        value = values[0].value
        assert value.status == "exception"
        assert value.error_message == "fixture exception"
        print("Live getter message:", value.error_message)


def test_every_wheel_click_scrolls_large_content_one_step(owned):
    """WPF scrolls one step for a wheel event, however many clicks the event stands for."""
    from wintestkit.engine import actions, waits
    from wintestkit.uia import input, patterns
    from wintestkit.uia.constants import TreeScope

    scope, path = owned
    with runtime.config_scope(replace(config(path, "agent"), backend="uia")):
        window = waits.wait_until(
            lambda: next((w for w in scope.app.top_level_windows() if w.name == "Large"), None),
            10,
            description="the large window",
        ).as_live()
        viewer = next(
            child
            for child in window.find_all(TreeScope.Children)
            if patterns.has_pattern(child, "Scroll")
        )

        def scrolled(clicks: int) -> float:
            """How far these clicks scroll, once the content stands still.

            The pointer comes from outside the window, where WPF used to drop the first click.
            """
            input.move_mouse(3, 3)
            time.sleep(0.2)
            before = patterns.scroll_percent(viewer)[1]
            actions.scroll(viewer, clicks)
            readings = [before]

            def rest() -> bool | None:
                readings.append(patterns.scroll_percent(viewer)[1])
                return True if readings[-1] != before and readings[-1] == readings[-2] else None

            waits.wait_until(rest, 5, description="the scroll")
            return readings[-1] - before

        step = scrolled(-1)
        assert step > 0
        assert scrolled(-4) == pytest.approx(4 * step)
        assert scrolled(2) == pytest.approx(-2 * step)


def test_a_scrolled_out_button_is_clicked_over_ui_automation(owned):
    """WPF reports the button as on screen, so the click used to land on what is there."""
    from wintestkit.engine import actions
    from wintestkit.expect import expect
    from wintestkit.model import Element, Page

    scope, path = owned

    class FixturePage(Page):
        button = Element("AutomationId", "FancyAutomationId")
        effect = Element("AutomationId", "ActionEffect")
        last = Element("AutomationId", "RichText")

    page = FixturePage(scope.app)
    with runtime.config_scope(replace(config(path, "agent"), backend="uia")):
        page.last.scroll_into_view()
        button = page.button.resolve()
        assert not button.is_offscreen and not actions._in_view(button)
        page.button.click(mode="mouse")
        assert actions._in_view(button)
        expect(page.effect, timeout=5).to_have_text("Clicked 1")
