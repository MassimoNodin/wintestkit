"""Layered shared/local YAML, legacy TOML, environment and CLI configuration."""

from __future__ import annotations

import math
import os
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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
            "No application is configured. Set either process or path in [tool.wintestkit.app].",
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


# -- project discovery ----------------------------------------------------------------------------


def _read_pyproject(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError:
        return None
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ConfigError(
            f"Could not read {path.name}. Check the file and fix any syntax errors."
        ) from exc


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


# -- validation helpers ---------------------------------------------------------------------------


def _fail(key: str, message: str) -> ConfigError:
    if message == "unknown key":
        return ConfigError(
            f"The configuration has an unknown setting: {key}. Check the spelling or remove it.",
            key=key,
        )
    message = message.replace("UIA", "UI Automation").rstrip(".")
    return ConfigError(
        f"The setting {key} is invalid: {message}. Check the setting and try again.", key=key
    )


def _launch_value(value: Any) -> Any:
    """`per-session` no longer exists; projects that still name it get a fresh app per test."""
    return "per-test" if value == "per-session" else value


def _enum(key: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        choices = ", ".join(repr(a) for a in allowed)
        raise _fail(key, f"invalid value {value!r}; expected one of {choices}")
    return cast("str", value)


def _number(key: str, value: Any, *, positive: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _fail(key, f"expected a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or (positive and number <= 0):
        raise _fail(key, f"must be greater than 0, got {value!r}")
    return number


def _replay_fps(value: Any) -> float:
    number = _number("replay_fps", value, positive=True)
    if number > 30:
        raise _fail("replay_fps", f"must be at most 30, got {value!r}")
    return number


def _non_negative_int(key: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _fail(key, f"expected a non-negative integer, got {value!r}")
    return value


def _positive_int(key: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _fail(key, f"expected a positive integer, got {value!r}")
    return value


def _port(key: str, value: Any) -> int:
    """A TCP port a browser can listen on; 0 (a random port) cannot be connected to later."""
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise _fail(key, f"expected a port number from 1 to 65535, got {value!r}")
    return value


def _highlight_thickness(value: Any) -> int:
    number = _positive_int("highlight_thickness", value)
    if number > 20:
        raise _fail("highlight_thickness", f"must be at most 20, got {value!r}")
    return number


def _max_connections(value: Any) -> int:
    number = _positive_int("inspector.max_connections", value)
    if number > 16:  # the inspector's own limit, probe.MAX_SESSIONS_PER_PROCESS
        raise _fail("inspector.max_connections", f"must be at most 16, got {value!r}")
    return number


def _boolean(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise _fail(key, f"expected true or false, got {value!r}")
    return value


def _hex_color(key: str, value: Any) -> str:
    if not isinstance(value, str) or re.fullmatch(r"#[0-9A-Fa-f]{6}", value) is None:
        raise _fail(key, f"expected a colour like '#FF0000' (quote it in YAML), got {value!r}")
    return value.upper()


def _string(key: str, value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise _fail(key, f"expected a non-empty string, got {value!r}")
    return value


def _string_list(key: str, value: Any) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):  # pyright: ignore[reportUnknownVariableType]
        raise _fail(key, f"expected a list of strings, got {value!r}")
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
            raise _fail(key, f"expected program names such as Helper.exe, not paths; got {name!r}")
        names.setdefault(exe_name(name).casefold(), exe_name(name))
    return tuple(names.values())


def _string_dict(key: str, value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping) or not all(
        isinstance(k, str) and isinstance(v, str)
        for k, v in cast("Mapping[Any, Any]", value).items()
    ):
        raise _fail(key, f"expected a table of strings, got {value!r}")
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
        raise _fail(key, f"expected a table of alias: property name, got {value!r}")
    aliases: dict[str, str] = {}
    for alias, target in cast("Mapping[Any, Any]", value).items():
        if not isinstance(alias, str) or not alias or not isinstance(target, str):
            raise _fail(key, f"expected alias: property name pairs, got {alias!r}: {target!r}")
        if is_reserved_name(alias):
            raise _fail(
                key, f"{alias!r} is a UIA or Spy property name and cannot be used as an alias"
            )
        if target in value:
            raise _fail(key, f"{alias!r} chains to another alias {target!r}")
        if target in PROPERTY_IDS and target not in SUPPORTED:
            raise _fail(
                key,
                f"{alias!r} maps to unsupported property {target!r}; "
                f"supported: {', '.join(SUPPORTED)}",
            )
        try:
            aliases[alias] = alias_target(target)
        except InvalidLocatorError as exc:
            detail = str(exc).partition("Details: ")[2] or str(exc)
            raise _fail(key, f"{alias!r} maps to {target!r}, which is invalid. {detail}") from exc
    return aliases


def _layer(values: dict[str, Any], layer: Mapping[str, Any]) -> None:
    """Apply one configuration layer; ``property_aliases`` merge instead of replacing."""
    previous = values.get("property_aliases")
    added = layer.get("property_aliases")
    old_redact = values.get("inspector.redact_names")
    new_redact = layer.get("inspector.redact_names")
    values.update(layer)
    if old_redact is not None and new_redact is not None:
        old_names = _redact_names(old_redact)
        new_names = _redact_names(new_redact)
        values["inspector.redact_names"] = list(dict.fromkeys((*old_names, *new_names)))
        _redact_names(values["inspector.redact_names"])
    if isinstance(previous, Mapping) and isinstance(added, Mapping):
        values["property_aliases"] = {
            **cast("Mapping[str, Any]", previous),
            **cast("Mapping[str, Any]", added),
        }


def _flatten(table: Mapping[str, Any]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in table.items():
        if key in {"app", "inspector"}:
            if not isinstance(value, Mapping):
                raise _fail(key, f"expected a table, got {value!r}")
            for app_key, app_value in cast("Mapping[str, Any]", value).items():
                if key == "inspector" and app_key == "writes":
                    if not isinstance(app_value, Mapping):
                        raise _fail("inspector.writes", "expected a table containing only allow")
                    writes = cast("Mapping[str, Any]", app_value)
                    if set(writes) != {"allow"}:
                        raise _fail("inspector.writes", "expected a table containing only allow")
                    flat["inspector.writes.allow"] = writes["allow"]
                    continue
                if app_key not in (_APP_KEYS if key == "app" else _INSPECTOR_KEYS):
                    raise _fail(f"{key}.{app_key}", "unknown key")
                flat[f"{key}.{app_key}"] = app_value
        elif key in _TOP_LEVEL_KEYS:
            flat[key] = value
        else:
            raise ConfigError(
                f"The configuration has an unknown setting: {key}. "
                "Check the spelling or remove it.",
                key=key,
            )
    return flat


def _check_override_keys(overrides: Mapping[str, Any]) -> None:
    for key in overrides:
        if key in _TOP_LEVEL_KEYS:
            continue
        if key.startswith("app.") and key[4:] in _APP_KEYS:
            continue
        if key.startswith("inspector.") and key[10:] in _INSPECTOR_KEYS:
            continue
        raise ConfigError(
            f"The configuration has an unknown setting: {key}. Check the spelling or remove it.",
            key=key,
        )


def _environment_values(environ: Mapping[str, str]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for variable, key in _ENV_VARS.items():
        raw = environ.get(variable)
        if raw is None or raw == "":
            continue
        if key in {"object_previews", "screenshots_desktop"}:
            if raw.lower() not in {"true", "false", "1", "0"}:
                raise ConfigError(
                    f"{variable} must be true or false. Update it and try again.", key=key
                )
            values[key] = raw.lower() in {"true", "1"}
        elif key in {"timeout", "replay_fps"}:
            try:
                values[key] = float(raw)
            except ValueError:
                raise ConfigError(
                    f"{variable} must be a number. Update it and try again.", key=key
                ) from None
        elif key in {"replay_max_frames", "replay_max_bytes"}:
            try:
                values[key] = int(raw)
            except ValueError:
                raise ConfigError(
                    f"{variable} must be a whole number. Update it and try again.", key=key
                ) from None
        else:
            values[key] = raw
    return values


# -- loading --------------------------------------------------------------------------------------


class _ConfigLoader(yaml.SafeLoader):
    pass


def _yaml_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode) -> dict[str, Any]:
    result: dict[str, Any] = {}
    construct: Callable[[yaml.Node], Any] = cast("Any", loader).construct_object
    for key_node, value_node in node.value:
        key = construct(key_node)
        if not isinstance(key, str):
            raise ConfigError(
                "The configuration has a setting without a name. Give each setting a name."
            )
        if key in result:
            raise ConfigError(f"The configuration repeats the setting {key}. Remove the duplicate.")
        if (
            key == "replay"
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
    except (OSError, yaml.YAMLError) as error:
        raise ConfigError(
            f"Could not read {path.name}. Check the file and fix any syntax errors."
        ) from error
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(
            f"{path.name} does not contain settings. Add settings to the file and try again."
        )
    return cast("dict[str, Any]", value)


def _resolve_path(root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (root / path).resolve()


def _build_app(root: Path, values: Mapping[str, Any]) -> AppConfig | None:
    keys = [k for k in values if k.startswith("app.")]
    if not keys:
        return None
    converters: dict[str, Callable[[str, Any], Any]] = {
        "app.path": lambda k, v: _resolve_path(root, _string(k, v)),
        "app.args": _string_list,
        "app.cwd": lambda k, v: _resolve_path(root, _string(k, v)),
        "app.env": _string_dict,
        "app.process": _string,
        "app.startup_timeout": lambda k, v: _number(k, v, positive=True),
        "app.close_timeout": lambda k, v: _number(k, v, positive=True),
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
            raise _fail(
                "app.companions", f"lists the application itself ({app.process_name}); remove it"
            )
    return app


def _redact_names(value: object) -> tuple[str, ...]:
    from wintestkit.inspector.redaction import validate_redact_names

    try:
        return validate_redact_names(value)
    except ValueError as error:
        raise _fail(
            "inspector.redact_names",
            "expected at most 32 non-empty names of at most 128 characters",
        ) from error


def _build_inspector(values: Mapping[str, Any]) -> InspectorConfig:
    def timeout(name: str, default: float) -> float:
        key = f"inspector.{name}"
        result = _number(key, values.get(key, default), positive=True)
        if result > default:
            raise _fail(key, f"must be at most {default}")
        return result

    names = _redact_names(values.get("inspector.redact_names", []))
    return InspectorConfig(
        enabled=_boolean("inspector.enabled", values.get("inspector.enabled", True)),
        attach=cast(
            "Literal['manual', 'on-demand', 'on-launch']",
            _enum(
                "inspector.attach",
                values.get("inspector.attach", "on-launch"),
                ("manual", "on-demand", "on-launch"),
            ),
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
        raise _fail("inspector.writes.allow", str(error)) from error


def load_config(start: Path | None = None, overrides: Mapping[str, Any] | None = None) -> WtkConfig:
    """Load defaults < pyproject < shared YAML < local TOML < local YAML < env < overrides."""
    start_dir = (start or Path.cwd()).resolve()
    if start_dir.is_file():
        start_dir = start_dir.parent
    root = find_project_root(start_dir)
    found = root is not None
    root = root or start_dir

    values: dict[str, Any] = {}
    repository: dict[
        str, Any
    ] = {}  # what everyone gets: the layers a repository-wide setting reads
    if found:
        data = _read_pyproject(root / "pyproject.toml") or {}
        table = _wtk_table(data) or {}
        _layer(values, _flatten(table))
        shared = _flatten(_read_yaml(root / "wintestkit.yaml"))
        _layer(values, shared)
        repository = {**_flatten(table), **shared}
        local_toml = _read_pyproject(root / "wintestkit.local.toml") or {}
        local_layers = (
            _flatten(_wtk_table(local_toml) or {}),
            _flatten(_read_yaml(root / "wintestkit.local.yaml")),
        )
        for local in local_layers:
            if "inspector.writes.allow" in local:
                raise _fail("inspector.writes.allow", "must be configured in the repository")
            _layer(values, local)
    values.update(_environment_values(os.environ))
    if overrides:
        _check_override_keys(overrides)
        _layer(values, {k: v for k, v in overrides.items() if v is not None})

    if overrides and overrides.get("object_previews_share") is not None:
        repository["object_previews_share"] = overrides["object_previews_share"]
    launch = _enum("launch", _launch_value(values.get("launch", "per-test")), LAUNCH_MODES)
    app = _build_app(root, values)
    if launch == "attach" and (app is None or (app.process is None and app.path is None)):
        raise ConfigError(
            "No application is configured for attach. "
            "Set process or path in [tool.wintestkit.app].",
            key="launch",
        )
    python_paths = _string_list("python_paths", values.get("python_paths", ["."]))
    return WtkConfig(
        root=root,
        found=found,
        app=app,
        inspector=_build_inspector(values),
        launch=cast("LaunchMode", launch),
        timeout=_number("timeout", values.get("timeout", 10.0), positive=True),
        backend=cast(
            "Literal['uia', 'auto']",
            _enum("backend", values.get("backend", "auto"), ("uia", "auto")),
        ),
        input_mode=cast(
            "InputMode", _enum("input_mode", values.get("input_mode", "mouse"), INPUT_MODES)
        ),
        actionability=cast(
            "Actionability",
            _enum("actionability", values.get("actionability", "strict"), ACTIONABILITY_MODES),
        ),
        screenshots=cast(
            "ScreenshotMode",
            _enum("screenshots", values.get("screenshots", "on-failure"), SCREENSHOT_MODES),
        ),
        screenshots_desktop=_boolean(
            "screenshots_desktop", values.get("screenshots_desktop", False)
        ),
        report_dir=_resolve_path(
            root, _string("report_dir", values.get("report_dir", "wtk-report"))
        ),
        highlight_actions=_boolean("highlight_actions", values.get("highlight_actions", False)),
        highlight_color=_hex_color("highlight_color", values.get("highlight_color", "#FF0000")),
        highlight_thickness=_highlight_thickness(values.get("highlight_thickness", 3)),
        object_previews=_boolean("object_previews", values.get("object_previews", True)),
        # Repository-wide: a machine's own file or environment cannot decide it for everyone.
        object_previews_share=_boolean(
            "object_previews_share", repository.get("object_previews_share", False)
        ),
        slow_mo_ms=_non_negative_int("slow_mo_ms", values.get("slow_mo_ms", 0)),
        python_paths=tuple(_resolve_path(root, p) for p in python_paths),
        property_aliases=_property_aliases(values.get("property_aliases", {})),
        replay=cast(
            "ReplayMode",
            _enum("replay", values.get("replay", "off"), ("off", "on", "retain-on-failure")),
        ),
        replay_fps=_replay_fps(values.get("replay_fps", 15.0)),
        replay_scope=cast(
            "Literal['window', 'desktop']",
            _enum("replay_scope", values.get("replay_scope", "window"), ("window", "desktop")),
        ),
        replay_color=_hex_color("replay_color", values.get("replay_color", "#0064C2")),
        replay_max_frames=_positive_int("replay_max_frames", values.get("replay_max_frames", 3000)),
        replay_max_bytes=_positive_int(
            "replay_max_bytes", values.get("replay_max_bytes", 104857600)
        ),
    )
