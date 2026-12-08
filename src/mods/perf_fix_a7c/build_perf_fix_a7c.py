#!/usr/bin/env python3
"""Build PerfFix_a7c_fw200.mod (SMOD v2, MIT) for Sony ILCE-7C FW 2.00 using ziglang."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent.parent
BXR = ROOT / "refs" / "bionz-x-research"
PERF_C = BXR / "mods" / "perf_fix" / "perf_fix.c"
TRAMP_S = Path(__file__).resolve().parent / "perf_fix_trampoline_a7c.S"
MOD_LD = BXR / "tools" / "native_camera" / "mlv2" / "mod_v2.ld"
LAYOUT = ROOT / "src" / "mods" / "reference_layout_ilce7c_fw200.txt"
BUILD_DIR = ROOT / "build" / "perf_fix_a7c"
OUT_MOD = ROOT / "out" / "PerfFix_a7c_fw200.mod"

HOOKS = [
    "0x06405070:2de9f04782b002af06468846:pf_hook_set_key_repeat",
    "0x0641cdd4:2de9f04100f5b67500af0446:pf_hook_start_animate",
    "0x0641d106:2de9f04700f5b678044600af:pf_hook_init_animate",
    "0x06451ccc:f0b583b000afc0f800330446:pf_hook_flex_req_anim",
    "0x0641d83a:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir",
    "0x0641e2c0:2de9f041044600af0d469046:pf_hook_grid_set_area_pos",
    "0x0641fb1e:2de9f04782b002af04461546:pf_hook_grid_scroll_iib",
]


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    tmp_dir = BUILD_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env["ZIG_GLOBAL_CACHE_DIR"] = str(BUILD_DIR / "zig-cache")
    env["ZIG_LOCAL_CACHE_DIR"] = str(BUILD_DIR / "zig-local")
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    kwargs.setdefault("env", env)
    print("+", " ".join(str(x) for x in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kwargs)


def main() -> int:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    OUT_MOD.parent.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    cflags = [
        py, "-m", "ziglang", "cc",
        "-target", "thumb-linux-gnueabi",
        "-mcpu=cortex_a5",
        "-mfloat-abi=softfp",
        "-Xclang", "-target-feature", "-Xclang", "+no-movt",
        "-Xclang", "-target-feature", "-Xclang", "-neon",
        "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib",
        "-fno-stack-protector", "-fomit-frame-pointer",
        "-Wall", "-Wextra", "-Werror",
        "-fpie", "-fvisibility=hidden",
    ]
    obj_c = BUILD_DIR / "perf_fix.o"
    obj_s = BUILD_DIR / "perf_fix_tramp.o"
    elf = BUILD_DIR / "perf_fix_a7c.elf"

    run(cflags + ["-c", str(PERF_C), "-o", str(obj_c)])
    run(cflags + ["-c", str(TRAMP_S), "-o", str(obj_s)])

    # Link freestanding PIE at 0 via mod_v2.ld
    run([
        py, "-m", "ziglang", "ld.lld",
        "--build-id=none",
        "-T", str(MOD_LD),
        str(obj_c), str(obj_s),
        "-o", str(elf),
    ])

    # Pack into SMOD v2 with RLC1 relocations using MIT pack_mod_v2.py
    pack_cmd = [
        py, "-m", "tools.research.pack_mod_v2",
        "--elf", str(elf),
        "--name", "PerfFix",
        "--on", "perf_on",
        "--off", "perf_off",
        "--bss", "32",
        "--reloc-layout", str(LAYOUT),
        "--out", str(OUT_MOD),
    ]
    for h in HOOKS:
        pack_cmd.extend(["--hook", h])

    res = run(pack_cmd, cwd=str(BXR), capture_output=True, text=True)
    print(res.stdout)
    (BUILD_DIR / "pack.json").write_text(res.stdout, encoding="utf-8")
    print(f"[OK] Built {OUT_MOD} ({OUT_MOD.stat().st_size} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
