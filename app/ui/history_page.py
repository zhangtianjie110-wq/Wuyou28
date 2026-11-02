from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import sqlite3

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    QPoint,
    QRunnable,
    QThreadPool,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..backup import backup_database
from ..constants import BACKUP_DIR, COMBINATIONS, DATA_DIR, EXPORT_DIR
from ..database import Database, DuplicateRecordError
from ..import_export import export_history
from ..stats import normalize_result, validate_and_enrich, combo_settlement_counts
from .record_dialog import RecordDialog
from .widgets import PageHeader


ACCENT_BLUE = "#1F5EFF"
ACCENT_RED = "#F23B3B"


class _HistoryStatCard(QFrame):
    clicked = Signal()

    def __init__(self, title: str, tone: str, parent=None):
        super().__init__(parent)
        self._text = f"{title}\n—"
        self.setObjectName("HistoryStatCard")
        self.setProperty("tone", tone)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(96)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 18, 14)
        layout.setSpacing(16)
        accent = QFrame()
        accent.setObjectName("HistoryStatAccent")
        accent.setProperty("tone", tone)
        accent.setFixedSize(5, 62)
        layout.addWidget(accent)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("HistoryStatTitle")
        self.value_label = QLabel("—")
        self.value_label.setObjectName("HistoryStatValue")
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.value_label)
        layout.addLayout(text_layout, 1)

    def setText(self, text: str) -> None:
        self._text = str(text)
        title, _, value = self._text.partition("\n")
        self.title_label.setText(title)
        self.value_label.setText(value or "—")

    def text(self) -> str:
        return self._text

    def setChecked(self, checked: bool) -> None:
        self.setProperty("selected", bool(checked))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class _DownwardFilterComboBox(QComboBox):
    """Keep compact history filter popups aligned below their controls."""

    def showPopup(self) -> None:
        super().showPopup()
        QTimer.singleShot(0, self._place_popup_below)

    def _place_popup_below(self) -> None:
        popup = self.view().window()
        if popup is None or not popup.isVisible():
            return
        popup.move(self.mapToGlobal(QPoint(0, self.height())))


class _HistoryRefreshSignals(QObject):
    finished = Signal(object)
    failed = Signal(object)


class _HistoryRefreshTask(QRunnable):
    """Load official history rows away from the GUI thread."""

    def __init__(self, loader, request_id: int, read_limit: int):
        super().__init__()
        self.setAutoDelete(True)
        self.loader = loader
        self.request_id = int(request_id)
        self.read_limit = int(read_limit)
        self.signals = _HistoryRefreshSignals()

    def run(self) -> None:
        try:
            records = self.loader()
            self.signals.finished.emit(
                {
                    "request_id": self.request_id,
                    "read_limit": self.read_limit,
                    "records": records,
                }
            )
        except Exception as exc:
            self.signals.failed.emit(
                {
                    "request_id": self.request_id,
                    "message": f"{type(exc).__name__}: {exc}",
                }
            )


