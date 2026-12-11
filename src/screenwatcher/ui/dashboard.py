"""Dashboard: status, lifecycle controls and live statistics."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from screenwatcher.core.events import ActivityEvent, EventKind, MonitorState
from screenwatcher.models.profile import MonitorMode, Profile
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.icons import STATE_COLORS
from screenwatcher.ui.widgets import (
    Banner,
    StatCard,
    StatusPill,
    button,
    card,
    fmt_ms,
    format_duration,
    label,
    page_header,
)


def describe_target(profile: Profile) -> tuple[str, str]:
    target = profile.target
    if target.mode is MonitorMode.WINDOW and target.window is not None:
        return target.mode.label, target.window.label
    if target.mode is MonitorMode.REGION and target.region is not None:
        r = target.region
        return target.mode.label, f"{r.width}×{r.height} at ({r.x}, {r.y})"
    return MonitorMode.SCREEN.label, f"Display {target.display_index}"


class DashboardPage(QWidget):
    open_permissions = Signal()
    open_monitoring = Signal()

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.controller = controller
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(16)
        root.addWidget(
            page_header("Dashboard", "Monitor the screen for keywords and click them automatically.")
        )

        self.permission_banner = Banner("warning")
        self.permission_banner.action_clicked.connect(self.open_permissions)
        root.addWidget(self.permission_banner)
        self.notice_banner = Banner("info")
        root.addWidget(self.notice_banner)

        # -- status card -----------------------------------------------------------
        status_card, status_layout = card(margins=20, spacing=14)
        top = QHBoxLayout()
        self.pill = StatusPill()
        self.reason = label("", "muted", wrap=True)
        top.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.reason, 1)
        self.dry_run_badge = label("")
        top.addWidget(self.dry_run_badge, 0, Qt.AlignmentFlag.AlignRight)
        status_layout.addLayout(top)

        buttons = QHBoxLayout()
        self.start_button = button("▶  Start monitoring", "primary")
        self.pause_button = button("⏸  Pause")
        self.stop_button = button("■  Stop")
        self.emergency_button = button("Emergency stop", "danger")
        self.dry_run_button = button("Disable dry-run")
        for widget in (self.start_button, self.pause_button, self.stop_button):
            buttons.addWidget(widget)
        buttons.addStretch(1)
        buttons.addWidget(self.dry_run_button)
        buttons.addWidget(self.emergency_button)
        status_layout.addLayout(buttons)

        target_row = QHBoxLayout()
        self.mode_label = label("", "h2")
        self.target_label = label("", "muted", wrap=True)
        change = button("Change target…", "ghost")
        change.clicked.connect(self.open_monitoring)
        target_row.addWidget(label("Target:", "muted"))
        target_row.addWidget(self.mode_label)
        target_row.addWidget(self.target_label, 1)
        target_row.addWidget(change)
        status_layout.addLayout(target_row)
        root.addWidget(status_card)

        # -- statistics ------------------------------------------------------------
        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards = {
            "rules": StatCard("Active keywords"),
            "detections": StatCard("Detections", hint="Confirmed keyword appearances this session"),
            "clicks": StatCard(
                "Clicks", hint="Real clicks performed this session; simulated dry-run clicks below"
            ),
            "duration": StatCard("Session"),
            "scan_rate": StatCard("Scan rate", hint="Frames actually analysed per second"),
            "ocr": StatCard("Avg OCR latency", hint="Measured OCR time (only frames that needed OCR)"),
            "capture": StatCard("Avg capture", hint="Measured screen-capture time"),
            "action": StatCard(
                "Action latency", hint="Capture → click completed, excluding configured delays"
            ),
        }
        for index, widget in enumerate(self.cards.values()):
            grid.addWidget(widget, index // 4, index % 4)
        root.addLayout(grid)

        recent_card, recent_layout = card()
        recent_layout.addWidget(label("Most recent detection", "statlabel"))
        self.recent = label("Nothing detected yet.", wrap=True, selectable=True)
        recent_layout.addWidget(self.recent)
        self.efficiency = label("", "muted", wrap=True)
        recent_layout.addWidget(self.efficiency)
        root.addWidget(recent_card)
        root.addStretch(1)

        self.start_button.clicked.connect(self._start)
        self.pause_button.clicked.connect(self._pause_resume)
        self.stop_button.clicked.connect(controller.stop)
        self.emergency_button.clicked.connect(controller.emergency_stop)
        self.dry_run_button.clicked.connect(self._toggle_dry_run)
        controller.stateChanged.connect(self._on_state)
        controller.profileChanged.connect(self._on_profile)
        controller.activity.connect(self._on_activity)

        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self.refresh_stats)
        self._timer.start()
        self._on_profile(controller.profile)
        self._on_state(controller.state, "")
        self.refresh_stats()

    # ------------------------------------------------------------------ actions
    def _start(self) -> None:
        error = self.controller.start()
        if error:
            self.notice_banner.show_message(f"<b>Could not start:</b> {error}", "error")
        else:
            self.notice_banner.hide()

    def _pause_resume(self) -> None:
        if self.controller.state is MonitorState.PAUSED:
            self.controller.resume()
        else:
            self.controller.pause()

    def _toggle_dry_run(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        if self.controller.profile.clicks.dry_run:
            answer = QMessageBox.warning(
                self,
                "Enable live clicking?",
                "ScreenWatcher will really move the mouse and click detected keywords.\n\n"
                "Make sure you verified the detected positions in dry-run mode first. "
                "The emergency stop shortcut and moving the mouse into a screen corner stop monitoring immediately.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.controller.set_dry_run(False)
        else:
            self.controller.set_dry_run(True)

    # ------------------------------------------------------------------ updates
    def _on_state(self, state: MonitorState, reason: str) -> None:
        self.pill.set_status(state.label, STATE_COLORS[state])
        self.reason.setText(reason if state is not MonitorState.RUNNING else "")
        active = state.is_active
        self.start_button.setEnabled(state is MonitorState.STOPPED)
        self.pause_button.setEnabled(
            state in (MonitorState.RUNNING, MonitorState.WAITING, MonitorState.PAUSED)
        )
        self.pause_button.setText("▶  Resume" if state is MonitorState.PAUSED else "⏸  Pause")
        self.stop_button.setEnabled(active)
        self.emergency_button.setEnabled(active)

    def _on_profile(self, profile: Profile) -> None:
        mode, target = describe_target(profile)
        self.mode_label.setText(mode)
        self.target_label.setText(target)
        self.cards["rules"].set_value(str(len(profile.enabled_rules())))
        if profile.clicks.dry_run:
            self.dry_run_badge.setText("DRY RUN — clicks are simulated")
            self.dry_run_badge.setStyleSheet("color: #38bdf8; font-weight: 650;")
            self.dry_run_button.setText("Disable dry-run…")
        else:
            self.dry_run_badge.setText("LIVE — clicks are real")
            self.dry_run_badge.setStyleSheet("color: #ef4444; font-weight: 700;")
            self.dry_run_button.setText("Enable dry-run")

    def _on_activity(self, event: ActivityEvent) -> None:
        if event.kind is EventKind.ERROR and "Could not start" not in event.message:
            self.notice_banner.show_message(event.message, "error")

    def show_permissions_warning(self, text: str | None) -> None:
        if text:
            self.permission_banner.show_message(text, "warning", "Fix permissions…", closable=True)
        else:
            self.permission_banner.hide()

    def show_notice(self, text: str, level: str = "info") -> None:
        self.notice_banner.show_message(text, level)

    def refresh_stats(self) -> None:
        if not self.isVisible():
            return
        snap = self.controller.engine.stats_snapshot()
        self.cards["detections"].set_value(str(snap.detections))
        self.cards["clicks"].set_value(
            str(snap.clicks), f"{snap.dry_run_clicks} simulated (dry-run)" if snap.dry_run_clicks else ""
        )
        self.cards["duration"].set_value(format_duration(snap.session_seconds))
        self.cards["scan_rate"].set_value(f"{snap.scan_rate:.1f} /s" if snap.frames_analyzed else "—")
        self.cards["ocr"].set_value(fmt_ms(snap.avg_ocr_ms))
        self.cards["capture"].set_value(fmt_ms(snap.avg_capture_ms))
        self.cards["action"].set_value(fmt_ms(snap.avg_action_latency_ms))
        self.recent.setText(snap.last_detection or "Nothing detected yet.")
        if snap.frames_analyzed:
            skipped = snap.ocr_skipped / max(1, snap.frames_analyzed) * 100
            self.efficiency.setText(
                f"{snap.frames_analyzed} frames analysed · OCR ran {snap.ocr_runs}× ({snap.roi_runs} partial) · "
                f"{skipped:.0f}% of frames unchanged (OCR skipped) · {snap.frames_dropped} stale frames dropped · "
                f"{snap.blocked_clicks} click(s) blocked by safety checks"
            )
        else:
            self.efficiency.setText("")
