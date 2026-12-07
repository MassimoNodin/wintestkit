"""The keys that clear or correct what is on the display."""

from wintestkit import Button, Element, Page


class DisplayControls(Page):
    root = Element(["ControlType", "Name"], ["Group", "Display controls"])

    clear = Button("AutomationId", "clearButton")
    backspace = Button("AutomationId", "backSpaceButton")
