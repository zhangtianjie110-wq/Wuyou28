"""Verify detail cards and target records against local history, read-only."""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from app.ui.theme import APP_STYLE
from maintenance.verify_condition_refresh_20261031 import ReadOnlyStorage
from strategy_lab.data_adapter import StrategyLabReadOnlyAdapter
from strategy_lab.evaluator import StrategyEvaluator
from strategy_lab.live_workflow import StrategyLabLiveWorkflow
from strategy_lab.phase2_page import StrategyLabPhase2Page, _DetailLoadTask
from strategy_lab.prediction_integrity import validity_records
from strategy_lab.rules import normalize_prediction, normalize_result
from strategy_lab.services import StatisticsService
from strategy_lab.vip100_history import Vip100HistoryDataSource


def main():
    app = QApplication.instance() or QApplication([])
    if not QFontDatabase.families():
        assert QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc") >= 0
        app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyleSheet(APP_STYLE)
    evidence = ROOT / "condition_detail_records_20261031_evidence"
    evidence.mkdir(exist_ok=True)
    data = Path(os.environ["LOCALAPPDATA"]) / "无忧28" / "data"
    storage = ReadOnlyStorage(data / "strategy_lab.db")
    source = Vip100HistoryDataSource(data / "vip100_history_runtime.sqlite3")
    adapter = StrategyLabReadOnlyAdapter(history_source=source, lab_storage_path=storage.path)
    conditions = StrategyLabLiveWorkflow(source, storage).load_generated_conditions()
    display_ids = storage.condition_display_ids()
    by_id = {c.condition_id: c for c in conditions}
    target_id = next(cid for cid, name in display_ids.items() if name == "C326")
    assert target_id in by_id, "Screenshot condition C326 must still be available"
    selected = [by_id[target_id]]
    covered_types = {selected[0].params["condition_type"]}
    for condition in conditions:
        kind = condition.params["condition_type"]
        if kind not in covered_types:
            selected.append(condition)
            covered_types.add(kind)
    constrained = next((c for c in conditions if StrategyEvaluator._history_constraints_active(c.params)), None)
    if constrained and constrained.condition_id not in {c.condition_id for c in selected}:
        selected.append(constrained)
    with storage._connect() as db:
        flags = validity_records(db)
        old_rows = [list(row) for row in db.execute(
            "SELECT issue_no, prediction, actual, outcome FROM condition_observations "
            "WHERE condition_id=? ORDER BY CAST(issue_no AS INTEGER) DESC LIMIT 10", (target_id,))]
    report = {"at": datetime.now().astimezone().isoformat(), "production_writes": False,
              "condition_count": len(conditions), "c326_id": target_id,
              "old_observations_retained": old_rows, "checks": []}
    windows = ("最近20期", "最近50期", "最近100期", "最近1000期", "全部历史")
    for condition in selected:
        started = time.perf_counter()
        detail = adapter.condition_detail_snapshot(condition.condition_id, windows)
        history = detail["snapshot"]["periods"]
        excluded = {issue for (cid, issue) in flags if cid == condition.condition_id}
        evaluator = StrategyEvaluator(shared_history=history)
        condition_check = {"display_id": display_ids[condition.condition_id],
                           "latest_history_issue": detail["snapshot"]["latest_issue"],
                           "read_seconds": round(time.perf_counter() - started, 4), "windows": {}}
        for window in windows:
            rows = detail["records"][window]
            metrics = StatisticsService._normalize_metrics(condition.condition_id, window, detail["statistics"][window])
            canonical = evaluator.backtest(history, condition, period=window, excluded_issues=excluded)
            expected = [(str(r["issue_no"]), "触发",
                         normalize_prediction(condition.params["condition_type"], r["prediction"]),
                         normalize_result(r["actual_combo"]), "命中" if r["hit"] else "错误")
                        for r in reversed(canonical["details"]) if r["hit"] is not None]
            assert rows == expected, (condition.condition_id, window)
            assert len(rows) == metrics["participation_count"]
            assert sum(r[4] == "命中" for r in rows) == metrics["hit_count"]
            assert sum(r[4] == "错误" for r in rows) == metrics["miss_count"]
            size = adapter._window(window)
            allowed = {str(row["issue_no"]) for row in (history[-size:] if size else history)}
            assert all(row[0] in allowed for row in rows)
            condition_check["windows"][window] = {
                "rows": len(rows), "hits": metrics["hit_count"], "errors": metrics["miss_count"],
                "accuracy": metrics["accuracy"], "first_records": rows[:3], "last_records": rows[-3:]}
        report["checks"].append(condition_check)

    condition = by_id[target_id]
    for entry in ("generation", "prediction"):
        payloads, failures = [], []
        task = _DetailLoadTask(adapter, 1, target_id, "最近100期", 100)
        task.signals.completed.connect(payloads.append)
        task.signals.failed.connect(failures.append)
        task.run()
        assert not failures and len(payloads) == 1, failures
        payload = payloads[0]
        page = StrategyLabPhase2Page(
            condition={"id": target_id, "display_id": "C326", "name": condition.name,
                       "params": dict(condition.params), "status": "已完成"},
            data_adapter=adapter, storage=storage, defer_initial_refresh=True, compact=True)
        try:
            page.page_header.title_label.setText("条件详情 · C326")
            page._refresh_started_at = payload["worker_started_at"]
            page._apply_refresh_payload(payload)
            page.resize(1300, 800)
            page.show()
            app.processEvents()
            assert page.record_table.rowCount() == int(page.stat_cards["runs"].value_label.text())
            assert page.grab().save(str(evidence / f"{entry}_c326_detail.png"))
            report[entry] = {"table_rows": page.record_table.rowCount(),
                             "cards": {key: card.value_label.text() for key, card in page.stat_cards.items()},
                             "hint": page.period_hint.text(), "timing": page.last_refresh_timing}
        finally:
            page.close()
            page.deleteLater()
            app.processEvents()
    report["status"] = "PASS"
    (evidence / "local_detail_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
