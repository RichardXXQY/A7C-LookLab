#!/usr/bin/env python3
"""MIT License - Render full ILCE-7C FW 2.00 hardware preview sheets from a single .ARW or .JPG.

Reads any ILCE-7C .ARW (extracting its embedded camera-rendered Standard preview JPEG
with EXIF orientation applied) or Standard .JPG, inverts it through the measured
ILCE-7C Stock ST model (0.012 dE00 roundtrip), and simulates every look slot in one or
more ZVLOOK01 .bin packs through the empirically verified 4-stage BIONZ X hardware ISP
(0.23-0.55 dE00 across all 14 hardware probes).
"""

from __future__ import annotations

import argparse
import io
import math
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.bionz_x_model import unpack_grid_to_logical  # noqa: E402
from src.colorlab.calibrated_fitter import (  # noqa: E402
    DEFAULT_CALIB_PATH,
    forward_a7c_calibrated,
    invert_a7c_st,
    load_a7c_calibration,
)


def load_source_image(path: Path) -> tuple[Image.Image, str]:
    """Load RGB PIL image from .JPG/.PNG or embedded full-size preview inside Sony .ARW."""
    suf = path.suffix.lower()
    if suf != ".arw":
        im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        return im, f"{path.name} ({im.width}x{im.height})"

    buf = path.read_bytes()
    if buf[:2] != b"II":
        raise ValueError(f"Unsupported ARW byte order in {path}")

    def parse_ifd(off: int) -> dict[int, tuple[int, int, bytes]]:
        n = struct.unpack_from("<H", buf, off)[0]
        out: dict[int, tuple[int, int, bytes]] = {}
        tsz = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8, 11: 4, 12: 8}
        for i in range(n):
            e = off + 2 + i * 12
            tag, typ, cnt = struct.unpack_from("<HHI", buf, e)
            vr = buf[e + 8 : e + 12]
            sz = tsz.get(typ, 1) * cnt
            data = vr[:sz] if sz <= 4 else buf[struct.unpack("<I", vr)[0] : struct.unpack("<I", vr)[0] + sz]
            out[tag] = (typ, cnt, data)
        return out

    ifd0 = parse_ifd(struct.unpack_from("<I", buf, 4)[0])
    orient = struct.unpack("<H", ifd0[274][2][:2])[0] if 274 in ifd0 else 1
    if 513 not in ifd0 or 514 not in ifd0:
        raise ValueError(f"No embedded preview JPEG found in {path}")
    joff = struct.unpack("<I", ifd0[513][2][:4])[0]
    jlen = struct.unpack("<I", ifd0[514][2][:4])[0]
    im = Image.open(io.BytesIO(buf[joff : joff + jlen])).convert("RGB")
    # Apply IFD0 EXIF orientation
    rot_map = {
        3: Image.Transpose.ROTATE_180,
        6: Image.Transpose.ROTATE_270,
        8: Image.Transpose.ROTATE_90,
    }
    if orient in rot_map:
        im = im.transpose(rot_map[orient])
    return im, f"{path.name} embedded preview ({im.width}x{im.height})"


def read_zvlook_slots(bundle_path: Path) -> list[dict[str, object]]:
    b = bundle_path.read_bytes()
    if b[:8] != b"ZVLOOK01":
        raise ValueError(f"Not a ZVLOOK01 bundle: {bundle_path}")
    ver, count, stride = struct.unpack_from("<III", b, 8)
    slots: list[dict[str, object]] = []
    for i in range(count):
        rec = b[20 + i * stride : 20 + (i + 1) * stride]
        name = rec[32:96].split(b"\x00", 1)[0].decode("utf-8", "replace")
        gen = bool(struct.unpack_from("<I", rec, 100)[0] & 1)
        mat9 = list(struct.unpack_from("<9h", rec, 112))
        coef8 = list(struct.unpack_from("<8h", rec, 132))
        g96 = list(struct.unpack_from("<96I", rec, 148))
        grid_log = unpack_grid_to_logical(list(struct.unpack_from("<405I", rec, 532))) if gen else None
        slots.append({
            "pack": bundle_path.stem,
            "index": i + 1,
            "name": name,
            "matrix9": mat9,
            "coef8": coef8,
            "gamma96": g96,
            "grid_log": grid_log,
        })
    return slots


