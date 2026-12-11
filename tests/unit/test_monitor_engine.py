"""MonitorEngine lifecycle, threading and safety behaviour (with fakes only)."""

from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest

from fakes import FakeCapture, FakePlatform, ScriptedOcr, coordinate_screen
from screenwatcher.capture.base import CaptureError, WindowInfo
from screenwatcher.core import monitor as monitor_module
from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.core.events import ActivityEvent, EmergencyStopped, EventKind, MonitorState, StateChanged
from screenwatcher.core.monitor import EngineError, LatestFrameSlot, MonitorEngine
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.keyword import ClickAction, KeywordRule, MatchMode, TriggerMode
from screenwatcher.models.profile import (
    ClickSettings,
    MonitorMode,
    MonitorTarget,
    OcrSettings,
    PerformanceSettings,
    PreprocessingSettings,
    Profile,
    WindowTarget,
)
from screenwatcher.ocr.base import OcrUnavailableError
from screenwatcher.platform.base import PermissionStatus

PASSTHROUGH = PreprocessingSettings(grayscale=False, background="light")
ACCEPT = [OcrWord("Accept", 95, Rect(200, 100, 120, 40)), OcrWord("cookies", 92, Rect(330, 100, 140, 40))]


def wait_for(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return predicate()


def make_profile(
    rules: list[KeywordRule] | None = None,
    *,
    dry_run: bool = True,
    target: MonitorTarget | None = None,
    clicks: dict | None = None,
    **perf,
) -> Profile:
    performance = {"scan_interval_ms": 20, "full_refresh_ms": 0, "change_detection": False}
    performance.update(perf)
    click_settings = {"dry_run": dry_run, "max_clicks_per_second": 50, "revalidate_after_ms": 0}
    click_settings.update(clicks or {})
    return Profile(
        name="test",
        rules=rules
        if rules is not None
        else [KeywordRule(pattern="Accept cookies", match_mode=MatchMode.EXACT)],
        target=target or MonitorTarget(),
        ocr=OcrSettings(min_confidence=0, preprocessing=PASSTHROUGH),
        performance=PerformanceSettings(**performance),
        clicks=ClickSettings(**click_settings),
    )


class Rig:
    def __init__(
        self, words=ACCEPT, *, platform: FakePlatform | None = None, scale: float = 1.0, capture=None
    ):
        self.ocr = ScriptedOcr(words)
        self.platform = platform or FakePlatform()
        self.capture = capture or FakeCapture(coordinate_screen(scale), scale=scale)
        self.engine = MonitorEngine(
            self.platform,
            capture_factory=lambda resolution: self.capture,
            ocr_factory=lambda settings: self.ocr,
        )
        self.events: list = []
        self.engine.events.subscribe(self.events.append)

    def activity(self, kind: EventKind | None = None) -> list[ActivityEvent]:
        return [
            e for e in list(self.events) if isinstance(e, ActivityEvent) and (kind is None or e.kind is kind)
        ]

    def states(self) -> list[MonitorState]:
        return [e.state for e in list(self.events) if isinstance(e, StateChanged)]


@pytest.fixture
def rig():
    rigs: list[Rig] = []

    def factory(*args, **kwargs) -> Rig:
        r = Rig(*args, **kwargs)
        rigs.append(r)
        return r

    yield factory
    for r in rigs:
        if r.ocr.block is not None:
            r.ocr.block.set()
        r.engine.stop("test teardown")
        r.engine.wait_until_stopped(5)


# ----------------------------------------------------------------------------- lifecycle
def test_start_pause_resume_stop_states(rig):
    r = rig()
    r.engine.start(make_profile())
    assert r.engine.state is MonitorState.RUNNING
    r.engine.pause()
    assert r.engine.state is MonitorState.PAUSED
    r.engine.resume()
    assert r.engine.state is MonitorState.RUNNING
    r.engine.toggle_pause()
    assert r.engine.state is MonitorState.PAUSED
    r.engine.toggle_pause()
    r.engine.stop()
    assert r.engine.wait_until_stopped(5)
    assert r.states() == [
        MonitorState.STARTING,
        MonitorState.RUNNING,
        MonitorState.PAUSED,
        MonitorState.RUNNING,
        MonitorState.PAUSED,
        MonitorState.RUNNING,
        MonitorState.STOPPING,
        MonitorState.STOPPED,
    ]
    assert r.capture.closed


def test_cannot_start_twice(rig):
    r = rig()
    r.engine.start(make_profile())
    with pytest.raises(EngineError, match="already"):
        r.engine.start(make_profile())


def test_restart_after_stop(rig):
    r = rig()
    r.engine.start(make_profile())
    r.engine.stop()
    assert r.engine.wait_until_stopped(5)
    r.engine.start(make_profile())
    assert r.engine.state is MonitorState.RUNNING


def test_screen_recording_denied_refuses_to_start(rig):
    r = rig(platform=FakePlatform(permissions=PermissionStatus(screen_recording=False, accessibility=True)))
    with pytest.raises(EngineError, match="Screen Recording"):
        r.engine.start(make_profile())
    assert r.engine.state is MonitorState.STOPPED


def test_accessibility_required_only_for_live_clicking(rig):
    r = rig(platform=FakePlatform(permissions=PermissionStatus(screen_recording=True, accessibility=False)))
    with pytest.raises(EngineError, match="Accessibility"):
        r.engine.start(make_profile(dry_run=False))
    r.engine.start(make_profile(dry_run=True))
    assert r.engine.state is MonitorState.RUNNING


def test_missing_ocr_engine_refuses_to_start(rig):
    r = rig()

    def unavailable(settings):
        raise OcrUnavailableError("Tesseract is not installed")

    r.engine._ocr_factory = unavailable
    with pytest.raises(EngineError, match="Tesseract"):
        r.engine.start(make_profile())
    assert r.engine.state is MonitorState.STOPPED


def test_disconnected_display_refuses_to_start(rig):
    r = rig()
    with pytest.raises(EngineError, match="not connected"):
        r.engine.start(make_profile(target=MonitorTarget(mode=MonitorMode.SCREEN, display_index=5)))


def test_no_rules_warns(rig):
    r = rig()
    r.engine.start(make_profile(rules=[]))
    assert any("No enabled keyword rules" in e.message for e in r.activity(EventKind.WARNING))


def test_never_auto_starts():
    engine = MonitorEngine(FakePlatform(), capture_factory=lambda res: FakeCapture())
    assert engine.state is MonitorState.STOPPED
    assert not engine.is_active


# ----------------------------------------------------------------------------- detection & clicking
def test_dry_run_is_default_and_never_clicks(rig):
    r = rig()
    profile = Profile.new("fresh")
    assert profile.clicks.dry_run
    profile = make_profile(clicks={"dry_run": True})
    r.engine.start(profile)
    assert wait_for(lambda: r.activity(EventKind.DRY_RUN))
    assert r.platform.mouse.clicks == []
    event = r.activity(EventKind.DRY_RUN)[0]
    assert (event.x, event.y) == (335, 120)
    assert r.engine.stats_snapshot().dry_run_clicks == 1


def test_live_click_uses_retina_corrected_coordinates(rig):
    r = rig(scale=2.0)
    r.engine.start(make_profile(dry_run=False))
    assert wait_for(lambda: r.platform.mouse.clicks)
    point, _ = r.platform.mouse.clicks[0]
    # words span x 200..470, y 100..140 frame px at 2x -> desktop centre (167.5, 60)
    assert point == Point(167.5, 60)
    detection = r.activity(EventKind.DETECTION)[0]
    assert detection.detected_text == "Accept cookies"
    assert detection.latency_ms is not None


def test_once_per_appearance_clicks_once_while_visible(rig):
    r = rig()
    r.engine.start(make_profile(dry_run=False))
    assert wait_for(lambda: r.engine.stats_snapshot().frames_analyzed >= 8)
    assert len(r.platform.mouse.clicks) == 1


def test_continuous_mode_repeats_with_cooldown(rig):
    rule = KeywordRule(
        pattern="Accept",
        trigger=TriggerMode.CONTINUOUS,
        action=ClickAction(cooldown_ms=60, restore_mouse=False),
    )
    r = rig()
    r.engine.start(make_profile([rule], dry_run=False))
    assert wait_for(lambda: len(r.platform.mouse.clicks) >= 3)


def test_priority_and_one_action_per_frame(rig):
    high = KeywordRule(
        pattern="cookies", name="high", trigger=TriggerMode.CONTINUOUS, action=ClickAction(cooldown_ms=60_000)
    )
    low = KeywordRule(
        pattern="Accept", name="low", trigger=TriggerMode.CONTINUOUS, action=ClickAction(cooldown_ms=60_000)
    )
    r = rig()
    r.engine.start(make_profile([high, low]))
    assert wait_for(lambda: len(r.activity(EventKind.DRY_RUN)) >= 2)
    names = [e.rule_name for e in r.activity(EventKind.DRY_RUN)]
    assert names[:2] == ["high", "low"]
    analyzed_between = r.engine.stats_snapshot().frames_analyzed
    assert analyzed_between >= 2  # each action needed its own frame


def test_click_forces_full_revalidation_of_unchanged_screen(rig):
    rule = KeywordRule(
        pattern="Accept", trigger=TriggerMode.CONTINUOUS, action=ClickAction(cooldown_ms=60_000)
    )
    r = rig()
    r.engine.start(make_profile([rule], change_detection=True))
    assert wait_for(lambda: r.engine.stats_snapshot().frames_analyzed >= 10)
    # 1st frame: forced at start; 2nd: forced after the (dry-run) click; then the static screen is skipped.
    assert r.ocr.calls == 2
    assert r.engine.stats_snapshot().ocr_skipped >= 5


def test_detection_only_never_acts(rig):
    rule = KeywordRule(pattern="Accept", trigger=TriggerMode.DETECTION_ONLY)
    r = rig()
    r.engine.start(make_profile([rule], dry_run=False))
    assert wait_for(lambda: r.activity(EventKind.DETECTION))
    assert wait_for(lambda: r.engine.stats_snapshot().frames_analyzed >= 5)
    assert r.platform.mouse.clicks == []
    assert r.activity(EventKind.DRY_RUN) == []


def test_preview_and_stats_are_measured(rig):
    r = rig()
    r.engine.start(make_profile())
    assert wait_for(lambda: r.engine.stats_snapshot().frames_analyzed >= 3)
    preview = r.engine.latest_preview()
    assert preview is not None
    assert [w.text for w in preview.words] == ["Accept", "cookies"]
    assert len(preview.detections) == 1
    snap = r.engine.stats_snapshot()
    assert snap.scan_rate > 0
    assert snap.avg_capture_ms is not None
    assert snap.avg_ocr_ms is not None
    assert snap.detections == 1
    assert "Accept cookies" in snap.last_detection


# ----------------------------------------------------------------------------- stopping & safety
def test_emergency_stop_while_ocr_running_is_immediate(rig):
    r = rig()
    r.ocr.block = threading.Event()
    r.engine.start(make_profile(dry_run=False))
    assert r.ocr.started.wait(2)
    started = time.perf_counter()
    r.engine.emergency_stop("hotkey")
    assert time.perf_counter() - started < 0.1
    assert r.engine.emergency.is_set()
    r.ocr.block.set()  # let the in-flight OCR finish
    assert r.engine.wait_until_stopped(5)
    assert r.platform.mouse.clicks == []
    assert any(isinstance(e, EmergencyStopped) for e in r.events)
    assert any("EMERGENCY STOP" in e.message for e in r.activity(EventKind.WARNING))


def test_stop_cancels_pending_click_during_delay(rig):
    rule = KeywordRule(pattern="Accept", action=ClickAction(delay_ms=10_000))
    r = rig()
    r.engine.start(make_profile([rule], dry_run=False))
    assert wait_for(lambda: r.activity(EventKind.DETECTION))
    time.sleep(0.05)
    started = time.perf_counter()
    r.engine.stop()
    assert r.engine.wait_until_stopped(3)
    assert time.perf_counter() - started < 2.0
    assert r.platform.mouse.clicks == []


def test_pause_cancels_pending_click(rig):
    rule = KeywordRule(pattern="Accept", action=ClickAction(delay_ms=10_000))
    r = rig()
    r.engine.start(make_profile([rule], dry_run=False))
    assert wait_for(lambda: r.activity(EventKind.DETECTION))
    time.sleep(0.05)
    r.engine.pause()
    time.sleep(0.1)
    assert r.platform.mouse.clicks == []


def test_corner_failsafe_watchdog(rig):
    r = rig(words=[])
    r.engine.start(make_profile())
    time.sleep(0.15)
    r.platform.mouse.set_position(Point(0, 0))
    assert wait_for(lambda: r.engine.state is MonitorState.STOPPED)
    assert r.engine.emergency.is_set()
    assert "corner" in r.engine.emergency.reason


def test_session_click_limit_stops_engine(rig):
    rule = KeywordRule(pattern="Accept", trigger=TriggerMode.CONTINUOUS, action=ClickAction(cooldown_ms=50))
    r = rig()
    r.engine.start(make_profile([rule], clicks={"max_clicks_per_session": 2}))
    assert wait_for(lambda: r.engine.state is MonitorState.STOPPED)
    assert r.engine.stats_snapshot().dry_run_clicks == 2
    assert "Session click limit" in r.engine.state_reason


def test_click_storm_pauses(rig):
    rule = KeywordRule(pattern="Accept", trigger=TriggerMode.CONTINUOUS, action=ClickAction(cooldown_ms=50))
    r = rig()
    r.engine.start(make_profile([rule], clicks={"max_clicks_per_second": 0.1}))
    assert wait_for(lambda: r.engine.state is MonitorState.PAUSED, timeout=8)
    assert r.engine.state_reason == "Click storm protection"
    assert r.engine.stats_snapshot().dry_run_clicks == 1


def test_repeated_capture_failures_stop_monitoring(rig, monkeypatch):
    monkeypatch.setattr(monitor_module, "WAIT_POLL_S", 0.01)

    class Broken(FakeCapture):
        def grab(self, region):
            raise CaptureError("display asleep")

    r = rig(capture=Broken())
    r.engine.start(make_profile())
    assert wait_for(lambda: r.engine.state is MonitorState.STOPPED)
    assert "Screen capture failed" in r.engine.state_reason
    assert r.activity(EventKind.ERROR)


# ----------------------------------------------------------------------------- live updates
def test_update_profile_adds_rules_and_toggles_dry_run(rig):
    r = rig()
    profile = make_profile([KeywordRule(pattern="nothing-here")])
    r.engine.start(profile)
    assert wait_for(lambda: r.engine.stats_snapshot().frames_analyzed >= 2)
    assert r.activity(EventKind.DETECTION) == []
    added = KeywordRule(pattern="cookies", trigger=TriggerMode.DETECTION_ONLY)
    r.engine.update_profile(profile.model_copy(update={"rules": [*profile.rules, added]}))
    assert wait_for(lambda: r.activity(EventKind.DETECTION))
    updated = r.engine.set_dry_run(False)
    assert updated is not None
    assert not updated.clicks.dry_run
    assert not r.engine.profile.clicks.dry_run
    assert any("LIVE" in e.message for e in r.activity(EventKind.WARNING))


def test_update_profile_removes_rule_state(rig):
    r = rig()
    profile = make_profile()
    r.engine.start(profile)
    assert wait_for(lambda: r.engine.rule_states())
    r.engine.update_profile(profile.model_copy(update={"rules": []}))
    assert r.engine.rule_states() == {}


def test_set_dry_run_refused_without_accessibility(rig):
    platform = FakePlatform()
    r = rig(platform=platform)
    r.engine.start(make_profile())
    platform.set_permissions(PermissionStatus(screen_recording=True, accessibility=False))
    r.engine.set_dry_run(False)
    assert r.engine.profile.clicks.dry_run
    assert r.activity(EventKind.ERROR)


def test_target_change_requires_restart_notice(rig):
    r = rig()
    profile = make_profile()
    r.engine.start(profile)
    region = MonitorTarget(mode=MonitorMode.REGION, region={"x": 0, "y": 0, "width": 10, "height": 10})
    r.engine.update_profile(profile.model_copy(update={"target": region}))
    assert any("restarts" in e.message for e in r.activity(EventKind.INFO))


# ----------------------------------------------------------------------------- window mode
WINDOW = WindowInfo(77, 4242, "Simulator", "iPhone", Rect(100, 100, 400, 300))


def window_profile(**kwargs) -> Profile:
    target = MonitorTarget(
        mode=MonitorMode.WINDOW, window=WindowTarget(app_name="Simulator", title="iPhone", window_id=77)
    )
    return make_profile(target=target, **kwargs)


def test_window_capture_follows_moves(rig):
    platform = FakePlatform(windows=[WINDOW])
    r = rig(words=[], platform=platform)
    r.engine.start(window_profile())
    assert wait_for(lambda: r.capture.grabs and r.capture.grabs[-1] == WINDOW.bounds)
    platform.windows[77] = replace(WINDOW, bounds=Rect(300, 200, 400, 300))
    assert wait_for(lambda: r.capture.grabs[-1] == Rect(300, 200, 400, 300))


def test_window_minimised_waits_then_resumes(rig):
    platform = FakePlatform(windows=[WINDOW])
    r = rig(words=[], platform=platform)
    r.engine.start(window_profile())
    assert wait_for(lambda: r.capture.grabs)
    platform.windows[77] = replace(WINDOW, minimized=True, on_screen=False)
    assert wait_for(lambda: r.engine.state is MonitorState.WAITING)
    assert "minimised" in r.engine.state_reason
    platform.windows[77] = WINDOW
    assert wait_for(lambda: r.engine.state is MonitorState.RUNNING)
    assert any("available again" in e.message for e in r.activity(EventKind.INFO))


def test_window_closed_waits_then_reattaches(rig):
    platform = FakePlatform(windows=[WINDOW])
    r = rig(words=[], platform=platform)
    r.engine.start(window_profile())
    assert wait_for(lambda: r.capture.grabs)
    del platform.windows[77]
    assert wait_for(lambda: r.engine.state is MonitorState.WAITING)
    assert "closed" in r.engine.state_reason
    reopened = replace(WINDOW, id=78, bounds=Rect(50, 60, 400, 300))
    platform.windows[78] = reopened
    assert wait_for(lambda: r.engine.state is MonitorState.RUNNING)
    assert wait_for(lambda: r.capture.grabs[-1] == reopened.bounds)
    assert any("Re-attached" in e.message for e in r.activity(EventKind.INFO))


def test_window_mode_click_requires_target_on_top(rig):
    cover = WindowInfo(5, 999, "Notes", "Popup", Rect(0, 0, 1000, 800))
    platform = FakePlatform(windows=[cover, WINDOW])
    # words in global pixels inside the window region (100,100)-(500,400)
    words = [OcrWord("Accept", 95, Rect(200, 150, 100, 30))]
    r = rig(words=words, platform=platform)
    r.engine.start(window_profile(rules=[KeywordRule(pattern="Accept")], dry_run=False))
    assert wait_for(lambda: r.activity(EventKind.SKIPPED))
    assert "covered" in r.activity(EventKind.SKIPPED)[0].message
    assert platform.mouse.clicks == []


# ----------------------------------------------------------------------------- misc
def test_analyze_once_does_not_click():
    platform = FakePlatform()
    ocr = ScriptedOcr(ACCEPT)
    engine = MonitorEngine(
        platform, capture_factory=lambda res: FakeCapture(coordinate_screen()), ocr_factory=lambda s: ocr
    )
    snapshot = engine.analyze_once(make_profile(dry_run=False))
    assert len(snapshot.detections) == 1
    assert snapshot.ocr_performed
    assert platform.mouse.clicks == []
    assert engine.state is MonitorState.STOPPED


def test_process_frame_requires_running_engine():
    engine = MonitorEngine(FakePlatform(), capture_factory=lambda res: FakeCapture())
    with pytest.raises(EngineError):
        engine.process_frame(None)  # type: ignore[arg-type]


def test_latest_frame_slot_replaces_unconsumed_frames():
    slot = LatestFrameSlot()
    assert not slot.put("a")  # type: ignore[arg-type]
    assert slot.put("b")  # type: ignore[arg-type]
    assert slot.take(0.01) == "b"
    assert slot.take(0.01) is None
    slot.put("c")  # type: ignore[arg-type]
    slot.clear()
    assert slot.take(0.01) is None


def test_enabling_live_clicks_rearms_rules_that_fired_in_dry_run(rig):
    """A simulated click must not consume the real one when the user switches to live clicking."""
    r = rig()
    rules = [
        KeywordRule(
            pattern="Accept cookies", match_mode=MatchMode.EXACT, trigger=TriggerMode.ONCE_PER_APPEARANCE
        ),
    ]
    assert r.engine.start(make_profile(rules, dry_run=True)) is None
    assert wait_for(lambda: r.activity(EventKind.DRY_RUN))
    time.sleep(0.1)
    assert len(r.activity(EventKind.DRY_RUN)) == 1  # once per appearance
    assert r.platform.mouse.clicks == []

    r.engine.set_dry_run(False)
    assert wait_for(lambda: len(r.platform.mouse.clicks) == 1)
    time.sleep(0.15)
    assert len(r.platform.mouse.clicks) == 1  # still once per appearance afterwards


def test_rearm_does_not_click_keywords_that_are_gone(rig):
    r = rig()
    assert r.engine.start(make_profile(dry_run=True)) is None
    assert wait_for(lambda: r.activity(EventKind.DRY_RUN))
    r.ocr.set_words([])
    assert wait_for(lambda: not any(s.visible for s in r.engine.rule_states().values()))
    r.engine.set_dry_run(False)
    time.sleep(0.2)
    assert r.platform.mouse.clicks == []
