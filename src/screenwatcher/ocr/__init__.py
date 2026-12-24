"""OCR engines and engine selection."""

from __future__ import annotations

import sys

from screenwatcher.models.profile import OcrEngineName, OcrSettings
from screenwatcher.ocr.base import OcrEngine, OcrError, OcrResult, OcrUnavailableError

__all__ = [
    "OcrEngine",
    "OcrError",
    "OcrResult",
    "OcrUnavailableError",
    "available_engines",
    "create_engine",
    "resolve_engine_name",
]


def available_engines(settings: OcrSettings | None = None) -> dict[OcrEngineName, str | None]:
    """Map each concrete engine to ``None`` when usable or a human-readable reason when not."""
    from screenwatcher.ocr.apple_vision import vision_available
    from screenwatcher.ocr.tesseract import find_tesseract

    status: dict[OcrEngineName, str | None] = {}
    if sys.platform == "darwin":
        status[OcrEngineName.APPLE_VISION] = None if vision_available() else "pyobjc-framework-Vision missing"
    else:
        status[OcrEngineName.APPLE_VISION] = "only available on macOS"
    configured = settings.tesseract_path if settings else None
    status[OcrEngineName.TESSERACT] = None if find_tesseract(configured) else "Tesseract not installed"
    return status


def resolve_engine_name(settings: OcrSettings) -> OcrEngineName:
    if settings.engine is not OcrEngineName.AUTO:
        return settings.engine
    status = available_engines(settings)
    if status.get(OcrEngineName.APPLE_VISION) is None:
        return OcrEngineName.APPLE_VISION
    return OcrEngineName.TESSERACT


def create_engine(settings: OcrSettings) -> OcrEngine:
    name = resolve_engine_name(settings)
    if name is OcrEngineName.APPLE_VISION:
        from screenwatcher.ocr.apple_vision import AppleVisionEngine

        return AppleVisionEngine(
            accurate=settings.vision_accurate,
            language_correction=settings.vision_language_correction,
            language=settings.language,
        )
    from screenwatcher.ocr.tesseract import TesseractEngine

    return TesseractEngine(
        language=settings.language, psm=settings.tesseract_psm, executable=settings.tesseract_path
    )
