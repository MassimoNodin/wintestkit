from wintestkit import Button, Element, ListBox, Page, Window


class SuggestionBox(Page):
    root = Element("AutomationId", "SuggestionLeft")
    suggestion = Button(["ControlType", "Name"], ["Button", "Scoped suggestion"])


class FixturePage(Page):
    window = Window("ClrFullClassName", "WinTestKit.Fixture.MainWindow")
    left = SuggestionBox()
    right = SuggestionBox(root=Element("AutomationId", "SuggestionRight"))
    fixture_control = Button("AutomationId", "FixtureControl")
    fancy = Button(
        ["AutomationId", "ClrInstanceOf", "DataContext.Label"],
        ["FancyAutomationId", "WinTestKit.Fixture.FancyButton", "fixture"],
    )
    effect = Element("AutomationId", "ActionEffect")
    content = Element("WPFControlName", "_mainWindowDockPanel")
    name_only = Element("AutomationId", "OnlyXName")

    def run_fancy_action(self) -> None:
        self.fancy.click()


class VirtualItemsPage(Page):
    window = Window("AutomationId", "VirtualItemsWindow")
    rows = ListBox("AutomationId", "VirtualItemsList")

    def choose_row(self, label: str) -> None:
        self.rows.select(label)
