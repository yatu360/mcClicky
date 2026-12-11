"""Image preprocessing for OCR.

Each step runs only when enabled so the common case (Apple Vision on a raw
frame, or Tesseract with grayscale + automatic inversion) stays cheap.
Contrast enhancement and adaptive thresholding operate on grayscale and
therefore imply it.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from screenwatcher.models.profile import BackgroundMode, PreprocessingSettings

DARK_BACKGROUND_THRESHOLD = 110.0


@dataclass(frozen=True, slots=True)
class PreprocessedImage:
    image: np.ndarray  # uint8, either HxW (gray) or HxWx3 (BGR) or HxWx4 (BGRA passthrough)
    scale: float  # multiply frame pixel coordinates by this to get processed-image coordinates
    inverted: bool


def to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def to_bgr(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return image


def is_dark_background(gray: np.ndarray) -> bool:
    """Estimate the background brightness using the median of a coarse sample."""
    sample = gray[:: max(1, gray.shape[0] // 64), :: max(1, gray.shape[1] // 64)]
    return float(np.median(sample)) < DARK_BACKGROUND_THRESHOLD


def preprocess(
    image: np.ndarray, settings: PreprocessingSettings, *, keep_color: bool = False
) -> PreprocessedImage:
    """Apply the configured pipeline.

    ``keep_color`` lets engines that accept colour input (Apple Vision) skip the
    conversion entirely when no grayscale-only step is enabled.
    """
    needs_gray = settings.grayscale or settings.contrast or settings.adaptive_threshold
    if not needs_gray and keep_color and settings.upscale == 1.0 and not settings.denoise:
        if settings.background is BackgroundMode.DARK:
            return PreprocessedImage(_invert_color(image), 1.0, True)
        return PreprocessedImage(image, 1.0, False)

    work = to_gray(image) if needs_gray else to_bgr(image)

    inverted = False
    if settings.background is BackgroundMode.DARK or (
        settings.background is BackgroundMode.AUTO and is_dark_background(to_gray(work))
    ):
        work = cv2.bitwise_not(work)
        inverted = True

    scale = float(settings.upscale)
    if scale > 1.0:
        work = cv2.resize(work, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    if settings.denoise:
        work = cv2.medianBlur(work, 3)

    if settings.contrast:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        work = clahe.apply(work)

    if settings.adaptive_threshold:
        block = max(15, int(31 * scale) | 1)
        work = cv2.adaptiveThreshold(work, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, 10)

    return PreprocessedImage(work, scale, inverted)


def _invert_color(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3 and image.shape[2] == 4:
        out = image.copy()
        out[..., :3] = 255 - out[..., :3]
        return out
    return cv2.bitwise_not(image)
