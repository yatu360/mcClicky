"""macOS implementation: Quartz window list, CGEvent mouse input, TCC permission checks."""

from __future__ import annotations

import ctypes
import logging
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from screenwatcher.capture.base import WindowInfo
from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.models.keyword import ClickType
from screenwatcher.paths import APP_ID, is_frozen
from screenwatcher.platform.base import (
    HotkeyBackend,
    HotkeyCallback,
    MouseController,
    PermissionKind,
    PermissionStatus,
    PlatformError,
    PlatformServices,
    launch_command,
)

log = logging.getLogger(__name__)

_SETTINGS_URLS = {
    PermissionKind.SCREEN_RECORDING: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    PermissionKind.ACCESSIBILITY: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
}
# Windows that never receive clicks even though they cover the point.
_PASS_THROUGH_OWNERS = {"Window Server"}
MIN_WINDOW_SIZE = 40
# Application windows live below the Dock (layer 20): normal (0), floating / always-on-top (3), modal panels (8)
# and utility windows (19). The Dock, menu bar, status items, pop-up menus and overlays are not selectable targets.
MAX_APP_WINDOW_LAYER = 20


def _load(path: str) -> ctypes.CDLL:
    return ctypes.cdll.LoadLibrary(path)


class MacMouse(MouseController):
    def __init__(self) -> None:
        import Quartz

        self._q = Quartz

    def position(self) -> Point:
        q = self._q
        event = q.CGEventCreate(None)
        loc = q.CGEventGetLocation(event)
        return Point(float(loc.x), float(loc.y))

    def _post(self, event_type: int, point: Point, button: int, click_state: int = 0) -> None:
        q = self._q
        event = q.CGEventCreateMouseEvent(None, event_type, (point.x, point.y), button)
        if event is None:
            raise PlatformError("could not create mouse event")
        if click_state:
            q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, click_state)
        q.CGEventPost(q.kCGHIDEventTap, event)

    def move(self, point: Point) -> None:
        self._post(self._q.kCGEventMouseMoved, point, self._q.kCGMouseButtonLeft)

    def click(self, point: Point, click_type: ClickType) -> None:
        q = self._q
        if click_type is ClickType.RIGHT:
            button, down, up = q.kCGMouseButtonRight, q.kCGEventRightMouseDown, q.kCGEventRightMouseUp
        else:
            button, down, up = q.kCGMouseButtonLeft, q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp
        self.move(point)
        time.sleep(0.01)
        clicks = 2 if click_type is ClickType.DOUBLE else 1
        for state in range(1, clicks + 1):
            self._post(down, point, button, state)
            time.sleep(0.01)
            self._post(up, point, button, state)
            if state < clicks:
                time.sleep(0.04)


