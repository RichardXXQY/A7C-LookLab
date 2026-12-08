#!/usr/bin/env python3
"""MIT License - Pack curated 14-look daily ZVLOOK01 v1 bundle for Sony ILCE-7C FW 2.00.

Converts MIT-licensed ZV-E10-Custom-LUT v2 bundles (2204 B/slot, coef24) into
strictly validated ZVLOOK01 v1 (2156 B/slot, coef8) compatible with ILCE-7C FW 2.00
zvc_fl4.ko, accurately translating centered v2 coef24[4..7] (+128) whenever v1 coef8 is zeroed.
"""

from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.lut_io import LookSlot, inspect_zvlook_bundle, pack_zvlook_bundle

DEFAULT_SRC = ROOT / "refs" / "ZV-E10-Custom-LUT" / "looks" / "bundles" / "default-18-film.bin"
DEFAULT_OUT = ROOT / "out" / "a7c_daily_14.bin"

# 14 daily looks (fits mlv2 15-slot radio picker alongside "Original (OFF)")
DAILY_SELECTION: list[tuple[str, str]] = [
    ("FL", "Sony FL"),
    ("FL2", "Sony FL2"),
    ("FL3", "Sony FL3"),
    ("IN", "Sony IN"),
    ("PT", "Sony PT"),
    ("Classic Chrome", "Fuji ClassicChr"),
    ("Classic Neg.", "Fuji ClassicNeg"),
    ("Provia", "Fuji Provia"),
    ("Reala Ace", "Fuji Reala Ace"),
    ("Acros", "Fuji Acros B&W"),
    ("GR Positive Film", "Ricoh GR Pos"),
    ("GR Negative Film", "Ricoh GR Neg"),
    ("Leica M9 Standard", "Leica M9 Std"),
    ("Kodak Portra 400", "Kodak Portra400"),
]


def _clamp(v: int, lo: int, hi: int) -> int:
    return lo if v < lo else (hi if v > hi else v)


def parse_mit_bundle_to_v1_slots(raw: bytes) -> dict[str, LookSlot]:
    info = inspect_zvlook_bundle(raw)
    ver = info["version"]
    stride = 2156 if ver == 1 else 2204
    slots: dict[str, LookSlot] = {}
    for i in range(info["count"]):
        off = 20 + i * stride
        rec = raw[off : off + stride]
        look_id = rec[:32].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        name = rec[32:96].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        flags = struct.unpack_from("<I", rec, 100)[0]
        matrix9 = list(struct.unpack_from("<9h", rec, 112))
        v1_coef = list(struct.unpack_from("<8h", rec, 132))
        gamma96 = list(struct.unpack_from("<96I", rec, 148))
        grid405 = list(struct.unpack_from("<405I", rec, 532))

        if ver == 2 and all(c == 0 for c in v1_coef):
            c24_base = list(struct.unpack_from("<8h", rec, 2152))
            shear = [_clamp(c24_base[k] - 32, -256, 255) for k in range(4)]
            raw_gains = [_clamp(c24_base[k] + 128, 0, 255) for k in range(4, 8)]
            gmean = sum(raw_gains) / 4.0
            # ZV-E10-calibrated v2 looks render ~0.67x saturated on ILCE-7C v1 chroma stage;
            # keep exact 0 for monochrome (Acros), apply 1.48x for standard fits and 1.20x for high-gain fits.
            scale = 1.0 if gmean < 1.0 else (1.48 if gmean < 90.0 else 1.20)
            gains = [_clamp(int(round(g * scale)), 0, 235) for g in raw_gains]
            coef8 = shear + gains
        else:
            shear = [_clamp(v1_coef[k], -256, 255) for k in range(4)]
            raw_gains = [_clamp(v1_coef[k], 0, 255) for k in range(4, 8)]
            # Gentle +18% chroma recovery for FL3 on ILCE-7C (matrix det=0.40)
            scale = 1.18 if name == "FL3" else 1.0
            gains = [_clamp(int(round(g * scale)), 0, 235) for g in raw_gains]
            coef8 = shear + gains

        slots[name] = LookSlot(
            look_id=look_id,
            name=name,
            matrix9=matrix9,
            coef8=coef8,
            gamma96=gamma96,
            grid405_phys=grid405,
            grid_enabled=bool(flags & 1),
        )
    return slots


def main() -> int:
    ap = argparse.ArgumentParser(description="Pack MIT 14-look daily ZVLOOK01 v1 bundle for ILCE-7C FW 2.00")
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    all_slots = parse_mit_bundle_to_v1_slots(args.src.read_bytes())
    chosen: list[LookSlot] = []
    for src_name, menu_label in DAILY_SELECTION:
        if src_name not in all_slots:
            raise KeyError(f"Look {src_name!r} not found in {args.src}")
        s = all_slots[src_name]
        chosen.append(
            LookSlot(
                look_id=s.look_id,
                name=menu_label,
                matrix9=s.matrix9,
                coef8=s.coef8,
                gamma96=s.gamma96,
                grid405_phys=s.grid405_phys,
                grid_enabled=s.grid_enabled,
            )
        )

    blob = pack_zvlook_bundle(chosen, version=1)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(blob)
    verify = inspect_zvlook_bundle(blob)
    sha = hashlib.sha256(blob).hexdigest()
    print(f"[OK] Packed {args.out.name}: {len(blob)} B, v{verify['version']}, {verify['count']} slots, sha256={sha[:16]}...")
    for s in verify["slots"]:
        print(f"  [{s['index']:02d}] {s['name']:<17} (id={s['id']}, grid={'ON' if s['grid_enabled'] else 'OFF'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
