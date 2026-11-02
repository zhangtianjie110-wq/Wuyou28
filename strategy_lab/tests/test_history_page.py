from __future__ import annotations

import os
import json
import sqlite3

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame, QLabel

from app.integration.models import DrawRecord
from strategy_lab.history_page import ExperimentHistoryPage
from strategy_lab.storage import StrategyLabStorage
from strategy_lab.v2 import ExperimentAuditStore


class _HistorySource:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = 0

    def backtest_records(self):
        self.calls += 1
        return list(self.rows)


class _DrawSource:
    def __init__(self, rows):
        self.rows = tuple(rows)

    def recent(self, _limit):
        return self.rows


def _insert_legacy_experiment(path, experiment_id, created_at, *, details, hits, valid, hit_rate):
    metric = {
        "total_samples": max(valid, len(details)),
        "trigger_count": len(details),
        "valid_samples": valid,
        "hit_count": hits,
        "hit_rate": hit_rate,
        "max_consecutive_hits": 0,
        "max_consecutive_misses": 0,
        "details": details,
    }
    payload = json.dumps(metric, ensure_ascii=False)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO experiments "
            "(experiment_id, data_source, train_ratio, train_issue_range, validation_issue_range, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (experiment_id, "VIP", 0.7, '["1","70"]', '["71","100"]', created_at),
        )
        connection.execute(
            "INSERT INTO experiment_candidates "
            "(experiment_id, rank_no, condition_id, condition_name, condition_params, "
            "training_result, validation_result, overall_result, walk_forward_result, score, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                experiment_id, 1, f"COND-{experiment_id}", f"策略 {experiment_id}", "{}",
                payload, payload, payload, "[]", 1.0, "PASS",
            ),
        )


def test_experiment_history_reads_audit_and_legacy_runs(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "strategy_lab.db"
    storage = StrategyLabStorage(path)
    audit = ExperimentAuditStore(path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO experiment_run_v2 "
            "(run_id, snapshot_id, config_json, started_at, status) VALUES (?, ?, ?, ?, ?)",
            ("RUN-TEST", "SNAP-TEST", '{"validation":{"train_ratio":0.7}}', "2026-09-30T12:00:00Z", "RUNNING"),
        )
        connection.execute(
            "INSERT INTO experiments "
            "(experiment_id, data_source, train_ratio, train_issue_range, validation_issue_range, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("SEARCH-TEST", "VIP", 0.7, '["1","70"]', '["71","100"]', "2026-09-29T12:00:00Z"),
        )

    page = ExperimentHistoryPage(
        storage=storage,
        audit_store=audit,
        history_source=_HistorySource(),
    )
    assert len(page.records) == 2
    assert page.status_buttons["ALL"].text().endswith("2")
    assert page.status_buttons["RUNNING"].text().endswith("1")
    assert page.status_buttons["COMPLETED"].text().endswith("1")
    assert [card.title_label.text() for card in page.status_buttons.values()] == [
        "全部",
        "运行中",
        "已完成",
        "失败",
        "待处理",
    ]
    assert len(
        [
            frame
            for frame in page.findChildren(QFrame)
            if frame.objectName() == "ExperimentStatusAccent"
        ]
    ) == 5
    assert page.table.rowCount() == 2

    page.status_filter.setCurrentIndex(page.status_filter.findData("RUNNING"))
    assert [row["run_id"] for row in page.filtered_records] == ["RUN-TEST"]
    page.type_filter.setCurrentIndex(page.type_filter.findData("v1"))
    assert page.filtered_records == []
    assert page.table.item(0, 0).text() == "当前筛选条件下暂无记录。"
    page.close()
    app.processEvents()

def test_inline_detail_defaults_to_newest_and_refreshes_without_stale_rows(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "strategy_lab.db"
    storage = StrategyLabStorage(path)
    details = [
        {
            "issue_no": str(100 + index),
            "selected": ["大单"],
            "actual_combo": "大单" if index % 2 else "小双",
            "hit": bool(index % 2),
        }
        for index in range(1, 26)
    ]
    details.append({"issue_no": "126", "selected": ["大单"], "hit": None, "reason": "待开奖"})
    _insert_legacy_experiment(
        path, "SEARCH-NEW", "2026-09-30T12:00:00Z",
        details=details, hits=13, valid=25, hit_rate=52.0,
    )
    _insert_legacy_experiment(
        path, "SEARCH-OLD", "2026-09-29T12:00:00Z",
        details=[], hits=3, valid=4, hit_rate=75.0,
    )
    source = _HistorySource([
        {
            "issue_no": str(issue),
            "created_at": f"2026-09-30T12:{issue - 100:02d}:00+00:00",
            "actual_result": f"1+2+3={issue % 28}",
            "actual_combo": "大单" if issue % 2 else "小双",
        }
        for issue in range(101, 127)
    ])

    page = ExperimentHistoryPage(
        storage=storage,
        audit_store=ExperimentAuditStore(path),
        history_source=source,
    )
    assert page.table.currentRow() == 0
    assert "SEARCH-NEW" in page.detail_title.text()
    assert page.detail_accuracy.text() == "历史准确率 52.0%"
    assert page.detail_hits.text() == "正确 13期"
    assert page.detail_misses.text() == "错误 12期"
    assert page.detail_streak.text() == "当前连中 1期"
    assert page.detail_table.rowCount() == 20
    assert page.detail_table.item(0, 0).text() == "126"
    assert [page.detail_table.horizontalHeaderItem(index).text() for index in range(4)] == [
        "期号", "预测", "实际开奖", "结果"
    ]
    assert source.calls == 1
    pending_labels = [label.text() for label in page.detail_table.cellWidget(0, 3).findChildren(QLabel)]
    assert "待开奖" in pending_labels

    page.table.selectRow(1)
    app.processEvents()
    assert "SEARCH-OLD" in page.detail_title.text()
    assert page.detail_accuracy.text() == "历史准确率 75.0%"
    assert page.detail_hits.text() == "正确 3期"
    assert page.detail_misses.text() == "错误 1期"
    assert page.detail_streak.text() == "当前连续 —"
    assert page.detail_table.rowCount() == 1
    assert page.detail_table.item(0, 0).text() == "暂无逐期历史数据"
    assert source.calls == 1
    page.close()
    app.processEvents()


def test_official_draw_settles_pending_experiment_row_with_complete_time(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "strategy_lab.db"
    storage = StrategyLabStorage(path)
    page = ExperimentHistoryPage(
        storage=storage,
        audit_store=ExperimentAuditStore(path),
        history_source=_HistorySource(),
        draw_source=_DrawSource(
            [
                DrawRecord(
                    issue="3488990",
                    draw_time="2026-10-02T09:12:34+08:00",
                    number="8+2+5=15",
                    combination="大单",
                )
            ]
        ),
    )
    try:
        rows = page._normalize_period_rows(
            [{
                "issue_no": "3488990",
                "prediction": "小双+大单",
                "condition_type": "DUAL_COMBINATION",
                "hit": None,
            }],
            page._history_by_issue(),
        )
        assert rows == [
            {
                "issue": "3488990",
                "time": "2026-10-02T09:12:34+08:00",
                "draw": "8+2+5=15",
                "actual_combo": "大单",
                "prediction": "小双+大单",
                "hit": True,
            }
        ]
        assert page._format_period_time(rows[0]["time"]) == "2026-10-02 09:12:34"
    finally:
        page.close()
        app.processEvents()
