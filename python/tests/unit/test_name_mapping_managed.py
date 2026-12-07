"""Golden importer output with ``--managed-class-names`` uses the object-tree keys."""

from pathlib import Path

from wintestkit.cli import main
from wintestkit.name_mapping import convert

SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "name_mapping_sample.xml"

EXPECTED = '"""Generated from NameMapping; review locators before use.\n\nProcesses: App. Attach or launch the application, then use these pages.\n\nManaged class names and the object tree (tree="objects", wpf:Text and wpf:Ordinal) require the WPF inspector.\nEach element takes the first match (index=0 unless the mapping gives an ordinal), as NameMapping does.\n"""\n\nimport re\n\nfrom wintestkit import AsText, Element, Page, Window\n\n\nclass MainWindow(Page):\n    window = Window(\n        "AutomationId",\n        "MainWindow",\n    )\n\n    MainView = Element(\n        ["Name", "ClrClassName"],\n        [re.compile(r"^.*\\Z", re.DOTALL), "MainWindow"],\n        index=0,\n        tree="objects",\n    )\n    SaveButton = Element(\n        ["ClrFullClassName", "WPFControlText", "WPFControlOrdinalNo"],\n        ["System.Windows.Controls.Button", "Save", 1],\n        index=0,\n        tree="objects",\n        within=MainView,\n    )\n    NameBox = Element(\n        ["WPFControlName", "IsVisible"],\n        [AsText("NameBox"), True],\n        index=0,\n        tree="objects",\n        within=MainView,\n    )\n\n\nclass OrdersDialog(Page):\n    window = Window(\n        ["Name", "ClassName"],\n        ["Orders", "#32770"],\n    )\n\n    # TODO OrdersGrid: \'ObjectIdentifier\' = \'OrdersGrid\' (no equivalent; compare by hand)\n    # TODO OrdersGrid: \'ObjectGroupIndex\' = 1 (no equivalent; compare by hand)\n    OrdersGrid = Element(\n        ["ClassName", "FrameworkId", "LocalizedControlType"],\n        ["Company.Controls.OrdersGrid", "WPF", "table"],\n        index=0,\n        tree="objects",\n        depth=1,\n    )\n'


def test_managed_flag_output_is_golden(tmp_path: Path) -> None:
    assert convert(SAMPLE, managed_class_names=True) == EXPECTED
    target = tmp_path / "page.py"
    assert main(["import-namemapping", str(SAMPLE), str(target), "--managed-class-names"]) == 0
    assert target.read_text(encoding="utf-8") == EXPECTED


def test_non_wpf_dialog_children_use_plain_locators(tmp_path: Path) -> None:
    xml = SAMPLE.read_text(encoding="utf-8").replace(
        '<Value Value="WPF" />', '<Value Value="Win32" />'
    )
    source = tmp_path / "mapping.xml"
    source.write_text(xml, encoding="utf-8")
    dialog = convert(source, managed_class_names=True).split("class OrdersDialog(Page):")[1]
    assert 'tree="objects"' not in dialog
    assert '"FrameworkId"' in dialog and '"Win32"' in dialog
