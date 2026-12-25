"""The JSON document that agent-facing commands print with ``--json``.

Every such command writes exactly one parseable document to stdout, including when it fails for
an operational reason (bad target, no application, internal error); progress and logging go to
stderr. The document has the same top-level shape for every command:

``version``
    :data:`SCHEMA_VERSION`, bumped only when an existing field changes meaning.
``command``
    The sub-command that produced it, e.g. ``"find"``.
``status``
    ``"ok"`` (finished, results present), ``"empty"`` (finished, nothing to report),
    ``"partial"`` (results may be missing: see ``complete``, ``truncated`` and ``diagnostics``)
    or ``"error"`` (the operation did not run; see ``error``).
``complete``
    ``True`` only when every input the command was asked to consider was considered. An
    incomplete answer never proves absence.
``results``
    Command-specific list (or object) of results.
``diagnostics``
    Things the caller should know: parse failures, skipped files, budgets.
``truncated``
    Present when output or traversal stopped at a limit; says which limit and, when known, the
    total.
``continuation``
    Present when the caller can ask for more, e.g. a command line or a token.
``error``
    Present only with ``status: "error"``: ``{"code": ..., "message": ...}``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from wintestkit.commands import common

log = logging.getLogger("wintestkit.envelope")

SCHEMA_VERSION = 1

Status = Literal["ok", "empty", "partial", "error"]
Severity = Literal["info", "warning", "error"]


@dataclass(frozen=True)
class Diagnostic:
    """Something the caller should know about the answer (not a result)."""

    code: str
    message: str
    severity: Severity = "warning"
    file: str | None = None
    range: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.file is not None:
            data["file"] = self.file
        if self.range is not None:
            data["range"] = dict(self.range)
        return data


@dataclass(frozen=True)
class Truncation:
    """Why output or traversal stopped early.

    ``reason`` is a short code such as ``"limit"``, ``"max-nodes"``, ``"max-depth"``,
    ``"timeout"`` or ``"path-budget"``. ``total`` is ``None`` when the full count is unknown.
    """

    reason: str
    limit: int | None = None
    total: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"reason": self.reason}
        if self.limit is not None:
            data["limit"] = self.limit
        if self.total is not None:
            data["total"] = self.total
        return data


def document(
    command: str,
    *,
    results: Sequence[Any] | Mapping[str, Any],
    status: Status | None = None,
    complete: bool = True,
    diagnostics: Sequence[Diagnostic] = (),
    truncated: Truncation | None = None,
    continuation: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Build the document for a command that ran.

    ``status`` defaults to ``"partial"`` when the answer is incomplete or truncated, else to
    ``"ok"`` or ``"empty"`` depending on whether ``results`` has anything in it. A truncated
    answer is never complete: ``truncated`` forces ``complete`` to ``False``. ``extra`` adds
    command-specific top-level fields (camelCase keys).
    """
    if truncated is not None:
        complete = False
    if status is None:
        if not complete or truncated is not None:
            status = "partial"
        else:
            status = "ok" if len(results) else "empty"
    data: dict[str, Any] = {
        "version": SCHEMA_VERSION,
        "command": command,
        "status": status,
        "complete": complete,
        "results": list(results) if not isinstance(results, Mapping) else dict(results),
        "diagnostics": [diagnostic.to_dict() for diagnostic in diagnostics],
    }
    if truncated is not None:
        data["truncated"] = truncated.to_dict()
    if continuation is not None:
        data["continuation"] = continuation
    for key, value in extra.items():
        if key in data:
            raise ValueError(f"extra field {key!r} would replace a standard field")
        data[key] = value
    return data


def error_document(
    command: str,
    *,
    code: str,
    message: str,
    diagnostics: Sequence[Diagnostic] = (),
) -> dict[str, Any]:
    """Build the document for a command that could not run."""
    data = document(
        command,
        results=[],
        status="error",
        complete=False,
        diagnostics=diagnostics,
    )
    data["error"] = {"code": code, "message": message}
    return data


def emit(data: Mapping[str, Any], *, pretty: bool = False) -> None:
    """Write one document to stdout."""
    common.print_json(dict(data), pretty=pretty)


def run_json(command: str, body: Callable[[], tuple[dict[str, Any], int]]) -> int:
    """Run ``body`` and print its document; print an error document instead if it raises.

    ``body`` returns ``(document, exit_code)``. Failures map to the CLI's usual exit codes:
    usage/target/config errors to 2, environment errors to 3, other WinTestKit errors to 1 and
    anything unexpected to 4. The message of an unexpected error is not printed (it may carry
    paths or values from the application); it is logged at debug level instead.
    """
    from wintestkit.errors import (
        AppNotRunningError,
        ConfigError,
        EnvironmentNotReadyError,
        WtkError,
    )
    from wintestkit.targets import TargetError

    try:
        data, exit_code = body()
    except common.CommandError as exc:
        code = exc.error or {
            common.EXIT_USAGE: "usage",
            common.EXIT_ENVIRONMENT: "environment",
        }.get(exc.code, "failure")
        emit(error_document(command, code=code, message=str(exc)))
        return exc.code
    except TargetError as exc:
        emit(error_document(command, code="target", message=str(exc)))
        return common.EXIT_USAGE
    except ConfigError as exc:
        emit(error_document(command, code="config", message=str(exc)))
        return common.EXIT_USAGE
    except AppNotRunningError:
        emit(
            error_document(
                command,
                code="app-not-running",
                message="The app isn't running. Start it and try again.",
            )
        )
        return common.EXIT_ENVIRONMENT
    except EnvironmentNotReadyError:
        emit(
            error_document(
                command,
                code="environment",
                message="The environment is not ready. Run wtk doctor to check it.",
            )
        )
        return common.EXIT_ENVIRONMENT
    except WtkError as exc:
        emit(error_document(command, code="failure", message=str(exc)))
        return common.EXIT_FAILURE
    except KeyboardInterrupt:
        emit(error_document(command, code="cancelled", message="Cancelled."))
        return 130
    except Exception:
        log.debug("%s failed", command, exc_info=True)
        emit(
            error_document(
                command,
                code="internal",
                message="The command could not finish. Run it with --log-level debug for details.",
            )
        )
        return common.EXIT_INTERNAL
    emit(data)
    return exit_code
