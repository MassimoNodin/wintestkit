"""Shared test fixtures and integration-test collection rules."""

import sys
from collections.abc import Iterator
from types import ModuleType

import pytest

pytest_plugins = ["pytester"]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip desktop integration tests on platforms other than Windows."""
    if sys.platform == "win32":
        return
    skip_integration = pytest.mark.skip(reason="integration tests require Windows")
    for item in items:
        if item.get_closest_marker("integration") is not None:
            item.add_marker(skip_integration)


@pytest.fixture
def pytester(pytester: pytest.Pytester) -> Iterator[pytest.Pytester]:
    """The nested pytest runs, without the modules they leave behind on the packages.

    A nested run unloads every module it was the first to import, but the package keeps it as an
    attribute. A later test that patches ``wintestkit.x.y`` by name would patch that old module,
    while the code under test imports a new one.
    """
    yield pytester
    for name, package in list(sys.modules.items()):
        if name.partition(".")[0] != "wintestkit" or not hasattr(package, "__path__"):
            continue
        for attribute, value in list(vars(package).items()):
            module = f"{name}.{attribute}"
            if isinstance(value, ModuleType) and value.__name__ == module:
                current = sys.modules.get(module)
                if current is None:
                    delattr(package, attribute)
                elif current is not value:
                    setattr(package, attribute, current)
