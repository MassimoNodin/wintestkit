"""Target loading, project reloads and structured resolution results."""

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fakes import FakeApp, FakeElement

from wintestkit import model, object_previews, targets
from wintestkit.config import load_config
from wintestkit.engine.diagnose import Diagnostic, diagnostics_are_quiet
from wintestkit.errors import AmbiguousElementError, ElementNotFoundError, UIAError
from wintestkit.targets import ModuleLoader, Target, TargetError, parse_target

SOURCE = (
    "from wintestkit import Page, Window, Element, Elements\n"
    "class Main(Page):\n"
    "    window = Window('Name', 'Demo')\n"
    "    ok = Element('Name', 'OK')\n"
    "    many = Elements('Name', 'OK')\n"
    "class Child(Main):\n"
    "    ok = None\n"
    "    extra = Element('Name', 'Extra')\n"
    "class Bare(Page):\n"
    "    button = Element('Name', 'Button')\n"
)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[ModuleLoader, Path]]:
    monkeypatch.syspath_prepend(str(tmp_path))
    package = tmp_path / "target_pages"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    file = package / "main.py"
    file.write_text(SOURCE, encoding="utf-8")
    loader = ModuleLoader(load_config(tmp_path))
    yield loader, file
    loader._purge_project_modules()


def test_parse_relative_absolute_and_windows_paths(tmp_path: Path) -> None:
    target = parse_target("pages/main.py::Main.ok", tmp_path)
    assert target == Target((tmp_path / "pages/main.py").resolve(), "Main.ok")
    assert target.display(tmp_path) == "pages/main.py::Main.ok"
    assert parse_target(f"{target.file}::Main", tmp_path).file == target.file
    assert parse_target("pages/main.py", tmp_path).qualname == ""
    if os.name == "nt":
        assert parse_target(r"C:\wtk\pages\main.py::Main.ok", tmp_path).file == Path(
            r"C:\wtk\pages\main.py"
        )


def test_reload_scan_ignores_dot_prefixed_directories(tmp_path: Path) -> None:
    root = tmp_path / ".workspace" / "project"
    root.mkdir(parents=True)
    visible = root / "pages.py"
    visible.write_text(SOURCE, encoding="utf-8")
    for relative in (".custom/pages.py", "pkg/.cache/pages.py"):
        hidden = root / relative
        hidden.parent.mkdir(parents=True)
        hidden.write_text(SOURCE, encoding="utf-8")
    loader = ModuleLoader(load_config(root))
    assert set(loader._scan()) == {visible}


@pytest.mark.parametrize(
    "text", ["", "::Main", "main.py::", "main.py:: ", "main.py::Main..ok", "main.py::Main.1ok"]
)
def test_bad_target_syntax(tmp_path: Path, text: str) -> None:
    with pytest.raises(TargetError):
        parse_target(text, tmp_path)


def test_highlight_requires_page_name(tmp_path: Path) -> None:
    with pytest.raises(TargetError):
        parse_target("main.py", tmp_path, require_qualname=True)


def test_module_names_and_lookup(project: tuple[ModuleLoader, Path]) -> None:
    loader, file = project
    assert loader.module_name(file) == "target_pages.main"
    assert loader.module_name(file.parent / "__init__.py") == "target_pages"
    assert loader.load(file).__file__ == str(file)
    page = loader.get_page(Target(file, "Main"))
    assert loader.get_element(Target(file, "Main.ok")) == (page, "ok")
    assert loader.get_element(Target(file, "Main")) == (page, "window")
    assert loader.element_names(loader.get_page(Target(file, "Child"))) == [
        "window",
        "many",
        "extra",
    ]
    assert set(loader.pages_in(file)) == {"Main", "Child", "Bare"}


@pytest.mark.parametrize("qualname", ["Missing", "Main.missing", "Main.ok.extra"])
def test_bad_element_name(project: tuple[ModuleLoader, Path], qualname: str) -> None:
    loader, file = project
    with pytest.raises(TargetError):
        loader.get_element(Target(file, qualname))


