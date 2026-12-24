"""The actions the Spy performs on the object selected in it.

They are the actions a test has (``click``, ``type``, ``select`` ...), run on an object that is
already there instead of one a locator finds. So nothing waits for the object: when it cannot be
acted on now, the action says why at once and sends no input.
"""

# The live objects are the model's bound classes with their resolution replaced.
# pyright: reportPrivateUsage=false

from __future__ import annotations

import datetime
import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, cast

from wintestkit import controls, effects, runtime
from wintestkit.backends.element import TargetElement, WpfElement
from wintestkit.engine import actions, waits, widgets
from wintestkit.engine.locator import Locator, WindowLocator
from wintestkit.errors import (
    ActionError,
    ElementTypeError,
    NoUiaPeerError,
    WtkError,
    is_stale,
)
from wintestkit.model import (
    BoundControl,
    BoundElement,
    BoundWindow,
    _unmet,
    can_reach_view,
)
from wintestkit.uia import patterns, win32

__all__ = ["ACTIONS", "InvalidArguments", "Outcome", "describe", "perform"]

#: How long an action may wait for what it opens on the way: a menu, a tree branch, a list. Somebody
#: is watching, so a menu item that isn't there is reported sooner than in a test.
_TIMEOUT = 3.0
#: How long a window that was minimized may take to show its controls again.
_RESTORE_SECONDS = 2.0
#: The longest name of an object in a message.
_NAME_LENGTH = 60
#: The most wheel clicks or key steps of one action; more is a typing mistake.
_MAX_COUNT = 100


class InvalidArguments(WtkError):
    """The arguments of an action do not have the form it takes."""


# -- live objects ---------------------------------------------------------------------------------


class _Live:
    """Makes a bound class act on one given element instead of the match of a locator."""

    _target: TargetElement

    @property
    def qualname(self) -> str:
        __tracebackhide__ = True
        return _name_of(self._target)

    def _description(self) -> str:
        __tracebackhide__ = True
        return self.qualname

    def _timeout(self, per_call: float | None) -> float:
        __tracebackhide__ = True
        return min(runtime.get_config().timeout, _TIMEOUT) if per_call is None else per_call

    def explain_relocation(self, exc: Any) -> None:
        __tracebackhide__ = True

    def resolve_once(self) -> TargetElement:
        __tracebackhide__ = True
        element = self._target.as_live()
        runtime.record_backend(element)
        return element

    def resolve(self, timeout: float | None = None) -> TargetElement:
        __tracebackhide__ = True
        return self.resolve_once()

    def _actionable(self, timeout: float | None) -> TargetElement:
        """The element, checked once: a disabled or hidden one fails before any input is sent."""
        __tracebackhide__ = True
        element = self.resolve_once()
        if actions.window_is_minimized(element):
            actions.bring_to_front(element)
            element = self._restored()
        if not element.is_enabled:
            raise _unmet(f"{self.qualname} is disabled, so nothing was sent.", element)
        if element.is_offscreen and not can_reach_view(element):
            raise _unmet(
                f"{self.qualname} isn't on screen, so nothing was sent. "
                "Try scroll_into_view first.",
                element,
            )
        return element

    def _restored(self) -> TargetElement:
        """The element once its window, just restored, shows it (or as it is after a moment)."""
        __tracebackhide__ = True

        def shown() -> TargetElement | None:
            __tracebackhide__ = True
            element = self.resolve_once()
            return None if element.is_offscreen else element

        try:
            return waits.wait_until(shown, _RESTORE_SECONDS, description="the window to be back")
        except waits.WaitTimeoutError:
            return self.resolve_once()


def _live[T: BoundControl](bound: type[T], element: TargetElement) -> T:
    """``element`` as a ``bound`` control that needs no page, declaration or locator."""
    live = cast("type[T]", type(f"_Live{bound.__name__}", (_Live, bound), {}))
    control = live(None, cast("Any", None), Locator(allow_empty=True))
    cast("Any", control)._target = element
    return control


class _LiveWindow(_Live, BoundWindow):
    locator = WindowLocator()  # pyright: ignore[reportAssignmentType, reportIncompatibleMethodOverride]

    def __init__(self, element: TargetElement) -> None:
        super().__init__(None, cast("Any", None))
        self._target = element

    def resolve_once(self) -> Any:
        __tracebackhide__ = True
        return super().resolve_once()


