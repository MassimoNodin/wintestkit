"""Layered shared/local YAML, legacy TOML, environment and CLI configuration."""

from __future__ import annotations

import contextlib
import difflib
import json
import math
import os
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from wintestkit.errors import ConfigError

LaunchMode = Literal["per-test", "attach"]
InputMode = Literal["pattern", "mouse"]
Actionability = Literal["exists", "strict"]
ScreenshotMode = Literal["off", "on-failure", "every-step"]
ReplayMode = Literal["off", "on", "retain-on-failure"]

LAUNCH_MODES = ("per-test", "attach")
INPUT_MODES = ("pattern", "mouse")
ACTIONABILITY_MODES = ("exists", "strict")
SCREENSHOT_MODES = ("off", "on-failure", "every-step")

#: The settings that take one of a few words.
_CHOICES: dict[str, tuple[str, ...]] = {
    "launch": LAUNCH_MODES,
    "backend": ("uia", "auto"),
    "input_mode": INPUT_MODES,
    "actionability": ACTIONABILITY_MODES,
    "screenshots": SCREENSHOT_MODES,
    "replay": ("off", "on", "retain-on-failure"),
    "replay_scope": ("window", "desktop"),
    "inspector.attach": ("manual", "on-demand", "on-launch"),
}

LOCAL_IGNORE_PATTERNS = (
    "wintestkit.local.toml",
    "wintestkit.local.yaml",
    ".venv/",
    "__pycache__/",
    ".pytest_cache/",
    ".ruff_cache/",
    "wtk-report/",
    "wtk-results/",
)


def ensure_local_ignores(root: Path) -> None:
    """Append missing local file rules without replacing existing ignore rules."""
    path = root / ".gitignore"
    ignore = path.read_text(encoding="utf-8") if path.exists() else ""
    existing = set(ignore.splitlines())
    missing = [pattern for pattern in LOCAL_IGNORE_PATTERNS if pattern not in existing]
    if missing:
        separator = "\n" if ignore and not ignore.endswith("\n") else ""
        path.write_text(ignore + separator + "\n".join(missing) + "\n", encoding="utf-8")


OBJECT_PREVIEWS_IGNORE = "object-previews/"
_OBJECT_PREVIEWS_IGNORE_FORMS = {OBJECT_PREVIEWS_IGNORE, "/" + OBJECT_PREVIEWS_IGNORE}


def sync_object_previews_ignore(root: Path, share: bool) -> None:
    """Keep ``object-previews/`` out of Git unless the repository chose to share the captures.

    Only the exact line this adds is ever removed, so a rule the user wrote differently stays.
    Failing to edit ``.gitignore`` never matters to the caller.
    """
    path = root / ".gitignore"
    try:
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        lines = text.splitlines()
        if share:
            if OBJECT_PREVIEWS_IGNORE not in lines:
                return
            kept = [line for line in lines if line != OBJECT_PREVIEWS_IGNORE]
            path.write_text("".join(line + "\n" for line in kept), encoding="utf-8")
        elif not _OBJECT_PREVIEWS_IGNORE_FORMS.intersection(lines):
            separator = "\n" if text and not text.endswith("\n") else ""
            path.write_text(text + separator + OBJECT_PREVIEWS_IGNORE + "\n", encoding="utf-8")
    except OSError:
        return


_TOP_LEVEL_KEYS = {
    "launch",
    "timeout",
    "backend",
    "input_mode",
    "actionability",
    "screenshots",
    "screenshots_desktop",
    "report_dir",
    "highlight_actions",
    "highlight_color",
    "highlight_thickness",
    "slow_mo_ms",
    "python_paths",
    "property_aliases",
    "replay",
    "replay_fps",
    "replay_scope",
    "replay_color",
    "replay_max_frames",
    "replay_max_bytes",
    "object_previews",
    "object_previews_share",
}
_APP_KEYS = {
    "path",
    "args",
    "cwd",
    "env",
    "process",
    "startup_timeout",
    "close_timeout",
    "close_existing",
    "elevated",
    "webview_debug_port",
    "companions",
}
_INSPECTOR_KEYS = {
    "enabled",
    "attach",
    "attach_timeout",
    "request_timeout",
    "max_connections",
    "redact_names",
}