MOUNT_SOURCE = (
    "from wintestkit import Page, Window, Element\n"
    "class Box(Page):\n"
    "    item = Element('Name', 'Item')\n"
    "class Rooted(Page):\n"
    "    root = Element('AutomationId', 'Own')\n"
    "class Outer(Page):\n"
    "    box = Box(root=Element('AutomationId', 'Inner'))\n"
    "class Home(Page):\n"
    "    window = Window('Name', 'Demo')\n"
    "    box = Box(root=Element('AutomationId', 'BoxPanel'))\n"
    "    bare = Box()\n"
    "    rooted = Rooted()\n"
    "    outer = Outer()\n"
)


@pytest.fixture
def mounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[ModuleLoader, Path]]:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.wintestkit]\nbackend = 'uia'\n[tool.wintestkit.app]\nprocess = 'Demo.exe'\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    package = tmp_path / "mount_target_pages"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    file = package / "main.py"
    file.write_text(MOUNT_SOURCE, encoding="utf-8")
    loader = ModuleLoader(load_config(tmp_path))
    yield loader, file
    loader._purge_project_modules()


def test_root_is_an_element_where_the_mount_or_the_class_supplies_one(
    mounts: tuple[ModuleLoader, Path],
) -> None:
    loader, file = mounts
    home = loader.get_page(Target(file, "Home"))
    for qualname, path in [
        ("Home.box.root", "box.root"),
        ("Home.outer.box.root", "outer.box.root"),
        ("Home.rooted.root", "rooted.root"),
    ]:
        assert loader.get_element(Target(file, qualname)) == (home, path)
        classified = loader.classify(Target(file, qualname))
        assert (classified.kind, classified.page, classified.attribute) == ("element", home, path)
    assert loader.element_names(home) == [
        "window",
        "box.root",
        "box.item",
        "bare.item",
        "rooted.root",
        "outer.box.root",
        "outer.box.item",
    ]


def test_root_stays_unavailable_without_any_root(mounts: tuple[ModuleLoader, Path]) -> None:
    loader, file = mounts
    with pytest.raises(TargetError, match=r"Box has no element 'root' \(elements: item\)"):
        loader.get_element(Target(file, "Home.bare.root"))
    with pytest.raises(targets.UnknownTargetError, match="declares no root of its own"):
        loader.classify(Target(file, "Home.bare.root"))
    with pytest.raises(targets.UnknownTargetError, match=r"Did you mean 'item'\?"):
        loader.classify(Target(file, "Home.box.itme"))
    # a bare page (no component on the way) has no mount to supply a root
    with pytest.raises(TargetError):
        loader.get_element(Target(file, "Home.root"))


