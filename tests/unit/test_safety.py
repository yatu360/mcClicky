"""Rate limits, click-storm detection, emergency latch and exclusion zones."""

from __future__ import annotations

from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.core.safety import ClickRateLimiter, EmergencyStop, ExclusionZones, StormGuard


class TestRateLimiter:
    def test_per_second_limit_sliding_window(self):
        limiter = ClickRateLimiter(max_per_second=2, max_per_session=0)
        assert limiter.check(0.0) is None
        limiter.record(0.0)
        limiter.record(0.5)
        assert "rate limit" in limiter.check(0.9)
        assert limiter.check(1.0) is None  # the click at 0.0 left the window

    def test_fractional_limit_means_minimum_interval(self):
        limiter = ClickRateLimiter(max_per_second=0.5, max_per_session=0)
        limiter.record(0.0)
        assert limiter.check(1.9) is not None
        assert limiter.check(2.0) is None

    def test_session_limit(self):
        limiter = ClickRateLimiter(max_per_second=100, max_per_session=3)
        for t in range(3):
            assert limiter.check(t) is None
            limiter.record(t)
        assert limiter.session_exhausted()
        assert "session click limit" in limiter.check(10)
        assert limiter.session_count == 3

    def test_zero_session_limit_is_unlimited(self):
        limiter = ClickRateLimiter(max_per_second=1000, max_per_session=0)
        for t in range(2000):
            limiter.record(t)
        assert not limiter.session_exhausted()
        assert limiter.check(5000) is None

    def test_reset_and_configure(self):
        limiter = ClickRateLimiter(max_per_second=1, max_per_session=1)
        limiter.record(0)
        assert limiter.check(0.1) is not None
        limiter.reset()
        assert limiter.check(0.1) is None
        limiter.configure(5, 10)
        assert limiter.max_per_second == 5
        assert limiter.max_per_session == 10

    def test_uses_clock_when_now_omitted(self):
        clock = [10.0]
        limiter = ClickRateLimiter(1, 0, clock=lambda: clock[0])
        limiter.record()
        assert limiter.check() is not None
        clock[0] = 11.5
        assert limiter.check() is None


class TestStormGuard:
    def test_detects_repeated_limit_hits(self):
        guard = StormGuard(threshold=3, window_s=10)
        assert not guard.record_limit_hit(0)
        assert not guard.record_limit_hit(1)
        assert guard.record_limit_hit(2)

    def test_hits_expire(self):
        guard = StormGuard(threshold=3, window_s=5)
        guard.record_limit_hit(0)
        guard.record_limit_hit(1)
        assert not guard.record_limit_hit(10)
        guard.reset()
        assert not guard.record_limit_hit(11)


class TestEmergencyStop:
    def test_latch(self):
        stop = EmergencyStop()
        assert not stop.is_set()
        assert stop.trigger("hotkey")
        assert not stop.trigger("again")
        assert stop.is_set()
        assert stop.reason == "hotkey"
        stop.clear()
        assert not stop.is_set()
        assert stop.reason == ""


class TestExclusionZones:
    def test_contains_and_intersecting(self):
        zones = ExclusionZones()
        zones.set([Rect(0, 0, 100, 100), Rect(500, 500, 0, 10)])  # empty rect dropped
        assert zones.get() == (Rect(0, 0, 100, 100),)
        assert zones.contains(Point(50, 50))
        assert not zones.contains(Point(150, 50))
        assert zones.intersecting(Rect(90, 90, 50, 50)) == [Rect(0, 0, 100, 100)]
        assert zones.intersecting(Rect(200, 200, 10, 10)) == []