def render_grid(
    base_im: Image.Image,
    x_a7c: np.ndarray,
    tw: int,
    th: int,
    slots: list[dict[str, object]],
    calib: dict,
    out_path: Path,
    cols: int,
    show_pack_prefix: bool = False,
) -> None:
    tiles: list[tuple[str, Image.Image]] = [("00 Original ST", base_im)]
    for s in slots:
        pred = forward_a7c_calibrated(
            x_a7c,
            s["matrix9"],
            s["coef8"],
            s["gamma96"],
            s["grid_log"],
            calib,
        )
        arr = np.clip(np.rint(pred.reshape(th, tw, 3) * 255.0), 0, 255).astype(np.uint8)
        prefix = f"[{s['pack']}] " if show_pack_prefix else ""
        lbl = f"{prefix}{s['index']:02d} {s['name']}"
        tiles.append((lbl, Image.fromarray(arr, "RGB")))

    rows = math.ceil(len(tiles) / cols)
    pad = 8
    canvas_w = cols * tw + (cols + 1) * pad
    canvas_h = rows * th + (rows + 1) * pad
    canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 18, 18))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 20)
    except OSError:
        font = ImageFont.load_default()

    for idx, (lbl, tile) in enumerate(tiles):
        r, c = divmod(idx, cols)
        x = pad + c * (tw + pad)
        y = pad + r * (th + pad)
        canvas.paste(tile, (x, y))
        bbox = draw.textbbox((0, 0), lbl, font=font)
        bw = (bbox[2] - bbox[0]) + 18
        bh = (bbox[3] - bbox[1]) + 12
        draw.rectangle([x + 8, y + 8, x + 8 + bw, y + 8 + bh], fill=(0, 0, 0))
        draw.text((x + 17, y + 13), lbl, fill=(255, 255, 255), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, quality=93)
    print(f"[OK] Rendered {len(tiles)} tiles ({cols}x{rows}, {canvas_w}x{canvas_h}) -> {out_path}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render calibrated ILCE-7C look preview sheets from a single .ARW or .JPG")
    ap.add_argument("source", type=Path, help="Input .ARW or Standard .JPG photo")
    ap.add_argument("--packs", nargs="+", type=Path, default=[ROOT / "out" / "a7c_daily_14.bin", ROOT / "out" / "hncs_test.bin"])
    ap.add_argument("--out-dir", type=Path, default=ROOT / "out" / "previews")
    ap.add_argument("--tile-width", type=int, default=600, help="Tile width in pixels (default: 600)")
    ap.add_argument("--calib", type=Path, default=DEFAULT_CALIB_PATH)
    args = ap.parse_args(argv)

    calib = load_a7c_calibration(args.calib)
    im, desc = load_source_image(args.source)
    print(f"[preview] Loaded {desc}")

    tw = int(args.tile_width)
    th = max(200, int(round(im.height * tw / im.width)))
    sm = im.resize((tw, th), Image.Resampling.LANCZOS)
    rgb0 = (np.asarray(sm, dtype=np.float64) / 255.0).reshape(-1, 3)
    x_a7c, _ = invert_a7c_st(rgb0, calib)

    stem = args.source.stem
    all_slots: list[dict[str, object]] = []
    for p in args.packs:
        slots = read_zvlook_slots(p)
        all_slots.extend(slots)
        cols = 5 if len(slots) >= 10 else 3
        out_one = args.out_dir / f"{stem}_{p.stem}.jpg"
        render_grid(sm, x_a7c, tw, th, slots, calib, out_one, cols=cols, show_pack_prefix=False)

    if len(args.packs) > 1:
        out_all = args.out_dir / f"{stem}_all{len(all_slots)}.jpg"
        render_grid(sm, x_a7c, tw, th, all_slots, calib, out_all, cols=5, show_pack_prefix=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
