"""GUI tests (pytest-qt, offscreen). The desktop is always faked: no real capture, clicks or hotkeys."""

from __future__ import annotations

import csv
import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from fakes import FakeCapture, FakePlatform, ScriptedOcr, coordinate_screen
from screenwatcher.core.coordinates import Rect
from screenwatcher.core.events import ActivityEvent, EventKind, MonitorState
from screenwatcher.core.monitor import MonitorEngine
from screenwatcher.models.configuration import ShortcutAction, Theme
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.keyword import ClickType, KeywordRule, MatchMode, TriggerMode
from screenwatcher.models.profile import MonitorMode, OcrSettings, PreprocessingSettings
from screenwatcher.platform.base import PermissionStatus
from screenwatcher.services.configuration import SettingsService
from screenwatcher.services.profiles import ProfileManager

pytestmark = pytest.mark.gui

WORDS = [OcrWord("Accept", 95, Rect(200, 100, 120, 40)), OcrWord("cookies", 92, Rect(330, 100, 140, 40))]


class App:
    """A fully wired application (controller + main window) on top of a fake desktop."""

    def __init__(self, qtbot, *, platform: FakePlatform | None = None, shortcuts: bool = False) -> None:
        from screenwatcher.ui.controller import AppController
        from screenwatcher.ui.main_window import MainWindow

        self.platform = platform or FakePlatform()
        self.ocr = ScriptedOcr(WORDS)
        self.capture = FakeCapture(coordinate_screen())
        self.engine = MonitorEngine(
            self.platform, capture_factory=lambda _res: self.capture, ocr_factory=lambda _s: self.ocr
        )
        self.profiles = ProfileManager()
        self.settings_service = SettingsService()
        self.controller = AppController(
            self.platform,
            self.engine,
            self.profiles,
            self.settings_service,
            self.settings_service.load(),
            register_shortcuts=shortcuts,
        )
        # Scripted OCR needs colour pixels untouched, and a fast scan interval keeps the tests quick.
        profile = self.controller.profile
        data = profile.model_dump()
        data["ocr"] = OcrSettings(
            min_confidence=0, preprocessing=PreprocessingSettings(grayscale=False, background="light")
        ).model_dump()
        data["performance"].update(scan_interval_ms=20, change_detection=False, full_refresh_ms=0)
        data["clicks"].update(max_clicks_per_second=50, revalidate_after_ms=0)
        data["rules"] = [
            KeywordRule(name="Cookies", pattern="Accept cookies", match_mode=MatchMode.EXACT).model_dump()
        ]
        self.controller.update_profile(self.controller.validate_profile_data(data))
        # Not registered with qtbot: pytest-qt closes registered widgets before fixture teardown, and closing
        # the window while monitoring is active (correctly) asks for confirmation in a modal dialog.
        self.window = MainWindow(self.controller)
        self.window.resize(1200, 800)
        # Keep ScreenWatcher's own window off the fake 1000x800 desktop: the engine masks its own windows
        # out of every frame and refuses to click on them, exactly as it would on a real screen.
        self.window.move(1500, 0)
        self.window.show()

    def close(self) -> None:
        self.window._quitting = True
        self.controller.shutdown()
        self.engine.wait_until_stopped(5)
        self.window.close()
        self.window.deleteLater()


@pytest.fixture
def make_app(qtbot):
    apps: list[App] = []

    def factory(**kwargs) -> App:
        app = App(qtbot, **kwargs)
        apps.append(app)
        return app

    yield factory
    for app in apps:
        app.close()


def test_main_window_pages_and_never_auto_starts(make_app, qtbot):
    app = make_app()
    names = []
    for row in range(app.window.nav.count()):
        app.window.nav.setCurrentRow(row)
        names.append(type(app.window.stack.currentWidget()).__name__)
    assert names == ["DashboardPage", "KeywordsPage", "MonitoringPage", "ActivityLogPage", "SettingsPage"]
    assert app.engine.state is MonitorState.STOPPED
    assert app.window.mode_badge.text() == "DRY RUN"


def test_theme_switching(make_app, qtbot):
    from screenwatcher.ui.themes import current_palette

    app = make_app()
    for theme in (Theme.DARK, Theme.LIGHT):
        app.controller.update_settings(app.controller.settings.model_copy(update={"theme": theme}))
        assert current_palette().name == theme.value
    assert SettingsService().load().theme is Theme.LIGHT


