"""Freshness across independent loaders in one process."""

import importlib
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from wintestkit import runtime
from wintestkit.cli import main
from wintestkit.config import load_config
from wintestkit.targets import ModuleLoader


@pytest.fixture
def isolated_modules(tmp_path: Path) -> Iterator[None]:
    paths = sys.path[:]
    modules = dict(sys.modules)
    yield
    sys.path[:] = paths
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if file and Path(file).resolve().is_relative_to(tmp_path):
            del sys.modules[name]
    for name, module in modules.items():
        if name not in sys.modules:
            sys.modules[name] = module
    runtime.reset()


def test_new_loader_reloads_changed_dependency_and_keeps_unchanged_identity(
    tmp_path: Path, isolated_modules: None
) -> None:
    dependency = tmp_path / "loader_dep.py"
    dependency.write_text("VALUE = 'old'\n", encoding="utf-8")
    page = tmp_path / "loader_page.py"
    page.write_text("from loader_dep import VALUE\n", encoding="utf-8")
    first = ModuleLoader(load_config(tmp_path))
    original = first.load(page)
    unchanged = ModuleLoader(load_config(tmp_path))
    assert unchanged.load(page) is original
    assert unchanged.generation == 0
    dependency.write_text("VALUE = 'new value'\n", encoding="utf-8")
    second = ModuleLoader(load_config(tmp_path))
    assert second.load(page).VALUE == "new value"
    assert second.generation == 1
    assert not second.refresh(force=True)


def test_unrecorded_import_is_purged(tmp_path: Path, isolated_modules: None) -> None:
    page = tmp_path / "unrecorded_page.py"
    page.write_text("VALUE = 1\n", encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    original = importlib.import_module("unrecorded_page")
    page.write_text("VALUE = 222\n", encoding="utf-8")
    loader = ModuleLoader(load_config(tmp_path))
    current = loader.load(page)
    assert current is not original and current.VALUE == 222
    assert loader.generation == 1


def test_a_batch_loads_what_single_loads_give(tmp_path: Path, isolated_modules: None) -> None:
    (tmp_path / "batch_shared.py").write_text("VALUE = 'old'\n", encoding="utf-8")
    pages = [tmp_path / f"batch_page_{number}.py" for number in range(5)]
    for number, page in enumerate(pages):
        page.write_text(f"from batch_shared import VALUE\nNUMBER = {number}\n", encoding="utf-8")
    loader = ModuleLoader(load_config(tmp_path))
    with loader.batch():
        modules = [loader.load(page) for page in pages]
    assert [(module.VALUE, module.NUMBER) for module in modules] == [
        ("old", number) for number in range(5)
    ]
    assert [loader.load(page) for page in pages] == modules
    # The imports of a batch are recorded too, so another loader sees that one is out of date.
    (tmp_path / "batch_shared.py").write_text("VALUE = 'new value'\n", encoding="utf-8")
    other = ModuleLoader(load_config(tmp_path))
    with other.batch():
        assert [other.load(page).VALUE for page in pages] == ["new value"] * 5


def test_an_edit_of_the_same_size_within_a_second_is_seen(
    tmp_path: Path, isolated_modules: None
) -> None:
    """Python's own bytecode check misses it: it compares whole seconds and the size."""
    page, other = tmp_path / "quick_page.py", tmp_path / "quick_other.py"
    page.write_text("VALUE = 1\n", encoding="utf-8")
    other.write_text("VALUE = 5\n", encoding="utf-8")
    second = 1_700_000_000 * 10**9
    os.utime(page, ns=(second, second))
    loader = ModuleLoader(load_config(tmp_path))
    assert (loader.load(page).VALUE, loader.load(other).VALUE) == (1, 5)
    page.write_text("VALUE = 2\n", encoding="utf-8")
    os.utime(page, ns=(second + 1000, second + 1000))
    assert loader.refresh(force=True)
    assert (loader.load(page).VALUE, loader.load(other).VALUE) == (2, 5)


def test_cli_suggest_then_edit_then_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    isolated_modules: None,
) -> None:
    from test_locate import ref_of
    from test_ownership import fixture

    project = fixture(tmp_path, monkeypatch, clear_left=True)
    ref = ref_of(project, project.nodes["clear"])
    assert main(["--root", str(tmp_path), "suggest", "--ref", ref, "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    candidate = result["results"][0]["ownership"]["recommendations"][0]["candidate"]
    page = tmp_path / "page.py"
    source = page.read_text(encoding="utf-8")
    anchor = '    suggestion = Button("Name", "Scoped suggestion")'
    assert source.count(anchor) == 1
    page.write_text(
        source.replace(anchor, anchor + "\n    clear = " + candidate["code"]), encoding="utf-8"
    )
    assert (
        main(["--root", str(tmp_path), "check", "page.py::FixturePage.right.clear", "--json"]) == 0
    )
    result = json.loads(capsys.readouterr().out)
    assert result["results"][0]["status"] == "found"
