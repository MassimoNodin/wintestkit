"""Tests for the pytest plugin, run with pytester and a fake application."""

import json
from pathlib import Path
from typing import Any

import pytest

from wintestkit import runtime
from wintestkit.app import App
from wintestkit.uia import win32

PROJECT_TOML = """
[tool.wintestkit]
launch = "{launch}"
timeout = 4

[tool.wintestkit.app]
path = "FakeApp.exe"
process = "FakeApp.exe"
"""


class FakeApp:
    """Stands in for ``wintestkit.app.App`` and records what the plugin does with it."""

    def __init__(self, log: list[str], launched: bool, name: str) -> None:
        self.log = log
        self.launched = launched
        self.name = name
        self.running = True
        self.process_name = name

    def is_running(self) -> bool:
        return self.running

    def main_window(self, timeout: float = 0.0) -> Any:
        if not self.running:
            raise AssertionError("verified an app that is not running")
        return object()

    def close(self, timeout: float = 10.0) -> None:
        self.log.append(f"close {self.name}")
        self.running = False

    def _attach_window(self, window: Any, deadline: float) -> None:
        pass

    def detach_inspector(self) -> None:
        pass

    def close_web(self) -> None:
        pass


@pytest.fixture
def fake_apps(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    log: list[str] = []
    counter = [0]

    def launch(cls: type[App], path: Any, **kwargs: Any) -> FakeApp:
        counter[0] += 1
        log.append(f"launch {counter[0]} {Path(path).name}")
        return FakeApp(log, True, f"launched-{counter[0]}")

    def attach(
        cls: type[App], process: str | None = None, pid: int | None = None, **_: Any
    ) -> FakeApp:
        log.append(f"attach {process}")
        return FakeApp(log, False, f"attached-{process}")

    monkeypatch.setattr(App, "launch", classmethod(launch))
    monkeypatch.setattr(App, "attach", classmethod(attach))
    return log


@pytest.fixture(autouse=True)
def clean_runtime() -> Any:
    runtime.reset()
    yield
    runtime.reset()


TWO_TESTS = "def test_one(app): pass\ndef test_two(app): pass"


def project(pytester: pytest.Pytester, launch: str = "per-test", tests: str = "") -> None:
    pytester.makepyprojecttoml(PROJECT_TOML.format(launch=launch))
    if tests:
        pytester.makepyfile(test_ui=tests)


def test_plugin_is_inert_without_configuration(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        def test_nothing_registered(pytestconfig):
            from wintestkit.pytest_plugin import CONTROLLER_KEY
            assert pytestconfig.stash.get(CONTROLLER_KEY, None) is None
            assert not pytestconfig.pluginmanager.has_plugin("wintestkit-controller")

        def test_marker_is_known(pytestconfig):
            assert any(line.startswith("wtk(") for line in pytestconfig.getini("markers"))
        """
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=2)


def test_plugin_activates_with_a_config_table(pytester: pytest.Pytester) -> None:
    project(
        pytester,
        tests="""
        def test_active(pytestconfig, wtk_config):
            from wintestkit.pytest_plugin import CONTROLLER_KEY
            assert pytestconfig.stash.get(CONTROLLER_KEY, None) is not None
            assert wtk_config.found is True
            assert wtk_config.timeout == 4.0
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=1)


def test_options_override_the_config(pytester: pytest.Pytester) -> None:
    project(
        pytester,
        tests="""
        def test_values(wtk_config):
            assert wtk_config.launch == "per-test"
            assert wtk_config.timeout == 2.5
            assert wtk_config.input_mode == "mouse"
            assert wtk_config.actionability == "strict"
            assert wtk_config.screenshots == "every-step"
            assert wtk_config.highlight_actions is True
            assert wtk_config.slow_mo_ms == 30
            assert wtk_config.app is not None
            assert wtk_config.app.path.name == "Other.exe"
            assert wtk_config.report_dir.name == "out"
        """,
    )
    result = pytester.runpytest(
        "-p",
        "no:cacheprovider",
        "--wtk-launch=per-test",
        "--wtk-timeout=2.5",
        "--wtk-input-mode=mouse",
        "--wtk-actionability=strict",
        "--wtk-screenshots=every-step",
        "--wtk-highlight",
        "--wtk-slowmo=30",
        "--wtk-app=Other.exe",
        "--wtk-report=out",
    )
    result.assert_outcomes(passed=1)


def test_options_activate_the_plugin_without_a_config_table(pytester: pytest.Pytester) -> None:
    pytester.makepyfile(
        """
        def test_values(wtk_config):
            assert wtk_config.found is False
            assert wtk_config.timeout == 1.5
        """
    )
    pytester.runpytest("-p", "no:cacheprovider", "--wtk-timeout=1.5").assert_outcomes(passed=1)


def test_bad_config_is_a_usage_error(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml('[tool.wintestkit]\nlaunch = "sometimes"\n')
    pytester.makepyfile("def test_x(): pass")
    result = pytester.runpytest("-p", "no:cacheprovider")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*pyproject.toml, line 2: launch is *Use per-test or attach.*"])


def test_per_test_launches_and_closes_each_time(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(
        pytester,
        launch="per-test",
        tests="""
        def test_one(app): pass
        def test_two(app): pass
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert fake_apps == [
        "launch 1 FakeApp.exe",
        "close launched-1",
        "launch 2 FakeApp.exe",
        "close launched-2",
    ]


def test_attach_never_closes(pytester: pytest.Pytester, fake_apps: list[str]) -> None:
    project(
        pytester,
        launch="attach",
        tests="""
        def test_one(app): assert not app.launched
        def test_two(app): assert not app.launched
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert fake_apps == ["attach FakeApp.exe", "attach FakeApp.exe"]


def test_attach_to_a_stopped_app_explains_why_nothing_was_launched(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.errors import AppNotRunningError

    def attach(cls: type[App], process: str | None = None, pid: int | None = None, **_: Any) -> App:
        raise AppNotRunningError(f"No running process named {process}")

    monkeypatch.setattr(App, "attach", classmethod(attach))
    project(pytester, launch="attach", tests="def test_one(app): pass")
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    assert "FakeApp is not running. Start it or change the launch mode." in result.stdout.str()
    # Only the explanation is shown, not a traceback into the plugin's own fixture.
    result.stdout.no_fnmatch_line("*pytest_plugin.py*")
    result.stdout.no_fnmatch_line("*yield attached*")


def test_attach_to_a_stopped_app_error_is_typed_for_the_editor() -> None:
    from wintestkit.pytest_plugin import _AttachNotRunning  # pyright: ignore[reportPrivateUsage]

    error = _AttachNotRunning("Calc.exe")
    info = error.to_dict()
    assert info["type"] == "AttachNotRunningError"
    assert "Calc is not running" in info["message"]
    assert isinstance(error, pytest.fail.Exception)


def test_marker_overrides_launch_mode_and_timeout(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(
        pytester,
        tests="""
        import pytest
        from wintestkit import runtime

        @pytest.mark.wtk(launch="attach", timeout=1.25)
        def test_marked(app):
            assert runtime.get_config().timeout == 1.25

        def test_unmarked(app):
            assert runtime.get_config().timeout == 4.0
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert fake_apps == ["attach FakeApp.exe", "launch 1 FakeApp.exe", "close launched-1"]


ELEVATED_TESTS = """
import pytest

pytestmark = pytest.mark.wtk(elevated=True)

@pytest.mark.wtk(timeout=2)
def test_as_administrator(app): pass

@pytest.mark.wtk(elevated=False)
def test_as_usual(app): pass
"""


def test_marker_starts_the_app_as_administrator(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_apps: list[str]
) -> None:
    started: list[bool | None] = []
    launch: Any = App.launch

    def noted(cls: type[App], path: Any, **kwargs: Any) -> App:
        started.append(kwargs["elevated"])
        return launch(path, **kwargs)

    monkeypatch.setattr(App, "launch", classmethod(noted))
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: True)
    project(pytester, tests=ELEVATED_TESTS)
    # A test's own marker adds to the one of its file, and comes first.
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert started == [True, None]
    # What the sidebar's checkbox says counts for the tests that don't ask for the rights.
    monkeypatch.setenv("WTK_APP_ELEVATED", "0")
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    monkeypatch.setenv("WTK_APP_ELEVATED", "1")
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert started[2:] == [True, False, True, True]


def test_a_test_that_needs_administrator_rights_says_so_before_it_starts_the_app(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_apps: list[str]
) -> None:
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: False)
    project(pytester, tests=ELEVATED_TESTS)
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=1, errors=1)
    assert (
        "This test needs FakeApp as administrator, so the test run has to be administrator too. "
        "Start VS Code or the terminal as administrator and run it again."
    ) in result.stdout.str()
    result.stdout.no_fnmatch_line("*pytest_plugin.py*")
    assert fake_apps == ["launch 1 FakeApp.exe", "close launched-1"]


@pytest.mark.parametrize(("rights", "passes"), [(True, True), (False, False), (None, True)])
def test_a_running_app_needs_the_administrator_rights_too(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
    fake_apps: list[str],
    rights: bool | None,
    passes: bool,
) -> None:
    monkeypatch.setattr(win32, "current_process_is_elevated", lambda: True)
    monkeypatch.setattr(win32, "process_is_elevated", lambda pid: rights)
    monkeypatch.setattr(FakeApp, "pids", [5], raising=False)
    project(
        pytester,
        launch="attach",
        tests="import pytest\n@pytest.mark.wtk(elevated=True)\ndef test_one(app): pass",
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=int(passes), errors=int(not passes))
    said = "it is already open without those rights. Close it and run the test again."
    assert (said in result.stdout.str()) is not passes


def test_the_markers_elevated_is_true_or_false(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(
        pytester,
        tests="import pytest\n@pytest.mark.wtk(elevated='yes')\ndef test_one(app): pass",
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    assert 'elevated must be True or False, not "yes"' in result.stdout.str()
    assert fake_apps == []


def test_marker_overrides_actionability_for_one_test(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(
        pytester,
        tests="""
        import pytest
        from wintestkit import runtime

        @pytest.mark.wtk(actionability="exists")
        def test_marked(app):
            assert runtime.get_config().actionability == "exists"
            assert runtime.get_config().timeout == 4.0

        def test_unmarked(app):
            assert runtime.get_config().actionability == "strict"
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)


def test_marker_with_an_invalid_actionability_errors(pytester: pytest.Pytester) -> None:
    project(
        pytester,
        tests="""
        import pytest

        @pytest.mark.wtk(actionability="lazy")
        def test_bad(): pass
        """,
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*invalid actionability 'lazy'*"])


def test_marker_with_unknown_argument_errors(pytester: pytest.Pytester) -> None:
    project(
        pytester,
        tests="""
        import pytest

        @pytest.mark.wtk(lunch="per-test")
        def test_typo(): pass
        """,
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*unknown wtk marker argument(s): lunch*"])


def test_missing_app_section_is_a_clear_fixture_error(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml('[tool.wintestkit]\nlaunch = "per-test"\n')
    pytester.makepyfile("def test_x(app): pass")
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*No application is set to launch.*"])


def test_attach_without_an_app_section_errors(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml('[tool.wintestkit]\nlaunch = "per-test"\n')
    pytester.makepyfile("def test_x(app): pass")
    result = pytester.runpytest("-p", "no:cacheprovider", "--wtk-launch=attach")
    assert result.ret != 0
    result.stderr.fnmatch_lines(["*configured for attach*"])


def test_page_factory_binds_a_page_class(pytester: pytest.Pytester, fake_apps: list[str]) -> None:
    project(
        pytester,
        tests="""
        import pytest

        def test_factory(app, page, request):
            class Dummy:
                def __init__(self, app):
                    self.app = app
            made = page(Dummy)
            assert made.app is app
            with pytest.raises(pytest.FixtureLookupError):
                request.getfixturevalue("screen")
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=1)


def test_runtime_test_id_follows_the_running_test(pytester: pytest.Pytester) -> None:
    project(
        pytester,
        tests="""
        from wintestkit import runtime

        def test_one():
            assert runtime.current_test().endswith("test_ui.py::test_one")
            with runtime.step("a", "t", "l") as record:
                assert record.seq == 1

        def test_two():
            with runtime.step("a", "t", "l") as record:
                assert record.seq == 1  # numbering restarts for every test
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert runtime.current_test() is None


def _recorded_steps(pytester: pytest.Pytester) -> list[tuple[str, str, str]]:
    steps: list[tuple[str, str, str]] = []
    runtime.add_step_listener(
        lambda record: steps.append((record.action, record.target, record.status))
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    return steps


def test_per_test_records_a_start_step_for_every_launch(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(pytester, tests=TWO_TESTS)
    assert _recorded_steps(pytester) == [
        ("app.start", "FakeApp", "passed"),
        ("app.start", "FakeApp", "passed"),
    ]


def test_attach_records_an_attach_step(pytester: pytest.Pytester, fake_apps: list[str]) -> None:
    project(pytester, launch="attach", tests=TWO_TESTS)
    assert _recorded_steps(pytester) == [
        ("app.attach", "FakeApp.exe", "passed"),
        ("app.attach", "FakeApp.exe", "passed"),
    ]


def test_a_crashed_app_does_not_affect_the_next_tests_fresh_app(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(
        pytester,
        tests="""
        def test_one(app):
            app.running = False   # simulate a crash

        def test_two(app):
            assert app.is_running()
        """,
    )
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    assert fake_apps == [
        "launch 1 FakeApp.exe",
        "close launched-1",
        "launch 2 FakeApp.exe",
        "close launched-2",
    ]


@pytest.mark.parametrize("screenshots", ["on-failure", "every-step"])
def test_no_report_disables_all_automatic_capture(
    pytester: pytest.Pytester,
    monkeypatch: pytest.MonkeyPatch,
    screenshots: str,
) -> None:
    from wintestkit import artifacts, object_previews
    from wintestkit.replay import ReplayRecorder

    def forbidden(*args: Any, **kwargs: Any) -> None:
        pytest.fail("no-report attempted automatic capture")

    monkeypatch.setattr(artifacts, "capture_failure", forbidden)
    monkeypatch.setattr(artifacts, "capture_step_screenshot", forbidden)
    monkeypatch.setattr(object_previews, "_capture_bound", forbidden)
    monkeypatch.setattr(ReplayRecorder, "start", forbidden)
    project(
        pytester,
        tests="""
        from wintestkit import runtime

        def test_no_capture_without_app_fixture():
            with runtime.step("probe", "target", "locator"):
                pass
            raise AssertionError("intentional test failure")
    """,
    )
    result = pytester.runpytest(
        "-p",
        "no:cacheprovider",
        "--wtk-no-report",
        f"--wtk-screenshots={screenshots}",
        "--wtk-replay=on",
    )
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*intentional test failure*"])
    assert not (pytester.path / "wtk-report").exists()


def test_warning_is_recorded_in_junit(pytester: pytest.Pytester) -> None:
    project(
        pytester,
        tests="""
        def test_warning():
            from wintestkit import log
            log.warning("check the setup")
    """,
    )
    result = pytester.runpytest(
        "-p", "no:cacheprovider", "--junitxml=out.xml", "--wtk-screenshots=off"
    )
    result.assert_outcomes(passed=1)
    assert "check the setup" in (pytester.path / "out.xml").read_text(encoding="utf-8")


def test_existing_app_is_attached_once_for_session(
    pytester: pytest.Pytester, fake_apps: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "pids_by_name", lambda name: [42])
    project(pytester, tests=TWO_TESTS)
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=2)
    assert fake_apps == ["attach FakeApp.exe"]  # never launched, closed or killed
    assert result.stdout.str().count("attaching to the already-running") == 1


def test_plain_wtk_crash_and_summary(pytester: pytest.Pytester) -> None:
    pytester.makepyprojecttoml("[tool.wintestkit.inspector]\nenabled = true\n")
    pytester.makepyfile("""
        from wintestkit.errors import ElementNotFoundError
        from wintestkit.engine.diagnose import Diagnostic
        def test_missing():
            raise ElementNotFoundError(Diagnostic(kind="not_found", message="Couldn't find MainPage.test1. Check its locator.\\nDetails: locator x", locator="x", searched_in="window", match_count=0))
        def test_other():
            raise ValueError("ordinary failure")
    """)
    result = pytester.runpytest("-p", "no:cacheprovider", "-v")
    result.assert_outcomes(failed=2)
    report = (pytester.path / "wtk-report" / "index.html").read_text(encoding="utf-8")
    assert "ElementNotFoundError:'Element not found'" in report
    assert "text:errorKind(error.type)" in report
    assert "Couldn't find MainPage.test1" in report
    output = result.stdout.str()
    assert "Couldn't find MainPage.test1. Check its locator." in output
    assert "wintestkit.errors.ElementNotFoundError:" not in output
    assert "ValueError: ordinary failure" in output
    assert output.count("E       Details: locator x") == 1
    assert ":4: in test_missing" in output
    assert "::test_missing - Couldn't find Main" in output
    assert "Details: none" not in output
    assert "test_missing" in output


def test_plain_errors_hide_internal_frames_and_chains_in_all_phases(
    pytester: pytest.Pytester,
) -> None:
    pytester.makepyprojecttoml("[tool.wintestkit.inspector]\nenabled = true\n")
    # Use a real module namespace so frame filtering sees an internal module.
    pytester.makepyfile(
        wtk_helper="""
        from wintestkit.errors import WtkError
        def deep(message, chained=False):
            if chained:
                try:
                    raise ValueError("hidden cause")
                except ValueError as exc:
                    raise WtkError(message) from exc
            raise WtkError(message)
    """
    )
    helper = pytester.path / "wtk_helper.py"
    helper.write_text('__name__ = "wintestkit.fake"\n' + helper.read_text(), encoding="utf-8")
    (pytester.path / "test_plain.py").write_text(
        r"""
import pytest
from wtk_helper import deep
from wintestkit.errors import ExpectationError
@pytest.fixture
def broken():
    deep("Setup failed. Try again.\nDetails: setup")
def test_first():
    deep("First failed. Try again.\nDetails: first", True)
def test_second():
    deep("Second failed. Try again.\nDetails: second")
def test_setup(broken):
    pass
def test_expect():
    raise ExpectationError("Check failed. Try again.\nDetails: check")
@pytest.fixture
def cleanup():
    yield
    deep("Cleanup failed. Try again.\nDetails: cleanup")
def test_teardown(cleanup):
    pass
""",
        encoding="utf-8",
    )
    result = pytester.runpytest("-p", "no:cacheprovider", "-q")
    result.assert_outcomes(failed=3, errors=2, passed=1)
    output = result.stdout.str()
    for text in (
        "First failed.",
        "Second failed.",
        "Setup failed.",
        "Check failed.",
        "Cleanup failed.",
        "Details: first",
        "Details: second",
        "Details: setup",
        "Details: check",
        "Details: cleanup",
    ):
        assert output.count(f"E       {text}") == 1
    assert "test_first" in output and "test_setup" in output
    assert "hidden cause" not in output
    assert "wtk_helper.py:" not in output
    assert "wintestkit.errors." not in output
    assert "AssertionError" not in output
    report = (pytester.path / "wtk-report" / "index.html").read_text(encoding="utf-8")
    assert "ExpectationError:'Check failed'" in report


def test_existing_app_is_attached_until_closed_then_fresh_app_is_owned(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, fake_apps: list[str]
) -> None:
    from wintestkit.uia import win32

    running = FakeApp(fake_apps, False, "existing")
    monkeypatch.setattr(win32, "pids_by_name", lambda name: [1] if running.running else [])
    monkeypatch.setattr(App, "attach", classmethod(lambda cls, **kwargs: running))
    project(
        pytester,
        tests="""
        def test_one(app):
            assert not app.launched

        def test_two(app):
            assert not app.launched
            app.close()

        def test_three(app):
            assert app.launched
        """,
    )
    steps: list[str] = []
    runtime.add_step_listener(lambda record: steps.append(record.action))
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=3)
    assert (steps.count("app.attach"), steps.count("app.start")) == (2, 1)
    assert fake_apps == ["close existing", "launch 1 FakeApp.exe", "close launched-1"]


@pytest.mark.parametrize(
    "arguments",
    [("--collect-only",), ("test_ui.py::test_nothing_by_this_name",), ("-k", "nothing_matches")],
)
def test_a_run_without_tests_keeps_the_last_report(
    pytester: pytest.Pytester, fake_apps: list[str], arguments: tuple[str, ...]
) -> None:
    project(pytester, tests=TWO_TESTS)
    pytester.runpytest("-p", "no:cacheprovider").assert_outcomes(passed=2)
    report = pytester.path / "wtk-report"
    evidence = report / "artifacts" / "kept.txt"
    evidence.parent.mkdir(exist_ok=True)
    evidence.write_text("kept", encoding="utf-8")
    before = {path: path.read_bytes() for path in report.rglob("*") if path.is_file()}
    result = pytester.runpytest("-p", "no:cacheprovider", *arguments)
    assert {path: path.read_bytes() for path in report.rglob("*") if path.is_file()} == before
    output = result.stdout.str()
    assert "Report:" not in output
    kept = "No test ran, so the report of the last run was kept." in output
    assert kept is ("--collect-only" not in arguments)


def test_tests_and_conftest_import_from_python_paths(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setattr(sys, "path", list(sys.path))
    before = list(sys.path)
    pytester.path.joinpath("wintestkit.yaml").write_text("python_paths: [src]\n", encoding="utf-8")
    pages = pytester.mkpydir("src").joinpath("wtk_pages_in_src.py")
    pages.write_text("NAME = 'from src'\n", encoding="utf-8")
    pytester.makeconftest("from wtk_pages_in_src import NAME\n")
    pytester.makepyfile(
        "from wtk_pages_in_src import NAME\ndef test_name():\n    assert NAME == 'from src'\n"
    )
    pytester.runpytest("-p", "no:cacheprovider", "--wtk-no-report").assert_outcomes(passed=1)
    assert str(pytester.path / "src") not in sys.path
    assert sys.path[-3:] == before[-3:]


def test_the_header_names_a_setting_that_has_no_effect(pytester: pytest.Pytester) -> None:
    pytester.path.joinpath("wintestkit.yaml").write_text("timeout: 4\n", encoding="utf-8")
    pytester.path.joinpath("wintestkit.local.yaml").write_text(
        "object_previews_share: true\n", encoding="utf-8"
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.stdout.fnmatch_lines(
        ["WinTestKit settings: wintestkit.local.yaml, line 1: object_previews_share has no effect*"]
    )


@pytest.mark.parametrize(
    ("broken", "message", "line"),
    [
        ("import os\n\nfrom orders import page", "No module named 'orders'", 2),
        ("import helper", "ZeroDivisionError: division by zero", 0),
        ("import os\ndef test_x(:", "SyntaxError: invalid syntax", 1),
    ],
)
def test_a_file_that_cannot_be_imported_is_reported_with_its_line(
    pytester: pytest.Pytester, fake_apps: list[str], broken: str, message: str, line: int
) -> None:
    project(pytester, tests=TWO_TESTS)
    pytester.makepyfile(helper="value = 1\n\nvalue / 0", test_broken=broken)
    events = pytester.path / "events.jsonl"
    result = pytester.runpytest(
        "-p", "no:cacheprovider", f"--wtk-events={events}", "--continue-on-collection-errors"
    )
    # The tests of the other files still run.
    result.assert_outcomes(passed=2, errors=1)
    sent = [json.loads(each) for each in events.read_text(encoding="utf-8").splitlines()]
    (error,) = next(event for event in sent if event["event"] == "collected")["errors"]
    assert error["file"].endswith("/test_broken.py")
    assert message in error["message"] and not error["message"].startswith("E ")
    assert error["line"] == line


def _results(pytester: pytest.Pytester) -> dict[str, Any]:
    return json.loads((pytester.path / "wtk-report/results.json").read_text(encoding="utf-8"))


def test_a_file_that_cannot_be_loaded_gets_a_report_without_a_test(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(pytester, tests=TWO_TESTS)
    pytester.makepyfile(test_broken="import nosuchmodule")
    kept = pytester.runpytest("-p", "no:cacheprovider", "--collect-only")
    assert not (pytester.path / "wtk-report").exists(), kept.stdout.str()
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["Report: *index.html"])
    results = _results(pytester)
    assert (results["tests"], results["collected"], results["exitCode"]) == ([], 2, 2)
    (error,) = results["collectErrors"]
    assert error == {
        "file": "../test_broken.py",
        "absoluteFile": str(pytester.path / "test_broken.py"),
        "message": "ModuleNotFoundError: No module named 'nosuchmodule'",
        "line": 0,
    }
    assert "nosuchmodule" in (pytester.path / "wtk-report/index.html").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("second", "arguments", "exit_code", "stopped_in"),
    [
        ("raise KeyboardInterrupt", (), 2, "test_ui.py::test_two"),
        ("assert False", ("-x",), 1, None),
    ],
)
def test_the_results_say_that_a_run_was_stopped(
    pytester: pytest.Pytester,
    second: str,
    arguments: tuple[str, ...],
    exit_code: int,
    stopped_in: str | None,
) -> None:
    pytester.makepyprojecttoml("[tool.wintestkit]\n")
    pytester.makepyfile(
        test_ui=f"def test_one(): pass\ndef test_two(): {second}\ndef test_three(): pass"
    )
    # Without the option, the interrupt would stop this run too.
    pytester.runpytest("-p", "no:cacheprovider", *arguments, no_reraise_ctrlc=True)
    results = _results(pytester)
    assert results["collected"] == 3 and results["exitCode"] == exit_code
    assert len(results["tests"]) == 3 - (2 if stopped_in else 1)
    assert results.get("stoppedIn") == stopped_in


#: Runs a failed test again, up to two times, with the hook calls of pytest-rerunfailures. Its older
#: versions stop at the report of the failure, so the teardown of that attempt is never reported.
RERUNS = """
from _pytest.runner import runtestprotocol

def pytest_runtest_protocol(item, nextitem):
    for attempt in (1, 2, 3):
        item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
        again = False
        for report in runtestprotocol(item, nextitem=nextitem, log=False):
            if report.failed and attempt < 3:
                report.outcome = "rerun"
                again = True
            item.ihook.pytest_runtest_logreport(report=report)
            if again and {older}:
                break
        item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
        if not again:
            return True
"""


@pytest.mark.parametrize("older", [False, True])
def test_a_test_that_runs_again_is_one_test_with_its_attempts(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, older: bool
) -> None:
    from wintestkit import artifacts

    def capture(app: Any, directory: Path, **_: Any) -> artifacts.ArtifactSet:
        directory.mkdir(parents=True, exist_ok=True)
        found = artifacts.ArtifactSet(directory)
        (directory / "window.webp").write_bytes(b"")
        found.add_screenshot(directory / "window.webp")
        return found

    monkeypatch.setattr(artifacts, "capture_failure", capture)
    pytester.makepyprojecttoml("[tool.wintestkit]\n")
    pytester.makeconftest(RERUNS.format(older=older))
    pytester.makepyfile(
        test_ui="""
        from wintestkit import step
        tries = []
        def test_flaky():
            tries.append(1)
            print("attempt", len(tries))
            with step(f"try {len(tries)}"):
                assert len(tries) == 2, "not yet"
        def test_broken():
            with step("save"):
                assert False, "never"
        def test_good(): pass
        """
    )
    events = pytester.path / "events.jsonl"
    pytester.runpytest("-p", "no:cacheprovider", f"--wtk-events={events}")
    results = _results(pytester)
    counts = {key: results["summary"][key] for key in ("total", "passed", "failed", "errors")}
    assert counts == {"total": 3, "passed": 2, "failed": 1, "errors": 0}
    flaky, broken, good = results["tests"]
    assert [test["outcome"] for test in (flaky, broken, good)] == ["passed", "failed", "passed"]
    assert "attempts" not in good
    (first,) = flaky["attempts"]
    assert (first["outcome"], first["message"].splitlines()[0]) == ("failed", "not yet")
    assert [step["target"] for step in first["steps"]] == ["try 1"]
    assert [step["target"] for step in flaky["steps"]] == ["try 2"]
    assert flaky["stdout"] == "attempt 2\n" and "message" not in flaky
    assert not flaky["screenshots"]
    # Each attempt keeps its own pictures.
    pictures = [test["screenshots"][0] for test in (*broken["attempts"], broken)]
    assert len(set(pictures)) == 3
    assert all((pytester.path / "wtk-report" / picture).is_file() for picture in pictures)
    sent = [json.loads(each) for each in events.read_text(encoding="utf-8").splitlines()]
    ends = [event["event"] for event in sent if event["event"] in ("test_end", "test_rerun")]
    assert ends == ["test_rerun", "test_end", "test_rerun", "test_rerun", "test_end", "test_end"]


def _parallel(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, *args: str) -> Any:
    """A run with ``pytest -n 2``, which must not notice the pytest that runs these tests."""
    pytest.importorskip("xdist")
    for name in ("PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT", "PYTEST_ADDOPTS"):
        monkeypatch.delenv(name, raising=False)
    pytester.runpytest_subprocess("-p", "no:cacheprovider", "-n", "2", *args)
    return _results(pytester)


@pytest.mark.parametrize("older", [False, True])
def test_a_parallel_run_keeps_every_attempt(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, older: bool
) -> None:
    pytester.makepyprojecttoml("[tool.wintestkit]\n")
    pytester.makeconftest(RERUNS.format(older=older))
    pytester.makepyfile(
        test_ui="""
        from wintestkit import step
        tries = []
        def test_flaky():
            tries.append(1)
            with step(f"try {len(tries)}"):
                assert len(tries) == 3, f"not yet {len(tries)}"
        def test_good(): pass
        """
    )
    results = _parallel(pytester, monkeypatch)
    assert results["collected"] == results["summary"]["total"] == 2
    tests = {test["name"]: test for test in results["tests"]}
    flaky = tests["test_flaky"]
    assert flaky["outcome"] == "passed" and "attempts" not in tests["test_good"]
    messages = [attempt["message"].splitlines()[0] for attempt in flaky["attempts"]]
    assert messages == ["not yet 1", "not yet 2"]
    steps = [[step["target"] for step in test["steps"]] for test in (*flaky["attempts"], flaky)]
    assert steps == [["try 1"], ["try 2"], ["try 3"]]


def test_a_parallel_run_says_that_it_is_not_complete(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makepyprojecttoml("[tool.wintestkit]\n")
    pytester.makepyfile(
        test_ui="def test_one(): pass\ndef test_two(): pass",
        test_broken="import nosuchmodule",
    )
    results = _parallel(pytester, monkeypatch, "--continue-on-collection-errors")
    assert results["collected"] == 2 and results["exitCode"]
    (error,) = results["collectErrors"]
    assert "nosuchmodule" in error["message"]


def test_the_first_test_replaces_the_last_report(
    pytester: pytest.Pytester, fake_apps: list[str]
) -> None:
    project(pytester, tests=TWO_TESTS)
    old = pytester.path / "wtk-report" / "artifacts" / "old.txt"
    old.parent.mkdir(parents=True)
    old.write_text("old", encoding="utf-8")
    result = pytester.runpytest("-p", "no:cacheprovider", "test_ui.py::test_one")
    result.assert_outcomes(passed=1)
    result.stdout.fnmatch_lines(["Report: *index.html"])
    assert not old.exists()


@pytest.mark.parametrize("scope", ["function", "session"])
def test_a_failing_fixture_has_the_evidence_of_its_app(
    pytester: pytest.Pytester,
    fake_apps: list[str],
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
) -> None:
    from wintestkit import artifacts

    asked: list[Any] = []

    def capture(app: Any, directory: Path, **_: Any) -> artifacts.ArtifactSet:
        asked.append(app)
        found = artifacts.ArtifactSet(directory)
        if app is not None:
            directory.mkdir(parents=True)
            (directory / "window.webp").write_bytes(b"")
            found.add_screenshot(directory / "window.webp")
        return found

    monkeypatch.setattr(artifacts, "capture_failure", capture)
    own_app = (
        """
        class Own:
            pass

        @pytest.fixture(scope="session")
        def app():
            return Own()
        """
        if scope == "session"
        else ""
    )
    project(pytester)
    pytester.makepyfile(
        test_ui=f"""
        import pytest
        {own_app}
        @pytest.fixture
        def signed_in(app):
            raise RuntimeError("the sign-in failed")

        def test_first(signed_in): pass
        def test_second(signed_in): pass
        def test_without_the_app():
            assert False
        """
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=2, failed=1)
    assert [app is not None for app in asked] == [True, True, False]
    # Nothing was saved for the last one, so no folder is named.
    assert result.stdout.str().count("artifacts: ") == 2


def results(pytester: pytest.Pytester) -> dict[str, Any]:
    saved = pytester.path / "wtk-report" / "results.json"
    return json.loads(saved.read_text(encoding="utf-8"))


def test_a_failure_in_an_app_that_was_already_open_says_so(
    pytester: pytest.Pytester, fake_apps: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "pids_by_name", lambda name: [42])
    project(pytester, tests="def test_ok(app): pass\ndef test_bad(app): assert app is None")
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(passed=1, failed=1)
    notice = "This test used a copy of FakeApp that was already open. Close it first, or set"
    assert result.stdout.str().count(notice) == 1  # only at the test that failed
    for test in results(pytester)["tests"]:
        step = test["steps"][0]
        assert (step["action"], step["args"]) == ("app.attach", {"already_open": True})


@pytest.mark.parametrize(
    ("marker", "message"),
    [
        ('timeout="long"', 'The wtk marker\'s timeout must be a number of seconds, not "long".'),
        ("timeout=-1", "The wtk marker's timeout must be a number of seconds, not -1."),
        (
            'launch="per-session"',
            'The wtk marker has launch="per-session", which doesn\'t exist. '
            'Use launch="per-test" or launch="attach".',
        ),
    ],
)
def test_wrong_marker_values_are_explained_without_a_traceback(
    pytester: pytest.Pytester, fake_apps: list[str], marker: str, message: str
) -> None:
    project(
        pytester,
        tests=f"import pytest\n@pytest.mark.wtk({marker})\ndef test_one(app): pass",
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)
    output = result.stdout.str()
    assert f"E       {message}" in output
    assert "pytest_plugin.py" not in output and "ValueError" not in output


def test_a_crashed_app_leaves_one_line_and_no_python_files_in_the_output(
    pytester: pytest.Pytester, fake_apps: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    project(
        pytester,
        tests="""
        import contextlib

        from wintestkit.errors import AppNotRunningError

        @contextlib.contextmanager
        def budget():
            yield

        @budget()
        def look(app):
            app.running = False
            raise AppNotRunningError("FakeApp is not running.")

        def test_crash(app):
            look(app)
        """,
    )
    result = pytester.runpytest("-p", "no:cacheprovider")
    result.assert_outcomes(failed=1)
    output = result.stdout.str()
    assert "in test_crash" in output and "contextlib.py" not in output
    assert "The app had closed, so there is no picture of the failure." in output
    assert "could not capture" not in output + caplog.text


def test_parallel_runs_have_a_complete_report(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``pytest -n``: the tests run in other processes and the main one writes the report."""
    pytest.importorskip("xdist")
    for name in ("PYTEST_XDIST_WORKER", "PYTEST_XDIST_WORKER_COUNT", "PYTEST_ADDOPTS"):
        monkeypatch.delenv(name, raising=False)
    project(
        pytester,
        tests="""
        import os

        import pytest

        import wintestkit

        @pytest.mark.parametrize("number", range(4))
        def test_pass(number):
            with wintestkit.step(f"step {number}"):
                print("hello", number)

        def test_fail():
            assert 1 == 2

        def test_skip():
            pytest.skip("not today")

        def test_exit():
            os._exit(3)
        """,
    )
    events = pytester.path / "events.ndjson"
    pytester.runpytest_subprocess("-p", "no:cacheprovider", "-n", "2", "--wtk-events", str(events))
    found = results(pytester)
    tests = {test["name"]: test for test in found["tests"]}
    assert found["summary"]["total"] == len(found["tests"]) == 7
    assert {name: test["outcome"] for name, test in tests.items()} == {
        **{f"test_pass[{number}]": "passed" for number in range(4)},
        "test_fail": "failed",
        "test_skip": "skipped",
        "test_exit": "failed",
    }
    assert tests["test_pass[2]"]["steps"][0]["target"] == "step 2"
    assert "hello 2" in tests["test_pass[2]"]["stdout"]
    assert tests["test_fail"]["location"]["line"] > 0
    assert "crashed" in tests["test_exit"]["message"]
    kinds = [json.loads(line)["event"] for line in events.read_text("utf-8").splitlines()]
    assert kinds.count("session_start") == 1 and kinds.count("test_end") == 7


def test_a_secret_is_in_no_file_of_the_report_and_not_in_the_output(
    pytester: pytest.Pytester, fake_apps: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit import hidden_text
    from wintestkit.engine import treedump

    monkeypatch.setattr(treedump, "dump", lambda *a, **k: 'Edit #Token "s3cret token"\n')
    project(
        pytester,
        tests="""
        import logging
        from wintestkit import hidden_text

        def test_login(app):
            token = "s3cret token"
            hidden_text.hide(token)
            print("typed", token)
            logging.getLogger("demo").warning("sent %s", token)
            assert token == "another one"
        """,
    )
    try:
        result = pytester.runpytest(
            "-p", "no:cacheprovider", "--showlocals", "--wtk-events", "events.jsonl"
        )
    finally:
        hidden_text.forget()
    result.assert_outcomes(failed=1)
    output = result.stdout.str()
    # The line of the test's own source that holds the text is hidden too.
    assert "s3cret" not in output and "typed ***" in output
    files = [p for p in pytester.path.rglob("*") if p.is_file() and p.suffix not in (".py", ".pyc")]
    assert {"results.json", "events.jsonl"} <= {p.name for p in files}
    for path in files:
        assert b"s3cret" not in path.read_bytes(), path


def test_a_parallel_run_hides_a_secret_that_was_used_before_it_was_typed(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytester.makepyprojecttoml("[tool.wintestkit]\n")
    pytester.makepyfile(
        test_ui="""
        from wintestkit import hidden_text, step

        def test_login():
            token = "s3cret" + " token"
            with step(f"look up {token}"):
                pass
            hidden_text.hide(token)
        """
    )
    (test,) = _parallel(pytester, monkeypatch)["tests"]
    assert [each["target"] for each in test["steps"]] == ["look up ***"]
