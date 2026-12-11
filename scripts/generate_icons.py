"""Generate ScreenWatcher's application and tray icons.

Draws everything with QPainter (no external assets), then writes:

* ``src/screenwatcher/resources/icon.png`` (1024 px) and ``icon_256.png``
* ``src/screenwatcher/resources/tray_{idle,running,paused}.png`` (64 px)
* ``packaging/ScreenWatcher.ico`` (16-256 px, PNG-compressed entries)
* ``packaging/ScreenWatcher.icns`` (via ``iconutil`` on macOS)

Usage::

    python scripts/generate_icons.py
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "src" / "screenwatcher" / "resources"
PACKAGING = ROOT / "packaging"

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
ICNS_SIZES = (16, 32, 128, 256, 512)
STATUS_COLORS = {"idle": "#9ca3af", "running": "#22c55e", "paused": "#f59e0b"}


def _new_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    return image


def _eye_path(cx: float, cy: float, half_width: float, half_height: float) -> QPainterPath:
    """Almond-shaped eye outline made of two quadratic curves."""
    path = QPainterPath()
    path.moveTo(cx - half_width, cy)
    path.quadTo(cx, cy - 2 * half_height, cx + half_width, cy)
    path.quadTo(cx, cy + 2 * half_height, cx - half_width, cy)
    path.closeSubpath()
    return path


def _cursor_path(x: float, y: float, scale: float) -> QPainterPath:
    """Classic arrow pointer with its tip at (x, y)."""
    points = [(0, 0), (0, 17), (4.2, 13.2), (7.2, 20), (10, 18.8), (7.1, 12.2), (12.6, 12.2)]
    path = QPainterPath()
    path.moveTo(x + points[0][0] * scale, y + points[0][1] * scale)
    for px, py in points[1:]:
        path.lineTo(x + px * scale, y + py * scale)
    path.closeSubpath()
    return path


def draw_app_icon(size: int) -> QImage:
    image = _new_image(size)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 1024.0

    # Rounded-square body (macOS-style safe area: 824 px tile in a 1024 canvas).
    margin = 100 * s
    tile = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    radius = 185 * s
    # Soft drop shadow: stacked translucent layers approximate a blur without extra dependencies.
    p.setPen(Qt.PenStyle.NoPen)
    layers = 14
    for i in range(layers, 0, -1):
        grow = i * 3.0 * s
        p.setBrush(QBrush(QColor(20, 12, 60, 7)))
        p.drawRoundedRect(
            tile.adjusted(-grow, -grow + 12 * s, grow, grow + 18 * s), radius + grow, radius + grow
        )

    gradient = QLinearGradient(tile.topLeft(), tile.bottomRight())
    gradient.setColorAt(0.0, QColor("#312e81"))  # indigo-900
    gradient.setColorAt(0.55, QColor("#4f46e5"))  # indigo-600
    gradient.setColorAt(1.0, QColor("#8b5cf6"))  # violet-500
    p.setBrush(QBrush(gradient))
    p.drawRoundedRect(tile, radius, radius)

    # Subtle top highlight.
    highlight = QLinearGradient(tile.topLeft(), QPointF(tile.left(), tile.center().y()))
    highlight.setColorAt(0.0, QColor(255, 255, 255, 46))
    highlight.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.setBrush(QBrush(highlight))
    p.drawRoundedRect(tile, radius, radius)

    cx, cy = size / 2, size / 2 - 10 * s
    white = QColor("#f8fafc")

    # Viewfinder corner brackets.
    bracket_pen = QPen(QColor(255, 255, 255, 210), 34 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    bracket_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(bracket_pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    half, arm = 270 * s, 95 * s
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        corner = QPointF(cx + sx * half, cy + sy * half)
        path = QPainterPath()
        path.moveTo(corner.x(), corner.y() - sy * arm)
        path.lineTo(corner)
        path.lineTo(corner.x() - sx * arm, corner.y())
        p.drawPath(path)

    # Eye outline and iris.
    p.setPen(QPen(white, 30 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.drawPath(_eye_path(cx, cy, 225 * s, 120 * s))
    iris = QRadialGradient(QPointF(cx - 22 * s, cy - 22 * s), 110 * s)
    iris.setColorAt(0.0, QColor("#c4b5fd"))
    iris.setColorAt(1.0, QColor("#7c3aed"))
    p.setPen(QPen(white, 18 * s))
    p.setBrush(QBrush(iris))
    p.drawEllipse(QPointF(cx, cy), 88 * s, 88 * s)

    # Crosshair through the pupil.
    p.setPen(QPen(white, 14 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    gap, reach = 30 * s, 62 * s
    p.drawLine(QPointF(cx - reach, cy), QPointF(cx - gap, cy))
    p.drawLine(QPointF(cx + gap, cy), QPointF(cx + reach, cy))
    p.drawLine(QPointF(cx, cy - reach), QPointF(cx, cy - gap))
    p.drawLine(QPointF(cx, cy + gap), QPointF(cx, cy + reach))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(white))
    p.drawEllipse(QPointF(cx, cy), 13 * s, 13 * s)

    # Click accent: pointer with ripple at the lower right.
    tip = QPointF(cx + 150 * s, cy + 150 * s)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for r, alpha in ((52, 200), (86, 120)):
        p.setPen(QPen(QColor(253, 224, 71, alpha), 14 * s))
        p.drawEllipse(tip, r * s, r * s)
    cursor = _cursor_path(tip.x(), tip.y(), 9.2 * s)
    p.setPen(
        QPen(
            QColor("#1e1b4b"),
            12 * s,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    p.setBrush(QBrush(QColor("#fde047")))
    p.drawPath(cursor)
    p.end()
    return image


def draw_tray_icon(state: str, size: int = 64) -> QImage:
    """Monochrome-friendly eye glyph with a coloured status dot."""
    image = _new_image(size)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 64.0
    glyph = QColor("#1f2937") if state == "idle" else QColor("#111827")
    cx, cy = 28 * s, 30 * s
    p.setPen(QPen(glyph, 4.2 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(QBrush(QColor(255, 255, 255, 235)))
    p.drawPath(_eye_path(cx, cy, 24 * s, 13 * s))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(glyph))
    p.drawEllipse(QPointF(cx, cy), 8 * s, 8 * s)
    p.setBrush(QBrush(QColor(255, 255, 255)))
    p.drawEllipse(QPointF(cx - 2.6 * s, cy - 2.6 * s), 2.4 * s, 2.4 * s)
    # Status dot with a white ring so it reads on dark and light menu bars.
    dot = QPointF(49 * s, 49 * s)
    p.setBrush(QBrush(QColor(255, 255, 255)))
    p.drawEllipse(dot, 12 * s, 12 * s)
    p.setBrush(QBrush(QColor(STATUS_COLORS[state])))
    p.drawEllipse(dot, 9 * s, 9 * s)
    p.end()
    return image


def _png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("PNG encoding failed")
    buffer.close()
    return bytes(data.data())


def write_ico(master: QImage, path: Path) -> None:
    """Assemble a multi-resolution .ico with PNG-compressed entries (supported since Vista)."""
    entries = []
    for size in ICO_SIZES:
        scaled = master.scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        entries.append((size, _png_bytes(scaled)))
    header = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    directory = b""
    payload = b""
    for size, png in entries:
        dim = 0 if size >= 256 else size
        directory += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(payload))
        payload += png
    path.write_bytes(header + directory + payload)


def write_icns(master: QImage, path: Path) -> bool:
    iconutil = shutil.which("iconutil")
    if sys.platform != "darwin" or iconutil is None:
        print("iconutil unavailable; skipping .icns (macOS only)")
        return False
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "ScreenWatcher.iconset"
        iconset.mkdir()
        for size in ICNS_SIZES:
            for factor, suffix in ((1, ""), (2, "@2x")):
                px = size * factor
                scaled = master.scaled(
                    px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                if not scaled.save(str(iconset / f"icon_{size}x{size}{suffix}.png"), "PNG"):
                    raise RuntimeError(f"could not write {size}{suffix} iconset entry")
        subprocess.run([iconutil, "-c", "icns", str(iconset), "-o", str(path)], check=True)
    return True


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841 - QPainter on QImage needs a Gui app
    RESOURCES.mkdir(parents=True, exist_ok=True)
    PACKAGING.mkdir(parents=True, exist_ok=True)

    master = draw_app_icon(1024)
    outputs = []
    for name, image in (
        ("icon.png", master),
        ("icon_256.png", draw_app_icon(256)),
        *((f"tray_{state}.png", draw_tray_icon(state)) for state in STATUS_COLORS),
    ):
        target = RESOURCES / name
        if not image.save(str(target), "PNG"):
            raise RuntimeError(f"could not write {target}")
        outputs.append(target)

    ico = PACKAGING / "ScreenWatcher.ico"
    write_ico(master, ico)
    outputs.append(ico)
    icns = PACKAGING / "ScreenWatcher.icns"
    if write_icns(master, icns):
        outputs.append(icns)

    for path in outputs:
        print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
