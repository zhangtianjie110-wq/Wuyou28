"""Small read-only contract for issue readiness across production boundaries.

This module deliberately does not write databases or start services.  It gives
UI and analysis callers a common answer when an issue is still waiting for a
real draw, has only partial inputs, or is fully ready for downstream work.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Mapping


class DataState(str, Enum):
    WAITING = "DATA_WAITING"
    INCOMPLETE = "DATA_INCOMPLETE"
    READY = "DATA_READY"
    ERROR = "DATA_ERROR"


def _issue_value(value: Any) -> str:
    if isinstance(value, Mapping):
        for key in ("issue", "issue_no", "nbr"):
            if value.get(key) is not None:
                return str(value[key])
    for key in ("issue", "issue_no", "nbr"):
        candidate = getattr(value, key, None)
        if candidate is not None:
            return str(candidate)
    return str(value or "")


def issue_readiness(
    issue: str | int,
    *,
    draw: Mapping[str, Any] | Any | None = None,
    raw_input: Mapping[str, Any] | Any | None = None,
    vip100: Mapping[str, Any] | Any | None = None,
) -> dict[str, Any]:
    """Return the shared readiness state without inventing missing data."""
    target = str(issue)
    draw_issue = _issue_value(draw)
    raw_issue = _issue_value(raw_input)
    vip_issue = _issue_value(vip100)
    if draw is None:
        state = DataState.WAITING
    elif draw_issue != target:
        state = DataState.ERROR
    elif raw_input is None:
        state = DataState.INCOMPLETE
    elif raw_issue != target:
        state = DataState.INCOMPLETE
    elif vip100 is None:
        state = DataState.INCOMPLETE
    elif vip_issue != target:
        state = DataState.INCOMPLETE
    else:
        state = DataState.READY
    return {
        "issue": target,
        "state": state.value,
        "DRAW_READY": draw_issue == target,
        "RAW_READY": raw_issue == target,
        "VIP100_READY": vip_issue == target,
    }


def is_issue_ready(issue: str | int, **sources: Any) -> bool:
    return issue_readiness(issue, **sources)["state"] == DataState.READY.value


__all__ = ["DataState", "issue_readiness", "is_issue_ready"]
