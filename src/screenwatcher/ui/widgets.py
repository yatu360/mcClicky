"""Reusable widgets."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from screenwatcher.platform.keys import HotkeyParseError, parse_hotkey
from screenwatcher.ui.themes import current_palette


def label(text: str = "", role: str | None = None, *, wrap: bool = False, selectable: bool = False) -> QLabel:
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def button(text: str, variant: str | None = None, *, tooltip: str = "") -> QPushButton:
    widget = QPushButton(text)
    if variant:
        widget.setProperty("variant", variant)
    if tooltip:
        widget.setToolTip(tooltip)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def card(
    layout_cls: type = QVBoxLayout, *, margins: int = 16, spacing: int = 10
) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("Card")
    layout = layout_cls(frame)
    layout.setContentsMargins(margins, margins, margins, margins)
    layout.setSpacing(spacing)
    return frame, layout


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


class StatCard(QFrame):
    def __init__(self, title: str, value: str = "—", hint: str = "") -> None:
        super().__init__()
        self.setObjectName("Card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(2)
        self._title = label(title, "statlabel")
        self._value = label(value, "statvalue")
        self._value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._detail = label("", "muted")
        self._detail.hide()
        layout.addWidget(self._title)
        layout.addWidget(self._value)
        layout.addWidget(self._detail)
        if hint:
            self.setToolTip(hint)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, value: str, detail: str = "") -> None:
        if self._value.text() != value:
            self._value.setText(value)
        if self._detail.text() != detail:
            self._detail.setText(detail)
            self._detail.setVisible(bool(detail))


class StatusPill(QLabel):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Pill")
        self.set_status("Stopped", "#8b93a3")

    def set_status(self, text: str, color: str) -> None:
        self.setText(f"●  {text}")
        self.setStyleSheet(
            f"#Pill {{ color: {color}; background: {color}22; border: 1px solid {color}66; "
            "border-radius: 11px; padding: 3px 10px; font-weight: 650; font-size: 12px; }"
        )


class Banner(QFrame):
    """An inline notice with an optional action button."""

    action_clicked = Signal()

    def __init__(self, level: str = "info") -> None:
        super().__init__()
        self.setObjectName("Banner")
        self.setProperty("level", level)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 10, 10)
        self._text = label(wrap=True)
        self._text.setTextFormat(Qt.TextFormat.RichText)
        self._text.setOpenExternalLinks(True)
        self._action = button("", None)
        self._action.clicked.connect(self.action_clicked)
        self._action.hide()
        self._close = button("✕", "ghost", tooltip="Dismiss")
        self._close.setFixedWidth(32)
        self._close.clicked.connect(self.hide)
        layout.addWidget(self._text, 1)
        layout.addWidget(self._action)
        layout.addWidget(self._close)
        self.hide()

    def show_message(
        self, text: str, level: str = "info", action: str | None = None, closable: bool = True
    ) -> None:
        self.setProperty("level", level)
        self._text.setText(text)
        self._action.setVisible(bool(action))
        if action:
            self._action.setText(action)
        self._close.setVisible(closable)
        repolish(self)
        self.show()


def accent_color() -> str:
    return current_palette().accent


class HotkeyEdit(QLineEdit):
    """Records a key combination when focused; also accepts typed text like ``Ctrl+Shift+S``."""

    hotkey_changed = Signal(str)

    _MAC = sys.platform == "darwin"

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setPlaceholderText("Click and press a shortcut…")
        self.setClearButtonEnabled(True)
        self.editingFinished.connect(self._validate)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            super().keyPressEvent(event)
            return
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and not event.modifiers():
            self.clear()
            self.hotkey_changed.emit("")
            return
        if key in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta):
            return
        mods = event.modifiers()
        parts = []
        # Qt swaps Control and Command on macOS: ControlModifier is ⌘ and MetaModifier is ⌃.
        ctrl = Qt.KeyboardModifier.MetaModifier if self._MAC else Qt.KeyboardModifier.ControlModifier
        cmd = Qt.KeyboardModifier.ControlModifier if self._MAC else Qt.KeyboardModifier.MetaModifier
        if mods & ctrl:
            parts.append("Ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            parts.append("Alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            parts.append("Shift")
        if mods & cmd:
            parts.append("Cmd")
        name = QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)
        if key == Qt.Key.Key_Escape:
            name = "Esc"
        if not name:
            return
        candidate = "+".join([*parts, name])
        try:
            text = parse_hotkey(candidate).format()
        except HotkeyParseError:
            self.setProperty("invalid", True)
            repolish(self)
            self.setText(candidate)
            return
        self.setProperty("invalid", False)
        repolish(self)
        self.setText(text)
        self.hotkey_changed.emit(text)

    def _validate(self) -> None:
        text = self.text().strip()
        if not text:
            self.setProperty("invalid", False)
            repolish(self)
            self.hotkey_changed.emit("")
            return
        try:
            normalised = parse_hotkey(text).format()
        except HotkeyParseError as exc:
            self.setProperty("invalid", True)
            self.setToolTip(str(exc))
            repolish(self)
            return
        self.setProperty("invalid", False)
        self.setToolTip("")
        repolish(self)
        if normalised != text:
            self.setText(normalised)
        self.hotkey_changed.emit(normalised)


def hline() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setStyleSheet(f"color: {current_palette().border};")
    return line


def page_header(title: str, subtitle: str = "") -> QWidget:
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 4)
    layout.setSpacing(2)
    layout.addWidget(label(title, "title"))
    if subtitle:
        layout.addWidget(label(subtitle, "subtitle", wrap=True))
    return widget


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:d}:{secs:02d}"


def fmt_ms(value: float | None) -> str:
    return "—" if value is None else f"{value:.0f} ms"
