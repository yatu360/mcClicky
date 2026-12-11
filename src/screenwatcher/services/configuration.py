"""JSON persistence with atomic writes, plus the application settings store."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from screenwatcher.models.configuration import SETTINGS_SCHEMA_VERSION, AppSettings
from screenwatcher.paths import settings_file

log = logging.getLogger(__name__)


class ConfigError(RuntimeError):
    pass


def atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON so readers never observe a partial file: temp file + fsync + atomic rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False, default=str)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid JSON: {exc}") from exc


def quarantine(path: Path) -> Path | None:
    """Move an unreadable file aside (never delete user data) and return its new path."""
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.stem}.corrupt-{stamp}{path.suffix}")
    try:
        os.replace(path, target)
    except OSError:
        log.exception("could not quarantine corrupt file", extra={"path": str(path)})
        return None
    return target


def format_validation_error(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors():
        location = ".".join(str(p) for p in error.get("loc", ()))
        parts.append(f"{location}: {error.get('msg')}" if location else str(error.get("msg")))
    return "; ".join(parts)


class SettingsService:
    """Loads and saves :class:`AppSettings` (thread-safe)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or settings_file()
        self._lock = threading.Lock()
        self.load_warning: str | None = None

    def load(self) -> AppSettings:
        with self._lock:
            if not self.path.exists():
                return AppSettings()
            try:
                data = read_json(self.path)
                if not isinstance(data, dict):
                    raise ConfigError("settings must be a JSON object")
                version = int(data.get("schema_version", 1))
                if version > SETTINGS_SCHEMA_VERSION:
                    raise ConfigError(f"settings were written by a newer ScreenWatcher (schema {version})")
                return AppSettings.model_validate(data)
            except (ConfigError, ValidationError, ValueError, OSError) as exc:
                detail = format_validation_error(exc) if isinstance(exc, ValidationError) else str(exc)
                moved = quarantine(self.path)
                self.load_warning = f"Settings could not be loaded ({detail}). Defaults were restored" + (
                    f"; the old file was kept as {moved.name}." if moved else "."
                )
                log.warning(self.load_warning)
                return AppSettings()

    def save(self, settings: AppSettings) -> None:
        with self._lock:
            atomic_write_json(self.path, settings.model_dump(mode="json"))
