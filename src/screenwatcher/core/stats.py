"""Measured performance statistics (never theoretical)."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass


class RollingAverage:
    def __init__(self, size: int = 50) -> None:
        self._values: deque[float] = deque(maxlen=size)
        self._lock = threading.Lock()

    def add(self, value: float) -> None:
        with self._lock:
            self._values.append(value)

    @property
    def value(self) -> float | None:
        with self._lock:
            return sum(self._values) / len(self._values) if self._values else None

    def clear(self) -> None:
        with self._lock:
            self._values.clear()


class RateMeter:
    """Events per second over a sliding time window."""

    def __init__(self, window_s: float = 5.0, clock=time.monotonic) -> None:
        self._window = window_s
        self._clock = clock
        self._times: deque[float] = deque()
        self._lock = threading.Lock()

    def tick(self) -> None:
        now = self._clock()
        with self._lock:
            self._times.append(now)
            self._trim(now)

    def _trim(self, now: float) -> None:
        cutoff = now - self._window
        while self._times and self._times[0] < cutoff:
            self._times.popleft()

    @property
    def rate(self) -> float:
        now = self._clock()
        with self._lock:
            self._trim(now)
            if len(self._times) < 2:
                return 0.0
            span = max(now - self._times[0], 1e-6)
            return (len(self._times) - 1) / span

    def clear(self) -> None:
        with self._lock:
            self._times.clear()


@dataclass(frozen=True, slots=True)
class StatsSnapshot:
    session_seconds: float
    frames_captured: int
    frames_analyzed: int
    frames_dropped: int
    ocr_runs: int
    ocr_skipped: int
    roi_runs: int
    detections: int
    clicks: int
    dry_run_clicks: int
    blocked_clicks: int
    scan_rate: float
    ocr_rate: float
    avg_capture_ms: float | None
    avg_ocr_ms: float | None
    avg_analysis_ms: float | None
    avg_action_latency_ms: float | None
    last_detection: str
    errors: int


class EngineStats:
    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self.started_at: float | None = None
            self.stopped_at: float | None = None
            self.frames_captured = 0
            self.frames_analyzed = 0
            self.frames_dropped = 0
            self.ocr_runs = 0
            self.ocr_skipped = 0
            self.roi_runs = 0
            self.detections = 0
            self.clicks = 0
            self.dry_run_clicks = 0
            self.blocked_clicks = 0
            self.errors = 0
            self.last_detection = ""
            self.capture_ms = RollingAverage()
            self.ocr_ms = RollingAverage()
            self.analysis_ms = RollingAverage()
            self.action_latency_ms = RollingAverage(20)
            self.scan_meter = RateMeter(clock=self._clock)
            self.ocr_meter = RateMeter(clock=self._clock)

    def start(self) -> None:
        self.reset()
        self.started_at = self._clock()

    def stop(self) -> None:
        self.stopped_at = self._clock()

    def update(self, **changes: object) -> None:
        with self._lock:
            for key, value in changes.items():
                setattr(self, key, value)

    def increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            setattr(self, name, getattr(self, name) + amount)

    def snapshot(self) -> StatsSnapshot:
        with self._lock:
            elapsed = 0.0 if self.started_at is None else (self.stopped_at or self._clock()) - self.started_at
            return StatsSnapshot(
                session_seconds=max(0.0, elapsed),
                frames_captured=self.frames_captured,
                frames_analyzed=self.frames_analyzed,
                frames_dropped=self.frames_dropped,
                ocr_runs=self.ocr_runs,
                ocr_skipped=self.ocr_skipped,
                roi_runs=self.roi_runs,
                detections=self.detections,
                clicks=self.clicks,
                dry_run_clicks=self.dry_run_clicks,
                blocked_clicks=self.blocked_clicks,
                scan_rate=self.scan_meter.rate if self.stopped_at is None else 0.0,
                ocr_rate=self.ocr_meter.rate if self.stopped_at is None else 0.0,
                avg_capture_ms=self.capture_ms.value,
                avg_ocr_ms=self.ocr_ms.value,
                avg_analysis_ms=self.analysis_ms.value,
                avg_action_latency_ms=self.action_latency_ms.value,
                last_detection=self.last_detection,
                errors=self.errors,
            )
