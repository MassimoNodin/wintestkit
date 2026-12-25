"""Unit tests for the Page / Element model (resolver and actions are patched out)."""

import dataclasses
import re
import time
from pathlib import Path
from typing import Any

import pytest
from fakes import FakeApp, FakeElement

from wintestkit import model, runtime
from wintestkit.config import load_config
from wintestkit.engine import actions, waits
from wintestkit.engine.diagnose import Diagnostic
from wintestkit.engine.locator import ItemSelector, Locator, WindowLocator
from wintestkit.errors import (
    ActionError,
    ElementNotFoundError,
    InspectorDeadlineError,
    UIAError,
    WaitTimeoutError,
)
from wintestkit.model import (
    BoundElement,
    BoundElements,
    BoundWindow,
    Element,
    Elements,
    Page,
    Window,
)

SOURCE_LINE = 0


class MainPage(Page):
    window = Window("Name", "WTK Demo")

    credentials = Element(["ControlType", "Name"], ["Group", "Credentials"])
    username = Element(["ControlType", "ClassName"], ["Edit", "TextBox"], within=credentials)
    password = Element(["ControlType", "ClassName"], ["Edit", "PasswordBox"], within=credentials)
    sign_in = Element(["ControlType", "Name"], ["Button", "Sign in"])
    status = Element("AutomationId", "StatusText", timeout=3.0)
    oks = Elements(["ControlType", "Name"], ["Button", "OK"])
    panel_b_ok = Element(
        ["ControlType", "Name"],
        ["Button", "OK"],
        within=Element(
            ["ControlType", "Name"], ["Group", "Panel B"], window=Window("Name", "ignored")
        ),
    )
    products = Element("ControlType", "DataGrid")
    dialog_button = Element(
        ["ControlType", "Name"], ["Button", "Save"], window=Window("Name", "WTK Demo - Dialog")
    )


class ExtendedPage(MainPage):
    extra = Element(["ControlType", "Name"], ["Text", "Extra"])
    sign_in = Element(["ControlType", "Name"], ["Button", "Sign in (extended)"])


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def runtime_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[runtime.StepRecord]:
    runtime.reset()
    runtime.set_config(load_config(tmp_path, {"timeout": 10.0}))
    fake = FakeTime()
    monkeypatch.setattr(waits, "_clock", fake.clock)
    monkeypatch.setattr(waits, "_sleep", fake.sleep)
    records: list[runtime.StepRecord] = []
    runtime.add_step_listener(records.append)
    yield records  # type: ignore[misc]
    runtime.reset()


@pytest.fixture
def strict_actions() -> None:
    runtime.set_config(dataclasses.replace(runtime.get_config(), actionability="strict"))


@pytest.fixture
def exists_actions() -> None:
    runtime.set_config(dataclasses.replace(runtime.get_config(), actionability="exists"))


@pytest.fixture
def page() -> MainPage:
    window = FakeElement("Window", "WTK Demo")
    return MainPage(FakeApp([window]))  # type: ignore[arg-type]