_ENV_VARS = {
    "WTK_APP_PATH": "app.path",
    "WTK_LAUNCH": "launch",
    "WTK_TIMEOUT": "timeout",
    "WTK_BACKEND": "backend",
    "WTK_INPUT_MODE": "input_mode",
    "WTK_ACTIONABILITY": "actionability",
    "WTK_SCREENSHOTS": "screenshots",
    "WTK_SCREENSHOTS_DESKTOP": "screenshots_desktop",
    "WTK_REPLAY": "replay",
    "WTK_REPLAY_FPS": "replay_fps",
    "WTK_REPLAY_SCOPE": "replay_scope",
    "WTK_REPLAY_MAX_FRAMES": "replay_max_frames",
    "WTK_REPLAY_MAX_BYTES": "replay_max_bytes",
    "WTK_OBJECT_PREVIEWS": "object_previews",
}


@dataclass(frozen=True)
class AppConfig:
    """How to start or find the application under test."""

    path: Path | None = None
    args: tuple[str, ...] = ()
    cwd: Path | None = None
    env: Mapping[str, str] = field(default_factory=lambda: {})
    process: str | None = None
    startup_timeout: float = 30.0
    close_timeout: float = 10.0
    close_existing: bool = False
    #: Start the application with administrator rights (see ``App.launch(elevated=True)``).
    elevated: bool = False
    #: Remote debugging port of the application's WebView2 content (see ``App.web_page``). Set,
    #: it also makes a launch enable that port; unset, a port can still be given per call.
    webview_debug_port: int | None = None
    #: Other programs that belong to the application, by exe name (``Helper.exe``): a window it
    #: opens from a separate exe, for example. The Spy shows and picks them with the application,
    #: and closing an application WinTestKit launched also closes the ones it started.
    companions: tuple[str, ...] = ()

    @property
    def process_name(self) -> str:
        """The exe name used to find the application's processes."""
        if self.process:
            return self.process
        if self.path is not None:
            return self.path.name
        raise ConfigError(
            "No application is configured. Set app.path or app.process in the project settings.",
            key="app.process",
        )


@dataclass(frozen=True)
class InspectorConfig:
    enabled: bool = True
    attach: Literal["manual", "on-demand", "on-launch"] = "on-launch"
    attach_timeout: float = 10.0
    request_timeout: float = 2.0
    max_connections: int = 4
    redact_names: tuple[str, ...] = ()
    writes_allow: tuple[str, ...] = ()


@dataclass(frozen=True)
class WtkConfig:
    """Resolved WinTestKit configuration."""

    root: Path
    found: bool
    app: AppConfig | None
    launch: LaunchMode
    timeout: float
    input_mode: InputMode
    actionability: Actionability
    screenshots: ScreenshotMode
    report_dir: Path
    highlight_actions: bool
    slow_mo_ms: int
    python_paths: tuple[Path, ...]
    property_aliases: Mapping[str, str] = field(default_factory=lambda: {})
    screenshots_desktop: bool = False
    replay: ReplayMode = "off"
    replay_fps: float = 15.0
    replay_scope: Literal["window", "desktop"] = "window"
    replay_color: str = "#0064C2"
    replay_max_frames: int = 3000
    replay_max_bytes: int = 104857600
    object_previews: bool = True
    object_previews_share: bool = False
    highlight_color: str = "#FF0000"
    highlight_thickness: int = 3
    inspector: InspectorConfig = field(default_factory=InspectorConfig)
    backend: Literal["uia", "auto"] = "auto"
    #: Where each setting that was given comes from: a file, an environment variable or an option.
    sources: Mapping[str, str] = field(default_factory=lambda: {}, compare=False, repr=False)
    #: Settings that were given in a place where they have no effect, one sentence each.
    ignored: tuple[str, ...] = field(default=(), compare=False, repr=False)

    def place(self, key: str) -> str:
        """Where to change ``key``, for a message: ``app.path in wintestkit.local.yaml``."""
        source = self.sources.get(key)
        if source is not None and "." not in source:  # WTK_APP_PATH or --wtk-app
            return source
        return setting_place(self.root, key, source)

    @property
    def no_app_message(self) -> str:
        """What to say when a command needs the application and none is configured."""
        return f"No application is configured. {choose_app_advice(self.root)}"


# -- project discovery ----------------------------------------------------------------------------


def _read_pyproject(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError:
        return None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError) as exc:
        raise ConfigError(_unreadable(path, exc)) from exc


def _wtk_table(data: Mapping[str, Any]) -> Mapping[str, Any] | None:
    tool = data.get("tool")
    if isinstance(tool, Mapping):
        table = cast("Mapping[str, Any]", tool).get("wintestkit")
        if isinstance(table, Mapping):
            return cast("Mapping[str, Any]", table)
    return None


def find_project_root(start: Path) -> Path | None:
    """Nearest ancestor with shared YAML or a legacy ``[tool.wintestkit]`` table."""
    start = start.resolve()
    for directory in (start, *start.parents):
        if (directory / "wintestkit.yaml").is_file():
            return directory
        data = _read_pyproject(directory / "pyproject.toml")
        if data is not None and _wtk_table(data) is not None:
            return directory
    return None


