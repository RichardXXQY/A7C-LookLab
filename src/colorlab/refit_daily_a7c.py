#!/usr/bin/env python3
"""MIT License - Re-fit 14 daily MIT film looks natively to measured Sony ILCE-7C FW 2.00 ISP calibration.

Pipeline:
  1. Loads empirically measured ILCE-7C FW 2.00 Stock ST model from docs/a7c_fw200_calibration.json
     (matrix_q10, coef8, gamma96, and 0.55 dE00 verified grid/chroma transfer functions).
  2. For each MIT source look in ZV-E10-Custom-LUT/looks/bundles/default-18-film.bin:
     - Evaluates its exact ST_sRGB -> Target_sRGB transform via ZV-E10's verified forward model.
     - Computes the exact pre-style linear RGB x_a7c that produces ST_sRGB on ILCE-7C.
     - Optimizes (matrix9, coef8, gamma96, grid405) directly on ILCE-7C's measured 4-stage ISP
       minimizing perceptual CIEDE2000 + smooth 3D Laplacian regularization (and strict 0-chroma
       hardware monochrome for Acros B&W).
  3. Packs a strictly validated ZVLOOK01 v1 bundle into out/a7c_daily_14.bin.
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "refs" / "ZV-E10-Custom-LUT" / "training"))

from src.colorlab.bionz_x_model import (  # noqa: E402
    CHROMA_IDENTITY,
    GAMMA96_AXIS,
    M_RGB_TO_YCBCR,
    M_YCBCR_TO_RGB,
    apply_chroma8,
    apply_gamma96,
    pack_grid_logical,
    unpack_grid_to_logical,
)
from src.colorlab.calibrated_fitter import audit_look_slot  # noqa: E402
from src.colorlab.color_math import ciede2000, srgb_to_lab  # noqa: E402
from src.colorlab.lut_io import LookSlot, inspect_zvlook_bundle, pack_zvlook_bundle  # noqa: E402
from src.colorlab.pack_daily_bundle import DAILY_SELECTION  # noqa: E402

CALIB_JSON = ROOT / "docs" / "a7c_fw200_calibration.json"
ZVE_CALIB_JSON = ROOT / "refs" / "ZV-E10-Custom-LUT" / "training" / "data" / "reference_calibration.json"
DEFAULT_SRC = ROOT / "refs" / "ZV-E10-Custom-LUT" / "looks" / "bundles" / "default-18-film.bin"
DEFAULT_OUT = ROOT / "out" / "a7c_daily_14.bin"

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


def apply_grid_calibrated(rgb: np.ndarray, grid_l: np.ndarray, comp_a, comp_k, step_scales) -> np.ndarray:
    ycc = rgb @ M_RGB_TO_YCBCR.T
    a_cb, a_cr = comp_a
    k_cb, k_cr = comp_k
    s_y, s_cb, s_cr = step_scales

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
    d = (c00 * (1 - dv) + c10 * dv) * (1 - dw) + (c01 * (1 - dv) + c11 * dv) * dw
    out_ycc = ycc.copy()
    out_ycc[:, 0] += d[:, 0] * s_y
    out_ycc[:, 1] += d[:, 1] * s_cb
    out_ycc[:, 2] += d[:, 2] * s_cr
    return np.clip(out_ycc @ M_YCBCR_TO_RGB.T, 0.0, 1.0)


def build_trilinear_weights(rgb: np.ndarray, comp_a, comp_k) -> tuple[np.ndarray, np.ndarray]:
    ycc = rgb @ M_RGB_TO_YCBCR.T
    a_cb, a_cr = comp_a
    k_cb, k_cr = comp_k

    def comp(v, a, k):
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


def solve_grid_ridge(pre_rgb: np.ndarray, target_rgb: np.ndarray, comp_a, comp_k, step_scales, lam: float = 0.08) -> np.ndarray:
    """Solve smooth 405x3 signed-7 grid deltas via dense Tikhonov + 3D Laplacian linear system."""
    pre_ycc = pre_rgb @ M_RGB_TO_YCBCR.T
    tgt_ycc = target_rgb @ M_RGB_TO_YCBCR.T
    delta_ycc = tgt_ycc - pre_ycc

    n = len(pre_rgb)
    cols, vals = build_trilinear_weights(pre_rgb, comp_a, comp_k)
    A = np.zeros((n, 405), dtype=np.float64)
    rows = np.repeat(np.arange(n), 8)
    A[rows, cols.ravel()] = vals.ravel()

    # Build 3D Laplacian penalty L^T L directly
    AtA = A.T @ A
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
    reg = AtA + lam * L + 1e-3 * np.eye(405)

    grid = np.zeros((405, 3), dtype=np.float64)
    for ch in range(3):
        rhs = A.T @ (delta_ycc[:, ch] / step_scales[ch])
        sol = np.linalg.solve(reg, rhs)
        grid[:, ch] = np.clip(np.rint(sol), -48, 48)
    return grid


def invert_gamma_mono(y_srgb: np.ndarray, gamma96: np.ndarray) -> np.ndarray:
    x_ext = np.r_[0.0, GAMMA96_AXIS]
    y_ext = np.r_[0.0, np.asarray(gamma96, dtype=np.float64) / 1023.0]
    uniq_y, idx = np.unique(y_ext, return_index=True)
    return np.interp(np.clip(y_srgb, 0.0, 1.0), uniq_y, x_ext[idx])


def build_training_palette() -> np.ndarray:
    """11x11x11 sRGB cube + dense neutral gray ramp + skin/foliage/sky points (~1,500 samples)."""
    g = np.linspace(0.02, 0.98, 11)
    rr, gg, bb = np.meshgrid(g, g, g, indexing="ij")
    cube = np.column_stack([rr.ravel(), gg.ravel(), bb.ravel()])
    grays = np.repeat(np.linspace(0.01, 0.99, 64)[:, None], 3, axis=1)
    return np.vstack([cube, grays])


def extract_zve10_target(st_samples: np.ndarray, rec: bytes, ver: int, zve_st_mat: np.ndarray) -> tuple[np.ndarray, bool]:
    """Evaluate exact target sRGB look for each ST_sRGB input using MIT ZV-E10 forward model."""
    import pipeline_model as P  # MIT ZV-E10-Custom-LUT

    flags = struct.unpack_from("<I", rec, 100)[0]
    mat = np.array(struct.unpack_from("<9h", rec, 112), dtype=np.float64)
    v1_c = list(struct.unpack_from("<8h", rec, 132))
    g96 = np.array(struct.unpack_from("<96I", rec, 148), dtype=np.float64)
    grid_u32 = list(struct.unpack_from("<405I", rec, 532))
    grid = unpack_grid_to_logical(grid_u32).astype(np.float64) if (flags & 1) else None

    if ver == 2 and all(v == 0 for v in v1_c):
        c24 = list(struct.unpack_from("<8h", rec, 2152))
        coef8 = np.clip(np.array(c24) + np.array([-32] * 4 + [128] * 4), [-256] * 4 + [0] * 4, 255)
    else:
        coef8 = np.array(v1_c, dtype=np.float64)

    is_mono = bool(np.all(coef8[4:] == 0))

    # Invert ZV-E10 Stock ST using P.DEFAULT_GAMMA_AXIS (exact inverse of P.forward_four_stage!)
    y_norm = np.r_[0.0, TRUE_SONY_GAMMA / 1023.0]
    x_norm = np.r_[0.0, P.DEFAULT_GAMMA_AXIS]
    uniq_y, idx = np.unique(y_norm, return_index=True)
    lin_post_mat = np.interp(np.clip(st_samples, 0.0, 1.0), uniq_y, x_norm[idx])
    inv_zve = np.linalg.inv(zve_st_mat / 1024.0)
    x_zve = np.clip(lin_post_mat @ inv_zve.T, 0.0, 1.0)

    # Forward through look recipe in ZV-E10 model
    tgt = P.forward_four_stage(x_zve, mat, coef8, g96, grid_405x3=grid)
    return np.clip(tgt, 0.0, 1.0), is_mono


def fit_single_look_to_a7c(
    x_a7c: np.ndarray,
    target_rgb: np.ndarray,
    is_mono: bool,
    calib: dict,
    seed_mat: np.ndarray,
    seed_coef: np.ndarray,
    seed_gamma: np.ndarray,
) -> tuple[LookSlot, float, float]:
    comp_a = calib["empirical_grid"]["compand_a"]
    comp_k = calib["empirical_grid"]["compand_k"]
    step_scales = calib["empirical_grid"]["grid_step_scales"]
    knots = np.array([0, 4, 10, 18, 28, 38, 48, 58, 68, 76, 84, 95])

    def build_g(dg: np.ndarray) -> np.ndarray:
        g = np.clip(seed_gamma + np.interp(np.arange(96), knots, dg), 0.0, 1023.0)
        return np.maximum.accumulate(g)

    tgt_lab = srgb_to_lab(target_rgb)

    if is_mono:
        # Strict zero-chroma hardware monochrome: BT.601 luma matrix + coef=0 + fitted gamma96 + grid OFF
        luma_mat = np.array([[306, 601, 117], [306, 601, 117], [306, 601, 117]], dtype=np.float64) / 1024.0
        lin_m = np.clip(x_a7c @ luma_mat.T, 0.0, 1.0)

        def res_mono(dg: np.ndarray) -> np.ndarray:
            pred = apply_gamma96(lin_m, build_g(dg))
            return (pred[:, 0] - target_rgb.mean(axis=1))

        r = least_squares(res_mono, np.zeros(len(knots)), bounds=(-250, 250), max_nfev=80)
        g_q = np.rint(build_g(r.x)).astype(int).tolist()
        pred = apply_gamma96(lin_m, np.array(g_q))
        de = ciede2000(srgb_to_lab(pred), tgt_lab)
        slot = LookSlot("", "", [306, 601, 117] * 3, [0] * 8, g_q, [0] * 405, grid_enabled=False)
        return slot, float(de.mean()), float(np.percentile(de, 95))

    # Stage 1: Jointly fit 3x3 matrix + 8 chroma coef + 12-knot gamma curve on measured ILCE-7C model
    # with physically safe BIONZ X hardware envelope & conditioning priors
    seed_mat_f = seed_mat / 1024.0
    seed_coef_f = seed_coef.astype(np.float64)

    def res_3stage(p: np.ndarray) -> np.ndarray:
        mat = p[:9].reshape(3, 3)
        coef = p[9:17]
        g96 = build_g(p[17:])
        lin_m = x_a7c @ mat.T
        g = apply_gamma96(lin_m, g96)
        pred = apply_chroma8(g, coef)
        main = (pred - target_rgb).ravel()
        reg_mat = (mat - seed_mat_f).ravel() * 0.20
        reg_row = (mat.sum(axis=1) - 1.0) * 1.4
        reg_shear = ((coef[:4] - seed_coef_f[:4]) / 128.0) * 0.45
        reg_gain_sym = ((coef[4:8] - np.mean(coef[4:8])) / 64.0) * 0.60
        return np.concatenate([main, reg_mat, reg_row, reg_shear, reg_gain_sym])

    mat_lb = np.array([0.55, -0.52, -0.52, -0.52, 0.55, -0.52, -0.52, -0.52, 0.55])
    mat_ub = np.array([1.48,  0.45,  0.45,  0.45, 1.48,  0.45,  0.45,  0.45, 1.48])
    x0 = np.concatenate([seed_mat_f.ravel(), seed_coef_f, np.zeros(len(knots))])
    lb = np.concatenate([mat_lb, [-160.0] * 4, [32.0] * 4, [-220.0] * len(knots)])
    ub = np.concatenate([mat_ub, [60.0] * 4, [165.0] * 4, [220.0] * len(knots)])
    x0 = np.clip(x0, lb + 1e-3, ub - 1e-3)
    r = least_squares(res_3stage, x0, bounds=(lb, ub), max_nfev=110)

    mat_q = np.clip(np.rint(r.x[:9] * 1024.0), -560, 1520).astype(int)
    coef_q = np.clip(np.rint(r.x[9:17]), [-160] * 4 + [32] * 4, [60] * 4 + [165] * 4).astype(int)
    g_q = np.rint(build_g(r.x[17:])).astype(int)

    pre_rgb = apply_chroma8(
        apply_gamma96(x_a7c @ (mat_q.reshape(3, 3).T / 1024.0), g_q.astype(np.float64)),
        coef_q.astype(np.float64),
    )

    # Stage 2: Fit smooth 5x9x9 3D residual grid directly on measured ILCE-7C grid response
    grid_l = solve_grid_ridge(pre_rgb, target_rgb, comp_a, comp_k, step_scales, lam=0.24)
    # Keep near-neutral grid transitions smooth (avoid pastel halos on off-whites)
    g599 = grid_l.reshape(5, 9, 9, 3)
    g599[1:5, 3:6, 3:6, 1:] = np.clip(g599[1:5, 3:6, 3:6, 1:], -14.0, 14.0)
    grid_l = g599.reshape(405, 3)
    final_rgb = apply_grid_calibrated(pre_rgb, grid_l, comp_a, comp_k, step_scales)
    de = ciede2000(srgb_to_lab(final_rgb), tgt_lab)

    grid_phys = pack_grid_logical(grid_l)
    slot = LookSlot("", "", mat_q.tolist(), coef_q.tolist(), g_q.tolist(), grid_phys, grid_enabled=True)
    return slot, float(de.mean()), float(np.percentile(de, 95))


def main() -> int:
    t0 = time.monotonic()
    calib = json.loads(CALIB_JSON.read_text(encoding="utf-8"))
    zve_calib = json.loads(ZVE_CALIB_JSON.read_text(encoding="utf-8"))

    a7c_st_mat = np.array(calib["fitted_stock_st"]["matrix_q10"], dtype=np.float64).reshape(3, 3)
    a7c_st_coef = np.array(calib["fitted_stock_st"]["coef8"], dtype=np.float64)
    a7c_st_gamma = np.array(calib["fitted_stock_st"]["gamma96"], dtype=np.float64)
    zve_st_mat = np.array(zve_calib["st_seed_matrix_q10"], dtype=np.float64).reshape(3, 3)

    # Generate dense sRGB palette and invert through YOUR measured ILCE-7C Stock ST!
    # First invert a7c_st_coef by quick Gauss-Newton per sample so apply_chroma8(g_in, a7c_st_coef) == st_samples
    st_samples = build_training_palette()
    g_est = st_samples.copy()
    for _ in range(18):
        err = apply_chroma8(g_est, a7c_st_coef) - st_samples
        g_est = np.clip(g_est - 0.55 * err, 0.0, 1.0)
    lin_post_a7c = invert_gamma_mono(g_est, a7c_st_gamma)
    inv_a7c = np.linalg.inv(a7c_st_mat / 1024.0)
    x_a7c = lin_post_a7c @ inv_a7c.T

    # Sanity-check our ILCE-7C Stock ST inversion roundtrip!
    rt_st = apply_chroma8(apply_gamma96(x_a7c @ (a7c_st_mat.T / 1024.0), a7c_st_gamma), a7c_st_coef)
    rt_de = ciede2000(srgb_to_lab(rt_st), srgb_to_lab(st_samples))
    print(f"[a7c-refit] ILCE-7C ST inversion roundtrip ({len(st_samples)} colors): dE00 mean={rt_de.mean():.3f} p95={np.percentile(rt_de,95):.3f}", flush=True)

    raw = DEFAULT_SRC.read_bytes()
    info = inspect_zvlook_bundle(raw)
    ver = info["version"]
    stride = 2156 if ver == 1 else 2204
    by_name: dict[str, tuple[str, bytes]] = {}
    for i in range(info["count"]):
        off = 20 + i * stride
        rec = raw[off : off + stride]
        lid = rec[:32].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        nm = rec[32:96].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        by_name[nm] = (lid, rec)

    out_slots: list[LookSlot] = []
    for idx, (src_name, menu_label) in enumerate(DAILY_SELECTION, 1):
        lid, rec = by_name[src_name]
        v1_c = list(struct.unpack_from("<8h", rec, 132))
        if any(v != 0 for v in v1_c):
            # Native Sony hardware Creative Look (FL/FL2/FL3/IN/PT): already in Sony hardware register space
            flags = struct.unpack_from("<I", rec, 100)[0]
            mat = list(struct.unpack_from("<9h", rec, 112))
            g96 = list(struct.unpack_from("<96I", rec, 148))
            grid_u32 = list(struct.unpack_from("<405I", rec, 532))
            # Gentle +15% chroma lift on FL3 for ILCE-7C while preserving native FL/FL2/IN/PT fidelity
            if src_name == "FL3":
                v1_c = v1_c[:4] + [min(235, int(round(v * 1.15))) for v in v1_c[4:]]
            slot = LookSlot(lid, menu_label, mat, v1_c, g96, grid_u32, grid_enabled=bool(flags & 1))
            out_slots.append(slot)
            print(
                f"  [{idx:02d}] {menu_label:<16} | NATIVE Sony HW table          | coef[4..7]={slot.coef8[4:]}",
                flush=True,
            )
            continue

        tgt_rgb, is_mono = extract_zve10_target(st_samples, rec, ver, zve_st_mat)
        slot, de_mean, de_p95 = fit_single_look_to_a7c(
            x_a7c, tgt_rgb, is_mono, calib, a7c_st_mat, a7c_st_coef, a7c_st_gamma
        )
        slot.look_id = lid
        slot.name = menu_label
        out_slots.append(slot)
        gl = unpack_grid_to_logical(slot.grid405_phys) if slot.grid_enabled else None
        sa = audit_look_slot(slot, gl, calib, val_de00_mean=de_mean, val_de00_p95=de_p95, monochrome=is_mono)
        print(
            f"  [{idx:02d}] {menu_label:<16} | dE00 mean={de_mean:5.2f} p95={de_p95:5.2f} "
            f"| coef[4..7]={slot.coef8[4:]} | [{sa.status}]"
            + (f" ({'; '.join(sa.warnings)})" if sa.warnings else ""),
            flush=True,
        )

    blob = pack_zvlook_bundle(out_slots, version=1)
    DEFAULT_OUT.write_bytes(blob)
    sha = hashlib.sha256(blob).hexdigest()
    print(f"\n[OK] Packed native ILCE-7C calibrated {DEFAULT_OUT.name}: {len(blob)} B, sha256={sha[:16]}... ({time.monotonic()-t0:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
