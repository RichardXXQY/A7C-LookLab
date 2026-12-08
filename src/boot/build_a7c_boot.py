#!/usr/bin/env python3
"""Build MIT open-source fast SD-Boot binaries for Sony ILCE-7C FW 2.00 via ziglang.

Outputs into out/boot/:
  - a7c_preload.so   (zero-libc ARM EABI shared library for /etc/ld.so.preload)
  - a7c_bootd_arm    (static ARMv7 Cortex-A5 musl boot daemon, zero NEON)
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
BOOT_DIR = Path(__file__).resolve().parent
BUILD_DIR = ROOT / "build" / "a7c_boot"
OUT_DIR = ROOT / "out" / "boot"


def run(cmd: list[str]) -> None:
    env = dict(os.environ)
    tmp_dir = BUILD_DIR / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env["ZIG_GLOBAL_CACHE_DIR"] = str(BUILD_DIR / "zig-cache")
    env["ZIG_LOCAL_CACHE_DIR"] = str(BUILD_DIR / "zig-local")
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    print("+", " ".join(str(x) for x in cmd), flush=True)
    subprocess.run(cmd, check=True, env=env)


def main() -> int:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    py = sys.executable

    preload_out = OUT_DIR / "a7c_preload.so"
    bootd_out = OUT_DIR / "a7c_bootd_arm"

    # 1. Zero-libc ARM EABI shared library for /etc/ld.so.preload
    run([
        py, "-m", "ziglang", "cc",
        "-target", "arm-linux-gnueabi",
        "-mcpu=cortex_a5",
        "-mfloat-abi=softfp",
        "-Xclang", "-target-feature", "-Xclang", "-neon",
        "-Os", "-shared", "-fPIC", "-nostdlib",
        "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-fno-stack-protector", "-fomit-frame-pointer",
        "-Wl,--build-id=none", "-Wl,-z,norelro",
        "-Wall", "-Wextra", "-Werror",
        str(BOOT_DIR / "a7c_preload.c"),
        "-o", str(preload_out),
    ])

    # 2. Static ARMv7 Cortex-A5 musl boot daemon (zero NEON, zero external libc)
    run([
        py, "-m", "ziglang", "cc",
        "-target", "arm-linux-musleabi",
        "-mcpu=cortex_a5",
        "-mfloat-abi=softfp",
        "-Xclang", "-target-feature", "-Xclang", "-neon",
        "-Os", "-static",
        "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
        "-Wl,--build-id=none",
        "-Wall", "-Wextra", "-Werror",
        str(BOOT_DIR / "a7c_bootd.c"),
        "-o", str(bootd_out),
    ])

    # Verify a7c_preload.so has ZERO DT_NEEDED libc dependencies
    preload_bytes = preload_out.read_bytes()
    if b"libc.so" in preload_bytes:
        raise RuntimeError("a7c_preload.so must not depend on libc.so!")

    print("\n[OK] Open-source MIT fast SD-Boot stack built:")
    for p in (preload_out, bootd_out):
        raw = p.read_bytes()
        print(f"  {p.name:<18} {len(raw):>8} B  sha256={hashlib.sha256(raw).hexdigest()[:16]}...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
