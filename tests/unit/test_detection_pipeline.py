"""Change detection, cached and region-of-interest OCR, and detection conversion."""

from __future__ import annotations

import numpy as np
import pytest

from fakes import ScriptedOcr, coordinate_screen, decode_origin
from screenwatcher.capture.base import Frame
from screenwatcher.core.coordinates import Point, Rect
from screenwatcher.core.detection import ChangeDetector, DetectionPipeline, mask_regions
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.keyword import KeywordRule, MatchMode
from screenwatcher.models.profile import OcrSettings, PerformanceSettings, PreprocessingSettings
from screenwatcher.ocr.base import OcrUnavailableError
from screenwatcher.ocr.template_matching import save_template

PASSTHROUGH = PreprocessingSettings(grayscale=False, background="light")
SCREEN = Rect(0, 0, 1000, 800)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make_frame(image: np.ndarray, region: Rect = SCREEN, timestamp: float = 0.0) -> Frame:
    return Frame(image, region, timestamp, 1.0)


def make_pipeline(ocr: ScriptedOcr, clock: Clock | None = None, **perf) -> DetectionPipeline:
    settings = OcrSettings(min_confidence=0, preprocessing=PASSTHROUGH)
    performance = PerformanceSettings(full_refresh_ms=perf.pop("full_refresh_ms", 0), **perf)
    return DetectionPipeline(lambda: ocr, settings, performance, clock=clock or Clock())


RULE = KeywordRule(pattern="Accept", match_mode=MatchMode.EXACT)
WORD_A = OcrWord("Accept", 95, Rect(100, 100, 120, 40))
WORD_B = OcrWord("Cancel", 95, Rect(600, 500, 120, 40))


# ----------------------------------------------------------------------------- change detector
class TestChangeDetector:
    def test_thumbnail_is_small_gray(self):
        image = np.zeros((1964, 3024, 4), np.uint8)
        thumb = ChangeDetector.thumbnail(image)
        assert thumb.ndim == 2
        assert thumb.shape[1] == 480
        assert thumb.shape[0] == round(1964 * 480 / 3024)

    def test_small_images_are_not_resized(self):
        assert ChangeDetector.thumbnail(np.zeros((10, 20, 4), np.uint8)).shape == (10, 20)

    def test_identical_frames_unchanged(self):
        detector = ChangeDetector()
        image = coordinate_screen()(SCREEN)
        thumb = detector.thumbnail(image)
        result = detector.compare(thumb, thumb.copy(), image.shape[:2])
        assert not result.changed
        assert result.roi is None

    def test_no_previous_or_shape_change_counts_as_changed(self):
        detector = ChangeDetector()
        thumb = np.zeros((10, 10), np.uint8)
        assert detector.compare(None, thumb, (10, 10)).changed
        assert detector.compare(np.zeros((5, 5), np.uint8), thumb, (10, 10)).changed

    def test_changed_region_scaled_to_frame_pixels(self):
        detector = ChangeDetector()
        base = np.full((800, 960, 4), 255, np.uint8)
        changed = base.copy()
        changed[400:480, 480:640] = 0
        result = detector.compare(detector.thumbnail(base), detector.thumbnail(changed), (800, 960))
        assert result.changed
        roi = result.roi
        assert roi is not None
        # thumbnail is 480 px wide (factor 0.5) so the ROI is reported in full-frame pixels
        assert roi.left == pytest.approx(480, abs=4)
        assert roi.right == pytest.approx(640, abs=4)
        assert roi.top == pytest.approx(400, abs=4)
        assert roi.bottom == pytest.approx(480, abs=4)

    def test_sensitivity_threshold(self):
        base = np.full((100, 100, 4), 255, np.uint8)
        changed = base.copy()
        changed[0:2, 0:2] = 0  # 4 of 10,000 pixels = 0.04 %
        sensitive = ChangeDetector(sensitivity_percent=0.0)
        tolerant = ChangeDetector(sensitivity_percent=1.0)
        a, b = sensitive.thumbnail(base), sensitive.thumbnail(changed)
        assert sensitive.compare(a, b, (100, 100)).changed
        assert not tolerant.compare(a, b, (100, 100)).changed

    def test_pixel_delta_ignores_tiny_noise(self):
        base = np.full((50, 50, 4), 200, np.uint8)
        noisy = base.copy()
        noisy[..., :3] += 3
        detector = ChangeDetector()
        assert not detector.compare(detector.thumbnail(base), detector.thumbnail(noisy), (50, 50)).changed


