"""Clean-room MIT color science: sRGB/XYZ/CIELAB, CIEDE2000, and 18+ camera color spaces.

All transfer curves and D65/D50 gamut matrices follow published ITU/IEC/SMPTE/vendor specs.
"""

from __future__ import annotations

import math
import numpy as np

# ---------------------------------------------------------------------------
# sRGB <-> Linear <-> XYZ (D65) <-> CIELAB <-> CIEDE2000
# ---------------------------------------------------------------------------

M_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
M_XYZ_TO_SRGB = np.linalg.inv(M_SRGB_TO_XYZ)
D65_WHITE = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)

# Bradford chromatic adaptation D65 <-> D50 & ProPhoto RGB (ROMM RGB, D50)
M_BRADFORD = np.array(
    [
        [0.8951000, 0.2664000, -0.1614000],
        [-0.7502000, 1.7135000, 0.0367000],
        [0.0389000, -0.0685000, 1.0296000],
    ],
    dtype=np.float64,
)
D50_WHITE = np.array([0.96422, 1.00000, 0.82521], dtype=np.float64)


def _bradford_adapt(src_white: np.ndarray, dst_white: np.ndarray) -> np.ndarray:
    src_cone = M_BRADFORD @ src_white
    dst_cone = M_BRADFORD @ dst_white
    return np.linalg.inv(M_BRADFORD) @ np.diag(dst_cone / src_cone) @ M_BRADFORD


M_D65_TO_D50 = _bradford_adapt(D65_WHITE, D50_WHITE)
M_D50_TO_D65 = _bradford_adapt(D50_WHITE, D65_WHITE)

M_PROPHOTO_TO_XYZ_D50 = np.array(
    [
        [0.7976749, 0.1351917, 0.0313534],
        [0.2880402, 0.7118741, 0.0000857],
        [0.0000000, 0.0000000, 0.8252100],
    ],
    dtype=np.float64,
)
M_XYZ_D50_TO_PROPHOTO = np.linalg.inv(M_PROPHOTO_TO_XYZ_D50)

M_SRGB_LIN_TO_PROPHOTO_LIN = M_XYZ_D50_TO_PROPHOTO @ M_D65_TO_D50 @ M_SRGB_TO_XYZ
M_PROPHOTO_LIN_TO_SRGB_LIN = M_XYZ_TO_SRGB @ M_D50_TO_D65 @ M_PROPHOTO_TO_XYZ_D50


