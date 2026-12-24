"""Frame analysis: change detection, cached / region-of-interest OCR, matching.

OCR is the expensive step, so the pipeline avoids it whenever it can:

* An unchanged frame (compared on a small grayscale thumbnail) reuses the
  previous OCR words.
* A frame with a localised change re-runs OCR only on the changed region
  (expanded by a margin and grown to cover any cached word it touches) and
  merges the result with cached words elsewhere.
* A full OCR pass is forced periodically, after every click (revalidation) and
  whenever the frame size changes.

All OCR calls go through one lock so recognition never overlaps.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

from screenwatcher.capture.base import Frame
from screenwatcher.core.coordinates import FrameGeometry, Rect
from screenwatcher.core.matching import RuleMatcher, TextLine, group_lines
from screenwatcher.models.detection import Detection, OcrWord, TextMatch
from screenwatcher.models.keyword import KeywordRule, MatchMode
from screenwatcher.models.profile import OcrSettings, PerformanceSettings
from screenwatcher.ocr.base import OcrEngine, OcrUnavailableError
from screenwatcher.ocr.preprocessing import to_gray
from screenwatcher.ocr.template_matching import TemplateError, TemplateMatcher

log = logging.getLogger(__name__)

THUMBNAIL_MAX_WIDTH = 480
PIXEL_DELTA = 10
ROI_MAX_FRACTION = 0.6
ROI_MARGIN_DESKTOP_UNITS = 24.0
MASK_COLOR = (128, 128, 128, 255)


# ----------------------------------------------------------------------------- change detection
@dataclass(frozen=True, slots=True)
class ChangeResult:
    changed: bool
    changed_fraction: float
    roi: Rect | None  # bounding box of changed pixels, in frame pixel coordinates


class ChangeDetector:
    def __init__(self, sensitivity_percent: float = 0.0, pixel_delta: int = PIXEL_DELTA) -> None:
        self.sensitivity_percent = sensitivity_percent
        self.pixel_delta = pixel_delta

    @staticmethod
    def thumbnail(image: np.ndarray, max_width: int = THUMBNAIL_MAX_WIDTH) -> np.ndarray:
        height, width = image.shape[:2]
        factor = min(1.0, max_width / max(1, width))
        size = (max(1, round(width * factor)), max(1, round(height * factor)))
        small = image if factor == 1.0 else cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        return to_gray(small)

    def compare(
        self, previous: np.ndarray | None, current: np.ndarray, frame_size: tuple[int, int]
    ) -> ChangeResult:
        """Compare two thumbnails; ``frame_size`` is the full frame's ``(height, width)``."""
        if previous is None or previous.shape != current.shape:
            return ChangeResult(True, 1.0, None)
        mask = cv2.absdiff(previous, current) > self.pixel_delta
        count = int(np.count_nonzero(mask))
        fraction = count / mask.size
        if count == 0 or fraction * 100.0 < self.sensitivity_percent:
            return ChangeResult(False, fraction, None)
        x, y, w, h = cv2.boundingRect(mask.astype(np.uint8))
        sy = frame_size[0] / current.shape[0]
        sx = frame_size[1] / current.shape[1]
        return ChangeResult(True, fraction, Rect(x * sx, y * sy, w * sx, h * sy))


# ----------------------------------------------------------------------------- helpers
def mask_regions(frame: Frame, desktop_rects: Sequence[Rect]) -> Frame:
    """Paint over desktop rectangles (ScreenWatcher's own windows) so they are never recognised."""
    geometry = frame.geometry
    height, width = frame.image.shape[:2]
    bounds = Rect(0, 0, width, height)
    pixel_rects = []
    for rect in desktop_rects:
        part = geometry.rect_to_pixels(rect).to_int().intersection(bounds)
        if part is not None:
            pixel_rects.append(part.to_int())
    if not pixel_rects:
        return frame
    image = frame.image if frame.image.flags.writeable else frame.image.copy()
    for rect in pixel_rects:
        x, y, w, h = rect.as_int_tuple()
        image[y : y + h, x : x + w] = MASK_COLOR
    return Frame(
        image,
        frame.region,
        frame.timestamp,
        frame.capture_ms,
        frame.window,
        frame.sequence,
        tuple(desktop_rects),
    )


