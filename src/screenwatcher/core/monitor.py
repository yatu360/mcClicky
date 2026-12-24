"""The monitoring engine: lifecycle, worker threads and the detect → act loop.

Threads (none of them the GUI thread):

``capture``
    Resolves the target (tracking window moves, pausing when it disappears),
    grabs a frame when the recognition thread is ready and the scan interval
    has elapsed, masks ScreenWatcher's own windows and posts the frame to a
    single-slot mailbox (so frames can never pile up).
``recognition``
    Takes the newest frame, drops it if stale, runs the detection pipeline,
    advances every rule's state machine and submits at most one action per
    frame (highest priority first). After any click the next frame is fully
    re-recognised so the screen state is revalidated before the next action.
``action``
    Executes clicks from a bounded queue with cancellation support.
``watchdog``
    Polls the mouse for the screen-corner failsafe.

The public methods are thread-safe and never block on OCR, so stop and
emergency stop take effect immediately.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from screenwatcher.capture.base import CaptureBackend, CaptureError, Frame, WindowInfo
from screenwatcher.capture.region import CaptureSource, DisplaySource, RegionSource, SourceState
from screenwatcher.capture.screen import create_capture_backend
from screenwatcher.capture.window import WindowSource
from screenwatcher.core.automation import ClickExecutor, ClickOutcome, ClickRequest, ClickResult
from screenwatcher.core.coordinates import MonitorInfo, Rect, clip_to_monitors, is_near_screen_corner
from screenwatcher.core.detection import AnalysisResult, DetectionPipeline, mask_regions
from screenwatcher.core.events import (
    ActivityEvent,
    EmergencyStopped,
    EventBus,
    EventKind,
    MonitorState,
    StateChanged,
)
from screenwatcher.core.safety import ClickRateLimiter, EmergencyStop, ExclusionZones, StormGuard
from screenwatcher.core.stats import EngineStats, StatsSnapshot
from screenwatcher.core.triggers import RuleState, RuleStateMachine
from screenwatcher.models.detection import Detection, OcrWord
from screenwatcher.models.keyword import KeywordRule
from screenwatcher.models.profile import CaptureResolution, MonitorMode, OcrSettings, Profile
from screenwatcher.ocr import create_engine
from screenwatcher.ocr.base import OcrEngine, OcrError, OcrUnavailableError
from screenwatcher.platform.base import PlatformServices

log = logging.getLogger(__name__)

CaptureFactory = Callable[[CaptureResolution], CaptureBackend]
OcrFactory = Callable[[OcrSettings], OcrEngine]

WAIT_POLL_S = 0.5
MAX_CONSECUTIVE_ERRORS = 8
JOIN_TIMEOUT_S = 5.0
ERROR_REPEAT_S = 5.0


class EngineError(RuntimeError):
    """Monitoring cannot start (bad configuration, missing permission or OCR engine)."""


@dataclass(frozen=True, slots=True)
class PreviewSnapshot:
    frame: Frame
    words: list[OcrWord]
    detections: list[Detection]
    ocr_performed: bool
    roi: Rect | None
    ocr_ms: float

    @classmethod
    def from_result(cls, result: AnalysisResult) -> PreviewSnapshot:
        return cls(
            result.frame,
            result.words,
            result.all_detections(),
            result.ocr_performed,
            result.roi,
            result.ocr_ms,
        )


class LatestFrameSlot:
    """A one-element mailbox: a newer frame replaces an unconsumed older one."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frame: Frame | None = None

    def put(self, frame: Frame) -> bool:
        with self._cond:
            replaced = self._frame is not None
            self._frame = frame
            self._cond.notify()
            return replaced

    def take(self, timeout: float) -> Frame | None:
        with self._cond:
            if self._frame is None:
                self._cond.wait(timeout)
            frame, self._frame = self._frame, None
            return frame

    def clear(self) -> None:
        with self._cond:
            self._frame = None


