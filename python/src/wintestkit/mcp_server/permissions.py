"""What the server may do, decided once at startup and checked on every call.

Capabilities, from the least to the most powerful:

``(none)``
    Static, read-only, offline tools within the project root. Always on.
``inspect`` (``--allow-inspect``)
    Read-only UI Automation inspection of the configured application.
``managed`` (``--allow-managed``)
    The WPF inspector (managed object tree). Implies ``inspect``.
``trust`` (``--trust-project``)
    Importing project modules, which runs project code (page classes, decorators, module-level
    statements). It is not sandboxed: a trusted project can do anything the user can.
``run-flow`` (``--allow-run-flow``)
    State-changing ``run_flow``. Needs ``trust`` and ``inspect``.

A tool declares the capabilities it needs; the server lists it only when all are granted and
refuses a call that lacks one with a structured error that names the flag. Arguments of a call
are data: nothing in them can add a capability.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Capability = Literal["inspect", "managed", "trust", "run-flow"]

CAPABILITIES: tuple[Capability, ...] = ("inspect", "managed", "trust", "run-flow")

FLAGS: dict[Capability, str] = {
    "inspect": "--allow-inspect",
    "managed": "--allow-managed",
    "trust": "--trust-project",
    "run-flow": "--allow-run-flow",
}

MEANING: dict[Capability, str] = {
    "inspect": "read-only inspection of the application's UI",
    "managed": "the WPF inspector (managed object tree)",
    "trust": "importing project modules, which runs project code",
    "run-flow": "running flows, which changes the application's state",
}


class PermissionConfigError(ValueError):
    """The startup flags contradict each other (a message that says which flag to add)."""


@dataclass(frozen=True)
class Permissions:
    """The capabilities granted at startup. Build it with :meth:`from_flags`."""

    inspect: bool = False
    managed: bool = False
    trust: bool = False
    run_flow: bool = False

    @classmethod
    def from_flags(
        cls,
        *,
        allow_inspect: bool = False,
        allow_managed: bool = False,
        trust_project: bool = False,
        allow_run_flow: bool = False,
    ) -> Permissions:
        """The permissions the flags give, or :class:`PermissionConfigError` when they conflict.

        ``--allow-managed`` implies ``--allow-inspect``. ``--allow-run-flow`` needs
        ``--trust-project`` and inspection (``--allow-inspect`` or ``--allow-managed``).
        """
        inspect = allow_inspect or allow_managed
        if allow_run_flow:
            missing = [
                flag
                for flag, given in (
                    ("--trust-project", trust_project),
                    ("--allow-inspect", inspect),
                )
                if not given
            ]
            if missing:
                raise PermissionConfigError(
                    f"--allow-run-flow also needs {' and '.join(missing)}. Add "
                    f"{'them' if len(missing) > 1 else 'it'} or drop --allow-run-flow."
                )
        return cls(inspect, allow_managed, trust_project, allow_run_flow)

    def has(self, capability: Capability) -> bool:
        if capability == "inspect":
            return self.inspect
        if capability == "managed":
            return self.managed
        if capability == "trust":
            return self.trust
        return self.run_flow

    def missing(self, needs: Iterable[Capability]) -> tuple[Capability, ...]:
        """The capabilities of ``needs`` that are not granted, in a fixed order."""
        wanted = set(needs)
        return tuple(item for item in CAPABILITIES if item in wanted and not self.has(item))

    def granted(self) -> tuple[Capability, ...]:
        return tuple(item for item in CAPABILITIES if self.has(item))

    def flags(self) -> tuple[str, ...]:
        """The flags that name the granted capabilities (managed access also grants inspect)."""
        return tuple(FLAGS[item] for item in self.granted())


def flags_text(needs: Iterable[Capability]) -> str:
    """``--allow-inspect and --trust-project``: the flags of ``needs`` as plain text."""
    flags = [FLAGS[item] for item in CAPABILITIES if item in set(needs)]
    return " and ".join(flags)
