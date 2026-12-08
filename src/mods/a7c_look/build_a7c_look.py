#!/usr/bin/env python3
"""Build MIT open-source A7CLookPick.mod and A7CLookTune.mod for Sony ILCE-7C FW 2.00.

Outputs into out/:
  - A7CLookPick.mod  (SMOD v2 radio-list look picker with 1-tap auto-close)
  - A7CLookTune.mod  (SMOD v2 8-row live 6-axis + SD /ZVC hot-import controller)
"""

from __future__ import annotations

import argparse
import hashlib
import os
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent.parent
BXR = ROOT / "refs" / "bionz-x-research"
MLV2_DIR = BXR / "tools" / "native_camera" / "mlv2"
MOD_DIR = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "build" / "a7c_look"
OUT_DIR = ROOT / "out"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BXR))

from src.colorlab.lut_io import inspect_zvlook_bundle
from tools.research.pack_mod import extract_elf_text, fnv1a_32

SMOD_MAGIC = 0x444F4D53
FLAG_SUBMENU = 32
SUBMENU_MAGIC = 0x554E4D53
SUBMENU_FLAG_RADIO = 1
SUBMENU_FLAG_AUTO_CLOSE = 2
SUBMENU_MAX_OPTS = 6


def run(cmd: list[str], cwd: Path | None = None) -> None:
    env = dict(os.environ)
    tmp_dir = BUILD_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env["ZIG_GLOBAL_CACHE_DIR"] = str(BUILD_DIR / "zig-cache")
    env["ZIG_LOCAL_CACHE_DIR"] = str(BUILD_DIR / "zig-local")
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    print("+", " ".join(str(x) for x in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=str(cwd) if cwd else None, env=env)


def _ascii_trim(name: str, max_len: int) -> bytes:
    # Keep printable ASCII so Sony's ASCII menu label font never renders missing glyphs.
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
) -> None:
    """Pack a position-independent SMOD v2 radio-list mod with auto-close."""
    if not (2 <= len(radio_names) <= 15):
        raise ValueError(f"Radio list must have 2..15 choices, got {len(radio_names)}")
    _, code, syms = extract_elf_text(elf_path.read_bytes(), 0)
    for sym in (on_sym, off_sym, cfg_sym):
        if sym not in syms or not (syms[sym] & 1):
            raise ValueError(f"Missing or non-Thumb symbol {sym!r} in {elf_path}")

    # Split radio_names into chunks of up to 6 SmodSubmenuItem entries
    chunks = [radio_names[i : i + SUBMENU_MAX_OPTS] for i in range(0, len(radio_names), SUBMENU_MAX_OPTS)]
    smnu = bytearray(
        struct.pack(
            "<IBBHI",
            SUBMENU_MAGIC,
            len(chunks),
            0,  # bss_cfg_off = 0
            SUBMENU_FLAG_RADIO,  # Keep focus in Look list (avoid Sony Tab-1 jump); half-press shutter shoots immediately
            syms[cfg_sym],
        )
    )
    for ci, chunk in enumerate(chunks):
        lbl = f"Looks {ci + 1}".encode("ascii").ljust(24, b"\x00")
        opt_blob = bytearray(SUBMENU_MAX_OPTS * 18)
        for oi, opt_name in enumerate(chunk):
            ob = _ascii_trim(opt_name, 17)
            opt_blob[oi * 18 : oi * 18 + len(ob)] = ob
        smnu += struct.pack("<BB2x24s", len(chunk), 0, lbl) + opt_blob
    smnu += struct.pack("<I", fnv1a_32(bytes(smnu)))

    hdr = struct.pack(
        "<III32sIIIIII",
        SMOD_MAGIC,
        2,
        FLAG_SUBMENU,
        _ascii_trim(mod_name, 31).ljust(32, b"\x00"),
        len(code),
        fnv1a_32(code),
        bss_size,
        syms[on_sym],
        syms[off_sym],
        0,  # hook_count
    )
    blob = hdr + code + bytes(smnu)
    out_path.write_bytes(blob)
    print(
        f"[OK] Packed {out_path.name}: {len(blob)} B "
        f"(code={len(code)} B, radio={len(radio_names)}, sha256={hashlib.sha256(blob).hexdigest()[:16]}...)"
    )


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
    ap = argparse.ArgumentParser(description="Build MIT A7CLookPick.mod and A7CLookTune.mod")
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

    # 1. Compile & pack A7CLookPick.mod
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

    # 2. Compile & pack A7CLookTune.mod
    tune_o = BUILD_DIR / "a7c_look_tune.o"
    tune_elf = BUILD_DIR / "a7c_look_tune.elf"
    run(cc + ["-c", str(MOD_DIR / "a7c_look_tune.c"), "-o", str(tune_o)])
    run(ld + [str(tune_o), "-o", str(tune_elf)])
    run(
        [
            py, "-m", "tools.research.pack_mod_v2",
            "--elf", str(tune_elf),
            "--name", "A7C Look Tune",
            "--on", "a7clook_tune_on",
            "--off", "a7clook_tune_off",
            "--bss", "45056",
            "--submenu-bss-off", "0",
            "--submenu-cfg", "a7clook_tune_cfg",
            "--submenu-item", "Strength:0:100%|80%|60%|40%|20%|10%",
            "--submenu-item", "Contrast:0:0|+2|+5|+9|-5|-2",
            "--submenu-item", "Saturation:0:0|+2|+5|+9|-5|-2",
            "--submenu-item", "Highlights:0:0|-3|-6|-9|+3|+6",
            "--submenu-item", "Shadows:0:0|+3|+6|+9|-3|-6",
            "--submenu-item", "Fade:0:0|2|4|6|8|9",
            "--submenu-item", "SD /ZVC Pack:0:Keep|Reload /ZVC",
            "--submenu-item", "Reset Tune:0:Keep|Reset to 0",
            "--out", str(OUT_DIR / "A7CLookTune.mod"),
        ],
        cwd=BXR,
    )
    tune_blob = (OUT_DIR / "A7CLookTune.mod").read_bytes()
    print(
        f"[OK] Packed A7CLookTune.mod: {len(tune_blob)} B "
        f"(sha256={hashlib.sha256(tune_blob).hexdigest()[:16]}...)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
