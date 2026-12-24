"""Generate synthetic "screenshots" with known text for OCR integration tests.

Run from the repository root:

    python tests/fixtures/generate_fixtures.py

Writes PNG images next to this file plus ``ground_truth.json`` describing,
for every image, the pixel bounding box of each phrase. Text is rendered with
OpenCV's Hershey fonts so the output is identical on every platform.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent

PHRASES = [
    ("Accept all cookies", (40, 90), cv2.FONT_HERSHEY_SIMPLEX, 1.4, 3),
    ("Continue", (40, 200), cv2.FONT_HERSHEY_DUPLEX, 1.4, 2),
    ("Order #48213", (520, 200), cv2.FONT_HERSHEY_SIMPLEX, 1.2, 2),
    ("Sign in", (520, 90), cv2.FONT_HERSHEY_DUPLEX, 1.4, 2),
]
SIZE = (300, 900)  # height, width


def text_box(text: str, origin: tuple[int, int], font: int, scale: float, thickness: int) -> list[int]:
    (width, height), baseline = cv2.getTextSize(text, font, scale, thickness)
    x, y = origin
    return [x, y - height - thickness, width, height + baseline + thickness]


def render(background: int, foreground: int, factor: int = 1) -> tuple[np.ndarray, dict[str, list[int]]]:
    h, w = SIZE
    canvas = np.full((h * factor, w * factor, 3), background, np.uint8)
    boxes: dict[str, list[int]] = {}
    color = (foreground, foreground, foreground)
    for text, (x, y), font, scale, thickness in PHRASES:
        origin = (x * factor, y * factor)
        cv2.putText(canvas, text, origin, font, scale * factor, color, thickness * factor, cv2.LINE_AA)
        boxes[text] = text_box(text, origin, font, scale * factor, thickness * factor)
    # A distinctive icon for template matching.
    icon_x, icon_y = 760 * factor, 40 * factor
    cv2.rectangle(canvas, (icon_x, icon_y), (icon_x + 60 * factor, icon_y + 40 * factor), color, 3 * factor)
    cv2.circle(canvas, (icon_x + 20 * factor, icon_y + 20 * factor), 9 * factor, color, -1)
    cv2.line(
        canvas,
        (icon_x + 35 * factor, icon_y + 10 * factor),
        (icon_x + 52 * factor, icon_y + 30 * factor),
        color,
        3 * factor,
    )
    boxes["__icon__"] = [icon_x - 2 * factor, icon_y - 2 * factor, 64 * factor + 1, 44 * factor + 1]
    return canvas, boxes


def main() -> None:
    truth: dict[str, dict[str, list[int]]] = {}
    variants = {
        "light_ui.png": (245, 20, 1),
        "dark_ui.png": (28, 235, 1),
        "retina_ui.png": (245, 20, 2),
    }
    for name, (background, foreground, factor) in variants.items():
        image, boxes = render(background, foreground, factor)
        cv2.imwrite(str(HERE / name), image)
        truth[name] = boxes
    light, boxes = render(245, 20, 1)
    x, y, w, h = boxes["__icon__"]
    cv2.imwrite(str(HERE / "icon_template.png"), light[y : y + h, x : x + w])
    (HERE / "ground_truth.json").write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(variants) + 1} images and ground_truth.json to {HERE}")


if __name__ == "__main__":
    main()
