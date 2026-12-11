"""Windows implementation using the Win32 API through ctypes.

The process is made per-monitor DPI aware so window rectangles, screen capture
regions and cursor positions are all physical pixels of the virtual screen —
the same "desktop" coordinate space on mixed-DPI setups.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

from screenwatcher.capture.base import WindowInfo
from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.models.keyword import ClickType
from screenwatcher.platform.base import (
    HotkeyBackend,
    HotkeyCallback,
    MouseController,
    PermissionStatus,
    PlatformError,
    PlatformServices,
    launch_command_string,
)

log = logging.getLogger(__name__)

if sys.platform != "win32":  # pragma: no cover - imported only on Windows
    raise ImportError("screenwatcher.platform.windows is only available on Windows")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except OSError:  # pragma: no cover
    dwmapi = None

ULONG_PTR = ctypes.c_size_t
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
GA_ROOT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION_CLASS = 20
INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "ScreenWatcher"


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
_get_window_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
_get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
_get_window_long.restype = ctypes.c_ssize_t
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
if dwmapi is not None:
    dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def ensure_dpi_awareness() -> None:
    """Opt into per-monitor DPI awareness (Qt does this too; repeated calls are harmless)."""
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):  # PER_MONITOR_AWARE_V2
            return
    except AttributeError:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
    except AttributeError:
        pass


def _process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return f"pid {pid}"
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).stem
        return f"pid {pid}"
    finally:
        kernel32.CloseHandle(handle)


def _is_elevated(pid: int) -> bool | None:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    token = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return None
        elevation = wintypes.DWORD()
        size = wintypes.DWORD()
        ok = advapi32.GetTokenInformation(
            token,
            TOKEN_ELEVATION_CLASS,
            ctypes.byref(elevation),
            ctypes.sizeof(elevation),
            ctypes.byref(size),
        )
        return bool(elevation.value) if ok else None
    finally:
        if token:
            kernel32.CloseHandle(token)
        kernel32.CloseHandle(handle)


def _bounds(hwnd: int) -> Rect | None:
    rect = wintypes.RECT()
    if dwmapi is not None:
        hr = dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
        )
        if hr == 0:
            return _rect(rect)
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return _rect(rect)
    return None


def _rect(rect: wintypes.RECT) -> Rect:
    # Win32 returns integer LONGs; desktop coordinates are floats on every platform.
    return Rect.from_ltrb(float(rect.left), float(rect.top), float(rect.right), float(rect.bottom))


def _is_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    cloaked = wintypes.DWORD()
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return hr == 0 and cloaked.value != 0


def _title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


class WindowsMouse(MouseController):
    def position(self) -> Point:
        point = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(point)):
            raise PlatformError("GetCursorPos failed")
        return Point(float(point.x), float(point.y))

    def move(self, point: Point) -> None:
        x, y = point.rounded()
        if not user32.SetCursorPos(x, y):
            raise PlatformError(f"SetCursorPos failed (error {ctypes.get_last_error()})")

    def _send(self, flags: int) -> None:
        event = INPUT(type=INPUT_MOUSE)
        event.u.mi = MOUSEINPUT(0, 0, 0, flags, 0, 0)
        if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
            raise PlatformError(
                f"SendInput was blocked (error {ctypes.get_last_error()}). "
                "Windows blocks input into elevated applications unless ScreenWatcher also runs elevated."
            )

    def click(self, point: Point, click_type: ClickType) -> None:
        self.move(point)
        time.sleep(0.01)
        if click_type is ClickType.RIGHT:
            down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
        else:
            down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
        clicks = 2 if click_type is ClickType.DOUBLE else 1
        for index in range(clicks):
            self._send(down)
            time.sleep(0.01)
            self._send(up)
            if index + 1 < clicks:
                time.sleep(0.04)


class WindowsPlatform(PlatformServices):
    name = "windows"

    def __init__(self) -> None:
        ensure_dpi_awareness()
        self._mouse = WindowsMouse()
        self._names: dict[int, str] = {}
        self._self_elevated = _is_elevated(os.getpid())

    def _name(self, pid: int) -> str:
        name = self._names.get(pid)
        if name is None:
            name = _process_name(pid)
            self._names[pid] = name
        return name

    def _info(self, hwnd: int) -> WindowInfo | None:
        if not hwnd or not user32.IsWindow(hwnd):
            return None
        bounds = _bounds(hwnd)
        if bounds is None:
            return None
        pid = _pid(hwnd)
        minimized = bool(user32.IsIconic(hwnd))
        visible = bool(user32.IsWindowVisible(hwnd)) and not _is_cloaked(hwnd)
        return WindowInfo(
            id=int(hwnd),
            pid=pid,
            app_name=self._name(pid),
            title=_title(hwnd),
            bounds=bounds,
            on_screen=visible and not minimized,
            minimized=minimized,
        )

    def list_windows(self) -> list[WindowInfo]:
        handles: list[int] = []

        def collect(hwnd: int, _lparam: int) -> bool:
            handles.append(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(collect), 0)
        own = self.own_pid
        windows: list[WindowInfo] = []
        for hwnd in handles:
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd) or _is_cloaked(hwnd):
                continue
            ex_style = _get_window_long(hwnd, GWL_EXSTYLE)
            if user32.GetWindow(hwnd, GW_OWNER) and not ex_style & WS_EX_APPWINDOW:
                continue
            if ex_style & WS_EX_TOOLWINDOW and not ex_style & WS_EX_APPWINDOW:
                continue
            if ex_style & WS_EX_NOACTIVATE:
                continue
            if not _title(hwnd):
                continue
            info = self._info(hwnd)
            if info is None or info.pid == own or info.bounds.width < 40 or info.bounds.height < 40:
                continue
            windows.append(info)
        return windows

    def get_window(self, window_id: int) -> WindowInfo | None:
        return self._info(window_id)

    def window_at_point(self, point: Point) -> WindowInfo | None:
        x, y = point.rounded()
        hwnd = user32.WindowFromPoint(wintypes.POINT(x, y))
        if not hwnd:
            return None
        root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        return self._info(root)

    @property
    def mouse(self) -> MouseController:
        return self._mouse

    def permissions(self) -> PermissionStatus:
        notes = ["Windows does not require Screen Recording or Accessibility permissions."]
        if not self._self_elevated:
            notes.append(
                "Clicks into applications running as administrator are blocked unless ScreenWatcher is elevated."
            )
        return PermissionStatus(notes=tuple(notes))

    def click_warning(self, window: WindowInfo | None) -> str | None:
        if window is None or self._self_elevated:
            return None
        if _is_elevated(window.pid):
            return (
                f"{window.app_name} runs as administrator; Windows (UIPI) blocks simulated clicks into it "
                "unless ScreenWatcher is also run as administrator."
            )
        return None

    def create_hotkey_backend(self, callback: HotkeyCallback) -> HotkeyBackend:
        from screenwatcher.platform.windows_hotkeys import WindowsHotkeyBackend

        return WindowsHotkeyBackend(callback)

    def launch_at_login_supported(self) -> bool:
        return True

    def is_launch_at_login_enabled(self) -> bool:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, RUN_VALUE)
                return True
        except OSError:
            return False

    def set_launch_at_login(self, enabled: bool) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, launch_command_string())
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE)
                except FileNotFoundError:
                    pass
