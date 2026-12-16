"""Private subprocess protocol for running one trusted flow against an existing app."""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

from wintestkit import runtime
from wintestkit.app import App
from wintestkit.config import AppConfig, InspectorConfig, WtkConfig
from wintestkit.flows_service import MAX_OUTPUT_CHARS, sanitize_text, withheld_text
from wintestkit.live.inspection import process_start
from wintestkit.targets import ModuleLoader, run_flow


class _Capture(io.TextIOBase):
    """Collects what a flow prints, keeping the first ``limit`` characters."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.parts: list[str] = []
        self.kept = 0
        self.total = 0

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        self.total += len(text)
        room = self.limit - self.kept
        if room > 0:
            piece = text[:room]
            self.parts.append(piece)
            self.kept += len(piece)
        return len(text)

    @property
    def text(self) -> str:
        return "".join(self.parts)


class _AttachedApp(App):
    """A snapshot of the caller's application process group, never a new launch."""

    def __init__(
        self, name: str, primary: list[int], companions: list[int], identities: dict[str, Any]
    ) -> None:
        super().__init__(name, pinned_pid=primary[0], by_name=False)
        self._flow_primary = primary
        self._flow_companions = companions
        self._flow_identities = identities

    def _live(self, pids: list[int]) -> list[int]:
        return [
            pid
            for pid in pids
            if self._flow_identities.get(str(pid)) is not None
            and process_start(pid) == self._flow_identities[str(pid)]
        ]

    @property
    def pids(self) -> list[int]:
        return self._live(self._flow_primary)

    @property
    def companion_pids(self) -> list[int]:
        return self._live(self._flow_companions)

    def companion_processes(self) -> dict[str, list[int]]:
        return {"companions": self.companion_pids}


def _attach_application(request: dict[str, Any]) -> App:
    app = _AttachedApp(
        request["process_name"], request["primary"], request["companions"], request["identities"]
    )
    if not app.pids:
        raise RuntimeError("The application's process is no longer available. Attach again.")
    return app


def _config(raw: dict[str, Any]) -> WtkConfig:
    data = dict(raw)
    data["root"] = Path(data["root"])
    data["report_dir"] = Path(data["report_dir"])
    data["python_paths"] = tuple(Path(p) for p in data["python_paths"])
    if data["app"] is not None:
        app = dict(data["app"])
        for key in ("path", "cwd"):
            if app[key] is not None:
                app[key] = Path(app[key])
        app["args"] = tuple(app["args"])
        app["companions"] = tuple(app["companions"])
        data["app"] = AppConfig(**app)
    inspector = dict(data["inspector"])
    inspector["redact_names"] = tuple(inspector["redact_names"])
    inspector["writes_allow"] = tuple(inspector["writes_allow"])
    data["inspector"] = InspectorConfig(**inspector)
    return WtkConfig(**data)


def execute(request: dict[str, Any]) -> dict[str, Any]:
    cfg = _config(request["config"])
    secrets: list[str] = request["secrets"]
    default_used = bool(request.get("default_used"))
    withhold = bool(request.get("withhold_output")) or any(len(value) < 4 for value in secrets)
    capture = _Capture(MAX_OUTPUT_CHARS + max(map(len, secrets), default=0))
    status = "failed"
    message: str | None = None
    try:
        denial = request.get("managed_denial")
        with (
            contextlib.redirect_stdout(capture),
            contextlib.redirect_stderr(capture),
            runtime.config_scope(cfg),
            runtime.managed_denied(denial) if denial else contextlib.nullcontext(),
        ):
            app = _attach_application(request)
            loader = ModuleLoader(cfg)
            result = run_flow(
                app,
                loader,
                cfg.root / request["flow_file"],
                request["flow_name"],
                request["arguments"],
            )
            status, message = result.status, result.message
    except KeyboardInterrupt:
        status, message = (
            "cancelled",
            "The flow was cancelled; the application may be part-way through it.",
        )
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
    finally:
        runtime.close_inspector_sessions()
    if withhold:
        output = withheld_text(secrets, default_used=default_used)
        if message is not None:
            message = withheld_text(secrets, default_used=default_used)
    else:
        output = sanitize_text(capture.text, cfg.root, secrets, MAX_OUTPUT_CHARS)
        if message is not None:
            message = sanitize_text(message, cfg.root, secrets)
    return {
        "status": status,
        "message": message,
        "output": output,
        "output_chars": capture.total,
        "output_truncated": capture.total > MAX_OUTPUT_CHARS,
    }


def main() -> None:
    request_path, result_path = map(Path, sys.argv[1:3])
    request = json.loads(request_path.read_text(encoding="utf-8"))
    result = execute(request)
    result_path.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    main()
