"""Guided permission setup (macOS Screen Recording + Accessibility)."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QHBoxLayout, QVBoxLayout, QWidget

from screenwatcher.platform.base import PermissionKind
from screenwatcher.services.permissions import PermissionService
from screenwatcher.ui.widgets import button, card, label


class PermissionsDialog(QDialog):
    def __init__(self, service: PermissionService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Permissions")
        self.setMinimumWidth(560)
        self._service = service
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(label("ScreenWatcher needs your permission", "title"))
        self.summary = label("", "muted", wrap=True)
        layout.addWidget(self.summary)
        self._status_labels: dict[PermissionKind, object] = {}
        for kind in PermissionKind:
            frame, box = card(spacing=8)
            header = QHBoxLayout()
            header.addWidget(label(kind.label, "h2"))
            status = label("")
            header.addStretch(1)
            header.addWidget(status)
            box.addLayout(header)
            box.addWidget(label(service.guidance(kind), "muted", wrap=True))
            actions = QHBoxLayout()
            request = button("Request access")
            request.clicked.connect(lambda _c=False, k=kind: self._request(k))
            open_settings = button("Open System Settings", "primary")
            open_settings.clicked.connect(lambda _c=False, k=kind: service.open_settings(k))
            actions.addWidget(request)
            actions.addWidget(open_settings)
            actions.addStretch(1)
            box.addLayout(actions)
            layout.addWidget(frame)
            self._status_labels[kind] = status
        self.notes = label("", "muted", wrap=True)
        layout.addWidget(self.notes)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self._timer = QTimer(self)
        self._timer.setInterval(1500)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _request(self, kind: PermissionKind) -> None:
        self._service.request(kind)
        QTimer.singleShot(800, self.refresh)

    def refresh(self) -> None:
        report = self._service.check()
        status = report.status
        values = {
            PermissionKind.SCREEN_RECORDING: status.screen_recording,
            PermissionKind.ACCESSIBILITY: status.accessibility,
        }
        for kind, widget in self._status_labels.items():
            value = values[kind]
            if value is None:
                widget.setText("not required")  # type: ignore[attr-defined]
                widget.setStyleSheet("")  # type: ignore[attr-defined]
            elif value:
                widget.setText("✓ granted")  # type: ignore[attr-defined]
                widget.setStyleSheet("color: #22c55e; font-weight: 650;")  # type: ignore[attr-defined]
            else:
                widget.setText("✗ not granted")  # type: ignore[attr-defined]
                widget.setStyleSheet("color: #ef4444; font-weight: 650;")  # type: ignore[attr-defined]
        self.summary.setText(
            "Everything is set up."
            if report.ok
            else "Grant the permissions below. Screen Recording takes effect after ScreenWatcher is restarted."
        )
        self.notes.setText("\n".join(status.notes))
