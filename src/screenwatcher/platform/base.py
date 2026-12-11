"""Platform abstraction: windows, mouse, permissions, hotkeys and login items.

Everything that touches the real desktop goes through these interfaces so the
engine and UI can be tested with fakes and never click real applications.
"""

from __future__ import annotations

import os
import shlex
import sys
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from screenwatcher.capture.base import WindowInfo
from screenwatcher.core.coordinates import Point
from screenwatcher.models.keyword import ClickType
from screenwatcher.paths import is_frozen
from screenwatcher.platform.keys import Hotkey


class PlatformError(RuntimeError):
    pass


class PermissionKind(StrEnum):
    SCREEN_RECORDING = "screen_recording"
    ACCESSIBILITY = "accessibility"

    @property
    def label(self) -> str:
        return {
            PermissionKind.SCREEN_RECORDING: "Screen Recording",
            PermissionKind.ACCESSIBILITY: "Accessibility",
        }[self]


@dataclass(frozen=True, slots=True)
class PermissionStatus:
    """``None`` means the permission does not exist on this platform."""

    screen_recording: bool | None = None
    accessibility: bool | None = None
    notes: tuple[str, ...] = field(default=())

    @property
    def can_capture(self) -> bool:
        return self.screen_recording is not False

    @property
    def can_click(self) -> bool:
        return self.accessibility is not False

    def missing(self) -> list[PermissionKind]:
        result = []
        if self.screen_recording is False:
            result.append(PermissionKind.SCREEN_RECORDING)
        if self.accessibility is False:
            result.append(PermissionKind.ACCESSIBILITY)
        return result


class MouseController(ABC):
    """Synthesises mouse input in desktop coordinates."""

    @abstractmethod
    def position(self) -> Point: ...

    @abstractmethod
    def move(self, point: Point) -> None: ...

    @abstractmethod
    def click(self, point: Point, click_type: ClickType) -> None: ...


HotkeyCallback = Callable[[str], None]


class HotkeyBackend(ABC):
    """Registers system-wide hotkeys. The callback may run on any thread."""

    @abstractmethod
    def register(self, action_id: str, hotkey: Hotkey) -> str | None:
        """Register a hotkey; return ``None`` on success or an error message."""

    @abstractmethod
    def unregister_all(self) -> None: ...

    def close(self) -> None:
        self.unregister_all()


class PlatformServices(ABC):
    name: str = "unknown"

    # -- windows -----------------------------------------------------------------------
    @abstractmethod
    def list_windows(self) -> list[WindowInfo]:
        """Visible top-level application windows, excluding this process's own windows."""

    @abstractmethod
    def get_window(self, window_id: int) -> WindowInfo | None:
        """Current state of a window, or ``None`` if it no longer exists."""

    @abstractmethod
    def window_at_point(self, point: Point) -> WindowInfo | None:
        """The topmost window that would receive a click at ``point``."""

    # -- input -------------------------------------------------------------------------
    @property
    @abstractmethod
    def mouse(self) -> MouseController: ...

    # -- permissions -------------------------------------------------------------------
    @abstractmethod
    def permissions(self) -> PermissionStatus: ...

    def request_permission(self, kind: PermissionKind) -> None:  # noqa: B027
        """Trigger the OS permission prompt where one exists."""

    def open_permission_settings(self, kind: PermissionKind) -> None:  # noqa: B027
        """Open the relevant system settings pane."""

    def click_warning(self, window: WindowInfo | None) -> str | None:
        """Platform-specific reason clicks into ``window`` may be silently dropped."""
        return None

    # -- hotkeys -----------------------------------------------------------------------
    @abstractmethod
    def create_hotkey_backend(self, callback: HotkeyCallback) -> HotkeyBackend: ...

    # -- login items -------------------------------------------------------------------
    def launch_at_login_supported(self) -> bool:
        return False

    def is_launch_at_login_enabled(self) -> bool:
        return False

    def set_launch_at_login(self, enabled: bool) -> None:
        raise PlatformError("launch at login is not supported on this platform")

    @property
    def own_pid(self) -> int:
        return os.getpid()


def launch_command() -> list[str]:
    """Command line that relaunches ScreenWatcher minimised (used for login items)."""
    if is_frozen():
        return [sys.executable, "--minimized"]
    return [sys.executable, "-m", "screenwatcher", "--minimized"]


def launch_command_string() -> str:
    parts = launch_command()
    if sys.platform == "win32":
        return " ".join(f'"{p}"' if " " in p else p for p in parts)
    return shlex.join(parts)


class UnsupportedPlatform(PlatformServices):
    """Fallback for platforms without native support (e.g. Linux CI)."""

    name = "unsupported"

    class _Mouse(MouseController):
        def position(self) -> Point:
            return Point(0, 0)

        def move(self, point: Point) -> None:
            raise PlatformError("mouse control is not supported on this platform")

        def click(self, point: Point, click_type: ClickType) -> None:
            raise PlatformError("mouse control is not supported on this platform")

    class _Hotkeys(HotkeyBackend):
        def register(self, action_id: str, hotkey: Hotkey) -> str | None:
            return "global shortcuts are not supported on this platform"

        def unregister_all(self) -> None:
            pass

    def __init__(self) -> None:
        self._mouse = self._Mouse()

    def list_windows(self) -> list[WindowInfo]:
        return []

    def get_window(self, window_id: int) -> WindowInfo | None:
        return None

    def window_at_point(self, point: Point) -> WindowInfo | None:
        return None

    @property
    def mouse(self) -> MouseController:
        return self._mouse

    def permissions(self) -> PermissionStatus:
        return PermissionStatus(notes=("Desktop automation is only supported on macOS and Windows.",))

    def create_hotkey_backend(self, callback: HotkeyCallback) -> HotkeyBackend:
        return self._Hotkeys()