class Recorder:
    """Patches the resolver to return a fake element and records what was asked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.element = FakeElement("Button", "Sign in", class_name="Button")
        self.calls: list[tuple[Any, Locator]] = []
        self.all_result: list[FakeElement] = []
        self.error: BaseException | None = None
        monkeypatch.setattr(model, "resolve", self._resolve)
        monkeypatch.setattr(model, "resolve_all", self._resolve_all)

    def _resolve(self, scope: Any, locator: Locator) -> FakeElement:
        self.calls.append((scope, locator))
        if self.error is not None:
            raise self.error
        return self.element

    def _resolve_all(self, scope: Any, locator: Locator) -> list[FakeElement]:
        self.calls.append((scope, locator))
        return self.all_result


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    return Recorder(monkeypatch)


def not_found(message: str = "No element matches") -> ElementNotFoundError:
    return ElementNotFoundError(
        Diagnostic(
            kind="not_found",
            message=message,
            locator="x",
            searched_in="Window",
            match_count=0,
        )
    )


# -- descriptors ----------------------------------------------------------------------------------


def test_class_access_returns_definitions_and_instance_access_binds(page: MainPage) -> None:
    assert isinstance(MainPage.sign_in, Element)
    assert isinstance(MainPage.oks, Elements)
    assert isinstance(MainPage.window, Window)
    assert isinstance(page.sign_in, BoundElement)
    assert isinstance(page.oks, BoundElements)
    assert isinstance(page.window, BoundWindow)
    assert page.sign_in.definition is MainPage.sign_in
    assert page.sign_in.page is page


def test_page_without_window_attribute_has_none() -> None:
    class Plain(Page):
        button = Element("ControlType", "Button")

    assert Plain.window is None
    assert Plain(FakeApp([])).window is None  # type: ignore[arg-type]


def test_names_owner_and_qualname() -> None:
    definition = MainPage.sign_in
    assert definition.name == "sign_in"
    assert definition.owner is MainPage
    assert definition.qualname == "MainPage.sign_in"
    assert MainPage.window.qualname == "MainPage.window"  # type: ignore[union-attr]
    assert Element("Name", "x").qualname == "<anonymous>"


def test_window_used_by_several_pages_belongs_to_the_first_page() -> None:
    class Windows:
        MAIN = Window("Name", "Main")

    class First(Page):
        window = Windows.MAIN

    class Second(Page):
        window = First.window

    assert Second.window is First.window
    assert Second.window is not None and Second.window.owner is First
    assert Second.window.qualname == f"{First.__qualname__}.window"


def test_anonymous_not_found_names_locator(page: MainPage) -> None:
    target = BoundElement(page, Element("Name", "Missing"))
    message = str(target.named_error(not_found()))
    assert model.describe_target(target) in message
    assert "<anonymous>" not in message


def test_inherited_element_keeps_its_defining_owner() -> None:
    assert ExtendedPage.username.qualname == "MainPage.username"
    assert ExtendedPage.extra.qualname == "ExtendedPage.extra"


def test_source_captures_the_definition_line() -> None:
    line = 0
    for number, text in enumerate(Path(__file__).read_text(encoding="utf-8").splitlines(), 1):
        if text.strip().startswith(
            'sign_in = Element(["ControlType", "Name"], ["Button", "Sign in"])'
        ):
            line = number
            break
    assert MainPage.sign_in.source == (__file__, line)
    assert MainPage.window.source is not None  # type: ignore[union-attr]
    assert MainPage.window.source[0] == __file__  # type: ignore[union-attr]


def test_repr_forms(page: MainPage) -> None:
    assert repr(page.sign_in) == '<BoundElement MainPage.sign_in Button[Name="Sign in"]>'
    assert repr(page.oks) == '<BoundElements MainPage.oks Button[Name="OK"]>'
    assert repr(MainPage.sign_in) == '<Element MainPage.sign_in Button[Name="Sign in"]>'
    assert repr(page.window) == '<BoundWindow MainPage.window Window[Name="WTK Demo"]>'


# -- locator building -----------------------------------------------------------------------------


def test_locator_is_built_with_within_chain() -> None:
    locator = MainPage.password.locator()
    assert locator.describe() == 'Edit[ClassName="PasswordBox", within=Group[Name="Credentials"]]'
    assert [link.control_type for link in locator.chain()] == ["Group", "Edit"]


def test_within_window_is_ignored_and_own_window_overrides() -> None:
    assert MainPage.panel_b_ok.locator().window is None
    assert (
        MainPage.panel_b_ok.locator().describe()
        == 'Button[Name="OK", within=Group[Name="Panel B"]]'
    )
    assert MainPage.dialog_button.locator().window == WindowLocator(title="WTK Demo - Dialog")


def test_elements_locator_has_no_index() -> None:
    assert MainPage.oks.locator().index is None
    with pytest.raises(TypeError):
        Elements("ControlType", "Button", index=1)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("args", "kwargs", "exception", "match"),
    [
        ((["ControlType", "Name"], ["Buton", "x"]), {}, ValueError, "valid names"),
        ((), {}, ValueError, "at least one property"),
        (("Name", "x"), {"index": -1}, ValueError, "index"),
        (("Name", "x"), {"depth": 0}, ValueError, "depth"),
        (("Name", "x"), {"timeout": -1}, ValueError, "timeout"),
        (("Name", "x"), {"within": object()}, TypeError, "within"),
        (("Name", "x"), {"within": Elements("Name", "y")}, TypeError, "within"),
        (("Name", "x"), {"window": "WTK Demo"}, TypeError, "window"),
    ],
)
def test_definition_time_validation(
    args: tuple[Any, ...], kwargs: dict[str, Any], exception: type[Exception], match: str
) -> None:
    with pytest.raises(exception, match=match):
        Element(*args, **kwargs)


def test_index_only_element_is_allowed() -> None:
    assert Element("ControlType", "Button", index=0).locator().index == 0
    assert Element(index=2).locator().describe() == "Element[index=2]"


def test_regex_matchers_are_accepted() -> None:
    element = Element(["Name", "ControlType"], [re.compile("^Item"), "ListItem"])
    assert element.locator().describe() == "ListItem[Name=/^Item/]"


def test_window_validation() -> None:
    with pytest.raises(ValueError, match="window index"):
        Window(index=-1)
    assert Window("Name", "x", process="p.exe").locator == WindowLocator(title="x", process="p.exe")


# -- pages --------------------------------------------------------------------------------------


def test_page_elements_order_and_overrides() -> None:
    names = list(MainPage.elements())
    assert names[:4] == ["credentials", "username", "password", "sign_in"]
    extended = ExtendedPage.elements()
    assert list(extended)[-1] == "extra"
    assert list(extended).index("sign_in") == 3  # keeps its original position
    assert extended["sign_in"].locator().name == "Sign in (extended)"
    assert "window" not in extended


def test_scope_uses_the_page_window(page: MainPage, recorder: Recorder) -> None:
    page.sign_in.resolve()
    scope, locator = recorder.calls[-1]
    assert scope.app is page.app
    assert scope.window == WindowLocator(title="WTK Demo")
    assert locator.describe() == 'Button[Name="Sign in"]'


def test_scope_without_window_is_none(recorder: Recorder) -> None:
    class Plain(Page):
        button = Element("ControlType", "Button")

    Plain(FakeApp([])).button.resolve()  # type: ignore[arg-type]
    assert recorder.calls[-1][0].window is None


def test_page_check_reports_each_element(page: MainPage, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_resolve(scope: Any, locator: Locator) -> FakeElement:
        if locator.name == "Sign in":
            raise not_found('No element matches Button[Name="Sign in"]')
        return FakeElement("Button", "x")

    monkeypatch.setattr(model, "resolve", fake_resolve)
    monkeypatch.setattr(model, "resolve_all", lambda scope, locator: [])
    results = page.check()
    assert set(results) == set(MainPage.elements())
    assert isinstance(results["sign_in"], ElementNotFoundError)
    assert results["username"] is None
    assert results["oks"] is None


# -- actions: steps, waits, timeouts --------------------------------------------------------------


def test_click_emits_a_step(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    seen: dict[str, Any] = {}

    def fake_click(element: Any, *, mode: str, **_kw: Any) -> str:
        seen["mode"] = mode
        return "invoke"

    monkeypatch.setattr(actions, "click", fake_click)
    page.sign_in.click()
    assert seen["mode"] == "mouse"
    (record,) = runtime_setup
    assert record.action == "click"
    assert record.target == "MainPage.sign_in"
    assert record.locator == 'Button[Name="Sign in"]'
    assert record.args == {"mode": "mouse", "strategy": "invoke"}
    assert record.status == "passed"


def test_click_mode_comes_from_the_call_or_config(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    modes: list[str] = []
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: modes.append(mode) or "x")
    page.sign_in.click(mode="mouse")
    runtime.set_config(load_config(tmp_path, {"input_mode": "mouse"}))
    page.sign_in.click()
    assert modes == ["mouse", "mouse"]


def test_type_redacts_password_input(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    monkeypatch.setattr(actions, "type_text", lambda el, text, *, clear, keys: "value")
    page.username.type("admin")
    page.password.type("hunter2", clear=False)
    username, password = runtime_setup
    assert username.args == {"text": "admin", "clear": True, "keys": False, "strategy": "value"}
    assert password.args == {"text": "***", "clear": "***", "keys": "***", "strategy": "value"}
    assert "hunter2" not in str([r.to_dict() for r in runtime_setup])


def test_failed_action_records_the_error(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    def boom(element: Any) -> None:
        raise ActionError("cannot hover")

    monkeypatch.setattr(actions, "hover", boom)
    with pytest.raises(ActionError):
        page.sign_in.hover()
    assert runtime_setup[0].status == "failed"
    assert runtime_setup[0].error == {"type": "ActionError", "message": "cannot hover"}


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("method", ["type", "press"])
def test_id_only_password_and_explicit_secret_hide_input_and_provider_errors(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
    explicit: bool,
    method: str,
) -> None:
    recorder.element.properties["IsPassword"] = not explicit
    sentinel = "PRIVATE_INPUT_SENTINEL"

    def fail(*args: Any, **kwargs: Any) -> None:
        raise ActionError(f"provider rejected {sentinel}")

    monkeypatch.setattr(actions, "type_text" if method == "type" else "press", fail)
    with pytest.raises(ActionError) as failure:
        getattr(page.status, method)(sentinel, secret=explicit)
    assert sentinel not in str(failure.value)
    assert sentinel not in str([record.to_dict() for record in runtime_setup])
    assert runtime_setup[-1].status == "failed"


@pytest.mark.parametrize("method", ["type", "press"])
@pytest.mark.parametrize("classification", ["password", "ordinary", "raises"])
def test_text_entry_classifies_before_recording_failure(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
    method: str,
    classification: str,
) -> None:
    sentinel = "PRIVATE_INPUT_SENTINEL"

    def classify(self: Any, element: Any) -> bool:
        if classification == "raises":
            raise ActionError(f"classification failed: {sentinel}")
        return classification == "password"

    def fail(*args: Any, **kwargs: Any) -> None:
        raise ActionError(f"provider failed: {sentinel}")

    monkeypatch.setattr(actions.PasswordClassifier, "is_password", classify)
    monkeypatch.setattr(actions, "type_text" if method == "type" else "press", fail)
    with pytest.raises(ActionError) as failure:
        getattr(page.status, method)(sentinel)
    record = runtime_setup[-1]
    if classification == "ordinary":
        assert f"provider failed: {sentinel}" in str(failure.value)
        assert sentinel in str(record.to_dict())
    else:
        assert sentinel not in str(failure.value)
        assert sentinel not in str(record.to_dict())


@pytest.mark.parametrize("method", ["type", "press"])
@pytest.mark.parametrize("password", [False, True])
def test_text_action_keeps_wpf_classification_on_later_deadline(
    page, recorder, monkeypatch, runtime_setup, method, password
):
    from types import SimpleNamespace

    from wintestkit.backends.element import WpfElement

    class Client:
        reads = 0

        def read(self, object_id, generation, paths, *, deadline):
            self.reads += 1
            return [SimpleNamespace(value=SimpleNamespace(status="ok", scalar=password))], "read"

        def release(self, *args, **kwargs):
            pass

    client = Client()
    element = WpfElement(client, SimpleNamespace(session_id="s", object_id="o", generation=1), 1)
    calls = 0

    def action(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise InspectorDeadlineError("later action deadline", code="timeout")
        return "value"

    def perform(self, timeout, operation):
        operation(element)
        return operation(element)

    monkeypatch.setattr(model.BoundControl, "perform", perform)
    monkeypatch.setattr(actions, "type_text" if method == "type" else "press", action)
    expected = ActionError if password else InspectorDeadlineError
    with pytest.raises(expected) as error:
        getattr(page.status, method)("private-value")
    assert ("details redacted" in str(error.value)) is password
    if password:
        assert "private-value" not in str(error.value)
        assert "private-value" not in str(runtime_setup[-1].to_dict())
    assert client.reads == 1


def test_id_only_password_success_is_redacted(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    recorder.element.properties["IsPassword"] = True
    monkeypatch.setattr(actions, "type_text", lambda *args, **kwargs: "value")
    page.status.type("PRIVATE_INPUT_SENTINEL")
    assert runtime_setup[-1].args["text"] == runtime.REDACTED
    assert "PRIVATE_INPUT_SENTINEL" not in str(runtime_setup[-1].to_dict())


def test_every_action_emits_a_step_and_calls_the_engine(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    cases = [
        ("double_click", (), "double_click"),
        ("right_click", (), "right_click"),
        ("clear", (), "clear"),
        ("expand", (), "expand"),
        ("collapse", (), "collapse"),
        ("focus", (), "focus"),
        ("press", ("Ctrl+S",), "press"),
        ("select", ("Blue",), "select"),
        ("check", (), "check"),
        ("uncheck", (), "uncheck"),
    ]
    for method, args, action in cases:
        called: list[str] = []
        for name in (
            "double_click",
            "right_click",
            "clear",
            "expand",
            "collapse",
            "focus",
            "press",
            "select",
            "set_checked",
        ):
            monkeypatch.setattr(actions, name, lambda *a, _n=name, _c=called, **k: _c.append(_n))
        getattr(page.sign_in, method)(*args)
        assert called, method  # the engine function ran
        assert runtime_setup[-1].action == action, method


@pytest.mark.usefixtures("strict_actions")
def test_actions_wait_for_enabled(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_enabled = False
    polls = [0]
    original = recorder._resolve

    def resolve(scope: Any, locator: Locator) -> FakeElement:
        polls[0] += 1
        if polls[0] == 4:
            recorder.element.is_enabled = True
        return original(scope, locator)

    monkeypatch.setattr(model, "resolve", resolve)
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: "invoke")
    page.sign_in.click()
    assert polls[0] == 4


@pytest.mark.usefixtures("strict_actions")
def test_actions_time_out_naming_the_unmet_state(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_enabled = False
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: "invoke")
    with pytest.raises(WaitTimeoutError) as exc_info:
        page.sign_in.click(timeout=2)
    assert str(exc_info.value) == (
        'MainPage.sign_in isn\'t enabled after 2 s. Check its state, or wait longer with timeout=.\nDetails: waiting for MainPage.sign_in Button[Name="Sign in"] to be enabled.'
    )


@pytest.mark.parametrize(
    ("attribute", "state"), [("is_enabled", "enabled"), ("is_offscreen", "visible")]
)
@pytest.mark.usefixtures("strict_actions")
def test_zero_timeout_names_unactionable_state(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch, attribute: str, state: str
) -> None:
    setattr(recorder.element, attribute, attribute == "is_offscreen")
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: False)
    with pytest.raises(WaitTimeoutError) as error:
        page.sign_in.click(timeout=0)
    assert str(error.value) == (
        f'MainPage.sign_in isn\'t {state}. Check its state, or wait with timeout=.\nDetails: waiting for MainPage.sign_in Button[Name="Sign in"] to be {state}.'
    )


@pytest.mark.parametrize("first_poll_deadline", [False, True])
@pytest.mark.usefixtures("strict_actions")
def test_action_deadline_preserves_disabled_state(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch, first_poll_deadline: bool
) -> None:
    clock = FakeTime()
    monkeypatch.setattr(waits, "_clock", clock.clock)
    monkeypatch.setattr(waits, "_sleep", clock.sleep)
    recorder.element.is_enabled = False
    with pytest.raises(WaitTimeoutError) as uia_error:
        page.sign_in.click(timeout=1)
    clock.now = 0.0
    original = recorder._resolve
    calls = 0

    def resolve(scope: Any, locator: Locator) -> FakeElement:
        nonlocal calls
        calls += 1
        if calls == (1 if first_poll_deadline else 2):
            clock.now = 1.0
            raise InspectorDeadlineError("WPF query deadline", code="timeout")
        return original(scope, locator)

    monkeypatch.setattr(model, "resolve", resolve)
    with pytest.raises(WaitTimeoutError) as error:
        page.sign_in.click(timeout=1)
    assert str(error.value) == str(uia_error.value)
    assert str(error.value) == (
        'MainPage.sign_in isn\'t enabled after 1 s. Check its state, or wait longer with timeout=.\nDetails: waiting for MainPage.sign_in Button[Name="Sign in"] to be enabled.'
    )
    assert calls == 2


@pytest.mark.usefixtures("strict_actions")
def test_offpage_elements_wait_for_visibility_unless_scrollable(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_offscreen = True
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: False)
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: "invoke")
    with pytest.raises(WaitTimeoutError, match="to be visible"):
        page.sign_in.click(timeout=1)
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: name == "ScrollItem")
    page.sign_in.click(timeout=1)  # scrollable: ensure_visible handles it


@pytest.mark.usefixtures("strict_actions")
def test_offscreen_managed_element_does_not_map_virtualized_pattern(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_offscreen = True
    monkeypatch.setattr(model, "WpfElement", type(recorder.element))
    names = []

    def has_pattern(element: Any, name: str) -> bool:
        names.append(name)
        return False

    monkeypatch.setattr(model.patterns, "has_pattern", has_pattern)
    with pytest.raises(WaitTimeoutError, match="to be visible"):
        page.sign_in.click(timeout=0)
    assert "ScrollItem" in names
    assert "VirtualizedItem" not in names


@pytest.mark.parametrize("mode", ["strict", "exists"])
def test_only_strict_mode_lets_the_action_wait_for_a_visible_area(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    runtime.set_config(dataclasses.replace(runtime.get_config(), actionability=mode))
    deadlines: list[float | None] = []

    def click(el: Any, *, mode: str, **_kw: Any) -> None:
        deadlines.append(actions._reveal_deadline.get())

    monkeypatch.setattr(actions, "click", click)
    before = time.monotonic()
    page.sign_in.click(timeout=3)
    (deadline,) = deadlines
    if mode == "exists":
        assert deadline is None
    else:
        assert deadline is not None
        assert before + 3 <= deadline <= time.monotonic() + 3  # the action's own timeout
    assert actions._reveal_deadline.get() is None  # reset after the action


def test_strict_is_the_default_actionability() -> None:
    assert runtime.get_config().actionability == "strict"


@pytest.mark.usefixtures("exists_actions")
def test_exists_mode_waits_only_for_the_element_and_acts(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_enabled = True
    seen: list[Any] = []
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: seen.append(el))
    page.sign_in.click()
    assert len(seen) == 1
    assert len(recorder.calls) == 1


@pytest.mark.usefixtures("exists_actions")
def test_exists_mode_fails_at_once_on_a_disabled_element(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_enabled = False
    clicked: list[Any] = []
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: clicked.append(el))
    with pytest.raises(ActionError) as exc_info:
        page.sign_in.click(timeout=5)
    assert str(exc_info.value) == (
        'MainPage.sign_in Button[Name="Sign in"] is disabled, and the action didn\'t wait '
        "because actionability is set to exists. Wait with expect(...).to_be_enabled(), or set "
        "actionability: strict."
    )
    assert not clicked
    assert len(recorder.calls) == 1  # no polling


@pytest.mark.usefixtures("exists_actions")
def test_exists_mode_fails_at_once_on_a_hidden_element(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_offscreen = True
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: False)
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: "invoke")
    with pytest.raises(ActionError) as exc_info:
        page.sign_in.click(timeout=5)
    assert str(exc_info.value) == (
        'MainPage.sign_in Button[Name="Sign in"] is hidden (off-screen and can\'t be scrolled '
        "into view), and the action didn't wait because actionability is set to exists. Wait with "
        "expect(...).to_be_visible(), or set actionability: strict."
    )
    assert len(recorder.calls) == 1


@pytest.mark.usefixtures("exists_actions")
def test_exists_mode_acts_on_a_scrollable_offscreen_element(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_offscreen = True
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: name == "ScrollItem")
    seen: list[Any] = []
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: seen.append(el))
    page.sign_in.click(timeout=1)
    assert len(seen) == 1


@pytest.mark.usefixtures("strict_actions")
def test_strict_mode_waits_for_the_element_to_become_visible(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder.element.is_offscreen = True
    polls = [0]
    original = recorder._resolve

    def resolve(scope: Any, locator: Locator) -> FakeElement:
        polls[0] += 1
        if polls[0] == 3:
            recorder.element.is_offscreen = False
        return original(scope, locator)

    monkeypatch.setattr(model, "resolve", resolve)
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: False)
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: "invoke")
    page.sign_in.click()
    assert polls[0] == 3


@pytest.mark.usefixtures("exists_actions")
def test_exists_mode_still_retries_once_when_the_element_vanishes(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = [0]

    def flaky(element: Any, **_kw: Any) -> None:
        attempts[0] += 1
        if attempts[0] == 1:
            raise UIAError("gone", element_gone=True)

    monkeypatch.setattr(actions, "double_click", flaky)
    page.sign_in.double_click()
    assert attempts[0] == 2


def test_timeout_precedence(page: MainPage, recorder: Recorder) -> None:
    recorder.error = not_found()
    with pytest.raises(ElementNotFoundError, match=r"waited 5\.0s"):
        page.sign_in.resolve(timeout=5)  # per call wins
    with pytest.raises(ElementNotFoundError, match=r"waited 3\.0s"):
        page.status.resolve()  # Element(timeout=3.0) beats config
    with pytest.raises(ElementNotFoundError, match=r"waited 10\.0s"):
        page.sign_in.resolve()  # falls back to config


def test_resolve_error_message_carries_the_diagnostic(page: MainPage, recorder: Recorder) -> None:
    recorder.error = not_found('No element matches Button[Name="Sign in"] in Window "WTK Demo"')
    with pytest.raises(ElementNotFoundError) as exc_info:
        page.sign_in.resolve(timeout=0)
    assert str(exc_info.value).startswith("Couldn't find MainPage.sign_in in DemoApp.")
    assert exc_info.value.diagnostic.message == str(exc_info.value)


def test_element_gone_mid_action_is_retried_once(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = [0]

    def flaky(element: Any, **_kw: Any) -> None:
        attempts[0] += 1
        if attempts[0] == 1:
            raise UIAError("gone", element_gone=True)

    monkeypatch.setattr(actions, "double_click", flaky)
    page.sign_in.double_click()
    assert attempts[0] == 2
    assert len(recorder.calls) == 2  # resolved again before the retry


def test_element_gone_twice_raises(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    def always(element: Any, **_kw: Any) -> None:
        raise UIAError("gone", element_gone=True)

    monkeypatch.setattr(actions, "double_click", always)
    with pytest.raises(UIAError):
        page.sign_in.double_click()


def test_other_uia_errors_are_not_retried(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = [0]

    def failing(element: Any, **_kw: Any) -> None:
        attempts[0] += 1
        raise UIAError("com failure")

    monkeypatch.setattr(actions, "double_click", failing)
    with pytest.raises(UIAError):
        page.sign_in.double_click()
    assert attempts[0] == 1


# -- reads and queries ----------------------------------------------------------------------------


def test_reads_resolve_and_read(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "get_text", lambda el: "text!")
    monkeypatch.setattr(actions, "get_value", lambda el: "value!")
    monkeypatch.setattr(actions, "is_checked", lambda el: True)
    monkeypatch.setattr(actions, "selected_items", lambda el: ["a"])
    assert page.status.text == "text!"
    assert page.status.value == "value!"
    assert page.status.is_checked() is True
    assert page.status.selected_items() == ["a"]
    assert page.status.is_enabled() is True
    assert page.status.info().name == "Sign in"


def test_exists_and_is_visible_do_not_raise(page: MainPage, recorder: Recorder) -> None:
    assert page.sign_in.exists() is True
    assert page.sign_in.is_visible() is True
    recorder.element.is_offscreen = True
    assert page.sign_in.is_visible() is False
    recorder.error = not_found()
    assert page.sign_in.exists() is False
    assert page.sign_in.is_visible() is False
    assert page.sign_in.exists(timeout=1) is False


def test_exists_waits_for_the_element(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    polls = [0]
    original = recorder._resolve

    def appears_later(scope: Any, locator: Locator) -> FakeElement:
        polls[0] += 1
        if polls[0] < 3:
            raise not_found()
        return original(scope, locator)

    monkeypatch.setattr(model, "resolve", appears_later)
    assert page.sign_in.exists(timeout=5) is True
    assert polls[0] == 3


def test_wait_for_returns_self(page: MainPage, recorder: Recorder) -> None:
    bound = page.sign_in
    assert bound.wait_for("enabled") is bound
    assert bound.wait_for("visible", timeout=1) is bound


# -- derivation -----------------------------------------------------------------------------------


def test_nth_row_and_cell_derive_locators(page: MainPage) -> None:
    assert page.sign_in.nth(2).locator.index == 2
    assert page.sign_in.locator.index is None  # the original is untouched
    assert page.products.row(3).locator.item == ItemSelector("row", 3)
    assert page.products.cell(5, "Name").locator.item == ItemSelector("cell", 5, "Name")
    assert page.products.row(3).locator.describe() == "DataGrid > row(3)"
    assert page.products.cell(5, "Name").qualname == "MainPage.products"


def test_derived_elements_resolve_with_their_own_locator(
    page: MainPage, recorder: Recorder
) -> None:
    page.products.cell(1, 2).resolve()
    assert recorder.calls[-1][1].item == ItemSelector("cell", 1, 2)


# -- collections ----------------------------------------------------------------------------------


def test_collections(page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch) -> None:
    recorder.all_result = [FakeElement("Button", "OK"), FakeElement("Button", "OK")]
    monkeypatch.setattr(actions, "get_text", lambda el: f"text-{el.runtime_id}")
    oks = page.oks
    assert oks.count() == 2
    assert len(oks) == 2
    assert oks.first().locator.index == 0
    assert oks.last().locator.index == 1
    assert [b.locator.index for b in oks.all()] == [0, 1]
    assert [b.locator.index for b in oks] == [0, 1]
    assert oks.texts() == [f"text-{e.runtime_id}" for e in recorder.all_result]


def test_empty_collection(page: MainPage, recorder: Recorder) -> None:
    assert page.oks.count() == 0
    assert page.oks.count(timeout=2) == 0
    assert page.oks.all() == []
    with pytest.raises(ActionError, match="matches no elements"):
        page.oks.last()


def test_collection_count_waits_for_first_match(
    page: MainPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    polls = [0]

    def later(scope: Any, locator: Locator) -> list[FakeElement]:
        polls[0] += 1
        return [FakeElement("Button", "OK")] if polls[0] >= 3 else []

    monkeypatch.setattr(model, "resolve_all", later)
    assert page.oks.count(timeout=5) == 1
    assert polls[0] == 3


def test_filter_narrows_the_locator(page: MainPage, recorder: Recorder) -> None:
    narrowed = page.oks.filter(["ClassName", "AutomationId"], ["Button", re.compile("^ok")])
    assert (
        narrowed.locator.describe() == 'Button[Name="OK", ClassName="Button", AutomationId=/^ok/]'
    )
    assert page.oks.locator.class_name is None  # original untouched
    narrowed.count()
    assert recorder.calls[-1][1] == narrowed.locator


# -- windows --------------------------------------------------------------------------------------


def test_bound_window_operations(
    page: MainPage, monkeypatch: pytest.MonkeyPatch, runtime_setup: list[runtime.StepRecord]
) -> None:
    dialog = FakeElement("Window", "WTK Demo")
    monkeypatch.setattr(model, "resolve_window", lambda app, wl: dialog)
    states: list[str] = []
    monkeypatch.setattr(model.patterns, "window_set_state", lambda el, state: states.append(state))
    closed: list[Any] = []
    monkeypatch.setattr(model.patterns, "window_close", closed.append)
    window = page.window
    assert window.title == "WTK Demo"
    assert window.exists() is True
    assert window.is_visible() is True
    window.maximize()
    window.minimize()
    window.restore()
    window.close()
    assert states == ["maximized", "minimized", "normal"]
    assert closed == [dialog]
    assert [r.action for r in runtime_setup] == [
        "window.maximize",
        "window.minimize",
        "window.restore",
        "window.close",
    ]
    assert window.locator == WindowLocator(title="WTK Demo")
    assert window.wait_for("visible") is window


def test_missing_window_does_not_exist(page: MainPage, monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.errors import WindowNotFoundError

    def missing(app: Any, wl: Any) -> None:
        raise WindowNotFoundError(
            Diagnostic(
                kind="window_not_found",
                message="No window matches",
                locator="Window",
                searched_in="Application",
                match_count=0,
            )
        )

    monkeypatch.setattr(model, "resolve_window", missing)
    assert page.window.exists() is False
    assert page.window.is_visible() is False


# -- positioned clicks, drags and wheel -------------------------------------------------------


def test_positioned_modified_click_forces_mouse_mode_and_records_arguments(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    seen: dict[str, Any] = {}

    def fake_click(element: Any, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "mouse"

    monkeypatch.setattr(actions, "click", fake_click)
    page.sign_in.click(mode="pattern", x=4, y=6, button="right", modifiers="Ctrl+Shift")
    assert seen == {"mode": "mouse", "button": "right", "offset": (4, 6), "modifiers": (0x11, 0x10)}
    assert runtime_setup[0].args == {
        "mode": "mouse",
        "x": 4,
        "y": 6,
        "button": "right",
        "modifiers": "Ctrl+Shift",
        "strategy": "mouse",
    }


def test_click_arguments_are_validated_before_any_step(
    page: MainPage, recorder: Recorder, runtime_setup: list[runtime.StepRecord]
) -> None:
    with pytest.raises(ActionError, match="together"):
        page.sign_in.click(x=3)
    with pytest.raises(ActionError, match="unrecognized modifier"):
        page.sign_in.double_click(modifiers="Hyper")
    assert runtime_setup == []


def test_middle_click_double_click_and_right_click_pass_position(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    calls: list[tuple[str, Any]] = []
    for name in ("double_click", "right_click", "middle_click"):
        monkeypatch.setattr(actions, name, lambda el, _n=name, **kw: calls.append((_n, kw)))
    page.sign_in.double_click(x=1, y=2, modifiers="Alt")
    page.sign_in.right_click(x=3, y=4)
    page.sign_in.middle_click(modifiers="Shift")
    assert calls == [
        ("double_click", {"offset": (1, 2), "modifiers": (0x12,)}),
        ("right_click", {"offset": (3, 4), "modifiers": ()}),
        ("middle_click", {"offset": None, "modifiers": (0x10,)}),
    ]
    assert [r.action for r in runtime_setup] == ["double_click", "right_click", "middle_click"]
    assert runtime_setup[0].args == {"x": 1, "y": 2, "modifiers": "Alt"}


def test_drag_to_records_the_target_and_offsets(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    seen: dict[str, Any] = {}
    monkeypatch.setattr(actions, "drag_to", lambda el, dest, **kw: seen.update(dest=dest, **kw))
    page.sign_in.drag_to(
        page.status, source_offset=(1, 2), target_offset=(3, 4), modifiers="Ctrl", button="middle"
    )
    assert seen["dest"] is recorder.element
    assert seen["source_offset"] == (1, 2) and seen["target_offset"] == (3, 4)
    assert seen["button"] == "middle" and seen["modifiers"] == (0x11,)
    (record,) = runtime_setup
    assert record.action == "drag_to"
    assert record.args == {
        "target": "MainPage.status",
        "button": "middle",
        "modifiers": "Ctrl",
        "source_offset": [1, 2],
        "target_offset": [3, 4],
    }


def test_drag_to_accepts_a_window(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(actions, "drag_to", lambda el, dest, **kw: seen.append(dest))
    page.sign_in.drag_to(page.window)
    assert len(seen) == 1


def test_drag_by_and_scroll_record_their_arguments(
    page: MainPage,
    recorder: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    runtime_setup: list[runtime.StepRecord],
) -> None:
    calls: list[tuple[str, Any, dict[str, Any]]] = []
    monkeypatch.setattr(
        actions, "drag_by", lambda el, dx, dy, **kw: calls.append(("drag_by", (dx, dy), kw))
    )
    monkeypatch.setattr(
        actions, "scroll", lambda el, clicks, **kw: calls.append(("scroll", clicks, kw))
    )
    page.sign_in.drag_by(10, -5, source_offset=(2, 2))
    page.sign_in.scroll(-3, x=1, y=1, horizontal=True)
    assert calls[0] == (
        "drag_by",
        (10, -5),
        {"source_offset": (2, 2), "button": "left", "modifiers": ()},
    )
    assert calls[1] == ("scroll", -3, {"offset": (1, 1), "horizontal": True})
    assert runtime_setup[0].args == {"dx": 10, "dy": -5, "source_offset": [2, 2]}
    assert runtime_setup[1].args == {"x": 1, "y": 1, "clicks": -3, "horizontal": True}


def test_instant_managed_collection_and_element_have_operation_budget(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    from wintestkit.engine.managed import locator_deadline

    attached = False

    def query(*args: Any) -> list[FakeElement]:
        nonlocal attached
        assert locator_deadline() > time.monotonic() + 1
        attached = True
        return [recorder.element] * 13

    def single(*args: Any) -> FakeElement:
        assert query()
        return recorder.element

    monkeypatch.setattr(model, "resolve", single)
    monkeypatch.setattr(model, "resolve_all", query)
    assert page.sign_in.exists()
    assert attached
    assert page.oks.count() == 13
    assert len(page.oks) == 13
    assert len(page.oks.all()) == 13
    assert len(list(page.oks)) == 13


def test_instant_managed_busy_propagates(page: MainPage, recorder: Recorder) -> None:
    recorder.error = InspectorDeadlineError("busy", code="timeout", busy=True)
    with pytest.raises(InspectorDeadlineError, match="busy"):
        page.sign_in.exists()


def test_unclassified_resolution_failure_remains_sensitive(
    page: MainPage, recorder: Recorder
) -> None:
    recorder.error = InspectorDeadlineError("dispatcher unavailable", code="dispatcherUnavailable")
    with pytest.raises(ActionError, match="details redacted"):
        page.status.type("ordinary text")


@pytest.mark.usefixtures("exists_actions")
@pytest.mark.parametrize("password", [False, True])
def test_disabled_target_failure_follows_its_classification(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch, password: bool
) -> None:
    recorder.element.is_enabled = False
    monkeypatch.setattr(actions, "is_password", lambda el: password)
    for act in (lambda: page.status.type("ordinary text"), lambda: page.status.press("Enter")):
        with pytest.raises(ActionError) as failure:
            act()
        assert ("details redacted" in str(failure.value)) is password
        assert ("is disabled" in str(failure.value)) is not password


@pytest.mark.parametrize("method", ["type", "press", "send_keys"])
def test_a_control_that_is_not_there_is_reported_in_full(
    page: MainPage, recorder: Recorder, runtime_setup: Any, method: str
) -> None:
    from wintestkit import finders

    def act(**options: Any) -> None:
        if method == "send_keys":
            finders.send_keys(page.status, "PRIVATE", timeout=0, **options)
        else:
            getattr(page.status, method)("PRIVATE", timeout=0, **options)

    message = "Couldn't find MainPage.status. Check its locator. (closest: Edit #Status2)"
    recorder.error = ElementNotFoundError(Diagnostic("not_found", message, "x", "x", 0))
    with pytest.raises(ElementNotFoundError, match="closest: Edit #Status2") as failure:
        act()
    record = runtime_setup[-1].to_dict()
    assert record["error"]["type"] == "ElementNotFoundError"
    assert record["error"]["diagnostic"]["locator"] == "x"
    assert "PRIVATE" not in str(failure.value) and "PRIVATE" not in str(record)

    recorder.error = ElementNotFoundError(Diagnostic("not_found", message, "x", "x", 0))
    with pytest.raises(ActionError, match="details redacted"):
        act(secret=True)


def test_mouse_checked_state_and_unchanged_dialog(monkeypatch: pytest.MonkeyPatch) -> None:
    element = FakeElement("CheckBox", "Choice")
    state = [False]
    clicks: list[str] = []
    monkeypatch.setattr(actions, "is_checked", lambda el: state[0])

    def click(el: Any, *, mode: str) -> str:
        clicks.append(mode)
        state[0] = True
        return mode

    monkeypatch.setattr(actions, "click", click)
    actions.set_checked(element, True, mode="mouse", timeout=0)
    actions.set_checked(element, True, mode="mouse", timeout=0)
    assert clicks == ["mouse"]
    with pytest.raises(ActionError, match="whether a dialog opened"):
        actions.set_checked(element, False, mode="mouse", timeout=0)


@pytest.mark.usefixtures("exists_actions")
def test_exists_mode_acts_on_an_offscreen_item_the_agent_can_scroll(
    page: MainPage, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A realized grid cell or list item has no ScrollItem pattern of its own but still scrolls."""
    recorder.element.is_offscreen = True
    monkeypatch.setattr(model.patterns, "has_pattern", lambda el, name: False)
    monkeypatch.setattr(actions, "scrolls_through_agent", lambda el: True)
    seen: list[Any] = []
    monkeypatch.setattr(actions, "click", lambda el, *, mode, **_kw: seen.append(el))
    page.sign_in.click(timeout=1)
    assert len(seen) == 1


