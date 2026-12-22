"""Cost contracts for object-tree resolution, using the in-memory agent fake."""

from __future__ import annotations

from typing import Any

import pytest
from object_tree_fake import FakeApp, Node

from wintestkit import runtime
from wintestkit.backends import WpfElement
from wintestkit.backends import element as backend_element
from wintestkit.engine import diagnose, resolve
from wintestkit.errors import ElementNotFoundError, UIAError
from wintestkit.finders import find_child, from_label


class Costs:
    def __init__(self, monkeypatch: Any) -> None:
        self.walks = 0
        self.hosting = 0
        self.info = 0
        walk = resolve._walk
        hosting = resolve._hosting_window
        info = WpfElement.info

        def count_walk(*args: Any, **kwargs: Any) -> Any:
            self.walks += 1
            return walk(*args, **kwargs)

        def count_hosting(*args: Any, **kwargs: Any) -> Any:
            self.hosting += 1
            return hosting(*args, **kwargs)

        def count_info(*args: Any, **kwargs: Any) -> Any:
            self.info += 1
            return info(*args, **kwargs)

        def unexpected(*args: Any, **kwargs: Any) -> Any:
            pytest.fail("unexpected UIA descendant search or runtime-id mapping")

        monkeypatch.setattr(resolve, "_walk", count_walk)
        monkeypatch.setattr(resolve, "_hosting_window", count_hosting)
        monkeypatch.setattr(WpfElement, "info", count_info)
        monkeypatch.setattr(diagnose, "relaxed_descendants", unexpected)
        monkeypatch.setattr(backend_element, "map_runtime_ids", unexpected)


def chain_label(*, missing: bool = False, title: str = "Main*") -> str:
    steps = [f'WPFObject("HwndSource: MainView", "{title}")', 'WPFObject("MainView", "Main*")']
    steps += [f'WPFObject("{"missing" if missing and i == 17 else f"g{i}"}")' for i in range(1, 35)]
    steps.append('WPFObject("target")')
    return ".".join(steps)


def chain_fake(monkeypatch: Any) -> tuple[FakeApp, Node, Costs]:
    target = Node("Button", "Save", "target")
    node = target
    for i in range(34, 0, -1):
        node = Node("Grid", "", f"g{i}", node)
    fake = FakeApp(monkeypatch, Node("MainView", "Main", "", node))
    return fake, target, Costs(monkeypatch)


def root_of(fake: FakeApp) -> Any:
    return fake.app.wpf_object("HwndSource: MainView", "Main*").wpf_object("MainView", "Main*")


def test_long_chain_success_cost(monkeypatch: Any) -> None:
    fake, target, costs = chain_fake(monkeypatch)
    assert fake.inspector.node_of(from_label(fake.app, chain_label()).resolve_once()) is target
    assert (costs.walks, costs.hosting, costs.info) == (1, 0, 0)
    # The window node is resolved locally; each of the other 36 steps sends one query.
    assert len(fake.queries) == 36


def test_long_chain_failure_cost(monkeypatch: Any) -> None:
    fake, _, costs = chain_fake(monkeypatch)
    with pytest.raises(ElementNotFoundError) as raised:
        from_label(fake.app, chain_label(missing=True)).resolve_once()
    assert 'WPFObject("missing")' in str(raised.value)
    assert "g17" in str(raised.value)
    assert (costs.walks, costs.hosting) == (1, 0)
    assert len(fake.queries) == 19


def test_window_title_mismatch_cost(monkeypatch: Any) -> None:
    fake, _, costs = chain_fake(monkeypatch)
    with pytest.raises(ElementNotFoundError):
        from_label(fake.app, chain_label(title="Other*")).resolve_once()
    assert costs.walks == 1
    assert len(fake.queries) == 0


@pytest.mark.parametrize(
    ("property_name", "typo", "expected"),
    [
        ("WPFControlName", "targt", "target"),
        ("WPFControlText", "Svae", "Save"),
    ],
)
def test_deep_find_child_miss_cost(
    monkeypatch: Any, property_name: str, typo: str, expected: str
) -> None:
    target = Node("Button", "Save", "target")
    fake = FakeApp(
        monkeypatch,
        Node("MainView", "Main", "", Node("Grid", "", "", Node("Grid", "", "", target))),
    )
    costs = Costs(monkeypatch)
    with pytest.raises(ElementNotFoundError) as raised:
        find_child(root_of(fake), property_name, typo, 5).resolve_once()
    assert costs.walks == 2
    assert len(fake.queries) == 5  # Two lookup attempts and one bounded diagnostic query.
    assert sum(query.allow_empty for query in fake.queries) == 1
    assert fake.queries[-1].depth == 5
    assert expected in raised.value.diagnostic.candidates[0].info.short()


def test_missing_cache_keeps_anchored_roots_separate(monkeypatch: Any) -> None:
    a = Node("Panel", "", "a")
    target = Node("Button", "Save", "target")
    b = Node("Panel", "", "b", target)
    fake = FakeApp(monkeypatch, Node("MainView", "Main", "", a, b))
    costs = Costs(monkeypatch)
    root_a = find_child(fake.app, "WPFControlName", "a", 5)
    root_b = find_child(fake.app, "WPFControlName", "b", 5)
    with resolve.shared_missing_scopes():
        with pytest.raises(ElementNotFoundError):
            root_a.wpf_object("target").resolve_once()
        first = len(fake.queries)
        assert fake.inspector.node_of(root_b.wpf_object("target").resolve_once()) is target
        before_repeat = len(fake.queries)
        with pytest.raises(ElementNotFoundError):
            root_a.wpf_object("target").resolve_once()
        assert len(fake.queries) - before_repeat == 2  # anchor and sibling listing
        assert fake.queries[-1].allow_empty  # the failed link itself was cached
    assert first > 1
    assert costs.walks == 3


