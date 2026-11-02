"""Validate and render a contact sheet for the Wuyou28 icon resources."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from xml.etree import ElementTree

from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication


ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / "resources"
ICONS = RESOURCES / "icons"
EXPECTED_ICO_SIZES = {16, 32, 48, 64, 128, 256}


def _ico_sizes(path: Path) -> set[int]:
    icon = QIcon(str(path))
    return {size.width() for size in icon.availableSizes() if size.width() == size.height()}


def _render_svg(path: Path, size: int) -> QImage:
    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        raise ValueError(f"invalid SVG: {path}")
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def validate() -> dict:
    manifest = json.loads((ICONS / "manifest.json").read_text(encoding="utf-8"))
    checks: dict[str, object] = {}
    for name in ("wuyou28.ico", "app_icon.ico"):
        sizes = _ico_sizes(RESOURCES / name)
        checks[name] = sorted(sizes)
        if not EXPECTED_ICO_SIZES.issubset(sizes):
            raise ValueError(f"{name} is missing ICO sizes: {EXPECTED_ICO_SIZES - sizes}")
    for name in ("startup_logo.png", "about_logo.png"):
        image = QImage(str(RESOURCES / name))
        if image.isNull() or not image.hasAlphaChannel():
            raise ValueError(f"{name} is missing or has no alpha channel")
        checks[name] = [image.width(), image.height()]
    svg_count = 0
    for group in ("navigation", "status", "actions"):
        for relative in manifest[group].values():
            path = ICONS / relative
            ElementTree.parse(path)
            _render_svg(path, 16)
            svg_count += 1
    checks["svg_count"] = svg_count
    return checks


def contact_sheet(output: Path) -> None:
    manifest = json.loads((ICONS / "manifest.json").read_text(encoding="utf-8"))
    canvas = QImage(1280, 1024, QImage.Format_ARGB32_Premultiplied)
    canvas.fill(QColor("#F7F9FC"))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)

    heading = QFont("Microsoft YaHei UI", 18, QFont.DemiBold)
    label = QFont("Microsoft YaHei UI", 10)
    small = QFont("Microsoft YaHei UI", 8)
    painter.setFont(heading)
    painter.setPen(QColor("#102A56"))
    painter.drawText(QRect(34, 22, 700, 36), Qt.AlignLeft | Qt.AlignVCenter, "无忧28 图标资源验收")

    brand = QImage(str(RESOURCES / "startup_logo.png"))
    x = 34
    for size in (128, 64, 48, 32, 16):
        box = QRect(x, 76, max(size, 44), 150)
        painter.fillRect(box, QColor("white"))
        painter.setPen(QColor("#DCE7FF"))
        painter.drawRoundedRect(box, 8, 8)
        target = QRect(x + (box.width() - size) // 2, 92, size, size)
        painter.drawImage(target, brand)
        painter.setFont(small)
        painter.setPen(QColor("#64748B"))
        painter.drawText(QRect(x, 194, box.width(), 22), Qt.AlignCenter, f"{size}px")
        x += box.width() + 14

    painter.setFont(label)
    painter.setPen(QColor("#102A56"))
    painter.drawText(QRect(530, 70, 300, 24), Qt.AlignLeft | Qt.AlignVCenter, "系统托盘")
    x = 530
    for state in ("running", "pause", "error"):
        icon = QIcon(str(ICONS / manifest["tray"][state]))
        box = QRect(x, 100, 112, 112)
        painter.fillRect(box, QColor("white"))
        painter.setPen(QColor("#DCE7FF"))
        painter.drawRoundedRect(box, 8, 8)
        painter.drawPixmap(x + 24, 112, icon.pixmap(QSize(64, 64)))
        painter.setPen(QColor("#64748B"))
        painter.drawText(QRect(x, 181, 112, 22), Qt.AlignCenter, state)
        x += 128

    sections = (("navigation", "左侧菜单"), ("status", "状态"), ("actions", "功能"))
    y = 260
    for group, title in sections:
        painter.setFont(label)
        painter.setPen(QColor("#102A56"))
        painter.drawText(QRect(34, y, 160, 28), Qt.AlignLeft | Qt.AlignVCenter, title)
        y += 34
        x = 34
        for display_name, relative in manifest[group].items():
            box = QRect(x, y, 126, 104)
            painter.fillRect(box, QColor("white"))
            painter.setPen(QColor("#E2E8F0"))
            painter.drawRoundedRect(box, 8, 8)
            image = _render_svg(ICONS / relative, 48)
            painter.drawImage(QRect(x + 39, y + 12, 48, 48), image)
            painter.setFont(small)
            painter.setPen(QColor("#334155"))
            painter.drawText(QRect(x + 4, y + 70, 118, 24), Qt.AlignCenter, display_name)
            x += 138
            if x + 126 > canvas.width() - 24:
                x = 34
                y += 116
        y += 128

    painter.end()
    output.parent.mkdir(parents=True, exist_ok=True)
    if not canvas.save(str(output), "PNG"):
        raise OSError(f"failed to write {output}")


def main() -> None:
    application = QApplication.instance() or QApplication(sys.argv)
    checks = validate()
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "icon_system_preview.png"
    contact_sheet(output)
    print(json.dumps(checks, ensure_ascii=False, sort_keys=True))
    print(output)
    application.quit()


if __name__ == "__main__":
    main()
