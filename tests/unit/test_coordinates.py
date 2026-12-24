"""Geometry, Retina/DPI coordinate conversion and multi-monitor handling."""

from __future__ import annotations

import pytest

from screenwatcher.core.coordinates import (
    FrameGeometry,
    MonitorInfo,
    Point,
    Rect,
    ScreenSpace,
    clip_to_monitors,
    is_near_screen_corner,
    monitor_at,
    screen_for_desktop_point,
    screen_for_logical_point,
    union_all,
    virtual_desktop,
)


class TestRect:
    def test_edges_and_center(self):
        r = Rect(10, 20, 30, 40)
        assert (r.left, r.top, r.right, r.bottom) == (10, 20, 40, 60)
        assert r.center == Point(25, 40)
        assert r.area == 1200

    def test_contains_is_half_open(self):
        r = Rect(0, 0, 10, 10)
        assert r.contains(Point(0, 0))
        assert r.contains(Point(9.99, 9.99))
        assert not r.contains(Point(10, 5))
        assert not r.contains(Point(5, 10))

    def test_intersection_union(self):
        a, b = Rect(0, 0, 10, 10), Rect(5, 5, 10, 10)
        assert a.intersects(b)
        assert a.intersection(b) == Rect(5, 5, 5, 5)
        assert a.union(b) == Rect(0, 0, 15, 15)
        assert Rect(0, 0, 5, 5).intersection(Rect(5, 0, 5, 5)) is None
        assert not Rect(0, 0, 5, 5).intersects(Rect(5, 0, 5, 5))

    def test_union_all(self):
        assert union_all([]) is None
        assert union_all([Rect(0, 0, 1, 1), Rect(-5, 3, 1, 1)]) == Rect(-5, 0, 6, 4)

    def test_to_int_rounds_outward(self):
        assert Rect(0.4, 0.6, 10.2, 1.0).to_int() == Rect(0, 0, 11, 2)
        assert Rect(-0.5, -0.5, 1, 1).to_int() == Rect(-1, -1, 2, 2)
        assert Rect(2, 3, 4, 5).as_int_tuple() == (2, 3, 4, 5)

    def test_expand_translate_scale(self):
        r = Rect(10, 10, 10, 10)
        assert r.expanded(2) == Rect(8, 8, 14, 14)
        assert r.expanded(2, 0) == Rect(8, 10, 14, 10)
        assert r.translated(-20, 5) == Rect(-10, 15, 10, 10)
        assert r.scaled(2) == Rect(20, 20, 20, 20)

    def test_from_ltrb_and_contains_rect(self):
        r = Rect.from_ltrb(-10, -10, 10, 10)
        assert r == Rect(-10, -10, 20, 20)
        assert r.contains_rect(Rect(-5, -5, 10, 10))
        assert not r.contains_rect(Rect(-5, -5, 20, 10))
        assert Rect.from_ltrb(5, 5, 0, 0).is_empty


class TestFrameGeometry:
    def test_retina_frame_to_desktop(self):
        # A 400x300 point region captured at 2x is an 800x600 pixel frame.
        geometry = FrameGeometry(Rect(100, 50, 400, 300), 800, 600)
        assert geometry.scale_x == 2.0
        assert geometry.scale_y == 2.0
        assert geometry.to_desktop(Point(200, 100)) == Point(200, 100)
        assert geometry.to_desktop(Point(0, 0)) == Point(100, 50)
        assert geometry.rect_to_desktop(Rect(200, 100, 80, 40)) == Rect(200, 100, 40, 20)

    def test_round_trip(self):
        geometry = FrameGeometry(Rect(-1920, -200, 1920, 1080), 3840, 2160)
        rect = Rect(-1500.5, 100, 50, 25)
        back = geometry.rect_to_desktop(geometry.rect_to_pixels(rect))
        assert back.x == pytest.approx(rect.x)
        assert back.width == pytest.approx(rect.width)
        assert geometry.to_pixels(Point(-1920, -200)) == Point(0, 0)

    def test_standard_dpi_is_identity_scale(self):
        geometry = FrameGeometry(Rect(0, 0, 100, 100), 100, 100)
        assert geometry.to_desktop(Point(10, 20)) == Point(10, 20)

    def test_non_uniform_scale(self):
        geometry = FrameGeometry(Rect(0, 0, 100, 50), 150, 100)
        assert geometry.to_desktop(Point(150, 100)) == Point(100, 50)

    def test_invalid_geometry(self):
        with pytest.raises(ValueError):
            FrameGeometry(Rect(0, 0, 0, 10), 10, 10)
        with pytest.raises(ValueError):
            FrameGeometry(Rect(0, 0, 10, 10), 0, 10)


