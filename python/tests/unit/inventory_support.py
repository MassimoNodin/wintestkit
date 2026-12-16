"""Helpers for the inventory tests: write fixture projects and ask the runtime what it sees.

The runtime is the oracle. ``runtime_view`` imports a *trusted* fixture project with the same
``ModuleLoader`` the server uses and lists, for every page, the accessible paths with the
definition, window, root and override each one resolves to. The static inventory must agree.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

from wintestkit import runtime
from wintestkit.config import load_config
from wintestkit.engine.locator import Locator, WindowLocator
from wintestkit.model import BoundWindow, Elements, kind_name, scope_window
from wintestkit.targets import ModuleLoader


def write(root: Path, rel: str, source: str) -> Path:
    """Write a dedented source file below ``root``."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source).lstrip("\n"), encoding="utf-8")
    return path


def write_project(root: Path, files: dict[str, str]) -> Path:
    """Write ``files`` and a ``pyproject.toml`` marking ``root`` as the project."""
    if "pyproject.toml" not in files:
        write(root, "pyproject.toml", "")
    for rel, source in files.items():
        write(root, rel, source)
    return root


@dataclass(frozen=True)
class RuntimePath:
    """What the runtime resolves for one (page, path)."""

    page_id: str
    path: str
    definition_id: str
    kind: str
    locator: str  # the effective final-link locator, described
    window: str | None  # the window the element is searched in, described (None: main window)
    root: str | None  # the effective root of the element's component, described
    override_line: int | None  # 0-based line of the mount's root=/window= keyword, if overridden
    mounted: bool


class _Placeholder:
    """Stands in for the application: definitions are bound, never resolved."""

    process_name = "placeholder.exe"


def _relative(path: str, root: Path) -> str:
    return Path(path).resolve().relative_to(root).as_posix()


def runtime_view(root: Path, files: list[Path]) -> dict[tuple[str, str], RuntimePath]:
    """Every (page id, path) the runtime catalogue lists, with what each resolves to.

    Mirrors ``coverage.build_catalogue`` over the page ``files``: the pages are the classes defined in a project module
    that no other page class mounts, and the paths are ``ModuleLoader.element_names``.
    """
    root = root.resolve()
    cfg = load_config(root)
    loader = ModuleLoader(cfg)
    files = sorted({file.resolve() for file in files})
    found: dict[tuple[str, str], RuntimePath] = {}
    with runtime.config_scope(cfg):
        pages_by_file = {file: loader.pages_in(file) for file in files}
        mounted = loader.mounted_components()
        for file, pages in pages_by_file.items():
            for name, page_class in pages.items():
                if page_class in mounted:
                    continue
                page_id = f"{_relative(str(file), root)}::{name}"
                for attribute in loader.element_names(page_class):
                    page = page_class(_Placeholder())
                    found[(page_id, attribute)] = _resolve(root, page_id, page, attribute)
    return found


def _resolve(root: Path, page_id: str, page: Any, attribute: str) -> RuntimePath:
    *components, last = attribute.split(".")
    owner = page
    for part in components:
        owner = getattr(owner, part)
    root_override = owner._root_override  # pyright: ignore[reportPrivateUsage]
    window_override = owner._window_override  # pyright: ignore[reportPrivateUsage]
    effective_root = owner._effective_root()  # pyright: ignore[reportPrivateUsage]
    is_root = last == "root" and effective_root is not None
    window_kind = False
    bound: Any = None
    class_root = type(owner).root
    if is_root and class_root is None:
        # ``bound_at`` answers the window for a root only a mount supplies; the root it means
        # is the mount's, and the mount is where it is written.
        definition: Any = effective_root
    else:
        # A class-level root stays the shared definition even when a mount replaces its locator.
        bound = page.bound_at(attribute)
        definition = bound.definition
        window_kind = isinstance(bound, BoundWindow)
    kind = (
        "window" if window_kind else "elements" if isinstance(definition, Elements) else "element"
    )
    if window_kind:
        locator = bound.locator.describe()
        window = None
    else:
        element = effective_root if is_root and effective_root is not None else definition
        locator_value: Locator = element.locator()
        locator = locator_value.describe(kind_name(definition))
        effective = locator_value.window or scope_window(owner)
        window = effective.describe() if effective is not None else None
    owner_name = getattr(definition, "owner", None)
    name = getattr(definition, "name", None)
    source = getattr(definition, "source", None)
    assert owner_name is not None and name is not None and source is not None
    definition_id = f"{_relative(source[0], root)}::{owner_name.__qualname__}.{name}"
    override_source: tuple[str, int] | None = None
    if is_root and root_override is not None:
        override_source = root_override.source
    elif window_kind and window_override is not None and definition is type(owner).window:
        override_source = window_override.source
    return RuntimePath(
        page_id=page_id,
        path=attribute,
        definition_id=definition_id,
        kind=kind,
        locator=locator,
        window=window,
        root=(
            effective_root.locator().describe(kind_name(effective_root))
            if effective_root is not None
            else None
        ),
        override_line=override_source[1] - 1 if override_source else None,
        mounted=bool(components),
    )


def describe_static_locator(locator: Any, kind: str, element_type: str | None) -> str:
    """The static (discover-shaped) locator described the way the runtime describes its own."""
    if kind == "window":
        return WindowLocator.from_dict(locator.get("window", {})).describe()
    return Locator.from_dict(dict(locator)).describe(element_type or "Element")


def static_window(step: Any) -> str | None:
    """A static window step described like the runtime's ``WindowLocator.describe``."""
    if step is None:
        return None
    return WindowLocator.from_dict(step.locator.get("window", {})).describe()


@pytest.fixture
def isolated_modules(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep imported fixture modules and ``sys.path`` changes from leaking between tests."""
    before = set(sys.modules)
    path = list(sys.path)
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    yield
    for name in set(sys.modules) - before:
        del sys.modules[name]
    sys.path[:] = path


__all__ = [
    "describe_static_locator",
    "isolated_modules",
    "runtime_view",
    "static_window",
    "write",
    "write_project",
]
