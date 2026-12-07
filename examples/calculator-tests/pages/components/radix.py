"""The Programmer mode number system selector."""

from wintestkit import Element, Page, RadioButton


class RadixSelection(Page):
    root = Element("AutomationId", "ProgrammerOperators")

    hexadecimal = RadioButton("AutomationId", "hexButton")
    decimal = RadioButton("AutomationId", "decimalButton")
    octal = RadioButton("AutomationId", "octolButton")
    binary = RadioButton("AutomationId", "binaryButton")

    def use_hexadecimal(self) -> None:
        self.hexadecimal.select()

    def use_binary(self) -> None:
        self.binary.select()
