"""Screen capture interfaces and the ``Frame`` type."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np

from screenwatcher.core.coordinates import FrameGeometry, MonitorInfo, Rect


class CaptureError(RuntimeError):
    """Capturing the screen failed (permission denied, display gone, invalid region)."""


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """A top-level application window in desktop coordinates."""

    id: int
    pid: int
    app_name: str
    title: str
    bounds: Rect
    on_screen: bool = True
    minimized: bool = False
    layer: int = 0

    @property
    def label(self) -> str:
        title = self.title or "(untitled)"
        return f"{self.app_name} — {title}"


@dataclass(frozen=True, slots=True)
class Frame:
    """A captured image. ``image`` is BGRA uint8 (H x W x 4); ``region`` is in desktop coordinates."""

    image: np.ndarray
    region: Rect
    timestamp: float  # time.monotonic() when the capture finished
    capture_ms: float
    window: WindowInfo | None = None
    sequence: int = 0
    masked: tuple[Rect, ...] = field(default=())

    @property
    def geometry(self) -> FrameGeometry:
        height, width = self.image.shape[:2]
        return FrameGeometry(self.region, width, height)

    @property
    def scale(self) -> float:
        return self.geometry.scale_x


class CaptureBackend(ABC):
    """Grabs desktop regions. Implementations may keep per-thread native resources."""

    name: str = "base"

    @abstractmethod
    def grab(self, region: Rect) -> np.ndarray:
        """Return a BGRA image of ``region`` (desktop coordinates)."""

    @abstractmethod
    def monitors(self) -> list[MonitorInfo]:
        """Physical monitors in desktop coordinates, 1-based like MSS."""

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release resources owned by the calling thread."""
