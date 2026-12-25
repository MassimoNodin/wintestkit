"""Targets: how the CLI and the editor refer to a page or element definition in user code.

A target is ``path/to/pages/main.py::MainPage.sign_in`` (or ``...::MainPage`` for a whole
page). The module loader imports the user's modules and reloads them when files change, so
edits in the editor take effect without restarting the server.
"""

from __future__ import annotations

import asyncio
import difflib
import importlib
import importlib.util
import inspect
import re
import sys
import time
import traceback
import weakref
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Literal, cast

from wintestkit import runtime
from wintestkit.config import WtkConfig
from wintestkit.discovery import EXCLUDED_DIRS, PageEntry, discover, python_files
from wintestkit.errors import (
    AmbiguousElementError,
    AppNotRespondingError,
    AppNotRunningError,
    ElementNotFoundError,
    ExpectationError,
    InspectorError,
    LocatorError,
    WindowNotFoundError,
    WtkError,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator

    from wintestkit.app import App
    from wintestkit.engine.diagnose import Diagnostic
    from wintestkit.model import Page
    from wintestkit.uia.element import ElementInfo, UIAElement

_SCAN_INTERVAL = 0.2
_MISSING: Any = object()


class TargetError(WtkError):
    """A target that cannot be resolved to a page or element definition."""


class InvalidTargetError(TargetError):
    """A target that is not written as ``FILE`` or ``FILE::Page.element``."""


class UnknownTargetError(TargetError):
    """A well-formed target that names a page, component or element that does not exist."""


class NotAPageError(TargetError):
    """A target that names an element where a page was expected."""


class NotAnElementError(TargetError):
    """A target that names a member of a page that is not an element (a method, say)."""


@dataclass(frozen=True)
class Target:
    """A page or element definition: a file plus a dotted qualified name inside it."""

    file: Path
    qualname: str

    def display(self, root: Path | None = None) -> str:
        try:
            shown = self.file.relative_to(root).as_posix() if root else self.file.as_posix()
        except ValueError:
            shown = self.file.as_posix()
        return f"{shown}::{self.qualname}" if self.qualname else shown


def parse_target(text: str, root: Path, *, require_qualname: bool = False) -> Target:
    """Parse ``FILE::Page.element``. Relative files are resolved against ``root``."""
    file_part, separator, qualname = text.partition("::")
    if not file_part.strip():
        raise InvalidTargetError(f"invalid target {text!r}: expected FILE::Page.element")
    if (separator and not qualname.strip()) or (require_qualname and not separator):
        raise InvalidTargetError(f"invalid target {text!r}: expected FILE::Page.element")
    if qualname and not all(part.isidentifier() for part in qualname.strip().split(".")):
        raise InvalidTargetError(f"invalid target {text!r}: expected a dotted page attribute")
    path = Path(file_part)
    file = path if path.is_absolute() else root / path
    return Target(file.resolve(), qualname.strip())


@dataclass(frozen=True)
class TargetClass:
    """What a target names: a whole file, one page or component, or one element.

    ``target`` is the canonical ``FILE::Qualname`` (project-relative when the file is inside the
    project). For an element, ``page`` is the page class the path starts from and ``attribute``
    the dotted path below it (``operators.plus``); a component or page on its own means its
    root or window, as in :meth:`ModuleLoader.get_element`.
    """

    kind: Literal["file", "page", "element"]
    target: str
    page: type[Page] | None = None
    attribute: str | None = None


# -- results --------------------------------------------------------------------------------------


@dataclass
class ElementResult:
    """Outcome of resolving a target (mirrors the protocol ``ElementResult``)."""

    status: str
    duration_ms: float
    element: ElementInfo | None = None
    diagnostic: Diagnostic | None = None
    message: str | None = None
    uia: UIAElement | None = None  # the live element; never serialized
    code: str | None = None
    hint: str | None = None
    actions: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"status": self.status, "durationMs": round(self.duration_ms, 1)}
        if self.element is not None:
            data["element"] = self.element.to_dict()
        if self.diagnostic is not None:
            data["diagnostic"] = self.diagnostic.to_dict()
        if self.message is not None:
            data["message"] = self.message
        if self.code is not None:
            data["code"] = self.code
        if self.hint is not None:
            data["hint"] = self.hint
        if self.actions is not None:
            data["actions"] = self.actions
        return data


@dataclass
class CheckResult(ElementResult):
    """An :class:`ElementResult` for one element of a page."""

    qualname: str = ""
    locator: str = ""
    match_count: int | None = None
    index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data["qualname"] = self.qualname
        if self.match_count is not None:
            data["matchCount"] = self.match_count
        return data


@dataclass
class FlowFailure:
    kind: str
    summary: str
    next: str | None = None
    element: str | None = None
    page: dict[str, Any] | None = None
    file: str | None = None
    line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"kind": self.kind, "summary": self.summary}
        for key in ("next", "element", "page", "file", "line"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        return data


@dataclass
class FlowResult:
    """Outcome of running one flow (mirrors the protocol ``FlowRunResult``)."""

    status: str
    duration_ms: float
    message: str | None = None
    failure: FlowFailure | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"status": self.status, "durationMs": round(self.duration_ms, 1)}
        if self.message is not None:
            data["message"] = self.message
        if self.failure is not None:
            data["failure"] = self.failure.to_dict()
        return data


# -- module loading -------------------------------------------------------------------------------


# The identity prevents an unrelated re-import from inheriting an old stamp for the same path.
_imported_stamps: dict[Path, tuple[weakref.ReferenceType[ModuleType], tuple[int, int]]] = {}


