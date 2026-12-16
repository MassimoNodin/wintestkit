"""Flows as services: list them offline, check arguments without evaluating anything, run one.

``list_flows`` and ``validate_flow_arguments`` work on the static
:class:`~wintestkit.inventory.Inventory` alone. They never import the project, never evaluate a
default and never call a flow. Only :func:`run_flow` executes project code: it is the same
trusted execution the editor's ``flow.run`` request performs, with an enforced deadline, bounded
and sanitized output, and a notice that what was inspected before the run is no longer valid.

The command line (``wtk flow``) and the MCP server call these functions directly.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Literal, cast

from wintestkit.inventory.model import FlowInfo, Inventory, Parameter
from wintestkit.sensitive import is_sensitive_name

if TYPE_CHECKING:
    from wintestkit.app import App
    from wintestkit.targets import ModuleLoader


#: The annotations a command line or tool argument can be turned into.
SCALAR_TYPES = ("str", "int", "float", "bool")
DEFAULT_LIST_LIMIT = 200
DEFAULT_TIMEOUT_SECONDS = 300.0
MAX_TIMEOUT_SECONDS = 3600.0
MAX_OUTPUT_CHARS = 16_384
MAX_MESSAGE_CHARS = 2_000
MAX_ARGUMENT_CHARS = 4_096

REINSPECT_COMMAND = 'wtk inspect --json --window "TITLE"'

RunStatus = Literal["passed", "failed", "timeout", "cancelled"]


# -- listing -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FlowFilter:
    """What ``list_flows`` keeps: every word of ``text`` must occur in the flow's name, file,
    summary, parameter names or start page; ``runnable`` keeps only flows that can be run."""

    text: str | None = None
    runnable: bool | None = None


def scalar_type(parameter: Parameter) -> str | None:
    """``str``, ``int``, ``float`` or ``bool`` when the annotation says so, else ``None``.

    Only the annotation's source text counts, as at run time: a quoted annotation (from
    ``from __future__ import annotations``) is the same name in quotes. A positional-only
    parameter cannot be passed by name and is never settable.
    """
    if parameter.kind not in ("positional-or-keyword", "keyword-only"):
        return None
    text = (parameter.annotation or "").strip().strip("'\"")
    return text if text in SCALAR_TYPES else None


def caller_parameters(flow: FlowInfo) -> tuple[Parameter, ...]:
    """The parameters the caller supplies: everything but ``app`` and ``*args``/``**kwargs``."""
    leading = flow.parameters[:1]
    skip = 1 if leading and leading[0].name == "app" else 0
    return tuple(
        p for p in flow.parameters[skip:] if p.kind not in ("var-positional", "var-keyword")
    )


def not_runnable_reason(flow: FlowInfo) -> str | None:
    """Why ``wtk flow run`` cannot call this flow, or ``None`` when it can."""
    required = [p for p in flow.parameters if p.required]
    first = flow.parameters[0] if flow.parameters else None
    if not required or required[0].name != "app" or first is None or first.name != "app":
        return "The flow must take the application as its first parameter, named app."
    if first.kind == "keyword-only":
        return "The flow must take app as a positional parameter."
    for parameter in required[1:]:
        if scalar_type(parameter) is None:
            return (
                f"Parameter {parameter.name!r} is required but is not annotated "
                "str, int, float or bool, so it cannot be supplied."
            )
    if not flow.runnable:
        return "WinTestKit cannot run this flow: its signature is not supported."
    return None


def signature_text(flow: FlowInfo) -> str:
    """The flow's signature as written in source: ``tour(app, count: int, label: str = 'x')``."""
    parts: list[str] = []
    has_var_positional = any(p.kind == "var-positional" for p in flow.parameters)
    keyword_marker = not has_var_positional
    previous_positional_only = False
    for parameter in flow.parameters:
        if previous_positional_only and parameter.kind != "positional-only":
            parts.append("/")
            previous_positional_only = False
        if parameter.kind == "keyword-only" and keyword_marker:
            parts.append("*")
            keyword_marker = False
        text = {"var-positional": "*", "var-keyword": "**"}.get(parameter.kind, "") + parameter.name
        default = parameter.display_default
        if parameter.annotation is not None:
            text += f": {parameter.annotation}"
            text += f" = {default}" if default is not None else ""
        elif default is not None:
            text += f"={default}"
        parts.append(text)
        previous_positional_only = parameter.kind == "positional-only"
    if previous_positional_only:
        parts.append("/")
    return f"{flow.name}({', '.join(parts)})"


