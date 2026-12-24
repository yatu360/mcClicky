"""Rule state machine: hysteresis, trigger modes and cooldowns."""

from __future__ import annotations

import pytest

from screenwatcher.core.coordinates import Rect
from screenwatcher.core.triggers import BLOCKED_RETRY_S, RuleState, RuleStateMachine
from screenwatcher.models.detection import Detection
from screenwatcher.models.keyword import ClickAction, KeywordRule, TriggerMode

DET = Detection("r", "Accept", "Accept", "Accept", "Accept", 95, 1.0, Rect(0, 0, 10, 10), Rect(0, 0, 10, 10))


def make_rule(trigger: TriggerMode, cooldown_ms: int = 1000) -> KeywordRule:
    return KeywordRule(pattern="Accept", trigger=trigger, action=ClickAction(cooldown_ms=cooldown_ms))


def step(machine, rule, state, present, now, *, fire_if_allowed=True):
    update = machine.update(rule, state, DET if present else None, now)
    if update.should_fire and fire_if_allowed:
        machine.record_fired(state, now)
    return update


class TestHysteresis:
    def test_appear_threshold_requires_consecutive_frames(self):
        machine = RuleStateMachine(appear_frames=3, disappear_frames=2)
        rule, state = make_rule(TriggerMode.DETECTION_ONLY), RuleState()
        assert not machine.update(rule, state, DET, 0).appeared
        assert not machine.update(rule, state, DET, 0.1).appeared
        update = machine.update(rule, state, DET, 0.2)
        assert update.appeared
        assert update.visible
        assert state.appearances == 1

    def test_single_frame_false_positive_ignored(self):
        machine = RuleStateMachine(appear_frames=2, disappear_frames=2)
        rule, state = make_rule(TriggerMode.ONCE_PER_APPEARANCE), RuleState()
        assert not machine.update(rule, state, DET, 0).should_fire
        assert not machine.update(rule, state, None, 0.1).should_fire
        assert not state.visible

    def test_disappear_threshold(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=3)
        rule, state = make_rule(TriggerMode.DETECTION_ONLY), RuleState()
        machine.update(rule, state, DET, 0)
        assert not machine.update(rule, state, None, 1).disappeared
        assert not machine.update(rule, state, None, 2).disappeared
        assert machine.update(rule, state, None, 3).disappeared
        assert not state.visible

    def test_invalid_thresholds(self):
        with pytest.raises(ValueError):
            RuleStateMachine(appear_frames=0)


class TestOncePerAppearance:
    def test_clicks_once_then_rearms_after_disappearance(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=2)
        rule, state = make_rule(TriggerMode.ONCE_PER_APPEARANCE, cooldown_ms=50), RuleState()
        fired = [step(machine, rule, state, True, t / 10).should_fire for t in range(5)]
        assert fired == [True, False, False, False, False]
        step(machine, rule, state, False, 1.0)
        assert step(machine, rule, state, False, 1.1).disappeared
        assert step(machine, rule, state, True, 1.2).should_fire
        assert state.clicks == 2

    def test_ocr_flicker_does_not_cause_duplicate_clicks(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=3)
        rule, state = make_rule(TriggerMode.ONCE_PER_APPEARANCE, cooldown_ms=50), RuleState()
        pattern = [True, False, True, False, False, True, True, False, True]
        fires = sum(step(machine, rule, state, present, i).should_fire for i, present in enumerate(pattern))
        assert fires == 1

    def test_cooldown_applies_on_quick_reappearance(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=1)
        rule, state = make_rule(TriggerMode.ONCE_PER_APPEARANCE, cooldown_ms=1000), RuleState()
        assert step(machine, rule, state, True, 0.0).should_fire
        assert step(machine, rule, state, False, 0.1).disappeared
        assert not step(machine, rule, state, True, 0.2).should_fire  # re-armed but cooling down
        assert step(machine, rule, state, True, 1.1).should_fire


class TestContinuous:
    def test_repeats_respecting_cooldown(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=2)
        rule, state = make_rule(TriggerMode.CONTINUOUS, cooldown_ms=300), RuleState()
        times = [0.0, 0.1, 0.2, 0.3, 0.45, 0.6, 0.65]
        fired = [t for t in times if step(machine, rule, state, True, t).should_fire]
        assert fired == [0.0, 0.3, 0.6]

    def test_stops_when_not_visible(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=1)
        rule, state = make_rule(TriggerMode.CONTINUOUS, cooldown_ms=50), RuleState()
        step(machine, rule, state, True, 0)
        assert not step(machine, rule, state, False, 1).should_fire


class TestOncePerSession:
    def test_fires_once_even_after_reappearing(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=1)
        rule, state = make_rule(TriggerMode.ONCE_PER_SESSION, cooldown_ms=50), RuleState()
        assert step(machine, rule, state, True, 0).should_fire
        step(machine, rule, state, False, 1)
        assert not step(machine, rule, state, True, 2).should_fire
        assert state.fired_this_session


class TestDetectionOnly:
    def test_never_fires_but_reports_appearance(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=1)
        rule, state = make_rule(TriggerMode.DETECTION_ONLY), RuleState()
        update = machine.update(rule, state, DET, 0)
        assert update.appeared
        assert not update.should_fire


class TestBlockedAndDisabled:
    def test_blocked_retry_backoff_and_new_reason_flag(self):
        machine = RuleStateMachine(appear_frames=1, disappear_frames=5)
        rule, state = make_rule(TriggerMode.ONCE_PER_APPEARANCE, cooldown_ms=50), RuleState()
        assert machine.update(rule, state, DET, 0).should_fire
        assert machine.record_blocked(state, 0, "covered")
        assert not machine.record_blocked(state, 0.1, "covered")
        assert machine.record_blocked(state, 0.2, "other reason")
        assert not machine.update(rule, state, DET, 0.5).should_fire
        assert machine.update(rule, state, DET, 0.2 + BLOCKED_RETRY_S).should_fire
        machine.record_fired(state, 2.0)
        assert state.last_blocked_at is None
        assert state.last_blocked_reason == ""

    def test_disabled_rule_never_fires(self):
        machine = RuleStateMachine()
        rule = make_rule(TriggerMode.CONTINUOUS).model_copy(update={"enabled": False})
        assert not machine.update(rule, RuleState(), DET, 0).should_fire

    def test_reset_streaks(self):
        state = RuleState(present_streak=4, absent_streak=2)
        state.reset_streaks()
        assert (state.present_streak, state.absent_streak) == (0, 0)


def test_rearm_for_live_restores_once_triggers():
    from screenwatcher.core.triggers import RuleState, RuleStateMachine

    state = RuleState(
        visible=True, armed=False, fired_this_session=True, last_action_at=5.0, present_streak=4
    )
    RuleStateMachine.rearm_for_live(state)
    assert state.armed is True
    assert state.fired_this_session is False
    assert state.last_action_at is None
    assert state.visible is True
    assert state.present_streak == 4
