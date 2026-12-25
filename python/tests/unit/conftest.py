"""Fixtures for unit tests using in-memory UIA trees."""

import contextlib

import pytest

from wintestkit import runtime
from wintestkit.uia import win32


@pytest.fixture(autouse=True)
def fake_uia_tree_backend(request, monkeypatch):
    modules = {
        "test_coverage.py",
        "test_any_of.py",
        "test_has.py",
        "test_expect.py",
        "test_managed_locator.py",
        "test_model.py",
        "test_properties.py",
        "test_relocation.py",
        "test_resolve.py",
        "test_server.py",
        "test_suggest.py",
        "test_typed_elements.py",
    }
    if request.path.name not in modules:
        yield
        return
    monkeypatch.setenv("WTK_BACKEND", "uia")
    runtime.reset()
    yield
    runtime.reset()


@pytest.fixture(autouse=True)
def no_shared_input_queue(request, monkeypatch):
    """Typing joins the input queue of the window in front: only the live tests may do that."""
    if not request.path.stem.endswith("_real"):
        monkeypatch.setattr(win32, "shared_key_state", lambda: contextlib.nullcontext(0))
