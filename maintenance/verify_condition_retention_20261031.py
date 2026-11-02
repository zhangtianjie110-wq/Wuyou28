"""Verify both condition pages against local data without production writes."""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont, QFontDatabase
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.condition_retention import complete_window, semantic_signature, zero_participation_ids
from strategy_lab.condition_library_page import StrategyLabConditionLibraryPage, _LibraryLoadTask
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.phase1_page import StrategyLabPhase1Page, _Phase1RefreshTask
from strategy_lab.prediction_integrity import validity_records
from strategy_lab.vip100_history import Vip100HistoryDataSource


def visible_headers(table):
    return [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())
            if not table.isColumnHidden(c)]


def main():
    app = QApplication.instance() or QApplication([])
    # Windows offscreen Qt has no system-font enumeration; load its UI font
    # explicitly so the isolated verification images remain readable.
    if not QFontDatabase.families():
        font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"
        assert QFontDatabase.addApplicationFont(str(font_path)) >= 0
        app.setFont(QFont("Microsoft YaHei UI", 9))
    evidence = ROOT / "condition_retention_20261031_evidence"
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    adapter = StrategyLabReadOnlyAdapter(history_source=source, lab_storage_path=storage.path)
    workflow = StrategyLabLiveWorkflow(source, storage)
    report = {"at": datetime.now().astimezone().isoformat(), "production_writes": False}
    conditions = workflow.load_generated_conditions()
    keys = [semantic_signature(c.params) for c in conditions]
    assert len(keys) == len(set(keys)), "Duplicate actual rules remain"
    records = list(source.backtest_records())
    assert complete_window(records), "Latest 100 periods are incomplete"
    started = time.perf_counter()
    fresh = workflow.statistics.calculate_many(conditions, records, period="最近100期", persist=False)
    with storage._connect() as db:
        flags = validity_records(db)
    zeros = zero_participation_ids(conditions, fresh, records, flags)
    assert not zeros, f"Zero-participation conditions remain: {zeros}"
    report.update(conditions=len(conditions), duplicate_rules=0, eligible_zero_participation=0,
                  latest_history_issue=records[-1]["issue_no"],
                  fresh_100_seconds=round(time.perf_counter()-started, 4))

    snapshots, failures = [], []
    worker = _Phase1RefreshTask(adapter, workflow, "最近100期", 1, recover=False)
    worker.signals.completed.connect(lambda _id, snapshot: snapshots.append(snapshot))
    worker.signals.failed.connect(lambda _id, error: failures.append(error))
    started = time.perf_counter()
    worker.run()
    assert not failures, failures
    assert len(snapshots) == 1
    snapshot = snapshots[0]
    target = str(int(snapshot["latest_issue"]) + 1)
    assert len(snapshot["generated_conditions"]) == len(conditions)
    assert len(snapshot["generated_statistics"]) == len(conditions)
    assert snapshot["statistics_current"], "Current latest-100 statistics not ready"
    assert all(str(row["prediction_issue"]) == target for row in snapshot["conditions"])
    report["generation_snapshot_seconds"] = round(time.perf_counter()-started, 4)

    payloads, errors = [], []
    loader = _LibraryLoadTask(storage, adapter, 1, "最近100期")
    loader.signals.completed.connect(payloads.append)
    loader.signals.failed.connect(errors.append)
    started = time.perf_counter()
    loader.run()
    assert not errors, errors
    assert len(payloads) == 1
    payload = payloads[0]
    assert not payload["metrics_warning"], payload["metrics_warning"]
    assert payload["current_prediction_issue"] == target
    assert all(str(item["last_prediction_issue"]) == target for item in payload["stored"])
    report["prediction_snapshot_seconds"] = round(time.perf_counter()-started, 4)

    with tempfile.TemporaryDirectory(prefix="wuyou-retention-page-") as temp:
        database = type("IsolatedDatabase", (), {"path": Path(temp) / "history.db"})()
        generation = StrategyLabPhase1Page(database=database)
        library = StrategyLabConditionLibraryPage(storage=storage, data_adapter=adapter,
                                                   defer_initial_refresh=True)
        try:
            generation._start_period_statistics = lambda *args: None
            generation._apply_refresh_snapshot(snapshot)
            library._load_request_id = 1
            library._load_completed(payload)
            assert generation.condition_table.rowCount() == len(conditions)
            assert library.condition_table.rowCount() == len(payload["stored"])
            for page in (generation, library):
                table = page.condition_table
                assert table.isColumnHidden(2)
                assert all("状态" not in title for title in visible_headers(table))
                columns = {table.horizontalHeaderItem(c).text(): c
                           for c in range(table.columnCount())}
                count_columns = tuple(next(index for title, index in columns.items()
                                           if title.startswith(name))
                                      for name in ("参与", "命中", "错误"))
                for row in range(table.rowCount()):
                    assert table.item(row, 0).text() == target
                    counts = [table.item(row, col).text() for col in count_columns]
                    assert all(value not in ("", "—") for value in counts), (row, counts)
                    assert int(counts[0]) == int(counts[1]) + int(counts[2])
                page.resize(1450, 900)
                page.show()
                app.processEvents()
            assert generation.grab().save(str(evidence / "generation_page.png"))
            assert library.grab().save(str(evidence / "prediction_page.png"))
            report.update(generation_rows=generation.condition_table.rowCount(),
                          prediction_rows=library.condition_table.rowCount(), prediction_target=target,
                          generation_headers=visible_headers(generation.condition_table),
                          prediction_headers=visible_headers(library.condition_table),
                          prediction_hint=library.result_hint.text(), status="PASS")
        finally:
            generation.close()
            library.close()
            generation.deleteLater()
            library.deleteLater()
            app.processEvents()
    (evidence / "installed_page_check.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
