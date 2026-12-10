#!/usr/bin/env python3
"""Deterministically raise A7C FW 2.00 zvc_fl4.ko per-boot hot_grid_banks cap from 8 to 32.

Safety invariant:
  - Verifies exact upstream SHA-256 of refs/sony-a7c-open-plugin/.../zvc_fl4.ko.
  - Verifies exact 3-instruction ARM sequence at .text+0x0bd0..0x0bd8:
      ldr r3, [r4, #0xbf4]   (0xe5943bf4) ; hot_grid_banks
      cmp r3, #7             (0xe3530007) ; cap = 8
      bhi +0x0f8c            (0x8a0000eb) ; return -28 (-ENOSPC)
  - Patches ONLY the single immediate byte 0x07 -> 0x1F (cmp r3, #31 -> cap = 32).
  - Leaves every other byte (14,251 / 14,252 bytes) bit-for-bit identical.
  - hot_grid_banks is strictly a counter (never an array index), and 32 hot swaps consume
    at most ~4-7 MiB out of the camera's 55 MiB reclaimable cache / 1024 MiB VmallocChunk.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent.parent
SRC_KO = ROOT / "refs" / "sony-a7c-open-plugin" / "release" / "beta-stage1-ram" / "payloads" / "03_lut_kernel" / "zvc_fl4.ko"
OUT_KO = ROOT / "out" / "zvc_fl4_cap32.ko"
UPSTREAM_SHA256 = "cc8bc5de7c0db6a613d11c8b2556f6ad621f3a865814607bc5153db853649963"


def main() -> int:
    raw = SRC_KO.read_bytes()
    got_sha = hashlib.sha256(raw).hexdigest()
    if got_sha != UPSTREAM_SHA256:
        raise RuntimeError(f"Upstream zvc_fl4.ko SHA-256 mismatch: {got_sha} != {UPSTREAM_SHA256}")

    e_shoff, = struct.unpack_from("<I", raw, 32)
    e_shentsize, e_shnum = struct.unpack_from("<HH", raw, 46)
    shs = [struct.unpack_from("<10I", raw, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    text_off = shs[1][4]
    text_sz = shs[1][5]
    assert text_sz > 0x0BD8

    ins0, ins1, ins2 = struct.unpack_from("<III", raw, text_off + 0x0BD0)
    if (ins0, ins1, ins2) != (0xE5943BF4, 0xE3530007, 0x8A0000EB):
        raise RuntimeError(f"Unexpected ARM sequence at .text+0x0bd0: {ins0:#x} {ins1:#x} {ins2:#x}")

    patched = bytearray(raw)
    struct.pack_into("<I", patched, text_off + 0x0BD4, 0xE353001F)  # cmp r3, #31 (cap = 32)

    diffs = [i for i in range(len(raw)) if raw[i] != patched[i]]
    assert diffs == [text_off + 0x0BD4], f"Expected 1-byte diff, got {diffs}"

    OUT_KO.parent.mkdir(parents=True, exist_ok=True)
    OUT_KO.write_bytes(bytes(patched))
    out_sha = hashlib.sha256(patched).hexdigest()
    print(f"[OK] Wrote {OUT_KO} ({len(patched)} B, 1-byte patch at file+{text_off + 0x0BD4:#x}: 0x07 -> 0x1F)")
    print(f"     sha256={out_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
