#!/usr/bin/env python3
"""MIT License - Generate a 140-patch full-screen differential ISP calibration chart (1920x1080).

Designed for tripod-mounted Sony ILCE-7C FW 2.00 differential probe capture (10 frames:
Original ST + 9 probes from out/a7c_probe9.bin). Matte dark borders prevent optical
bleeding into patch centers when shooting slightly defocused to eliminate LCD moire.
"""

from __future__ import annotations

import colorsys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_PNG = ROOT / "out" / "a7c_calib_chart_1920x1080.png"

# Classic 24-patch sRGB Macbeth-like reference palette
MACBETH_24 = [
    (115, 82, 68), (194, 150, 130), (98, 122, 157), (87, 108, 67), (133, 128, 177), (103, 189, 170),
    (214, 126, 44), (80, 91, 166), (193, 90, 99), (94, 60, 108), (157, 188, 64), (224, 163, 46),
    (56, 61, 150), (70, 148, 73), (175, 54, 60), (231, 199, 31), (187, 86, 149), (8, 133, 161),
    (243, 243, 242), (200, 200, 200), (160, 160, 160), (122, 122, 121), (85, 85, 85), (52, 52, 52),
]


def build_140_patches() -> list[tuple[int, int, int]]:
    patches: list[tuple[int, int, int]] = []
    # Row 0 (14): 14-step neutral gray ramp 0..255
    for i in range(14):
        v = int(round(i * 255.0 / 13.0))
        patches.append((v, v, v))

    # Rows 1..2 (28): 24 Macbeth-like patches + 4 skin/foliage/sky tones
    extra4 = [(222, 180, 155), (168, 118, 92), (96, 142, 74), (118, 168, 224)]
    patches.extend(MACBETH_24)
    patches.extend(extra4)

    # Rows 3..9 (7 * 14 = 98): Full hue (14 hues) x 7 (saturation, value) strata
    strata = [
        (0.95, 0.95),  # Vivid bright primaries
        (0.95, 0.65),  # Vivid midtones
        (0.90, 0.38),  # Deep saturated shadows
        (0.55, 0.95),  # Bright pastels
        (0.55, 0.65),  # Mid-sat midtones
        (0.55, 0.35),  # Muted shadows
        (0.25, 0.72),  # Subtle near-neutral tints
    ]
    for sat, val in strata:
        for h_idx in range(14):
            hue = h_idx / 14.0
            r, g, b = colorsys.hsv_to_rgb(hue, sat, val)
            patches.append((int(round(r * 255)), int(round(g * 255)), int(round(b * 255))))

    assert len(patches) == 140
    return patches


def generate_chart(out_path: Path = OUT_PNG) -> Path:
    W, H = 1920, 1080
    cols, rows = 14, 10
    margin_x, margin_top, margin_bot = 70, 52, 78
    gap = 12

    pw = (W - 2 * margin_x - (cols - 1) * gap) // cols
    ph = (H - margin_top - margin_bot - (rows - 1) * gap) // rows

    img = Image.new("RGB", (W, H), (24, 24, 24))
    draw = ImageDraw.Draw(img)
    patches = build_140_patches()

    for idx, rgb in enumerate(patches):
        r = idx // cols
        c = idx % cols
        x0 = margin_x + c * (pw + gap)
        y0 = margin_top + r * (ph + gap)
        draw.rectangle([x0, y0, x0 + pw, y0 + ph], fill=rgb)

    # Corner white L-fiducials for easy visual framing
    for cx, cy, dx, dy in [(24, 24, 28, 28), (W - 24, 24, -28, 28), (24, H - 56, 28, -28), (W - 24, H - 56, -28, -28)]:
        draw.line([(cx, cy), (cx + dx, cy)], fill=(235, 235, 235), width=4)
        draw.line([(cx, cy), (cx, cy + dy)], fill=(235, 235, 235), width=4)

    footer = (
        "Sony ILCE-7C FW 2.00 Differential ISP Calibration Chart (140 patches)  |  "
        "Tripod + M mode + 1/15s + ISO 100 + WB 5500K + DRO OFF + PP OFF + ST(0/0/0) + Slight Defocus  |  "
        "Shoot 10 frames: Original, P1..P9"
    )
    draw.text((70, H - 46), footer, fill=(195, 195, 195))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, optimize=True)
    print(f"[OK] Saved {out_path} ({W}x{H}, {len(patches)} patches, {out_path.stat().st_size} B)")
    return out_path


if __name__ == "__main__":
    generate_chart()
