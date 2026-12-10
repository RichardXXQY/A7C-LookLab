"""Empirically calibrated Sony ILCE-7C FW 2.00 4-stage BIONZ X fitter (MIT).

Uses the measured hardware model in docs/a7c_fw200_calibration.json (0.53-0.58 dE00
verified across matrix9, coef8, gamma96, and 5x9x9 YCbCr residual grid) to fit
external .cube LUTs and Adobe .dcp profiles natively for ILCE-7C FW 2.00.

Supports two input domains:
  - "display":   target maps display-referred ST_sRGB -> Target_sRGB
                 (best for sRGB/Rec.709 creative LUTs and LookOnly tables).
  - "pre-gamma": target receives ILCE-7C's measured post-matrix, pre-gamma
                 scene-linear RGB (lin_pre_gamma) BEFORE Sony's S-curve,
                 avoiding double-applied contrast/saturation on RAW .dcp
                 profiles and scene-referred Log->Display LUTs (e.g. Phocus X2D).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import struct
from pathlib import Path
from typing import Callable

import numpy as np
from scipy.optimize import least_squares

from .bionz_x_model import (
    GAMMA96_AXIS,
    M_RGB_TO_YCBCR,
    M_YCBCR_TO_RGB,
    apply_chroma8,
    apply_gamma96,
    pack_grid_logical,
)
from .color_math import (
    COLOR_SPACES,
    GAMUTS_TO_XYZ,
    ciede2000,
    linear_to_srgb,
    srgb_to_lab,
    srgb_to_linear,
)
from .lut_io import (
    CubeLUT,
    LookSlot,
    _apply_adobe_tone_curve,
    _hsv_to_rgb,
    _rgb_to_hsv,
    eval_cube_in_srgb,
    eval_dcp_in_srgb,
    load_cube,
    read_dcp_tags,
)
from .color_math import M_PROPHOTO_LIN_TO_SRGB_LIN, M_SRGB_LIN_TO_PROPHOTO_LIN


DEFAULT_CALIB_PATH = Path(__file__).resolve().parent.parent.parent / "docs" / "a7c_fw200_calibration.json"

KEY_CHECK_PATCHES: dict[str, list[float]] = {
    "black10": [0.10, 0.10, 0.10],
    "gray50": [0.50, 0.50, 0.50],
    "white85": [0.85, 0.85, 0.85],
    "skin": [0.76, 0.57, 0.48],
    "foliage": [0.34, 0.43, 0.26],
    "sky": [0.38, 0.54, 0.72],
    "red": [0.75, 0.22, 0.20],
    "orange": [0.84, 0.49, 0.18],
    "yellow": [0.88, 0.78, 0.22],
}


@dataclass
class SafetyAudit:
    status: str  # "PASS", "WARN", "FAIL"
    warnings: list[str]
    mat_min: int
    mat_max: int
    coef_gain_asym: float
    grid_max_abs: int
    near_neutral_grid_max: int
    scene_clip_lo_pct: float


@dataclass
class CalibratedFitResult:
    slot: LookSlot
    grid_logical: np.ndarray
    train_de00_mean: float
    val_de00_mean: float
    val_de00_p95: float
    val_de00_max: float
    gray_max_chroma: float
    gray50_luma_in: float
    gray50_luma_target: float
    gray50_luma_pred: float
    effective_ev_shift: float
    monochrome: bool
    patch_preview: dict[str, dict[str, object]]
    safety: SafetyAudit | None = None


def load_a7c_calibration(path: Path | str = DEFAULT_CALIB_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _invert_gamma_mono(y_srgb: np.ndarray, gamma96: np.ndarray) -> np.ndarray:
    x_ext = np.r_[0.0, GAMMA96_AXIS]
    y_ext = np.r_[0.0, np.asarray(gamma96, dtype=np.float64) / 1023.0]
    uniq_y, idx = np.unique(y_ext, return_index=True)
    return np.interp(np.clip(y_srgb, 0.0, 1.0), uniq_y, x_ext[idx])


def invert_a7c_st(st_rgb: np.ndarray, calib: dict) -> tuple[np.ndarray, np.ndarray]:
    """Invert measured ILCE-7C Stock ST to (x_a7c_pre_matrix, lin_pre_gamma_srgb)."""
    st_mat = np.array(calib["fitted_stock_st"]["matrix_q10"], dtype=np.float64).reshape(3, 3)
    st_coef = np.array(calib["fitted_stock_st"]["coef8"], dtype=np.float64)
    st_gamma = np.array(calib["fitted_stock_st"]["gamma96"], dtype=np.float64)

    rgb = np.asarray(st_rgb, dtype=np.float64)
    g_est = rgb.copy()
    for _ in range(18):
        err = apply_chroma8(g_est, st_coef) - rgb
        g_est = np.clip(g_est - 0.55 * err, 0.0, 1.0)
    lin_pre_gamma = _invert_gamma_mono(g_est, st_gamma)
    inv_mat = np.linalg.inv(st_mat / 1024.0)
    x_a7c = lin_pre_gamma @ inv_mat.T
    return x_a7c, lin_pre_gamma


def apply_grid_calibrated(
    pre_rgb: np.ndarray,
    grid_l: np.ndarray,
    comp_a: list[float] | tuple[float, float],
    comp_k: list[float] | tuple[float, float],
    step_scales: list[float] | tuple[float, float, float],
) -> np.ndarray:
    """Apply measured ILCE-7C 5x9x9 YCbCr residual grid."""
    ycc = pre_rgb @ M_RGB_TO_YCBCR.T
    a_cb, a_cr = comp_a
    k_cb, k_cr = comp_k
    s_y, s_cb, s_cr = step_scales

    def comp(v: np.ndarray, a: float, k: float) -> np.ndarray:
        return np.sign(v) * np.log1p(k * np.abs(v) / a) / np.log1p(k * 0.5 / a) * 0.5

    u = np.clip(ycc[:, 0], 0.0, 1.0) * 4.0
    v = np.clip(comp(ycc[:, 1], a_cb, k_cb) + 0.5, 0.0, 1.0) * 8.0
    w = np.clip(comp(ycc[:, 2], a_cr, k_cr) + 0.5, 0.0, 1.0) * 8.0
    i0 = np.minimum(np.floor(u).astype(int), 3)
    j0 = np.minimum(np.floor(v).astype(int), 7)
    k0 = np.minimum(np.floor(w).astype(int), 7)
    du, dv, dw = (u - i0)[:, None], (v - j0)[:, None], (w - k0)[:, None]
    g = grid_l.reshape(5, 9, 9, 3)
    c00 = g[i0, j0, k0] * (1.0 - du) + g[i0 + 1, j0, k0] * du
    c01 = g[i0, j0, k0 + 1] * (1.0 - du) + g[i0 + 1, j0, k0 + 1] * du
    c10 = g[i0, j0 + 1, k0] * (1.0 - du) + g[i0 + 1, j0 + 1, k0] * du
    c11 = g[i0, j0 + 1, k0 + 1] * (1.0 - du) + g[i0 + 1, j0 + 1, k0 + 1] * du
    d = (c00 * (1.0 - dv) + c10 * dv) * (1.0 - dw) + (c01 * (1.0 - dv) + c11 * dv) * dw
    out_ycc = ycc.copy()
    out_ycc[:, 0] += d[:, 0] * s_y
    out_ycc[:, 1] += d[:, 1] * s_cb
    out_ycc[:, 2] += d[:, 2] * s_cr
    return np.clip(out_ycc @ M_YCBCR_TO_RGB.T, 0.0, 1.0)


def forward_a7c_calibrated(
    x_a7c: np.ndarray,
    matrix9: np.ndarray | list[int],
    coef8: np.ndarray | list[int],
    gamma96: np.ndarray | list[int],
    grid_logical: np.ndarray | None,
    calib: dict,
) -> np.ndarray:
    """Evaluate empirically calibrated 4-stage ILCE-7C FW 2.00 forward ISP."""
    mat = np.asarray(matrix9, dtype=np.float64).reshape(3, 3) / 1024.0
    coef = np.asarray(coef8, dtype=np.float64)
    g96 = np.asarray(gamma96, dtype=np.float64)
    lin_m = np.asarray(x_a7c, dtype=np.float64) @ mat.T
    g = apply_gamma96(lin_m, g96)
    pre = apply_chroma8(g, coef)
    if grid_logical is None:
        return pre
    eg = calib["empirical_grid"]
    return apply_grid_calibrated(pre, grid_logical, eg["compand_a"], eg["compand_k"], eg["grid_step_scales"])


def _build_trilinear_weights(
    rgb: np.ndarray,
    comp_a: list[float] | tuple[float, float],
    comp_k: list[float] | tuple[float, float],
) -> tuple[np.ndarray, np.ndarray]:
    ycc = rgb @ M_RGB_TO_YCBCR.T
    a_cb, a_cr = comp_a
    k_cb, k_cr = comp_k

    def comp(v: np.ndarray, a: float, k: float) -> np.ndarray:
        return np.sign(v) * np.log1p(k * np.abs(v) / a) / np.log1p(k * 0.5 / a) * 0.5

    u = np.clip(ycc[:, 0], 0.0, 1.0) * 4.0
    v = np.clip(comp(ycc[:, 1], a_cb, k_cb) + 0.5, 0.0, 1.0) * 8.0
    w = np.clip(comp(ycc[:, 2], a_cr, k_cr) + 0.5, 0.0, 1.0) * 8.0
    i0 = np.minimum(np.floor(u).astype(int), 3)
    j0 = np.minimum(np.floor(v).astype(int), 7)
    k0 = np.minimum(np.floor(w).astype(int), 7)
    du, dv, dw = u - i0, v - j0, w - k0

    n = len(rgb)
    cols = np.empty((n, 8), dtype=int)
    vals = np.empty((n, 8), dtype=np.float64)
    idx = 0
    for a, wa in ((0, 1.0 - du), (1, du)):
        for b, wb in ((0, 1.0 - dv), (1, dv)):
            for c, wc in ((0, 1.0 - dw), (1, dw)):
                cols[:, idx] = (i0 + a) * 81 + (j0 + b) * 9 + (k0 + c)
                vals[:, idx] = wa * wb * wc
                idx += 1
    return cols, vals


def _solve_grid_ridge(
    pre_rgb: np.ndarray,
    target_rgb: np.ndarray,
    weights: np.ndarray,
    comp_a: list[float],
    comp_k: list[float],
    step_scales: list[float],
    lam: float = 0.14,
) -> np.ndarray:
    """Solve smooth 405x3 signed-7 grid deltas via weighted Tikhonov + 3D Laplacian."""
    pre_ycc = pre_rgb @ M_RGB_TO_YCBCR.T
    tgt_ycc = target_rgb @ M_RGB_TO_YCBCR.T
    delta_ycc = tgt_ycc - pre_ycc

    n = len(pre_rgb)
    cols, vals = _build_trilinear_weights(pre_rgb, comp_a, comp_k)
    A = np.zeros((n, 405), dtype=np.float64)
    rows = np.repeat(np.arange(n), 8)
    A[rows, cols.ravel()] = vals.ravel()

    sw = np.sqrt(weights)[:, None]
    Aw = A * sw
    AtA = Aw.T @ Aw

    L = np.zeros((405, 405), dtype=np.float64)
    for y in range(5):
        for cb in range(9):
            for cr in range(9):
                p = y * 81 + cb * 9 + cr
                for dy, dcb, dcr in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
                    ny, ncb, ncr = y + dy, cb + dcb, cr + dcr
                    if ny < 5 and ncb < 9 and ncr < 9:
                        q = ny * 81 + ncb * 9 + ncr
                        L[p, p] += 1.0
                        L[q, q] += 1.0
                        L[p, q] -= 1.0
                        L[q, p] -= 1.0
    reg = AtA + lam * L + 1.5e-3 * np.eye(405)

    grid = np.zeros((405, 3), dtype=np.float64)
    for ch in range(3):
        rhs = Aw.T @ ((delta_ycc[:, ch] / step_scales[ch]) * sw[:, 0])
        sol = np.linalg.solve(reg, rhs)
        # Stay well inside signed 7-bit [-64, 63] to prevent hardware wrap/ringing
        grid[:, ch] = np.clip(np.rint(sol), -48, 48)

    # Prevent chroma tint along neutral axis when target is gray-neutral
    if np.max(np.abs(delta_ycc[:, 1:])) >= 0.0:
        grid[0 * 81 + 4 * 9 + 4, 1:] = 0.0
    return grid


def audit_look_slot(
    slot: LookSlot,
    grid_logical: np.ndarray | None,
    calib: dict,
    *,
    val_de00_mean: float = 0.0,
    val_de00_p95: float = 0.0,
    gray_max_chroma: float = 0.0,
    monochrome: bool = False,
) -> SafetyAudit:
    """Run automated ILCE-7C FW 2.00 hardware safety checks on a fitted LookSlot."""
    warnings: list[str] = []
    mat = np.asarray(slot.matrix9, dtype=np.int32)
    coef = np.asarray(slot.coef8, dtype=np.int32)
    mat_min, mat_max = int(mat.min()), int(mat.max())

    if mat_min < -650 or mat_max > 1540:
        warnings.append(f"matrix9 extreme range [{mat_min}, {mat_max}]")

    gains = coef[4:8]
    if monochrome or int(gains.max()) == 0:
        g_asym = 1.0
    else:
        g_asym = float(gains.max()) / float(max(int(gains.min()), 1))
        if int(gains.max()) > 185 or int(gains.min()) < 24:
            warnings.append(f"coef8 gains out of safe band {gains.tolist()}")
        if g_asym > 2.25:
            warnings.append(f"coef8 gain asymmetry {g_asym:.2f}x > 2.25x")
        if int(coef[:4].min()) < -175 or int(coef[:4].max()) > 95:
            warnings.append(f"coef8 shear extreme {coef[:4].tolist()}")

    if grid_logical is not None and slot.grid_enabled:
        g_max = int(np.abs(grid_logical).max())
        g599 = grid_logical.reshape(5, 9, 9, 3)
        nn_max = int(np.abs(g599[1:5, 3:6, 3:6, 1:]).max())
        if g_max > 52:
            warnings.append(f"grid delta near s7 limit ({g_max})")
        if nn_max > 16:
            warnings.append(f"near-neutral grid chroma jump ({nn_max} > 16)")
    else:
        g_max, nn_max = 0, 0

    # Check true luminance shadow black-crush on natural mid-to-dark palette (sRGB 0.08..0.90)
    g = np.linspace(0.08, 0.90, 7)
    rr, gg, bb = np.meshgrid(g, g, g, indexing="ij")
    probe_st = np.column_stack([rr.ravel(), gg.ravel(), bb.ravel()])
    x_p, _ = invert_a7c_st(probe_st, calib)
    pred_p = forward_a7c_calibrated(x_p, slot.matrix9, slot.coef8, slot.gamma96, grid_logical if slot.grid_enabled else None, calib)
    pred_y = 0.299 * pred_p[:, 0] + 0.587 * pred_p[:, 1] + 0.114 * pred_p[:, 2]
    clip_lo = float((pred_y <= 0.015).mean() * 100.0)
    if clip_lo > 8.0:
        warnings.append(f"shadow black-crush {clip_lo:.1f}% > 8%")
    if val_de00_p95 > 8.5:
        warnings.append(f"high validation p95 dE00 ({val_de00_p95:.2f})")
    if gray_max_chroma > 0.06 and not monochrome:
        warnings.append(f"gray axis chroma drift ({gray_max_chroma:.3f})")

    severe = any(("extreme" in w or "asymmetry" in w or (clip_lo > 15.0 and "crush" in w)) for w in warnings)
    status = "FAIL" if severe else ("WARN" if warnings else "PASS")
    return SafetyAudit(
        status=status,
        warnings=warnings,
        mat_min=mat_min,
        mat_max=mat_max,
        coef_gain_asym=round(g_asym, 2),
        grid_max_abs=g_max,
        near_neutral_grid_max=nn_max,
        scene_clip_lo_pct=round(clip_lo, 2),
    )


def eval_cube_from_linear_srgb(
    cube: CubeLUT,
    lin_srgb: np.ndarray,
    in_space: str = "vlog",
    out_space: str = "srgb",
    ev_shift: float = 0.0,
) -> np.ndarray:
    """Evaluate a .cube LUT directly from unclipped scene-linear sRGB-primary light.

    Preserves highlight headroom (>1.0 linear) when encoding into Log spaces
    such as V-Log, S-Log3, F-Log, or LogC3.
    """
    lin = np.maximum(np.asarray(lin_srgb, dtype=np.float64) * (2.0**ev_shift), 0.0)
    dst_g, enc, _ = COLOR_SPACES[in_space]
    if dst_g != "srgb":
        M = np.linalg.solve(GAMUTS_TO_XYZ[dst_g], GAMUTS_TO_XYZ["srgb"])
        lin = np.maximum(lin @ M.T, 0.0)
    lut_in = np.clip(enc(lin), cube.domain_min, cube.domain_max)
    lut_out = np.clip(cube.evaluate(lut_in), 0.0, 1.0)
    if out_space == "srgb":
        return lut_out
    out_g, _, out_dec = COLOR_SPACES[out_space]
    out_lin = np.maximum(out_dec(lut_out), 0.0)
    if out_g != "srgb":
        M_out = np.linalg.solve(GAMUTS_TO_XYZ["srgb"], GAMUTS_TO_XYZ[out_g])
        out_lin = np.maximum(out_lin @ M_out.T, 0.0)
    return np.clip(linear_to_srgb(out_lin), 0.0, 1.0)


def eval_dcp_from_linear_srgb(dcp_path: Path, lin_srgb: np.ndarray, ev_shift: float = 0.0) -> np.ndarray:
    """Evaluate Adobe DCP LookTable + ProfileToneCurve directly from scene-linear sRGB."""
    tags = read_dcp_tags(dcp_path)
    lin = np.maximum(np.asarray(lin_srgb, dtype=np.float64) * (2.0**ev_shift), 0.0)
    prophoto = np.clip(lin @ M_SRGB_LIN_TO_PROPHOTO_LIN.T, 0.0, 1.0)

    if 50981 in tags and 50982 in tags:
        hd, sd, vd = struct.unpack("<3I", tags[50981][2][:12])
        tbl = np.frombuffer(tags[50982][2], dtype="<f4").reshape(vd, hd, sd, 3)
        enc = struct.unpack("<I", tags[51108][2][:4])[0] if 51108 in tags else 0
        work = linear_to_srgb(prophoto) if enc == 1 else prophoto
        hsv = _rgb_to_hsv(work)
        h_pos = hsv[:, 0] * hd
        s_pos = hsv[:, 1] * max(sd - 1, 1)
        v_pos = hsv[:, 2] * max(vd - 1, 1)
        h0 = np.floor(h_pos).astype(np.int32) % hd
        h1 = (h0 + 1) % hd
        s0 = np.minimum(np.floor(s_pos).astype(np.int32), max(sd - 2, 0))
        s1 = np.minimum(s0 + 1, sd - 1)
        v0 = np.minimum(np.floor(v_pos).astype(np.int32), max(vd - 2, 0))
        v1 = np.minimum(v0 + 1, vd - 1)
        fh = (h_pos - np.floor(h_pos))[:, None]
        fs = (s_pos - s0)[:, None]
        fv = (v_pos - v0)[:, None]
        c00 = tbl[v0, h0, s0] * (1.0 - fs) + tbl[v0, h0, s1] * fs
        c10 = tbl[v0, h1, s0] * (1.0 - fs) + tbl[v0, h1, s1] * fs
        c01 = tbl[v1, h0, s0] * (1.0 - fs) + tbl[v1, h0, s1] * fs
        c11 = tbl[v1, h1, s0] * (1.0 - fs) + tbl[v1, h1, s1] * fs
        c0 = c00 * (1.0 - fh) + c10 * fh
        c1 = c01 * (1.0 - fh) + c11 * fh
        delta = c0 * (1.0 - fv) + c1 * fv
        hsv[:, 0] = (hsv[:, 0] + delta[:, 0] / 360.0) % 1.0
        hsv[:, 1] = np.clip(hsv[:, 1] * delta[:, 1], 0.0, 1.0)
        hsv[:, 2] = np.clip(hsv[:, 2] * delta[:, 2], 0.0, 1.0)
        work = _hsv_to_rgb(hsv)
        prophoto = srgb_to_linear(work) if enc == 1 else work

    if 50940 in tags:
        pts = np.frombuffer(tags[50940][2], dtype="<f4").reshape(-1, 2).astype(np.float64)
        if len(pts) >= 2:
            prophoto = _apply_adobe_tone_curve(prophoto, pts)

    out_lin = np.clip(prophoto @ M_PROPHOTO_LIN_TO_SRGB_LIN.T, 0.0, 1.0)
    return linear_to_srgb(out_lin)


def make_source_evaluator(
    source_path: Path,
    calib: dict,
    *,
    domain: str = "display",
    in_space: str = "srgb",
    out_space: str = "srgb",
    ev_shift: float = 0.0,
    auto_ev: bool = False,
    target_gray50: float = 0.50,
) -> tuple[Callable[[np.ndarray], np.ndarray], float]:
    """Build a ST_sRGB -> Target_sRGB evaluator for a .cube or .dcp asset."""
    p = Path(source_path)
    suf = p.suffix.lower()
    cube = load_cube(p) if suf == ".cube" else None
    if suf not in (".cube", ".dcp"):
        raise ValueError(f"Unsupported LUT/DCP format: {p}")

    def eval_at_ev(st_rgb: np.ndarray, ev: float) -> np.ndarray:
        if domain == "display":
            if cube is not None:
                return eval_cube_in_srgb(cube, st_rgb, in_space=in_space, out_space=out_space, ev_shift=ev)
            return eval_dcp_in_srgb(p, st_rgb, ev_shift=ev)
        if domain == "linear-srgb":
            lin_srgb = srgb_to_linear(st_rgb)
            if cube is not None:
                return eval_cube_from_linear_srgb(cube, lin_srgb, in_space=in_space, out_space=out_space, ev_shift=ev)
            return eval_dcp_from_linear_srgb(p, lin_srgb, ev_shift=ev)
        if domain == "pre-gamma":
            _, lin_pre = invert_a7c_st(st_rgb, calib)
            if cube is not None:
                return eval_cube_from_linear_srgb(cube, lin_pre, in_space=in_space, out_space=out_space, ev_shift=ev)
            return eval_dcp_from_linear_srgb(p, lin_pre, ev_shift=ev)
        raise ValueError(f"Unsupported domain: {domain}")

    eff_ev = float(ev_shift)
    if auto_ev:
        # Bisection search for neutral gray 0.50 -> target_gray50
        g50 = np.array([[0.50, 0.50, 0.50]], dtype=np.float64)
        lo, hi = -3.5, 4.5
        for _ in range(28):
            mid = 0.5 * (lo + hi)
            val = float(eval_at_ev(g50, mid).mean())
            if val < target_gray50:
                lo = mid
            else:
                hi = mid
        eff_ev = round(0.5 * (lo + hi) + float(ev_shift), 4)

    return (lambda rgb, e=eff_ev: np.clip(eval_at_ev(rgb, e), 0.0, 1.0)), eff_ev


def _halton(n: int, base: int) -> np.ndarray:
    out = np.empty(n, dtype=np.float64)
    for i in range(n):
        f = 1.0
        r = 0.0
        idx = i + 1
        while idx > 0:
            f /= base
            r += f * (idx % base)
            idx //= base
        out[i] = r
    return out


def build_calibrated_cohorts() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return strictly separated (train_st, train_weights, val_st)."""
    g = np.linspace(0.02, 0.98, 11)
    rr, gg, bb = np.meshgrid(g, g, g, indexing="ij")
    cube = np.column_stack([rr.ravel(), gg.ravel(), bb.ravel()])
    grays = np.repeat(np.linspace(0.01, 0.99, 64)[:, None], 3, axis=1)
    train_st = np.vstack([cube, grays])

    # Higher weights on neutral grays & skin-tone region; gently taper extreme cube corners
    w_cube = np.ones(len(cube), dtype=np.float64)
    chroma_cube = np.max(cube, axis=1) - np.min(cube, axis=1)
    w_cube[chroma_cube > 0.72] = 0.35
    skin_mask = (
        (cube[:, 0] > cube[:, 1])
        & (cube[:, 1] > cube[:, 2])
        & (cube[:, 0] >= 0.35)
        & (cube[:, 0] <= 0.90)
        & ((cube[:, 0] - cube[:, 2]) <= 0.45)
    )
    w_cube[skin_mask] = 1.6
    w_gray = np.full(len(grays), 2.5, dtype=np.float64)
    train_w = np.concatenate([w_cube, w_gray])

    # Held-out validation cohort: 700 Halton points + 32 distinct grays + key patches
    h = np.column_stack([_halton(700, 2), _halton(700, 3), _halton(700, 5)])
    h = 0.02 + 0.96 * h
    v_grays = np.repeat(np.linspace(0.025, 0.975, 32)[:, None], 3, axis=1)
    key_arr = np.array(list(KEY_CHECK_PATCHES.values()), dtype=np.float64)
    val_st = np.vstack([h, v_grays, key_arr])
    return train_st, train_w, val_st


