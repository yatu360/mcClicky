"""Platform selection."""

from __future__ import annotations

import logging
import sys

from screenwatcher.platform.base import PlatformServices, UnsupportedPlatform

log = logging.getLogger(__name__)


def create_platform() -> PlatformServices:
    """Return the native platform implementation, or a safe no-op fallback."""
    try:
        if sys.platform == "darwin":
            from screenwatcher.platform.macos import MacPlatform

            return MacPlatform()
        if sys.platform == "win32":
            from screenwatcher.platform.windows import WindowsPlatform

            return WindowsPlatform()
    except Exception:
        log.exception("native platform support failed to load; desktop automation disabled")
    return UnsupportedPlatform()


__all__ = ["PlatformServices", "create_platform"]
