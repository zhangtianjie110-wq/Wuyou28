from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4
from typing import Any, Callable, Sequence

from .backtest_adapter import BacktestRun, StrategyLabBacktestAdapter
from .models import StrategyCondition
from .storage import StrategyLabStorage
from .services import PredictionService, SettlementService, StatisticsService
from .data_adapter import StrategyLabReadOnlyAdapter
from .vip100_history import Vip100HistoryDataSource
from .conditions import MAX_CANDIDATES, StrategyConditionGenerator, behavior_parameter_grid
from .condition_retention import RETENTION_PERIOD, BehaviorSnapshot, semantic_signature, zero_participation_ids
from .rules import (
    DUAL_COMBINATION,
    STRATEGY_HIT_RULE_VERSION,
    normalize_condition_type,
    predict_for_row,
)


@dataclass(frozen=True)
class SimulationResult:
    simulation_id: str
    condition_count: int
    samples: int
    hits: int
    errors: int
    accuracy: float | None
    max_win: int
    max_loss: int


class StrategyLabLiveWorkflow:
    """Read-only production-data workflow with isolated lab persistence."""

    def __init__(self, source=None, storage=None):
        self.source = source or Vip100HistoryDataSource()
        self.storage = storage or StrategyLabStorage()
        self.backtest = StrategyLabBacktestAdapter(source=self.source, storage=self.storage)
        self.statistics = StatisticsService(
            # The adapter used by pages remains the read-only source of truth;
            # the service gives all workflow callers the same boundary.
            adapter=StrategyLabReadOnlyAdapter(
                history_source=self.source,
                lab_storage_path=self.storage.path,
            ),
            source=self.source,
            storage=self.storage,
        )
        self.predictions = PredictionService(self.storage, self.source)
        self.settlements = SettlementService(self.storage)

    def generate_conditions(
        self,
        limit: int = 10,
        period: str = "最近100期",
        condition_type: str = DUAL_COMBINATION,
        *,
        persist: bool = True,
    ) -> list[StrategyCondition]:
        revision = self._source_revision()
        records = list(self.source.backtest_records())
        conditions, _metrics, _scan = self._generate_new_conditions(
            limit, period, condition_type, records, revision=revision, persist=persist,
        )
        return conditions

    def _generate_new_conditions(self, limit, period, condition_type, records, *, revision, persist):
        """Fill the quota with new rules that have real settled participation."""
        import time
        from .evaluator import StrategyEvaluator
        from .prediction_integrity import validity_records, statistics_source_version

        if not records:
            raise ValueError("数据不完整，请先补齐开奖历史后再生成条件")
        count = max(1, min(int(limit), MAX_CANDIDATES))
        normalized_type = normalize_condition_type(condition_type) or DUAL_COMBINATION
        self.storage.deduplicate_generated_conditions()
        population_version = self.storage.generated_population_version()
        existing = self.storage.generated_condition_signatures()
        retired = self.storage.retired_condition_ids()
        with self.storage._connect() as connection:
            flags = validity_records(connection)
            validity_version = statistics_source_version(connection, "")
        excluded_by_id = {}
        for cid, issue in flags:
            excluded_by_id.setdefault(cid, set()).add(issue)
        evaluator = StrategyEvaluator(shared_history=records)
        snapshot = BehaviorSnapshot(records, flags)
        saved_conditions = self.load_generated_conditions(1_000_000)
        saved_metrics = self.statistics.calculate_many(saved_conditions, records, period=RETENTION_PERIOD, persist=False)
        seen_behaviors = {key for c in saved_conditions
                          if (key := snapshot.signature(c, saved_metrics.get(c.condition_id))) is not None}
        metrics = {}
        evaluated = set()
        accepted = set()
        rejected_counts = {"behavior_duplicates": 0, "zero_participation": 0}
        next_yield = time.perf_counter() + 0.02

        def accept(condition):
            nonlocal next_yield
            if condition.condition_id in evaluated:
                return condition.condition_id in accepted
            if condition.condition_id not in evaluated:
                excluded = excluded_by_id.get(condition.condition_id, set())
                raw = evaluator.backtest(records, condition, period=RETENTION_PERIOD,
                                         excluded_issues=excluded)
                item = self.statistics._from_details(condition, raw.get("details") or (), RETENTION_PERIOD)
                evaluated.add(condition.condition_id)
                key = snapshot.signature(condition, item)
                if not item["participation_count"]:
                    rejected_counts["zero_participation"] += 1
                elif key is None or key in seen_behaviors:
                    rejected_counts["behavior_duplicates"] += 1
                else:
                    seen_behaviors.add(key)
                    accepted.add(condition.condition_id)
                    metrics[condition.condition_id] = item
                if time.perf_counter() >= next_yield:
                    time.sleep(0.001)
                    next_yield = time.perf_counter() + 0.02
            return condition.condition_id in metrics

        generator = StrategyConditionGenerator()
        generated = generator.generate(count, condition_type=normalized_type,
            exclude_signatures=existing, exclude_ids=retired, accept_candidate=accept,
            parameter_grid=behavior_parameter_grid(records), ranked_predictions=True)
        conditions = []
        seen_ids = set()
        for item in generated:
            # Keep the boundary safe even for an alternate candidate provider:
            # labels, test period and old identities cannot count as new rules.
            key = semantic_signature(item.params, item.data_source)
            if (key in existing or item.condition_id in retired or item.condition_id in seen_ids
                    or not accept(item)):
                continue
            existing.add(key)
            seen_ids.add(item.condition_id)
            params = {**item.params, "test_period": period, "rule_version": STRATEGY_HIT_RULE_VERSION}
            conditions.append(StrategyCondition(item.condition_id, item.name, params))
            if len(conditions) == count:
                break
        # Never publish metrics calculated against a moving history/validity
        # snapshot as fresh. The caller can retry after recovery completes.
        with self.storage._connect() as connection:
            unchanged = validity_version == statistics_source_version(connection, "")
        if not unchanged or (revision and revision != self._source_revision()):
            raise ValueError("历史数据正在更新，请稍后重新生成条件")
        if persist:
            saved = self.storage.save_generated_conditions(conditions, test_period=period,
                status="RUNNING", new_only=True, population_version=population_version,
                validity_version=validity_version)
            if saved != len(conditions):
                raise ValueError("条件库已被其他任务更新，请重新生成剩余数量")
        scan = dict(getattr(generator, "last_scan", {}))
        scan.update(rejected_counts)
        scan["evaluated"] = len(evaluated)
        return conditions, metrics, scan

    def _source_revision(self) -> str:
        value = getattr(self.source, "source_version", "")
        return str(value() if callable(value) else value or "")

    def _screen_generated_conditions(self, conditions, records, *, revision=None):
        """Calculate before saving; incomplete/unverified history never means zero."""
        revision = self._source_revision() if revision is None else revision
        from .prediction_integrity import validity_records, statistics_source_version
        with self.storage._connect() as connection:
            flags = validity_records(connection)
            validity_version = statistics_source_version(connection, "")
        metrics = self.statistics.calculate_many(conditions, records, period=RETENTION_PERIOD, persist=False)
        with self.storage._connect() as connection:
            unchanged = validity_version == statistics_source_version(connection, "")
        rejected = set(zero_participation_ids(conditions, metrics, records, flags)) if (
            unchanged and revision and revision == self._source_revision()
        ) else set()
        if rejected:
            self.storage.retire_generated_conditions(
                [c for c in conditions if c.condition_id in rejected],
                reason="ZERO_PARTICIPATION_100", validity_version=validity_version,
            )
        return [c for c in conditions if c.condition_id not in rejected], metrics

    def prune_generated_conditions(self) -> dict[str, int]:
        """Screen saved rules against a single fresh canonical history snapshot."""
        duplicate_ids = self.storage.deduplicate_generated_conditions()
        saved_items = sorted(self.storage.list_generated_conditions(1_000_000),
                             key=lambda item: (item["created_at"], item["condition_id"]))
        conditions = [StrategyCondition(item["condition_id"], item["condition_name"], item["condition_params"])
                      for item in saved_items]
        if not conditions:
            return {"duplicates": len(duplicate_ids), "zero_participation": 0}
        revision = self._source_revision()
        records = list(self.source.backtest_records())
        from .condition_retention import complete_window
        if not complete_window(records):
            return {"duplicates": len(duplicate_ids), "zero_participation": 0}
        from .prediction_integrity import validity_records, statistics_source_version
        with self.storage._connect() as connection:
            flags = validity_records(connection)
            validity_version = statistics_source_version(connection, "")
        # Destructive retention decisions never consume display caches. A
        # revision may have advanced between another worker's history read
        # and cache write, even when that cache's key looks current.
        metrics = self.statistics.calculate_many(conditions, records, period=RETENTION_PERIOD,
                                                 persist=False)
        rejected = set(zero_participation_ids(conditions, metrics, records, flags))
        snapshot = BehaviorSnapshot(records, flags)
        seen = set()
        behavior_duplicates = []
        for condition in conditions:
            if condition.condition_id in rejected or snapshot.protected(condition):
                continue
            key = snapshot.signature(condition, metrics.get(condition.condition_id))
            if key is None:
                continue
            if key in seen:
                behavior_duplicates.append(condition)
            else:
                seen.add(key)
        removed = []
        behavior_removed = []
        if rejected and revision and revision == self._source_revision():
            removed = self.storage.retire_generated_conditions(
                [c for c in conditions if c.condition_id in rejected], reason="ZERO_PARTICIPATION_100",
                validity_version=validity_version,
            )
        if behavior_duplicates and revision and revision == self._source_revision():
            behavior_removed = self.storage.retire_generated_conditions(
                behavior_duplicates, reason="DUPLICATE_BEHAVIOR_100", validity_version=validity_version)
            duplicate_ids.extend(behavior_removed)
        if revision and revision == self._source_revision():
            with self.storage._connect() as connection:
                unchanged = validity_version == statistics_source_version(connection, "")
            if unchanged:
                from .evaluator import STATISTICS_SEMANTICS
                self.storage.save_statistics_batch(
                    [c for c in conditions if c.condition_id not in set(removed + behavior_removed)], metrics,
                    period=RETENTION_PERIOD, source_version=revision + ":" + STATISTICS_SEMANTICS,
                    persist_records=False,
                )
        if duplicate_ids or removed:
            import logging
            logging.getLogger(__name__).info("Condition cleanup: duplicate_rules=%s zero_participation_100=%s",
                                             len(duplicate_ids), len(removed))
        return {"duplicates": len(duplicate_ids), "zero_participation": len(removed)}

    def predict(self, condition: StrategyCondition) -> tuple[str, ...]:
        if int(condition.params.get("rule_version") or 0) != STRATEGY_HIT_RULE_VERSION:
            return ()
        return self.predictions.predict(condition)

    def predict_many(
        self,
        conditions: Sequence[StrategyCondition],
        *,
        records: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, tuple[str, ...]]:
        source_records = list(records) if records is not None else list(self.source.backtest_records())
        eligible = [
            condition for condition in conditions
            if int(condition.params.get("rule_version") or 0) == STRATEGY_HIT_RULE_VERSION
        ]
        values = self.predictions.predict_many(eligible, records=source_records)
        return {
            condition.condition_id: values.get(condition.condition_id, ())
            for condition in conditions
        }

    def load_generated_conditions(self, limit: int = MAX_CANDIDATES) -> list[StrategyCondition]:
        """Rehydrate saved generated conditions with their stable IDs."""
        output = []
        for item in self.storage.list_generated_conditions(limit):
            params = dict(item.get("condition_params") or {})
            if (
                normalize_condition_type(params.get("condition_type"))
                and int(params.get("rule_version") or 0) == STRATEGY_HIT_RULE_VERSION
            ):
                output.append(
                    StrategyCondition(
                        str(item["condition_id"]),
                        str(item.get("condition_name") or item["condition_id"]),
                        params,
                    )
                )
        return output

    @staticmethod
    def _period_size(period: str | int | None) -> int | None:
        return StrategyLabBacktestAdapter.period_size(period)

    def statistics_for_conditions(
        self,
        conditions: Sequence[StrategyCondition],
        *,
        period: str | int | None = "最近100期",
        records: Sequence[dict[str, Any]] | None = None,
        persist_records: bool = False,
    ) -> dict[str, dict[str, Any]]:
        """Delegate all page-facing calculation to the canonical service."""
        condition_list = list(conditions)
        if records is None and condition_list:
            cached = self.statistics.persisted_many(
                self.storage,
                [
                    {
                        "condition_id": condition.condition_id,
                        "condition_params": dict(condition.params),
                        "test_period": period,
                    }
                    for condition in condition_list
                ],
            )
            if len(cached) == len(condition_list):
                return cached
        selected_records = list(records) if records is not None else list(self.source.backtest_records())
        if not selected_records:
            raise ValueError("数据不完整")
        return self.statistics.calculate_many(
            condition_list,
            selected_records,
            period=period,
            persist=True,
            persist_records=persist_records,
        )

    def cached_statistics_for_conditions(
        self,
        conditions: Sequence[StrategyCondition],
        *,
        period: str | int | None = "最近100期",
    ) -> dict[str, dict[str, Any]]:
        """Return persisted metrics without triggering a historical backtest.

        Page navigation must stay responsive even when the statistics cache is
        incomplete.  Callers can render the cached subset immediately and
        schedule :meth:`statistics_for_conditions` as a background warm-up.
        """
        condition_list = list(conditions)
        if not condition_list:
            return {}
        exact = self.statistics.persisted_many(
            self.storage,
            [
                {
                    "condition_id": condition.condition_id,
                    "condition_params": dict(condition.params),
                    "test_period": period,
                }
                for condition in condition_list
            ],
        )
        if len(exact) >= len(condition_list):
            return exact

        # A source revision changes whenever a new draw is imported, so an
        # exact cache miss is common immediately after refresh.  Recomputing
        # 1,300 conditions during page navigation makes the table appear
        # blank.  Use the newest same-period rows as a display snapshot while
        # the canonical refresh runs in the background.  Parameter signatures
        # still have to match, so an unrelated condition can never leak into
        # the row.  This path is read-only and never changes settlement data.
        missing = [c for c in condition_list if c.condition_id not in exact]
        try:
            period_key = self.storage.period_key(period)
            ids = [str(c.condition_id) for c in missing]
            placeholders = ",".join("?" for _ in ids)
            if ids:
                with self.storage._connect() as connection:
                    from .evaluator import STATISTICS_SEMANTICS
                    from .prediction_integrity import statistics_source_version
                    expected_version = statistics_source_version(connection, self.statistics._source_version())
                    marker = ":" + STATISTICS_SEMANTICS
                    validity_suffix = expected_version.partition(marker)[2]
                    rows = connection.execute(
                        f"""SELECT condition_id, params_signature,
                                   participation_count, hit_count, miss_count,
                                   accuracy, max_hit_streak, max_miss_streak,
                                   updated_at, source_version
                            FROM condition_statistics
                            WHERE period_key=? AND rule_version=?
                              AND condition_id IN ({placeholders})
                            ORDER BY updated_at DESC""",
                        (str(period_key), 2, *ids),
                    ).fetchall()
                signatures = {
                    str(c.condition_id): self.storage.params_signature(dict(c.params))
                    for c in missing
                }
                for row in rows:
                    condition_id = str(row[0])
                    if condition_id in exact or row[1] != signatures.get(condition_id):
                        continue
                    cached_version = str(row[9] or "")
                    if marker not in cached_version or cached_version.partition(marker)[2] != validity_suffix:
                        continue
                    exact[condition_id] = {
                        "condition_id": condition_id,
                        "period": period,
                        "participation_count": int(row[2] or 0),
                        "hit_count": int(row[3] or 0),
                        "miss_count": int(row[4] or 0),
                        "accuracy": row[5],
                        "max_hit_streak": int(row[6] or 0),
                        "max_miss_streak": int(row[7] or 0),
                        "stale": True,
                    }
        except Exception:
            # The fallback is only a responsiveness aid.  The canonical
            # background path remains the source of truth if a legacy schema
            # cannot provide a snapshot.
            pass
        return exact

    def validate(self, conditions: Sequence[StrategyCondition], limit: int = 20) -> dict[str, Any]:
        records = list(self.source.backtest_records())
        if not records:
            raise ValueError("数据不完整")
        canonical = self.statistics.calculate_many(conditions, records, period=limit, persist=True)
        return {
            condition_id: {
                **metrics,
                "samples": metrics["participation_count"],
                "hits": metrics["hit_count"],
                "errors": metrics["miss_count"],
                "max_win": metrics["max_hit_streak"],
                "max_loss": metrics["max_miss_streak"],
            }
            for condition_id, metrics in canonical.items()
        }

    def run_generation_batch(
        self,
        *,
        limit: int,
        period: str,
        condition_type: str,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Generate, load History once, backtest/save once, and return one UI payload."""
        import time

        started = time.perf_counter()
        before_opens = self.storage.connection_open_count
        revision = self._source_revision()
        records = list(self.source.backtest_records())
        conditions, retention_statistics, scan = self._generate_new_conditions(
            limit, period, condition_type, records, revision=revision, persist=True)
        if progress_callback is not None:
            progress_callback({"stage": "BACKTESTING", "conditions": conditions, "period": RETENTION_PERIOD,
                               "statistics": retention_statistics, "requested_count": limit})
        predictions = self.predict_many(conditions, records=records)
        prediction_issue = (
            self.predictions.target_issue(records)
            if records
            else ""
        )
        source_version_value = getattr(self.source, "source_version", "")
        source_version = str(
            source_version_value() if callable(source_version_value) else source_version_value or ""
        )
        attempted_at = datetime.now().astimezone().isoformat(timespec="seconds")
        persisted_predictions = self.storage.latest_prediction_records(
            [condition.condition_id for condition in conditions], issue=prediction_issue,
            include_flagged=True,
        )
        prediction_metadata = {}
        for condition in conditions:
            record = dict(persisted_predictions.get(condition.condition_id) or {})
            prediction_metadata[condition.condition_id] = {
                "issue": prediction_issue,
                "created_at": str(record.get("created_at") or attempted_at),
                "source_version": str(record.get("source_version") or source_version),
                "status": str(
                    record.get("prediction_status")
                    or ("PENDING" if predictions.get(condition.condition_id) else "NOT_TRIGGERED")
                ),
                "reason": record.get('prediction_reason') or ("" if predictions.get(condition.condition_id) else "当前条件未触发"),
            }
        if self._period_size(period) == 100:
            from .evaluator import STATISTICS_SEMANTICS
            statistics = {c.condition_id: retention_statistics[c.condition_id] for c in conditions}
            self.storage.save_statistics_batch(conditions, statistics, period=period,
                                               source_version=revision + ":" + STATISTICS_SEMANTICS, persist_records=True)
        else:
            statistics = self.statistics_for_conditions(
                conditions, period=period, records=records, persist_records=True
            )
        return {
            "conditions": conditions,
            "predictions": predictions,
            "prediction_issue": prediction_issue,
            "prediction_metadata": prediction_metadata,
            "statistics": statistics,
            "requested_count": max(1, min(int(limit), MAX_CANDIDATES)),
            "shortfall_count": max(0, min(int(limit), MAX_CANDIDATES) - len(conditions)),
            "discarded_count": sum(scan.get(key, 0) for key in ("duplicates", "retired", "zero_participation", "behavior_duplicates")),
            "scan_counts": scan,
            "instrumentation": {
                "GENERATION_TIME": round((time.perf_counter() - started) * 1000.0, 2),
                "HISTORY_LOAD_COUNT": 1,
                "DB_OPEN_COUNT": self.storage.connection_open_count - before_opens,
                "BACKTEST_BATCH_COUNT": 1,
                "UI_REFRESH_COUNT": 1,
            },
        }

    def recover_closed_loop(self) -> dict[str, int]:
        result = self.predictions.recover(self.settlements)
        self.prune_generated_conditions()
        return result

    def run_full_loop(self, *, limit: int = 10, period: str = "最近100期") -> dict[str, Any]:
        conditions = self.generate_conditions(limit, period)
        run = self.backtest.run(conditions, period=period)
        predictions = self.predict_many(conditions)
        validation = self.statistics_for_conditions(conditions, period=period)
        return {"conditions": conditions, "backtest": run, "predictions": predictions, "validation": validation}

    def simulate(self, conditions: Sequence[StrategyCondition], *, period: str = "最近100期") -> SimulationResult:
        records = list(self.source.backtest_records())
        window = self.backtest.period_size(period)
        if window is not None:
            records = records[-window:]
        if not records:
            raise ValueError("数据不完整")
        metrics = self.statistics.calculate_many(conditions, records, period=period, persist=False)
        hits = sum(item["hit_count"] for item in metrics.values())
        errors = sum(item["miss_count"] for item in metrics.values())
        samples = hits + errors
        max_win = max((item["max_hit_streak"] for item in metrics.values()), default=0)
        max_loss = max((item["max_miss_streak"] for item in metrics.values()), default=0)
        simulation_id = f"SIM-{datetime.now():%Y%m%d%H%M%S}-{uuid4().hex[:8]}"
        accuracy = round(hits / samples * 100, 2) if samples else None
        value = SimulationResult(simulation_id, len(conditions), samples, hits, errors, accuracy, max_win, max_loss)
        self.storage.save_simulation_run(
            {
                "simulation_id": simulation_id,
                "condition_ids": [condition.condition_id for condition in conditions],
                "parameters": {"period": period},
                "result_summary": value.__dict__,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            }
        )
        return value


__all__ = ["SimulationResult", "StrategyLabLiveWorkflow"]