class _MonitorCache:
    def __init__(self, backend: CaptureBackend, ttl_s: float = 2.0) -> None:
        self._backend = backend
        self._ttl = ttl_s
        self._value: list[MonitorInfo] = []
        self._at = -1e18
        self._lock = threading.Lock()

    def __call__(self) -> list[MonitorInfo]:
        now = time.monotonic()
        with self._lock:
            if now - self._at > self._ttl or not self._value:
                try:
                    self._value = self._backend.monitors()
                except CaptureError:
                    log.exception("monitor enumeration failed")
                self._at = now
            return list(self._value)


@dataclass
class _Session:
    """Per-start resources; replaced wholesale on every start."""

    profile: Profile
    backend: CaptureBackend
    monitors: _MonitorCache
    source: CaptureSource
    pipeline: DetectionPipeline
    executor: ClickExecutor
    limiter: ClickRateLimiter
    stop: threading.Event
    cancel: threading.Event
    threads: list[threading.Thread]


def build_source(
    profile: Profile, platform: PlatformServices, monitors: Callable[[], list[MonitorInfo]]
) -> CaptureSource:
    target = profile.target
    if target.mode is MonitorMode.WINDOW:
        assert target.window is not None
        return WindowSource(target.window, platform, monitors)
    if target.mode is MonitorMode.REGION:
        assert target.region is not None
        return RegionSource(target.region.to_rect(), monitors)
    return DisplaySource(target.display_index, monitors)


