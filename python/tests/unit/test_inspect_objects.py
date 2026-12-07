from types import SimpleNamespace

from object_tree_fake import FakeApp, Node

from wintestkit.commands.inspect import _objects
from wintestkit.engine import objects
from wintestkit.finders import from_label


def _setup(monkeypatch):
    leaf = Node("Button", "Save")
    root = Node("Grid", "", "", leaf, Node("Button", None))
    fake = FakeApp(monkeypatch, root)
    from wintestkit.engine import wpf_resolve

    monkeypatch.setattr(wpf_resolve, "route", fake.route)
    window = fake.windows[0]
    window.class_name = "HwndWrapper"
    window.name = "Orders"
    window.same_as = lambda other: other is window
    return fake, window, leaf


def test_object_dump_labels_and_round_trip(monkeypatch, capsys):
    fake, window, leaf = _setup(monkeypatch)
    _objects(fake.app, [window], 8, 2000)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith('WPFObject("HwndSource: Grid"')
    assert lines[0].endswith("# System.Windows.Interop.HwndSource")
    assert lines[1] == '  WPFObject("Grid", "")  # Fixture.Grid'
    assert lines[2] == '    WPFObject("Button", "Save")  # Fixture.Button'
    assert lines[3] == '    WPFObject("Button", 2)  # Fixture.Button'
    chain = ".".join(line.strip().split("  # ")[0] for line in lines[:3])
    assert fake.resolve(from_label(fake.app, chain)) is leaf


def test_object_dump_limits(monkeypatch, capsys):
    fake, window, _ = _setup(monkeypatch)
    _objects(fake.app, [window], 1, 2000)
    assert capsys.readouterr().out.splitlines()[-1] == (
        "... at least 2 more objects not shown (raise --max-nodes or --depth)"
    )
    _objects(fake.app, [window], 8, 2)
    assert capsys.readouterr().out.splitlines()[-1] == (
        "... at least 2 more objects not shown (raise --max-nodes or --depth)"
    )


def test_non_wpf_window(monkeypatch, capsys):
    window = SimpleNamespace(framework_id="Win32", class_name="Dialog", name="Settings")
    window.same_as = lambda other: other is window
    app = SimpleNamespace(top_level_windows=lambda: [window])
    monkeypatch.setattr(objects, "window_nodes", lambda app: [])
    _objects(app, [window], 8, 2000)
    assert capsys.readouterr().out.strip() == 'Window("Dialog")  # Dialog'
