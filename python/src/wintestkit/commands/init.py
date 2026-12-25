"""Create a starter project while preserving existing user files."""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import tomllib
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path, PureWindowsPath
from typing import Any, cast

import yaml

from wintestkit.commands import common
from wintestkit.config import ensure_local_ignores, load_config
from wintestkit.errors import ConfigError


def add_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "init",
        help="create a WinTestKit project",
        description=(
            "Create the settings, a starter page, flow and test, and the skill for coding "
            "agents. Files that exist are kept."
        ),
    )
    parser.add_argument(
        "directory", nargs="?", metavar="DIR", help="folder of the project (default: this one)"
    )
    parser.add_argument("--agents-md", action="store_true", help="add a skill pointer to AGENTS.md")
    parser.add_argument("--app", metavar="PATH", help="the .exe of the application to test")
    parser.add_argument("--args", default="", metavar="ARGS", help="application launch arguments")
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace starter Python files and the agent skill; update the marked AGENTS.md block",
    )
    parser.set_defaults(handler=run)


def _template(name: str) -> str:
    return files("wintestkit.scaffold").joinpath(name).read_text(encoding="utf-8")


def skill_files(source: Traversable | None = None, prefix: str = "") -> dict[str, str]:
    """The packaged agent skill as ``{relative path: text}`` (written to ``.claude/skills``)."""
    folder = source or files("wintestkit.scaffold").joinpath("skills", "wintestkit-tests")
    found: dict[str, str] = {}
    for entry in sorted(folder.iterdir(), key=lambda item: item.name):
        if entry.is_dir():
            if entry.name != "__pycache__":
                found.update(skill_files(entry, f"{prefix}{entry.name}/"))
        else:
            found[prefix + entry.name] = entry.read_text(encoding="utf-8")
    return found


# Starters that earlier versions wrote when the app wasn't known yet. Their test could only fail,
# also after an app was chosen, so a copy nobody has edited is replaced.
_UNUSABLE_STARTERS = {
    "972eb18c99fce82262e10e2606876cfcf78fc4773446cfc0612c2c957fcbef66",
    "41e0d0342f71ef397b7613904a426c1ab36d0717cd23ff363c953acf7671f764",
}


def _unusable_starter(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="replace")
    return hashlib.sha256(text.encode()).hexdigest() in _UNUSABLE_STARTERS