def _name_of(element: TargetElement) -> str:
    """What a message calls the object: its automation id, else its name, else what it is."""
    try:
        info = element.info()
    except WtkError:
        return "This object"
    # Windows Forms gives controls without a name their window handle as the automation id.
    own = "" if info.automation_id.isdecimal() else info.automation_id
    name = " ".join((own or info.name).split()) or f"This {info.class_name or info.control_type}"
    return name if len(name) <= _NAME_LENGTH else name[: _NAME_LENGTH - 1] + "\u2026"


def _acted_on(element: TargetElement) -> TargetElement:
    """What an action on ``element`` uses.

    A test finds WinForms controls through UI Automation, also when the inspector is attached, and
    the inspector doesn't say which patterns they have.
    """
    if not (isinstance(element, WpfElement) and element.ref.is_winforms):
        return element
    try:
        return element.as_uia()
    except NoUiaPeerError:
        raise ActionError(
            f"{_name_of(element)} isn't shown in the application now. "
            "Open the menu, tab or window it is in, then select it again."
        ) from None


def _window_of(element: TargetElement) -> TargetElement | None:
    """The UI Automation element of the top-level window that ``element`` is, if it is one."""
    if isinstance(element, WpfElement):
        if element.control_type != "Window":
            return None
        handle = element.managed_window_handle
        if not handle or win32.root_window(handle) != handle:
            return None
        from wintestkit.uia.element import from_handle

        window: TargetElement = from_handle(handle)
    else:
        handle = element.native_window_handle
        if not handle or win32.root_window(handle) != handle:
            return None
        window = element
    return window if patterns.has_pattern(window, "Window") else None


# -- which type an object is ----------------------------------------------------------------------

_TYPES: Mapping[str, type[BoundControl]] = {
    "Button": controls.BoundButton,
    "CheckBox": controls.BoundCheckBox,
    "ComboBox": controls.BoundComboBox,
    "DataGrid": controls.BoundDataGrid,
    # A tab, a tree node and a grid row are selected like a list item.
    "DataItem": controls.BoundListItem,
    "Edit": controls.BoundTextBox,
    "Hyperlink": controls.BoundHyperlink,
    "List": controls.BoundListBox,
    "ListItem": controls.BoundListItem,
    "Menu": controls.BoundMenu,
    "MenuBar": controls.BoundMenu,
    "ProgressBar": controls.BoundProgressBar,
    "RadioButton": controls.BoundRadioButton,
    "ScrollBar": controls.BoundScrollBar,
    "Slider": controls.BoundSlider,
    "StatusBar": controls.BoundStatusBar,
    "Tab": controls.BoundTabControl,
    "TabItem": controls.BoundListItem,
    "Text": controls.BoundText,
    "ToolBar": controls.BoundToolBar,
    "Tree": controls.BoundTreeView,
    "TreeItem": controls.BoundListItem,
}

_CONTEXT_MENU_CLASSES = ("ContextMenu", "#32768")


def _type_name(bound: type[BoundControl]) -> str:
    return bound.__name__.removeprefix("Bound")


def _candidate(element: TargetElement) -> type[BoundControl]:
    """The typed control ``element`` looks like, before its own check."""
    kind, cls = element.control_type, element.class_name
    if "DatePicker" in cls and kind != "Edit":  # its text box is a DatePickerTextBox
        return controls.BoundDatePicker
    if kind == "Group" and cls.endswith("Expander"):
        return controls.BoundExpander
    if kind == "Button" and patterns.has_pattern(element, "Toggle"):
        return controls.BoundToggleButton
    if kind == "Menu" and cls in _CONTEXT_MENU_CLASSES:
        return controls.BoundContextMenu
    if kind == "Document" and "rich" in cls.lower():
        return controls.BoundTextBox
    return _TYPES.get(kind, BoundElement)


def _type_of(element: TargetElement) -> type[BoundControl]:
    """The typed control a test would declare for ``element``; ``BoundElement`` for any other."""
    bound = _candidate(element)
    try:
        _live(bound, element).check_type(element)
    except ElementTypeError:
        return BoundElement
    return bound


# -- arguments ------------------------------------------------------------------------------------

Reader = Callable[[Any], Any]


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("needs text")
    return value


def _integer(value: Any) -> int:
    if type(value) is not int or not -(2**31) <= value < 2**31:
        raise ValueError("must be a whole number")
    return value


def _size(value: Any) -> int:
    if _integer(value) < 1:
        raise ValueError("must be at least 1")
    return cast("int", value)


