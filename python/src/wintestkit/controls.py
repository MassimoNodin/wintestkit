"""Typed elements: ``Button``, ``TextBox``, ``ComboBox`` ... and the bound classes behind them.

Declare them exactly like ``Element`` (same locator options). Each binds to a class that offers
only the actions and reads that apply to the control, so autocomplete and the type checker reject
the rest, and each checks after resolving that the matched element really is that kind of control
(by UIA patterns, never by adding a ``control_type`` filter to the search).

Define your own for a custom control by subclassing ``BoundControl`` and ``Element``::

    class BoundDatePicker(BoundControl):
        required_patterns = ("Value",)

        def pick(self, date: datetime.date, *, timeout: float | None = None) -> None:
            with self.step("pick", {"date": date.isoformat()}):
                self.perform(timeout, lambda el: actions.type_text(el, date.isoformat()))

    class DatePicker(Element[BoundDatePicker]):
        pass
"""

# The typed controls assemble the model's private action mixins.
# pyright: reportPrivateUsage=false

from __future__ import annotations

import contextlib
import datetime
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace

from wintestkit import runtime
from wintestkit.backends.element import TargetElement, WpfElement
from wintestkit.engine import actions, navigate, widgets
from wintestkit.engine.locator import Locator
from wintestkit.errors import ActionError, ElementTypeError, InvalidLocatorError, LocatorError
from wintestkit.model import (
    BoundControl,
    Element,
    _Checkable,
    _Clickable,
    _Expandable,
    _GridControl,
    _MultiSelecting,
    _Selecting,
    _TextEntry,
    _Valued,
)
from wintestkit.uia import patterns

__all__ = [
    "BoundButton",
    "BoundCheckBox",
    "BoundComboBox",
    "BoundContextMenu",
    "BoundDataGrid",
    "BoundDatePicker",
    "BoundExpander",
    "BoundHyperlink",
    "BoundListBox",
    "BoundListItem",
    "BoundMenu",
    "BoundProgressBar",
    "BoundRadioButton",
    "BoundScrollBar",
    "BoundSlider",
    "BoundStatusBar",
    "BoundTabControl",
    "BoundText",
    "BoundTextBox",
    "BoundToggleButton",
    "BoundToolBar",
    "BoundTreeView",
    "Button",
    "CheckBox",
    "ComboBox",
    "ContextMenu",
    "DataGrid",
    "DatePicker",
    "Expander",
    "Hyperlink",
    "ListBox",
    "ListItem",
    "Menu",
    "ProgressBar",
    "RadioButton",
    "ScrollBar",
    "Slider",
    "StatusBar",
    "TabControl",
    "Text",
    "TextBox",
    "ToggleButton",
    "ToolBar",
    "TreeView",
]


# -- bound classes --------------------------------------------------------------------------------


class BoundButton(_Clickable):
    """A push, toggle or split button: ``click``, ``double_click``, ``right_click``."""

    required_patterns = ("Invoke|Toggle|ExpandCollapse",)


class BoundTextBox(_TextEntry):
    """An editable text control: ``type``, ``clear``, ``press``, ``value`` and ``text``."""

    required_patterns = ("Value|Text",)


class BoundCheckBox(_Clickable, _Checkable):
    """A check box: ``check``, ``uncheck``, ``toggle``, ``is_checked`` and ``click``."""

    required_patterns = ("Toggle",)

    def toggle(
        self, *, timeout: float | None = None, mode: actions.InputMode | None = None
    ) -> None:
        __tracebackhide__ = True
        with self.step("toggle"):
            self.perform(
                timeout,
                lambda el: actions.toggle(el, mode=actions.input_mode(mode), timeout=timeout),
            )


class BoundRadioButton(_Clickable):
    """A radio button: ``select``, ``is_selected`` and ``click``."""

    required_patterns = ("SelectionItem",)

    def select(self, *, timeout: float | None = None) -> None:
        __tracebackhide__ = True
        with self.step("select"):
            self.perform(timeout, actions.select_self)

    def is_selected(self) -> bool:
        __tracebackhide__ = True
        return actions.is_selected(self.resolve())


