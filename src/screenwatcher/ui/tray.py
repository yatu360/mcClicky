"""System tray (Windows) / menu bar (macOS) integration."""

from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from screenwatcher.core.events import MonitorState
from screenwatcher.models.profile import Profile
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.icons import tray_icon

NOTIFY_MIN_INTERVAL_MS = 2500


class TrayController(QObject):
    show_window = Signal()
    quit_requested = Signal()

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.controller = controller
        self.available = QSystemTrayIcon.isSystemTrayAvailable()
        self.icon = QSystemTrayIcon(tray_icon(MonitorState.STOPPED))
        self.menu = QMenu()
        self.status_action = QAction("Stopped", self.menu)
        self.status_action.setEnabled(False)
        self.open_action = QAction("Open ScreenWatcher", self.menu)
        self.start_action = QAction("Start monitoring", self.menu)
        self.pause_action = QAction("Pause monitoring", self.menu)
        self.stop_action = QAction("Stop monitoring", self.menu)
        self.dry_run_action = QAction("Dry-run mode", self.menu)
        self.dry_run_action.setCheckable(True)
        self.profiles_menu = QMenu("Switch profile", self.menu)
        self.quit_action = QAction("Quit ScreenWatcher", self.menu)
        self.menu.addAction(self.status_action)
        self.menu.addSeparator()
        self.menu.addAction(self.open_action)
        self.menu.addSeparator()
        for action in (self.start_action, self.pause_action, self.stop_action):
            self.menu.addAction(action)
        self.menu.addSeparator()
        self.menu.addMenu(self.profiles_menu)
        self.menu.addAction(self.dry_run_action)
        self.menu.addSeparator()
        self.menu.addAction(self.quit_action)
        self.icon.setContextMenu(self.menu)
        self._profile_group = QActionGroup(self.menu)
        self._profile_group.setExclusive(True)
        self._last_notification = QTimer(self)
        self._last_notification.setSingleShot(True)

        self.open_action.triggered.connect(self.show_window)
        self.start_action.triggered.connect(self._start)
        self.pause_action.triggered.connect(self._pause)
        self.stop_action.triggered.connect(controller.stop)
        self.dry_run_action.triggered.connect(controller.set_dry_run)
        self.quit_action.triggered.connect(self.quit_requested)
        self.icon.activated.connect(self._activated)
        controller.stateChanged.connect(self._on_state)
        controller.profileChanged.connect(self._on_profile)
        controller.profilesChanged.connect(self._rebuild_profiles)
        controller.notify.connect(self.notify)
        self._rebuild_profiles()
        self._on_profile(controller.profile)
        self._on_state(controller.state, "")

    def set_visible(self, visible: bool) -> None:
        if self.available:
            self.icon.setVisible(visible)

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            import sys

            if sys.platform != "darwin":  # on macOS a click opens the menu instead
                self.show_window.emit()

    def _start(self) -> None:
        if self.controller.state is MonitorState.PAUSED:
            self.controller.resume()
            return
        error = self.controller.start()
        if error:
            self.notify("error", "Could not start monitoring", error)

    def _pause(self) -> None:
        if self.controller.state is MonitorState.PAUSED:
            self.controller.resume()
        else:
            self.controller.pause()

    def _on_state(self, state: MonitorState, reason: str) -> None:
        self.icon.setIcon(tray_icon(state))
        text = state.label if not reason or state is MonitorState.RUNNING else f"{state.label}: {reason}"
        self.status_action.setText(text)
        self.icon.setToolTip(f"ScreenWatcher — {text}")
        self.start_action.setEnabled(state in (MonitorState.STOPPED, MonitorState.PAUSED))
        self.start_action.setText("Resume monitoring" if state is MonitorState.PAUSED else "Start monitoring")
        self.pause_action.setEnabled(
            state in (MonitorState.RUNNING, MonitorState.WAITING, MonitorState.PAUSED)
        )
        self.pause_action.setText("Resume monitoring" if state is MonitorState.PAUSED else "Pause monitoring")
        self.stop_action.setEnabled(state.is_active)

    def _on_profile(self, profile: Profile) -> None:
        self.dry_run_action.setChecked(profile.clicks.dry_run)
        for action in self._profile_group.actions():
            action.setChecked(action.data() == profile.id)

    def _rebuild_profiles(self) -> None:
        self.profiles_menu.clear()
        for action in self._profile_group.actions():
            self._profile_group.removeAction(action)
        for profile in self.controller.profiles.list():
            action = QAction(profile.name, self.profiles_menu)
            action.setCheckable(True)
            action.setData(profile.id)
            action.setChecked(profile.id == self.controller.profile.id)
            action.triggered.connect(
                lambda _checked=False, pid=profile.id: self.controller.switch_profile(pid)
            )
            self._profile_group.addAction(action)
            self.profiles_menu.addAction(action)

    def notify(self, level: str, title: str, message: str) -> None:
        if not self.available or not self.icon.isVisible():
            return
        if self._last_notification.isActive() and level != "error":
            return  # rate-limit non-critical notifications
        self._last_notification.start(NOTIFY_MIN_INTERVAL_MS)
        icon = {
            "error": QSystemTrayIcon.MessageIcon.Critical,
            "warning": QSystemTrayIcon.MessageIcon.Warning,
        }.get(level, QSystemTrayIcon.MessageIcon.Information)
        self.icon.showMessage(title, message or title, icon, 4000)
