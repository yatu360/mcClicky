"""Filesystem locations: per-user data directories and bundled resources."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from platformdirs import user_data_dir, user_log_dir

APP_NAME = "ScreenWatcher"
APP_ID = "io.github.screenwatcher"
ENV_DATA_DIR = "SCREENWATCHER_DATA_DIR"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def data_dir() -> Path:
    """Per-user application data directory (overridable for tests via ``SCREENWATCHER_DATA_DIR``)."""
    override = os.environ.get(ENV_DATA_DIR)
    path = Path(override) if override else Path(user_data_dir(APP_NAME, appauthor=False, roaming=True))
    path.mkdir(parents=True, exist_ok=True)
    return path


def profiles_dir() -> Path:
    path = data_dir() / "profiles"
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    override = os.environ.get(ENV_DATA_DIR)
    path = Path(override) / "logs" if override else Path(user_log_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_file() -> Path:
    return data_dir() / "settings.json"


def bundle_root() -> Path:
    """Directory that holds bundled data files (PyInstaller's ``_MEIPASS`` when frozen)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def resource_path(name: str) -> Path:
    if is_frozen():
        candidate = bundle_root() / "screenwatcher" / "resources" / name
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / "resources" / name


def executable_dir() -> Path:
    return Path(sys.executable).resolve().parent
