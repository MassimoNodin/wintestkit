"""Auto-waiting assertions: ``expect(main.status).to_have_text("Welcome")``."""

from __future__ import annotations

import json
import re
import sys
import types
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from wintestkit import runtime
from wintestkit import soft as _soft
from wintestkit.backends.element import TargetElement
from wintestkit.engine import actions, conditions, pseudo, table, waits
from wintestkit.engine.resolve import wait_link
from wintestkit.errors import (
    AmbiguousElementError,
    ExpectationError,
    InspectorDeadlineError,
    LocatorError,
    UIAError,
    WaitTimeoutError,
)
from wintestkit.model import (
    BoundControl,
    BoundElements,
    BoundWindow,
    _scope,  # pyright: ignore[reportPrivateUsage]
    describe_target,
    is_password_locator,
)
from wintestkit.uia import patterns
from wintestkit.uia.constants import ToggleState

__all__ = ["Expectation", "expect"]

Target = BoundControl | BoundElements | BoundWindow

_NOT_FOUND = "<element not found>"
_NO_ARGUMENT: Any = object()


@dataclass
class _Outcome:
    """Result of evaluating an assertion once."""

    ok: bool
    actual: str
    # An unresolved element fails every assertion that needs one, even when negated.
    missing: bool = False


def _describe(value: Any) -> str:
    __tracebackhide__ = True
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, re.Pattern):
        return f"/{value.pattern}/"  # pyright: ignore[reportUnknownMemberType]
    return repr(value)


def _needs(element: TargetElement | None, check: Callable[[TargetElement], _Outcome]) -> _Outcome:
    __tracebackhide__ = True
    if element is None:
        return _Outcome(False, _NOT_FOUND, missing=True)
    return check(element)


def _exists(element: TargetElement | None) -> _Outcome:
    __tracebackhide__ = True
    return _Outcome(element is not None, "exists" if element is not None else "does not exist")


def _state(element: TargetElement | None, state: waits.State) -> _Outcome:
    __tracebackhide__ = True
    ok = waits.element_state_ok(element, state)
    if element is None:
        return _Outcome(ok, "does not exist")
    return _Outcome(ok, "visible" if waits.element_state_ok(element, "visible") else "hidden")


def _text_matches(expected: str | re.Pattern[str], actual: str) -> bool:
    __tracebackhide__ = True
    if isinstance(expected, str):
        return actual == expected
    return expected.search(actual) is not None


