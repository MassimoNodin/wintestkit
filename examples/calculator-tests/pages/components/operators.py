"""The arithmetic operator keys."""

from wintestkit import Button, Element, Page


class StandardOperators(Page):
    # Only named, not identified, in Programmer mode: the name works in every mode.
    root = Element(["ControlType", "Name"], ["Group", "Standard operators"])

    divide = Button("AutomationId", "divideButton")
    multiply = Button("AutomationId", "multiplyButton")
    minus = Button("AutomationId", "minusButton")
    plus = Button("AutomationId", "plusButton")
    equals = Button("AutomationId", "equalButton")
