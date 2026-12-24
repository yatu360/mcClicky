"""Application controller: bridges the engine and services to the Qt UI.

Engine events arrive on worker threads; they are re-emitted through a Qt
signal so that slots always run on the GUI thread (queued connection).
The emergency-stop shortcut calls the engine directly from whichever thread
delivers it, so it never waits for the GUI event loop.
"""

from __future__ import annotations

import logging
from pathlib import Path

from pydantic import ValidationError
from PySide6.QtCore import QObject, QTimer, Signal, Slot

from screenwatcher.core.coordinates import Rect
from screenwatcher.core.events import ActivityEvent, EmergencyStopped, EventKind, MonitorState, StateChanged
from screenwatcher.core.monitor import EngineError, MonitorEngine
from screenwatcher.logging_setup import set_debug
from screenwatcher.models.configuration import AppSettings, ShortcutAction
from screenwatcher.models.profile import MonitorMode, Profile
from screenwatcher.platform.base import PlatformError, PlatformServices
from screenwatcher.services.configuration import SettingsService, format_validation_error
from screenwatcher.services.permissions import PermissionService
from screenwatcher.services.profiles import ProfileError, ProfileManager
from screenwatcher.services.shortcuts import ShortcutService, ShortcutStatus

log = logging.getLogger(__name__)