class ModuleLoader:
    """Imports user modules by file and reloads them when the project's files change."""

    def __init__(self, cfg: WtkConfig) -> None:
        self.cfg = cfg
        self.root = cfg.root.resolve()
        self.python_paths = [p.resolve() for p in cfg.python_paths] or [self.root]
        for path in reversed(self.python_paths):
            text = str(path)
            if text in sys.path:
                sys.path.remove(text)
            sys.path.insert(0, text)
        self._stamps: dict[Path, tuple[int, int]] | None = None
        self._last_scan = 0.0
        self._locations: dict[str, Path] = {}
        self._in_batch = False
        #: Bumped whenever the project's modules are purged because a file changed, so callers that
        #: cache what the pages declare can tell when it is stale.
        self.generation = 0

    # -- change detection -----------------------------------------------------------------------

    def _scan(self) -> dict[Path, tuple[int, int]]:
        stamps: dict[Path, tuple[int, int]] = {}
        for path in python_files(self.root, self.cfg.report_dir.resolve()):
            try:
                stat = path.stat()
            except OSError:
                continue
            stamps[path] = (stat.st_mtime_ns, stat.st_size)
        return stamps

    def _resolved(self, file: str) -> Path:
        """Where a loaded module's file (or package folder) really is, asked of the disk once."""
        found = self._locations.get(file)
        if found is None:
            found = self._locations[file] = Path(file).resolve()
        return found

    def _project_modules(
        self, candidates: list[tuple[str, ModuleType]] | None = None
    ) -> list[tuple[str, ModuleType, Path]]:
        modules: list[tuple[str, ModuleType, Path]] = []
        for name, module in candidates if candidates is not None else list(sys.modules.items()):
            if name == "wintestkit" or name.startswith("wintestkit."):
                continue
            file = getattr(module, "__file__", None)
            if not file:
                continue
            path = self._resolved(file)
            if path.is_relative_to(self.root) and not any(
                part in EXCLUDED_DIRS for part in path.relative_to(self.root).parts
            ):
                modules.append((name, module, path))
        return modules

    def _purge_project_modules(self, changed: Collection[Path] | None = None) -> None:
        """Forget every module of the project, and the bytecode of ``changed`` (``None``: of all).

        Python compares bytecode with its source by whole seconds and size, which misses a quick
        edit. The rest of the bytecode is still right, so the project loads again without compiling.
        """
        for name, module, path in self._project_modules():
            if sys.modules.get(name) is module:
                del sys.modules[name]
            _imported_stamps.pop(path, None)
            if path.suffix == ".py" and (changed is None or path in changed):
                cached = Path(importlib.util.cache_from_source(str(path)))
                if cached.parent == path.parent / "__pycache__":
                    cached.unlink(missing_ok=True)
        self._locations.clear()
        importlib.invalidate_caches()

    def _record_imports(self, before: dict[str, ModuleType]) -> None:
        # Record dependencies as well as the requested module, using the pre-import scan so an
        # edit during import cannot be mistaken for the source that was actually loaded.
        assert self._stamps is not None
        imported = [
            (name, module)
            for name, module in list(sys.modules.items())
            if before.get(name) is not module
        ]
        for _, module, path in self._project_modules(imported):
            stamp = self._stamps.get(path)
            if stamp is not None:
                _imported_stamps[path] = (weakref.ref(module), stamp)

    @contextmanager
    def batch(self) -> Generator[None]:
        """Load many files against one look at the project.

        On its own each :meth:`load` looks for changed files and compares every loaded module to
        see what it imported, which adds up to the square of the project's size for all of it.
        """
        if self._in_batch:
            yield
            return
        self.refresh()
        before = dict(sys.modules)
        self._in_batch = True
        try:
            yield
        finally:
            self._in_batch = False
            self._record_imports(before)

    def refresh(self, *, force: bool = False) -> bool:
        """Reload-on-change: purge the project's modules if any file changed; ``True`` if purged."""
        if self._in_batch:
            return False
        now = time.monotonic()
        if not force and self._stamps is not None and now - self._last_scan < _SCAN_INTERVAL:
            return False
        self._last_scan = now
        stamps = self._scan()
        if self._stamps is None:
            changed = {
                path
                for _, module, path in self._project_modules()
                if (record := _imported_stamps.get(path)) is None
                or record[0]() is not module
                or record[1] != stamps.get(path)
            }
        else:
            changed = {path for path, _ in stamps.items() ^ self._stamps.items()}
        self._stamps = stamps
        if changed:
            self._purge_project_modules(changed)
            self.generation += 1
        return bool(changed)

    # -- loading --------------------------------------------------------------------------------

    def module_name(self, file: Path) -> str:
        """Dotted module name of ``file`` relative to the first python path containing it."""
        return self._module_name(file.resolve())

    def _module_name(self, file: Path) -> str:
        for base in self.python_paths:
            if base == file.parent or base in file.parents:
                parts = list(file.relative_to(base).with_suffix("").parts)
                if parts[-1] == "__init__":
                    parts.pop()
                if parts:
                    return ".".join(parts)
        return file.stem

    def load(self, file: Path) -> ModuleType:
        file = self._resolved(str(file))
        if not file.is_file() or file.suffix != ".py":
            raise TargetError(f"file not found: {file}")
        self.refresh()
        name = self._module_name(file)
        if not any(base in file.parents or base == file.parent for base in self.python_paths):
            parent = str(file.parent)
            if parent not in sys.path:
                sys.path.insert(0, parent)
        for prefix_length in range(1, len(name.split(".")) + 1):
            prefix = ".".join(name.split(".")[:prefix_length])
            existing = sys.modules.get(prefix)
            if existing is None:
                continue
            locations = getattr(existing, "__path__", None)
            origin = getattr(existing, "__file__", None)
            matches = (
                any(file.is_relative_to(self._resolved(location)) for location in locations)
                if locations is not None
                else origin is not None and self._resolved(origin) == file
            )
            if not matches:
                for cached_name in list(sys.modules):
                    if cached_name == prefix or cached_name.startswith(prefix + "."):
                        del sys.modules[cached_name]
                importlib.invalidate_caches()
        # Nothing to record for a module that is loaded; a batch records all of its imports at once.
        before = None if self._in_batch or name in sys.modules else dict(sys.modules)
        try:
            return importlib.import_module(name)
        except Exception as exc:
            raise TargetError(self._summarize(file, exc)) from exc
        finally:
            if before is not None:
                self._record_imports(before)

    def _summarize(self, file: Path, exc: BaseException) -> str:
        """``cannot import FILE: ErrorType: message (file:line)`` — the user's innermost frame."""
        where = ""
        if isinstance(exc, SyntaxError) and exc.lineno:
            where = f" ({Path(exc.filename or file).as_posix()}:{exc.lineno})"
        else:
            frames = [
                f
                for f in traceback.extract_tb(exc.__traceback__)
                if self.root in Path(f.filename).resolve().parents
            ]
            if frames:
                where = f" ({Path(frames[-1].filename).as_posix()}:{frames[-1].lineno})"
        reason = exc.msg if isinstance(exc, SyntaxError) else str(exc)
        return f"cannot import {file.name}: {type(exc).__name__}: {reason}{where}"

    # -- lookup ---------------------------------------------------------------------------------

    def pages_in(self, file: Path) -> dict[str, type[Page]]:
        """Page classes defined in ``file`` (not merely imported there), by name."""
        from wintestkit.model import Page

        module = self.load(file)
        return {
            name: value
            for name, value in vars(module).items()
            if isinstance(value, type)
            and issubclass(value, Page)
            and value is not Page
            and value.__module__ == module.__name__
        }

    def mounted_components(self) -> set[type[Page]]:
        """Page classes mounted as a component by any page class loaded from the project."""
        from wintestkit.model import Page

        mounted: set[type[Page]] = set()
        for module in list(sys.modules.values()):
            file = getattr(module, "__file__", None)
            if not file or not self._resolved(file).is_relative_to(self.root):
                continue
            for value in list(vars(module).values()):
                if (
                    isinstance(value, type)
                    and issubclass(value, Page)
                    and value.__module__ == module.__name__
                ):
                    mounted.update(type(child) for child in value.children().values())
        return mounted

    def _walk(self, target: Target) -> tuple[type[Page], list[str]]:
        """The deepest ``Page`` class on the qualified name and the remaining attributes."""
        from wintestkit.model import Page

        module = self.load(target.file)
        parts = [p for p in target.qualname.split(".") if p]
        if not parts:
            raise TargetError(f"{target.file.name}: the target names no page")
        obj: Any = module
        page: type[Page] | None = None
        page_parts = 0
        consumed = 0
        for index, part in enumerate(parts):
            try:
                obj = getattr(cast("object", obj), part)
            except AttributeError:
                break
            consumed = index + 1
            if isinstance(obj, type) and issubclass(obj, Page):
                page = obj
                page_parts = consumed
            elif page is not None:
                break
        if page is None:
            names = ", ".join(sorted(self.pages_in(target.file))) or "none"
            raise UnknownTargetError(
                f"{target.file.name} has no page {parts[0]!r} (pages in this file: {names})"
            )
        return page, parts[page_parts:]

    def get_page(self, target: Target) -> type[Page]:
        page, remaining = self._walk(target)
        if remaining:
            raise NotAPageError(
                f"{target.qualname!r} names an element, not a page; use FILE::{page.__name__}"
            )
        return page

    def get_element(self, target: Target) -> tuple[type[Page], str]:
        """The page class and attribute path; a bare page means its ``window``.

        The path is dotted through mounted components (``address.street``); a component on its
        own means its ``root``.
        """
        from wintestkit.model import Element, PageObject, Window

        page, remaining = self._walk(target)
        if not remaining:
            return page, "window"
        owner: type[Page] = page
        mount: PageObject | None = None
        for part in remaining[:-1]:
            child: Any = getattr(owner, part, None)
            if not isinstance(child, PageObject):
                raise TargetError(f"{target.qualname!r} is not a page attribute")
            owner = type(child)
            mount = child
        attribute = remaining[-1]
        definition: Any = getattr(owner, attribute, None)
        if isinstance(definition, PageObject):
            return page, ".".join(remaining)
        if definition is None and attribute == "root" and _mount_supplies_root(mount):
            return page, ".".join(remaining)  # a root written only by the mount
        if not isinstance(definition, Element | Window):
            known = ", ".join(sorted(self.element_names(owner))) or "none"
            raise TargetError(f"{owner.__name__} has no element {attribute!r} (elements: {known})")
        return page, ".".join(remaining)

    def classify(self, target: Target) -> TargetClass:
        """Say whether ``target`` names a file, a page (or component) or an element.

        Unlike :meth:`get_element` this tells the failures apart: :class:`UnknownTargetError` for
        a page or element that does not exist (naming what does exist nearby) and
        :class:`NotAnElementError` for a method, property or other non-element member.
        """
        from wintestkit.model import Element, PageObject, Window

        shown = target.display(self.root)
        if not target.qualname:
            return TargetClass("file", shown)
        page, remaining = self._walk(target)
        if not remaining:
            return TargetClass("page", shown, page)
        owner: type[Page] = page
        mount: PageObject | None = None
        for position, part in enumerate(remaining):
            last = position == len(remaining) - 1
            member: Any = getattr(owner, part, _MISSING)
            if isinstance(member, PageObject):
                owner = type(member)  # a mounted component; on its own it means its root
                mount = member
                continue
            if last and isinstance(member, Element | Window):
                break
            if last and member is None and part == "root" and _mount_supplies_root(mount):
                break  # a root written only by the mount
            raise self._member_error(owner, part, member, last, target.qualname)
        return TargetClass("element", shown, page, ".".join(remaining))

    def _member_error(
        self, owner: type[Page], part: str, member: Any, last: bool, qualname: str
    ) -> TargetError:
        """Why ``part`` cannot be used as an element of ``owner`` (as a distinct error type)."""
        from wintestkit.model import Element, Window

        name = owner.__name__
        if member is _MISSING:
            known = self.element_names(owner)
            heads = sorted({text.split(".")[0] for text in known})
            near = difflib.get_close_matches(part, heads, n=3)
            hint = f" Did you mean {', '.join(repr(text) for text in near)}?" if near else ""
            shown = ", ".join(known[:12]) + (", ..." if len(known) > 12 else "") or "none"
            return UnknownTargetError(f"{name} has no element {part!r}.{hint} (elements: {shown})")
        if isinstance(member, Element | Window):
            return NotAnElementError(
                f"{part} is an element of {name}; nothing can be addressed below it"
            )
        if member is None and part == "root" and last and "." in qualname:
            component = qualname.rsplit(".", 1)[0]
            return UnknownTargetError(
                f"{name} declares no root of its own; a mount may supply one, "
                f"so check the component itself ({component})"
            )
        if inspect.isroutine(member) or isinstance(member, property | classmethod | staticmethod):
            return NotAnElementError(f"{part} is a method of {name}, not an element")
        if last:
            return NotAnElementError(f"{part} is not an element of {name}")
        return NotAnElementError(f"{part} is not a component of {name}")

    @staticmethod
    def element_names(page: type[Page], _seen: tuple[type, ...] = ()) -> list[str]:
        """Own elements and windows, then those of mounted components under dotted names."""
        from wintestkit.model import Element, Window

        names: dict[str, None] = {}
        for klass in reversed(page.__mro__):
            for name, value in vars(klass).items():
                if isinstance(value, Element | Window):
                    names[name] = None
                else:
                    names.pop(name, None)
        for name, child in page.children().items():
            if type(child) in (*_seen, page):
                continue  # composition cycle
            nested = ModuleLoader.element_names(type(child), (*_seen, page))
            if "root" in child.declared() and "root" not in nested:
                nested.insert(0, "root")  # a root supplied by the mount itself
            names.update({f"{name}.{inner}": None for inner in nested})
        return list(names)


