import csv
import json
import sqlite3

from openpyxl import load_workbook

from strategy_lab.search import SearchConfig
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.tests.helpers import make_records
from strategy_lab.v2 import ExperimentAuditStore, ExperimentReportService, SnapshotBuilder, V2ExperimentRunner

from .test_v2_experiment_reproducibility import _history


def _run_experiment(tmp_path, *, max_candidates=50, data_range="all"):
    history_dir = tmp_path / f"history_{max_candidates}_{data_range.replace('-', '_')}"
    history_dir.mkdir()
    history = history_dir / "vip100_history.sqlite3"
    _history(history)
    lab_db = tmp_path / f"strategy_lab_{max_candidates}.db"
    storage = StrategyLabStorage(lab_db)
    audit = ExperimentAuditStore(lab_db)
    runner = V2ExperimentRunner(
        storage=storage,
        audit_store=audit,
        snapshot_builder=SnapshotBuilder(history),
    )
    result = runner.run_v21(
        make_records(100),
        config=SearchConfig(max_candidates=max_candidates, min_sample_size=1),
        snapshot_metadata={"data_range": data_range},
    )
    # The search fixture is intentionally neutral and may produce no triggers.
    # Add persisted detail rows so this test exercises reporting/export shape,
    # without changing any evaluator or strategy behavior.
    with sqlite3.connect(lab_db) as connection:
        row = connection.execute(
            "SELECT train_result, validation_result, test_result FROM experiment_validation LIMIT 1"
        ).fetchone()
        if row:
            payloads = []
            for dataset, raw in zip(("train", "validation", "test"), row):
                payload = json.loads(raw)
                payload["details"] = [{
                    "issue_no": f"{dataset}-1",
                    "selected": "1-2-3",
                    "actual_combo": "1-2-3",
                    "hit": True,
                    "reason": "fixture",
                }]
                payloads.append(json.dumps(payload, ensure_ascii=False, sort_keys=True))
            connection.execute(
                "UPDATE experiment_validation SET train_result = ?, validation_result = ?, test_result = ?",
                tuple(payloads),
            )
    return lab_db, result


def test_experiment_detail_period_and_split_reports(tmp_path):
    lab_db, result = _run_experiment(tmp_path)
    service = ExperimentReportService(path=lab_db)
    report = service.load(result.experiment.experiment_id)
    assert report["experiment_id"] == result.experiment.experiment_id
    assert report["signature"] == result.signature
    assert report["overall"]["sample_count"] == 99
    assert set(report["train_validation"]) == {"TRAIN", "VALIDATION", "TEST"}
    assert report["train_validation"]["TRAIN"]["sample_count"] == 69
    assert report["train_validation"]["VALIDATION"]["sample_count"] == 20
    assert report["train_validation"]["TEST"]["sample_count"] == 10
    assert report["period_results"]
    assert {row["dataset"] for row in report["period_results"]} == {"TRAIN", "VALIDATION", "TEST"}
    assert all("strategy_condition" in row for row in report["period_results"])


def test_walk_forward_summary_and_objective_comparison(tmp_path):
    first_db, first = _run_experiment(tmp_path, max_candidates=50, data_range="all")
    second_db, second = _run_experiment(tmp_path, max_candidates=50, data_range="recent-1000")
    service = ExperimentReportService(path=first_db)
    rows = service.load(first.experiment.experiment_id)["walk_forward"]
    summary = service.walk_forward_summary(rows)
    assert summary["total_windows"] >= 0
    assert {"total_triggers", "total_hits", "weighted_hit_rate", "best_window", "worst_window"} <= set(summary)
    comparison = service.compare([first.experiment.experiment_id, second.experiment.experiment_id])
    assert len(comparison) == 2
    assert all("source_sha256" in row and "validation_hit_rate" in row for row in comparison)


def test_csv_and_xlsx_exports_are_consistent(tmp_path):
    lab_db, result = _run_experiment(tmp_path)
    service = ExperimentReportService(path=lab_db)
    report = service.load(result.experiment.experiment_id)
    summary_path = service.export_csv(result.experiment.experiment_id, "summary", tmp_path / "summary.csv")
    period_path = service.export_csv(result.experiment.experiment_id, "period", tmp_path / "period.csv")
    walk_path = service.export_csv(result.experiment.experiment_id, "walk_forward", tmp_path / "walk.csv")
    xlsx_path = service.export_xlsx(result.experiment.experiment_id, tmp_path / "report.xlsx")
    assert summary_path.read_bytes().startswith(b"\xef\xbb\xbf")
    with summary_path.open("r", encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert int(row["sample_count"]) == report["overall"]["sample_count"]
    assert int(row["trigger_count"]) == report["overall"]["trigger_count"]
    assert period_path.read_text(encoding="utf-8-sig").splitlines()[0].startswith("dataset,")
    assert walk_path.exists()
    workbook = load_workbook(xlsx_path, read_only=True, data_only=True)
    assert workbook.sheetnames == [
        "Experiment Summary", "Strategy Config", "Period Results",
        "Train Validation", "Walk Forward", "Audit",
    ]
    summary_values = {row[0]: row[1] for row in workbook["Experiment Summary"].iter_rows(min_row=2, values_only=True)}
    assert summary_values["sample_count"] == report["overall"]["sample_count"]
    assert summary_values["hit_rate"] == report["overall"]["hit_rate"]


def test_legacy_run_with_missing_fields_returns_na(tmp_path):
    lab_db = tmp_path / "legacy.db"
    audit = ExperimentAuditStore(lab_db)
    with sqlite3.connect(lab_db) as connection:
        connection.execute(
            "INSERT INTO experiment_run_v2 "
            "(run_id, snapshot_id, config_json, started_at, status) VALUES (?, ?, ?, ?, ?)",
            ("RUN-LEGACY", "SNAP-MISSING", "{}", "2026-01-01T00:00:00Z", "PASS"),
        )
    report = ExperimentReportService(path=lab_db).load("RUN-LEGACY")
    assert report["experiment_id"] == "RUN-LEGACY"
    assert report["overall"]["sample_count"] == "N/A"
    assert report["source_sha256"] == "N/A"
