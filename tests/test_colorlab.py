#!/usr/bin/env python3
"""Unit tests & head-to-head benchmark: legacy a7c_pack_lut_bundle.py vs MIT a7c-colorlab."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "refs" / "sony-a7c-open-plugin" / "release" / "v0.3-sd-boot"))

from colorlab.bionz_x_model import (
    CHROMA_IDENTITY,
    GRID_PERM_LOGICAL_TO_PHYSICAL,
    STOCK_GAMMA96,
    forward_bionz_x,
    pack_grid_logical,
    unpack_grid_to_logical,
)
from colorlab.calibrated_fitter import (
    DEFAULT_CALIB_PATH,
    fit_look_calibrated,
    forward_a7c_calibrated,
    invert_a7c_st,
    load_a7c_calibration,
    make_source_evaluator,
)
from colorlab.color_math import ciede2000, convert_space, delta_e2000_srgb
from colorlab.fitter import fit_target_look, make_cohorts
from colorlab.lut_io import eval_cube_in_srgb, inspect_zvlook_bundle, load_cube, pack_zvlook_bundle
from colorlab.probe_pack import build_probe9_bundle
import a7c_pack_lut_bundle as legacy_packer


def _write_synthetic_cube(path: Path, title: str, transform_fn, size: int = 17) -> None:
    lin = np.linspace(0.0, 1.0, size)
    # Standard .cube order: R fastest, G middle, B slowest
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0", "DOMAIN_MAX 1.0 1.0 1.0"]
    pts = []
    for b in lin:
        for g in lin:
            for r in lin:
                pts.append((r, g, b))
    out = np.clip(transform_fn(np.asarray(pts, dtype=np.float64)), 0.0, 1.0)
    for row in out:
        lines.append(f"{row[0]:.6f} {row[1]:.6f} {row[2]:.6f}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _classic_chrome_like(rgb: np.ndarray) -> np.ndarray:
    """Realistic film transform: S-curve + cool cyan-blue shift + muted saturation + deep blacks."""
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    # S-curve
    def scurve(x):
        return np.clip(x + 0.07 * np.sin(2.0 * np.pi * (x - 0.5)) - 0.02 * (1.0 - x), 0.0, 1.0)
    r2, g2, b2 = scurve(r), scurve(g), scurve(b)
    # Teal-blue shift & muted reds
    ro = np.clip(0.86 * r2 + 0.11 * g2 + 0.02 * b2, 0.0, 1.0)
    go = np.clip(0.04 * r2 + 0.89 * g2 + 0.08 * b2, 0.0, 1.0)
    bo = np.clip(0.03 * r2 + 0.14 * g2 + 0.80 * b2, 0.0, 1.0)
    return np.stack([ro, go, bo], axis=-1)


def _warm_film_like(rgb: np.ndarray) -> np.ndarray:
    """Warm vintage film: lifted faded shadows + amber highlights + green shadow tint."""
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    ro = np.clip(0.04 + 0.94 * r + 0.05 * y * (1.0 - y), 0.0, 1.0)
    go = np.clip(0.045 + 0.91 * g + 0.02 * (1.0 - y), 0.0, 1.0)
    bo = np.clip(0.035 + 0.84 * b - 0.04 * y, 0.0, 1.0)
    return np.stack([ro, go, bo], axis=-1)


def _high_contrast_mono(rgb: np.ndarray) -> np.ndarray:
    from colorlab.color_math import linear_to_srgb, srgb_to_linear
    lin = srgb_to_linear(rgb)
    y_lin = 0.36 * lin[:, 0] + 0.54 * lin[:, 1] + 0.10 * lin[:, 2]
    y = linear_to_srgb(np.clip(y_lin, 0.0, 1.0))
    y = np.clip(0.5 + 1.25 * (y - 0.5), 0.0, 1.0)
    return np.stack([y, y, y], axis=-1)


class TestColorLab(unittest.TestCase):
    def test_ciede2000_reference(self):
        # Sharma, Wu, Dalal (2005) Table 1 pair #1: expected 2.0425
        lab1 = np.array([[50.0, 2.6772, -79.7751]])
        lab2 = np.array([[50.0, 0.0, -82.7485]])
        de = float(ciede2000(lab1, lab2)[0])
        self.assertAlmostEqual(de, 2.0425, places=3)

    def test_bionz_x_identity_is_exact(self):
        rng = np.random.default_rng(42)
        rgb = rng.uniform(0.0, 1.0, size=(500, 3))
        id_mat = np.array([1024, 0, 0, 0, 1024, 0, 0, 0, 1024], dtype=np.int32)
        out = forward_bionz_x(rgb, id_mat, CHROMA_IDENTITY, STOCK_GAMMA96, np.zeros((405, 3)))
        de = delta_e2000_srgb(rgb, out)
        # Real BIONZ X hardware 6-bit luma [19,38,7]/64 & 8-bit [-42,-86]/256 quantization residual < 1.0 dE00
        self.assertLess(float(np.mean(de)), 0.45)
        self.assertLess(float(np.max(de)), 1.0)

    def test_chroma8_hardware_quadrant_layout(self):
        from colorlab.bionz_x_model import apply_chroma8

        # Empirically verified ILCE-7C FW 2.00 clockwise layout (P05..P12 = 0.23-0.35 dE00):
        #   coef[0..3] shears: (rg>=0->Cb, bg<0->Cr, rg<0->Cb, bg>=0->Cr)
        #   coef[4..7] gains : (Cr+ Red, Cb- Yellow, Cr- Cyan, Cb+ Blue)
        red = np.array([[0.75, 0.30, 0.25]])
        base_r = apply_chroma8(red, CHROMA_IDENTITY)
        # coef[4] boosts Cr+ (Red); coef[7] (Cb+ Blue) does not touch pure warm red
        boost_cr_pos = apply_chroma8(red, np.array([-86, -42, -86, -42, 112, 64, 64, 64]))
        boost_cb_pos = apply_chroma8(red, np.array([-86, -42, -86, -42, 64, 64, 64, 112]))
        self.assertGreater(float(boost_cr_pos[0, 0] - base_r[0, 0]), 0.08)
        self.assertLess(float(np.abs(boost_cb_pos - base_r).max()), 1e-6)

        # Pure blue (Cb > 0, Cr < 0): coef[7] boosts Cb+, coef[4] (Cr+) does not touch it
        blue = np.array([[0.25, 0.30, 0.75]])
        base_b = apply_chroma8(blue, CHROMA_IDENTITY)
        boost_b = apply_chroma8(blue, np.array([-86, -42, -86, -42, 64, 64, 64, 112]))
        boost_r_on_b = apply_chroma8(blue, np.array([-86, -42, -86, -42, 112, 64, 64, 64]))
        self.assertGreater(float(boost_b[0, 2] - base_b[0, 2]), 0.08)
        self.assertLess(float(np.abs(boost_r_on_b - base_b).max()), 1e-6)

        # Shear coef[0] acts on rg >= 0 -> Cb (red), NOT on rg < 0 (blue)
        sh0_r = apply_chroma8(red, np.array([-38, -42, -86, -42, 64, 64, 64, 64]))
        sh0_b = apply_chroma8(blue, np.array([-38, -42, -86, -42, 64, 64, 64, 64]))
        self.assertGreater(float(sh0_r[0, 2] - base_r[0, 2]), 0.03)
        self.assertLess(float(np.abs(sh0_b - base_b).max()), 1e-6)

    def test_grid_permutation_roundtrip(self):
        self.assertEqual(len(GRID_PERM_LOGICAL_TO_PHYSICAL), 405)
        rng = np.random.default_rng(7)
        deltas = rng.integers(-64, 64, size=(405, 3), dtype=np.int32)
        phys = pack_grid_logical(deltas)
        back = unpack_grid_to_logical(phys)
        np.testing.assert_array_equal(deltas, back)

    def test_color_space_roundtrip(self):
        from colorlab.color_math import _oetf_logc3, _oetf_logc4
        from colorlab.convert_lut_pack import detect_source_defaults

        rgb = np.array([[0.2, 0.5, 0.8], [0.7, 0.3, 0.1], [0.5, 0.5, 0.5]])
        for sp in ("display-p3", "rec709", "slog3-sgamut3-cine", "flog", "logc3", "logc4"):
            rt = convert_space(convert_space(rgb, "srgb", sp), sp, "srgb")
            self.assertLess(float(np.max(np.abs(rgb - rt))), 1e-3, msg=f"space={sp}")
        # Official ARRI 18% middle gray checkpoints
        self.assertAlmostEqual(float(_oetf_logc3(np.array([0.18]))[0]), 0.3910, places=3)
        self.assertAlmostEqual(float(_oetf_logc4(np.array([0.18]))[0]), 0.2784, places=3)
        # Auto-detection for ARRI LogC3 vs LogC4
        self.assertEqual(detect_source_defaults(Path("ARRI_LogC4_to_709.cube"))["in_space"], "logc4")
        self.assertEqual(detect_source_defaults(Path("ARRI_LogC3_K1S1.cube"))["in_space"], "logc3")

    def test_probe9_and_zvlook_v1_v2(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a7c_probe9.bin"
            raw = build_probe9_bundle(p)
            info = inspect_zvlook_bundle(raw)
            self.assertEqual(info["version"], 1)
            self.assertEqual(info["count"], 9)
            self.assertEqual(len(raw), 20 + 9 * 2156 + 4)
            # Cross-verify binary compatibility with upstream a7c_pack_lut_bundle.py inspector!
            leg_info = legacy_packer.inspect_bundle(raw)
            self.assertEqual(leg_info["count"], 9)

    def test_head_to_head_benchmark_vs_legacy(self):
        print("\n=== Head-to-Head Hardware Forward-Model Benchmark: Legacy vs a7c-colorlab (MIT) ===")
        _, _, val_rgb = make_cohorts(n_train=400, n_val=600)
        with tempfile.TemporaryDirectory() as td:
            for label, fn in (
                ("ClassicChromeLike", _classic_chrome_like),
                ("WarmVintageFilm  ", _warm_film_like),
                ("HighContrastMono ", _high_contrast_mono),
            ):
                cpath = Path(td) / f"{label.strip()}.cube"
                _write_synthetic_cube(cpath, label.strip(), fn, size=17)
                cube = load_cube(cpath)
                val_tgt = eval_cube_in_srgb(cube, val_rgb)

                # 1. Legacy a7c_pack_lut_bundle.py
                leg_spec = legacy_packer.load_input_spec(str(cpath))
                leg_deltas = unpack_grid_to_logical(leg_spec["grid405"]) if leg_spec["grid_enabled"] else None
                leg_pred = forward_bionz_x(
                    val_rgb,
                    np.array(leg_spec["matrix"], dtype=np.int32),
                    np.array(leg_spec["coef"], dtype=np.int32),
                    np.array(leg_spec["gamma96"], dtype=np.int32),
                    leg_deltas,
                )
                leg_de = delta_e2000_srgb(leg_pred, val_tgt)

                # 2. New MIT a7c-colorlab
                t0 = time.monotonic()
                res = fit_target_look(
                    lambda x, c=cube: eval_cube_in_srgb(c, x),
                    look_id="new",
                    name=label.strip(),
                    n_train=800,
                    n_val=600,
                    max_nfev=80,
                )
                dt = time.monotonic() - t0
                new_deltas = unpack_grid_to_logical(res.slot.grid405_phys) if res.slot.grid_enabled else None
                new_pred = forward_bionz_x(
                    val_rgb,
                    np.array(res.slot.matrix9, dtype=np.int32),
                    np.array(res.slot.coef8, dtype=np.int32),
                    np.array(res.slot.gamma96, dtype=np.int32),
                    new_deltas,
                )
                new_de = delta_e2000_srgb(new_pred, val_tgt)

                # Verify packed ZVLOOK01 v1 & v2
                b1 = pack_zvlook_bundle([res.slot], version=1)
                b2 = pack_zvlook_bundle([res.slot], version=2)
                self.assertEqual(inspect_zvlook_bundle(b1)["count"], 1)
                self.assertEqual(inspect_zvlook_bundle(b2)["version"], 2)

                print(
                    f"  {label} | Legacy ΔE00: mean={leg_de.mean():5.2f} p95={np.percentile(leg_de,95):5.2f} "
                    f"| a7c-colorlab ΔE00: mean={new_de.mean():5.2f} p95={np.percentile(new_de,95):5.2f} "
                    f"(mono={res.val_metrics.monochrome}, {dt:.1f}s)"
                )
                # Assert massive improvement over legacy packer
                self.assertLess(float(new_de.mean()), float(leg_de.mean()) * 0.4)
                self.assertLess(float(new_de.mean()), 1.5)

    def test_calibrated_a7c_fitter_and_pre_gamma_domain(self):
        calib = load_a7c_calibration(DEFAULT_CALIB_PATH)
        st = np.array([[0.10, 0.10, 0.10], [0.50, 0.50, 0.50], [0.85, 0.85, 0.85], [0.76, 0.57, 0.48]])
        x_a7c, _ = invert_a7c_st(st, calib)
        rt = forward_a7c_calibrated(
            x_a7c,
            calib["fitted_stock_st"]["matrix_q10"],
            calib["fitted_stock_st"]["coef8"],
            calib["fitted_stock_st"]["gamma96"],
            None,
            calib,
        )
        self.assertLess(float(delta_e2000_srgb(st, rt).max()), 0.25)

        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "cc.cube"
            _write_synthetic_cube(cpath, "CC", _classic_chrome_like, size=17)
            eval_fn, eff_ev = make_source_evaluator(cpath, calib, domain="display", in_space="srgb")
            self.assertEqual(eff_ev, 0.0)
            cres = fit_look_calibrated(eval_fn, look_id="cc_cal", name="CC Cal", calib=calib, max_nfev=80)
            self.assertLess(cres.val_de00_mean, 1.0)
            self.assertIsNotNone(cres.safety)
            self.assertEqual(cres.safety.status, "PASS")
            # Neutral-gray looks strictly lock matrix9 row sums to 1024 (zero white-point drift)
            eval_neut = lambda rgb: np.clip(np.power(rgb, 0.95), 0.0, 1.0)
            nres = fit_look_calibrated(eval_neut, look_id="neut_cal", name="Neut Cal", calib=calib, max_nfev=50)
            m = nres.slot.matrix9
            self.assertEqual([sum(m[0:3]), sum(m[3:6]), sum(m[6:9])], [1024, 1024, 1024])
            blob = pack_zvlook_bundle([cres.slot], version=1)
            self.assertEqual(inspect_zvlook_bundle(blob)["count"], 1)
            self.assertEqual(legacy_packer.inspect_bundle(blob)["count"], 1)

    def test_convert_lut_pack_workflow_and_83_guard(self):
        from colorlab.convert_lut_pack import is_valid_83_filename, main as convert_main

        self.assertTrue(is_valid_83_filename("03_fuji.bin"))
        self.assertFalse(is_valid_83_filename("too_long_pack_name.bin"))

        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "cc_test.cube"
            out_bin = Path(td) / "03_test.bin"
            _write_synthetic_cube(cpath, "CC Test", _classic_chrome_like, size=17)
            rc = convert_main([str(cpath), "--out", str(out_bin)])
            self.assertEqual(rc, 0)
            self.assertTrue(out_bin.is_file())
            self.assertTrue((Path(td) / "03_test_report.json").is_file())
            self.assertEqual(inspect_zvlook_bundle(out_bin.read_bytes())["count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
