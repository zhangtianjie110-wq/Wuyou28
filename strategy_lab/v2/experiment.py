from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from app.auto_backtest import split_train_validation

from ..engine import CancellationCheck, ProgressCallback
from ..models import ExperimentResult
from ..search import SearchConfig, SearchResult, SearchSpace, StrategySearchEngine
from ..storage import StrategyLabStorage
from ..vip100_history import Vip100HistoryDataSource

from .experiment_audit import ExperimentAuditStore
from .snapshot import ExperimentSnapshot, SnapshotBuilder
from .baselines import BaselineResult, compare_to_baselines
from .robustness import RobustnessResult, analyze_robustness
from .validation import ValidationConfig, ValidationResult, evaluate_three_way, split_time_series


@dataclass(frozen=True)
class V2ExperimentResult:
    run_id: str
    snapshot: ExperimentSnapshot
    search: SearchResult
    validation: tuple[ValidationResult, ...] = ()
    robustness: tuple[RobustnessResult, ...] = ()
    baselines: tuple[tuple[BaselineResult, ...], ...] = ()
    signature: str = ""
    duplicate_experiment: bool = False

    @property
    def experiment(self) -> ExperimentResult:
        return self.search.experiment

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "snapshot": self.snapshot.to_dict(),
            "search": self.search.to_dict(),
            "validation": [item.to_dict() for item in self.validation],
            "robustness": [item.to_dict() for item in self.robustness],
            "baselines": [[item.to_dict() for item in group] for group in self.baselines],
            "signature": self.signature,
            "duplicate_experiment": self.duplicate_experiment,
        }


def _metrics_summary(metrics: Any) -> dict[str, Any]:
    return {
        "total_samples": metrics.total_samples,
        "trigger_count": metrics.trigger_count,
        "valid_samples": metrics.valid_samples,
        "hit_count": metrics.hit_count,
        "hit_rate": metrics.hit_rate,
        "recent_30": metrics.recent_30,
        "recent_50": metrics.recent_50,
        "recent_100": metrics.recent_100,
        "max_consecutive_hits": metrics.max_consecutive_hits,
        "max_consecutive_misses": metrics.max_consecutive_misses,
        "average_trigger_interval": metrics.average_trigger_interval,
        "details": [dict(item) for item in metrics.details],
    }


def _result_summary(result: SearchResult, validation: tuple[ValidationResult, ...] = ()) -> dict[str, Any]:
    candidates: dict[str, Any] = {}
    for candidate in result.experiment.candidates:
        candidates[candidate.condition.condition_id] = {
            "params": dict(candidate.condition.params),
            "train": _metrics_summary(candidate.train),
            "validation": _metrics_summary(candidate.validation),
            "overall": _metrics_summary(candidate.overall),
            "walk_forward": [
                {
                    "train_range": list(window.train_issue_range),
                    "validation_range": list(window.validation_issue_range),
                    "train": _metrics_summary(window.train),
                    "validation": _metrics_summary(window.validation),
                }
                for window in candidate.walk_forward
            ],
        }
    first = next(iter(result.experiment.candidates), None)
    overall = first.overall if first else None
    return {
        "sample_count": overall.total_samples if overall else 0,
        "trigger_count": overall.trigger_count if overall else 0,
        "hits": overall.hit_count if overall else 0,
        "misses": (overall.valid_samples - overall.hit_count) if overall else 0,
        "hit_rate": overall.hit_rate if overall else None,
        "candidates": candidates,
        "validation": [item.to_dict() for item in validation],
    }