@pytest.mark.parametrize(
    "change", ["normal", "password", "later_password", "outside", "later_outside", "unclassified"]
)
def test_delegated_typing_focus_and_report(page, monkeypatch, runtime_setup, change):
    from wintestkit.backends.element import WpfElement
    from wintestkit.inspector.client import FocusResult
    from wintestkit.inspector.models import ObjectRef, TypeInfo
    from wintestkit.uia import input as keyboard

    info = TypeInfo("T", "T", "A", "T, A", ())
    target_ref = ObjectRef("s", "target", 1, info, "d")
    part_ref = ObjectRef("s", "part", 1, info, "d")

    class Client:
        calls = 0

        def focused(self, scope, *, deadline):
            assert scope == target_ref
            self.calls += 1
            later = self.calls >= 5
            return FocusResult(
                part_ref,
                change == "password" or (change == "later_password" and later),
                change != "unclassified",
                change != "outside" and not (change == "later_outside" and later),
            )

        def release(self, *args, **kwargs):
            pass

    client = Client()
    element = WpfElement(client, target_ref, 1)
    monkeypatch.setattr(model.BoundControl, "perform", lambda self, timeout, fn: fn(element))
    monkeypatch.setattr(actions.PasswordClassifier, "is_password", lambda self, el: False)
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(actions, "_wpf_window", lambda el: 1)
    monkeypatch.setattr(keyboard.win32, "MapVirtualKeyW", lambda *args: 0)
    sent = []
    monkeypatch.setattr(
        keyboard.win32, "SendInput", lambda count, events, size: sent.append(count) or count
    )
    monkeypatch.setattr(keyboard.time, "sleep", lambda seconds: None)
    if change in ("outside", "later_outside", "unclassified"):
        with pytest.raises(ActionError) as error:
            page.status.type("abc", keys=True, clear=False)
        if change == "unclassified":
            assert error.value.code == "focusUnclassified"
            assert runtime_setup[-1].error["code"] == "focusUnclassified"
        if change == "later_outside":
            assert len(sent) == 2
        else:
            assert not sent
    else:
        page.status.type("abc", keys=True, clear=False)
        expected = "***" if change in ("password", "later_password") else "abc"
        assert runtime_setup[-1].args["text"] == expected
        assert len(sent) == 4


