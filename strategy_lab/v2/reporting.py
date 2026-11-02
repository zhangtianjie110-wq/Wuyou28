"""Read-only experiment reporting, comparison and export helpers."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .experiment_audit import DEFAULT_PATH, ExperimentAuditStore


def _json(value: Any, default: Any = None) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list, tuple)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _metric(metric: Mapping[str, Any] | None) -> dict[str, Any]:
    metric = dict(metric or {})
    details = [dict(item) for item in metric.get("details") or ()]
    outcomes = [item for item in details if item.get("hit") is not None]
    recent_200 = metric.get("recent_200")
    if recent_200 is None:
        recent = outcomes[-200:]
        recent_200 = round(sum(bool(item.get("hit")) for item in recent) / len(recent) * 100, 2) if recent else None
    current_state = "N/A"
    current_streak = None
    if outcomes:
        current_state = "HIT" if outcomes[-1].get("hit") else "MISS"
        current_streak = 0
        for item in reversed(outcomes):
            if bool(item.get("hit")) == bool(outcomes[-1].get("hit")):
                current_streak += 1
            else:
                break
    return {
        "sample_count": metric.get("total_samples", metric.get("sample_count", "N/A")),
        "trigger_count": metric.get("trigger_count", "N/A"),
        "valid_samples": metric.get("valid_samples", "N/A"),
        "hits": metric.get("hit_count", metric.get("hits", "N/A")),
        "misses": metric.get("misses", (metric.get("valid_samples", 0) - metric.get("hit_count", 0)) if metric.get("valid_samples") is not None and metric.get("hit_count") is not None else "N/A"),
        "hit_rate": metric.get("hit_rate", "N/A"),
        "recent_30": metric.get("recent_30", "N/A"),
        "recent_50": metric.get("recent_50", "N/A"),
        "recent_100": metric.get("recent_100", "N/A"),
        "recent_200": recent_200 if recent_200 is not None else "N/A",
        "max_win_streak": metric.get("max_consecutive_hits", "N/A"),
        "max_loss_streak": metric.get("max_consecutive_misses", "N/A"),
        "current_streak": current_streak if current_streak is not None else "N/A",
        "current_state": current_state,
        "average_trigger_interval": metric.get("average_trigger_interval", "N/A"),
        "details": details,
    }


def _range(value: Any) -> Any:
    parsed = _json(value)
    if isinstance(parsed, list) and len(parsed) == 2:
        return tuple(parsed)
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return tuple(value)
    return "N/A"


def _unique_path(path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    index = 2
    while True:
        candidate = target.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


class ExperimentReportService:
    """Build reports from persisted results without recalculating history."""

    def __init__(self, audit_store: ExperimentAuditStore | None = None, path: str | Path = DEFAULT_PATH):
        self.audit = audit_store or ExperimentAuditStore(path)

    def _run(self, experiment_id: str) -> dict[str, Any]:
        run = self.audit.get_run(experiment_id) or self.audit.get_run_by_experiment(experiment_id)
        if run is None:
            raise KeyError(f"experiment not found: {experiment_id}")
        return run

    def load(self, experiment_id: str) -> dict[str, Any]:
        try:
            from .. import __version__ as strategy_lab_version
        except ImportError:
            strategy_lab_version = "N/A"
        run = self._run(experiment_id)
        snapshot_row = self.audit.get_snapshot(run["snapshot_id"]) or {}
        snapshot = _json(snapshot_row.get("snapshot_json"), {}) or {}
        summary = _json(run.get("result_summary"), {}) or snapshot.get("result_summary") or {}
        candidates = summary.get("candidates") or {}
        condition_id = next(iter(candidates), None)
        candidate = candidates.get(condition_id, {}) if condition_id else {}
        overall = _metric(candidate.get("overall"))
        validation_rows = self.audit.list_validation(run["run_id"])
        validation = self._validation_summary(validation_rows, candidate)
        overall = self._combined_overall(overall, validation)
        snapshot_config = _json(snapshot_row.get("strategy_config"), None)
        strategy_config = snapshot_config if snapshot_config is not None else snapshot.get("strategy_config", {})
        report = {
            "experiment_id": run.get("experiment_id") or experiment_id,
            "run_id": run["run_id"],
            "created_at": snapshot.get("created_at") or run.get("started_at", "N/A"),
            "duplicate": "DUPLICATE" if run.get("duplicate_experiment") else "NEW",
            "signature": run.get("signature") or snapshot_row.get("signature") or snapshot.get("signature", "N/A"),
            "data_source": snapshot_row.get("data_source") or snapshot.get("data_source", "VIP100_HISTORY"),
            "data_range": snapshot_row.get("data_range") or snapshot.get("data_range", "N/A"),
            "start_issue": snapshot_row.get("start_issue") or snapshot.get("start_issue", "N/A"),
            "end_issue": snapshot_row.get("end_issue") or snapshot.get("end_issue", "N/A"),
            "source_sha256": snapshot_row.get("source_sha256") or snapshot.get("source_sha256", "N/A"),
            "strategy_config": strategy_config or {},
            "train_range": _range(snapshot_row.get("train_range") or snapshot.get("train_range")),
            "validation_range": _range(snapshot_row.get("validation_range") or snapshot.get("validation_range")),
            "test_range": _range(snapshot_row.get("test_range") or snapshot.get("test_range")),
            "train_window": snapshot_row.get("train_window", snapshot.get("train_window", "N/A")),
            "validation_window": snapshot_row.get("validation_window", snapshot.get("validation_window", "N/A")),
            "walk_forward_step": snapshot_row.get("walk_forward_step", snapshot.get("walk_forward_step", "N/A")),
            "reproducible_status": run.get("reproducible_status", "N/A"),
            "overall": overall,
            "train_validation": validation,
            "period_results": self.period_results(experiment_id, condition_id=condition_id),
            "walk_forward": self.walk_forward_rows(experiment_id, condition_id=condition_id),
            "audit": self.audit.list_audit(run["run_id"]),
            "strategy_lab_version": strategy_lab_version,
            "vip100_history_version": snapshot.get("source_sha256") or snapshot_row.get("source_sha256", "N/A"),
        }
        return report

    @staticmethod
    def _combined_overall(overall: dict[str, Any], validation: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        """Use persisted split metrics for the experiment-wide sample totals.

        v2.1 selects candidates from the discovery portion, while the report
        must describe the complete train/validation/test experiment.  Only
        additive persisted counters are combined here; no historical results
        are recalculated.
        """
        parts = [validation.get(name, {}) for name in ("TRAIN", "VALIDATION", "TEST")]
        numeric = lambda key: [part.get(key) for part in parts if isinstance(part.get(key), (int, float))]
        samples = numeric("sample_count")
        triggers = numeric("trigger_count")
        hits = numeric("hits")
        misses = numeric("misses")
        if len(samples) != 3:
            return overall
        combined = dict(overall)
        combined["sample_count"] = int(sum(samples))
        if len(triggers) == 3:
            combined["trigger_count"] = int(sum(triggers))
        if len(hits) == 3:
            combined["hits"] = int(sum(hits))
        if len(misses) == 3:
            combined["misses"] = int(sum(misses))
        if isinstance(combined.get("hits"), (int, float)) and isinstance(combined.get("trigger_count"), (int, float)) and combined["trigger_count"]:
            combined["hit_rate"] = round(combined["hits"] / combined["trigger_count"] * 100, 2)
        return combined

    @staticmethod
    def _validation_summary(rows: list[dict[str, Any]], candidate: Mapping[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if rows:
            row = rows[0]
            result["TRAIN"] = _metric(_json(row.get("train_result"), {}))
            result["VALIDATION"] = _metric(_json(row.get("validation_result"), {}))
            result["TEST"] = _metric(_json(row.get("test_result"), {}))
        else:
            result["TRAIN"] = _metric(candidate.get("train"))
            result["VALIDATION"] = _metric(candidate.get("validation"))
            result["TEST"] = {key: "N/A" for key in result["TRAIN"]}
        return result

    def period_results(
        self,
        experiment_id: str,
        *,
        condition_id: str | None = None,
        hit: bool | None = None,
        sort_by: str = "issue",
        descending: bool = False,
    ) -> list[dict[str, Any]]:
        run = self._run(experiment_id)
        rows = self.audit.list_validation(run["run_id"])
        if condition_id:
            rows = [row for row in rows if row.get("condition_id") == condition_id] or rows
        if not rows:
            summary = _json(run.get("result_summary"), {}) or {}
            candidate = (summary.get("candidates") or {}).get(condition_id or next(iter(summary.get("candidates") or {}), ""), {})
            sources = [("TRAIN", candidate.get("train", {})), ("VALIDATION", candidate.get("validation", {}))]
            output = self._flatten_details(sources, candidate.get("params", {}))
        else:
            row = rows[0]
            summary = _json(run.get("result_summary"), {}) or {}
            candidate = (summary.get("candidates") or {}).get(row.get("condition_id", ""), {})
            condition = candidate.get("params") or _json(row.get("condition_snapshot"), {}) or {}
            output = self._flatten_details(
                [("TRAIN", _json(row.get("train_result"), {})),
                 ("VALIDATION", _json(row.get("validation_result"), {})),
                 ("TEST", _json(row.get("test_result"), {}))],
                condition,
            )
        if hit is not None:
            output = [row for row in output if row.get("hit") is hit or row.get("hit") == hit]
        if sort_by:
            output.sort(
                key=lambda row: (row.get(sort_by) is None, str(row.get(sort_by, ""))),
                reverse=descending,
            )
        return output

    @staticmethod
    def _flatten_details(sources: Iterable[tuple[str, Mapping[str, Any]]], condition: Mapping[str, Any]) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        for dataset, metric in sources:
            for detail in metric.get("details") or ():
                output.append({
                    "dataset": dataset,
                    "issue": detail.get("issue_no", "N/A"),
                    "prediction": detail.get("selected", detail.get("prediction", "N/A")),
                    "actual_result": detail.get("actual_combo", detail.get("actual_result", "N/A")),
                    "hit": detail.get("hit", "N/A"),
                    "trigger_reason": detail.get("reason", "N/A"),
                    "strategy_condition": condition,
                })
        return output

    def walk_forward_rows(self, experiment_id: str, *, condition_id: str | None = None) -> list[dict[str, Any]]:
        run = self._run(experiment_id)
        summary = _json(run.get("result_summary"), {}) or {}
        candidates = summary.get("candidates") or {}
        candidate = candidates.get(condition_id or next(iter(candidates), ""), {})
        rows: list[dict[str, Any]] = []
        for index, window in enumerate(candidate.get("walk_forward") or (), start=1):
            validation = _metric(window.get("validation"))
            rows.append({
                "window_index": window.get("index", index),
                "train_start": (window.get("train_range") or ["N/A", "N/A"])[0],
                "train_end": (window.get("train_range") or ["N/A", "N/A"])[1],
                "validation_start": (window.get("validation_range") or ["N/A", "N/A"])[0],
                "validation_end": (window.get("validation_range") or ["N/A", "N/A"])[1],
                "trigger_count": validation["trigger_count"],
                "hits": validation["hits"],
                "misses": validation["misses"],
                "hit_rate": validation["hit_rate"],
            })
        return rows

    @staticmethod
    def walk_forward_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
        triggers = sum(int(row["trigger_count"]) for row in rows if isinstance(row.get("trigger_count"), (int, float)))
        hits = sum(int(row["hits"]) for row in rows if isinstance(row.get("hits"), (int, float)))
        rates = [float(row["hit_rate"]) for row in rows if isinstance(row.get("hit_rate"), (int, float))]
        return {
            "total_windows": len(rows),
            "total_triggers": triggers,
            "total_hits": hits,
            "weighted_hit_rate": round(hits / triggers * 100, 2) if triggers else "N/A",
            "best_window": max(rates) if rates else "N/A",
            "worst_window": min(rates) if rates else "N/A",
        }

    def compare(self, experiment_ids: Iterable[str]) -> list[dict[str, Any]]:
        ids = list(experiment_ids)
        if not 2 <= len(ids) <= 5:
            raise ValueError("实验对比需要选择 2 到 5 个实验")
        output = []
        for experiment_id in ids:
            report = self.load(experiment_id)
            overall = report["overall"]
            validation = report["train_validation"].get("VALIDATION", {})
            output.append({
                "experiment_id": report["experiment_id"],
                "strategy_config": report["strategy_config"],
                "sample_count": overall["sample_count"],
                "trigger_count": overall["trigger_count"],
                "hits": overall["hits"],
                "misses": overall["misses"],
                "hit_rate": overall["hit_rate"],
                "recent_30": overall["recent_30"],
                "recent_50": overall["recent_50"],
                "recent_100": overall["recent_100"],
                "recent_200": overall["recent_200"],
                "max_win_streak": overall["max_win_streak"],
                "max_loss_streak": overall["max_loss_streak"],
                "average_trigger_interval": overall["average_trigger_interval"],
                "validation_hit_rate": validation.get("hit_rate", "N/A"),
                "walk_forward": self.walk_forward_summary(report["walk_forward"]),
                "reproducible_status": report["reproducible_status"],
                "source_sha256": report["source_sha256"],
            })
        return output

    def export_csv(self, experiment_id: str, kind: str = "summary", path: str | Path | None = None) -> Path:
        report = self.load(experiment_id)
        if kind == "summary":
            rows = [{**report["overall"], "experiment_id": report["experiment_id"], "signature": report["signature"], "source_sha256": report["source_sha256"], "created_at": report["created_at"]}]
            default = f"strategy_lab_experiment_{report['experiment_id']}_summary.csv"
        elif kind == "period":
            rows, default = report["period_results"], f"strategy_lab_experiment_{report['experiment_id']}_period.csv"
        elif kind == "walk_forward":
            rows, default = report["walk_forward"], f"strategy_lab_experiment_{report['experiment_id']}_walk_forward.csv"
        else:
            raise ValueError("CSV 类型必须是 summary、period 或 walk_forward")
        target = _unique_path(path or default)
        empty_fields = {
            "summary": ["sample_count", "trigger_count", "valid_samples", "hits", "misses", "hit_rate"],
            "period": ["dataset", "issue", "prediction", "actual_result", "hit", "trigger_reason", "strategy_condition"],
            "walk_forward": ["window_index", "train_start", "train_end", "validation_start", "validation_end", "trigger_count", "hits", "misses", "hit_rate"],
        }
        keys = list(rows[0]) if rows else empty_fields[kind]
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=keys, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, tuple)) else value for key, value in row.items()})
        return target

    def export_compare_csv(self, experiment_ids: Iterable[str], path: str | Path | None = None) -> Path:
        rows = self.compare(experiment_ids)
        target = _unique_path(path or "strategy_lab_experiment_compare.csv")
        keys = list(rows[0]) if rows else ["experiment_id", "strategy_config", "sample_count", "trigger_count", "hits", "misses", "hit_rate"]
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=keys, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, tuple)) else value for key, value in row.items()})
        return target

    def export_xlsx(self, experiment_id: str, path: str | Path | None = None) -> Path:
        from openpyxl import Workbook

        report = self.load(experiment_id)
        target = _unique_path(path or f"strategy_lab_experiment_{report['experiment_id']}_{datetime.now():%Y%m%d%H%M%S}.xlsx")
        book = Workbook()
        summary_sheet = book.active
        summary_sheet.title = "Experiment Summary"
        summary = {
            "experiment_id": report["experiment_id"], "signature": report["signature"],
            "source_sha256": report["source_sha256"], "created_at": report["created_at"],
            "strategy_lab_version": report["strategy_lab_version"],
            "vip100_history_version": report["vip100_history_version"],
            **report["overall"],
        }
        self._write_key_value(summary_sheet, summary)
        config_sheet = book.create_sheet("Strategy Config")
        self._write_key_value(config_sheet, report["strategy_config"])
        self._write_rows(book.create_sheet("Period Results"), report["period_results"])
        train_rows = []
        for dataset, metric in report["train_validation"].items():
            train_rows.append({"dataset": dataset, **metric})
        self._write_rows(book.create_sheet("Train Validation"), train_rows)
        self._write_rows(book.create_sheet("Walk Forward"), report["walk_forward"])
        self._write_rows(book.create_sheet("Audit"), report["audit"])
        book.save(target)
        return target

    @staticmethod
    def _write_key_value(sheet: Any, values: Mapping[str, Any]) -> None:
        sheet.append(["field", "value"])
        for key, value in values.items():
            sheet.append([key, json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, tuple)) else value])

    @staticmethod
    def _write_rows(sheet: Any, rows: list[Mapping[str, Any]]) -> None:
        if not rows:
            sheet.append(["N/A"])
            return
        keys = list(rows[0])
        sheet.append(keys)
        for row in rows:
            sheet.append([json.dumps(row.get(key), ensure_ascii=False) if isinstance(row.get(key), (dict, list, tuple)) else row.get(key) for key in keys])


__all__ = ["ExperimentReportService"]