def has_settings(root: Path) -> bool:
    """Whether ``root`` itself holds WinTestKit settings of any kind."""
    names = ("wintestkit.yaml", "wintestkit.local.toml", "wintestkit.local.yaml")
    if any((root / name).is_file() for name in names):
        return True
    return _wtk_table(_read_pyproject(root / "pyproject.toml") or {}) is not None


# -- messages -------------------------------------------------------------------------------------


def _uses_only_toml(root: Path) -> bool:
    """Whether the project keeps its settings in ``pyproject.toml`` alone, the older place."""
    if any((root / name).is_file() for name in ("wintestkit.yaml", "wintestkit.local.yaml")):
        return False
    try:
        return _wtk_table(_read_pyproject(root / "pyproject.toml") or {}) is not None
    except ConfigError:
        return False


def setting_place(root: Path, key: str, source: str | None = None) -> str:
    """``key`` and the file it is in (``source``) or belongs in, worded for that file."""
    if source is None:
        source = "pyproject.toml" if _uses_only_toml(root) else "wintestkit.yaml"
    if source.endswith(".toml"):
        group, _, name = key.rpartition(".")
        table = ".".join(part for part in ("tool.wintestkit", group) if part)
        return f"{name} under [{table}] in {source}"
    return f"{key} in {source}"


def choose_app_advice(root: Path) -> str:
    """How to choose the application of the project in ``root``."""
    if _uses_only_toml(root):
        return f"Set {setting_place(root, 'app.path')}."
    return "Set app.path in wintestkit.local.yaml, or run wtk init --app PATH."


def _shown(value: Any) -> str:
    """A wrong value as a message shows it."""
    if value is None or value == "":
        return "empty"
    if isinstance(value, str):
        text = f'"{value}"'
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 60 else text[:59] + "…"


def _listed(choices: tuple[str, ...]) -> str:
    return " or ".join(part for part in (", ".join(choices[:-1]), choices[-1]) if part)


def _quoted_path_advice(line: str, column: int) -> str | None:
    """What to say about a backslash in double quotes, where it starts an escape such as ``\\n``.

    ``column`` is where the parser stopped, at or just behind the escape.
    """
    start = line.rfind("\\", 0, column + 1)
    quoted = next(
        (match for match in re.finditer(r'"[^"]*"?', line) if match.start() < start < match.end()),
        None,
    )
    if quoted is None:
        return None
    fixed = "'" + quoted[0].strip('"').replace("'", "''") + "'"
    example = (line[: quoted.start()] + fixed + line[quoted.end() :]).strip()
    return (
        f'"{line[start : start + 2]}" isn\'t allowed in double quotes. '
        f"Use single quotes for Windows paths: {example}"
    )


def _yaml_reason(problem: str) -> str:
    """The YAML parser's reason in plain words, with what to do."""
    if problem.startswith("mapping values are not allowed"):
        return 'a ":" isn\'t allowed here. Check the indentation, or put the value in quotes.'
    if "'\\t'" in problem:
        return "a tab isn't allowed here. Use spaces."
    if problem.startswith("expected <block end>"):
        return "the indentation doesn't match the lines above. Align the settings of one group."
    if problem.startswith("found unexpected end of stream"):
        return "a closing quote is missing."
    if problem == "could not find expected ':'":
        return 'a ":" is missing. Write each setting as name: value.'
    if bracket := re.match(r"expected ',' or '([\]}])'", problem):
        return f'a closing "{bracket[1]}" is missing.'
    return f"this can't be read ({problem}). Check the quotes, colons and indentation."


def _unreadable(path: Path, error: Exception) -> str:
    """Why a settings file can't be read: the line and the reason the parser gave."""
    if isinstance(error, UnicodeDecodeError):
        return f"{path.name} can't be read because it isn't saved as UTF-8. Save it as UTF-8."
    line = column = None
    reason = str(error)
    if isinstance(error, yaml.MarkedYAMLError) and error.problem_mark is not None:
        reason = str(error.problem)
        # An open quote is noticed at the end of the file; the line to fix is where it starts.
        opened = "end of stream" in reason and error.context_mark is not None
        mark = cast("Any", error.context_mark if opened else error.problem_mark)
        line, column, reason = mark.line + 1, mark.column, _yaml_reason(reason)
    elif isinstance(error, tomllib.TOMLDecodeError):
        found = re.search(r"\(at line (\d+), column (\d+)\)", reason)
        if found:
            line, column = int(found[1]), int(found[2]) - 1
            reason = reason[: found.start()].strip()
        reason = f"this can't be read ({reason}). Check the quotes, brackets and equals signs."
    if line is None or column is None:
        return f"{path.name} can't be read ({reason}). Check that the file can be opened."
    lines = path.read_text(encoding="utf-8").splitlines()
    text = lines[line - 1] if line <= len(lines) else ""
    return f"{path.name}, line {line}: {_quoted_path_advice(text, column) or reason}"


