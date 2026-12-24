"""Global hotkeys on Windows via ``RegisterHotKey`` on a dedicated message-loop thread.

The hotkey thread owns its own message queue, so shortcuts (in particular the
emergency stop) are delivered even when the GUI thread is busy. Registration
calls are marshalled onto that thread because Windows ties hotkeys to the
registering thread.
"""

from __future__ import annotations

import ctypes
import logging
import queue
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

from screenwatcher.platform.base import HotkeyBackend, HotkeyCallback
from screenwatcher.platform.keys import Hotkey, HotkeyParseError

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("Windows hotkeys are only available on Windows")

log = logging.getLogger(__name__)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP = 0x8000
WM_USER = 0x0400
PM_NOREMOVE = 0x0000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL


class WindowsHotkeyBackend(HotkeyBackend):
    def __init__(self, callback: HotkeyCallback) -> None:
        self._callback = callback
        self._requests: queue.Queue[tuple[Callable[[], object], threading.Event, list[object]]] = (
            queue.Queue()
        )
        self._actions: dict[int, str] = {}
        self._next_id = 1
        self._ready = threading.Event()
        self._thread_id = 0
        self._thread = threading.Thread(target=self._run, name="screenwatcher-hotkeys", daemon=True)
        self._thread.start()
        if not self._ready.wait(5):
            raise OSError("hotkey thread failed to start")

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, PM_NOREMOVE)  # create the queue
        self._ready.set()
        while True:
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result in (0, -1):
                break
            if msg.message == WM_HOTKEY:
                action = self._actions.get(int(msg.wParam))
                if action is not None:
                    try:
                        self._callback(action)
                    except Exception:
                        log.exception("hotkey handler failed", extra={"action": action})
            elif msg.message == WM_APP:
                self._drain_requests()
        for hotkey_id in list(self._actions):
            user32.UnregisterHotKey(None, hotkey_id)
        self._actions.clear()

    def _drain_requests(self) -> None:
        while True:
            try:
                func, done, out = self._requests.get_nowait()
            except queue.Empty:
                return
            try:
                out.append(func())
            except Exception as exc:
                out.append(exc)
            done.set()

    def _call(self, func: Callable[[], object]) -> object:
        if threading.get_ident() == self._thread.ident:
            return func()
        done = threading.Event()
        out: list[object] = []
        self._requests.put((func, done, out))
        user32.PostThreadMessageW(self._thread_id, WM_APP, 0, 0)
        if not done.wait(5):
            raise TimeoutError("hotkey thread did not respond")
        result = out[0]
        if isinstance(result, Exception):
            raise result
        return result

    def register(self, action_id: str, hotkey: Hotkey) -> str | None:
        try:
            vk, modifiers = hotkey.windows_code()
        except HotkeyParseError as exc:
            return str(exc)
        hotkey_id = self._next_id
        self._next_id += 1

        def do_register() -> str | None:
            if user32.RegisterHotKey(None, hotkey_id, modifiers, vk):
                self._actions[hotkey_id] = action_id
                return None
            error = ctypes.get_last_error()
            if error == ERROR_HOTKEY_ALREADY_REGISTERED:
                return "already registered by another application or reserved by Windows"
            return f"registration failed (error {error})"

        try:
            return self._call(do_register)  # type: ignore[return-value]
        except (TimeoutError, OSError) as exc:
            return str(exc)

    def unregister_all(self) -> None:
        def do_unregister() -> None:
            for hotkey_id in list(self._actions):
                user32.UnregisterHotKey(None, hotkey_id)
            self._actions.clear()

        if self._thread.is_alive():
            try:
                self._call(do_unregister)
            except TimeoutError:
                log.warning("timed out unregistering hotkeys")

    def close(self) -> None:
        self.unregister_all()
        if self._thread.is_alive():
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(timeout=2)