class BoundListItem(_Clickable):
    """A selectable list or navigation item: ``select``, ``is_selected`` and ``click``."""

    required_patterns = ("SelectionItem",)

    def select(self, *, timeout: float | None = None) -> None:
        __tracebackhide__ = True
        with self.step("select"):
            self.perform(timeout, actions.select_self)

    def is_selected(self) -> bool:
        __tracebackhide__ = True
        return actions.is_selected(self.resolve())


class _Choice(_Selecting):
    @property
    def selected(self) -> str | None:
        """The name of the selected item, or ``None`` when nothing is selected."""
        __tracebackhide__ = True
        chosen = self.selected_items()
        return chosen[0] if chosen else None


class _Listed(_Choice):
    def items(self) -> list[str]:
        """Names of the items currently realized (a virtualized list yields only those)."""
        __tracebackhide__ = True
        return actions.listed_item_names(self.resolve())


class BoundComboBox(_Valued, _Expandable, _Choice):
    """A combo box: ``select``, ``selected``, ``selected_items``, ``items``, ``expand``,
    ``collapse`` and ``value``."""

    required_patterns = ("ExpandCollapse", "Selection")

    @property
    def value(self) -> str:
        """The text of its edit part, or the selected item when it can't be typed in."""
        __tracebackhide__ = True
        return self._read(actions.combo_value)

    def check_type(self, element: TargetElement) -> None:
        __tracebackhide__ = True
        try:
            super().check_type(element)
        except ElementTypeError:
            # The combo box of Windows Forms opens and holds a value, but has no Selection pattern.
            if element.control_type != "ComboBox" or not patterns.has_pattern(
                element, "ExpandCollapse"
            ):
                raise

    def _choose(self, element: TargetElement, item: str | int | re.Pattern[str]) -> None:
        __tracebackhide__ = True
        if isinstance(element, WpfElement):
            actions.select_in_combo(element, item, mode=runtime.get_config().input_mode)
        else:
            actions.select_in_combo(element, item)

    def items(self) -> list[str]:
        """Names of all items: expands the combo box, reads them and collapses it again."""
        __tracebackhide__ = True
        return actions.combo_item_names(self.resolve())


class BoundListBox(_MultiSelecting, _Listed):
    """A list: ``select`` (one item or several), ``deselect``, ``clear_selection``, ``selected``,
    ``selected_items`` and ``items``."""

    required_patterns = ("Selection",)


class BoundDataGrid(_GridControl, _MultiSelecting):
    """A data grid: ``row``, ``cell``, ``row_count``, ``column_count``, ``find_row``, ``select``
    (rows by index, one or several), ``deselect``, ``clear_selection`` and ``selected_items``."""

    required_patterns = ("Grid",)


class BoundTreeView(_Choice):
    """A tree: ``select``, ``selected``, ``selected_items``, ``items``, ``expand`` and ``collapse``.

    ``select``, ``expand``, ``collapse`` and ``items`` also take a path through the tree, such as
    ``"Root|Child A|Leaf 1"`` (or a list of names or compiled regexes): every ancestor is expanded
    on the way. ``separator`` changes the character that splits a string path.
    """

    accepted_control_types = ("Tree",)

    def select(
        self,
        items: str | int | re.Pattern[str] | Sequence[navigate.Segment],
        *,
        timeout: float | None = None,
        separator: str = navigate.DEFAULT_SEPARATOR,
    ) -> None:
        __tracebackhide__ = True
        if isinstance(items, int | re.Pattern) or (
            isinstance(items, str) and not navigate.is_path(items, separator)
        ):
            super().select(items, timeout=timeout)
            return
        segments = navigate.split_path(items, separator)
        mode = runtime.get_config().input_mode
        budget = self._timeout(timeout)
        with self.step("select", {"item": navigate.path_text(items, separator)}):
            self.perform(
                timeout,
                lambda el: navigate.select_tree_path(el, segments, mode=mode, timeout=budget),
            )

    def expand(
        self,
        path: navigate.PathSpec,
        *,
        timeout: float | None = None,
        separator: str = navigate.DEFAULT_SEPARATOR,
    ) -> None:
        """Expand the node at ``path`` and every node on the way to it."""
        __tracebackhide__ = True
        segments = navigate.split_path(path, separator)
        budget = self._timeout(timeout)
        with self.step("expand", {"path": navigate.path_text(path, separator)}):
            self.perform(
                timeout, lambda el: navigate.expand_tree_path(el, segments, timeout=budget)
            )

    def collapse(
        self,
        path: navigate.PathSpec,
        *,
        timeout: float | None = None,
        separator: str = navigate.DEFAULT_SEPARATOR,
    ) -> None:
        """Collapse the node at ``path`` (its ancestors are expanded to reach it)."""
        __tracebackhide__ = True
        segments = navigate.split_path(path, separator)
        budget = self._timeout(timeout)
        with self.step("collapse", {"path": navigate.path_text(path, separator)}):
            self.perform(
                timeout, lambda el: navigate.collapse_tree_path(el, segments, timeout=budget)
            )

    def items(
        self,
        path: navigate.PathSpec | None = None,
        *,
        separator: str = navigate.DEFAULT_SEPARATOR,
    ) -> list[str]:
        """Names of the children of the node at ``path`` (the top level without a path).

        A node's children exist only while it is expanded, so ``expand`` it first.
        """
        __tracebackhide__ = True
        segments = None if path is None else navigate.split_path(path, separator)
        budget = self._timeout(None)
        return navigate.tree_item_names(self.resolve(), segments, timeout=budget)