def run_command(flow: FlowInfo) -> str:
    """The command line that runs a flow without arguments (required ones are shown as NAME=...)."""
    target = f'"{flow.id}"' if " " in flow.id else flow.id
    arguments = "".join(f" --arg {p.name}=..." for p in caller_parameters(flow) if p.required)
    return f"wtk flow run {target}{arguments}"


def flow_result(flow: FlowInfo) -> dict[str, Any]:
    """One flow as the JSON ``flow list`` and the MCP ``list_flows`` tool return it."""
    reason = not_runnable_reason(flow)
    parameters = [
        {
            "name": p.name,
            "kind": p.kind,
            "annotation": p.annotation,
            "default": p.display_default,
            "required": p.required,
            "type": scalar_type(p),
            "settable": scalar_type(p) is not None,
        }
        for p in caller_parameters(flow)
    ]
    data: dict[str, Any] = {
        "id": flow.id,
        "name": flow.name,
        "file": flow.file,
        "signature": signature_text(flow),
        "parameters": parameters,
        "startPage": flow.start_page,
        "summary": flow.summary,
        "runnable": reason is None,
        "source": flow.source.to_dict(),
    }
    if reason is None:
        data["runCommand"] = run_command(flow)
    else:
        data["notRunnableReason"] = reason
    return data


def _rank(flow: FlowInfo, text: str) -> int | None:
    """0 for the flow's own name or id, 1 when its id has every word, 2 for any field, no match
    ``None``."""
    needle = text.strip().lower()
    words = needle.split()
    if not words:
        return 2
    if needle in (flow.name.lower(), flow.id.lower()):
        return 0
    identity = flow.id.lower()
    if all(word in identity for word in words):
        return 1
    fields = " ".join(
        [
            identity,
            (flow.summary or "").lower(),
            (flow.start_page or "").lower(),
            *(p.name.lower() for p in caller_parameters(flow)),
        ]
    )
    return 2 if all(word in fields for word in words) else None


def list_flows(inventory: Inventory, *, filters: FlowFilter | None = None) -> list[dict[str, Any]]:
    """The inventory's flows that pass ``filters``, best match first, then file and line order.

    Offline: nothing is imported, evaluated or run.
    """
    filters = filters or FlowFilter()
    ranked: list[tuple[int, int, FlowInfo]] = []
    for position, flow in enumerate(inventory.flows):
        rank = _rank(flow, filters.text) if filters.text is not None else 2
        if rank is None:
            continue
        if filters.runnable is not None and (not_runnable_reason(flow) is None) != filters.runnable:
            continue
        ranked.append((rank, position, flow))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [flow_result(flow) for _, _, flow in ranked]


# -- finding a flow --------------------------------------------------------------------------------


