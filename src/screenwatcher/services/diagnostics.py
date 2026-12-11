"""Dependency and environment diagnostics (used by the UI and ``--self-test``)."""

from __future__ import annotations

import platform as py_platform
import sys
import time
from dataclasses import dataclass, field

from screenwatcher import __version__
from screenwatcher.models.profile import OcrEngineName, OcrSettings


@dataclass(slots=True)
class DiagnosticReport:
    version: str = __version__
    python: str = sys.version.split()[0]
    system: str = f"{py_platform.system()} {py_platform.release()} ({py_platform.machine()})"
    ocr_engines: dict[str, str] = field(default_factory=dict)
    tesseract: str = ""
    tesseract_languages: list[str] = field(default_factory=list)
    permissions: str = ""
    ocr_check: str = ""
    problems: list[str] = field(default_factory=list)

    def as_text(self) -> str:
        lines = [
            f"ScreenWatcher {self.version}",
            f"Python {self.python} on {self.system}",
            "OCR engines:",
            *[f"  • {name}: {state}" for name, state in self.ocr_engines.items()],
            f"Tesseract: {self.tesseract or 'not found'}",
        ]
        if self.tesseract_languages:
            lines.append(f"Tesseract languages: {', '.join(self.tesseract_languages)}")
        if self.permissions:
            lines.append(f"Permissions: {self.permissions}")
        if self.ocr_check:
            lines.append(f"OCR self-check: {self.ocr_check}")
        if self.problems:
            lines.append("Problems:")
            lines.extend(f"  • {p}" for p in self.problems)
        return "\n".join(lines)


def collect(settings: OcrSettings | None = None, *, run_ocr: bool = False, platform=None) -> DiagnosticReport:
    from screenwatcher.ocr import available_engines
    from screenwatcher.ocr.tesseract import inspect_tesseract, install_instructions

    settings = settings or OcrSettings()
    report = DiagnosticReport()
    for engine, problem in available_engines(settings).items():
        report.ocr_engines[engine.label] = "available" if problem is None else problem
    install = inspect_tesseract(settings.tesseract_path)
    if install is not None:
        bundled = " (bundled)" if install.bundled else ""
        report.tesseract = f"{install.version} at {install.executable}{bundled}"
        report.tesseract_languages = list(install.languages)
    elif sys.platform != "darwin":
        report.problems.append("Tesseract is not installed. " + install_instructions().replace("\n", " "))
    if platform is not None:
        from screenwatcher.services.permissions import PermissionService

        perm = PermissionService(platform).check()
        report.permissions = perm.summary()
        for kind in perm.status.missing():
            report.problems.append(f"{kind.label} permission not granted")
    if run_ocr:
        report.ocr_check = _ocr_self_check(settings, report)
    return report


def _ocr_self_check(settings: OcrSettings, report: DiagnosticReport) -> str:
    import cv2
    import numpy as np

    from screenwatcher.core.matching import RuleMatcher, group_lines
    from screenwatcher.models.keyword import KeywordRule
    from screenwatcher.ocr import create_engine, resolve_engine_name

    canvas = np.full((120, 640, 3), 255, np.uint8)
    cv2.putText(canvas, "ScreenWatcher self test", (16, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (0, 0, 0), 3)
    image = cv2.cvtColor(canvas, cv2.COLOR_BGR2BGRA)
    results = []
    engines = [resolve_engine_name(settings)]
    if settings.engine is OcrEngineName.AUTO and engines[0] is not OcrEngineName.TESSERACT:
        engines.append(OcrEngineName.TESSERACT)
    for name in engines:
        try:
            engine_settings = settings.model_copy(update={"engine": name})
            engine = create_engine(engine_settings)
            started = time.perf_counter()
            result = engine.recognize(image, engine_settings.preprocessing)
            elapsed = (time.perf_counter() - started) * 1000
            rule = KeywordRule(pattern="self test", match_mode="exact")
            found = RuleMatcher(rule, 0).find(group_lines(result.words))
            verdict = "PASS" if found else "FAIL"
            results.append(f"{name.value} {verdict} ({elapsed:.0f} ms)")
            if not found:
                report.problems.append(f"{name.value} could not read the self-test image")
        except Exception as exc:
            results.append(f"{name.value} unavailable ({exc.__class__.__name__})")
    return "; ".join(results)