# -- resolving ------------------------------------------------------------------------------------


def _mount_supplies_root(mount: Any) -> bool:
    """Whether a mounted component was mounted with ``root=`` (read from the mount itself)."""
    from wintestkit.model import PageObject

    return isinstance(mount, PageObject) and mount.mount_overrides()[0] is not None


def _bound_for(app: App, page_class: type[Page], attribute: str) -> Any:
    return page_class(app).bound_at(attribute)


def _check_diagnostic(diagnostic: Any, bound: Any) -> str:
    """Summarize the existing resolver diagnosis for check-result surfaces."""
    inner = diagnostic
    while inner.within is not None:
        inner = inner.within
    if inner.kind == "window_not_found":
        text = f"The window matched nothing: {inner.message}"
    elif diagnostic.kind == "within_failed":
        text = f"The scope or root matched nothing: {inner.message}"
    else:
        locator = getattr(bound, "locator", None)
        automation_id = getattr(locator, "automation_id", None)
        if (
            inner.kind == "not_found"
            and automation_id is not None
            and getattr(locator, "name", None) is None
            and getattr(locator, "class_name", None) is None
            and not getattr(locator, "where", ())
            and not getattr(locator, "any_of", ())
            and getattr(locator, "has", None) is None
        ):
            text = f"The window matched, but no control in it has AutomationId {automation_id!r}."
        else:
            text = f"{inner.message}"
    candidates = inner.candidates[:3]
    if candidates:
        names: list[str] = []
        for candidate in candidates:
            info = candidate.info
            label = info.automation_id or info.name or info.class_name or info.control_type
            detail = f" ({info.name})" if info.name and info.name != label else ""
            names.append(f"{label!r}{detail}")
        text += " Nearest: " + ", ".join(names) + "."
    return text


