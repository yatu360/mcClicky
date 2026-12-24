"""OpenCV template matching."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.detection import TextMatch
from screenwatcher.models.keyword import KeywordRule, MatchMode
from screenwatcher.ocr.template_matching import (
    TemplateError,
    TemplateMatcher,
    _non_max_suppression,
    load_template,
    save_template,
)


def pattern() -> np.ndarray:
    patch = np.full((24, 48), 230, np.uint8)
    cv2.rectangle(patch, (2, 2), (45, 21), 40, 2)
    cv2.circle(patch, (12, 12), 6, 0, -1)
    cv2.line(patch, (24, 6), (42, 18), 0, 2)
    return patch


def scene(positions, scale: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(7)
    frame = rng.integers(150, 200, (int(300 * scale), int(500 * scale)), dtype=np.uint8)
    patch = pattern()
    if scale != 1.0:
        patch = cv2.resize(patch, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    h, w = patch.shape
    for x, y in positions:
        frame[int(y * scale) : int(y * scale) + h, int(x * scale) : int(x * scale) + w] = patch
    return frame


@pytest.fixture
def template_file(tmp_path):
    path = tmp_path / "template.png"
    save_template(pattern(), path)
    return path


def rule(path, **kwargs) -> KeywordRule:
    return KeywordRule(pattern="tpl", match_mode=MatchMode.TEMPLATE, template_path=str(path), **kwargs)


def test_finds_all_occurrences(template_file):
    matches = TemplateMatcher().find(rule(template_file), scene([(50, 40), (300, 200)]), 1.0)
    boxes = sorted((m.box.x, m.box.y) for m in matches)
    assert boxes == [(50, 40), (300, 200)]
    assert all(m.score > 0.95 for m in matches)
    assert all(m.source == "template" for m in matches)
    assert matches[0].box.width == 48


def test_threshold_rejects_weak_matches(template_file):
    frame = scene([])
    assert TemplateMatcher().find(rule(template_file, template_threshold=0.8), frame, 1.0) == []


def test_reference_scale_adapts_to_retina_frame(template_file):
    # Template captured at 1x, frame captured at 2x.
    frame = scene([(100, 100)], scale=2.0)
    r = rule(template_file, template_reference_scale=1.0, template_threshold=0.8)
    (match,) = TemplateMatcher().find(r, frame, 2.0)
    assert match.box.x == pytest.approx(200, abs=2)
    assert match.box.width == pytest.approx(96, abs=1)
    # without the reference scale the 1x template does not match a 2x frame
    assert TemplateMatcher().find(rule(template_file, template_threshold=0.8), frame, 2.0) == []


def test_multi_scale(template_file):
    frame = scene([(100, 100)], scale=1.5)
    r = rule(template_file, template_multi_scale=True, template_threshold=0.8)
    matches = TemplateMatcher().find(r, frame, 1.0)
    assert len(matches) == 1
    assert matches[0].box.width == pytest.approx(72, abs=1)


def test_template_cache_reloads_when_file_changes(template_file):
    matcher = TemplateMatcher()
    r = rule(template_file)
    first = matcher._template(r)
    assert matcher._template(r) is first
    other = pattern()[:, ::-1].copy()
    save_template(other, template_file)
    import os

    stat = os.stat(template_file)
    os.utime(template_file, (stat.st_atime, stat.st_mtime + 5))
    assert matcher._template(r) is not first


def test_flat_or_oversized_template_returns_nothing(tmp_path):
    flat = tmp_path / "flat.png"
    save_template(np.full((10, 10), 128, np.uint8), flat)
    assert TemplateMatcher().find(rule(flat), scene([]), 1.0) == []
    big = tmp_path / "big.png"
    save_template(np.random.default_rng(1).integers(0, 255, (400, 600), dtype=np.uint8), big)
    assert TemplateMatcher().find(rule(big), scene([]), 1.0) == []


def test_missing_or_corrupt_template(tmp_path):
    with pytest.raises(TemplateError):
        load_template(str(tmp_path / "nope.png"))
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(TemplateError):
        load_template(str(bad))


def test_non_max_suppression():
    a = TextMatch("r", "", "", Rect(0, 0, 10, 10), 99, 0.99, "template")
    b = TextMatch("r", "", "", Rect(1, 1, 10, 10), 90, 0.90, "template")
    c = TextMatch("r", "", "", Rect(50, 50, 10, 10), 95, 0.95, "template")
    kept = _non_max_suppression([b, a, c])
    assert kept == [a, c]
