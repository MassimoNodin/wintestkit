import ast
import re
import tomllib
from pathlib import Path

import pytest
import yaml

from wintestkit.cli import main
from wintestkit.commands.init import skill_files
from wintestkit.config import load_config


def test_init_without_app_leaves_application_unconfigured(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path)]) == 0
    assert load_config(tmp_path).app is None
    assert "YourApp.exe" not in (tmp_path / "wintestkit.local.yaml").read_text(encoding="utf-8")


@pytest.mark.parametrize("arguments", [[], ["--app", "C:/Apps/My App.exe"]])
def test_init_writes_repository_defaults(tmp_path: Path, arguments: list[str]) -> None:
    assert main(["init", str(tmp_path), *arguments]) == 0
    shared = yaml.safe_load((tmp_path / "wintestkit.yaml").read_text(encoding="utf-8"))
    assert shared == {"launch": "per-test", "timeout": 10, "backend": "auto"}
    text = (tmp_path / "wintestkit.yaml").read_text(encoding="utf-8")
    assert text.count("#") == 4
    defaults = load_config(tmp_path / "empty")
    config = tomllib.loads((tmp_path / "pyproject.toml").read_text(encoding="utf-8"))
    assert "wintestkit" not in config.get("tool", {})
    loaded = load_config(tmp_path)
    assert loaded.launch == "per-test"
    assert loaded.timeout == 10.0
    assert (loaded.launch, loaded.timeout, loaded.backend) == (
        defaults.launch,
        defaults.timeout,
        defaults.backend,
    )
    assert loaded.screenshots == "on-failure"


@pytest.mark.parametrize("arguments", [[], ["--force"]])
def test_init_preserves_existing_repository_settings(tmp_path: Path, arguments: list[str]) -> None:
    shared = "# Team settings\ntimeout: 25\nscreenshots: off\nlaunch: per-session\n"
    shared_path = tmp_path / "wintestkit.yaml"
    shared_path.write_text(shared, encoding="utf-8")
    assert main(["init", str(tmp_path), *arguments]) == 0
    assert shared_path.read_text(encoding="utf-8") == shared


