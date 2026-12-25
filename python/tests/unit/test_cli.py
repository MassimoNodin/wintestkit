"""Unit tests for the CLI skeleton and the run / discover / doctor commands."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from wintestkit import doctor as doctor_module
from wintestkit.cli import main
from wintestkit.commands import common, run
from wintestkit.commands import discover as discover_command
from wintestkit.doctor import Check
from wintestkit.errors import AppNotRunningError, ConfigError


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.wintestkit]\nlaunch = "attach"\n[tool.wintestkit.app]\nprocess = "App.exe"\n',
        encoding="utf-8",
    )
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    pages = tmp_path / "pages"
    pages.mkdir()
    (pages / "main.py").write_text(
        "from wintestkit import Element, Page, Window\n"
        "\n"
        "class Main(Page):\n"
        "    window = Window('Name', \"App\")\n"
        "    ok = Element(['ControlType', 'Name'], [\"Button\", \"OK\"])\n"
        "    dyn = Element('ControlType', \"Edit\", **OPTIONS)\n",
        encoding="utf-8",
    )
    return tmp_path


class FakePytest:
    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.calls: list[tuple[list[str], str]] = []

    def main(self, argv: list[str], plugins: list[object] | None = None) -> int:
        self.calls.append((list(argv), os.getcwd()))
        return self.code


@pytest.fixture
def fake_pytest(monkeypatch: pytest.MonkeyPatch) -> FakePytest:
    import pytest as real_pytest

    fake = FakePytest()
    monkeypatch.setattr(real_pytest, "main", fake.main)
    return fake


def ready_environment(monkeypatch: pytest.MonkeyPatch, failing: bool = False) -> list[bool]:
    quick_flags: list[bool] = []

    def fake_checks(cfg: Any, *, quick: bool = False, config_error: Any = None) -> list[Check]:
        quick_flags.append(quick)
        status = "fail" if failing else "ok"
        return [
            Check(
                "desktop_unlocked",
                "Desktop is unlocked",
                status,
                "the screen is locked",
                "Unlock it.",
            )
        ]

    monkeypatch.setattr(doctor_module, "run_checks", fake_checks)
    return quick_flags


# -- run ------------------------------------------------------------------------------------------


def test_run_builds_the_pytest_command_line(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_environment(monkeypatch)
    code = main(
        [
            "--root",
            str(project),
            "run",
            "--launch",
            "per-test",
            "--timeout",
            "3.5",
            "--app",
            "x.exe",
            "--input-mode",
            "mouse",
            "--actionability",
            "strict",
            "--screenshots",
            "every-step",
            "--highlight",
            "--slowmo",
            "40",
            "--report",
            "out",
            "--junit",
            "junit.xml",
            "--events",
            "tcp://127.0.0.1:9",
            "--replay",
            "retain-on-failure",
            "--replay-fps",
            "8",
            "--replay-scope",
            "desktop",
            "-k",
            "login",
            "-m",
            "smoke",
            "-x",
            "--lf",
            "tests/test_a.py::test_a",
            "--",
            "-q",
            "--tb=short",
        ]
    )
    assert code == 0
    ((argv, cwd),) = fake_pytest.calls
    assert argv == [
        "--wtk-launch",
        "per-test",
        "--wtk-timeout",
        "3.5",
        "--wtk-app",
        "x.exe",
        "--wtk-input-mode",
        "mouse",
        "--wtk-actionability",
        "strict",
        "--wtk-screenshots",
        "every-step",
        "--wtk-slowmo",
        "40",
        "--wtk-report",
        "out",
        "--wtk-events",
        "tcp://127.0.0.1:9",
        "--wtk-replay",
        "retain-on-failure",
        "--wtk-replay-fps",
        "8.0",
        "--wtk-replay-scope",
        "desktop",
        "--wtk-highlight",
        "--junitxml=junit.xml",
        "-k",
        "login",
        "-m",
        "smoke",
        "-x",
        "--lf",
        "tests/test_a.py::test_a",
        "-q",
        "--tb=short",
    ]
    assert Path(cwd) == project.resolve()


def test_run_without_options_passes_nothing_extra(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_environment(monkeypatch)
    assert main(["--root", str(project), "run"]) == 0
    assert fake_pytest.calls[0][0] == []


def test_run_no_report_flag(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_environment(monkeypatch)
    main(["--root", str(project), "run", "--no-report"])
    assert fake_pytest.calls[0][0] == ["--wtk-no-report"]


def test_run_no_html_flag(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_environment(monkeypatch)
    main(["--root", str(project), "run", "--no-html"])
    assert fake_pytest.calls[0][0] == ["--wtk-no-html"]


def test_run_restores_the_working_directory(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_environment(monkeypatch)
    before = os.getcwd()
    main(["--root", str(project), "run"])
    assert os.getcwd() == before


def test_run_maps_pytest_exit_codes(
    project: Path,
    fake_pytest: FakePytest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready_environment(monkeypatch)
    for pytest_code, wtk_code in [(0, 0), (1, 1), (2, 4), (3, 4), (4, 2), (5, 5), (99, 4)]:
        fake_pytest.code = pytest_code
        assert main(["--root", str(project), "run"]) == wtk_code, pytest_code


def test_run_checks_the_environment_first(
    project: Path,
    fake_pytest: FakePytest,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    flags = ready_environment(monkeypatch, failing=True)
    assert main(["--root", str(project), "run"]) == 3
    assert flags == [True]  # only the quick checks
    assert fake_pytest.calls == []  # pytest never started
    err = capsys.readouterr().err
    assert "✗ Desktop is unlocked: the screen is locked" in err
    assert "Unlock it." in err
    assert "wtk doctor" in err


def test_run_can_skip_the_environment_check(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    flags = ready_environment(monkeypatch, failing=True)
    assert main(["--root", str(project), "run", "--no-env-check"]) == 0
    assert flags == []
    assert len(fake_pytest.calls) == 1


def test_run_adds_the_plugin_when_autoload_is_disabled(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch
) -> None:
    ready_environment(monkeypatch)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    main(["--root", str(project), "run"])
    assert fake_pytest.calls[0][0] == ["-p", "wintestkit.pytest_plugin"]


def test_build_pytest_args_is_pure() -> None:
    import argparse

    namespace = argparse.Namespace(
        tests=["a"],
        highlight=False,
        no_report=False,
        no_html=False,
        junit=None,
        keyword=None,
        marker=None,
        exitfirst=False,
        lf=False,
        pytest_args=["-q"],
    )
    assert run.build_pytest_args(namespace) == ["a", "-q"]


def test_run_reads_a_long_selection_from_a_file(
    project: Path, fake_pytest: FakePytest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ready_environment(monkeypatch)
    listed = tmp_path / "selection.txt"
    # Written as an editor does: UTF-8 whatever the PC's code page is.
    listed.write_bytes("tests/test_a.py::test_a[é]\r\ntests/été.py\r\n".encode())
    missing = f"@{tmp_path / 'none.txt'}"
    main(["--root", str(project), "run", f"@{listed}", missing, "--", "-q", f"@{listed}"])
    selection = ["tests/test_a.py::test_a[é]", "tests/été.py"]
    # pytest says itself that a file is missing.
    assert fake_pytest.calls[0][0] == [*selection, missing, "-q", *selection]


# -- discover -------------------------------------------------------------------------------------


def test_discover_json_is_the_shared_document(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(project), "discover", "--json"]) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == 1  # a single line
    data = json.loads(out)
    assert (data["version"], data["command"], data["status"]) == (1, "discover", "ok")
    assert data["complete"] is True and data["diagnostics"] == []
    assert [t["id"] for t in data["results"]["tests"]] == ["tests/test_a.py::test_a"]
    assert data["results"]["pages"][0]["name"] == "Main"
    assert data["results"]["flows"] == []


def test_discover_json_names_the_files_it_could_not_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "test_bad.py").write_text("def broken(:\n", encoding="utf-8")
    assert main(["--root", str(tmp_path), "discover", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "partial" and data["complete"] is False
    (problem,) = data["diagnostics"]
    assert (problem["code"], problem["file"]) == ("parse-error", "test_bad.py")
    assert problem["range"]["start"]["line"] == 0


def test_a_piped_command_prints_text_unless_json_is_asked_for(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(project), "discover"]) == 0
    assert capsys.readouterr().out.startswith("Tests (1)\n")
    assert main(["--root", str(project), "unused"]) == 0
    assert capsys.readouterr().out.startswith("Unused definitions")


def test_discover_pretty_and_json_flags(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(project), "discover", "--pretty"]) == 0
    pretty = capsys.readouterr().out
    assert pretty.count("\n") > 20
    assert json.loads(pretty)["version"] == 1
    assert main(["--root", str(project), "discover", "--json"]) == 0
    assert capsys.readouterr().out.count("\n") == 1


def test_discover_human_tree(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(project), "discover"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Tests (1)"
    assert out[1] == "  tests/test_a.py::test_a  (line 1)"
    assert out[2] == "Pages (1)"
    assert out[3] == "  Main  pages/main.py:3"
    assert out[4] == '    window  Window[Name="App"]'
    assert out[5] == '    ok      Button[Name="OK"]'
    assert out[6] == "    dyn     Edit (dynamic)"


def test_discover_restricts_to_paths(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--root", str(project), "discover", "--json", str(project / "pages")]) == 0
    data = json.loads(capsys.readouterr().out)["results"]
    assert data["tests"] == []
    assert len(data["pages"]) == 1


def test_discover_human_output_shows_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "test_bad.py").write_text("def broken(:\n", encoding="utf-8")
    assert main(["--root", str(tmp_path), "discover"]) == 0
    assert "error: test_bad.py:1:" in capsys.readouterr().out


def test_describe_element_handles_incomplete_locators() -> None:
    from wintestkit.discovery import ElementEntry, Position, Range

    zero = Range(Position(0, 0), Position(0, 0))
    entry = ElementEntry("i", "n", "S.n", "element", zero, zero, {"index": -5}, True)
    assert discover_command.describe_element(entry) == "<incomplete locator> (dynamic)"


# -- doctor ---------------------------------------------------------------------------------------


def test_doctor_table_and_exit_code(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    checks = [
        Check("a", "Alpha", "ok", "fine"),
        Check("b", "Beta", "warn", "careful", "Do this."),
        Check("c", "Gamma", "skip", "n/a"),
    ]
    monkeypatch.setattr(doctor_module, "run_checks", lambda cfg, **kw: checks)
    assert main(["--root", str(project), "doctor"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["✓ Alpha: fine", "! Beta: careful", "    Do this.", "- Gamma: n/a"]
    checks.append(Check("d", "Delta", "fail", "broken", "Fix it."))
    assert main(["--root", str(project), "doctor"]) == 3
    assert "✗ Delta: broken" in capsys.readouterr().out


def test_doctor_json(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        doctor_module, "run_checks", lambda cfg, **kw: [Check("a", "Alpha", "ok", "fine")]
    )
    checks = [{"id": "a", "title": "Alpha", "status": "ok", "detail": "fine"}]
    assert main(["--root", str(project), "doctor", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["command"], data["status"], data["results"]) == ("doctor", "ok", checks)


def test_doctor_reports_a_broken_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.wintestkit]\nlaunch = "sometimes"\n', encoding="utf-8"
    )
    seen: list[Any] = []

    def fake(cfg: Any, **kwargs: Any) -> list[Check]:
        seen.append(kwargs.get("config_error"))
        return [Check("config", "Config", "fail", str(kwargs["config_error"]))]

    monkeypatch.setattr(doctor_module, "run_checks", fake)
    assert main(["--root", str(tmp_path), "doctor"]) == 3
    assert isinstance(seen[0], ConfigError)


# -- error handling -------------------------------------------------------------------------------


def test_usage_errors_exit_with_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--launch", "bogus"]) == 2
    assert "invalid choice" in capsys.readouterr().err
    assert main(["no-such-command"]) == 2


def test_unknown_log_level_is_a_usage_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--root", str(project), "--log-level", "LOUD", "discover"]) == 2
    assert "Unknown log level" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ConfigError("bad config", key="x"), 2),
        (AppNotRunningError("not running"), 3),
        (common.CommandError("custom", 7), 7),
        (RuntimeError("kaboom"), 4),
        (KeyboardInterrupt(), 130),
    ],
)
def test_exit_code_mapping(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: BaseException,
    code: int,
) -> None:
    def boom(args: Any) -> int:
        raise error

    monkeypatch.setattr(discover_command, "run", boom)
    assert main(["--root", str(project), "discover"]) == code
    # ``handler`` was bound at parser construction time, so re-point it through set_defaults.
    err = capsys.readouterr().err
    assert err or code == 130


def test_internal_errors_hint_at_debug_logging(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(args: Any) -> int:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(discover_command, "run", boom)
    assert main(["--root", str(project), "discover"]) == 4
    err = capsys.readouterr().err
    assert "Something went wrong inside WinTestKit. Run the command again with" in err
    assert "wtk --log-level debug" in err
    assert "kaboom" not in err
    assert "Traceback" not in err
    assert main(["--root", str(project), "--log-level", "DEBUG", "discover"]) == 4
    assert "Traceback" in capsys.readouterr().err


def test_streams_are_reconfigured_to_utf8_when_piped(monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import sys

    from wintestkit.cli import _configure_streams

    raw = io.BytesIO()
    piped = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", piped)
    monkeypatch.setattr(sys, "stderr", io.StringIO())  # no reconfigure(): left alone
    _configure_streams()
    print("\u2713 \u2717 \u2192 \u203a")
    piped.flush()
    assert raw.getvalue().decode("utf-8").strip() == "\u2713 \u2717 \u2192 \u203a"
    assert piped.errors == "replace"


STATIC_COMMANDS = [
    ["lint"],
    ["duplicates"],
    ["unused"],
    ["find", "save"],
    ["flow", "list"],
    ["discover"],
    ["describe", "pages.py::Main"],
    ["usages", "pages.py::Main.save"],
]


@pytest.mark.parametrize("command", STATIC_COMMANDS, ids=" ".join)
def test_a_folder_without_a_project_is_an_error(
    command: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(command) == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err == (
        "wtk: No WinTestKit project here. Run this in your project's folder or pass --root.\n"
    )
    assert main(["--root", str(tmp_path / "typo"), *command]) == 2
    assert f"No WinTestKit project in {tmp_path / 'typo'}. Check --root." in capsys.readouterr().err


@pytest.mark.parametrize("command", STATIC_COMMANDS[:6], ids=" ".join)
@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("wintestkit.yaml", ""),
        ("wintestkit.local.yaml", ""),
        ("pyproject.toml", "[tool.wintestkit]\n"),
        ("pages.py", "from wintestkit import Page\nclass Main(Page):\n    pass\n"),
    ],
)
def test_settings_or_a_page_are_enough_for_a_project(
    command: list[str],
    name: str,
    text: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert main(command) == 0, capsys.readouterr().err


# -- starting quickly -----------------------------------------------------------------------------


def test_the_command_list_says_what_the_commands_say(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``wtk --help`` doesn't load the commands, so its lines are kept apart from them."""
    import argparse

    from wintestkit.cli import build_parser

    def summaries(parser: argparse.ArgumentParser) -> list[tuple[str, str | None]]:
        [commands] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        return [(action.dest, action.help) for action in commands._choices_actions]

    assert summaries(build_parser(["--help"])) == summaries(build_parser())


