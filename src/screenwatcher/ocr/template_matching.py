"""OpenCV template matching for targets with a consistent visual appearance.

Templates captured inside ScreenWatcher record the frame scale they were taken
at (``template_reference_scale``) so a template captured on a Retina display
still matches on a standard-DPI display and vice versa.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.detection import TextMatch
from screenwatcher.models.keyword import KeywordRule
from screenwatcher.ocr.preprocessing import to_gray

log = logging.getLogger(__name__)

MULTI_SCALES = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
MAX_MATCHES = 8


class TemplateError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _CachedTemplate:
    path: str
    mtime: float
    gray: np.ndarray


def load_template(path: str) -> np.ndarray:
    file = Path(path).expanduser()
    if not file.is_file():
        raise TemplateError(f"template image not found: {file}")
    data = np.fromfile(str(file), dtype=np.uint8)  # handles non-ASCII paths on Windows
    image = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if image is None:
        raise TemplateError(f"could not read template image: {file}")
    return to_gray(image)


class TemplateMatcher:
    """Finds occurrences of a rule's template in grayscale frames."""

    def __init__(self) -> None:
        self._cache: dict[str, _CachedTemplate] = {}

    def _template(self, rule: KeywordRule) -> np.ndarray:
        assert rule.template_path
        path = rule.template_path
        mtime = os.path.getmtime(path) if os.path.exists(path) else -1.0
        cached = self._cache.get(rule.id)
        if cached is None or cached.path != path or cached.mtime != mtime:
            cached = _CachedTemplate(path, mtime, load_template(path))
            self._cache[rule.id] = cached
        return cached.gray

    def find(self, rule: KeywordRule, gray_frame: np.ndarray, frame_scale: float) -> list[TextMatch]:
        template = self._template(rule)
        base = 1.0
        if rule.template_reference_scale:
            base = frame_scale / rule.template_reference_scale
        scales = [base * s for s in MULTI_SCALES] if rule.template_multi_scale else [base]
        found: list[TextMatch] = []
        for scale in scales:
            found.extend(self._find_at_scale(rule, template, gray_frame, scale))
        return _non_max_suppression(found)

    def _find_at_scale(
        self, rule: KeywordRule, template: np.ndarray, frame: np.ndarray, scale: float
    ) -> list[TextMatch]:
        if abs(scale - 1.0) > 1e-3:
            interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
            template = cv2.resize(template, None, fx=scale, fy=scale, interpolation=interp)
        th, tw = template.shape[:2]
        fh, fw = frame.shape[:2]
        if th < 4 or tw < 4 or th > fh or tw > fw:
            return []
        if float(template.std()) < 1e-3:
            return []  # flat template: normalised correlation is undefined
        scores = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
        threshold = rule.template_threshold
        results: list[TextMatch] = []
        work = scores.copy()
        for _ in range(MAX_MATCHES):
            _, max_val, _, max_loc = cv2.minMaxLoc(work)
            if max_val < threshold or not np.isfinite(max_val):
                break
            x, y = max_loc
            results.append(
                TextMatch(
                    rule_id=rule.id,
                    matched_text=Path(rule.template_path or "template").name,
                    line_text="",
                    box=Rect(x, y, tw, th),
                    confidence=float(max_val) * 100.0,
                    score=float(max_val),
                    source="template",
                )
            )
            x0, y0 = max(0, x - tw // 2), max(0, y - th // 2)
            work[y0 : y + th // 2 + 1, x0 : x + tw // 2 + 1] = -1.0
        return results


def _non_max_suppression(matches: list[TextMatch], iou_threshold: float = 0.3) -> list[TextMatch]:
    kept: list[TextMatch] = []
    for match in sorted(matches, key=lambda m: -m.score):
        overlap = False
        for other in kept:
            inter = match.box.intersection(other.box)
            if inter is None:
                continue
            union = match.box.area + other.box.area - inter.area
            if union > 0 and inter.area / union > iou_threshold:
                overlap = True
                break
        if not overlap:
            kept.append(match)
    return kept


def save_template(image: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise TemplateError("could not encode template image")
    encoded.tofile(str(path))