def test_resolve_target_finds_the_mount_only_root(
    mounts: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.engine import query

    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    loader, file = mounts
    panel = FakeElement("Group", "Panel", automation_id="BoxPanel")
    app: Any = FakeApp([FakeElement("Window", "Demo", children=[panel])])
    outcome = targets.resolve_target(app, loader, Target(file, "Home.box.root"))
    assert outcome.status == "found" and outcome.uia is panel


def test_element_is_not_a_page(project: tuple[ModuleLoader, Path]) -> None:
    loader, file = project
    with pytest.raises(TargetError, match="not a page"):
        loader.get_page(Target(file, "Main.ok"))


def test_reload_same_size_within_one_timestamp_second(project: tuple[ModuleLoader, Path]) -> None:
    loader, file = project
    first = loader.load(file)
    original_time = file.stat().st_mtime_ns
    file.write_text(SOURCE.replace("Extra", "Other"), encoding="utf-8")
    os.utime(file, ns=(original_time + 100_000, original_time + 100_000))
    assert loader.refresh(force=True)
    second = loader.load(file)
    assert second is not first
    assert second.Child.extra._own.name == "Other"
    assert not loader.refresh(force=True)


def test_reload_dependency(project: tuple[ModuleLoader, Path]) -> None:
    loader, file = project
    dependency = file.parent / "labels.py"
    dependency.write_text("NAME = 'One'\n", encoding="utf-8")
    file.write_text("from .labels import NAME\n" + SOURCE, encoding="utf-8")
    loader.refresh(force=True)
    assert loader.load(file).NAME == "One"
    stamp = dependency.stat().st_mtime_ns
    dependency.write_text("NAME = 'Two'\n", encoding="utf-8")
    os.utime(dependency, ns=(stamp + 100_000, stamp + 100_000))
    loader.refresh(force=True)
    assert loader.load(file).NAME == "Two"


def test_namespace_and_conflicting_project_modules(
    project: tuple[ModuleLoader, Path], tmp_path: Path
) -> None:
    loader, file = project
    loader.load(file)
    other = tmp_path / "other"
    package = other / "target_pages"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    other_file = package / "second.py"
    other_file.write_text("VALUE = 42\n", encoding="utf-8")
    other_loader = ModuleLoader(load_config(other))
    assert other_loader.load(other_file).VALUE == 42
    assert Path(sys.modules["target_pages"].__file__).parent == package
    namespace = other / "namespace"
    namespace.mkdir()
    namespace_file = namespace / "main.py"
    namespace_file.write_text("VALUE = 43\n", encoding="utf-8")
    assert other_loader.load(namespace_file).VALUE == 43


@pytest.mark.parametrize(
    "source,expected",
    [
        ("this is invalid python\n", "SyntaxError"),
        ("raise ValueError('broken')\n", "ValueError: broken"),
    ],
)
def test_import_errors_have_source_location(
    project: tuple[ModuleLoader, Path], source: str, expected: str
) -> None:
    loader, file = project
    file.write_text(source, encoding="utf-8")
    with pytest.raises(TargetError) as failure:
        loader.load(file)
    assert expected in str(failure.value)
    assert f"{file.as_posix()}:1" in str(failure.value)


def test_missing_file(project: tuple[ModuleLoader, Path]) -> None:
    loader, file = project
    with pytest.raises(TargetError, match="file not found"):
        loader.load(file.with_name("missing.py"))


def test_bound_resolution_and_checks(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    element = FakeElement("Button", "OK")
    window = FakeElement("Window", "Demo")
    monkeypatch.setattr(model.BoundElement, "resolve", lambda self, timeout: element)
    monkeypatch.setattr(model.BoundWindow, "resolve", lambda self, timeout: window)
    app: Any = SimpleNamespace()
    result = targets.resolve_target(app, loader, Target(file, "Main.ok"))
    assert result.status == "found" and result.uia is element
    assert "uia" not in result.to_dict()
    assert targets.resolve_target(app, loader, Target(file, "Main.many")).status == "found"
    assert targets.resolve_target(app, loader, Target(file, "Bare")).element.name == "Demo"
    results = targets.check_page(app, loader, file, "Main")
    assert [result.qualname for result in results] == ["Main.window", "Main.ok", "Main.many"]
    assert all(result.status == "found" for result in results)
    assert results[1].to_dict()["qualname"] == "Main.ok"


@pytest.mark.parametrize(
    "error_type,status",
    [
        (ElementNotFoundError, "not_found"),
        (AmbiguousElementError, "ambiguous"),
        (UIAError, "error"),
    ],
)
def test_resolution_errors(error_type: type[Exception], status: str) -> None:
    diagnostic = Diagnostic("not_found", "missing", "Button", "Demo", 0)
    error = error_type("COM failed") if error_type is UIAError else error_type(diagnostic)

    def fail(timeout: float) -> None:
        raise error

    result = targets.resolve_bound(SimpleNamespace(resolve=fail), 0)
    assert result.status == status
    assert result.duration_ms >= 0
    assert result.message


@pytest.mark.parametrize(
    "qualname,member", [("Main.ok", "ok"), ("Mounted.address.street", "street")]
)
def test_explicit_check_resolves_only_requested_member_once(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch, qualname: str, member: str
) -> None:
    loader, file = project
    file.write_text(
        SOURCE + "class Address(Page):\n"
        "    street = Element('Name', 'Street')\n"
        "class Mounted(Page):\n"
        "    address = Address()\n",
        encoding="utf-8",
    )
    element = FakeElement("Button", "OK")
    resolved = []
    captured = []

    def resolve(bound, timeout):
        resolved.append(bound.definition.name)
        return element

    monkeypatch.setattr(model.BoundElement, "resolve", resolve)
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda bound, actual: captured.append((bound, actual))
    )
    result = targets.resolve_target(SimpleNamespace(), loader, Target(file, qualname), capture=True)
    assert result.status == "found" and result.uia is element
    assert resolved == [member]
    assert len(captured) == 1 and captured[0][1] is element
    assert captured[0][0].definition.name == member


def test_explicit_collection_check_resolves_first_and_captures_the_collection(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    element = FakeElement("Button", "OK")
    resolved = []

    def resolve(bound, timeout):
        resolved.append(bound.definition.name)
        return element

    monkeypatch.setattr(model.BoundElement, "resolve", resolve)
    captured = []
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda bound, actual: captured.append((bound, actual))
    )
    result = targets.resolve_target(
        SimpleNamespace(), loader, Target(file, "Main.many"), capture=True
    )
    assert result.status == "found" and result.uia is element
    assert resolved == ["many"]
    # The collection itself is captured (its first match, with the match count), not item 0.
    assert [(type(bound), actual) for bound, actual in captured] == [(model.BoundElements, element)]
    assert captured[0][0].definition.name == "many"


def test_normal_resolution_page_checks_and_flows_never_capture(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    file.write_text(SOURCE + "def probe(app):\n    Main(app).ok.resolve(0)\n", encoding="utf-8")
    element = FakeElement("Button", "OK")
    monkeypatch.setattr(model.BoundElement, "resolve", lambda *args: element)
    monkeypatch.setattr(model.BoundWindow, "resolve", lambda *args: element)
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda *args: pytest.fail("automatic capture")
    )
    app = SimpleNamespace()
    assert targets.resolve_target(app, loader, Target(file, "Main.ok")).status == "found"
    assert targets.check_page(app, loader, file, "Main")
    assert targets.run_flow(app, loader, file, "probe").status == "passed"


def test_page_check_captures_each_single_element_when_asked(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    element = FakeElement("Button", "OK")
    captured = []
    monkeypatch.setattr(model.BoundElement, "resolve", lambda *args: element)
    monkeypatch.setattr(model.BoundWindow, "resolve", lambda *args: element)
    monkeypatch.setattr(
        object_previews, "capture_bound", lambda bound, actual: captured.append(bound.qualname)
    )
    results = targets.check_page(SimpleNamespace(), loader, file, "Main", capture=True)
    assert [result.qualname for result in results] == ["Main.window", "Main.ok", "Main.many"]
    # The collection resolves its first member and is captured as the collection.
    assert captured == ["Main.window", "Main.ok", "Main.many"]


def test_check_rejects_no_pages(project: tuple[ModuleLoader, Path]) -> None:
    loader, file = project
    file.write_text("VALUE = 1\n", encoding="utf-8")
    with pytest.raises(TargetError, match="no pages"):
        targets.check_page(SimpleNamespace(), loader, file)


@pytest.mark.parametrize("code", ["timeout", "dispatcherUnavailable", "busy"])
def test_check_reports_inspector_busy_as_neutral(code: str) -> None:
    from wintestkit.errors import InspectorError

    def fail(timeout: float) -> None:
        raise InspectorError("unavailable", code=code)

    result = targets.resolve_bound(SimpleNamespace(resolve=fail), 0)
    assert result.status == "not_responding"
    assert result.message == str(InspectorError("unavailable", code=code))
    assert "unavailable" not in result.message and "not found" not in result.message.lower()
    assert result.code == code and result.actions


def test_check_reports_hung_window_after_locator_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "top_level_windows", lambda pids: [123])
    monkeypatch.setattr(win32, "is_hung_window", lambda hwnd: True)

    def fail(timeout: float) -> None:
        raise ElementNotFoundError(Diagnostic("not_found", "missing", "Button", "Demo", 0))

    bound = SimpleNamespace(resolve=fail, page=SimpleNamespace(app=SimpleNamespace(pids=[42])))
    result = targets.resolve_bound(bound, 0)
    assert result.status == "not_responding"
    assert "not found" not in result.message.lower()


@pytest.mark.parametrize("reason", ["queueWait", "workTimeout", "earlierWorkRunning", None])
def test_check_asks_the_inspector_when_windows_does_not_flag_the_hang(
    monkeypatch: pytest.MonkeyPatch,
    reason: str | None,
) -> None:
    from wintestkit.errors import InspectorError
    from wintestkit.inspector import probe
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "top_level_windows", lambda pids: [123])
    monkeypatch.setattr(win32, "is_hung_window", lambda hwnd: False)
    monkeypatch.setattr(probe, "current_identity", lambda pid: pid)
    calls: list[int] = []

    def roots(**kwargs: Any) -> None:
        calls.append(1)
        error = InspectorError("dispatcher busy", code="timeout")
        error.details = {"reason": reason} if reason else {}
        raise error

    client = SimpleNamespace(roots=roots)
    registry = SimpleNamespace(get=lambda identity: client if identity == 42 else None)
    monkeypatch.setattr(targets.runtime, "inspector_sessions", lambda: registry)

    def fail(timeout: float) -> None:
        raise ElementNotFoundError(Diagnostic("not_found", "missing", "Button", "Demo", 0))

    app = SimpleNamespace(pids=[42])
    bound = SimpleNamespace(resolve=fail, page=SimpleNamespace(app=app))
    assert targets.resolve_bound(bound, 0).status == "not_responding"
    assert targets.resolve_bound(bound, 0).status == "not_responding"
    assert calls == [1]  # one probe answers for the whole page check


