"""OCR engine interface."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.detection import OcrWord
from screenwatcher.models.profile import PreprocessingSettings
from screenwatcher.ocr.preprocessing import preprocess


class OcrError(RuntimeError):
    """Raised when an OCR engine cannot run (missing binary, bad input, timeout)."""


class OcrUnavailableError(OcrError):
    """The engine is not installed or not supported on this platform."""


@dataclass(frozen=True, slots=True)
class OcrResult:
    words: list[OcrWord]
    duration_ms: float
    engine: str


class OcrEngine(ABC):
    """Recognises words in an image. Implementations must be safe to call from a worker thread."""

    name: str = "base"
    accepts_color: bool = False

    @abstractmethod
    def recognize_image(self, image: np.ndarray) -> list[OcrWord]:
        """Return words with boxes in the coordinate space of ``image``."""

    def recognize(self, image: np.ndarray, preprocessing: PreprocessingSettings) -> OcrResult:
        """Preprocess, recognise and map boxes back to the input image's pixel space."""
        started = time.perf_counter()
        prepared = preprocess(image, preprocessing, keep_color=self.accepts_color)
        words = self.recognize_image(prepared.image)
        if prepared.scale != 1.0:
            inv = 1.0 / prepared.scale
            words = [OcrWord(w.text, w.confidence, w.box.scaled(inv)) for w in words]
        height, width = image.shape[:2]
        bounds = Rect(0, 0, width, height)
        clipped = []
        for word in words:
            box = word.box.intersection(bounds)
            if box is not None:
                clipped.append(OcrWord(word.text, word.confidence, box))
        return OcrResult(clipped, (time.perf_counter() - started) * 1000.0, self.name)

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release native resources."""
