#!/usr/bin/env python3
"""MIT License - Full 14-slot ILCE-7C FW 2.00 + IMX410 characterization probe pack.

Generates out/09_cal14.bin (strictly 8.3 exFAT-safe) to empirically characterize
every single stage of Sony ILCE-7C FW 2.00 in one 15-shot tripod session
(Original ST + Slots 01..14, RAW+JPEG):

  Slot 01 P01 Base    : Identity matrix, CHROMA_IDENTITY, TRUE_SONY_GAMMA, grid OFF
  Slot 02 P02 MatRG   : Asymmetric off-diagonal G->R=+256 (row_sum=1024) -> row-major vs transpose
  Slot 03 P03 MatNeg  : Cyclic negative off-diagonals -256 (row_sum=1024) -> pre-gamma clip vs signed
  Slot 04 P04 GamAxis : -0.5 EV resampled on 9-seg (2,2,3,4,4,4,4,3,3) axis -> gamma abscissae check
  Slot 05 P05 C0 Sh0  : coef[0] +48 (single-variable shear 0)
  Slot 06 P06 C1 Sh1  : coef[1] +48 (single-variable shear 1)
  Slot 07 P07 C2 Sh2  : coef[2] +48 (single-variable shear 2)
  Slot 08 P08 C3 Sh3  : coef[3] +48 (single-variable shear 3)
  Slot 09 P09 C4 G0   : coef[4] = 112 (single-variable gain 0)
  Slot 10 P10 C5 G1   : coef[5] = 112 (single-variable gain 1)
  Slot 11 P11 C6 G2   : coef[6] = 112 (single-variable gain 2)
  Slot 12 P12 C7 G3   : coef[7] = 112 (single-variable gain 3)
  Slot 13 P13 GridRmp : Full-brightness 5x9x9 3D linear ramp -> nonlinear Cb/Cr companding
  Slot 14 P14 FactST  : Sony factory ST seed matrix + TRUE_SONY_GAMMA -> end-to-end ST cross-check
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.bionz_x_model import CHROMA_IDENTITY, pack_grid_logical  # noqa: E402
from src.colorlab.lut_io import LookSlot, inspect_zvlook_bundle, pack_zvlook_bundle  # noqa: E402

OUT_PATH = ROOT / "out" / "09_cal14.bin"

TRUE_SONY_GAMMA = np.array(
    [
        15, 30, 47, 63, 80, 97, 113, 129, 145, 160, 174, 188,
        201, 214, 226, 239, 250, 262, 273, 285, 296, 307, 318, 329,
        340, 351, 361, 372, 383, 393, 403, 413, 431, 448, 464, 479,
        493, 506, 518, 531, 542, 554, 565, 577, 588, 599, 609, 620,
        640, 658, 675, 691, 706, 720, 734, 746, 758, 769, 779, 788,
        797, 806, 814, 821, 850, 877, 898, 914, 929, 942, 953, 961,
        972, 982, 989, 996, 1003, 1009, 1016, 1023, 1023, 1023, 1023, 1023,
        1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023,
    ],
    dtype=np.float64,
)


def build_true_sony_gamma_axis() -> np.ndarray:
    starts = (0, 32, 64, 128, 256, 512, 1024, 2048, 4096)
    widths = (32, 32, 64, 128, 256, 512, 1024, 2048, 4096)
    exps = (2, 2, 3, 4, 4, 4, 4, 3, 3)
    codes = [
        min(8191, s + (w >> e) * k) * 256
        for s, w, e in zip(starts, widths, exps)
        for k in range(1, (1 << e) + 1)
    ]
    return np.asarray(codes, dtype=np.float64) / (128.0 * 16383.0)


def build_full14_probe_bundle(out_path: Path = OUT_PATH) -> bytes:
    id_mat = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024]
    id_coef = [int(x) for x in CHROMA_IDENTITY.tolist()]
    base_g = [int(x) for x in TRUE_SONY_GAMMA.tolist()]
    zero_grid = [0] * 405

    # Slot 04: -0.5 EV curve computed on exact 9-segment Sony hardware gamma axis
    ax = build_true_sony_gamma_axis()
    ax_ext = np.r_[0.0, ax]
    g_ext = np.r_[0.0, TRUE_SONY_GAMMA]
    g_ev = np.clip(np.rint(np.interp(ax * (2.0 ** -0.5), ax_ext, g_ext)), 0, 1023).astype(int)
    g_ev = np.maximum.accumulate(g_ev).tolist()

    # Slot 13: Clean 3D linear grid ramp at full brightness (dY in [-16..+16], dCb/dCr in [-24..+24])
    ramp = np.zeros((405, 3), dtype=np.int32)
    for y in range(5):
        for cb in range(9):
            for cr in range(9):
                idx = y * 81 + cb * 9 + cr
                ramp[idx, 0] = (y - 2) * 8
                ramp[idx, 1] = (cb - 4) * 6
                ramp[idx, 2] = (cr - 4) * 6

    def c_mod(idx: int, val: int) -> list[int]:
        out = list(id_coef)
        out[idx] = val
        return out

    slots = [
        LookSlot("cal14_01_base", "P01 Base", id_mat, id_coef, base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_02_mat_rg", "P02 MatRG", [768, 256, 0, 0, 1024, 0, 0, 0, 1024], id_coef, base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_03_mat_neg", "P03 MatNeg", [1280, -256, 0, 0, 1280, -256, -256, 0, 1280], id_coef, base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_04_gam_ax", "P04 GamAxis", id_mat, id_coef, g_ev, zero_grid, grid_enabled=False),
        LookSlot("cal14_05_c0_sh0", "P05 C0 Sh0", id_mat, c_mod(0, id_coef[0] + 48), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_06_c1_sh1", "P06 C1 Sh1", id_mat, c_mod(1, id_coef[1] + 48), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_07_c2_sh2", "P07 C2 Sh2", id_mat, c_mod(2, id_coef[2] + 48), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_08_c3_sh3", "P08 C3 Sh3", id_mat, c_mod(3, id_coef[3] + 48), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_09_c4_g0", "P09 C4 G0", id_mat, c_mod(4, 112), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_10_c5_g1", "P10 C5 G1", id_mat, c_mod(5, 112), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_11_c6_g2", "P11 C6 G2", id_mat, c_mod(6, 112), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_12_c7_g3", "P12 C7 G3", id_mat, c_mod(7, 112), base_g, zero_grid, grid_enabled=False),
        LookSlot("cal14_13_grid", "P13 GridRmp", id_mat, id_coef, base_g, pack_grid_logical(ramp), grid_enabled=True),
        LookSlot("cal14_14_factst", "P14 FactST", [1241, -205, -12, 62, 1116, -154, 30, -251, 1245], id_coef, base_g, zero_grid, grid_enabled=False),
    ]

    blob = pack_zvlook_bundle(slots, version=1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)
    info = inspect_zvlook_bundle(blob)
    sha = hashlib.sha256(blob).hexdigest()
    print(f"[OK] Built {out_path} ({len(blob)} B, v{info['version']}, count={info['count']}, crc32={info['file_crc32']}, sha256={sha[:16]}...)")
    for s in info["slots"]:
        print(f"  [{s['index']:02d}] {s['name']:<12} grid={s['grid_enabled']}")
    return blob


if __name__ == "__main__":
    build_full14_probe_bundle()