def test_check_keeps_not_found_when_the_inspector_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from wintestkit.inspector import probe
    from wintestkit.uia import win32

    monkeypatch.setattr(win32, "top_level_windows", lambda pids: [123])
    monkeypatch.setattr(win32, "is_hung_window", lambda hwnd: False)
    monkeypatch.setattr(probe, "current_identity", lambda pid: pid)
    node = SimpleNamespace(object_ref=SimpleNamespace(object_id="o1"))
    # The probe's handles are owned by the page the client parsed, and go back when it is dropped.
    client = SimpleNamespace(roots=lambda **kwargs: SimpleNamespace(items=(node,)))
    monkeypatch.setattr(
        targets.runtime, "inspector_sessions", lambda: SimpleNamespace(get=lambda i: client)
    )

    def fail(timeout: float) -> None:
        raise ElementNotFoundError(Diagnostic("not_found", "missing", "Button", "Demo", 0))

    bound = SimpleNamespace(resolve=fail, page=SimpleNamespace(app=SimpleNamespace(pids=[42])))
    assert targets.resolve_bound(bound, 0).status == "not_found"


@pytest.mark.parametrize(("timeout", "expected"), [(0, True), (1, False)])
def test_page_missing_scope_cache_only_for_immediate_checks(
    project: tuple[ModuleLoader, Path],
    monkeypatch: pytest.MonkeyPatch,
    timeout: int,
    expected: bool,
) -> None:
    from contextlib import contextmanager

    from wintestkit.engine import resolve

    active = []

    @contextmanager
    def cache():
        active.append(True)
        yield
        active.pop()

    monkeypatch.setattr(resolve, "shared_missing_scopes", cache)

    def check(*args: Any) -> list[Any]:
        assert bool(active) is expected
        return []

    monkeypatch.setattr(targets, "_check_page", check)
    loader, file = project
    targets.check_page(SimpleNamespace(), loader, file, timeout=timeout)