class FlowLookupError(Exception):
    """A flow target that names no single flow. ``code`` is ``invalid-target``, ``unknown-flow``
    or ``ambiguous-flow``; the message says what to do next."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _project_relative(text: str, root: Path) -> str | None:
    path = Path(text)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            return None
    return PurePosixPath(text.replace("\\", "/")).as_posix().removeprefix("./")


def find_flow(inventory: Inventory, target: str) -> FlowInfo:
    """The flow a target names: ``FILE::name`` (file relative to the project) or a bare name."""
    text = target.strip()
    if not text or text.startswith("::") or text.endswith("::"):
        raise FlowLookupError(
            "invalid-target",
            f"Invalid flow {target!r}: write FILE::name, e.g. flows/tour.py::tour.",
        )
    file_part, separator, name = text.partition("::")
    flows = inventory.flows
    if separator:
        file = _project_relative(file_part, inventory.root)
        if file is None:
            raise FlowLookupError(
                "invalid-target", "The flow file is outside the project. Use a path inside it."
            )
        matches = [f for f in flows if f.name == name and f.file == file]
        matches = matches or [f for f in flows if f.name == name and f.file.lower() == file.lower()]
    else:
        matches = [f for f in flows if f.name == text]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        ids = ", ".join(sorted(f.id for f in matches))
        raise FlowLookupError(
            "ambiguous-flow", f"More than one flow is named {text!r}: {ids}. Use FILE::name."
        )
    close = difflib.get_close_matches(text, [f.id for f in flows], n=3, cutoff=0.5)
    related = name if separator else text
    close += [
        f.id
        for f in flows
        if f.id not in close and (f.name == related if separator else related in f.id)
    ]
    hint = f" Did you mean {', '.join(close[:3])}?" if close else ""
    raise FlowLookupError(
        "unknown-flow", f"No flow {text!r} in this project.{hint} Run wtk flow list to see them."
    )


# -- arguments -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ArgumentIssue:
    """One reason the arguments cannot be used. Values are never echoed (they may be secrets)."""

    code: str  # missing | unknown | duplicate | malformed | mistyped | unsupported | too-long
    name: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "name": self.name, "message": self.message}


@dataclass(frozen=True)
class ArgumentCheck:
    """The typed values to pass, or what is wrong. ``defaults`` maps each omitted optional
    parameter to its default as source text (never evaluated)."""

    values: dict[str, str | int | float | bool]
    defaults: dict[str, str]
    issues: tuple[ArgumentIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues


_INT = re.compile(r"[+-]?\d{1,18}")
_FLOAT = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _coerce(
    kind: str, raw: object, name: str
) -> tuple[str | int | float | bool | None, ArgumentIssue | None]:
    """A value of the annotated type, or an issue. Text is parsed, a JSON value must be exact."""

    def mistyped(expected: str) -> tuple[None, ArgumentIssue]:
        return None, ArgumentIssue("mistyped", name, f"Argument {name!r} must be {expected}.")

    if isinstance(raw, str):
        if len(raw) > MAX_ARGUMENT_CHARS:
            return None, ArgumentIssue(
                "too-long",
                name,
                f"Argument {name!r} is longer than {MAX_ARGUMENT_CHARS} characters.",
            )
        text = raw.strip()
        if kind == "str":
            return raw, None
        if kind == "int":
            return (int(text), None) if _INT.fullmatch(text) else mistyped("a whole number")
        if kind == "float":
            if _FLOAT.fullmatch(text) and math.isfinite(float(text)):
                return float(text), None
            return mistyped("a number")
        if text.lower() in ("true", "false"):
            return text.lower() == "true", None
        return mistyped("true or false")
    if kind == "str":
        return mistyped("text")
    if kind == "int" and type(raw) is int:
        return raw, None
    if kind == "float" and type(raw) in (int, float) and math.isfinite(float(raw)):  # pyright: ignore[reportArgumentType]
        return float(raw), None  # pyright: ignore[reportArgumentType]
    if kind == "bool" and type(raw) is bool:
        return raw, None
    return mistyped({"int": "a whole number", "float": "a number", "bool": "true or false"}[kind])


def parse_assignments(items: Sequence[str]) -> tuple[dict[str, str], list[ArgumentIssue]]:
    """Split ``NAME=VALUE`` items at the first ``=``; a repeated or malformed name is an issue."""
    found: dict[str, str] = {}
    issues: list[ArgumentIssue] = []
    for item in items:
        name, separator, value = item.partition("=")
        name = name.strip()
        if not separator or not name.isidentifier():
            issues.append(
                ArgumentIssue("malformed", name or item[:40], "Write each argument as NAME=VALUE.")
            )
        elif name in found:
            issues.append(ArgumentIssue("duplicate", name, f"Argument {name!r} is given twice."))
        else:
            found[name] = value
    return found, issues


def validate_flow_arguments(
    flow: FlowInfo, raw_args: Sequence[str] | Mapping[str, object]
) -> ArgumentCheck:
    """Check arguments against the flow's static signature; nothing is imported or evaluated.

    ``raw_args`` is ``NAME=VALUE`` text (command line) or a name-to-value mapping (a tool call:
    text is parsed per annotation, other values must already have exactly the annotated type).
    Only ``str``, ``int``, ``float`` and ``bool`` annotations can be supplied. Defaults stay
    source text in ``defaults``. Missing required, unknown, repeated, malformed and mistyped
    arguments are all reported, in parameter order, not just the first.
    """
    issues: list[ArgumentIssue] = []
    if isinstance(raw_args, Mapping):
        supplied: dict[str, object] = dict(raw_args)
    else:
        parsed, issues = parse_assignments(raw_args)
        supplied = dict(parsed)
    parameters = {p.name: p for p in caller_parameters(flow)}
    values: dict[str, str | int | float | bool] = {}
    defaults: dict[str, str] = {}
    for name in sorted(set(supplied) - set(parameters)):
        close = difflib.get_close_matches(name, list(parameters), n=1)
        hint = f" Did you mean {close[0]!r}?" if close else ""
        issues.append(ArgumentIssue("unknown", name, f"The flow has no parameter {name!r}.{hint}"))
    for name, parameter in parameters.items():
        if name not in supplied:
            if parameter.required:
                issues.append(
                    ArgumentIssue(
                        "missing", name, f"Argument {name!r} is required: add --arg {name}=VALUE."
                    )
                )
            elif parameter.default is not None:
                defaults[name] = parameter.default
            continue
        kind = scalar_type(parameter)
        if kind is None:
            issues.append(
                ArgumentIssue(
                    "unsupported",
                    name,
                    f"Parameter {name!r} cannot be supplied: only str, int, float and bool "
                    "parameters can.",
                )
            )
            continue
        value, issue = _coerce(kind, supplied[name], name)
        if issue is not None:
            issues.append(issue)
        elif value is not None:
            values[name] = value
    return ArgumentCheck(values, defaults, tuple(issues))


# -- running ---------------------------------------------------------------------------------------

_SECRET_PAIR = re.compile(
    r"""(?ix)\b(pass(?:word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|authorization|credential)s?\b
    (?P<sep>['"]?\s*[:=]\s*)(?P<value>"[^"]*"|'[^']*'|[^\s,;)}\]]+)"""
)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_WINDOWS_PATH = re.compile(
    r"""(?<![\w])[A-Za-z]:[\\/](?:[^\s"'<>|*?:();,]|\s(?=[^\s"'<>|*?:();,]*[\\/]))*"""
)
_UNC_PATH = re.compile(r"""\\\\[^\s\\"'<>|*?]+\\[^\s"'<>|*?:();,]+""")
_POSIX_PATH = re.compile(r"(?<![\w:/.\\-])/(?:[\w.@+-]+/)+[\w.@+-]*")


def sanitize_text(
    text: str, root: Path, secrets: Sequence[str] = (), limit: int = MAX_MESSAGE_CHARS
) -> str:
    """Make a message from project code or the application safe to report.

    Paths inside the project become project-relative; any other absolute path becomes ``<path>``.
    The given ``secrets`` (argument values of sensitive parameters), ``password: ...`` style
    pairs and bearer tokens become ``<redacted>``. The result is cut to ``limit`` characters.
    """
    values = sorted({s for s in secrets if s}, key=len, reverse=True)
    marker = next(
        (
            candidate
            for candidate in ("<redacted>", "<hidden>", "[removed]", "***")
            if not any(secret in candidate for secret in values)
        ),
        "",
    )
    for secret in values:
        text = text.replace(secret, marker)
    prefixes: set[str] = set()
    for base in (root, root.resolve()):
        prefixes.add(base.as_posix())
        prefixes.add(str(base))
        prefixes.add(str(base).replace("\\", "\\\\"))
    for prefix in sorted(prefixes, key=len, reverse=True):
        text = re.sub(re.escape(prefix) + r"(?:[\\/]+|(?![\w.-]))", "", text, flags=re.IGNORECASE)
    text = _WINDOWS_PATH.sub("<path>", text)
    text = _UNC_PATH.sub("<path>", text)
    text = _POSIX_PATH.sub("<path>", text)
    text = _SECRET_PAIR.sub(lambda m: f"{m[0][: m.start('value') - m.start()]}{marker}", text)
    text = _BEARER.sub(lambda m: f"{m[1]} {marker}", text)
    for secret in values:
        text = text.replace(secret, marker)
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


@dataclass(frozen=True)
class FlowRun:
    """What happened when a flow was run once."""

    flow: FlowInfo
    status: RunStatus
    duration_ms: float
    timeout_seconds: float
    message: str | None
    output: str
    output_chars: int
    output_truncated: bool
    supplied: tuple[str, ...]
    defaulted: tuple[str, ...]
    references_invalidated: bool = False

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "flow": self.flow.id,
            "status": self.status,
            "durationMs": round(self.duration_ms, 1),
            "timeoutSeconds": self.timeout_seconds,
            "arguments": {"supplied": list(self.supplied), "defaulted": list(self.defaulted)},
            "output": {
                "text": self.output,
                "chars": self.output_chars,
                "truncated": self.output_truncated,
            },
        }
        if self.message is not None:
            data["message"] = self.message
        data.update(post_run_notice(self.flow, references_invalidated=self.references_invalidated))
        return data


