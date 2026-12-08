#!/usr/bin/env python3
"""Offline Unicorn ARMv7 verification of PerfFix_a7c_fw200.mod against real ILCE-7C FW 2.00 libObj.so."""

from __future__ import annotations

import struct
import unittest
from pathlib import Path
import unicorn as uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parent.parent
MOD_PATH = ROOT / "out" / "PerfFix_a7c_fw200.mod"
LIBOBJ_PATH = ROOT / "fw_extract" / "ilce7c-fw200" / "usr" / "lib" / "libObj.so"
REF_LIBOBJ_BASE = 0x06015000


class TestPerfFixA7CUnicorn(unittest.TestCase):
    def test_header_prologues_and_live_reloc_emulation(self):
        mod = MOD_PATH.read_bytes()
        magic, ver, flags, name, code_size, fnv, bss, on_off, off_off, hooks = struct.unpack_from("<III32s6I", mod)
        self.assertEqual(magic, 0x444F4D53)  # "SMOD"
        self.assertEqual(ver, 2)
        self.assertEqual(name.rstrip(b"\0"), b"PerfFix")
        self.assertEqual(bss, 32)
        self.assertEqual(hooks, 7)
        self.assertNotEqual(flags & 4, 0)  # SMOD_V2_FLAG_RELOC

        # 1. Cross-check every single hook's 12-byte original prologue directly against REAL extracted libObj.so!
        libobj_bytes = LIBOBJ_PATH.read_bytes()
        hook_entries = []
        hook_vas = []
        for i in range(hooks):
            off = 68 + i * 40
            target_va, orig_len, fix_off, orig_bytes, tmpl_bytes = struct.unpack_from("<IBB2x16s16s", mod, off)
            self.assertEqual(orig_len, 12)
            file_off = target_va - REF_LIBOBJ_BASE
            real_bytes = libobj_bytes[file_off : file_off + 12]
            self.assertEqual(orig_bytes[:12], real_bytes, f"Hook {i} prologue mismatch vs real libObj.so!")
            entry_off = struct.unpack_from("<I", tmpl_bytes, fix_off)[0]
            self.assertEqual(entry_off & 1, 1)
            hook_entries.append(entry_off)
            hook_vas.append(target_va)

        code_off = 68 + hooks * 40
        code = bytearray(mod[code_off : code_off + code_size])

        # 2. Parse RLC1 trailer and simulate dynamic relocation to a shifted live libObj.so base (+0x00200000)!
        rlc_off = code_off + code_size
        rlc_magic, nlib, nrel = struct.unpack_from("<IHH", mod, rlc_off)
        self.assertEqual(rlc_magic, 0x31434C52)  # "RLC1"
        self.assertEqual(nlib, 1)
        self.assertEqual(nrel, 8)  # 1 WidgetSystem::sys_getInstance + 7 hook resume addresses
        ref_lo, ref_hi, lib_name = struct.unpack_from("<II24s", mod, rlc_off + 8)
        self.assertEqual(lib_name.rstrip(b"\0"), b"libObj.so")
        self.assertEqual(ref_lo, REF_LIBOBJ_BASE)

        LIVE_SHIFT = 0x00200000
        rel_table_off = rlc_off + 8 + nlib * 32  # each SmodRelocLib is 32 B (ref_lo, ref_hi, name[24])
        for i in range(nrel):
            entry = struct.unpack_from("<I", mod, rel_table_off + i * 4)[0]
            word_off = entry & 0x00FFFFFF
            old_val = struct.unpack_from("<I", code, word_off)[0]
            struct.pack_into("<I", code, word_off, old_val + LIVE_SHIFT)

        # 3. Emulate relocated code in Unicorn ARMv7 Thumb!
        BASE = 0x40AB3000
        STACK = 0x40FE0000
        LR_STOP = 0x40FF0000
        OBJ_BUF = 0x41000000
        WS_BUF = 0x41002000

        mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
        mu.mem_map(BASE, 0x10000)
        mu.mem_map(STACK - 0x4000, 0x8000)
        mu.mem_map(LR_STOP, 0x1000)
        mu.mem_map(OBJ_BUF, 0x4000)

        # Map shifted libObj.so pages
        shifted_ws = 0x06631A70 + LIVE_SHIFT
        shifted_resumes = [va + 12 + LIVE_SHIFT for va in hook_vas]
        pages = {(a & ~0xFFF) for a in [shifted_ws] + shifted_resumes}
        for p in pages:
            mu.mem_map(p, 0x1000)

        mu.mem_write(BASE, bytes(code))
        mu.mem_write(BASE + code_size, b"\x00" * bss)

        # Stub WidgetSystem::sys_getInstance -> returns WS_BUF
        mu.mem_write(shifted_ws, bytes.fromhex("00487047") + struct.pack("<I", WS_BUF))
        mu.mem_write(WS_BUF + 0x480, struct.pack("<I", 1))  # stock 30fps step

        # Stub return paths for all 7 hooks (pop matching registers pushed by trampoline)
        resume_stubs = [
            "02b0bde8f087",  # SetKeyRepeat
            "bde8f081",      # startAnimate
            "bde8f087",      # initAnimate
            "03b0f0bd",      # requestAnimation
            "bde8f087",      # reqScrollTo(dir)
            "bde8f081",      # setScrollAreaPos
            "02b0bde8f087",  # reqScrollTo(iib)
        ]
        for addr, hex_code in zip(shifted_resumes, resume_stubs):
            mu.mem_write(addr, bytes.fromhex(hex_code))

        def call(addr: int, r0=0, r1=0, r2=0, r3=0, stack_args=()):
            mu.reg_write(A.UC_ARM_REG_SP, STACK)
            for idx, val in enumerate(stack_args):
                mu.mem_write(STACK + idx * 4, struct.pack("<I", val))
            mu.reg_write(A.UC_ARM_REG_R0, r0)
            mu.reg_write(A.UC_ARM_REG_R1, r1)
            mu.reg_write(A.UC_ARM_REG_R2, r2)
            mu.reg_write(A.UC_ARM_REG_R3, r3)
            mu.reg_write(A.UC_ARM_REG_LR, LR_STOP | 1)
            mu.emu_start(addr, LR_STOP, count=10000)
            return mu.reg_read(A.UC_ARM_REG_R0)

        # Enable PerfFix -> [WS_BUF + 0x480] becomes 0 (60 fps!)
        self.assertEqual(call(BASE + on_off), 0)
        self.assertEqual(struct.unpack("<I", mu.mem_read(WS_BUF + 0x480, 4))[0], 0)

        # Hook 0: SetKeyRepeat clamps (500, 150) -> (60, 25)
        call(BASE + hook_entries[0], 0x15010060, 0, 500, 150)
        self.assertEqual(mu.reg_read(A.UC_ARM_REG_R2), 60)
        self.assertEqual(mu.reg_read(A.UC_ARM_REG_R3), 25)

        # Hook 1: startAnimate shortens 12 -> 4 frames
        mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 12))
        call(BASE + hook_entries[1], OBJ_BUF, 1)
        self.assertEqual(struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x170, 4))[0], 4)

        # Hook 2: initAnimate shortens 15 -> 4 frames
        call(BASE + hook_entries[2], OBJ_BUF, 1, 100, 15)
        self.assertEqual(mu.reg_read(A.UC_ARM_REG_R3), 4)

        # Hook 3: requestAnimation shortens 9 -> 3 frames
        mu.mem_write(OBJ_BUF + 0x170, struct.pack("<I", 9))
        call(BASE + hook_entries[3], OBJ_BUF, 1, 0x3F800000, 0, stack_args=(0, 0))
        self.assertEqual(struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x170, 4))[0], 3)

        # Hooks 4, 5, 6: GEN_GridList boosts fit interp 0.25f -> 0.65f (0x3f266666)
        for h_idx, args in (
            (4, (OBJ_BUF, 1, 0, 1, (1, 0))),
            (5, (OBJ_BUF, 5, 0, 1, ())),
            (6, (OBJ_BUF, 1, 2, 1, ())),
        ):
            mu.mem_write(OBJ_BUF + 0x364, struct.pack("<I", 0x3E800000))  # 0.25f
            call(BASE + hook_entries[h_idx], args[0], args[1], args[2], args[3], stack_args=args[4])
            self.assertEqual(struct.unpack("<I", mu.mem_read(OBJ_BUF + 0x364, 4))[0], 0x3F266666)

        # Disable PerfFix -> restores stock [WS_BUF + 0x480] = 1!
        self.assertEqual(call(BASE + off_off), 0)
        self.assertEqual(struct.unpack("<I", mu.mem_read(WS_BUF + 0x480, 4))[0], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