def test_page_check_counts_unindexed_matches(project, monkeypatch):
    from wintestkit.engine import resolve as resolver

    loader, file = project
    file.write_text(
        SOURCE.replace("Element('Name', 'OK')", "Element('Name', 'OK', index=0)"), encoding="utf-8"
    )
    element = FakeElement("Button", "OK")
    monkeypatch.setattr(model.BoundElement, "resolve", lambda *args: element)
    monkeypatch.setattr(model.BoundWindow, "resolve", lambda *args: element)
    monkeypatch.setattr(model, "_scope", lambda page: None)
    monkeypatch.setattr(resolver, "resolve_all", lambda scope, locator: [element] * 3)
    results = targets.check_page(SimpleNamespace(), loader, file, "Main")
    result = next(item for item in results if item.qualname == "Main.ok")
    assert result.status == "found"
    assert result.match_count == 3
    assert result.to_dict()["matchCount"] == 3


def test_presence_anchor_prefers_the_closest_declaration() -> None:
    from wintestkit import Element, Elements, Page, Window

    class Box(Page):
        root = Element("Name", "Box")
        inside = Element("Name", "Inside")

    class Loose(Page):
        inside = Element("Name", "Inside")

    class Base(Page):
        window = Window("Name", "Demo")
        nav = Box()
        heading = Element("Name", "Heading")

    class Narrow(Base):
        pass

    class Mounted(Base):
        rows = Elements("Name", "Row")
        loose = Loose()
        side = Box()

    class Removed(Base):
        heading = None

    class Listing(Page):
        window = Window("Name", "Dialog")
        rows = Elements("Name", "Row")

    anchors = {
        page.__name__: targets.presence_anchor(page)
        for page in (Box, Base, Narrow, Mounted, Removed, Listing)
    }
    assert anchors == {
        "Box": "root",
        "Base": "heading",
        "Narrow": "heading",
        "Mounted": "side",
        "Removed": "nav",
        "Listing": None,
    }


