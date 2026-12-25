"""Exception hierarchy for WinTestKit.

Every error is JSON-serialisable through :meth:`WtkError.to_dict`, which produces the protocol
``ErrorInfo`` shape.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from wintestkit.engine.diagnose import Diagnostic
    from wintestkit.inspector.models import WriteAudit


class AmbiguousMatchWarning(UserWarning):
    """A first-match finder matched more than one element."""


class WtkError(Exception):
    """Base class for all WinTestKit errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        """Return the protocol ``ErrorInfo`` representation."""
        return {"type": type(self).__name__, "message": str(self)}


class ExpectationError(WtkError, AssertionError):
    """An expectation did not hold within its timeout."""


class ConfigError(WtkError):
    """An invalid setting: in a settings file, an environment variable or a command-line option."""

    def __init__(self, message: str, key: str | None = None) -> None:
        super().__init__(message)
        self.key = key
        #: The file and line of the setting, when it comes from a file.
        self.where: tuple[str, int] | None = None


class EnvironmentNotReadyError(WtkError):
    """Locked desktop, non-interactive session or UI Automation unavailable."""


class AppError(WtkError):
    """Application launch, attach or close failure."""


class AppNotRunningError(AppError):
    """The application under test is not running."""


class ElevationError(AppError):
    """The application runs elevated and the test runner does not, so Windows (UIPI) blocks it.

    A process at a lower integrity level cannot send input or window messages to a higher one,
    and cannot use UI Automation or the inspector on it. Start the runner elevated.
    """


class LaunchDeclinedError(AppError):
    """Someone answered No when Windows asked whether the application may run as administrator."""


class AttachNotRunningError(AppNotRunningError):
    """A test run in ``attach`` mode found the application not running, so it was never launched."""


class LocatorError(WtkError):
    """An element or window locator could not be resolved to exactly one element.

    ``subject`` is the name the test knows the element by (``Home.address.street``), when the
    lookup was made through a page object; ``waited`` is how long it was waited for, in seconds.
    """

    subject: str | None = None
    waited: float = 0.0

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data["diagnostic"] = self.diagnostic.to_dict()
        return data


class InvalidLocatorError(WtkError):
    """A locator cannot be evaluated: it names a property that is neither a UIA property nor a
    configured alias, or gives a value of the wrong type for it."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code

    def to_dict(self) -> dict[str, Any]:
        result = super().to_dict()
        if self.code is not None:
            result["code"] = self.code
        return result


class ElementNotFoundError(LocatorError):
    """No element matched the locator."""


class AmbiguousElementError(LocatorError):
    """More than one element matched a locator that must be unique."""

    #: How many of the matches the message names.
    _NAMED = 3

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(diagnostic)
        named = [candidate.info for candidate in diagnostic.candidates if candidate.info.short()]
        shown = named[: self._NAMED]
        if not shown:
            return
        names = [info.short() for info in shown]
        if len(set(names)) < len(names):  # their places tell equal ones apart
            names = [
                f"{name} at ({round(info.rect.left)}, {round(info.rect.top)})"
                if info.rect
                else name
                for name, info in zip(names, shown, strict=True)
            ]
        label = "First matches" if diagnostic.match_count > len(names) else "Matches"
        self.message = f"{self.message}\n{label}: {', '.join(names)}"
        self.args = (self.message,)


class WindowNotFoundError(LocatorError):
    """No window matched the window locator."""


class AppClosedError(AppNotRunningError, WindowNotFoundError):
    """The application has ended, so nothing of it can be found.

    It is a ``LocatorError`` too: a wait for something to disappear holds, and ``exists()`` is
    ``False``, like for anything else that isn't there.
    """


class InvalidStateError(WtkError, ValueError):
    """``wait_for`` was given a state that doesn't exist, so there is nothing to wait for."""


