"""Application-window capture source with movement tracking and re-attachment."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from screenwatcher.capture.base import WindowInfo
from screenwatcher.capture.region import CaptureSource, MonitorsProvider, SourceState
from screenwatcher.core.coordinates import clip_to_monitors
from screenwatcher.models.profile import WindowTarget

if TYPE_CHECKING:
    from screenwatcher.platform.base import PlatformServices

log = logging.getLogger(__name__)

MIN_VISIBLE_FRACTION = 0.3


def _same_app(info: WindowInfo, target: WindowTarget) -> bool:
    return info.app_name.casefold() == target.app_name.casefold()


def find_window(target: WindowTarget, platform: PlatformServices) -> WindowInfo | None:
    """Locate the target window: by id first, then by application name and title."""
    if target.window_id is not None:
        info = platform.get_window(target.window_id)
        if info is not None and _same_app(info, target):
            return info
    candidates = [w for w in platform.list_windows() if _same_app(w, target)]
    if not candidates:
        return None
    if target.title:
        exact = [w for w in candidates if w.title == target.title]
        if exact:
            return exact[0]
        if target.match_title:
            return None
    return candidates[0] if len(candidates) == 1 or not target.match_title else None


class WindowSource(CaptureSource):
    def __init__(self, target: WindowTarget, platform: PlatformServices, monitors: MonitorsProvider) -> None:
        self._target = target
        self._platform = platform
        self._monitors = monitors
        self._window_id = target.window_id
        self.description = target.label

    @property
    def window_id(self) -> int | None:
        return self._window_id

    def resolve(self) -> SourceState:
        info: WindowInfo | None = None
        note = None
        if self._window_id is not None:
            info = self._platform.get_window(self._window_id)
            if info is not None and not _same_app(info, self._target):
                info = None  # the id was recycled by another application
        if info is None:
            replacement = find_window(self._target.model_copy(update={"window_id": None}), self._platform)
            if replacement is not None:
                if self._window_id is not None:
                    note = f"Re-attached to {replacement.label}"
                self._window_id = replacement.id
                info = replacement
        if info is None:
            return SourceState(None, reason=f"Target window closed: {self._target.label}")
        if info.minimized:
            return SourceState(None, window=info, reason="Target window is minimised")
        if not info.on_screen:
            return SourceState(
                None, window=info, reason="Target window is hidden, minimised or on another Space"
            )
        visible = clip_to_monitors(info.bounds, self._monitors())
        if visible is None or visible.area < MIN_VISIBLE_FRACTION * max(1.0, info.bounds.area):
            return SourceState(None, window=info, reason="Target window is mostly off-screen")
        return SourceState(visible.to_int(), window=info, note=note)