def _count(value: Any) -> int:
    if not 1 <= _integer(value) <= _MAX_COUNT:
        raise ValueError(f"must be from 1 to {_MAX_COUNT}")
    return cast("int", value)


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError("must be a number")
    return float(value)


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError("must be true or false")
    return value


def _date(value: Any) -> datetime.date:
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("must be a date such as 2026-05-31") from None


def _one_of(*choices: str) -> Reader:
    def read(value: Any) -> str:
        if value not in choices:
            raise ValueError("must be " + " or ".join(choices))
        return cast("str", value)

    return read


_ITEM = re.compile(r'\s*(?:"((?:[^"]|"")*)"|([^",][^,]*))\s*(?:,|$)')


def _item(value: Any) -> str | int:
    """One item: digits are its position (from 0), anything else its name.

    Quotes make a name of everything: ``"2026"`` is the item called 2026.
    """
    text = _text(value).strip()
    if len(text) > 1 and text[0] == text[-1] == '"':
        return text[1:-1].replace('""', '"')
    if not text:
        raise ValueError("needs text")
    return int(text) if text.isascii() and text.isdecimal() else text


def _items(value: Any) -> list[str | int]:
    """Items separated by commas; quotes also keep a comma inside a name."""
    text, found, position = _text(value), list[str | int](), 0
    while position < len(text):
        match = _ITEM.match(text, position)
        if match is None:
            raise ValueError("has an item that is empty or has an open quote")
        quoted, plain = match.groups()
        found.append(quoted.replace('""', '"') if quoted is not None else _item(plain))
        position = match.end()
    if not found or text.rstrip().endswith(","):
        raise ValueError("has an item that is empty or has an open quote")
    return found


_POSITION: Mapping[str, Reader] = {"x": _integer, "y": _integer}
_MODIFIERS: Mapping[str, Reader] = {"modifiers": _text}
_BUTTON: Mapping[str, Reader] = {"button": _one_of("left", "right", "middle")}
_MODE: Mapping[str, Reader] = {"mode": _one_of("mouse", "pattern")}
_AIM: Mapping[str, Reader] = {**_POSITION, **_MODIFIERS}


def _point(args: dict[str, Any], x: str = "x", y: str = "y") -> tuple[int, int] | None:
    """Take a position out of ``args``; an axis without a value is the centre of that axis."""
    left, top = args.pop(x, None), args.pop(y, None)
    if left is None and top is None:
        return None
    return (
        actions.CENTRE if left is None else left,
        actions.CENTRE if top is None else top,
    )


def _aimed(args: dict[str, Any]) -> dict[str, Any]:
    point = _point(args)
    return args if point is None else {**args, "x": point[0], "y": point[1]}


# -- the actions ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Action:
    """One action: what it calls on the live object, and the arguments it takes."""

    run: Callable[[Any, dict[str, Any]], object]
    required: Mapping[str, Reader] = field(default_factory=lambda: {})
    optional: Mapping[str, Reader] = field(default_factory=lambda: {})

    def read(self, given: Mapping[str, Any]) -> dict[str, Any]:
        """The arguments as the action takes them; ``InvalidArguments`` when one does not fit."""
        readers = {**self.optional, **self.required}
        for name in self.required:
            if name not in given:
                raise InvalidArguments(f"{name} needs a value.")
        values: dict[str, Any] = {}
        for name, value in given.items():
            if name not in readers:
                raise InvalidArguments(f"{name} isn't an argument of this action.")
            try:
                values[name] = readers[name](value)
            except ValueError as error:
                raise InvalidArguments(f"{name} {error}.") from None
        return values


def _call(name: str) -> Callable[[Any, dict[str, Any]], object]:
    """Call the method ``name`` with the arguments as they are."""
    return lambda target, args: getattr(target, name)(**args)


def _aimed_call(name: str) -> Callable[[Any, dict[str, Any]], object]:
    return lambda target, args: getattr(target, name)(**_aimed(args))


def _scroll(target: Any, args: dict[str, Any]) -> None:
    direction, clicks = args.pop("direction", "down"), args.pop("clicks", 3)
    turns, across = (
        clicks if direction in ("up", "right") else -clicks,
        direction in ("left", "right"),
    )
    target.scroll(turns, horizontal=across, **_aimed(args))


def _drag_to(target: Any, args: dict[str, Any]) -> None:
    source, destination = _point(args), _point(args, "targetX", "targetY")
    target.drag_to(args.pop("target"), source_offset=source, target_offset=destination, **args)


