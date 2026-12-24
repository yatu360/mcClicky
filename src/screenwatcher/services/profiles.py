"""Profile storage: one validated JSON file per profile, keyed by profile id."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from pydantic import ValidationError

from screenwatcher.models.profile import Profile
from screenwatcher.paths import profiles_dir
from screenwatcher.services.configuration import (
    ConfigError,
    atomic_write_json,
    format_validation_error,
    quarantine,
    read_json,
)
from screenwatcher.services.migrations import MigrationError, migrate_profile

log = logging.getLogger(__name__)

DEFAULT_PROFILE_NAME = "Default"


class ProfileError(RuntimeError):
    pass


def parse_profile(data: object, *, source: str = "profile") -> tuple[Profile, bool]:
    """Validate raw JSON data (migrating older schemas). Returns ``(profile, migrated)``."""
    try:
        upgraded, migrated = migrate_profile(data)  # type: ignore[arg-type]
        return Profile.model_validate(upgraded), migrated
    except MigrationError as exc:
        raise ProfileError(f"{source}: {exc}") from exc
    except ValidationError as exc:
        raise ProfileError(f"{source} is invalid: {format_validation_error(exc)}") from exc


class ProfileManager:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or profiles_dir()
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._cache: dict[str, Profile] = {}
        self.warnings: list[str] = []
        self.reload()

    # -- loading -----------------------------------------------------------------------
    def _path(self, profile_id: str) -> Path:
        return self.directory / f"{profile_id}.json"

    def reload(self) -> None:
        with self._lock:
            self._cache.clear()
            for path in sorted(self.directory.glob("*.json")):
                try:
                    profile, migrated = parse_profile(read_json(path), source=path.name)
                except (ProfileError, ConfigError, OSError) as exc:
                    moved = quarantine(path)
                    message = f"Skipped unreadable profile {path.name}: {exc}"
                    if moved:
                        message += f" (kept as {moved.name})"
                    self.warnings.append(message)
                    log.warning(message)
                    continue
                if profile.id in self._cache:
                    profile = profile.copy_as(self.unique_name(profile.name))
                    migrated = True
                    path.unlink(missing_ok=True)
                self._cache[profile.id] = profile
                if migrated or path.stem != profile.id:
                    self._write(profile)
                    if path.stem != profile.id:
                        path.unlink(missing_ok=True)

    def _write(self, profile: Profile) -> None:
        atomic_write_json(self._path(profile.id), profile.model_dump(mode="json"))

    # -- queries -----------------------------------------------------------------------
    def list(self) -> list[Profile]:
        with self._lock:
            return sorted(self._cache.values(), key=lambda p: p.name.casefold())

    def get(self, profile_id: str) -> Profile | None:
        with self._lock:
            return self._cache.get(profile_id)

    def find_by_name(self, name: str) -> Profile | None:
        key = name.strip().casefold()
        with self._lock:
            return next((p for p in self._cache.values() if p.name.casefold() == key), None)

    def unique_name(self, base: str) -> str:
        base = base.strip() or "Profile"
        if self.find_by_name(base) is None:
            return base
        index = 2
        while self.find_by_name(f"{base} ({index})") is not None:
            index += 1
        return f"{base} ({index})"

    def ensure_default(self) -> Profile:
        with self._lock:
            profiles = self.list()
            if profiles:
                return profiles[0]
            return self.create(DEFAULT_PROFILE_NAME)

    # -- mutations ---------------------------------------------------------------------
    def _check_name(self, name: str, *, exclude_id: str | None = None) -> str:
        name = name.strip()
        if not name:
            raise ProfileError("Profile name must not be empty")
        existing = self.find_by_name(name)
        if existing is not None and existing.id != exclude_id:
            raise ProfileError(f"A profile named '{name}' already exists")
        return name

    def save(self, profile: Profile) -> Profile:
        with self._lock:
            self._check_name(profile.name, exclude_id=profile.id)
            profile = profile.touched()
            self._write(profile)
            self._cache[profile.id] = profile
            return profile

    def create(self, name: str) -> Profile:
        with self._lock:
            profile = Profile.new(self._check_name(name))
            self._write(profile)
            self._cache[profile.id] = profile
            return profile

    def rename(self, profile_id: str, new_name: str) -> Profile:
        with self._lock:
            profile = self._require(profile_id)
            name = self._check_name(new_name, exclude_id=profile_id)
            return self.save(profile.model_copy(update={"name": name}))

    def duplicate(self, profile_id: str, new_name: str | None = None) -> Profile:
        with self._lock:
            source = self._require(profile_id)
            name = self._check_name(new_name) if new_name else self.unique_name(f"{source.name} copy")
            copy = source.copy_as(name)
            self._write(copy)
            self._cache[copy.id] = copy
            return copy

    def delete(self, profile_id: str) -> None:
        with self._lock:
            self._require(profile_id)
            if len(self._cache) <= 1:
                raise ProfileError("The last profile cannot be deleted")
            self._path(profile_id).unlink(missing_ok=True)
            del self._cache[profile_id]

    def _require(self, profile_id: str) -> Profile:
        profile = self._cache.get(profile_id)
        if profile is None:
            raise ProfileError("Profile not found")
        return profile

    # -- import / export ---------------------------------------------------------------
    def import_file(self, path: Path) -> Profile:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProfileError(f"Could not read {Path(path).name}: {exc}") from exc
        profile, _ = parse_profile(data, source=Path(path).name)
        with self._lock:
            # Imports always get a fresh id; never overwrite an existing profile silently.
            imported = profile.copy_as(self.unique_name(profile.name))
            if not profile.clicks.dry_run:
                # Imported configurations start in dry-run so they cannot click before review.
                imported = imported.model_copy(
                    update={"clicks": imported.clicks.model_copy(update={"dry_run": True})}
                )
            self._write(imported)
            self._cache[imported.id] = imported
            return imported

    def export_file(self, profile_id: str, path: Path) -> None:
        profile = self._require(profile_id)
        atomic_write_json(Path(path), profile.model_dump(mode="json"))