class HistoryPage(QWidget):
    OFFICIAL_HISTORY_READ_LIMIT = 5000
    data_changed = Signal()

    ROW_HEIGHT = 48
    COLUMN_WIDTHS = (96, 52, 52, 52, 52, 84, 54, 54, 126, 92, 132, 166)

    HEADERS = [
        ("期号", "issue_no"),
        ("大单", "big_single"),
        ("大双", "big_double"),
        ("小单", "small_single"),
        ("小双", "small_double"),
        ("开奖结果", "actual_result"),
        ("命中", "correct_count"),
        ("未中", "wrong_count"),
        ("最低组合", "lowest_two"),
        ("状态", "status"),
        ("时间", "updated_at"),
        ("操作", "actions"),
    ]
    COMPACT_HEADERS = [
        ("期号", "issue_no"),
        ("时间", "updated_at"),
        ("大单", "big_single"),
        ("大双", "big_double"),
        ("小单", "small_single"),
        ("小双", "small_double"),
        ("开奖结果", "actual_result"),
        ("命中", "correct_count"),
        ("未中", "wrong_count"),
        ("状态", "status"),
    ]
    COMPACT_COLUMN_WIDTHS = (96, 132, 58, 58, 58, 58, 84, 60, 60, 92)

    def __init__(
        self,
        database: Database,
        parent=None,
        *,
        gateway=None,
        compact: bool = False,
        defer_initial_refresh: bool = False,
    ):
        super().__init__(parent)
        self.database = database
        self.gateway = gateway
        self.compact = bool(compact)
        self.visible_headers = self.COMPACT_HEADERS if self.compact else self.HEADERS
        self._defer_initial_refresh = bool(defer_initial_refresh)
        self.records: list[dict] = []
        self.filtered_records: list[dict] = []
        self._source_records: list[dict] = []
        self._records_loaded = False
        self._refresh_task: _HistoryRefreshTask | None = None
        self._refresh_request_id = 0
        self._refresh_pending = False
        self._refresh_pending_chunked = False
        self._refresh_chunked = bool(self.compact)
        self._source_read_limit = 0
        self._render_generation = 0
        self.current_page = 1
        self.page_size = 20 if self.compact else 50
        self._status_key = "全部"
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self._apply_filters_and_render)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 30, 28, 18)
        root.setSpacing(20)
        self.header = PageHeader(
            "历史数据", "查看、筛选和修正历史记录。"
        )
        self.header.setFixedHeight(76)
        root.addWidget(self.header)

        stats = QHBoxLayout()
        stats.setSpacing(14)
        self.status_buttons: dict[str, _HistoryStatCard] = {}
        for key, title, tone in (
            ("全部", "总记录数", "blue"),
            ("正常", "正常", "green"),
            ("待开奖", "待开奖", "orange"),
            ("待检查", "异常", "red"),
        ):
            card = _HistoryStatCard(title, tone)
            card.clicked.connect(lambda value=key: self._select_status(value))
            self.status_buttons[key] = card
            stats.addWidget(card, 1)
        self.status_buttons["全部"].setChecked(True)
        root.addLayout(stats)

        filters = QHBoxLayout()
        filters.setSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索期号、开奖结果或最低组合…")
        self.search.setObjectName("HistorySearch")
        self.search.setFixedHeight(50)
        self.search.addAction(
            self.style().standardIcon(QStyle.SP_FileDialogContentsView),
            QLineEdit.LeadingPosition,
        )
        self.status_filter = _DownwardFilterComboBox()
        self.status_filter.setObjectName("HistoryFilter")
        self.status_filter.addItem("状态  全部", "全部")
        self.status_filter.addItem("状态  正常", "正常")
        self.status_filter.addItem("状态  待开奖", "待开奖")
        self.status_filter.addItem("状态  异常", "待检查")
        self.status_filter.addItem("状态  无效", "无效")
        self.result_filter = _DownwardFilterComboBox()
        self.result_filter.setObjectName("HistoryFilter")
        self.result_filter.addItem("结果  全部", "全部")
        for value in ("大单", "大双", "小单", "小双"):
            self.result_filter.addItem(f"结果  {value}", value)
        self.time_filter = _DownwardFilterComboBox()
        self.time_filter.setObjectName("HistoryFilter")
        if self.compact:
            for issue_count in (20, 50, 100):
                self.time_filter.addItem(f"期数  {issue_count}期", issue_count)
        else:
            self.time_filter.addItem("时间  全部", 0)
            self.time_filter.addItem("时间  今天", 1)
            self.time_filter.addItem("时间  最近7天", 7)
            self.time_filter.addItem("时间  最近30天", 30)
        refresh_button = QPushButton("刷新")
        refresh_button.setObjectName("HistoryRefreshButton")
        for combo in (self.status_filter, self.result_filter, self.time_filter):
            combo.setFixedWidth(148)
            combo.setFixedHeight(50)
        refresh_button.setFixedWidth(88)
        refresh_button.setFixedHeight(50)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.status_filter)
        filters.addWidget(self.result_filter)
        filters.addWidget(self.time_filter)
        filters.addWidget(refresh_button)
        root.addLayout(filters)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        add_button = QPushButton("补录数据")
        self.add_button = add_button
        add_button.setObjectName("HistoryAddButton")
        add_button.setFixedHeight(52)
        more_button = QPushButton("更多操作")
        self.more_button = more_button
        more_button.setObjectName("HistoryMoreButton")
        more_button.setFixedHeight(52)
        menu = QMenu(more_button)
        edit_action = QAction("修改选中记录", self)
        invalid_action = QAction("标记无效 / 恢复", self)
        delete_action = QAction("删除选中", self)
        cleanup_action = QAction("清理非正常", self)
        export_action = QAction("导出当前列表", self)
        for action in (edit_action, invalid_action, delete_action, cleanup_action, export_action):
            menu.addAction(action)
        more_button.setMenu(menu)
        actions.addWidget(add_button)
        actions.addWidget(more_button)
        actions.addStretch()
        root.addLayout(actions)

        self.table = QTableWidget(0, len(self.visible_headers))
        self.table.setHorizontalHeaderLabels([item[0] for item in self.visible_headers])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setVisible(False)
        vertical_header = self.table.verticalHeader()
        vertical_header.setDefaultSectionSize(self.ROW_HEIGHT)
        vertical_header.setMinimumSectionSize(self.ROW_HEIGHT)
        vertical_header.setMaximumSectionSize(self.ROW_HEIGHT)
        vertical_header.setSectionResizeMode(QHeaderView.Fixed)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.table.setMinimumHeight(200)
        self.table.setMaximumHeight(16777215)
        header = self.table.horizontalHeader()
        # Every column remains fixed; widths are recalculated only when the
        # page itself is resized.  This prevents cell content from changing
        # the layout while keeping the action column visible at the right.
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setStretchLastSection(False)
        header.setFixedHeight(52)
        header.setSectionResizeMode(len(self.visible_headers) - 1, QHeaderView.Fixed)
        self._apply_fixed_table_geometry()
        root.addWidget(self.table, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.selected_label = QLabel("已选择 0 条")
        self.selected_label.setObjectName("Muted")
        self.selected_label.setVisible(False)
        self.total_label = QLabel("共 0 条记录")
        self.total_label.setObjectName("HistoryTotal")
        self.page_size_box = QComboBox()
        self.page_size_box.setObjectName("HistoryPageSize")
        for value in (10, 20, 50):
            self.page_size_box.addItem(f"{value} 条/页", value)
        self.page_size_box.setCurrentIndex(2)
        self.previous_button = QPushButton("‹")
        self.next_button = QPushButton("›")
        self.previous_button.setObjectName("HistoryPagerArrow")
        self.next_button.setObjectName("HistoryPagerArrow")
        self.page_label = QLabel("1 / 1")
        self.page_label.setAlignment(Qt.AlignCenter)
        self.page_label.setVisible(False)
        self.page_number_buttons: list[QPushButton] = []
        for page_number in range(1, 4):
            button = QPushButton(str(page_number))
            button.setObjectName("HistoryPageNumber")
            button.setCheckable(True)
            button.clicked.connect(
                lambda _checked=False, index=page_number - 1: self._select_visible_page(index)
            )
            self.page_number_buttons.append(button)
        self.page_ellipsis = QLabel("…")
        self.page_ellipsis.setObjectName("HistoryPagerText")
        self.page_ellipsis.setAlignment(Qt.AlignCenter)
        self.page_jump = QSpinBox()
        self.page_jump.setObjectName("HistoryPageJump")
        self.page_jump.setMinimum(1)
        self.page_jump.setMaximum(1)
        self.page_jump.setFixedWidth(58)
        self.jump_button = QPushButton("确定")
        footer.addWidget(self.total_label)
        footer.addStretch()
        footer.addWidget(self.page_size_box)
        footer.addWidget(self.previous_button)
        for button in self.page_number_buttons:
            footer.addWidget(button)
        footer.addWidget(self.page_ellipsis)
        footer.addWidget(self.next_button)
        jump_label = QLabel("跳至")
        jump_label.setObjectName("HistoryPagerText")
        footer.addWidget(jump_label)
        footer.addWidget(self.page_jump)
        page_suffix = QLabel("页")
        page_suffix.setObjectName("HistoryPagerText")
        footer.addWidget(page_suffix)
        self.jump_button.setVisible(False)
        root.addLayout(footer)
        self._sync_table_viewport_height()

        if self.compact:
            self._configure_compact_view()

        self.search.textChanged.connect(lambda _text: self.search_timer.start())
        self.status_filter.currentIndexChanged.connect(self._filter_changed)
        self.result_filter.currentIndexChanged.connect(self._filter_changed)
        self.time_filter.currentIndexChanged.connect(self._filter_changed)
        refresh_button.clicked.connect(self.refresh)
        add_button.clicked.connect(self._add)
        edit_action.triggered.connect(self._edit)
        invalid_action.triggered.connect(self._toggle_invalid)
        delete_action.triggered.connect(self._delete_selected)
        cleanup_action.triggered.connect(self._delete_non_normal)
        export_action.triggered.connect(self._export)
        self.table.cellDoubleClicked.connect(lambda *_: self._edit())
        self.table.itemSelectionChanged.connect(self._update_selected_count)
        self.page_size_box.currentIndexChanged.connect(self._page_size_changed)
        self.previous_button.clicked.connect(lambda: self._move_page(-1))
        self.next_button.clicked.connect(lambda: self._move_page(1))
        self.jump_button.clicked.connect(self._jump_page)
        self.page_jump.editingFinished.connect(self._jump_page)
        self.setStyleSheet(
            "QLabel#PageHeaderTitle{background:#FFFFFF;font-size:26px;font-weight:700;color:#0B1933;}"
            "QLabel#PageHeaderSubtitle{background:#FFFFFF;font-size:13px;color:#71829B;}"
            "QFrame#HistoryStatCard{background:#FFFFFF;border:1px solid #DEE6F0;border-radius:7px;}"
            "QFrame#HistoryStatCard:hover{border-color:#C6D5E8;}"
            "QFrame#HistoryStatAccent{border:0;border-radius:2px;background:#8CB8FF;}"
            "QFrame#HistoryStatAccent[tone='green']{background:#8CE6AE;}"
            "QFrame#HistoryStatAccent[tone='orange']{background:#FFD187;}"
            "QFrame#HistoryStatAccent[tone='red']{background:#FFA4B0;}"
            "QLabel#HistoryStatTitle{background:transparent;color:#526176;font-size:13px;}"
            "QLabel#HistoryStatValue{background:transparent;color:#0B1933;font-size:22px;font-weight:700;}"
            "QLineEdit#HistorySearch,QComboBox#HistoryFilter{background:#FFFFFF;border:1px solid #D8E2EE;"
            "border-radius:6px;padding:7px 10px;min-height:30px;font-size:13px;}"
            "QPushButton#HistoryRefreshButton,QPushButton#HistoryAddButton{background:#126AF4;color:#FFFFFF;"
            "border:0;border-radius:6px;padding:8px 16px;min-height:32px;font-weight:500;}"
            "QPushButton#HistoryRefreshButton:hover,QPushButton#HistoryAddButton:hover{background:#075DE0;}"
            "QPushButton#HistoryMoreButton{background:#FFFFFF;color:#263B59;border:1px solid #D8E2EE;"
            "border-radius:6px;padding:8px 16px;min-height:32px;font-weight:500;}"
            "QTableWidget{background:#FFFFFF;border:1px solid #DEE6F0;border-radius:7px;"
            "gridline-color:#E5EBF2;alternate-background-color:#FFFFFF;}"
            "QTableWidget::item{border-bottom:1px solid #E5EBF2;padding:7px 6px;color:#172033;}"
            "QTableWidget::item:selected{background:#F2F7FF;color:#172033;}"
            "QHeaderView::section{background:#F3F7FB;color:#526176;border:0;"
            "border-bottom:1px solid #DCE5EE;padding:9px 6px;font-weight:600;}"
            "QLabel#HistoryCombinationTag{background:#1F5EFF;color:#FFFFFF;border:1px solid #1F5EFF;"
            "border-radius:3px;padding:2px 6px;font-weight:400;}"
            "QLabel#HistoryCombinationTag[tone='red']{background:#F23B3B;border-color:#F23B3B;}"
            "QLabel#HistoryStatusBadge{border-radius:5px;padding:4px 8px;font-weight:500;}"
            "QLabel#HistoryStatusBadge[state='normal']{background:#E5F9EA;color:#16A34A;}"
            "QLabel#HistoryStatusBadge[state='pending']{background:#FFF4DF;color:#E88600;}"
            "QLabel#HistoryStatusBadge[state='error']{background:#FFF0F0;color:#E34850;}"
            "QLabel#HistoryStatusBadge[state='invalid']{background:#F1F3F5;color:#667085;}"
            "QPushButton#HistoryRowAction{background:transparent;color:#1F5EFF;border:0;"
            "padding:2px 4px;min-height:24px;font-weight:400;}"
            "QLabel#HistoryTotal,QLabel#HistoryPagerText{background:transparent;color:#71829B;font-size:13px;}"
            "QComboBox#HistoryPageSize,QSpinBox#HistoryPageJump{background:#FFFFFF;border:1px solid #D8E2EE;"
            "border-radius:6px;padding:5px 8px;min-height:28px;}"
            "QPushButton#HistoryPagerArrow,QPushButton#HistoryPageNumber{background:#FFFFFF;color:#263B59;"
            "border:1px solid #D8E2EE;border-radius:6px;padding:4px;min-width:34px;max-width:34px;"
            "min-height:32px;max-height:32px;font-weight:500;}"
            "QPushButton#HistoryPageNumber{border-color:transparent;}"
            "QPushButton#HistoryPageNumber:checked{background:#126AF4;color:#FFFFFF;border-color:#126AF4;}"
            "QPushButton#HistoryPagerArrow:disabled{color:#B8C0CC;background:#F7F9FC;}"
            "QScrollBar:vertical{background:transparent;width:8px;margin:2px 1px;}"
            "QScrollBar::handle:vertical{background:#C8D2DF;border-radius:4px;min-height:36px;}"
            "QScrollBar::handle:vertical:hover{background:#AEBACA;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;border:0;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}"
        )
        if not self._defer_initial_refresh:
            # Preserve the long-standing constructor contract for standalone
            # history pages/tests: initial rows are available immediately.
            # The production homepage creates compact mode with
            # defer_initial_refresh=True and uses refresh_chunked(), which is
            # the non-blocking path below.
            if self.compact:
                self._source_records = list(
                    self._synchronized_records(read_limit=self.page_size)
                )
                self._records_loaded = True
                self._source_read_limit = int(self.page_size)
                self._apply_filters_and_render(chunked=False)
            else:
                self.refresh()

    def _configure_compact_view(self) -> None:
        """Use one quiet, bounded history view when embedded on the home page."""
        # The embedded table already sits below the homepage's primary data
        # cards.  A second page title only consumes vertical space and repeats
        # the navigation label, so compact mode removes it entirely.
        self.header.setVisible(False)
        layout = self.layout()
        if layout is not None:
            # The homepage already owns the shared outer gutter.  Compact
            # history must not add a second horizontal inset: its filters and
            # table borders align directly with the cards above.
            layout.setContentsMargins(0, 0, 0, 10)
            layout.setSpacing(10)
        for card in self.status_buttons.values():
            card.setVisible(False)
        self.add_button.setVisible(False)
        self.more_button.setVisible(False)
        self.page_size_box.setVisible(False)
        self.previous_button.setVisible(False)
        self.next_button.setVisible(False)
        self.page_label.setVisible(False)
        self.page_ellipsis.setVisible(False)
        self.page_jump.setVisible(False)
        self.jump_button.setVisible(False)
        for button in self.page_number_buttons:
            button.setVisible(False)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setMinimumHeight(548)
        self.table.setMaximumHeight(548)
        self.setMinimumHeight(700)

    def _select_status(self, status: str) -> None:
        index = self.status_filter.findData(status)
        if index >= 0:
            self.status_filter.setCurrentIndex(index)

    def _filter_changed(self, *_args) -> None:
        if self.compact:
            self.page_size = int(self.time_filter.currentData() or 20)
            if not self._records_loaded or self.page_size > self._source_read_limit:
                self.current_page = 1
                self._refresh_records(chunked=True)
                return
        elif not self._records_loaded:
            self._refresh_records(chunked=False)
            return
        self.current_page = 1
        self._apply_filters_and_render(chunked=self.compact)

    def _page_size_changed(self, *_args) -> None:
        self.page_size = int(self.page_size_box.currentData())
        self.current_page = 1
        if not self._records_loaded:
            self._refresh_records(chunked=False)
            return
        self._apply_filters_and_render(chunked=False)

    def _move_page(self, delta: int) -> None:
        self.current_page += int(delta)
        self._render_page()

    def _jump_page(self) -> None:
        self.current_page = int(self.page_jump.value())
        self._render_page()

    def _select_visible_page(self, index: int) -> None:
        if not (0 <= index < len(self.page_number_buttons)):
            return
        button = self.page_number_buttons[index]
        if not button.isVisible():
            return
        self.current_page = int(button.text())
        self._render_page()

    def _add(self) -> None:
        dialog = RecordDialog(parent=self)
        if dialog.exec() != RecordDialog.Accepted:
            return
        try:
            record_id = self.database.add_prediction(dialog.payload())
            record = self.database.get_prediction(record_id)
        except DuplicateRecordError as exc:
            QMessageBox.warning(self, "重复数据", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "补录失败", str(exc))
            return
        self.refresh()
        self.data_changed.emit()
        status = record["status"] if record else "未知"
        detail = f"\n{record['invalid_reason']}" if record and record["invalid_reason"] else ""
        QMessageBox.information(self, "补录成功", f"记录已保存，状态：{status}{detail}")

    def refresh(self) -> None:
        self._refresh_records(chunked=self.compact)

    def refresh_chunked(self) -> None:
        """Load history in the background, then render compact rows in chunks."""
        self._refresh_records(chunked=True)

    def _refresh_records(self, *, chunked: bool) -> None:
        self.search_timer.stop()
        if self.compact and self._defer_initial_refresh:
            if self._refresh_task is not None:
                self._refresh_pending = True
                self._refresh_pending_chunked = self._refresh_pending_chunked or bool(chunked)
                return
            self._refresh_request_id += 1
            request_id = self._refresh_request_id
            read_limit = max(1, int(self.page_size))
            task = _HistoryRefreshTask(
                lambda limit=read_limit: self._synchronized_records(read_limit=limit),
                request_id,
                read_limit,
            )
            self._refresh_task = task
            self._refresh_chunked = True
            task.signals.finished.connect(self._on_refresh_loaded)
            task.signals.failed.connect(self._on_refresh_failed)
            QThreadPool.globalInstance().start(task)
            return

        read_limit = self.page_size if self.compact else None
        all_records = self._synchronized_records(read_limit=read_limit)
        self._source_records = list(all_records)
        self._records_loaded = True
        self._source_read_limit = (
            self.page_size if self.compact else self.OFFICIAL_HISTORY_READ_LIMIT
        )
        self._apply_filters_and_render(chunked=chunked)

    @Slot(object)
    def _on_refresh_loaded(self, result: object) -> None:
        payload = dict(result) if isinstance(result, dict) else {}
        if int(payload.get("request_id") or -1) != self._refresh_request_id:
            return
        self._refresh_task = None
        self._source_records = list(payload.get("records") or ())
        self._records_loaded = True
        self._source_read_limit = int(payload.get("read_limit") or 0)
        self._apply_filters_and_render(chunked=True)
        self._finish_pending_refresh()

    @Slot(object)
    def _on_refresh_failed(self, result: object) -> None:
        payload = dict(result) if isinstance(result, dict) else {}
        if int(payload.get("request_id") or -1) != self._refresh_request_id:
            return
        self._refresh_task = None
        if not self._records_loaded:
            self.total_label.setText("历史数据读取失败")
            self.total_label.setToolTip(str(payload.get("message") or "未知错误"))
        self._finish_pending_refresh()

    def _finish_pending_refresh(self) -> None:
        pending = self._refresh_pending
        chunked = self._refresh_pending_chunked
        self._refresh_pending = False
        self._refresh_pending_chunked = False
        if pending:
            QTimer.singleShot(
                0,
                lambda value=chunked: self._refresh_records(chunked=value),
            )

    def _apply_filters_and_render(self, *, chunked: bool | None = None) -> None:
        if not self._records_loaded:
            if self._refresh_task is None:
                self._refresh_records(chunked=self.compact if chunked is None else chunked)
            return
        all_records = self._source_records
        counts = {
            "全部": len(all_records),
            "正常": sum(row.get("status") == "正常" for row in all_records),
            "待开奖": sum(row.get("status") == "待开奖" for row in all_records),
            "待检查": sum(row.get("status") == "待检查" for row in all_records),
            "无效": sum(row.get("status") == "无效" for row in all_records),
        }
        titles = {"全部": "总记录数", "正常": "正常", "待开奖": "待开奖", "待检查": "异常"}
        for key, button in self.status_buttons.items():
            button.setText(f"{titles[key]}\n{counts[key]:,}")
            button.setChecked(False)

        status = str(self.status_filter.currentData())
        query = self.search.text().strip().lower()
        records = [
            row
            for row in all_records
            if (
                not query
                or query in str(row.get("issue_no") or "").lower()
                or query in str(row.get("actual_result") or "").lower()
                or query in str(row.get("lowest_two") or "").lower()
            )
            and (status == "全部" or str(row.get("status")) == status)
        ]
        result = str(self.result_filter.currentData())
        if result != "全部":
            records = [row for row in records if str(row.get("actual_combo") or row.get("actual_result") or "") == result]
        days = 0 if self.compact else int(self.time_filter.currentData() or 0)
        if days:
            cutoff = datetime.now() - timedelta(days=days)
            records = [row for row in records if self._record_time(row) >= cutoff]
        self.filtered_records = records[: self.page_size] if self.compact else records
        if self.compact:
            self.total_label.setText(f"最近 {len(self.filtered_records)} 期")
        checked = self.status_buttons.get(status)
        if checked is not None:
            checked.setChecked(True)
        use_chunks = self.compact if chunked is None else bool(chunked)
        if use_chunks and self.compact:
            self._render_page_chunked()
        else:
            self._render_page()

    def _synchronized_records(self, *, read_limit: int | None = None) -> list[dict]:
        """Build rows from official draws and attach retained VIP predictions.

        The local ``predictions`` table is a prediction/result store and may
        contain only a retained subset of periods. Official YU28 draws are
        therefore the authoritative row set whenever the gateway is present;
        prediction rows are joined by issue only for enrichment. This keeps
        the view current without creating or updating database records.
        """
        loader = getattr(self.database, "list_predictions", None)
        draws = getattr(self.gateway, "draws", None)
        # The embedded production homepage never edits prediction rows. When
        # an official draw gateway is available, avoid reading the entire
        # editable predictions table on every refresh; the official draw rows
        # plus the batched VIP100 history projection below are sufficient.
        # Standalone/history tests without a gateway keep the legacy source.
        records = (
            []
            if self.compact and draws is not None
            else [dict(row) for row in (loader() or ())] if callable(loader) else []
        )
        if draws is None:
            return records
        try:
            # Use only committed yu28_draws rows so the page count matches the
            # formal database even while raw snapshots are one issue ahead.
            database_recent = getattr(draws, "database_recent", None)
            if callable(database_recent):
                # Keep the UI refresh bounded; pagination never needs to
                # synchronously materialize the entire lifetime database.
                limit = (
                    max(1, int(read_limit or self.page_size))
                    if self.compact
                    else self.OFFICIAL_HISTORY_READ_LIMIT
                )
                official_draws = list(database_recent(limit) or ())
            else:
                # Compatibility fallback for lightweight test gateways.
                limit = (
                    max(1, int(read_limit or self.page_size))
                    if self.compact
                    else self.OFFICIAL_HISTORY_READ_LIMIT
                )
                official_draws = list(draws.recent(limit) or ())
        except Exception:
            return records
        if not official_draws:
            return records

        predictions = {
            self._issue_key(record.get("issue_no")): record
            for record in records
            if self._issue_key(record.get("issue_no"))
        }
        issue_keys = [
            self._issue_key(getattr(draw, "issue", ""))
            for draw in official_draws
            if self._issue_key(getattr(draw, "issue", ""))
        ]
        reconstructed_records = self._reconstructed_prediction_records(issue_keys)
        synchronized: list[dict] = []
        for draw in official_draws:
            issue = self._issue_key(getattr(draw, "issue", ""))
            if not issue:
                continue
            number = str(getattr(draw, "number", "") or "")
            total = number.rsplit("=", 1)[-1].strip() if "=" in number else number
            record = predictions.get(issue)
            production_record = reconstructed_records.get(issue)
            if production_record is not None:
                production_record = {
                    **production_record,
                    "actual_result": total or production_record.get("actual_result") or "",
                    "actual_combo": normalize_result(
                        total or production_record.get("actual_result") or ""
                    )
                    or normalize_result(getattr(draw, "combination", ""))
                    or production_record.get("actual_combo"),
                    "updated_at": str(
                        getattr(draw, "draw_time", "")
                        or production_record.get("updated_at")
                        or ""
                    ),
                }
                actual_combo = production_record.get("actual_combo")
                count_total = int(production_record.get("plan_count") or 0)
                field_by_combo = {
                    "大单": "big_single",
                    "大双": "big_double",
                    "小单": "small_single",
                    "小双": "small_double",
                }
                if actual_combo in field_by_combo and count_total:
                    correct_count, wrong_count = combo_settlement_counts(
                        {combo: int(production_record.get(field) or 0)
                         for combo, field in field_by_combo.items()}, actual_combo
                    )
                    production_record["correct_count"] = correct_count
                    production_record["wrong_count"] = wrong_count
                    production_record["status"] = "正常"
            else:
                production_record = self._production_prediction_record(issue, total, draw)
            if production_record is not None:
                # The immutable LOCAL_V2 batch is the authoritative source for
                # current prediction counts.  Keep the local row id/metadata
                # when one exists so existing row actions remain unchanged.
                enriched = {**(record or {}), **production_record}
                if record is not None:
                    enriched["id"] = record.get("id")
                    enriched["created_at"] = record.get("created_at")
                enriched["updated_at"] = str(
                    getattr(draw, "draw_time", "")
                    or production_record.get("updated_at")
                    or ""
                )
            elif record is not None:
                enriched = validate_and_enrich(
                    {**record, "actual_result": total}
                ).values
                enriched.update(
                    id=record.get("id"),
                    created_at=record.get("created_at"),
                    updated_at=str(
                        getattr(draw, "draw_time", "")
                        or record.get("updated_at")
                        or ""
                    ),
                )
            else:
                # Display-only official row. Do not invent prediction counts
                # or insert a synthetic prediction record.
                enriched = {
                    "id": None,
                    "issue_no": issue,
                    "source_type": "YU28",
                    "plan_text": "",
                    "plan_count": 0,
                    "big_single": None,
                    "big_double": None,
                    "small_single": None,
                    "small_double": None,
                    "actual_result": total,
                    "actual_combo": str(
                        getattr(draw, "combination", "") or ""
                    ),
                    "correct_count": None,
                    "wrong_count": None,
                    "status": "正常",
                    "invalid_reason": "",
                    "is_invalid": 0,
                    "stat_min": None,
                    "stat_max": None,
                    "lowest_two": "",
                    "lowest_two_diff": None,
                    "tied_min": None,
                    "average": None,
                    "created_at": str(getattr(draw, "draw_time", "") or ""),
                    "updated_at": str(getattr(draw, "draw_time", "") or ""),
                }
            synchronized.append(enriched)
        return synchronized

    @staticmethod
    def _issue_key(value: object) -> str:
        return str(value or "").strip()

    def _reconstructed_prediction_records(self, issues: list[str]) -> dict[str, dict]:
        """Load retained VIP100 history for many visible issues in one SQLite read."""
        normalized = [self._issue_key(issue) for issue in issues if self._issue_key(issue)]
        if not normalized:
            return {}
        # Use the same resolved history source as Strategy Lab and the
        # background synchronizer.  A previous elevated replacement could
        # leave the legacy filename with a DACL that the normal desktop
        # process cannot read; ``resolve_history_database`` can then select
        # the repaired runtime copy instead of silently showing dashes.
        from strategy_lab.vip100_history import resolve_history_database

        history_path = resolve_history_database()
        if not history_path.is_file():
            return {}
        from app.backup import assert_restore_not_blocked

        assert_restore_not_blocked(history_path)
        placeholders = ",".join("?" for _ in normalized)
        result: dict[str, dict] = {}
        try:
            connection = sqlite3.connect(
                f"file:{history_path.resolve().as_posix()}?mode=ro",
                uri=True,
                timeout=1.0,
            )
            connection.execute("PRAGMA query_only=ON")
            try:
                for target_issue, combination, count in connection.execute(
                    f"""
                    SELECT target_issue, combination, COUNT(*)
                    FROM vip100_reconstructed_predictions
                    WHERE target_issue IN ({placeholders})
                    GROUP BY target_issue, combination
                    """,
                    tuple(normalized),
                ):
                    issue = str(target_issue)
                    row = result.setdefault(
                        issue,
                        {
                            "issue_no": issue,
                            "source_type": "VIP100_HISTORY",
                            "plan_text": "",
                            "plan_count": 0,
                            "big_single": 0,
                            "big_double": 0,
                            "small_single": 0,
                            "small_double": 0,
                            "actual_result": "",
                            "actual_combo": "",
                            "correct_count": None,
                            "wrong_count": None,
                            "lowest_two": "",
                            "status": "待开奖",
                            "invalid_reason": "",
                            "is_invalid": 0,
                            "created_at": "",
                            "updated_at": "",
                        },
                    )
                    normalized_combo = normalize_result(combination)
                    field = {
                        "大单": "big_single",
                        "大双": "big_double",
                        "小单": "small_single",
                        "小双": "small_double",
                    }.get(normalized_combo)
                    if field is not None:
                        row[field] = int(count or 0)
                        row["plan_count"] = int(row["plan_count"]) + int(count or 0)

                for target_issue, generated_at, actual_result, actual_combination in connection.execute(
                    f"""
                    SELECT target_issue, generated_at, actual_result, actual_combination
                    FROM vip100_reconstructed_runs
                    WHERE target_issue IN ({placeholders})
                    """,
                    tuple(normalized),
                ):
                    issue = str(target_issue)
                    row = result.get(issue)
                    if row is None:
                        continue
                    row["created_at"] = str(generated_at or "")
                    row["updated_at"] = str(generated_at or "")
                    row["actual_result"] = str(actual_result or "")
                    row["actual_combo"] = (
                        normalize_result(actual_result)
                        or normalize_result(actual_combination)
                        or ""
                    )
                    counts = {
                        "大单": int(row.get("big_single") or 0),
                        "大双": int(row.get("big_double") or 0),
                        "小单": int(row.get("small_single") or 0),
                        "小双": int(row.get("small_double") or 0),
                    }
                    lowest_two = sorted(
                        COMBINATIONS,
                        key=lambda combo: (counts[combo], COMBINATIONS.index(combo)),
                    )[:2]
                    row["lowest_two"] = ",".join(lowest_two)
                    if row["actual_combo"] in counts and int(row["plan_count"] or 0):
                        row["correct_count"], row["wrong_count"] = combo_settlement_counts(counts, row["actual_combo"])
                        row["status"] = "正常"
            finally:
                connection.close()
        except (OSError, sqlite3.Error):
            return {}
        return result

    def _production_prediction_record(
        self, issue: str, total: str, draw: object
    ) -> dict | None:
        """Build a display-only row from the immutable production batch.

        The history page previously joined only the editable ``predictions``
        table.  Runtime production predictions live behind the read-only
        gateway, so official rows had no combination or settlement values.
        This adapter derives the same display fields without writing either
        source database.
        """
        vip100 = getattr(self.gateway, "vip100", None)
        getter = getattr(vip100, "get", None)
        if not callable(getter):
            return None
        try:
            batch = getter(issue)
        except Exception:
            return None
        predictions = tuple(getattr(batch, "predictions", ()) or ())
        if not predictions:
            return None

        counts = {combo: 0 for combo in COMBINATIONS}
        for prediction in predictions:
            combination = normalize_result(getattr(prediction, "combination", ""))
            if combination in counts:
                counts[combination] += 1

        actual_raw = total or str(getattr(batch, "actual_result", "") or "")
        actual_combo = normalize_result(actual_raw) or normalize_result(
            getattr(draw, "combination", "")
        )
        count_total = sum(counts.values())
        correct_count, wrong_count = combo_settlement_counts(counts, actual_combo)

        lowest_two = sorted(
            COMBINATIONS, key=lambda combo: (counts[combo], COMBINATIONS.index(combo))
        )[:2]
        updated_at = str(
            getattr(draw, "draw_time", "")
            or getattr(batch, "generated_at", "")
            or ""
        )
        return {
            "issue_no": issue,
            "source_type": "VIP100_LOCAL_V2",
            "plan_text": "",
            "plan_count": count_total,
            **{field: counts[combo] for combo, field in (
                ("大单", "big_single"),
                ("大双", "big_double"),
                ("小单", "small_single"),
                ("小双", "small_double"),
            )},
            "actual_result": actual_raw,
            "actual_combo": actual_combo,
            "correct_count": correct_count,
            "wrong_count": wrong_count,
            "lowest_two": ",".join(lowest_two),
            "status": "正常" if actual_combo else "待开奖",
            "invalid_reason": "",
            "is_invalid": 0,
            "updated_at": updated_at,
            "created_at": str(getattr(batch, "generated_at", "") or updated_at),
        }

    @staticmethod
    def _record_time(record: dict) -> datetime:
        text = str(record.get("updated_at") or record.get("created_at") or "")
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return datetime.min

    @staticmethod
    def _format_time(value: object) -> str:
        text = str(value or "").strip().replace("T", " ")
        try:
            return datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return text[:19]

    @staticmethod
    def _format_compact_time(value: object) -> str:
        text = str(value or "").strip().replace("T", " ")
        try:
            return datetime.fromisoformat(text).strftime("%m-%d %H:%M")
        except ValueError:
            return text[5:16] if len(text) >= 16 else text[:16]

    def _render_page(self) -> None:
        generation, total, pages = self._prepare_page_render()
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            for row_index, record in enumerate(self.records):
                self._render_record(row_index, record)
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
        if generation == self._render_generation:
            self._finish_page_render(total, pages)

    def _render_page_chunked(self) -> None:
        generation, total, pages = self._prepare_page_render()

        def render_chunk(offset: int) -> None:
            if generation != self._render_generation:
                return
            end = min(len(self.records), offset + 4)
            self.table.setUpdatesEnabled(False)
            self.table.blockSignals(True)
            try:
                for row_index in range(offset, end):
                    self._render_record(row_index, self.records[row_index])
            finally:
                self.table.blockSignals(False)
                self.table.setUpdatesEnabled(True)
            if end < len(self.records):
                QTimer.singleShot(0, lambda: render_chunk(end))
            else:
                self._finish_page_render(total, pages)

        QTimer.singleShot(0, lambda: render_chunk(0))

    def _prepare_page_render(self) -> tuple[int, int, int]:
        self._render_generation += 1
        generation = self._render_generation
        total = len(self.filtered_records)
        pages = max(1, (total + self.page_size - 1) // self.page_size)
        self.current_page = max(1, min(self.current_page, pages))
        start = (self.current_page - 1) * self.page_size
        self.records = self.filtered_records[start:start + self.page_size]
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        try:
            row_count_changed = self.table.rowCount() != len(self.records)
            if row_count_changed:
                # A page-size change invalidates row-bound action callbacks.
                # Dispose those cells once; ordinary refreshes reuse them.
                stale_widgets = []
                for row in range(self.table.rowCount()):
                    for column in range(self.table.columnCount()):
                        widget = self.table.cellWidget(row, column)
                        if widget is not None:
                            self.table.removeCellWidget(row, column)
                            widget.deleteLater()
                            stale_widgets.append(widget)
                for widget in stale_widgets:
                    QCoreApplication.sendPostedEvents(widget, QEvent.DeferredDelete)
                self.table.clearContents()
                self.table.setRowCount(len(self.records))
        finally:
            self.table.blockSignals(False)
            self.table.setUpdatesEnabled(True)
        return generation, total, pages

    def _render_record(self, row_index: int, record: dict) -> None:
        self.table.setRowHeight(row_index, self.ROW_HEIGHT)
        for column, (_, field) in enumerate(self.visible_headers):
            if field == "actions":
                if self.table.cellWidget(row_index, column) is None:
                    self.table.setCellWidget(
                        row_index,
                        column,
                        self._action_cell(
                            row_index, enabled=record.get("id") is not None
                        ),
                    )
                else:
                    self._update_action_cell(
                        self.table.cellWidget(row_index, column),
                        enabled=record.get("id") is not None,
                    )
                continue
            if field == "lowest_two":
                widget = self.table.cellWidget(row_index, column)
                if widget is None:
                    widget = self._lowest_two_cell(record)
                    self.table.setCellWidget(row_index, column, widget)
                else:
                    self._update_lowest_two_cell(widget, record)
                continue
            value = record.get(field)
            # Keep missing prediction/settlement values explicit. An empty cell
            # looked like a rendering failure for rows with no prediction batch.
            text = "—" if value is None else str(value)
            if field == "updated_at" and text:
                text = (
                    self._format_compact_time(text)
                    if self.compact
                    else self._format_time(text)
                )
            item = self.table.item(row_index, column)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row_index, column, item)
            item.setText(text)
            item.setTextAlignment(Qt.AlignCenter)
            if field == "issue_no":
                item.setData(Qt.UserRole, record.get("id"))
            if field == "status":
                widget = self.table.cellWidget(row_index, column)
                if widget is None:
                    widget = self._status_cell(text)
                    self.table.setCellWidget(row_index, column, widget)
                else:
                    self._update_status_cell(widget, text)
                continue
            if field == "actual_result":
                if "大" in text or "双" in text:
                    item.setForeground(QColor(ACCENT_RED))
                elif "小" in text or "单" in text:
                    item.setForeground(QColor(ACCENT_BLUE))
                else:
                    item.setForeground(QColor("#172033"))

    def _finish_page_render(self, total: int, pages: int) -> None:
        self.total_label.setText(f"共 {total:,} 条记录")
        self.page_label.setText(f"{self.current_page} / {pages}")
        self.page_jump.setMaximum(pages)
        self.page_jump.setValue(self.current_page)
        self.previous_button.setEnabled(self.current_page > 1)
        self.next_button.setEnabled(self.current_page < pages)
        if pages <= 3:
            visible_pages = list(range(1, pages + 1))
        elif self.current_page <= 2:
            visible_pages = [1, 2, 3]
        elif self.current_page >= pages - 1:
            visible_pages = [pages - 2, pages - 1, pages]
        else:
            visible_pages = [self.current_page - 1, self.current_page, self.current_page + 1]
        for index, button in enumerate(self.page_number_buttons):
            visible = index < len(visible_pages)
            button.setVisible(visible)
            if visible:
                page_number = visible_pages[index]
                button.setText(str(page_number))
                button.setChecked(page_number == self.current_page)
        self.page_ellipsis.setVisible(pages > visible_pages[-1])
        self._apply_fixed_table_geometry()
        self._update_selected_count()

    def _lowest_two_cell(self, record: dict) -> QWidget:
        host = QWidget()
        host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout = QHBoxLayout(host)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(3)
        layout.addStretch(1)
        for _ in range(2):
            label = QLabel("—")
            label.setObjectName("HistoryCombinationTag")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            layout.addWidget(label, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(1)
        self._update_lowest_two_cell(host, record)
        return host

    @staticmethod
    def _lowest_two_values(record: dict) -> tuple[str, str]:
        raw = record.get("lowest_two") or ""
        normalized = (
            str(raw)
            .replace("，", ",")
            .replace("、", ",")
            .replace("/", ",")
            .replace("+", ",")
        )
        values = [value.strip() for value in normalized.split(",") if value.strip()]
        values = (values + ["—", "—"])[:2]
        return values[0], values[1]

    def _update_lowest_two_cell(self, host: QWidget, record: dict) -> None:
        labels = host.findChildren(QLabel, "HistoryCombinationTag")
        for label, value in zip(labels, self._lowest_two_values(record)):
            label.setText(value)
            label.setProperty("tone", "red" if value.startswith("大") else "blue")
            label.style().unpolish(label)
            label.style().polish(label)

    @staticmethod
    def _status_cell(status: str) -> QWidget:
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QHBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label = QLabel()
        label.setObjectName("HistoryStatusBadge")
        label.setAlignment(Qt.AlignCenter)
        label.setFixedSize(60, 26)
        label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        layout.addWidget(label)
        HistoryPage._update_status_cell(host, status)
        return host

    @staticmethod
    def _update_status_cell(host: QWidget, status: str) -> None:
        label = host.findChild(QLabel, "HistoryStatusBadge")
        if label is None:
            return
        label.setText("异常" if status == "待检查" else status or "—")
        state = {
            "正常": "normal",
            "待开奖": "pending",
            "待检查": "error",
            "无效": "invalid",
        }.get(status, "invalid")
        label.setProperty("state", state)
        background, foreground = {
            "normal": ("#E5F9EA", "#16A34A"),
            "pending": ("#FFF4DF", "#E88600"),
            "error": ("#FFF0F0", "#E34850"),
            "invalid": ("#F1F3F5", "#667085"),
        }[state]
        label.setStyleSheet(
            f"background:{background};color:{foreground};border-radius:5px;"
            "padding:4px 8px;font-weight:500;"
        )

    def _action_cell(self, row: int, *, enabled: bool = True) -> QWidget:
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        layout = QHBoxLayout(host)
        layout.setContentsMargins(1, 0, 1, 0)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for text, callback in (("查看", self._view), ("编辑", self._edit), ("删除", self._delete_selected)):
            button = QPushButton(text)
            button.setObjectName("HistoryRowAction")
            button.setFixedWidth(42)
            button.setEnabled(enabled)
            button.clicked.connect(lambda _checked=False, index=row, action=callback: (self.table.selectRow(index), action()))
            layout.addWidget(button)
        return host

    @staticmethod
    def _update_action_cell(host: QWidget, *, enabled: bool) -> None:
        for button in host.findChildren(QPushButton, "HistoryRowAction"):
            button.setEnabled(enabled)

    def _update_selected_count(self) -> None:
        count = len({index.row() for index in self.table.selectedIndexes()})
        self.selected_label.setText(f"已选择 {count} 条")

    def _apply_fixed_table_geometry(self) -> None:
        header = self.table.horizontalHeader()
        widths = list(self.COMPACT_COLUMN_WIDTHS if self.compact else self.COLUMN_WIDTHS)
        available = self.table.viewport().width()
        extra = max(0, available - sum(widths))
        if self.compact and extra > 0:
            # Keep the short time column stable and distribute the remaining
            # room across the readable data columns instead of pushing all
            # spare width into the timestamp.
            targets = tuple(index for index in range(len(widths)) if index != 1)
            share, remainder = divmod(extra, len(targets))
            for position, column in enumerate(targets):
                widths[column] += share + (1 if position < remainder else 0)
            extra = 0
        grow_targets = (1, 0) if self.compact else (10, 0, 8, 11)
        for column in grow_targets:
            if extra <= 0:
                break
            addition = min(44, extra)
            widths[column] += addition
            extra -= addition
        if extra > 0:
            widths[grow_targets[0]] += extra
        for column, column_width in enumerate(widths):
            header.setSectionResizeMode(column, QHeaderView.Fixed)
            self.table.setColumnWidth(column, column_width)
        vertical_header = self.table.verticalHeader()
        vertical_header.setDefaultSectionSize(self.ROW_HEIGHT)
        vertical_header.setSectionResizeMode(QHeaderView.Fixed)

    def _sync_table_viewport_height(self) -> None:
        """Let the page layout place the pager below the scrollable table."""
        self.table.setMinimumHeight(200)
        self.table.setMaximumHeight(16777215)
        self.table.updateGeometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        QTimer.singleShot(0, self._apply_fixed_table_geometry)
        QTimer.singleShot(0, self._sync_table_viewport_height)

    def _view(self) -> None:
        record_id = self._selected_id()
        if record_id is None:
            return
        record = self.database.get_prediction(record_id)
        if record:
            QMessageBox.information(
                self,
                "历史记录",
                "\n".join(f"{label}：{record.get(field) if record.get(field) is not None else '—'}" for label, field in self.HEADERS if field not in {"selected", "actions"}),
            )

    def _selected_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "请选择记录", "请先选择一条历史记录。")
            return None
        item = self.table.item(row, 0)
        value = item.data(Qt.UserRole) if item is not None else None
        if value in (None, ""):
            QMessageBox.information(
                self,
                "官方开奖记录",
                "该行只有正式开奖数据，尚未关联 VIP 预测记录。",
            )
            return None
        return int(value)

    def _edit(self) -> None:
        record_id = self._selected_id()
        if record_id is None:
            return
        record = self.database.get_prediction(record_id)
        if not record:
            return
        dialog = RecordDialog(record, self)
        if dialog.exec() != RecordDialog.Accepted:
            return
        try:
            self.database.update_prediction(record_id, dialog.payload())
        except DuplicateRecordError as exc:
            QMessageBox.warning(self, "重复数据", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "修改失败", str(exc))
            return
        self.refresh()
        self.data_changed.emit()

    def _toggle_invalid(self) -> None:
        record_id = self._selected_id()
        if record_id is None:
            return
        record = self.database.get_prediction(record_id)
        if not record:
            return
        invalid = not bool(record["is_invalid"])
        self.database.set_invalid(record_id, invalid)
        self.refresh()
        self.data_changed.emit()

    def _backup_before_delete(self):
        try:
            return backup_database(self.database.path, BACKUP_DIR)
        except Exception as exc:
            QMessageBox.critical(
                self, "无法删除", f"删除前数据库备份失败，未删除任何数据。\n\n{exc}"
            )
            return None

    def _delete_selected(self) -> None:
        record_id = self._selected_id()
        if record_id is None:
            return
        record = self.database.get_prediction(record_id)
        if not record:
            QMessageBox.warning(self, "记录不存在", "这条记录可能已经被删除，请刷新后重试。")
            return
        answer = QMessageBox.warning(
            self,
            "确认删除记录",
            f"确定删除 {record['source_type']} {record['issue_no']} 期记录吗？\n\n"
            "删除后相关旧回测结果会清除，需要重新运行回测。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        backup_path = self._backup_before_delete()
        if backup_path is None:
            return
        try:
            self.database.delete_prediction(record_id)
        except Exception as exc:
            QMessageBox.critical(self, "删除失败", str(exc))
            return
        self.refresh()
        self.data_changed.emit()
        QMessageBox.information(
            self, "删除完成", f"已删除 1 条记录。\n删除前备份：\n{backup_path}"
        )

    def _delete_non_normal(self) -> None:
        count = self.database.count_non_normal_predictions()
        if count == 0:
            QMessageBox.information(self, "无需清理", "当前没有非“正常”状态的记录。")
            return
        answer = QMessageBox.warning(
            self,
            "确认清理非正常记录",
            f"将永久删除 {count} 条非“正常”记录。\n\n"
            "包含：待开奖、待检查和无效记录。历史日志不会删除。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        backup_path = self._backup_before_delete()
        if backup_path is None:
            return
        try:
            deleted = self.database.delete_non_normal_predictions()
        except Exception as exc:
            QMessageBox.critical(self, "清理失败", str(exc))
            return
        self.refresh()
        self.data_changed.emit()
        QMessageBox.information(
            self, "清理完成", f"已删除 {deleted} 条非正常记录。\n删除前备份：\n{backup_path}"
        )

    def _export(self) -> None:
        if not self.filtered_records:
            QMessageBox.information(self, "没有数据", "当前筛选结果为空。")
            return
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出历史数据",
            str(EXPORT_DIR / "历史数据.xlsx"),
            "Excel 文件 (*.xlsx);;CSV 文件 (*.csv)",
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".xlsx"
        try:
            export_history(path, self.filtered_records)
            QMessageBox.information(self, "导出成功", f"已导出到：\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))
