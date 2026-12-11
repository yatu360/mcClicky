"""Full-screen region selection overlay and on-screen markers.

One translucent overlay is shown per screen (macOS cannot span a window across
displays). The user drags a rectangle, can redraw it, and confirms with Enter
or a double-click; Esc cancels. The result is converted from Qt logical
coordinates to desktop coordinates using the screen it was drawn on, which
handles Retina, Windows DPI scaling, mixed-DPI setups and negative
coordinates.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QScreen,
)
from PySide6.QtWidgets import QWidget

from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.ui.screens import (
    desktop_point_to_logical,
    desktop_rect_to_logical,
    logical_rect_to_desktop,
)

ACCENT = QColor("#7c5cff")
MIN_SIZE = 8


class _Overlay(QWidget):
    selected = Signal(QRect, QScreen)  # global logical rect
    cancelled = Signal()

    def __init__(self, screen: QScreen, initial: QRect | None) -> None:
        super().__init__(None)
        self._screen = screen
        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())
        self._origin: QPoint | None = None
        self._selection = QRect()
        if initial is not None and screen.geometry().intersects(initial):
            self._selection = initial.translated(-screen.geometry().topLeft()).intersected(self.rect())
        self._cursor = QPoint()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.activateWindow()
        self.raise_()
        self.setFocus()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._selection = QRect(self._origin, self._origin)
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._cursor = event.position().toPoint()
        if self._origin is not None:
            self._selection = QRect(self._origin, self._cursor).normalized()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._origin = None
        self.update()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._confirm()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._confirm()

    def _confirm(self) -> None:
        if self._selection.width() >= MIN_SIZE and self._selection.height() >= MIN_SIZE:
            self.selected.emit(self._selection.translated(self._screen.geometry().topLeft()), self._screen)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(8, 10, 18, 110))
        sel = self._selection
        if not sel.isEmpty():
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(sel, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.fillRect(sel, QColor(124, 92, 255, 18))
            painter.setPen(QPen(ACCENT, 2))
            painter.drawRect(sel.adjusted(0, 0, -1, -1))
            desktop = logical_rect_to_desktop(sel.translated(self._screen.geometry().topLeft()), self._screen)
            text = f"{desktop.width:.0f} × {desktop.height:.0f}  at ({desktop.x:.0f}, {desktop.y:.0f})"
            painter.setFont(QFont(self.font().family(), 12, QFont.Weight.DemiBold))
            metrics = painter.fontMetrics()
            box = metrics.boundingRect(text).adjusted(-8, -5, 8, 5)
            box.moveTopLeft(QPoint(sel.left(), max(0, sel.top() - box.height() - 6)))
            painter.fillRect(box, QColor(20, 22, 30, 230))
            painter.setPen(QColor("white"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        hint = "Drag to select the area to monitor  ·  Enter or double-click to confirm  ·  Esc to cancel"
        painter.setFont(QFont(self.font().family(), 13, QFont.Weight.DemiBold))
        metrics = painter.fontMetrics()
        box = metrics.boundingRect(hint).adjusted(-14, -8, 14, 8)
        box.moveCenter(QPoint(self.width() // 2, 40))
        painter.fillRect(box, QColor(20, 22, 30, 235))
        painter.setPen(QColor("white"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, hint)


class RegionSelector(QObject):
    """Shows overlays on every screen and reports the chosen rectangle in desktop coordinates."""

    finished = Signal(object)  # Rect | None

    def __init__(self, initial: Rect | None = None) -> None:
        super().__init__()
        self._overlays: list[_Overlay] = []
        self._initial = desktop_rect_to_logical(initial) if initial is not None else None
        self._done = False

    def start(self) -> None:
        for screen in QGuiApplication.screens():
            overlay = _Overlay(screen, self._initial)
            overlay.selected.connect(self._on_selected)
            overlay.cancelled.connect(lambda: self._finish(None))
            self._overlays.append(overlay)
            overlay.show()
        cursor_screen = QGuiApplication.screenAt(QGuiApplication.primaryScreen().geometry().center())
        for overlay in self._overlays:
            if overlay._screen is cursor_screen:
                overlay.activateWindow()

    def _on_selected(self, rect: QRect, screen: QScreen) -> None:
        self._finish(logical_rect_to_desktop(rect, screen).to_int())

    def _finish(self, result: Rect | None) -> None:
        if self._done:
            return
        self._done = True
        for overlay in self._overlays:
            overlay.close()
        self._overlays.clear()
        self.finished.emit(result)


class ScreenMarker(QWidget):
    """A click-through overlay that briefly highlights a point or rectangle on screen."""

    def __init__(
        self, *, point: Point | None = None, rect: Rect | None = None, duration_ms: int = 1800
    ) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._is_point = point is not None
        if point is not None:
            center = desktop_point_to_logical(point)
            self.setGeometry(QRect(center.x() - 30, center.y() - 30, 60, 60))
        elif rect is not None:
            self.setGeometry(desktop_rect_to_logical(rect).adjusted(-3, -3, 3, 3))
        QTimer.singleShot(duration_ms, self.close)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._is_point:
            c = self.rect().center()
            painter.setPen(QPen(QColor("#ef4444"), 3))
            painter.drawEllipse(c, 18, 18)
            painter.setPen(QPen(QColor("#ef4444"), 2))
            painter.drawLine(c.x() - 28, c.y(), c.x() - 8, c.y())
            painter.drawLine(c.x() + 8, c.y(), c.x() + 28, c.y())
            painter.drawLine(c.x(), c.y() - 28, c.x(), c.y() - 8)
            painter.drawLine(c.x(), c.y() + 8, c.x(), c.y() + 28)
            painter.setBrush(QColor("#ef4444"))
            painter.drawEllipse(c, 3, 3)
        else:
            painter.setPen(QPen(ACCENT, 3, Qt.PenStyle.DashLine))
            painter.drawRect(self.rect().adjusted(2, 2, -2, -2))
