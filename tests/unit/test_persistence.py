"""Settings persistence, profiles, import/export and schema migration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from screenwatcher.models.configuration import AppSettings, Theme
from screenwatcher.models.keyword import ClickType, KeywordRule, MatchMode
from screenwatcher.models.profile import PROFILE_SCHEMA_VERSION, MonitorMode, Profile
from screenwatcher.services.configuration import SettingsService, atomic_write_json, read_json
from screenwatcher.services.migrations import MigrationError, detect_version, migrate_profile
from screenwatcher.services.profiles import ProfileError, ProfileManager, parse_profile

V1_PROFILE = {
    "version": 1,
    "name": "Legacy",
    "keywords": ["Accept", {"pattern": r"Order #\d+", "mode": "regex"}],
    "interval": 0.5,
    "mode": "region",
    "region": [-100, 20, 300, 200],
    "dry_run": False,
    "click": "double",
}


# ----------------------------------------------------------------------------- atomic JSON
class TestAtomicWrite:
    def test_round_trip_and_no_temp_files(self, tmp_path):
        target = tmp_path / "sub" / "data.json"
        atomic_write_json(target, {"a": 1, "text": "ünïcode"})
        assert read_json(target) == {"a": 1, "text": "ünïcode"}
        assert [p.name for p in target.parent.iterdir()] == ["data.json"]

    def test_failed_write_keeps_original_and_cleans_temp(self, tmp_path, monkeypatch):
        target = tmp_path / "store" / "data.json"
        atomic_write_json(target, {"ok": True})

        def failing_replace(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr("screenwatcher.services.configuration.os.replace", failing_replace)
        with pytest.raises(OSError, match="disk full"):
            atomic_write_json(target, {"ok": False})
        monkeypatch.undo()
        assert read_json(target) == {"ok": True}
        assert [p.name for p in target.parent.iterdir()] == ["data.json"]


# ----------------------------------------------------------------------------- settings
class TestSettingsService:
    def test_defaults_when_missing(self, tmp_path):
        service = SettingsService(tmp_path / "settings.json")
        assert service.load() == AppSettings()
        assert service.load_warning is None

    def test_round_trip(self, tmp_path):
        service = SettingsService(tmp_path / "settings.json")
        settings = AppSettings(theme=Theme.DARK, active_profile_id="abc", close_to_tray=True)
        service.save(settings)
        assert SettingsService(tmp_path / "settings.json").load() == settings

    def test_corrupt_file_quarantined(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text("{not json", encoding="utf-8")
        service = SettingsService(path)
        assert service.load() == AppSettings()
        assert "Defaults were restored" in service.load_warning
        assert not path.exists()
        assert len(list(tmp_path.glob("settings.corrupt-*.json"))) == 1

    def test_invalid_values_quarantined(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"theme": "purple"}), encoding="utf-8")
        service = SettingsService(path)
        assert service.load() == AppSettings()
        assert "theme" in service.load_warning

    def test_newer_schema_refused(self, tmp_path):
        path = tmp_path / "settings.json"
        path.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
        service = SettingsService(path)
        service.load()
        assert "newer" in service.load_warning

    def test_default_location_uses_data_dir(self, isolated_data_dir):
        service = SettingsService()
        service.save(AppSettings())
        assert (isolated_data_dir / "settings.json").exists()


# ----------------------------------------------------------------------------- migrations
class TestMigrations:
    def test_detect_version(self):
        assert detect_version({"schema_version": 2}) == 2
        assert detect_version({"version": 1}) == 1
        assert detect_version({"keywords": []}) == 1
        assert detect_version({"name": "x"}) == PROFILE_SCHEMA_VERSION

    def test_v1_to_current(self):
        data, migrated = migrate_profile(dict(V1_PROFILE))
        assert migrated
        assert data["schema_version"] == PROFILE_SCHEMA_VERSION
        profile = Profile.model_validate(data)
        assert profile.name == "Legacy"
        assert profile.target.mode is MonitorMode.REGION
        assert profile.target.region.to_rect().as_int_tuple() == (-100, 20, 300, 200)
        assert [r.pattern for r in profile.rules] == ["Accept", r"Order #\d+"]
        assert profile.rules[1].match_mode is MatchMode.REGEX
        assert all(r.action.click_type is ClickType.DOUBLE for r in profile.rules)
        assert profile.performance.scan_interval_ms == 500
        assert not profile.clicks.dry_run

    def test_v1_screen_mode_defaults(self):
        data, _ = migrate_profile({"keywords": ["OK"]})
        profile = Profile.model_validate(data)
        assert profile.target.mode is MonitorMode.SCREEN
        assert profile.clicks.dry_run

    def test_current_version_untouched(self):
        data = Profile.new("x").model_dump(mode="json")
        migrated, changed = migrate_profile(data)
        assert not changed
        assert migrated == data

    def test_future_version_refused(self):
        with pytest.raises(MigrationError, match="newer"):
            migrate_profile({"schema_version": PROFILE_SCHEMA_VERSION + 1, "name": "x"})

    @pytest.mark.parametrize(
        "data",
        [
            [],
            {"schema_version": 0},
            {"version": 1, "keywords": "Accept"},
            {"version": 1, "keywords": [42]},
            {"version": 1, "keywords": ["a"], "mode": "region", "region": [1, 2]},
        ],
    )
    def test_invalid_data(self, data):
        with pytest.raises(MigrationError):
            migrate_profile(data)


# ----------------------------------------------------------------------------- profiles
@pytest.fixture
def manager(tmp_path) -> ProfileManager:
    return ProfileManager(tmp_path / "profiles")


class TestProfileManager:
    def test_ensure_default(self, manager):
        default = manager.ensure_default()
        assert default.name == "Default"
        assert default.clicks.dry_run
        assert manager.ensure_default().id == default.id

    def test_create_rename_duplicate_delete(self, manager):
        a = manager.create("Work")
        b = manager.duplicate(a.id)
        assert b.name == "Work copy"
        assert b.id != a.id
        renamed = manager.rename(b.id, "Play")
        assert renamed.name == "Play"
        assert [p.name for p in manager.list()] == ["Play", "Work"]
        manager.delete(a.id)
        assert [p.name for p in manager.list()] == ["Play"]
        assert not (manager.directory / f"{a.id}.json").exists()

    def test_last_profile_cannot_be_deleted(self, manager):
        only = manager.create("Only")
        with pytest.raises(ProfileError, match="last profile"):
            manager.delete(only.id)

    def test_names_unique_case_insensitive(self, manager):
        manager.create("Work")
        with pytest.raises(ProfileError, match="already exists"):
            manager.create("work")
        other = manager.create("Other")
        with pytest.raises(ProfileError):
            manager.rename(other.id, "WORK")
        with pytest.raises(ProfileError):
            manager.create("  ")
        assert manager.unique_name("Work") == "Work (2)"

    def test_rename_to_same_name_allowed(self, manager):
        work = manager.create("Work")
        assert manager.rename(work.id, "Work").name == "Work"

    def test_unknown_profile(self, manager):
        with pytest.raises(ProfileError, match="not found"):
            manager.rename("nope", "x")

    def test_persistence_across_instances(self, manager):
        profile = manager.create("Saved")
        rule = KeywordRule(pattern="Continue", match_mode=MatchMode.EXACT)
        saved = manager.save(profile.model_copy(update={"rules": [rule]}))
        assert saved.updated_at >= profile.updated_at
        reloaded = ProfileManager(manager.directory).get(profile.id)
        assert reloaded is not None
        assert reloaded.rules[0].pattern == "Continue"
        assert reloaded.rules[0].id == rule.id

    def test_export_import_round_trip(self, manager, tmp_path):
        source = manager.create("Shared")
        live = manager.save(
            source.model_copy(
                update={
                    "rules": [KeywordRule(pattern="OK")],
                    "clicks": source.clicks.model_copy(update={"dry_run": False}),
                }
            )
        )
        export = tmp_path / "export.json"
        manager.export_file(live.id, export)
        imported = manager.import_file(export)
        assert imported.id != live.id
        assert imported.name == "Shared (2)"
        assert imported.clicks.dry_run  # imports never start live
        assert imported.rules[0].pattern == "OK"
        assert manager.get(imported.id) is not None

    def test_import_v1_file(self, manager, tmp_path):
        path = tmp_path / "legacy.json"
        path.write_text(json.dumps(V1_PROFILE), encoding="utf-8")
        imported = manager.import_file(path)
        assert imported.name == "Legacy"
        assert imported.clicks.dry_run
        assert imported.target.mode is MonitorMode.REGION

    @pytest.mark.parametrize(
        "content",
        [
            "{broken",
            json.dumps({"schema_version": 2, "name": "", "rules": []}),
            json.dumps({"schema_version": 99}),
        ],
    )
    def test_invalid_import(self, manager, tmp_path, content):
        path = tmp_path / "bad.json"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(ProfileError):
            manager.import_file(path)

    def test_import_missing_file(self, manager, tmp_path):
        with pytest.raises(ProfileError):
            manager.import_file(tmp_path / "missing.json")

    def test_corrupt_profile_quarantined_on_load(self, tmp_path):
        directory = tmp_path / "profiles"
        directory.mkdir()
        (directory / "broken.json").write_text("{nope", encoding="utf-8")
        good = Profile.new("Good")
        (directory / f"{good.id}.json").write_text(good.model_dump_json(), encoding="utf-8")
        manager = ProfileManager(directory)
        assert [p.name for p in manager.list()] == ["Good"]
        assert manager.warnings
        assert list(directory.glob("broken.corrupt-*.json"))

    def test_legacy_file_migrated_and_renamed_on_load(self, tmp_path):
        directory = tmp_path / "profiles"
        directory.mkdir()
        (directory / "legacy.json").write_text(json.dumps(V1_PROFILE), encoding="utf-8")
        manager = ProfileManager(directory)
        (profile,) = manager.list()
        assert not (directory / "legacy.json").exists()
        stored = json.loads((directory / f"{profile.id}.json").read_text(encoding="utf-8"))
        assert stored["schema_version"] == PROFILE_SCHEMA_VERSION

    def test_parse_profile_errors_are_readable(self):
        with pytest.raises(ProfileError, match="invalid"):
            parse_profile({"schema_version": 2, "name": "x", "rules": [{"pattern": ""}]})
        bad = {"schema_version": 2, "name": "x", "rules": [{"pattern": "(", "match_mode": "regex"}]}
        with pytest.raises(ProfileError, match="regular expression"):
            parse_profile(bad)

    def test_files_live_in_isolated_data_dir(self, isolated_data_dir):
        manager = ProfileManager()
        manager.create("X")
        assert Path(manager.directory) == isolated_data_dir / "profiles"
        assert len(list(manager.directory.glob("*.json"))) == 1
