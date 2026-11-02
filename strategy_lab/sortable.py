"""Shared, view-only sorting support for Strategy Lab tables.

The controller deliberately operates only on ``QTableWidget`` items.  It does
not call adapters, recompute statistics, or write storage.  Pages rebuild their
normal rows and then ask the controller to reapply the user's current sort.
"""

from __future__ import annotations

from datetime import datetime
import re
from typing import Iterable

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QTableWidget, QTableWidgetItem


SORT_VALUE_ROLE = int(Qt.ItemDataRole.UserRole) + 101
STABLE_INDEX_ROLE = int(Qt.ItemDataRole.UserRole) + 102
IDENTITY_ROLE = int(Qt.ItemDataRole.UserRole) + 103

NULL_TEXT = frozenset(
    {
        "",
        "-",
        "—",
        "null",
        "none",
        "nan",
        "n/a",
        "样本不足",
        "数据不完整",
        "无数据",
    }
)
_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
_PERIOD = re.compile(r"^最近\s*(\d+)\s*期$")


def _normalise(value: object) -> tuple[int, object] | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, float(value))

    text = str(value).strip()
    if text.casefold() in NULL_TEXT:
        return None
    compact = text.replace(",", "")
    if compact.endswith("%"):
        compact = compact[:-1].strip()
    if _NUMBER.fullmatch(compact):
        return (0, float(compact))
    period = _PERIOD.fullmatch(text)
    if period:
        return (0, float(period.group(1)))

    iso_text = text.rstrip("Z").replace("T", " ")
    try:
        return (1, datetime.fromisoformat(iso_text).timestamp())
    except ValueError:
        pass
    try:
        parsed_time = datetime.strptime(text, "%H:%M")
        return (1, parsed_time.hour * 60 + parsed_time.minute)
    except ValueError:
        return (2, text.casefold())


def set_sort_value(
    item: QTableWidgetItem,
    value: object,
    *,
    identity: object | None = None,
) -> QTableWidgetItem:
    """Attach a raw sort value while keeping the item's display text intact."""

    item.setData(SORT_VALUE_ROLE, value)
    if identity is not None:
        item.setData(IDENTITY_ROLE, str(identity))
    return item


class SortableTableItem(QTableWidgetItem):
    """A numeric/date-aware item with null-last and deterministic comparison."""

    def __init__(
        self,
        source: QTableWidgetItem,
        *,
        stable_index: int,
    ) -> None:
        # PySide6 does not expose QTableWidgetItem's C++ copy constructor as
        # QTableWidgetItem(source). Build a valid item, then preserve its Qt
        # roles and flags before adding the sorting metadata.
        super().__init__(source.text(), source.type())
        self.setFlags(source.flags())
        roles = tuple(range(15)) + (
            int(Qt.ItemDataRole.UserRole),
            SORT_VALUE_ROLE,
            STABLE_INDEX_ROLE,
            IDENTITY_ROLE,
        )
        for role in roles:
            value = source.data(role)
            if value is not None:
                self.setData(role, value)
        if source.data(SORT_VALUE_ROLE) is None:
            self.setData(SORT_VALUE_ROLE, source.text())
        self.setData(STABLE_INDEX_ROLE, int(stable_index))

    def __lt__(self, other: QTableWidgetItem) -> bool:
        table = self.tableWidget()
        order = (
            table.horizontalHeader().sortIndicatorOrder()
            if table is not None
            else Qt.SortOrder.AscendingOrder
        )
        left = _normalise(self.data(SORT_VALUE_ROLE))
        right_value = other.data(SORT_VALUE_ROLE)
        right = _normalise(other.text() if right_value is None else right_value)

        if (left is None) != (right is None):
            if order == Qt.SortOrder.DescendingOrder:
                return left is None
            return left is not None

        left_index = int(self.data(STABLE_INDEX_ROLE) or 0)
        right_index = int(other.data(STABLE_INDEX_ROLE) or 0)
        if left is None and right is None:
            return left_index > right_index if order == Qt.SortOrder.DescendingOrder else left_index < right_index
        if left == right:
            return left_index > right_index if order == Qt.SortOrder.DescendingOrder else left_index < right_index
        return left < right


