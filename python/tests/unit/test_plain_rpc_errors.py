"""User-facing RPC failures retain actions and technical details."""

from wintestkit.server import RpcError


def test_plain_rpc_failure():
    cases = [
        (
            -32005,
            "unknown node id: WPF window mapping is not exact",
            "This element changed since the tree was loaded.",
            "Refresh the Spy tree.",
            ["refresh"],
        ),
        (
            -32000,
            "Spy ticket unavailable",
            "The Spy selection changed.",
            "Pick the element again.",
            ["pickAgain"],
        ),
        (
            -32005,
            "No element at the requested screen point",
            "There's no element at that spot.",
            "Pick another spot.",
            ["pickAgain"],
        ),
        (
            -32006,
            "Locator suggestions are not available for WinForms yet",
            "WinForms elements don't get suggested locators yet.",
            "Choose another element.",
            ["pickAgain"],
        ),
        (
            -32602,
            "This helper needs a WPF object.",
            "This works only on WPF elements.",
            "Choose a WPF element.",
            ["pickAgain"],
        ),
        (
            -32601,
            "method not found",
            "Something went wrong inside WinTestKit.",
            "Save diagnostics and report it.",
            ["saveDiagnostics", "details"],
        ),
    ]
    for code, technical, title, next_step, actions in cases:
        error = RpcError(code, technical)
        assert error.message == title, technical
        assert error.data["title"] == title, technical
        assert error.data["nextStep"] == next_step, technical
        assert error.data["actions"] == actions, technical
        assert error.data["details"]["technical"] == technical