class WaitTimeoutError(WtkError):
    """A wait condition did not hold before the timeout."""

    def __init__(
        self,
        message: str,
        last_error: BaseException | None = None,
        waited: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.last_error = last_error
        self.waited = waited


class ActionError(WtkError):
    """The requested action is not possible on the element."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code

    def to_dict(self) -> dict[str, Any]:
        result = super().to_dict()
        if self.code is not None:
            result["code"] = self.code
        return result


class ClipboardError(ActionError):
    """The clipboard holds no text, or another process kept it locked."""


class UIAError(WtkError):
    """A COM error raised by UI Automation."""

    def __init__(
        self,
        message: str,
        hresult: int | None = None,
        element_gone: bool = False,
    ) -> None:
        super().__init__(message)
        self.hresult = hresult
        self.element_gone = element_gone
        self.read_status: str | None = None


class AppNotRespondingError(AppError, UIAError):
    """The application's window is open but doesn't answer: the application is busy or hangs.

    What the window holds can't be known then, so this never counts as "not there".
    """


def is_stale(error: BaseException) -> bool:
    """Whether a failure means "the handle or element I was given no longer exists".

    True for an inspector ``objectStale`` and for the UI Automation error a vanished element
    raises, including the translation of the former into the latter. Such a failure is the cue
    to resolve the element again from its locator.
    """
    seen = 0
    current: BaseException | None = error
    while current is not None and seen < 4:
        if isinstance(current, InspectorError) and current.code == "objectStale":
            return True
        hresult = getattr(current, "hresult", None)
        if (
            getattr(current, "element_gone", False) is True
            or type(current).__name__ == "ElementNotAvailable"
            or (isinstance(hresult, int) and hresult & 0xFFFFFFFF == 0x80040201)
        ):
            return True
        current = current.__cause__
        seen += 1
    return False


class NoUiaPeerError(UIAError):
    """An operation requires a UI Automation peer that is not available."""


class ElementTypeError(ActionError):
    """The element found does not fit the type it was declared as (``ComboBox``, ``Button`` ...)."""


class InspectorError(WtkError):
    """A managed inspector operation failed with a protocol error code."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        audit: WriteAudit | None = None,
        app: str | None = None,
        title: str | None = None,
        next_step: str | None = None,
        actions: Sequence[str] | None = None,
        internal: bool = False,
        message_code: str | None = None,
    ) -> None:
        """Build an inspector failure.

        ``message`` is the technical text and goes to ``details``. A person reads ``title`` and
        ``next_step``, which default to the catalogue entry of ``code``; an override may use
        ``{app}``. ``internal`` marks invalid data passed between WinTestKit's own parts.
        ``message_code`` picks the catalogue entry when it differs from ``code``.
        """
        self.code = code
        self.audit = audit
        self.app = app or "the application"
        self._overrides = (title, next_step)
        self._custom_actions = list(actions) if actions is not None else None
        self._internal = internal
        self._message_code = message_code or code
        self.title = self.next_step = ""
        self.actions: list[str] = []
        self._render()
        super().__init__(self.message_text())
        self.details: dict[str, Any] = {"technical": message}
        self.method = ""

    def message_text(self) -> str:
        """The plain text a person reads: the title followed by the next step."""
        return " ".join(part for part in (self.title, self.next_step) if part)

    def _render(self) -> None:
        from wintestkit.inspector.messages import inspector_message, render_message

        title, step, actions = inspector_message(
            "internalError" if self._internal else self._message_code, self.app
        )
        override_title, override_step = self._overrides
        if override_title is not None:
            title = render_message(override_title, self.app)
        if override_step is not None:
            step = render_message(override_step, self.app)
        self.title, self.next_step = title, step
        self.actions = list(self._custom_actions if self._custom_actions is not None else actions)

    def _refresh(self) -> None:
        self._render()
        self.message = self.message_text()
        self.args = (self.message,)

    def set_app(self, app: str) -> None:
        """Fill the application name when it becomes known."""
        self.app = app
        self._refresh()

    def adopt_message(self, other: InspectorError) -> None:
        """Show the same plain message as ``other``, filled in for this error's application."""
        self.app = other.app
        self._overrides = other._overrides
        self._custom_actions = other._custom_actions
        self._internal = other._internal
        self._message_code = other._message_code
        self._refresh()

    def set_next_step(self, next_step: str) -> None:
        """Replace the next step with one that fits the circumstances."""
        self._overrides = (self._overrides[0], next_step)
        self._refresh()

    def set_title(self, title: str) -> None:
        """Replace the title with one that fits the operation."""
        self._overrides = (title, self._overrides[1])
        self._refresh()

    def copy_with_message(self, message: str) -> InspectorError:
        """Make an independent error with technical text ``message`` and the same plain message."""
        kwargs: dict[str, Any] = {"code": self.code, "audit": self.audit}
        if isinstance(self, InspectorDeadlineError):
            kwargs["busy"] = self.busy
        result = type(self)(message, **kwargs)
        result.details = {**self.details, "technical": message}
        result.method = self.method
        result.adopt_message(self)
        return result

    def to_dict(self) -> dict[str, Any]:
        return {
            **super().to_dict(),
            "code": self.code,
            "details": self.details,
            "method": self.method,
        }


class InspectorUnavailableError(InspectorError):
    """The inspector cannot attach or is unavailable."""


class InspectorMappingError(InspectorError):
    """A UIA element could not be mapped exactly."""


class InspectorReadError(InspectorError):
    """A managed value cannot be used for a locator."""


class InspectorLimitError(InspectorError):
    """An inspector resource limit was reached."""


class WriteDeniedError(InspectorError):
    """The inspector denied a write operation."""


class WriteRateExceededError(InspectorLimitError):
    """The inspector write rate limit was exceeded."""


class InspectorDeadlineError(InspectorLimitError):
    """An inspector operation exhausted its deadline."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        busy: bool = False,
        audit: WriteAudit | None = None,
        title: str | None = None,
        next_step: str | None = None,
    ) -> None:
        super().__init__(message, code=code, audit=audit, title=title, next_step=next_step)
        self.busy = busy

    @property
    def budget_exhausted(self) -> bool:
        return self.details.get("deadline") is True or self.details.get("reason") in {
            "clientDeadline",
            "queryBudget",
        }


class WebError(WtkError):
    """A WebView2 content (browser protocol) operation failed."""


class WebExtraMissingError(WebError):
    """The optional ``wintestkit[web]`` extra (Playwright) is not installed."""


class WebConnectionError(WebError):
    """The WebView2 remote debugging port could not be reached."""


class WebPageNotFoundError(WebError):
    """The debugging port answered, but no page matched; ``targets`` lists the ones it has."""

    def __init__(self, message: str, targets: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.targets = targets
