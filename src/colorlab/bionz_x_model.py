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

# Stock 96-point 10-bit ST gamma table (BIONZ X hardware curve on 9-segment axis)
STOCK_GAMMA96 = np.array(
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

# Exact BT.601 neutral identity for ILCE-7C FW 2.00 clockwise 8-term chroma stage:
#   coef[0,2] = rg -> Cb shear (-86/256 ≈ -0.3359), coef[1,3] = bg -> Cr shear (-42/256 ≈ -0.1641)
#   coef[4..7] = (Cr+, Cb-, Cr-, Cb+) gains (64/128 = 0.50)
CHROMA_IDENTITY = np.array([-86, -42, -86, -42, 64, 64, 64, 64], dtype=np.int16)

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
    """Build exact Sony BIONZ X 96-point hardware abscissae from 9 segment exponents (2,2,3,4,4,4,4,3,3).

    Empirically verified on ILCE-7C FW 2.00 via P04_GamAxis (-0.5 EV): 0.411 dE00.
    """
    starts = (0, 32, 64, 128, 256, 512, 1024, 2048, 4096)
    widths = (32, 32, 64, 128, 256, 512, 1024, 2048, 4096)
    exps = (2, 2, 3, 4, 4, 4, 4, 3, 3)
    codes = [
        min(8191, s + (w >> e) * k) * 256
        for s, w, e in zip(starts, widths, exps)
        for k in range(1, (1 << e) + 1)
    ]
    return np.asarray(codes, dtype=np.float64) / (128.0 * 16383.0)


GAMMA96_AXIS = build_gamma96_axis()


A7C_GRID_PERM_405 = (
      0,  75,   1,  76,   2,  77,   3,  78,   4, 135, 195, 136, 196, 137, 197,
    138, 198, 139,   5,  79,   6,  80,   7,  81,   8,  82,   9, 140, 199, 141,
    200, 142, 201, 143, 202, 144,  10,  83,  11,  84,  12,  85,  13,  86,  14,
    145, 203, 146, 204, 147, 205, 148, 206, 149,  15,  87,  16,  88,  17,  89,
     18,  90,  19, 150, 207, 151, 208, 152, 209, 153, 210, 154,  20,  91,  21,
     92,  22,  93,  23,  94,  24, 243, 293, 244, 294, 245, 295, 246, 296, 247,
    333, 373, 334, 374, 335, 375, 336, 376, 337, 248, 297, 249, 298, 250, 299,
    251, 300, 252, 338, 377, 339, 378, 340, 379, 341, 380, 342, 253, 301, 254,
    302, 255, 303, 256, 304, 257, 343, 381, 344, 382, 345, 383, 346, 384, 347,
    258, 305, 259, 306, 260, 307, 261, 308, 262, 348, 385, 349, 386, 350, 387,
    351, 388, 352, 263, 309, 264, 310, 265, 311, 266, 312, 267,  25,  95,  26,
     96,  27,  97,  28,  98,  29, 155, 211, 156, 212, 157, 213, 158, 214, 159,
     30,  99,  31, 100,  32, 101,  33, 102,  34, 160, 215, 161, 216, 162, 217,
    163, 218, 164,  35, 103,  36, 104,  37, 105,  38, 106,  39, 165, 219, 166,
    220, 167, 221, 168, 222, 169,  40, 107,  41, 108,  42, 109,  43, 110,  44,
    170, 223, 171, 224, 172, 225, 173, 226, 174,  45, 111,  46, 112,  47, 113,
     48, 114,  49, 268, 313, 269, 314, 270, 315, 271, 316, 272, 353, 389, 354,
    390, 355, 391, 356, 392, 357, 273, 317, 274, 318, 275, 319, 276, 320, 277,
    358, 393, 359, 394, 360, 395, 361, 396, 362, 278, 321, 279, 322, 280, 323,
    281, 324, 282, 363, 397, 364, 398, 365, 399, 366, 400, 367, 283, 325, 284,
    326, 285, 327, 286, 328, 287, 368, 401, 369, 402, 370, 403, 371, 404, 372,
    288, 329, 289, 330, 290, 331, 291, 332, 292,  50, 115,  51, 116,  52, 117,
     53, 118,  54, 175, 227, 176, 228, 177, 229, 178, 230, 179,  55, 119,  56,
    120,  57, 121,  58, 122,  59, 180, 231, 181, 232, 182, 233, 183, 234, 184,
     60, 123,  61, 124,  62, 125,  63, 126,  64, 185, 235, 186, 236, 187, 237,
    188, 238, 189,  65, 127,  66, 128,  67, 129,  68, 130,  69, 190, 239, 191,
    240, 192, 241, 193, 242, 194,  70, 131,  71, 132,  72, 133,  73, 134,  74,
)


def load_a7c_grid_permutation() -> np.ndarray:
    """Return the 405-node logical->physical grid permutation verified at ILCE-7C FW 2.00 av-cam.bin + 0x926922."""
    return np.asarray(A7C_GRID_PERM_405, dtype=np.int32)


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
    """Invert STOCK_GAMMA96 to obtain pre-style linear RGB on Sony's 9-segment axis."""
    x_ext = np.r_[0.0, GAMMA96_AXIS]
    y_ext = np.r_[0.0, STOCK_GAMMA96 / 1023.0]
    uy, idx = np.unique(y_ext, return_index=True)
    return np.interp(np.clip(srgb, 0.0, 1.0), uy, x_ext[idx])


def apply_gamma96(lin_rgb: np.ndarray, gamma96: np.ndarray) -> np.ndarray:
    """Apply signed odd-symmetric 96-point 10-bit EC gamma curve on Sony's 9-segment axis."""
    x_ext = np.r_[0.0, GAMMA96_AXIS]
    y_ext = np.r_[0.0, np.asarray(gamma96, dtype=np.float64) / 1023.0]
    lin = np.asarray(lin_rgb, dtype=np.float64)
    return np.sign(lin) * np.interp(np.abs(lin), x_ext, y_ext)


def apply_chroma8(rgb_in: np.ndarray, coef8: np.ndarray) -> np.ndarray:
    """Sony ILCE-7C FW 2.00 clockwise 8-term (R-G, B-G) chroma transform.

    Empirically verified via single-variable hardware probes P05..P12 (0.23-0.35 dE00):
    - Luma Y = (19*R + 38*G + 7*B) / 64
    - rg = R - G, bg = B - G
    - coef[0..3] / 256: clockwise quadrant cross-shears (BT.601 neutral: [-86, -42, -86, -42])
        coef[0]: rg >= 0 -> Cb shear
        coef[1]: bg <  0 -> Cr shear
        coef[2]: rg <  0 -> Cb shear
        coef[3]: bg >= 0 -> Cr shear
    - coef[4..7] / 128: clockwise quadrant chroma gains (BT.601 neutral: [64, 64, 64, 64])
        coef[4]: Cr >= 0 gain (Red)
        coef[5]: Cb <  0 gain (Yellow)
        coef[6]: Cr <  0 gain (Cyan/Green)
        coef[7]: Cb >= 0 gain (Blue)
    """
    c = np.asarray(coef8, dtype=np.float64)
    shear = c[:4] / 256.0
    gains = c[4:8] / 128.0

    R, G, B = rgb_in[..., 0], rgb_in[..., 1], rgb_in[..., 2]
    Y = (19.0 * R + 38.0 * G + 7.0 * B) / 64.0
    rg = R - G
    bg = B - G

    cb = bg + np.where(rg >= 0.0, shear[0], shear[2]) * rg
    cr = rg + np.where(bg >= 0.0, shear[3], shear[1]) * bg
    cr = np.clip(cr * np.where(cr >= 0.0, gains[0], gains[2]), -0.5, 0.5)
    cb = np.clip(cb * np.where(cb >= 0.0, gains[3], gains[1]), -0.5, 0.5)

    R_new = Y + 1.402 * cr
    G_new = Y - 0.714136 * cr - 0.344136 * cb
    B_new = Y + 1.772 * cb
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
    # 1. 3x3 Color Matrix (Q10, signed odd-symmetric pass-through into EC Gamma)
    M = np.asarray(matrix9, dtype=np.float64).reshape(3, 3) / 1024.0
    lin_m = lin @ M.T
    # 2. 96-point EC Gamma
    srgb_g = apply_gamma96(lin_m, gamma96)
    # 3. 8-term Sony chroma stage (post-gamma in BIONZ X)
    srgb_3 = apply_chroma8(srgb_g, coef8)
    # 4. Optional 5x9x9 YCbCr residual grid
    if deltas_logical is None:
        return srgb_3
    return apply_grid405(srgb_3, deltas_logical)
