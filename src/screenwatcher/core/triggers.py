"""Per-rule state machine: debounced appearance/disappearance and trigger modes.

OCR output flickers: a word may be missed for one frame and reappear in the
next. A keyword is only considered to have *appeared* after
``appear_frames`` consecutive detections and to have *disappeared* after
``disappear_frames`` consecutive misses, which prevents duplicate clicks in
"once per appearance" mode and suppresses one-frame false positives.
"""

from __future__ import annotations

from dataclasses import dataclass

from screenwatcher.models.detection import Detection
from screenwatcher.models.keyword import KeywordRule, TriggerMode

BLOCKED_RETRY_S = 1.0


@dataclass(slots=True)
class RuleState:
    present_streak: int = 0
    absent_streak: int = 0
    visible: bool = False
    armed: bool = True
    fired_this_session: bool = False
    last_action_at: float | None = None
    last_blocked_at: float | None = None
    last_blocked_reason: str = ""
    appearances: int = 0
    clicks: int = 0
    last_detection: Detection | None = None

    def reset_streaks(self) -> None:
        self.present_streak = 0
        self.absent_streak = 0


@dataclass(frozen=True, slots=True)
class TriggerUpdate:
    appeared: bool
    disappeared: bool
    should_fire: bool
    visible: bool


class RuleStateMachine:
    def __init__(self, appear_frames: int = 1, disappear_frames: int = 3) -> None:
        if appear_frames < 1 or disappear_frames < 1:
            raise ValueError("frame thresholds must be at least 1")
        self.appear_frames = appear_frames
        self.disappear_frames = disappear_frames

    def update(
        self, rule: KeywordRule, state: RuleState, detection: Detection | None, now: float
    ) -> TriggerUpdate:
        if detection is not None:
            state.present_streak += 1
            state.absent_streak = 0
            state.last_detection = detection
        else:
            state.absent_streak += 1
            state.present_streak = 0

        appeared = False
        disappeared = False
        if not state.visible and state.present_streak >= self.appear_frames:
            state.visible = True
            state.appearances += 1
            appeared = True
        elif state.visible and state.absent_streak >= self.disappear_frames:
            state.visible = False
            state.armed = True
            state.last_blocked_reason = ""
            disappeared = True

        return TriggerUpdate(appeared, disappeared, self._should_fire(rule, state, now), state.visible)

    @staticmethod
    def _cooldown_ok(rule: KeywordRule, state: RuleState, now: float) -> bool:
        if (
            state.last_action_at is not None
            and (now - state.last_action_at) * 1000.0 < rule.action.cooldown_ms
        ):
            return False
        if state.last_blocked_at is not None:
            retry = max(BLOCKED_RETRY_S, rule.action.cooldown_ms / 1000.0)
            if now - state.last_blocked_at < retry:
                return False
        return True

    def _should_fire(self, rule: KeywordRule, state: RuleState, now: float) -> bool:
        if not state.visible or not rule.enabled:
            return False
        trigger = rule.trigger
        if trigger is TriggerMode.DETECTION_ONLY:
            return False
        if trigger is TriggerMode.ONCE_PER_SESSION:
            return not state.fired_this_session and self._cooldown_ok(rule, state, now)
        if trigger is TriggerMode.ONCE_PER_APPEARANCE:
            return state.armed and self._cooldown_ok(rule, state, now)
        return self._cooldown_ok(rule, state, now)  # CONTINUOUS

    @staticmethod
    def rearm_for_live(state: RuleState) -> None:
        """Forget simulated (dry-run) firings when live clicking is enabled mid-session.

        A dry-run click must not consume the real one: a keyword that is still visible when the user switches
        to live clicking is acted on (subject to the normal rate limits), and once-per-session rules may fire.
        Visibility and streaks are kept, so keywords that are no longer on screen are not clicked.
        """
        state.armed = True
        state.fired_this_session = False
        state.last_action_at = None
        state.last_blocked_at = None
        state.last_blocked_reason = ""

    @staticmethod
    def record_fired(state: RuleState, now: float) -> None:
        """The action ran (or was simulated in dry-run mode)."""
        state.armed = False
        state.fired_this_session = True
        state.last_action_at = now
        state.last_blocked_at = None
        state.last_blocked_reason = ""
        state.clicks += 1

    @staticmethod
    def record_blocked(state: RuleState, now: float, reason: str) -> bool:
        """The action was refused by a safety check. Returns True when the reason is new (worth logging)."""
        is_new = reason != state.last_blocked_reason
        state.last_blocked_at = now
        state.last_blocked_reason = reason
        return is_new