class MacPlatform(PlatformServices):
    name = "macos"

    def __init__(self) -> None:
        import Quartz

        self._q = Quartz
        self._mouse = MacMouse()
        self._cg = _load("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        self._cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        self._cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
        self._ax = _load("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        self._ax.AXIsProcessTrusted.restype = ctypes.c_bool

    # -- windows -----------------------------------------------------------------------
    def _info(self, entry) -> WindowInfo | None:
        bounds = entry.get("kCGWindowBounds")
        if not bounds:
            return None
        rect = Rect(float(bounds["X"]), float(bounds["Y"]), float(bounds["Width"]), float(bounds["Height"]))
        return WindowInfo(
            id=int(entry.get("kCGWindowNumber", 0)),
            pid=int(entry.get("kCGWindowOwnerPID", 0)),
            app_name=str(entry.get("kCGWindowOwnerName") or ""),
            title=str(entry.get("kCGWindowName") or ""),
            bounds=rect,
            on_screen=bool(entry.get("kCGWindowIsOnscreen", False)),
            minimized=False,
            layer=int(entry.get("kCGWindowLayer", 0)),
        )

    def _window_list(self, option: int, relative_to: int = 0) -> list:
        q = self._q
        result = q.CGWindowListCopyWindowInfo(option, relative_to or q.kCGNullWindowID)
        return list(result or [])

    def list_windows(self) -> list[WindowInfo]:
        q = self._q
        own = self.own_pid
        windows: list[WindowInfo] = []
        for entry in self._window_list(
            q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements
        ):
            info = self._info(entry)
            if info is None or not 0 <= info.layer < MAX_APP_WINDOW_LAYER or info.pid == own:
                continue
            if float(entry.get("kCGWindowAlpha", 1.0)) <= 0.01:
                continue
            if info.bounds.width < MIN_WINDOW_SIZE or info.bounds.height < MIN_WINDOW_SIZE:
                continue
            windows.append(info)
        return windows

    def get_window(self, window_id: int) -> WindowInfo | None:
        for entry in self._window_list(self._q.kCGWindowListOptionIncludingWindow, window_id):
            if int(entry.get("kCGWindowNumber", -1)) == window_id:
                return self._info(entry)
        return None

    def _is_pass_through(self, entry, info: WindowInfo) -> bool:
        if info.layer < 0 or info.app_name in _PASS_THROUGH_OWNERS:
            return True
        if float(entry.get("kCGWindowAlpha", 1.0)) <= 0.01:
            return True
        # The Dock keeps a full-display, click-through window above normal windows.
        return bool(
            info.app_name == "Dock"
            and info.layer == 20
            and info.bounds.width >= 400
            and info.bounds.height >= 400
        )

    def window_at_point(self, point: Point) -> WindowInfo | None:
        q = self._q
        for entry in self._window_list(q.kCGWindowListOptionOnScreenOnly):
            info = self._info(entry)
            if info is None or not info.bounds.contains(point):
                continue
            if self._is_pass_through(entry, info):
                continue
            return info
        return None

    # -- input -------------------------------------------------------------------------
    @property
    def mouse(self) -> MouseController:
        return self._mouse

    # -- permissions -------------------------------------------------------------------
    def permissions(self) -> PermissionStatus:
        notes = []
        if is_frozen():
            notes.append(
                "Permissions apply to ScreenWatcher.app. Rebuilt or moved apps may need to be re-approved."
            )
        else:
            notes.append(
                "Running from source: permissions apply to the terminal or IDE that launched Python."
            )
        return PermissionStatus(
            screen_recording=bool(self._cg.CGPreflightScreenCaptureAccess()),
            accessibility=bool(self._ax.AXIsProcessTrusted()),
            notes=tuple(notes),
        )

    def request_permission(self, kind: PermissionKind) -> None:
        if kind is PermissionKind.SCREEN_RECORDING:
            self._cg.CGRequestScreenCaptureAccess()
            return
        try:
            from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

            AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
        except ImportError:
            self.open_permission_settings(kind)

    def open_permission_settings(self, kind: PermissionKind) -> None:
        subprocess.run(["/usr/bin/open", _SETTINGS_URLS[kind]], check=False)

    # -- hotkeys -----------------------------------------------------------------------
    def create_hotkey_backend(self, callback: HotkeyCallback) -> HotkeyBackend:
        from screenwatcher.platform.macos_hotkeys import CarbonHotkeyBackend

        return CarbonHotkeyBackend(callback)

    # -- login items -------------------------------------------------------------------
    @property
    def _launch_agent(self) -> Path:
        return Path.home() / "Library" / "LaunchAgents" / f"{APP_ID}.plist"

    def launch_at_login_supported(self) -> bool:
        return True

    def is_launch_at_login_enabled(self) -> bool:
        return self._launch_agent.exists()

    def set_launch_at_login(self, enabled: bool) -> None:
        path = self._launch_agent
        if not enabled:
            path.unlink(missing_ok=True)
            return
        arguments = launch_command()
        executable = Path(sys.executable)
        if is_frozen() and len(executable.parents) >= 3 and executable.parents[2].suffix == ".app":
            arguments = ["/usr/bin/open", "-a", str(executable.parents[2]), "--args", "--minimized"]
        payload = {
            "Label": APP_ID,
            "ProgramArguments": arguments,
            "RunAtLoad": True,
            "ProcessType": "Interactive",
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with tmp.open("wb") as fh:
            plistlib.dump(payload, fh)
        tmp.replace(path)
