#!/usr/bin/env python3
"""CLI for a7c-colorlab: fit .cube/.dcp to ZVLOOK01, export paired .dcp, generate probe pack."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .calibrated_fitter import (
    fit_look_calibrated,
    load_a7c_calibration,
    make_source_evaluator,
)
from .color_math import COLOR_SPACES
from .fitter import fit_target_look
from .lut_io import (
    eval_cube_in_srgb,
    eval_dcp_in_srgb,
    export_paired_dcp,
    inspect_zvlook_bundle,
    load_cube,
    pack_zvlook_bundle,
)
from .probe_pack import build_probe9_bundle


def cmd_fit(args: argparse.Namespace) -> int:
    calib = load_a7c_calibration(args.calib) if args.calib else None
    slots = []
    report = []
    for idx, spec in enumerate(args.inputs, 1):
        if "::" in spec:
            fpath, name = spec.split("::", 1)
        else:
            fpath, name = spec, Path(spec).stem
        p = Path(fpath)
        look_id = f"a7c_{idx:02d}_{p.stem[:20]}"

        if calib is not None:
            eval_fn, eff_ev = make_source_evaluator(
                p,
                calib,
                domain=args.domain,
                in_space=args.in_space,
                out_space=args.out_space,
                ev_shift=args.ev_shift,
                auto_ev=args.auto_ev,
            )
            print(
                f"[fit:calib] {p.name} -> {name!r} (domain={args.domain}, in={args.in_space}, ev={eff_ev:+.2f})...",
                flush=True,
            )
            cres = fit_look_calibrated(
                eval_fn,
                look_id=look_id,
                name=name,
                calib=calib,
                effective_ev_shift=eff_ev,
                max_nfev=70 if args.fast else 110,
            )
            slots.append(cres.slot)
            print(
                f"            val ΔE00: mean={cres.val_de00_mean:.2f} p95={cres.val_de00_p95:.2f} "
                f"grayChroma={cres.gray_max_chroma:.4f} gray50={cres.gray50_luma_pred:.3f} mono={cres.monochrome}",
                flush=True,
            )
            entry = {
                "id": look_id,
                "name": name,
                "source": str(p),
                "domain": args.domain,
                "in_space": args.in_space,
                "effective_ev_shift": eff_ev,
                "val_mean_de00": round(cres.val_de00_mean, 3),
                "val_p95_de00": round(cres.val_de00_p95, 3),
                "gray_max_chroma": round(cres.gray_max_chroma, 4),
                "gray50_luma_pred": round(cres.gray50_luma_pred, 3),
                "monochrome": cres.monochrome,
            }
        else:
            if p.suffix.lower() == ".cube":
                cube = load_cube(p)
                eval_fn = lambda rgb, c=cube: eval_cube_in_srgb(
                    c, rgb, in_space=args.in_space, out_space=args.out_space, ev_shift=args.ev_shift
                )
            elif p.suffix.lower() == ".dcp":
                eval_fn = lambda rgb, dp=p: eval_dcp_in_srgb(dp, rgb, ev_shift=args.ev_shift)
            else:
                raise SystemExit(f"Unsupported input format: {p}")

            print(f"[fit] {p.name} -> {name!r} (ev_shift={args.ev_shift:+.2f})...", flush=True)
            res = fit_target_look(eval_fn, look_id=look_id, name=name, joint_polish=not args.fast)
            slots.append(res.slot)
            vm = res.val_metrics
            print(
                f"      val ΔE00: base={vm.baseline_mean_de00:.2f} -> 3-stage={vm.stage3_mean_de00:.2f} "
                f"-> 4-stage={vm.stage4_mean_de00:.2f} (p95={vm.stage4_p95_de00:.2f}, mono={vm.monochrome})",
                flush=True,
            )
            entry = {
                "id": look_id,
                "name": name,
                "source": str(p),
                "val_mean_de00": round(vm.stage4_mean_de00, 3),
                "val_p95_de00": round(vm.stage4_p95_de00, 3),
                "monochrome": vm.monochrome,
            }
        if args.base_dcp and args.dcp_out_dir:
            dcp_out = Path(args.dcp_out_dir) / f"{p.stem}_ILCE7C.dcp"
            export_paired_dcp(Path(args.base_dcp), eval_fn, dcp_out, profile_name=f"a7C {name}")
            entry["paired_dcp"] = str(dcp_out)
        report.append(entry)

    out_bin = Path(args.output)
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    raw = pack_zvlook_bundle(slots, version=args.version)
    out_bin.write_bytes(raw)
    info = inspect_zvlook_bundle(raw)
    print(f"[OK] Wrote {out_bin} ({len(raw)} B, v{info['version']}, count={info['count']}, fp={info['content_fingerprint']})")
    if args.report:
        Path(args.report).write_text(json.dumps({"bundle": info, "looks": report}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    info = inspect_zvlook_bundle(Path(args.bundle).read_bytes())
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    out = Path(args.output)
    raw = build_probe9_bundle(out)
    info = inspect_zvlook_bundle(raw)
    print(f"[OK] Generated 9-slot a7C probe bundle: {out} ({len(raw)} B, fp={info['content_fingerprint']})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="a7c-colorlab (MIT) — Perceptual BIONZ X LUT/DCP engine for ILCE-7C")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pf = sub.add_parser("fit", help="Fit 1..18 .cube/.dcp files into a ZVLOOK01 .bin bundle")
    pf.add_argument("--output", "-o", required=True, help="Output ZVLOOK01 .bin path")
    pf.add_argument("--version", type=int, choices=(1, 2), default=1, help="ZVLOOK01 schema version (1=a7C v1, 2=coef24)")
    pf.add_argument("--in-space", choices=sorted(COLOR_SPACES.keys()), default="srgb")
    pf.add_argument("--out-space", choices=sorted(COLOR_SPACES.keys()), default="srgb")
    pf.add_argument("--ev-shift", type=float, default=0.0, help="Optional linear EV exposure trim (e.g. -0.35)")
    pf.add_argument("--calib", default="", help="Optional ILCE-7C calibration JSON (e.g. docs/a7c_fw200_calibration.json)")
    pf.add_argument("--domain", choices=("display", "pre-gamma"), default="display", help="Input domain when --calib is set")
    pf.add_argument("--auto-ev", action="store_true", help="Auto-align middle-gray 0.50 -> 0.50 when --calib is set")
    pf.add_argument("--base-dcp", default="", help="Optional ILCE-7C Camera ST .dcp template for paired Lightroom DCP export")
    pf.add_argument("--dcp-out-dir", default="", help="Directory for paired .dcp files")
    pf.add_argument("--fast", action="store_true", help="Skip alternating joint polish")
    pf.add_argument("--report", default="", help="Optional JSON metrics report output")
    pf.add_argument("inputs", nargs="+", help="Input .cube/.dcp paths (optional 'path::Display Name')")
    pf.set_defaults(func=cmd_fit)

    pi = sub.add_parser("inspect", help="Validate & inspect a ZVLOOK01 .bin bundle")
    pi.add_argument("bundle", help="Path to .bin bundle")
    pi.set_defaults(func=cmd_inspect)

    pp = sub.add_parser("probe-pack", help="Generate 9-slot a7C hardware characterization bundle")
    pp.add_argument("--output", "-o", default="out/a7c_probe9.bin")
    pp.set_defaults(func=cmd_probe)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
