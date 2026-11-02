"""Identity and conservative retention rules for generated conditions."""
from __future__ import annotations

import json
from typing import Any, Mapping

from app.auto_backtest import prepare_backtest_records
from .rules import DUAL_COMBINATION, normalize_condition_type, normalize_prediction, predict_for_row


RETENTION_PERIOD = "最近100期"


def semantic_signature(params: Mapping[str, Any], data_source: str = "VIP") -> str:
    """Ignore labels/display periods, never infer equality from equal results."""
    values = dict(params)
    for name in ("condition_family", "test_period", "condition_id"):
        values.pop(name, None)
    kind = normalize_condition_type(values.get("condition_type"))
    if kind:
        values["condition_type"] = kind
        # Typed predictions do not consult the legacy min_groups selector.
        values.pop("min_groups", None)
        if "prediction_rank" in values and str(values["prediction_rank"]) in ("1", "2", "3", "4"):
            values["prediction_rank"] = int(values["prediction_rank"])
            if kind == DUAL_COMBINATION:
                values.pop("prediction_axis", None)
    for key, default in (("allow_tie", True), ("continuous_state", "any"),
                         ("continuous_min", 0), ("interval_min", 0),
                         ("interval_max", None)):
        value = values.get(key, default)
        if key == "allow_tie":
            value = bool(value)
        elif key == "continuous_state":
            value = str(value or "any").lower()
        elif key in {"continuous_min", "interval_min"}:
            value = max(0, int(value or 0))
        else:
            value = None if value in (None, "") else max(0, int(value))
        values[key] = value
    if kind == DUAL_COMBINATION:
        selected = (values.get("selected_groups") or values.get("specified_groups")
                    or values.get("specified_pair"))
        normalized = normalize_prediction(kind, selected)
        if normalized:
            for key in ("selected_groups", "specified_groups", "specified_pair"):
                values.pop(key, None)
            values["selected_groups"] = sorted(normalized.split("+"))
    if "prediction" in values:
        values["prediction"] = normalize_prediction(kind, values["prediction"]) or values["prediction"]
    relations = values.get("rank_relations")
    if isinstance(relations, (list, tuple)) and all(isinstance(x, str) for x in relations):
        values["rank_relations"] = sorted(set("".join(x.split()) for x in relations))
    if not relations:
        values.pop("rank_relations", None)
    for key in ("min_value_min", "min_value_max", "lowest_two_diff_min",
                "lowest_two_diff_max", "max_min_diff_min", "max_min_diff_max"):
        if key in values and values[key] not in (None, ""):
            values[key] = int(values[key])
        elif key in values:
            values.pop(key)
    return json.dumps([data_source, values], sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def complete_window(records, data_source="VIP") -> set[str]:
    """Require 100 completed outcomes plus their consecutive predecessor."""
    source_rows = [r for r in records if str(r.get("source_type") or "VIP") == data_source]
    if len(source_rows) < 101:
        return set()
    try:
        raw_issues = sorted(int(str(r.get("issue_no") or "")) for r in source_rows)
        prepared = prepare_backtest_records(source_rows, data_source)
        issues = [int(str(r["issue_no"])) for r in prepared[-101:]]
    except (KeyError, TypeError, ValueError):
        return set()
    if (len(issues) != 101 or len(set(raw_issues)) != len(raw_issues)
            or issues[-1] != raw_issues[-1]
            or any(b != a + 1 for a, b in zip(issues, issues[1:]))):
        return set()
    # Missing counts are converted to zero by the evaluator for display. They
    # cannot establish that a condition had no opportunity to participate.
    for row in prepared[-101:]:
        try:
            counts = [int(row[field]) for field in ("big_single", "big_double", "small_single", "small_double")]
        except (KeyError, TypeError, ValueError):
            return set()
        if any(n < 0 or n > 100 for n in counts) or sum(counts) != 100:
            return set()
    return {str(r["issue_no"]) for r in prepared[-100:]}


def zero_participation_ids(conditions, metrics, records, flagged=()) -> list[str]:
    windows = {}
    output = []
    flags_by_condition: dict[str, set[str]] = {}
    for cid, issue in flagged:
        flags_by_condition.setdefault(str(cid), set()).add(str(issue))
    for condition in conditions:
        window = windows.setdefault(condition.data_source, None)
        if window is None:
            window = windows[condition.data_source] = complete_window(records, condition.data_source)
        item = metrics.get(condition.condition_id)
        if (not window or not item or item.get("stale") or item.get("legacy_rule")
                or int(condition.params.get("rule_version") or 0) != 2
                or not normalize_condition_type(condition.params.get("condition_type"))
                or bool(window & flags_by_condition.get(condition.condition_id, set()))):
            continue
        if (item.get("participation_count") == 0
                and item.get("hit_count") == 0 and item.get("miss_count") == 0):
            output.append(condition.condition_id)
    return output


class BehaviorSnapshot:
    """Compare exact settled actions in 100 targets plus the pending action.

    Equality is observational within this snapshot, not permanent mathematical
    equivalence. Equal aggregate counts alone never establish equality.
    """

    def __init__(self, records, flagged=()):
        from app.auto_backtest import convert_prediction
        from .evaluator import StrategyEvaluator
        from .services import PredictionService
        self.records = records
        self.evaluator = StrategyEvaluator(shared_history=records)
        self.flags = {}
        for cid, issue in flagged:
            self.flags.setdefault(str(cid), set()).add(str(issue))
        self.target = PredictionService.target_issue(records) if records else ""
        self.row = convert_prediction(records[-1]) if records else None
        self.window = complete_window(records)

    def protected(self, condition):
        return bool(self.flags.get(condition.condition_id, set()) & (self.window | {self.target}))

    def signature(self, condition, metrics):
        kind = normalize_condition_type(condition.params.get("condition_type"))
        if (not kind or int(condition.params.get("rule_version") or 0) != 2
                or not metrics or metrics.get("stale") or metrics.get("legacy_rule")
                or not metrics.get("participation_count")):
            return None
        observations = []
        for record in metrics.get("records") or ():
            prediction = normalize_prediction(kind, record.get("prediction"))
            issue = str(record.get("issue_no") or "")
            if not prediction or not issue.isdigit():
                return None
            observations.append((issue, prediction))
        if len(observations) != metrics["participation_count"]:
            return None
        pending = None
        excluded = self.flags.get(condition.condition_id, set())
        if (self.row is not None and self.target not in excluded
                and self.evaluator.latest_row_triggers(self.records, condition, excluded_issues=excluded)):
            pending = normalize_prediction(kind, predict_for_row(kind, self.row, condition.params))
        return (condition.data_source, kind, tuple(sorted(observations, key=lambda r: int(r[0]))),
                self.target, pending)