@pytest.mark.parametrize(
    ("argv", "module"),
    [
        (["--version"], None),
        (["--root", "find", "discover", "--help"], "discover"),
        (["import-namemapping", "--help"], "import_namemapping"),
    ],
)
def test_only_the_chosen_command_is_loaded(argv: list[str], module: str | None) -> None:
    import subprocess
    import sys

    code = (
        "import sys; from wintestkit.cli import main; main(sys.argv[1:]); "
        "print(sorted(m for m in sys.modules if m.startswith('wintestkit.commands.')))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code, *argv],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    expected = {"wintestkit.commands.common"}
    if module:
        expected.add(f"wintestkit.commands.{module}")
    assert done.stdout.splitlines()[-1] == str(sorted(expected)), done.stderr


def test_every_option_of_every_command_has_a_help_text() -> None:
    import argparse

    from wintestkit.cli import build_parser

    missing: list[str] = []

    def walk(parser: argparse.ArgumentParser) -> None:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for child in action.choices.values():
                    if not child.description:
                        missing.append(child.prog)
                    walk(child)
            elif not action.help:
                missing.append(f"{parser.prog} {action.option_strings or action.dest}")

    walk(build_parser())
    assert missing == []


def test_a_reader_that_stops_early_is_no_error(project: Path) -> None:
    import subprocess
    import sys

    with subprocess.Popen(
        [sys.executable, "-m", "wintestkit", "--root", str(project), "discover", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdout is not None and process.stderr is not None
        process.stdout.close()
        assert process.stderr.read() == ""


def test_a_test_file_that_cannot_be_loaded_is_a_failure(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    import sys

    (project / "tests" / "test_a.py").write_text("import no_such_module\n", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "wintestkit", "--root", str(project), "run", "--no-env-check"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert "no_such_module" in done.stdout
    assert done.returncode == 1
