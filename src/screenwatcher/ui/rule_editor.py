"""Dialog for creating and editing a keyword rule, plus template capture."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
from pydantic import ValidationError
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screenwatcher.core.coordinates import Rect
from screenwatcher.core.matching import RuleMatcher, group_lines
from screenwatcher.core.monitor import PreviewSnapshot
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.keyword import ClickType, KeywordRule, MatchMode, TriggerMode
from screenwatcher.ocr.template_matching import save_template
from screenwatcher.paths import data_dir
from screenwatcher.services.configuration import format_validation_error
from screenwatcher.ui.widgets import button, label

TRIGGER_HELP = {
    TriggerMode.ONCE_PER_APPEARANCE: "Click once, then wait until the keyword disappears before clicking again.",
    TriggerMode.CONTINUOUS: "Keep clicking while the keyword is visible, at most once per cooldown.",
    TriggerMode.ONCE_PER_SESSION: "Click once, then ignore this rule until monitoring is restarted.",
    TriggerMode.DETECTION_ONLY: "Log detections without clicking.",
}


def bgra_to_qimage(image: np.ndarray) -> QImage:
    """Wrap a BGRA array as a QImage (copied, so the array may be released)."""
    data = np.ascontiguousarray(image)
    height, width = data.shape[:2]
    if data.ndim == 2:
        qimage = QImage(data.data, width, height, data.strides[0], QImage.Format.Format_Grayscale8)
    else:
        qimage = QImage(data.data, width, height, data.strides[0], QImage.Format.Format_RGB32)
    return qimage.copy()


class _CropCanvas(QWidget):
    def __init__(self, pixmap: QPixmap) -> None:
        super().__init__()
        self._pixmap = pixmap
        self._origin: QPoint | None = None
        self.selection = QRect()
        self.setMinimumSize(pixmap.size())
        self.setCursor(Qt.CursorShape.CrossCursor)

    def sizeHint(self) -> QSize:
        return self._pixmap.size()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._origin = event.position().toPoint()
        self.selection = QRect(self._origin, self._origin)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is not None:
            self.selection = QRect(self._origin, event.position().toPoint()).normalized()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._origin = None

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)
        if not self.selection.isEmpty():
            painter.fillRect(self.rect(), QColor(0, 0, 0, 90))
            painter.drawPixmap(self.selection, self._pixmap, self.selection)
            painter.setPen(QPen(QColor("#7c5cff"), 2))
            painter.drawRect(self.selection)


class TemplateCropDialog(QDialog):
    """Lets the user drag a rectangle on a captured frame to use as a template image."""

    def __init__(self, snapshot: PreviewSnapshot, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Capture template from preview")
        self._image = snapshot.frame.image
        self._scale_reference = snapshot.frame.scale
        height, width = self._image.shape[:2]
        self._display_scale = min(1.0, 1100 / width, 700 / height)
        shown = cv2.resize(
            np.ascontiguousarray(self._image),
            (max(1, int(width * self._display_scale)), max(1, int(height * self._display_scale))),
            interpolation=cv2.INTER_AREA,
        )
        self.canvas = _CropCanvas(QPixmap.fromImage(bgra_to_qimage(shown)))
        layout = QVBoxLayout(self)
        layout.addWidget(label("Drag a rectangle around the element to match.", "muted"))
        layout.addWidget(self.canvas)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def crop(self) -> tuple[np.ndarray, float] | None:
        sel = self.canvas.selection
        if sel.width() < 4 or sel.height() < 4:
            return None
        s = self._display_scale
        x0, y0 = int(sel.x() / s), int(sel.y() / s)
        x1, y1 = int((sel.x() + sel.width()) / s), int((sel.y() + sel.height()) / s)
        crop = self._image[y0:y1, x0:x1]
        if crop.size == 0:
            return None
        return cv2.cvtColor(np.ascontiguousarray(crop), cv2.COLOR_BGRA2BGR), self._scale_reference


class RuleEditorDialog(QDialog):
    def __init__(
        self,
        rule: KeywordRule | None,
        *,
        default_cooldown_ms: int,
        snapshot_provider: Callable[[], PreviewSnapshot | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit keyword rule" if rule else "Add keyword rule")
        self.setMinimumWidth(560)
        self._original = rule
        self._snapshot_provider = snapshot_provider
        self._reference_scale: float | None = rule.template_reference_scale if rule else None
        self.result_rule: KeywordRule | None = None
        rule_id = rule.id if rule else uuid.uuid4().hex
        self._rule_id = rule_id

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # -- matching --------------------------------------------------------------
        match_box = QGroupBox("What to look for")
        form = QFormLayout(match_box)
        self.name = QLineEdit(rule.name if rule else "")
        self.name.setPlaceholderText("Optional display name")
        self.pattern = QLineEdit(rule.pattern if rule else "")
        self.pattern.setPlaceholderText("Keyword or phrase, e.g. Accept all cookies")
        self.mode = QComboBox()
        for mode in MatchMode:
            self.mode.addItem(mode.label, mode)
        self.mode.setCurrentIndex(list(MatchMode).index(rule.match_mode if rule else MatchMode.CONTAINS))
        self.case = QCheckBox("Case sensitive")
        self.case.setChecked(rule.case_sensitive if rule else False)
        self.punct = QCheckBox("Ignore punctuation around words")
        self.punct.setChecked(rule.ignore_punctuation if rule else True)
        self.fuzzy = QCheckBox("Fuzzy matching (tolerate OCR errors)")
        self.fuzzy.setChecked(rule.fuzzy if rule else False)
        self.fuzzy_threshold = QDoubleSpinBox()
        self.fuzzy_threshold.setRange(0.5, 1.0)
        self.fuzzy_threshold.setSingleStep(0.05)
        self.fuzzy_threshold.setValue(rule.fuzzy_threshold if rule else 0.8)
        self.conf_override = QCheckBox("Override minimum OCR confidence")
        self.conf = QSpinBox()
        self.conf.setRange(0, 100)
        self.conf.setSuffix(" %")
        self.conf.setValue(int(rule.min_confidence) if rule and rule.min_confidence is not None else 50)
        self.conf_override.setChecked(bool(rule and rule.min_confidence is not None))
        self.enabled = QCheckBox("Rule enabled")
        self.enabled.setChecked(rule.enabled if rule else True)

        template_row = QHBoxLayout()
        self.template_path = QLineEdit(rule.template_path or "" if rule else "")
        self.template_path.setPlaceholderText("Image of the element to find")
        browse = button("Browse…")
        browse.clicked.connect(self._browse_template)
        capture = button("Capture from preview…")
        capture.clicked.connect(self._capture_template)
        template_row.addWidget(self.template_path, 1)
        template_row.addWidget(browse)
        template_row.addWidget(capture)
        self.template_widget = QWidget()
        self.template_widget.setLayout(template_row)
        template_row.setContentsMargins(0, 0, 0, 0)
        self.template_threshold = QDoubleSpinBox()
        self.template_threshold.setRange(0.3, 1.0)
        self.template_threshold.setSingleStep(0.05)
        self.template_threshold.setValue(rule.template_threshold if rule else 0.85)
        self.template_multi = QCheckBox("Search several scales (slower)")
        self.template_multi.setChecked(rule.template_multi_scale if rule else False)

        form.addRow("Name", self.name)
        form.addRow("Pattern", self.pattern)
        form.addRow("Match mode", self.mode)
        form.addRow("", self.case)
        form.addRow("", self.punct)
        fuzzy_row = QHBoxLayout()
        fuzzy_row.addWidget(self.fuzzy)
        fuzzy_row.addWidget(label("threshold", "muted"))
        fuzzy_row.addWidget(self.fuzzy_threshold)
        fuzzy_row.addStretch(1)
        form.addRow("", fuzzy_row)
        conf_row = QHBoxLayout()
        conf_row.addWidget(self.conf_override)
        conf_row.addWidget(self.conf)
        conf_row.addStretch(1)
        form.addRow("", conf_row)
        form.addRow("Template", self.template_widget)
        form.addRow("Match threshold", self.template_threshold)
        form.addRow("", self.template_multi)
        form.addRow("", self.enabled)
        self._form = form
        layout.addWidget(match_box)

        # -- action ----------------------------------------------------------------
        action_box = QGroupBox("What to do")
        action_form = QFormLayout(action_box)
        self.trigger = QComboBox()
        for trigger in TriggerMode:
            self.trigger.addItem(trigger.label, trigger)
        self.trigger.setCurrentIndex(
            list(TriggerMode).index(rule.trigger if rule else TriggerMode.ONCE_PER_APPEARANCE)
        )
        self.trigger_help = label("", "muted", wrap=True)
        self.click_type = QComboBox()
        for click in ClickType:
            self.click_type.addItem(click.label, click)
        action = rule.action if rule else None
        self.click_type.setCurrentIndex(
            list(ClickType).index(action.click_type if action else ClickType.LEFT)
        )
        self.offset_x = QSpinBox()
        self.offset_y = QSpinBox()
        for spin in (self.offset_x, self.offset_y):
            spin.setRange(-5000, 5000)
            spin.setSuffix(" px")
        self.offset_x.setValue(action.offset_x if action else 0)
        self.offset_y.setValue(action.offset_y if action else 0)
        offsets = QHBoxLayout()
        offsets.addWidget(label("X"))
        offsets.addWidget(self.offset_x)
        offsets.addWidget(label("Y"))
        offsets.addWidget(self.offset_y)
        offsets.addStretch(1)
        self.delay = QSpinBox()
        self.delay.setRange(0, 60_000)
        self.delay.setSuffix(" ms")
        self.delay.setValue(action.delay_ms if action else 0)
        self.cooldown = QSpinBox()
        self.cooldown.setRange(50, 3_600_000)
        self.cooldown.setSingleStep(250)
        self.cooldown.setSuffix(" ms")
        self.cooldown.setValue(action.cooldown_ms if action else default_cooldown_ms)
        self.restore = QCheckBox("Move the mouse back after clicking")
        self.restore.setChecked(action.restore_mouse if action else True)
        action_form.addRow("Trigger", self.trigger)
        action_form.addRow("", self.trigger_help)
        action_form.addRow("Click", self.click_type)
        action_form.addRow("Offset", offsets)
        action_form.addRow("Delay before click", self.delay)
        action_form.addRow("Cooldown after click", self.cooldown)
        action_form.addRow("", self.restore)
        layout.addWidget(action_box)

        # -- test ------------------------------------------------------------------
        test_box = QGroupBox("Test")
        test_layout = QVBoxLayout(test_box)
        self.sample = QLineEdit()
        self.sample.setPlaceholderText("Type sample on-screen text to test the pattern…")
        self.test_result = label("", "muted", wrap=True)
        test_layout.addWidget(self.sample)
        test_layout.addWidget(self.test_result)
        layout.addWidget(test_box)

        self.error = label("", wrap=True)
        self.error.setStyleSheet("color: #ef4444;")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        for signal in (
            self.mode.currentIndexChanged,
            self.fuzzy.toggled,
            self.conf_override.toggled,
            self.trigger.currentIndexChanged,
        ):
            signal.connect(self._sync)
        for signal in (
            self.pattern.textChanged,
            self.sample.textChanged,
            self.case.toggled,
            self.punct.toggled,
            self.fuzzy.toggled,
            self.fuzzy_threshold.valueChanged,
            self.mode.currentIndexChanged,
        ):
            signal.connect(self._run_test)
        self._sync()

    # ------------------------------------------------------------------ helpers
    def _sync(self) -> None:
        mode: MatchMode = self.mode.currentData()
        is_template = mode is MatchMode.TEMPLATE
        is_text = not is_template
        for widget in (self.case, self.punct, self.conf_override, self.conf):
            widget.setEnabled(is_text)
        self.punct.setEnabled(mode in (MatchMode.EXACT, MatchMode.CONTAINS))
        self.fuzzy.setEnabled(mode in (MatchMode.EXACT, MatchMode.CONTAINS))
        self.fuzzy_threshold.setEnabled(self.fuzzy.isEnabled() and self.fuzzy.isChecked())
        self.conf.setEnabled(is_text and self.conf_override.isChecked())
        for widget in (self.template_widget, self.template_threshold, self.template_multi):
            widget.setVisible(is_template)
            lbl = self._form.labelForField(widget)
            if lbl is not None:
                lbl.setVisible(is_template)
        if is_template and not self.pattern.text().strip():
            self.pattern.setText("template")
        self.pattern.setPlaceholderText(
            "Label for this template" if is_template else "Keyword or phrase, e.g. Accept all cookies"
        )
        self.trigger_help.setText(TRIGGER_HELP[self.trigger.currentData()])
        self._run_test()

    def _browse_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose template image", "", "Images (*.png *.jpg *.jpeg *.bmp)"
        )
        if path:
            self.template_path.setText(path)
            self._reference_scale = None

    def _capture_template(self) -> None:
        snapshot = self._snapshot_provider() if self._snapshot_provider else None
        if snapshot is None:
            QMessageBox.information(
                self,
                "No preview available",
                "Open Monitoring Area and click “Test OCR now” (or start monitoring) to capture a frame first.",
            )
            return
        dialog = TemplateCropDialog(snapshot, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        result = dialog.crop()
        if result is None:
            return
        crop, scale = result
        path = data_dir() / "templates" / f"{self._rule_id}.png"
        save_template(crop, path)
        self.template_path.setText(str(path))
        self._reference_scale = scale

    def _build(self) -> KeywordRule:
        mode: MatchMode = self.mode.currentData()
        action = {
            "click_type": self.click_type.currentData(),
            "offset_x": self.offset_x.value(),
            "offset_y": self.offset_y.value(),
            "delay_ms": self.delay.value(),
            "cooldown_ms": self.cooldown.value(),
            "restore_mouse": self.restore.isChecked(),
        }
        data = {
            "id": self._rule_id,
            "name": self.name.text().strip(),
            "pattern": self.pattern.text(),
            "match_mode": mode,
            "case_sensitive": self.case.isChecked(),
            "ignore_punctuation": self.punct.isChecked(),
            "fuzzy": self.fuzzy.isChecked() and self.fuzzy.isEnabled(),
            "fuzzy_threshold": self.fuzzy_threshold.value(),
            "min_confidence": float(self.conf.value()) if self.conf_override.isChecked() else None,
            "enabled": self.enabled.isChecked(),
            "priority": self._original.priority if self._original else 10_000,
            "trigger": self.trigger.currentData(),
            "action": action,
            "template_path": self.template_path.text().strip() or None,
            "template_threshold": self.template_threshold.value(),
            "template_reference_scale": self._reference_scale,
            "template_multi_scale": self.template_multi.isChecked(),
        }
        return KeywordRule.model_validate(data)

    def _run_test(self) -> None:
        sample = self.sample.text()
        if not sample.strip():
            self.test_result.setText("")
            return
        if self.mode.currentData() is MatchMode.TEMPLATE:
            self.test_result.setText("Template rules are tested against the live preview.")
            return
        try:
            rule = self._build()
        except ValidationError as exc:
            self.test_result.setText(f"✗ {format_validation_error(exc)}")
            return
        words = []
        x = 0.0
        for token in sample.split():
            width = 10.0 * len(token)
            words.append(OcrWord(token, 100.0, Rect(x, 0, width, 20)))
            x += width + 10
        matches = RuleMatcher(rule, 0).find(group_lines(words))
        if matches:
            found = ", ".join(
                f"'{m.matched_text}'" + (f" ({m.score:.0%})" if m.score < 1 else "") for m in matches
            )
            self.test_result.setText(f"✓ Matches: {found}")
        else:
            self.test_result.setText("✗ No match")

    def _save(self) -> None:
        try:
            rule = self._build()
        except ValidationError as exc:
            self.error.setText(format_validation_error(exc))
            return
        if (
            rule.match_mode is MatchMode.TEMPLATE
            and rule.template_path
            and not Path(rule.template_path).is_file()
        ):
            self.error.setText("The template image does not exist.")
            return
        self.result_rule = rule
        self.accept()
