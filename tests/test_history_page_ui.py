from __future__ import annotations

import os
import sqlite3
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHeaderView, QLabel, QMessageBox, QPushButton

from app.integration.models import DrawRecord
from app.ui.history_page import HistoryPage


class _HistoryDatabase:
    def __init__(self):
        statuses = ("正常", "待开奖", "待检查", "无效")
        combinations = ("大单", "大双", "小单", "小双")
        self.rows = [
            {
                "id": index + 1,
                "issue_no": str(3486000 + index),
                "source_type": "VIP",
                "big_single": 25,
                "big_double": 25,
                "small_single": 25,
                "small_double": 25,
                "actual_result": combinations[index % 4],
                "actual_combo": combinations[index % 4],
                "correct_count": 75,
                "wrong_count": 25,
                "lowest_two": "小单,大单",
                "status": statuses[index % 4],
                "updated_at": "2026-09-29 14:38:00",
                "created_at": "2026-09-29 14:38:00",
                "is_invalid": int(statuses[index % 4] == "无效"),
            }
            for index in range(55)
        ]

    def list_predictions(self, search="", source_type="全部", status="全部", ascending=False):
        rows = list(reversed(self.rows))
        if search:
            rows = [row for row in rows if search in row["issue_no"] or search in row["actual_result"]]
        if status != "全部":
            rows = [row for row in rows if row["status"] == status]
        return rows

    def get_prediction(self, record_id):
        return next((row for row in self.rows if row["id"] == record_id), None)


class _DrawSource:
    def __init__(self, rows):
        self.rows = tuple(rows)

    def database_recent(self, _limit):
        return self.rows

    def recent(self, _limit):
        return self.rows


class _Gateway:
    def __init__(self, rows):
        self.draws = _DrawSource(rows)


class _ProductionGateway(_Gateway):
    def __init__(self, rows, combinations):
        super().__init__(rows)
        self.vip100 = SimpleNamespace(
            get=lambda _issue: SimpleNamespace(
                generated_at="2026-09-29 14:37:00",
                predictions=tuple(
                    SimpleNamespace(combination=value, hit=None)
                    for value in combinations
                ),
            )
        )


def test_history_page_uses_real_counts_filters_and_pagination():
    app = QApplication.instance() or QApplication([])
    page = HistoryPage(_HistoryDatabase())
    headers = [page.table.horizontalHeaderItem(index).text() for index in range(page.table.columnCount())]
    assert page.header.subtitle_label.text() == "查看、筛选和修正历史记录。"
    assert len(page.status_buttons) == 4
    assert headers == [
        "期号", "大单", "大双", "小单", "小双", "开奖结果",
        "命中", "未中", "最低组合", "状态", "时间", "操作",
    ]
    assert page.search.placeholderText() == "搜索期号、开奖结果或最低组合…"
    assert page.status_buttons["全部"].text().endswith("55")
    assert page.total_label.text() == "共 55 条记录"
    assert page.table.rowCount() == 50
    assert page.table.cellWidget(0, 9).findChild(type(page.total_label)).objectName() == "HistoryStatusBadge"
    minimum_cell = page.table.cellWidget(0, 8)
    assert [label.text() for label in minimum_cell.findChildren(QLabel)] == [
        "小单", "大单",
    ]
    assert [
        label.objectName()
        for label in minimum_cell.findChildren(QLabel)
        if label.text() in {"小单", "大单"}
    ] == ["HistoryCombinationTag", "HistoryCombinationTag"]
    combination_labels = [
        label
        for label in minimum_cell.findChildren(QLabel)
        if label.objectName() == "HistoryCombinationTag"
    ]
    assert [label.property("tone") for label in combination_labels] == ["blue", "red"]
    assert all(label.alignment() == Qt.AlignmentFlag.AlignCenter for label in combination_labels)
    assert [button.text() for button in page.table.cellWidget(0, 11).findChildren(QPushButton)] == [
        "查看", "编辑", "删除",
    ]

    normal_host = page._status_cell("正常")
    pending_host = page._status_cell("待开奖")
    normal_status = normal_host.findChild(QLabel)
    pending_status = pending_host.findChild(QLabel)
    assert normal_status.text() == "正常"
    assert normal_status.property("state") == "normal"
    assert pending_status.text() == "待开奖"
    assert pending_status.property("state") == "pending"

    page.page_size_box.setCurrentIndex(0)
    assert page.table.rowCount() == 10
    assert page.page_label.text() == "1 / 6"

    page.status_filter.setCurrentIndex(page.status_filter.findData("待检查"))
    assert all(row["status"] == "待检查" for row in page.filtered_records)
    page.result_filter.setCurrentIndex(page.result_filter.findData("小单"))
    assert all(row["actual_combo"] == "小单" for row in page.filtered_records)
    page.close()
    app.processEvents()