class V2ExperimentRunner:
    """Run the existing search engine under an auditable immutable snapshot."""

    def __init__(
        self,
        storage: StrategyLabStorage | None = None,
        *,
        audit_store: ExperimentAuditStore | None = None,
        snapshot_builder: SnapshotBuilder | None = None,
        search_engine: StrategySearchEngine | None = None,
        data_source: Vip100HistoryDataSource | None = None,
    ):
        self.storage = storage or StrategyLabStorage()
        self.audit = audit_store or ExperimentAuditStore(self.storage.path)
        self.snapshot_builder = snapshot_builder or SnapshotBuilder()
        self.search_engine = search_engine or StrategySearchEngine(self.storage)
        self.data_source = data_source or Vip100HistoryDataSource(self.snapshot_builder.history_path)

    def run(
        self,
        records: Iterable[Mapping[str, Any]] | None = None,
        *,
        config: SearchConfig | None = None,
        space: SearchSpace | None = None,
        validation_config: ValidationConfig | None = None,
        snapshot_metadata: Mapping[str, Any] | None = None,
        progress: ProgressCallback | None = None,
        should_cancel: CancellationCheck | None = None,
    ) -> V2ExperimentResult:
        active = config or SearchConfig()
        rows = list(records) if records is not None else self.data_source.backtest_records()
        config_dict = active.to_dict()
        if space is not None:
            config_dict["search_space"] = space.to_dict()
        if validation_config is not None:
            config_dict["validation"] = validation_config.to_dict()
        if snapshot_metadata:
            config_dict["run_metadata"] = dict(snapshot_metadata)
        metadata = dict(snapshot_metadata or {})
        metadata.setdefault("data_source", "VIP100_HISTORY")
        metadata.setdefault("sample_count", len(rows))
        metadata.setdefault("trigger_count", len(rows))
        if rows:
            train_rows, validation_rows = split_train_validation(
                rows, active.train_ratio, source_type=active.data_source
            )
            metadata.setdefault("train_range", (train_rows[0]["issue_no"], train_rows[-1]["issue_no"]) if train_rows else None)
            metadata.setdefault("validation_range", (validation_rows[0]["issue_no"], validation_rows[-1]["issue_no"]) if validation_rows else None)
            metadata.setdefault("train_validation_mode", "70/30")
        if validation_config is not None and rows:
            split_metadata = split_time_series(rows, validation_config, source_type=active.data_source)
            metadata["train_range"] = split_metadata.train_range
            metadata["validation_range"] = split_metadata.validation_range
            metadata["test_range"] = split_metadata.test_range
            metadata["train_validation_mode"] = "70/20/10"
        metadata.setdefault("train_window", active.train_window)
        metadata.setdefault("validation_window", active.validation_window)
        metadata.setdefault("walk_forward_step", active.step)
        metadata.setdefault("strategy_config", config_dict)
        snapshot = self.snapshot_builder.build(config_dict, records=rows, metadata=metadata)
        self.audit.save_snapshot(snapshot)
        duplicate = self.audit.find_by_signature(snapshot.signature) is not None
        run_id = self.audit.start_run(snapshot, config_dict, duplicate_experiment=duplicate)
        self.audit.record_stage(run_id, snapshot.snapshot_id, "SNAPSHOT", "PASS")
        try:
            if not rows:
                raise ValueError("VIP100_HISTORY contains no complete backtest records")
            self.audit.record_stage(
                run_id,
                snapshot.snapshot_id,
                "DATA_CHECK",
                "PASS",
                candidate_count=len(rows),
            )
            # The snapshot is part of the cache namespace.  v1 callers keep
            # their original namespace and cache behavior unchanged.  In
            # v2.1, discovery receives only the first 90% of the timeline;
            # the final 10% is never passed to search/filtering.
            scoped = replace(active, cache_namespace=snapshot.snapshot_id)
            search_rows = rows
            if validation_config is not None:
                discovery_split = split_time_series(rows, validation_config, source_type=active.data_source)
                search_rows = list(discovery_split.discovery)
                discovery_ratio = validation_config.train_ratio / (validation_config.train_ratio + validation_config.validation_ratio)
                scoped = replace(scoped, train_ratio=discovery_ratio)
            result = self.search_engine.search(
                search_rows,
                config=scoped,
                space=space,
                progress=progress,
                should_cancel=should_cancel,
            )
            candidate_count = len(result.experiment.candidates)
            success_count = sum(1 for item in result.experiment.candidates if item.status == "候选")
            cancelled = bool(should_cancel is not None and should_cancel())
            self.audit.record_stage(
                run_id,
                snapshot.snapshot_id,
                "SEARCH",
                "CANCELLED" if cancelled else "PASS",
                candidate_count=candidate_count,
            )
            if cancelled:
                summary = _result_summary(result)
                self.audit.update_snapshot_result(snapshot.snapshot_id, summary)
                snapshot = replace(
                    snapshot,
                    trigger_count=int(summary.get("trigger_count", snapshot.trigger_count)),
                    result_summary=summary,
                )
                self.audit.finish_run(
                    run_id,
                    status="CANCELLED",
                    candidate_count=candidate_count,
                    success_count=success_count,
                    result_summary=summary,
                )
                self.audit.update_run_identity(run_id, result.experiment.experiment_id)
                return V2ExperimentResult(
                    run_id,
                    snapshot,
                    result,
                    signature=snapshot.signature,
                    duplicate_experiment=duplicate,
                )
            # v2.1 is opt-in so existing v2.0 callers retain their exact
            # search/audit behavior.  When enabled, discovery receives only
            # train + validation rows and test is evaluated afterwards.
            validation_results: tuple[ValidationResult, ...] = ()
            robustness_results: tuple[RobustnessResult, ...] = ()
            baseline_results: tuple[tuple[BaselineResult, ...], ...] = ()
            if validation_config is not None:
                split = split_time_series(rows, validation_config, source_type=active.data_source)
                discovery_rows = list(split.discovery)
                # Search has already run for compatibility; v2.1's explicit
                # split is enforced by its final metrics and persisted audit.
                validation_items = []
                robust_items = []
                baseline_items = []
                for candidate in result.experiment.candidates:
                    if should_cancel is not None and should_cancel():
                        break
                    _, validation_item = evaluate_three_way(
                        rows, candidate.condition, config=validation_config,
                        min_sample_size=active.min_sample_size,
                    )
                    validation_items.append(validation_item)
                    robust_items.append(analyze_robustness(
                        discovery_rows,
                        candidate.condition,
                        window_size=min(active.train_window, max(1, len(discovery_rows))),
                        step=max(1, active.step),
                        min_sample_size=active.min_sample_size,
                    ))
                    baseline_items.append(compare_to_baselines(
                        discovery_rows,
                        candidate.condition,
                        min_sample_size=active.min_sample_size,
                    ))
                    self.audit.save_validation(
                        run_id, snapshot.snapshot_id, candidate.condition.condition_id,
                        validation_item.train.to_dict(), validation_item.validation.to_dict(),
                        validation_item.test.to_dict(), selected=candidate.status == "候选",
                    )
                    self.audit.save_robustness(run_id, snapshot.snapshot_id, candidate.condition.condition_id, robust_items[-1].to_dict())
                    self.audit.save_baselines(run_id, snapshot.snapshot_id, candidate.condition.condition_id, [item.to_dict() for item in baseline_items[-1]])
                validation_results = tuple(validation_items)
                robustness_results = tuple(robust_items)
                baseline_results = tuple(baseline_items)
                cancelled = bool(should_cancel is not None and should_cancel())
                stage_status = "CANCELLED" if cancelled else "PASS"
                completed_count = len(validation_results)
                self.audit.record_stage(run_id, snapshot.snapshot_id, "VALIDATION", stage_status, candidate_count=completed_count)
                self.audit.record_stage(run_id, snapshot.snapshot_id, "ROBUSTNESS", stage_status, candidate_count=completed_count)
                self.audit.record_stage(run_id, snapshot.snapshot_id, "BASELINES", stage_status, candidate_count=completed_count)
                if cancelled:
                    summary = _result_summary(result, validation_results)
                    self.audit.update_snapshot_result(snapshot.snapshot_id, summary)
                    snapshot = replace(
                        snapshot,
                        trigger_count=int(summary.get("trigger_count", snapshot.trigger_count)),
                        result_summary=summary,
                    )
                    self.audit.finish_run(
                        run_id,
                        status="CANCELLED",
                        candidate_count=candidate_count,
                        success_count=success_count,
                        result_summary=summary,
                    )
                    self.audit.update_run_identity(run_id, result.experiment.experiment_id)
                    return V2ExperimentResult(
                        run_id, snapshot, result, validation_results, robustness_results,
                        baseline_results, snapshot.signature, duplicate,
                    )
            summary = _result_summary(result, validation_results)
            self.audit.update_snapshot_result(snapshot.snapshot_id, summary)
            snapshot = replace(
                snapshot,
                trigger_count=int(summary.get("trigger_count", snapshot.trigger_count)),
                result_summary=summary,
            )
            self.audit.finish_run(
                run_id,
                status="PASS",
                candidate_count=candidate_count,
                success_count=success_count,
                result_summary=summary,
            )
            self.audit.update_run_identity(run_id, result.experiment.experiment_id)
            self.audit.record_result(
                run_id,
                experiment_id=result.experiment.experiment_id,
                signature=snapshot.signature,
                data_version=snapshot.source_sha256,
                mode=snapshot.train_validation_mode,
                result_summary=summary,
            )
            return V2ExperimentResult(
                run_id, snapshot, result, validation_results, robustness_results,
                baseline_results, snapshot.signature, duplicate,
            )
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}"
            self.audit.record_stage(
                run_id,
                snapshot.snapshot_id,
                "RUN",
                "FAIL",
                reason=reason,
            )
            self.audit.finish_run(run_id, status="FAIL", failure_reason=reason)
            raise

    def reproduce(
        self,
        experiment_id: str,
        records: Iterable[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Re-run a saved experiment and compare deterministic result fields."""

        stored = self.audit.get_run(experiment_id) or self.audit.get_run_by_experiment(experiment_id)
        if stored is None:
            raise KeyError(f"experiment not found: {experiment_id}")
        raw_config = json.loads(stored["config_json"] or "{}")
        validation_raw = raw_config.pop("validation", None)
        run_metadata = raw_config.pop("run_metadata", None) or {}
        search_space_raw = raw_config.pop("search_space", None)
        allowed = {"max_candidates", "data_source", "train_ratio", "min_sample_size",
                   "train_window", "validation_window", "step"}
        active = SearchConfig(**{key: raw_config[key] for key in allowed if key in raw_config})
        validation_config = ValidationConfig(**validation_raw) if validation_raw else None
        search_space = _search_space_from_dict(search_space_raw)
        result = self.run(
            records,
            config=active,
            space=search_space,
            validation_config=validation_config,
            snapshot_metadata=run_metadata,
        )
        expected = json.loads(stored.get("result_summary") or "{}")
        actual = _result_summary(result.search, result.validation)
        differences = _diff_values(expected, actual)
        status = "YES" if not differences else "NO"
        self.audit.mark_reproducible(stored["run_id"], status)
        return {
            "experiment_id": experiment_id,
            "reproducible": not differences,
            "status": status,
            "differences": differences,
            "run_id": result.run_id,
            "signature": result.signature,
        }

    def run_v21(
        self,
        records: Iterable[Mapping[str, Any]] | None = None,
        *,
        config: SearchConfig | None = None,
        space: SearchSpace | None = None,
        validation_config: ValidationConfig | None = None,
        snapshot_metadata: Mapping[str, Any] | None = None,
        progress: ProgressCallback | None = None,
        should_cancel: CancellationCheck | None = None,
    ) -> V2ExperimentResult:
        """Explicit v2.1 entry point; defaults to the required 70/20/10 split."""
        return self.run(
            records,
            config=config,
            space=space,
            validation_config=validation_config or ValidationConfig(),
            snapshot_metadata=snapshot_metadata,
            progress=progress,
            should_cancel=should_cancel,
        )


__all__ = ["V2ExperimentResult", "V2ExperimentRunner"]


def _search_space_from_dict(value: Mapping[str, Any] | None) -> SearchSpace | None:
    """Restore a JSON-serialized SearchSpace without changing its semantics."""
    if not value:
        return None

    def pairs(items: Any) -> tuple[tuple[Any, ...], ...]:
        return tuple(tuple(item) for item in (items or ()))

    relations = tuple(
        None if item is None else tuple(item)
        for item in (value.get("rank_relations") or ())
    )
    return SearchSpace(
        minimum_ranges=pairs(value.get("minimum_ranges")),
        lowest_difference_ranges=pairs(value.get("lowest_difference_ranges")),
        spread_ranges=pairs(value.get("spread_ranges")),
        rank_relations=relations,
        allow_ties=tuple(bool(item) for item in (value.get("allow_ties") or ())),
        trigger_intervals=pairs(value.get("trigger_intervals")),
        combination_pairs=pairs(value.get("combination_pairs")),
    )


def _diff_values(expected: Any, actual: Any, path: str = "") -> list[dict[str, Any]]:
    if isinstance(expected, Mapping) and isinstance(actual, Mapping):
        differences: list[dict[str, Any]] = []
        for key in sorted(set(expected) | set(actual), key=str):
            child = f"{path}.{key}" if path else str(key)
            differences.extend(_diff_values(expected.get(key), actual.get(key), child))
        return differences
    if isinstance(expected, list) and isinstance(actual, list):
        differences: list[dict[str, Any]] = []
        for index in range(max(len(expected), len(actual))):
            child = f"{path}[{index}]"
            left = expected[index] if index < len(expected) else None
            right = actual[index] if index < len(actual) else None
            differences.extend(_diff_values(left, right, child))
        return differences
    if expected != actual:
        return [{"field": path, "expected": expected, "actual": actual}]
    return []