def _setting_line(path: Path, key: str) -> int | None:
    """The line of ``path`` that gives ``key``, or the closest group around it."""
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".toml":
            return _toml_line(text, f"tool.wintestkit.{key}")
        node: Any = cast("Any", yaml).compose(text, Loader=yaml.SafeLoader)
    except (OSError, ValueError, yaml.YAMLError):
        return None
    line = None
    for part in key.split("."):
        pairs = cast("list[Any]", node.value) if isinstance(node, yaml.MappingNode) else []
        pair = next((pair for pair in pairs if pair[0].value == part), None)
        if pair is None:
            break
        line, node = int(pair[0].start_mark.line) + 1, pair[1]
    return line


def _toml_line(text: str, key: str) -> int | None:
    table = ""
    for number, line in enumerate(text.splitlines(), 1):
        header = re.match(r"\s*\[([^\[\]]+)\]", line)
        name = re.match(r"\s*([\w.\"'-]+)\s*=", line)
        if header:
            table = found = re.sub(r"[\s\"']", "", header[1])
        elif name:
            found = f"{table}.{re.sub(r"[\"']", '', name[1])}"
        else:
            continue
        if found == key:
            return number
    return None


def _located(error: ConfigError, root: Path, sources: Mapping[str, str]) -> ConfigError:
    """``error`` with the place of its setting: the file and line, the variable or the option."""
    source = sources.get(error.key or "")
    if source is None or error.key is None:
        return error
    if "." in source:
        line = _setting_line(root / source, error.key)
        where = f"{source}, line {line}" if line else source
        located = ConfigError(f"{where}: {error.message}", key=error.key)
        located.where = (source, line or 0)
        return located
    return ConfigError(source + error.message.removeprefix(error.key), key=error.key)


def _all_problems(problems: list[ConfigError]) -> ConfigError:
    """One error for everything that is wrong, so that it can be fixed in one go."""
    if len(problems) == 1:
        return problems[0]
    problems = sorted(problems, key=lambda problem: problem.where or ("", 0))
    listed = "\n".join(f"- {problem}" for problem in problems)
    return ConfigError(f"The settings have {len(problems)} problems:\n{listed}", problems[0].key)


# -- validation helpers ---------------------------------------------------------------------------


def _fail(key: str, value: Any, advice: str) -> ConfigError:
    """The error for a wrong ``value``; ``advice`` says what the setting takes."""
    return ConfigError(f"{key} is {_shown(value)}. {advice}", key=key)


def _similar_setting(key: str) -> str | None:
    """The setting somebody who wrote ``key`` probably means."""
    known = [
        *sorted(_TOP_LEVEL_KEYS),
        *sorted(f"app.{name}" for name in _APP_KEYS),
        *sorted(f"inspector.{name}" for name in _INSPECTOR_KEYS),
        "inspector.writes.allow",
    ]
    wanted = key.lower().replace("-", "_")
    name = wanted.rpartition(".")[2]
    for candidate in known:
        if candidate.rpartition(".")[2] == name:
            return candidate  # the right name in the wrong group
    close = difflib.get_close_matches(wanted, known, n=1, cutoff=0.75)
    return close[0] if close else None


def _unknown(key: str) -> ConfigError:
    similar = _similar_setting(key)
    advice = f"Did you mean {similar}?" if similar else "Check the spelling or remove it."
    return ConfigError(f"{key} is an unknown setting. {advice}", key=key)


def _launch_value(value: Any) -> Any:
    """`per-session` no longer exists; projects that still name it get a fresh app per test."""
    return "per-test" if value == "per-session" else value


def _enum(key: str, value: Any) -> str:
    allowed = _CHOICES[key]
    if value not in allowed:
        raise _fail(key, value, f"Use {_listed(allowed)}.")
    return cast("str", value)


def _number(key: str, value: Any, *, most: float | None = None) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
        or (most is not None and value > most)
    ):
        limit = "" if most is None else f" and at most {most:g}"
        raise _fail(key, value, f"Use a number greater than 0{limit}.")
    return float(value)