def test_compact_history_uses_issue_count_filter():
    app = QApplication.instance() or QApplication([])
    page = HistoryPage(_HistoryDatabase(), compact=True)
    assert [page.table.horizontalHeaderItem(index).text() for index in range(page.table.columnCount())] == [
        "期号", "时间", "大单", "大双", "小单", "小双", "开奖结果", "命中", "未中", "状态",
    ]
    assert [page.time_filter.itemText(index) for index in range(page.time_filter.count())] == [
        "期数  20期", "期数  50期", "期数  100期",
    ]
    assert page.page_size == 20
    assert page.table.rowCount() == 20
    assert page.table.item(0, 1).text() == "09-29 14:38"
    page.time_filter.setCurrentIndex(2)
    assert page.page_size == 100
    assert page.table.rowCount() == 55
    page.close()
    app.processEvents()


def test_deferred_compact_refresh_keeps_gui_call_non_blocking():
    app = QApplication.instance() or QApplication([])

    class _SlowDrawSource(_DrawSource):
        def database_recent(self, limit):
            time.sleep(0.35)
            return super().database_recent(limit)

    gateway = _Gateway([])
    gateway.draws = _SlowDrawSource(
        [
            DrawRecord(
                issue="3486000",
                draw_time="2026-09-29 14:38:00",
                number="8+2+6=16",
                combination="大双",
            )
        ]
    )
    page = HistoryPage(
        _HistoryDatabase(),
        gateway=gateway,
        compact=True,
        defer_initial_refresh=True,
    )
    try:
        started = time.perf_counter()
        page.refresh_chunked()
        elapsed = time.perf_counter() - started
        assert elapsed < 0.10

        deadline = time.perf_counter() + 2.0
        while not page._records_loaded and time.perf_counter() < deadline:
            app.processEvents()
            time.sleep(0.01)
        app.processEvents()

        assert page._records_loaded
        assert page.table.rowCount() == 1
        assert page.table.item(0, 0).text() == "3486000"
    finally:
        page.close()
        app.processEvents()


def test_compact_history_enriches_official_rows_from_production_vip100():
    app = QApplication.instance() or QApplication([])
    combinations = ("大单",) * 25 + ("大双",) * 30 + ("小单",) * 20 + ("小双",) * 25
    gateway = _ProductionGateway(
        [
            DrawRecord(
                issue="3486000",
                draw_time="2026-09-29 14:38:00",
                number="8+2+6=16",
                combination="大双",
            )
        ],
        combinations,
    )
    page = HistoryPage(_HistoryDatabase(), gateway=gateway, compact=True)
    try:
        assert page.filtered_records[0]["plan_count"] == 100
        assert page.filtered_records[0]["correct_count"] == 80
        assert page.filtered_records[0]["wrong_count"] == 20
        assert [page.table.item(0, column).text() for column in (2, 3, 4, 5, 7, 8)] == [
            "25", "30", "20", "25", "80", "20",
        ]
        status = page.table.cellWidget(0, 9).findChild(QLabel)
        assert status.text() == "正常"
        assert page.table.columnWidth(9) >= page.COMPACT_COLUMN_WIDTHS[9]
        assert status.minimumWidth() >= 52
    finally:
        page.close()
        app.processEvents()


