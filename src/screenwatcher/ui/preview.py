"""Live preview of the monitored area with OCR boxes, matches and click points."""

from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from screenwatcher.core.automation import click_point
from screenwatcher.core.coordinates import Point
from screenwatcher.core.monitor import PreviewSnapshot
from screenwatcher.models.keyword import KeywordRule
from screenwatcher.ui.themes import current_palette


class PreviewWidget(QWidget):
    hovered = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(QSize(360, 220))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._snapshot: PreviewSnapshot | None = None
        self._rules: dict[str, KeywordRule] = {}
        self._image: QImage | None = None
        self._image_key: tuple[int, int, int] | None = None
        self.show_boxes = True
        self.show_matches = True
        self.show_roi = False
        self.placeholder = "No preview yet — start monitoring or click “Test OCR now”."
        self.highlight_index = -1

    def set_snapshot(self, snapshot: PreviewSnapshot | None, rules: dict[str, KeywordRule]) -> None:
        self._snapshot = snapshot
        self._rules = rules
        self._image_key = None
        self.update()

    @property
    def snapshot(self) -> PreviewSnapshot | None:
        return self._snapshot

    # ------------------------------------------------------------------ geometry
    def _layout(self) -> tuple[QRectF, float] | None:
        snap = self._snapshot
        if snap is None:
            return None
        height, width = snap.frame.image.shape[:2]
        area = self.rect().adjusted(6, 6, -6, -6)
        scale = min(area.width() / width, area.height() / height)
        shown_w, shown_h = width * scale, height * scale
        x = area.x() + (area.width() - shown_w) / 2
        y = area.y() + (area.height() - shown_h) / 2
        return QRectF(x, y, shown_w, shown_h), scale

    def _render_image(self, target: QRectF) -> QImage | None:
        snap = self._snapshot
        if snap is None:
            return None
        dpr = self.devicePixelRatioF()
        w = max(1, int(target.width() * dpr))
        h = max(1, int(target.height() * dpr))
        key = (id(snap.frame), w, h)
        if key == self._image_key and self._image is not None:
            return self._image
        src = snap.frame.image
        resized = cv2.resize(
            src, (w, h), interpolation=cv2.INTER_AREA if w < src.shape[1] else cv2.INTER_LINEAR
        )
        resized = np.ascontiguousarray(resized)
        image = QImage(resized.data, w, h, resized.strides[0], QImage.Format.Format_RGB32).copy()
        image.setDevicePixelRatio(dpr)
        self._image = image
        self._image_key = key
        return image

    # ------------------------------------------------------------------ painting
    def paintEvent(self, event: QPaintEvent) -> None:
        palette = current_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(palette.surface_alt))
        layout = self._layout()
        if layout is None:
            painter.setPen(QColor(palette.muted))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.placeholder
            )
            return
        target, scale = layout
        image = self._render_image(target)
        if image is not None:
            painter.drawImage(target.topLeft(), image)
        snap = self._snapshot
        assert snap is not None

        def to_widget(x: float, y: float) -> QPointF:
            return QPointF(target.x() + x * scale, target.y() + y * scale)

        if self.show_boxes:
            painter.setPen(QPen(QColor(56, 189, 248, 150), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for word in snap.words:
                b = word.box
                painter.drawRect(QRectF(to_widget(b.x, b.y), to_widget(b.right, b.bottom)))
        if self.show_roi and snap.roi is not None:
            painter.setPen(QPen(QColor("#f59e0b"), 1.5, Qt.PenStyle.DashLine))
            r = snap.roi
            painter.drawRect(QRectF(to_widget(r.x, r.y), to_widget(r.right, r.bottom)))
        if self.show_matches:
            font = QFont(self.font())
            font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
            font.setBold(True)
            painter.setFont(font)
            geometry = snap.frame.geometry
            for index, detection in enumerate(snap.detections):
                color = QColor("#ef4444") if index == self.highlight_index else QColor("#22c55e")
                b = detection.frame_box
                rect = QRectF(to_widget(b.x, b.y), to_widget(b.right, b.bottom)).adjusted(-2, -2, 2, 2)
                painter.setPen(QPen(color, 2.5))
                fill = QColor(color)
                fill.setAlpha(40)
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, 3, 3)
                rule = self._rules.get(detection.rule_id)
                point = click_point(detection, rule) if rule else detection.center
                px = geometry.to_pixels(point)
                c = to_widget(px.x, px.y)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#ef4444"), 2))
                painter.drawLine(QPointF(c.x() - 7, c.y()), QPointF(c.x() + 7, c.y()))
                painter.drawLine(QPointF(c.x(), c.y() - 7), QPointF(c.x(), c.y() + 7))
                caption = f"{detection.rule_name} · {detection.confidence:.0f}%"
                metrics = painter.fontMetrics()
                box = QRectF(metrics.boundingRect(caption)).adjusted(-5, -3, 5, 3)
                box.moveBottomLeft(QPointF(rect.left(), rect.top() - 2))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(box, 3, 3)
                painter.setPen(QColor("white"))
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, caption)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        layout = self._layout()
        snap = self._snapshot
        if layout is None or snap is None:
            return
        target, scale = layout
        pos = event.position()
        if not target.contains(pos):
            self.hovered.emit("")
            return
        px = Point((pos.x() - target.x()) / scale, (pos.y() - target.y()) / scale)
        desktop = snap.frame.geometry.to_desktop(px)
        self.hovered.emit(
            f"Desktop ({desktop.x:.0f}, {desktop.y:.0f}) · frame pixel ({px.x:.0f}, {px.y:.0f})"
        )

    def leaveEvent(self, event) -> None:
        self.hovered.emit("")
        super().leaveEvent(event)
