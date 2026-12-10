#!/usr/bin/env python3
"""MIT License - Standardized ILCE-7C FW 2.00 LUT/DCP -> ZVLOOK01 Pack Workflow.

Converts 1..14 .cube / .dcp look assets (from CLI files/folders or a JSON manifest)
into a hardware-verified ZVLOOK01 v1 .bin pack ready for SD card /ZVC/ hot-loading
with A7C Look Pack (v1.1).

Built-in safety gates:
  1. Auto-detects Log/Display input space from .cube headers & filenames (or honors overrides).
  2. Fits natively onto empirically calibrated ILCE-7C FW 2.00 ISP with safe hardware bounds.
  3. Audits every slot for matrix/coef/grid envelope, gray-axis neutrality, and black-crush.
  4. Enforces 8.3 uppercase/lowercase-safe filenames required by exFAT libInfraFsys.so.
  5. Optional simulated contact-sheet preview on a real camera JPG before touching the camera.
  6. Optional verified SD card deployment (--deploy-sd E:) with SHA-256 readback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.colorlab.calibrated_fitter import (  # noqa: E402
    DEFAULT_CALIB_PATH,
    CalibratedFitResult,
    fit_look_calibrated,
    forward_a7c_calibrated,
    invert_a7c_st,
    load_a7c_calibration,
    make_source_evaluator,
)
from src.colorlab.lut_io import inspect_zvlook_bundle, pack_zvlook_bundle  # noqa: E402

MAX_SLOTS_PER_PACK = 14
VALID_83_RE = re.compile(r"^[A-Za-z0-9_~-]{1,8}\.[A-Za-z0-9]{1,3}$")


def is_valid_83_filename(name: str) -> bool:
    """Return True iff filename is strictly 8.3 compatible for exFAT Fsys_Open."""
    return bool(VALID_83_RE.match(name)) and name.lower().endswith(".bin")


def sanitize_menu_name(raw: str, max_len: int = 18) -> str:
    """Clean ASCII menu label that fits neatly on the a7C LCD."""
    cleaned = re.sub(r"[^A-Za-z0-9 ._+/\-]", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        cleaned = "Custom Look"
    return cleaned[:max_len].strip()


def sanitize_look_id(raw: str, idx: int) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", raw.lower()).strip("_")
    return (slug[:28] if slug else f"look_{idx:02d}")


def detect_source_defaults(path: Path) -> dict[str, object]:
    """Infer safe (domain, in_space, out_space, auto_ev) defaults from asset type & header."""
    suf = path.suffix.lower()
    if suf == ".dcp":
        return {"domain": "pre-gamma", "in_space": "srgb", "out_space": "srgb", "auto_ev": True}

    header_txt = path.name.lower()
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            head_lines = [f.readline() for _ in range(25)]
        header_txt += "\n" + "\n".join(head_lines).lower()
    except OSError:
        pass

    log_rules: list[tuple[tuple[str, ...], str]] = [
        (("slog3", "s-log3", "sgamut3.cine", "sgamut3-cine"), "slog3-sgamut3-cine"),
        (("slog2", "s-log2"), "slog2-sgamut"),
        (("flog2", "f-log2"), "flog2"),
        (("flog", "f-log"), "flog"),
        (("vlog", "v-log", "vgamut", "v-gamut"), "vlog"),
        (("clog3", "c-log3", "canon log 3"), "clog3"),
        (("nlog", "n-log"), "nlog"),
        (("logc4", "awg4", "alexa35", "alexa 35", "reveal"), "logc4"),
        (("scene-linear", "linear_awg3", "linear-awg3"), "linear-awg3"),
        (("logc3", "logc", "awg3", "k1s1", "arri"), "logc3"),
    ]
    for keywords, sp in log_rules:
        if any(k in header_txt for k in keywords):
            return {"domain": "pre-gamma", "in_space": sp, "out_space": "srgb", "auto_ev": True}

    return {"domain": "display", "in_space": "srgb", "out_space": "srgb", "auto_ev": False}


def collect_specs(args: argparse.Namespace) -> list[dict[str, object]]:
    specs: list[dict[str, object]] = []
    if args.manifest:
        mpath = Path(args.manifest).resolve()
        data = json.loads(mpath.read_text(encoding="utf-8"))
        entries = data["looks"] if isinstance(data, dict) else data
        base_dir = mpath.parent
        for idx, item in enumerate(entries, 1):
            src = Path(item["file"])
            if not src.is_absolute():
                src = (base_dir / src).resolve() if (base_dir / src).exists() else (ROOT / src).resolve()
            auto = detect_source_defaults(src)
            specs.append({
                "file": src,
                "name": sanitize_menu_name(str(item.get("name") or src.stem)),
                "look_id": sanitize_look_id(str(item.get("look_id") or item.get("name") or src.stem), idx),
                "domain": str(item.get("domain", auto["domain"])),
                "in_space": str(item.get("in_space", auto["in_space"])),
                "out_space": str(item.get("out_space", auto["out_space"])),
                "ev_shift": float(item.get("ev_shift", 0.0)),
                "auto_ev": bool(item.get("auto_ev", auto["auto_ev"])),
            })
        return specs

    files: list[Path] = []
    for raw in args.inputs:
        p = Path(raw)
        if p.is_dir():
            for ext in ("*.cube", "*.CUBE", "*.dcp", "*.DCP"):
                files.extend(sorted(p.glob(ext)))
        elif p.is_file():
            files.append(p)
        else:
            raise SystemExit(f"[ERROR] Input not found: {p}")

    # Deduplicate while preserving order
    seen: set[Path] = set()
    uniq_files: list[Path] = []
    for f in files:
        rf = f.resolve()
        if rf not in seen:
            seen.add(rf)
            uniq_files.append(rf)

    for idx, src in enumerate(uniq_files, 1):
        auto = detect_source_defaults(src)
        domain = args.domain or str(auto["domain"])
        in_space = args.in_space or str(auto["in_space"])
        out_space = args.out_space or str(auto["out_space"])
        auto_ev = bool(auto["auto_ev"]) if args.auto_ev is None else bool(args.auto_ev)
        specs.append({
            "file": src,
            "name": sanitize_menu_name(src.stem.replace("_", " ")),
            "look_id": sanitize_look_id(src.stem, idx),
            "domain": domain,
            "in_space": in_space,
            "out_space": out_space,
            "ev_shift": float(args.ev_shift),
            "auto_ev": auto_ev,
        })
    return specs


def render_preview_grid(
    preview_src: Path,
    results: list[CalibratedFitResult],
    calib: dict,
    out_jpg: Path,
) -> None:
    from PIL import Image, ImageDraw

    im = Image.open(preview_src).convert("RGB")
    tw = 480
    th = max(160, int(round(im.height * tw / im.width)))
    base_sm = im.resize((tw, th), Image.Resampling.LANCZOS)
    rgb0 = (np.asarray(base_sm, dtype=np.float64) / 255.0).reshape(-1, 3)
    x_a7c, _ = invert_a7c_st(rgb0, calib)

    tiles: list[tuple[str, Image.Image]] = [("Original ST", base_sm)]
    for idx, res in enumerate(results, 1):
        pred = forward_a7c_calibrated(
            x_a7c,
            res.slot.matrix9,
            res.slot.coef8,
            res.slot.gamma96,
            res.grid_logical if res.slot.grid_enabled else None,
            calib,
        )
        arr = np.clip(np.rint(pred.reshape(th, tw, 3) * 255.0), 0, 255).astype(np.uint8)
        badge = res.safety.status if res.safety else "OK"
        tiles.append((f"{idx:02d} {res.slot.name} [{badge}]", Image.fromarray(arr, "RGB")))

    cols = min(4, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * tw, rows * th), (18, 18, 18))
    draw = ImageDraw.Draw(canvas)
    for i, (label, tile) in enumerate(tiles):
        x = (i % cols) * tw
        y = (i // cols) * th
        canvas.paste(tile, (x, y))
        draw.rectangle([x + 8, y + 8, x + min(tw - 8, 14 + len(label) * 8), y + 34], fill=(0, 0, 0))
        draw.text((x + 14, y + 14), label, fill=(255, 255, 255))
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_jpg, quality=92)


def deploy_to_sd(src_bin: Path, sd_drive: str) -> Path:
    drive = sd_drive.rstrip("\\/")
    if len(drive) == 1:
        drive += ":"
    zvc_dir = Path(drive + "\\") / "ZVC"
    if not Path(drive + "\\").exists():
        raise SystemExit(f"[ERROR] SD card drive not found: {drive}\\")
    zvc_dir.mkdir(parents=True, exist_ok=True)
    dst = zvc_dir / src_bin.name
    shutil.copy2(src_bin, dst)
    src_sha = hashlib.sha256(src_bin.read_bytes()).hexdigest()
    dst_sha = hashlib.sha256(dst.read_bytes()).hexdigest()
    if src_sha != dst_sha:
        raise SystemExit(f"[ERROR] SHA-256 readback mismatch on {dst}: {src_sha} != {dst_sha}")
    print(f"[SD] Verified copy -> {dst} ({dst.stat().st_size} B, sha256={dst_sha[:16]}...)")
    return dst


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Convert 1..14 .cube/.dcp looks into a hardware-audited ILCE-7C ZVLOOK01 .bin pack"
    )
    ap.add_argument("inputs", nargs="*", help="One or more .cube/.dcp files or folders")
    ap.add_argument("--manifest", type=Path, help="Optional JSON manifest describing looks & color spaces")
    ap.add_argument("--out", "-o", type=Path, required=True, help="Output .bin path (8.3 filename, e.g. out/03_fuji.bin)")
    ap.add_argument("--calib", type=Path, default=DEFAULT_CALIB_PATH, help="ILCE-7C calibration JSON path")
    ap.add_argument("--domain", choices=("display", "linear-srgb", "pre-gamma"), default=None, help="Override input domain")
    ap.add_argument("--in-space", default=None, help="Override input color space (srgb, vlog, slog3-sgamut3-cine, flog, ...)")
    ap.add_argument("--out-space", default=None, help="Override output color space (default: srgb)")
    ap.add_argument("--ev-shift", type=float, default=0.0, help="Manual linear EV trim (stops)")
    ap.add_argument("--auto-ev", dest="auto_ev", action="store_true", default=None, help="Force auto-EV gray50 alignment")
    ap.add_argument("--no-auto-ev", dest="auto_ev", action="store_false", help="Disable auto-EV gray50 alignment")
    ap.add_argument("--preview-image", type=Path, default=None, help="Optional reference JPG to render simulated preview grid")
    ap.add_argument("--deploy-sd", default=None, help="Optional SD drive letter (e.g. E:) to copy & SHA-256 verify into \\ZVC\\")
    ap.add_argument("--allow-non-83", action="store_true", help="Allow non-8.3 output filename (NOT recommended for exFAT SD)")
    ap.add_argument("--force", action="store_true", help="Write/deploy even if a slot fails the hardware safety audit")
    args = ap.parse_args(argv)

    if not args.manifest and not args.inputs:
        ap.error("Provide at least one .cube/.dcp file/folder or --manifest")

    if not args.allow_non_83 and not is_valid_83_filename(args.out.name):
        stem8 = re.sub(r"[^A-Za-z0-9_-]", "", args.out.stem)[:8] or "03_pack"
        raise SystemExit(
            f"[ERROR] Output filename '{args.out.name}' is NOT 8.3 safe for exFAT SD cards!\n"
            f"        Sony libInfraFsys.so rejects filenames >8.3 on exFAT with 0x80000041.\n"
            f"        Use e.g.: --out {args.out.parent / (stem8 + '.bin')} (or pass --allow-non-83)."
        )

    specs = collect_specs(args)
    if not specs:
        raise SystemExit("[ERROR] No .cube or .dcp files found.")
    if len(specs) > MAX_SLOTS_PER_PACK:
        raise SystemExit(
            f"[ERROR] Found {len(specs)} looks, but each .bin pack holds at most {MAX_SLOTS_PER_PACK} slots.\n"
            f"        Split them into multiple 8.3 packs (v1.1 supports up to 13 packs = 182 looks)."
        )

    t0 = time.monotonic()
    calib = load_a7c_calibration(args.calib)
    print(f"[convert] Calibration: {calib['camera']} ({args.calib.name})")
    print(f"[convert] Converting {len(specs)} look(s) -> {args.out}")

    results: list[CalibratedFitResult] = []
    report_looks: list[dict[str, object]] = []
    failed_slots: list[str] = []

    for idx, spec in enumerate(specs, 1):
        src = Path(spec["file"])
        if not src.is_file():
            raise SystemExit(f"[ERROR] Missing look asset: {src}")
        eval_fn, eff_ev = make_source_evaluator(
            src,
            calib,
            domain=str(spec["domain"]),
            in_space=str(spec["in_space"]),
            out_space=str(spec["out_space"]),
            ev_shift=float(spec["ev_shift"]),
            auto_ev=bool(spec["auto_ev"]),
        )
        res = fit_look_calibrated(
            eval_fn,
            look_id=str(spec["look_id"]),
            name=str(spec["name"]),
            calib=calib,
            effective_ev_shift=eff_ev,
            max_nfev=120,
        )
        results.append(res)
        sa = res.safety
        status = sa.status if sa else "PASS"
        if status == "FAIL":
            failed_slots.append(f"Slot {idx:02d} ({res.slot.name}): {', '.join(sa.warnings)}")
        print(
            f"  [{idx:02d}] {res.slot.name:<18} | {str(spec['domain']):<9} {str(spec['in_space']):<12} "
            f"ev={eff_ev:+.2f} | dE00={res.val_de00_mean:4.2f} (p95={res.val_de00_p95:4.2f}) "
            f"| gray={res.gray_max_chroma:.4f} | [{status}]"
            + (f" ({'; '.join(sa.warnings)})" if sa and sa.warnings else ""),
            flush=True,
        )
        report_looks.append({
            "slot": idx,
            "look_id": res.slot.look_id,
            "name": res.slot.name,
            "source_file": str(src),
            "domain": spec["domain"],
            "in_space": spec["in_space"],
            "out_space": spec["out_space"],
            "effective_ev_shift": eff_ev,
            "val_de00_mean": round(res.val_de00_mean, 3),
            "val_de00_p95": round(res.val_de00_p95, 3),
            "gray_max_chroma": round(res.gray_max_chroma, 4),
            "matrix9": res.slot.matrix9,
            "coef8": res.slot.coef8,
            "safety": {
                "status": sa.status,
                "warnings": sa.warnings,
                "mat_range": [sa.mat_min, sa.mat_max],
                "coef_gain_asym": sa.coef_gain_asym,
                "grid_max_abs": sa.grid_max_abs,
                "near_neutral_grid_max": sa.near_neutral_grid_max,
                "scene_clip_lo_pct": sa.scene_clip_lo_pct,
            } if sa else None,
            "patch_preview": res.patch_preview,
        })

    if failed_slots and not args.force:
        print("\n[BLOCKED] Hardware safety audit FAILED for:", file=sys.stderr)
        for msg in failed_slots:
            print(f"  - {msg}", file=sys.stderr)
        print("Check --in-space / --domain (or re-run with --force to override).", file=sys.stderr)
        return 2

    blob = pack_zvlook_bundle([r.slot for r in results], version=1)
    info = inspect_zvlook_bundle(blob)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(blob)
    sha = hashlib.sha256(blob).hexdigest()

    report_path = args.out.with_name(args.out.stem + "_report.json")
    report = {
        "bundle_file": str(args.out),
        "size_bytes": len(blob),
        "sha256": sha,
        "bundle_info": info,
        "looks": report_looks,
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"\n[OK] Packed {args.out} ({len(blob)} B, {info['count']} slots, "
        f"crc32={info['file_crc32']}, sha256={sha[:16]}..., {time.monotonic() - t0:.1f}s)"
    )
    print(f"[OK] Report -> {report_path}")

    if args.preview_image:
        prev_out = args.out.with_name(args.out.stem + "_preview.jpg")
        render_preview_grid(args.preview_image, results, calib, prev_out)
        print(f"[OK] Visual preview -> {prev_out}")

    if args.deploy_sd:
        deploy_to_sd(args.out, args.deploy_sd)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