def test_init_creates_a_valid_starter_project(tmp_path: Path) -> None:
    root = tmp_path / "new project"
    assert main(["init", str(root), "--app", "C:/Apps/My App.exe"]) == 0
    config = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert "wintestkit" not in config.get("tool", {})
    loaded = load_config(root)
    assert loaded.app is not None
    assert loaded.app.path == Path("C:/Apps/My App.exe")
    assert "My App.exe" not in (root / "wintestkit.yaml").read_text(encoding="utf-8")
    assert config["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]
    for relative in ["pages/main.py", "flows/main.py", "tests/test_smoke.py"]:
        ast.parse((root / relative).read_text(encoding="utf-8"))
    page = (root / "pages/main.py").read_text(encoding="utf-8")
    assert 'Window(process="My App.exe", index=0)' in page
    assert "Code.exe" not in page
    assert "TODO" not in page
    assert "class MainPage(Page)" in page
    assert (root / ".gitignore").read_text(encoding="utf-8").splitlines() == [
        "wintestkit.local.toml",
        "wintestkit.local.yaml",
        ".venv/",
        "__pycache__/",
        ".pytest_cache/",
        ".ruff_cache/",
        "wtk-report/",
        "wtk-results/",
    ]


@pytest.mark.parametrize("ending", ["", "\n"])
def test_init_extends_existing_gitignore_without_duplicates(tmp_path: Path, ending: str) -> None:
    ignore_path = tmp_path / ".gitignore"
    original = "# Keep my rules\ncustom-output/\nwintestkit.local.toml\nwtk-report/" + ending
    ignore_path.write_text(original, encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 0
    updated = ignore_path.read_text(encoding="utf-8")
    assert updated.startswith(original + ("" if ending else "\n"))
    assert updated.splitlines().count("wintestkit.local.toml") == 1
    assert updated.splitlines().count("wtk-report/") == 1
    assert "wtk-results/" in updated.splitlines()
    assert main(["init", str(tmp_path), "--force"]) == 0
    assert ignore_path.read_text(encoding="utf-8") == updated


def test_init_preserves_existing_metadata_and_python_files(tmp_path: Path) -> None:
    config_path = tmp_path / "pyproject.toml"
    config_path.write_text(
        '[project]\nname = "mine"\n[tool.pytest.ini_options]\naddopts = "-q"\n', encoding="utf-8"
    )
    page = tmp_path / "pages" / "main.py"
    page.parent.mkdir()
    page.write_text("custom = True\n", encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 0
    assert main(["init", str(tmp_path)]) == 0
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert config["project"]["name"] == "mine"
    assert config["tool"]["pytest"]["ini_options"]["addopts"] == "-q"
    assert page.read_text(encoding="utf-8") == "custom = True\n"
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8").count("wtk-report/") == 1


def test_force_replaces_only_starter_files(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path), "--app", "C:/Original.exe"]) == 0
    page = tmp_path / "pages" / "main.py"
    page.write_text("custom = True\n", encoding="utf-8")
    assert main(["init", str(tmp_path), "--force", "--app", "C:/Replacement.exe"]) == 0
    assert 'Window(process="Original.exe", index=0)' in page.read_text(encoding="utf-8")
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.path == Path("C:/Original.exe")


def test_init_rejects_invalid_toml_without_modifying_it(tmp_path: Path) -> None:
    config_path = tmp_path / "pyproject.toml"
    config_path.write_text("[broken", encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 2
    assert config_path.read_text(encoding="utf-8") == "[broken"
    assert not (tmp_path / "pages").exists()


@pytest.mark.parametrize(
    "source",
    [
        'tool = "scalar"',
        "[tool]\npytest = 1",
        "[tool]\nwintestkit = false",
        "tool = { pytest = {} }",
    ],
)
def test_init_rejects_incompatible_tables_without_writes(tmp_path: Path, source: str) -> None:
    config_path = tmp_path / "pyproject.toml"
    config_path.write_text(source, encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 2
    assert config_path.read_text(encoding="utf-8") == source
    assert not (tmp_path / "pages").exists()


SKILL = ".claude/skills/wintestkit-tests"


def _tree(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def test_init_writes_the_agent_skill(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path)]) == 0
    written = _tree(tmp_path / SKILL)
    assert written == skill_files()
    assert "SKILL.md" in written
    assert written["SKILL.md"].startswith("---\nname: wintestkit-tests\ndescription: ")
    assert {"references/api.md", "references/fixing-breakages.md"} <= written.keys()
    assert "references/migration.md" in written


def test_skill_is_not_overwritten_unless_forced(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path)]) == 0
    skill = tmp_path / SKILL / "SKILL.md"
    skill.write_text("my notes\n", encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 0
    assert skill.read_text(encoding="utf-8") == "my notes\n"
    assert main(["init", str(tmp_path), "--force"]) == 0
    assert skill.read_text(encoding="utf-8") == skill_files()["SKILL.md"]


def test_every_shipped_copy_of_the_skill_is_identical() -> None:
    """``skills/wintestkit-tests`` is canonical; run ``python scripts/sync_skill.py`` to update."""
    repo = Path(__file__).resolve().parents[3]
    canonical = repo / "skills" / "wintestkit-tests"
    if not canonical.is_dir():
        pytest.skip("not running from a repository checkout")
    expected = _tree(canonical)
    assert expected == skill_files(), "packaged copy differs: run python scripts/sync_skill.py"
    example = repo / "examples" / "calculator-tests" / ".claude" / "skills" / "wintestkit-tests"
    assert _tree(example) == expected, "example copy differs: run python scripts/sync_skill.py"


def test_skill_links_resolve_and_sizes_are_reasonable() -> None:
    written = skill_files()
    body = written["SKILL.md"]
    assert len(body.splitlines()) < 300
    for target in re.findall(r"\]\((references/[^)#]+)", body):
        assert target in written


@pytest.mark.parametrize("arguments", [[], ["--app", "C:/Apps/run.bat"]])
def test_without_a_process_name_the_starter_uses_the_configured_app(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    assert main(["init", str(tmp_path), *arguments]) == 0
    assert "Created " + str(tmp_path / "pyproject.toml") in capsys.readouterr().out
    page = (tmp_path / "pages/main.py").read_text(encoding="utf-8")
    ast.parse(page)
    assert "window = Window(index=0)" in page
    assert "TODO" not in page
    test = (tmp_path / "tests/test_smoke.py").read_text(encoding="utf-8")
    ast.parse(test)
    assert "expect(MainPage(app).window).to_be_visible()" in test


def _app_path(root: Path) -> Path | None:
    app = load_config(root).app
    return app.path if app is not None else None


def test_the_app_can_be_chosen_with_a_second_init(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", str(tmp_path)]) == 0
    page = (tmp_path / "pages/main.py").read_text(encoding="utf-8")
    assert main(["init", str(tmp_path), "--app", "C:/App.exe", "--args", "/sandbox"]) == 0
    local = tmp_path / "wintestkit.local.yaml"
    assert f"Updated {local}" in capsys.readouterr().out
    config = load_config(tmp_path)
    assert config.app is not None
    assert (config.app.path, config.app.args) == (Path("C:/App.exe"), ("/sandbox",))
    assert "{}" not in local.read_text(encoding="utf-8")
    assert (tmp_path / "pages/main.py").read_text(encoding="utf-8") == page

    assert main(["init", str(tmp_path), "--app", "C:/Other.exe"]) == 0
    assert "keeps its application (C:/App.exe)" in capsys.readouterr().out
    assert _app_path(tmp_path) == Path("C:/App.exe")


def test_a_second_init_keeps_other_local_settings(tmp_path: Path) -> None:
    local = tmp_path / "wintestkit.local.yaml"
    local.write_text("# mine\ntimeout: 25", encoding="utf-8")
    assert main(["init", str(tmp_path), "--app", "C:/App.exe"]) == 0
    assert local.read_text(encoding="utf-8") == '# mine\ntimeout: 25\napp:\n  path: "C:/App.exe"\n'
    assert load_config(tmp_path).timeout == 25


@pytest.mark.parametrize("text", ["{timeout: 25}\n", "- a list\n", "broken: [\n"])
def test_local_settings_that_cannot_be_extended_are_left_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    local = tmp_path / "wintestkit.local.yaml"
    local.write_text(text, encoding="utf-8")
    assert main(["init", str(tmp_path), "--app", "C:/App.exe"]) == 2
    assert "wintestkit.local.yaml" in capsys.readouterr().err
    assert local.read_text(encoding="utf-8") == text


OLD_PAGE = '''"""Starter page: adjust the window locator for your application."""

from wintestkit import Page, Window


class MainPage(Page):
    # The main window of the configured app. Refine the locator if the app has several windows.
    # TODO: set the process name of your app (for example Orders.exe).
    window = Window(process="TODO: set your app process", index=0)
'''
OLD_TEST = """import pytest


def test_main_window_is_visible():
    pytest.fail(
        "No application is configured. Set app.path in wintestkit.local.yaml (or run "
        "`wtk init --app PATH`) and set the window locator in pages/main.py."
    )
"""


@pytest.mark.parametrize("edited", [False, True])
def test_starters_of_earlier_versions_are_replaced_unless_edited(
    tmp_path: Path, edited: bool
) -> None:
    page, test = tmp_path / "pages/main.py", tmp_path / "tests/test_smoke.py"
    for path, text in ((page, OLD_PAGE), (test, OLD_TEST)):
        path.parent.mkdir()
        path.write_text(text + ("# mine\n" if edited else ""), encoding="utf-8")
    assert main(["init", str(tmp_path), "--app", "C:/App.exe"]) == 0
    assert ('Window(process="App.exe", index=0)' in page.read_text(encoding="utf-8")) is not edited
    assert ("pytest.fail(" in test.read_text(encoding="utf-8")) is edited


def test_init_reports_updated_for_an_existing_pyproject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "test"\n', encoding="utf-8")
    assert main(["init", str(tmp_path), "--app", "C:/App.exe"]) == 0
    assert "Updated " + str(tmp_path / "pyproject.toml") in capsys.readouterr().out


def test_init_records_launch_arguments(tmp_path: Path) -> None:
    assert (
        main(["init", str(tmp_path), "--app", "C:/App.exe", "--args", '/sandbox --name "a b"']) == 0
    )
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.args == ("/sandbox", "--name", "a b")
    assert 'Window(process="App.exe", index=0)' in (tmp_path / "pages/main.py").read_text(
        encoding="utf-8"
    )


def test_init_args_need_an_app(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path), "--args", "/sandbox"]) != 0


def test_init_reports_next_steps_and_gitignore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", str(tmp_path), "--app", "C:/App.exe"]) == 0
    output = capsys.readouterr().out
    assert "select your app" not in output
    assert "Created " + str(tmp_path / ".gitignore") in output
    (tmp_path / ".gitignore").write_text("existing\n", encoding="utf-8")
    assert main(["init", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "Updated " + str(tmp_path / ".gitignore") in output
    assert "select your app" not in output


def test_init_prompts_for_missing_app(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", str(tmp_path)]) == 0
    assert "select your app" in capsys.readouterr().out


def test_agents_pointer_is_opt_in_and_idempotent(tmp_path: Path) -> None:
    assert main(["init", str(tmp_path)]) == 0
    path = tmp_path / "AGENTS.md"
    assert not path.exists()
    original = b"# Team instructions\r\nKeep this."
    path.write_bytes(original)
    assert main(["init", str(tmp_path), "--agents-md"]) == 0
    added = path.read_bytes()
    assert added.startswith(original + b"\r\n\r\n")
    assert b".claude/skills/wintestkit-tests/SKILL.md" in added
    assert b"docs/guide/coding-agents.md" in added
    assert main(["init", str(tmp_path), "--agents-md"]) == 0
    assert path.read_bytes() == added


def test_agents_force_updates_only_marked_block(tmp_path: Path) -> None:
    path = tmp_path / "AGENTS.md"
    path.write_bytes(
        b"before\r\n<!-- wintestkit:begin -->\r\nold\r\n<!-- wintestkit:end -->\r\nafter"
    )
    assert main(["init", str(tmp_path), "--agents-md"]) == 0
    assert b"old" in path.read_bytes()
    assert main(["init", str(tmp_path), "--agents-md", "--force"]) == 0
    updated = path.read_bytes()
    assert updated.startswith(b"before\r\n<!-- wintestkit:begin -->\r\n")
    assert updated.endswith(b"<!-- wintestkit:end -->\r\nafter")
    assert b"old" not in updated
    assert main(["init", str(tmp_path), "--agents-md", "--force"]) == 0
    assert path.read_bytes() == updated


def test_agents_malformed_markers_are_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "AGENTS.md"
    original = b"instructions\n<!-- wintestkit:begin -->\nkeep"
    path.write_bytes(original)
    assert main(["init", str(tmp_path), "--agents-md", "--force"]) == 0
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("app", "expected"),
    [
        ("C:/no/such/Orders.exe", "doesn't exist on this PC yet. Check the path."),
        ("C:/Windows", "is a folder. Set app.path to the application's .exe file in it."),
        ("C:/Windows/win.ini", "isn't an .exe file. Check the path."),
        ("C:/Windows/notepad.exe", ""),
    ],
)
def test_init_questions_a_path_that_is_no_program(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], app: str, expected: str
) -> None:
    assert main(["init", str(tmp_path), "--app", app]) == 0
    out = capsys.readouterr().out
    assert app in (tmp_path / "wintestkit.local.yaml").read_text(encoding="utf-8")
    if expected:
        assert f"{Path(app)} {expected}" in out
    else:
        assert str(Path(app)) not in out
    assert "install wintestkit" not in out