def test_compact_history_batches_all_twenty_rows_from_resolved_history(
    tmp_path, monkeypatch
):
    app = QApplication.instance() or QApplication([])
    history = tmp_path / "vip100_history_runtime.sqlite3"
    connection = sqlite3.connect(history)
    connection.executescript(
        """
        CREATE TABLE vip100_reconstructed_runs (
            target_issue INTEGER PRIMARY KEY,
            generated_at TEXT,
            actual_result TEXT,
            actual_combination TEXT
        );
        CREATE TABLE vip100_reconstructed_predictions (
            target_issue INTEGER,
            combination TEXT
        );
        """
    )
    draws = []
    combinations = ("大单",) * 25 + ("大双",) * 30 + ("小单",) * 20 + ("小双",) * 25
    for offset in range(20):
        issue = 3497200 + offset
        connection.execute(
            "INSERT INTO vip100_reconstructed_runs VALUES(?,?,?,?)",
            (issue, "2026-10-22 23:00:00", "16", "大双"),
        )
        connection.executemany(
            "INSERT INTO vip100_reconstructed_predictions VALUES(?,?)",
            ((issue, combination) for combination in combinations),
        )
        draws.append(
            DrawRecord(
                issue=str(issue),
                draw_time="2026-10-22 23:00:00",
                number="8+2+6=16",
                combination="大双",
            )
        )
    connection.commit()
    connection.close()
    draws.reverse()
    monkeypatch.setattr(
        "strategy_lab.vip100_history.resolve_history_database", lambda: history
    )

    page = HistoryPage(_HistoryDatabase(), gateway=_Gateway(draws), compact=True)
    try:
        assert len(page.filtered_records) == 20
        assert all(row["plan_count"] == 100 for row in page.filtered_records)
        assert all(row["correct_count"] == 80 for row in page.filtered_records)
        assert all(row["wrong_count"] == 20 for row in page.filtered_records)
        assert all(
            [page.table.item(row, column).text() for column in (2, 3, 4, 5)]
            == ["25", "30", "20", "25"]
            for row in range(20)
        )
    finally:
        page.close()
        app.processEvents()


def test_history_delete_keeps_confirmation_and_cancel_is_non_destructive(monkeypatch):
    app = QApplication.instance() or QApplication([])
    database = _HistoryDatabase()
    deleted = []
    database.delete_prediction = deleted.append
    page = HistoryPage(database)
    page.table.selectRow(0)
    prompts = []

    def cancel_delete(*args, **_kwargs):
        prompts.append(args)
        return QMessageBox.No

    monkeypatch.setattr(QMessageBox, "warning", cancel_delete)
    page._delete_selected()

    assert len(prompts) == 1
    assert prompts[0][1] == "确认删除记录"
    assert deleted == []
    page.close()
    app.processEvents()


def test_history_table_scroll_keeps_header_and_action_column_visible():
    app = QApplication.instance() or QApplication([])
    page = HistoryPage(_HistoryDatabase())
    try:
        page.resize(1280, 900)
        page.show()
        app.processEvents()
        action_column = len(page.HEADERS) - 1
        assert page.table.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert page.table.verticalScrollBar().maximum() > 0
        assert page.table.horizontalHeader().isVisible()
        assert page.table.horizontalHeader().sectionResizeMode(action_column) == QHeaderView.ResizeMode.Fixed
        assert page.table.columnWidth(action_column) >= 150
        assert page.table.geometry().bottom() < page.page_size_box.geometry().top()
        assert page.page_size_box.geometry().bottom() <= page.height() - 18

        page.table.verticalScrollBar().setValue(page.table.verticalScrollBar().maximum())
        app.processEvents()
        assert page.table.horizontalHeader().isVisible()
        action_cell = page.table.cellWidget(page.table.rowCount() - 1, action_column)
        assert [button.text() for button in action_cell.findChildren(QPushButton)] == [
            "查看", "编辑", "删除",
        ]
    finally:
        page.close()
        app.processEvents()