def _whole_number(key: str, value: Any, least: int, most: int | None = None) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < least
        or (most is not None and value > most)
    ):
        limits = f"from {least} to {most}" if most is not None else f"of {least} or more"
        raise _fail(key, value, f"Use a whole number {limits}.")
    return value


def _port(key: str, value: Any) -> int:
    """A TCP port a browser can listen on; 0 (a random port) cannot be connected to later."""
    return _whole_number(key, value, 1, 65535)


def _highlight_thickness(value: Any) -> int:
    return _whole_number("highlight_thickness", value, 1, 20)


def _max_connections(value: Any) -> int:
    # 16 is the inspector's own limit, probe.MAX_SESSIONS_PER_PROCESS
    return _whole_number("inspector.max_connections", value, 1, 16)


def _boolean(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise _fail(key, value, "Use true or false.")
    return value


def _hex_color(key: str, value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(r"#[0-9A-Fa-f]{6}", value) is None:
        # Without quotes the colour is a YAML comment, so the value is empty.
        raise _fail(key, value, "Use a colour such as '#FF0000'. The quotes are needed in YAML.")
    return value.upper()


def _string(key: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise _fail(key, value, "Use a text, or remove the setting.")
    return value


def _path_text(key: str, value: str) -> str:
    """A path without control characters: they are what ``"C:\\temp"`` in double quotes means."""
    if any(ord(character) < 32 for character in value):
        raise ConfigError(
            f'{key} has a "\\t", "\\n" or similar in double quotes, where it isn\'t a folder but a '
            "special character. Use single quotes for Windows paths.",
            key=key,
        )
    return value


def _string_list(key: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):  # pyright: ignore[reportUnknownVariableType]
        raise _fail(key, value, "Use a list of texts, one on each line after a dash.")
    return tuple(cast("list[str]", value))


def exe_name(name: str) -> str:
    """``name`` as an exe file name: ``Helper`` becomes ``Helper.exe``; other names are kept."""
    stripped = name.strip()
    return stripped if "." in stripped else stripped + ".exe"


def _process_names(key: str, value: Any) -> tuple[str, ...]:
    """A list of program names such as ``Helper.exe``, without repeats (case-insensitive)."""
    names: dict[str, str] = {}
    for name in _string_list(key, value):
        if not name.strip() or any(mark in name for mark in "/\\:"):
            raise _fail(key, name, "Use program names such as Helper.exe, not paths.")
        names.setdefault(exe_name(name).casefold(), exe_name(name))
    return tuple(names.values())


def _string_dict(key: str, value: Any) -> dict[str, str]:
    """Names with a text each. A value can be a secret, so a message only gives the name."""
    if not isinstance(value, Mapping):
        raise ConfigError(f"{key} isn't valid. Put lines of NAME: 'value' below it.", key=key)
    for name, text in cast("Mapping[Any, Any]", value).items():
        if not isinstance(name, str) or not isinstance(text, str):
            raise ConfigError(f"{name} in {key} isn't a text. Put its value in quotes.", key=key)
    return dict(cast("Mapping[str, str]", value))


def _property_aliases(value: Any) -> dict[str, str]:
    """Alias -> property, written as a locator property name.

    A target is written like a name in a declaration (``HelpText``, ``DataContext.Status``,
    ``ClrClassName``), never with a prefix. It is stored as the key locators resolve. An alias
    must not shadow a UIA or Spy property name.
    """
    from wintestkit.engine.names import alias_target, is_reserved_name
    from wintestkit.engine.properties import SUPPORTED
    from wintestkit.errors import InvalidLocatorError
    from wintestkit.uia.constants import PROPERTY_IDS

    key = "property_aliases"
    if not isinstance(value, Mapping):
        raise _fail(key, value, "Use lines of alias: property name.")

    def wrong(text: str) -> ConfigError:
        text = text.replace("UIA", "UI Automation").rstrip(".")
        return ConfigError(f"In property_aliases, {text}.", key=key)

    aliases: dict[str, str] = {}
    for alias, target in cast("Mapping[Any, Any]", value).items():
        if not isinstance(alias, str) or not alias or not isinstance(target, str):
            raise wrong(f"{_shown(alias)}: {_shown(target)} isn't an alias with a property name")
        if is_reserved_name(alias):
            raise wrong(f"{alias!r} is a UIA or Spy property name and cannot be used as an alias")
        if target in value:
            raise wrong(f"{alias!r} chains to another alias {target!r}")
        if target in PROPERTY_IDS and target not in SUPPORTED:
            raise wrong(
                f"{alias!r} maps to unsupported property {target!r}; "
                f"supported: {', '.join(SUPPORTED)}"
            )
        try:
            aliases[alias] = alias_target(target)
        except InvalidLocatorError as exc:
            detail = str(exc).partition("Details: ")[2] or str(exc)
            raise wrong(f"{alias!r} maps to {target!r}, which is invalid. {detail}") from exc
    return aliases


def _layer(values: dict[str, Any], layer: Mapping[str, Any]) -> None:
    """Apply one configuration layer; aliases and redacted names merge instead of replacing."""
    previous = values.get("property_aliases")
    added = layer.get("property_aliases")
    old_redact = values.get("inspector.redact_names")
    new_redact = layer.get("inspector.redact_names")
    values.update(layer)
    if old_redact is not None and new_redact is not None:
        values["inspector.redact_names"] = list(dict.fromkeys((*old_redact, *new_redact)))
    if isinstance(previous, Mapping) and isinstance(added, Mapping):
        values["property_aliases"] = {
            **cast("Mapping[str, Any]", previous),
            **cast("Mapping[str, Any]", added),
        }


def _flatten(table: Mapping[str, Any], problems: list[ConfigError]) -> dict[str, Any]:
    """The settings of one file by dotted name; what isn't a setting goes to ``problems``."""
    flat: dict[str, Any] = {}
    for key, value in table.items():
        if key in {"app", "inspector"}:
            if not isinstance(value, Mapping):
                problems.append(_fail(key, value, "Put its settings below it, indented."))
                continue
            for app_key, app_value in cast("Mapping[str, Any]", value).items():
                if key == "inspector" and app_key == "writes":
                    if not isinstance(app_value, Mapping) or set(
                        cast("Mapping[str, Any]", app_value)
                    ) != {"allow"}:
                        problems.append(
                            _fail(
                                "inspector.writes", app_value, "Put only the list allow below it."
                            )
                        )
                        continue
                    flat["inspector.writes.allow"] = app_value["allow"]
                elif app_key in (_APP_KEYS if key == "app" else _INSPECTOR_KEYS):
                    flat[f"{key}.{app_key}"] = app_value
                else:
                    problems.append(_unknown(f"{key}.{app_key}"))
        elif key in _TOP_LEVEL_KEYS:
            flat[key] = value
        else:
            problems.append(_unknown(key))
    return flat


def _check_override_keys(overrides: Mapping[str, Any]) -> None:
    for key in overrides:
        if key in _TOP_LEVEL_KEYS:
            continue
        if key.startswith("app.") and key[4:] in _APP_KEYS:
            continue
        if key.startswith("inspector.") and key[10:] in _INSPECTOR_KEYS:
            continue
        raise _unknown(key)


def _environment_values(environ: Mapping[str, str]) -> dict[str, Any]:
    """The settings from ``WTK_*`` variables. Text that doesn't fit stays, for the check to name."""
    values: dict[str, Any] = {}
    for variable, key in _ENV_VARS.items():
        raw = environ.get(variable)
        if raw is None or raw == "":
            continue
        values[key] = raw
        if key in {"object_previews", "screenshots_desktop"}:
            values[key] = {"true": True, "1": True, "false": False, "0": False}.get(
                raw.lower(), raw
            )
        elif key in {"timeout", "replay_fps", "replay_max_frames", "replay_max_bytes"}:
            with contextlib.suppress(ValueError):
                values[key] = float(raw) if key in {"timeout", "replay_fps"} else int(raw)
    return values


# -- loading --------------------------------------------------------------------------------------


#: YAML reads a bare ``on`` or ``off`` as true or false; for these settings it is one of the words.
_ON_OFF_SETTINGS = {key for key, choices in _CHOICES.items() if "off" in choices}


class _ConfigLoader(yaml.SafeLoader):
    pass


def _yaml_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict[str, Any]:
    result: dict[str, Any] = {}
    construct: Callable[[yaml.Node], Any] = cast("Any", loader).construct_object
    for key_node, value_node in node.value:
        key = construct(key_node)
        line = key_node.start_mark.line + 1
        if not isinstance(key, str):
            raise ConfigError(f"line {line}: {_shown(key)} isn't the name of a setting. Remove it.")
        if key in result:
            raise ConfigError(f"line {line}: {key} is there twice. Remove one of them.")
        if (
            key in _ON_OFF_SETTINGS
            and isinstance(value_node, yaml.ScalarNode)
            and value_node.value.lower() in ("on", "off")
        ):
            result[key] = value_node.value.lower()
        else:
            result[key] = construct(value_node)
    return result


_ConfigLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _yaml_mapping)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as handle:
            value = yaml.load(handle, Loader=_ConfigLoader)
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise ConfigError(_unreadable(path, error)) from error
    except ConfigError as error:
        raise ConfigError(f"{path.name}, {error}") from error
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{path.name} has no settings. Write each as name: value.")
    return cast("dict[str, Any]", value)


def _resolve_path(root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (root / path).resolve()


def _build_app(root: Path, values: Mapping[str, Any]) -> AppConfig | None:
    keys = [k for k in values if k.startswith("app.")]
    if not keys:
        return None
    converters: dict[str, Callable[[str, Any], Any]] = {
        "app.path": lambda k, v: _resolve_path(root, _path_text(k, _string(k, v))),
        "app.args": _string_list,
        "app.cwd": lambda k, v: _resolve_path(root, _path_text(k, _string(k, v))),
        "app.env": _string_dict,
        "app.process": _string,
        "app.startup_timeout": _number,
        "app.close_timeout": _number,
        "app.close_existing": _boolean,
        "app.elevated": _boolean,
        "app.webview_debug_port": _port,
        "app.companions": _process_names,
    }
    converted = {key[4:]: converters[key](key, values[key]) for key in keys}
    app = AppConfig(**converted)
    if app.companions and (app.process or app.path):
        main = exe_name(app.process_name).casefold()
        if any(name.casefold() == main for name in app.companions):
            raise ConfigError(
                f"app.companions lists the application itself ({app.process_name}). Remove it.",
                key="app.companions",
            )
    return app


def _redact_names(value: object) -> tuple[str, ...]:
    from wintestkit.inspector.redaction import validate_redact_names

    try:
        return validate_redact_names(value)
    except ValueError as error:
        # The names say what is secret, so the message doesn't repeat them.
        raise ConfigError(
            "inspector.redact_names isn't valid. "
            "Use a list of at most 32 names, each at most 128 characters long.",
            key="inspector.redact_names",
        ) from error


def _build_inspector(values: Mapping[str, Any]) -> InspectorConfig:
    def timeout(name: str, default: float) -> float:
        key = f"inspector.{name}"
        return _number(key, values.get(key, default), most=default)

    names = _redact_names(values.get("inspector.redact_names", []))
    return InspectorConfig(
        enabled=_boolean("inspector.enabled", values.get("inspector.enabled", True)),
        attach=cast(
            "Literal['manual', 'on-demand', 'on-launch']",
            _enum("inspector.attach", values.get("inspector.attach", "on-launch")),
        ),
        attach_timeout=timeout("attach_timeout", 10.0),
        request_timeout=timeout("request_timeout", 2.0),
        max_connections=_max_connections(values.get("inspector.max_connections", 4)),
        redact_names=tuple(dict.fromkeys(names)),
        writes_allow=_write_allow(values.get("inspector.writes.allow", [])),
    )


def _write_allow(value: object) -> tuple[str, ...]:
    from wintestkit.inspector.write_policy import parse_write_allowlist

    try:
        return parse_write_allowlist(value)[0]
    except ValueError as error:
        raise ConfigError(
            f"inspector.writes.allow isn't valid: {str(error).rstrip('.')}.",
            key="inspector.writes.allow",
        ) from error


def load_config(
    start: Path | None = None,
    overrides: Mapping[str, Any] | None = None,
    *,
    options: Mapping[str, str] | None = None,
) -> WtkConfig:
    """Load defaults < pyproject < shared YAML < local TOML < local YAML < env < overrides.

    ``options`` names the command-line option behind each override, for messages. Everything that
    is wrong is reported in one :class:`ConfigError`, with the file and line of each problem.
    """
    start_dir = (start or Path.cwd()).resolve()
    if start_dir.is_file():
        start_dir = start_dir.parent
    root = find_project_root(start_dir)
    found = root is not None
    root = root or start_dir

    problems: list[ConfigError] = []
    ignored: list[str] = []
    sources: dict[str, str] = {}
    values: dict[str, Any] = {}

    def read(name: str) -> dict[str, Any]:
        """The settings in one file; what is wrong with its names goes to ``problems``."""
        path = root / name
        try:
            table = (
                _read_yaml(path)
                if name.endswith(".yaml")
                else _wtk_table(_read_pyproject(path) or {}) or {}
            )
        except ConfigError as error:
            problems.append(error)
            return {}
        wrong: list[ConfigError] = []
        layer = _flatten(table, wrong)
        try:
            _redact_names(layer.get("inspector.redact_names", []))
        except ConfigError as error:
            wrong.append(error)
            del layer["inspector.redact_names"]
        problems.extend(_located(error, root, {error.key or "": name}) for error in wrong)
        return layer

    def add(name: str, layer: dict[str, Any]) -> None:
        sources.update(dict.fromkeys(layer, name))
        _layer(values, layer)

    if found:
        for name in ("pyproject.toml", "wintestkit.yaml"):
            add(name, read(name))
        everyone = "pyproject.toml" if _uses_only_toml(root) else "wintestkit.yaml"
        for name in ("wintestkit.local.toml", "wintestkit.local.yaml"):
            layer = read(name)
            # Repository-wide: a machine's own file cannot decide these for everyone.
            if layer.pop("inspector.writes.allow", None) is not None:
                refused = ConfigError(
                    "inspector.writes.allow is decided for the whole repository. "
                    f"Move it to {everyone}.",
                    key="inspector.writes.allow",
                )
                problems.append(_located(refused, root, {"inspector.writes.allow": name}))
            if layer.pop("object_previews_share", None) is not None:
                unused = ConfigError(
                    "object_previews_share has no effect here, because it is decided for the "
                    f"whole repository. Move it to {everyone} or remove it.",
                    key="object_previews_share",
                )
                ignored.append(str(_located(unused, root, {"object_previews_share": name})))
            add(name, layer)
    environment = _environment_values(os.environ)
    sources.update({key: name for name, key in _ENV_VARS.items() if key in environment})
    values.update(environment)
    if overrides:
        _check_override_keys(overrides)
        given = {k: v for k, v in overrides.items() if v is not None}
        for key in given:
            sources.pop(key, None)
        sources.update({key: name for key, name in (options or {}).items() if key in given})
        _layer(values, given)

    config: WtkConfig | None = None
    while config is None:
        try:
            config = _build(root, found, values)
        except ConfigError as error:
            problems.append(_located(error, root, sources))
            if error.key not in values:
                break
            del values[error.key]  # leave it out, to find what else is wrong
    if problems or config is None:
        raise _all_problems(problems)
    app = config.app
    if config.launch == "attach" and (app is None or (app.process is None and app.path is None)):
        raise ConfigError(
            f"No application is configured for attach. {choose_app_advice(root)}", key="launch"
        )
    return replace(config, sources=sources, ignored=tuple(ignored))


def _build(root: Path, found: bool, values: Mapping[str, Any]) -> WtkConfig:
    """Check the merged settings and convert them; the first wrong one is raised."""
    python_paths = _string_list("python_paths", values.get("python_paths", ["."]))
    return WtkConfig(
        root=root,
        found=found,
        app=_build_app(root, values),
        inspector=_build_inspector(values),
        launch=cast("LaunchMode", _enum("launch", _launch_value(values.get("launch", "per-test")))),
        timeout=_number("timeout", values.get("timeout", 10.0)),
        backend=cast("Literal['uia', 'auto']", _enum("backend", values.get("backend", "auto"))),
        input_mode=cast("InputMode", _enum("input_mode", values.get("input_mode", "mouse"))),
        actionability=cast(
            "Actionability", _enum("actionability", values.get("actionability", "strict"))
        ),
        screenshots=cast(
            "ScreenshotMode", _enum("screenshots", values.get("screenshots", "on-failure"))
        ),
        screenshots_desktop=_boolean(
            "screenshots_desktop", values.get("screenshots_desktop", False)
        ),
        report_dir=_resolve_path(
            root,
            _path_text("report_dir", _string("report_dir", values.get("report_dir", "wtk-report"))),
        ),
        highlight_actions=_boolean("highlight_actions", values.get("highlight_actions", False)),
        highlight_color=_hex_color("highlight_color", values.get("highlight_color", "#FF0000")),
        highlight_thickness=_highlight_thickness(values.get("highlight_thickness", 3)),
        object_previews=_boolean("object_previews", values.get("object_previews", True)),
        object_previews_share=_boolean(
            "object_previews_share", values.get("object_previews_share", False)
        ),
        slow_mo_ms=_whole_number("slow_mo_ms", values.get("slow_mo_ms", 0), 0),
        python_paths=tuple(_resolve_path(root, p) for p in python_paths),
        property_aliases=_property_aliases(values.get("property_aliases", {})),
        replay=cast("ReplayMode", _enum("replay", values.get("replay", "off"))),
        replay_fps=_number("replay_fps", values.get("replay_fps", 15.0), most=30),
        replay_scope=cast(
            "Literal['window', 'desktop']",
            _enum("replay_scope", values.get("replay_scope", "window")),
        ),
        replay_color=_hex_color("replay_color", values.get("replay_color", "#0064C2")),
        replay_max_frames=_whole_number(
            "replay_max_frames", values.get("replay_max_frames", 3000), 1
        ),
        replay_max_bytes=_whole_number(
            "replay_max_bytes", values.get("replay_max_bytes", 104857600), 1
        ),
    )
