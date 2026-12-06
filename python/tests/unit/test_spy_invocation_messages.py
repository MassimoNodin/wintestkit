import pytest

from wintestkit.errors import InspectorError, WtkError
from wintestkit.server import _spy_invocation_error


@pytest.mark.parametrize(
    ("code", "reason", "detail", "expected"),
    [
        (
            "internalError",
            "invocationFailed",
            "System.InvalidOperationException: broken",
            "System.InvalidOperationException: broken",
        ),
        (
            "writeDenied",
            "unsupported",
            "Internal framework methods can end the application, so the Spy does not call them.",
            "Internal framework methods can end the application, so the Spy does not call them.",
        ),
        ("writeDenied", "redacted", None, "The call was denied."),
        ("writeRateExceeded", None, None, "Too many calls; wait a moment."),
        ("timeout", None, None, "The call did not finish in time."),
        ("invalidParams", None, None, "The call arguments are invalid."),
        (
            "sessionStale",
            None,
            None,
            "The connection to the application was lost. Try again; WinTestKit reconnects.",
        ),
    ],
)
def test_spy_error_messages(code, reason, detail, expected):
    error = InspectorError("hidden", code=code)
    error.details = {"audit": {"reason": reason}, "invocationMessage": detail}
    assert _spy_invocation_error(error) == expected


def test_other_error_is_safe():
    assert _spy_invocation_error(WtkError("secret")) == "The inspector could not complete the call."
