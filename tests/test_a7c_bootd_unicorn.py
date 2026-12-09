#!/usr/bin/env python3
"""Offline Unicorn end-to-end verification of MIT a7c_bootd_arm & a7c_preload.so.

Verifies all 6 critical real-world boot & safety paths on the compiled ARMv7 ELF:
  1. Fast boot: loads zvc_fl4.ko via init_module, uploads real a7c_probe9.bin,
     immediately restores saved Look #4 + 6-axis adjust, stages mlv2 + 3 mods,
     disarms boot.guard -> A7C_BOOT=OK
  2. Hardware /A7C_OFF kill-switch on FAT32 SD card -> zero injection, A7C_BOOT=SD_OFF
  3. Anti-bootloop 2-strike boot.guard -> zero injection, A7C_BOOT=GUARD_TRIPPED
  4. Flash /setting/a7c_enhance/disable flag -> immediate bypass, A7C_BOOT=DISABLED
  5. Single-boot idempotency lock /tmp_bt/a7c_boot.lock -> A7C_BOOT=ALREADY_RAN
  6. Corrupt looks.bin CRC32 -> rejects bundle cleanly, zero FD_LOAD, A7C_LOOK=BUNDLE_ERR
"""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
sys.path.insert(0, str(ROOT / "tests"))
from test_a7clook_mods_unicorn import build_synthetic_exfat, build_synthetic_fat32, parse_smod_v2, unpack_adjust  # noqa: E402


def make_state_bytes(slot: int, enabled: int, c=0, s=0, h=0, sh=0, f=0, st=10, crc=0, cnt=9) -> bytes:
    body = struct.pack("<IIBBbbbbBBIII", 0x53433741, 1, slot, enabled, c, s, h, sh, f, st, crc, cnt, 0)
    return body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF)


def make_guard_bytes(strikes: int) -> bytes:
    body = struct.pack("<II", 0x47433741, strikes)
    return body + struct.pack("<I", zlib.crc32(body) & 0xFFFFFFFF)


