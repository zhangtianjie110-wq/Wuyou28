from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import statistics


COMBINATIONS = ("大单", "大双", "小单", "小双")


def labels(value: int) -> tuple[str, str, str]:
    size = "大" if value >= 14 else "小"
    parity = "单" if value % 2 else "双"
    return size, parity, size + parity


def _sha(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def aggregate_predictions(predictions: list[int]) -> dict:
    if len(predictions) != 100:
        raise ValueError("aggregate requires exactly 100 predictions")
    if any(isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 27 for value in predictions):
        raise ValueError("prediction outside 0..27")
    combo_counts = Counter(labels(value)[2] for value in predictions)
    counts = {name: combo_counts.get(name, 0) for name in COMBINATIONS}
    low = sorted(COMBINATIONS, key=lambda name: (counts[name], COMBINATIONS.index(name)))
    high = sorted(COMBINATIONS, key=lambda name: (-counts[name], COMBINATIONS.index(name)))
    value_counts = Counter(predictions)
    probabilities = [count / 100 for count in value_counts.values()]
    entropy = -sum(value * math.log(value) for value in probabilities)
    normalized_entropy = entropy / math.log(28) if entropy else 0.0
    result = {
        "big_odd_count": counts["大单"],
        "big_even_count": counts["大双"],
        "small_odd_count": counts["小单"],
        "small_even_count": counts["小双"],
        "big_count": counts["大单"] + counts["大双"],
        "small_count": counts["小单"] + counts["小双"],
        "odd_count": counts["大单"] + counts["小单"],
        "even_count": counts["大双"] + counts["小双"],
        "minimum_count": counts[low[0]],
        "maximum_count": counts[high[0]],
        "max_min_spread": counts[high[0]] - counts[low[0]],
        "lowest_combination": low[0],
        "second_lowest_combination": low[1],
        "highest_combination": high[0],
        "second_highest_combination": high[1],
        "lowest_is_unique": int(counts[low[0]] < counts[low[1]]),
        "highest_is_unique": int(counts[high[0]] > counts[high[1]]),
        "lowest_gap": counts[low[1]] - counts[low[0]],
        "highest_gap": counts[high[0]] - counts[high[1]],
        "four_combo_concentration": sum((counts[name] / 100) ** 2 for name in COMBINATIONS),
        "prediction_concentration": max(value_counts.values()) / 100,
        "prediction_dispersion": normalized_entropy,
        "prediction_stddev": statistics.pstdev(predictions),
        "combo_counts": counts,
        "low_order": low,
        "high_order": high,
    }
    result["analysis_sha256"] = _sha(result)
    return result
