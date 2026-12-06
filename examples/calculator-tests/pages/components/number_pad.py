"""The digit keys."""

from wintestkit import Button, Element, Page


class NumberPad(Page):
    root = Element("AutomationId", "NumberPad")

    zero = Button("AutomationId", "num0Button")
    one = Button("AutomationId", "num1Button")
    two = Button("AutomationId", "num2Button")
    three = Button("AutomationId", "num3Button")
    four = Button("AutomationId", "num4Button")
    five = Button("AutomationId", "num5Button")
    six = Button("AutomationId", "num6Button")
    seven = Button("AutomationId", "num7Button")
    eight = Button("AutomationId", "num8Button")
    nine = Button("AutomationId", "num9Button")

    def enter(self, number: int) -> None:
        """Press the keys of a non-negative whole number, left to right."""
        if number < 0:
            raise ValueError("Enter a non-negative whole number")
        keys = {
            "0": self.zero,
            "1": self.one,
            "2": self.two,
            "3": self.three,
            "4": self.four,
            "5": self.five,
            "6": self.six,
            "7": self.seven,
            "8": self.eight,
            "9": self.nine,
        }
        for digit in str(number):
            keys[digit].click()