def run_bootd(files: dict[str, bytes], argv: list[str] | None = None, zvc_preloaded: bool = False) -> dict:
    elf = (OUT / "boot" / "a7c_bootd_arm").read_bytes()
    assert elf[:4] == b"\x7fELF" and elf[4] == 1 and elf[18] == 40, "Not ARM32 ELF"
    entry, phoff = struct.unpack_from("<II", elf, 24)
    phentsz, phnum = struct.unpack_from("<HH", elf, 42)

    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    hi_end = 0
    for i in range(phnum):
        pt, off, va, _pa, fsz, msz, _fl, _al = struct.unpack_from("<8I", elf, phoff + i * phentsz)
        if pt != 1:
            continue
        lo = va & ~0xFFF
        hi = (va + msz + 0xFFF) & ~0xFFF
        try:
            mu.mem_map(lo, hi - lo)
        except uc.UcError:
            pass
        if fsz:
            mu.mem_write(va, elf[off : off + fsz])
        hi_end = max(hi_end, hi)

    stack_lo = 0x7E000000
    mu.mem_map(stack_lo, 0x40000)
    sp = stack_lo + 0x3F000
    args = argv if argv else ["a7c_bootd_arm"]
    str_ptr = stack_lo + 0x3F800
    arg_ptrs = []
    for a in args:
        ab = a.encode("utf-8") + b"\x00"
        mu.mem_write(str_ptr, ab)
        arg_ptrs.append(str_ptr)
        str_ptr += (len(ab) + 3) & ~3
    words = [len(args), *arg_ptrs, 0, 0, 6, 4096, 0]
    mu.mem_write(sp, struct.pack(f"<{len(words)}I", *words))
    mu.reg_write(A.UC_ARM_REG_SP, sp)

    vfs = {k: bytearray(v) for k, v in files.items()}
    fds: dict[int, dict] = {}
    state = {
        "next_fd": 10,
        "brk": (hi_end + 0x1000) & ~0xFFF,
        "mm": 0x40000000,
        "exit_code": None,
        "stdout": bytearray(),
        "init_module_calls": 0,
        "zvc_loaded": zvc_preloaded,
        "catalog_count": 0,
        "catalog_digest": 0,
        "staging_count": 0,
        "staging_slots": set(),
        "loaded_slots": 0,
        "apply_log": [],
        "fork_calls": 0,
    }
    mu.mem_map(state["brk"], 0x20000)

    def cstr(ptr: int) -> str:
        return bytes(mu.mem_read(ptr, 256)).split(b"\x00", 1)[0].decode("utf-8", errors="replace")

    def on_intr(m: uc.Uc, intno: int, _ud) -> None:
        if intno != 2:
            return
        n = m.reg_read(A.UC_ARM_REG_R7)
        r0 = m.reg_read(A.UC_ARM_REG_R0)
        r1 = m.reg_read(A.UC_ARM_REG_R1)
        r2 = m.reg_read(A.UC_ARM_REG_R2)
        r3 = m.reg_read(A.UC_ARM_REG_R3)
        r4 = m.reg_read(A.UC_ARM_REG_R4)

        def ret(v: int) -> None:
            m.reg_write(A.UC_ARM_REG_R0, v & 0xFFFFFFFF)

        if n in (1, 248):  # exit / exit_group
            state["exit_code"] = r0
            m.emu_stop()
        elif n == 4:  # write
            if 0x7E57 <= r0 <= 0x7E5E:
                if not state["zvc_loaded"]:
                    ret(-9)
                    return
                if r0 == 0x7E59:
                    ret(0)
                elif r0 == 0x7E5D:
                    state["apply_log"].append((r2, r1))
                    ret(0)
                elif r0 == 0x7E5E:
                    if r2 == 0x102:
                        ret(0 if (state["catalog_count"] and state["catalog_digest"] == r1) else -22)
                    elif r2 == 0x100:
                        if len(state["staging_slots"]) == state["staging_count"] and state["staging_count"] > 0:
                            state["catalog_count"] = state["staging_count"]
                            state["catalog_digest"] = r1
                            state["staging_count"] = 0
                            ret(0)
                        else:
                            ret(-22)
                    elif r2 == 0x101:
                        state["staging_count"] = 0
                        state["staging_slots"].clear()
                        ret(0)
                    elif 1 <= r2 <= 18:
                        state["staging_count"] = r2
                        state["staging_slots"].clear()
                        ret(0)
                    else:
                        ret(-22)
                elif r0 == 0x7E5C:
                    if r2 != 2048 or not state["staging_count"]:
                        ret(-22)
                    else:
                        pkt = bytes(m.mem_read(r1, 2048))
                        sidx = struct.unpack_from("<I", pkt, 0)[0]
                        state["staging_slots"].add(sidx)
                        state["loaded_slots"] += 1
                        ret(0)
                return
            if r0 in (1, 2):
                state["stdout"].extend(m.mem_read(r1, r2))
                ret(r2)
                return
            fo = fds.get(r0)
            if not fo or not fo["w"]:
                ret(-9)
                return
            data = bytes(m.mem_read(r1, r2))
            buf = vfs[fo["path"]]
            pos = fo["pos"]
            if pos + len(data) > len(buf):
                buf.extend(b"\x00" * (pos + len(data) - len(buf)))
            buf[pos : pos + len(data)] = data
            fo["pos"] += len(data)
            ret(len(data))
        elif n == 3:  # read
            fo = fds.get(r0)
            if not fo:
                ret(-9)
                return
            buf = vfs[fo["path"]]
            chunk = bytes(buf[fo["pos"] : fo["pos"] + r2])
            m.mem_write(r1, chunk)
            fo["pos"] += len(chunk)
            ret(len(chunk))
        elif n == 5:  # open
            path = cstr(r0)
            if path.startswith("/dev/mmca") and (r1 & 0x20000) == 0:
                ret(-75)  # -EOVERFLOW on 32-bit Linux 3.0.27 >= 2 GiB SD card without O_LARGEFILE
                return
            w = (r1 & 3) != 0
            creat = (r1 & 0o100) != 0
            excl = (r1 & 0o200) != 0
            trunc = (r1 & 0o1000) != 0
            if path in vfs and creat and excl:
                ret(-17)  # -EEXIST
                return
            if path not in vfs:
                if creat:
                    vfs[path] = bytearray()
                else:
                    ret(-2)
                    return
            elif trunc and w:
                vfs[path] = bytearray()
            fd = state["next_fd"]
            state["next_fd"] += 1
            fds[fd] = {"path": path, "pos": 0, "w": w}
            ret(fd)
        elif n == 6:  # close
            fds.pop(r0, None)
            ret(0)
        elif n == 10:  # unlink
            vfs.pop(cstr(r0), None)
            ret(0)
        elif n == 33:  # access
            ret(0 if cstr(r0) in vfs else -2)
        elif n == 38:  # rename
            src, dst = cstr(r0), cstr(r1)
            if src not in vfs:
                ret(-2)
            else:
                vfs[dst] = vfs.pop(src)
                ret(0)
        elif n == 39:  # mkdir
            ret(0)
        elif n == 45:  # brk
            if r0:
                state["brk"] = r0
            ret(state["brk"])
        elif n == 128:  # init_module
            state["init_module_calls"] += 1
            state["zvc_loaded"] = True
            ret(0)
        elif n == 140:  # _llseek
            fo = fds.get(r0)
            if not fo:
                ret(-9)
                return
            fo["pos"] = (r1 << 32) | r2
            m.mem_write(r3, struct.pack("<Q", fo["pos"]))
            ret(0)
        elif n == 2:  # fork -> simulate parent getting child pid=999
            state["fork_calls"] += 1
            ret(999)
        elif n == 114:  # wait4
            if r1:
                m.mem_write(r1, struct.pack("<I", 0))
            ret(r0)
        elif n in (192,):  # mmap2
            sz = (r1 + 0xFFF) & ~0xFFF
            a = state["mm"]
            m.mem_map(a, sz)
            state["mm"] += sz + 0x1000
            ret(a)
        elif n in (242, 0xF0005, 256):  # sched_getaffinity / set_tls / set_tid_address
            ret(0 if n != 242 else -38)
        else:
            ret(-38)

    mu.hook_add(uc.UC_HOOK_INTR, on_intr)
    mu.emu_start(entry, 0, count=25_000_000)
    state["vfs"] = vfs
    state["stdout_str"] = state["stdout"].decode("utf-8", errors="replace")
    return state


