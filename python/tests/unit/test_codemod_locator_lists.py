"""Tests for the locator source codemod."""

import ast
import importlib.util
import os
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "locator_lists", Path(__file__).resolve().parents[3] / "scripts/codemods/locator_lists.py"
)
assert spec and spec.loader
codemod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(codemod)


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("Value", "ValueValue"),
        ("IsEnabled", "IsEnabled"),
        ("Alias", "Alias"),
        ("clr:Value", "Value"),
        ("clr:Name", "WPFControlName"),
        ("type:Name", "ClrClassName"),
        ("type:FullName", "ClrFullClassName"),
        ("type:Is", "ClrInstanceOf"),
        ("type:Name@DataContext", "DataContext.ClrClassName"),
        ("type:FullName@DataContext", "DataContext.ClrFullClassName"),
        ("wpf:Text", "WPFControlText"),
        ("wpf:Ordinal", "WPFControlOrdinalNo"),
        ("wpf:OrdinalNo", "WPFControlOrdinalNo"),
        ("wpf:AutomationId", "AutomationId"),
    ],
)
def test_mapping(key, expected):
    assert codemod.bare_name(key) == expected


def test_shapes_order_nested_and_alternatives():
    source = 'wtk.Button(within=Element(name="P"), name=f(), where={"Value": v}, timeout=2, any_of=[{"automation_id": "x"}, {"Name": "y", "HelpText": "z"}])'
    result, reports, count = codemod.convert(source)
    assert not reports and count == 2
    assert (
        result
        == 'wtk.Button(["Name", "ValueValue"], [f(), v], within=Element("Name", "P"), timeout=2, any_of=[("AutomationId", "x"), (["Name", "HelpText"], ["y", "z"])])'
    )
    assert codemod.convert(result)[0] == result


def test_filter_and_window():
    result, _, _ = codemod.convert(
        'x.filter(name="A", class_name="B"); Window(title="X", process=p)'
    )
    assert result == 'x.filter(["Name", "ClassName"], ["A", "B"]); Window("Name", "X", process=p)'
    source = 'x.filter(name="a", other=1)'
    assert codemod.convert(source)[0] == source


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("Element(where=x)", "where is not a dict literal"),
        ("Element(where={x: 1})", "where has non-literal keys"),
        ('Element(where={"field:X": 1})', "no bare equivalent"),
        ('Element(name="x", where={"Name": "y"})', "duplicate property"),
        ('Element("Name", "x", name="y")', "positional arguments"),
        ("Element(**x)", "positional arguments"),
        ("Element(index=1)", "no property keywords"),
    ],
)
def test_skips(source, reason):
    result, reports, count = codemod.convert(source)
    assert result == source and count == 0
    assert reason in reports[0]


def test_decorated_functions_remain_intact():
    source = '@pytest.mark.parametrize("x", [1])\ndef f(x):\n    return Element(name=x)\n'
    result, _, _ = codemod.convert(source)
    assert result == source.replace("name=x", '"Name", x')


def test_calls_in_decorators():
    source = '@mark.parametrize("x", [Element(name="A")])\ndef f(x):\n    pass\n'
    result, _, count = codemod.convert(source)
    assert result == source.replace('name="A"', '"Name", "A"')
    assert count == 1


def test_prefix_suggestions_match_codemod():
    from wintestkit.engine.names import resolve_name
    from wintestkit.errors import InvalidLocatorError

    for key in (
        "type:Name@DataContext",
        "type:FullName@DataContext",
        "wpf:OrdinalNo",
        "wpf:AutomationId",
        "clr:Name",
        "clr:Value",
        "wpf:Text",
        "type:Is",
    ):
        with pytest.raises(InvalidLocatorError) as error:
            resolve_name(key)
        assert repr(codemod.bare_name(key)) in str(error.value)


def run_codemod(monkeypatch, *paths):
    monkeypatch.setattr(sys, "argv", ["locator_lists.py", *(str(path) for path in paths)])
    return codemod.main()


def test_discovery_prunes_protected_directories(tmp_path, monkeypatch, capsys):
    source = b'Button(name="A")\n'
    paths = [
        "pkg/a.py",
        ".venv/Lib/site-packages/x.py",
        "env2/y.py",
        "node_modules/z.py",
        ".hidden/w.py",
        "site-packages/v.py",
        "build/b.py",
        "dist/d.py",
        "project.egg-info/e.py",
        "__pycache__/c.py",
    ]
    for name in paths:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source)
    (tmp_path / "env2/pyvenv.cfg").write_text("", encoding="utf-8")
    assert run_codemod(monkeypatch, tmp_path) == 0
    assert (tmp_path / paths[0]).read_bytes() == b'Button("Name", "A")\n'
    for name in paths[1:]:
        assert (tmp_path / name).read_bytes() == source
    output = capsys.readouterr().out
    assert "1 files changed, 1 calls rewritten" in output
    assert "virtual environment" in output and "site-packages" in output


