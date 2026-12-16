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


# -- wtk inspect --objects --json -----------------------------------------------------------


def _project(tmp_path, monkeypatch, fake, *, enabled=True):
    from wintestkit.commands import common
    from wintestkit.live import inspection

    (tmp_path / "wintestkit.yaml").write_text(
        f"inspector:\n  enabled: {'true' if enabled else 'false'}\n  attach: manual\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(common, "attach_app", lambda cfg: fake.app)
    monkeypatch.setattr(inspection, "process_start", lambda pid: "2026-01-01T00:00:00Z")
    return tmp_path


def _tree():
    return Node(
        "Grid",
        "",
        "",
        Node("Button", "Save", "saveButton"),
        Node("PasswordBox", "hunter2", "pwd"),
        Node("Button", None),
    )


def test_objects_json_lists_peerless_objects_and_text_is_unchanged(monkeypatch, capsys, tmp_path):
    import json

    from wintestkit.cli import main
    from wintestkit.engine import wpf_resolve

    fake = FakeApp(monkeypatch, _tree())
    monkeypatch.setattr(wpf_resolve, "route", fake.route)
    root = _project(tmp_path, monkeypatch, fake)
    assert main(["--root", str(root), "inspect", "--objects"]) == 0
    text = capsys.readouterr().out.splitlines()
    assert text[0].startswith('WPFObject("HwndSource: Grid"')
    assert text[1] == '  WPFObject("Grid", "")  # Fixture.Grid'

    assert main(["--root", str(root), "inspect", "--objects", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["status"], data["complete"], data["backend"]) == ("ok", True, "wpf")
    assert [n["label"] for n in data["results"]][1:3] == [
        'WPFObject("Grid", "")',
        'WPFObject("saveButton")',
    ]
    assert all(node["peerless"] for node in data["results"])
    assert data["windows"][0]["status"] == "ok"
    assert "hunter2" not in json.dumps(data)

    assert main(["--root", str(root), "inspect", "--objects", "--json", "--search", "save"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert [n["xName"] for n in found["results"]] == ["saveButton"]
    assert found["traversal"]["filtered"] == found["traversal"]["visited"] - 1


def test_objects_json_without_the_inspector_is_unavailable_not_empty(monkeypatch, capsys, tmp_path):
    import json

    from wintestkit.cli import main

    fake = FakeApp(monkeypatch, _tree())
    root = _project(tmp_path, monkeypatch, fake, enabled=False)
    assert main(["--root", str(root), "inspect", "--objects", "--json"]) == 3
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "partial" and data["complete"] is False and data["results"] == []
    assert data["windows"][0]["status"] == "unavailable"
    assert "inspector.enabled" in data["windows"][0]["reason"]
    assert main(["--root", str(root), "inspect", "--objects", "--json", "--search", "x"]) == 3
    capsys.readouterr()
