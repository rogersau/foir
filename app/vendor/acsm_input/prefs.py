"""FOIR shim for acsm-calibre-plugin's prefs module.

Upstream ``libadobeAccount.py`` and ``libadobeFulfill.py`` import
``prefs.ACSMInput_Prefs()`` to read ``detailed_logging`` and record returnable
loan entries via ``add_loan(record)``. This shim replaces Calibre's
``JSONConfig`` with a thread-local hook managed by ``app.services.acsm``.
"""

from __future__ import annotations

import threading
from typing import Any, Callable

_state = threading.local()


def set_loan_hook(callback: Callable[[dict[str, Any]], None] | None) -> None:
    """Register a per-thread callback invoked when ADEPT records a loan."""
    _state.loan_hook = callback


def set_detailed_logging(enabled: bool) -> None:
    """Toggle verbose ADEPT protocol logging for the current thread."""
    _state.detailed_logging = bool(enabled)


class ACSMInput_Prefs:
    """Drop-in subset of upstream ``prefs.ACSMInput_Prefs``."""

    def __getitem__(self, key: str) -> Any:
        if key == "detailed_logging":
            return bool(getattr(_state, "detailed_logging", False))
        return None

    def get(self, key: str, default: Any = None) -> Any:
        val = self[key]
        return default if val is None else val

    def add_loan(self, record: dict[str, Any]) -> None:
        hook = getattr(_state, "loan_hook", None)
        if callable(hook):
            hook(dict(record))
