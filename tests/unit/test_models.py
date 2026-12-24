"""Pydantic model validation and invalid-configuration handling."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.configuration import (
    DEFAULT_SHORTCUTS,
    AppSettings,
    ShortcutAction,
    ShortcutSettings,
)
from screenwatcher.models.keyword import ClickAction, KeywordRule, MatchMode, TriggerMode
from screenwatcher.models.profile import MonitorMode, MonitorTarget, Profile, RegionModel, WindowTarget


class TestKeywordRule:
    def test_defaults(self):
        rule = KeywordRule(pattern="Accept")
        assert rule.match_mode is MatchMode.CONTAINS
        assert rule.trigger is TriggerMode.ONCE_PER_APPEARANCE
        assert rule.enabled
        assert not rule.case_sensitive
        assert rule.display_name == "Accept"
        assert len(rule.id) == 32

    def test_blank_pattern_rejected(self):
        with pytest.raises(ValidationError):
            KeywordRule(pattern="   ")
        with pytest.raises(ValidationError):
            KeywordRule(pattern="")

    def test_invalid_regex_rejected(self):
        with pytest.raises(ValidationError, match="invalid regular expression"):
            KeywordRule(pattern="[a-", match_mode=MatchMode.REGEX)

    def test_template_requires_path(self):
        with pytest.raises(ValidationError, match="template"):
            KeywordRule(pattern="btn", match_mode=MatchMode.TEMPLATE)

    def test_bounds_enforced(self):
        with pytest.raises(ValidationError):
            KeywordRule(pattern="x", fuzzy_threshold=0.2)
        with pytest.raises(ValidationError):
            KeywordRule(pattern="x", min_confidence=150)
        with pytest.raises(ValidationError):
            ClickAction(cooldown_ms=10)
        with pytest.raises(ValidationError):
            ClickAction(delay_ms=-1)

    def test_assignment_is_validated(self):
        rule = KeywordRule(pattern="x")
        with pytest.raises(ValidationError):
            rule.fuzzy_threshold = 5

    def test_duplicate_gets_new_id_and_name(self):
        rule = KeywordRule(pattern="Accept", name="Cookie banner")
        copy = rule.duplicate()
        assert copy.id != rule.id
        assert copy.name == "Cookie banner (copy)"
        assert copy.pattern == rule.pattern

    def test_unknown_fields_ignored(self):
        assert KeywordRule.model_validate({"pattern": "x", "future_option": 1}).pattern == "x"

    def test_labels(self):
        assert MatchMode.REGEX.label == "Regular expression"
        assert TriggerMode.CONTINUOUS.label == "Continuous"


class TestProfile:
    def test_new_profile_is_dry_run(self):
        profile = Profile.new("Test")
        assert profile.clicks.dry_run
        assert profile.target.mode is MonitorMode.SCREEN

    def test_name_required(self):
        with pytest.raises(ValidationError):
            Profile(name="  ")

    def test_region_mode_requires_region(self):
        with pytest.raises(ValidationError, match="region"):
            Profile(name="p", target=MonitorTarget(mode=MonitorMode.REGION))

    def test_window_mode_requires_window(self):
        with pytest.raises(ValidationError, match="window"):
            Profile(name="p", target=MonitorTarget(mode=MonitorMode.WINDOW))

    def test_region_must_be_positive(self):
        with pytest.raises(ValidationError):
            RegionModel(x=0, y=0, width=0, height=10)

    def test_region_round_trip_with_negative_coordinates(self):
        region = RegionModel.from_rect(Rect(-1280.4, -200, 300.2, 100))
        # outward rounding: left floor(-1280.4) = -1281, right ceil(-980.2) = -980
        assert (region.x, region.y, region.width, region.height) == (-1281, -200, 301, 100)
        assert region.to_rect() == Rect(-1281, -200, 301, 100)

    def test_duplicate_rule_ids_rejected(self):
        rule = KeywordRule(pattern="a")
        with pytest.raises(ValidationError, match="unique"):
            Profile(name="p", rules=[rule, rule])

    def test_priorities_normalised_to_order(self):
        rules = [
            KeywordRule(pattern="c", priority=7),
            KeywordRule(pattern="a", priority=1),
            KeywordRule(pattern="b", priority=3),
        ]
        profile = Profile(name="p", rules=rules)
        assert [r.pattern for r in profile.rules] == ["a", "b", "c"]
        assert [r.priority for r in profile.rules] == [1, 2, 3]

    def test_reordered(self):
        profile = Profile(name="p", rules=[KeywordRule(pattern="a"), KeywordRule(pattern="b")])
        swapped = profile.reordered(list(reversed(profile.rules)))
        assert [r.pattern for r in swapped.rules] == ["b", "a"]
        assert [r.priority for r in swapped.rules] == [1, 2]

    def test_enabled_rules_and_text_rule_detection(self, tmp_path):
        template = KeywordRule(
            pattern="t", match_mode=MatchMode.TEMPLATE, template_path=str(tmp_path / "t.png")
        )
        disabled = KeywordRule(pattern="x", enabled=False)
        profile = Profile(name="p", rules=[template, disabled])
        assert profile.enabled_rules() == [template]
        assert not profile.has_text_rules()

    def test_copy_as(self):
        profile = Profile(name="p", rules=[KeywordRule(pattern="a")])
        copy = profile.copy_as("q")
        assert copy.id != profile.id
        assert copy.name == "q"
        assert copy.rules[0].pattern == "a"

    def test_json_round_trip(self):
        profile = Profile(
            name="p",
            target=MonitorTarget(
                mode=MonitorMode.WINDOW, window=WindowTarget(app_name="Safari", title="Shop")
            ),
            rules=[KeywordRule(pattern=r"\d+", match_mode=MatchMode.REGEX)],
        )
        restored = Profile.model_validate_json(profile.model_dump_json())
        assert restored == profile

    def test_window_target_label(self):
        assert WindowTarget(app_name="Safari", title="Shop").label == "Safari — Shop"
        assert WindowTarget(app_name="Safari").label == "Safari"


class TestShortcutSettings:
    def test_defaults_match_specification(self):
        settings = ShortcutSettings()
        assert settings.bindings[ShortcutAction.TOGGLE_MONITORING] == "Ctrl+Shift+S"
        assert settings.bindings[ShortcutAction.STOP_MONITORING] == "Ctrl+Shift+X"
        assert settings.bindings[ShortcutAction.SELECT_REGION] == "Ctrl+Shift+R"
        assert settings.bindings[ShortcutAction.TOGGLE_DRY_RUN] == "Ctrl+Shift+D"
        assert settings.bindings[ShortcutAction.EMERGENCY_STOP] == "Ctrl+Shift+Esc"

    def test_bindings_normalised(self):
        settings = ShortcutSettings(bindings={ShortcutAction.STOP_MONITORING: "shift + control + q"})
        assert settings.bindings[ShortcutAction.STOP_MONITORING] == "Ctrl+Shift+Q"

    def test_missing_bindings_filled_from_defaults(self):
        settings = ShortcutSettings(bindings={})
        assert settings.bindings == dict(DEFAULT_SHORTCUTS)

    def test_duplicates_rejected(self):
        with pytest.raises(ValidationError, match="assigned to both"):
            ShortcutSettings(bindings={ShortcutAction.STOP_MONITORING: "Ctrl+Shift+S"})

    def test_invalid_rejected(self):
        with pytest.raises(ValidationError):
            ShortcutSettings(bindings={ShortcutAction.STOP_MONITORING: "Ctrl+Banana"})

    def test_empty_binding_disables(self):
        settings = ShortcutSettings(bindings={ShortcutAction.SELECT_REGION: ""})
        assert settings.bindings[ShortcutAction.SELECT_REGION] == ""


def test_app_settings_defaults():
    settings = AppSettings()
    assert settings.theme.value == "system"
    assert settings.notifications.on_error
    assert settings.active_profile_id is None
