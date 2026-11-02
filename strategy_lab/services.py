"""Single data-chain services for Strategy Lab.

The services are intentionally thin orchestration boundaries.  Rule V2 and
the four-combination rule remain in :mod:`strategy_lab.rules`; persistence is
owned by :class:`StrategyLabStorage`; pages consume these services instead of
inventing their own hit/miss or state transitions.
"""
from __future__ import annotations

from datetime import datetime
import time
from typing import Any, Sequence

from app.stats import normalize_result

from .data_adapter import StrategyLabReadOnlyAdapter
from .models import StrategyCondition
from .evaluator import StrategyEvaluator, STATISTICS_SEMANTICS
from .rules import (
    STRATEGY_HIT_RULE_VERSION,
    evaluate_combo_prediction,
    evaluate_prediction,
    normalize_condition_type,
    normalize_prediction,
)
from .storage import StrategyLabStorage


class ConditionIdSource:
    """Canonical condition identity adapter.

    A generated condition already owns its ID.  This helper exists so pages
    and services have one explicit conversion point and never rewrap IDs.
    """

    @staticmethod
    def of(condition: StrategyCondition | str | dict[str, Any]) -> str:
        if isinstance(condition, StrategyCondition):
            return str(condition.condition_id)
        if isinstance(condition, dict):
            return str(condition.get("condition_id") or condition.get("id") or "")
        return str(condition)

    @staticmethod
    def signature(params: dict[str, Any]) -> str:
        """Return the stable semantic signature used by every state table."""
        return StrategyLabStorage.params_signature(params)

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> str:
        return f"LAB-{cls.signature(params)[:12].upper()}"