def test_history_layout_stays_fixed_after_repeated_refresh_and_resize():
    app = QApplication.instance() or QApplication([])
    page = HistoryPage(_HistoryDatabase())
    try:
        page.show()
        for index in range(100):
            page.resize(1180 + index % 3 * 120, 760 + index % 2 * 80)
            page.refresh()
            app.processEvents()

        assert page.table.rowCount() == 50
        widths = [
            page.table.columnWidth(column)
            for column in range(page.table.columnCount())
        ]
        assert all(
            actual >= minimum
            for actual, minimum in zip(widths, page.COLUMN_WIDTHS)
        )
        assert sum(widths) >= page.table.viewport().width()
        assert widths[10] >= page.COLUMN_WIDTHS[10]
        assert widths[11] >= page.COLUMN_WIDTHS[11]
        assert all(
            page.table.rowHeight(row) == page.ROW_HEIGHT
            for row in range(page.table.rowCount())
        )
        assert page.table.horizontalHeader().isVisible()
        for row in range(page.table.rowCount()):
            assert len(page.table.cellWidget(row, 8).findChildren(QLabel)) == 2
            assert [
                button.text()
                for button in page.table.cellWidget(row, 11).findChildren(QPushButton)
            ] == ["查看", "编辑", "删除"]
    finally:
        page.close()
        app.processEvents()


def test_history_overlays_official_draw_without_mutating_database():
    app = QApplication.instance() or QApplication([])
    database = _HistoryDatabase()
    record = database.rows[-1]
    record.update(
        actual_result="",
        actual_combo=None,
        correct_count=None,
        wrong_count=None,
        status="待开奖",
    )
    original = dict(record)
    gateway = _Gateway(
        [
            DrawRecord(
                issue=record["issue_no"],
                draw_time="2026-10-02T09:12:34+08:00",
                number="8+2+5=15",
                combination="大单",
            )
        ]
    )
    page = HistoryPage(database, gateway=gateway)
    try:
        displayed = next(
            row for row in page.filtered_records if row["issue_no"] == record["issue_no"]
        )
        assert displayed["actual_result"] == "15"
        assert displayed["actual_combo"] == "大单"
        assert displayed["status"] == "正常"
        assert displayed["updated_at"] == "2026-10-02T09:12:34+08:00"
        assert record == original
    finally:
        page.close()
        app.processEvents()


def test_history_uses_official_draws_as_authoritative_rows():
    app = QApplication.instance() or QApplication([])
    database = _HistoryDatabase()
    original_issues = {row["issue_no"] for row in database.rows}
    gateway = _Gateway(
        [
            DrawRecord(
                issue="3489195",
                draw_time="2026-10-02 21:46:00",
                number="8+2+5=15",
                combination="大单",
            ),
            DrawRecord(
                issue="3489194",
                draw_time="2026-10-02 21:42:00",
                number="1+2+3=6",
                combination="小双",
            ),
        ]
    )
    page = HistoryPage(database, gateway=gateway)
    try:
        assert page.total_label.text() == "共 2 条记录"
        assert [row["issue_no"] for row in page.filtered_records] == [
            "3489195",
            "3489194",
        ]
        assert page.filtered_records[0]["actual_result"] == "15"
        assert page.filtered_records[0]["status"] == "正常"
        assert page.table.item(0, 0).data(Qt.UserRole) is None
        assert all(
            not button.isEnabled()
            for button in page.table.cellWidget(0, 11).findChildren(QPushButton)
        )
        assert {row["issue_no"] for row in database.rows} == original_issues
    finally:
        page.close()
        app.processEvents()