class BoundTabControl(_Listed):
    """A tab control: ``select`` a tab, ``selected``, ``selected_items`` and ``items`` (tabs)."""

    required_patterns = ("Selection",)


class BoundMenu(BoundControl):
    """A menu bar: ``click_path`` opens each level in turn and clicks the last item."""

    accepted_control_types = ("Menu", "MenuBar")
    #: Menus already open when the path starts; a failure presses Escape for them as well.
    _base_open = 0

    def click_path(
        self,
        path: navigate.PathSpec,
        *,
        timeout: float | None = None,
        separator: str = navigate.DEFAULT_SEPARATOR,
    ) -> None:
        """Click the item at ``path``, e.g. ``"File|Recent|Report.txt"``.

        Each segment is an item name, or a compiled regex when the path is a list. A failure
        names the missing segment, lists the items of that level and closes the open menus.
        """
        __tracebackhide__ = True
        segments = navigate.split_path(path, separator)
        mode = runtime.get_config().input_mode
        budget = self._timeout(timeout)
        base = self._base_open
        with self.step("click_path", {"path": navigate.path_text(path, separator)}):
            self.perform(
                timeout,
                lambda el: navigate.click_menu_path(
                    el, segments, mode=mode, timeout=budget, base_open=base
                ),
            )


class BoundContextMenu(BoundMenu):
    """A context menu: ``click_path``. ``open_context_menu()`` on any element returns one."""

    accepted_control_types = ("Menu",)
    _base_open = 1
    _of_owner = False

    @classmethod
    def _for_owner(cls, owner: BoundControl) -> BoundContextMenu:
        """The context menu just opened on ``owner`` (its items are found in the popup windows)."""
        __tracebackhide__ = True
        menu = cls(owner.page, owner.definition, owner.locator)
        menu._of_owner = True
        return menu

    def check_type(self, element: TargetElement) -> None:
        __tracebackhide__ = True
        if not self._of_owner:
            super().check_type(element)


class BoundText(BoundControl):
    """A read-only label or text: ``text`` and the common reads."""

    accepted_control_types = ("Text", "Edit", "Document")


class _Ranged(BoundControl):
    """A control with a RangeValue: ``value``, ``minimum`` and ``maximum``."""

    @property
    def value(self) -> float:
        __tracebackhide__ = True
        return widgets.read_range(self.resolve()).value

    @property
    def minimum(self) -> float:
        __tracebackhide__ = True
        return widgets.read_range(self.resolve()).minimum

    @property
    def maximum(self) -> float:
        __tracebackhide__ = True
        return widgets.read_range(self.resolve()).maximum


