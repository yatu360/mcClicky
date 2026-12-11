"""Test doubles for the desktop: nothing here touches the real screen or mouse."""

from __future__ import annotations

import threading
from collections.abc import Callable

import numpy as np

from screenwatcher.capture.base import CaptureBackend, WindowInfo
from screenwatcher.core.coordinates import MonitorInfo, Point, Rect
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.keyword import ClickType
from screenwatcher.ocr.base import OcrEngine
from screenwatcher.platform.base import (
    HotkeyBackend,
    HotkeyCallback,
    MouseController,
    PermissionStatus,
    PlatformServices,
)
from screenwatcher.platform.keys import Hotkey

DEFAULT_MONITORS = [MonitorInfo(1, Rect(0, 0, 1000, 800), is_primary=True)]


class FakeMouse(MouseController):
    def __init__(self, position: Point | None = None) -> None:
        self._position = Point(500, 400) if position is None else position
        self.clicks: list[tuple[Point, ClickType]] = []
        self.moves: list[Point] = []
        self.lock = threading.Lock()

    def position(self) -> Point:
        return self._position

    def set_position(self, point: Point) -> None:
        self._position = point

    def move(self, point: Point) -> None:
        with self.lock:
            self.moves.append(point)
            self._position = point

    def click(self, point: Point, click_type: ClickType) -> None:
        with self.lock:
            self.clicks.append((point, click_type))
            self._position = point


class FakeHotkeys(HotkeyBackend):
    def __init__(self, callback: HotkeyCallback, fail: set[str] | None = None) -> None:
        self.callback = callback
        self.fail = fail or set()
        self.registered: dict[str, Hotkey] = {}

    def register(self, action_id: str, hotkey: Hotkey) -> str | None:
        if hotkey.format() in self.fail:
            return "already registered by another application"
        self.registered[action_id] = hotkey
        return None

    def unregister_all(self) -> None:
        self.registered.clear()

    def press(self, action_id: str) -> None:
        self.callback(action_id)


class FakePlatform(PlatformServices):
    name = "fake"

    def __init__(
        self,
        *,
        windows: list[WindowInfo] | None = None,
        permissions: PermissionStatus | None = None,
        failing_hotkeys: set[str] | None = None,
    ) -> None:
        self.mouse_impl = FakeMouse()
        self.windows: dict[int, WindowInfo] = {w.id: w for w in windows or []}
        self.z_order: list[int] = [w.id for w in windows or []]  # front first
        self._permissions = permissions or PermissionStatus(screen_recording=True, accessibility=True)
        self.failing_hotkeys = failing_hotkeys or set()
        self.hotkeys: FakeHotkeys | None = None
        self.point_owner: Callable[[Point], WindowInfo | None] | None = None

    def list_windows(self) -> list[WindowInfo]:
        return [w for w in self.windows.values() if w.on_screen and not w.minimized]

    def get_window(self, window_id: int) -> WindowInfo | None:
        return self.windows.get(window_id)

    def window_at_point(self, point: Point) -> WindowInfo | None:
        if self.point_owner is not None:
            return self.point_owner(point)
        for window_id in self.z_order:
            window = self.windows.get(window_id)
            if window and window.on_screen and not window.minimized and window.bounds.contains(point):
                return window
        return None

    @property
    def mouse(self) -> FakeMouse:
        return self.mouse_impl

    def permissions(self) -> PermissionStatus:
        return self._permissions

    def set_permissions(self, status: PermissionStatus) -> None:
        self._permissions = status

    def create_hotkey_backend(self, callback: HotkeyCallback) -> HotkeyBackend:
        self.hotkeys = FakeHotkeys(callback, self.failing_hotkeys)
        return self.hotkeys


class FakeCapture(CaptureBackend):
    """Returns images from a callable so tests can change the 'screen' over time."""

    name = "fake"

    def __init__(
        self,
        screen: Callable[[Rect], np.ndarray] | None = None,
        monitors: list[MonitorInfo] | None = None,
        scale: float = 1.0,
    ) -> None:
        self._screen = screen
        self._monitors = monitors or DEFAULT_MONITORS
        self.scale = scale
        self.grabs: list[Rect] = []
        self.closed = False

    def grab(self, region: Rect) -> np.ndarray:
        self.grabs.append(region)
        if self._screen is not None:
            return self._screen(region)
        h = max(1, round(region.height * self.scale))
        w = max(1, round(region.width * self.scale))
        return np.full((h, w, 4), 255, np.uint8)

    def monitors(self) -> list[MonitorInfo]:
        return list(self._monitors)

    def close(self) -> None:
        self.closed = True


class ScriptedOcr(OcrEngine):
    """An OCR engine whose output is controlled by the test.

    ``words`` are in global pixel coordinates (desktop x scale). Images come
    from :func:`coordinate_screen`, where every pixel encodes its own global
    position, so the engine can tell which part of the screen it was given
    (full frame, region-of-interest crop or revalidation capture) and return
    only the words inside it, like a real engine would. Use with
    ``PreprocessingSettings(grayscale=False, background="light")`` so the
    colour coding reaches the engine untouched.
    """

    name = "scripted"
    accepts_color = True

    def __init__(self, words: list[OcrWord] | None = None) -> None:
        self.words: list[OcrWord] = list(words or [])
        self.calls = 0
        self.origins: list[tuple[int, int, int, int]] = []
        self.block: threading.Event | None = None
        self.started = threading.Event()
        self.lock = threading.Lock()

    def set_words(self, words: list[OcrWord]) -> None:
        with self.lock:
            self.words = list(words)

    def recognize_image(self, image: np.ndarray) -> list[OcrWord]:
        self.calls += 1
        self.started.set()
        if self.block is not None:
            self.block.wait(10)
        with self.lock:
            words = list(self.words)
        ox, oy = decode_origin(image)
        height, width = image.shape[:2]
        self.origins.append((ox, oy, width, height))
        bounds = Rect(ox, oy, width, height)
        return [w.translated(-ox, -oy) for w in words if bounds.contains_rect(w.box)]


def decode_origin(image: np.ndarray) -> tuple[int, int]:
    b, g, r = (int(v) for v in image[0, 0, :3])
    return b + 256 * (r % 16), g + 256 * (r // 16)


def coordinate_screen(scale: float = 1.0) -> Callable[[Rect], np.ndarray]:
    """A fake screen whose pixels encode their global pixel coordinates (up to 4096 px)."""

    def grab(region: Rect) -> np.ndarray:
        h = max(1, round(region.height * scale))
        w = max(1, round(region.width * scale))
        ox, oy = round(region.x * scale), round(region.y * scale)
        xs = (np.arange(w) + ox).astype(np.int64)
        ys = (np.arange(h) + oy).astype(np.int64)
        image = np.empty((h, w, 4), np.uint8)
        image[..., 0] = (xs % 256)[None, :]
        image[..., 1] = (ys % 256)[:, None]
        image[..., 2] = ((xs // 256) % 16)[None, :] + 16 * ((ys // 256) % 16)[:, None]
        image[..., 3] = 255
        return image

    return grab