def _write(path: Path, text: str, *, force: bool) -> None:
    exists = path.exists()
    if exists and not force and not _unusable_starter(path):
        print(f"Skipped existing {path.name}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"{'Updated' if exists else 'Created'} {path}")


def _save_app(path: Path, block: str) -> None:
    """Add the application to the local settings, unless they already name one."""
    settings: Any = yaml.safe_load(block)
    if not path.exists():
        _write(path, f"{_LOCAL_HEADER}{block}", force=False)
        return
    text = path.read_text(encoding="utf-8")
    by_hand = f"Set the application in {path.name} yourself:\n{block}"
    try:
        saved: Any = yaml.safe_load(text) or {}
    except yaml.YAMLError as error:
        raise common.CommandError(
            f"{path.name} has a syntax error, so wtk init cannot update it. "
            "Fix the file and run it again.",
            common.EXIT_USAGE,
        ) from error
    if isinstance(saved, dict) and "app" in saved:
        app: Any = cast(dict[str, Any], saved)["app"]
        current: Any = cast(dict[str, Any], app).get("path") if isinstance(app, dict) else None
        if current == settings["app"]["path"]:
            print(f"Skipped existing {path.name}")
        else:
            kept = f"its application ({current})" if current else "its app settings"
            print(f"{path.name} keeps {kept}. To change it, edit app.path in that file.")
        return
    kept_lines = [line for line in text.splitlines() if line.strip() != "{}"]
    updated = "\n".join([*kept_lines, block])
    try:
        valid = yaml.safe_load(updated) == {**saved, **settings}
    except (TypeError, yaml.YAMLError):
        valid = False
    if not valid:
        raise common.CommandError(
            f"wtk init cannot add the application to {path.name}. {by_hand}", common.EXIT_USAGE
        )
    path.write_text(updated, encoding="utf-8")
    print(f"Updated {path}")


_AGENTS_START = "<!-- wintestkit:begin -->"
_AGENTS_END = "<!-- wintestkit:end -->"
_AGENTS_BLOCK = (
    f"{_AGENTS_START}\n"
    "For WinTestKit tests, follow `.claude/skills/wintestkit-tests/SKILL.md` and the "
    "[coding agents guide](https://github.com/MassimoNodin/wintestkit/blob/master/docs/guide/coding-agents.md).\n"
    f"{_AGENTS_END}"
)


def _write_agents_pointer(path: Path, *, force: bool) -> None:
    original = path.read_bytes() if path.exists() else b""
    start, end = _AGENTS_START.encode(), _AGENTS_END.encode()
    newline = b"\r\n" if b"\r\n" in original else b"\n"
    block = _AGENTS_BLOCK.encode().replace(b"\n", newline)
    if start in original or end in original:
        if not force or original.count(start) != 1 or original.count(end) != 1:
            return
        first, last = original.index(start), original.index(end)
        if last < first:
            return
        updated = original[:first] + block + original[last + len(end) :]
    else:
        separator = (
            b"" if not original else (newline if original.endswith(newline) else newline * 2)
        )
        updated = original + separator + block + newline
    if updated != original:
        path.write_bytes(updated)
        print(f"Updated {path}" if original else f"Created {path}")


_LOCAL_HEADER = "# Machine-specific settings. Do not commit this file.\n"


def _starter_process(root: Path, app_path: Path | None) -> str:
    """The process name the starter page targets: the configured app, else the ``--app`` file.

    Returns an empty string when no usable ``.exe`` name is known.
    """
    try:
        configured = load_config(root).app
    except ConfigError:
        configured = None
    path = configured.path if configured and configured.path else app_path
    process = (
        configured.process
        if configured and configured.process
        else (PureWindowsPath(str(path)).name if path else "")
    )
    return process if process.lower().endswith(".exe") and len(process) > len(".exe") else ""


def _app_problem(root: Path, app: Path) -> str:
    """What is wrong with the path given to ``--app``; it is saved all the same."""
    target = app if app.is_absolute() else root / app
    if not target.exists():
        return f"{app} doesn't exist on this PC yet. Check the path."
    if target.is_dir():
        return f"{app} is a folder. Set app.path to the application's .exe file in it."
    if target.suffix.lower() != ".exe":
        return f"{app} isn't an .exe file. Check the path."
    return ""


def run(args: argparse.Namespace) -> int:
    root = Path(args.directory or args.root or ".").resolve()
    config_path = root / "pyproject.toml"
    config_exists = config_path.exists()
    original = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    try:
        config = tomllib.loads(original)
    except tomllib.TOMLDecodeError as error:
        raise common.CommandError(
            "pyproject.toml has a syntax error, so wtk init cannot update it. "
            "Fix the file and run it again.",
            common.EXIT_USAGE,
        ) from error
    if args.args and not args.app:
        raise common.CommandError(
            "--args needs an application. Add --app with the application path.", common.EXIT_USAGE
        )
    app_path = Path(args.app) if args.app else None
    additions: list[str] = []
    tool_value: object = config.get("tool", {})
    tool = cast(dict[str, Any], tool_value)
    if not isinstance(tool_value, dict) or any(
        not isinstance(tool.get(section, {}), dict) for section in ("pytest", "wintestkit")
    ):
        raise common.CommandError(
            "pyproject.toml has invalid project settings. "
            "Fix the tool, tool.pytest and tool.wintestkit tables.",
            common.EXIT_USAGE,
        )
    if "ini_options" not in tool.get("pytest", {}):
        additions.append(_template("pytest.toml.tmpl"))
    if additions:
        combined = original + ("\n" if original and not original.endswith("\n") else "")
        combined += "\n".join(additions)
        try:
            tomllib.loads(combined)
        except tomllib.TOMLDecodeError as error:
            raise common.CommandError(
                "wtk init cannot update pyproject.toml. "
                "Check the project settings and run it again.",
                common.EXIT_USAGE,
            ) from error
        root.mkdir(parents=True, exist_ok=True)
        config_path.write_text(combined, encoding="utf-8")
        print(f"{'Updated' if config_exists else 'Created'} {config_path}")
    else:
        print("Skipped existing pyproject.toml configuration")
    process = _starter_process(root, app_path)
    # Without a process the locator takes the window of whichever app is configured, so the
    # starter also works when the app is chosen later.
    page = _template("main.py.tmpl").replace(
        "__PROCESS__", f"process={json.dumps(process, ensure_ascii=False)}, " if process else ""
    )
    for relative, content in {
        "pages/__init__.py": "",
        "pages/main.py": page,
        "flows/__init__.py": "",
        "flows/main.py": _template("flow_main.py.tmpl"),
        "tests/__init__.py": "",
        "tests/test_smoke.py": _template("test_smoke.py.tmpl"),
    }.items():
        _write(root / relative, content, force=args.force)
    for relative, text in skill_files().items():
        _write(root / ".claude/skills/wintestkit-tests" / relative, text, force=args.force)
    if args.agents_md:
        _write_agents_pointer(root / "AGENTS.md", force=args.force)
    ignore_path = root / ".gitignore"
    old_ignore = ignore_path.read_bytes() if ignore_path.exists() else None
    ensure_local_ignores(root)
    if ignore_path.read_bytes() != old_ignore:
        print(f"{'Updated' if old_ignore is not None else 'Created'} {ignore_path}")
    _write(
        root / "wintestkit.yaml",
        "# Shared project settings. Machine paths belong in wintestkit.local.yaml.\n"
        "# Launch or attach for each test.\nlaunch: per-test\n"
        "# Default wait timeout in seconds.\ntimeout: 10\n"
        "# Choose the backend automatically.\nbackend: auto\n",
        force=False,
    )
    local_path = root / "wintestkit.local.yaml"
    if app_path:
        block = "app:\n  path: " + json.dumps(app_path.as_posix(), ensure_ascii=False) + "\n"
        if args.args:
            launch_args = [part.strip('"') for part in shlex.split(args.args, posix=False)]
            block += "  args: " + json.dumps(launch_args, ensure_ascii=False) + "\n"
        _save_app(local_path, block)
    elif "wintestkit" not in tool:
        _write(local_path, f"{_LOCAL_HEADER}{{}}\n", force=False)
    if app_path:
        problem = _app_problem(root, app_path)
        if problem:
            print(f"\n{problem}")
    if process or app_path:
        print("\nNext: run wtk doctor and wtk run from the project directory.")
    else:
        print("\nNext: select your app: run wtk init --app PATH here, or set app.path in")
        print("wintestkit.local.yaml. Then run wtk doctor and wtk run from the project directory.")
    print("AI coding tools find the wintestkit-tests skill in .claude/skills/wintestkit-tests.")
    return common.EXIT_OK