class BoundSlider(_Ranged):
    """A slider: ``value``, ``minimum``, ``maximum``, ``set_value``, ``increase`` and ``decrease``.

    ``set_value`` uses the RangeValue pattern; in mouse mode it clicks the thumb and moves the
    value by keys (Home, End, Page Up and Down, arrows) until it is within half a small change.
    """

    accepted_control_types = ("Slider",)

    def set_value(
        self, value: float, *, timeout: float | None = None, mode: actions.InputMode | None = None
    ) -> None:
        __tracebackhide__ = True
        effective = actions.input_mode(mode)
        with self.step("set_value", {"value": value, "mode": effective}):
            self.perform(timeout, lambda el: widgets.set_slider(el, value, mode=effective))

    def increase(self, steps: int = 1, *, timeout: float | None = None) -> None:
        """Press the Right arrow ``steps`` times (one small change each)."""
        __tracebackhide__ = True
        with self.step("increase", {"steps": steps}):
            self.perform(timeout, lambda el: widgets.step_slider(el, steps, up=True))

    def decrease(self, steps: int = 1, *, timeout: float | None = None) -> None:
        """Press the Left arrow ``steps`` times (one small change each)."""
        __tracebackhide__ = True
        with self.step("decrease", {"steps": steps}):
            self.perform(timeout, lambda el: widgets.step_slider(el, steps, up=False))


class BoundScrollBar(_Ranged):
    """A scroll bar: ``value``, ``minimum``, ``maximum`` and ``set_value`` (pattern mode only)."""

    accepted_control_types = ("ScrollBar",)

    def set_value(
        self, value: float, *, timeout: float | None = None, mode: actions.InputMode | None = None
    ) -> None:
        __tracebackhide__ = True
        effective = actions.input_mode(mode)
        with self.step("set_value", {"value": value, "mode": effective}):
            self.perform(timeout, lambda el: widgets.set_scroll_bar(el, value, mode=effective))


class BoundProgressBar(_Ranged):
    """A progress bar: read-only ``value``, ``minimum`` and ``maximum``."""

    accepted_control_types = ("ProgressBar",)


def _as_date(value: object) -> datetime.date:
    __tracebackhide__ = True
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return datetime.date.fromisoformat(value)
    raise ActionError(
        f'set_date() needs a date, not {value!r}. Write datetime.date(2026, 2, 4) or "2026-02-04".'
    )


class BoundDatePicker(BoundControl):
    """A date picker: ``value`` (the text shown), ``date`` and ``set_date``."""

    def check_type(self, element: TargetElement) -> None:
        __tracebackhide__ = True
        if "DatePicker" not in element.class_name:
            raise self.type_mismatch(element, "is not a DatePicker (by class name)")

    @property
    def value(self) -> str:
        """The date as the picker displays it."""
        __tracebackhide__ = True
        return widgets.date_text(self.resolve())

    @property
    def date(self) -> datetime.date | None:
        """The selected date, or ``None`` when the picker is empty."""
        __tracebackhide__ = True
        return widgets.read_date(self.resolve())

    def set_date(
        self,
        value: datetime.date | str,
        *,
        timeout: float | None = None,
        mode: actions.InputMode | None = None,
    ) -> None:
        """Type ``value`` in the system short date format, commit it and check ``date``.

        ``value`` is a ``datetime.date`` or an ISO date such as ``"2026-02-04"``.
        """
        __tracebackhide__ = True
        value = _as_date(value)
        effective = actions.input_mode(mode)
        with self.step("set_date", {"date": value.isoformat(), "mode": effective}):
            self.perform(timeout, lambda el: widgets.set_date(el, value, mode=effective))


class BoundExpander(BoundControl):
    """An expander: ``expand``, ``collapse`` and ``is_expanded`` (header toggle in mouse mode)."""

    def check_type(self, element: TargetElement) -> None:
        __tracebackhide__ = True
        if element.control_type != "Group" or not element.class_name.endswith("Expander"):
            raise self.type_mismatch(element, "is not a Group of class Expander")

    def expand(
        self, *, timeout: float | None = None, mode: actions.InputMode | None = None
    ) -> None:
        __tracebackhide__ = True
        effective = actions.input_mode(mode)
        with self.step("expand", {"mode": effective}):
            self.perform(timeout, lambda el: widgets.set_expanded(el, True, mode=effective))

    def collapse(
        self, *, timeout: float | None = None, mode: actions.InputMode | None = None
    ) -> None:
        __tracebackhide__ = True
        effective = actions.input_mode(mode)
        with self.step("collapse", {"mode": effective}):
            self.perform(timeout, lambda el: widgets.set_expanded(el, False, mode=effective))

    def is_expanded(self) -> bool:
        __tracebackhide__ = True
        return actions.is_expanded(self.resolve())