def _drag_by(target: Any, args: dict[str, Any]) -> None:
    source = _point(args)
    target.drag_by(args.pop("dx", 0), args.pop("dy", 0), source_offset=source, **args)


def _drag(target: Any, args: dict[str, Any]) -> None:
    target.drag(dx=args.pop("dx", 0), dy=args.pop("dy", 0), **args)


_DISTANCE: Mapping[str, Reader] = {"dx": _integer, "dy": _integer}

_MOUSE: Mapping[str, Action] = {
    "click": Action(_aimed_call("click"), optional={**_AIM, **_BUTTON, **_MODE}),
    "double_click": Action(_aimed_call("double_click"), optional=_AIM),
    "right_click": Action(_aimed_call("right_click"), optional=_AIM),
    "middle_click": Action(_aimed_call("middle_click"), optional=_AIM),
    "hover": Action(_call("hover")),
    "scroll": Action(
        _scroll,
        optional={
            "direction": _one_of("up", "down", "left", "right"),
            "clicks": _count,
            **_POSITION,
        },
    ),
    "open_context_menu": Action(_call("open_context_menu"), optional=_MODE),
    "drag_to": Action(
        _drag_to,
        {"target": _text},
        {**_AIM, **_BUTTON, "targetX": _integer, "targetY": _integer},
    ),
    "drag_by": Action(_drag_by, optional={**_DISTANCE, **_AIM, **_BUTTON}),
    "drag": Action(_drag, _POSITION, {**_DISTANCE, **_BUTTON, **_MODIFIERS}),
}
_KEYBOARD: Mapping[str, Action] = {
    "focus": Action(_call("focus")),
    "press": Action(_call("press"), {"keys": _text}),
}
_VIEW: Mapping[str, Action] = {"scroll_into_view": Action(_call("scroll_into_view"))}
_ITS_WINDOW: Mapping[str, Action] = {
    "activate": Action(_call("activate")),
    "close": Action(_call("close")),
}
_SWITCHED = {name: Action(_call(name), optional=_MODE) for name in ("check", "uncheck", "toggle")}
_OPENED = {name: Action(_call(name), optional=_MODE) for name in ("expand", "collapse")}
_LISTED = {
    "select": Action(_call("select"), {"items": _items}, {"add": _flag}),
    "deselect": Action(_call("deselect"), {"items": _items}),
    "clear_selection": Action(_call("clear_selection")),
}
_ONE_ITEM = Action(_call("select"), {"items": _item})
_SELECTED = {"select": Action(_call("select"))}
_PATH = {"path": _text}

#: The actions of each type, in the order the Spy lists them. A type without its own is left out.
_OWN: Mapping[str, Mapping[str, Action]] = {
    "TextBox": {
        "type": Action(_call("type"), {"text": _text}, {"clear": _flag, "keys": _flag}),
        "clear": Action(_call("clear")),
    },
    "CheckBox": _SWITCHED,
    "ToggleButton": _SWITCHED,
    "RadioButton": _SELECTED,
    "ListItem": _SELECTED,
    "ComboBox": {"select": _ONE_ITEM, **_OPENED},
    "ListBox": _LISTED,
    "DataGrid": _LISTED,
    "TreeView": {
        "select": Action(lambda target, args: target.select(args["path"]), _PATH),
        "expand": Action(_call("expand"), _PATH),
        "collapse": Action(_call("collapse"), _PATH),
    },
    "TabControl": {"select": _ONE_ITEM},
    "Menu": {"click_path": Action(_call("click_path"), _PATH)},
    "ContextMenu": {"click_path": Action(_call("click_path"), _PATH)},
    "ToolBar": {"click_button": Action(_call("click_button"), {"name": _text}, _MODE)},
    "Slider": {
        "set_value": Action(_call("set_value"), {"value": _number}, _MODE),
        "increase": Action(_call("increase"), optional={"steps": _count}),
        "decrease": Action(_call("decrease"), optional={"steps": _count}),
    },
    # A scroll bar is only set through UI Automation, whatever input the project prefers.
    "ScrollBar": {
        "set_value": Action(
            lambda target, args: target.set_value(args["value"], mode="pattern"),
            {"value": _number},
        )
    },
    "DatePicker": {
        "set_date": Action(
            lambda target, args: target.set_date(args.pop("date"), **args),
            {"date": _date},
            _MODE,
        )
    },
    "Expander": _OPENED,
}
_COMMON: Mapping[str, Mapping[str, Action]] = {
    "Mouse": _MOUSE,
    "Keyboard": _KEYBOARD,
    "View": _VIEW,
    "Its window": _ITS_WINDOW,
}
_WINDOW: Mapping[str, Mapping[str, Action]] = {
    "Window": {
        "activate": Action(_call("activate")),
        "maximize": Action(_call("maximize")),
        "minimize": Action(_call("minimize")),
        "restore": Action(_call("restore")),
        "move": Action(_call("move"), _POSITION),
        "resize": Action(_call("resize"), {"width": _size, "height": _size}),
        "close": Action(_call("close")),
    },
    "Keyboard": {
        "press": Action(_call("press"), {"keys": _text}),
        "type": Action(_call("type"), {"text": _text}),
    },
}


