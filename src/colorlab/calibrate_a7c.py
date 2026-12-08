#!/usr/bin/env python3
"""MIT License - Closed-loop differential ISP hardware calibration solver for Sony ILCE-7C FW 2.00.

Input: 10 tripod-captured JPGs of the same steady scene/chart in order:
  [0] Original (Stock ST, LUT OFF)
  [1] P1 Neutral ST   (Identity matrix, CHROMA_IDENTITY, STOCK_GAMMA96, zero grid)
  [2] P2 Grid dY+16
  [3] P3 Grid dCb+16
  [4] P4 Grid dCr+16
  [5] P5 Grid Ramp3D
  [6] P6 Coef Gain+   (coef[4..7] = 96 vs P1 = 64)
  [7] P7 Coef Shear   (coef[0] = -10 vs P1 = -42)
  [8] P8 Pure Mono    (BT.601 luma matrix, coef = 0, grid OFF)
  [9] P9 EV -0.35     (shifted gamma96 curve)

Why this is immune to monitor gamut & room lighting:
  Every probe frame k=1..9 is compared differentially pixel-for-pixel against frame 0/1
  from the exact same locked camera & scene, cancelling out external illumination and
  display inaccuracies while isolating BIONZ X's internal 4-stage transfer functions.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.bionz_x_model import (  # noqa: E402
    CHROMA_IDENTITY,
    GAMMA96_AXIS,
    M_RGB_TO_YCBCR,
    M_YCBCR_TO_RGB,
    STOCK_GAMMA96,
    apply_chroma8,
    apply_gamma96,
    apply_grid405,
    invert_stock_gamma,
    unpack_grid_to_logical,
)
from src.colorlab.color_math import ciede2000 as delta_e_2000, srgb_to_lab  # noqa: E402
from src.colorlab.lut_io import inspect_zvlook_bundle  # noqa: E402


def load_downsampled_rgb(path: Path, max_w: int = 640) -> np.ndarray:
    im = Image.open(path).convert("RGB")
    w, h = im.size
    if w > max_w:
        nh = int(round(h * max_w / w))
        im = im.resize((max_w, nh), Image.Resampling.BILINEAR)
    return np.asarray(im, dtype=np.float64) / 255.0


def sample_flat_interior_pixels(frames: list[np.ndarray], max_samples: int = 4000) -> tuple[np.ndarray, list[np.ndarray]]:
    """Select interior flat pixels (low local gradient, non-clipped) stratified across hue & luma."""
    base = frames[0]
    h, w, _ = base.shape
    # Exclude outer 6% border and high-gradient patch edges
    gx = np.abs(base[:, 2:, :] - base[:, :-2, :]).max(axis=2)
    gy = np.abs(base[2:, :, :] - base[:-2, :, :]).max(axis=2)
    grad = np.zeros((h, w), dtype=np.float64)
    grad[:, 1:-1] = np.maximum(grad[:, 1:-1], gx)
    grad[1:-1, :] = np.maximum(grad[1:-1, :], gy)

    mask = np.zeros((h, w), dtype=bool)
    my, mx = int(h * 0.08), int(w * 0.06)
    mask[my : h - my, mx : w - mx] = True
    mask &= grad < 0.015
    # Avoid clipped pure black/white where differential sensitivity saturates
    luma = 0.299 * base[:, :, 0] + 0.587 * base[:, :, 1] + 0.114 * base[:, :, 2]
    mask &= (luma > 0.03) & (luma < 0.97)

    ys, xs = np.nonzero(mask)
    if len(ys) < 200:
        # Relax gradient threshold for textured tabletop scenes
        mask = np.zeros((h, w), dtype=bool)
        mask[my : h - my, mx : w - mx] = True
        mask &= (luma > 0.03) & (luma < 0.97)
        ys, xs = np.nonzero(mask)

    rng = np.random.default_rng(42)
    if len(ys) > max_samples:
        # Stratified sampling by chroma + luma buckets
        pts = base[ys, xs]
        ycc = pts @ M_RGB_TO_YCBCR.T
        ch = np.hypot(ycc[:, 1], ycc[:, 2])
        bucket = np.minimum((ycc[:, 0] * 6).astype(int), 5) * 4 + np.minimum((ch * 12).astype(int), 3)
        chosen = []
        per_b = max(1, max_samples // 24)
        for b in range(24):
            idx = np.where(bucket == b)[0]
            if len(idx) == 0:
                continue
            take = idx if len(idx) <= per_b else rng.choice(idx, size=per_b, replace=False)
            chosen.append(take)
        sel = np.concatenate(chosen)
        ys, xs = ys[sel], xs[sel]

    coords = np.stack([ys, xs], axis=1)
    sampled = [f[ys, xs] for f in frames]
    return coords, sampled


def rgb_to_ycc(rgb: np.ndarray) -> np.ndarray:
    return rgb @ M_RGB_TO_YCBCR.T


def calibrate_from_10_frames(frame_paths: list[Path], out_json: Path) -> dict:
    if len(frame_paths) != 10:
        raise ValueError(f"Expected exactly 10 frames (Original + P1..P9), got {len(frame_paths)}")

    frames = [load_downsampled_rgb(p) for p in frame_paths]
    _, S = sample_flat_interior_pixels(frames)
    f0_orig, f1_p1, f2_dy, f3_dcb, f4_dcr, f5_ramp, f6_cgain, f7_cshear, f8_mono, f9_ev = S

    # 1. Measure Stock ST vs P1 Neutral (Identity matrix + coef=[-42,-86,-42,-86,64,64,64,64] + STOCK_GAMMA96)
    ycc0 = rgb_to_ycc(f0_orig)
    ycc1 = rgb_to_ycc(f1_p1)
    ycc6 = rgb_to_ycc(f6_cgain)
    ycc7 = rgb_to_ycc(f7_cshear)
    ycc8 = rgb_to_ycc(f8_mono)

    ch0 = np.hypot(ycc0[:, 1], ycc0[:, 2])
    ch1 = np.hypot(ycc1[:, 1], ycc1[:, 2])
    ch6 = np.hypot(ycc6[:, 1], ycc6[:, 2])
    vivid = ch0 > 0.08

    # Empirical chroma gain ratio: P1 (coef=64) vs Original ST, and P6 (coef=96) vs P1 (coef=64)
    p1_over_orig_chroma = float(np.median(ch1[vivid] / np.maximum(ch0[vivid], 1e-6)))
    p6_over_p1_chroma = float(np.median(ch6[vivid] / np.maximum(ch1[vivid], 1e-6)))
    p6_over_orig_chroma = float(np.median(ch6[vivid] / np.maximum(ch0[vivid], 1e-6)))

    # Estimate what uniform coef[4..7] matches Original ST chroma (linear model through 0)
    # Since P1 uses coef=64 and P6 uses coef=96 (ratio 1.50x expected):
    est_st_coef_gain = float(64.0 / max(p1_over_orig_chroma, 1e-3))

    # 2. Measure Grid dY/dCb/dCr empirical hardware step scales (P2, P3, P4 vs P1)
    ycc2 = rgb_to_ycc(f2_dy)
    ycc3 = rgb_to_ycc(f3_dcb)
    ycc4 = rgb_to_ycc(f4_dcr)
    mid_y = (ycc1[:, 0] > 0.12) & (ycc1[:, 0] < 0.82)
    emp_dy_per_16 = float(np.median(ycc2[mid_y, 0] - ycc1[mid_y, 0]))
    emp_dcb_per_16 = float(np.median(ycc3[mid_y, 1] - ycc1[mid_y, 1]))
    emp_dcr_per_16 = float(np.median(ycc4[mid_y, 2] - ycc1[mid_y, 2]))

    # 3. Fit refined Stock ST (matrix + coef8 + 12-knot gamma delta on top of true Sony gamma)
    TRUE_SONY_GAMMA = np.array([
        15, 30, 47, 63, 80, 97, 113, 129, 145, 160, 174, 188,
        201, 214, 226, 239, 250, 262, 273, 285, 296, 307, 318, 329,
        340, 351, 361, 372, 383, 393, 403, 413, 431, 448, 464, 479,
        493, 506, 518, 531, 542, 554, 565, 577, 588, 599, 609, 620,
        640, 658, 675, 691, 706, 720, 734, 746, 758, 769, 779, 788,
        797, 806, 814, 821, 850, 877, 898, 914, 929, 942, 953, 961,
        972, 982, 989, 996, 1003, 1009, 1016, 1023, 1023, 1023, 1023, 1023,
        1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023, 1023,
    ], dtype=np.float64)

    lin1 = invert_stock_gamma(f1_p1)
    knots = np.array([0, 4, 10, 18, 28, 38, 48, 58, 68, 76, 84, 95])

    def _build_g(dg: np.ndarray) -> np.ndarray:
        g = np.clip(TRUE_SONY_GAMMA + np.interp(np.arange(96), knots, dg), 0.0, 1023.0)
        return np.maximum.accumulate(g)

    def _fit_st_residual(params: np.ndarray) -> np.ndarray:
        mat = params[:9].reshape(3, 3)
        coef = params[9:17]
        g96 = _build_g(params[17:])
        lin_m = np.clip(lin1 @ mat.T, 0.0, 1.0)
        g = apply_gamma96(lin_m, g96)
        pred = apply_chroma8(g, coef)
        return (pred - f0_orig).ravel()

    x0_st = np.concatenate([np.eye(3).ravel(), np.array([16.0, -96.0, -20.0, -48.0, 76.0, 105.0, 78.0, 85.0]), np.zeros(len(knots))])
    lb_st = np.concatenate([[-1.5] * 9, [-256.0] * 4, [0.0] * 4, [-120.0] * len(knots)])
    ub_st = np.concatenate([[2.0] * 9, [255.0] * 4, [255.0] * 4, [120.0] * len(knots)])
    res_st = least_squares(_fit_st_residual, x0_st, bounds=(lb_st, ub_st), max_nfev=120)
    st_mat_q10 = np.rint(res_st.x[:9] * 1024.0).astype(int).tolist()
    st_coef8 = np.rint(res_st.x[9:17]).astype(int).tolist()
    st_gamma96 = np.rint(_build_g(res_st.x[17:])).astype(int).tolist()
    pred_st = apply_chroma8(
        apply_gamma96(np.clip(lin1 @ (np.array(st_mat_q10).reshape(3, 3).T / 1024.0), 0.0, 1.0), np.array(st_gamma96)),
        np.array(st_coef8),
    )
    de_st = delta_e_2000(srgb_to_lab(pred_st), srgb_to_lab(f0_orig))

    # 4. Fit nonlinear grid companding (a_cb, a_cr, k_cb, k_cr) + step scale on P5 (Ramp3D) vs P1
    ramp = np.zeros((405, 3), dtype=np.float64)
    for yi in range(5):
        for cbi in range(9):
            for cri in range(9):
                idx = yi * 81 + cbi * 9 + cri
                ramp[idx] = [(yi - 2) * 8.0, (cbi - 4) * 4.0, (cri - 4) * 4.0]

    def _apply_grid_param(rgb_in: np.ndarray, grid_l: np.ndarray, p: np.ndarray) -> np.ndarray:
        a_cb, a_cr, k_cb, k_cr, s_y, s_cb, s_cr = p
        ycc = rgb_in @ M_RGB_TO_YCBCR.T
        # Compand Cb, Cr
        def comp(v, a, k):
            return np.sign(v) * np.log1p(k * np.abs(v) / a) / np.log1p(k * 0.5 / a) * 0.5
        u = np.clip(ycc[:, 0], 0.0, 1.0) * 4.0
        v = np.clip(comp(ycc[:, 1], a_cb, k_cb) + 0.5, 0.0, 1.0) * 8.0
        w = np.clip(comp(ycc[:, 2], a_cr, k_cr) + 0.5, 0.0, 1.0) * 8.0
        i0 = np.minimum(np.floor(u).astype(int), 3)
        j0 = np.minimum(np.floor(v).astype(int), 7)
        k0 = np.minimum(np.floor(w).astype(int), 7)
        du, dv, dw = (u - i0)[:, None], (v - j0)[:, None], (w - k0)[:, None]
        g = grid_l.reshape(5, 9, 9, 3)
        c00 = g[i0, j0, k0] * (1 - du) + g[i0 + 1, j0, k0] * du
        c01 = g[i0, j0, k0 + 1] * (1 - du) + g[i0 + 1, j0, k0 + 1] * du
        c10 = g[i0, j0 + 1, k0] * (1 - du) + g[i0 + 1, j0 + 1, k0] * du
        c11 = g[i0, j0 + 1, k0 + 1] * (1 - du) + g[i0 + 1, j0 + 1, k0 + 1] * du
        c0 = c00 * (1 - dv) + c10 * dv
        c1 = c01 * (1 - dv) + c11 * dv
        d = c0 * (1 - dw) + c1 * dw
        out_ycc = ycc.copy()
        out_ycc[:, 0] += d[:, 0] * s_y
        out_ycc[:, 1] += d[:, 1] * s_cb
        out_ycc[:, 2] += d[:, 2] * s_cr
        return np.clip(out_ycc @ M_YCBCR_TO_RGB.T, 0.0, 1.0)

    def _fit_grid_res(p: np.ndarray) -> np.ndarray:
        pred5 = _apply_grid_param(f1_p1, ramp, p)
        return (pred5 - f5_ramp).ravel()

    p0_grid = np.array([0.26, 0.25, 2.72, 2.74, emp_dy_per_16 / 16.0, emp_dcb_per_16 / 16.0, emp_dcr_per_16 / 16.0])
    p0_grid[4:] = np.clip(p0_grid[4:], 1e-4, 0.02)
    res_grid = least_squares(
        _fit_grid_res,
        p0_grid,
        bounds=([0.05, 0.05, 0.2, 0.2, 0.0005, 0.0005, 0.0005], [1.0, 1.0, 15.0, 15.0, 0.02, 0.02, 0.02]),
        max_nfev=80,
    )
    pred5 = _apply_grid_param(f1_p1, ramp, res_grid.x)
    de_p5 = delta_e_2000(srgb_to_lab(pred5), srgb_to_lab(f5_ramp))

    # 5. Validate P8 Pure Mono chroma residual & P9 EV -0.35 gamma accuracy
    mono_max_chroma = float(np.max(np.hypot(ycc8[:, 1], ycc8[:, 2])))
    mono_mean_chroma = float(np.mean(np.hypot(ycc8[:, 1], ycc8[:, 2])))

    g_ev = np.clip(np.rint(np.interp(GAMMA96_AXIS * (2.0 ** -0.35), GAMMA96_AXIS, STOCK_GAMMA96)), 0, 1023)
    pred9 = apply_gamma96(lin1, g_ev)
    de_p9 = delta_e_2000(srgb_to_lab(pred9), srgb_to_lab(f9_ev))

    # 6. Validate P6 Coef Gain+ & P7 Coef Shear directly against our forward model
    p6_pred = apply_chroma8(f1_p1, np.array([-42, -86, -42, -86, 96, 96, 96, 96]))
    p7_pred = apply_chroma8(f1_p1, np.array([-10, -86, -42, -86, 64, 64, 64, 64]))
    de_p6 = delta_e_2000(srgb_to_lab(p6_pred), srgb_to_lab(f6_cgain))
    de_p7 = delta_e_2000(srgb_to_lab(p7_pred), srgb_to_lab(f7_cshear))

    report = {
        "schema": "a7c-fw200-calibration/1",
        "camera": "ILCE-7C FW 2.00 (39119_05.2021111501)",
        "num_samples": int(len(f0_orig)),
        "frame_names": [p.name for p in frame_paths],
        "empirical_chroma": {
            "p1_coef64_over_orig_st": round(p1_over_orig_chroma, 4),
            "p6_coef96_over_p1_coef64": round(p6_over_p1_chroma, 4),
            "p6_model_de00_mean": round(float(de_p6.mean()), 3),
            "p6_model_de00_p95": round(float(np.percentile(de_p6, 95)), 3),
            "p7_shear_de00_mean": round(float(de_p7.mean()), 3),
            "p7_shear_de00_p95": round(float(np.percentile(de_p7, 95)), 3),
        },
        "fitted_stock_st": {
            "matrix_q10": st_mat_q10,
            "coef8": st_coef8,
            "gamma96": st_gamma96,
            "de00_mean": round(float(de_st.mean()), 3),
            "de00_p95": round(float(np.percentile(de_st, 95)), 3),
        },
        "empirical_grid": {
            "dY_per_16": round(emp_dy_per_16, 5),
            "dCb_per_16": round(emp_dcb_per_16, 5),
            "dCr_per_16": round(emp_dcr_per_16, 5),
            "compand_a": [round(float(res_grid.x[0]), 4), round(float(res_grid.x[1]), 4)],
            "compand_k": [round(float(res_grid.x[2]), 4), round(float(res_grid.x[3]), 4)],
            "grid_step_scales": [round(float(v), 6) for v in res_grid.x[4:7]],
            "ramp3d_de00_mean": round(float(de_p5.mean()), 3),
            "ramp3d_de00_p95": round(float(np.percentile(de_p5, 95)), 3),
        },
        "mono_verification": {
            "p8_mean_chroma": round(mono_mean_chroma, 5),
            "p8_max_chroma": round(mono_max_chroma, 5),
            "zero_chroma_pass": mono_mean_chroma < 0.008,
        },
        "gamma96_verification": {
            "p9_ev_m035_de00_mean": round(float(de_p9.mean()), 3),
            "p9_ev_m035_de00_p95": round(float(np.percentile(de_p9, 95)), 3),
        },
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="Solve Sony ILCE-7C FW 2.00 differential ISP calibration from 10 probe JPGs")
    ap.add_argument("folder", type=Path, help="Folder containing the 10 captured JPGs (sorted oldest->newest: Orig, P1..P9)")
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "a7c_fw200_calibration.json")
    args = ap.parse_args()

    jpgs = sorted(args.folder.glob("*.JPG"))
    if len(jpgs) < 10:
        jpgs = sorted(args.folder.glob("*.jpg"))
    if len(jpgs) != 10:
        raise SystemExit(f"Expected 10 JPGs in {args.folder}, found {len(jpgs)}: {[p.name for p in jpgs]}")
    calibrate_from_10_frames(jpgs, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
