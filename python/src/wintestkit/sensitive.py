"""Which parameter names hold sensitive values (passwords, tokens, keys).

One rule for every place that shows or runs a flow or intent: a default of such a parameter is
never displayed, and a run that relies on it withholds the flow's output. The rule errs on the
side of hiding (``keyboard`` matches ``key``).
"""

from __future__ import annotations

import re

REDACTED = "<redacted>"

_SENSITIVE_NAME = re.compile(r"pass|pwd|secret|token|key|credential|auth", re.IGNORECASE)


def is_sensitive_name(name: str) -> bool:
    """Whether a parameter called ``name`` may hold a secret."""
    return bool(_SENSITIVE_NAME.search(name))