_NOT_RESPONDING = (
    "The application is not responding (its UI thread is busy); try again when it responds."
)
BUSY_CODES = frozenset({"timeout", "dispatcherUnavailable", "busy"})


def _not_responding(app: Any) -> bool:
    """Whether a not-found result is really the application's UI thread being busy.

    Windows only flags a window as hung when it stops answering sent messages; a UI thread
    blocked in a COM-pumping wait still answers them. The attached .NET inspector runs its
    requests on the dispatcher, so a short tree request tells the two apart.
    """
    from wintestkit.uia import win32

    try:
        pids = frozenset(app.pids)
    except Exception:
        return False
    if not pids:
        return False
    # One probe answers for every element of a page check: (pids, monotonic time, verdict).
    cached = getattr(app, "_wtk_responding_probe", None)
    if cached is not None and cached[0] == pids and time.monotonic() - cached[1] < 5:
        return bool(cached[2])
    busy = any(win32.is_hung_window(hwnd) for hwnd in win32.top_level_windows(set(pids)))
    if not busy:
        from wintestkit.inspector.probe import current_identity

        registry = runtime.inspector_sessions()
        for pid in pids:
            try:
                client = registry.get(current_identity(pid))
            except Exception:
                continue
            if client is None:
                continue
            try:
                page = client.roots(page_size=1, deadline=time.monotonic() + 1)
            except InspectorError as error:
                busy = error.code in BUSY_CODES or getattr(error, "busy", False)
            except Exception:
                continue
            else:
                # The page's handles give their hand-outs back when it is collected.
                del page
            if busy:
                break
    with suppress(AttributeError):
        app._wtk_responding_probe = (pids, time.monotonic(), busy)
    return busy