@pytest.mark.parametrize("method", ["type", "press", "send_keys"])
@pytest.mark.parametrize("password, explicit", [(False, False), (True, False), (False, True)])
def test_wpf_focus_failure_follows_classification(
    page, recorder, monkeypatch, runtime_setup, method, password, explicit
):
    from types import SimpleNamespace

    from wintestkit import finders
    from wintestkit.backends.element import WpfElement

    class Client:
        def read(self, object_id, generation, paths, *, deadline):
            return [SimpleNamespace(value=SimpleNamespace(status="ok", scalar=password))], "read"

        def act_focus(self, *args, **kwargs):
            raise ActionError("focus unavailable", code="actionUnsupported")

        def release(self, *args, **kwargs):
            pass

    element = WpfElement(Client(), SimpleNamespace(session_id="s", object_id="o", generation=1), 1)
    monkeypatch.setattr(model.BoundControl, "perform", lambda self, timeout, fn: fn(element))
    monkeypatch.setattr(actions, "_wpf_window", lambda *args, **kwargs: None)
    with pytest.raises(ActionError) as failure:
        if method == "send_keys":
            finders.send_keys(page.status, "5", secret=explicit)
        else:
            getattr(page.status, method)("5", secret=explicit)
    if password or explicit:
        assert "details redacted" in str(failure.value)
        assert "focus unavailable" not in str(failure.value)
    else:
        assert failure.value.code == "actionUnsupported"
        assert "focus unavailable" in str(failure.value)
        assert runtime_setup[-1].error["code"] == "actionUnsupported"