class Expectation:
    """Assertions about one target. Each assertion polls until it holds or times out."""

    def __init__(
        self,
        target: Target,
        timeout: float | None = None,
        negate: bool = False,
        *,
        secret: bool = False,
        soft: bool = False,
    ) -> None:
        __tracebackhide__ = True
        self._target = target
        self._timeout = timeout
        self._negate = negate
        self._secret = secret
        self._soft = soft
        self._locator_error: LocatorError | None = None

    @property
    def not_(self) -> Expectation:
        """The same assertions, but waiting for the opposite to hold."""
        __tracebackhide__ = True
        return Expectation(
            self._target, self._timeout, not self._negate, secret=self._secret, soft=self._soft
        )

    # -- target access --------------------------------------------------------------------------

    def _budget(self) -> float:
        __tracebackhide__ = True
        if self._timeout is not None:
            return self._timeout
        definition: Any = getattr(self._target, "definition", None)
        if definition is not None and definition.timeout is not None:
            return float(definition.timeout)
        return runtime.get_config().timeout

    def _element(self) -> TargetElement | None:
        """Resolve once; ``None`` if nothing matches. Ambiguity is a test bug and propagates."""
        __tracebackhide__ = True
        target = self._target
        if isinstance(target, BoundElements):
            raise TypeError("this assertion needs a single element, not Elements")
        try:
            return target.resolve_once()
        except AmbiguousElementError:
            raise
        except LocatorError as exc:
            self._locator_error = exc
            return None

    # -- the polling core -----------------------------------------------------------------------

    def _assert(
        self,
        method: str,
        expected: Any,
        evaluate: Callable[[TargetElement | None], _Outcome],
        *,
        wanted: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        """Run the assertion; ``True`` when it holds. A failure raises, unless the expectation is
        soft (or inside ``soft.continue_on_error()``): it is then recorded, ``False`` returned."""
        __tracebackhide__ = True
        try:
            self._assert_hard(method, expected, evaluate, wanted=wanted, extra=extra)
        except AssertionError as failure:
            if not (self._soft or _soft.is_continuing()):
                raise
            _soft.record(str(failure), source="expect")
            return False
        return True

    def _assert_hard(
        self,
        method: str,
        expected: Any,
        evaluate: Callable[[TargetElement | None], _Outcome],
        *,
        wanted: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        __tracebackhide__ = True
        target = self._target
        qualname = target.qualname
        has_argument = expected is not _NO_ARGUMENT
        shown = _describe(expected) if has_argument else ""
        if method == "to_have_property" and extra is not None:
            shown = f"{_describe(extra['name'])}, {shown}"
        call = f"expect({qualname}).{'not_.' if self._negate else ''}{method}({shown})"
        budget = self._budget()
        locator_text = describe_target(target)
        secret = self._secret or (
            isinstance(target, BoundControl) and is_password_locator(target.locator)
        )
        args = {**(extra or {}), "expected": expected} if has_argument else {}
        latest: list[_Outcome] = []
        classifier = actions.PasswordClassifier()

        def poll() -> bool | None:
            __tracebackhide__ = True
            nonlocal secret
            previous_error = self._locator_error
            self._locator_error = None
            try:
                element = None
                agent_states = {
                    "to_exist": "attached",
                    "to_be_visible": "visible",
                    "to_be_enabled": "enabled",
                }
                if not self._negate and isinstance(target, BoundControl) and method in agent_states:
                    try:
                        eligible, element = wait_link(
                            _scope(target.page), target.locator, agent_states[method]
                        )
                        if eligible and element is not None and target.definition.validate:
                            target.check_type(element)
                        if not eligible:
                            element = self._element()
                    except AmbiguousElementError:
                        raise
                    except LocatorError as exc:
                        self._locator_error = target.named_error(exc)
                elif method != "to_have_count":
                    element = self._element()
                if element is not None:
                    runtime.record_backend(element)
                    record.sensitive = True
                    secret = secret or classifier.is_password(element)
                    record.set_arguments(args, secret=secret)
                outcome = evaluate(element)
            except InspectorDeadlineError:
                self._locator_error = previous_error
                raise
            except AmbiguousElementError:
                if method != "to_exist":
                    raise
                outcome = _Outcome(True, "exists")  # several matches still means it exists
            except UIAError as exc:
                if not exc.element_gone:
                    raise
                outcome = _Outcome(False, _NOT_FOUND, missing=True)
            latest[:] = [outcome]
            passed = (not outcome.ok) if self._negate and not outcome.missing else outcome.ok
            return True if passed else None

        with runtime.step(
            f"expect.{'not_' if self._negate else ''}{method}",
            qualname,
            locator_text,
            args,
            secret=secret,
        ) as record:
            try:
                waits.wait_until(poll, budget, description=call, retry_on=())
                return
            except WaitTimeoutError:
                pass
            outcome = latest[0] if latest else _Outcome(False, _NOT_FOUND, missing=True)
            expectation = wanted if wanted is not None else shown
            condition = expectation or method.removeprefix("to_").replace("_", " ")
            if self._negate:
                condition = "not " + condition
            if method == "to_be_visible" and not self._negate:
                first = (
                    f"{qualname} wasn't visible after {budget:g} s. "
                    "Check that it's shown, or wait longer with timeout=."
                )
            else:
                first = (
                    f"{qualname} didn't satisfy {condition} after {budget:g} s. "
                    "Check the element, or wait longer with timeout=."
                )
            lines = [first, f"  Check: {call}"]
            if expectation:
                lines.append(f"  Expected: {'not ' if self._negate else ''}{expectation}")
            lines.append(f"  Actual: {outcome.actual}")
            if self._locator_error is not None:
                if not isinstance(target, BoundElements):
                    target.explain_relocation(self._locator_error)
                lines.extend(self._locator_error.diagnostic.format().splitlines())
            else:
                lines.append(f"  Locator: {locator_text}")
            raise ExpectationError("\n".join(lines))

    # -- assertions -----------------------------------------------------------------------------

    def to_exist(self) -> None:
        __tracebackhide__ = True
        self._assert("to_exist", _NO_ARGUMENT, _exists, wanted="to exist")

    def to_be_visible(self) -> None:
        __tracebackhide__ = True
        self._assert(
            "to_be_visible", _NO_ARGUMENT, lambda e: _state(e, "visible"), wanted="to be visible"
        )

    def to_be_hidden(self) -> None:
        __tracebackhide__ = True
        self._assert(
            "to_be_hidden", _NO_ARGUMENT, lambda e: _state(e, "hidden"), wanted="to be hidden"
        )

    def to_be_enabled(self) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            enabled = element.is_enabled
            return _Outcome(enabled, "enabled" if enabled else "disabled")

        self._assert(
            "to_be_enabled", _NO_ARGUMENT, lambda e: _needs(e, check), wanted="to be enabled"
        )

    def to_be_disabled(self) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            enabled = element.is_enabled
            return _Outcome(not enabled, "enabled" if enabled else "disabled")

        self._assert(
            "to_be_disabled", _NO_ARGUMENT, lambda e: _needs(e, check), wanted="to be disabled"
        )

    def to_be_checked(self) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            state = patterns.toggle_state(element)
            return _Outcome(state == ToggleState.On, state.name)

        self._assert(
            "to_be_checked", _NO_ARGUMENT, lambda e: _needs(e, check), wanted="to be checked"
        )

    def to_have_text(self, expected: str | re.Pattern[str]) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            actual = actions.get_text(element).strip()
            return _Outcome(_text_matches(expected, actual), _describe(actual))

        self._assert("to_have_text", expected, lambda e: _needs(e, check))

    def to_contain_text(self, expected: str) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            actual = actions.get_text(element)
            return _Outcome(expected in actual, _describe(actual))

        self._assert("to_contain_text", expected, lambda e: _needs(e, check))

    def to_have_value(self, expected: str | re.Pattern[str]) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            actual = actions.get_value(element)
            return _Outcome(_text_matches(expected, actual), _describe(actual))

        self._assert("to_have_value", expected, lambda e: _needs(e, check))

    def to_have_count(self, n: int) -> None:
        __tracebackhide__ = True
        target = self._target
        if not isinstance(target, BoundElements):
            raise TypeError("to_have_count() needs an Elements target")

        def evaluate(_: TargetElement | None) -> _Outcome:
            __tracebackhide__ = True
            try:
                found = len(target.resolve_all())
            except LocatorError as exc:
                self._locator_error = exc
                found = 0
            return _Outcome(found == n, str(found))

        self._assert("to_have_count", n, evaluate)

    def to_have_rows(
        self,
        expected: Sequence[table.ExpectedRow],
        *,
        columns: Sequence[str | int] | None = None,
        ordered: bool = True,
    ) -> None:
        """Compare data rows (excluding group headers) with lists of cells or dicts by header.

        ``columns`` limits and orders the compared columns; ``ordered=False`` ignores row order.
        A cell may be a compiled regex. A dict row compares only the columns it names.
        """
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            headers = actions.grid_headers(element)
            _, count = patterns.grid_size(element)
            data_rows = actions.grid_data_rows(element)
            if data_rows and columns is None:
                # Discover unavailable blank-header columns once, on the first data row.
                _ = data_rows[0].texts
                default_columns = [i for i in range(count) if i not in data_rows[0].hidden]
            else:
                default_columns = list(range(count))
            wanted = table.normalize(expected, columns, headers, count, default_columns)
            rows = [[row.cell_text(i) for i in wanted.columns] for row in data_rows]
            problem = table.compare(wanted, rows, ordered=ordered)
            if not problem:
                return _Outcome(True, f"{len(rows)} matching rows")
            expected_table = table.format_table(wanted.titles, wanted.rows)
            actual_table = table.format_table(wanted.titles, rows)
            actual = (
                f"{problem}\n  Expected table:\n{expected_table}\n  Actual table:\n{actual_table}"
            )
            return _Outcome(False, actual)

        self._assert(
            "to_have_rows",
            list(expected),
            lambda e: _needs(e, check),
            wanted=f"{len(expected)} rows{'' if ordered else ' in any order'}",
        )

    def to_be_selected(self) -> None:
        __tracebackhide__ = True

        def check(element: TargetElement) -> _Outcome:
            __tracebackhide__ = True
            selected = patterns.is_selected(element)
            return _Outcome(selected, "selected" if selected else "not selected")

        self._assert(
            "to_be_selected", _NO_ARGUMENT, lambda e: _needs(e, check), wanted="to be selected"
        )

    def to_have_property(self, name: str, expected: Any, *, op: str = "==") -> None:
        """Compare a property with ``expected``; ``op`` is the condition (default: equal).

        ``name`` is a UIA property (``"AutomationId"``), a managed key (``"clr:DataContext.Count"``,
        ``"wpf:Text"``) or a pseudo-property: ``exists``, ``visible_on_screen``, ``enabled``,
        ``checked``, ``text``, ``name``, ``value``, ``items``, ``item_list``, ``item_count`` and
        ``child_count``. ``op`` is ``"=="``, ``"!="``, ``"<"``, ``"<="``, ``">"``, ``">="``,
        ``"contains"`` or ``"not contains"`` (or ``equal``, ``notEqual``, ``lessOrEqual``,
        ``greaterOrEqual``, ``contains``). Order compares numbers, also numeric text, numerically.
        """
        __tracebackhide__ = True
        self._property(name, expected, op, reader=None)

    def _property(
        self,
        name: str,
        expected: Any,
        op: str,
        *,
        reader: Callable[[Any, TargetElement | None], Any] | None,
        lenient: bool = False,
        allow_missing: bool | None = None,
    ) -> bool:
        """The core of ``to_have_property``; ``reader`` replaces the property read (the migration
        helpers map old names per element) and ``allow_missing`` lets the read run without an
        element, as ``exists`` does."""
        __tracebackhide__ = True
        condition = conditions.parse_condition(op)

        def default_read(target: Any, element: TargetElement | None) -> Any:
            __tracebackhide__ = True
            return pseudo.read_any(target, element, name)

        read = reader or default_read
        if allow_missing is None:
            allow_missing = name in pseudo.ALLOW_MISSING

        def evaluate(element: TargetElement | None) -> _Outcome:
            __tracebackhide__ = True
            if element is None and not allow_missing:
                return _Outcome(False, _NOT_FOUND, missing=True)
            actual = read(self._target, element)
            try:
                ok = conditions.compare(actual, expected, condition, lenient=lenient)
            except conditions.ComparisonError as exc:
                return _Outcome(False, f"{_describe(actual)} ({exc})")
            return _Outcome(ok, _describe(actual))

        return self._assert(
            "to_have_property",
            expected,
            evaluate,
            wanted=f"{name} {conditions.symbol(condition)} {_describe(expected)}",
            extra={"name": name, "condition": condition},
        )


def expect(
    target: Target, *, timeout: float | None = None, secret: bool = False, soft: bool = False
) -> Expectation:
    """Start an assertion; secret=True hides arguments and failure details for sensitive data.

    ``soft=True`` records a failure (it fails the test when it ends) and lets the test carry on
    instead of raising; see ``wintestkit.soft``.
    """
    __tracebackhide__ = True
    return Expectation(target, timeout, secret=secret, soft=soft)


class _CallableModule(types.ModuleType):
    """Makes ``wintestkit.expect`` callable even when it resolves to this module.

    The package exports a function named ``expect`` from a submodule that is also named
    ``expect``. Once the submodule has been imported anywhere, Python rebinds the package
    attribute to the module, so the module must behave like the function too.
    """

    def __call__(
        self,
        target: Target,
        *,
        timeout: float | None = None,
        secret: bool = False,
        soft: bool = False,
    ) -> Expectation:
        __tracebackhide__ = True
        return expect(target, timeout=timeout, secret=secret, soft=soft)


sys.modules[__name__].__class__ = _CallableModule