# ----------------------------------------------------------------------------- pipeline caching
class TestPipelineCaching:
    def test_unchanged_frame_skips_ocr(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr)
        image = coordinate_screen()(SCREEN)
        first = pipeline.analyze(make_frame(image), [RULE])
        assert first.ocr_performed
        assert first.full_ocr
        second = pipeline.analyze(make_frame(image.copy()), [RULE])
        assert not second.ocr_performed
        assert ocr.calls == 1
        assert [d.matched_text for d in second.all_detections()] == ["Accept"]

    def test_roi_ocr_merges_with_cached_words(self):
        ocr = ScriptedOcr([WORD_A, WORD_B])
        pipeline = make_pipeline(ocr)
        image = coordinate_screen()(SCREEN)
        pipeline.analyze(make_frame(image), [RULE])
        # Change only the area around WORD_B; WORD_A must come from the cache.
        changed = image.copy()
        changed[510:530, 620:700] = 0
        ocr.set_words([WORD_A, OcrWord("Continue", 95, Rect(600, 500, 120, 40))])
        continue_rule = KeywordRule(pattern="Continue")
        result = pipeline.analyze(make_frame(changed), [RULE, continue_rule])
        assert result.ocr_performed
        assert not result.full_ocr
        assert result.roi is not None
        assert result.roi.contains_rect(WORD_B.box)
        assert not result.roi.intersects(WORD_A.box)
        ox, oy, w, h = ocr.origins[-1]
        assert (w, h) != (1000, 800)  # only the ROI was recognised
        assert (ox, oy) == (result.roi.x, result.roi.y)
        texts = sorted(word.text for word in result.words)
        assert texts == ["Accept", "Continue"]
        assert set(result.detections) == {RULE.id, continue_rule.id}

    def test_roi_disabled_runs_full_ocr(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr, roi_ocr=False)
        image = coordinate_screen()(SCREEN)
        pipeline.analyze(make_frame(image), [RULE])
        changed = image.copy()
        changed[600:620, 600:620] = 0
        result = pipeline.analyze(make_frame(changed), [RULE])
        assert result.full_ocr
        assert result.roi is None
        assert ocr.origins[-1][2:] == (1000, 800)

    def test_large_change_falls_back_to_full_ocr(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr)
        image = coordinate_screen()(SCREEN)
        pipeline.analyze(make_frame(image), [RULE])
        changed = image.copy()
        changed[1:799, 1:999] = 0
        changed[0, 0] = image[0, 0]  # keep the origin marker readable
        result = pipeline.analyze(make_frame(changed), [RULE])
        assert result.full_ocr

    def test_periodic_full_refresh(self):
        ocr = ScriptedOcr([WORD_A])
        clock = Clock()
        pipeline = make_pipeline(ocr, clock, full_refresh_ms=1000)
        image = coordinate_screen()(SCREEN)
        pipeline.analyze(make_frame(image), [RULE])
        clock.now = 0.5
        assert not pipeline.analyze(make_frame(image), [RULE]).ocr_performed
        clock.now = 1.5
        assert pipeline.analyze(make_frame(image), [RULE]).full_ocr
        assert ocr.calls == 2

    def test_force_full_and_invalidate(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr)
        image = coordinate_screen()(SCREEN)
        pipeline.analyze(make_frame(image), [RULE])
        assert pipeline.analyze(make_frame(image), [RULE], force_full=True).full_ocr
        pipeline.invalidate()
        assert pipeline.analyze(make_frame(image), [RULE]).full_ocr
        assert ocr.calls == 3

    def test_change_detection_disabled_always_ocrs(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr, change_detection=False)
        image = coordinate_screen()(SCREEN)
        for _ in range(3):
            assert pipeline.analyze(make_frame(image), [RULE]).full_ocr
        assert ocr.calls == 3

    def test_adding_text_rule_after_template_only_forces_ocr(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr)
        image = coordinate_screen()(SCREEN)
        result = pipeline.analyze(make_frame(image), [])
        assert not result.ocr_performed
        assert result.words == []
        assert ocr.calls == 0
        assert pipeline.analyze(make_frame(image), [RULE]).ocr_performed

    def test_detections_converted_to_desktop_coordinates(self):
        # Retina: 2x frame of a region that starts at (-500, 100) on a left-hand monitor.
        region = Rect(-500, 100, 400, 300)
        ocr = ScriptedOcr([OcrWord("Accept", 90, Rect(200, 100, 100, 40))])  # frame pixels
        pipeline = make_pipeline(ocr)
        # The fake screen encodes frame-local pixel coordinates (origin 0,0) for this capture.
        image = coordinate_screen(scale=2.0)(Rect(0, 0, 400, 300))
        assert decode_origin(image) == (0, 0)
        assert image.shape[:2] == (600, 800)
        result = pipeline.analyze(make_frame(image, region), [RULE])
        (detection,) = result.detections[RULE.id]
        assert detection.frame_box == Rect(200, 100, 100, 40)
        assert detection.desktop_box == Rect(-400, 150, 50, 20)
        assert detection.center == Point(-375, 160)
        assert detection.rule_name == "Accept"

    def test_engine_unavailable_error_is_raised_and_remembered(self):
        calls = []

        def factory():
            calls.append(1)
            raise OcrUnavailableError("missing")

        pipeline = DetectionPipeline(factory, OcrSettings(), PerformanceSettings())
        image = np.full((50, 50, 4), 255, np.uint8)
        with pytest.raises(OcrUnavailableError):
            pipeline.analyze(make_frame(image, Rect(0, 0, 50, 50)), [RULE])
        with pytest.raises(OcrUnavailableError):
            pipeline.engine()
        assert len(calls) == 1

    def test_update_settings_engine_change_recreates_engine(self):
        engines = []

        def factory():
            engines.append(ScriptedOcr([WORD_A]))
            return engines[-1]

        settings = OcrSettings(min_confidence=0, preprocessing=PASSTHROUGH)
        pipeline = DetectionPipeline(factory, settings, PerformanceSettings(full_refresh_ms=0), clock=Clock())
        image = coordinate_screen()(SCREEN)
        pipeline.analyze(make_frame(image), [RULE])
        pipeline.update_settings(settings.model_copy(update={"min_confidence": 99}), PerformanceSettings())
        assert len(engines) == 1  # confidence alone does not recreate the engine
        pipeline.update_settings(settings.model_copy(update={"language": "deu"}), PerformanceSettings())
        result = pipeline.analyze(make_frame(image), [RULE])
        assert len(engines) == 2
        assert result.full_ocr

    def test_recognize_rule_uncached(self):
        ocr = ScriptedOcr([WORD_A])
        pipeline = make_pipeline(ocr)
        image = coordinate_screen()(Rect(50, 80, 300, 100))
        found = pipeline.recognize_rule(make_frame(image, Rect(50, 80, 300, 100)), RULE)
        assert len(found) == 1
        assert found[0].desktop_box == WORD_A.box


