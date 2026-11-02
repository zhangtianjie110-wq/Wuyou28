from __future__ import annotations

import os
import time
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from strategy_lab.phase1_page import StrategyLabPhase1Page
from strategy_lab.phase2_page import StrategyLabDetailDialog, _DETAIL_POOL
from strategy_lab.storage import StrategyLabStorage
from tests.test_strategy_lab_ui_responsiveness import SlowBatchAdapter


@pytest.fixture
def home(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(StrategyLabPhase1Page, '_deferred_refresh', lambda self: None)
    storage = StrategyLabStorage(tmp_path/'lab.sqlite3')
    adapter = SlowBatchAdapter(.04)
    adapter.lab_storage_path = storage.path
    adapter.history_source = object()
    adapter.invalidate_cache = lambda: None
    page = StrategyLabPhase1Page(database=SimpleNamespace(path=tmp_path/'history.db'), data_adapter=adapter)
    page.resize(1440, 900)
    page.show()
    page._condition_rows = [dict(id=f'C-{i:03}', display_id=f'C{i:03}', name=f'条件{i}', params={}, status='已完成', prediction='大') for i in range(1,81)]
    page._refresh_condition_rows()
    app.processEvents()
    yield app, page, adapter
    page.close()
    _DETAIL_POOL.waitForDone(5000)
    app.processEvents()
    page.deleteLater()
    app.processEvents()


def wait_loaded(app, page):
    until = time.monotonic()+5
    while (page._refresh_task is not None or page._pending_request is not None) and time.monotonic()<until:
        app.processEvents()
        time.sleep(.005)
    app.processEvents()
    assert page._refresh_task is None


def test_modal_keeps_list_selection_sort_scroll_and_no_footer(home):
    app, page, _ = home
    table = page.condition_table
    table.selectRow(25)
    table.verticalScrollBar().setValue(18)
    before = (page.page_stack.currentWidget(), table.currentRow(), table.verticalScrollBar().value(), table.horizontalHeader().sortIndicatorSection(), table.horizontalHeader().sortIndicatorOrder(), page.period_selector.currentText())
    page._show_selected_detail()
    app.processEvents()
    assert isinstance(page.detail_dialog, StrategyLabDetailDialog)
    assert page.detail_dialog.isModal() and page.detail_dialog.isVisible()
    assert page.page_stack.indexOf(page.detail_page) == -1
    assert page.detail_page.condition['id'] == table.item(25,1).data(Qt.UserRole)
    assert not any(any(s in label.text() for s in ('关闭后回到', '参与 =', 'Esc 关闭详情', '1–12')) for label in page.detail_dialog.findChildren(QLabel))
    QTest.keyClick(page.detail_dialog, Qt.Key_Escape)
    app.processEvents()
    assert not page.detail_dialog.isVisible()
    after = (page.page_stack.currentWidget(), table.currentRow(), table.verticalScrollBar().value(), table.horizontalHeader().sortIndicatorSection(), table.horizontalHeader().sortIndicatorOrder(), page.period_selector.currentText())
    assert after == before


def test_period_records_metrics_and_reopen(home):
    app, page, adapter = home
    page._show_detail('C-001')
    detail = page.detail_page
    detail.period_selector.setCurrentText('最近1000期')
    wait_loaded(app, detail)
    assert detail.record_table.item(0,0).text() == '1000'
    assert '最近1000期' in detail.period_hint.text()
    assert detail.observation_values['long'].text() == '50.0%'
    assert detail.detail_prediction.text() == '大'
    dialog = page.detail_dialog
    dialog.close()
    page._show_detail('C-002')
    wait_loaded(app, detail)
    assert page.detail_dialog is dialog
    assert detail.condition['id'] == 'C-002'
    assert detail.page_header.title_label.text() == '条件详情 · C002'
    assert page.page_stack.currentIndex() == 0


def test_save_stays_in_dialog_and_persists_only_existing_state(home):
    app, page, _ = home
    page._show_detail('C-001')
    detail = page.detail_page
    detail.save_button.click()
    app.processEvents()
    assert detail.saved_badge.text() == '已保存'
    assert not detail.save_button.isEnabled()
    assert page.detail_dialog.isVisible()
    assert page.library_page is None
    assert page.page_stack.currentIndex() == 0
    assert page.lab_storage.get_condition_state('C-001')['favorite'] == 1


def test_close_during_worker_drops_late_result(home):
    app, page, adapter = home
    adapter.delay = .15
    page._show_detail('C-001')
    detail = page.detail_page
    assert detail._active_request_id is not None
    page.detail_dialog.close()
    assert detail._active_request_id is None
    assert _DETAIL_POOL.waitForDone(5000)
    app.processEvents()
    assert detail.record_table.rowCount() == 0
    page._show_detail('C-002')
    wait_loaded(app, detail)
    assert detail.condition['id'] == 'C-002'
    assert detail.record_table.rowCount() == 1


def test_owner_close_ends_dialog_and_layout_fits(home):
    app, page, _ = home
    page._show_detail('C-001')
    wait_loaded(app, page.detail_page)
    dialog = page.detail_dialog
    for width,height in [(1280,720),(1440,900)]:
        page.resize(width,height)
        dialog.present()
        app.processEvents()
        assert dialog.width() <= dialog.screen().availableGeometry().width()
        assert dialog.height() <= dialog.screen().availableGeometry().height()
        assert page.detail_page.record_table.viewport().height() >= 220
    page.close()
    app.processEvents()
    assert not dialog.isVisible()
    assert page.detail_page._active_request_id is None


def test_matching_save_status_and_native_close_control(home):
    app, page, _ = home
    page._show_detail('C-001')
    app.processEvents()
    dialog, detail = page.detail_dialog, page.detail_page
    assert detail.saved_badge.size() == detail.save_button.size()
    assert detail.saved_badge.height() == 38
    assert detail.saved_badge.geometry().center().y() == detail.save_button.geometry().center().y()
    assert detail.saved_badge.alignment() == Qt.AlignCenter
    assert 'border:0' in detail.saved_badge.styleSheet()
    assert dialog.windowFlags() & Qt.WindowCloseButtonHint
    assert not dialog.windowFlags() & Qt.FramelessWindowHint
    assert dialog.windowFlags() & Qt.WindowType_Mask == Qt.Window
    assert not dialog.findChildren(QPushButton, 'StrategyLabDetailClose')
    detail.save_button.click()
    app.processEvents()
    assert detail.saved_badge.size() == detail.save_button.size()
    assert detail.saved_badge.text() == '已保存'


def test_record_headers_and_sorted_cells_are_centred(home):
    app, page, _ = home
    page._show_detail('C-001')
    wait_loaded(app, page.detail_page)
    table = page.detail_page.record_table
    header = table.horizontalHeader()
    assert header.defaultAlignment() == Qt.AlignCenter
    assert 'padding-left:6px;padding-right:6px' in header.styleSheet()
    for column in range(table.columnCount()):
        table.sortItems(column, Qt.DescendingOrder)
        app.processEvents()
        for row in range(table.rowCount()):
            assert table.item(row, column).textAlignment() == Qt.AlignCenter
