import pytest

from wintestkit.inspector.messages import render_message, version_mismatch_title


@pytest.mark.parametrize(
    ("loaded", "installed", "wording"),
    [
        ("1.0", "2.0", "an older"),
        ("2.0", "1.0", "a newer"),
        ("1.0rc1", "1.0", "an older"),
        ("unknown", "1.0", "a different"),
        ("1.0", "1.0.0", "a different"),
    ],
)
def test_version_mismatch_direction(loaded: str, installed: str, wording: str) -> None:
    assert render_message(version_mismatch_title(loaded, installed), "Demo") == (
        f"Demo is using the inspector from {wording} WinTestKit version."
    )
