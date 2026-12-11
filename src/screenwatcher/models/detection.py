"""Runtime data produced by recognition: OCR words, matches and detections."""

from __future__ import annotations

from dataclasses import dataclass, field

from screenwatcher.core.coordinates import Point, Rect


@dataclass(frozen=True, slots=True)
class OcrWord:
    """A recognised word. ``box`` is in frame pixel coordinates; confidence is 0-100."""

    text: str
    confidence: float
    box: Rect

    def translated(self, dx: float, dy: float) -> OcrWord:
        return OcrWord(self.text, self.confidence, self.box.translated(dx, dy))


@dataclass(frozen=True, slots=True)
class TextMatch:
    """A rule match inside one frame, in frame pixel coordinates."""

    rule_id: str
    matched_text: str
    line_text: str
    box: Rect
    confidence: float
    score: float = 1.0
    source: str = "ocr"


@dataclass(frozen=True, slots=True)
class Detection:
    """A match translated into desktop coordinates, ready to act on."""

    rule_id: str
    rule_name: str
    pattern: str
    matched_text: str
    line_text: str
    confidence: float
    score: float
    frame_box: Rect
    desktop_box: Rect
    source: str = "ocr"
    extra: dict[str, object] = field(default_factory=dict, compare=False)

    @property
    def center(self) -> Point:
        return self.desktop_box.center