def test_start_dry_run_logs_and_previews_detection(make_app, qtbot):
    app = make_app()
    qtbot.mouseClick(app.window.dashboard.start_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.RUNNING, timeout=3000)
    log_model = app.window.activity_page.model
    qtbot.waitUntil(lambda: any(e.kind is EventKind.DRY_RUN for e in log_model.events), timeout=3000)
    assert app.platform.mouse.clicks == []  # dry-run never clicks
    event = next(e for e in log_model.events if e.kind is EventKind.DRY_RUN)
    assert event.rule_name == "Cookies"
    assert (event.x, event.y) == (335.0, 120.0)

    app.window.nav.setCurrentRow(2)
    qtbot.waitUntil(lambda: app.window.monitoring.preview.snapshot is not None, timeout=3000)
    qtbot.waitUntil(lambda: app.window.monitoring.detections.rowCount() == 1, timeout=3000)
    assert app.window.monitoring.detections.item(0, 3).text() == "(335, 120)"
    assert "Monitoring" in app.window.pill.text()
    assert not app.window.monitoring.preview.grab().isNull()

    qtbot.mouseClick(app.window.header_stop, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.STOPPED, timeout=5000)


def test_disabling_dry_run_requires_confirmation(make_app, qtbot, monkeypatch):
    app = make_app()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    app.window.dashboard.dry_run_button.click()
    assert app.controller.profile.clicks.dry_run is True

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    app.window.dashboard.dry_run_button.click()
    assert app.controller.profile.clicks.dry_run is False
    assert app.window.mode_badge.text() == "LIVE CLICKING"


def test_live_click_reaches_fake_mouse_only(make_app, qtbot):
    app = make_app()
    app.controller.set_dry_run(False)
    assert app.controller.start() is None
    qtbot.waitUntil(lambda: len(app.platform.mouse.clicks) == 1, timeout=3000)
    point, click_type = app.platform.mouse.clicks[0]
    assert (point.x, point.y, click_type) == (335.0, 120.0, ClickType.LEFT)
    app.controller.stop()
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.STOPPED, timeout=5000)


def test_dry_run_cannot_be_disabled_without_accessibility(make_app, qtbot):
    platform = FakePlatform(permissions=PermissionStatus(screen_recording=True, accessibility=False))
    app = make_app(platform=platform)
    app.controller.set_dry_run(False)
    assert app.controller.profile.clicks.dry_run is True


def test_start_refused_without_screen_recording_shows_error(make_app, qtbot):
    platform = FakePlatform(permissions=PermissionStatus(screen_recording=False, accessibility=True))
    app = make_app(platform=platform)
    app.window.dashboard.start_button.click()
    assert app.engine.state is MonitorState.STOPPED
    banner = app.window.dashboard.notice_banner
    assert not banner.isHidden()
    assert "Screen Recording" in banner._text.text()


def test_keyword_rules_crud_and_toggle(make_app, qtbot, monkeypatch):
    from screenwatcher.ui.keywords import KeywordsPage

    app = make_app()
    page = app.window.keywords
    new_rule = KeywordRule(name="Continue", pattern="Continue", trigger=TriggerMode.CONTINUOUS)
    monkeypatch.setattr(KeywordsPage, "_dialog", lambda self, rule: new_rule)
    page.add_button.click()
    assert [r.name for r in app.controller.profile.rules] == ["Cookies", "Continue"]
    assert page.model.rowCount() == 2

    # The checkable "On" column disables a rule.
    index = page.model.index(1, 0)
    assert page.model.setData(index, Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)
    assert app.controller.profile.rules[1].enabled is False

    # Raise priority of the second rule.
    page.table.selectRow(1)
    page.up_button.click()
    assert [r.name for r in app.controller.profile.rules] == ["Continue", "Cookies"]
    assert [r.priority for r in app.controller.profile.rules] == [1, 2]

    page.table.selectRow(0)
    page.duplicate_button.click()
    assert len(app.controller.profile.rules) == 3

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    page.table.selectRow(0)
    page.delete_button.click()
    assert len(app.controller.profile.rules) == 2

    # Persisted (debounced) to disk.
    app.controller._flush_profile()
    stored = ProfileManager().get(app.controller.profile.id)
    assert stored is not None
    assert len(stored.rules) == 2


