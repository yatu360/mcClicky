"""Shortcut service, permissions guidance and window-source tracking."""

from __future__ import annotations

from dataclasses import replace

from fakes import FakePlatform
from screenwatcher.capture.base import WindowInfo
from screenwatcher.capture.region import DisplaySource, RegionSource
from screenwatcher.capture.window import WindowSource, find_window
from screenwatcher.core.coordinates import MonitorInfo, Rect
from screenwatcher.models.configuration import ShortcutAction, ShortcutSettings
from screenwatcher.models.profile import WindowTarget
from screenwatcher.platform.base import PermissionKind, PermissionStatus, UnsupportedPlatform
from screenwatcher.services.permissions import PermissionService
from screenwatcher.services.shortcuts import ShortcutService

MONITORS = [
    MonitorInfo(1, Rect(0, 0, 1920, 1080), is_primary=True),
    MonitorInfo(2, Rect(-1280, 0, 1280, 1024)),
]


# ----------------------------------------------------------------------------- shortcuts
class TestShortcutService:
    def test_registers_all_defaults(self):
        platform = FakePlatform()
        service = ShortcutService(platform)
        statuses = service.apply(ShortcutSettings())
        assert all(s.registered for s in statuses)
        assert set(platform.hotkeys.registered) == {a.value for a in ShortcutAction}
        assert service.failures() == []

    def test_registration_failure_reported(self):
        platform = FakePlatform(failing_hotkeys={"Ctrl+Shift+Esc"})
        service = ShortcutService(platform)
        service.apply(ShortcutSettings())
        (failure,) = service.failures()
        assert failure.action is ShortcutAction.EMERGENCY_STOP
        assert "already registered" in failure.error

    def test_disabled_bindings_and_master_switch(self):
        platform = FakePlatform()
        service = ShortcutService(platform)
        service.apply(ShortcutSettings(bindings={ShortcutAction.SELECT_REGION: ""}))
        assert ShortcutAction.SELECT_REGION.value not in platform.hotkeys.registered
        assert service.failures() == []
        statuses = service.apply(ShortcutSettings(enabled=False))
        assert not any(s.registered for s in statuses)
        assert platform.hotkeys.registered == {}

    def test_dispatch_to_handlers_including_emergency_stop(self):
        platform = FakePlatform()
        service = ShortcutService(platform)
        pressed = []
        service.set_handler(ShortcutAction.EMERGENCY_STOP, lambda: pressed.append("emergency"))
        service.set_handler(ShortcutAction.TOGGLE_DRY_RUN, lambda: pressed.append("dry"))
        service.apply(ShortcutSettings())
        platform.hotkeys.press("emergency_stop")
        platform.hotkeys.press("toggle_dry_run")
        platform.hotkeys.press("not-an-action")
        platform.hotkeys.press("stop_monitoring")  # no handler registered: ignored
        assert pressed == ["emergency", "dry"]

    def test_reapply_unregisters_previous(self):
        platform = FakePlatform()
        service = ShortcutService(platform)
        service.apply(ShortcutSettings())
        service.apply(ShortcutSettings(bindings={ShortcutAction.STOP_MONITORING: "Ctrl+Alt+Q"}))
        assert platform.hotkeys.registered["stop_monitoring"].format() == "Ctrl+Alt+Q"
        service.close()
        assert platform.hotkeys.registered == {}

    def test_unsupported_platform_reports_errors(self):
        service = ShortcutService(UnsupportedPlatform())
        service.apply(ShortcutSettings())
        assert len(service.failures()) == len(ShortcutAction)

    def test_backend_creation_failure(self):
        class Broken(FakePlatform):
            def create_hotkey_backend(self, callback):
                raise OSError("no Carbon")

        service = ShortcutService(Broken())
        service.apply(ShortcutSettings())
        assert "no Carbon" in service.backend_error
        assert all("no Carbon" in f.error for f in service.failures())


