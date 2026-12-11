"""Icons: bundled artwork when available, crisp vector fallbacks otherwise."""

from __future__ import annotations

from functools import cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from screenwatcher.core.events import MonitorState
from screenwatcher.paths import resource_path

STATE_COLORS = {
    MonitorState.RUNNING: "#22c55e",
    MonitorState.PAUSED: "#f59e0b",
    MonitorState.WAITING: "#f59e0b",
    MonitorState.STARTING: "#38bdf8",
    MonitorState.STOPPING: "#38bdf8",
    MonitorState.STOPPED: "#8b93a3",
}


def _draw_logo(painter: QPainter, size: float) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0, QColor("#4f46e5"))
    gradient.setColorAt(1, QColor("#9333ea"))
    painter.setBrush(QBrush(gradient))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
    pen = QPen(QColor("white"), size * 0.07)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    eye = QPainterPath()
    eye.moveTo(size * 0.18, size * 0.5)
    eye.quadTo(size * 0.5, size * 0.18, size * 0.82, size * 0.5)
    eye.quadTo(size * 0.5, size * 0.82, size * 0.18, size * 0.5)
    painter.drawPath(eye)
    painter.setBrush(QColor("white"))
    painter.drawEllipse(QPointF(size * 0.5, size * 0.5), size * 0.09, size * 0.09)


@cache
def app_icon() -> QIcon:
    icon = QIcon()
    for name in ("icon.png", "icon_256.png"):
        path = resource_path(name)
        if path.exists():
            icon.addFile(str(path))
    if icon.isNull():
        for size in (16, 32, 64, 128, 256, 512):
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            _draw_logo(painter, size)
            painter.end()
            icon.addPixmap(pixmap)
    return icon


@cache
def tray_icon(state: MonitorState) -> QIcon:
    name = {
        MonitorState.RUNNING: "tray_running.png",
        MonitorState.PAUSED: "tray_paused.png",
        MonitorState.WAITING: "tray_paused.png",
    }.get(state, "tray_idle.png")
    path = resource_path(name)
    if path.exists():
        return QIcon(str(path))
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    _draw_logo(painter, size)
    painter.setPen(QPen(QColor("#0f1115"), 4))
    painter.setBrush(QColor(STATE_COLORS[state]))
    painter.drawEllipse(QPointF(size * 0.76, size * 0.76), size * 0.18, size * 0.18)
    painter.end()
    return QIcon(pixmap)


def nav_icon(kind: str, color: str) -> QIcon:
    """Minimal line icons for the sidebar, drawn at runtime so they follow the theme."""
    size = 40
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 3.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "dashboard":
        for x, y, w, h in ((6, 6, 12, 16), (22, 6, 12, 10), (22, 20, 12, 14), (6, 26, 12, 8)):
            p.drawRoundedRect(QRectF(x, y, w, h), 3, 3)
    elif kind == "keywords":
        path = QPainterPath()
        path.moveTo(6, 8)
        path.lineTo(20, 8)
        path.lineTo(34, 20)
        path.lineTo(20, 32)
        path.lineTo(6, 32)
        path.closeSubpath()
        p.drawPath(path)
        p.drawEllipse(QPointF(13, 20), 2.5, 2.5)
    elif kind == "monitor":
        for x1, y1, x2, y2 in (
            (6, 13, 6, 6),
            (6, 6, 13, 6),
            (27, 6, 34, 6),
            (34, 6, 34, 13),
            (6, 27, 6, 34),
            (6, 34, 13, 34),
            (27, 34, 34, 34),
            (34, 34, 34, 27),
        ):
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        p.drawEllipse(QPointF(20, 20), 5, 5)
    elif kind == "log":
        for y in (10, 20, 30):
            p.drawLine(QPointF(14, y), QPointF(34, y))
            p.drawPoint(QPointF(7, y))
    elif kind == "settings":
        p.drawEllipse(QPointF(20, 20), 5, 5)
        for i in range(8):
            from math import cos, pi, sin

            angle = i * pi / 4
            p.drawLine(
                QPointF(20 + 10 * cos(angle), 20 + 10 * sin(angle)),
                QPointF(20 + 15 * cos(angle), 20 + 15 * sin(angle)),
            )
        p.drawEllipse(QPointF(20, 20), 10, 10)
    p.end()
    return QIcon(pixmap)


def dot_pixmap(color: str, size: int = 10) -> QPixmap:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(QRectF(0, 0, size, size))
    painter.end()
    return pixmap