def post_run_notice(flow: FlowInfo, *, references_invalidated: bool = False) -> dict[str, Any]:
    """The ``invalidated`` and ``navigation`` parts every run outcome carries."""
    if flow.start_page is not None:
        hint = (
            f"The flow starts on {flow.start_page}. It may have ended on another page: "
            "inspect the window to see where."
        )
    else:
        hint = "The page the flow starts on is not known. Inspect the window to see where it ended."
    return {
        "invalidated": {
            "references": references_invalidated,
            "liveLookups": False,
            "message": (
                "Earlier references were invalidated. Inspect again before using controls."
                if references_invalidated
                else (
                    "Earlier references were not invalidated automatically and must not be reused. "
                    "Inspect again before using controls."
                )
            ),
            "reinspect": REINSPECT_COMMAND,
        },
        "navigation": {"startPage": flow.start_page, "hint": hint},
    }


DEFAULT_WITHHELD = "Output withheld because a sensitive default was used."


def withholds_output(check: ArgumentCheck) -> bool:
    """Whether a run must withhold project output: an omitted sensitive parameter's default
    is evaluated only in the flow, so its value is unknown and cannot be hidden by search."""
    return any(is_sensitive_name(name) for name in check.defaults)


def withheld_text(secrets: Sequence[str], *, default_used: bool = False) -> str:
    """Explain withheld details without reproducing a supplied sensitive value."""
    candidates = (
        DEFAULT_WITHHELD
        if default_used
        else "Output withheld because a sensitive argument is shorter than four characters.",
        "Output hidden: short password.",
        "Text withheld: tiny private input.",
        "Output not shown: short password.",
    )
    values = [value for value in secrets if value]
    for candidate in candidates:
        if not any(value in candidate for value in values):
            return candidate
    text = candidates[0]
    while any(value in text for value in values):
        for value in values:
            text = text.replace(value, "")
    return text


