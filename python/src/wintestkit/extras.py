"""The packages of the optional extras, and whether the installed versions are new enough."""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import metadata

#: The package an extra installs, with the name of the extra.
EXTRAS = {"mcp": "mcp", "playwright": "web"}


@dataclass(frozen=True)
class TooOld:
    """An installed package that is older than the version the extra asks for."""

    package: str
    installed: str
    needed: str

    @property
    def problem(self) -> str:
        return (
            f"The {self.package} package here is {self.installed}; WinTestKit needs {self.needed}."
        )

    @property
    def command(self) -> str:
        return f'pip install --pre "wintestkit[{EXTRAS[self.package]}]"'


def installed_version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def _needed(package: str) -> str | None:
    try:
        requirements = metadata.requires("wintestkit") or []
    except metadata.PackageNotFoundError:  # run from its source without being installed
        return None
    for requirement in requirements:
        match = re.match(rf"{package}\s*==\s*([\w.]+)", requirement)
        if match:
            return match[1]
    return None


def _release(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])


def too_old(package: str) -> TooOld | None:
    """The installed ``package`` when it is older than WinTestKit needs, else ``None``."""
    installed, needed = installed_version(package), _needed(package)
    if installed is None or needed is None or _release(installed) >= _release(needed):
        return None
    return TooOld(package, installed, needed)