@pytest.mark.parametrize("method", ["type", "press", "send_keys"])
def test_retry_classification_failure_remains_sensitive(
    page, recorder, monkeypatch, runtime_setup, method
):
    from wintestkit import finders

    calls = 0

    def classify(self, element):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ActionError("private classification failure")
        return False

    def perform(self, timeout, operation):
        operation(recorder.element)
        operation(recorder.element)

    monkeypatch.setattr(actions.PasswordClassifier, "is_password", classify)
    monkeypatch.setattr(model.BoundControl, "perform", perform)
    monkeypatch.setattr(actions, "type_text", lambda *args, **kwargs: "keys")
    monkeypatch.setattr(actions, "press", lambda *args, **kwargs: None)
    monkeypatch.setattr(finders, "uia_of", lambda el: el)
    monkeypatch.setattr(actions, "focus", lambda el: None)
    monkeypatch.setattr(actions, "_keyboard_target", lambda el: None)
    monkeypatch.setattr(finders, "play_keys", lambda segments: None)
    with pytest.raises(ActionError, match="details redacted") as failure:
        if method == "send_keys":
            finders.send_keys(page.status, "5")
        else:
            getattr(page.status, method)("5")
    assert "private classification failure" not in str(failure.value)
    assert "private classification failure" not in str(runtime_setup[-1].to_dict())
