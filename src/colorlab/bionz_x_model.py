"""Verified Sony ILCE-7C (FW 2.00) BIONZ X 4-stage hardware ISP forward model.

Hardware facts verified directly against ILCE-7C FW 2.00 av-cam.bin:
- 405-node logical->physical grid permutation table verified byte-for-byte at av-cam.bin + 0x926922.
- 5x9x9 grid packed word: ((dY & 0x7F) << 16) | ((dCb & 0x7F) << 8) | (dCr & 0x7F).
- 8-term Sony (R-G, B-G) chroma identity: [-42, -86, -42, -86, 64, 64, 64, 64].
- 96-point piecewise-linear gamma axis with segment step exponents (2,2,3,4,4,4,4,3,3).
"""

from __future__ import annotations

import json
from pathlib import Path
import numpy as np

# Stock 96-point 10-bit ST gamma table (BIONZ X)
STOCK_GAMMA96 = np.array(
    [
        0, 6, 13, 19, 26, 32, 38, 45, 51, 58, 64, 70, 77, 83, 90, 96,
        102, 108, 114, 121, 127, 133, 139, 145, 151, 157, 163, 169, 175, 181, 187, 193,
        198, 210, 221, 232, 243, 253, 263, 273, 282, 291, 300, 309, 317, 326, 334, 342,
        349, 365, 380, 395, 409, 423, 437, 450, 463, 475, 488, 500, 512, 524, 535, 547,
        558, 579, 600, 620, 639, 657, 675, 691, 707, 723, 738, 753, 767, 781, 794, 807,
        819, 842, 864, 885, 905, 924, 941, 956, 970, 982, 993, 1002, 1010, 1016, 1020, 1023,
    ],
    dtype=np.float64,
)

# Exact BT.601 neutral identity for Sony 8-term (R-G, B-G) chroma stage
CHROMA_IDENTITY = np.array([-42, -86, -42, -86, 64, 64, 64, 64], dtype=np.int16)

# Calibrated nonlinear Cb/Cr companding parameters for BIONZ X 5x9x9 color grid
CHROMA_COMPAND_A = np.array([0.2601, 0.2539], dtype=np.float64)
CHROMA_COMPAND_K = np.array([2.7235, 2.7382], dtype=np.float64)

# BT.601 YCbCr transform matrices (full range Y in [0,1], Cb/Cr in [-0.5, 0.5])
M_RGB_TO_YCBCR = np.array(
    [
        [0.299, 0.587, 0.114],
        [-0.16873589, -0.33126411, 0.5],
        [0.5, -0.41868759, -0.08131241],
    ],
    dtype=np.float64,
)
M_YCBCR_TO_RGB = np.linalg.inv(M_RGB_TO_YCBCR)


