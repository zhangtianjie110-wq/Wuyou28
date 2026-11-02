from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import statistics
import time
from typing import Callable, Sequence

import numpy as np

from .large_sample_v1 import COMBINATIONS, DEFAULT_REPLAY_DB, EXPECTED_ALGORITHM_HASH


RESEARCH_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPORT = RESEARCH_ROOT / "data" / "reports" / "vip100_total_hit_state_v1.json"

SOURCE_TYPE = "RECONSTRUCTED"
TOTAL_ISSUES = 5000
TOTAL_ALGORITHMS = 100
BASELINE_THRESHOLDS = (60, 65, 70, 75, 80, 85, 90)
RECOVERY_THRESHOLDS = (70, 75, 80, 85)
LOW_THRESHOLDS = (75, 70, 65, 60)
DROP_THRESHOLDS = (10, 15, 20, 25)
SEGMENT_SIZE = 500
MIN_CANDIDATE_SAMPLE = 100
MIN_CANDIDATE_LIFT = 0.05


@dataclass(frozen=True)
class HitSeries:
    issues: tuple[int, ...]
    h: np.ndarray
    algorithm_ids: tuple[str, ...]
    total_predictions: int
    stored_hit_mismatches: int
    dataset_hash: str


def wilson_interval(hits: int, samples: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if samples <= 0:
        return 0.0, 0.0
    ratio = hits / samples
    denominator = 1.0 + z * z / samples
    center = (ratio + z * z / (2.0 * samples)) / denominator
    margin = z * math.sqrt(
        (ratio * (1.0 - ratio) + z * z / (4.0 * samples)) / samples
    ) / denominator
    return center - margin, center + margin


def _readonly_connection(path: Path) -> sqlite3.Connection:
    resolved = Path(path).resolve().as_posix()
    connection = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def load_hit_series(path: Path = DEFAULT_REPLAY_DB, limit: int | None = None) -> HitSeries:
    safe_limit = None if limit is None else max(1, int(limit))
    with _readonly_connection(path) as connection:
        sql = (
            "SELECT target_issue, algorithm_hash, prediction_count, actual_combination "
            "FROM vip100_reconstructed_runs WHERE source_type=? ORDER BY target_issue"
        )
        parameters: list[object] = [SOURCE_TYPE]
        if safe_limit is not None:
            sql += " LIMIT ?"
            parameters.append(safe_limit)
        runs = connection.execute(sql, parameters).fetchall()
        if not runs:
            raise ValueError("no reconstructed VIP100 runs")
        predictions = connection.execute(
            """SELECT target_issue, algorithm_id, algorithm_order, combination, hit
               FROM vip100_reconstructed_predictions
               WHERE source_type=? AND target_issue BETWEEN ? AND ?
               ORDER BY target_issue, algorithm_order""",
            (SOURCE_TYPE, int(runs[0]["target_issue"]), int(runs[-1]["target_issue"])),
        ).fetchall()

    issues = tuple(int(row["target_issue"]) for row in runs)
    expected_predictions = len(issues) * TOTAL_ALGORITHMS
    if len(predictions) != expected_predictions:
        raise ValueError(
            f"expected {expected_predictions} reconstructed predictions, got {len(predictions)}"
        )
    if any(str(row["algorithm_hash"]) != EXPECTED_ALGORITHM_HASH for row in runs):
        raise ValueError("VIP100 algorithm hash mismatch")
    if any(int(row["prediction_count"]) != TOTAL_ALGORITHMS for row in runs):
        raise ValueError("VIP100 prediction count mismatch")
    if any(str(row["actual_combination"] or "") not in COMBINATIONS for row in runs):
        raise ValueError("invalid actual combination")

    first = predictions[:TOTAL_ALGORITHMS]
    algorithm_ids = tuple(str(row["algorithm_id"]) for row in first)
    if len(set(algorithm_ids)) != TOTAL_ALGORITHMS:
        raise ValueError("VIP100 algorithm identities are not unique")
    expected_orders = tuple(range(1, TOTAL_ALGORITHMS + 1))
    h = np.empty(len(issues), dtype=np.int16)
    stored_hit_mismatches = 0
    digest = hashlib.sha256()
    for index, run in enumerate(runs):
        chunk = predictions[index * TOTAL_ALGORITHMS : (index + 1) * TOTAL_ALGORITHMS]
        issue = issues[index]
        if tuple(int(row["target_issue"]) for row in chunk) != (issue,) * TOTAL_ALGORITHMS:
            raise ValueError(f"prediction issue order mismatch at {issue}")
        if tuple(int(row["algorithm_order"]) for row in chunk) != expected_orders:
            raise ValueError(f"algorithm order mismatch at {issue}")
        if tuple(str(row["algorithm_id"]) for row in chunk) != algorithm_ids:
            raise ValueError(f"algorithm identity drift at {issue}")
        actual = str(run["actual_combination"])
        computed = tuple(str(row["combination"]) == actual for row in chunk)
        stored = tuple(bool(row["hit"]) for row in chunk)
        stored_hit_mismatches += sum(left != right for left, right in zip(computed, stored))
        h[index] = sum(computed)
        digest.update(int(issue).to_bytes(8, "little", signed=False))
        digest.update(bytes(int(value) for value in computed))
    digest.update("\0".join(algorithm_ids).encode("utf-8"))
    return HitSeries(
        issues=issues,
        h=h,
        algorithm_ids=algorithm_ids,
        total_predictions=len(predictions),
        stored_hit_mismatches=stored_hit_mismatches,
        dataset_hash=digest.hexdigest(),
    )


def consecutive_lengths(h: np.ndarray, threshold: int) -> np.ndarray:
    lengths = np.zeros(len(h), dtype=np.int16)
    current = 0
    for index, value in enumerate(h):
        current = current + 1 if int(value) < threshold else 0
        lengths[index] = current
    return lengths


def condition_stats(
    h: np.ndarray,
    mask: np.ndarray,
    baseline_ge75: float,
    horizon: int = 1,
) -> dict:
    indexes = np.flatnonzero(np.asarray(mask, dtype=bool))
    indexes = indexes[indexes + horizon < len(h)]
    future = h[indexes + horizon].astype(float)
    current = h[indexes].astype(float)
    sample = len(indexes)
    ge = {
        str(threshold): {
            "count": int(np.sum(future >= threshold)),
            "rate": float(np.mean(future >= threshold)) if sample else None,
        }
        for threshold in RECOVERY_THRESHOLDS
    }
    ge75_hits = ge["75"]["count"]
    low, high = wilson_interval(ge75_hits, sample)
    return {
        "sample": sample,
        "current_mean": float(np.mean(current)) if sample else None,
        "next_mean": float(np.mean(future)) if sample else None,
        "next_median": float(np.median(future)) if sample else None,
        "rebound_mean": float(np.mean(future - current)) if sample else None,
        "rebound_median": float(np.median(future - current)) if sample else None,
        "next_ge": ge,
        "next_ge75_ci_low": low if sample else None,
        "next_ge75_ci_high": high if sample else None,
        "lift_vs_baseline_ge75": (
            float(ge["75"]["rate"] - baseline_ge75) if sample else None
        ),
    }


def _bin_masks(h: np.ndarray) -> dict[str, np.ndarray]:
    return {
        "H_0_54": h <= 54,
        "H_55_59": (h >= 55) & (h <= 59),
        "H_60_64": (h >= 60) & (h <= 64),
        "H_65_69": (h >= 65) & (h <= 69),
        "H_70_74": (h >= 70) & (h <= 74),
        "H_75_79": (h >= 75) & (h <= 79),
        "H_80_84": (h >= 80) & (h <= 84),
        "H_85_PLUS": h >= 85,
    }


def _predefined_masks(h: np.ndarray) -> dict[str, np.ndarray]:
    masks = {f"H_LT{threshold}": h < threshold for threshold in LOW_THRESHOLDS}
    masks.update(_bin_masks(h))
    masks["H_EQ_64"] = h == 64
    streak75 = consecutive_lengths(h, 75)
    for length in range(1, 6):
        masks[f"CONSECUTIVE_LT75_{length}"] = streak75 >= length
    for threshold in (70, 65):
        streak = consecutive_lengths(h, threshold)
        for length in (2, 3):
            masks[f"CONSECUTIVE_LT{threshold}_{length}"] = streak >= length
    delta = np.zeros(len(h), dtype=np.int16)
    delta[1:] = h[1:] - h[:-1]
    for drop in DROP_THRESHOLDS:
        masks[f"DROP_{drop}"] = delta <= -drop
    masks.update(
        {
            "LOW_DROP_A": (h < 75) & (delta <= -10),
            "LOW_DROP_B": (h < 70) & (delta <= -10),
            "LOW_DROP_C": (h < 65) & (delta <= -10),
            "LOW_DROP_D": (h < 65) & (delta <= -15),
            "LOW_DROP_E": (h < 60) & (delta <= -15),
        }
    )
    return masks


def _segment_results(
    h: np.ndarray, masks: dict[str, np.ndarray], baseline_ge75: float
) -> dict[str, list[dict]]:
    selected = (
        "H_LT75", "H_LT70", "H_LT65", "H_LT60",
        "CONSECUTIVE_LT75_2", "CONSECUTIVE_LT75_3",
    )
    values: dict[str, list[dict]] = {}
    for name in selected:
        rows = []
        for start in range(0, len(h), SEGMENT_SIZE):
            bounded = masks[name].copy()
            positions = np.arange(len(h))
            bounded &= (positions >= start) & (positions < min(start + SEGMENT_SIZE, len(h)))
            stats = condition_stats(h, bounded, baseline_ge75)
            rows.append(
                {
                    "segment": len(rows) + 1,
                    "start_issue_index": start,
                    "end_issue_index": min(start + SEGMENT_SIZE, len(h)) - 1,
                    "sample": stats["sample"],
                    "next_mean": stats["next_mean"],
                    "next_ge75": stats["next_ge"]["75"]["rate"],
                }
            )
        values[name] = rows
    return values


def _half_results(
    h: np.ndarray, masks: dict[str, np.ndarray], baseline_ge75: float
) -> dict[str, dict[str, dict]]:
    selected = (
        "H_LT75", "H_LT70", "H_LT65", "H_LT60",
        "CONSECUTIVE_LT75_2", "CONSECUTIVE_LT75_3",
    )
    positions = np.arange(len(h))
    halves = {
        "FIRST_2500": positions < 2500,
        "SECOND_2500": positions >= 2500,
    }
    return {
        half: {
            name: condition_stats(h, masks[name] & half_mask, baseline_ge75)
            for name in selected
        }
        for half, half_mask in halves.items()
    }


def _candidate_states(
    stats: dict[str, dict],
    halves: dict[str, dict[str, dict]],
    segments: dict[str, list[dict]],
    baseline_ge75: float,
) -> list[str]:
    candidates = []
    for name, value in stats.items():
        if name not in halves["FIRST_2500"] or name not in segments:
            continue
        if value["sample"] < MIN_CANDIDATE_SAMPLE:
            continue
        rate = value["next_ge"]["75"]["rate"]
        if rate is None or rate - baseline_ge75 < MIN_CANDIDATE_LIFT:
            continue
        if value["next_ge75_ci_low"] <= baseline_ge75:
            continue
        first = halves["FIRST_2500"][name]["lift_vs_baseline_ge75"]
        second = halves["SECOND_2500"][name]["lift_vs_baseline_ge75"]
        if first is None or second is None or first <= 0 or second <= 0:
            continue
        usable = [row for row in segments[name] if row["sample"] >= 10]
        positive = [row for row in usable if row["next_ge75"] > baseline_ge75]
        if not usable or len(positive) / len(usable) < 0.70:
            continue
        candidates.append(name)
    return candidates


def run_analysis(series: HitSeries) -> dict:
    started = time.perf_counter()
    h = np.asarray(series.h, dtype=np.int16)
    if len(h) != TOTAL_ISSUES:
        raise ValueError(f"formal total-hit study requires {TOTAL_ISSUES} issues")
    if series.total_predictions != TOTAL_ISSUES * TOTAL_ALGORITHMS:
        raise ValueError("formal total-hit study requires 500000 predictions")
    if series.stored_hit_mismatches:
        raise ValueError("computed hit definition differs from stored reconstructed hits")
    if np.any((h < 0) | (h > TOTAL_ALGORITHMS)):
        raise ValueError("H is outside 0..100")

    baseline_next = h[1:]
    baseline_ge75 = float(np.mean(baseline_next >= 75))
    baseline = {
        "mean": float(np.mean(h)),
        "median": float(np.median(h)),
        "std": float(np.std(h)),
        "thresholds": {
            str(threshold): {
                "count": int(np.sum(h >= threshold)),
                "rate": float(np.mean(h >= threshold)),
            }
            for threshold in BASELINE_THRESHOLDS
        },
        "next_ge75_rate": baseline_ge75,
        "next_ge75_sample": len(baseline_next),
    }
    masks = _predefined_masks(h)
    stats = {
        name: condition_stats(h, mask, baseline_ge75)
        for name, mask in masks.items()
    }
    primary = (
        "H_LT75", "H_LT70", "H_LT65", "H_LT60",
        "CONSECUTIVE_LT75_2", "CONSECUTIVE_LT75_3",
    )
    horizons = {
        str(horizon): {
            name: condition_stats(h, masks[name], baseline_ge75, horizon)
            for name in primary
        }
        for horizon in (1, 2, 3)
    }
    segments = _segment_results(h, masks, baseline_ge75)
    halves = _half_results(h, masks, baseline_ge75)
    candidates = _candidate_states(stats, halves, segments, baseline_ge75)
    low_drop_names = ("LOW_DROP_A", "LOW_DROP_B", "LOW_DROP_C", "LOW_DROP_D", "LOW_DROP_E")
    low_drop_best = max(
        low_drop_names,
        key=lambda name: (
            stats[name]["next_ge"]["75"]["rate"]
            if stats[name]["next_ge"]["75"]["rate"] is not None else -1,
            stats[name]["sample"],
        ),
    )
    notable = [
        value for value in stats.values()
        if value["sample"] >= 50
        and value["lift_vs_baseline_ge75"] is not None
        and value["lift_vs_baseline_ge75"] >= 0.02
    ]
    if candidates and any(stats[name]["lift_vs_baseline_ge75"] >= 0.10 for name in candidates):
        signal = "STRONG"
    elif candidates:
        signal = "MODERATE"
    elif notable:
        signal = "WEAK"
    else:
        signal = "NONE"
    rebound = {
        name: {
            "sample": stats[name]["sample"],
            "mean": stats[name]["rebound_mean"],
            "median": stats[name]["rebound_median"],
        }
        for name in _bin_masks(h)
    }
    return {
        "study": "VIP100_TOTAL_HIT_STATE_V1",
        "source_type": SOURCE_TYPE,
        "algorithm_hash": EXPECTED_ALGORITHM_HASH,
        "dataset_hash": series.dataset_hash,
        "total_issues": len(h),
        "valid_h_issues": len(h),
        "total_algorithms": len(series.algorithm_ids),
        "total_predictions": series.total_predictions,
        "baseline": baseline,
        "states": stats,
        "horizons": horizons,
        "rebound_by_bin": rebound,
        "segments": segments,
        "halves": halves,
        "low_plus_drop_best": low_drop_best,
        "short_term_state_candidates": candidates,
        "signal": signal,
        "future_data_leakage": False,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "timing": {"total_seconds": time.perf_counter() - started},
    }


def run_smoke(path: Path = DEFAULT_REPLAY_DB) -> dict:
    series = load_hit_series(path, 500)
    sample_indexes = tuple(int(value) for value in np.linspace(0, 499, 10))
    return {
        "issues": len(series.issues),
        "algorithms": len(series.algorithm_ids),
        "predictions": series.total_predictions,
        "h_min": int(series.h.min()),
        "h_max": int(series.h.max()),
        "stored_hit_mismatches": series.stored_hit_mismatches,
        "checked_issues": [
            {"issue": series.issues[index], "h": int(series.h[index])}
            for index in sample_indexes
        ],
        "pass": (
            len(series.issues) == 500
            and len(series.algorithm_ids) == TOTAL_ALGORITHMS
            and series.total_predictions == 50000
            and series.stored_hit_mismatches == 0
            and bool(np.all((series.h >= 0) & (series.h <= 100)))
        ),
    }


def run_total_hit_state_research(
    replay_db: Path = DEFAULT_REPLAY_DB,
    report_path: Path = DEFAULT_REPORT,
) -> dict:
    series = load_hit_series(replay_db)
    result = run_analysis(series)
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(report_path)
    return result


if __name__ == "__main__":
    print(json.dumps(run_total_hit_state_research(), ensure_ascii=False, indent=2))
