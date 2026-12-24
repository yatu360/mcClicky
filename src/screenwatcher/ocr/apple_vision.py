"""Native macOS OCR via Apple's Vision framework (``VNRecognizeTextRequest``).

Vision returns one observation per text line. Word-level boxes come from
``VNRecognizedText.boundingBoxForRange:error:`` so phrases can be located
precisely; if Vision cannot box a range, the line box is split
proportionally by character offset. Runs fully on-device.
"""

from __future__ import annotations

import logging
import re
import sys
import threading

import numpy as np

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.detection import OcrWord
from screenwatcher.ocr.base import OcrEngine, OcrError, OcrUnavailableError

log = logging.getLogger(__name__)

_WORD = re.compile(r"\S+")
_LANGUAGE_MAP = {
    "eng": "en-US",
    "fra": "fr-FR",
    "deu": "de-DE",
    "spa": "es-ES",
    "ita": "it-IT",
    "por": "pt-BR",
    "chi_sim": "zh-Hans",
    "chi_tra": "zh-Hant",
    "jpn": "ja-JP",
    "kor": "ko-KR",
    "rus": "ru-RU",
    "ukr": "uk-UA",
}


def vision_available() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        import Vision  # noqa: F401
    except ImportError:
        return False
    return True


def _utf16_offsets(text: str) -> list[int]:
    """UTF-16 code-unit offset of every code point boundary (NSString ranges are UTF-16)."""
    offsets = [0]
    total = 0
    for ch in text:
        total += 2 if ord(ch) > 0xFFFF else 1
        offsets.append(total)
    return offsets


def _languages(language: str) -> list[str]:
    result = []
    for part in language.replace(",", "+").split("+"):
        part = part.strip()
        if part:
            result.append(_LANGUAGE_MAP.get(part, part))
    return result or ["en-US"]


class AppleVisionEngine(OcrEngine):
    name = "apple_vision"
    accepts_color = True

    def __init__(
        self, *, accurate: bool = True, language_correction: bool = False, language: str = "eng"
    ) -> None:
        if not vision_available():
            raise OcrUnavailableError("Apple Vision OCR requires macOS 10.15+ and pyobjc-framework-Vision.")
        import objc
        import Quartz
        import Vision
        from Foundation import NSData

        self._objc = objc
        self._quartz = Quartz
        self._vision = Vision
        self._nsdata = NSData
        self._accurate = accurate
        self._language_correction = language_correction
        self._languages = _languages(language)
        self._lock = threading.Lock()
        self._rgb_space = Quartz.CGColorSpaceCreateDeviceRGB()
        self._gray_space = Quartz.CGColorSpaceCreateDeviceGray()

    def _cg_image(self, image: np.ndarray):
        q = self._quartz
        if image.ndim == 2:
            data = np.ascontiguousarray(image)
            height, width = data.shape
            bits_per_pixel, bytes_per_row, space = 8, width, self._gray_space
            info = q.kCGImageAlphaNone
        else:
            if image.shape[2] == 3:
                import cv2

                data = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
            else:
                data = np.ascontiguousarray(image)
            height, width = data.shape[:2]
            bits_per_pixel, bytes_per_row, space = 32, width * 4, self._rgb_space
            info = q.kCGBitmapByteOrder32Little | q.kCGImageAlphaNoneSkipFirst
        payload = self._nsdata.dataWithBytes_length_(data.tobytes(), data.nbytes)
        provider = q.CGDataProviderCreateWithCFData(payload)
        cg_image = q.CGImageCreate(
            width,
            height,
            8,
            bits_per_pixel,
            bytes_per_row,
            space,
            info,
            provider,
            None,
            False,
            q.kCGRenderingIntentDefault,
        )
        if cg_image is None:
            raise OcrError("could not create CGImage for Vision")
        return cg_image, width, height

    def recognize_image(self, image: np.ndarray) -> list[OcrWord]:
        vision = self._vision
        with self._lock, self._objc.autorelease_pool():
            cg_image, width, height = self._cg_image(image)
            request = vision.VNRecognizeTextRequest.alloc().init()
            request.setRecognitionLevel_(
                vision.VNRequestTextRecognitionLevelAccurate
                if self._accurate
                else vision.VNRequestTextRecognitionLevelFast
            )
            request.setUsesLanguageCorrection_(self._language_correction)
            request.setRecognitionLanguages_(self._languages)
            handler = vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg_image, None)
            ok, error = handler.performRequests_error_([request], None)
            if not ok:
                raise OcrError(f"Vision text recognition failed: {error}")
            words: list[OcrWord] = []
            for observation in request.results() or []:
                candidates = observation.topCandidates_(1)
                if not candidates:
                    continue
                words.extend(self._observation_words(observation, candidates[0], width, height))
            return words

    def _observation_words(self, observation, candidate, width: int, height: int) -> list[OcrWord]:
        text = str(candidate.string())
        confidence = float(candidate.confidence()) * 100.0
        line_box = _to_pixels(observation.boundingBox(), width, height)
        offsets = _utf16_offsets(text)
        total = max(1, len(text))
        words: list[OcrWord] = []
        for match in _WORD.finditer(text):
            start, end = match.span()
            box = None
            try:
                rect_obs, _err = candidate.boundingBoxForRange_error_(
                    (offsets[start], offsets[end] - offsets[start]), None
                )
                if rect_obs is not None:
                    box = _to_pixels(rect_obs.boundingBox(), width, height)
            except Exception:
                box = None
            if box is None or box.is_empty or box.width > line_box.width * 1.05 + 2:
                box = Rect(
                    line_box.x + line_box.width * start / total,
                    line_box.y,
                    line_box.width * (end - start) / total,
                    line_box.height,
                )
            words.append(OcrWord(match.group(0), confidence, box))
        return words


def _to_pixels(normalised, width: int, height: int) -> Rect:
    """Convert a Vision normalised rect (origin bottom-left) to top-left pixel coordinates."""
    x = float(normalised.origin.x) * width
    w = float(normalised.size.width) * width
    h = float(normalised.size.height) * height
    y = (1.0 - float(normalised.origin.y) - float(normalised.size.height)) * height
    return Rect(x, y, w, h)
