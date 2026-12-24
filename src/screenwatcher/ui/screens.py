"""Conversions between Qt's logical coordinates and ScreenWatcher desktop coordinates."""

from __future__ import annotations

import sys

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QGuiApplication, QScreen

from screenwatcher.core.coordinates import Point, Rect, ScreenSpace, screen_for_desktop_point

# On macOS desktop units are points, exactly like Qt's logical pixels. On Windows the
# process is per-monitor DPI aware, so desktop units are physical pixels.
_USES_PHYSICAL_PIXELS = sys.platform == "win32"


def screen_space(screen: QScreen) -> ScreenSpace:
    g = screen.geometry()
    scale = screen.devicePixelRatio() if _USES_PHYSICAL_PIXELS else 1.0
    return ScreenSpace(Rect(g.x(), g.y(), g.width(), g.height()), scale)


def all_spaces() -> list[tuple[QScreen, ScreenSpace]]:
    return [(screen, screen_space(screen)) for screen in QGuiApplication.screens()]


def qrect_to_rect(rect: QRect) -> Rect:
    return Rect(rect.x(), rect.y(), rect.width(), rect.height())


def logical_rect_to_desktop(rect: QRect, screen: QScreen | None = None) -> Rect:
    screen = screen or QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
    return screen_space(screen).logical_rect_to_desktop(qrect_to_rect(rect))


def desktop_rect_to_logical(rect: Rect) -> QRect:
    spaces = [space for _, space in all_spaces()]
    space = screen_for_desktop_point(rect.center, spaces) or (spaces[0] if spaces else ScreenSpace(rect))
    logical = space.desktop_rect_to_logical(rect)
    return QRect(
        round(logical.x), round(logical.y), max(1, round(logical.width)), max(1, round(logical.height))
    )


def desktop_point_to_logical(point: Point) -> QPoint:
    spaces = [space for _, space in all_spaces()]
    space = screen_for_desktop_point(point, spaces) or (
        spaces[0] if spaces else ScreenSpace(Rect(0, 0, 1, 1))
    )
    logical = space.desktop_to_logical(point)
    return QPoint(round(logical.x), round(logical.y))