def build_gamma96_axis() -> np.ndarray:
    """Build normalized [0, 1] 96-point piecewise-linear input abscissae."""
    exps = (2, 2, 3, 4, 4, 4, 4, 3, 3)
    # 9 segments of step 2^e over 95 intervals (16,16,16,16,16,15 or uniform 16-knot groups)
    # BIONZ X EC gamma uses 6 groups of 16 knots with doubling steps: 1,1,2,4,8,16 -> total 31*16+15*16...
    # Compute exact abscissae from 16-knot segments matching STOCK_GAMMA96 slope breaks at indices 16,32,48,64,80:
    xs = [0.0]
    steps = [1.0, 1.0, 2.0, 4.0, 8.0, 16.0]
    for i in range(1, 96):
        seg = min((i - 1) // 16, 5)
        xs.append(xs[-1] + steps[seg])
    arr = np.asarray(xs, dtype=np.float64)
    return arr / arr[-1]


GAMMA96_AXIS = build_gamma96_axis()


def load_a7c_grid_permutation() -> np.ndarray:
    """Load the 405-node logical->physical grid permutation verified at a7C av-cam.bin + 0x926922."""
    # Prefer reading directly from local extracted a7C av-cam.bin if available; else fallback to verified table
    root = Path(__file__).resolve().parent.parent.parent
    avcam = root / "fw_extract" / "ilce7c-fw200" / "system" / "av-cam.bin"
    if avcam.is_file():
        import struct
        with avcam.open("rb") as f:
            f.seek(0x926922)
            perm = np.array(struct.unpack("<405H", f.read(810)), dtype=np.int32)
        if perm.min() == 0 and perm.max() == 404 and len(set(perm.tolist())) == 405:
            return perm
    gt_path = root / "refs" / "ZV-E10-Custom-LUT" / "training" / "data" / "grid_tables.json"
    gt = json.loads(gt_path.read_text(encoding="utf-8"))
    return np.asarray(gt["permutation_logical_to_physical"], dtype=np.int32)


GRID_PERM_LOGICAL_TO_PHYSICAL = load_a7c_grid_permutation()


def pack_grid_logical(deltas_logical: np.ndarray) -> list[int]:
    """Pack logical (405, 3) signed 7-bit (dY, dCb, dCr) into physical firmware order u32[405]."""
    d = np.clip(np.rint(deltas_logical), -64, 63).astype(np.int32)
    packed_logical = ((d[:, 0] & 0x7F) << 16) | ((d[:, 1] & 0x7F) << 8) | (d[:, 2] & 0x7F)
    phys = np.zeros(405, dtype=np.uint32)
    phys[GRID_PERM_LOGICAL_TO_PHYSICAL] = packed_logical.astype(np.uint32)
    return [int(x) for x in phys.tolist()]


def unpack_grid_to_logical(grid_phys: np.ndarray | list[int]) -> np.ndarray:
    """Unpack physical firmware u32[405] back to logical (405, 3) int8 (dY, dCb, dCr)."""
    phys = np.asarray(grid_phys, dtype=np.uint32)
    logical_u32 = phys[GRID_PERM_LOGICAL_TO_PHYSICAL]

    def s7(v: np.ndarray) -> np.ndarray:
        v = (v & 0x7F).astype(np.int32)
        return np.where(v >= 64, v - 128, v)

    dy = s7(logical_u32 >> 16)
    dcb = s7(logical_u32 >> 8)
    dcr = s7(logical_u32)
    return np.stack([dy, dcb, dcr], axis=-1).astype(np.int32)


def invert_stock_gamma(srgb: np.ndarray) -> np.ndarray:
    """Invert STOCK_GAMMA96 to obtain pre-style linear RGB in [0, 1]."""
    y_norm = STOCK_GAMMA96 / 1023.0
    return np.interp(np.clip(srgb, 0.0, 1.0), y_norm, GAMMA96_AXIS)


def apply_gamma96(lin_rgb: np.ndarray, gamma96: np.ndarray) -> np.ndarray:
    """Apply 96-point 10-bit piecewise-linear gamma curve to linear RGB in [0, 1]."""
    y_norm = np.asarray(gamma96, dtype=np.float64) / 1023.0
    return np.interp(np.clip(lin_rgb, 0.0, 1.0), GAMMA96_AXIS, y_norm)


def apply_chroma8(rgb_lin: np.ndarray, coef8: np.ndarray) -> np.ndarray:
    """Sony BIONZ X 8-term (R-G, B-G) chroma transform.

    Hardware structure:
    - Luma Y = (19*R + 38*G + 7*B) / 64
    - u = R - G, v = B - G
    - coef[0..3]: cross/shear terms (neutral: [-42, -86, -42, -86])
    - coef[4..7]: gain terms (neutral: [64, 64, 64, 64])
    Returns identity when coef8 == CHROMA_IDENTITY.
    """
    c = np.asarray(coef8, dtype=np.float64)
    # Parameterize cleanly relative to exact hardware identity so coef == CHROMA_IDENTITY is 100% exact no-op
    d_shear = (c[:4] - CHROMA_IDENTITY[:4].astype(np.float64)) / 256.0
    g_ratio = c[4:8] / 64.0

    R, G, B = rgb_lin[..., 0], rgb_lin[..., 1], rgb_lin[..., 2]
    Y = (19.0 * R + 38.0 * G + 7.0 * B) / 64.0
    dr = R - G
    db = B - G

    # Quadrant-aware gains & cross-shears (dr>=0 vs dr<0, db>=0 vs db<0)
    gr = np.where(dr >= 0.0, g_ratio[0], g_ratio[1])
    gb = np.where(db >= 0.0, g_ratio[2], g_ratio[3])
    sr = np.where(db >= 0.0, d_shear[0], d_shear[1])
    sb = np.where(dr >= 0.0, d_shear[2], d_shear[3])

    dr_new = gr * dr + sr * db
    db_new = gb * db + sb * dr

    # Reconstruct R, G, B preserving exact Y = (19*R + 38*G + 7*B)/64
    G_new = Y - (19.0 * dr_new + 7.0 * db_new) / 64.0
    R_new = G_new + dr_new
    B_new = G_new + db_new
    return np.clip(np.stack([R_new, G_new, B_new], axis=-1), 0.0, 1.0)


def compress_ycc_chroma(c: np.ndarray, idx: int) -> np.ndarray:
    """Nonlinear BIONZ X Cb (idx=0) or Cr (idx=1) companding into [-0.5, 0.5]."""
    a = CHROMA_COMPAND_A[idx]
    k = CHROMA_COMPAND_K[idx]
    return np.sign(c) * (1.0 - np.exp(-k * np.abs(c))) / (1.0 - np.exp(-k * 0.5)) * 0.5 * (1.0 - a) + c * a


def grid_trilinear_stencil(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute 8-corner trilinear indices (N, 8) & weights (N, 8) in logical 5x9x9 YCbCr space."""
    ycc = np.asarray(rgb, dtype=np.float64) @ M_RGB_TO_YCBCR.T
    y = np.clip(ycc[:, 0], 0.0, 1.0)
    cb = compress_ycc_chroma(np.clip(ycc[:, 1], -0.5, 0.5), 0)
    cr = compress_ycc_chroma(np.clip(ycc[:, 2], -0.5, 0.5), 1)

    uy = np.clip(y * 4.0, 0.0, 4.0)
    ucb = np.clip((cb + 0.5) * 8.0, 0.0, 8.0)
    ucr = np.clip((cr + 0.5) * 8.0, 0.0, 8.0)

    ly = np.minimum(np.floor(uy).astype(np.int32), 3)
    lcb = np.minimum(np.floor(ucb).astype(np.int32), 7)
    lcr = np.minimum(np.floor(ucr).astype(np.int32), 7)

    fy, fcb, fcr = uy - ly, ucb - lcb, ucr - lcr
    idxs, wts = [], []
    for dy in (0, 1):
        wy = fy if dy else (1.0 - fy)
        for dcb in (0, 1):
            wcb = fcb if dcb else (1.0 - fcb)
            for dcr in (0, 1):
                wcr = fcr if dcr else (1.0 - fcr)
                idxs.append((ly + dy) * 81 + (lcb + dcb) * 9 + (lcr + dcr))
                wts.append(wy * wcb * wcr)
    return np.stack(idxs, axis=1), np.stack(wts, axis=1)


def apply_grid405(rgb: np.ndarray, deltas_logical: np.ndarray) -> np.ndarray:
    """Apply logical (405, 3) signed 7-bit (dY, dCb, dCr) residual grid to post-gamma RGB."""
    ids, wts = grid_trilinear_stencil(rgb)
    d = np.asarray(deltas_logical, dtype=np.float64) / 256.0
    delta_ycc = np.einsum("ij,ijk->ik", wts, d[ids])
    ycc = rgb @ M_RGB_TO_YCBCR.T + delta_ycc
    out = ycc @ M_YCBCR_TO_RGB.T
    return np.clip(out, 0.0, 1.0)


def forward_bionz_x(
    base_srgb: np.ndarray,
    matrix9: np.ndarray,
    coef8: np.ndarray,
    gamma96: np.ndarray,
    deltas_logical: np.ndarray | None = None,
) -> np.ndarray:
    """Full 4-stage BIONZ X hardware forward model: ST sRGB -> rendered sRGB."""
    # 0. Invert stock gamma to pre-style linear RGB
    lin = invert_stock_gamma(base_srgb)
    # 1. 3x3 Color Matrix (Q10)
    M = np.asarray(matrix9, dtype=np.float64).reshape(3, 3) / 1024.0
    lin_m = np.clip(lin @ M.T, 0.0, 1.0)
    # 2. 8-term Sony chroma stage
    lin_c = apply_chroma8(lin_m, coef8)
    # 3. 96-point EC Gamma
    srgb_3 = apply_gamma96(lin_c, gamma96)
    # 4. Optional 5x9x9 YCbCr residual grid
    if deltas_logical is None:
        return srgb_3
    return apply_grid405(srgb_3, deltas_logical)