class BoundToggleButton(_Clickable, _Checkable):
    """A toggle button: ``check``, ``uncheck``, ``toggle``, ``is_checked`` and ``click``."""

    def check_type(self, element: TargetElement) -> None:
        __tracebackhide__ = True
        if element.control_type != "Button" or not patterns.has_pattern(element, "Toggle"):
            raise self.type_mismatch(element, "is not a Button with the Toggle pattern")

    def toggle(
        self, *, timeout: float | None = None, mode: actions.InputMode | None = None
    ) -> None:
        __tracebackhide__ = True
        with self.step("toggle"):
            self.perform(
                timeout,
                lambda el: actions.toggle(el, mode=actions.input_mode(mode), timeout=timeout),
            )


class BoundHyperlink(_Clickable):
    """A hyperlink: ``click``."""

    accepted_control_types = ("Hyperlink",)

    def _actionable(self, timeout: float | None) -> TargetElement:
        __tracebackhide__ = True
        started = time.monotonic()
        budget = self._timeout(timeout)
        element = self.resolve(timeout)
        if not isinstance(element, WpfElement) or element.rect is not None:
            return super()._actionable(timeout)
        # A WPF hyperlink is a part of a text: it has no position of its own in the object tree.
        # UI Automation knows where it is shown.
        locator = self._shown_as(element)
        shown = type(self)(self.page, self.definition, locator)
        with runtime.config_scope(replace(runtime.get_config(), backend="uia")):
            try:
                return super(BoundHyperlink, shown)._actionable(
                    max(0.0, budget - (time.monotonic() - started))
                )
            except (LocatorError, InvalidLocatorError) as error:
                raise ActionError(
                    f"Couldn't find where {self.qualname} is shown. Check that it's in view, or "
                    "give its AutomationId or Name in the locator.\n"
                    f"Details: looked for {locator.describe()}; {error}"
                ) from error

    def _shown_as(self, element: WpfElement) -> Locator:
        """The locator for the same hyperlink in UI Automation: its id, else its text."""
        __tracebackhide__ = True
        own = self.locator
        identity = element.automation_id
        text = None if identity else element.name
        if not identity and not text:
            return own
        return Locator(
            automation_id=identity or None,
            name=text or None,
            control_type="Hyperlink",
            index=own.index,
            window=own.window,
        )

    def scroll_into_view(self, *, timeout: float | None = None) -> None:
        __tracebackhide__ = True
        with self.step("scroll_into_view"):

            def scroll(element: TargetElement) -> None:
                __tracebackhide__ = True
                actions.note_action(element, "scrollIntoView")
                if patterns.has_pattern(element, "ScrollItem"):
                    patterns.scroll_into_view(element)
                actions.ensure_visible(element)

            self.perform(timeout, scroll)


class BoundToolBar(BoundControl):
    """A tool bar: ``click_button`` clicks a button by name (or automation id)."""

    accepted_control_types = ("ToolBar",)

    def click_button(
        self,
        name: str | re.Pattern[str],
        *,
        timeout: float | None = None,
        mode: actions.InputMode | None = None,
    ) -> None:
        __tracebackhide__ = True
        effective = actions.input_mode(mode)
        label = name if isinstance(name, str) else name.pattern
        with self.step("click_button", {"name": label, "mode": effective}):
            self.perform(timeout, lambda el: widgets.click_toolbar_button(el, name, mode=effective))


class BoundStatusBar(BoundControl):
    """A status bar: ``texts`` lists the texts of its items."""

    accepted_control_types = ("StatusBar",)

    def texts(self) -> list[str]:
        __tracebackhide__ = True
        return widgets.status_texts(self.resolve())


