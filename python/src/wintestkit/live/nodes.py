"""What one inspected control looks like, and the filters that select controls.

Pure data and matching: nothing here reads the desktop. A node keeps only what an agent can act
on (identity, state, geometry, patterns); values of password and other sensitive controls are
withheld here, once, so no later layer can serialize them by mistake.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from wintestkit.engine.locator import match_value
from wintestkit.uia.constants import CONTROL_TYPES
from wintestkit.uia.element import Rect

Backend = Literal["uia", "wpf"]
Matcher = str | re.Pattern[str]

#: Words that mark a control (by name, id or type) as carrying a secret. Matching is by
#: substring, case-insensitive; the control's values are then never read into a node.
SENSITIVE_WORDS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "credential",
    "connectionstring",
    "apikey",
    "privatekey",
)


def is_sensitive_text(*parts: str | None) -> bool:
    """Whether any of ``parts`` names a secret (``"txtPassword"``, ``"ApiKeyBox"``)."""
    lowered = " ".join(part for part in parts if part).lower()
    return any(word in lowered for word in SENSITIVE_WORDS)


def parse_matcher(value: str, what: str) -> Matcher:
    """``text`` matches exactly; ``/pattern/`` is a regular expression (``re.search``)."""
    if len(value) >= 2 and value.startswith("/") and value.endswith("/"):
        try:
            return re.compile(value[1:-1])
        except re.error as exc:
            raise ValueError(
                f"The {what} pattern is invalid. Check the pattern and try again."
            ) from exc
    return value


def matcher_text(matcher: Matcher) -> str:
    """The text a matcher was written as (``/pattern/`` for a regular expression)."""
    return matcher if isinstance(matcher, str) else f"/{matcher.pattern}/"


def parse_control_type(value: str) -> str:
    """The canonical control type name for ``value`` (case-insensitive)."""
    lowered = value.strip().lower()
    for name in CONTROL_TYPES:
        if name.lower() == lowered:
            return name
    raise ValueError(
        f"The control type {value!r} is unknown. Use a UI Automation type such as Button, Edit "
        "or ListItem."
    )


@dataclass(frozen=True)
class NodeView:
    """One control as read from the live tree, with sensitive values already withheld."""

    backend: Backend
    depth: int
    control_type: str
    automation_id: str
    #: ``None`` when the name is withheld (sensitive control).
    name: str | None
    class_name: str
    framework_id: str
    process_id: int
    enabled: bool
    offscreen: bool
    rect: Rect | None
    #: A UI Automation runtime id; ``None`` for an object without a UI Automation peer.
    runtime_id: str | None
    native_window_handle: int = 0
    #: WPF objects: the runtime type name, full type name, x:Name, NameText and label step.
    type_name: str | None = None
    full_type_name: str | None = None
    x_name: str | None = None
    text: str | None = None
    label: str | None = None
    patterns: tuple[str, ...] | None = None
    #: The properties withheld because the control is sensitive (``"name"``, ``"text"``).
    redacted: tuple[str, ...] = ()

    @property
    def peerless(self) -> bool:
        """A WPF object that has no UI Automation peer (it is only in the object tree)."""
        return self.backend == "wpf" and self.runtime_id is None

    @property
    def visible(self) -> bool:
        """It has a non-empty rectangle and is not off screen."""
        return self.rect is not None and not self.offscreen

    def descriptor(self) -> dict[str, str]:
        """The compact form used for ancestors: only the identifying fields that are set."""
        fields = (
            ("controlType", self.control_type),
            ("automationId", self.automation_id),
            ("name", self.name or ""),
            ("className", self.class_name),
            ("typeName", self.type_name or ""),
            ("label", self.label or ""),
        )
        return {key: value for key, value in fields if value}

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "backend": self.backend,
            "depth": self.depth,
            "controlType": self.control_type,
            "automationId": self.automation_id,
            "name": self.name,
            "className": self.class_name,
            "frameworkId": self.framework_id,
            "processId": self.process_id,
            "enabled": self.enabled,
            "offscreen": self.offscreen,
            "visible": self.visible,
            "rect": self.rect.to_dict() if self.rect is not None else None,
            "runtimeId": self.runtime_id,
        }
        if self.native_window_handle:
            data["nativeWindowHandle"] = self.native_window_handle
        if self.backend == "wpf":
            data["peerless"] = self.peerless
            data["typeName"] = self.type_name
            data["fullTypeName"] = self.full_type_name
            data["xName"] = self.x_name or None
            data["text"] = self.text
            data["label"] = self.label
        if self.patterns is not None:
            data["patterns"] = list(self.patterns)
        if self.redacted:
            data["redacted"] = list(self.redacted)
        return data


def fingerprint_fields(view: NodeView) -> tuple[str, str, str, str, str]:
    """The identity a reference remembers: type, id, name, class and (WPF) runtime type."""
    return (
        view.control_type,
        view.automation_id,
        view.name or "",
        view.class_name,
        view.type_name or "",
    )


def descriptor_fields(descriptor: Mapping[str, str]) -> tuple[str, str, str, str, str]:
    return (
        descriptor.get("controlType", ""),
        descriptor.get("automationId", ""),
        descriptor.get("name", ""),
        descriptor.get("className", ""),
        descriptor.get("typeName", ""),
    )


@dataclass(frozen=True)
class NodeFilter:
    """The consistent filters of ``wtk inspect`` and the target grammar. All set filters apply."""

    automation_id: Matcher | None = None
    name: Matcher | None = None
    control_type: str | None = None
    class_name: Matcher | None = None
    search: str | None = None

    @property
    def active(self) -> bool:
        return any(
            value is not None
            for value in (
                self.automation_id,
                self.name,
                self.control_type,
                self.class_name,
                self.search,
            )
        )

    def matches(self, view: NodeView) -> bool:
        if self.automation_id is not None and not match_value(
            self.automation_id, view.automation_id
        ):
            return False
        if self.name is not None and (view.name is None or not match_value(self.name, view.name)):
            return False
        if self.control_type is not None and view.control_type != self.control_type:
            return False
        if self.class_name is not None and not match_value(self.class_name, view.class_name):
            return False
        if self.search is not None:
            needle = self.search.lower()
            haystack = (
                view.control_type,
                view.automation_id,
                view.name or "",
                view.class_name,
                view.type_name or "",
                view.x_name or "",
                view.text or "",
            )
            if not any(needle in part.lower() for part in haystack):
                return False
        return True

    def to_dict(self) -> dict[str, str]:
        data: dict[str, str] = {}
        if self.automation_id is not None:
            data["automationId"] = matcher_text(self.automation_id)
        if self.name is not None:
            data["name"] = matcher_text(self.name)
        if self.control_type is not None:
            data["type"] = self.control_type
        if self.class_name is not None:
            data["className"] = matcher_text(self.class_name)
        if self.search is not None:
            data["search"] = self.search
        return data
