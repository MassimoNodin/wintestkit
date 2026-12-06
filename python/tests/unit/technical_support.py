"""Assertions on the technical text kept in an inspector error's details."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest


@contextmanager
def raises_technical(
    error_type: type[BaseException], pattern: str = "", *, code: str | None = None
) -> Iterator[pytest.ExceptionInfo[BaseException]]:
    """Expect ``error_type`` whose technical text (``details["technical"]``) matches ``pattern``."""
    with pytest.raises(error_type) as caught:
        yield caught
    error = caught.value
    technical = str(getattr(error, "details", {}).get("technical", ""))
    assert re.search(pattern, technical), f"{pattern!r} not in technical text {technical!r}"
    if code is not None:
        assert getattr(error, "code", None) == code
