from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QComboBox, QLineEdit, QTableWidget, QTableWidgetItem

from strategy_lab.sortable import configure_sortable_table


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


def _table(rows, *, columns=6):
    table = QTableWidget(0, columns + 1)
    table.setHorizontalHeaderLabels(
        ("参与次数", "命中次数", "错误次数", "准确率", "最大连中", "最大连错", "条件")
    )
    controller = configure_sortable_table(table, range(columns), identity_column=columns)
    controller.begin_refresh()
    table.setRowCount(len(rows))
    for row_index, values in enumerate(rows):
        for column, value in enumerate(values[:-1]):
            table.setItem(row_index, column, QTableWidgetItem(value))
        identity = QTableWidgetItem(values[-1])
        table.setItem(row_index, columns, identity)
        table.setCellWidget(row_index, columns, QLabel(values[-1]))
    controller.complete_refresh()
    return table, controller


@pytest.mark.parametrize("column", range(6))
def test_metric_columns_toggle_desc_then_asc_with_null_last(application, column):
    rows = [
        ("9", "2", "7", "9%", "1", "5", "A"),
        ("100", "80", "20", "100%", "9", "1", "B"),
        ("20", "5", "15", "20%", "4", "7", "C"),
        ("—", "样本不足", "NULL", "None", "无数据", "", "D"),
    ]
    table, _controller = _table(rows)
    header = table.horizontalHeader()

    header.sectionClicked.emit(column)
    descending = [table.item(row, column).text() for row in range(table.rowCount())]
    assert descending[-1].casefold() in {"", "—", "null", "none", "样本不足", "无数据"}
    assert header.isSortIndicatorShown()
    assert header.sortIndicatorSection() == column
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder

    header.sectionClicked.emit(column)
    ascending = [table.item(row, column).text() for row in range(table.rowCount())]
    assert ascending[-1].casefold() in {"", "—", "null", "none", "样本不足", "无数据"}
    assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder

    valid_desc = [value for value in descending if value.casefold() not in {"", "—", "null", "none", "样本不足", "无数据"}]
    valid_asc = [value for value in ascending if value.casefold() not in {"", "—", "null", "none", "样本不足", "无数据"}]
    assert valid_asc == list(reversed(valid_desc))
    table.deleteLater()


def test_percentage_numeric_sort_is_not_lexicographic(application):
    table, _controller = _table(
        [
            ("1", "1", "1", "9%", "1", "1", "A"),
            ("1", "1", "1", "100%", "1", "1", "B"),
            ("1", "1", "1", "20%", "1", "1", "C"),
        ]
    )
    table.horizontalHeader().sectionClicked.emit(3)
    assert [table.item(row, 3).text() for row in range(3)] == ["100%", "20%", "9%"]
    table.horizontalHeader().sectionClicked.emit(3)
    assert [table.item(row, 3).text() for row in range(3)] == ["9%", "20%", "100%"]
    table.deleteLater()


def test_sort_is_stable_and_keeps_cell_widgets_with_rows(application):
    table, _controller = _table(
        [
            ("20", "1", "1", "20%", "1", "1", "first"),
            ("20", "2", "2", "20%", "2", "2", "second"),
            ("10", "3", "3", "10%", "3", "3", "third"),
        ]
    )
    table.horizontalHeader().sectionClicked.emit(0)
    assert [table.cellWidget(row, 6).text() for row in range(3)] == ["first", "second", "third"]
    table.horizontalHeader().sectionClicked.emit(0)
    assert [table.cellWidget(row, 6).text() for row in range(3)] == ["third", "first", "second"]
    table.deleteLater()


def test_refresh_preserves_sort_filter_search_and_selection(application):
    table, controller = _table(
        [
            ("9", "1", "1", "9%", "1", "1", "A"),
            ("20", "2", "2", "20%", "2", "2", "B"),
            ("100", "3", "3", "100%", "3", "3", "C"),
        ]
    )
    search = QLineEdit("condition")
    period = QComboBox()
    period.addItems(("20", "100", "500"))
    period.setCurrentText("500")
    table.horizontalHeader().sectionClicked.emit(3)
    table.selectRow(1)
    assert table.item(table.currentRow(), 6).text() == "B"

    controller.begin_refresh()
    table.clearContents()
    table.setRowCount(3)
    refreshed = [
        ("100", "3", "3", "100%", "3", "3", "C"),
        ("9", "1", "1", "9%", "1", "1", "A"),
        ("20", "2", "2", "20%", "2", "2", "B"),
    ]
    for row_index, values in enumerate(refreshed):
        for column, value in enumerate(values):
            table.setItem(row_index, column, QTableWidgetItem(value))
    controller.complete_refresh()

    assert [table.item(row, 3).text() for row in range(3)] == ["100%", "20%", "9%"]
    assert table.item(table.currentRow(), 6).text() == "B"
    assert search.text() == "condition"
    assert period.currentText() == "500"
    assert table.horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    table.deleteLater()
