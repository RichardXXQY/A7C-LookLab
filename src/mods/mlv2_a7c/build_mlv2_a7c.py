#!/usr/bin/env python3
"""Build MIT open-source Mod Loader v2 (mlv2) for Sony ILCE-7C FW 2.00 using ziglang.

Outputs into out/mlv2_a7c_fw200/:
  - core.bin         (MLCR v2, PIC Thumb, MLV2_FLUSH_CPU_MASK=0x3)
  - mlv2.req         (MH2Q v2 shim request + relocations for ILCE-7C FW 2.00)
  - mlv2_guard_arm   (static ARMv7 Cortex-A5 musl ELF, zero external libc needed)
  - TestMod.mod / ActionTest.mod / SubmenuTest.mod / test_mod.elf (for Unicorn CI)
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent.parent
BXR = ROOT / "refs" / "bionz-x-research"
MLV2_DIR = BXR / "tools" / "native_camera" / "mlv2"
BUILD_DIR = ROOT / "build" / "mlv2_a7c"
OUT_DIR = ROOT / "out" / "mlv2_a7c_fw200"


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


def main() -> int:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    common = [
        py, "-m", "ziglang", "cc",
        "-target", "thumb-linux-gnueabi",
        "-mcpu=cortex_a5",
        "-mfloat-abi=softfp",
        "-Xclang", "-target-feature", "-Xclang", "+no-movt",
        "-Xclang", "-target-feature", "-Xclang", "-neon",
        "-Os", "-ffreestanding", "-fno-builtin", "-nostdlib",
        "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-fno-stack-protector", "-fomit-frame-pointer",
        "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
        "-DMLV2_TARGET_A7C=1",
    ]
    ld = [py, "-m", "ziglang", "ld.lld", "--build-id=none"]

    # 1. core.c -> core.elf (PIE at 0)
    run(common + ["-fpie", "-fvisibility=hidden", "-c", str(MLV2_DIR / "core.c"), "-o", str(OUT_DIR / "core.o")])
    run(ld + ["-T", str(MLV2_DIR / "core.ld"), str(OUT_DIR / "core.o"), "-o", str(OUT_DIR / "core.elf")])

    # 2. shim (base + shifted reloc build for two-link relocation extraction)
    shim_ld = MLV2_DIR / "shim.ld"
    shim_reloc_ld = OUT_DIR / "shim-reloc.ld"
    shim_reloc_ld.write_text(
        shim_ld.read_text(encoding="utf-8")
        .replace("0x05662800", "0x05663800")
        .replace("0x05663000", "0x05664000"),
        encoding="utf-8",
    )

    run(common + ["-fno-pic", "-c", str(MLV2_DIR / "shim.c"), "-o", str(OUT_DIR / "shim.o")])
    run(common + ["-fno-pic", "-c", str(MLV2_DIR / "mlv2_trampoline.S"), "-o", str(OUT_DIR / "tramp.o")])
    run(ld + ["-T", str(shim_ld), str(OUT_DIR / "shim.o"), str(OUT_DIR / "tramp.o"), "-o", str(OUT_DIR / "shim.elf")])

    reloc_defs = ["-fno-pic", "-DMLV2_SHIM_ADDR=0x05663800u", "-DMLV2_VIEW_BASE=0x155f6000u"]
    run(common + reloc_defs + ["-c", str(MLV2_DIR / "shim.c"), "-o", str(OUT_DIR / "shim-reloc.o")])
    run(common + reloc_defs + ["-c", str(MLV2_DIR / "mlv2_trampoline.S"), "-o", str(OUT_DIR / "tramp-reloc.o")])
    run(ld + ["-T", str(shim_reloc_ld), str(OUT_DIR / "shim-reloc.o"), str(OUT_DIR / "tramp-reloc.o"), "-o", str(OUT_DIR / "shim-reloc.elf")])

    # 3. Package core.bin + mlv2.req via MIT package.py
    run([py, str(MLV2_DIR / "package.py"), str(OUT_DIR), "--target", "a7c"], cwd=BXR)

    # 4. Build static ARMv7 mlv2_guard_arm (no camera libc dependency, zero NEON)
    run([
        py, "-m", "ziglang", "cc",
        "-target", "arm-linux-musleabi",
        "-mcpu=cortex_a5",
        "-mfloat-abi=softfp",
        "-Xclang", "-target-feature", "-Xclang", "-neon",
        "-Os", "-static", "-Wall", "-Wextra", "-Werror",
        "-DMLV2_TARGET_A7C=1",
        str(MLV2_DIR / "mlv2_guard.c"),
        "-o", str(OUT_DIR / "mlv2_guard_arm"),
    ])

    # 5. Build test mods for official test_mlv2_a7c_unicorn.py verification
    run(common + ["-fpie", "-fvisibility=hidden", "-c", str(MLV2_DIR / "test_mod.c"), "-o", str(OUT_DIR / "test_mod.o")])
    run(ld + ["-T", str(MLV2_DIR / "mod_v2.ld"), str(OUT_DIR / "test_mod.o"), "-o", str(OUT_DIR / "test_mod.elf")])
    run([
        py, "-m", "tools.research.pack_mod_v2",
        "--elf", str(OUT_DIR / "test_mod.elf"),
        "--name", "Test Mod", "--on", "t_life", "--off", "t_life",
        "--hook", "0x33000100:2de9f04788b04ff014080122:t_hook",
        "--out", str(OUT_DIR / "TestMod.mod"),
    ], cwd=BXR)
    run([
        py, "-m", "tools.research.pack_mod_v2",
        "--elf", str(OUT_DIR / "test_mod.elf"),
        "--name", "USB Streaming Test", "--on", "t_life", "--off", "t_life",
        "--action", "--out", str(OUT_DIR / "ActionTest.mod"),
    ], cwd=BXR)
    run([
        py, "-m", "tools.research.pack_mod_v2",
        "--elf", str(OUT_DIR / "test_mod.elf"),
        "--name", "Submenu Test", "--on", "t_life", "--off", "t_life",
        "--bss", "16", "--submenu-bss-off", "4", "--submenu-cfg", "t_cfg",
        "--hook", "0x33000100:2de9f04788b04ff014080122:t_hook",
        "--submenu-item", "Binning Mode:0:2x2 Bayer|2x2 Mono|Sensor Only",
        "--submenu-item", "Photon Gain:0:+2 EV (4x)|+1 EV (2x)|+0 EV (1x)",
        "--submenu-item", "Spatial Kernel:1:Binomial|Box Sum",
        "--submenu-item", "ARW Output:0:16-bit Uncomp|14-bit cRAW",
        "--submenu-item", "FD Conv Gain:0:Force HCG|Stock Auto|Force LCG",
        "--out", str(OUT_DIR / "SubmenuTest.mod"),
    ], cwd=BXR)

    print("\n[OK] Open-source MIT mlv2 stack built for ILCE-7C FW 2.00:")
    for f in ("core.bin", "mlv2.req", "mlv2_guard_arm"):
        p = OUT_DIR / f
        print(f"  {p.name:<18} {p.stat().st_size:>8} B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
