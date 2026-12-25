from pathlib import Path

import pytest

from wintestkit.config import find_project_root, load_config
from wintestkit.errors import ConfigError


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("WTK_APP_PATH", "WTK_LAUNCH", "WTK_TIMEOUT", "WTK_INPUT_MODE", "WTK_SCREENSHOTS"):
        monkeypatch.delenv(name, raising=False)


def test_yaml_only_project_and_local_path(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text(
        "timeout: 4\napp:\n  process: Target.exe\n", encoding="utf-8"
    )
    (tmp_path / "wintestkit.local.yaml").write_text(
        "app:\n  path: bin/Target.exe\n  args: ['--test']\n", encoding="utf-8"
    )
    nested = tmp_path / "tests"
    nested.mkdir()
    assert find_project_root(nested) == tmp_path
    config = load_config(nested)
    assert config.found
    assert config.timeout == 4
    assert config.app is not None
    assert config.app.process == "Target.exe"
    assert config.app.path == tmp_path / "bin" / "Target.exe"
    assert config.app.args == ("--test",)


def test_configuration_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\ntimeout = 1\n", encoding="utf-8")
    (tmp_path / "wintestkit.yaml").write_text("timeout: 2\n", encoding="utf-8")
    (tmp_path / "wintestkit.local.toml").write_text(
        "[tool.wintestkit]\ntimeout = 3\n", encoding="utf-8"
    )
    assert load_config(tmp_path).timeout == 3
    (tmp_path / "wintestkit.local.yaml").write_text("timeout: 4\n", encoding="utf-8")
    assert load_config(tmp_path).timeout == 4
    monkeypatch.setenv("WTK_TIMEOUT", "5")
    assert load_config(tmp_path).timeout == 5
    assert load_config(tmp_path, {"timeout": 6}).timeout == 6


@pytest.mark.parametrize(
    "source",
    [
        "timeout: [",
        "- timeout",
        "timeout: 1\ntimeout: 2",
        "timeout: -1",
        "timeout: .inf",
        "unexpected: true",
        "!!python/object:os.system {}",
    ],
)
def test_invalid_shared_yaml_is_rejected(tmp_path: Path, source: str) -> None:
    (tmp_path / "wintestkit.yaml").write_text(source, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_bad_local_file_does_not_silently_fall_back(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("{}", encoding="utf-8")
    (tmp_path / "wintestkit.local.yaml").write_text("timeout: wrong", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_shared_yaml_accepts_relative_app_path_and_args(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text(
        "app:\n  path: bin/Debug/App.exe\n  args: ['--test-mode']\n", encoding="utf-8"
    )
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.path == tmp_path.resolve() / "bin" / "Debug" / "App.exe"
    assert config.app.args == ("--test-mode",)


@pytest.mark.parametrize("value", ["C:/Apps/App.exe", r"C:\Apps\App.exe", r"\\host\share\App.exe"])
def test_shared_yaml_accepts_an_absolute_app_path(tmp_path: Path, value: str) -> None:
    # Discouraged (it only works where the file is in the same place) and warned about by the
    # editor, but it is the user's choice, so it is not an error.
    (tmp_path / "wintestkit.yaml").write_text(f"app:\n  path: '{value}'\n", encoding="utf-8")
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.path == Path(value)


def test_local_yaml_overrides_a_shared_relative_app_path(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("app:\n  path: bin/App.exe\n", encoding="utf-8")
    (tmp_path / "wintestkit.local.yaml").write_text(
        "app:\n  path: 'C:/Apps/Mine.exe'\n", encoding="utf-8"
    )
    config = load_config(tmp_path)
    assert config.app is not None
    assert config.app.path == Path("C:/Apps/Mine.exe")


def test_highlight_color_is_normalised_and_an_unquoted_hash_is_explained(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("highlight_color: '#00ff7f'\n", encoding="utf-8")
    assert load_config(tmp_path).highlight_color == "#00FF7F"
    (tmp_path / "wintestkit.yaml").write_text("highlight_color: #00ff7f\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="quotes are needed in YAML") as error:
        load_config(tmp_path)
    assert error.value.key == "highlight_color"


def test_actionability_in_shared_and_local_yaml(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("actionability: strict\n", encoding="utf-8")
    assert load_config(tmp_path).actionability == "strict"
    (tmp_path / "wintestkit.local.yaml").write_text("actionability: exists\n", encoding="utf-8")
    assert load_config(tmp_path).actionability == "exists"


@pytest.mark.parametrize(
    ("file", "source", "message"),
    [
        (
            "wintestkit.yaml",
            'app:\n  path: "C:\\Users\\me\\App.exe"\n',
            'wintestkit.yaml, line 2: "\\U" isn\'t allowed in double quotes. '
            "Use single quotes for Windows paths: path: 'C:\\Users\\me\\App.exe'",
        ),
        (
            "wintestkit.yaml",
            'app: {path: "C:\\my\\App.exe"}  # mine\n',
            'wintestkit.yaml, line 1: "\\m" isn\'t allowed in double quotes. '
            "Use single quotes for Windows paths: app: {path: 'C:\\my\\App.exe'}  # mine",
        ),
        (
            "wintestkit.local.toml",
            '[tool.wintestkit.app]\npath = "C:\\Users\\me\\App.exe"\n',
            'wintestkit.local.toml, line 2: "\\U" isn\'t allowed in double quotes. '
            "Use single quotes for Windows paths: path = 'C:\\Users\\me\\App.exe'",
        ),
        (
            "wintestkit.yaml",
            "timeout: 4\nreport_dir: C: reports\n",
            'wintestkit.yaml, line 2: a ":" isn\'t allowed here. '
            "Check the indentation, or put the value in quotes.",
        ),
        (
            "wintestkit.yaml",
            "app:\n\tpath: App.exe\n",
            "wintestkit.yaml, line 2: a tab isn't allowed here. Use spaces.",
        ),
        (
            "wintestkit.yaml",
            "timeout: 4\nreport_dir: 'reports\nbackend: uia\n",
            "wintestkit.yaml, line 2: a closing quote is missing.",
        ),
        (
            "wintestkit.yaml",
            "app:\n    path: App.exe\n  process: App.exe\n",
            "wintestkit.yaml, line 3: the indentation doesn't match the lines above. "
            "Align the settings of one group.",
        ),
        (
            "wintestkit.yaml",
            "timeout: 4\nbackend: uia\ntimeout: 5\n",
            "wintestkit.yaml, line 3: timeout is there twice. Remove one of them.",
        ),
        (
            "wintestkit.yaml",
            'app:\n  path: "C:\\temp\\new.exe"\n',
            'wintestkit.yaml, line 2: app.path has a "\\t", "\\n" or similar in double quotes, where '
            "it isn't a folder but a special character. Use single quotes for Windows paths.",
        ),
    ],
)
def test_a_file_that_cannot_be_read_gives_the_line_and_what_to_do(
    tmp_path: Path, file: str, source: str, message: str
) -> None:
    (tmp_path / "wintestkit.yaml").write_text("{}\n", encoding="utf-8")
    (tmp_path / file).write_text(source, encoding="utf-8")
    with pytest.raises(ConfigError) as error:
        load_config(tmp_path)
    assert str(error.value) == message


def test_a_syntax_error_without_words_of_its_own_keeps_the_parsers_reason(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("timeout: 4\nreport_dir: @x\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"line 2: this can't be read \(found character '@'"):
        load_config(tmp_path)
    (tmp_path / "wintestkit.yaml").write_bytes("report_dir: \xfc".encode("latin-1"))
    with pytest.raises(ConfigError, match=r"^wintestkit\.yaml .*Save it as UTF-8\.$"):
        load_config(tmp_path)


def test_every_problem_is_listed_with_its_file_and_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "wintestkit.yaml").write_text("screenshots: sometimes\n", encoding="utf-8")
    (tmp_path / "wintestkit.local.yaml").write_text(
        "app:\n  proces: Orders.exe\nlaunch: sometimes\ntimeot: 5\n", encoding="utf-8"
    )
    monkeypatch.setenv("WTK_TIMEOUT", "soon")
    with pytest.raises(ConfigError) as error:
        load_config(tmp_path, {"replay_fps": 99}, options={"replay_fps": "--wtk-replay-fps"})
    assert str(error.value).splitlines() == [
        "The settings have 6 problems:",
        '- WTK_TIMEOUT is "soon". Use a number greater than 0.',
        "- --wtk-replay-fps is 99. Use a number greater than 0 and at most 30.",
        "- wintestkit.local.yaml, line 2: app.proces is an unknown setting. "
        "Did you mean app.process?",
        '- wintestkit.local.yaml, line 3: launch is "sometimes". Use per-test or attach.',
        "- wintestkit.local.yaml, line 4: timeot is an unknown setting. Did you mean timeout?",
        '- wintestkit.yaml, line 1: screenshots is "sometimes". Use off, on-failure or every-step.',
    ]


@pytest.mark.parametrize(
    ("source", "advice"),
    [
        ("time_out: 5", "Did you mean timeout?"),
        ("Launch: attach", "Did you mean launch?"),
        ("path: App.exe", "Did you mean app.path?"),
        ("app: {timeout: 5}", "Did you mean timeout?"),
        ("inspector: {attach-timeout: 5}", "Did you mean inspector.attach_timeout?"),
        ("colour_scheme: dark", "Check the spelling or remove it."),
    ],
)
def test_an_unknown_setting_suggests_the_likely_one(
    tmp_path: Path, source: str, advice: str
) -> None:
    (tmp_path / "wintestkit.yaml").write_text(source, encoding="utf-8")
    with pytest.raises(ConfigError, match=r"^wintestkit\.yaml, line 1: ") as error:
        load_config(tmp_path)
    assert str(error.value).endswith(f" is an unknown setting. {advice}")


def test_a_bare_on_or_off_is_a_word_where_the_setting_takes_it(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("screenshots: off\nreplay: On\n", encoding="utf-8")
    config = load_config(tmp_path)
    assert (config.screenshots, config.replay) == ("off", "on")
    (tmp_path / "wintestkit.yaml").write_text("screenshots: no\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"screenshots is false\. Use off, on-failure"):
        load_config(tmp_path)


def test_a_repository_setting_in_a_local_file_is_reported_as_ignored(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text("timeout: 4\n", encoding="utf-8")
    (tmp_path / "wintestkit.local.yaml").write_text(
        "object_previews_share: true\n", encoding="utf-8"
    )
    config = load_config(tmp_path)
    assert config.object_previews_share is False
    assert config.ignored == (
        "wintestkit.local.yaml, line 1: object_previews_share has no effect here, because it is "
        "decided for the whole repository. Move it to wintestkit.yaml or remove it.",
    )


def test_messages_name_the_file_the_setting_is_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    yaml = tmp_path / "wintestkit.yaml"
    yaml.write_text("app: {path: App.exe}\n", encoding="utf-8")
    assert load_config(tmp_path).place("app.path") == "app.path in wintestkit.yaml"
    (tmp_path / "wintestkit.local.yaml").write_text("app: {path: Mine.exe}\n", encoding="utf-8")
    assert load_config(tmp_path).place("app.path") == "app.path in wintestkit.local.yaml"
    monkeypatch.setenv("WTK_APP_PATH", "Other.exe")
    assert load_config(tmp_path).place("app.path") == "WTK_APP_PATH"
    given = load_config(tmp_path, {"app.path": "X.exe"}, options={"app.path": "--wtk-app"})
    assert given.place("app.path") == "--wtk-app"


def test_the_toml_table_is_named_only_in_a_project_without_yaml(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.wintestkit]\ntimeout = 4\n", encoding="utf-8")
    config = load_config(tmp_path)
    assert config.no_app_message == (
        "No application is configured. Set path under [tool.wintestkit.app] in pyproject.toml."
    )
    (tmp_path / "wintestkit.yaml").write_text("{}\n", encoding="utf-8")
    assert load_config(tmp_path).no_app_message == (
        "No application is configured. "
        "Set app.path in wintestkit.local.yaml, or run wtk init --app PATH."
    )


def test_the_value_of_an_environment_variable_is_not_repeated(tmp_path: Path) -> None:
    (tmp_path / "wintestkit.yaml").write_text(
        "app:\n  env:\n    API_TOKEN: 90125\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError) as error:
        load_config(tmp_path)
    assert str(error.value) == (
        "wintestkit.yaml, line 2: API_TOKEN in app.env isn't a text. Put its value in quotes."
    )