def resolve_bound(
    bound: Any, timeout: float, started: float | None = None, *, capture: bool = False
) -> ElementResult:
    """Resolve a bound element or window into an :class:`ElementResult`; never raises Wtk errors."""
    from wintestkit.model import BoundElements

    started = time.perf_counter() if started is None else started

    def elapsed() -> float:
        return (time.perf_counter() - started) * 1000

    # A busy UI thread makes every UIA read wait out its timeout, so an immediate check asks
    # first instead of spending seconds per element before reporting "not found".
    app = getattr(getattr(bound, "page", None), "app", None)
    if timeout == 0 and app is not None and _not_responding(app):
        return ElementResult("not_responding", elapsed(), message=_NOT_RESPONDING)
    try:
        collection = bound if isinstance(bound, BoundElements) else None
        if isinstance(bound, BoundElements):
            bound = bound.first()
        element = bound.resolve(timeout)
        result = ElementResult("found", elapsed(), element=element.info(), uia=element)
        if capture and runtime.get_config().object_previews:
            with suppress(Exception):
                from wintestkit.object_previews import capture_bound

                capture_bound(bound if collection is None else collection, element)
        return result
    except AmbiguousElementError as exc:
        return ElementResult("ambiguous", elapsed(), diagnostic=exc.diagnostic, message=str(exc))
    except AppNotRespondingError:
        return ElementResult("not_responding", elapsed(), message=_NOT_RESPONDING)
    except LocatorError as exc:
        if app is not None and _not_responding(app):
            return ElementResult("not_responding", elapsed(), message=_NOT_RESPONDING)
        return ElementResult(
            "not_found",
            elapsed(),
            diagnostic=exc.diagnostic,
            message=_check_diagnostic(exc.diagnostic, bound) if timeout == 0 else str(exc),
        )
    except InspectorError as exc:
        if exc.code in {"timeout", "dispatcherUnavailable", "busy"}:
            return ElementResult(
                "not_responding", elapsed(), message=str(exc), code=exc.code, actions=exc.actions
            )
        return ElementResult(
            "error",
            elapsed(),
            message=str(exc),
            code=exc.code,
            hint=exc.next_step,
            actions=exc.actions,
        )
    except WtkError as exc:
        return ElementResult("error", elapsed(), message=str(exc))


def resolve_target(
    app: App, loader: ModuleLoader, target: Target, timeout: float = 0.0, *, capture: bool = False
) -> ElementResult:
    """Bind the target's page to ``app`` and resolve the element (``timeout`` 0: immediately)."""
    started = time.perf_counter()
    with runtime.config_scope(loader.cfg):
        page_class, attribute = loader.get_element(target)
        return resolve_bound(
            _bound_for(app, page_class, attribute), timeout, started, capture=capture
        )


