"""Events emitted by the monitoring engine (thread-safe, UI-agnostic)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum


class MonitorState(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    WAITING = "waiting"  # automatically paused: target unavailable
    STOPPING = "stopping"

    @property
    def label(self) -> str:
        return {
            MonitorState.STOPPED: "Stopped",
            MonitorState.STARTING: "Starting…",
            MonitorState.RUNNING: "Monitoring",
            MonitorState.PAUSED: "Paused",
            MonitorState.WAITING: "Paused — waiting for target",
            MonitorState.STOPPING: "Stopping…",
        }[self]

    @property
    def is_active(self) -> bool:
        return self in (
            MonitorState.STARTING,
            MonitorState.RUNNING,
            MonitorState.PAUSED,
            MonitorState.WAITING,
        )


class EventKind(StrEnum):
    DETECTION = "detection"
    CLICK = "click"
    DRY_RUN = "dry_run"
    SKIPPED = "skipped"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ActivityEvent:
    kind: EventKind
    message: str
    timestamp: datetime = field(default_factory=datetime.now)
    rule_name: str = ""
    keyword: str = ""
    detected_text: str = ""
    confidence: float | None = None
    x: float | None = None
    y: float | None = None
    action: str = ""
    latency_ms: float | None = None

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["kind"] = self.kind.value
        data["timestamp"] = self.timestamp.isoformat(timespec="milliseconds")
        return data


@dataclass(frozen=True, slots=True)
class StateChanged:
    state: MonitorState
    reason: str = ""
    at: float = field(default_factory=time.monotonic)


@dataclass(frozen=True, slots=True)
class EmergencyStopped:
    reason: str


Event = ActivityEvent | StateChanged | EmergencyStopped
EventSink = Callable[[Event], None]


class EventBus:
    """Fan-out of engine events to subscribers; subscribers must be thread-safe."""

    def __init__(self) -> None:
        self._subscribers: list[EventSink] = []
        self._lock = threading.Lock()

    def subscribe(self, sink: EventSink) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(sink)

        def unsubscribe() -> None:
            with self._lock:
                if sink in self._subscribers:
                    self._subscribers.remove(sink)

        return unsubscribe

    def publish(self, event: Event) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for sink in subscribers:
            try:
                sink(event)
            except Exception:
                import logging

                logging.getLogger(__name__).exception("event subscriber failed")
