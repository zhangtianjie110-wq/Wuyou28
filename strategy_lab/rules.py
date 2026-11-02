"""Canonical Strategy Lab prediction and settlement rules.

The formal application has other legacy combination helpers.  Strategy Lab
conditions opt into this module with ``condition_type`` so the legacy callers
remain unchanged while every laboratory surface shares one definition.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
from typing import Any

from app.constants import COMBINATIONS, OPPOSITE_COMBINATIONS
from app.stats import normalize_result, evaluate_combo_prediction


STRATEGY_HIT_RULE_VERSION = 2
DUAL_COMBINATION = "DUAL_COMBINATION"
SIZE_PARITY = "SIZE_PARITY"
SINGLE_COMBINATION = "SINGLE_COMBINATION"

# All single four-combination settlement consumers share these inverse pairs.
COMBINATION_OPPOSITES = OPPOSITE_COMBINATIONS

DUAL_COMBINATION_MAP: dict[str, frozenset[str]] = {
    "小单+大双": frozenset(("小单", "大双")),
    "小双+大单": frozenset(("小双", "大单")),
}
SIZE_PARITY_MAP: dict[str, frozenset[str]] = {
    "大": frozenset(("大单", "大双")),
    "小": frozenset(("小单", "小双")),
    "单": frozenset(("大单", "小单")),
    "双": frozenset(("大双", "小双")),
}


def normalize_condition_type(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    aliases = {
        DUAL_COMBINATION: DUAL_COMBINATION,
        "双组合": DUAL_COMBINATION,
        "DUAL": DUAL_COMBINATION,
        SIZE_PARITY: SIZE_PARITY,
        "大小单双": SIZE_PARITY,
        "SIZE/PARITY": SIZE_PARITY,
        "SIZE_PARITY_COMBINATION": SIZE_PARITY,
        SINGLE_COMBINATION: SINGLE_COMBINATION,
        "COMBINATION": SINGLE_COMBINATION,
        "四组合单项": SINGLE_COMBINATION,
        "FOUR_COMBINATION": SINGLE_COMBINATION,
    }
    return aliases.get(text)


def _split_prediction(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("[") or text.startswith("{"):
            try:
                decoded = json.loads(text)
            except (TypeError, ValueError):
                decoded = None
            if decoded is not None:
                return _split_prediction(decoded)
        if text in SIZE_PARITY_MAP:
            return [text]
        return [item.strip() for item in text.replace("、", "+").replace("/", "+").split("+") if item.strip()]
    if isinstance(value, Mapping):
        return _split_prediction(value.get("prediction") or value.get("selected"))
    if isinstance(value, (list, tuple, set, frozenset)):
        result: list[str] = []
        for item in value:
            result.extend(_split_prediction(item))
        return result
    return [str(value).strip()]


def normalize_prediction(condition_type: Any, prediction: Any) -> str | None:
    """Return the only legal display value for a typed condition."""

    kind = normalize_condition_type(condition_type)
    parts = _split_prediction(prediction)
    if kind == SIZE_PARITY:
        return parts[0] if len(parts) == 1 and parts[0] in SIZE_PARITY_MAP else None
    if kind == SINGLE_COMBINATION:
        return parts[0] if len(parts) == 1 and parts[0] in COMBINATIONS else None
    if kind == DUAL_COMBINATION:
        if len(parts) != 2 or any(item not in COMBINATIONS for item in parts):
            return None
        groups = frozenset(parts)
        for label, covered in DUAL_COMBINATION_MAP.items():
            if groups == covered:
                return label
        return None
    return None


def prediction_options(condition_type: Any) -> tuple[str, ...]:
    """Return the complete legal output domain for one formal rule type."""

    kind = normalize_condition_type(condition_type)
    if kind == DUAL_COMBINATION:
        return tuple(DUAL_COMBINATION_MAP)
    if kind == SIZE_PARITY:
        return tuple(SIZE_PARITY_MAP)
    if kind == SINGLE_COMBINATION:
        return tuple(COMBINATIONS)
    return ()


def validate_prediction(condition_type: Any, prediction: Any) -> bool:
    """True only for a prediction that belongs to the formal V2 domain."""

    return normalize_prediction(condition_type, prediction) is not None


def predicted_set(condition_type: Any, prediction: Any) -> frozenset[str]:
    kind = normalize_condition_type(condition_type)
    normalized = normalize_prediction(kind, prediction)
    if kind == DUAL_COMBINATION:
        return DUAL_COMBINATION_MAP.get(normalized or "", frozenset())
    if kind == SIZE_PARITY:
        return SIZE_PARITY_MAP.get(normalized or "", frozenset())
    if kind == SINGLE_COMBINATION:
        # This rule fails only on the diagonal opposite, matching
        # evaluate_combo_prediction; its theoretical coverage is 3/4.
        return (frozenset(combo for combo in COMBINATIONS
                          if combo != COMBINATION_OPPOSITES[normalized])
                if normalized else frozenset())
    return frozenset()


def evaluate_combo_selection(predictions: Any, actual: Any) -> bool | None:
    """Apply the same diagonal-opposite rule to a one/two-item selection."""
    values = [normalize_result(item) for item in _split_prediction(predictions)]
    values = [item for item in values if item in COMBINATION_OPPOSITES]
    outcome = normalize_result(actual)
    if not values or outcome is None:
        return None
    return outcome not in {COMBINATION_OPPOSITES[item] for item in values}


def evaluate_prediction(condition_type: Any, prediction: Any, actual_combination: Any) -> bool | None:
    """Evaluate one settled result according to its condition type."""

    kind = normalize_condition_type(condition_type)
    actual = normalize_result(actual_combination)
    if not actual:
        return None
    if not kind:
        # Untyped rows are LEGACY_RULE evidence.  They must never be silently
        # re-settled under a guessed V2 meaning.
        return None
    normalized = normalize_prediction(kind, prediction)
    if normalized is None:
        return None
    if kind == SINGLE_COMBINATION:
        return evaluate_combo_prediction(normalized, actual)
    return actual in predicted_set(kind, normalized)


def is_hit(condition_type: Any, prediction: Any, actual_combination: Any) -> bool | None:
    """Public settlement alias used by every Strategy Lab consumer."""

    return evaluate_prediction(condition_type, prediction, actual_combination)


def theoretical_coverage(condition_type: Any, prediction: Any) -> float:
    covered = len(predicted_set(condition_type, prediction))
    return round(covered / len(COMBINATIONS) * 100, 2)


def prediction_coverage(condition_type: Any, prediction: Any) -> float:
    """Public coverage API kept next to validation and settlement."""

    return theoretical_coverage(condition_type, prediction)


def predict_for_row(condition_type: Any, row: Mapping[str, Any], params: Mapping[str, Any] | None = None) -> str | None:
    """Derive a legal prediction from an already converted row.

    A ranked condition follows its own configured group rank and axis.
    Stored conditions without that configuration retain their original rule.
    """

    kind = normalize_condition_type(condition_type)
    params = params or {}
    explicit_prediction = normalize_prediction(kind, params.get("prediction"))
    if explicit_prediction:
        return explicit_prediction
    selected = params.get("selected_groups") or params.get("specified_groups") or params.get("specified_pair")
    if isinstance(selected, str):
        selected = _split_prediction(selected)
    if kind == DUAL_COMBINATION:
        explicit = normalize_prediction(kind, selected)
        if explicit:
            return explicit
    if "prediction_rank" in params:
        # Each condition follows a particular ranked group on every input,
        # rather than sharing one global aggregate direction. A group's rank
        # changes with the counts; it is never a fixed predicted outcome.
        rank = str(params.get("prediction_rank"))
        if rank not in ("1", "2", "3", "4"):
            return None
        ranked = row.get("ascending_rank") or ()
        if len(ranked) != 4 or set(ranked) != set(COMBINATIONS):
            return None
        anchor = ranked[int(rank) - 1]
        if kind == DUAL_COMBINATION:
            return next(label for label, groups in DUAL_COMBINATION_MAP.items() if anchor in groups)
        if kind == SIZE_PARITY:
            axis = params.get("prediction_axis")
            if axis == "size":
                return anchor[0]
            if axis == "parity":
                return anchor[1]
        return None
    if kind == DUAL_COMBINATION:
        counts = row.get("counts") or {}
        ranked = row.get("ascending_rank") or tuple(sorted(COMBINATIONS, key=lambda item: int(counts.get(item, 0))))
        candidates = list(DUAL_COMBINATION_MAP.items())
        candidates.sort(key=lambda pair: sum(int(counts.get(item, 0)) for item in pair[1]))
        return candidates[0][0] if candidates else None
    if kind == SINGLE_COMBINATION:
        counts = row.get("counts") or {}
        return min(COMBINATIONS, key=lambda label: (int(counts.get(label, 0)), COMBINATIONS.index(label)))
    if kind == SIZE_PARITY:
        counts = row.get("counts") or {}
        axis_counts = {
            label: sum(int(counts.get(item, 0)) for item in covered)
            for label, covered in SIZE_PARITY_MAP.items()
        }
        return min(axis_counts, key=lambda label: (axis_counts[label], ("大", "小", "单", "双").index(label)))
    return None


__all__ = [
    "DUAL_COMBINATION",
    "DUAL_COMBINATION_MAP",
    "SIZE_PARITY",
    "SIZE_PARITY_MAP",
    "SINGLE_COMBINATION",
    "COMBINATION_OPPOSITES",
    "STRATEGY_HIT_RULE_VERSION",
    "evaluate_prediction",
    "evaluate_combo_prediction",
    "evaluate_combo_selection",
    "is_hit",
    "normalize_condition_type",
    "normalize_prediction",
    "prediction_coverage",
    "prediction_options",
    "predict_for_row",
    "predicted_set",
    "theoretical_coverage",
    "validate_prediction",
]
