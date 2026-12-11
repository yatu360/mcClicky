"""Event bus, measured statistics, structured logging and data paths."""

from __future__ import annotations

import json
import logging

from screenwatcher.core.events import ActivityEvent, EventBus, EventKind, MonitorState, StateChanged
from screenwatcher.core.stats import EngineStats, RateMeter, RollingAverage
from screenwatcher.logging_setup import JsonFormatter
from screenwatcher.paths import data_dir, profiles_dir, settings_file


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_event_bus_isolates_failing_subscribers():
    bus = EventBus()
    received = []

    def broken(event):
        raise RuntimeError("subscriber bug")

    bus.subscribe(broken)
    unsubscribe = bus.subscribe(received.append)
    event = StateChanged(MonitorState.RUNNING)
    bus.publish(event)
    assert received == [event]
    unsubscribe()
    bus.publish(event)
    assert received == [event]


def test_activity_event_serialisation():
    event = ActivityEvent(EventKind.CLICK, "Left click", rule_name="r", x=1.5, y=2, confidence=97.0)
    data = event.to_dict()
    assert data["kind"] == "click"
    assert data["x"] == 1.5
    assert "T" in data["timestamp"]
    json.dumps(data)


def test_state_labels():
    assert MonitorState.WAITING.label.startswith("Paused")
    assert MonitorState.PAUSED.is_active
    assert not MonitorState.STOPPED.is_active


def test_rolling_average():
    avg = RollingAverage(size=3)
    assert avg.value is None
    for v in (1, 2, 3, 4):
        avg.add(v)
    assert avg.value == 3
    avg.clear()
    assert avg.value is None


def test_rate_meter_measures_actual_rate():
    clock = Clock()
    meter = RateMeter(window_s=5, clock=clock)
    for i in range(11):
        clock.now = i * 0.1
        meter.tick()
    assert abs(meter.rate - 10.0) < 1e-6
    clock.now = 100
    assert meter.rate == 0.0


def test_engine_stats_snapshot():
    clock = Clock()
    stats = EngineStats(clock)
    stats.start()
    stats.increment("clicks", 2)
    stats.capture_ms.add(4.0)
    stats.update(last_detection="x")
    clock.now = 12.5
    snap = stats.snapshot()
    assert snap.session_seconds == 12.5
    assert snap.clicks == 2
    assert snap.avg_capture_ms == 4.0
    assert snap.last_detection == "x"
    stats.stop()
    clock.now = 20
    assert stats.snapshot().session_seconds == 12.5
    assert stats.snapshot().scan_rate == 0.0


def test_json_log_formatter_includes_extras():
    record = logging.LogRecord("sw", logging.WARNING, __file__, 1, "hello %s", ("world",), None)
    record.hotkey = "Ctrl+Shift+S"
    payload = json.loads(JsonFormatter().format(record))
    assert payload["msg"] == "hello world"
    assert payload["level"] == "WARNING"
    assert payload["hotkey"] == "Ctrl+Shift+S"


def test_data_paths_respect_override(isolated_data_dir):
    assert data_dir() == isolated_data_dir
    assert profiles_dir() == isolated_data_dir / "profiles"
    assert settings_file() == isolated_data_dir / "settings.json"