# -- elements -------------------------------------------------------------------------------------


class Button(Element[BoundButton]):
    """A button (push, toggle or split)."""


class TextBox(Element[BoundTextBox]):
    """A text box, password box or other editable text control."""


class CheckBox(Element[BoundCheckBox]):
    """A check box."""


class RadioButton(Element[BoundRadioButton]):
    """A radio button."""


class ComboBox(Element[BoundComboBox]):
    """A combo box (drop-down list)."""


class ListBox(Element[BoundListBox]):
    """A list box or list view."""


class ListItem(Element[BoundListItem]):
    """A selectable list item, e.g. an entry of a navigation menu or a list view."""


class DataGrid(Element[BoundDataGrid]):
    """A data grid or table; row indices count data rows, excluding group headers."""


class TreeView(Element[BoundTreeView]):
    """A tree view."""


class TabControl(Element[BoundTabControl]):
    """A tab control."""


class Text(Element[BoundText]):
    """A read-only label or text block."""


class Menu(Element[BoundMenu]):
    """A menu bar."""


class ContextMenu(Element[BoundContextMenu]):
    """A context menu (a popup, so it exists only while open)."""


class DatePicker(Element[BoundDatePicker]):
    """A date picker."""


class Expander(Element[BoundExpander]):
    """An expander."""


class Hyperlink(Element[BoundHyperlink]):
    """A hyperlink."""


class ProgressBar(Element[BoundProgressBar]):
    """A progress bar."""


class ScrollBar(Element[BoundScrollBar]):
    """A scroll bar."""


class Slider(Element[BoundSlider]):
    """A slider."""


class StatusBar(Element[BoundStatusBar]):
    """A status bar."""


class ToggleButton(Element[BoundToggleButton]):
    """A toggle button."""


class ToolBar(Element[BoundToolBar]):
    """A tool bar."""


# -- which type a control is ----------------------------------------------------------------------

_BY_CONTROL_TYPE: Mapping[str, type[BoundControl]] = {
    "Button": BoundButton,
    "CheckBox": BoundCheckBox,
    "ComboBox": BoundComboBox,
    "DataGrid": BoundDataGrid,
    # A tab, a tree node and a grid row are selected like a list item.
    "DataItem": BoundListItem,
    "Edit": BoundTextBox,
    "Hyperlink": BoundHyperlink,
    "List": BoundListBox,
    "ListItem": BoundListItem,
    "Menu": BoundMenu,
    "MenuBar": BoundMenu,
    "ProgressBar": BoundProgressBar,
    "RadioButton": BoundRadioButton,
    "ScrollBar": BoundScrollBar,
    "Slider": BoundSlider,
    "StatusBar": BoundStatusBar,
    "Tab": BoundTabControl,
    "TabItem": BoundListItem,
    "Text": BoundText,
    "ToolBar": BoundToolBar,
    "Tree": BoundTreeView,
    "TreeItem": BoundListItem,
}

_CONTEXT_MENU_CLASSES = ("ContextMenu", "#32768")


def _toggles(element: TargetElement) -> bool:
    __tracebackhide__ = True
    try:
        return patterns.has_pattern(element, "Toggle")
    except Exception:  # it can't be asked now; the type's own check decides
        return False


def looks_like(element: TargetElement) -> type[BoundControl] | None:
    """The typed control ``element`` looks like, or ``None`` when it has no type of its own.

    This only reads what the control says it is. ``check_type`` of the returned class is the check
    a test makes.
    """
    __tracebackhide__ = True
    kind, cls = element.control_type, element.class_name
    if "DatePicker" in cls and kind != "Edit":  # its text box is a DatePickerTextBox
        return BoundDatePicker
    if kind == "Group" and cls.endswith("Expander"):
        return BoundExpander
    if kind == "Button" and _toggles(element):
        return BoundToggleButton
    if kind == "Menu" and cls in _CONTEXT_MENU_CLASSES:
        return BoundContextMenu
    if kind == "Document" and "rich" in cls.lower():
        return BoundTextBox
    return _BY_CONTROL_TYPE.get(kind)
