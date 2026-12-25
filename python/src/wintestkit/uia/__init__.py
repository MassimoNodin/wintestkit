"""Low-level UI Automation access (COM bootstrap, element wrappers, input)."""

import sys as _sys

from wintestkit.uia import dpi as _dpi

# comtypes reads this when it is imported, and then chooses the COM apartment of the main thread.
# Every module that imports comtypes is in this package, so it is set here, before all of them.
if "comtypes" not in _sys.modules:
    _sys.coinit_flags = 0  # type: ignore[attr-defined]  # COINIT_MULTITHREADED

_dpi.ensure_per_monitor_aware()