class StatisticsService:
    """Canonical read-only statistics provider for every Strategy Lab page."""

    def __init__(
        self,
        adapter: StrategyLabReadOnlyAdapter | None = None,
        *,
        source: Any | None = None,
        storage: StrategyLabStorage | None = None,
    ):
        self.adapter = adapter or StrategyLabReadOnlyAdapter()
        self.source = source
        self.storage = storage

    def _source_version(self) -> str:
        source = self.source or getattr(self.adapter, "history_source", None)
        value = getattr(source, "source_version", "")
        try:
            return str(value() if callable(value) else value or "") + ":" + STATISTICS_SEMANTICS
        except (OSError, ValueError):
            return ""

    def for_condition(self, condition_id: str, period: int | str | None = None) -> dict[str, Any]:
        metrics = dict(self.adapter.condition_metrics(ConditionIdSource.of(condition_id), period))
        return self._normalize_metrics(condition_id, period, metrics)

    def for_conditions(self, condition_ids, periods) -> dict[str, dict[object, dict[str, Any]]]:
        ids = tuple(dict.fromkeys(ConditionIdSource.of(value) for value in condition_ids))
        requested_periods = tuple(dict.fromkeys(periods))
        batch = getattr(self.adapter, "condition_metrics_many", None)
        if callable(batch):
            raw = batch(ids, requested_periods)
        else:
            raw = {
                condition_id: {
                    period: self.adapter.condition_metrics(condition_id, period)
                    for period in requested_periods
                }
                for condition_id in ids
            }
        return {
            condition_id: {
                period: self._normalize_metrics(
                    condition_id, period, dict(raw.get(condition_id, {}).get(period) or {})
                )
                for period in requested_periods
            }
            for condition_id in ids
        }

    @staticmethod
    def _normalize_metrics(
        condition_id: str, period: int | str | None, metrics: dict[str, Any]
    ) -> dict[str, Any]:
        participation = int(metrics.get("runs") or metrics.get("participation_count") or 0)
        hits = int(metrics.get("hits") or metrics.get("hit_count") or 0)
        misses = int(metrics.get("errors") or metrics.get("miss_count") or 0)
        return {
            **metrics,
            "condition_id": ConditionIdSource.of(condition_id),
            "period": period,
            "participation_count": participation,
            "hit_count": hits,
            "miss_count": misses,
            "accuracy": (round(hits * 100.0 / participation, 2) if participation else None),
            "max_hit_streak": int(metrics.get("win") or metrics.get("max_hit_streak") or 0),
            "max_miss_streak": int(metrics.get("loss") or metrics.get("max_miss_streak") or 0),
        }

    @staticmethod
    def from_evaluation(metrics: Any) -> dict[str, Any]:
        """Normalize engine metrics for page display without page arithmetic."""
        participation = int(getattr(metrics, "valid_samples", 0) or 0)
        hits = int(getattr(metrics, "hit_count", 0) or 0)
        return {
            "participation_count": participation,
            "hit_count": hits,
            "miss_count": participation - hits,
            "accuracy": getattr(metrics, "hit_rate", None),
            "max_hit_streak": int(getattr(metrics, "max_consecutive_hits", 0) or 0),
            "max_miss_streak": int(getattr(metrics, "max_consecutive_misses", 0) or 0),
        }

    def for_period(self, period: int | str | None = None) -> dict[str, Any]:
        metrics = dict(self.adapter.period_metrics(period))
        participation = int(metrics.get("runs") or metrics.get("participation_count") or 0)
        hits = int(metrics.get("hits") or metrics.get("hit_count") or 0)
        return {
            **metrics,
            "participation_count": participation,
            "hit_count": hits,
            "miss_count": int(metrics.get("errors") or metrics.get("miss_count") or 0),
            "accuracy": metrics.get("accuracy"),
            "max_hit_streak": int(metrics.get("win") or metrics.get("max_hit_streak") or 0),
            "max_miss_streak": int(metrics.get("loss") or metrics.get("max_miss_streak") or 0),
        }

    @staticmethod
    def from_states(condition_id: str, states: Sequence[bool]) -> dict[str, Any]:
        values = [bool(value) for value in states]
        hits = sum(values)
        hit_run = miss_run = max_hit = max_miss = 0
        for hit in values:
            hit_run = hit_run + 1 if hit else 0
            miss_run = miss_run + 1 if not hit else 0
            max_hit = max(max_hit, hit_run)
            max_miss = max(max_miss, miss_run)
        participation = len(values)
        return {
            "condition_id": str(condition_id),
            "participation_count": participation,
            "hit_count": hits,
            "miss_count": participation - hits,
            "accuracy": round(hits / participation * 100, 2) if participation else None,
            "max_hit_streak": max_hit,
            "max_miss_streak": max_miss,
            "current_hit_streak": hit_run,
            "current_miss_streak": miss_run,
        }

    def persisted_many(
        self, storage: StrategyLabStorage, conditions: Sequence[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        source_version = self._source_version()
        requests = []
        for condition in conditions:
            params = dict(condition.get("condition_params") or {})
            requests.append(
                {
                    "condition_id": ConditionIdSource.of(condition),
                    "period": condition.get("test_period"),
                    "source_version": source_version,
                    "params_signature": condition.get("params_signature")
                    or ConditionIdSource.signature(params),
                    "rule_version": condition.get("rule_version")
                    or params.get("rule_version")
                    or 2,
                }
            )
        cached = storage.statistics_cache_many(requests)
        period_by_id = {
            str(request["condition_id"]): request.get("period") for request in requests
        }
        return {
            condition_id: {
                "condition_id": condition_id,
                "period": period_by_id.get(condition_id),
                "participation_count": int(row.get("participation_count") or 0),
                "hit_count": int(row.get("hit_count") or 0),
                "miss_count": int(row.get("miss_count") or 0),
                "accuracy": row.get("accuracy"),
                "max_hit_streak": int(row.get("max_hit_streak") or 0),
                "max_miss_streak": int(row.get("max_miss_streak") or 0),
            }
            for condition_id, row in cached.items()
        }

    @staticmethod
    def _from_details(
        condition: StrategyCondition,
        details: Sequence[dict[str, Any]],
        period: int | str | None,
    ) -> dict[str, Any]:
        kind = normalize_condition_type(condition.params.get("condition_type"))
        settled = [
            detail
            for detail in details
            if detail.get("hit") is not None
            and normalize_result(detail.get("actual_combo")) is not None
            and normalize_prediction(kind, detail.get("prediction")) is not None
        ]
        states = [bool(detail.get("hit")) for detail in settled]
        hits = sum(states)
        hit_run = miss_run = max_hit = max_miss = 0
        for hit in states:
            hit_run = hit_run + 1 if hit else 0
            miss_run = miss_run + 1 if not hit else 0
            max_hit = max(max_hit, hit_run)
            max_miss = max(max_miss, miss_run)
        observations = [
            {
                "issue_no": str(detail.get("issue_no") or ""),
                "prediction": detail.get("prediction") or "",
                "actual": normalize_result(detail.get("actual_combo")) or "",
                "outcome": "命中" if bool(detail.get("hit")) else "错误",
            }
            for detail in settled
        ]
        participation = len(settled)
        return {
            "condition_id": condition.condition_id,
            "period": str(period or "全部历史"),
            "participation_count": participation,
            "hit_count": hits,
            "miss_count": participation - hits,
            "accuracy": round(hits / participation * 100, 2) if participation else None,
            "max_hit_streak": max_hit,
            "max_miss_streak": max_miss,
            "current_hit_streak": hit_run,
            "current_miss_streak": miss_run,
            "records": observations,
        }

    def calculate_many(
        self,
        conditions: Sequence[StrategyCondition],
        records: Sequence[dict[str, Any]],
        *,
        period: int | str | None = None,
        persist: bool = False,
        persist_records: bool = True,
    ) -> dict[str, dict[str, Any]]:
        """Canonical batch calculator used by every Strategy Lab workflow."""
        records = list(records)
        output: dict[str, dict[str, Any]] = {}
        from .prediction_integrity import validity_records, statistics_source_version
        source_version = self._source_version()
        if self.storage is not None:
            with self.storage._connect() as connection:
                flagged = validity_records(connection)
                source_version = statistics_source_version(connection, source_version)
        else:
            flagged = {}
        next_yield = time.perf_counter() + 0.02
        evaluator = StrategyEvaluator(shared_history=records)
        for condition in conditions:
            if not normalize_condition_type(condition.params.get("condition_type")):
                output[condition.condition_id] = {
                    "condition_id": condition.condition_id,
                    "period": str(period or "全部历史"),
                    "participation_count": 0,
                    "hit_count": 0,
                    "miss_count": 0,
                    "accuracy": None,
                    "max_hit_streak": 0,
                    "max_miss_streak": 0,
                    "records": [],
                    "legacy_rule": True,
                }
                continue
            excluded = {issue for (cid, issue) in flagged if cid == condition.condition_id}
            raw = evaluator.backtest(records, condition, period=period, excluded_issues=excluded)
            metrics = self._from_details(
                condition, [detail for detail in raw.get('details') or ()
                            if (condition.condition_id, str(detail.get('issue_no') or '')) not in flagged], period
            )
            output[condition.condition_id] = metrics
            if len(conditions) > 1 and time.perf_counter() >= next_yield:
                # A QRunnable still shares Python's GIL with Qt's GUI thread.
                # Yield at the bounded condition boundary so a 5,000-period
                # batch cannot starve paints and input delivery.
                time.sleep(0.001)
                next_yield = time.perf_counter() + 0.02
        if persist and self.storage is not None:
            self.storage.save_statistics_batch(
                list(conditions),
                output,
                period=period,
                source_version=source_version,
                persist_records=persist_records,
            )
        return output


class PredictionService:
    """Generate and persist one current prediction per condition/issue."""

    def __init__(self, storage: StrategyLabStorage, source: Any):
        self.storage = storage
        self.source = source

    @staticmethod
    def next_issue(issue: Any) -> str:
        value = str(issue or "").strip()
        if not value.isdigit():
            raise ValueError(f"无法计算下一期号：{value}")
        return str(int(value) + 1).zfill(len(value))

    @classmethod
    def target_issue(cls, records: Sequence[dict[str, Any]]) -> str:
        """Derive N+1 only from an ordered, consecutive authoritative tail."""

        source_records = list(records)
        if not source_records:
            raise ValueError("无法计算下一期号：没有已开奖数据")
        latest = str(source_records[-1].get("issue_no") or "").strip()
        issues = [str(row.get("issue_no") or "").strip() for row in source_records]
        if any(not value.isdigit() for value in issues) or any(
            int(left) >= int(right) for left, right in zip(issues, issues[1:])
        ):
            raise ValueError("无法计算下一期号：输入期号必须按升序且不重复")
        if normalize_result(source_records[-1].get("actual_combo") or source_records[-1].get("actual_result")) is None:
            raise ValueError("无法计算下一期号：最新输入尚未有效开奖")
        if len(source_records) >= 2:
            previous = str(source_records[-2].get("issue_no") or "").strip()
            if previous.isdigit() and latest.isdigit() and int(latest) != int(previous) + 1:
                raise ValueError(f"无法计算下一期号：最近期号不连续 {previous}/{latest}")
        return cls.next_issue(latest)

    def predict(
        self,
        condition: StrategyCondition,
        issue: str | None = None,
        *,
        records: Sequence[dict[str, Any]] | None = None,
    ) -> tuple[str, ...]:
        from app.auto_backtest import convert_prediction
        from .evaluator import StrategyEvaluator
        from .rules import predict_for_row

        source_records = list(records) if records is not None else list(self.source.backtest_records())
        if not source_records:
            return ()
        target_issue = self.target_issue(source_records)
        if issue is not None and str(issue) != target_issue:
            raise ValueError("预测目标期必须对应当前输入的下一期")
        flagged = self.storage.prediction_validities()
        if (condition.condition_id, target_issue) in flagged:
            return ()
        excluded = {issue for (cid, issue) in flagged if cid == condition.condition_id}
        if not StrategyEvaluator().latest_row_triggers(source_records, condition, excluded_issues=excluded):
            return ()
        row = convert_prediction(source_records[-1])
        kind = normalize_condition_type(condition.params.get("condition_type"))
        prediction = predict_for_row(kind, row, condition.params) if kind else None
        values = (prediction,) if prediction else ()
        if target_issue and values:
            version_value = getattr(self.source, "source_version", "")
            source_version = str(version_value() if callable(version_value) else version_value)
            self.storage.save_prediction(
                condition.condition_id,
                target_issue,
                values,
                source_version=source_version,
                params_signature=ConditionIdSource.signature(dict(condition.params)),
                rule_version=int(condition.params.get("rule_version") or 2),
                status="PENDING",
                evidence={"records": source_records, "condition_params": dict(condition.params),
                          "target_issue": target_issue,
                          "source_version": source_version},
            )
        return values

    def predict_many(
        self,
        conditions: Sequence[StrategyCondition],
        *,
        records: Sequence[dict[str, Any]],
        issue: str | None = None,
    ) -> dict[str, tuple[str, ...]]:
        from app.auto_backtest import convert_prediction
        from .evaluator import StrategyEvaluator
        from .rules import predict_for_row

        source_records = list(records)
        if not source_records:
            return {condition.condition_id: () for condition in conditions}
        row = convert_prediction(source_records[-1])
        target_issue = self.target_issue(source_records)
        if issue is not None and str(issue) != target_issue:
            raise ValueError("预测目标期必须对应当前输入的下一期")
        source_version_value = getattr(self.source, "source_version", lambda: "")
        source_version = str(
            source_version_value() if callable(source_version_value) else source_version_value
        )
        output: dict[str, tuple[str, ...]] = {}
        pending: list[dict[str, Any]] = []
        evaluator = StrategyEvaluator(shared_history=source_records)
        flagged = self.storage.prediction_validities()
        for condition in conditions:
            if (condition.condition_id, target_issue) in flagged:
                output[condition.condition_id] = ()
                continue
            excluded = {issue for (cid, issue) in flagged if cid == condition.condition_id}
            if not evaluator.latest_row_triggers(source_records, condition, excluded_issues=excluded):
                output[condition.condition_id] = ()
                continue
            kind = normalize_condition_type(condition.params.get("condition_type"))
            prediction = predict_for_row(kind, row, condition.params) if kind else None
            values = (prediction,) if prediction else ()
            output[condition.condition_id] = values
            if values:
                pending.append(
                    {
                        "condition_id": condition.condition_id,
                        "issue": target_issue,
                        "prediction": values,
                        "source_version": source_version,
                        "params_signature": ConditionIdSource.signature(dict(condition.params)),
                        "rule_version": int(condition.params.get("rule_version") or 2),
                        "status": "PENDING",
                        "evidence": {"records": source_records, "condition_params": dict(condition.params),
                                     "target_issue": target_issue, "source_version": source_version},
                    }
                )
        if pending:
            self.storage.save_predictions(pending)
        return output

    def recover(self, settlement: "SettlementService") -> dict[str, int]:
        """Settle available pending rows and ensure every active condition has N+1."""
        records = list(self.source.backtest_records())
        if not records:
            return {"settled": 0, "predicted": 0}
        by_issue = {
            str(record.get("issue_no") or ""): record
            for record in records
            if record.get("issue_no")
        }
        conditions: dict[str, StrategyCondition] = {}
        states: dict[str, dict[str, Any]] = {}
        for item in self.storage.list_generated_conditions(limit=10000):
            if int(item.get("active") if item.get("active") is not None else 1) != 1:
                continue
            params = dict(item.get("condition_params") or {})
            if not normalize_condition_type(params.get("condition_type")):
                continue
            condition_id = str(item["condition_id"])
            conditions[condition_id] = StrategyCondition(
                condition_id,
                str(item.get("condition_name") or condition_id),
                params,
            )
            states[condition_id] = item

        settled_count = 0
        # Settlement needs frozen parameters and the official result, not
        # thousands of original input rows for every old pending prediction.
        for pending in self.storage.list_pending_predictions(include_records=False):
            issue = str(pending.get("issue") or "")
            record = by_issue.get(issue)
            condition = conditions.get(str(pending.get("condition_id") or ""))
            if record is None or condition is None:
                continue
            frozen = pending.get("frozen_params")
            if isinstance(frozen, dict):
                if ConditionIdSource.signature(frozen) != pending.get("params_signature"):
                    continue
                condition = StrategyCondition(condition.condition_id, condition.name, frozen)
            elif ConditionIdSource.signature(dict(condition.params)) != pending.get("params_signature"):
                # Old rows have no input snapshot. Never settle with changed current parameters.
                continue
            actual = normalize_result(
                record.get("actual_combo") or record.get("actual_combination")
            )
            if actual is None:
                continue
            prediction = pending.get("prediction")
            if isinstance(prediction, list) and len(prediction) == 1:
                prediction = prediction[0]
            before = self.storage.settlement_count(condition.condition_id, issue)
            settlement.settle(condition, issue, prediction, actual)
            after = self.storage.settlement_count(condition.condition_id, issue)
            settled_count += int(after > before)

        try:
            target_issue = self.target_issue(records)
        except ValueError:
            # Available issues above were still safe to settle.  A broken or
            # unsupported authoritative tail must only block creation of N+1;
            # it must not discard completed settlement work or guess an issue.
            return {"settled": settled_count, "predicted": 0}
        missing = [condition for condition_id, condition in conditions.items()
                   if str((states.get(condition_id) or {}).get("last_prediction_issue") or "") != target_issue]
        # One validity read, one source revision and one evidence transaction
        # for all current conditions, instead of reopening SQLite per row.
        predictions = self.predict_many(missing, issue=target_issue, records=records)
        predicted_count = sum(bool(value) for value in predictions.values())
        return {"settled": settled_count, "predicted": predicted_count}


class SettlementService:
    """Evaluate and persist an idempotent settlement for one issue."""

    def __init__(self, storage: StrategyLabStorage):
        self.storage = storage

    def settle(self, condition: StrategyCondition, issue: str, prediction: Any, actual: Any) -> bool | None:
        kind = normalize_condition_type(condition.params.get("condition_type"))
        if kind:
            result = evaluate_prediction(kind, prediction, actual)
        else:
            result = evaluate_combo_prediction(prediction, actual)
        if result is None:
            return None
        outcome = "HIT" if result else "MISS"
        self.storage.settle_prediction(
            condition.condition_id,
            str(issue),
            prediction=prediction,
            actual=actual,
            outcome=outcome,
            params_signature=ConditionIdSource.signature(dict(condition.params)),
            rule_version=int(condition.params.get("rule_version") or 2),
        )
        return result


__all__ = ["ConditionIdSource", "StatisticsService", "PredictionService", "SettlementService"]