def _groups(type_name: str) -> dict[str, Mapping[str, Action]]:
    """The action groups of a type under their headings, its own group first."""
    if type_name == "Window":
        return dict(_WINDOW)
    own = _OWN.get(type_name)
    return {**({type_name: own} if own else {}), **_COMMON}


#: Every type with its groups and the names of their actions.
ACTIONS: Mapping[str, Mapping[str, tuple[str, ...]]] = {
    name: {heading: tuple(group) for heading, group in _groups(name).items()}
    for name in ("Element", "Window", *_OWN)
}


# -- describing and performing --------------------------------------------------------------------


def describe(element: TargetElement) -> dict[str, Any]:
    """The WinTestKit type of ``element`` and the actions it offers, in groups."""
    element = _acted_on(element)
    is_window = _window_of(element) is not None
    type_name = "Window" if is_window else _type_name(_type_of(element))
    described: dict[str, Any] = {
        "type": type_name,
        "groups": [
            {"name": heading, "actions": list(group)}
            for heading, group in _groups(type_name).items()
        ],
    }
    if type_name in ("Slider", "ScrollBar"):
        limits = _range(element)
        if limits is not None:
            described["range"] = limits
    return described


def _range(element: TargetElement) -> dict[str, float] | None:
    """The limits and value of a slider or scroll bar, when it reports ones that make sense."""
    try:
        info = widgets.read_range(element)
    except WtkError as error:
        if is_stale(error):
            raise
        return None
    limits = {"minimum": info.minimum, "maximum": info.maximum, "value": info.value}
    if not all(map(math.isfinite, limits.values())) or info.minimum >= info.maximum:
        return None
    if math.isfinite(info.small_change) and info.small_change > 0:
        limits["step"] = info.small_change
    return limits


@dataclass(frozen=True)
class Outcome:
    """How an action ended. ``acted`` says whether anything was sent to the application."""

    seconds: float
    error: str | None = None
    acted: bool = True

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": "passed" if self.error is None else "failed",
            "duration": self.seconds,
        }
        if self.error is not None:
            result["message"] = self.error
        return result


def perform(
    element: TargetElement,
    action: str,
    arguments: Mapping[str, Any],
    find: Callable[[str], TargetElement | None],
) -> Outcome:
    """Perform one action on ``element``; ``find`` looks up the object that a drag ends on.

    A failure is an outcome with its message. Two are raised instead: ``InvalidArguments``, and
    the error of an ``element`` that is gone while nothing was sent to the application.
    """
    element = _acted_on(element)
    window = _window_of(element)
    if window is not None:
        type_name, target = "Window", cast("Any", _LiveWindow(window))
    else:
        bound = _type_of(element)
        type_name = _type_name(bound)
        # The actions every object has come from the element that has them all.
        own = action in _OWN.get(type_name, {})
        target = _live(bound if own else BoundElement, element)
    chosen = next((group[action] for group in _groups(type_name).values() if action in group), None)
    if chosen is None:
        raise InvalidArguments(f"{action} isn't an action of this {type_name}.")
    values = chosen.read(arguments)
    if action in ("drag", "drag_by") and not (values.get("dx") or values.get("dy")):
        raise InvalidArguments("dx or dy needs a distance.")
    started, before = time.perf_counter(), effects.count()
    try:
        if "target" in values:
            destination = find(values["target"])
            if destination is None:
                raise ActionError("The object to drop on is gone. Pick it again.")
            values["target"] = _live(BoundElement, _acted_on(destination))
        chosen.run(target, values)
    except (WtkError, ValueError, OSError) as error:
        acted = effects.count() != before
        if is_stale(error) and not acted:
            raise
        return Outcome(time.perf_counter() - started, str(error), acted)
    return Outcome(time.perf_counter() - started)
