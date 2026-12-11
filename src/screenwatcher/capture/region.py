"""Capture sources: what part of the desktop to grab on each scan."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from screenwatcher.capture.base import WindowInfo
from screenwatcher.core.coordinates import MonitorInfo, Rect, clip_to_monitors

MonitorsProvider = Callable[[], list[MonitorInfo]]


@dataclass(frozen=True, slots=True)
class SourceState:
    region: Rect | None
    window: WindowInfo | None = None
    reason: str | None = None
    note: str | None = None  # informational, e.g. "re-attached to new window"

    @property
    def available(self) -> bool:
        return self.region is not None and not self.region.is_empty


class CaptureSource(ABC):
    """Resolves the desktop rectangle to capture right now."""

    description: str = ""

    @abstractmethod
    def resolve(self) -> SourceState: ...


class DisplaySource(CaptureSource):
    def __init__(self, display_index: int, monitors: MonitorsProvider) -> None:
        self._index = display_index
        self._monitors = monitors
        self.description = f"Display {display_index}"

    def resolve(self) -> SourceState:
        monitors = self._monitors()
        for monitor in monitors:
            if monitor.index == self._index:
                return SourceState(monitor.rect)
        if monitors:
            return SourceState(None, reason=f"Display {self._index} is not connected")
        return SourceState(None, reason="No displays detected")


class RegionSource(CaptureSource):
    def __init__(self, region: Rect, monitors: MonitorsProvider) -> None:
        self._region = region.to_int()
        self._monitors = monitors
        self.description = f"Region {self._region}"

    def resolve(self) -> SourceState:
        visible = clip_to_monitors(self._region, self._monitors())
        if visible is None:
            return SourceState(None, reason="The selected region is not on any connected display")
        return SourceState(visible.to_int())