class MonitorEngine:
    def __init__(
        self,
        platform: PlatformServices,
        *,
        capture_factory: CaptureFactory = create_capture_backend,
        ocr_factory: OcrFactory = create_engine,
        exclusion: ExclusionZones | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.platform = platform
        self.events = EventBus()
        self.stats = EngineStats(clock)
        self.emergency = EmergencyStop()
        self.exclusion = exclusion or ExclusionZones()
        self.debug = False
        self._capture_factory = capture_factory
        self._ocr_factory = ocr_factory
        self._clock = clock
        self._lock = threading.RLock()
        self._state = MonitorState.STOPPED
        self._state_reason = ""
        self._session: _Session | None = None
        self._profile: Profile | None = None
        self._paused = threading.Event()
        self._consumer_ready = threading.Event()
        self._force_full = threading.Event()
        self._rearm_live = threading.Event()  # set when dry-run is switched off while monitoring
        self._slot = LatestFrameSlot()
        self._actions: queue.Queue[
            tuple[ClickRequest, threading.Event, threading.Event, list[ClickResult]] | None
        ] = queue.Queue(maxsize=4)
        self._rule_states: dict[str, RuleState] = {}
        self._machine = RuleStateMachine()
        self._storm = StormGuard()
        self._preview: PreviewSnapshot | None = None
        self._last_errors: dict[str, float] = {}
        self._consecutive_errors = 0
        self._frame_sequence = 0

    # ------------------------------------------------------------------ public state
    @property
    def state(self) -> MonitorState:
        return self._state

    @property
    def state_reason(self) -> str:
        return self._state_reason

    @property
    def profile(self) -> Profile | None:
        return self._profile

    @property
    def is_active(self) -> bool:
        return self._state.is_active

    def latest_preview(self) -> PreviewSnapshot | None:
        return self._preview

    def stats_snapshot(self) -> StatsSnapshot:
        return self.stats.snapshot()

    def rule_states(self) -> dict[str, RuleState]:
        return dict(self._rule_states)

    def list_monitors(self) -> list[MonitorInfo]:
        """Displays as seen by the capture backend monitoring would use (desktop coordinates)."""
        backend = self._capture_factory(CaptureResolution.NOMINAL)
        try:
            return backend.monitors()
        finally:
            backend.close()

    # ------------------------------------------------------------------ events
    def _set_state(self, state: MonitorState, reason: str = "") -> None:
        with self._lock:
            if self._state is state and self._state_reason == reason:
                return
            self._state = state
            self._state_reason = reason
        self.events.publish(StateChanged(state, reason))

    def _emit(self, kind: EventKind, message: str, **fields: object) -> None:
        if kind is EventKind.ERROR:
            self.stats.increment("errors")
        self.events.publish(ActivityEvent(kind, message, **fields))  # type: ignore[arg-type]
        level = {EventKind.ERROR: logging.ERROR, EventKind.WARNING: logging.WARNING}.get(kind, logging.INFO)
        log.log(level, message, extra={"event": kind.value})

    def _emit_throttled(self, kind: EventKind, message: str) -> None:
        now = self._clock()
        last = self._last_errors.get(message)
        if last is None or now - last >= ERROR_REPEAT_S:
            self._last_errors[message] = now
            self._emit(kind, message)

    # ------------------------------------------------------------------ lifecycle
    def start(self, profile: Profile) -> None:
        """Validate and start monitoring. Raises :class:`EngineError` when it cannot start."""
        with self._lock:
            if self._state is not MonitorState.STOPPED:
                raise EngineError(f"monitoring is already {self._state.label.lower()}")
            self._set_state(MonitorState.STARTING)
        try:
            session = self._create_session(profile)
        except EngineError:
            self._set_state(MonitorState.STOPPED)
            raise
        except Exception as exc:
            self._set_state(MonitorState.STOPPED)
            raise EngineError(str(exc)) from exc

        with self._lock:
            self._session = session
            self._profile = profile
            self.emergency.clear()
            self.stats.start()
            self._rule_states = {}
            self._machine = RuleStateMachine(
                profile.performance.appear_frames, profile.performance.disappear_frames
            )
            self._storm.reset()
            self._preview = None
            self._last_errors.clear()
            self._consecutive_errors = 0
            self._paused.clear()
            self._rearm_live.clear()
            self._force_full.set()
            self._slot.clear()
            self._consumer_ready.set()
            self._drain_actions()
            for thread in session.threads:
                thread.start()
            self._set_state(MonitorState.RUNNING)
        mode = "dry-run (no clicks)" if profile.clicks.dry_run else "LIVE clicking"
        rules = len(profile.enabled_rules())
        engine = session.pipeline.engine_name or "template matching only"
        self._emit(
            EventKind.INFO,
            f"Monitoring started — {session.source.description}, {rules} active rule(s), {engine}, {mode}",
        )
        if rules == 0:
            self._emit(EventKind.WARNING, "No enabled keyword rules: nothing will be detected")

    def _create_session(self, profile: Profile) -> _Session:
        permissions = self.platform.permissions()
        if permissions.screen_recording is False:
            raise EngineError(
                "Screen Recording permission is required. Grant it in System Settings → Privacy & Security → "
                "Screen & System Audio Recording, then restart ScreenWatcher."
            )
        if not profile.clicks.dry_run and permissions.accessibility is False:
            raise EngineError(
                "Accessibility permission is required to click. Grant it in System Settings → Privacy & Security → "
                "Accessibility, or enable dry-run mode."
            )
        backend = self._capture_factory(profile.performance.capture_resolution)
        monitors = _MonitorCache(backend)
        if not monitors():
            backend.close()
            raise EngineError("No displays detected")
        source = build_source(profile, self.platform, monitors)
        initial = source.resolve()
        if not initial.available and profile.target.mode is not MonitorMode.WINDOW:
            backend.close()
            raise EngineError(initial.reason or "Monitoring target unavailable")
        pipeline = DetectionPipeline(
            lambda: self._ocr_factory(profile.ocr), profile.ocr, profile.performance, clock=self._clock
        )
        if profile.has_text_rules():
            try:
                pipeline.engine()
            except OcrUnavailableError as exc:
                backend.close()
                raise EngineError(str(exc)) from exc
        limiter = ClickRateLimiter(
            profile.clicks.max_clicks_per_second, profile.clicks.max_clicks_per_session, clock=self._clock
        )
        executor = ClickExecutor(
            self.platform,
            settings=lambda: (self._profile or profile).clicks,
            monitors=monitors,
            exclusion=self.exclusion,
            emergency=self.emergency,
            limiter=limiter,
            revalidator=self._revalidate,
            clock=self._clock,
        )
        if initial.window is not None:
            warning = self.platform.click_warning(initial.window)
            if warning and not profile.clicks.dry_run:
                self._emit(EventKind.WARNING, warning)
        stop = threading.Event()
        session = _Session(
            profile, backend, monitors, source, pipeline, executor, limiter, stop, threading.Event(), []
        )
        session.threads = [
            threading.Thread(target=self._capture_loop, args=(session,), name="sw-capture", daemon=True),
            threading.Thread(
                target=self._recognition_loop, args=(session,), name="sw-recognition", daemon=True
            ),
            threading.Thread(target=self._action_loop, args=(session,), name="sw-action", daemon=True),
            threading.Thread(target=self._watchdog_loop, args=(session,), name="sw-watchdog", daemon=True),
        ]
        return session

    def pause(self, reason: str = "Paused by user") -> None:
        with self._lock:
            if self._state not in (MonitorState.RUNNING, MonitorState.WAITING) or self._session is None:
                return
            self._paused.set()
            self._session.cancel.set()  # cancel any pending click
            self._session.cancel = threading.Event()
            for state in list(self._rule_states.values()):
                state.reset_streaks()
                state.visible = False
            self._set_state(MonitorState.PAUSED, reason)
        self._emit(EventKind.INFO, f"Monitoring paused: {reason}")

    def resume(self) -> None:
        with self._lock:
            if self._state is not MonitorState.PAUSED:
                return
            self._paused.clear()
            self._force_full.set()
            self._set_state(MonitorState.RUNNING)
        self._emit(EventKind.INFO, "Monitoring resumed")

    def toggle_pause(self) -> None:
        if self._state is MonitorState.PAUSED:
            self.resume()
        elif self._state in (MonitorState.RUNNING, MonitorState.WAITING):
            self.pause()

    def stop(self, reason: str = "Stopped by user") -> None:
        """Request a stop. Returns immediately; threads are joined in the background."""
        with self._lock:
            session = self._session
            if session is None or self._state in (MonitorState.STOPPED, MonitorState.STOPPING):
                return
            session.stop.set()
            session.cancel.set()
            self._paused.clear()
            self._consumer_ready.set()
            self._set_state(MonitorState.STOPPING, reason)
        threading.Thread(
            target=self._finish_stop, args=(session, reason), name="sw-stopper", daemon=True
        ).start()

    def emergency_stop(self, reason: str = "Emergency stop") -> None:
        """Immediately cancel every pending action and stop monitoring."""
        first = self.emergency.trigger(reason)
        session = self._session
        if session is not None:
            session.cancel.set()
        if first:
            self.events.publish(EmergencyStopped(reason))
            self._emit(EventKind.WARNING, f"EMERGENCY STOP: {reason}")
        self.stop(reason)

    def wait_until_stopped(self, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._state is MonitorState.STOPPED:
                return True
            time.sleep(0.01)
        return self._state is MonitorState.STOPPED

    def _finish_stop(self, session: _Session, reason: str) -> None:
        current = threading.current_thread()
        for thread in session.threads:
            if thread is not current and thread.is_alive():
                thread.join(JOIN_TIMEOUT_S)
                if thread.is_alive():
                    log.warning("worker thread did not stop in time", extra={"thread": thread.name})
        self._drain_actions()
        try:
            session.pipeline.close()
        finally:
            session.backend.close()
        with self._lock:
            if self._session is session:
                self._session = None
            self.stats.stop()
            self._set_state(MonitorState.STOPPED, reason)
        snap = self.stats.snapshot()
        self._emit(
            EventKind.INFO,
            f"Monitoring stopped ({reason}). {snap.detections} detection(s), {snap.clicks} click(s), "
            f"{snap.dry_run_clicks} dry-run click(s).",
        )

    def _drain_actions(self) -> None:
        while True:
            try:
                item = self._actions.get_nowait()
            except queue.Empty:
                return
            if item is not None:
                _request, _cancel, done, out = item
                out.append(ClickResult(ClickOutcome.CANCELLED, "monitoring stopped"))
                done.set()

    # ------------------------------------------------------------------ live configuration
    def update_profile(self, profile: Profile) -> None:
        """Apply rule, OCR, click and performance changes to a running session."""
        with self._lock:
            session = self._session
            self._profile = profile
            if session is None:
                return
            if profile.target != session.profile.target:
                self._emit(EventKind.INFO, "Monitoring target changes take effect when monitoring restarts")
            session.pipeline.update_settings(profile.ocr, profile.performance)
            session.limiter.configure(
                profile.clicks.max_clicks_per_second, profile.clicks.max_clicks_per_session
            )
            self._machine.appear_frames = profile.performance.appear_frames
            self._machine.disappear_frames = profile.performance.disappear_frames
            known = {rule.id for rule in profile.rules}
            for rule_id in list(self._rule_states):
                if rule_id not in known:
                    del self._rule_states[rule_id]
            self._force_full.set()

    def set_dry_run(self, enabled: bool) -> Profile | None:
        profile = self._profile
        if profile is None:
            return None
        if not enabled and self.is_active and self.platform.permissions().accessibility is False:
            self._emit(EventKind.ERROR, "Cannot disable dry-run: Accessibility permission is not granted")
            return profile
        was_dry_run = profile.clicks.dry_run
        updated = profile.model_copy(
            update={"clicks": profile.clicks.model_copy(update={"dry_run": enabled})}
        )
        self.update_profile(updated)
        if was_dry_run and not enabled:
            self._rearm_live.set()  # applied by the recognition thread, which owns the rule states
        if self.is_active:
            self._emit(
                EventKind.WARNING if not enabled else EventKind.INFO,
                "Dry-run disabled: clicks are LIVE"
                if not enabled
                else "Dry-run enabled: clicks are simulated",
            )
        return updated

    # ------------------------------------------------------------------ capture thread
    def _capture_loop(self, session: _Session) -> None:
        next_due = self._clock()
        errors = 0
        waiting_reason = ""
        while not session.stop.is_set():
            if self._paused.is_set():
                session.stop.wait(0.05)
                continue
            if not self._consumer_ready.wait(0.1):
                continue
            if session.stop.is_set():
                break
            interval = (self._profile or session.profile).performance.scan_interval_ms / 1000.0
            delay = next_due - self._clock()
            if delay > 0 and session.stop.wait(delay):
                break
            next_due = max(next_due + interval, self._clock())
            if self._paused.is_set():
                continue

            state: SourceState = session.source.resolve()
            if not state.available:
                reason = state.reason or "Monitoring target unavailable"
                if reason != waiting_reason:
                    waiting_reason = reason
                    self._emit(EventKind.WARNING, f"Monitoring paused: {reason}")
                with self._lock:
                    if self._state is MonitorState.RUNNING:
                        self._set_state(MonitorState.WAITING, reason)
                for rule_state in list(self._rule_states.values()):
                    rule_state.reset_streaks()
                    rule_state.visible = False
                session.stop.wait(WAIT_POLL_S)
                continue
            if waiting_reason:
                waiting_reason = ""
                self._force_full.set()
                with self._lock:
                    if self._state is MonitorState.WAITING:
                        self._set_state(MonitorState.RUNNING)
                self._emit(EventKind.INFO, "Monitoring target available again — resuming")
            if state.note:
                self._emit(EventKind.INFO, state.note)

            assert state.region is not None
            started = time.perf_counter()
            try:
                image = session.backend.grab(state.region)
            except CaptureError as exc:
                errors += 1
                self._emit_throttled(EventKind.ERROR, f"Screen capture failed: {exc}")
                if errors >= MAX_CONSECUTIVE_ERRORS:
                    self.stop(f"Screen capture failed repeatedly: {exc}")
                    break
                session.stop.wait(WAIT_POLL_S)
                continue
            errors = 0
            capture_ms = (time.perf_counter() - started) * 1000.0
            self._frame_sequence += 1
            frame = Frame(image, state.region, self._clock(), capture_ms, state.window, self._frame_sequence)
            exclusions = self.exclusion.intersecting(state.region)
            if exclusions:
                frame = mask_regions(frame, exclusions)
            self.stats.capture_ms.add(capture_ms)
            self.stats.increment("frames_captured")
            self._consumer_ready.clear()
            if self._slot.put(frame):
                self.stats.increment("frames_dropped")

    # ------------------------------------------------------------------ recognition thread
    def _recognition_loop(self, session: _Session) -> None:
        while not session.stop.is_set():
            frame = self._slot.take(0.1)
            if frame is None:
                continue
            try:
                if self._paused.is_set() or session.stop.is_set():
                    continue
                interval = (self._profile or session.profile).performance.scan_interval_ms / 1000.0
                if self._clock() - frame.timestamp > max(1.0, 3 * interval):
                    self.stats.increment("frames_dropped")
                    continue
                self._process_frame(session, frame)
                self._consecutive_errors = 0
            except OcrUnavailableError as exc:
                self._emit(EventKind.ERROR, f"OCR engine unavailable: {exc}")
                self.stop("OCR engine unavailable")
                return
            except (OcrError, CaptureError) as exc:
                self._on_worker_error(f"Recognition failed: {exc}")
            except Exception as exc:
                log.exception("unexpected recognition error")
                self._on_worker_error(f"Unexpected error during recognition: {exc}")
            finally:
                self._consumer_ready.set()

    def _on_worker_error(self, message: str) -> None:
        self._consecutive_errors += 1
        self._emit_throttled(EventKind.ERROR, message)
        if self._consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
            self.stop("Too many consecutive errors")

    def process_frame(self, frame: Frame) -> AnalysisResult | None:
        """Run one recognition cycle synchronously (used by tests and the recognition thread)."""
        session = self._session
        if session is None:
            raise EngineError("monitoring is not running")
        return self._process_frame(session, frame)

    def _process_frame(self, session: _Session, frame: Frame) -> AnalysisResult:
        profile = self._profile or session.profile
        rules = profile.enabled_rules()
        force = self._force_full.is_set()
        self._force_full.clear()
        result = session.pipeline.analyze(frame, rules, force_full=force)

        stats = self.stats
        stats.increment("frames_analyzed")
        stats.scan_meter.tick()
        stats.analysis_ms.add(result.analysis_ms)
        if result.ocr_performed:
            stats.increment("ocr_runs")
            stats.ocr_meter.tick()
            stats.ocr_ms.add(result.ocr_ms)
            if result.roi is not None:
                stats.increment("roi_runs")
        else:
            stats.increment("ocr_skipped")
        for error in result.errors:
            self._emit_throttled(EventKind.WARNING, error)
        self._preview = PreviewSnapshot.from_result(result)

        now = self._clock()
        if self._rearm_live.is_set() and not profile.clicks.dry_run:
            self._rearm_live.clear()
            for rule_state in self._rule_states.values():
                RuleStateMachine.rearm_for_live(rule_state)
        candidates: list[tuple[KeywordRule, RuleState, Detection]] = []
        for rule in rules:
            state = self._rule_states.setdefault(rule.id, RuleState())
            found = result.detections.get(rule.id, [])
            best = self._choose(found)
            update = self._machine.update(rule, state, best, now)
            if update.appeared and best is not None:
                self._on_appeared(rule, best, frame, len(found))
            elif update.disappeared and self.debug:
                self._emit(EventKind.INFO, f"'{rule.display_name}' disappeared", rule_name=rule.display_name)
            if update.should_fire and best is not None:
                candidates.append((rule, state, best))

        if candidates and not session.stop.is_set() and not self._paused.is_set():
            rule, state, detection = candidates[0]  # rules are already in priority order
            self._act(session, rule, state, detection, frame)
        return result

    @staticmethod
    def _choose(found: list[Detection]) -> Detection | None:
        """Best detection of a rule: highest score, then reading order (top-to-bottom, left-to-right)."""
        if not found:
            return None
        return min(found, key=lambda d: (-round(d.score, 3), round(d.frame_box.y / 4), d.frame_box.x))

    def _on_appeared(self, rule: KeywordRule, detection: Detection, frame: Frame, count: int) -> None:
        center = detection.center
        latency = (self._clock() - frame.timestamp) * 1000.0 + frame.capture_ms
        summary = f"{rule.display_name}: '{detection.matched_text}' at ({center.x:.0f}, {center.y:.0f})"
        self.stats.increment("detections")
        self.stats.update(last_detection=summary)
        extra = f" ({count} matches; acting on the best)" if count > 1 else ""
        self._emit(
            EventKind.DETECTION,
            f"Detected '{detection.matched_text}'{extra}",
            rule_name=rule.display_name,
            keyword=rule.pattern,
            detected_text=detection.line_text or detection.matched_text,
            confidence=detection.confidence,
            x=center.x,
            y=center.y,
            action=rule.trigger.label,
            latency_ms=latency,
        )

    def _act(
        self, session: _Session, rule: KeywordRule, state: RuleState, detection: Detection, frame: Frame
    ) -> None:
        request = ClickRequest(rule, detection, frame.timestamp, frame.region, frame.window)
        cancel = session.cancel
        done = threading.Event()
        out: list[ClickResult] = []
        try:
            self._actions.put((request, cancel, done, out), timeout=1.0)
        except queue.Full:
            self._emit_throttled(EventKind.WARNING, "Action queue full; skipping click")
            return
        while not done.wait(0.05):
            if session.stop.is_set():
                # Never leave a request behind to run later; give an in-flight click a moment to finish.
                self._drain_actions()
                if not done.wait(0.5):
                    return
                break
        result = out[0] if out else ClickResult(ClickOutcome.CANCELLED, "no result")
        self._handle_result(session, rule, state, result)

    def _handle_result(
        self, session: _Session, rule: KeywordRule, state: RuleState, result: ClickResult
    ) -> None:
        now = self._clock()
        point = result.point
        fields: dict[str, object] = {
            "rule_name": rule.display_name,
            "keyword": rule.pattern,
            "detected_text": result.detection.matched_text if result.detection else "",
            "confidence": result.detection.confidence if result.detection else None,
            "x": point.x if point else None,
            "y": point.y if point else None,
            "latency_ms": result.latency_ms,
        }
        click_label = rule.action.click_type.label
        if result.performed:
            self._machine.record_fired(state, now)
            self._force_full.set()  # revalidate the screen before any further action
            self._storm.reset()
            if result.latency_ms is not None:
                self.stats.action_latency_ms.add(result.latency_ms)
            revalidated = " (revalidated)" if result.revalidated else ""
            if result.outcome is ClickOutcome.CLICKED:
                self.stats.increment("clicks")
                self._emit(EventKind.CLICK, f"{click_label}{revalidated}", action=click_label, **fields)  # type: ignore[arg-type]
            else:
                self.stats.increment("dry_run_clicks")
                self._emit(
                    EventKind.DRY_RUN,
                    f"Would {click_label.lower()}{revalidated}",
                    action=f"{click_label} (dry run)",
                    **fields,  # type: ignore[arg-type]
                )
            if session.limiter.session_exhausted():
                self._emit(
                    EventKind.WARNING, f"Session click limit reached ({session.limiter.max_per_session})"
                )
                self.stop("Session click limit reached")
            return
        if result.outcome is ClickOutcome.CANCELLED:
            return
        self.stats.increment("blocked_clicks")
        is_new = self._machine.record_blocked(state, now, result.reason)
        if result.outcome is ClickOutcome.RATE_LIMITED:
            if session.limiter.session_exhausted():
                self.stop("Session click limit reached")
                return
            if self._storm.record_limit_hit(now):
                self._emit(
                    EventKind.ERROR, "Click storm detected (rate limit hit repeatedly); monitoring paused"
                )
                self.pause("Click storm protection")
                return
        kind = EventKind.ERROR if result.outcome is ClickOutcome.FAILED else EventKind.SKIPPED
        if is_new or self.debug:
            self._emit(kind, f"Click skipped: {result.reason}", action="skipped", **fields)  # type: ignore[arg-type]

    # ------------------------------------------------------------------ action thread
    def _action_loop(self, session: _Session) -> None:
        while not session.stop.is_set():
            try:
                item = self._actions.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                break
            request, cancel, done, out = item
            try:
                if session.stop.is_set():
                    out.append(ClickResult(ClickOutcome.CANCELLED, "monitoring stopped"))
                else:
                    out.append(session.executor.execute(request, cancel))
            except Exception as exc:
                log.exception("click execution failed")
                out.append(ClickResult(ClickOutcome.FAILED, str(exc)))
            finally:
                done.set()
        self._drain_actions()

    def _revalidate(
        self, request: ClickRequest, expected: Rect, window: WindowInfo | None
    ) -> Detection | None:
        session = self._session
        if session is None:
            return None
        margin_x = max(48.0, expected.height * 2.0, expected.width * 0.5)
        margin_y = max(24.0, expected.height * 1.0)
        region = expected.expanded(margin_x, margin_y)
        area = window.bounds if window is not None else request.frame_region
        region = region.intersection(area)
        if region is None:
            return None
        region = clip_to_monitors(region, session.monitors())
        if region is None:
            return None
        region = region.to_int()
        started = time.perf_counter()
        image = session.backend.grab(region)
        frame = Frame(image, region, self._clock(), (time.perf_counter() - started) * 1000.0, window)
        exclusions = self.exclusion.intersecting(region)
        if exclusions:
            frame = mask_regions(frame, exclusions)
        found = session.pipeline.recognize_rule(frame, request.rule)
        if not found:
            return None
        target = expected.center
        return min(found, key=lambda d: d.center.distance_to(target))

    # ------------------------------------------------------------------ watchdog thread
    def _watchdog_loop(self, session: _Session) -> None:
        was_in_corner = True  # require the pointer to *enter* a corner after start
        while not session.stop.wait(0.1):
            profile = self._profile or session.profile
            if not profile.clicks.corner_failsafe:
                continue
            try:
                position = self.platform.mouse.position()
            except Exception:
                continue
            in_corner = is_near_screen_corner(position, session.monitors())
            if in_corner and not was_in_corner:
                self.emergency_stop("Mouse moved to a screen corner (failsafe)")
                return
            was_in_corner = in_corner

    # ------------------------------------------------------------------ one-shot analysis
    def analyze_once(self, profile: Profile) -> PreviewSnapshot:
        """Capture and analyse the target once without clicking (for the preview's "Test OCR")."""
        backend = self._capture_factory(profile.performance.capture_resolution)
        pipeline = DetectionPipeline(lambda: self._ocr_factory(profile.ocr), profile.ocr, profile.performance)
        try:
            monitors = _MonitorCache(backend)
            state = build_source(profile, self.platform, monitors).resolve()
            if not state.available or state.region is None:
                raise EngineError(state.reason or "Monitoring target unavailable")
            started = time.perf_counter()
            image = backend.grab(state.region)
            frame = Frame(
                image, state.region, self._clock(), (time.perf_counter() - started) * 1000.0, state.window
            )
            exclusions = self.exclusion.intersecting(state.region)
            if exclusions:
                frame = mask_regions(frame, exclusions)
            return PreviewSnapshot.from_result(
                pipeline.analyze(frame, profile.enabled_rules(), force_full=True)
            )
        finally:
            with contextlib.suppress(Exception):
                pipeline.close()
            backend.close()
