"""Settings page: profile recognition/performance/safety settings and application preferences."""

from __future__ import annotations

import sys

from pydantic import ValidationError
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screenwatcher.models.configuration import AppSettings, ShortcutAction, Theme
from screenwatcher.models.profile import BackgroundMode, CaptureResolution, OcrEngineName, Profile
from screenwatcher.ocr import available_engines
from screenwatcher.ocr.tesseract import inspect_tesseract, install_instructions
from screenwatcher.paths import data_dir, logs_dir
from screenwatcher.services.configuration import format_validation_error
from screenwatcher.services.shortcuts import ShortcutStatus
from screenwatcher.ui.controller import AppController
from screenwatcher.ui.widgets import HotkeyEdit, button, label, page_header

SCAN_PRESETS = [(50, "50 ms"), (100, "100 ms"), (250, "250 ms"), (500, "500 ms"), (1000, "1 second")]
UPSCALE = [(1.0, "None"), (1.5, "1.5×"), (2.0, "2×"), (3.0, "3×")]
PSM = [
    (11, "Sparse text (best for UIs)"),
    (3, "Automatic page layout"),
    (6, "Single uniform block"),
    (7, "Single line"),
]


def _scroll(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    return area


def _form_group(title: str) -> tuple[QGroupBox, QFormLayout]:
    group = QGroupBox(title)
    form = QFormLayout(group)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(10)
    return group, form


def _spin(minimum: int, maximum: int, suffix: str = "", step: int = 1) -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(minimum, maximum)
    spin.setSingleStep(step)
    if suffix:
        spin.setSuffix(suffix)
    spin.setKeyboardTracking(False)
    return spin


class _DiagSignals(QObject):
    done = Signal(str)


class _DiagJob(QRunnable):
    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.signals = _DiagSignals()
        self._controller = controller

    def run(self) -> None:
        from screenwatcher.services.diagnostics import collect

        try:
            report = collect(self._controller.profile.ocr, run_ocr=True, platform=self._controller.platform)
            self.signals.done.emit(report.as_text())
        except Exception as exc:
            self.signals.done.emit(f"Diagnostics failed: {exc}")


class SettingsPage(QWidget):
    open_permissions = Signal()

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.setObjectName("Page")
        self.controller = controller
        self._loading = False
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(12)
        root.addWidget(
            page_header(
                "Settings",
                "Recognition, performance and safety settings belong to the active profile; the other tabs apply "
                "to ScreenWatcher as a whole. Changes are saved automatically.",
            )
        )
        self.error = label("", wrap=True)
        self.error.setStyleSheet("color: #ef4444;")
        root.addWidget(self.error)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(350)
        self._apply_timer.timeout.connect(self._apply_profile)

        self._build_recognition()
        self._build_performance()
        self._build_safety()
        self._build_shortcuts()
        self._build_application()

        controller.profileChanged.connect(lambda _p: self.load())
        controller.settingsChanged.connect(lambda _s: self.load())
        controller.shortcutsChanged.connect(self._show_shortcut_status)
        self.load()

    # ------------------------------------------------------------------ builders
    def _build_recognition(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        group, form = _form_group("OCR engine")
        self.engine = QComboBox()
        status = available_engines()
        for name in OcrEngineName:
            problem = status.get(name) if name is not OcrEngineName.AUTO else None
            self.engine.addItem(name.label + (f" — {problem}" if problem else ""), name)
        self.language = QLineEdit()
        self.language.setPlaceholderText("eng   (Tesseract codes, e.g. eng+deu)")
        self.min_conf = _spin(0, 100, " %")
        form.addRow("Engine", self.engine)
        form.addRow("Language", self.language)
        form.addRow("Minimum confidence", self.min_conf)
        self.vision_accurate = QCheckBox("Accurate recognition (slower, better on small text)")
        self.vision_correction = QCheckBox("Language correction (better prose, worse for codes/IDs)")
        form.addRow("Apple Vision", self.vision_accurate)
        form.addRow("", self.vision_correction)
        tess_row = QHBoxLayout()
        self.tesseract_path = QLineEdit()
        self.tesseract_path.setPlaceholderText("Detected automatically")
        browse = button("Browse…")
        detect = button("Detect")
        tess_row.addWidget(self.tesseract_path, 1)
        tess_row.addWidget(browse)
        tess_row.addWidget(detect)
        form.addRow("Tesseract path", tess_row)
        self.tesseract_info = label(
            "Click “Detect” to check the Tesseract installation.", "muted", wrap=True, selectable=True
        )
        form.addRow("", self.tesseract_info)
        self.psm = QComboBox()
        for value, text in PSM:
            self.psm.addItem(text, value)
        form.addRow("Tesseract layout", self.psm)
        layout.addWidget(group)
        browse.clicked.connect(self._browse_tesseract)
        detect.clicked.connect(self._detect_tesseract)

        group, form = _form_group("Image preprocessing")
        self.grayscale = QCheckBox("Grayscale")
        self.contrast = QCheckBox("Contrast enhancement (CLAHE)")
        self.threshold = QCheckBox("Adaptive thresholding")
        self.denoise = QCheckBox("Noise reduction")
        self.upscale = QComboBox()
        for value, text in UPSCALE:
            self.upscale.addItem(text, value)
        self.background = QComboBox()
        for value, text in (
            (BackgroundMode.AUTO, "Detect automatically"),
            (BackgroundMode.LIGHT, "Light background (dark text)"),
            (BackgroundMode.DARK, "Dark background (light text)"),
        ):
            self.background.addItem(text, value)
        for widget in (self.grayscale, self.contrast, self.threshold, self.denoise):
            form.addRow("", widget)
        form.addRow("Upscaling", self.upscale)
        form.addRow("Background", self.background)
        form.addRow(
            "",
            label(
                "Each step only runs when enabled. Apple Vision usually needs none; Tesseract benefits "
                "from grayscale and automatic background detection.",
                "muted",
                wrap=True,
            ),
        )
        layout.addWidget(group)
        layout.addStretch(1)
        self.tabs.addTab(_scroll(page), "Recognition")
        for widget in (self.engine, self.psm, self.upscale, self.background):
            widget.currentIndexChanged.connect(self._schedule)
        for widget in (
            self.vision_accurate,
            self.vision_correction,
            self.grayscale,
            self.contrast,
            self.threshold,
            self.denoise,
        ):
            widget.toggled.connect(self._schedule)
        self.min_conf.valueChanged.connect(self._schedule)
        self.language.editingFinished.connect(self._schedule)
        self.tesseract_path.editingFinished.connect(self._schedule)

    def _build_performance(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        group, form = _form_group("Scanning")
        self.interval = QComboBox()
        for value, text in SCAN_PRESETS:
            self.interval.addItem(text, value)
        self.interval.addItem("Custom", -1)
        self.custom_interval = _spin(20, 60_000, " ms", 10)
        interval_row = QHBoxLayout()
        interval_row.addWidget(self.interval)
        interval_row.addWidget(self.custom_interval)
        interval_row.addStretch(1)
        form.addRow("Scan interval", interval_row)
        form.addRow(
            "",
            label(
                "The interval is how often a capture is requested. Actual rates depend on OCR time "
                "and are measured on the dashboard.",
                "muted",
                wrap=True,
            ),
        )
        self.capture_res = QComboBox()
        self.capture_res.addItem("Native (full Retina resolution, sharper)", CaptureResolution.NATIVE)
        self.capture_res.addItem("Nominal (one pixel per point, faster)", CaptureResolution.NOMINAL)
        form.addRow("Capture resolution", self.capture_res)
        layout.addWidget(group)

        group, form = _form_group("Change detection")
        self.change_detection = QCheckBox("Skip OCR when the monitored area has not changed")
        self.sensitivity = QDoubleSpinBox()
        self.sensitivity.setRange(0.0, 50.0)
        self.sensitivity.setDecimals(3)
        self.sensitivity.setSingleStep(0.01)
        self.sensitivity.setSuffix(" % of pixels")
        self.roi = QCheckBox("Re-read only the changed region when possible")
        self.full_refresh = _spin(0, 600_000, " ms", 500)
        self.full_refresh.setSpecialValueText("Never")
        form.addRow("", self.change_detection)
        form.addRow("Minimum change", self.sensitivity)
        form.addRow("", self.roi)
        form.addRow("Full re-scan every", self.full_refresh)
        layout.addWidget(group)

        group, form = _form_group("Stability")
        self.appear = _spin(1, 20, " frame(s)")
        self.disappear = _spin(1, 50, " frame(s)")
        form.addRow("Appear after", self.appear)
        form.addRow("Disappear after", self.disappear)
        form.addRow(
            "",
            label(
                "A keyword must be seen in this many consecutive scans before it counts as appeared, "
                "and missed this many times before it counts as gone. This prevents duplicate clicks "
                "when OCR flickers.",
                "muted",
                wrap=True,
            ),
        )
        layout.addWidget(group)
        layout.addStretch(1)
        self.tabs.addTab(_scroll(page), "Performance")
        self.interval.currentIndexChanged.connect(self._on_interval_preset)
        self.capture_res.currentIndexChanged.connect(self._schedule)
        for widget in (self.custom_interval, self.full_refresh, self.appear, self.disappear):
            widget.valueChanged.connect(self._schedule)
        self.sensitivity.valueChanged.connect(self._schedule)
        for widget in (self.change_detection, self.roi):
            widget.toggled.connect(self._schedule)

    def _build_safety(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        group, form = _form_group("Dry-run")
        self.dry_run = QCheckBox("Dry-run mode — detect and log, but never click")
        form.addRow("", self.dry_run)
        form.addRow(
            "",
            label(
                "New profiles start in dry-run. Use it to verify detections in the preview before "
                "enabling real clicks.",
                "muted",
                wrap=True,
            ),
        )
        layout.addWidget(group)
        group, form = _form_group("Clicking")
        self.default_cooldown = _spin(50, 3_600_000, " ms", 250)
        self.max_cps = QDoubleSpinBox()
        self.max_cps.setRange(0.1, 50.0)
        self.max_cps.setSingleStep(0.5)
        self.max_cps.setSuffix(" clicks/s")
        self.max_session = _spin(0, 1_000_000, " clicks", 10)
        self.max_session.setSpecialValueText("Unlimited")
        self.revalidate = _spin(0, 10_000, " ms", 50)
        self.revalidate.setSpecialValueText("Never")
        form.addRow("Default cooldown for new rules", self.default_cooldown)
        form.addRow("Maximum click rate", self.max_cps)
        form.addRow("Maximum clicks per session", self.max_session)
        form.addRow("Re-check target if frame older than", self.revalidate)
        layout.addWidget(group)
        group, form = _form_group("Safety")
        self.failsafe = QCheckBox(
            "Mouse-corner failsafe: moving the pointer into a screen corner stops monitoring"
        )
        self.confine = QCheckBox("Never click outside the monitored area")
        form.addRow("", self.failsafe)
        form.addRow("", self.confine)
        form.addRow(
            "",
            label(
                "Clicks are always refused over ScreenWatcher's own windows and when another window "
                "covers the target window. A click storm (rate limit hit repeatedly) pauses "
                "monitoring.",
                "muted",
                wrap=True,
            ),
        )
        layout.addWidget(group)
        layout.addStretch(1)
        self.tabs.addTab(_scroll(page), "Clicking && safety")
        self.dry_run.clicked.connect(self._on_dry_run_clicked)
        for widget in (self.default_cooldown, self.max_session, self.revalidate):
            widget.valueChanged.connect(self._schedule)
        self.max_cps.valueChanged.connect(self._schedule)
        for widget in (self.failsafe, self.confine):
            widget.toggled.connect(self._schedule)

    def _build_shortcuts(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        group, form = _form_group("Global keyboard shortcuts")
        self.shortcuts_enabled = QCheckBox("Enable global shortcuts")
        form.addRow("", self.shortcuts_enabled)
        self.hotkey_edits: dict[ShortcutAction, HotkeyEdit] = {}
        self.hotkey_status: dict[ShortcutAction, QWidget] = {}
        for action in ShortcutAction:
            edit = HotkeyEdit()
            status = label("", "muted")
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            row.addWidget(status)
            self.hotkey_edits[action] = edit
            self.hotkey_status[action] = status
            form.addRow(action.label, row)
            edit.hotkey_changed.connect(lambda _text: self._apply_settings())
        modifier = "Control (⌃)" if sys.platform == "darwin" else "Ctrl"
        form.addRow(
            "",
            label(
                f"“Ctrl” means {modifier}. Click a field and press the new combination; Backspace "
                "clears it. The emergency stop works even while OCR is running.",
                "muted",
                wrap=True,
            ),
        )
        reregister = button("Re-register shortcuts")
        reregister.clicked.connect(self.controller.apply_shortcuts)
        form.addRow("", reregister)
        layout.addWidget(group)
        layout.addStretch(1)
        self.tabs.addTab(_scroll(page), "Shortcuts")
        self.shortcuts_enabled.toggled.connect(lambda _c: self._apply_settings())

    def _build_application(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        group, form = _form_group("Appearance")
        self.theme = QComboBox()
        for theme, text in ((Theme.SYSTEM, "Follow system"), (Theme.DARK, "Dark"), (Theme.LIGHT, "Light")):
            self.theme.addItem(text, theme)
        form.addRow("Theme", self.theme)
        layout.addWidget(group)

        group, form = _form_group("Startup")
        self.start_minimized = QCheckBox("Start minimised")
        self.launch_at_login = QCheckBox("Launch ScreenWatcher when I log in")
        self.launch_at_login.setEnabled(self.controller.platform.launch_at_login_supported())
        self.check_permissions = QCheckBox("Check permissions on startup")
        for widget in (self.start_minimized, self.launch_at_login, self.check_permissions):
            form.addRow("", widget)
        form.addRow(
            "",
            label(
                "Monitoring never starts automatically — it always requires you to press Start.",
                "muted",
                wrap=True,
            ),
        )
        layout.addWidget(group)

        group, form = _form_group("System tray / menu bar")
        self.show_tray = QCheckBox("Show tray icon")
        self.minimize_to_tray = QCheckBox("Minimise to tray")
        self.close_to_tray = QCheckBox("Closing the window keeps ScreenWatcher running in the tray")
        for widget in (self.show_tray, self.minimize_to_tray, self.close_to_tray):
            form.addRow("", widget)
        layout.addWidget(group)

        group, form = _form_group("Notifications")
        self.notify_enabled = QCheckBox("Show notifications")
        self.notify_detection = QCheckBox("When a keyword is detected")
        self.notify_click = QCheckBox("When a click is performed")
        self.notify_state = QCheckBox("When monitoring starts, pauses or stops")
        self.notify_error = QCheckBox("On errors")
        for widget in (
            self.notify_enabled,
            self.notify_detection,
            self.notify_click,
            self.notify_state,
            self.notify_error,
        ):
            form.addRow("", widget)
        layout.addWidget(group)

        group, form = _form_group("Advanced")
        self.debug = QCheckBox("Debug mode (verbose logs, log disappearances and repeated skips)")
        form.addRow("", self.debug)
        row = QHBoxLayout()
        for text, handler in (
            ("Open data folder", lambda: self._open(data_dir())),
            ("Open log folder", lambda: self._open(logs_dir())),
            ("Permissions…", self.open_permissions.emit),
            ("Run diagnostics", self._run_diagnostics),
        ):
            widget = button(text)
            widget.clicked.connect(handler)
            row.addWidget(widget)
        row.addStretch(1)
        form.addRow("", row)
        layout.addWidget(group)
        layout.addStretch(1)
        self.tabs.addTab(_scroll(page), "Application")
        self.theme.currentIndexChanged.connect(lambda _i: self._apply_settings())
        for widget in (
            self.start_minimized,
            self.launch_at_login,
            self.check_permissions,
            self.show_tray,
            self.minimize_to_tray,
            self.close_to_tray,
            self.notify_enabled,
            self.notify_detection,
            self.notify_click,
            self.notify_state,
            self.notify_error,
            self.debug,
        ):
            widget.toggled.connect(lambda _c: self._apply_settings())

    # ------------------------------------------------------------------ load
    @staticmethod
    def _select(combo: QComboBox, value: object) -> None:
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return

    def load(self) -> None:
        self._loading = True
        try:
            profile = self.controller.profile
            settings = self.controller.settings
            ocr, pre, perf, clicks = (
                profile.ocr,
                profile.ocr.preprocessing,
                profile.performance,
                profile.clicks,
            )
            self._select(self.engine, ocr.engine)
            self.language.setText(ocr.language)
            self.min_conf.setValue(int(ocr.min_confidence))
            self.vision_accurate.setChecked(ocr.vision_accurate)
            self.vision_correction.setChecked(ocr.vision_language_correction)
            self.tesseract_path.setText(ocr.tesseract_path or "")
            self._select(self.psm, ocr.tesseract_psm)
            self.grayscale.setChecked(pre.grayscale)
            self.contrast.setChecked(pre.contrast)
            self.threshold.setChecked(pre.adaptive_threshold)
            self.denoise.setChecked(pre.denoise)
            self._select(self.upscale, pre.upscale)
            self._select(self.background, pre.background)
            presets = [value for value, _ in SCAN_PRESETS]
            self._select(self.interval, perf.scan_interval_ms if perf.scan_interval_ms in presets else -1)
            self.custom_interval.setValue(perf.scan_interval_ms)
            self.custom_interval.setVisible(perf.scan_interval_ms not in presets)
            self._select(self.capture_res, perf.capture_resolution)
            self.change_detection.setChecked(perf.change_detection)
            self.sensitivity.setValue(perf.change_sensitivity_percent)
            self.roi.setChecked(perf.roi_ocr)
            self.full_refresh.setValue(perf.full_refresh_ms)
            self.appear.setValue(perf.appear_frames)
            self.disappear.setValue(perf.disappear_frames)
            self.dry_run.setChecked(clicks.dry_run)
            self.default_cooldown.setValue(clicks.default_cooldown_ms)
            self.max_cps.setValue(clicks.max_clicks_per_second)
            self.max_session.setValue(clicks.max_clicks_per_session)
            self.revalidate.setValue(clicks.revalidate_after_ms)
            self.failsafe.setChecked(clicks.corner_failsafe)
            self.confine.setChecked(clicks.confine_to_target)

            self.shortcuts_enabled.setChecked(settings.shortcuts.enabled)
            for action, edit in self.hotkey_edits.items():
                edit.setText(settings.shortcuts.bindings.get(action, ""))
            self._select(self.theme, settings.theme)
            self.start_minimized.setChecked(settings.start_minimized)
            self.launch_at_login.setChecked(settings.launch_at_login)
            self.check_permissions.setChecked(settings.check_permissions_on_startup)
            self.show_tray.setChecked(settings.show_tray_icon)
            self.minimize_to_tray.setChecked(settings.minimize_to_tray)
            self.close_to_tray.setChecked(settings.close_to_tray)
            n = settings.notifications
            self.notify_enabled.setChecked(n.enabled)
            self.notify_detection.setChecked(n.on_detection)
            self.notify_click.setChecked(n.on_click)
            self.notify_state.setChecked(n.on_state_change)
            self.notify_error.setChecked(n.on_error)
            self.debug.setChecked(settings.debug_mode)
            self._sync_enabled()
        finally:
            self._loading = False

    def _sync_enabled(self) -> None:
        self.sensitivity.setEnabled(self.change_detection.isChecked())
        self.roi.setEnabled(self.change_detection.isChecked())
        for widget in (self.notify_detection, self.notify_click, self.notify_state, self.notify_error):
            widget.setEnabled(self.notify_enabled.isChecked())
        for edit in self.hotkey_edits.values():
            edit.setEnabled(self.shortcuts_enabled.isChecked())
        self.minimize_to_tray.setEnabled(self.show_tray.isChecked())
        self.close_to_tray.setEnabled(self.show_tray.isChecked())

    # ------------------------------------------------------------------ apply
    def _schedule(self) -> None:
        if not self._loading:
            self._sync_enabled()
            self._apply_timer.start()

    def _on_interval_preset(self) -> None:
        custom = self.interval.currentData() == -1
        self.custom_interval.setVisible(custom)
        self._schedule()

    def _apply_profile(self) -> None:
        profile = self.controller.profile
        interval = self.interval.currentData()
        if interval == -1:
            interval = self.custom_interval.value()
        data = profile.model_dump()
        data["ocr"].update(
            engine=self.engine.currentData(),
            language=self.language.text().strip() or "eng",
            min_confidence=float(self.min_conf.value()),
            vision_accurate=self.vision_accurate.isChecked(),
            vision_language_correction=self.vision_correction.isChecked(),
            tesseract_path=self.tesseract_path.text().strip() or None,
            tesseract_psm=self.psm.currentData(),
        )
        data["ocr"]["preprocessing"].update(
            grayscale=self.grayscale.isChecked(),
            contrast=self.contrast.isChecked(),
            adaptive_threshold=self.threshold.isChecked(),
            denoise=self.denoise.isChecked(),
            upscale=self.upscale.currentData(),
            background=self.background.currentData(),
        )
        data["performance"].update(
            scan_interval_ms=int(interval),
            capture_resolution=self.capture_res.currentData(),
            change_detection=self.change_detection.isChecked(),
            change_sensitivity_percent=self.sensitivity.value(),
            roi_ocr=self.roi.isChecked(),
            full_refresh_ms=self.full_refresh.value(),
            appear_frames=self.appear.value(),
            disappear_frames=self.disappear.value(),
        )
        data["clicks"].update(
            default_cooldown_ms=self.default_cooldown.value(),
            max_clicks_per_second=self.max_cps.value(),
            max_clicks_per_session=self.max_session.value(),
            revalidate_after_ms=self.revalidate.value(),
            corner_failsafe=self.failsafe.isChecked(),
            confine_to_target=self.confine.isChecked(),
        )
        try:
            updated = Profile.model_validate(data)
        except ValidationError as exc:
            self.error.setText(format_validation_error(exc))
            return
        self.error.setText("")
        if updated.model_dump(exclude={"updated_at"}) != profile.model_dump(exclude={"updated_at"}):
            self.controller.update_profile(updated)

    def _on_dry_run_clicked(self, checked: bool) -> None:
        if not checked:
            answer = QMessageBox.warning(
                self,
                "Enable live clicking?",
                "With dry-run off, ScreenWatcher will really move the mouse and click detected keywords.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.dry_run.setChecked(True)
                return
        self.controller.set_dry_run(checked)

    def _apply_settings(self) -> None:
        if self._loading:
            return
        self._sync_enabled()
        settings = self.controller.settings
        data = settings.model_dump()
        data.update(
            theme=self.theme.currentData(),
            start_minimized=self.start_minimized.isChecked(),
            launch_at_login=self.launch_at_login.isChecked(),
            check_permissions_on_startup=self.check_permissions.isChecked(),
            show_tray_icon=self.show_tray.isChecked(),
            minimize_to_tray=self.minimize_to_tray.isChecked(),
            close_to_tray=self.close_to_tray.isChecked(),
            debug_mode=self.debug.isChecked(),
        )
        data["notifications"].update(
            enabled=self.notify_enabled.isChecked(),
            on_detection=self.notify_detection.isChecked(),
            on_click=self.notify_click.isChecked(),
            on_state_change=self.notify_state.isChecked(),
            on_error=self.notify_error.isChecked(),
        )
        data["shortcuts"] = {
            "enabled": self.shortcuts_enabled.isChecked(),
            "bindings": {action.value: edit.text().strip() for action, edit in self.hotkey_edits.items()},
        }
        try:
            updated = AppSettings.model_validate(data)
        except ValidationError as exc:
            self.error.setText(format_validation_error(exc))
            return
        self.error.setText("")
        if updated != settings:
            self.controller.update_settings(updated)

    # ------------------------------------------------------------------ helpers
    def _show_shortcut_status(self, statuses: list[ShortcutStatus]) -> None:
        for status in statuses:
            widget = self.hotkey_status.get(status.action)
            if widget is None:
                continue
            if status.registered:
                widget.setText("✓ active")
                widget.setStyleSheet("color: #22c55e;")
                widget.setToolTip("")
            elif status.error == "disabled":
                widget.setText("off")
                widget.setStyleSheet("")
            else:
                widget.setText("✗ failed")
                widget.setStyleSheet("color: #ef4444;")
                widget.setToolTip(status.error or "")

    def _browse_tesseract(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Locate the tesseract executable")
        if path:
            self.tesseract_path.setText(path)
            self._schedule()

    def _detect_tesseract(self) -> None:
        install = inspect_tesseract(self.tesseract_path.text().strip() or None)
        if install is None:
            self.tesseract_info.setText("Tesseract not found.\n" + install_instructions())
        else:
            languages = ", ".join(install.languages) or "none"
            bundled = " (bundled)" if install.bundled else ""
            self.tesseract_info.setText(
                f"{install.version} — {install.executable}{bundled}\nLanguages: {languages}"
            )

    @staticmethod
    def _open(path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _run_diagnostics(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Diagnostics")
        dialog.resize(640, 420)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit("Running diagnostics…")
        text.setReadOnly(True)
        layout.addWidget(text)
        copy = button("Copy to clipboard")
        layout.addWidget(copy, 0, Qt.AlignmentFlag.AlignRight)
        job = _DiagJob(self.controller)
        job.signals.done.connect(text.setPlainText)
        copy.clicked.connect(lambda: _copy(text.toPlainText()))
        self._diag_job = job
        QThreadPool.globalInstance().start(job)
        dialog.exec()


def _copy(text: str) -> None:
    from PySide6.QtGui import QGuiApplication

    QGuiApplication.clipboard().setText(text)
