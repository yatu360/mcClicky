"""Geometry primitives and coordinate-space conversions.

ScreenWatcher works with three coordinate spaces:

``desktop``
    The global coordinate space shared by screen capture *regions* and mouse
    events. On macOS this is Quartz "points" (origin at the top-left of the
    primary display, y pointing down). On Windows the process is per-monitor
    DPI aware, so desktop coordinates are physical pixels of the virtual screen.
    Secondary monitors may have negative coordinates on both platforms.

``frame``
    Pixel coordinates inside a captured image. A Retina capture of a
    ``400 x 300`` point region produces an ``800 x 600`` pixel frame, so the
    frame-to-desktop scale is ``2.0``. The scale is always derived from the
    actual image size rather than assumed.

``logical``
    Qt's device-independent coordinates, used by widgets such as the region
    selector overlay. On macOS these equal desktop points. On Windows Qt keeps
    each screen's native top-left position and divides its size by the screen's
    device pixel ratio, so a conversion per screen is required.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float

    def translated(self, dx: float, dy: float) -> Point:
        return Point(self.x + dx, self.y + dy)

    def rounded(self) -> tuple[int, int]:
        return round(self.x), round(self.y)

    def distance_to(self, other: Point) -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


@dataclass(frozen=True, slots=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @classmethod
    def from_ltrb(cls, left: float, top: float, right: float, bottom: float) -> Rect:
        return cls(left, top, max(0.0, right - left), max(0.0, bottom - top))

    @property
    def left(self) -> float:
        return self.x

    @property
    def top(self) -> float:
        return self.y

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def center(self) -> Point:
        return Point(self.x + self.width / 2.0, self.y + self.height / 2.0)

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    @property
    def is_empty(self) -> bool:
        return self.width <= 0 or self.height <= 0

    def contains(self, point: Point) -> bool:
        """Half-open containment: the right and bottom edges are excluded."""
        return self.left <= point.x < self.right and self.top <= point.y < self.bottom

    def contains_rect(self, other: Rect) -> bool:
        return (
            other.left >= self.left
            and other.top >= self.top
            and other.right <= self.right
            and other.bottom <= self.bottom
        )

    def intersects(self, other: Rect) -> bool:
        return (
            self.left < other.right
            and other.left < self.right
            and self.top < other.bottom
            and other.top < self.bottom
        )

    def intersection(self, other: Rect) -> Rect | None:
        left = max(self.left, other.left)
        top = max(self.top, other.top)
        right = min(self.right, other.right)
        bottom = min(self.bottom, other.bottom)
        if right <= left or bottom <= top:
            return None
        return Rect.from_ltrb(left, top, right, bottom)

    def union(self, other: Rect) -> Rect:
        return Rect.from_ltrb(
            min(self.left, other.left),
            min(self.top, other.top),
            max(self.right, other.right),
            max(self.bottom, other.bottom),
        )

    def translated(self, dx: float, dy: float) -> Rect:
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def expanded(self, dx: float, dy: float | None = None) -> Rect:
        dy = dx if dy is None else dy
        return Rect(self.x - dx, self.y - dy, self.width + 2 * dx, self.height + 2 * dy)

    def scaled(self, sx: float, sy: float | None = None) -> Rect:
        sy = sx if sy is None else sy
        return Rect(self.x * sx, self.y * sy, self.width * sx, self.height * sy)

    def to_int(self) -> Rect:
        """Round outward to whole units so the integer rect covers this one."""
        left = math.floor(self.left + 1e-9)
        top = math.floor(self.top + 1e-9)
        right = math.ceil(self.right - 1e-9)
        bottom = math.ceil(self.bottom - 1e-9)
        return Rect(left, top, right - left, bottom - top)

    def as_int_tuple(self) -> tuple[int, int, int, int]:
        r = self.to_int()
        return int(r.x), int(r.y), int(r.width), int(r.height)

    def __str__(self) -> str:
        return f"({self.x:g}, {self.y:g}, {self.width:g}x{self.height:g})"


def union_all(rects: Iterable[Rect]) -> Rect | None:
    result: Rect | None = None
    for rect in rects:
        result = rect if result is None else result.union(rect)
    return result


@dataclass(frozen=True, slots=True)
class FrameGeometry:
    """Maps between frame pixels and desktop coordinates for one capture."""

    region: Rect
    pixel_width: int
    pixel_height: int

    def __post_init__(self) -> None:
        if self.region.width <= 0 or self.region.height <= 0:
            raise ValueError(f"capture region must have a positive size, got {self.region}")
        if self.pixel_width <= 0 or self.pixel_height <= 0:
            raise ValueError("frame must have a positive pixel size")

    @property
    def scale_x(self) -> float:
        return self.pixel_width / self.region.width

    @property
    def scale_y(self) -> float:
        return self.pixel_height / self.region.height

    def to_desktop(self, point: Point) -> Point:
        return Point(self.region.x + point.x / self.scale_x, self.region.y + point.y / self.scale_y)

    def rect_to_desktop(self, rect: Rect) -> Rect:
        return Rect(
            self.region.x + rect.x / self.scale_x,
            self.region.y + rect.y / self.scale_y,
            rect.width / self.scale_x,
            rect.height / self.scale_y,
        )

    def to_pixels(self, point: Point) -> Point:
        return Point((point.x - self.region.x) * self.scale_x, (point.y - self.region.y) * self.scale_y)

    def rect_to_pixels(self, rect: Rect) -> Rect:
        return Rect(
            (rect.x - self.region.x) * self.scale_x,
            (rect.y - self.region.y) * self.scale_y,
            rect.width * self.scale_x,
            rect.height * self.scale_y,
        )


@dataclass(frozen=True, slots=True)
class MonitorInfo:
    """A physical display described in desktop coordinates."""

    index: int  # 1-based, matching MSS monitor numbering
    rect: Rect
    name: str = ""
    is_primary: bool = False

    @property
    def label(self) -> str:
        primary = " (primary)" if self.is_primary else ""
        name = f" {self.name}" if self.name else ""
        return (
            f"Display {self.index}{name}{primary} — {self.rect.width:g}×{self.rect.height:g}"
            f" at ({self.rect.x:g}, {self.rect.y:g})"
        )


def virtual_desktop(monitors: Sequence[MonitorInfo]) -> Rect | None:
    return union_all(m.rect for m in monitors)


def monitor_at(point: Point, monitors: Sequence[MonitorInfo]) -> MonitorInfo | None:
    for monitor in monitors:
        if monitor.rect.contains(point):
            return monitor
    return None


def clip_to_monitors(rect: Rect, monitors: Sequence[MonitorInfo]) -> Rect | None:
    """Return the bounding box of the parts of ``rect`` that lie on any monitor."""
    return union_all(part for part in (rect.intersection(m.rect) for m in monitors) if part is not None)


def is_near_screen_corner(point: Point, monitors: Sequence[MonitorInfo], margin: float = 2.0) -> bool:
    """True when ``point`` lies within ``margin`` of any monitor corner (failsafe gesture)."""
    for monitor in monitors:
        r = monitor.rect
        for cx, cy in (
            (r.left, r.top),
            (r.right - 1, r.top),
            (r.left, r.bottom - 1),
            (r.right - 1, r.bottom - 1),
        ):
            if abs(point.x - cx) <= margin and abs(point.y - cy) <= margin:
                return True
    return False


@dataclass(frozen=True, slots=True)
class ScreenSpace:
    """Relationship between a Qt screen's logical geometry and desktop coordinates.

    ``desktop_scale`` is the number of desktop units per logical unit: ``1.0`` on
    macOS (both are points) and the device pixel ratio on Windows.
    """

    logical: Rect
    desktop_scale: float = 1.0

    @property
    def desktop_rect(self) -> Rect:
        return Rect(
            self.logical.x,
            self.logical.y,
            self.logical.width * self.desktop_scale,
            self.logical.height * self.desktop_scale,
        )

    def logical_to_desktop(self, point: Point) -> Point:
        return Point(
            self.logical.x + (point.x - self.logical.x) * self.desktop_scale,
            self.logical.y + (point.y - self.logical.y) * self.desktop_scale,
        )

    def desktop_to_logical(self, point: Point) -> Point:
        return Point(
            self.logical.x + (point.x - self.logical.x) / self.desktop_scale,
            self.logical.y + (point.y - self.logical.y) / self.desktop_scale,
        )

    def logical_rect_to_desktop(self, rect: Rect) -> Rect:
        top_left = self.logical_to_desktop(Point(rect.x, rect.y))
        return Rect(top_left.x, top_left.y, rect.width * self.desktop_scale, rect.height * self.desktop_scale)

    def desktop_rect_to_logical(self, rect: Rect) -> Rect:
        top_left = self.desktop_to_logical(Point(rect.x, rect.y))
        return Rect(top_left.x, top_left.y, rect.width / self.desktop_scale, rect.height / self.desktop_scale)


def screen_for_desktop_point(point: Point, screens: Sequence[ScreenSpace]) -> ScreenSpace | None:
    for screen in screens:
        if screen.desktop_rect.contains(point):
            return screen
    return None


def screen_for_logical_point(point: Point, screens: Sequence[ScreenSpace]) -> ScreenSpace | None:
    for screen in screens:
        if screen.logical.contains(point):
            return screen
    return None
