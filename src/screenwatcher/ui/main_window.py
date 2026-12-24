"""Main application window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from screenwatcher import __version__
from screenwatcher.core.coordinates import Rect
from screenwatcher.core.events import ActivityEvent, EventKind, MonitorState
from screenwatcher.models.profile import MonitorMode, Profile
from screenwatcher.services.profiles import ProfileError
from screenwatcher.ui.activity_log import ActivityLogPage
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.dashboard import DashboardPage
from screenwatcher.ui.icons import STATE_COLORS, app_icon, nav_icon
from screenwatcher.ui.keywords import KeywordsPage
from screenwatcher.ui.monitoring import MonitoringPage
from screenwatcher.ui.permissions_dialog import PermissionsDialog
from screenwatcher.ui.region_selector import RegionSelector, ScreenMarker
from screenwatcher.ui.screens import logical_rect_to_desktop
from screenwatcher.ui.settings import SettingsPage
from screenwatcher.ui.themes import apply_theme, current_palette
from screenwatcher.ui.tray import TrayController
from screenwatcher.ui.widgets import StatusPill, button, label

PAGES = [
    ("dashboard", "Dashboard"),
    ("keywords", "Keyword rules"),
    ("monitor", "Monitoring area"),
    ("log", "Activity log"),
    ("settings", "Settings"),
]


class _ExclusionTracker(QObject):
    """Publishes the desktop rectangles of ScreenWatcher's own windows to the engine."""

    EVENTS = {
        QEvent.Type.Move,
        QEvent.Type.Resize,
        QEvent.Type.Show,
        QEvent.Type.Hide,
        QEvent.Type.WindowStateChange,
    }

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self._controller = controller
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self.publish)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in self.EVENTS and isinstance(watched, QWidget) and watched.isWindow():
            self._timer.start()
        return False

    def publish(self) -> None:
        rects: list[Rect] = []
        for widget in QApplication.topLevelWidgets():
            if not widget.isVisible() or widget.isMinimized() or isinstance(widget, ScreenMarker):
                continue
            geometry = widget.frameGeometry()
            if geometry.isEmpty():
                continue
            rects.append(logical_rect_to_desktop(geometry, widget.screen()))
        self._controller.set_exclusions(rects)


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.controller = controller
        self.setWindowTitle("ScreenWatcher")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(QSize(1060, 700))
        self._selector: RegionSelector | None = None
        self._restore_after_selection = False
        self._quitting = False
        self._tray_hint_shown = False
        self._theme = controller.settings.theme

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.setCentralWidget(central)

        # -- sidebar ---------------------------------------------------------------
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(220)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(0, 0, 0, 12)
        side.setSpacing(0)
        brand = QLabel("ScreenWatcher")
        brand.setObjectName("Brand")
        sub = QLabel("Local OCR auto-clicker")
        sub.setObjectName("BrandSub")
        side.addWidget(brand)
        side.addWidget(sub)
        self.nav = QListWidget()
        self.nav.setIconSize(QSize(18, 18))
        for key, text in PAGES:
            item = QListWidgetItem(nav_icon(key, current_palette().muted), text)
            item.setData(Qt.ItemDataRole.UserRole, key)
            self.nav.addItem(item)
        side.addWidget(self.nav, 1)
        self.side_status = label("", "muted", wrap=True)
        self.side_status.setContentsMargins(16, 0, 16, 6)
        side.addWidget(self.side_status)
        version = label(f"v{__version__}", "muted")
        version.setContentsMargins(16, 0, 16, 0)
        side.addWidget(version)
        outer.addWidget(sidebar)

        # -- header + pages --------------------------------------------------------
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        header = QFrame()
        header.setObjectName("Header")
        head = QHBoxLayout(header)
        head.setContentsMargins(20, 10, 16, 10)
        head.addWidget(label("Profile", "muted"))
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(220)
        head.addWidget(self.profile_combo)
        self.profile_menu_button = QToolButton()
        self.profile_menu_button.setText("Manage ▾")
        self.profile_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.profile_menu_button.setMenu(self._build_profile_menu())
        head.addWidget(self.profile_menu_button)
        head.addStretch(1)
        self.mode_badge = label("")
        head.addWidget(self.mode_badge)
        self.pill = StatusPill()
        head.addWidget(self.pill)
        self.header_start = button("Start", "primary")
        self.header_stop = button("Stop")
        self.header_emergency = button("Emergency stop", "danger")
        for widget in (self.header_start, self.header_stop, self.header_emergency):
            head.addWidget(widget)
        right.addWidget(header)

        self.stack = QStackedWidget()
        self.monitoring = MonitoringPage(controller)
        self.dashboard = DashboardPage(controller)
        self.keywords = KeywordsPage(controller, self.monitoring.latest_snapshot)
        self.activity_page = ActivityLogPage(controller)
        self.settings_page = SettingsPage(controller)
        for page in (self.dashboard, self.keywords, self.monitoring, self.activity_page, self.settings_page):
            self.stack.addWidget(page)
        right.addWidget(self.stack, 1)
        holder = QWidget()
        holder.setLayout(right)
        outer.addWidget(holder, 1)
        self.statusBar().showMessage("Ready")

        # -- tray --------------------------------------------------------------------
        self.tray = TrayController(controller)
        self.tray.set_visible(controller.settings.show_tray_icon)
        self.tray.show_window.connect(self.show_and_raise)
        self.tray.quit_requested.connect(self.quit_application)

        # -- wiring ------------------------------------------------------------------
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        self.profile_combo.activated.connect(self._on_profile_selected)
        self.header_start.clicked.connect(self._header_start)
        self.header_stop.clicked.connect(controller.stop)
        self.header_emergency.clicked.connect(controller.emergency_stop)
        self.dashboard.open_permissions.connect(self.show_permissions)
        self.dashboard.open_monitoring.connect(lambda: self.nav.setCurrentRow(2))
        self.settings_page.open_permissions.connect(self.show_permissions)
        self.monitoring.select_region_requested.connect(self.select_region)
        controller.regionRequested.connect(self.select_region)
        controller.stateChanged.connect(self._on_state)
        controller.profileChanged.connect(self._on_profile)
        controller.profilesChanged.connect(self._reload_profiles)
        controller.activity.connect(self._on_activity)
        controller.emergencyStopped.connect(self._on_emergency)
        controller.settingsChanged.connect(self._on_settings)
        controller.shortcutsChanged.connect(self._on_shortcuts)

        self.exclusions = _ExclusionTracker(controller)
        QApplication.instance().installEventFilter(self.exclusions)

        self._reload_profiles()
        self._on_profile(controller.profile)
        self._on_state(controller.state, "")
        self._restore_geometry()

    # ------------------------------------------------------------------ profiles
    def _build_profile_menu(self) -> QMenu:
        menu = QMenu(self)
        for text, handler in (
            ("New profile…", self._new_profile),
            ("Rename…", self._rename_profile),
            ("Duplicate…", self._duplicate_profile),
            ("Delete…", self._delete_profile),
            (None, None),
            ("Import…", self._import_profile),
            ("Export…", self._export_profile),
        ):
            if text is None:
                menu.addSeparator()
                continue
            action = QAction(text, menu)
            action.triggered.connect(handler)
            menu.addAction(action)
        return menu

    def _reload_profiles(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for profile in self.controller.profiles.list():
            self.profile_combo.addItem(profile.name, profile.id)
            if profile.id == self.controller.profile.id:
                self.profile_combo.setCurrentIndex(self.profile_combo.count() - 1)
        self.profile_combo.blockSignals(False)

    def _on_profile_selected(self, index: int) -> None:
        profile_id = self.profile_combo.itemData(index)
        if profile_id == self.controller.profile.id:
            return
        if self.controller.engine.is_active:
            answer = QMessageBox.question(
                self, "Switch profile", "Switching profiles stops monitoring. Continue?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._reload_profiles()
                return
        self.controller.switch_profile(profile_id)

    def _ask_name(self, title: str, default: str) -> str | None:
        name, ok = QInputDialog.getText(self, title, "Profile name:", text=default)
        return name.strip() if ok and name.strip() else None

    def _run(self, action, *args) -> tuple[bool, object]:
        try:
            return True, action(*args)
        except (ProfileError, OSError) as exc:
            QMessageBox.critical(self, "Profile", str(exc))
            return False, None

    def _new_profile(self) -> None:
        name = self._ask_name("New profile", self.controller.profiles.unique_name("New profile"))
        if name:
            self._run(self.controller.create_profile, name)

    def _rename_profile(self) -> None:
        name = self._ask_name("Rename profile", self.controller.profile.name)
        if name and name != self.controller.profile.name:
            self._run(self.controller.rename_profile, name)

    def _duplicate_profile(self) -> None:
        name = self._ask_name(
            "Duplicate profile", self.controller.profiles.unique_name(f"{self.controller.profile.name} copy")
        )
        if name:
            self._run(self.controller.duplicate_profile, name)

    def _delete_profile(self) -> None:
        answer = QMessageBox.question(
            self,
            "Delete profile",
            f"Delete the profile “{self.controller.profile.name}”? This cannot be undone.",
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._run(self.controller.delete_profile)

    def _import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import profile", "", "ScreenWatcher profiles (*.json)")
        if path:
            ok, profile = self._run(self.controller.import_profile, Path(path))
            if ok:
                self.statusBar().showMessage(f"Imported “{profile.name}” (dry-run enabled for safety)", 6000)

    def _export_profile(self) -> None:
        default = f"{self.controller.profile.name}.json"
        path, _ = QFileDialog.getSaveFileName(
            self, "Export profile", default, "ScreenWatcher profiles (*.json)"
        )
        if path:
            target = Path(path) if path.lower().endswith(".json") else Path(path + ".json")
            ok, _ = self._run(self.controller.export_profile, target)
            if ok:
                self.statusBar().showMessage(f"Exported to {target}", 6000)

    # ------------------------------------------------------------------ state
    def _header_start(self) -> None:
        state = self.controller.state
        if state is MonitorState.STOPPED:
            error = self.controller.start()
            if error:
                self.dashboard.show_notice(f"<b>Could not start:</b> {error}", "error")
                self.nav.setCurrentRow(0)
        elif state is MonitorState.PAUSED:
            self.controller.resume()
        else:
            self.controller.pause()

    def _on_state(self, state: MonitorState, reason: str) -> None:
        self.pill.set_status(state.label, STATE_COLORS[state])
        self.pill.setToolTip(reason)
        self.header_start.setText(
            {MonitorState.STOPPED: "Start", MonitorState.PAUSED: "Resume"}.get(state, "Pause")
        )
        self.header_start.setEnabled(state not in (MonitorState.STARTING, MonitorState.STOPPING))
        self.header_stop.setEnabled(state.is_active)
        self.header_emergency.setEnabled(state.is_active)
        self.side_status.setText(reason if state in (MonitorState.WAITING, MonitorState.PAUSED) else "")
        self.setWindowTitle(
            "ScreenWatcher" if state is MonitorState.STOPPED else f"ScreenWatcher — {state.label}"
        )

    def _on_profile(self, profile: Profile) -> None:
        index = self.profile_combo.findData(profile.id)
        if index >= 0:
            self.profile_combo.setItemText(index, profile.name)
            self.profile_combo.setCurrentIndex(index)
        if profile.clicks.dry_run:
            self.mode_badge.setText("DRY RUN")
            self.mode_badge.setStyleSheet("color: #38bdf8; font-weight: 700; padding-right: 8px;")
            self.mode_badge.setToolTip(
                "Clicks are simulated. Disable dry-run on the dashboard to click for real."
            )
        else:
            self.mode_badge.setText("LIVE CLICKING")
            self.mode_badge.setStyleSheet("color: #ef4444; font-weight: 800; padding-right: 8px;")
            self.mode_badge.setToolTip("ScreenWatcher really clicks detected keywords.")

    def _on_activity(self, event: ActivityEvent) -> None:
        if event.kind in (EventKind.INFO, EventKind.WARNING, EventKind.ERROR):
            self.statusBar().showMessage(event.message, 8000)

    def _on_emergency(self, reason: str) -> None:
        self.dashboard.show_notice(
            f"<b>Emergency stop:</b> {reason}. All pending clicks were cancelled. Press Start to monitor again.",
            "error",
        )

    def _on_settings(self, settings) -> None:
        if settings.theme != self._theme:
            self._theme = settings.theme
            self.refresh_theme()
        self.tray.set_visible(settings.show_tray_icon)

    def refresh_theme(self) -> None:
        apply_theme(QApplication.instance(), self.controller.settings.theme)
        for index in range(self.nav.count()):
            item = self.nav.item(index)
            item.setIcon(nav_icon(item.data(Qt.ItemDataRole.UserRole), current_palette().muted))
        self.monitoring.preview.update()

    def _on_shortcuts(self, statuses) -> None:
        failed = [s for s in statuses if not s.registered and s.error != "disabled"]
        if failed:
            names = ", ".join(f"{s.hotkey} ({s.error})" for s in failed)
            self.dashboard.show_notice(
                f"<b>Some global shortcuts are unavailable:</b> {names}. Change them in Settings → Shortcuts.",
                "warning",
            )

    # ------------------------------------------------------------------ permissions
    def show_permissions(self) -> None:
        dialog = PermissionsDialog(self.controller.permissions, self)
        dialog.exec()
        self.check_permissions(prompt=False)

    def check_permissions(self, *, prompt: bool) -> None:
        report = self.controller.permissions.check()
        missing = report.status.missing()
        if not missing:
            self.dashboard.show_permissions_warning(None)
            return
        names = " and ".join(kind.label for kind in missing)
        self.dashboard.show_permissions_warning(
            f"<b>{names} permission missing.</b> Monitoring needs Screen Recording; real clicks need Accessibility."
        )
        if prompt:
            QTimer.singleShot(300, self.show_permissions)

    # ------------------------------------------------------------------ region selection
    def select_region(self) -> None:
        if self._selector is not None:
            return
        self._restore_after_selection = self.isVisible() and not self.isMinimized()
        current = self.controller.profile.target.region
        selector = RegionSelector(current.to_rect() if current is not None else None)
        selector.finished.connect(self._on_region_selected)
        self._selector = selector
        self.hide()
        QTimer.singleShot(250, selector.start)

    def _on_region_selected(self, rect: Rect | None) -> None:
        self._selector = None
        if self._restore_after_selection:
            self.show_and_raise()
        if rect is None:
            return
        self.monitoring.set_region(rect)
        self.nav.setCurrentRow(2)
        if self.controller.profile.target.mode is MonitorMode.REGION:
            self.statusBar().showMessage(f"Monitoring region set to {rect}", 6000)

    # ------------------------------------------------------------------ window behaviour
    def show_and_raise(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _restore_geometry(self) -> None:
        encoded = self.controller.settings.window_geometry
        if encoded:
            self.restoreGeometry(QByteArray.fromBase64(encoded.encode("ascii")))
        else:
            screen = QGuiApplication.primaryScreen().availableGeometry()
            self.resize(min(1280, screen.width() - 80), min(820, screen.height() - 80))

    def _save_geometry(self) -> None:
        encoded = bytes(self.saveGeometry().toBase64().data()).decode("ascii")
        if encoded != self.controller.settings.window_geometry:
            self.controller.update_settings(
                self.controller.settings.model_copy(update={"window_geometry": encoded})
            )

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            settings = self.controller.settings
            if settings.show_tray_icon and settings.minimize_to_tray and self.tray.available:
                QTimer.singleShot(0, self.hide)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_geometry()
        settings = self.controller.settings
        if not self._quitting and settings.close_to_tray and settings.show_tray_icon and self.tray.available:
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.notify(
                    "info", "ScreenWatcher is still running", "Use the tray menu to reopen or quit."
                )
            return
        if not self._quitting and self.controller.engine.is_active:
            answer = QMessageBox.question(
                self, "Quit ScreenWatcher", "Monitoring is active. Stop monitoring and quit?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        event.accept()
        self.quit_application()

    def quit_application(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._save_geometry()
        self.tray.set_visible(False)
        QApplication.instance().quit()
