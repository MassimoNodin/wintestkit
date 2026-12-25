"""The messages that the guides and the agent skill show are the ones WinTestKit prints.

Readers search the docs for the text on their screen, so they never find an old wording. ``said``
makes every documented failure happen, in a small project with a fake application. Compared are:

- ``text`` blocks that show a message, with the whole message;
- messages in the running text, in backticks (in the skill's description: in quotes), and what a
  ``python`` sample compares with ``str(error.value)``: they must be part of a message.

``…``, ``...`` and ``<element>`` stand for anything. When a message changes, the failure names each
file and line to update, with the new text. For a message that the docs didn't show before, make
its failure happen in ``said``.
"""

from __future__ import annotations

import ast
import difflib
import re
from collections.abc import Callable
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from fakes import FakeApp, FakeElement

from wintestkit import runtime
from wintestkit.config import load_config
from wintestkit.engine import actions, query, waits
from wintestkit.errors import WtkError
from wintestkit.targets import ModuleLoader, Target
from wintestkit.uia import patterns

REPO = Path(__file__).resolve().parents[3]
SKILL = REPO / "skills" / "wintestkit-tests"
PAGES = sorted(
    [
        REPO / "README.md",
        REPO / "python" / "README.md",
        *(REPO / "docs" / "guide").glob("*.md"),
        *(REPO / "docs" / "features").glob("*.md"),
        *SKILL.rglob("*.md"),
    ]
)
FENCE = re.compile(r"^( *)```(\w*)\n(.*?)^ *```", re.MULTILINE | re.DOTALL)
QUOTE = re.compile(r"`([^`\n]+(?:\n[^`\n]+)?)`")
#: What tells that a text is a message about an element or a setting, in the old or a new wording.
MESSAGE = re.compile(
    r"Couldn't (find|click)|No element matches|elements? match|matches (\d+|several) elements"
    r"|found in (another|the same) window|the component root .* was found|is declared as \w+ but"
    r"|matched the wrong kind|(isn't|is) (enabled|disabled|visible|hidden)\b.*(after|;)"
    r"|stayed hidden|has no visible area|^The settings have|: \w+ is an unknown setting"
)

#: The project the failures happen in, laid out as the skill recommends.
PROJECT = {
    "wintestkit.yaml": "backend: uia\ntimeout: 5\n",
    "pages/__init__.py": "",
    "pages/components/__init__.py": "",
    "pages/components/address.py": """\
        from wintestkit import Element, Page, TextBox

        class AddressBox(Page):
            \"\"\"The address, on every window that has one.\"\"\"
            root = Element("AutomationId", "AddressBox")

            city = TextBox("AutomationId", "City")
            #: With the house number.
            street = TextBox("AutomationId", "Street")
        """,
    "pages/home.py": """\
        from pages.components.address import AddressBox
        from wintestkit import ComboBox, Element, Page, Window


        class Home(Page):
            \"\"\"The customer that is selected.\"\"\"
            window = Window("Name", "Customer")

            save_order = Element(["ControlType", "Name"], ["Button", "Save Order"])
            ok = Element(["ControlType", "Name"], ["Button", "OK"])
            save = Element("AutomationId", "Save")
            address = AddressBox()
            country = ComboBox("AutomationId", "Country")
        """,
}
#: The page of the window that the address moves to.
DESTINATION = """\
from wintestkit import Page, Window


class EditCustomer(Page):
    window = Window("Name", "Edit Customer")
"""


def _message(act: Callable[[], object]) -> str:
    with pytest.raises((WtkError, ValueError)) as error:
        act()
    return str(error.value)


