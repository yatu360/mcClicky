"""Safety primitives: emergency latch, click rate limits, storm detection, self-exclusion."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Sequence

from screenwatcher.core.coordinates import Point, Rect


class EmergencyStop:
    """A latch that, once triggered, stays set until monitoring is explicitly restarted."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = ""
        self._lock = threading.Lock()

    def trigger(self, reason: str) -> bool:
        """Set the latch. Returns True if this call triggered it (False if already set)."""
        with self._lock:
            if self._event.is_set():
                return False
            self._reason = reason
            self._event.set()
            return True

    def is_set(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason

    def clear(self) -> None:
        with self._lock:
            self._event.clear()
            self._reason = ""


class ClickRateLimiter:
    """Enforces a maximum click rate (sliding one-second window) and a per-session cap."""

    def __init__(
        self, max_per_second: float, max_per_session: int, clock: Callable[[], float] = time.monotonic
    ):
        self.max_per_second = max_per_second
        self.max_per_session = max_per_session
        self._clock = clock
        self._recent: deque[float] = deque()
        self._session = 0
        self._last: float | None = None
        self._lock = threading.Lock()

    def configure(self, max_per_second: float, max_per_session: int) -> None:
        with self._lock:
            self.max_per_second = max_per_second
            self.max_per_session = max_per_session

    @property
    def session_count(self) -> int:
        return self._session

    def session_exhausted(self) -> bool:
        return self.max_per_session > 0 and self._session >= self.max_per_session

    def check(self, now: float | None = None) -> str | None:
        now = self._clock() if now is None else now
        with self._lock:
            if self.max_per_session > 0 and self._session >= self.max_per_session:
                return f"session click limit reached ({self.max_per_session})"
            while self._recent and now - self._recent[0] >= 1.0:
                self._recent.popleft()
            if self.max_per_second >= 1.0:
                if len(self._recent) >= int(self.max_per_second):
                    return f"click rate limit ({self.max_per_second:g}/s)"
            elif self._last is not None and now - self._last < 1.0 / self.max_per_second:
                # A fractional limit (e.g. 0.5/s) means at most one click per 1/limit seconds.
                return f"click rate limit ({self.max_per_second:g}/s)"
        return None

    def record(self, now: float | None = None) -> None:
        now = self._clock() if now is None else now
        with self._lock:
            self._recent.append(now)
            self._session += 1
            self._last = now

    def reset(self) -> None:
        with self._lock:
            self._recent.clear()
            self._session = 0
            self._last = None


class StormGuard:
    """Detects runaway click loops: repeated rate-limit hits within a short window."""

    def __init__(self, threshold: int = 3, window_s: float = 10.0) -> None:
        self.threshold = threshold
        self.window_s = window_s
        self._hits: deque[float] = deque()

    def record_limit_hit(self, now: float) -> bool:
        self._hits.append(now)
        while self._hits and now - self._hits[0] > self.window_s:
            self._hits.popleft()
        return len(self._hits) >= self.threshold

    def reset(self) -> None:
        self._hits.clear()


class ExclusionZones:
    """Desktop rectangles occupied by ScreenWatcher's own windows (updated by the UI thread)."""

    def __init__(self) -> None:
        self._rects: tuple[Rect, ...] = ()
        self._lock = threading.Lock()

    def set(self, rects: Sequence[Rect]) -> None:
        with self._lock:
            self._rects = tuple(r for r in rects if not r.is_empty)

    def get(self) -> tuple[Rect, ...]:
        with self._lock:
            return self._rects

    def contains(self, point: Point) -> bool:
        return any(rect.contains(point) for rect in self.get())

    def intersecting(self, region: Rect) -> list[Rect]:
        return [rect for rect in self.get() if rect.intersects(region)]
