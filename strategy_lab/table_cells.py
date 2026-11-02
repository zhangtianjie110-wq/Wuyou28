"""Shared table-cell containers for consistent Strategy Lab alignment."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget


class CenteredCellButton(QPushButton):
    """Table action whose text is painted on the exact cell center.

    Native borderless QPushButton painting keeps platform-specific content
    margins and baseline offsets.  Those offsets are visible beside centered
    QTableWidgetItem text, so table actions use the same geometric center as
    the surrounding cells instead.
    """

    def __init__(
        self,
        text: str,
        parent: QWidget | None = None,
        *,
        color: str = "#1769C2",
    ) -> None:
        super().__init__(text, parent)
        self._action_color = QColor(color)
        self.setFlat(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(max(28, self.fontMetrics().horizontalAdvance(self.text()) + 16), 28)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        background = self.rect().adjusted(2, 4, -2, -4)
        if self.isDown():
            painter.setBrush(QColor("#DCEEFF"))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(background, 4, 4)
        elif self.underMouse():
            painter.setBrush(QColor("#EEF6FF"))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(background, 4, 4)
        color = self._action_color if self.isEnabled() else QColor("#A0AAB8")
        painter.setFont(self.font())
        painter.setPen(color)
        painter.drawText(self.rect(), Qt.AlignCenter | Qt.TextSingleLine, self.text())
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(color, 1, Qt.DotLine))
            painter.drawRoundedRect(self.rect().adjusted(3, 3, -3, -3), 4, 4)


def table_action_button(
    text: str,
    *,
    object_name: str = "",
    color: str = "#1769C2",
) -> CenteredCellButton:
    button = CenteredCellButton(text, color=color)
    if object_name:
        button.setObjectName(object_name)
    return button


def centered_cell(
    widgets: Iterable[QWidget],
    *,
    margins: tuple[int, int, int, int] = (4, 2, 4, 2),
    spacing: int = 4,
    object_name: str = "",
) -> QWidget:
    """Wrap table controls in one horizontally and vertically centered cell."""

    host = QWidget()
    if object_name:
        host.setObjectName(object_name)
    layout = QHBoxLayout(host)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    layout.addStretch(1)
    for widget in widgets:
        layout.addWidget(widget, 0, Qt.AlignVCenter)
    layout.addStretch(1)
    return host


__all__ = ["CenteredCellButton", "centered_cell", "table_action_button"]