def check_page(
    app: App,
    loader: ModuleLoader,
    file: Path,
    page_name: str | None = None,
    timeout: float = 0.0,
    *,
    capture: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[CheckResult]:
    """Resolve every element of one page (or every page of ``file``) once, in source order.

    A not-found element is always a failure ("broken/moved"); its message says where it went when
    the relocation search found it. All searches share one time budget. With ``capture`` every
    uniquely found single element saves its preview, as a single-element check does. ``progress``
    hears ``(done, total, qualname)`` before each element is searched, so a caller can show how far
    the check has got.
    """
    from wintestkit.engine import relocate
    from wintestkit.engine.resolve import shared_missing_scopes
    from wintestkit.object_previews import shared_window_scans

    with (
        runtime.config_scope(loader.cfg),
        relocate.shared_budget(),
        shared_missing_scopes() if timeout == 0 else nullcontext(),
        shared_window_scans(),
    ):
        return _check_page(app, loader, file, page_name, timeout, capture, progress)


def _check_page(
    app: App,
    loader: ModuleLoader,
    file: Path,
    page_name: str | None,
    timeout: float,
    capture: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[CheckResult]:
    """Resolve every element of one page (or every page of ``file``) once, in source order."""
    pages = loader.pages_in(file)
    if not pages:
        raise TargetError(f"{file.name} defines no pages")
    if page_name:
        if page_name not in pages:
            known = ", ".join(sorted(pages)) or "none"
            raise TargetError(f"{file.name} has no page {page_name!r} (pages: {known})")
        pages = {page_name: pages[page_name]}
    else:
        # Reusable components are checked through the pages that mount them; searching a box
        # standalone in the main window only produces false "not found" noise.
        mounted = loader.mounted_components()
        pages = {name: klass for name, klass in pages.items() if klass not in mounted}
    results: list[CheckResult] = []
    names = {name: loader.element_names(page_class) for name, page_class in pages.items()}
    total = sum(len(attributes) for attributes in names.values())
    for name, page_class in pages.items():
        for attribute in names[name]:
            if progress is not None:
                progress(len(results), total, f"{name}.{attribute}")
            bound = _bound_for(app, page_class, attribute)
            outcome = resolve_bound(bound, timeout, capture=capture)
            locator = getattr(bound, "locator", None)
            match_count = None
            if (
                outcome.status == "found"
                and locator is not None
                and getattr(locator, "index", None) is not None
            ):
                from wintestkit.engine.resolve import resolve_all
                from wintestkit.model import BoundControl, _scope  # pyright: ignore[reportPrivateUsage]

                if isinstance(bound, BoundControl):
                    with suppress(WtkError):
                        match_count = len(resolve_all(_scope(bound.page), locator))
            results.append(
                CheckResult(
                    status=outcome.status,
                    duration_ms=outcome.duration_ms,
                    element=outcome.element,
                    diagnostic=outcome.diagnostic,
                    message=outcome.message,
                    code=outcome.code,
                    hint=outcome.hint,
                    actions=outcome.actions,
                    uia=outcome.uia,
                    qualname=f"{name}.{attribute}",
                    locator=locator.describe() if locator is not None else "",
                    match_count=match_count,
                    index=getattr(locator, "index", None),
                )
            )
    return results


@dataclass
class ElementCheck:
    """The check of one element target: its result plus what kind of definition it was."""

    result: CheckResult
    collection: bool = False


def check_element(
    app: App, loader: ModuleLoader, target: Target, timeout: float = 0.0, *, capture: bool = False
) -> ElementCheck:
    """Resolve exactly one element target, the way the editor's ``element.check`` does.

    The resolution itself is :func:`resolve_target`, so only the named member is searched (never
    its siblings) and nothing is highlighted. The result adds the declared locator and, when it
    is known, how many elements the locator matched: the strict resolver's count for an ambiguous
    result, the number of matches of a collection or an indexed locator that was found, and 1 for
    any other found element.
    """
    from wintestkit.engine.resolve import resolve_all
    from wintestkit.model import BoundControl, BoundElements, _scope  # pyright: ignore[reportPrivateUsage]

    outcome = resolve_target(app, loader, target, timeout, capture=capture)
    locator_text = ""
    match_count: int | None = None
    index: int | None = None
    collection = False
    with runtime.config_scope(loader.cfg), suppress(WtkError, TypeError, AttributeError):
        page_class, attribute = loader.get_element(target)
        bound = _bound_for(app, page_class, attribute)
        locator = getattr(bound, "locator", None)
        if locator is not None:
            locator_text = locator.describe()
            index = getattr(locator, "index", None)
        collection = isinstance(bound, BoundElements)
        if outcome.status == "found":
            match_count = 1
            if isinstance(bound, BoundControl | BoundElements) and (
                collection or index is not None
            ):
                try:
                    match_count = len(resolve_all(_scope(bound.page), bound.locator))
                except WtkError:
                    match_count = None
        elif outcome.diagnostic is not None:
            match_count = outcome.diagnostic.match_count
    if collection and match_count is not None and match_count > 1 and outcome.status == "found":
        index = 0  # the collection's first match is the one that was resolved
    return ElementCheck(
        CheckResult(
            status=outcome.status,
            duration_ms=outcome.duration_ms,
            element=outcome.element,
            diagnostic=outcome.diagnostic,
            message=outcome.message,
            code=outcome.code,
            hint=outcome.hint,
            actions=outcome.actions,
            uia=outcome.uia,
            qualname=target.qualname,
            locator=locator_text,
            match_count=match_count,
            index=index,
        ),
        collection,
    )


# -- which pages are open -------------------------------------------------------------------------


@dataclass
class PresenceResult:
    """Whether one page is on screen now (mirrors the protocol ``PagePresence``)."""

    file: str
    page: str
    status: str  # present | absent | not_responding | error
    duration_ms: float
    anchor: str | None = None
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "file": self.file,
            "page": self.page,
            "status": self.status,
            "durationMs": round(self.duration_ms, 1),
        }
        if self.anchor is not None:
            data["anchor"] = self.anchor
        if self.message is not None:
            data["message"] = self.message
        return data


def presence_anchor(page: type[Page]) -> str | None:
    """The element whose presence says that ``page`` is open, or ``None`` for its window alone.

    The closest class that declares something decides: its ``root``, else its first element, else
    its first mounted component that has a root. A page that declares nothing of its own (it only
    narrows a base page) uses its base page's anchor. Collections (``Elements``) are skipped: an
    empty list is a normal state of an open page.
    """
    from wintestkit.model import Element, Elements, PageObject, Window

    hidden: set[str] = set()  # names a subclass already declared (or removed)
    for klass in page.__mro__:
        own = {name: value for name, value in vars(klass).items() if name not in hidden}
        hidden.update(own)
        root = own.get("root")
        if isinstance(root, Element) and not isinstance(root, Elements):
            return "root"
        for name, value in own.items():
            if isinstance(value, Element) and not isinstance(value, Elements | Window):
                return name
        for name, value in own.items():
            if isinstance(value, PageObject) and value._effective_root() is not None:  # pyright: ignore[reportPrivateUsage]
                return name
    return None


def undecided_presence(page: type[Page]) -> str | None:
    """Why finding the window of ``page`` would not say that it is open; ``None`` when it would.

    Only matters for a page without an anchor. Its window speaks for it when the page or a base
    page declares that window. A class that reuses another page's window (``window = Main.window``)
    or declares none (the application's main window is searched then) shares it with other pages;
    base classes that only hold helper methods are written like this.
    """
    window = page.window
    if window is None:
        return (
            "Can't tell if this page is open: it declares no window, and no root or single "
            "element to look for."
        )
    if window.owner is None or window.owner in page.__mro__:
        return None
    return (
        "Can't tell if this page is open: it declares no root or single element to look for, and "
        f"its window belongs to {window.owner.__qualname__}."
    )


def is_open(app: App, page_class: type[Page], anchor: str | None) -> bool:
    """Whether the page's window, and its ``presence_anchor`` when it has one, are there now."""
    from wintestkit.model import BoundElements

    page = page_class(app)
    try:
        page.bound_at("window").resolve_once()
        if anchor is not None:
            bound = page.bound_at(anchor)
            (bound.first() if isinstance(bound, BoundElements) else bound).resolve_once()
    except AmbiguousElementError:
        return True  # more than one match is still on screen
    except (LocatorError, AppNotRespondingError):
        return False
    return True


def page_presence(
    app: App,
    loader: ModuleLoader,
    pages: list[tuple[Path, str]],
    stop: Callable[[], bool] | None = None,
) -> list[PresenceResult]:
    """Look once, without waiting, for each page's window and anchor element.

    Cheaper than :func:`check_page`: one element per page, and no diagnosis of a miss. Once
    ``stop`` returns true it looks no further and returns the pages looked at so far.
    """
    from wintestkit.engine.diagnose import quiet_diagnostics
    from wintestkit.engine.resolve import shared_missing_scopes

    results: list[PresenceResult] = []
    with runtime.config_scope(loader.cfg), shared_missing_scopes(), quiet_diagnostics():
        for file, name in pages:
            if stop is not None and stop():
                break
            results.append(_page_presence(app, loader, file, name))
    return results


def _page_presence(app: App, loader: ModuleLoader, file: Path, name: str) -> PresenceResult:
    started = time.perf_counter()
    anchor: str | None = None
    undecided: str | None = None

    def result(status: str, message: str | None = None) -> PresenceResult:
        elapsed = (time.perf_counter() - started) * 1000
        return PresenceResult(file.as_posix(), name, status, elapsed, anchor, message)

    try:
        page_class = loader.pages_in(file).get(name)
        if page_class is None:
            return result("error", f"{file.name} has no page {name!r}.")
        anchor = presence_anchor(page_class)
        if anchor is None:
            undecided = undecided_presence(page_class)
        if not is_open(app, page_class, anchor):
            if _not_responding(app):
                return result("not_responding", _NOT_RESPONDING)
            return result("absent")
    except InspectorError as exc:
        status = "not_responding" if exc.code in BUSY_CODES else "error"
        return result(status, str(exc))
    except WtkError as exc:  # also a page module that fails to import (TargetError)
        return result("error", str(exc))
    return result("present") if undecided is None else result("error", undecided)


class FlowArgumentError(TargetError):
    """A flow argument the editor passed cannot be used; the message says so in plain words."""


_MAX_SUMMARY = 120
_ARGUMENT_WORDS = {
    str: "text",
    int: "a whole number",
    float: "a number",
    bool: "true or false",
}


def _short_name(reference: str) -> str:
    return reference.split("[", 1)[0].rpartition(".")[2]


def _defining_page(root: Path, subject: str) -> dict[str, Any] | None:
    """The one page class that declares the element ``subject`` names, or ``None``.

    ``subject`` is ``Page.element`` or ``Page.mount.element``; a mount leads to the component
    that declares the element, and an element may come from a base page.
    """
    parts = subject.split(".")
    if len(parts) < 2:
        return None
    pages = discover(root).pages

    def unique(matches: list[PageEntry]) -> PageEntry | None:
        return matches[0] if len(matches) == 1 else None

    def lineage(entry: PageEntry) -> list[PageEntry]:
        found = [entry]
        index = 0
        while index < len(found) and len(found) < 20:
            for base in found[index].bases:
                parent = unique([p for p in pages if p.name == _short_name(base)])
                if parent is not None and parent not in found:
                    found.append(parent)
            index += 1
        return found

    entry = unique([page for page in pages if page.name == parts[0]])
    for mount in parts[1:-1]:
        if entry is None:
            return None
        children = {c.name: c for owner in lineage(entry) for c in owner.children}
        child = children.get(mount)
        entry = unique([p for p in pages if p.id == child.page_id]) if child else None
    if entry is None:
        return None
    owners = [o for o in lineage(entry) if any(e.name == parts[-1] for e in o.elements)]
    if not owners:
        return None
    owner = owners[0]
    file = Path(owner.file).resolve().relative_to(root.resolve())
    return {"name": owner.name, "file": file.as_posix(), "line": owner.name_range.start.line + 1}


def _first_sentence_line(text: str) -> str:
    """The first line of a message, without its ``Details:`` part."""
    return text.split("Details:", 1)[0].strip().split("\n", 1)[0].strip()


#: Between two sentences; not the dots of a file name, a version or an abbreviation.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def _shorten(text: str, limit: int = _MAX_SUMMARY) -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def _classify(exc: Exception, app: Any, flow_name: str, line: int | None) -> FlowFailure:
    """The plain-language kind, summary and next step for a flow that stopped on ``exc``."""
    subject = exc.subject if isinstance(exc, LocatorError) else None
    diagnostic = exc.diagnostic if isinstance(exc, LocatorError) else None
    attribute = subject.rsplit(".", 1)[-1] if subject else None
    if isinstance(exc, ElementNotFoundError):
        shown = (
            attribute or (_shorten(diagnostic.locator, 60) if diagnostic else "") or "The element"
        )
        first = _first_sentence_line(diagnostic.message) if diagnostic else ""
        if subject and first.startswith("Couldn't find"):
            first = first.partition(". ")[2]  # the first sentence repeats the summary
        return FlowFailure("element_not_found", f"{shown} wasn't found.", first or None, subject)
    if isinstance(exc, AmbiguousElementError):
        shown = (
            attribute or (_shorten(diagnostic.locator, 60) if diagnostic else "") or "The element"
        )
        count = diagnostic.match_count if diagnostic else 0
        summary = f"{shown} matches {count} elements." if count else f"{shown} matches several."
        return FlowFailure("ambiguous", summary, "Narrow its locator.", subject)
    if isinstance(exc, WindowNotFoundError) and not isinstance(exc, AppNotRunningError):
        page = subject.split(".", 1)[0] if subject else None
        summary = (
            f"The {page} window wasn't found."
            if page
            else (_first_sentence_line(diagnostic.message) if diagnostic else "")
            or "The window wasn't found."
        )
        return FlowFailure("window_not_found", summary, None, subject)
    if isinstance(exc, (ExpectationError, AssertionError)):
        first = str(exc).strip().split("\n", 1)[0].strip()
        return FlowFailure("check_failed", first or "A check failed.")
    if isinstance(exc, AppNotRunningError):
        from wintestkit.inspector.messages import friendly_app

        process = friendly_app(getattr(app, "process_name", None))
        return FlowFailure(
            "app_not_running",
            f"{process} isn't running.",
            f"Start {process}, then run the flow again.",
        )
    if isinstance(exc, FlowArgumentError):
        return FlowFailure(
            "bad_argument", str(exc), "Change the flow's arguments and run it again."
        )
    stopped = f"{flow_name} stopped at line {line}" if line else f"{flow_name} stopped"
    if isinstance(exc, WtkError):
        # WinTestKit's own errors say in plain words what was in the way; any other exception's text
        # is the project's or a library's, so it stays in the details.
        reason, _, step = _SENTENCE_END.sub("\n", _first_sentence_line(str(exc)), 1).partition("\n")
        if reason:
            return FlowFailure("other", f"{stopped}: {reason}", step or None)
    return FlowFailure("other", f"{stopped}.")


def _redacted(failure: FlowFailure, arguments: dict[str, Any]) -> FlowFailure:
    """``failure`` with every long text argument value removed from its strings.

    Long text is cut only afterwards: a value cut in two would no longer be recognised.
    """
    secrets = sorted(
        {v for v in arguments.values() if isinstance(v, str) and len(v) >= 4}, key=len, reverse=True
    )

    def clean(text: str) -> str:
        for secret in secrets:
            text = text.replace(secret, "[hidden]")
        return text

    failure.summary = clean(failure.summary)
    if failure.kind in ("check_failed", "other"):
        failure.summary = _shorten(failure.summary)
    if failure.next is not None:
        failure.next = _shorten(clean(failure.next))
    if failure.element is not None:
        failure.element = clean(failure.element)
    if failure.file is not None:
        failure.file = clean(failure.file)
    if failure.page is not None:
        failure.page = {k: clean(v) if isinstance(v, str) else v for k, v in failure.page.items()}
    return failure


def _flow_failure(
    exc: Exception,
    app: Any,
    loader: ModuleLoader,
    flow_name: str,
    frames: list[traceback.FrameSummary],
    arguments: dict[str, Any],
) -> FlowFailure:
    """Why a flow stopped, as data: never raises, and never carries an argument value."""
    line = frames[-1].lineno if frames else None
    try:
        failure = _classify(exc, app, flow_name, line)
    except Exception:
        failure = FlowFailure(
            "other", f"{flow_name} stopped at line {line}." if line else f"{flow_name} stopped."
        )
    with suppress(Exception):
        if failure.element is not None:
            failure.page = _defining_page(loader.root, failure.element)
    with suppress(Exception):
        if frames:
            file = Path(frames[-1].filename).resolve().relative_to(loader.root.resolve())
            failure.file, failure.line = file.as_posix(), line
    return _redacted(failure, arguments)


def run_flow(
    app: App,
    loader: ModuleLoader,
    file: Path,
    name: str,
    arguments: dict[str, Any] | None = None,
) -> FlowResult:
    """Call a flow with its app and validated scalar arguments, awaiting async flows.

    An exception raised by the flow is a failed result rather than an error, with the user's
    innermost frame in the message.
    """
    module = loader.load(file)
    flow = getattr(module, name, None)
    if name.startswith("_") or not callable(flow) or isinstance(flow, type):
        raise TargetError(f"{file.name} has no flow {name!r}")
    parameters = list(inspect.signature(flow).parameters.values())
    required = [
        p.name
        for p in parameters
        if p.default is p.empty and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
    ]
    first = parameters[0] if parameters else None
    if (
        not required
        or required[0] != "app"
        or first is None
        or first.name != "app"
        or first.kind is first.KEYWORD_ONLY
    ):
        needs = ", ".join(required) or "no parameters"
        raise TargetError(
            f"flow {name!r} cannot be run from the editor: it needs ({needs}); "
            "only flows whose only required parameter is 'app' can be run"
        )
    started = time.perf_counter()
    values = arguments or {}
    try:
        with runtime.config_scope(loader.cfg):
            signature = inspect.signature(flow)
            allowed = {parameter for parameter in signature.parameters if parameter != "app"}
            missing = set(required[1:]) - set(values)
            if missing:
                names = ", ".join(sorted(missing))
                raise FlowArgumentError(
                    f"{names} needs a value." if len(missing) == 1 else f"{names} need values."
                )
            if unknown := set(values) - allowed:
                names = ", ".join(sorted(unknown))
                raise FlowArgumentError(
                    f"{names} isn't a parameter of {name}."
                    if len(unknown) == 1
                    else f"{names} aren't parameters of {name}."
                )
            for key, value in values.items():
                annotation = signature.parameters[key].annotation
                expected = (
                    annotation
                    if annotation in (str, int, float, bool)
                    else {"str": str, "int": int, "float": float, "bool": bool}.get(annotation)
                )
                if expected is None:
                    raise FlowArgumentError(f"{key} can't be set from the editor.")
                if type(value) is not expected:
                    raise FlowArgumentError(f"{key} must be {_ARGUMENT_WORDS[expected]}.")
            outcome = flow(app, **values)
            if inspect.isawaitable(outcome):

                async def finish() -> None:
                    await outcome

                asyncio.run(finish())
    except Exception as exc:
        frames = [
            f
            for f in traceback.extract_tb(exc.__traceback__)
            if loader.root in Path(f.filename).resolve().parents
        ]
        where = f" ({Path(frames[-1].filename).as_posix()}:{frames[-1].lineno})" if frames else ""
        return FlowResult(
            "failed",
            (time.perf_counter() - started) * 1000,
            f"{type(exc).__name__}: {exc}{where}",
            _flow_failure(exc, app, loader, name, frames, values),
        )
    return FlowResult("passed", (time.perf_counter() - started) * 1000)
