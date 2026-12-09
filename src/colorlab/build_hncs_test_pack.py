#!/usr/bin/env python3
"""MIT License - Build 4-slot Hasselblad HNCS A/B test bundle natively for ILCE-7C FW 2.00.

Reads empirically measured ILCE-7C FW 2.00 ISP calibration from
docs/a7c_fw200_calibration.json and converts the 4 verified open-source
Hasselblad HNCS / Phocus X2D assets under refs/hncs/ into a strictly validated
ZVLOOK01 v1 bundle (out/hncs_test.bin) ready for SD card /ZVC/ hot-import.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.calibrated_fitter import (  # noqa: E402
    DEFAULT_CALIB_PATH,
    fit_look_calibrated,
    load_a7c_calibration,
    make_source_evaluator,
)
from src.colorlab.lut_io import inspect_zvlook_bundle, pack_zvlook_bundle  # noqa: E402


HNCS_DIR = ROOT / "refs" / "hncs"
OUT_BIN = ROOT / "out" / "hncs_test.bin"
OUT_REPORT = ROOT / "out" / "hncs_test_report.json"

# 4-slot A/B comparison lineup (maps to Slots 1..4 in A7CLookPick.mod)
HNCS_TEST_SPECS: list[dict[str, object]] = [
    {
        "slot": 1,
        "look_id": "hncs_clean",
        "name": "HNCS Clean",
        "current_menu_alias": "Sony FL (Slot 1)",
        "file": "HNCS_X2D_II_LookOnly_sRGB.cube",
        "domain": "display",
        "in_space": "srgb",
        "out_space": "srgb",
        "ev_shift": 0.0,
        "auto_ev": False,
        "note": "Phocus 4.2.3 X2D II 36x8x8 LookTable only (zero gray-axis shift, keeps a7C ST tone)",
    },
    {
        "slot": 2,
        "look_id": "hncs_x2d_dcp",
        "name": "HNCS X2D2 DCP",
        "current_menu_alias": "Sony FL2 (Slot 2)",
        "file": "HNCS-Hasselblad-X2D-II.dcp",
        "domain": "pre-gamma",
        "in_space": "srgb",
        "out_space": "srgb",
        "ev_shift": 0.0,
        "auto_ev": True,
        "note": "Phocus 4.2.3 X2D II full DCP (LookTable + ToneCurve) fed via a7C pre-gamma linear (auto-EV)",
    },
    {
        "slot": 3,
        "look_id": "phocus_x2d_std",
        "name": "Phocus X2D Std",
        "current_menu_alias": "Sony FL3 (Slot 3)",
        "file": "Hasselblad_Standard_Phocus_X2D_VLog_sRGB_65.cube",
        "domain": "pre-gamma",
        "in_space": "vlog",
        "out_space": "srgb",
        "ev_shift": 0.0,
        "auto_ev": True,
        "note": "Phocus 4.0.1 X2D Standard (daylight ColorCorrect + film curve) fed via a7C pre-gamma linear",
    },
    {
        "slot": 4,
        "look_id": "phocus_x2d_nat",
        "name": "Phocus X2D Nat",
        "current_menu_alias": "Sony IN (Slot 4)",
        "file": "Hasselblad_Nature_Phocus_X2D_VLog_sRGB_65.cube",
        "domain": "pre-gamma",
        "in_space": "vlog",
        "out_space": "srgb",
        "ev_shift": 0.0,
        "auto_ev": True,
        "note": "Phocus 4.0.1 X2D Nature (outdoor gradation + film curve) fed via a7C pre-gamma linear",
    },
]


def main() -> int:
    t0 = time.monotonic()
    calib = load_a7c_calibration(DEFAULT_CALIB_PATH)
    slots = []
    report_looks = []

    print(f"[hncs-pack] Calibration: {calib['camera']} ({DEFAULT_CALIB_PATH.name})", flush=True)
    for spec in HNCS_TEST_SPECS:
        src = HNCS_DIR / str(spec["file"])
        if not src.exists():
            raise SystemExit(f"Missing HNCS source asset: {src}")

        eval_fn, eff_ev = make_source_evaluator(
            src,
            calib,
            domain=str(spec["domain"]),
            in_space=str(spec["in_space"]),
            out_space=str(spec["out_space"]),
            ev_shift=float(spec["ev_shift"]),
            auto_ev=bool(spec["auto_ev"]),
        )
        res = fit_look_calibrated(
            eval_fn,
            look_id=str(spec["look_id"]),
            name=str(spec["name"]),
            calib=calib,
            effective_ev_shift=eff_ev,
            max_nfev=120,
        )
        slots.append(res.slot)
        sa = res.safety
        print(
            f"  [Slot {spec['slot']:02d}] {str(spec['name']):<15} | domain={str(spec['domain']):<9} "
            f"ev={eff_ev:+.2f} | val dE00 mean={res.val_de00_mean:4.2f} p95={res.val_de00_p95:4.2f} "
            f"| grayChroma={res.gray_max_chroma:.4f} | coef[4..7]={res.slot.coef8[4:]}"
            f" | [{sa.status if sa else 'N/A'}]"
            + (f" ({'; '.join(sa.warnings)})" if sa and sa.warnings else ""),
            flush=True,
        )
        report_looks.append(
            {
                "slot": spec["slot"],
                "look_id": spec["look_id"],
                "name": spec["name"],
                "current_menu_alias": spec["current_menu_alias"],
                "source_file": str(src.relative_to(ROOT)),
                "domain": spec["domain"],
                "in_space": spec["in_space"],
                "effective_ev_shift": eff_ev,
                "train_de00_mean": round(res.train_de00_mean, 3),
                "val_de00_mean": round(res.val_de00_mean, 3),
                "val_de00_p95": round(res.val_de00_p95, 3),
                "val_de00_max": round(res.val_de00_max, 3),
                "gray_max_chroma": round(res.gray_max_chroma, 4),
                "gray50_luma_target": round(res.gray50_luma_target, 3),
                "gray50_luma_pred": round(res.gray50_luma_pred, 3),
                "coef8": res.slot.coef8,
                "matrix9": res.slot.matrix9,
                "safety": {
                    "status": sa.status,
                    "warnings": sa.warnings,
                    "mat_range": [sa.mat_min, sa.mat_max],
                    "coef_gain_asym": sa.coef_gain_asym,
                    "grid_max_abs": sa.grid_max_abs,
                    "near_neutral_grid_max": sa.near_neutral_grid_max,
                    "scene_clip_lo_pct": sa.scene_clip_lo_pct,
                } if sa else None,
                "note": spec["note"],
                "patch_preview": res.patch_preview,
            }
        )

    blob = pack_zvlook_bundle(slots, version=1)
    OUT_BIN.parent.mkdir(parents=True, exist_ok=True)
    OUT_BIN.write_bytes(blob)
    info = inspect_zvlook_bundle(blob)
    sha = hashlib.sha256(blob).hexdigest()

    OUT_REPORT.write_text(
        json.dumps(
            {
                "bundle_file": str(OUT_BIN.relative_to(ROOT)),
                "size_bytes": len(blob),
                "sha256": sha,
                "bundle_info": info,
                "looks": report_looks,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    print(
        f"\n[OK] Packed {OUT_BIN.relative_to(ROOT)} ({len(blob)} B, v{info['version']}, "
        f"count={info['count']}, crc32={info['file_crc32']}, sha256={sha[:16]}..., "
        f"{time.monotonic() - t0:.1f}s)",
        flush=True,
    )
    print(f"[OK] Wrote detailed report: {OUT_REPORT.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