def test_rule_editor_validates_and_tests_sample(qtbot):
    from screenwatcher.ui.rule_editor import RuleEditorDialog

    dialog = RuleEditorDialog(None, default_cooldown_ms=1500, snapshot_provider=lambda: None)
    qtbot.addWidget(dialog)
    assert dialog.cooldown.value() == 1500

    dialog.pattern.setText("Order #(\\d+")
    dialog.mode.setCurrentIndex(dialog.mode.findData(MatchMode.REGEX))
    dialog._save()
    assert dialog.result_rule is None
    assert "regular expression" in dialog.error.text().lower()

    dialog.pattern.setText(r"Order #\d+")
    dialog.sample.setText("Your Order #12345 shipped")
    dialog._run_test()
    assert "Order #12345" in dialog.test_result.text()

    dialog.click_type.setCurrentIndex(dialog.click_type.findData(ClickType.DOUBLE))
    dialog.offset_x.setValue(12)
    dialog._save()
    rule = dialog.result_rule
    assert rule is not None
    assert rule.match_mode is MatchMode.REGEX
    assert rule.action.click_type is ClickType.DOUBLE
    assert rule.action.offset_x == 12


def test_activity_log_filter_and_export(make_app, qtbot, tmp_path):
    from screenwatcher.ui.activity_log import export_events

    app = make_app()
    page = app.window.activity_page
    page.clear()
    events = [
        ActivityEvent(EventKind.DETECTION, "Detected", rule_name="Cookies", detected_text="Accept cookies"),
        ActivityEvent(EventKind.CLICK, "Clicked", rule_name="Cookies", x=10, y=20, action="left click"),
        ActivityEvent(EventKind.ERROR, "OCR failed"),
    ]
    for event in events:
        app.controller.activity.emit(event)
    assert page.model.rowCount() == 3

    page.filter_combo.setCurrentText("Errors")
    assert page.proxy.rowCount() == 1
    page.filter_combo.setCurrentText("All events")
    page.search.setText("cookies")
    assert page.proxy.rowCount() == 2

    csv_path = tmp_path / "log.csv"
    export_events(page.visible_events(), csv_path)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    assert [r["kind"] for r in rows] == ["detection", "click"]
    assert rows[1]["x"] == "10"
    assert rows[1]["action"] == "left click"

    json_path = tmp_path / "log.json"
    export_events(events, json_path)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(data) == 3
    assert data[2]["message"] == "OCR failed"

    page.clear()
    assert page.model.rowCount() == 0


def test_settings_page_updates_profile(make_app, qtbot):
    app = make_app()
    page = app.window.settings_page
    page.interval.setCurrentIndex(page.interval.findData(500))
    qtbot.waitUntil(lambda: app.controller.profile.performance.scan_interval_ms == 500, timeout=2000)

    page.interval.setCurrentIndex(page.interval.findData(-1))
    page.custom_interval.setValue(75)
    qtbot.waitUntil(lambda: app.controller.profile.performance.scan_interval_ms == 75, timeout=2000)

    page.max_cps.setValue(2.5)
    page.failsafe.setChecked(False)
    qtbot.waitUntil(lambda: app.controller.profile.clicks.max_clicks_per_second == 2.5, timeout=2000)
    assert app.controller.profile.clicks.corner_failsafe is False


def test_settings_dry_run_checkbox_confirmation(make_app, qtbot, monkeypatch):
    app = make_app()
    page = app.window.settings_page
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    page.dry_run.click()
    assert page.dry_run.isChecked()
    assert app.controller.profile.clicks.dry_run is True


