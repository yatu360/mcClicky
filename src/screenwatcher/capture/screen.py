"""Capture backends.

``MssCaptureBackend`` works on every platform. On macOS MSS captures at
*nominal* resolution (one pixel per point), which halves OCR fidelity on Retina
displays, so ``QuartzCaptureBackend`` captures at full native resolution with
CoreGraphics instead. Both reuse native resources between captures and return
zero-copy NumPy views where possible.
"""

from __future__ import annotations

import logging
import sys
import threading

import numpy as np

from screenwatcher.capture.base import CaptureBackend, CaptureError
from screenwatcher.core.coordinates import MonitorInfo, Rect
from screenwatcher.models.profile import CaptureResolution

log = logging.getLogger(__name__)


class MssCaptureBackend(CaptureBackend):
    """MSS-based capture with one MSS instance per thread (MSS handles are not shareable)."""

    name = "mss"

    def __init__(self) -> None:
        self._local = threading.local()
        self._instances: list[object] = []
        self._lock = threading.Lock()

    def _mss(self):
        instance = getattr(self._local, "instance", None)
        if instance is None:
            import mss

            factory = getattr(mss, "MSS", None) or mss.mss
            instance = factory()
            self._local.instance = instance
            with self._lock:
                self._instances.append(instance)
        return instance

    def grab(self, region: Rect) -> np.ndarray:
        x, y, w, h = region.as_int_tuple()
        if w <= 0 or h <= 0:
            raise CaptureError(f"invalid capture region {region}")
        try:
            shot = self._mss().grab({"left": x, "top": y, "width": w, "height": h})
        except Exception as exc:
            raise CaptureError(f"screen capture failed: {exc}") from exc
        width, height = shot.size
        return np.frombuffer(shot.raw, dtype=np.uint8).reshape(height, width, 4)

    def monitors(self) -> list[MonitorInfo]:
        try:
            raw = self._mss().monitors
        except Exception as exc:
            raise CaptureError(f"could not enumerate monitors: {exc}") from exc
        result = []
        for index, mon in enumerate(raw[1:], start=1):
            rect = Rect(mon["left"], mon["top"], mon["width"], mon["height"])
            result.append(MonitorInfo(index, rect, is_primary=(mon["left"] == 0 and mon["top"] == 0)))
        if result and not any(m.is_primary for m in result):
            first = result[0]
            result[0] = MonitorInfo(first.index, first.rect, first.name, True)
        return result

    def close(self) -> None:
        instance = getattr(self._local, "instance", None)
        if instance is not None:
            try:
                instance.close()
            except Exception:
                pass
            self._local.instance = None


class QuartzCaptureBackend(CaptureBackend):
    """macOS capture at full backing-store resolution using CoreGraphics."""

    name = "quartz"

    def __init__(self) -> None:
        import Quartz

        self._q = Quartz
        self._mss = MssCaptureBackend()  # monitor enumeration only

    def grab(self, region: Rect) -> np.ndarray:
        q = self._q
        x, y, w, h = region.as_int_tuple()
        if w <= 0 or h <= 0:
            raise CaptureError(f"invalid capture region {region}")
        image = q.CGWindowListCreateImage(
            q.CGRectMake(x, y, w, h),
            q.kCGWindowListOptionOnScreenOnly,
            q.kCGNullWindowID,
            q.kCGWindowImageBoundsIgnoreFraming | q.kCGWindowImageShouldBeOpaque,
        )
        if image is None:
            raise CaptureError(
                "CoreGraphics returned no image. Grant Screen Recording permission in "
                "System Settings → Privacy & Security → Screen & System Audio Recording."
            )
        width = q.CGImageGetWidth(image)
        height = q.CGImageGetHeight(image)
        bytes_per_row = q.CGImageGetBytesPerRow(image)
        if q.CGImageGetBitsPerPixel(image) != 32:
            raise CaptureError("unexpected pixel format from CoreGraphics")
        data = q.CGDataProviderCopyData(q.CGImageGetDataProvider(image))
        buffer = np.frombuffer(data, dtype=np.uint8)
        array = buffer.reshape(height, bytes_per_row // 4, 4)
        if array.shape[1] != width:
            array = array[:, :width]
        return array

    def monitors(self) -> list[MonitorInfo]:
        return self._mss.monitors()

    def close(self) -> None:
        self._mss.close()


def create_capture_backend(resolution: CaptureResolution = CaptureResolution.NATIVE) -> CaptureBackend:
    if sys.platform == "darwin" and resolution is CaptureResolution.NATIVE:
        try:
            return QuartzCaptureBackend()
        except ImportError:
            log.warning("pyobjc Quartz unavailable; falling back to MSS capture")
    return MssCaptureBackend()
