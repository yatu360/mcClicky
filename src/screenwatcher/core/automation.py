"""Click execution with safety checks, revalidation and cancellation.

Every click passes through :meth:`ClickExecutor.execute`, which in order:

1. honours cancellation / emergency stop (including during the pre-click delay),
2. re-checks the target window (closed, minimised, moved),
3. revalidates the target with a fresh capture when the frame is stale or the
   window moved,
4. confines the click to the monitored area and to a connected display,
5. refuses to click ScreenWatcher's own windows or anything covering the target,
6. applies the mouse-corner failsafe and click rate limits,
7. clicks (unless in dry-run mode) and optionally restores the mouse position.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum

from screenwatcher.capture.base import WindowInfo
from screenwatcher.core.coordinates import MonitorInfo, Point, Rect, is_near_screen_corner, monitor_at
from screenwatcher.core.safety import ClickRateLimiter, EmergencyStop, ExclusionZones
from screenwatcher.models.detection import Detection
from screenwatcher.models.keyword import KeywordRule
from screenwatcher.models.profile import ClickSettings
from screenwatcher.platform.base import PlatformError, PlatformServices

log = logging.getLogger(__name__)


class ClickOutcome(StrEnum):
    CLICKED = "clicked"
    DRY_RUN = "dry_run"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ClickRequest:
    rule: KeywordRule
    detection: Detection
    frame_timestamp: float
    frame_region: Rect
    window: WindowInfo | None = None

    @property
    def window_mode(self) -> bool:
        return self.window is not None


@dataclass(frozen=True, slots=True)
class ClickResult:
    outcome: ClickOutcome
    reason: str = ""
    point: Point | None = None
    detection: Detection | None = None
    latency_ms: float | None = None
    revalidated: bool = False

    @property
    def performed(self) -> bool:
        """The action counts as fired (really clicked or simulated)."""
        return self.outcome in (ClickOutcome.CLICKED, ClickOutcome.DRY_RUN)


Revalidator = Callable[[ClickRequest, Rect, WindowInfo | None], Detection | None]


def click_point(detection: Detection, rule: KeywordRule) -> Point:
    center = detection.center
    return Point(center.x + rule.action.offset_x, center.y + rule.action.offset_y)


class ClickExecutor:
    def __init__(
        self,
        platform: PlatformServices,
        *,
        settings: Callable[[], ClickSettings],
        monitors: Callable[[], list[MonitorInfo]],
        exclusion: ExclusionZones,
        emergency: EmergencyStop,
        limiter: ClickRateLimiter,
        revalidator: Revalidator | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._platform = platform
        self._settings = settings
        self._monitors = monitors
        self._exclusion = exclusion
        self._emergency = emergency
        self._limiter = limiter
        self._revalidator = revalidator
        self._clock = clock

    def execute(self, request: ClickRequest, cancel: threading.Event) -> ClickResult:
        settings = self._settings()
        rule = request.rule
        if cancel.is_set() or self._emergency.is_set():
            return ClickResult(ClickOutcome.CANCELLED, "monitoring stopped")

        delay_s = rule.action.delay_ms / 1000.0
        if delay_s > 0 and cancel.wait(delay_s):
            return ClickResult(ClickOutcome.CANCELLED, "cancelled during pre-click delay")
        if self._emergency.is_set():
            return ClickResult(ClickOutcome.CANCELLED, "emergency stop")

        detection = request.detection
        current_window: WindowInfo | None = None
        if request.window is not None:
            current_window = self._platform.get_window(request.window.id)
            if current_window is None:
                return ClickResult(ClickOutcome.BLOCKED, "target window closed", detection=detection)
            if current_window.minimized or not current_window.on_screen:
                return ClickResult(
                    ClickOutcome.BLOCKED, "target window is no longer visible", detection=detection
                )

        moved = (
            current_window is not None
            and request.window is not None
            and (current_window.bounds != request.window.bounds)
        )
        age_ms = (self._clock() - request.frame_timestamp) * 1000.0
        stale = settings.revalidate_after_ms > 0 and age_ms > settings.revalidate_after_ms
        revalidated = False
        if stale or moved:
            dx = dy = 0.0
            if moved and current_window is not None and request.window is not None:
                dx = current_window.bounds.x - request.window.bounds.x
                dy = current_window.bounds.y - request.window.bounds.y
            expected = detection.desktop_box.translated(dx, dy)
            if self._revalidator is None:
                if moved:
                    return ClickResult(ClickOutcome.BLOCKED, "target window moved", detection=detection)
            else:
                try:
                    fresh = self._revalidator(request, expected, current_window)
                except Exception as exc:
                    log.exception("revalidation failed")
                    return ClickResult(
                        ClickOutcome.BLOCKED, f"revalidation failed: {exc}", detection=detection
                    )
                if fresh is None:
                    return ClickResult(
                        ClickOutcome.BLOCKED, "target no longer visible at revalidation", detection=detection
                    )
                detection = fresh
                revalidated = True
            if cancel.is_set() or self._emergency.is_set():
                return ClickResult(ClickOutcome.CANCELLED, "monitoring stopped")

        point = click_point(detection, rule)
        reason = self._check_point(point, request, current_window, settings)
        if reason is not None:
            return ClickResult(ClickOutcome.BLOCKED, reason, point, detection, revalidated=revalidated)

        mouse = self._platform.mouse
        if settings.corner_failsafe:
            try:
                position = mouse.position()
            except PlatformError:
                position = None
            if position is not None and is_near_screen_corner(position, self._monitors()):
                self._emergency.trigger("mouse moved to a screen corner (failsafe)")
                cancel.set()
                return ClickResult(
                    ClickOutcome.CANCELLED, "failsafe: mouse in screen corner", point, detection
                )

        now = self._clock()
        limited = self._limiter.check(now)
        if limited is not None:
            return ClickResult(ClickOutcome.RATE_LIMITED, limited, point, detection, revalidated=revalidated)

        if settings.dry_run:
            self._limiter.record(now)
            latency = (self._clock() - request.frame_timestamp) * 1000.0 - rule.action.delay_ms
            return ClickResult(ClickOutcome.DRY_RUN, "dry run", point, detection, latency, revalidated)

        if cancel.is_set() or self._emergency.is_set():
            return ClickResult(ClickOutcome.CANCELLED, "monitoring stopped", point, detection)
        try:
            original = mouse.position() if rule.action.restore_mouse else None
            mouse.click(point, rule.action.click_type)
            self._limiter.record(now)
            if original is not None:
                mouse.move(original)
        except PlatformError as exc:
            return ClickResult(ClickOutcome.FAILED, str(exc), point, detection)
        latency = (self._clock() - request.frame_timestamp) * 1000.0 - rule.action.delay_ms
        return ClickResult(ClickOutcome.CLICKED, "", point, detection, latency, revalidated)

    def _check_point(
        self, point: Point, request: ClickRequest, window: WindowInfo | None, settings: ClickSettings
    ) -> str | None:
        if settings.confine_to_target:
            area = window.bounds if window is not None else request.frame_region
            if not area.contains(point):
                return f"click point ({point.x:.0f}, {point.y:.0f}) is outside the monitored area"
        monitors = self._monitors()
        if monitors and monitor_at(point, monitors) is None:
            return f"click point ({point.x:.0f}, {point.y:.0f}) is not on any display"
        if self._exclusion.contains(point):
            return "click point is over a ScreenWatcher window"
        try:
            hit = self._platform.window_at_point(point)
        except PlatformError:
            hit = None
        if hit is not None and hit.pid == self._platform.own_pid:
            return "click point is over a ScreenWatcher window"
        if window is not None:
            if hit is None or hit.id != window.id:
                covering = hit.label if hit is not None else "another window"
                return f"target window is covered at the click point by {covering}"
            warning = self._platform.click_warning(window)
            if warning:
                return warning
        return None


def translated_detection(detection: Detection, dx: float, dy: float) -> Detection:
    return replace(detection, desktop_box=detection.desktop_box.translated(dx, dy))