def test_explicit_protected_files_are_skipped(tmp_path, monkeypatch, capsys):
    env = tmp_path / "env"
    site = tmp_path / "site-packages"
    env.mkdir()
    site.mkdir()
    (env / "pyvenv.cfg").write_text("", encoding="utf-8")
    files = [env / "x.py", site / "y.py"]
    for path in files:
        path.write_bytes(b'Button(name="A")\n')
    assert run_codemod(monkeypatch, *files) == 0
    assert all(path.read_bytes() == b'Button(name="A")\n' for path in files)
    output = capsys.readouterr().out
    assert "Skipped 1: virtual environment" in output
    assert "Skipped 1: site-packages" in output


def test_hardlinked_file_is_skipped(tmp_path, monkeypatch, capsys):
    source = b'Button(name="A")\n'
    path = tmp_path / "a.py"
    partner = tmp_path / "partner.txt"
    path.write_bytes(source)
    os.link(path, partner)
    assert run_codemod(monkeypatch, path) == 0
    assert path.read_bytes() == partner.read_bytes() == source
    assert "Skipped 1: hardlinked file" in capsys.readouterr().out


def test_rewrite_replaces_file_and_preserves_crlf(tmp_path, monkeypatch):
    path = tmp_path / "a.py"
    path.write_bytes(b'Button(name="A")\r\npass\r\n')
    inode = path.stat().st_ino
    assert run_codemod(monkeypatch, path) == 0
    assert path.read_bytes() == b'Button("Name", "A")\r\npass\r\n'
    assert path.stat().st_ino != inode


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("find_child(p, 'WndClass', 'Dialog')", "\"ClassName\", 'Dialog'"),
        ("find_child(p, 'ControlId', 42)", '"AutomationId", "42"'),
        ("find_child(p, 'Visible', 'True')", '"IsVisible", True'),
        ("find_child(p, 'Enabled', 'False')", '"IsEnabled", False'),
        ("find_child(p, 'VisibleOnScreen', 'True')", '"VisibleOnScreen", True'),
        ("find_child(p, 'WPFControlOrdinalNo', '2')", '"WPFControlOrdinalNo", 2'),
        ("find_child(p, 'DataContext.Count', '42')", 'AsText("42")'),
        ("find_child(p, 'WndCaption', '&Save && Exit')", '"Name", "Save & Exit"'),
        ("find_child(p, 'WndClass', 'Dial*')", 're.compile(r"^Dial.*\\Z", re.DOTALL)'),
        ("find_child(p, 'Name', 'WPFObject(\"Button\", \"OK\", 2)')", '"WPFControlOrdinalNo"'),
    ],
)
def test_legacy_finder_conversion_is_idempotent(tmp_path, monkeypatch, source, expected):
    path = tmp_path / "example.py"
    path.write_text(source + "\n", encoding="utf-8")
    assert run_codemod(monkeypatch, path) == 0
    result = path.read_text(encoding="utf-8")
    assert expected in result
    assert run_codemod(monkeypatch, path) == 0
    assert path.read_text(encoding="utf-8") == result


def test_generated_strings_and_source_values(tmp_path, monkeypatch):
    path = tmp_path / "quotes.py"
    path.write_text("Button(name='Save')\nfind_child(p, 'WndCaption', '&Save')\n", encoding="utf-8")
    assert run_codemod(monkeypatch, path) == 0
    result = path.read_text(encoding="utf-8")
    assert result == 'Button("Name", \'Save\')\nfind_child(p, "Name", "Save")\n'
    assert run_codemod(monkeypatch, path) == 0
    assert path.read_text(encoding="utf-8") == result
    assert codemod.string_literal('say "hi"') == "'say \"hi\"'"
    assert ast.literal_eval(codemod.string_literal("both \" and '")) == "both \" and '"


def test_wildcard_regex_with_quotes_and_newlines(tmp_path, monkeypatch):
    import re

    path = tmp_path / "regex.py"
    value = 'A"\\B\n*'
    path.write_text(f"find_child(p, 'WndClass', {value!r})\n", encoding="utf-8")
    assert run_codemod(monkeypatch, path) == 0
    result = path.read_text(encoding="utf-8")
    assert 're.compile(r"' in result
    call = ast.parse(result).body[-1].value
    pattern = eval(compile(ast.Expression(call.args[2]), "<test>", "eval"), {"re": re})
    assert pattern.fullmatch('A"\\B\nanything')
    assert run_codemod(monkeypatch, path) == 0
    assert path.read_text(encoding="utf-8") == result
