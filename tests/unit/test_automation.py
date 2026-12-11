"""ClickExecutor: every safety gate between a detection and a real click."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import replace

import pytest

from fakes import DEFAULT_MONITORS, FakePlatform
from screenwatcher.capture.base import WindowInfo
from screenwatcher.core.automation import ClickExecutor, ClickOutcome, ClickRequest, click_point
from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.core.safety import ClickRateLimiter, EmergencyStop, ExclusionZones
from screenwatcher.models.detection import Detection
from screenwatcher.models.keyword import ClickAction, ClickType, KeywordRule
from screenwatcher.models.profile import ClickSettings
from screenwatcher.platform.base import PlatformError


class Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


DEFAULT_BOX = Rect(200, 100, 100, 40)


def detection(box: Rect = DEFAULT_BOX) -> Detection:
    return Detection("r1", "Accept", "Accept", "Accept", "Accept", 95, 1.0, box, box)


def make_rule(**action) -> KeywordRule:
    return KeywordRule(id="r1", pattern="Accept", action=ClickAction(**action))


class Harness:
    def __init__(self, platform: FakePlatform | None = None, **settings) -> None:
        self.platform = platform or FakePlatform()
        defaults = {"dry_run": False, "revalidate_after_ms": 0}
        defaults.update(settings)
        self.settings = ClickSettings(**defaults)
        self.clock = Clock()
        self.exclusion = ExclusionZones()
        self.emergency = EmergencyStop()
        self.limiter = ClickRateLimiter(
            self.settings.max_clicks_per_second, self.settings.max_clicks_per_session, clock=self.clock
        )
        self.revalidations: list[Rect] = []
        self.revalidate_result: Detection | Exception | None = None
        self.use_revalidator = True
        self.cancel = threading.Event()

    def _revalidator(self, request, expected, window):
        self.revalidations.append(expected)
        if isinstance(self.revalidate_result, Exception):
            raise self.revalidate_result
        return self.revalidate_result

    def executor(self) -> ClickExecutor:
        return ClickExecutor(
            self.platform,
            settings=lambda: self.settings,
            monitors=lambda: list(DEFAULT_MONITORS),
            exclusion=self.exclusion,
            emergency=self.emergency,
            limiter=self.limiter,
            revalidator=self._revalidator if self.use_revalidator else None,
            clock=self.clock,
        )

    def run(
        self, rule: KeywordRule | None = None, *, det: Detection | None = None, window=None, age: float = 0.0
    ):
        request = ClickRequest(
            rule or make_rule(), det or detection(), self.clock.now - age, Rect(0, 0, 1000, 800), window
        )
        return self.executor().execute(request, self.cancel)


# ----------------------------------------------------------------------------- basics
def test_click_point_applies_offsets():
    assert click_point(detection(), make_rule(offset_x=10, offset_y=-5)) == Point(260, 115)


def test_live_click_at_detection_centre_and_restores_mouse():
    h = Harness()
    h.platform.mouse.set_position(Point(700, 700))
    result = h.run()
    assert result.outcome is ClickOutcome.CLICKED
    assert result.performed
    assert h.platform.mouse.clicks == [(Point(250, 120), ClickType.LEFT)]
    assert h.platform.mouse.moves[-1] == Point(700, 700)
    assert h.limiter.session_count == 1


def test_restore_mouse_disabled():
    h = Harness()
    h.run(make_rule(restore_mouse=False))
    assert h.platform.mouse.moves == []


@pytest.mark.parametrize("click_type", [ClickType.RIGHT, ClickType.DOUBLE])
def test_click_types_forwarded(click_type):
    h = Harness()
    h.run(make_rule(click_type=click_type))
    assert h.platform.mouse.clicks[0][1] is click_type


def test_offsets_applied_to_real_click():
    h = Harness()
    h.run(make_rule(offset_x=30, offset_y=20))
    assert h.platform.mouse.clicks[0][0] == Point(280, 140)


def test_dry_run_never_touches_mouse():
    h = Harness(dry_run=True)
    result = h.run()
    assert result.outcome is ClickOutcome.DRY_RUN
    assert result.performed
    assert result.point == Point(250, 120)
    assert h.platform.mouse.clicks == []
    assert h.platform.mouse.moves == []


def test_mouse_failure_reported():
    h = Harness()

    def boom(point, click_type):
        raise PlatformError("SendInput was blocked")

    h.platform.mouse.click = boom
    result = h.run()
    assert result.outcome is ClickOutcome.FAILED
    assert "blocked" in result.reason


# ----------------------------------------------------------------------------- cancellation
def test_cancel_during_pre_click_delay():
    h = Harness()
    timer = threading.Timer(0.05, h.cancel.set)
    timer.start()
    started = time.perf_counter()
    result = h.run(make_rule(delay_ms=5000))
    assert time.perf_counter() - started < 1.0
    assert result.outcome is ClickOutcome.CANCELLED
    assert h.platform.mouse.clicks == []


def test_already_cancelled():
    h = Harness()
    h.cancel.set()
    assert h.run().outcome is ClickOutcome.CANCELLED


def test_emergency_stop_blocks_click():
    h = Harness()
    h.emergency.trigger("hotkey")
    assert h.run().outcome is ClickOutcome.CANCELLED
    assert h.platform.mouse.clicks == []


def test_emergency_during_delay_blocks_click():
    h = Harness()
    timer = threading.Timer(0.02, lambda: (h.emergency.trigger("hotkey"), h.cancel.set()))
    timer.start()
    assert h.run(make_rule(delay_ms=2000)).outcome is ClickOutcome.CANCELLED
    assert h.platform.mouse.clicks == []


# ----------------------------------------------------------------------------- confinement & self-protection
def test_click_outside_monitored_area_blocked():
    h = Harness()
    result = h.run(make_rule(offset_x=900))
    assert result.outcome is ClickOutcome.BLOCKED
    assert "outside the monitored area" in result.reason


def test_off_monitor_blocked_even_without_confinement():
    h = Harness(confine_to_target=False)
    result = h.run(make_rule(offset_x=1000))
    assert result.outcome is ClickOutcome.BLOCKED
    assert "not on any display" in result.reason


def test_confinement_disabled_allows_click_on_monitor():
    h = Harness(confine_to_target=False)
    request = ClickRequest(make_rule(offset_x=500), detection(), h.clock.now, Rect(0, 0, 300, 200))
    result = h.executor().execute(request, h.cancel)
    assert result.outcome is ClickOutcome.CLICKED


def test_own_window_via_exclusion_zone_blocked():
    h = Harness()
    h.exclusion.set([Rect(200, 100, 200, 200)])
    result = h.run()
    assert result.outcome is ClickOutcome.BLOCKED
    assert "ScreenWatcher window" in result.reason


def test_own_window_via_hit_test_blocked():
    own = WindowInfo(5, os.getpid(), "ScreenWatcher", "Preview", Rect(0, 0, 1000, 800))
    h = Harness(FakePlatform(windows=[own]))
    result = h.run()
    assert result.outcome is ClickOutcome.BLOCKED
    assert "ScreenWatcher window" in result.reason


# ----------------------------------------------------------------------------- window mode
TARGET = WindowInfo(10, 4242, "Safari", "Shop", Rect(100, 50, 600, 500))


def test_window_mode_click_when_target_on_top():
    h = Harness(FakePlatform(windows=[TARGET]))
    assert h.run(window=TARGET).outcome is ClickOutcome.CLICKED


def test_window_closed_blocks():
    h = Harness(FakePlatform())
    result = h.run(window=TARGET)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "closed" in result.reason


def test_window_minimised_blocks():
    h = Harness(FakePlatform(windows=[replace(TARGET, minimized=True, on_screen=False)]))
    result = h.run(window=TARGET)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "no longer visible" in result.reason


def test_occluded_target_blocks():
    cover = WindowInfo(11, 999, "Notes", "Popup", Rect(150, 80, 300, 300))
    platform = FakePlatform(windows=[cover, TARGET])  # cover is in front
    h = Harness(platform)
    result = h.run(window=TARGET)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "covered" in result.reason
    assert "Notes" in result.reason
    assert platform.mouse.clicks == []


def test_window_moved_revalidates_with_translated_box():
    moved = replace(TARGET, bounds=TARGET.bounds.translated(50, 20))
    h = Harness(FakePlatform(windows=[moved]))
    fresh = detection(Rect(250, 120, 100, 40))
    h.revalidate_result = fresh
    result = h.run(window=TARGET)
    assert h.revalidations == [Rect(250, 120, 100, 40)]
    assert result.outcome is ClickOutcome.CLICKED
    assert result.revalidated
    assert h.platform.mouse.clicks[0][0] == Point(300, 140)


def test_window_moved_without_revalidator_blocks():
    moved = replace(TARGET, bounds=TARGET.bounds.translated(50, 20))
    h = Harness(FakePlatform(windows=[moved]))
    h.use_revalidator = False
    result = h.run(window=TARGET)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "moved" in result.reason


def test_platform_click_warning_blocks():
    class ElevatedPlatform(FakePlatform):
        def click_warning(self, window):
            return "Safari runs as administrator"

    h = Harness(ElevatedPlatform(windows=[TARGET]))
    result = h.run(window=TARGET)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "administrator" in result.reason


# ----------------------------------------------------------------------------- revalidation
def test_stale_frame_triggers_revalidation():
    h = Harness(revalidate_after_ms=400)
    h.revalidate_result = detection(Rect(210, 100, 100, 40))
    result = h.run(age=1.0)
    assert len(h.revalidations) == 1
    assert result.revalidated
    assert h.platform.mouse.clicks[0][0] == Point(260, 120)


def test_fresh_frame_skips_revalidation():
    h = Harness(revalidate_after_ms=400)
    h.run(age=0.1)
    assert h.revalidations == []


def test_revalidation_failure_blocks():
    h = Harness(revalidate_after_ms=400)
    h.revalidate_result = None
    result = h.run(age=1.0)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "no longer visible" in result.reason
    assert h.platform.mouse.clicks == []


def test_revalidation_exception_blocks():
    h = Harness(revalidate_after_ms=400)
    h.revalidate_result = RuntimeError("capture failed")
    result = h.run(age=1.0)
    assert result.outcome is ClickOutcome.BLOCKED
    assert "revalidation failed" in result.reason


# ----------------------------------------------------------------------------- failsafe & limits
def test_corner_failsafe_triggers_emergency_stop():
    h = Harness()
    h.platform.mouse.set_position(Point(0, 0))
    result = h.run()
    assert result.outcome is ClickOutcome.CANCELLED
    assert "failsafe" in result.reason
    assert h.emergency.is_set()
    assert h.cancel.is_set()
    assert h.platform.mouse.clicks == []


def test_corner_failsafe_disabled():
    h = Harness(corner_failsafe=False)
    h.platform.mouse.set_position(Point(999, 799))
    assert h.run().outcome is ClickOutcome.CLICKED


def test_rate_limited_outcome():
    h = Harness(max_clicks_per_second=1)
    assert h.run().outcome is ClickOutcome.CLICKED
    result = h.run()
    assert result.outcome is ClickOutcome.RATE_LIMITED
    assert not result.performed
    h.clock.now += 1.5
    assert h.run().outcome is ClickOutcome.CLICKED
    assert len(h.platform.mouse.clicks) == 2


def test_session_limit_outcome():
    h = Harness(max_clicks_per_session=1, max_clicks_per_second=50)
    h.run()
    h.clock.now += 5
    result = h.run()
    assert result.outcome is ClickOutcome.RATE_LIMITED
    assert "session" in result.reason