def test_page_presence_looks_for_the_window_then_the_anchor(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    on_screen = {"OK", "Button"}

    def element(self: Any) -> FakeElement:
        name = getattr(self.locator.name, "value", self.locator.name) or ""
        if name not in on_screen:
            raise ElementNotFoundError(Diagnostic("not_found", "missing", "Button", "Demo", 0))
        return FakeElement("Button", name)

    def window(self: Any) -> FakeElement:
        if "Demo" not in on_screen:
            raise ElementNotFoundError(Diagnostic("not_found", "missing", "Window", "", 0))
        return FakeElement("Window", "Demo")

    monkeypatch.setattr(model.BoundControl, "resolve_once", element)
    monkeypatch.setattr(model.BoundWindow, "resolve_once", window)
    app: Any = SimpleNamespace()
    pages = [(file, "Main"), (file, "Child"), (file, "Bare"), (file, "Nope")]
    statuses = lambda: [  # noqa: E731
        (result.status, result.anchor) for result in targets.page_presence(app, loader, pages)
    ]
    on_screen |= {"Demo"}
    assert statuses() == [
        ("present", "ok"),
        ("absent", "extra"),
        ("present", "button"),
        ("error", None),
    ]
    on_screen.clear()
    assert [status for status, _ in statuses()] == ["absent", "absent", "absent", "error"]
    asked: list[int] = []
    stop = lambda: asked.append(1) or len(asked) > 2  # noqa: E731
    assert [r.page for r in targets.page_presence(app, loader, pages, stop)] == ["Main", "Child"]
    result = targets.page_presence(app, loader, [(file, "Main")])[0].to_dict()
    assert result.keys() == {"file", "page", "status", "durationMs", "anchor"}
    assert result["file"] == file.as_posix()


def test_page_presence_does_not_explain_what_is_missing(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    quiet: list[bool] = []

    def missing(self: Any) -> FakeElement:
        quiet.append(diagnostics_are_quiet())
        raise ElementNotFoundError(Diagnostic("not_found", "missing", "Button", "Demo", 0))

    monkeypatch.setattr(model.BoundControl, "resolve_once", missing)
    monkeypatch.setattr(
        model.BoundWindow, "resolve_once", lambda self: FakeElement("Window", "Demo")
    )
    app: Any = SimpleNamespace()
    assert [r.status for r in targets.page_presence(app, loader, [(file, "Main")])] == ["absent"]
    assert quiet == [True]


SHARED_WINDOW_SOURCE = (
    "from wintestkit import Page, Window, Element, Elements\n"
    "class Windows:\n"
    "    POPUP = Window('Name', 'Popup')\n"
    "class Main(Page):\n"
    "    window = Window('Name', 'Demo')\n"
    "    home = Element('Name', 'Home')\n"
    "class Table(Page):\n"
    "    window = Main.window\n"
    "    def cell(self, row): ...\n"
    "class Orders(Table):\n"
    "    panel = Element('Name', 'Orders')\n"
    "class Narrow(Table):\n"
    "    pass\n"
    "class Rows(Page):\n"
    "    window = Main.window\n"
    "    rows = Elements('Name', 'Row')\n"
    "class Helper(Page):\n"
    "    pass\n"
    "class Shell(Page):\n"
    "    window = Window('Name', 'Demo')\n"
    "class Again(Shell):\n"
    "    window = Shell.window\n"
    "class Popup(Page):\n"
    "    window = Windows.POPUP\n"
)


@pytest.mark.parametrize("ambiguous", [False, True])
def test_page_presence_needs_more_than_a_shared_window(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch, ambiguous: bool
) -> None:
    """A base class that borrows a page's window is not open just because that window is."""
    loader, file = project
    file.write_text(SHARED_WINDOW_SOURCE, encoding="utf-8")
    window_open = True

    def window(self: Any) -> FakeElement:
        if not window_open:
            raise ElementNotFoundError(Diagnostic("not_found", "missing", "Window", "", 0))
        if ambiguous:
            raise AmbiguousElementError(Diagnostic("ambiguous", "two", "Window", "", 2))
        return FakeElement("Window", "Demo")

    def element(self: Any) -> FakeElement:
        raise ElementNotFoundError(Diagnostic("not_found", "missing", "Pane", "Demo", 0))

    monkeypatch.setattr(model.BoundWindow, "resolve_once", window)
    monkeypatch.setattr(model.BoundControl, "resolve_once", element)
    app: Any = SimpleNamespace()

    def check(*names: str) -> dict[str, targets.PresenceResult]:
        found = targets.page_presence(app, loader, [(file, name) for name in names])
        return {result.page: result for result in found}

    shared = check("Table", "Narrow", "Rows", "Helper")
    assert {name: result.status for name, result in shared.items()} == dict.fromkeys(
        ("Table", "Narrow", "Rows", "Helper"), "error"
    )
    for name in ("Table", "Narrow", "Rows"):
        assert "its window belongs to Main" in (shared[name].message or "")
    assert "it declares no window" in (shared["Helper"].message or "")
    # A window of its own still says that a page without elements is open.
    own = check("Shell", "Again", "Popup")
    assert {name: result.status for name, result in own.items()} == dict.fromkeys(
        ("Shell", "Again", "Popup"), "present"
    )
    if not ambiguous:
        assert check("Orders")["Orders"].status == "absent"
    window_open = False
    closed = check("Table", "Narrow", "Rows", "Helper", "Shell", "Popup")
    assert {result.status for result in closed.values()} == {"absent"}


def test_page_presence_reports_a_busy_app(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from wintestkit.errors import InspectorError

    loader, file = project

    def busy(self: Any) -> None:
        raise InspectorError("busy", code="busy")

    monkeypatch.setattr(model.BoundWindow, "resolve_once", busy)
    result = targets.page_presence(SimpleNamespace(), loader, [(file, "Main")])[0]
    assert result.status == "not_responding" and result.message


def test_a_page_is_open_when_its_window_and_anchor_are_there(
    project: tuple[ModuleLoader, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    loader, file = project
    outcome: dict[str, Any] = {}

    def answer(kind: str) -> Any:
        def resolve_once(self: Any) -> FakeElement:
            if kind in outcome:
                raise outcome[kind]
            return FakeElement("Window")

        return resolve_once

    monkeypatch.setattr(model.BoundWindow, "resolve_once", answer("window"))
    monkeypatch.setattr(model.BoundControl, "resolve_once", answer("element"))
    page = loader.pages_in(file)["Main"]
    app: Any = SimpleNamespace()
    missing = ElementNotFoundError(Diagnostic("not_found", "missing", "Button", "Demo", 0))
    assert targets.is_open(app, page, "ok")
    assert targets.is_open(app, page, "many")
    outcome["element"] = missing
    assert not targets.is_open(app, page, "ok")
    assert targets.is_open(app, page, None)
    outcome["element"] = AmbiguousElementError(Diagnostic("ambiguous", "two", "Button", "", 2))
    assert targets.is_open(app, page, "ok")
    outcome["window"] = missing
    assert not targets.is_open(app, page, None)