def to_detection(rule: KeywordRule, match: TextMatch, geometry: FrameGeometry) -> Detection:
    return Detection(
        rule_id=rule.id,
        rule_name=rule.display_name,
        pattern=rule.pattern,
        matched_text=match.matched_text,
        line_text=match.line_text,
        confidence=match.confidence,
        score=match.score,
        frame_box=match.box,
        desktop_box=geometry.rect_to_desktop(match.box),
        source=match.source,
    )


@dataclass(slots=True)
class AnalysisResult:
    frame: Frame
    words: list[OcrWord]
    lines: list[TextLine]
    detections: dict[str, list[Detection]]
    ocr_performed: bool
    full_ocr: bool
    roi: Rect | None
    ocr_ms: float
    analysis_ms: float
    errors: list[str] = field(default_factory=list)

    def all_detections(self) -> list[Detection]:
        return [d for items in self.detections.values() for d in items]


# ----------------------------------------------------------------------------- pipeline
class DetectionPipeline:
    def __init__(
        self,
        engine_factory: Callable[[], OcrEngine],
        ocr: OcrSettings,
        performance: PerformanceSettings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._engine_factory = engine_factory
        self._engine: OcrEngine | None = None
        self._engine_error: str | None = None
        self._ocr_settings = ocr
        self._performance = performance
        self._clock = clock
        self._lock = threading.RLock()
        self._templates = TemplateMatcher()
        self._detector = ChangeDetector(performance.change_sensitivity_percent)
        self.invalidate()

    # -- configuration -----------------------------------------------------------------
    def update_settings(self, ocr: OcrSettings, performance: PerformanceSettings) -> None:
        with self._lock:
            preprocessing_changed = ocr.preprocessing != self._ocr_settings.preprocessing
            engine_changed = ocr.model_dump(
                exclude={"min_confidence", "preprocessing"}
            ) != self._ocr_settings.model_dump(exclude={"min_confidence", "preprocessing"})
            self._ocr_settings = ocr
            self._performance = performance
            self._detector.sensitivity_percent = performance.change_sensitivity_percent
            if engine_changed:
                self._close_engine()
            if engine_changed or preprocessing_changed:
                self.invalidate()

    def invalidate(self) -> None:
        """Forget cached OCR so the next analysis performs a full pass."""
        with self._lock:
            self._cache_thumb: np.ndarray | None = None
            self._cache_words: list[OcrWord] = []
            self._cache_shape: tuple[int, ...] | None = None
            self._cache_has_text = False
            self._last_full_ocr = -1e18
            self._template_cache: dict[str, list[TextMatch]] = {}

    @property
    def engine_name(self) -> str | None:
        return self._engine.name if self._engine is not None else None

    def engine(self) -> OcrEngine:
        with self._lock:
            if self._engine is None:
                if self._engine_error is not None:
                    raise OcrUnavailableError(self._engine_error)
                try:
                    self._engine = self._engine_factory()
                except OcrUnavailableError as exc:
                    self._engine_error = str(exc)
                    raise
            return self._engine

    def _close_engine(self) -> None:
        if self._engine is not None:
            self._engine.close()
        self._engine = None
        self._engine_error = None

    def close(self) -> None:
        with self._lock:
            self._close_engine()

    # -- recognition -------------------------------------------------------------------
    def _ocr(self, image: np.ndarray) -> tuple[list[OcrWord], float]:
        result = self.engine().recognize(image, self._ocr_settings.preprocessing)
        return result.words, result.duration_ms

    def analyze(
        self, frame: Frame, rules: Sequence[KeywordRule], *, force_full: bool = False
    ) -> AnalysisResult:
        started = time.perf_counter()
        with self._lock:
            text_rules = [r for r in rules if r.match_mode is not MatchMode.TEMPLATE]
            template_rules = [r for r in rules if r.match_mode is MatchMode.TEMPLATE]
            image = frame.image
            height, width = image.shape[:2]
            now = self._clock()
            perf = self._performance
            thumb = self._detector.thumbnail(image)

            stale_cache = self._cache_thumb is None or self._cache_shape != image.shape
            missing_text = bool(text_rules) and not self._cache_has_text
            refresh_due = (
                perf.full_refresh_ms > 0 and (now - self._last_full_ocr) * 1000.0 >= perf.full_refresh_ms
            )
            need_full = force_full or stale_cache or missing_text or refresh_due or not perf.change_detection

            change = None if need_full else self._detector.compare(self._cache_thumb, thumb, (height, width))
            changed = need_full or (change is not None and change.changed)

            words: list[OcrWord] = self._cache_words
            ocr_ms = 0.0
            ocr_performed = False
            full_ocr = False
            roi: Rect | None = None
            if text_rules and changed:
                ocr_performed = True
                roi = None if need_full or change is None else self._roi_for(change, frame)
                if roi is not None and perf.roi_ocr:
                    x, y, w, h = roi.as_int_tuple()
                    crop_words, ocr_ms = self._ocr(image[y : y + h, x : x + w])
                    kept = [word for word in self._cache_words if not word.box.intersects(roi)]
                    words = kept + [word.translated(x, y) for word in crop_words]
                else:
                    roi = None
                    words, ocr_ms = self._ocr(image)
                    full_ocr = True
                    self._last_full_ocr = now
            elif not text_rules:
                words = []

            self._cache_thumb = thumb
            self._cache_shape = image.shape
            self._cache_words = words
            self._cache_has_text = bool(text_rules)

            lines = group_lines(words)
            geometry = frame.geometry
            detections: dict[str, list[Detection]] = {}
            errors: list[str] = []
            for rule in text_rules:
                matcher = RuleMatcher(rule, self._ocr_settings.min_confidence)
                found = matcher.find(lines)
                if found:
                    detections[rule.id] = [to_detection(rule, m, geometry) for m in found]

            if template_rules:
                gray = None
                for rule in template_rules:
                    cached = self._template_cache.get(rule.id)
                    if cached is None or changed:
                        if gray is None:
                            gray = to_gray(image)
                        try:
                            cached = self._templates.find(rule, gray, geometry.scale_x)
                        except (TemplateError, OSError) as exc:
                            errors.append(f"{rule.display_name}: {exc}")
                            cached = []
                        self._template_cache[rule.id] = cached
                    if cached:
                        detections[rule.id] = [to_detection(rule, m, geometry) for m in cached]

            return AnalysisResult(
                frame=frame,
                words=words,
                lines=lines,
                detections=detections,
                ocr_performed=ocr_performed,
                full_ocr=full_ocr,
                roi=roi,
                ocr_ms=ocr_ms,
                analysis_ms=(time.perf_counter() - started) * 1000.0,
                errors=errors,
            )

    def _roi_for(self, change: ChangeResult, frame: Frame) -> Rect | None:
        if change.roi is None:
            return None
        height, width = frame.image.shape[:2]
        bounds = Rect(0, 0, width, height)
        margin = ROI_MARGIN_DESKTOP_UNITS * frame.geometry.scale_x
        roi = change.roi.expanded(margin)
        # Grow to fully include cached words that the ROI touches so they are re-read whole.
        # Iterate to a fixed point: each growing pass absorbs at least one more word.
        for _ in range(len(self._cache_words) + 1):
            grown = roi
            for word in self._cache_words:
                if word.box.intersects(grown):
                    grown = grown.union(word.box.expanded(2))
            if grown == roi:
                break
            roi = grown
        clipped = roi.intersection(bounds)
        if clipped is None:
            return None
        clipped = clipped.to_int().intersection(bounds)
        if clipped is None or clipped.area > ROI_MAX_FRACTION * bounds.area:
            return None
        return clipped

    def recognize_rule(self, frame: Frame, rule: KeywordRule) -> list[Detection]:
        """Uncached recognition of one rule in a (small) frame — used to revalidate targets."""
        with self._lock:
            geometry = frame.geometry
            if rule.match_mode is MatchMode.TEMPLATE:
                matches = self._templates.find(rule, to_gray(frame.image), geometry.scale_x)
            else:
                words, _ = self._ocr(frame.image)
                matches = RuleMatcher(rule, self._ocr_settings.min_confidence).find(group_lines(words))
            return [to_detection(rule, m, geometry) for m in matches]
