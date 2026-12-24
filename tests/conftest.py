"""Shared pytest configuration.

* ``tests/`` is put on ``sys.path`` so test modules can ``from fakes import ...``.
* Every test runs with ``SCREENWATCHER_DATA_DIR`` pointing at a temporary
  directory so nothing touches real user settings or profiles.
* Nothing in the suite captures the real screen or moves the real mouse.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# GUI tests never open real windows: render offscreen unless a developer explicitly overrides it.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

FIXTURES_DIR = TESTS_DIR / "fixtures"


def tesseract_available() -> bool:
    from screenwatcher.ocr.tesseract import find_tesseract

    return find_tesseract() is not None


def vision_available() -> bool:
    from screenwatcher.ocr.apple_vision import vision_available as _available

    return _available()


requires_tesseract = pytest.mark.skipif(not tesseract_available(), reason="Tesseract is not installed")
requires_vision = pytest.mark.skipif(
    not vision_available(), reason="Apple Vision requires macOS + pyobjc-framework-Vision"
)


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    data = tmp_path / "appdata"
    data.mkdir()
    monkeypatch.setenv("SCREENWATCHER_DATA_DIR", str(data))
    return data


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR
