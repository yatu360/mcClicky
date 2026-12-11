"""Application entry point and composition root."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
from collections.abc import Sequence

from screenwatcher import __version__
from screenwatcher.logging_setup import configure_logging
from screenwatcher.paths import data_dir, logs_dir

log = logging.getLogger(__name__)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="screenwatcher", description="Local OCR keyword detection and auto-clicker"
    )
    parser.add_argument("--minimized", action="store_true", help="start hidden in the tray / minimised")
    parser.add_argument("--debug", action="store_true", help="verbose logging for this run")
    parser.add_argument(
        "--self-test", action="store_true", help="check dependencies and OCR, print a report, exit"
    )
    parser.add_argument("--version", action="version", version=f"ScreenWatcher {__version__}")
    # Qt and macOS may pass extra arguments (e.g. -psn_0_12345); ignore anything unknown.
    args, _unknown = parser.parse_known_args(argv)
    return args


def run_self_test() -> int:
    """Headless dependency and OCR check, used by the build scripts and CI."""
    from screenwatcher.platform import create_platform
    from screenwatcher.services.diagnostics import collect

    platform = create_platform()
    report = collect(run_ocr=True, platform=platform)
    print(report.as_text())
    payload = {
        "version": report.version,
        "platform": platform.name,
        "ocr_check": report.ocr_check,
        "problems": report.problems,
    }
    print(json.dumps(payload))
    ok = "PASS" in report.ocr_check
    return 0 if ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    log_file = configure_logging(logs_dir(), debug=args.debug)
    log.info("starting ScreenWatcher", extra={"version": __version__, "log_file": str(log_file)})
    if args.self_test:
        return run_self_test()

    from PySide6.QtCore import QLockFile, Qt, QTimer
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication, QMessageBox

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QApplication.setApplicationName("ScreenWatcher")
    QApplication.setApplicationDisplayName("ScreenWatcher")
    QApplication.setOrganizationName("ScreenWatcher")
    QApplication.setApplicationVersion(__version__)
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)

    from screenwatcher.core.monitor import MonitorEngine
    from screenwatcher.platform import create_platform
    from screenwatcher.services.configuration import SettingsService
    from screenwatcher.services.profiles import ProfileManager
    from screenwatcher.ui.controller import AppController
    from screenwatcher.ui.icons import app_icon
    from screenwatcher.ui.main_window import MainWindow
    from screenwatcher.ui.themes import apply_theme

    app.setWindowIcon(app_icon())
    lock = QLockFile(str(data_dir() / "screenwatcher.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        QMessageBox.information(None, "ScreenWatcher", "ScreenWatcher is already running.")
        return 1

    settings_service = SettingsService()
    settings = settings_service.load()
    if args.debug:
        settings = settings.model_copy(update={"debug_mode": True})
    platform = create_platform()
    profiles = ProfileManager()
    engine = MonitorEngine(platform)
    controller = AppController(platform, engine, profiles, settings_service, settings)
    apply_theme(app, settings.theme)

    hints = QGuiApplication.styleHints()
    window = MainWindow(controller)
    if hasattr(hints, "colorSchemeChanged"):
        hints.colorSchemeChanged.connect(lambda _scheme: window.refresh_theme())
    controller.apply_shortcuts()
    for warning in [settings_service.load_warning, *profiles.warnings]:
        if warning:
            window.dashboard.show_notice(warning, "warning")

    start_hidden = args.minimized or settings.start_minimized
    if start_hidden and settings.show_tray_icon and window.tray.available:
        window.hide()
    elif start_hidden:
        window.showMinimized()
    else:
        window.show()
    QTimer.singleShot(0, window.exclusions.publish)
    window.check_permissions(prompt=settings.check_permissions_on_startup and not start_hidden)

    # Let Ctrl+C in a terminal quit cleanly: Python only handles signals between Qt events.
    signal.signal(signal.SIGINT, lambda *_: window.quit_application())
    heartbeat = QTimer()
    heartbeat.start(250)
    heartbeat.timeout.connect(lambda: None)

    exit_code = app.exec()
    log.info("shutting down")
    controller.shutdown()
    lock.unlock()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
