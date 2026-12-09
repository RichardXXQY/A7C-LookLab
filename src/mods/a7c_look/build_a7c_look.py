#!/usr/bin/env python3
"""Build MIT open-source A7CLookPick.mod, A7CLookPack.mod, and A7CLookTune.mod for Sony ILCE-7C FW 2.00.

Outputs into out/:
  - A7CLookPick.mod  (SMOD v2 radio-list look picker, 1..14 looks)
  - A7CLookPack.mod  (SMOD v2 radio-list SD /ZVC/ pack switcher via libInfraFsys.so RLC1,
                      up to 13 packs = 182 looks + live Scan /ZVC List pack-name refresh)
  - A7CLookTune.mod  (SMOD v2 pure 6-row live 6-axis look tuner, zero RLC1, Mod OFF = reset)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent.parent
BXR = ROOT / "refs" / "bionz-x-research"
MLV2_DIR = BXR / "tools" / "native_camera" / "mlv2"
MOD_DIR = Path(__file__).resolve().parent
LAYOUT = ROOT / "src" / "mods" / "reference_layout_ilce7c_fw200.txt"
BUILD_DIR = ROOT / "build" / "a7c_look"
OUT_DIR = ROOT / "out"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BXR))

from src.colorlab.lut_io import inspect_zvlook_bundle
from tools.research.pack_mod import extract_elf_text, fnv1a_32
from tools.research.pack_mod_v2 import read_layout, reloc_table

SMOD_MAGIC = 0x444F4D53
FLAG_RELOC = 4
FLAG_SUBMENU = 32
SUBMENU_MAGIC = 0x554E4D53
SUBMENU_FLAG_RADIO = 1
SUBMENU_MAX_OPTS = 6

EXPECTED_FSYS_RELOC_VALS = {
    0x074bd8a1,  # Fsys_GetMountDrives
    0x074bed1d,  # Fsys_FindFirst
    0x074bef09,  # Fsys_FindNext
    0x074c3411,  # Fsys_Open
    0x074bdf1d,  # Fsys_Read
    0x074bde55,  # Fsys_Close
}


def run(cmd: list[str], cwd: Path | None = None, capture: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    tmp_dir = BUILD_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env["ZIG_GLOBAL_CACHE_DIR"] = str(BUILD_DIR / "zig-cache")
    env["ZIG_LOCAL_CACHE_DIR"] = str(BUILD_DIR / "zig-local")
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    print("+", " ".join(str(x) for x in cmd), flush=True)
    if capture:
        return subprocess.run(cmd, check=True, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True)
    return subprocess.run(cmd, check=True, cwd=str(cwd) if cwd else None, env=env)


def _ascii_trim(name: str, max_len: int) -> bytes:
    cleaned = "".join(ch if 0x20 <= ord(ch) < 0x7F else "?" for ch in name)
    return cleaned.encode("ascii")[:max_len]


def pack_radio_smod_v2(
    elf_path: Path,
    mod_name: str,
    on_sym: str,
    off_sym: str,
    cfg_sym: str,
    bss_size: int,
    radio_names: list[str],
    out_path: Path,
    reloc_layout: Path | None = None,
    expected_reloc_lib: str | None = None,
    expected_reloc_vals: set[int] | None = None,
) -> dict:
    """Pack a position-independent SMOD v2 radio-list mod (with optional RLC1 relocation trailer)."""
    if not (2 <= len(radio_names) <= 15):
        raise ValueError(f"Radio list must have 2..15 choices, got {len(radio_names)}")
    elf_bytes = elf_path.read_bytes()
    _, code, syms = extract_elf_text(elf_bytes, 0)
    for sym in (on_sym, off_sym, cfg_sym):
        if sym not in syms or not (syms[sym] & 1):
            raise ValueError(f"Missing or non-Thumb symbol {sym!r} in {elf_path}")

    rlc_blob = b""
    rlc_report: list[dict] = []
    rlc_libs: dict = {}
    if reloc_layout is not None:
        rlc_blob, rlc_report, rlc_libs = reloc_table(code, elf_bytes, read_layout(reloc_layout), [])
        if expected_reloc_lib is not None and set(rlc_libs.keys()) != {expected_reloc_lib}:
            raise RuntimeError(f"Unexpected RLC1 libraries in {out_path.name}: {set(rlc_libs.keys())!r}")
        if expected_reloc_vals is not None:
            got_vals = {int(w["value"], 16) for w in rlc_report}
            if not got_vals or not got_vals.issubset(expected_reloc_vals):
                raise RuntimeError(
                    f"Unexpected RLC1 targets in {out_path.name}: {[hex(v) for v in sorted(got_vals)]}"
                )

    chunks = [radio_names[i : i + SUBMENU_MAX_OPTS] for i in range(0, len(radio_names), SUBMENU_MAX_OPTS)]
    smnu = bytearray(
        struct.pack(
            "<IBBHI",
            SUBMENU_MAGIC,
            len(chunks),
            0,  # bss_cfg_off = 0
            SUBMENU_FLAG_RADIO,
            syms[cfg_sym],
        )
    )
    for ci, chunk in enumerate(chunks):
        lbl = f"List {ci + 1}".encode("ascii").ljust(24, b"\x00")
        opt_blob = bytearray(SUBMENU_MAX_OPTS * 18)
        for oi, opt_name in enumerate(chunk):
            ob = _ascii_trim(opt_name, 17)
            opt_blob[oi * 18 : oi * 18 + len(ob)] = ob
        smnu += struct.pack("<BB2x24s", len(chunk), 0, lbl) + opt_blob
    smnu += struct.pack("<I", fnv1a_32(bytes(smnu)))

    flags = FLAG_SUBMENU | (FLAG_RELOC if rlc_blob else 0)
    hdr = struct.pack(
        "<III32sIIIIII",
        SMOD_MAGIC,
        2,
        flags,
        _ascii_trim(mod_name, 31).ljust(32, b"\x00"),
        len(code),
        fnv1a_32(code),
        bss_size,
        syms[on_sym],
        syms[off_sym],
        0,  # hook_count
    )
    blob = hdr + code + rlc_blob + bytes(smnu)
    out_path.write_bytes(blob)
    info = {
        "name": mod_name,
        "file": str(out_path),
        "code_bytes": len(code),
        "size": len(blob),
        "radio": len(radio_names),
        "reloc_libs": rlc_libs,
        "reloc_words": rlc_report,
        "sha256": hashlib.sha256(blob).hexdigest(),
    }
    print(
        f"[OK] Packed {out_path.name}: {len(blob)} B "
        f"(code={len(code)} B, radio={len(radio_names)}, reloc={len(rlc_report)}, "
        f"sha256={info['sha256'][:16]}...)"
    )
    return info


def load_radio_names(bundle_path: Path | None) -> list[str]:
    names = ["Original (OFF)"]
    if bundle_path and bundle_path.is_file():
        info = inspect_zvlook_bundle(bundle_path.read_bytes())
        for slot in info["slots"][:14]:
            label = slot["name"] or slot["id"] or f"Look {slot['index']:02d}"
            names.append(label[:17])
        return names
    for i in range(1, 15):
        names.append(f"Look {i:02d}")
    return names


def main() -> int:
    ap = argparse.ArgumentParser(description="Build MIT A7CLookPick.mod, A7CLookPack.mod, and A7CLookTune.mod")
    ap.add_argument(
        "--bundle",
        type=Path,
        default=OUT_DIR / "a7c_daily_14.bin",
        help="Optional ZVLOOK01 .bin bundle whose slot names populate A7CLookPick.mod",
    )
    ap.add_argument(
        "--pick-out",
        type=Path,
        default=OUT_DIR / "A7CLookPick.mod",
        help="Output path for the radio look-picker mod",
    )
    ap.add_argument("--pick-only", action="store_true", help="Only build the radio picker mod")
    args = ap.parse_args()

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    cc = [
        py, "-m", "ziglang", "cc",
        "-target", "thumb-linux-gnueabi",
        "-mcpu=cortex_a5",
        "-mfloat-abi=softfp",
        "-Xclang", "-target-feature", "-Xclang", "+no-movt",
        "-Xclang", "-target-feature", "-Xclang", "-neon",
        "-Os", "-fpie", "-fvisibility=hidden", "-fdirect-access-external-data",
        "-ffreestanding", "-fno-builtin", "-nostdlib",
        "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-fno-stack-protector", "-fomit-frame-pointer",
        "-Wall", "-Wextra", "-Werror",
    ]
    ld = [py, "-m", "ziglang", "ld.lld", "--build-id=none", "-T", str(MLV2_DIR / "mod_v2.ld")]

    # 1. Compile & pack A7CLookPick.mod (radio look picker, zero RLC1)
    pick_o = BUILD_DIR / "a7c_look_pick.o"
    pick_elf = BUILD_DIR / "a7c_look_pick.elf"
    run(cc + ["-c", str(MOD_DIR / "a7c_look_pick.c"), "-o", str(pick_o)])
    run(ld + [str(pick_o), "-o", str(pick_elf)])
    radio_names = load_radio_names(args.bundle)
    pack_radio_smod_v2(
        elf_path=pick_elf,
        mod_name="A7C Look",
        on_sym="a7clook_pick_on",
        off_sym="a7clook_pick_off",
        cfg_sym="a7clook_pick_cfg",
        bss_size=32,
        radio_names=radio_names,
        out_path=args.pick_out,
    )
    if args.pick_only:
        return 0

    # 2. Compile & pack A7CLookPack.mod (dedicated SD /ZVC/ pack switcher via libInfraFsys.so RLC1)
    pack_o = BUILD_DIR / "a7c_look_pack.o"
    pack_elf = BUILD_DIR / "a7c_look_pack.elf"
    run(cc + ["-c", str(MOD_DIR / "a7c_look_pack.c"), "-o", str(pack_o)])
    run(ld + [str(pack_o), "-o", str(pack_elf)])
    default_pack_names = ["Keep Current", "Scan /ZVC List"] + [f"Pack {i:02d}" for i in range(1, 14)]
    pack_info = pack_radio_smod_v2(
        elf_path=pack_elf,
        mod_name="A7C Look Pack",
        on_sym="a7clook_pack_on",
        off_sym="a7clook_pack_off",
        cfg_sym="a7clook_pack_cfg",
        bss_size=49152,
        radio_names=default_pack_names,
        out_path=OUT_DIR / "A7CLookPack.mod",
        reloc_layout=LAYOUT,
        expected_reloc_lib="libInfraFsys.so",
        expected_reloc_vals=EXPECTED_FSYS_RELOC_VALS,
    )
    (BUILD_DIR / "pack_mod_report.json").write_text(json.dumps(pack_info, indent=2), encoding="utf-8")

    # 3. Compile & pack A7CLookTune.mod (pure 6-axis live tuner, zero RLC1, Mod Status OFF = reset)
    tune_o = BUILD_DIR / "a7c_look_tune.o"
    tune_elf = BUILD_DIR / "a7c_look_tune.elf"
    run(cc + ["-c", str(MOD_DIR / "a7c_look_tune.c"), "-o", str(tune_o)])
    run(ld + [str(tune_o), "-o", str(tune_elf)])
    tune_res = run(
        [
            py, "-m", "tools.research.pack_mod_v2",
            "--elf", str(tune_elf),
            "--name", "A7C Look Tune",
            "--on", "a7clook_tune_on",
            "--off", "a7clook_tune_off",
            "--bss", "32",
            "--submenu-bss-off", "0",
            "--submenu-cfg", "a7clook_tune_cfg",
            "--submenu-item", "Strength:0:100%|80%|60%|40%|20%|10%",
            "--submenu-item", "Contrast:0:0|+2|+5|+9|-5|-2",
            "--submenu-item", "Saturation:0:0|+2|+5|+9|-5|-2",
            "--submenu-item", "Highlights:0:0|-3|-6|-9|+3|+6",
            "--submenu-item", "Shadows:0:0|+3|+6|+9|-3|-6",
            "--submenu-item", "Fade:0:0|2|4|6|8|9",
            "--out", str(OUT_DIR / "A7CLookTune.mod"),
        ],
        cwd=BXR,
        capture=True,
    )
    print(tune_res.stdout)
    (BUILD_DIR / "tune_pack.json").write_text(tune_res.stdout, encoding="utf-8")
    tune_blob = (OUT_DIR / "A7CLookTune.mod").read_bytes()
    print(
        f"[OK] Packed A7CLookTune.mod: {len(tune_blob)} B "
        f"(pure 6-axis, 0 RLC1, sha256={hashlib.sha256(tune_blob).hexdigest()[:16]}...)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
