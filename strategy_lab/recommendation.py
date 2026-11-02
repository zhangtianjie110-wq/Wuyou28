"""Adaptive recommendation labels for persisted Strategy Lab conditions.

This module only projects a recommendation state from existing backtest
metrics.  It never changes a condition, prediction rule, or stored record.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .rules import DUAL_COMBINATION, SINGLE_COMBINATION, SIZE_PARITY, normalize_condition_type


BASELINE_ACCURACY = {
    DUAL_COMBINATION: 50.0,
    SIZE_PARITY: 50.0,
    SINGLE_COMBINATION: 75.0,
}


@dataclass(frozen=True)
class Recommendation:
    label: str
    baseline: float
    raw_accuracy: float | None
    adjusted_accuracy: float | None
    score_delta: float | None
    participation: int
    reason: str


def recommend_condition(
    params: dict[str, Any] | None,
    participation: int | float | None,
    hits: int | float | None,
    *,
    min_samples: int = 30,
    prior_strength: int = 20,
    threshold: float = 8.0,
) -> Recommendation:
    """Classify a condition without permanently excluding it.

    A beta-prior shrinkage toward the rule's theoretical baseline reduces the
    influence of small samples.  The raw metrics remain visible in the table;
    this projection only controls the recommendation label.
    """

    kind = normalize_condition_type((params or {}).get("condition_type"))
    baseline = float(BASELINE_ACCURACY.get(kind or DUAL_COMBINATION, 50.0))
    samples = max(0, int(participation or 0))
    hit_count = max(0, min(samples, int(hits or 0)))
    if not samples:
        return Recommendation("观察中（暂无样本）", baseline, None, None, None, 0, "暂无有效参与")

    raw = hit_count * 100.0 / samples
    prior_hits = prior_strength * baseline / 100.0
    adjusted = (hit_count + prior_hits) * 100.0 / (samples + prior_strength)
    delta = adjusted - baseline
    if samples < min_samples:
        reason = f"样本 {samples} 次，达到 {min_samples} 次后再评估"
        return Recommendation("观察中（样本不足）", baseline, raw, adjusted, delta, samples, reason)
    if raw >= baseline + threshold and delta >= threshold / 2:
        return Recommendation("跟随候选", baseline, raw, adjusted, delta, samples, "高于基准且样本充足")
    if raw <= baseline - threshold and delta <= -threshold / 2:
        return Recommendation("反向候选", baseline, raw, adjusted, delta, samples, "低于基准且样本充足")
    return Recommendation("观察中（待观察）", baseline, raw, adjusted, delta, samples, "表现尚未形成稳定方向")


__all__ = ["BASELINE_ACCURACY", "Recommendation", "recommend_condition"]
