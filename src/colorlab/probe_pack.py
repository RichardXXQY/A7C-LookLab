"""9-slot empirical hardware probe bundle generator for Sony ILCE-7C FW 2.00 (MIT).

Generates a single ZVLOOK01 v1 bundle (/ZVC/a7c_probe9.bin) to empirically verify on real
hardware:
  Slot 1: Neutral hardware baseline (identity matrix + CHROMA_IDENTITY + STOCK_GAMMA96 + zero grid)
  Slot 2: Constant dY  = +16 across all 405 grid nodes (verifies dY bitfield & scale)
  Slot 3: Constant dCb = +16 across all 405 grid nodes (verifies dCb bitfield & sign)
  Slot 4: Constant dCr = +16 across all 405 grid nodes (verifies dCr bitfield & sign)
  Slot 5: Linear 3D ramp across (Y, Cb, Cr) indices (verifies 405-node permutation & companding)
  Slot 6: Chroma gain probe coef[4..7] = [96, 96, 96, 96] (+50% chroma gain)
  Slot 7: Chroma shear probe coef[0..3] = [-10, -86, -42, -86]
  Slot 8: Pure hardware monochrome (BT.601 luma matrix, coef=0, grid_enabled=0)
  Slot 9: -0.35 EV gentle highlight-rolloff neutral curve
"""

from __future__ import annotations

from pathlib import Path
import numpy as np

from .bionz_x_model import CHROMA_IDENTITY, GAMMA96_AXIS, STOCK_GAMMA96, pack_grid_logical
from .lut_io import LookSlot, pack_zvlook_bundle


def build_probe9_bundle(out_path: Path) -> bytes:
    id_mat = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024]
    id_coef = [int(x) for x in CHROMA_IDENTITY.tolist()]
    id_gamma = [int(x) for x in STOCK_GAMMA96.tolist()]
    zero_grid = [0] * 405

    def const_grid(dy: int, dcb: int, dcr: int) -> list[int]:
        arr = np.tile(np.array([dy, dcb, dcr], dtype=np.int32), (405, 1))
        return pack_grid_logical(arr)

    # Linear 3D ramp across logical (y: 0..4, cb: 0..8, cr: 0..8)
    ramp = np.zeros((405, 3), dtype=np.int32)
    for y in range(5):
        for cb in range(9):
            for cr in range(9):
                idx = y * 81 + cb * 9 + cr
                ramp[idx, 0] = int(round((y - 2) * 8))
                ramp[idx, 1] = int(round((cb - 4) * 4))
                ramp[idx, 2] = int(round((cr - 4) * 4))

    g_ev = np.clip(np.rint(np.interp(GAMMA96_AXIS * (2.0 ** -0.35), GAMMA96_AXIS, STOCK_GAMMA96)), 0, 1023).astype(int)
    g_ev = np.maximum.accumulate(g_ev).tolist()

    slots = [
        LookSlot("probe_01_neutral", "P1 Neutral ST", id_mat, id_coef, id_gamma, zero_grid, grid_enabled=False),
        LookSlot("probe_02_dy_p16", "P2 Grid dY+16", id_mat, id_coef, id_gamma, const_grid(16, 0, 0), grid_enabled=True),
        LookSlot("probe_03_dcb_p16", "P3 Grid dCb+16", id_mat, id_coef, id_gamma, const_grid(0, 16, 0), grid_enabled=True),
        LookSlot("probe_04_dcr_p16", "P4 Grid dCr+16", id_mat, id_coef, id_gamma, const_grid(0, 0, 16), grid_enabled=True),
        LookSlot("probe_05_ramp3d", "P5 Grid Ramp3D", id_mat, id_coef, id_gamma, pack_grid_logical(ramp), grid_enabled=True),
        LookSlot("probe_06_c_gain", "P6 Coef Gain+", id_mat, [-42, -86, -42, -86, 96, 96, 96, 96], id_gamma, zero_grid, grid_enabled=False),
        LookSlot("probe_07_c_shear", "P7 Coef Shear", id_mat, [-10, -86, -42, -86, 64, 64, 64, 64], id_gamma, zero_grid, grid_enabled=False),
        LookSlot("probe_08_mono", "P8 Pure Mono", [306, 601, 117] * 3, [0] * 8, id_gamma, zero_grid, grid_enabled=False),
        LookSlot("probe_09_ev_m035", "P9 EV -0.35", id_mat, id_coef, g_ev, zero_grid, grid_enabled=False),
    ]
    raw = pack_zvlook_bundle(slots, version=1)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(raw)
    return raw