def fit_look_calibrated(
    eval_st_to_target: Callable[[np.ndarray], np.ndarray],
    *,
    look_id: str,
    name: str,
    calib: dict,
    effective_ev_shift: float = 0.0,
    max_nfev: int = 110,
    grid_lam: float = 0.14,
) -> CalibratedFitResult:
    """Fit any ST_sRGB -> Target_sRGB mapping natively onto ILCE-7C FW 2.00."""
    st_mat = np.array(calib["fitted_stock_st"]["matrix_q10"], dtype=np.float64).reshape(3, 3)
    st_coef = np.array(calib["fitted_stock_st"]["coef8"], dtype=np.float64)
    st_gamma = np.array(calib["fitted_stock_st"]["gamma96"], dtype=np.float64)
    eg = calib["empirical_grid"]
    comp_a = eg["compand_a"]
    comp_k = eg["compand_k"]
    step_scales = eg["grid_step_scales"]

    train_st, train_w, val_st = build_calibrated_cohorts()
    x_train, _ = invert_a7c_st(train_st, calib)
    x_val, _ = invert_a7c_st(val_st, calib)

    tgt_train = np.clip(eval_st_to_target(train_st), 0.0, 1.0)
    tgt_val = np.clip(eval_st_to_target(val_st), 0.0, 1.0)

    # Detect monochrome & gray-neutral targets
    chroma_spread = np.max(tgt_train, axis=1) - np.min(tgt_train, axis=1)
    is_mono = bool(np.percentile(chroma_spread, 98) < 0.015)

    # Mask out-of-gamut LUT corner singularities (e.g. bright saturated sRGB corners
    # collapsing to dead-black [0,0,0] in wide-gamut Log->sRGB .cube tables)
    if not is_mono:
        oog_black = (np.max(train_st, axis=1) > 0.25) & (np.max(tgt_train, axis=1) < 0.015)
        if np.any(oog_black):
            train_w = train_w.copy()
            train_w[oog_black] = 0.01

    gray_ramp = np.repeat(np.linspace(0.05, 0.95, 37)[:, None], 3, axis=1)
    x_gray, _ = invert_a7c_st(gray_ramp, calib)
    tgt_gray = np.clip(eval_st_to_target(gray_ramp), 0.0, 1.0)
    is_gray_neutral = bool(np.max(np.max(tgt_gray, axis=1) - np.min(tgt_gray, axis=1)) < 0.012)

    knots = np.array([0, 4, 10, 18, 28, 38, 48, 58, 68, 76, 84, 95])

    def build_g(dg: np.ndarray) -> np.ndarray:
        g = np.clip(st_gamma + np.interp(np.arange(96), knots, dg), 0.0, 1023.0)
        return np.maximum.accumulate(g)

    sw = np.sqrt(train_w)[:, None]

    if is_mono:
        luma_mat = np.array([[306, 601, 117], [306, 601, 117], [306, 601, 117]], dtype=np.float64) / 1024.0
        lin_m = np.clip(x_train @ luma_mat.T, 0.0, 1.0)

        def res_mono(dg: np.ndarray) -> np.ndarray:
            pred = apply_gamma96(lin_m, build_g(dg))
            return (pred[:, 0] - tgt_train.mean(axis=1)) * sw[:, 0]

        r = least_squares(res_mono, np.zeros(len(knots)), bounds=(-250, 250), max_nfev=80)
        g_q = np.rint(build_g(r.x)).astype(int)
        mat_q = np.array([306, 601, 117] * 3, dtype=int)
        coef_q = np.zeros(8, dtype=int)
        grid_l = np.zeros((405, 3), dtype=np.float64)
        grid_phys = [0] * 405
        grid_enabled = False
    else:
        st_mat_f = st_mat / 1024.0
        st_coef_f = st_coef.astype(np.float64)

        if is_gray_neutral:
            # Strict row_sum == 1.0 (1024) parameterization matching all Sony native looks:
            # eliminates neutral white/highlight blue-pink matrix drift completely!
            def build_m(off6: np.ndarray) -> np.ndarray:
                m01, m02, m10, m12, m20, m21 = off6
                return np.array([
                    [1.0 - m01 - m02, m01, m02],
                    [m10, 1.0 - m10 - m12, m12],
                    [m20, m21, 1.0 - m20 - m21],
                ], dtype=np.float64)

            st_off6 = np.array([
                st_mat_f[0, 1], st_mat_f[0, 2],
                st_mat_f[1, 0], st_mat_f[1, 2],
                st_mat_f[2, 0], st_mat_f[2, 1],
            ], dtype=np.float64)

            def res_3stage(p: np.ndarray) -> np.ndarray:
                mat = build_m(p[:6])
                coef = p[6:14]
                g96 = build_g(p[14:])
                lin_m = x_train @ mat.T
                g = apply_gamma96(lin_m, g96)
                pred = apply_chroma8(g, coef)
                main_res = ((pred - tgt_train) * sw).ravel()
                reg_mat = (mat - st_mat_f).ravel() * 0.28
                reg_diag = np.maximum(np.diag(mat) - 1.45, 0.0) * 6.0
                reg_shear = ((coef[:4] - st_coef_f[:4]) / 128.0) * 0.45
                reg_gain_sym = ((coef[4:8] - np.mean(coef[4:8])) / 64.0) * 0.65
                g_lin = x_gray @ mat.T
                g_pred = apply_chroma8(apply_gamma96(g_lin, g96), coef)
                g_luma = (g_pred - tgt_gray) * 2.5
                return np.concatenate([main_res, reg_mat, reg_diag, reg_shear, reg_gain_sym, g_luma.ravel()])

            x0 = np.concatenate([st_off6, st_coef_f, np.zeros(len(knots))])
            lb = np.concatenate([[-0.44] * 6, [-160.0] * 4, [32.0] * 4, [-220.0] * len(knots)])
            ub = np.concatenate([[0.35] * 6, [60.0] * 4, [165.0] * 4, [220.0] * len(knots)])
            x0 = np.clip(x0, lb + 1e-3, ub - 1e-3)
            r = least_squares(res_3stage, x0, bounds=(lb, ub), max_nfev=max_nfev)

            mat_f = build_m(r.x[:6]) * 1024.0
            mat_2d = np.clip(np.rint(mat_f), -460, 1500).astype(int)
            for row_i in range(3):
                off_idx = [j for j in range(3) if j != row_i]
                off_sum = int(mat_2d[row_i, off_idx[0]] + mat_2d[row_i, off_idx[1]])
                if 1024 - off_sum > 1510:
                    scale = -486.0 / float(off_sum)
                    mat_2d[row_i, off_idx[0]] = int(round(mat_2d[row_i, off_idx[0]] * scale))
                    mat_2d[row_i, off_idx[1]] = int(round(mat_2d[row_i, off_idx[1]] * scale))
                    off_sum = int(mat_2d[row_i, off_idx[0]] + mat_2d[row_i, off_idx[1]])
                mat_2d[row_i, row_i] = 1024 - off_sum
            mat_q = mat_2d.ravel()
            coef_q = np.clip(np.rint(r.x[6:14]), [-160] * 4 + [32] * 4, [60] * 4 + [165] * 4).astype(int)
            g_q = np.rint(build_g(r.x[14:])).astype(int)
        else:
            def res_3stage(p: np.ndarray) -> np.ndarray:
                mat = p[:9].reshape(3, 3)
                coef = p[9:17]
                g96 = build_g(p[17:])
                lin_m = x_train @ mat.T
                g = apply_gamma96(lin_m, g96)
                pred = apply_chroma8(g, coef)
                main_res = ((pred - tgt_train) * sw).ravel()
                reg_mat = (mat - st_mat_f).ravel() * 0.22
                reg_row = (mat.sum(axis=1) - 1.0) * 1.4
                reg_shear = ((coef[:4] - st_coef_f[:4]) / 128.0) * 0.45
                reg_gain_sym = ((coef[4:8] - np.mean(coef[4:8])) / 64.0) * 0.65
                return np.concatenate([main_res, reg_mat, reg_row, reg_shear, reg_gain_sym])

            mat_lb = np.array([0.55, -0.52, -0.52, -0.52, 0.55, -0.52, -0.52, -0.52, 0.55])
            mat_ub = np.array([1.48,  0.45,  0.45,  0.45, 1.48,  0.45,  0.45,  0.45, 1.48])
            x0 = np.concatenate([st_mat_f.ravel(), st_coef_f, np.zeros(len(knots))])
            lb = np.concatenate([mat_lb, [-160.0] * 4, [32.0] * 4, [-220.0] * len(knots)])
            ub = np.concatenate([mat_ub, [60.0] * 4, [165.0] * 4, [220.0] * len(knots)])
            x0 = np.clip(x0, lb + 1e-3, ub - 1e-3)
            r = least_squares(res_3stage, x0, bounds=(lb, ub), max_nfev=max_nfev)

            mat_q = np.clip(np.rint(r.x[:9] * 1024.0), -560, 1520).astype(int)
            coef_q = np.clip(np.rint(r.x[9:17]), [-160] * 4 + [32] * 4, [60] * 4 + [165] * 4).astype(int)
            g_q = np.rint(build_g(r.x[17:])).astype(int)

        pre_train = forward_a7c_calibrated(x_train, mat_q, coef_q, g_q, None, calib)
        grid_l = _solve_grid_ridge(pre_train, tgt_train, train_w, comp_a, comp_k, step_scales, lam=max(grid_lam, 0.24))
        if is_gray_neutral:
            # Keep neutral gray column chroma-free across all 5 luminance planes
            # and smoothly clamp immediate near-neutral neighbors to avoid pastel halos
            g599 = grid_l.reshape(5, 9, 9, 3)
            g599[:, 4, 4, 1:] = 0.0
            g599[1:5, 3:6, 3:6, 1:] = np.clip(g599[1:5, 3:6, 3:6, 1:], -12.0, 12.0)
            grid_l = g599.reshape(405, 3)
        grid_phys = pack_grid_logical(grid_l)
        grid_enabled = True

    slot = LookSlot(
        look_id=look_id,
        name=name,
        matrix9=mat_q.tolist(),
        coef8=coef_q.tolist(),
        gamma96=g_q.tolist(),
        grid405_phys=grid_phys,
        grid_enabled=grid_enabled,
    )

    # Evaluate quantized hardware model on train & held-out validation sets
    pred_train = forward_a7c_calibrated(x_train, mat_q, coef_q, g_q, grid_l if grid_enabled else None, calib)
    pred_val = forward_a7c_calibrated(x_val, mat_q, coef_q, g_q, grid_l if grid_enabled else None, calib)

    de_train = ciede2000(srgb_to_lab(pred_train), srgb_to_lab(tgt_train))
    de_val_all = ciede2000(srgb_to_lab(pred_val), srgb_to_lab(tgt_val))
    # Exclude out-of-gamut dead-black LUT singularities from validation p95/mean
    if not is_mono:
        val_valid = ~((np.max(val_st, axis=1) > 0.25) & (np.max(tgt_val, axis=1) < 0.015))
        de_val = de_val_all[val_valid] if np.any(val_valid) else de_val_all
    else:
        de_val = de_val_all

    # Neutral gray-axis check (measure both absolute gray chroma & unintended drift vs target)
    gray_ramp = np.repeat(np.linspace(0.05, 0.95, 37)[:, None], 3, axis=1)
    x_gray, _ = invert_a7c_st(gray_ramp, calib)
    pred_gray = forward_a7c_calibrated(x_gray, mat_q, coef_q, g_q, grid_l if grid_enabled else None, calib)
    gray_max_chroma = float(np.max(np.max(pred_gray, axis=1) - np.min(pred_gray, axis=1)))
    pred_gc = pred_gray - pred_gray.mean(axis=1, keepdims=True)
    tgt_gc = tgt_gray - tgt_gray.mean(axis=1, keepdims=True)
    gray_unintended_drift = float(np.max(np.abs(pred_gc - tgt_gc)))

    safety = audit_look_slot(
        slot,
        grid_l if grid_enabled else None,
        calib,
        val_de00_mean=float(de_val.mean()),
        val_de00_p95=float(np.percentile(de_val, 95)),
        gray_max_chroma=gray_unintended_drift,
        monochrome=is_mono,
    )

    # Key patch preview
    key_names = list(KEY_CHECK_PATCHES.keys())
    key_st = np.array(list(KEY_CHECK_PATCHES.values()), dtype=np.float64)
    x_key, _ = invert_a7c_st(key_st, calib)
    tgt_key = np.clip(eval_st_to_target(key_st), 0.0, 1.0)
    pred_key = forward_a7c_calibrated(x_key, mat_q, coef_q, g_q, grid_l if grid_enabled else None, calib)
    de_key = ciede2000(srgb_to_lab(pred_key), srgb_to_lab(tgt_key))

    preview: dict[str, dict[str, object]] = {}
    for kname, st_v, tg_v, pr_v, de_v in zip(key_names, key_st, tgt_key, pred_key, de_key):
        preview[kname] = {
            "st": [round(float(c), 3) for c in st_v],
            "target": [round(float(c), 3) for c in tg_v],
            "a7c_pred": [round(float(c), 3) for c in pr_v],
            "fit_de00": round(float(de_v), 2),
        }

    g50_idx = key_names.index("gray50")
    return CalibratedFitResult(
        slot=slot,
        grid_logical=grid_l,
        train_de00_mean=float(de_train.mean()),
        val_de00_mean=float(de_val.mean()),
        val_de00_p95=float(np.percentile(de_val, 95)),
        val_de00_max=float(np.max(de_val)),
        gray_max_chroma=gray_max_chroma,
        gray50_luma_in=0.50,
        gray50_luma_target=float(tgt_key[g50_idx].mean()),
        gray50_luma_pred=float(pred_key[g50_idx].mean()),
        effective_ev_shift=effective_ev_shift,
        monochrome=is_mono,
        patch_preview=preview,
        safety=safety,
    )
