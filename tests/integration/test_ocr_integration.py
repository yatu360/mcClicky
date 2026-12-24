"""Real OCR engines on synthetic screenshots with known text positions."""

from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from conftest import FIXTURES_DIR, requires_tesseract, requires_vision, tesseract_available, vision_available
from screenwatcher.capture.base import Frame
from screenwatcher.core.coordinates import Rect
from screenwatcher.core.detection import DetectionPipeline
from screenwatcher.core.matching import RuleMatcher, group_lines
from screenwatcher.models.keyword import KeywordRule, MatchMode
from screenwatcher.models.profile import OcrEngineName, OcrSettings, PerformanceSettings
from screenwatcher.ocr import create_engine
from screenwatcher.services.diagnostics import collect

pytestmark = pytest.mark.integration

TRUTH = json.loads((FIXTURES_DIR / "ground_truth.json").read_text(encoding="utf-8"))
PHRASES = ["Accept all cookies", "Continue", "Sign in"]
TOLERANCE = 6  # pixels of slack around the rendered text box


def load_bgra(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES_DIR / name), cv2.IMREAD_COLOR)
    assert image is not None, name
    return cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)


def truth_box(image: str, phrase: str) -> Rect:
    x, y, w, h = TRUTH[image][phrase]
    return Rect(x, y, w, h)


ENGINES = [
    pytest.param(OcrEngineName.TESSERACT, marks=requires_tesseract, id="tesseract"),
    pytest.param(OcrEngineName.APPLE_VISION, marks=requires_vision, id="apple_vision"),
]


@pytest.fixture(scope="module")
def engines():
    cache = {}

    def get(name: OcrEngineName):
        if name not in cache:
            cache[name] = create_engine(OcrSettings(engine=name))
        return cache[name]

    return get


@pytest.mark.parametrize("engine_name", ENGINES)
@pytest.mark.parametrize("image_name", ["light_ui.png", "dark_ui.png", "retina_ui.png"])
def test_engine_locates_phrases(engines, engine_name, image_name):
    engine = engines(engine_name)
    image = load_bgra(image_name)
    result = engine.recognize(image, OcrSettings().preprocessing)
    lines = group_lines(result.words)
    for phrase in PHRASES:
        # The tightly kerned "Sign in" is sometimes read as "Signin" (Tesseract): exactly the kind of
        # OCR instability fuzzy matching exists for, so that phrase is matched fuzzily.
        fuzzy = phrase == "Sign in"
        rule = KeywordRule(pattern=phrase, match_mode=MatchMode.EXACT, fuzzy=fuzzy, fuzzy_threshold=0.85)
        matches = RuleMatcher(rule, 30).find(lines)
        assert matches, (
            f"{engine_name.value} did not find {phrase!r} in {image_name}: {[line.text for line in lines]}"
        )
        center = matches[0].box.center
        expected = truth_box(image_name, phrase).expanded(TOLERANCE)
        assert expected.contains(center), f"{phrase!r} centre {center} outside {expected}"


@pytest.mark.parametrize("engine_name", ENGINES)
def test_regex_and_contains_on_real_ocr(engines, engine_name):
    engine = engines(engine_name)
    lines = group_lines(engine.recognize(load_bgra("light_ui.png"), OcrSettings().preprocessing).words)
    regex = RuleMatcher(KeywordRule(pattern=r"#\d{5}", match_mode=MatchMode.REGEX), 30).find(lines)
    assert regex
    assert regex[0].matched_text == "#48213"
    order = truth_box("light_ui.png", "Order #48213").expanded(TOLERANCE)
    assert order.contains(regex[0].box.center)
    # sub-word match: the centre of "tinu" lies in the right-hand half of "Continue"
    (sub,) = RuleMatcher(KeywordRule(pattern="tinu"), 30).find(lines)
    word = truth_box("light_ui.png", "Continue")
    assert word.center.x < sub.box.center.x < word.right


def _preferred_engine() -> OcrEngineName | None:
    if vision_available():
        return OcrEngineName.APPLE_VISION
    if tesseract_available():
        return OcrEngineName.TESSERACT
    return None


@pytest.mark.skipif(_preferred_engine() is None, reason="no OCR engine installed")
def test_pipeline_maps_retina_detection_to_desktop_coordinates():
    settings = OcrSettings(engine=_preferred_engine())
    pipeline = DetectionPipeline(lambda: create_engine(settings), settings, PerformanceSettings())
    image = load_bgra("retina_ui.png")  # 1800x600 pixels of a 900x300 point region
    region = Rect(-1200, 150, 900, 300)  # e.g. on a monitor left of the primary display
    frame = Frame(image, region, 0.0, 1.0)
    rule = KeywordRule(pattern="Accept all cookies", match_mode=MatchMode.EXACT)
    result = pipeline.analyze(frame, [rule])
    (detection,) = result.detections[rule.id]
    box = truth_box("retina_ui.png", "Accept all cookies")
    # Ground truth in desktop points: frame pixels / 2 + region origin.
    desktop_truth = Rect(region.x + box.x / 2, region.y + box.y / 2, box.width / 2, box.height / 2)
    assert desktop_truth.expanded(TOLERANCE / 2).contains(detection.center)
    assert abs(detection.center.x - desktop_truth.center.x) < 3
    assert detection.desktop_box.width == pytest.approx(detection.frame_box.width / 2)
    assert frame.geometry.scale_x == 2.0


def test_template_matching_on_fixture():
    from screenwatcher.ocr.preprocessing import to_gray
    from screenwatcher.ocr.template_matching import TemplateMatcher

    rule = KeywordRule(
        pattern="icon", match_mode=MatchMode.TEMPLATE, template_path=str(FIXTURES_DIR / "icon_template.png")
    )
    gray = to_gray(load_bgra("light_ui.png"))
    (match,) = TemplateMatcher().find(rule, gray, 1.0)
    x, y, _, _ = TRUTH["light_ui.png"]["__icon__"]
    assert (match.box.x, match.box.y) == (x, y)
    assert match.score > 0.99
    # The same 1x template finds the icon in the 2x capture when told its reference scale.
    retina_rule = rule.model_copy(update={"template_reference_scale": 1.0, "template_threshold": 0.8})
    (retina,) = TemplateMatcher().find(retina_rule, to_gray(load_bgra("retina_ui.png")), 2.0)
    rx, ry, _, _ = TRUTH["retina_ui.png"]["__icon__"]
    assert abs(retina.box.x - rx) <= 3
    assert abs(retina.box.y - ry) <= 3


@pytest.mark.skipif(_preferred_engine() is None, reason="no OCR engine installed")
def test_diagnostics_self_check_passes():
    report = collect(OcrSettings(), run_ocr=True)
    assert "PASS" in report.ocr_check
    assert "FAIL" not in report.ocr_check
    text = report.as_text()
    assert "OCR engines" in text
    if tesseract_available():
        assert report.tesseract
        assert "eng" in report.tesseract_languages