class SortableTableController(QObject):
    """Own sorting state and reapply it after a table refresh."""

    def __init__(
        self,
        table: QTableWidget,
        columns: Iterable[int],
        *,
        identity_column: int = 0,
        check_state_columns: Iterable[int] = (),
    ) -> None:
        super().__init__(table)
        self.table = table
        self.columns = tuple(dict.fromkeys(int(column) for column in columns))
        self.identity_column = int(identity_column)
        self.check_state_columns = tuple(int(column) for column in check_state_columns)
        self.sort_column: int | None = None
        self.sort_order = Qt.SortOrder.DescendingOrder
        self._refreshing = False
        self._selected_identities: tuple[str, ...] = ()
        self._check_states: dict[tuple[str, int], Qt.CheckState] = {}

        # Strategy Lab tables use full-row selection. Suppress Qt's separate
        # current-cell focus rectangle so a click does not leave a boxed cell
        # inside the selected row.
        table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        table.setSortingEnabled(False)
        header = table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(False)
        header.setMinimumSectionSize(max(72, header.minimumSectionSize()))
        header.setDefaultSectionSize(max(88, header.defaultSectionSize()))
        header.setStyleSheet("QHeaderView::section{padding-left:8px;padding-right:24px;}")
        header.setAccessibleName("可排序表头")
        header.sectionClicked.connect(self._header_clicked)
        table.itemSelectionChanged.connect(self._remember_selection)

    def _identity(self, row: int) -> str:
        item = self.table.item(row, self.identity_column)
        if item is not None:
            explicit = item.data(IDENTITY_ROLE)
            return str(explicit if explicit is not None else item.text())
        for column in range(self.table.columnCount()):
            candidate = self.table.item(row, column)
            if candidate is not None and candidate.text().strip():
                return candidate.text()
        return ""

    def _remember_selection(self) -> None:
        if self._refreshing:
            return
        selected = sorted({index.row() for index in self.table.selectionModel().selectedRows()})
        self._selected_identities = tuple(
            identity for identity in (self._identity(row) for row in selected) if identity
        )

    def begin_refresh(self) -> None:
        """Capture selection/check state before the page replaces its rows."""

        if self._refreshing:
            return
        self._remember_selection()
        self._check_states = {}
        for row in range(self.table.rowCount()):
            identity = self._identity(row)
            if not identity:
                continue
            for column in self.check_state_columns:
                item = self.table.item(row, column)
                if item is not None:
                    self._check_states[(identity, column)] = item.checkState()
        self._refreshing = True
        self.table.setSortingEnabled(False)

    def complete_refresh(self) -> None:
        """Convert sortable cells, reapply sorting, and restore selection."""

        for row in range(self.table.rowCount()):
            for column in self.columns:
                item = self.table.item(row, column)
                if item is None:
                    continue
                if isinstance(item, SortableTableItem):
                    item.setData(STABLE_INDEX_ROLE, row)
                    continue
                self.table.setItem(
                    row,
                    column,
                    SortableTableItem(item, stable_index=row),
                )

        if self.sort_column is not None:
            header = self.table.horizontalHeader()
            header.setSortIndicator(self.sort_column, self.sort_order)
            header.setSortIndicatorShown(True)
            self.table.sortItems(self.sort_column, self.sort_order)

        selected = set(self._selected_identities)
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            identity = self._identity(row)
            for column in self.check_state_columns:
                state = self._check_states.get((identity, column))
                item = self.table.item(row, column)
                if state is not None and item is not None:
                    item.setCheckState(state)
            if identity in selected:
                self.table.selectRow(row)
        self._refreshing = False

    def _header_clicked(self, column: int) -> None:
        if column not in self.columns:
            return
        if self.sort_column == column:
            self.sort_order = (
                Qt.SortOrder.AscendingOrder
                if self.sort_order == Qt.SortOrder.DescendingOrder
                else Qt.SortOrder.DescendingOrder
            )
        else:
            self.sort_column = column
            self.sort_order = Qt.SortOrder.DescendingOrder
        header = self.table.horizontalHeader()
        header.setSortIndicator(column, self.sort_order)
        header.setSortIndicatorShown(True)
        self.table.sortItems(column, self.sort_order)


def configure_sortable_table(
    table: QTableWidget,
    columns: Iterable[int],
    *,
    identity_column: int = 0,
    check_state_columns: Iterable[int] = (),
) -> SortableTableController:
    controller = SortableTableController(
        table,
        columns,
        identity_column=identity_column,
        check_state_columns=check_state_columns,
    )
    table._strategy_lab_sort_controller = controller  # type: ignore[attr-defined]
    return controller
