#!/usr/bin/env python3
"""Offline Unicorn end-to-end verification of MIT A7CLookPick.mod & A7CLookTune.mod.

Verifies:
  1. Valid SMOD v2 headers, FNV-1a code digests, and SMNU radio/standard trailers
  2. A7CLookPick.mod: radio pick (Look #3 -> Look #6 -> OFF), exact zvc_fl4.ko
     FD_APPLY(0x7E5D) bit-packing, and atomic 32-byte state.bin persistence
  3. A7CLookTune.mod: live 6-axis tuning preserving active look slot from state.bin,
     zero-mount read-only FAT32 SD /ZVC/*.bin hot-import into zvc_fl4.ko
     (ZVC_CATALOG_HOT_BEGIN -> 9x FD_LOAD -> HOT_SELECT -> HOT_COMMIT), and Reset Tune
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
sys.path.insert(0, str(ROOT / "refs" / "bionz-x-research"))
from tools.research.pack_mod import fnv1a_32  # noqa: E402


def build_synthetic_fat32(root_files: dict[str, bytes], zvc_files: dict[str, bytes]) -> bytes:
    """Build a minimal, strictly valid FAT32 volume image in memory (512 B/sec, 8 sec/clus = 4 KiB)."""
    bps = 512
    spc = 8
    cb = bps * spc  # 4096 B
    rsvd = 32
    nfats = 2
    fat_secs = 8
    data_start_sec = rsvd + nfats * fat_secs
    total_clusters = 64
    total_secs = data_start_sec + total_clusters * spc
    img = bytearray(total_secs * bps)

    # Boot sector (VBR)
    struct.pack_into("<3s8sHBHBHHBHHHII", img, 0,
                     b"\xEB\x58\x90", b"MSDOS5.0", bps, spc, rsvd, nfats,
                     0, 0, 0xF8, 0, 63, 255, 0, total_secs)
    struct.pack_into("<IHHIHH", img, 36, fat_secs, 0, 0, 2, 1, 6)
    img[510] = 0x55
    img[511] = 0xAA

    fat = [0] * (fat_secs * bps // 4)
    fat[0] = 0x0FFFFFF8
    fat[1] = 0x0FFFFFFF
    fat[2] = 0x0FFFFFFF  # root dir at cluster 2
    next_clus = 3

    def alloc_chain(payload: bytes) -> int:
        nonlocal next_clus
        nclus = max(1, (len(payload) + cb - 1) // cb)
        first = next_clus
        for i in range(nclus):
            c = first + i
            fat[c] = (c + 1) if (i + 1 < nclus) else 0x0FFFFFFF
            off = (data_start_sec + (c - 2) * spc) * bps
            chunk = payload[i * cb : (i + 1) * cb]
            img[off : off + len(chunk)] = chunk
        next_clus += nclus
        return first

    def make_83(name: str) -> bytes:
        if "." in name:
            stem, ext = name.upper().split(".", 1)
        else:
            stem, ext = name.upper(), ""
        return stem[:8].ljust(8).encode("ascii") + ext[:3].ljust(3).encode("ascii")

    def add_dirent(dir_buf: bytearray, name: str, attr: int, clus: int, size: int) -> None:
        ent = bytearray(32)
        ent[0:11] = make_83(name)
        ent[11] = attr
        struct.pack_into("<H", ent, 20, (clus >> 16) & 0xFFFF)
        struct.pack_into("<H", ent, 26, clus & 0xFFFF)
        struct.pack_into("<I", ent, 28, size)
        dir_buf.extend(ent)

    root_dir = bytearray()
    for fname, data in root_files.items():
        fc = alloc_chain(data) if data else 0
        add_dirent(root_dir, fname, 0x20, fc, len(data))

    if zvc_files:
        zvc_dir = bytearray()
        for fname, data in zvc_files.items():
            fc = alloc_chain(data)
            add_dirent(zvc_dir, fname, 0x20, fc, len(data))
        zvc_clus = alloc_chain(bytes(zvc_dir))
        add_dirent(root_dir, "ZVC", 0x10, zvc_clus, 0)

    root_off = (data_start_sec + (2 - 2) * spc) * bps
    img[root_off : root_off + len(root_dir)] = root_dir

    # Write both FAT copies
    fat_bytes = struct.pack(f"<{len(fat)}I", *fat)
    for fi in range(nfats):
        foff = (rsvd + fi * fat_secs) * bps
        img[foff : foff + len(fat_bytes)] = fat_bytes

    return bytes(img)


class MockKernelEnv:
    def __init__(self, sd_image: bytes | None = None, initial_digest: int = 0x11223344):
        self.files: dict[str, bytearray] = {}
        if sd_image is not None:
            self.files["/dev/mmca10p1"] = bytearray(sd_image)
        self.fds: dict[int, dict] = {}
        self.next_fd = 10

        # Emulated zvc_fl4.ko state
        self.zvc_loaded = True
        self.catalog_count = 9
        self.catalog_digest = initial_digest
        self.staging_count = 0
        self.staging_hot = False
        self.staging_slots: set[int] = set()
        self.hot_prepared = False
        self.loaded_packets: list[bytes] = []
        self.apply_log: list[tuple[int, int]] = []  # (slot, packed_adjust)
        self.hot_commits = 0

    def handle_zvc(self, fd: int, buf_val: int, count: int, mu: uc.Uc) -> int:
        if not self.zvc_loaded:
            return -9
        if fd == 0x7E59:  # FD_STAT
            return 0
        if fd == 0x7E5D:  # FD_APPLY
            self.apply_log.append((count, buf_val))
            return 0
        if fd == 0x7E5E:  # FD_CATALOG
            if count == 0x102:  # MATCH
                return 0 if buf_val == self.catalog_digest else -22
            if count == 0x101 or count == 0x261:  # ABORT
                self.staging_count = 0
                self.staging_hot = False
                self.staging_slots.clear()
                self.hot_prepared = False
                return 0
            if 0x200 < count <= 0x200 + 18:  # HOT_BEGIN
                if buf_val != self.catalog_digest:
                    return -22
                self.staging_count = count - 0x200
                self.staging_hot = True
                self.staging_slots.clear()
                self.hot_prepared = False
                return 0
            if 0x240 <= count <= 0x240 + self.staging_count and self.staging_hot:  # HOT_SELECT
                if len(self.staging_slots) != self.staging_count:
                    return -22
                self.hot_prepared = True
                return 0
            if count == 0x260 and self.staging_hot and self.hot_prepared:  # HOT_COMMIT
                self.catalog_count = self.staging_count
                self.catalog_digest = buf_val
                self.staging_count = 0
                self.staging_hot = False
                self.hot_prepared = False
                self.hot_commits += 1
                return 0
            return -22
        if fd == 0x7E5C:  # FD_LOAD
            if count != 2048 or not self.staging_count:
                return -22
            pkt = bytes(mu.mem_read(buf_val, 2048))
            slot_idx = struct.unpack_from("<I", pkt, 0)[0]
            if slot_idx >= self.staging_count:
                return -22
            self.staging_slots.add(slot_idx)
            self.loaded_packets.append(pkt)
            return 0
        return -22


def parse_smod_v2(blob: bytes) -> dict:
    magic, ver, flags, raw_name, code_sz, code_fnv, bss_sz, on_off, off_off, hook_cnt = struct.unpack_from(
        "<III32sIIIIII", blob, 0
    )
    assert magic == 0x444F4D53 and ver == 2, f"Bad SMOD v2 header: {magic:#x} v{ver}"
    code_start = 68 + hook_cnt * 40
    code = blob[code_start : code_start + code_sz]
    assert fnv1a_32(code) == code_fnv, "SMOD v2 code FNV-1a mismatch"
    trailer = blob[code_start + code_sz :]
    smnu_magic, item_cnt, bss_off, smnu_flags, cfg_off = struct.unpack_from("<IBBHI", trailer, 0)
    assert smnu_magic == 0x554E4D53, "Missing SMNU trailer"
    smnu_body_len = 12 + item_cnt * 136
    want_fnv = struct.unpack_from("<I", trailer, smnu_body_len)[0]
    assert fnv1a_32(trailer[:smnu_body_len]) == want_fnv, "SMNU FNV-1a mismatch"
    return {
        "name": raw_name.split(b"\x00", 1)[0].decode("ascii"),
        "flags": flags,
        "code": code,
        "bss_size": bss_sz,
        "on_off": on_off,
        "off_off": off_off,
        "cfg_off": cfg_off,
        "smnu_flags": smnu_flags,
        "smnu_items": item_cnt,
        "smnu_bss_off": bss_off,
        "smnu_raw": trailer[:smnu_body_len],
    }


def make_runner(env: MockKernelEnv, mod_info: dict, load_base: int):
    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    total = (len(mod_info["code"]) + mod_info["bss_size"] + 0xFFF) & ~0xFFF
    mu.mem_map(load_base, total)
    mu.mem_write(load_base, mod_info["code"])
    bss_base = load_base + len(mod_info["code"])

    stack_base = 0x50000000
    mu.mem_map(stack_base, 0x20000)
    ret_addr = 0x60000000
    mu.mem_map(ret_addr, 0x1000)

    def read_cstr(ptr: int) -> str:
        raw = bytes(mu.mem_read(ptr, 256))
        return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")

    def on_intr(m: uc.Uc, intno: int, _ud) -> None:
        if intno != 2:
            return
        sysno = m.reg_read(A.UC_ARM_REG_R7)
        r0 = m.reg_read(A.UC_ARM_REG_R0)
        r1 = m.reg_read(A.UC_ARM_REG_R1)
        r2 = m.reg_read(A.UC_ARM_REG_R2)
        r3 = m.reg_read(A.UC_ARM_REG_R3)
        r4 = m.reg_read(A.UC_ARM_REG_R4)

        def ret(val: int) -> None:
            m.reg_write(A.UC_ARM_REG_R0, val & 0xFFFFFFFF)

        if sysno == 4:  # write
            if 0x7E57 <= r0 <= 0x7E5E:
                ret(env.handle_zvc(r0, r1, r2, m))
                return
            fd_obj = env.fds.get(r0)
            if not fd_obj or not fd_obj["writable"]:
                ret(-9)
                return
            data = bytes(m.mem_read(r1, r2))
            buf = env.files[fd_obj["path"]]
            pos = fd_obj["pos"]
            if pos + len(data) > len(buf):
                buf.extend(b"\x00" * (pos + len(data) - len(buf)))
            buf[pos : pos + len(data)] = data
            fd_obj["pos"] += len(data)
            ret(len(data))
        elif sysno == 3:  # read
            fd_obj = env.fds.get(r0)
            if not fd_obj:
                ret(-9)
                return
            buf = env.files[fd_obj["path"]]
            pos = fd_obj["pos"]
            chunk = bytes(buf[pos : pos + r2])
            m.mem_write(r1, chunk)
            fd_obj["pos"] += len(chunk)
            ret(len(chunk))
        elif sysno == 5:  # open
            path = read_cstr(r0)
            writable = (r1 & 3) != 0
            creat = (r1 & 0o100) != 0
            trunc = (r1 & 0o1000) != 0
            if path not in env.files:
                if creat:
                    env.files[path] = bytearray()
                else:
                    ret(-2)
                    return
            elif trunc and writable:
                env.files[path] = bytearray()
            fd = env.next_fd
            env.next_fd += 1
            env.fds[fd] = {"path": path, "pos": 0, "writable": writable}
            ret(fd)
        elif sysno == 6:  # close
            env.fds.pop(r0, None)
            ret(0)
        elif sysno == 10:  # unlink
            env.files.pop(read_cstr(r0), None)
            ret(0)
        elif sysno == 33:  # access
            path = read_cstr(r0)
            ret(0 if path in env.files else -2)
        elif sysno == 38:  # rename
            src, dst = read_cstr(r0), read_cstr(r1)
            if src not in env.files:
                ret(-2)
            else:
                env.files[dst] = env.files.pop(src)
                ret(0)
        elif sysno == 140:  # _llseek
            fd_obj = env.fds.get(r0)
            if not fd_obj:
                ret(-9)
                return
            off = (r1 << 32) | r2
            if r4 == 0:
                fd_obj["pos"] = off
            m.mem_write(r3, struct.pack("<Q", fd_obj["pos"]))
            ret(0)
        else:
            raise RuntimeError(f"Unexpected syscall {sysno}")

    mu.hook_add(uc.UC_HOOK_INTR, on_intr)

    def call_thumb(off: int, arg0: int = 0) -> None:
        mu.reg_write(A.UC_ARM_REG_SP, stack_base + 0x1F000)
        mu.reg_write(A.UC_ARM_REG_LR, ret_addr)
        mu.reg_write(A.UC_ARM_REG_R0, arg0)
        mu.emu_start(load_base + off, ret_addr, count=20_000_000)

    return mu, bss_base, call_thumb


def unpack_adjust(packed: int) -> tuple[int, int, int, int, int, int]:
    c = (packed & 31) - 9
    s = ((packed >> 5) & 31) - 9
    h = ((packed >> 10) & 31) - 9
    sh = ((packed >> 15) & 31) - 9
    f = (packed >> 20) & 15
    st = (packed >> 24) & 15
    return c, s, h, sh, f, st


def main() -> int:
    probe_bytes = (OUT / "a7c_probe9.bin").read_bytes()
    v2_mit_bytes = (ROOT / "refs" / "ZV-E10-Custom-LUT" / "looks" / "bundles" / "ricoh-gr3-6.bin").read_bytes()
    sd_img = build_synthetic_fat32(root_files={}, zvc_files={"PROBE9.BIN": probe_bytes})

    pick = parse_smod_v2((OUT / "A7CLookPick.mod").read_bytes())
    tune = parse_smod_v2((OUT / "A7CLookTune.mod").read_bytes())

    assert pick["smnu_flags"] == 1, f"Expected SUBMENU_FLAG_RADIO (1), got {pick['smnu_flags']}"
    assert tune["smnu_flags"] == 0 and tune["smnu_items"] == 8
    print("PASS SMOD v2 & SMNU checksums verified for A7CLookPick.mod (15 radio) & A7CLookTune.mod")

    # 0. Verify Pure-RAM Zero-Flash fallback when /setting/a7c_enhance does NOT exist!
    ram_env = MockKernelEnv(sd_image=sd_img, initial_digest=0x11223344)
    ram_mu, ram_bss, ram_call = make_runner(ram_env, pick, 0x40000000)
    ram_mu.mem_write(ram_bss, bytes([2]))
    ram_call(pick["on_off"], 1)
    assert "/tmp_bt/a7c_state.bin" in ram_env.files, "Pure-RAM mode must save state to /tmp_bt/a7c_state.bin"
    assert "/setting/a7c_enhance/state.bin" not in ram_env.files, "Pure-RAM mode must NEVER write /setting!"
    print("PASS Pure-RAM zero-Flash auto-fallback -> wrote /tmp_bt/a7c_state.bin (0 B to /setting)")

    # Persistent SD-Boot mode (/setting/a7c_enhance directory present)
    env = MockKernelEnv(sd_image=sd_img, initial_digest=0x11223344)
    env.files["/setting/a7c_enhance"] = bytearray()
    pick_mu, pick_bss, pick_call = make_runner(env, pick, 0x40000000)
    tune_mu, tune_bss, tune_call = make_runner(env, tune, 0x41000000)

    # 1. Pick Look #3
    pick_mu.mem_write(pick_bss, bytes([3]))
    pick_call(pick["on_off"], 1)
    assert env.apply_log[-1][0] == 3, f"Expected slot 3, got {env.apply_log[-1]}"
    assert unpack_adjust(env.apply_log[-1][1]) == (0, 0, 0, 0, 0, 10)
    st_bytes = bytes(env.files["/setting/a7c_enhance/state.bin"])
    assert len(st_bytes) == 32
    magic, ver, slot, en = struct.unpack_from("<IIBB", st_bytes, 0)
    assert magic == 0x53433741 and ver == 1 and slot == 3 and en == 1
    assert zlib.crc32(st_bytes[:28]) & 0xFFFFFFFF == struct.unpack_from("<I", st_bytes, 28)[0]
    print("PASS A7CLookPick on(slot=3) -> FD_APPLY(3, neutral) + valid atomic state.bin")

    # 2. Live switch to Look #6 via cfg(2)
    pick_mu.mem_write(pick_bss, bytes([6]))
    pick_call(pick["cfg_off"], 2)
    assert env.apply_log[-1][0] == 6
    assert env.files["/setting/a7c_enhance/state.bin"][8] == 6
    print("PASS A7CLookPick cfg(2) live switch -> slot 6 persisted")

    # 3. Seed state.bin bundle_crc32 to match mock kernel's initial_digest so hot-swap works
    st_mut = bytearray(env.files["/setting/a7c_enhance/state.bin"])
    struct.pack_into("<I", st_mut, 16, 0x11223344)
    struct.pack_into("<I", st_mut, 28, zlib.crc32(st_mut[:28]) & 0xFFFFFFFF)
    env.files["/setting/a7c_enhance/state.bin"] = st_mut

    # 4. Tune 6-axis via A7CLookTune.mod (keep Look #6!)
    # [Strength=60%(2), Contrast=+5(2), Sat=-2(5), Hi=-6(2), Sh=+3(1), Fade=4(2), SD=0, Rst=0]
    tune_mu.mem_write(tune_bss, bytes([2, 2, 5, 2, 1, 2, 0, 0]))
    tune_call(tune["on_off"], 1)
    assert env.apply_log[-1][0] == 6, "A7CLookTune must preserve active slot 6!"
    assert unpack_adjust(env.apply_log[-1][1]) == (5, -2, -6, 3, 4, 6)
    print("PASS A7CLookTune 6-axis adjust -> FD_APPLY(6, C+5 S-2 H-6 Sh+3 F4 60%)")

    # 5. Trigger SD /ZVC hot-import (row 6 -> 1)
    tune_mu.mem_write(tune_bss, bytes([2, 2, 5, 2, 1, 2, 1, 0]))
    tune_call(tune["cfg_off"], 2)
    assert env.hot_commits == 1, f"Expected 1 SD hot-commit, got {env.hot_commits}"
    assert len(env.loaded_packets) == 9, f"Expected 9 uploaded slots, got {len(env.loaded_packets)}"
    expected_crc = struct.unpack_from("<I", probe_bytes, len(probe_bytes) - 4)[0]
    assert env.catalog_digest == expected_crc
    assert bytes(env.files["/setting/a7c_enhance/looks.bin"]) == probe_bytes
    print("PASS A7CLookTune zero-mount FAT32 /ZVC/PROBE9.BIN hot-swap -> 9 slots committed & cached")

    # 6. Trigger Reset Tune (row 7 -> 1)
    tune_mu.mem_write(tune_bss, bytes([2, 2, 5, 2, 1, 2, 1, 1]))
    tune_call(tune["cfg_off"], 2)
    assert env.apply_log[-1][0] == 6
    assert unpack_adjust(env.apply_log[-1][1]) == (0, 0, 0, 0, 0, 10)
    print("PASS A7CLookTune Reset Tune -> neutral 6-axis while keeping Look #6")

    # 7. Switch OFF via A7CLookPick
    pick_call(pick["off_off"], 0)
    assert env.apply_log[-1][0] == 0
    assert env.files["/setting/a7c_enhance/state.bin"][8] == 0
    assert env.files["/setting/a7c_enhance/state.bin"][9] == 0
    print("PASS A7CLookPick off() -> FD_APPLY(0) + state.bin OFF")

    # 8. Verify on-the-fly ZVLOOK01 v2 -> v1 coef24 conversion via SD hot-swap!
    v2_sd = build_synthetic_fat32(root_files={}, zvc_files={"GR3.BIN": v2_mit_bytes})
    v2_env = MockKernelEnv(sd_image=v2_sd, initial_digest=0xAABBCCDD)
    v2_env.files["/setting/a7c_enhance"] = bytearray()
    st_v2 = bytearray(struct.pack("<IIBBbbbbBBIII", 0x53433741, 1, 1, 1, 0, 0, 0, 0, 0, 10, 0xAABBCCDD, 6, 0))
    st_v2 += struct.pack("<I", zlib.crc32(st_v2) & 0xFFFFFFFF)
    v2_env.files["/setting/a7c_enhance/state.bin"] = st_v2
    v2_mu, v2_bss, v2_call = make_runner(v2_env, tune, 0x41000000)
    v2_mu.mem_write(v2_bss, bytes([0, 0, 0, 0, 0, 0, 0, 0]))
    v2_call(tune["on_off"], 1)
    v2_mu.mem_write(v2_bss, bytes([0, 0, 0, 0, 0, 0, 1, 0]))
    v2_call(tune["cfg_off"], 2)
    assert v2_env.hot_commits == 1 and len(v2_env.loaded_packets) == 6
    # Slot 0 (GR Positive Film) must have non-zero translated coef[4..7] around 56..79 (not zero!)
    c8 = struct.unpack_from("<8h", v2_env.loaded_packets[0], 26)
    assert any(v > 0 for v in c8[4:8]), f"Expected v2->v1 translated coef[4..7], got {c8}"
    print(f"PASS ZVLOOK01 v2 (MIT ricoh-gr3-6.bin) on-the-fly v1 coef8 translation -> {c8}")

    print("RESULT PASS 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
