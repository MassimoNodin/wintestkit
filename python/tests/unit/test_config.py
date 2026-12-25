"""Unit tests for the configuration loader."""

from pathlib import Path

import pytest

from wintestkit.config import find_project_root, load_config
from wintestkit.errors import ConfigError

ENV_VARS = [
    "WTK_APP_PATH",
    "WTK_LAUNCH",
    "WTK_TIMEOUT",
    "WTK_BACKEND",
    "WTK_INPUT_MODE",
    "WTK_ACTIONABILITY",
    "WTK_SCREENSHOTS",
    "WTK_SCREENSHOTS_DESKTOP",
    "WTK_REPLAY",
    "WTK_REPLAY_FPS",
    "WTK_REPLAY_SCOPE",
    "WTK_REPLAY_MAX_FRAMES",
    "WTK_REPLAY_MAX_BYTES",
]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def write_pyproject(directory: Path, body: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pyproject.toml").write_text(body, encoding="utf-8")
    return directory


FULL = """
[project]
name = "demo"

[tool.wintestkit]
launch = "per-test"
timeout = 5
input_mode = "mouse"
screenshots = "every-step"
report_dir = "out/report"
highlight_actions = true
slow_mo_ms = 250
python_paths = [".", "lib"]

[tool.wintestkit.app]
path = "bin/App.exe"
args = ["--fast", "x"]
cwd = "work"
env = { A = "1" }
process = "Other.exe"
startup_timeout = 12.5
close_timeout = 3
"""


def test_defaults_without_pyproject(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.found is False
    assert config.root == tmp_path.resolve()
    assert config.app is None
    assert config.launch == "per-test"
    assert config.timeout == 10.0
    assert config.backend == "auto"
    assert config.input_mode == "mouse"
    assert config.screenshots == "on-failure"
    assert config.screenshots_desktop is False
    assert config.report_dir == tmp_path.resolve() / "wtk-report"
    assert config.highlight_actions is False
    assert config.highlight_color == "#FF0000"
    assert config.slow_mo_ms == 0
    assert config.python_paths == (tmp_path.resolve(),)
    assert (config.replay, config.replay_fps, config.replay_scope) == ("off", 15.0, "window")
    assert config.replay_color == "#0064C2"
    assert (config.replay_max_frames, config.replay_max_bytes) == (3000, 104857600)


def test_backend_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "wintestkit.yaml").write_text("backend: auto\n", encoding="utf-8")
    assert load_config(tmp_path).backend == "auto"
    monkeypatch.setenv("WTK_BACKEND", "uia")
    assert load_config(tmp_path).backend == "uia"
    monkeypatch.setenv("WTK_BACKEND", "invalid")
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_replay_config_and_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_pyproject(
        tmp_path,
        '[tool.wintestkit]\nreplay = "retain-on-failure"\nreplay_fps = 12\nreplay_scope = "desktop"\nreplay_color = "#d6409f"\nreplay_max_frames = 40\nreplay_max_bytes = 4096\n',
    )
    cfg = load_config(tmp_path)
    assert cfg.replay_color == "#D6409F"
    assert (cfg.replay, cfg.replay_fps, cfg.replay_scope) == ("retain-on-failure", 12.0, "desktop")
    assert (cfg.replay_max_frames, cfg.replay_max_bytes) == (40, 4096)
    monkeypatch.setenv("WTK_REPLAY", "on")
    monkeypatch.setenv("WTK_REPLAY_FPS", "25")
    monkeypatch.setenv("WTK_REPLAY_SCOPE", "window")
    assert load_config(tmp_path).replay == "on"
    assert load_config(tmp_path).replay_fps == 25.0
    assert load_config(tmp_path).replay_scope == "window"


def test_replay_modes_in_yaml(tmp_path: Path) -> None:
    for mode in ["on", "off", "retain-on-failure"]:
        (tmp_path / "wintestkit.yaml").write_text(f"replay: {mode}\n", encoding="utf-8")
        assert load_config(tmp_path).replay == mode


def test_bad_replay_limits(tmp_path: Path) -> None:
    for body in [
        "replay_fps = 31",
        "replay_fps = 0",
        "replay_max_frames = 0",
        "replay_max_bytes = -1",
    ]:
        write_pyproject(tmp_path, f"[tool.wintestkit]\n{body}\n")
        with pytest.raises(ConfigError):
            load_config(tmp_path)


def test_pyproject_without_wintestkit_table_is_not_found(tmp_path: Path) -> None:
    write_pyproject(tmp_path, '[project]\nname = "x"\n')
    config = load_config(tmp_path)
    assert config.found is False
    assert find_project_root(tmp_path) is None


def test_every_key(tmp_path: Path) -> None:
    root = write_pyproject(tmp_path, FULL).resolve()
    config = load_config(tmp_path)
    assert config.found is True
    assert config.root == root
    assert config.launch == "per-test"
    assert config.timeout == 5.0
    assert config.input_mode == "mouse"
    assert config.screenshots == "every-step"
    assert config.report_dir == root / "out" / "report"
    assert config.highlight_actions is True
    assert config.slow_mo_ms == 250
    assert config.python_paths == (root, root / "lib")
    assert config.app is not None
    assert config.app.path == root / "bin" / "App.exe"
    assert config.app.args == ("--fast", "x")
    assert config.app.cwd == root / "work"
    assert dict(config.app.env) == {"A": "1"}
    assert config.app.process == "Other.exe"
    assert config.app.process_name == "Other.exe"
    assert config.app.startup_timeout == 12.5
    assert config.app.close_timeout == 3.0


def test_process_name_falls_back_to_path_name(tmp_path: Path) -> None:
    write_pyproject(tmp_path, '[tool.wintestkit.app]\npath = "bin/DemoApp.exe"\n')
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.process_name == "DemoApp.exe"
    assert config.app.startup_timeout == 30.0
    assert config.app.close_timeout == 10.0


def test_process_name_needs_process_or_path(tmp_path: Path) -> None:
    write_pyproject(tmp_path, "[tool.wintestkit.app]\nargs = []\n")
    config = load_config(tmp_path)
    assert config.app is not None
    with pytest.raises(ConfigError):
        _ = config.app.process_name


def test_load_from_subdirectory_and_file(tmp_path: Path) -> None:
    root = write_pyproject(tmp_path, FULL).resolve()
    nested = root / "tests" / "deep"
    nested.mkdir(parents=True)
    test_file = nested / "test_x.py"
    test_file.write_text("", encoding="utf-8")
    assert find_project_root(nested) == root
    assert load_config(nested).root == root
    assert load_config(test_file).root == root


def test_nearest_pyproject_with_table_wins(tmp_path: Path) -> None:
    write_pyproject(tmp_path, FULL)
    inner = write_pyproject(tmp_path / "inner", "[tool.wintestkit]\ntimeout = 2\n").resolve()
    assert load_config(inner).root == inner
    assert load_config(inner).timeout == 2.0


def test_environment_overrides_pyproject(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_pyproject(tmp_path, FULL)
    monkeypatch.setenv("WTK_TIMEOUT", "7.5")
    monkeypatch.setenv("WTK_LAUNCH", "attach")
    monkeypatch.setenv("WTK_INPUT_MODE", "pattern")
    monkeypatch.setenv("WTK_SCREENSHOTS", "off")
    monkeypatch.setenv("WTK_APP_PATH", "elsewhere/Other.exe")
    config = load_config(tmp_path)
    assert config.timeout == 7.5
    assert config.launch == "attach"
    assert config.input_mode == "pattern"
    assert config.screenshots == "off"
    assert config.app is not None
    assert config.app.path == tmp_path.resolve() / "elsewhere" / "Other.exe"
    assert config.app.args == ("--fast", "x")  # other app keys survive


def test_overrides_beat_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_pyproject(tmp_path, FULL)
    monkeypatch.setenv("WTK_TIMEOUT", "7.5")
    config = load_config(tmp_path, {"timeout": 1.5, "app.process": "Z.exe", "slow_mo_ms": None})
    assert config.timeout == 1.5
    assert config.slow_mo_ms == 250  # None overrides are ignored
    assert config.app is not None
    assert config.app.process == "Z.exe"


def test_env_app_path_creates_app_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WTK_APP_PATH", str(tmp_path / "A.exe"))
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.path == tmp_path / "A.exe"


def test_absolute_paths_are_kept(tmp_path: Path) -> None:
    absolute = (tmp_path / "abs" / "App.exe").resolve()
    write_pyproject(
        tmp_path,
        f'[tool.wintestkit]\nreport_dir = "{absolute.parent.as_posix()}"\n'
        f'[tool.wintestkit.app]\npath = "{absolute.as_posix()}"\n',
    )
    config = load_config(tmp_path)
    assert config.report_dir == absolute.parent
    assert config.app is not None
    assert config.app.path == absolute


def test_unknown_top_level_key(tmp_path: Path) -> None:
    write_pyproject(tmp_path, "[tool.wintestkit]\nbogus = 1\n")
    with pytest.raises(ConfigError, match=r"line 2: bogus is an unknown setting") as exc_info:
        load_config(tmp_path)
    assert exc_info.value.key == "bogus"


def test_unknown_app_key(tmp_path: Path) -> None:
    write_pyproject(tmp_path, "[tool.wintestkit.app]\nbogus = 1\n")
    with pytest.raises(ConfigError, match=r"app\.bogus") as exc_info:
        load_config(tmp_path)
    assert exc_info.value.key == "app.bogus"


def test_companions_are_exe_names(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text(
        "app:\n  process: Main.exe\n  companions: [Helper.exe, Viewer, helper.EXE]\n",
        encoding="utf-8",
    )
    app = load_config(tmp_path).app
    assert app is not None
    assert app.companions == ("Helper.exe", "Viewer.exe")  # .exe added, repeats dropped
    (tmp_path / "wintestkit.local.yaml").write_text("app:\n  companions: []\n", encoding="utf-8")
    local = load_config(tmp_path).app
    assert local is not None and local.companions == ()


def test_bad_companions(tmp_path: Path) -> None:
    cases = [
        ("[C:/Tools/Helper.exe]", "not paths"),
        ("[bin\\\\Helper.exe]", "not paths"),
        ('["  "]', "not paths"),
        ("Helper.exe", "Use a list of texts"),
        ("[main]", "lists the application itself"),
    ]
    for companions, message in cases:
        (tmp_path / "wintestkit.yaml").write_text(
            f"app:\n  process: Main.exe\n  companions: {companions}\n", encoding="utf-8"
        )
        with pytest.raises(ConfigError, match=message) as exc_info:
            load_config(tmp_path)
        assert exc_info.value.key == "app.companions", companions


def test_unknown_override_key(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="nope"):
        load_config(tmp_path, {"nope": 1})
    with pytest.raises(ConfigError, match=r"app\.nope"):
        load_config(tmp_path, {"app.nope": 1})


def test_the_removed_per_session_launch_mode_means_a_fresh_app_per_test(tmp_path: Path) -> None:
    write_pyproject(tmp_path, 'launch = "per-session"')
    assert load_config(tmp_path).launch == "per-test"


def test_bad_values_name_the_key(tmp_path: Path) -> None:
    cases = [
        ('launch = "sometimes"', "launch", "Use per-test or attach."),
        ('input_mode = "touch"', "input_mode", "Use pattern or mouse."),
        ('actionability = "lazy"', "actionability", "Use exists or strict."),
        ('screenshots = "always"', "screenshots", "Use off, on-failure or every-step."),
        ("timeout = 0", "timeout", "greater than 0"),
        ('timeout = "fast"', "timeout", 'timeout is "fast". Use a number'),
        ("timeout = true", "timeout", "timeout is true. Use a number"),
        ("slow_mo_ms = -1", "slow_mo_ms", "slow_mo_ms is -1. Use a whole number of 0 or more."),
        ("slow_mo_ms = 1.5", "slow_mo_ms", "Use a whole number"),
        ("replay_fps = 60", "replay_fps", "Use a number greater than 0 and at most 30."),
        ("highlight_thickness = 21", "highlight_thickness", "Use a whole number from 1 to 20."),
        ('highlight_actions = "yes"', "highlight_actions", "true or false"),
        ('highlight_color = "red"', "highlight_color", "colour such as '#FF0000'"),
        ('highlight_color = "#FFF"', "highlight_color", "colour such as '#FF0000'"),
        ("highlight_color = 16711680", "highlight_color", "colour such as '#FF0000'"),
        ('replay_color = "blue"', "replay_color", "colour such as '#FF0000'"),
        ("python_paths = [1]", "python_paths", "Use a list of texts"),
        ('report_dir = ""', "report_dir", "report_dir is empty."),
    ]
    for body, key, fragment in cases:
        write_pyproject(tmp_path, f"[tool.wintestkit]\n{body}\n")
        with pytest.raises(ConfigError) as exc_info:
            load_config(tmp_path)
        assert exc_info.value.key == key, body
        assert fragment in str(exc_info.value), body
        assert str(exc_info.value).startswith(f"pyproject.toml, line 2: {key} is "), body


def test_bad_app_values(tmp_path: Path) -> None:
    cases = [
        ('args = "x"', "app.args"),
        ("env = { A = 1 }", "app.env"),
        ("env = 1", "app.env"),
        ("startup_timeout = -3", "app.startup_timeout"),
        ('path = ""', "app.path"),
    ]
    for body, key in cases:
        write_pyproject(tmp_path, f"[tool.wintestkit.app]\n{body}\n")
        with pytest.raises(ConfigError) as exc_info:
            load_config(tmp_path)
        assert exc_info.value.key == key, body


def test_app_must_be_a_table(tmp_path: Path) -> None:
    write_pyproject(tmp_path, '[tool.wintestkit]\napp = "x"\n')
    with pytest.raises(ConfigError, match=r'line 2: app is "x"\. Put its settings below it'):
        load_config(tmp_path)


def test_bad_environment_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WTK_TIMEOUT", "soon")
    with pytest.raises(ConfigError, match="WTK_TIMEOUT"):
        load_config(tmp_path)
    monkeypatch.setenv("WTK_TIMEOUT", "3")
    monkeypatch.setenv("WTK_LAUNCH", "maybe")
    with pytest.raises(ConfigError, match=r'^WTK_LAUNCH is "maybe"\. Use per-test or attach\.$'):
        load_config(tmp_path)


def test_attach_requires_app_process_or_path(tmp_path: Path) -> None:
    write_pyproject(tmp_path, '[tool.wintestkit]\nlaunch = "attach"\n')
    with pytest.raises(ConfigError, match=r"No application is configured for attach"):
        load_config(tmp_path)
    config = load_config(tmp_path, {"app.process": "DemoApp.exe"})
    assert config.launch == "attach"
    assert config.app is not None
    assert config.app.process_name == "DemoApp.exe"


def test_invalid_toml_reports_file(tmp_path: Path) -> None:
    write_pyproject(tmp_path, "[tool.wintestkit\n")
    with pytest.raises(ConfigError, match=r"pyproject.toml"):
        find_project_root(tmp_path)


def test_backend_invalid_yaml(tmp_path: Path) -> None:
    for value in ["invalid", "Auto"]:
        (tmp_path / "wintestkit.yaml").write_text(f"backend: {value!r}\n", encoding="utf-8")
        with pytest.raises(ConfigError, match="backend"):
            load_config(tmp_path)


def test_actionability_defaults_to_strict(tmp_path: Path) -> None:
    write_pyproject(tmp_path, "[tool.wintestkit]\n")
    assert load_config(tmp_path).actionability == "strict"


def test_actionability_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_pyproject(tmp_path, '[tool.wintestkit]\nactionability = "strict"\n')
    assert load_config(tmp_path).actionability == "strict"
    (tmp_path / "wintestkit.local.toml").write_text(
        '[tool.wintestkit]\nactionability = "exists"\n', encoding="utf-8"
    )
    assert load_config(tmp_path).actionability == "exists"  # local beats shared
    monkeypatch.setenv("WTK_ACTIONABILITY", "strict")
    assert load_config(tmp_path).actionability == "strict"  # environment beats local
    assert load_config(tmp_path, {"actionability": "exists"}).actionability == "exists"  # CLI wins


def test_highlight_thickness_rejects_invalid_values() -> None:
    from wintestkit.config import _highlight_thickness

    for value in [0, 21, -1, True, 1.5, "3"]:
        with pytest.raises(ConfigError):
            _highlight_thickness(value)


def test_highlight_thickness_valid_range() -> None:
    from wintestkit.config import _highlight_thickness

    assert [_highlight_thickness(value) for value in (1, 3, 20)] == [1, 3, 20]


def test_desktop_screenshot_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_file = tmp_path / "wintestkit.yaml"
    config_file.write_text("screenshots_desktop: true\n", encoding="utf-8")
    assert load_config(tmp_path).screenshots_desktop is True
    monkeypatch.setenv("WTK_SCREENSHOTS_DESKTOP", "false")
    assert load_config(tmp_path).screenshots_desktop is False
    monkeypatch.delenv("WTK_SCREENSHOTS_DESKTOP")
    config_file.write_text('screenshots_desktop: "yes"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="screenshots_desktop"):
        load_config(tmp_path)
