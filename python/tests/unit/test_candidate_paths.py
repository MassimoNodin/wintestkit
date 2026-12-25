"""Paths on ambiguous diagnostic candidates."""

from typing import Any

from fakes import FakeApp, FakeElement

from wintestkit.engine.diagnose import (
    Candidate,
    diagnose_ambiguous,
    diagnose_window,
    listing_matches,
)
from wintestkit.engine.locator import Locator, WindowLocator


def test_ambiguous_element_paths_and_failed_read() -> None:
    good = FakeElement("Button", "Go")
    broken = FakeElement("Button", "Go")
    panel = FakeElement("Group", "Actions", children=[good, broken])
    FakeElement("Window", "Example", children=[panel])

    def gone() -> Any:
        raise RuntimeError("gone")

    broken.parent = gone  # type: ignore[method-assign]
    locator = Locator(name="Go")
    diagnostic = diagnose_ambiguous([good, broken], locator, "window", locator)  # type: ignore[arg-type]
    assert (
        diagnostic.candidates[0].to_dict()["path"]
        == 'Window "Example" \u203a Group "Actions" \u203a Button "Go"'
    )
    assert diagnostic.candidates[1].info.name == "Go"
    assert "path" not in diagnostic.candidates[1].to_dict()


def test_ambiguous_window_paths() -> None:
    windows = [FakeElement("Window", "First"), FakeElement("Window", "Second")]
    diagnostic = diagnose_window(FakeApp(windows), WindowLocator(), windows)  # type: ignore[arg-type]
    assert [c.to_dict()["path"] for c in diagnostic.candidates] == [
        'Window "First"',
        'Window "Second"',
    ]


def test_candidate_path_serialization() -> None:
    info = FakeElement("Button", "Go").info()
    candidate = Candidate(info, 1, (), 'Window "Example" \u203a Button "Go"')
    assert Candidate.from_dict(candidate.to_dict()) == candidate
    assert candidate.to_dict()["path"] == candidate.path
    assert "path" not in Candidate(info, 1, ()).to_dict()


def test_paths_are_lazy_cached_and_share_budget(monkeypatch: Any) -> None:
    from wintestkit.engine import relocate

    first = FakeElement("Button", "First")
    second = FakeElement("Button", "Second")
    FakeElement("Window", "Example", children=[first, second])
    calls: list[str] = []
    parent = first.parent

    def counted() -> Any:
        calls.append("parent")
        return parent()

    first.parent = counted  # type: ignore[method-assign]
    now = [0.0]
    monkeypatch.setattr(relocate, "_clock", lambda: now[0])
    locator = Locator(control_type="Button")
    diagnostic = diagnose_ambiguous([first, second], locator, "window", locator)  # type: ignore[arg-type]
    assert not calls
    first_data = diagnostic.candidates[0].to_dict()
    assert first_data["path"]
    count = len(calls)
    assert diagnostic.candidates[0].to_dict() == first_data
    assert len(calls) == count
    now[0] = 3.0
    assert "path" not in diagnostic.candidates[1].to_dict()
    assert Candidate.from_dict(first_data).to_dict() == first_data


def test_the_comparison_can_list_more_than_the_first_matches() -> None:
    locator = Locator(name="Item")
    matches = [FakeElement("ListItem", "Item") for _ in range(8)]
    with listing_matches(100):
        listed = diagnose_ambiguous(matches, locator, "window", locator).to_dict()  # type: ignore[arg-type]
    assert len(listed["candidates"]) == 8
    short = diagnose_ambiguous(matches, locator, "window", locator).to_dict()  # type: ignore[arg-type]
    assert len(short["candidates"]) == 5
    assert short["matchCount"] == 8