class AppController(QObject):
    stateChanged = Signal(object, str)  # MonitorState, reason
    activity = Signal(object)  # ActivityEvent
    emergencyStopped = Signal(str)
    profileChanged = Signal(object)  # active Profile
    profilesChanged = Signal()
    settingsChanged = Signal(object)  # AppSettings
    shortcutsChanged = Signal(list)  # list[ShortcutStatus]
    notify = Signal(str, str, str)  # level, title, message
    regionRequested = Signal()
    _engineEvent = Signal(object)
    _hotkey = Signal(str)

    def __init__(
        self,
        platform: PlatformServices,
        engine: MonitorEngine,
        profiles: ProfileManager,
        settings_service: SettingsService,
        settings: AppSettings,
        *,
        register_shortcuts: bool = True,
    ) -> None:
        super().__init__()
        self.platform = platform
        self.engine = engine
        self.profiles = profiles
        self.settings_service = settings_service
        self.permissions = PermissionService(platform)
        self.shortcuts = ShortcutService(platform)
        self._settings = settings
        self._register_shortcuts = register_shortcuts

        profile = profiles.get(settings.active_profile_id) if settings.active_profile_id else None
        self._profile = profile or profiles.ensure_default()

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._flush_profile)
        self._pending_save = False

        self._engineEvent.connect(self._on_engine_event)
        self._unsubscribe = engine.events.subscribe(self._engineEvent.emit)
        self._hotkey.connect(self._on_hotkey)
        for action in ShortcutAction:
            if action is ShortcutAction.EMERGENCY_STOP:
                self.shortcuts.set_handler(action, self._emergency_from_shortcut)
            else:
                self.shortcuts.set_handler(action, lambda a=action: self._hotkey.emit(a.value))
        engine.debug = settings.debug_mode

    # ------------------------------------------------------------------ properties
    @property
    def profile(self) -> Profile:
        return self._profile

    @property
    def settings(self) -> AppSettings:
        return self._settings

    @property
    def state(self) -> MonitorState:
        return self.engine.state

    # ------------------------------------------------------------------ engine events
    @Slot(object)
    def _on_engine_event(self, event: object) -> None:
        notifications = self._settings.notifications
        if isinstance(event, StateChanged):
            self.stateChanged.emit(event.state, event.reason)
            if (
                notifications.enabled
                and notifications.on_state_change
                and event.state
                in (
                    MonitorState.RUNNING,
                    MonitorState.PAUSED,
                    MonitorState.WAITING,
                    MonitorState.STOPPED,
                )
            ):
                self.notify.emit("info", f"ScreenWatcher — {event.state.label}", event.reason)
        elif isinstance(event, EmergencyStopped):
            self.emergencyStopped.emit(event.reason)
            if notifications.enabled:
                self.notify.emit("error", "ScreenWatcher — emergency stop", event.reason)
        elif isinstance(event, ActivityEvent):
            self.activity.emit(event)
            if not notifications.enabled:
                return
            if event.kind is EventKind.DETECTION and notifications.on_detection:
                self.notify.emit("info", f"Detected: {event.rule_name}", event.detected_text)
            elif event.kind in (EventKind.CLICK, EventKind.DRY_RUN) and notifications.on_click:
                self.notify.emit(
                    "info", event.message, f"{event.rule_name} at ({event.x:.0f}, {event.y:.0f})"
                )
            elif event.kind is EventKind.ERROR and notifications.on_error:
                self.notify.emit("error", "ScreenWatcher error", event.message)

    # ------------------------------------------------------------------ monitoring
    def start(self) -> str | None:
        """Start monitoring the active profile. Returns an error message on failure."""
        self._flush_profile()
        profile = self._profile
        if profile.target.mode is MonitorMode.REGION and profile.target.region is None:
            return "Select a screen region first."
        try:
            self.engine.start(profile)
        except EngineError as exc:
            self.activity.emit(ActivityEvent(EventKind.ERROR, f"Could not start monitoring: {exc}"))
            return str(exc)
        return None

    def pause(self) -> None:
        self.engine.pause()

    def resume(self) -> None:
        self.engine.resume()

    def stop(self) -> None:
        self.engine.stop()

    def toggle_monitoring(self) -> str | None:
        if self.engine.state is MonitorState.STOPPED:
            return self.start()
        self.engine.toggle_pause()
        return None

    def emergency_stop(self) -> None:
        self.engine.emergency_stop("Emergency stop")

    def _emergency_from_shortcut(self) -> None:
        # Runs on the hotkey delivery thread: only thread-safe, non-blocking calls here.
        self.engine.emergency_stop("Emergency stop shortcut")

    def set_dry_run(self, enabled: bool) -> None:
        if not enabled and self.permissions.check().status.accessibility is False:
            self.notify.emit(
                "error",
                "Accessibility permission required",
                "Grant Accessibility permission to ScreenWatcher before disabling dry-run mode.",
            )
            self.profileChanged.emit(self._profile)
            return
        clicks = self._profile.clicks.model_copy(update={"dry_run": enabled})
        self.update_profile(self._profile.model_copy(update={"clicks": clicks}))
        message = (
            "Clicks are simulated only."
            if enabled
            else "ScreenWatcher will now really click detected keywords."
        )
        self.notify.emit(
            "warning" if not enabled else "info", f"Dry-run {'on' if enabled else 'OFF'}", message
        )

    def toggle_dry_run(self) -> None:
        self.set_dry_run(not self._profile.clicks.dry_run)

    @Slot(str)
    def _on_hotkey(self, action_id: str) -> None:
        action = ShortcutAction(action_id)
        if action is ShortcutAction.TOGGLE_MONITORING:
            error = self.toggle_monitoring()
            if error:
                self.notify.emit("error", "Could not start monitoring", error)
        elif action is ShortcutAction.STOP_MONITORING:
            self.stop()
        elif action is ShortcutAction.SELECT_REGION:
            self.regionRequested.emit()
        elif action is ShortcutAction.TOGGLE_DRY_RUN:
            self.toggle_dry_run()

    # ------------------------------------------------------------------ profiles
    def update_profile(self, profile: Profile, *, save: bool = True) -> Profile:
        """Replace the active profile (already validated) and apply it to a running engine."""
        self._profile = profile
        if self.engine.is_active:
            self.engine.update_profile(profile)
        if save:
            self._pending_save = True
            self._save_timer.start()
        self.profileChanged.emit(profile)
        return profile

    def validate_profile_data(self, data: dict) -> Profile:
        try:
            return Profile.model_validate(data)
        except ValidationError as exc:
            raise ProfileError(format_validation_error(exc)) from exc

    def _flush_profile(self) -> None:
        if not self._pending_save:
            return
        self._pending_save = False
        self._save_timer.stop()
        try:
            self._profile = self.profiles.save(self._profile)
        except (ProfileError, OSError) as exc:
            self.notify.emit("error", "Could not save profile", str(exc))

    def switch_profile(self, profile_id: str) -> None:
        if profile_id == self._profile.id:
            return
        profile = self.profiles.get(profile_id)
        if profile is None:
            return
        self._flush_profile()
        if self.engine.is_active:
            self.engine.stop("Switched profile")
        self._profile = profile
        self._update_settings_field(active_profile_id=profile.id)
        self.profileChanged.emit(profile)

    def create_profile(self, name: str) -> Profile:
        profile = self.profiles.create(name)
        self.profilesChanged.emit()
        self.switch_profile(profile.id)
        return profile

    def rename_profile(self, name: str) -> None:
        self._flush_profile()
        self._profile = self.profiles.rename(self._profile.id, name)
        self.profilesChanged.emit()
        self.profileChanged.emit(self._profile)

    def duplicate_profile(self, name: str | None = None) -> Profile:
        self._flush_profile()
        copy = self.profiles.duplicate(self._profile.id, name)
        self.profilesChanged.emit()
        self.switch_profile(copy.id)
        return copy

    def delete_profile(self) -> None:
        if self.engine.is_active:
            self.engine.stop("Profile deleted")
        doomed = self._profile.id
        self._pending_save = False
        self.profiles.delete(doomed)
        remaining = self.profiles.list()
        self._profile = remaining[0]
        self._update_settings_field(active_profile_id=self._profile.id)
        self.profilesChanged.emit()
        self.profileChanged.emit(self._profile)

    def import_profile(self, path: Path) -> Profile:
        profile = self.profiles.import_file(path)
        self.profilesChanged.emit()
        self.switch_profile(profile.id)
        return profile

    def export_profile(self, path: Path) -> None:
        self._flush_profile()
        self.profiles.export_file(self._profile.id, path)

    # ------------------------------------------------------------------ settings
    def _update_settings_field(self, **changes: object) -> None:
        self.update_settings(self._settings.model_copy(update=changes))

    def update_settings(self, settings: AppSettings) -> None:
        previous = self._settings
        settings = AppSettings.model_validate(settings.model_dump())
        self._settings = settings
        try:
            self.settings_service.save(settings)
        except OSError as exc:
            self.notify.emit("error", "Could not save settings", str(exc))
        if settings.debug_mode != previous.debug_mode:
            set_debug(settings.debug_mode)
            self.engine.debug = settings.debug_mode
        if settings.shortcuts != previous.shortcuts:
            self.apply_shortcuts()
        if settings.launch_at_login != previous.launch_at_login and self.platform.launch_at_login_supported():
            try:
                self.platform.set_launch_at_login(settings.launch_at_login)
            except (PlatformError, OSError) as exc:
                self.notify.emit("error", "Could not change login item", str(exc))
        self.settingsChanged.emit(settings)

    def apply_shortcuts(self) -> list[ShortcutStatus]:
        if not self._register_shortcuts:
            return []
        statuses = self.shortcuts.apply(self._settings.shortcuts)
        self.shortcutsChanged.emit(statuses)
        failures = self.shortcuts.failures()
        if failures:
            text = "; ".join(f"{s.hotkey or s.action.label}: {s.error}" for s in failures)
            self.activity.emit(
                ActivityEvent(EventKind.WARNING, f"Some global shortcuts could not be registered — {text}")
            )
        return statuses

    # ------------------------------------------------------------------ misc
    def set_exclusions(self, rects: list[Rect]) -> None:
        self.engine.exclusion.set(rects)

    def shutdown(self) -> None:
        self._flush_profile()
        self._unsubscribe()
        if self.engine.is_active:
            self.engine.stop("Application closing")
            self.engine.wait_until_stopped(5.0)
        self.shortcuts.close()