# ----------------------------------------------------------------------------- permissions
class TestPermissions:
    def test_missing_permissions(self):
        status = PermissionStatus(screen_recording=False, accessibility=True)
        assert status.missing() == [PermissionKind.SCREEN_RECORDING]
        assert not status.can_capture
        assert status.can_click
        assert PermissionStatus().missing() == []

    def test_report_and_guidance(self):
        platform = FakePlatform(permissions=PermissionStatus(screen_recording=True, accessibility=False))
        report = PermissionService(platform).check()
        assert not report.ok
        assert "System Settings" in PermissionService.guidance(PermissionKind.ACCESSIBILITY)
        assert report.summary()


# ----------------------------------------------------------------------------- capture sources
SAFARI = WindowInfo(10, 100, "Safari", "Shop", Rect(100, 100, 800, 600))


class TestWindowSource:
    def test_tracks_by_id(self):
        platform = FakePlatform(windows=[SAFARI])
        source = WindowSource(
            WindowTarget(app_name="Safari", title="Shop", window_id=10), platform, lambda: MONITORS
        )
        state = source.resolve()
        assert state.available
        assert state.region == SAFARI.bounds
        platform.windows[10] = replace(SAFARI, bounds=Rect(-900, 50, 800, 600))
        assert source.resolve().region == Rect(-900, 50, 800, 600)

    def test_reattaches_by_app_and_title(self):
        platform = FakePlatform(windows=[replace(SAFARI, id=11)])
        source = WindowSource(
            WindowTarget(app_name="safari", title="Shop", window_id=10), platform, lambda: MONITORS
        )
        state = source.resolve()
        assert state.available
        assert source.window_id == 11
        assert "Re-attached" in state.note

    def test_recycled_id_from_other_app_ignored(self):
        impostor = WindowInfo(10, 555, "Terminal", "zsh", Rect(0, 0, 500, 500))
        platform = FakePlatform(windows=[impostor])
        source = WindowSource(
            WindowTarget(app_name="Safari", title="Shop", window_id=10), platform, lambda: MONITORS
        )
        state = source.resolve()
        assert not state.available
        assert "closed" in state.reason

    def test_minimised_hidden_and_offscreen(self):
        platform = FakePlatform(windows=[replace(SAFARI, minimized=True)])
        target = WindowTarget(app_name="Safari", title="Shop", window_id=10)
        source = WindowSource(target, platform, lambda: MONITORS)
        assert "minimised" in source.resolve().reason
        platform.windows[10] = replace(SAFARI, on_screen=False)
        assert "hidden" in source.resolve().reason
        platform.windows[10] = replace(SAFARI, bounds=Rect(1800, 900, 800, 600))  # mostly off-screen
        assert "off-screen" in source.resolve().reason

    def test_partially_visible_window_clipped(self):
        platform = FakePlatform(windows=[replace(SAFARI, bounds=Rect(1500, 100, 800, 600))])
        source = WindowSource(WindowTarget(app_name="Safari", window_id=10), platform, lambda: MONITORS)
        assert source.resolve().region == Rect(1500, 100, 420, 600)

    def test_find_window_title_rules(self):
        other = WindowInfo(12, 100, "Safari", "News", Rect(0, 0, 500, 500))
        platform = FakePlatform(windows=[SAFARI, other])
        assert find_window(WindowTarget(app_name="Safari", title="News"), platform).id == 12
        assert find_window(WindowTarget(app_name="Safari", title="Gone"), platform) is None
        loose = WindowTarget(app_name="Safari", title="Gone", match_title=False)
        assert find_window(loose, platform).id == 10
        assert find_window(WindowTarget(app_name="Mail"), platform) is None
        single = FakePlatform(windows=[SAFARI])
        assert find_window(WindowTarget(app_name="Safari"), single).id == 10


class TestRegionSources:
    def test_display_source(self):
        assert DisplaySource(2, lambda: MONITORS).resolve().region == Rect(-1280, 0, 1280, 1024)
        missing = DisplaySource(3, lambda: MONITORS).resolve()
        assert not missing.available
        assert "not connected" in missing.reason
        assert "No displays" in DisplaySource(1, list).resolve().reason

    def test_region_source_clips_and_rejects_offscreen(self):
        state = RegionSource(Rect(-1400, 900, 400, 400), lambda: MONITORS).resolve()
        assert state.region == Rect(-1280, 900, 280, 124)
        assert not RegionSource(Rect(5000, 5000, 10, 10), lambda: MONITORS).resolve().available
