"""Permission checks and user guidance (macOS TCC; informational on Windows)."""

from __future__ import annotations

import sys
from dataclasses import dataclass

from screenwatcher.platform.base import PermissionKind, PermissionStatus, PlatformServices

GUIDANCE = {
    PermissionKind.SCREEN_RECORDING: (
        "ScreenWatcher needs Screen Recording permission to read text on screen.\n"
        "1. Click “Open System Settings”.\n"
        "2. Enable ScreenWatcher under Privacy & Security → Screen & System Audio Recording.\n"
        "3. Quit and reopen ScreenWatcher (macOS applies this permission on relaunch)."
    ),
    PermissionKind.ACCESSIBILITY: (
        "ScreenWatcher needs Accessibility permission to move the mouse and click.\n"
        "1. Click “Open System Settings”.\n"
        "2. Enable ScreenWatcher under Privacy & Security → Accessibility.\n"
        "Dry-run mode works without this permission."
    ),
}


@dataclass(frozen=True, slots=True)
class PermissionReport:
    status: PermissionStatus
    platform: str

    @property
    def ok(self) -> bool:
        return not self.status.missing()

    def summary(self) -> str:
        if sys.platform != "darwin":
            return "No special permissions are required on this platform."
        parts = []
        for kind, value in (
            (PermissionKind.SCREEN_RECORDING, self.status.screen_recording),
            (PermissionKind.ACCESSIBILITY, self.status.accessibility),
        ):
            parts.append(f"{kind.label}: {'granted' if value else 'not granted'}")
        return " · ".join(parts)


class PermissionService:
    def __init__(self, platform: PlatformServices) -> None:
        self._platform = platform

    def check(self) -> PermissionReport:
        return PermissionReport(self._platform.permissions(), self._platform.name)

    def request(self, kind: PermissionKind) -> None:
        self._platform.request_permission(kind)

    def open_settings(self, kind: PermissionKind) -> None:
        self._platform.open_permission_settings(kind)

    @staticmethod
    def guidance(kind: PermissionKind) -> str:
        return GUIDANCE[kind]
