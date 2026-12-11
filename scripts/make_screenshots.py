"""Render README screenshots of the real GUI, offscreen, against a synthetic demo page.

Nothing on the real desktop is captured or clicked: the "screen" is an image drawn here, the platform is a
fake with permissions granted, and the profile stays in dry-run. Apple Vision (or Tesseract) does real OCR.

    QT_QPA_PLATFORM=offscreen python scripts/make_screenshots.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["SCREENWATCHER_DATA_DIR"] = tempfile.mkdtemp(prefix="sw-shots-")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np  # noqa: E402
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from fakes import FakeCapture, FakePlatform  # noqa: E402
from screenwatcher.core.coordinates import MonitorInfo, Rect  # noqa: E402
from screenwatcher.core.monitor import MonitorEngine  # noqa: E402
from screenwatcher.models.configuration import Theme  # noqa: E402
from screenwatcher.models.keyword import ClickAction, KeywordRule, MatchMode, TriggerMode  # noqa: E402
from screenwatcher.services.configuration import SettingsService  # noqa: E402
from screenwatcher.services.profiles import ProfileManager  # noqa: E402

W, H, SCALE = 960, 600, 2


def demo_page() -> np.ndarray:
    image = QImage(W * SCALE, H * SCALE, QImage.Format.Format_ARGB32)
    image.fill(QColor("#eef1f5"))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(SCALE, SCALE)
    p.fillRect(QRectF(0, 0, W, 64), QColor("#1f2937"))
    p.setPen(QColor("white"))
    p.setFont(QFont("Helvetica", 22, QFont.Weight.Bold))
    p.drawText(QRectF(28, 0, 400, 64), Qt.AlignmentFlag.AlignVCenter, "Northwind Store")
    p.setPen(QColor("#111827"))
    p.setFont(QFont("Helvetica", 20))
    p.drawText(QRectF(40, 100, 700, 40), Qt.AlignmentFlag.AlignVCenter, "Order #48213 has shipped")
    p.setFont(QFont("Helvetica", 15))
    p.setPen(QColor("#4b5563"))
    p.drawText(
        QRectF(40, 140, 800, 30), Qt.AlignmentFlag.AlignVCenter, "Estimated delivery: Thursday, 2 parcels"
    )
    # cookie banner
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(QRectF(150, 260, 660, 260), 14, 14)
    p.setPen(QColor("#111827"))
    p.setFont(QFont("Helvetica", 19, QFont.Weight.Bold))
    p.drawText(QRectF(184, 285, 600, 36), Qt.AlignmentFlag.AlignVCenter, "We value your privacy")
    p.setFont(QFont("Helvetica", 14))
    p.setPen(QColor("#4b5563"))
    p.drawText(
        QRectF(184, 325, 600, 28), Qt.AlignmentFlag.AlignVCenter, "We use cookies to improve your experience."
    )
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2563eb"))
    p.drawRoundedRect(QRectF(184, 420, 260, 60), 10, 10)
    p.setBrush(QColor("#e5e7eb"))
    p.drawRoundedRect(QRectF(470, 420, 300, 60), 10, 10)
    p.setFont(QFont("Helvetica", 17, QFont.Weight.Bold))
    p.setPen(QColor("white"))
    p.drawText(QRectF(184, 420, 260, 60), Qt.AlignmentFlag.AlignCenter, "Accept all cookies")
    p.setPen(QColor("#111827"))
    p.drawText(QRectF(470, 420, 300, 60), Qt.AlignmentFlag.AlignCenter, "Manage preferences")
    p.setPen(QPen(QColor("#9ca3af"), 1))
    p.end()
    ptr = image.constBits()
    return np.frombuffer(ptr, np.uint8).reshape(H * SCALE, W * SCALE, 4).copy()


def main() -> int:
    from screenwatcher.ui.controller import AppController
    from screenwatcher.ui.main_window import MainWindow
    from screenwatcher.ui.themes import apply_theme

    app = QApplication(sys.argv[:1])
    page = demo_page()

    def screen(region: Rect) -> np.ndarray:
        x, y, w, h = (round(v * SCALE) for v in region.as_int_tuple())
        return np.ascontiguousarray(page[y : y + h, x : x + w])

    monitors = [MonitorInfo(1, Rect(0, 0, W, H), "Built-in Retina Display", is_primary=True)]
    platform = FakePlatform()
    engine = MonitorEngine(platform, capture_factory=lambda _res: FakeCapture(screen, monitors, scale=SCALE))
    settings_service = SettingsService()
    settings = settings_service.load().model_copy(update={"theme": Theme.DARK})
    controller = AppController(
        platform, engine, ProfileManager(), settings_service, settings, register_shortcuts=False
    )
    profile = controller.profile
    rules = [
        KeywordRule(name="Cookie banner", pattern="Accept all cookies", match_mode=MatchMode.EXACT),
        KeywordRule(
            name="Order number",
            pattern=r"Order #\d+",
            match_mode=MatchMode.REGEX,
            trigger=TriggerMode.DETECTION_ONLY,
        ),
        KeywordRule(
            name="Preferences",
            pattern="preferences",
            trigger=TriggerMode.CONTINUOUS,
            enabled=False,
            action=ClickAction(cooldown_ms=5000),
        ),
    ]
    data = profile.model_dump()
    data["name"] = "Shop checkout"
    data["rules"] = [r.model_dump() for r in rules]
    data["performance"]["scan_interval_ms"] = 100
    controller.rename_profile("Shop checkout")
    controller.update_profile(controller.validate_profile_data(data))
    out = ROOT / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)

    for theme in (Theme.DARK, Theme.LIGHT):
        controller.update_settings(controller.settings.model_copy(update={"theme": theme}))
        apply_theme(app, theme)
        window = MainWindow(controller)
        window.resize(1320, 840)
        window.move(2000, 0)  # off the demo display, like a second monitor
        window.show()
        if theme is Theme.DARK:
            assert controller.start() is None
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
        names = ["dashboard", "keywords", "monitoring", "activity", "settings"]
        for row, name in enumerate(names):
            if theme is Theme.LIGHT and name not in ("dashboard", "monitoring"):
                continue
            window.nav.setCurrentRow(row)
            for _ in range(30):
                app.processEvents()
                time.sleep(0.02)
            window.grab().save(str(out / f"{name}-{theme.value}.png"))
            print("saved", out / f"{name}-{theme.value}.png")
        window._quitting = True
        window.hide()
    controller.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
