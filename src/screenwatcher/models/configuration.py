"""Application-wide settings (not tied to a profile)."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

SETTINGS_SCHEMA_VERSION = 1


class Theme(StrEnum):
    SYSTEM = "system"
    DARK = "dark"
    LIGHT = "light"


class ShortcutAction(StrEnum):
    TOGGLE_MONITORING = "toggle_monitoring"
    STOP_MONITORING = "stop_monitoring"
    SELECT_REGION = "select_region"
    TOGGLE_DRY_RUN = "toggle_dry_run"
    EMERGENCY_STOP = "emergency_stop"

    @property
    def label(self) -> str:
        return {
            ShortcutAction.TOGGLE_MONITORING: "Start / pause monitoring",
            ShortcutAction.STOP_MONITORING: "Stop monitoring",
            ShortcutAction.SELECT_REGION: "Select monitoring region",
            ShortcutAction.TOGGLE_DRY_RUN: "Toggle dry-run mode",
            ShortcutAction.EMERGENCY_STOP: "Emergency stop",
        }[self]


DEFAULT_SHORTCUTS: dict[ShortcutAction, str] = {
    ShortcutAction.TOGGLE_MONITORING: "Ctrl+Shift+S",
    ShortcutAction.STOP_MONITORING: "Ctrl+Shift+X",
    ShortcutAction.SELECT_REGION: "Ctrl+Shift+R",
    ShortcutAction.TOGGLE_DRY_RUN: "Ctrl+Shift+D",
    ShortcutAction.EMERGENCY_STOP: "Ctrl+Shift+Esc",
}


class ShortcutSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    enabled: bool = True
    bindings: dict[ShortcutAction, str] = Field(default_factory=lambda: dict(DEFAULT_SHORTCUTS))

    @field_validator("bindings")
    @classmethod
    def _validate_bindings(cls, value: dict[ShortcutAction, str]) -> dict[ShortcutAction, str]:
        # Imported lazily to keep the models package free of platform imports.
        from screenwatcher.platform.keys import HotkeyParseError, parse_hotkey

        merged = dict(DEFAULT_SHORTCUTS)
        merged.update({k: v.strip() for k, v in value.items()})
        seen: dict[str, ShortcutAction] = {}
        for action, text in merged.items():
            if not text:
                continue  # an empty binding disables that shortcut
            try:
                normalised = parse_hotkey(text).format()
            except HotkeyParseError as exc:
                raise ValueError(f"{action.label}: {exc}") from exc
            if normalised in seen:
                raise ValueError(
                    f"{normalised} is assigned to both {seen[normalised].label} and {action.label}"
                )
            seen[normalised] = action
            merged[action] = normalised
        return merged


class NotificationSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    enabled: bool = True
    on_detection: bool = False
    on_click: bool = False
    on_state_change: bool = True
    on_error: bool = True


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)

    schema_version: int = SETTINGS_SCHEMA_VERSION
    theme: Theme = Theme.SYSTEM
    active_profile_id: str | None = None
    start_minimized: bool = False
    launch_at_login: bool = False
    check_permissions_on_startup: bool = True
    show_tray_icon: bool = True
    minimize_to_tray: bool = True
    close_to_tray: bool = False
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    shortcuts: ShortcutSettings = Field(default_factory=ShortcutSettings)
    debug_mode: bool = False
    preview_show_ocr_boxes: bool = True
    preview_show_matches: bool = True
    window_geometry: str | None = None  # base64 QByteArray from saveGeometry()