def test_global_shortcuts_drive_engine_and_report_failures(make_app, qtbot):
    platform = FakePlatform(failing_hotkeys={"Ctrl+Shift+D"})
    app = make_app(platform=platform, shortcuts=True)
    statuses = app.controller.apply_shortcuts()
    failed = [s for s in statuses if not s.registered]
    assert [s.action for s in failed] == [ShortcutAction.TOGGLE_DRY_RUN]
    assert app.window.settings_page.hotkey_status[ShortcutAction.TOGGLE_DRY_RUN].text() == "✗ failed"
    assert not app.window.dashboard.notice_banner.isHidden()

    hotkeys = platform.hotkeys
    assert hotkeys is not None
    hotkeys.press(ShortcutAction.TOGGLE_MONITORING.value)
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.RUNNING, timeout=3000)
    hotkeys.press(ShortcutAction.EMERGENCY_STOP.value)
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.STOPPED, timeout=3000)
    banner = app.window.dashboard.notice_banner
    qtbot.waitUntil(lambda: "Emergency stop" in banner._text.text(), timeout=2000)


def test_profile_management(make_app, qtbot, tmp_path):
    app = make_app()
    controller = app.controller
    created = controller.create_profile("Work")
    assert controller.profile.id == created.id
    assert app.window.profile_combo.currentText() == "Work"
    controller.rename_profile("Work 2")
    assert app.window.profile_combo.currentText() == "Work 2"
    copy = controller.duplicate_profile("Work copy")
    assert controller.profile.id == copy.id
    assert app.window.profile_combo.count() == 3

    export = tmp_path / "exported.json"
    controller.export_profile(export)
    imported = controller.import_profile(export)
    assert imported.name != "Work copy"
    assert imported.clicks.dry_run is True

    controller.delete_profile()
    assert app.window.profile_combo.count() == 3
    assert app.window.tray.profiles_menu.actions()  # tray profile list follows


def test_monitoring_page_region_and_window_targets(make_app, qtbot):
    from screenwatcher.capture.base import WindowInfo

    window = WindowInfo(42, 100, "TestApp", "Test window", Rect(50, 60, 400, 300), True, False, 0)
    app = make_app(platform=FakePlatform(windows=[window]))
    page = app.window.monitoring
    # Displays come from the engine's capture backend (the fake desktop), not from the real screen.
    assert page.display_combo.count() == 1
    assert "1000×800" in page.display_combo.itemText(0)
    page.set_region(Rect(-200, 10, 300, 150))
    target = app.controller.profile.target
    assert target.mode is MonitorMode.REGION
    assert target.region is not None
    assert target.region.to_rect() == Rect(-200, 10, 300, 150)

    page.mode_buttons[MonitorMode.WINDOW].click()
    assert page.window_list.count() == 1
    page.window_list.item(0).setSelected(True)
    target = app.controller.profile.target
    assert target.mode is MonitorMode.WINDOW
    assert target.window is not None
    assert target.window.app_name == "TestApp"


def test_test_ocr_button_runs_single_analysis(make_app, qtbot):
    app = make_app()
    page = app.window.monitoring
    app.window.nav.setCurrentRow(2)
    page.test_button.click()
    qtbot.waitUntil(lambda: page.preview.snapshot is not None, timeout=5000)
    assert page.detections.rowCount() == 1
    assert "2 words" in page.ocr_summary.text()
    assert app.engine.state is MonitorState.STOPPED
    assert app.platform.mouse.clicks == []


def test_own_windows_are_published_as_exclusion_zones(make_app, qtbot):
    app = make_app()
    app.window.exclusions.publish()
    zones = app.engine.exclusion.get()
    assert zones, "the main window must be excluded from clicking"
    geometry = app.window.frameGeometry()
    assert any(z.contains_rect(Rect(geometry.x() + 1, geometry.y() + 1, 10, 10)) for z in zones)


def test_tray_menu_reflects_state(make_app, qtbot):
    app = make_app()
    tray = app.window.tray
    assert tray.start_action.isEnabled()
    assert not tray.stop_action.isEnabled()
    tray.start_action.trigger()
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.RUNNING, timeout=3000)
    assert tray.stop_action.isEnabled()
    assert not tray.start_action.isEnabled()
    tray.pause_action.trigger()
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.PAUSED, timeout=3000)
    assert tray.start_action.text() == "Resume monitoring"
    tray.dry_run_action.trigger()  # unchecks -> live (accessibility granted in the fake)
    assert app.controller.profile.clicks.dry_run is False
    tray.stop_action.trigger()
    qtbot.waitUntil(lambda: app.engine.state is MonitorState.STOPPED, timeout=5000)