@pytest.fixture
def said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Each documented failure, made to happen: what WinTestKit says about it."""
    now = [100.0]

    def sleep(seconds: float) -> None:
        now[0] += max(seconds, 0.01)

    monkeypatch.setattr(waits, "_clock", lambda: now[0])
    monkeypatch.setattr(waits, "_sleep", sleep)
    monkeypatch.setattr(actions, "time", type("Time", (), {"monotonic": lambda: now[0]}))
    monkeypatch.setattr(query, "make_condition", lambda **props: props)
    monkeypatch.setattr(patterns, "has_pattern", lambda element, name: False)
    monkeypatch.chdir(tmp_path)
    for name, text in PROJECT.items():
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(dedent(text), encoding="utf-8")

    street = FakeElement("Edit", "Street", automation_id="Street")
    box = FakeElement("Group", "Address", automation_id="AddressBox", children=[street])
    edit = FakeElement("Window", "Edit Customer", class_name="Window", children=[box])
    save = FakeElement("Button", "Save", automation_id="Save")
    customer = FakeElement(
        "Window",
        "Customer",
        class_name="Window",
        children=[
            FakeElement("Button", "Save order"),
            FakeElement("Button", "OK", automation_id="OkButton"),
            FakeElement("Button", "OK", automation_id="SaveOk"),
            FakeElement("Edit", "Country", automation_id="Country", class_name="TextBox"),
            save,
        ],
    )
    app: Any = FakeApp([customer, edit], process_name="Orders.exe")
    messages: dict[str, str] = {}
    loader = ModuleLoader(load_config(tmp_path))
    try:
        with runtime.config_scope(load_config(tmp_path)):
            home: Any = loader.get_page(Target(tmp_path / "pages" / "home.py", "Home"))(app)
            messages["not found"] = _message(lambda: home.save_order.click(timeout=1))
            messages["ambiguous"] = _message(home.ok.click)
            messages["wrong type"] = _message(lambda: home.country.select("Italy"))
            messages["moved, no page for the window"] = _message(
                lambda: home.address.street.type("Main Street 1")
            )
            (tmp_path / "pages" / "customer.py").write_text(DESTINATION, encoding="utf-8")
            messages["moved"] = _message(lambda: home.address.street.type("Main Street 1"))
            other = FakeElement("Group", "Box", automation_id="Other", children=[street])
            customer.add(other)
            edit.children_list.clear()
            messages["other container"] = _message(
                lambda: home.address.street.type("Main Street 1")
            )
            save.is_enabled = False
            messages["disabled"] = _message(lambda: home.save.click(timeout=10))
        with actions.revealing(now[0] + 10):
            hidden = actions._hidden_error(save)
            messages["hidden"] = _message(lambda: actions._await_reveal(save, lambda: None, hidden))
        messages["no visible area"] = str(hidden)
        (tmp_path / "wintestkit.yaml").write_text(
            "actionability: exists\nbackend: uia\n", encoding="utf-8"
        )
        with runtime.config_scope(load_config(tmp_path)):
            messages["disabled, no waiting"] = _message(home.save.click)
            save.is_enabled, save.is_offscreen = True, True
            messages["hidden, no waiting"] = _message(home.save.click)
        (tmp_path / "wintestkit.local.yaml").write_text(
            "app:\n  path: orders.exe\nlaunch: sometimes\ntimeot: 5\n", encoding="utf-8"
        )
        messages["settings"] = _message(lambda: load_config(tmp_path))
    finally:
        loader._purge_project_modules()
    return messages


def _known(text: str) -> bool:
    return bool(MESSAGE.search(" ".join(text.split())))


def _pattern(text: str) -> re.Pattern[str]:
    parts = re.split(r"…|\.\.\.|<element>", text)
    return re.compile(".*?".join(map(re.escape, parts)), re.DOTALL)


def _as_shown(message: str, page: Path) -> str:
    """The skill writes the arrows and dashes of a message as plain ASCII."""
    if SKILL not in page.parents:
        return message
    return message.replace("→", "->").replace("\u203a", ">").replace("—", "-")


def _quotes(page: Path, text: str) -> list[tuple[int, str, bool]]:
    """Each message that ``page`` shows: its line, its text and whether that is all of it."""
    quotes: list[tuple[int, str, bool]] = []

    def add(position: int, quote: str, whole: bool) -> None:
        if _known(quote):
            quotes.append((text.count("\n", 0, position) + 1, quote, whole))

    for fence in FENCE.finditer(text):
        body = dedent(fence[3]).rstrip()
        if fence[2] == "text":
            add(fence.start(3), body, True)
        elif fence[2] == "python":
            for node in ast.walk(ast.parse(body)):
                if isinstance(node, ast.Compare) and "str(error.value)" in ast.unparse(node):
                    line = (
                        fence.start(3) + len("\n".join(fence[3].split("\n")[: node.lineno - 1])) + 1
                    )
                    for part in (node.left, *node.comparators):
                        if isinstance(part, ast.Constant) and isinstance(part.value, str):
                            add(line, part.value, False)
    prose = FENCE.sub(lambda fence: re.sub(r"[^\n]", " ", fence[0]), text)
    for quote in QUOTE.finditer(prose):
        add(quote.start(1), " ".join(quote[1].split()), False)
    if description := re.search(r"^description: .*$", text, re.MULTILINE):
        for quote in re.finditer(r'"([^"]+)"', description[0]):
            add(description.start() + quote.start(1), quote[1], False)
    return quotes


def _outdated(page: Path, name: str, said: dict[str, str]) -> list[str]:
    """What to correct in ``page``: the file, the line, what it says and what WinTestKit says."""
    messages = [_as_shown(message, page) for message in said.values()]
    problems: list[str] = []
    for line, quote, whole in _quotes(page, page.read_text(encoding="utf-8")):
        pattern = _pattern(quote)
        if any(pattern.fullmatch(m) if whole else pattern.search(m) for m in messages):
            continue
        lines = quote.splitlines()
        nearest = max(
            messages, key=lambda m: difflib.SequenceMatcher(None, quote, m, autojunk=False).ratio()
        )
        wrong = [
            (line + index, shown)
            for index, shown in enumerate(lines)
            if not any(_pattern(shown).fullmatch(real) for real in nearest.splitlines())
        ]
        for at, shown in (wrong if whole else [(line, quote)]) or [(line, lines[0])]:
            problems.append(f"{name}:{at} is out of date: {shown.strip()}")
        now = nearest if whole else nearest.splitlines()[0]
        problems.append(
            "  WinTestKit now says:\n" + "\n".join(f"    {n}" for n in now.splitlines())
        )
    return problems


def test_the_docs_show_the_messages_that_wintestkit_prints(said: dict[str, str]) -> None:
    problems = [
        problem
        for page in PAGES
        for problem in _outdated(page, page.relative_to(REPO).as_posix(), said)
    ]
    assert not problems, "\n" + "\n".join(problems)


def test_the_documented_failures_are_found(said: dict[str, str]) -> None:
    """The comparison above is worth nothing when it finds no messages in the docs."""
    shown = {
        page.name: len(_quotes(page, page.read_text(encoding="utf-8")))
        for page in PAGES
        if _quotes(page, page.read_text(encoding="utf-8"))
    }
    assert {"troubleshooting.md", "locators-for-wpf.md", "suite-upkeep.md"} <= set(shown)
    assert {"SKILL.md", "fixing-breakages.md", "actions-and-assertions.md"} <= set(shown)


def test_an_outdated_message_is_named_by_file_and_line(
    said: dict[str, str], tmp_path: Path
) -> None:
    page = tmp_path / "guide.md"
    first, *rest = said["moved"].splitlines()
    page.write_text(
        "\n".join(
            [
                "# A guide",
                "",
                "```text",
                "No element matches Edit#Street in Window (waited 5.0s)",
                *rest,
                "```",
                "",
                "`2 elements match … add within=` and `matches 2 elements` are messages; `match` isn't.",
                "",
                "  ```text",
                f"  {first}",
                "  …",
                "  ```",
            ]
        ),
        encoding="utf-8",
    )
    problems = "\n".join(_outdated(page, "guide.md", said))
    assert re.findall(r"^guide\.md:(\d+) is out of date: (.*)$", problems, re.MULTILINE) == [
        ("4", "No element matches Edit#Street in Window (waited 5.0s)"),
        (str(4 + len(rest) + 3), "2 elements match … add within="),
    ]
    assert f"    {first}" in problems
