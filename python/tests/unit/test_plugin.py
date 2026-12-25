"""Tests for the pytest plugin, run with pytester and a fake application."""

import json
from pathlib import Path
from typing import Any

import pytest

from wintestkit import runtime
from wintestkit.app import App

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
    result.stderr.fnmatch_lines(["*setting launch*invalid value*"])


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
    assert steps.count("app.start") == 3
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
