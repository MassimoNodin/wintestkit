"""Every code sample in the README, docs/guide and docs/features is verified (T8.3).

- In the README and docs/features, ``python`` blocks must compile, and their page classes must be
  accepted by WinTestKit.
- In docs/guide, ``python`` blocks must start with ``# <repo-relative path>`` and appear verbatim in that file
  (the examples project runs in the integration CI job), or start with ``# pseudo-code``.
- ``toml`` blocks must parse; a ``[tool.wintestkit]`` table must load with ``load_config``.
- ``wtk`` command lines in shell blocks must be accepted by the real argument parser.
"""

import ast
import re
import shlex
from pathlib import Path

import pytest

from wintestkit.cli import _split_passthrough, build_parser
from wintestkit.config import load_config

REPO = Path(__file__).resolve().parents[3]
GUIDE = sorted((REPO / "docs" / "guide").glob("*.md"))
FEATURES = sorted((REPO / "docs" / "features").glob("*.md"))
#: Pages whose samples are written to be read, without a header line.
INTRODUCTIONS = [REPO / "README.md", *FEATURES]
PAGES = [*INTRODUCTIONS, *GUIDE]
FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.MULTILINE | re.DOTALL)
WTK_COMMAND = re.compile(r"^(?:uv run )?wtk (.*)$")
SHELLS = {"powershell", "pwsh", "bat", "cmd", "shell", "sh"}


def _name(page: Path) -> str:
    return page.relative_to(REPO).as_posix()


def _blocks(pages: list[Path]) -> list[tuple[str, str, str]]:
    blocks: list[tuple[str, str, str]] = []
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for match in FENCE.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            blocks.append((f"{_name(page)}:{line}", match.group(1), match.group(2)))
    return blocks


BLOCKS = _blocks(PAGES)


def _ids(kind: str | set[str], pages: list[Path] | None = None) -> list[tuple[str, str]]:
    kinds = {kind} if isinstance(kind, str) else kind
    blocks = BLOCKS if pages is None else _blocks(pages)
    return [(where, body) for where, language, body in blocks if language in kinds]


def test_the_guide_has_samples() -> None:
    assert len(BLOCKS) > 20


def test_every_block_declares_a_language() -> None:
    assert [where for where, language, _ in BLOCKS if not language] == []


def test_python_samples_are_verified_excerpts() -> None:
    # Pseudo-code samples are skipped by design. The guide's python samples are all pseudo-code
    # today, so this loop checks the header rule for any future verified excerpt.
    for where, body in _ids("python", GUIDE):
        first, _, rest = body.partition("\n")
        if first.strip() == "# pseudo-code":
            continue
        assert first.startswith("# "), f"{where}: start with '# <path>' or '# pseudo-code'"
        source = REPO / first[2:].strip()
        assert source.is_file(), f"{where}: {source} does not exist"
        content = source.read_text(encoding="utf-8")
        assert rest in content, f"{where}: the sample is not an exact excerpt of {source}"


@pytest.mark.parametrize(
    ("where", "body"), _ids("python", INTRODUCTIONS), ids=lambda value: str(value)[:40]
)
def test_introduction_samples_are_accepted(where: str, body: str) -> None:
    tree = compile(body, where, "exec", ast.PyCF_ONLY_AST)
    assert isinstance(tree, ast.Module)
    compile(tree, where, "exec")
    # Defining a page validates its locators, without an application.
    tree.body = [
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef | ast.Import)
        or (isinstance(node, ast.ImportFrom) and (node.module or "").startswith("wintestkit"))
    ]
    exec(compile(tree, where, "exec"), {"__name__": "sample"})


@pytest.mark.parametrize(("where", "body"), _ids("toml"), ids=lambda value: str(value)[:40])
def test_toml_samples_load(where: str, body: str, tmp_path: Path) -> None:
    import tomllib

    data = tomllib.loads(body)
    if "wintestkit" in data.get("tool", {}):
        (tmp_path / "pyproject.toml").write_text(body, encoding="utf-8")
        assert load_config(tmp_path).found, where


def test_wtk_commands_parse() -> None:
    parser = build_parser()
    for where, body in _ids(SHELLS):
        for line in body.splitlines():
            match = WTK_COMMAND.match(line.strip())
            if not match:
                continue
            argv = shlex.split(match.group(1).split(" #")[0], posix=False)
            argv = [arg.strip('"') for arg in argv]
            try:
                parser.parse_args(_split_passthrough(argv)[0])
            except SystemExit as exc:
                if exc.code == 0:  # --version and --help
                    continue
                pytest.fail(f"{where}: `wtk {match.group(1)}` is rejected (exit {exc.code})")


def _anchor(heading: str) -> str:
    slug = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return slug.replace(" ", "-")


def test_relative_links_resolve() -> None:
    broken: list[str] = []
    for page in PAGES:
        text = FENCE.sub("", page.read_text(encoding="utf-8"))
        for target in re.findall(r"\]\(([^)\s]+)\)|<img src=\"([^\"]+)\"", text):
            target = target[0] or target[1]
            if re.match(r"[a-z]+:", target):
                continue
            path, _, anchor = target.partition("#")
            file = (page.parent / path).resolve() if path else page
            if not file.exists():
                broken.append(f"{_name(page)}: {target}")
            elif anchor and file.suffix == ".md":
                headings = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.MULTILINE)
                if anchor not in {_anchor(h) for h in headings}:
                    broken.append(f"{_name(page)}: {target}")
    assert broken == []


def test_every_feature_is_introduced() -> None:
    names = {page.name for page in FEATURES} - {"README.md"}
    assert names, "docs/features has no pages"
    for page, prefix in (
        (REPO / "README.md", "docs/features/"),
        (FEATURES[0].parent / "README.md", ""),
    ):
        linked = set(re.findall(rf"\]\({prefix}([\w-]+\.md)\)", page.read_text(encoding="utf-8")))
        assert names - linked == set(), f"{_name(page)} doesn't link to these feature pages"