class TestTemplateRules:
    def _scene(self):
        rng = np.random.default_rng(1)
        image = np.full((300, 400, 4), 255, np.uint8)
        image[..., :3] = rng.integers(180, 255, (300, 400, 3), dtype=np.uint8)
        patch = np.zeros((30, 40, 3), np.uint8)
        patch[5:25, 5:35] = 255
        patch[10:20, 15:25] = 90
        image[200:230, 300:340, :3] = patch
        return image, patch

    def test_template_rule_detected_without_ocr(self, tmp_path):
        image, patch = self._scene()
        path = tmp_path / "button.png"
        save_template(patch, path)
        rule = KeywordRule(pattern="button", match_mode=MatchMode.TEMPLATE, template_path=str(path))

        def no_ocr():
            raise AssertionError("OCR must not run for template-only profiles")

        pipeline = DetectionPipeline(
            no_ocr, OcrSettings(), PerformanceSettings(full_refresh_ms=0), clock=Clock()
        )
        result = pipeline.analyze(make_frame(image, Rect(0, 0, 400, 300)), [rule])
        (detection,) = result.detections[rule.id]
        assert detection.source == "template"
        assert detection.frame_box == Rect(300, 200, 40, 30)
        assert detection.confidence > 95

    def test_template_results_cached_for_unchanged_frames(self, tmp_path, monkeypatch):
        image, patch = self._scene()
        path = tmp_path / "button.png"
        save_template(patch, path)
        rule = KeywordRule(pattern="button", match_mode=MatchMode.TEMPLATE, template_path=str(path))
        pipeline = DetectionPipeline(
            lambda: None, OcrSettings(), PerformanceSettings(full_refresh_ms=0), Clock()
        )
        calls = []
        original = pipeline._templates.find
        monkeypatch.setattr(pipeline._templates, "find", lambda *a: calls.append(1) or original(*a))
        frame = make_frame(image, Rect(0, 0, 400, 300))
        pipeline.analyze(frame, [rule])
        result = pipeline.analyze(frame, [rule])
        assert len(calls) == 1
        assert rule.id in result.detections

    def test_missing_template_reported_as_error(self, tmp_path):
        rule = KeywordRule(
            pattern="x", match_mode=MatchMode.TEMPLATE, template_path=str(tmp_path / "missing.png")
        )
        pipeline = DetectionPipeline(lambda: None, OcrSettings(), PerformanceSettings())
        result = pipeline.analyze(make_frame(np.full((50, 50, 4), 255, np.uint8), Rect(0, 0, 50, 50)), [rule])
        assert result.errors
        assert "not found" in result.errors[0]