def main() -> int:
    # Verify a7c_preload.so ELF invariants
    preload = (OUT / "boot" / "a7c_preload.so").read_bytes()
    assert preload[:4] == b"\x7fELF" and preload[16] == 3 and preload[18] == 40  # ET_DYN, EM_ARM
    assert b"libc.so" not in preload and b"/usr/bin/bsa_server" in preload
    print(f"PASS a7c_preload.so verified ({len(preload)} B, zero libc, targets /usr/bin/bsa_server)")

    probe_bytes = (OUT / "a7c_probe9.bin").read_bytes()
    real_pick_mod = (OUT / "A7CLookPick.mod").read_bytes()
    base_files = {
        "/setting/a7c_enhance/zvc_fl4.ko": b"\x7fELF" + b"\x00" * 128,
        "/setting/a7c_enhance/looks.bin": probe_bytes,
        "/setting/a7c_enhance/state.bin": make_state_bytes(slot=4, enabled=1, c=5, st=8),
        "/setting/a7c_enhance/core.bin": b"MLCR_DUMMY",
        "/setting/a7c_enhance/PerfFix_a7c_fw200.mod": b"SMOD_PF",
        "/setting/a7c_enhance/A7CLookPick.mod": real_pick_mod,
        "/setting/a7c_enhance/A7CLookPack.mod": b"SMOD_PK",
        "/setting/a7c_enhance/A7CLookTune.mod": b"SMOD_TN",
        "/setting/a7c_enhance/mlv2_guard_arm": b"\x7fELF",
        "/setting/a7c_enhance/mlv2.req": b"MH2Q",
        "/dev/mmca1": build_synthetic_fat32(root_files={}, zvc_files={}),
    }

    # Scenario 1: Fast boot + auto-restore Look #4 + stage mlv2 + disarm boot.guard
    res = run_bootd(base_files)
    assert res["exit_code"] == 0
    assert res["init_module_calls"] == 1
    assert res["loaded_slots"] == 9 and res["catalog_count"] == 9
    assert res["apply_log"] and res["apply_log"][-1][0] == 4
    assert unpack_adjust(res["apply_log"][-1][1]) == (5, 0, 0, 0, 0, 8)
    assert res["fork_calls"] == 1
    assert "/tmp_bt/mlv2/core.bin" in res["vfs"]
    assert "/tmp_bt/mods/A7CLookPick.mod" in res["vfs"]
    staged_pick = parse_smod_v2(bytes(res["vfs"]["/tmp_bt/mods/A7CLookPick.mod"]))
    assert (staged_pick["flags"] & 8) == 8, f"Expected SMOD_V2_FLAG_AUTO_ON set, got {staged_pick['flags']}"
    assert staged_pick["smnu_raw"][13] == 4, f"Expected SMNU default_val==4, got {staged_pick['smnu_raw'][13]}"
    assert "/tmp_bt/mods/A7CLookPack.mod" in res["vfs"]
    assert "/tmp_bt/mods/A7CLookTune.mod" in res["vfs"]
    assert "/tmp_bt/mods/PerfFix_a7c_fw200.mod" in res["vfs"]
    assert struct.unpack_from("<II", res["vfs"]["/setting/a7c_enhance/boot.guard"], 0) == (0x47433741, 0)
    assert "A7C_LOOK=RESTORED" in res["stdout_str"] and "A7C_BOOT=OK" in res["stdout_str"]
    print("PASS Scenario 1: Fast boot loaded kmod, 9 slots, auto-restored Look #4 (C+5, 80%), staged mlv2, cleared boot.guard")

    # Scenario 2: SD card /A7C_OFF hardware kill-switch
    f2 = dict(base_files)
    f2["/dev/mmca1"] = build_synthetic_fat32(root_files={"A7C_OFF": b""}, zvc_files={})
    res2 = run_bootd(f2)
    assert res2["exit_code"] == 0 and res2["init_module_calls"] == 0 and not res2["apply_log"]
    assert struct.unpack_from("<II", res2["vfs"]["/setting/a7c_enhance/boot.guard"], 0) == (0x47433741, 0)
    assert "A7C_BOOT=SD_OFF" in res2["stdout_str"]
    print("PASS Scenario 2: SD /A7C_OFF hardware kill-switch bypassed all injection cleanly")

    # Scenario 3: 2-strike boot.guard anti-bootloop
    f3 = dict(base_files)
    f3["/setting/a7c_enhance/boot.guard"] = make_guard_bytes(2)
    res3 = run_bootd(f3)
    assert res3["exit_code"] == 0 and res3["init_module_calls"] == 0 and not res3["apply_log"]
    assert "A7C_BOOT=GUARD_TRIPPED" in res3["stdout_str"]
    print("PASS Scenario 3: 2-strike boot.guard tripped and bypassed injection cleanly")

    # Scenario 4: Flash disable flag
    f4 = dict(base_files)
    f4["/setting/a7c_enhance/disable"] = b""
    res4 = run_bootd(f4)
    assert res4["exit_code"] == 0 and res4["init_module_calls"] == 0
    assert "A7C_BOOT=DISABLED" in res4["stdout_str"]
    print("PASS Scenario 4: Flash disable flag bypassed immediately")

    # Scenario 5: Single-boot lock already held
    f5 = dict(base_files)
    f5["/tmp_bt/a7c_boot.lock"] = b""
    res5 = run_bootd(f5)
    assert res5["exit_code"] == 0 and res5["init_module_calls"] == 0
    assert "A7C_BOOT=ALREADY_RAN" in res5["stdout_str"]
    print("PASS Scenario 5: Single-boot /tmp_bt/a7c_boot.lock prevented duplicate run")

    # Scenario 6: Corrupt looks.bin CRC32 rejected safely
    f6 = dict(base_files)
    bad = bytearray(probe_bytes)
    bad[500] ^= 0xFF
    f6["/setting/a7c_enhance/looks.bin"] = bytes(bad)
    res6 = run_bootd(f6)
    assert res6["exit_code"] == 0 and res6["loaded_slots"] == 0 and not res6["apply_log"]
    assert "A7C_LOOK=BUNDLE_ERR" in res6["stdout_str"] and "A7C_BOOT=OK" in res6["stdout_str"]
    print("PASS Scenario 6: Corrupt looks.bin CRC32 rejected with zero FD_LOAD writes")

    # Scenario 7: Pure-RAM --load-bundle mode on real 14-look daily bundle (0 B to /setting!)
    daily14 = (OUT / "a7c_daily_14.bin").read_bytes()
    res7 = run_bootd(
        {"/tmp_bt/a7c_daily_14.bin": daily14},
        argv=["a7c_bootd_arm", "--load-bundle", "/tmp_bt/a7c_daily_14.bin"],
        zvc_preloaded=True,
    )
    assert res7["exit_code"] == 0 and res7["loaded_slots"] == 14 and res7["catalog_count"] == 14
    assert "A7C_LOAD=OK" in res7["stdout_str"]
    assert "/tmp_bt/a7c_state.bin" in res7["vfs"]
    assert not any(k.startswith("/setting/") for k in res7["vfs"])
    print("PASS Scenario 7: Pure-RAM --load-bundle uploaded 14-look daily bundle with 0 B flash writes")

    # Scenario 8: Cached 4-slot HNCS bundle in /setting/a7c_enhance/looks.bin -> fast boot (0 SD polling!) + dynamic A7CLookPick menu name sync!
    hncs_path = OUT / "hncs_test.bin"
    if hncs_path.is_file():
        hncs_bytes = hncs_path.read_bytes()
        f8 = dict(base_files)
        f8["/setting/a7c_enhance/looks.bin"] = hncs_bytes
        f8["/setting/a7c_enhance/state.bin"] = make_state_bytes(slot=2, enabled=1, c=0, st=10)
        res8 = run_bootd(f8)
        assert res8["exit_code"] == 0
        assert res8["loaded_slots"] == 4 and res8["catalog_count"] == 4
        assert bytes(res8["vfs"]["/setting/a7c_enhance/looks.bin"]) == hncs_bytes
        staged8 = parse_smod_v2(bytes(res8["vfs"]["/tmp_bt/mods/A7CLookPick.mod"]))
        assert staged8["smnu_items"] == 1, f"Expected 1 chunk for 5 radio items, got {staged8['smnu_items']}"
        assert staged8["smnu_raw"][12] == 5, f"Expected 5 radio opts, got {staged8['smnu_raw'][12]}"
        assert staged8["smnu_raw"][13] == 2, f"Expected active default_val==2, got {staged8['smnu_raw'][13]}"
        opts = [
            staged8["smnu_raw"][12 + 28 + i * 18 : 12 + 28 + (i + 1) * 18].split(b"\x00", 1)[0].decode("ascii")
            for i in range(5)
        ]
        assert opts == ["Original (OFF)", "HNCS Clean", "HNCS X2D2 DCP", "Phocus X2D Std", "Phocus X2D Nat"], (
            f"Unexpected synced menu names: {opts}"
        )
        print(f"PASS Scenario 8: Fast boot loaded cached 4-slot HNCS looks.bin & synced menu names -> {opts}")

    print("RESULT PASS 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
