"""Global hotkeys on macOS via Carbon ``RegisterEventHotKey``.

Carbon hotkeys need no Accessibility or Input Monitoring permission, are
delivered through the application's main run loop (which Qt drives), and the
``kEventHotKeyExclusive`` option makes registration fail when another
application already owns the combination, so conflicts can be reported.
"""

from __future__ import annotations

import ctypes
import logging
import threading

from screenwatcher.platform.base import HotkeyBackend, HotkeyCallback
from screenwatcher.platform.keys import Hotkey, HotkeyParseError

log = logging.getLogger(__name__)


def _fourcc(code: str) -> int:
    return int.from_bytes(code.encode("ascii"), "big")


K_EVENT_CLASS_KEYBOARD = _fourcc("keyb")
K_EVENT_HOTKEY_PRESSED = 5
K_EVENT_PARAM_DIRECT_OBJECT = _fourcc("----")
TYPE_EVENT_HOTKEY_ID = _fourcc("hkid")
K_EVENT_HOTKEY_EXCLUSIVE = 1 << 0
SIGNATURE = _fourcc("SWch")
ERRORS = {
    -9878: "already registered by another application",
    -9879: "invalid hotkey",
}


class EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


EventHandlerProc = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class CarbonHotkeyBackend(HotkeyBackend):
    def __init__(self, callback: HotkeyCallback) -> None:
        self._callback = callback
        self._carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
        c = self._carbon
        c.GetApplicationEventTarget.restype = ctypes.c_void_p
        c.InstallEventHandler.argtypes = [
            ctypes.c_void_p,
            EventHandlerProc,
            ctypes.c_ulong,
            ctypes.POINTER(EventTypeSpec),
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        c.InstallEventHandler.restype = ctypes.c_int32
        c.RemoveEventHandler.argtypes = [ctypes.c_void_p]
        c.RemoveEventHandler.restype = ctypes.c_int32
        c.RegisterEventHotKey.argtypes = [
            ctypes.c_uint32,
            ctypes.c_uint32,
            EventHotKeyID,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        c.RegisterEventHotKey.restype = ctypes.c_int32
        c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        c.UnregisterEventHotKey.restype = ctypes.c_int32
        c.GetEventParameter.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        c.GetEventParameter.restype = ctypes.c_int32

        self._refs: dict[int, ctypes.c_void_p] = {}
        self._actions: dict[int, str] = {}
        self._next_id = 1
        self._handler_ref = ctypes.c_void_p()
        self._proc = EventHandlerProc(self._on_event)  # keep a reference: ctypes callbacks must outlive use
        spec = EventTypeSpec(K_EVENT_CLASS_KEYBOARD, K_EVENT_HOTKEY_PRESSED)
        status = c.InstallEventHandler(
            c.GetApplicationEventTarget(),
            self._proc,
            1,
            ctypes.byref(spec),
            None,
            ctypes.byref(self._handler_ref),
        )
        if status != 0:
            raise OSError(f"InstallEventHandler failed with status {status}")

    def _on_event(self, _call_ref: int, event: int, _user: int) -> int:
        hotkey_id = EventHotKeyID()
        status = self._carbon.GetEventParameter(
            event,
            K_EVENT_PARAM_DIRECT_OBJECT,
            TYPE_EVENT_HOTKEY_ID,
            None,
            ctypes.sizeof(hotkey_id),
            None,
            ctypes.byref(hotkey_id),
        )
        if status == 0 and hotkey_id.signature == SIGNATURE:
            action = self._actions.get(hotkey_id.id)
            if action is not None:
                try:
                    self._callback(action)
                except Exception:
                    log.exception("hotkey handler failed", extra={"action": action})
        return 0

    def register(self, action_id: str, hotkey: Hotkey) -> str | None:
        if threading.current_thread() is not threading.main_thread():
            return "hotkeys must be registered from the main thread"
        try:
            key_code, modifiers = hotkey.mac_code()
        except HotkeyParseError as exc:
            return str(exc)
        ref = ctypes.c_void_p()
        hotkey_id = self._next_id
        self._next_id += 1
        status = self._carbon.RegisterEventHotKey(
            key_code,
            modifiers,
            EventHotKeyID(SIGNATURE, hotkey_id),
            self._carbon.GetApplicationEventTarget(),
            K_EVENT_HOTKEY_EXCLUSIVE,
            ctypes.byref(ref),
        )
        if status != 0:
            return ERRORS.get(status, f"registration failed (status {status})")
        self._refs[hotkey_id] = ref
        self._actions[hotkey_id] = action_id
        return None

    def unregister_all(self) -> None:
        for ref in self._refs.values():
            self._carbon.UnregisterEventHotKey(ref)
        self._refs.clear()
        self._actions.clear()

    def close(self) -> None:
        self.unregister_all()
        if self._handler_ref:
            self._carbon.RemoveEventHandler(self._handler_ref)
            self._handler_ref = ctypes.c_void_p()