class TestWindowsDpi:
    def test_logical_to_desktop_at_150_percent(self):
        # Qt keeps the native top-left and divides the size by the device pixel ratio.
        screen = ScreenSpace(Rect(0, 0, 1707, 960), desktop_scale=1.5)
        assert screen.logical_to_desktop(Point(100, 100)) == Point(150, 150)
        assert screen.desktop_rect.width == pytest.approx(2560.5)
        assert screen.logical_rect_to_desktop(Rect(10, 20, 100, 50)) == Rect(15, 30, 150, 75)

    def test_secondary_screen_origin_preserved(self):
        screen = ScreenSpace(Rect(2560, 0, 1280, 720), desktop_scale=1.5)
        assert screen.logical_to_desktop(Point(2560, 0)) == Point(2560, 0)
        assert screen.logical_to_desktop(Point(2660, 100)) == Point(2710, 150)

    def test_round_trip(self):
        screen = ScreenSpace(Rect(-1280, 0, 1280, 720), desktop_scale=1.25)
        p = Point(-1000, 300)
        back = screen.desktop_to_logical(screen.logical_to_desktop(p))
        assert back.x == pytest.approx(p.x)
        assert back.y == pytest.approx(p.y)
        rect = Rect(-900, 100, 200, 50)
        assert screen.desktop_rect_to_logical(screen.logical_rect_to_desktop(rect)) == rect

    def test_mixed_dpi_screen_lookup(self):
        primary = ScreenSpace(Rect(0, 0, 1707, 960), desktop_scale=1.5)  # 2560x1440 @150%
        secondary = ScreenSpace(Rect(2560, 0, 1920, 1080), desktop_scale=1.0)  # 1080p @100%
        screens = [primary, secondary]
        assert screen_for_logical_point(Point(2600, 10), screens) is secondary
        assert screen_for_logical_point(Point(100, 10), screens) is primary
        assert screen_for_desktop_point(Point(2000, 10), screens) is primary  # 2000 < 2560.5
        assert screen_for_desktop_point(Point(3000, 10), screens) is secondary
        # The same logical offset maps to different desktop distances per screen.
        assert primary.logical_to_desktop(Point(100, 0)).x == 150
        assert secondary.logical_to_desktop(Point(2660, 0)).x == 2660

    def test_macos_identity(self):
        screen = ScreenSpace(Rect(0, 0, 1512, 982), desktop_scale=1.0)
        assert screen.logical_to_desktop(Point(123.5, 45)) == Point(123.5, 45)


class TestMultiMonitor:
    MONITORS = [
        MonitorInfo(1, Rect(0, 0, 1920, 1080), is_primary=True),
        MonitorInfo(2, Rect(-1280, -200, 1280, 1024)),  # left of primary, raised
        MonitorInfo(3, Rect(1920, 0, 2560, 1440)),
    ]

    def test_monitor_at_handles_negative_coordinates(self):
        assert monitor_at(Point(-10, -100), self.MONITORS).index == 2
        assert monitor_at(Point(10, 10), self.MONITORS).index == 1
        assert monitor_at(Point(3000, 1300), self.MONITORS).index == 3
        assert monitor_at(Point(-10, 900), self.MONITORS) is None  # below monitor 2
        assert monitor_at(Point(100, 1200), self.MONITORS) is None  # below primary

    def test_virtual_desktop(self):
        assert virtual_desktop(self.MONITORS) == Rect.from_ltrb(-1280, -200, 4480, 1440)
        assert virtual_desktop([]) is None

    def test_clip_to_monitors(self):
        # spans the gap below monitor 2 and part of primary
        clipped = clip_to_monitors(Rect(-100, 700, 300, 500), self.MONITORS)
        assert clipped == Rect.from_ltrb(-100, 700, 200, 1080)
        assert clip_to_monitors(Rect(-2000, 2000, 10, 10), self.MONITORS) is None

    def test_corner_detection_on_every_monitor(self):
        assert is_near_screen_corner(Point(0, 0), self.MONITORS)
        assert is_near_screen_corner(Point(-1280, -200), self.MONITORS)
        assert is_near_screen_corner(Point(-1, 823), self.MONITORS)  # bottom-right of monitor 2
        assert is_near_screen_corner(Point(4479, 1439), self.MONITORS)
        assert is_near_screen_corner(Point(1, 1), self.MONITORS, margin=2)
        assert not is_near_screen_corner(Point(5, 5), self.MONITORS, margin=2)
        assert not is_near_screen_corner(Point(960, 540), self.MONITORS)

    def test_monitor_label(self):
        assert "Display 2" in self.MONITORS[1].label
        assert "(-1280, -200)" in self.MONITORS[1].label
        assert "(primary)" in self.MONITORS[0].label
