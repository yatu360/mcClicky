"""OCR preprocessing and box scaling in OcrEngine.recognize."""

from __future__ import annotations

import numpy as np
import pytest

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.profile import BackgroundMode, PreprocessingSettings
from screenwatcher.ocr.base import OcrEngine
from screenwatcher.ocr.preprocessing import is_dark_background, preprocess, to_bgr, to_gray


def bgra(value: int, shape=(40, 60)) -> np.ndarray:
    image = np.full((*shape, 4), value, np.uint8)
    image[..., 3] = 255
    return image


class TestPreprocess:
    def test_grayscale(self):
        result = preprocess(bgra(240), PreprocessingSettings(grayscale=True, background=BackgroundMode.LIGHT))
        assert result.image.ndim == 2
        assert result.scale == 1.0
        assert not result.inverted

    def test_auto_inverts_dark_background(self):
        result = preprocess(bgra(20), PreprocessingSettings(background=BackgroundMode.AUTO))
        assert result.inverted
        assert result.image.mean() > 200

    def test_auto_keeps_light_background(self):
        result = preprocess(bgra(230), PreprocessingSettings(background=BackgroundMode.AUTO))
        assert not result.inverted

    def test_dark_mode_forces_inversion(self):
        result = preprocess(bgra(230), PreprocessingSettings(background=BackgroundMode.DARK))
        assert result.inverted
        assert result.image.mean() < 50

    def test_upscale(self):
        result = preprocess(bgra(200), PreprocessingSettings(upscale=2.0, background=BackgroundMode.LIGHT))
        assert result.image.shape == (80, 120)
        assert result.scale == 2.0

    def test_adaptive_threshold_is_binary(self):
        image = bgra(255)
        image[10:20, 10:40, :3] = 0
        result = preprocess(
            image, PreprocessingSettings(adaptive_threshold=True, background=BackgroundMode.LIGHT)
        )
        assert set(np.unique(result.image)) <= {0, 255}

    def test_contrast_and_denoise_keep_shape(self):
        settings = PreprocessingSettings(contrast=True, denoise=True, background=BackgroundMode.LIGHT)
        assert preprocess(bgra(128), settings).image.shape == (40, 60)

    def test_contrast_implies_grayscale(self):
        settings = PreprocessingSettings(grayscale=False, contrast=True, background=BackgroundMode.LIGHT)
        assert preprocess(bgra(128), settings).image.ndim == 2

    def test_colour_passthrough_for_vision(self):
        image = bgra(128)
        settings = PreprocessingSettings(grayscale=False, background=BackgroundMode.LIGHT)
        assert preprocess(image, settings, keep_color=True).image is image
        assert settings.is_noop

    def test_colour_passthrough_dark_inverts_rgb_only(self):
        image = bgra(10)
        settings = PreprocessingSettings(grayscale=False, background=BackgroundMode.DARK)
        result = preprocess(image, settings, keep_color=True)
        assert result.inverted
        assert (result.image[..., :3] == 245).all()
        assert (result.image[..., 3] == 255).all()

    def test_colour_without_keep_color_becomes_bgr(self):
        settings = PreprocessingSettings(grayscale=False, background=BackgroundMode.LIGHT)
        assert preprocess(bgra(128), settings).image.shape == (40, 60, 3)

    def test_helpers(self):
        assert to_gray(np.zeros((4, 4), np.uint8)).ndim == 2
        assert to_gray(np.zeros((4, 4, 3), np.uint8)).ndim == 2
        assert to_bgr(np.zeros((4, 4), np.uint8)).shape == (4, 4, 3)
        assert to_bgr(np.zeros((4, 4, 4), np.uint8)).shape == (4, 4, 3)
        assert is_dark_background(np.zeros((10, 10), np.uint8))
        assert not is_dark_background(np.full((10, 10), 255, np.uint8))


class _FixedEngine(OcrEngine):
    """Returns a word at fixed coordinates of the *processed* image."""

    name = "fixed"

    def __init__(self, box: Rect) -> None:
        self.box = box
        self.seen_shape = None

    def recognize_image(self, image):
        self.seen_shape = image.shape
        return [OcrWord("word", 90, self.box)]


class TestRecognizeScaling:
    def test_boxes_mapped_back_from_upscaled_image(self):
        engine = _FixedEngine(Rect(40, 20, 60, 30))
        result = engine.recognize(
            bgra(255, (100, 200)), PreprocessingSettings(upscale=2.0, background="light")
        )
        assert engine.seen_shape == (200, 400)
        assert result.words[0].box == Rect(20, 10, 30, 15)
        assert result.engine == "fixed"
        assert result.duration_ms >= 0

    def test_boxes_clipped_to_image(self):
        engine = _FixedEngine(Rect(180, 90, 50, 50))
        result = engine.recognize(bgra(255, (100, 200)), PreprocessingSettings(background="light"))
        assert result.words[0].box == Rect(180, 90, 20, 10)

    def test_boxes_fully_outside_dropped(self):
        engine = _FixedEngine(Rect(500, 500, 10, 10))
        assert engine.recognize(bgra(255), PreprocessingSettings()).words == []


@pytest.mark.parametrize("factor", [1.5, 3.0])
def test_upscale_factors(factor):
    result = preprocess(bgra(255, (10, 20)), PreprocessingSettings(upscale=factor, background="light"))
    assert result.image.shape == (round(10 * factor), round(20 * factor))