def srgb_to_linear(rgb: np.ndarray) -> np.ndarray:
    x = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(rgb: np.ndarray) -> np.ndarray:
    x = np.clip(np.asarray(rgb, dtype=np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 1e-12), 1.0 / 2.4) - 0.055)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    lin = srgb_to_linear(rgb)
    xyz = lin @ M_SRGB_TO_XYZ.T
    rel = xyz / D65_WHITE
    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0
    f = np.where(rel > eps, np.cbrt(np.maximum(rel, 0.0)), (kappa * rel + 16.0) / 116.0)
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def ciede2000(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """Vectorized CIE Delta E 2000 (Sharma, Wu, Dalal 2005)."""
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]

    C1 = np.sqrt(a1 * a1 + b1 * b1)
    C2 = np.sqrt(a2 * a2 + b2 * b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = C_bar**7
    G = 0.5 * (1.0 - np.sqrt(C_bar7 / (C_bar7 + 25.0**7)))

    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = np.sqrt(a1p * a1p + b1 * b1)
    C2p = np.sqrt(a2p * a2p + b2 * b2)

    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0

    dLp = L2 - L1
    dCp = C2p - C1p

    prod_C = C1p * C2p
    dh = h2p - h1p
    dhp = np.where(
        prod_C == 0.0,
        0.0,
        np.where(np.abs(dh) <= 180.0, dh, np.where(dh > 180.0, dh - 360.0, dh + 360.0)),
    )
    dHp = 2.0 * np.sqrt(np.maximum(prod_C, 0.0)) * np.sin(np.radians(0.5 * dhp))

    Lp_bar = 0.5 * (L1 + L2)
    Cp_bar = 0.5 * (C1p + C2p)

    h_sum = h1p + h2p
    hp_bar = np.where(
        prod_C == 0.0,
        h_sum,
        np.where(
            np.abs(dh) <= 180.0,
            0.5 * h_sum,
            np.where(h_sum < 360.0, 0.5 * (h_sum + 360.0), 0.5 * (h_sum - 360.0)),
        ),
    )

    T = (
        1.0
        - 0.17 * np.cos(np.radians(hp_bar - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * hp_bar))
        + 0.32 * np.cos(np.radians(3.0 * hp_bar + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * hp_bar - 63.0))
    )

    d_theta = 30.0 * np.exp(-(((hp_bar - 275.0) / 25.0) ** 2))
    Cp_bar7 = Cp_bar**7
    RC = 2.0 * np.sqrt(Cp_bar7 / (Cp_bar7 + 25.0**7))

    Lp_50_sq = (Lp_bar - 50.0) ** 2
    SL = 1.0 + (0.015 * Lp_50_sq) / np.sqrt(20.0 + Lp_50_sq)
    SC = 1.0 + 0.045 * Cp_bar
    SH = 1.0 + 0.015 * Cp_bar * T
    RT = -np.sin(np.radians(2.0 * d_theta)) * RC

    tL = dLp / SL
    tC = dCp / SC
    tH = dHp / SH
    return np.sqrt(np.maximum(tL * tL + tC * tC + tH * tH + RT * tC * tH, 0.0))


def delta_e2000_srgb(rgb1: np.ndarray, rgb2: np.ndarray) -> np.ndarray:
    return ciede2000(srgb_to_lab(rgb1), srgb_to_lab(rgb2))


# ---------------------------------------------------------------------------
# Multi-Space Gamut Matrices (all D65) & Transfer Functions
# ---------------------------------------------------------------------------

def _primaries_to_xyz_matrix(rx: float, ry: float, gx: float, gy: float, bx: float, by: float) -> np.ndarray:
    M = np.array(
        [
            [rx / ry, gx / gy, bx / by],
            [1.0, 1.0, 1.0],
            [(1.0 - rx - ry) / ry, (1.0 - gx - gy) / gy, (1.0 - bx - by) / by],
        ],
        dtype=np.float64,
    )
    S = np.linalg.solve(M, D65_WHITE)
    return M * S[None, :]


GAMUTS_TO_XYZ = {
    "srgb": M_SRGB_TO_XYZ,
    "p3": _primaries_to_xyz_matrix(0.680, 0.320, 0.265, 0.690, 0.150, 0.060),
    "adobe": _primaries_to_xyz_matrix(0.640, 0.330, 0.210, 0.710, 0.150, 0.060),
    "rec2020": _primaries_to_xyz_matrix(0.708, 0.292, 0.170, 0.797, 0.131, 0.046),
    "sgamut3": _primaries_to_xyz_matrix(0.730, 0.280, 0.140, 0.855, 0.100, -0.050),
    "sgamut3-cine": _primaries_to_xyz_matrix(0.766, 0.275, 0.225, 0.800, 0.089, -0.087),
    "fgamut": _primaries_to_xyz_matrix(0.708, 0.292, 0.170, 0.797, 0.131, 0.046),
    "vgamut": _primaries_to_xyz_matrix(0.730, 0.280, 0.165, 0.840, 0.100, -0.030),
    "cgamut": _primaries_to_xyz_matrix(0.740, 0.270, 0.170, 1.140, 0.080, -0.100),
    "awg3": _primaries_to_xyz_matrix(0.684, 0.313, 0.221, 0.848, 0.0861, -0.102),
    "awg4": _primaries_to_xyz_matrix(0.7347, 0.2653, 0.1424, 0.8576, 0.0991, -0.0308),
}


def _oetf_rec709(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x < 0.018, 4.5 * x, 1.099 * np.power(np.maximum(x, 1e-12), 0.45) - 0.099)


def _eotf_rec709(v: np.ndarray) -> np.ndarray:
    v = np.maximum(v, 0.0)
    return np.where(v < 0.081, v / 4.5, np.power((v + 0.099) / 1.099, 1.0 / 0.45))


def _oetf_slog3(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(
        x >= 0.01125,
        (420.0 + np.log10((x + 0.01) / (0.18 + 0.01)) * 261.5) / 1023.0,
        (x * (171.2102946929 - 95.0) / 0.01125 + 95.0) / 1023.0,
    )


def _eotf_slog3(v: np.ndarray) -> np.ndarray:
    code = v * 1023.0
    return np.where(
        code >= 171.2102946929,
        np.power(10.0, (code - 420.0) / 261.5) * (0.18 + 0.01) - 0.01,
        (code - 95.0) * 0.01125 / (171.2102946929 - 95.0),
    )


def _oetf_slog2(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0) / 0.9
    return np.where(
        x >= 0.0,
        (0.432699 * np.log10(155.0 * x / 219.0 + 0.037584) + 0.616596) + 0.03,
        0.03,
    )


def _eotf_slog2(v: np.ndarray) -> np.ndarray:
    return np.maximum(0.0, (np.power(10.0, (v - 0.646596) / 0.432699) - 0.037584) * 219.0 / 155.0 * 0.9)


def _oetf_flog(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x >= 0.00089, 0.344676 * np.log10(0.555556 * x + 0.009468) + 0.790453, 8.735631 * x + 0.092864)


def _eotf_flog(v: np.ndarray) -> np.ndarray:
    return np.where(v >= 0.100537775223865, (np.power(10.0, (v - 0.790453) / 0.344676) - 0.009468) / 0.555556, (v - 0.092864) / 8.735631)


def _oetf_flog2(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x >= 0.000889, 0.245281 * np.log10(5.555556 * x + 0.064829) + 0.384316, 8.799461 * x + 0.092864)


def _eotf_flog2(v: np.ndarray) -> np.ndarray:
    return np.where(v >= 0.100686685370811, (np.power(10.0, (v - 0.384316) / 0.245281) - 0.064829) / 5.555556, (v - 0.092864) / 8.799461)


def _oetf_vlog(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x >= 0.01, 0.241514 * np.log10(x + 0.00873) + 0.598206, 5.6 * x + 0.125)


def _eotf_vlog(v: np.ndarray) -> np.ndarray:
    return np.where(v >= 0.181, np.power(10.0, (v - 0.598206) / 0.241514) - 0.00873, (v - 0.125) / 5.6)


def _oetf_clog3(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x >= 0.014, 0.36726845 * np.log10(x * 14.98325 + 1.0) + 0.12783901, 1.9754798 * x + 0.12512219)


def _eotf_clog3(v: np.ndarray) -> np.ndarray:
    return np.where(v >= 0.15277891, (np.power(10.0, (v - 0.12783901) / 0.36726845) - 1.0) / 14.98325, (v - 0.12512219) / 1.9754798)


def _oetf_nlog(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x < 0.328, 650.0 / 1023.0 * np.power(x + 0.0075, 1.0 / 3.0), (150.0 * np.log(x) + 619.0) / 1023.0)


def _eotf_nlog(v: np.ndarray) -> np.ndarray:
    return np.where(v < 452.0 / 1023.0, np.power(np.maximum(v * 1023.0 / 650.0, 0.0), 3.0) - 0.0075, np.exp((v * 1023.0 - 619.0) / 150.0))


def _oetf_logc3(x: np.ndarray) -> np.ndarray:
    x = np.maximum(x, 0.0)
    return np.where(x > 0.010591, 0.247190 * np.log10(5.555556 * x + 0.052272) + 0.385537, 5.367655 * x + 0.092809)


def _eotf_logc3(v: np.ndarray) -> np.ndarray:
    return np.where(v > 0.1496582, (np.power(10.0, (v - 0.385537) / 0.247190) - 0.052272) / 5.555556, (v - 0.092809) / 5.367655)


# ARRI LogC4 Specification (ALEXA 35 / REVEAL Color Science)
_LOGC4_A = (2.0**18 - 16.0) / 117.45
_LOGC4_B = (1023.0 - 95.0) / 1023.0
_LOGC4_C = 95.0 / 1023.0
_LOGC4_S = (7.0 * math.log(2.0) * (2.0 ** (7.0 - 14.0 * _LOGC4_C / _LOGC4_B))) / (_LOGC4_A * _LOGC4_B)
_LOGC4_T = (2.0 ** (14.0 * (-_LOGC4_C / _LOGC4_B) + 6.0) - 64.0) / _LOGC4_A


def _oetf_logc4(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    return np.where(
        x >= _LOGC4_T,
        (np.log2(np.maximum(_LOGC4_A * x + 64.0, 1e-12)) - 6.0) / 14.0 * _LOGC4_B + _LOGC4_C,
        (x - _LOGC4_T) / _LOGC4_S,
    )


def _eotf_logc4(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float64)
    return np.where(
        v >= 0.0,
        (np.power(2.0, 14.0 * (v - _LOGC4_C) / _LOGC4_B + 6.0) - 64.0) / _LOGC4_A,
        v * _LOGC4_S + _LOGC4_T,
    )


# Space registry: name -> (gamut_key, encode_fn, decode_fn)
COLOR_SPACES: dict[str, tuple[str, object, object]] = {
    "srgb": ("srgb", linear_to_srgb, srgb_to_linear),
    "rec709": ("srgb", _oetf_rec709, _eotf_rec709),
    "gamma22": ("srgb", lambda x: np.power(np.clip(x, 0.0, 1.0), 1.0 / 2.2), lambda v: np.power(np.clip(v, 0.0, 1.0), 2.2)),
    "gamma24": ("srgb", lambda x: np.power(np.clip(x, 0.0, 1.0), 1.0 / 2.4), lambda v: np.power(np.clip(v, 0.0, 1.0), 2.4)),
    "linear-srgb": ("srgb", lambda x: np.clip(x, 0.0, 1.0), lambda v: np.clip(v, 0.0, 1.0)),
    "display-p3": ("p3", linear_to_srgb, srgb_to_linear),
    "adobe-rgb": ("adobe", lambda x: np.power(np.clip(x, 0.0, 1.0), 1.0 / 2.19921875), lambda v: np.power(np.clip(v, 0.0, 1.0), 2.19921875)),
    "rec2020": ("rec2020", _oetf_rec709, _eotf_rec709),
    "slog3-sgamut3-cine": ("sgamut3-cine", _oetf_slog3, _eotf_slog3),
    "slog3-sgamut3": ("sgamut3", _oetf_slog3, _eotf_slog3),
    "slog2-sgamut": ("sgamut3", _oetf_slog2, _eotf_slog2),
    "flog": ("fgamut", _oetf_flog, _eotf_flog),
    "flog2": ("fgamut", _oetf_flog2, _eotf_flog2),
    "vlog": ("vgamut", _oetf_vlog, _eotf_vlog),
    "clog3": ("cgamut", _oetf_clog3, _eotf_clog3),
    "nlog": ("rec2020", _oetf_nlog, _eotf_nlog),
    "logc3": ("awg3", _oetf_logc3, _eotf_logc3),
    "logc4": ("awg4", _oetf_logc4, _eotf_logc4),
    "linear-awg3": ("awg3", lambda x: np.maximum(x, 0.0), lambda v: np.maximum(v, 0.0)),
    "linear-awg4": ("awg4", lambda x: np.maximum(x, 0.0), lambda v: np.maximum(v, 0.0)),
}


def convert_space(rgb: np.ndarray, src_space: str, dst_space: str) -> np.ndarray:
    """Convert encoded RGB values from src_space to dst_space (D65)."""
    if src_space == dst_space:
        return np.asarray(rgb, dtype=np.float64)
    src_g, _, dec = COLOR_SPACES[src_space]
    dst_g, enc, _ = COLOR_SPACES[dst_space]
    lin = dec(np.asarray(rgb, dtype=np.float64))
    if src_g != dst_g:
        M = np.linalg.solve(GAMUTS_TO_XYZ[dst_g], GAMUTS_TO_XYZ[src_g])
        lin = lin @ M.T
    return np.clip(enc(np.maximum(lin, 0.0)), 0.0, 1.0)