class TestMasking:
    def test_mask_paints_exclusion_and_copies_readonly(self):
        image = np.full((200, 400, 4), 255, np.uint8)
        image.flags.writeable = False
        frame = Frame(image, Rect(100, 100, 200, 100), 0.0, 1.0)  # 2x scale
        masked = mask_regions(frame, [Rect(150, 120, 20, 10)])
        assert masked.image is not image
        assert (masked.image[40:60, 100:140, :3] == 128).all()
        assert (masked.image[0:10, 0:10, :3] == 255).all()
        assert masked.masked == (Rect(150, 120, 20, 10),)

    def test_mask_outside_frame_is_noop(self):
        image = np.full((10, 10, 4), 255, np.uint8)
        frame = Frame(image, Rect(0, 0, 10, 10), 0.0, 1.0)
        assert mask_regions(frame, [Rect(100, 100, 5, 5)]) is frame


class TestRoiGrowth:
    def test_roi_fully_contains_every_cached_word_it_touches(self):
        """Chained overlapping boxes must not leave a word straddling the ROI edge.

        A straddling word would be dropped from the cache but could not be re-read from
        the crop, so a visible keyword would briefly "disappear" (re-arming once-per-
        appearance rules and risking a duplicate click).
        """
        from screenwatcher.core.detection import ChangeResult

        pipeline = make_pipeline(ScriptedOcr())
        chain = [OcrWord(f"w{i}", 90, Rect(90 + 95 * i, 100, 100, 20)) for i in range(6)]
        frame = make_frame(np.zeros((800, 1000, 4), np.uint8))
        # Cache order is arbitrary after ROI merges; growth must not depend on it.
        for ordering in (chain, list(reversed(chain))):
            pipeline._cache_words = ordering
            roi = pipeline._roi_for(ChangeResult(True, 0.001, Rect(60, 100, 10, 10)), frame)
            assert roi is not None
            for word in chain:
                if word.box.intersects(roi):
                    assert roi.contains_rect(word.box), f"{word.text} straddles the ROI {roi}"
