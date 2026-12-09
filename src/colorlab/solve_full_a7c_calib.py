#!/usr/bin/env python3
"""MIT License - Full IMX410 CMOS + BIONZ X FW 2.00 Calibration Solver from 15-shot 09_cal14.bin shoot."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.bionz_x_model import M_RGB_TO_YCBCR, M_YCBCR_TO_RGB  # noqa: E402
from src.colorlab.color_math import ciede2000, srgb_to_lab  # noqa: E402
from src.colorlab.probe_pack_full14 import TRUE_SONY_GAMMA, build_true_sony_gamma_axis  # noqa: E402

AX = build_true_sony_gamma_axis()
AX_EXT = np.r_[0.0, AX]


def apply_g_true(lin: np.ndarray, g96: np.ndarray) -> np.ndarray:
    y = np.r_[0.0, np.asarray(g96, dtype=np.float64) / 1023.0]
    return np.sign(lin) * np.interp(np.abs(lin), AX_EXT, y)


def inv_g_true(y_srgb: np.ndarray, g96: np.ndarray) -> np.ndarray:
    y = np.r_[0.0, np.asarray(g96, dtype=np.float64) / 1023.0]
    uy, idx = np.unique(y, return_index=True)
    return np.interp(np.clip(y_srgb, 0.0, 1.0), uy, AX_EXT[idx])


def apply_chroma8_a7c(rgb: np.ndarray, coef8: np.ndarray) -> np.ndarray:
    """Empirically verified Sony ILCE-7C FW 2.00 clockwise 8-term chroma stage.

    Verified via single-variable hardware probes P05..P12 (DSC07814..DSC07821):
      coef[0]: rg >= 0 -> Cb shear (BT.601 neutral: -86)
      coef[1]: bg <  0 -> Cr shear (BT.601 neutral: -42)
      coef[2]: rg <  0 -> Cb shear (BT.601 neutral: -86)
      coef[3]: bg >= 0 -> Cr shear (BT.601 neutral: -42)
      coef[4]: Cr >= 0 gain (Red,    neutral: 64)
      coef[5]: Cb <  0 gain (Yellow, neutral: 64)
      coef[6]: Cr <  0 gain (Cyan,   neutral: 64)
      coef[7]: Cb >= 0 gain (Blue,   neutral: 64)
    """
    c = np.asarray(coef8, dtype=np.float64)
    sh = c[:4] / 256.0
    gn = c[4:8] / 128.0
    R, G, B = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    Y = (19.0 * R + 38.0 * G + 7.0 * B) / 64.0
    rg = R - G
    bg = B - G
    cb = bg + np.where(rg >= 0.0, sh[0], sh[2]) * rg
    cr = rg + np.where(bg >= 0.0, sh[3], sh[1]) * bg
    cr = np.clip(cr * np.where(cr >= 0.0, gn[0], gn[2]), -0.5, 0.5)
    cb = np.clip(cb * np.where(cb >= 0.0, gn[3], gn[1]), -0.5, 0.5)
    return np.clip(
        np.stack([Y + 1.402 * cr, Y - 0.714136 * cr - 0.344136 * cb, Y + 1.772 * cb], axis=-1),
        0.0,
        1.0,
    )


def invert_chroma8_a7c(rgb: np.ndarray, coef8: np.ndarray, iters: int = 16) -> np.ndarray:
    g = np.asarray(rgb, dtype=np.float64).copy()
    for _ in range(iters):
        err = apply_chroma8_a7c(g, coef8) - rgb
        g = np.clip(g - 0.55 * err, 0.0, 1.0)
    return g


def read_sony_uncompressed_arw(path: Path) -> dict[str, object]:
    """Read uncompressed 14-bit Sony ILCE-7C IMX410 Bayer RAW directly from TIFF SubIFD."""
    buf = path.read_bytes()
    if buf[:2] != b"II":
        raise ValueError("Not little-endian TIFF/ARW")

    def parse_ifd(off: int) -> dict[int, tuple[int, int, int, bytes]]:
        n = struct.unpack_from("<H", buf, off)[0]
        out = {}
        type_sz = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8, 11: 4, 12: 8}
        for i in range(n):
            e = off + 2 + i * 12
            tag, typ, cnt = struct.unpack_from("<HHI", buf, e)
            val_raw = buf[e + 8 : e + 12]
            sz = type_sz.get(typ, 1) * cnt
            if sz <= 4:
                data = val_raw[:sz]
            else:
                voff = struct.unpack("<I", val_raw)[0]
                data = buf[voff : voff + sz]
            out[tag] = (typ, cnt, struct.unpack("<I", val_raw)[0], data)
        return out

    ifd0 = parse_ifd(struct.unpack_from("<I", buf, 4)[0])
    sub_off = struct.unpack("<I", ifd0[330][3][:4])[0]
    sub = parse_ifd(sub_off)
    w = struct.unpack("<I", sub[256][3][:4])[0] if sub[256][0] == 4 else struct.unpack("<H", sub[256][3][:2])[0]
    h = struct.unpack("<I", sub[257][3][:4])[0] if sub[257][0] == 4 else struct.unpack("<H", sub[257][3][:2])[0]
    bps = struct.unpack("<H", sub[258][3][:2])[0]
    comp = struct.unpack("<H", sub[259][3][:2])[0]
    strip_off = struct.unpack("<I", sub[273][3][:4])[0]
    strip_bc = struct.unpack("<I", sub[279][3][:4])[0]
    bl = list(struct.unpack(f"<{sub[50714][1]}H", sub[50714][3])) if 50714 in sub else [512, 512, 512, 512]
    if 50717 in sub:
        wl_d = sub[50717][3]
        wl = struct.unpack("<I", wl_d[:4])[0] if len(wl_d) >= 4 else struct.unpack("<H", wl_d[:2])[0]
    else:
        wl = 16383
    if comp != 1 or strip_bc != w * h * 2:
        raise ValueError(f"Expected uncompressed 16-bit ARW, got comp={comp} {w}x{h} bc={strip_bc}")
    bayer = np.frombuffer(buf, dtype="<u2", count=w * h, offset=strip_off).reshape(h, w)
    # Sony ILCE-7C IMX410 CFA is RGGB: R=(0,0), Gr=(0,1), Gb=(1,0), B=(1,1)
    r = bayer[0::2, 0::2].astype(np.float64) - bl[0]
    gr = bayer[0::2, 1::2].astype(np.float64) - bl[1]
    gb = bayer[1::2, 0::2].astype(np.float64) - bl[2]
    b = bayer[1::2, 1::2].astype(np.float64) - bl[3]
    g = 0.5 * (gr + gb)
    scale = float(wl - np.mean(bl))
    rgb_half = np.clip(np.stack([r, g, b], axis=-1) / scale, 0.0, 1.0)
    # Crop active 6000x4000 -> half-res 3000x2000 centered
    hh, ww, _ = rgb_half.shape
    dy = (hh - 2000) // 2
    dx = (ww - 3000) // 2
    if dy >= 0 and dx >= 0:
        rgb_half = rgb_half[dy : dy + 2000, dx : dx + 3000]
    return {
        "width": w,
        "height": h,
        "bits_per_sample": bps,
        "black_level": bl,
        "white_level": wl,
        "rgb_half": rgb_half,
    }


def main() -> int:
    folder = ROOT / "backups" / "calib_full14_20261209"
    jpgs = [folder / f"DSC0{n}.JPG" for n in range(7809, 7824)]
    frames = [
        np.asarray(Image.open(p).resize((600, 400), Image.Resampling.BILINEAR), dtype=np.float64) / 255.0
        for p in jpgs
    ]

    # Sample stratified flat interior pixels
    base = frames[1]
    h, w, _ = base.shape
    gx = np.abs(base[:, 2:, :] - base[:, :-2, :]).max(axis=2)
    gy = np.abs(base[2:, :, :] - base[:-2, :, :]).max(axis=2)
    grad = np.zeros((h, w))
    grad[:, 1:-1] = np.maximum(grad[:, 1:-1], gx)
    grad[1:-1, :] = np.maximum(grad[1:-1, :], gy)
    mask = grad < 0.012
    mask[:24, :] = mask[-24:, :] = mask[:, :24] = mask[:, -24:] = False
    luma = 0.299 * base[:, :, 0] + 0.587 * base[:, :, 1] + 0.114 * base[:, :, 2]
    mask &= (luma > 0.03) & (luma < 0.96)
    ys, xs = np.nonzero(mask)
    rng = np.random.default_rng(42)
    sel = rng.choice(len(ys), size=min(6000, len(ys)), replace=False)
    ys, xs = ys[sel], xs[sel]

    S = [fr[ys, xs] for fr in frames]
    f0_st, f1_base, f2_mrg, f3_mneg, f4_gam = S[0], S[1], S[2], S[3], S[4]
    f13_grid, f14_fact = S[13], S[14]

    # Note: P01 Base used old CHROMA_IDENTITY [-42, -86, -42, -86, 64, 64, 64, 64]
    # Invert P01 Base through EXACT ILCE-7C apply_chroma8_a7c -> pre-chroma RGB g_base -> pre-gamma linear x_pre!
    p01_coef = np.array([-42, -86, -42, -86, 64, 64, 64, 64], dtype=np.float64)
    g_base = invert_chroma8_a7c(f1_base, p01_coef)
    x_pre = inv_g_true(g_base, TRUE_SONY_GAMMA)

    # 1. Verify ALL 8 single-variable coef probes P05..P12!
    print("=== 1. VERIFYING EXACT ILCE-7C CLOCKWISE COEF[0..7] ON ALL 8 PROBES ===")
    coef_verif = {}
    probe_coefs = [
        ("P05_C0_Sh0", [6, -86, -42, -86, 64, 64, 64, 64]),
        ("P06_C1_Sh1", [-42, -38, -42, -86, 64, 64, 64, 64]),
        ("P07_C2_Sh2", [-42, -86, 6, -86, 64, 64, 64, 64]),
        ("P08_C3_Sh3", [-42, -86, -42, -38, 64, 64, 64, 64]),
        ("P09_C4_G0", [-42, -86, -42, -86, 112, 64, 64, 64]),
        ("P10_C5_G1", [-42, -86, -42, -86, 64, 112, 64, 64]),
        ("P11_C6_G2", [-42, -86, -42, -86, 64, 64, 112, 64]),
        ("P12_C7_G3", [-42, -86, -42, -86, 64, 64, 64, 112]),
    ]
    for i, (pname, cf) in enumerate(probe_coefs):
        pred = apply_chroma8_a7c(g_base, np.array(cf, dtype=np.float64))
        de = ciede2000(srgb_to_lab(pred), srgb_to_lab(S[5 + i]))
        coef_verif[pname] = {"de00_mean": round(float(de.mean()), 3), "de00_p95": round(float(np.percentile(de, 95)), 3)}
        print(f"  {pname:12s}: dE00 mean={de.mean():.3f}  p95={np.percentile(de,95):.3f}")

    # 2. Verify Matrix P02, P03, Gamma P04, and P14 FactST using exact x_pre + apply_chroma8_a7c!
    print("\n=== 2. VERIFYING MATRIX (P02/P03), GAMMA (P04), AND FACTORY ST SEED (P14) ===")
    M_rg = np.array([[768, 256, 0], [0, 1024, 0], [0, 0, 1024]], dtype=np.float64) / 1024.0
    M_neg = np.array([[1280, -256, 0], [0, 1280, -256], [-256, 0, 1280]], dtype=np.float64) / 1024.0
    M_fst = np.array([[1241, -205, -12], [62, 1116, -154], [30, -251, 1245]], dtype=np.float64) / 1024.0
    g_ev = np.clip(np.rint(np.interp(AX * (2.0 ** -0.5), AX_EXT, np.r_[0.0, TRUE_SONY_GAMMA])), 0, 1023)

    for tag, pred, meas in [
        ("P02_MatRG", apply_chroma8_a7c(apply_g_true(np.clip(x_pre @ M_rg.T, 0, 1), TRUE_SONY_GAMMA), p01_coef), f2_mrg),
        ("P03_MatNeg(clip)", apply_chroma8_a7c(apply_g_true(np.clip(x_pre @ M_neg.T, 0, 1), TRUE_SONY_GAMMA), p01_coef), f3_mneg),
        ("P03_MatNeg(sign)", apply_chroma8_a7c(apply_g_true(x_pre @ M_neg.T, TRUE_SONY_GAMMA), p01_coef), f3_mneg),
        ("P04_GamAxis", apply_chroma8_a7c(apply_g_true(x_pre, g_ev), p01_coef), f4_gam),
        ("P14_FactST", apply_chroma8_a7c(apply_g_true(np.clip(x_pre @ M_fst.T, 0, 1), TRUE_SONY_GAMMA), p01_coef), f14_fact),
    ]:
        de = ciede2000(srgb_to_lab(pred), srgb_to_lab(meas))
        print(f"  {tag:18s}: dE00 mean={de.mean():.3f}  p95={np.percentile(de,95):.3f}")

    # 3. Solve Stage 4 5x9x9 Grid companding & step scales from full-brightness P13 GridRmp!
    ramp = np.zeros((405, 3), dtype=np.float64)
    for yi in range(5):
        for cbi in range(9):
            for cri in range(9):
                ramp[yi * 81 + cbi * 9 + cri] = [(yi - 2) * 8.0, (cbi - 4) * 6.0, (cri - 4) * 6.0]

    def apply_grid_p(rgb_in: np.ndarray, grid_l: np.ndarray, p: np.ndarray) -> np.ndarray:
        a_cb, a_cr, k_cb, k_cr, s_y, s_cb, s_cr = p
        ycc = rgb_in @ M_RGB_TO_YCBCR.T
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
        oy = ycc.copy()
        oy[:, 0] += d[:, 0] * s_y
        oy[:, 1] += d[:, 1] * s_cb
        oy[:, 2] += d[:, 2] * s_cr
        return np.clip(oy @ M_YCBCR_TO_RGB.T, 0.0, 1.0)

    res_g = least_squares(
        lambda p: (apply_grid_p(f1_base, ramp, p) - f13_grid).ravel(),
        np.array([0.26, 0.25, 2.72, 2.74, 0.0039, 0.0039, 0.0039]),
        bounds=([0.05, 0.05, 0.05, 0.05, 0.0005, 0.0005, 0.0005], [2.0, 2.0, 15.0, 15.0, 0.02, 0.02, 0.02]),
        max_nfev=100,
    )
    de_grid = ciede2000(srgb_to_lab(apply_grid_p(f1_base, ramp, res_g.x)), srgb_to_lab(f13_grid))
    print("\n=== 3. FULL-BRIGHTNESS STAGE 4 5x9x9 GRID (P13 GridRmp) ===")
    print(f"  compand_a={np.round(res_g.x[:2],4).tolist()} compand_k={np.round(res_g.x[2:4],4).tolist()} steps={np.round(res_g.x[4:7],6).tolist()}")
    print(f"  P13 GridRmp dE00: mean={de_grid.mean():.3f}  p95={np.percentile(de_grid,95):.3f}")

    # 4. Fit EXACT ILCE-7C Stock ST (x_pre -> Orig ST) with STRICT row_sum == 1024 on matrix9!
    knots = np.array([0, 4, 10, 18, 28, 38, 48, 58, 68, 76, 84, 95])

    def build_st_mat(off6: np.ndarray) -> np.ndarray:
        # Parameterize 6 off-diagonals; diagonals = 1.0 - sum(off-diagonals) -> EXACT row_sum == 1.000 (1024)!
        m01, m02, m10, m12, m20, m21 = off6
        return np.array([
            [1.0 - m01 - m02, m01, m02],
            [m10, 1.0 - m10 - m12, m12],
            [m20, m21, 1.0 - m20 - m21],
        ], dtype=np.float64)

    def build_st_g(dg: np.ndarray) -> np.ndarray:
        return np.maximum.accumulate(np.clip(TRUE_SONY_GAMMA + np.interp(np.arange(96), knots, dg), 0.0, 1023.0))

    def res_st(p: np.ndarray) -> np.ndarray:
        M = build_st_mat(p[:6])
        cf = p[6:14]
        g96 = build_st_g(p[14:])
        pred = apply_chroma8_a7c(apply_g_true(np.clip(x_pre @ M.T, 0.0, 1.0), g96), cf)
        return (pred - f0_st).ravel()

    x0 = np.concatenate([
        [-0.20, -0.01, 0.06, -0.15, 0.03, -0.24],
        [-86.0, -42.0, -86.0, -42.0, 64.0, 64.0, 64.0, 64.0],
        np.zeros(len(knots)),
    ])
    lb = np.concatenate([[-0.6] * 6, [-160.0] * 4, [24.0] * 4, [-120.0] * len(knots)])
    ub = np.concatenate([[0.6] * 6, [80.0] * 4, [160.0] * 4, [120.0] * len(knots)])
    rst = least_squares(res_st, x0, bounds=(lb, ub), max_nfev=150)

    # Quantize with EXACT integer row_sum == 1024!
    M_f = build_st_mat(rst.x[:6]) * 1024.0
    mat_q = np.rint(M_f).astype(int)
    for row in range(3):
        mat_q[row, row] = 1024 - int(mat_q[row].sum() - mat_q[row, row])
    st_mat_q10 = mat_q.ravel().tolist()
    st_coef8 = np.rint(rst.x[6:14]).astype(int).tolist()
    st_gamma96 = np.rint(build_st_g(rst.x[14:])).astype(int).tolist()
    pred_st = apply_chroma8_a7c(
        apply_g_true(np.clip(x_pre @ (np.array(st_mat_q10).reshape(3, 3).T / 1024.0), 0.0, 1.0), np.array(st_gamma96)),
        np.array(st_coef8),
    )
    de_st = ciede2000(srgb_to_lab(pred_st), srgb_to_lab(f0_st))
    print("\n=== 4. FITTED ILCE-7C FW 2.00 STOCK ST (EXACT row_sum=1024) ===")
    print(f"  matrix_q10 = {st_mat_q10} (row_sums={[sum(st_mat_q10[:3]), sum(st_mat_q10[3:6]), sum(st_mat_q10[6:9])]})")
    print(f"  coef8      = {st_coef8}")
    print(f"  gamma96[0,16,32,48,64,80,95] = {[st_gamma96[i] for i in (0,16,32,48,64,80,95)]}")
    print(f"  Stock ST fit dE00: mean={de_st.mean():.3f}  p95={np.percentile(de_st,95):.3f}")

    # 5. Decode IMX410 14-bit uncompressed ARW (DSC07810.ARW -> P01 Base x_pre!)
    print("\n=== 5. IMX410 14-BIT UNCOMPRESSED RAW -> PRE-STYLE LINEAR MATRIX (DSC07810.ARW -> P01 Base) ===")
    arw_info = read_sony_uncompressed_arw(folder / "DSC07810.ARW")
    raw_im = Image.fromarray(np.clip(arw_info["rgb_half"] * 65535.0, 0, 65535).astype(np.uint16)[:, :, 0])
    # Downsample float64 half-res (2000x3000) to exact 400x600 by 5x5 block average (zero interpolation bias!)
    rh = arw_info["rgb_half"]
    raw_600 = rh.reshape(400, 5, 600, 5, 3).mean(axis=(1, 3))
    s_raw = raw_600[ys, xs]
    # Solve 3x3 sensor->pre_style linear matrix M_imx: s_raw @ M_imx.T == x_pre
    M_imx, _, _, _ = np.linalg.lstsq(s_raw, x_pre, rcond=None)
    M_imx = M_imx.T
    pred_x_from_raw = np.clip(s_raw @ M_imx.T, 0.0, 1.0)
    pred_p01_from_raw = apply_chroma8_a7c(apply_g_true(pred_x_from_raw, TRUE_SONY_GAMMA), p01_coef)
    pred_st_from_raw = apply_chroma8_a7c(
        apply_g_true(np.clip(pred_x_from_raw @ (np.array(st_mat_q10).reshape(3, 3).T / 1024.0), 0.0, 1.0), np.array(st_gamma96)),
        np.array(st_coef8),
    )
    de_raw_p01 = ciede2000(srgb_to_lab(pred_p01_from_raw), srgb_to_lab(f1_base))
    de_raw_st = ciede2000(srgb_to_lab(pred_st_from_raw), srgb_to_lab(f0_st))
    print(f"  ARW geometry: {arw_info['width']}x{arw_info['height']} {arw_info['bits_per_sample']}-bit, black={arw_info['black_level']}, white={arw_info['white_level']}")
    print(f"  IMX410 -> pre-style 3x3:\n{np.round(M_imx, 4)}")
    print(f"  RAW -> P01 Base dE00: mean={de_raw_p01.mean():.3f}  p95={np.percentile(de_raw_p01,95):.3f}")
    print(f"  RAW -> Orig ST  dE00: mean={de_raw_st.mean():.3f}  p95={np.percentile(de_raw_st,95):.3f}")

    # Save upgraded calibration v2 JSON!
    out_json = ROOT / "docs" / "a7c_fw200_calibration.json"
    report = {
        "schema": "a7c-fw200-calibration/2",
        "camera": "ILCE-7C FW 2.00 (39119_05.2021111501)",
        "sensor": "Sony IMX410 24.2MP 14-bit BSI CMOS",
        "num_samples": int(len(ys)),
        "frame_names": [p.name for p in jpgs],
        "gamma_axis_exponents": [2, 2, 3, 4, 4, 4, 4, 3, 3],
        "chroma_layout": {
            "order": "clockwise-90deg",
            "shears": ["rg>=0->Cb", "bg<0->Cr", "rg<0->Cb", "bg>=0->Cr"],
            "gains": ["Cr>=0 (Red)", "Cb<0 (Yellow)", "Cr<0 (Cyan)", "Cb>=0 (Blue)"],
            "identity_coef8": [-86, -42, -86, -42, 64, 64, 64, 64],
            "single_variable_probes": coef_verif,
        },
        "matrix_verification": {
            "row_major": True,
            "p02_mat_rg_de00_mean": round(float(ciede2000(srgb_to_lab(apply_chroma8_a7c(apply_g_true(np.clip(x_pre @ M_rg.T, 0, 1), TRUE_SONY_GAMMA), p01_coef)), srgb_to_lab(f2_mrg)).mean()), 3),
            "p03_mat_neg_de00_mean": round(float(ciede2000(srgb_to_lab(apply_chroma8_a7c(apply_g_true(np.clip(x_pre @ M_neg.T, 0, 1), TRUE_SONY_GAMMA), p01_coef)), srgb_to_lab(f3_mneg)).mean()), 3),
        },
        "gamma96_verification": {
            "p04_gam_axis_m05ev_de00_mean": round(float(ciede2000(srgb_to_lab(apply_chroma8_a7c(apply_g_true(x_pre, g_ev), p01_coef)), srgb_to_lab(f4_gam)).mean()), 3),
        },
        "fitted_stock_st": {
            "matrix_q10": st_mat_q10,
            "coef8": st_coef8,
            "gamma96": st_gamma96,
            "de00_mean": round(float(de_st.mean()), 3),
            "de00_p95": round(float(np.percentile(de_st, 95)), 3),
        },
        "empirical_grid": {
            "compand_a": [round(float(res_g.x[0]), 4), round(float(res_g.x[1]), 4)],
            "compand_k": [round(float(res_g.x[2]), 4), round(float(res_g.x[3]), 4)],
            "grid_step_scales": [round(float(v), 6) for v in res_g.x[4:7]],
            "ramp3d_de00_mean": round(float(de_grid.mean()), 3),
            "ramp3d_de00_p95": round(float(np.percentile(de_grid, 95)), 3),
        },
        "imx410_sensor": {
            "raw_dimensions": [arw_info["width"], arw_info["height"]],
            "black_level": arw_info["black_level"],
            "white_level": arw_info["white_level"],
            "sensor_to_pre_style_matrix": [[round(float(v), 5) for v in row] for row in M_imx.tolist()],
            "raw_to_p01_de00_mean": round(float(de_raw_p01.mean()), 3),
            "raw_to_orig_st_de00_mean": round(float(de_raw_st.mean()), 3),
        },
    }
    out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\n[OK] Wrote upgraded museum-grade calibration -> {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
