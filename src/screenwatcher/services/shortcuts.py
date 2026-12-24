"""Global keyboard shortcuts: registration, failure reporting and dispatch."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from screenwatcher.models.configuration import ShortcutAction, ShortcutSettings
from screenwatcher.platform.base import HotkeyBackend, PlatformServices
from screenwatcher.platform.keys import HotkeyParseError, parse_hotkey

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ShortcutStatus:
    action: ShortcutAction
    hotkey: str
    registered: bool
    error: str | None = None


class ShortcutService:
    """Owns the platform hotkey backend. ``apply`` must run on the GUI (main) thread.

    Handlers are invoked on whichever thread the platform delivers hotkeys on
    (the main thread on macOS, a dedicated thread on Windows). The emergency
    stop handler must therefore be thread-safe and non-blocking.
    """

    def __init__(self, platform: PlatformServices) -> None:
        self._platform = platform
        self._backend: HotkeyBackend | None = None
        self._handlers: dict[ShortcutAction, Callable[[], None]] = {}
        self._statuses: dict[ShortcutAction, ShortcutStatus] = {}
        self._lock = threading.Lock()
        self.backend_error: str | None = None

    def set_handler(self, action: ShortcutAction, handler: Callable[[], None]) -> None:
        self._handlers[action] = handler

    def _dispatch(self, action_id: str) -> None:
        try:
            action = ShortcutAction(action_id)
        except ValueError:
            return
        handler = self._handlers.get(action)
        if handler is not None:
            log.info("global shortcut", extra={"action": action.value})
            handler()

    def _ensure_backend(self) -> HotkeyBackend | None:
        if self._backend is None and self.backend_error is None:
            try:
                self._backend = self._platform.create_hotkey_backend(self._dispatch)
            except Exception as exc:
                self.backend_error = f"Global shortcuts unavailable: {exc}"
                log.exception("hotkey backend failed")
        return self._backend

    def apply(self, settings: ShortcutSettings) -> list[ShortcutStatus]:
        """(Re)register all shortcuts and return their status."""
        with self._lock:
            backend = self._ensure_backend()
            if backend is not None:
                backend.unregister_all()
            statuses: dict[ShortcutAction, ShortcutStatus] = {}
            for action in ShortcutAction:
                text = settings.bindings.get(action, "")
                if not settings.enabled or not text:
                    statuses[action] = ShortcutStatus(action, text, False, "disabled")
                    continue
                if backend is None:
                    statuses[action] = ShortcutStatus(action, text, False, self.backend_error)
                    continue
                try:
                    hotkey = parse_hotkey(text)
                except HotkeyParseError as exc:
                    statuses[action] = ShortcutStatus(action, text, False, str(exc))
                    continue
                error = backend.register(action.value, hotkey)
                statuses[action] = ShortcutStatus(action, hotkey.format(), error is None, error)
                if error:
                    log.warning("shortcut registration failed", extra={"hotkey": text, "error": error})
            registered = [s.hotkey for s in statuses.values() if s.registered]
            log.info(
                "global shortcuts applied",
                extra={"registered": registered, "failed": len(self.failures_of(statuses))},
            )
            self._statuses = statuses
            return list(statuses.values())

    @property
    def statuses(self) -> list[ShortcutStatus]:
        return list(self._statuses.values())

    def failures(self) -> list[ShortcutStatus]:
        return self.failures_of(self._statuses)

    @staticmethod
    def failures_of(statuses: dict[ShortcutAction, ShortcutStatus]) -> list[ShortcutStatus]:
        return [s for s in statuses.values() if not s.registered and s.error != "disabled"]

    def close(self) -> None:
        with self._lock:
            if self._backend is not None:
                try:
                    self._backend.close()
                finally:
                    self._backend = None
