"""Tesseract OCR engine (via pytesseract) and binary discovery."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from screenwatcher.core.coordinates import Rect
from screenwatcher.models.detection import OcrWord
from screenwatcher.ocr.base import OcrEngine, OcrError, OcrUnavailableError
from screenwatcher.paths import bundle_root, executable_dir, is_frozen

log = logging.getLogger(__name__)

_EXE = "tesseract.exe" if sys.platform == "win32" else "tesseract"

COMMON_LOCATIONS: tuple[Path, ...] = (
    (
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / _EXE,  # noqa: SIM112
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Tesseract-OCR" / _EXE,  # noqa: SIM112
        Path(os.environ.get("LOCALAPPDATA", r"C:\Users\Default\AppData\Local"))
        / "Programs"
        / "Tesseract-OCR"
        / _EXE,
    )
    if sys.platform == "win32"
    else (
        Path("/opt/homebrew/bin/tesseract"),
        Path("/usr/local/bin/tesseract"),
        Path("/opt/local/bin/tesseract"),
        Path("/usr/bin/tesseract"),
    )
)


@dataclass(frozen=True, slots=True)
class TesseractInstallation:
    executable: Path
    version: str
    languages: tuple[str, ...]
    tessdata_dir: Path | None
    bundled: bool


def _bundled_candidates() -> list[Path]:
    roots = [bundle_root(), executable_dir()]
    if sys.platform == "darwin" and is_frozen():
        roots.append(executable_dir().parent / "Resources")
    return [root / "tesseract" / _EXE for root in roots]


def find_tesseract(configured: str | None = None) -> tuple[Path, bool] | None:
    """Locate a Tesseract executable: configured path, bundled copy, PATH, then common locations."""
    if configured:
        path = Path(configured).expanduser()
        if path.is_dir():
            path = path / _EXE
        if path.is_file():
            return path, False
        log.warning("configured Tesseract path does not exist", extra={"path": str(path)})
    for candidate in _bundled_candidates():
        if candidate.is_file():
            return candidate, True
    on_path = shutil.which("tesseract")
    if on_path:
        return Path(on_path), False
    for candidate in COMMON_LOCATIONS:
        if candidate.is_file():
            return candidate, False
    return None


def _run(executable: Path, *args: str, env: dict[str, str] | None = None) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        [str(executable), *args], capture_output=True, text=True, timeout=10, env=env, creationflags=flags
    )
    return (completed.stdout or "") + (completed.stderr or "")


def _environment(executable: Path, bundled: bool) -> dict[str, str] | None:
    if not bundled:
        return None
    env = dict(os.environ)
    tessdata = executable.parent / "tessdata"
    if tessdata.is_dir():
        env["TESSDATA_PREFIX"] = str(tessdata)
    return env


def inspect_tesseract(configured: str | None = None) -> TesseractInstallation | None:
    found = find_tesseract(configured)
    if found is None:
        return None
    executable, bundled = found
    env = _environment(executable, bundled)
    try:
        version_out = _run(executable, "--version", env=env)
        langs_out = _run(executable, "--list-langs", env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("failed to run Tesseract", extra={"path": str(executable), "error": str(exc)})
        return None
    version = version_out.splitlines()[0].strip() if version_out else "unknown"
    lines = [line.strip() for line in langs_out.splitlines() if line.strip()]
    tessdata_dir = None
    languages: list[str] = []
    for line in lines:
        if line.lower().startswith("list of available languages"):
            if '"' in line:
                tessdata_dir = Path(line.split('"')[1])
            continue
        if " " not in line:
            languages.append(line)
    return TesseractInstallation(executable, version, tuple(languages), tessdata_dir, bundled)


def install_instructions() -> str:
    if sys.platform == "darwin":
        return (
            "Install Tesseract with Homebrew:  brew install tesseract\n"
            "Additional languages:            brew install tesseract-lang\n"
            "Apple Vision OCR works without Tesseract on macOS 10.15 or later."
        )
    if sys.platform == "win32":
        return (
            "Install Tesseract for Windows (UB Mannheim build):\n"
            "  winget install --id UB-Mannheim.TesseractOCR\n"
            "or download the installer from https://github.com/UB-Mannheim/tesseract/wiki.\n"
            "ScreenWatcher looks in C:\\Program Files\\Tesseract-OCR automatically."
        )
    return "Install Tesseract with your package manager, e.g.  sudo apt install tesseract-ocr"


class TesseractEngine(OcrEngine):
    name = "tesseract"
    accepts_color = False

    def __init__(
        self, *, language: str = "eng", psm: int = 11, executable: str | None = None, timeout_s: float = 15.0
    ):
        import pytesseract

        found = find_tesseract(executable)
        if found is None:
            raise OcrUnavailableError("Tesseract is not installed.\n" + install_instructions())
        self._executable, bundled = found
        self._env_prefix = str(self._executable.parent / "tessdata") if bundled else None
        self._pytesseract = pytesseract
        self._language = language
        self._config = f"--oem 1 --psm {psm}"
        self._timeout = timeout_s

    def recognize_image(self, image: np.ndarray) -> list[OcrWord]:
        pt = self._pytesseract
        pt.pytesseract.tesseract_cmd = str(self._executable)
        if self._env_prefix and os.environ.get("TESSDATA_PREFIX") != self._env_prefix:
            os.environ["TESSDATA_PREFIX"] = self._env_prefix
        if image.ndim == 3 and image.shape[2] == 4:
            image = image[..., :3]
        try:
            data = pt.image_to_data(
                np.ascontiguousarray(image),
                lang=self._language,
                config=self._config,
                output_type=pt.Output.DICT,
                timeout=self._timeout,
            )
        except pt.TesseractNotFoundError as exc:
            raise OcrUnavailableError(str(exc)) from exc
        except (pt.TesseractError, RuntimeError, OSError) as exc:
            raise OcrError(f"Tesseract failed: {exc}") from exc
        words: list[OcrWord] = []
        for i, text in enumerate(data.get("text", [])):
            text = (text or "").strip()
            if not text:
                continue
            try:
                conf = float(data["conf"][i])
            except (TypeError, ValueError):
                continue
            if conf < 0:
                continue
            box = Rect(
                float(data["left"][i]),
                float(data["top"][i]),
                float(data["width"][i]),
                float(data["height"][i]),
            )
            if box.is_empty:
                continue
            words.append(OcrWord(text, conf, box))
        return words