def _missing_page(monkeypatch: Any, count: int) -> tuple[FakeApp, list[Any]]:
    boxes = [Node("TextBox", f"text {number}", f"box{number}") for number in range(30)]
    fake = FakeApp(monkeypatch, Node("MainView", "Main", "", *boxes))
    root = root_of(fake)
    return fake, [find_child(root, "WPFControlName", f"bxo{number}") for number in range(count)]


def test_elements_missing_from_one_window_are_compared_with_one_listing(monkeypatch: Any) -> None:
    fake, missing = _missing_page(monkeypatch, 8)
    reads: list[str] = []
    read = fake.inspector.read

    def counted(object_id: str, *args: Any, **options: Any) -> Any:
        reads.append(object_id)
        return read(object_id, *args, **options)

    monkeypatch.setattr(fake.inspector, "read", counted)
    with resolve.shared_missing_scopes():
        for element in missing:
            with pytest.raises(ElementNotFoundError) as raised:
                element.resolve_once()
            # Still explained with the closest elements, as a miss on its own is.
            assert len(raised.value.diagnostic.candidates) == diagnose.MAX_CANDIDATES
    assert sum(query.allow_empty for query in fake.queries) == 1
    assert len(reads) == len(set(reads)) == 30


def test_a_miss_nobody_asks_about_costs_its_own_search_only(monkeypatch: Any) -> None:
    fake, missing = _missing_page(monkeypatch, 1)
    everywhere = find_child(fake.app, "WPFControlName", "nowhere", 30)
    with diagnose.quiet_diagnostics():
        for element in (*missing, everywhere):
            with pytest.raises(ElementNotFoundError):
                element.resolve_once()
    assert not any(query.allow_empty for query in fake.queries)


class _Peer:
    """A UI Automation element that counts how often it is compared."""

    compared = 0

    def __init__(self, runtime_id: str, real: str = "") -> None:
        self._id, self._real = runtime_id, real or runtime_id

    @property
    def runtime_id(self) -> str:
        if self._id == "gone":
            raise UIAError("gone")
        return self._id

    def same_as(self, other: _Peer) -> bool:
        _Peer.compared += 1
        return self._real == other._real


def test_found_elements_are_told_apart_without_comparing_each_pair() -> None:
    _Peer.compared = 0
    distinct = resolve._Distinct()
    peers: list[Any] = [_Peer(f"42.{number}") for number in range(500)]
    assert all(map(distinct.add, peers))
    assert not any(map(distinct.add, [_Peer("42.7"), _Peer("42.499")]))
    assert _Peer.compared == 0
    # Without an id only a comparison can tell.
    unnamed: list[Any] = [_Peer("", "a"), _Peer("gone", "b")]
    assert all(map(distinct.add, unnamed))
    again: list[Any] = [_Peer("", "a"), _Peer("gone", "b"), _Peer("", "42.7"), _Peer("7", "a")]
    assert not any(map(distinct.add, again))


def test_indexed_miss_avoids_uia(monkeypatch: Any) -> None:
    fake = FakeApp(monkeypatch, Node("MainView", "Main", "", Node("Grid"), Node("Grid")))
    Costs(monkeypatch)
    with pytest.raises(ElementNotFoundError, match=r"(?i)(index|ordinal|5)"):
        root_of(fake).wpf_object("Grid", "", 5).resolve_once()


@pytest.fixture(autouse=True)
def reset_runtime() -> Any:
    yield
    runtime.reset()


def test_long_chain_failure_message_is_compact(monkeypatch: Any) -> None:
    fake, _, _ = chain_fake(monkeypatch)
    with pytest.raises(ElementNotFoundError) as raised:
        from_label(fake.app, chain_label(missing=True)).resolve_once()
    message = str(raised.value)
    assert len(message) < 2500
    assert message.count('WPFObject("missing")') <= 1
    assert 'in Window "Main" in Window "Main"' not in message


def test_app_missing_is_not_index_error(monkeypatch: Any) -> None:
    fake, _, _ = chain_fake(monkeypatch)
    with pytest.raises(ElementNotFoundError) as raised:
        find_child(fake.app, "WPFControlName", "missing", 30).resolve_once()
    assert raised.value.diagnostic.kind == "not_found"
    assert "named objects within 30 levels (first 200 at most)" in str(raised.value)
    assert "closest: Grid #g1" in str(raised.value)


@pytest.mark.parametrize(
    ("prop", "typo", "expected"),
    [
        ("WPFControlName", "OrdersGrd", "OrdersGrid"),
        ("WPFControlText", "Order summry", "Order summary"),
    ],
)
def test_app_miss_queries_named_candidates_at_requested_depth(
    monkeypatch: Any, prop: str, typo: str, expected: str
) -> None:
    target = Node("Grid", "Order summary", "OrdersGrid")
    node = target
    for _ in range(18):
        node = Node("Grid", "", "", node)
    fake = FakeApp(monkeypatch, Node("MainView", "Main", "", node))
    with pytest.raises(ElementNotFoundError) as raised:
        find_child(fake.app, prop, typo, 30).resolve_once()
    candidates = raised.value.diagnostic.candidates
    assert expected in candidates[0].info.short()
    assert all(
        c.info.automation_id if prop == "WPFControlName" else c.info.name for c in candidates
    )
    diagnostic_queries = [q for q in fake.queries if q.allow_empty]
    assert len(diagnostic_queries) == 1
    assert diagnostic_queries[0].depth == 30
