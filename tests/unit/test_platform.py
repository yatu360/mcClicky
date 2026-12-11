"""Platform layer, OCR engine selection and Tesseract discovery.

The macOS tests only *read* state (window list, permissions, pointer position,
monitor layout) or register an obscure hotkey briefly; they never capture
screen pixels, move the pointer or click.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from screenwatcher.core.coordinates import Point
from screenwatcher.models.keyword import ClickType
from screenwatcher.models.profile import OcrEngineName, OcrSettings
from screenwatcher.ocr import available_engines, resolve_engine_name
from screenwatcher.ocr.tesseract import find_tesseract, install_instructions
from screenwatcher.platform import create_platform
from screenwatcher.platform.base import (
    PlatformError,
    UnsupportedPlatform,
    launch_command,
    launch_command_string,
)
from screenwatcher.platform.keys import parse_hotkey

macos = pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")


class TestUnsupportedPlatform:
    def test_safe_noops(self):
        platform = UnsupportedPlatform()
        assert platform.list_windows() == []
        assert platform.get_window(1) is None
        assert platform.window_at_point(Point(0, 0)) is None
        assert platform.mouse.position() == Point(0, 0)
        with pytest.raises(PlatformError):
            platform.mouse.click(Point(1, 1), ClickType.LEFT)
        assert platform.permissions().missing() == []
        backend = platform.create_hotkey_backend(lambda action: None)
        assert backend.register("x", parse_hotkey("Ctrl+Shift+S"))
        assert not platform.launch_at_login_supported()
        with pytest.raises(PlatformError):
            platform.set_launch_at_login(True)


def test_launch_command_runs_module_from_source():
    command = launch_command()
    assert command[0] == sys.executable
    assert command[-1] == "--minimized"
    assert "screenwatcher" in launch_command_string()


class TestOcrSelection:
    def test_explicit_engine_respected(self):
        assert resolve_engine_name(OcrSettings(engine=OcrEngineName.TESSERACT)) is OcrEngineName.TESSERACT

    def test_auto_prefers_vision_on_macos(self):
        status = available_engines()
        resolved = resolve_engine_name(OcrSettings())
        if status[OcrEngineName.APPLE_VISION] is None:
            assert resolved is OcrEngineName.APPLE_VISION
        else:
            assert resolved is OcrEngineName.TESSERACT
            if sys.platform != "darwin":
                assert "macOS" in status[OcrEngineName.APPLE_VISION]


class TestTesseractDiscovery:
    def test_configured_file_and_directory(self, tmp_path):
        exe = tmp_path / ("tesseract.exe" if sys.platform == "win32" else "tesseract")
        exe.write_text("")
        assert find_tesseract(str(exe)) == (exe, False)
        assert find_tesseract(str(tmp_path)) == (exe, False)

    def test_missing_configured_path_falls_back(self, tmp_path, monkeypatch):
        monkeypatch.setattr("screenwatcher.ocr.tesseract.shutil.which", lambda name: None)
        monkeypatch.setattr("screenwatcher.ocr.tesseract.COMMON_LOCATIONS", ())
        monkeypatch.setattr("screenwatcher.ocr.tesseract._bundled_candidates", list)
        assert find_tesseract(str(tmp_path / "nope")) is None

    def test_bundled_copy_preferred_over_path(self, tmp_path, monkeypatch):
        bundled = tmp_path / "tesseract" / "tesseract"
        bundled.parent.mkdir()
        bundled.write_text("")
        monkeypatch.setattr("screenwatcher.ocr.tesseract._bundled_candidates", lambda: [bundled])
        assert find_tesseract() == (bundled, True)

    def test_install_instructions_mention_platform_tool(self):
        text = install_instructions()
        expected = {"darwin": "brew install tesseract", "win32": "winget"}.get(sys.platform, "apt")
        assert expected in text


@pytest.fixture(scope="module")
def platform():
    platform = create_platform()
    assert platform.name == "macos"
    return platform


@macos
class TestMacPlatform:
    def test_window_list_excludes_own_process(self, platform):
        windows = platform.list_windows()
        assert all(w.pid != os.getpid() for w in windows)
        assert all(w.layer == 0 for w in windows)
        for window in windows[:5]:
            refreshed = platform.get_window(window.id)
            assert refreshed is None or refreshed.id == window.id

    def test_unknown_window_is_none(self, platform):
        assert platform.get_window(2**31 - 7) is None

    def test_permissions_are_booleans(self, platform):
        status = platform.permissions()
        assert isinstance(status.screen_recording, bool)
        assert isinstance(status.accessibility, bool)
        assert status.notes

    def test_pointer_position_readable(self, platform):
        position = platform.mouse.position()
        assert isinstance(position.x, float)

    def test_hit_test_skips_pass_through_overlays(self, platform):
        hit = platform.window_at_point(platform.mouse.position())
        if hit is not None:
            assert hit.app_name != "Window Server"
            assert not (hit.app_name == "Dock" and hit.layer == 20 and hit.bounds.width >= 400)

    def test_carbon_hotkey_register_and_unregister(self, platform):
        backend = platform.create_hotkey_backend(lambda action: None)
        try:
            error = backend.register("probe", parse_hotkey("Ctrl+Alt+Shift+F19"))
            assert error is None or "already registered" in error
        finally:
            backend.close()

    def test_monitor_enumeration(self):
        from screenwatcher.capture.screen import MssCaptureBackend

        backend = MssCaptureBackend()
        try:
            monitors = backend.monitors()
        finally:
            backend.close()
        assert monitors
        assert sum(m.is_primary for m in monitors) == 1
        assert all(m.index >= 1 for m in monitors)

    def test_launch_agent_toggle(self, platform, tmp_path, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert not platform.is_launch_at_login_enabled()
        platform.set_launch_at_login(True)
        assert platform.is_launch_at_login_enabled()
        plist = next((tmp_path / "Library" / "LaunchAgents").glob("*.plist"))
        assert b"--minimized" in plist.read_bytes()
        platform.set_launch_at_login(False)
        assert not platform.is_launch_at_login_enabled()