def _secret_values(check: ArgumentCheck) -> list[str]:
    return [
        str(value) for name, value in check.values.items() if is_sensitive_name(name) and str(value)
    ]


def _stop_child(child: subprocess.Popen[str]) -> None:
    """Stop only the runner and its descendants, never the pre-existing application."""
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
    else:
        import signal

        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGKILL)
    if child.poll() is None:
        child.kill()
    child.wait()


def run_flow(
    app: App,
    loader: ModuleLoader,
    flow: FlowInfo,
    check: ArgumentCheck,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cancel: threading.Event | None = None,
    managed_denial: str | None = None,
) -> FlowRun:
    """Run trusted project code once in a child attached to the existing application.

    ``managed_denial`` refuses the WPF inspector in the child with that reason (a host whose
    user did not grant it).

    Timeout or cancellation stops the child and descendants. The application is left running and
    may be part-way through the flow. Output and exception text are sanitized; when a supplied
    sensitive value is shorter than four characters, or a sensitive parameter keeps its default,
    project output and messages are withheld.
    """
    from wintestkit import runtime
    from wintestkit.live import generations
    from wintestkit.live.inspection import app_pids, process_start

    if not 0 < timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"timeout must be between 0 and {MAX_TIMEOUT_SECONDS:g} seconds")
    root = loader.root
    secrets = _secret_values(check)
    default_used = withholds_output(check)
    withhold = default_used or any(len(value) < 4 for value in secrets)
    started = time.monotonic()
    status: RunStatus = "failed"
    message: str | None = None
    output = ""
    output_chars = 0
    output_truncated = False
    invalidated = False
    child_started = False
    child: subprocess.Popen[str] | None = None
    pids = app_pids(app)
    primary = list(app.pids) if pids is not None else []
    companions = sorted(set(pids or ()) - set(primary))
    identities = {pid: process_start(pid) for pid in pids or ()}
    try:
        if cancel is not None and cancel.is_set():
            status, message = "cancelled", "The run was cancelled before it started."
        elif not primary:
            message = "The application's process IDs are unavailable. Attach again and retry."
        else:
            runtime.detach_inspector_pids(pids or ())
            request = {
                "config": asdict(loader.cfg),
                "primary": primary,
                "companions": companions,
                "identities": identities,
                "process_name": app.process_name,
                "flow_file": flow.file,
                "flow_name": flow.name,
                "arguments": check.values,
                "secrets": secrets,
                "withhold_output": withhold,
                "default_used": default_used,
                "managed_denial": managed_denial,
            }
            with tempfile.TemporaryDirectory(prefix="wtk-flow-") as directory:
                request_path = Path(directory) / "request.json"
                result_path = Path(directory) / "result.json"
                request_path.write_text(json.dumps(request, default=str), encoding="utf-8")
                options: dict[str, Any] = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                    "close_fds": True,
                }
                if os.name == "nt":
                    options["creationflags"] = subprocess.CREATE_NO_WINDOW
                else:
                    options["start_new_session"] = True
                child = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "wintestkit.flow_child",
                        str(request_path),
                        str(result_path),
                    ],
                    **options,
                )
                child_started = True
                while child.poll() is None:
                    if cancel is not None and cancel.is_set():
                        status = "cancelled"
                        message = (
                            "The flow was stopped; the application may be part-way through it."
                        )
                        _stop_child(child)
                        break
                    remaining = timeout - (time.monotonic() - started)
                    if remaining <= 0:
                        status = "timeout"
                        message = (
                            "The flow was stopped at the time limit; "
                            "the application may be part-way through it."
                        )
                        _stop_child(child)
                        break
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        child.wait(timeout=min(remaining, 0.05))
                else:
                    if child.returncode != 0:
                        message = (
                            "The flow runner stopped unexpectedly. "
                            "Inspect the application and try again."
                        )
                    else:
                        try:
                            raw: object = json.loads(result_path.read_text(encoding="utf-8"))
                            if not isinstance(raw, dict):
                                raise ValueError("invalid result")
                            data = cast(dict[str, Any], raw)
                            if data.get("status") not in (
                                "passed",
                                "failed",
                                "cancelled",
                            ):
                                raise ValueError("invalid result")
                            if not (
                                isinstance(data.get("output"), str)
                                and isinstance(data.get("output_chars"), int)
                                and isinstance(data.get("output_truncated"), bool)
                                and (
                                    data.get("message") is None or isinstance(data["message"], str)
                                )
                            ):
                                raise ValueError("invalid result")
                            status = cast(RunStatus, data["status"])
                            message = data.get("message")
                            output = data["output"]
                            output_chars = data["output_chars"]
                            output_truncated = data["output_truncated"]
                        except (OSError, ValueError, KeyError, TypeError):
                            status, message, output = (
                                "failed",
                                "The flow runner returned an invalid result.",
                                "",
                            )
                            output_chars, output_truncated = 0, False
    except KeyboardInterrupt:
        if child is not None and child.poll() is None:
            _stop_child(child)
        status, message = (
            "cancelled",
            "The flow was stopped; the application may be part-way through it.",
        )
    except Exception as exc:
        if child is not None and child.poll() is None:
            _stop_child(child)
        status, message = "failed", f"Could not run the flow: {exc}"
    finally:
        if child_started:
            invalidated = bool(pids)
            for pid, start in identities.items():
                if start is None:
                    invalidated = False
                else:
                    try:
                        if not generations.record_navigation(pid, start):
                            invalidated = False
                    except Exception:
                        invalidated = False
    if withhold:
        output = withheld_text(secrets, default_used=default_used)
        if message is not None:
            message = withheld_text(secrets, default_used=default_used)
    else:
        message = sanitize_text(message, root, secrets) if message is not None else None
        output = sanitize_text(output, root, secrets, MAX_OUTPUT_CHARS)
    return FlowRun(
        flow=flow,
        status=status,
        duration_ms=(time.monotonic() - started) * 1000,
        timeout_seconds=timeout,
        message=message,
        output=output,
        output_chars=output_chars,
        output_truncated=output_truncated,
        supplied=tuple(check.values),
        defaulted=tuple(check.defaults),
        references_invalidated=invalidated,
    )
