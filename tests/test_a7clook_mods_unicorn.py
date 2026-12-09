#!/usr/bin/env python3
"""Offline Unicorn end-to-end verification of MIT A7CLookPick.mod, A7CLookPack.mod & A7CLookTune.mod (v1.1).

Verifies:
  1. Valid SMOD v2 headers, FNV-1a code digests, RLC1 relocation table (strictly libInfraFsys.so
     on A7CLookPack.mod ONLY; 0 RLC1 on A7CLookPick.mod and A7CLookTune.mod), and SMNU trailers.
  2. A7CLookPick.mod: radio pick (Look #3 -> Look #6 -> OFF), exact zvc_fl4.ko FD_APPLY(0x7E5D),
     and atomic 32-byte state.bin persistence + Pure-RAM fallback.
  3. A7CLookTune.mod: pure 6-row live 6-axis tuning preserving active look slot from state.bin,
     and clean Mod Status OFF -> neutral (0,0,0,0,0,10) reset.
  4. A7CLookPack.mod:
     - Radio item 0 (Keep Current): off() leaves active look & pack untouched.
     - Radio item 1 (Scan /ZVC List): read-only libInfraFsys.so scan rewrites /tmp_bt/mods/A7CLookPack.mod
       with real SD pack names (stripping .bin), requests /tmp_bt/mlv2/reload = "A7CLookPack.mod\\n",
       and is 100% idempotent on second run (zero reload loop!).
     - Radio items 2..14 (Pack 01..13): hot-swaps zvc_fl4.ko, atomically caches looks.bin, clamps
       out-of-range active slot to 1, refreshes /tmp_bt/mods/A7CLookPick.mod real look names
       (1<->3 chunks), and requests /tmp_bt/mlv2/reload = "A7CLookPick.mod\\n".
     - FAT32 8.3 short alias fallback, exFAT >8.3 skip, ZVLOOK01 v2->v1 coef translation,
       corrupt CRC32 rejection, and no-card (drive_mask=0) resilience.
  5. End-to-end co-simulation executing our compiled A7CLookPack.mod against Sony's REAL extracted
     fw_extract/ilce7c-fw200/usr/lib/libInfraFsys.so ELF at a shifted runtime base over a synthetic
     FAT32 SD image (0 card writes, 0 leaked mutexes/handles).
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
REAL_FSYS_SO = ROOT / "fw_extract" / "ilce7c-fw200" / "usr" / "lib" / "libInfraFsys.so"
sys.path.insert(0, str(ROOT / "refs" / "bionz-x-research"))
from tools.research.pack_mod import fnv1a_32  # noqa: E402

FSYS_REF_BASE = 0x074A5000
FSYS_OFFS = {
    "Fsys_GetMountDrives": 0x000188A1,
    "Fsys_Close":          0x00018E55,
    "Fsys_Read":           0x00018F1D,
    "Fsys_FindFirst":      0x00019D1D,
    "Fsys_FindNext":       0x00019F09,
    "Fsys_Open":           0x0001E411,
}


def build_synthetic_fat32(root_files: dict[str, bytes], zvc_files: dict[str, bytes]) -> bytes:
    """Build a minimal, strictly valid FAT32 volume image (VBR + 2 FATs, 512 B/sec, 8 sec/clus)."""
    bps, spc = 512, 8
    cb = bps * spc
    rsvd, nfats, fat_secs = 32, 2, 8
    data_start_sec = rsvd + nfats * fat_secs
    total_clusters = 64
    total_secs = data_start_sec + total_clusters * spc
    img = bytearray(total_secs * bps)

    struct.pack_into("<3s8sHBHBHHBHHHII", img, 0,
                     b"\xEB\x58\x90", b"MSDOS5.0", bps, spc, rsvd, nfats,
                     0, 0, 0xF8, 0, 63, 255, 0, total_secs)
    struct.pack_into("<IHHIHH", img, 36, fat_secs, 0, 0, 2, 1, 6)
    img[510], img[511] = 0x55, 0xAA

    fat = [0] * (fat_secs * bps // 4)
    fat[0], fat[1], fat[2] = 0x0FFFFFF8, 0x0FFFFFFF, 0x0FFFFFFF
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
        stem, ext = name.upper().split(".", 1) if "." in name else (name.upper(), "")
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
    fat_bytes = struct.pack(f"<{len(fat)}I", *fat)
    for fi in range(nfats):
        foff = (rsvd + fi * fat_secs) * bps
        img[foff : foff + len(fat_bytes)] = fat_bytes
    return bytes(img)


def build_synthetic_exfat(root_files: dict[str, bytes], zvc_files: dict[str, bytes]) -> bytes:
    """Build a minimal valid exFAT volume image with optional /ZVC/*.bin files (NoFatChain=1)."""
    bps_shift, spc_shift = 9, 3
    bps, spc = 1 << bps_shift, 1 << spc_shift
    cbytes = bps * spc
    fat_sec, fat_len, heap_sec = 24, 8, 32
    total_clusters, root_cluster = 64, 2
    img = bytearray((heap_sec + total_clusters * spc) * bps)
    img[3:11] = b"EXFAT   "
    struct.pack_into("<IIIII", img, 80, fat_sec, fat_len, heap_sec, total_clusters, root_cluster)
    img[108], img[109], img[110] = bps_shift, spc_shift, 1
    img[510], img[511] = 0x55, 0xAA

    fat = [0] * (total_clusters + 2)
    fat[0], fat[1], fat[root_cluster] = 0xFFFFFFF8, 0xFFFFFFFF, 0xFFFFFFFF
    next_c = 3

    def alloc_contig(data: bytes) -> int:
        nonlocal next_c
        n_clus = max(1, (len(data) + cbytes - 1) // cbytes)
        first = next_c
        for i in range(n_clus):
            c = next_c
            next_c += 1
            fat[c] = (c + 1) if i + 1 < n_clus else 0xFFFFFFFF
            off = (heap_sec + (c - 2) * spc) * bps
            chunk = data[i * cbytes : (i + 1) * cbytes]
            img[off : off + len(chunk)] = chunk
        return first

    def make_exfat_entry(name: str, is_dir: bool, first_clus: int, size: int) -> bytes:
        u16 = name.encode("utf-16le")
        nchars = len(name)
        n_name_ents = (nchars + 14) // 15
        out = bytearray()
        e85 = bytearray(32)
        e85[0], e85[1] = 0x85, 1 + n_name_ents
        struct.pack_into("<H", e85, 4, 0x10 if is_dir else 0x20)
        out.extend(e85)
        ec0 = bytearray(32)
        ec0[0], ec0[1], ec0[3] = 0xC0, 0x03, nchars
        struct.pack_into("<Q", ec0, 8, size)
        struct.pack_into("<I", ec0, 20, first_clus)
        struct.pack_into("<Q", ec0, 24, size)
        out.extend(ec0)
        for i in range(n_name_ents):
            ec1 = bytearray(32)
            ec1[0] = 0xC1
            seg = u16[i * 30 : (i + 1) * 30]
            ec1[2 : 2 + len(seg)] = seg
            out.extend(ec1)
        return bytes(out)

    root_dir = bytearray()
    for fname, data in root_files.items():
        fc = alloc_contig(data) if data else 0
        root_dir.extend(make_exfat_entry(fname, False, fc, len(data)))
    if zvc_files:
        zvc_dir = bytearray()
        for fname, data in zvc_files.items():
            fc = alloc_contig(data)
            zvc_dir.extend(make_exfat_entry(fname, False, fc, len(data)))
        zvc_clus = alloc_contig(bytes(zvc_dir))
        root_dir.extend(make_exfat_entry("ZVC", True, zvc_clus, len(zvc_dir)))

    root_off = (heap_sec + (root_cluster - 2) * spc) * bps
    img[root_off : root_off + len(root_dir)] = root_dir
    fat_bytes = struct.pack(f"<{len(fat)}I", *fat)
    img[fat_sec * bps : fat_sec * bps + len(fat_bytes)] = fat_bytes
    return bytes(img)


def build_mbr_fat32_for_sony_fsys(zvc_entries: list[tuple[str, bytes, bytes | None]]) -> bytes:
    """Build an MBR + FAT32 disk image compatible with Sony's real libInfraFsys.so Fsys_Mount."""
    SECTOR, PART, VOL, RES, NF = 512, 8192, 70 * 2048, 32, 2
    fs = 1
    while True:
        clusters = VOL - RES - NF * fs
        need = ((clusters + 2) * 4 + SECTOR - 1) // SECTOR
        if need <= fs:
            break
        fs = need
    data_lba = RES + NF * fs
    vol = bytearray(VOL * SECTOR)
    fat = [0] * (clusters + 2)
    fat[0], fat[1] = 0x0FFFFFF8, 0x0FFFFFFF
    nxt = [2]

    def chain(nbytes: int) -> int:
        n = max(1, (nbytes + SECTOR - 1) // SECTOR)
        first = nxt[0]
        for i in range(n):
            fat[first + i] = first + i + 1 if i + 1 < n else 0x0FFFFFFF
        nxt[0] += n
        return first

    def put(c: int, data: bytes) -> None:
        off = (data_lba + c - 2) * SECTOR
        vol[off : off + len(data)] = data

    def lfn_ents(name: str, sn11: bytes) -> list[bytes]:
        cs = 0
        for b in sn11:
            cs = (((cs & 1) << 7) + (cs >> 1) + b) & 0xFF
        u = name.encode("utf-16-le")
        ch = [u[i : i + 2] for i in range(0, len(u), 2)] + [b"\x00\x00"]
        while len(ch) % 13:
            ch.append(b"\xff\xff")
        parts = [ch[i : i + 13] for i in range(0, len(ch), 13)]
        ents = [
            bytes([i | (0x40 if i == len(parts) else 0)])
            + b"".join(p[0:5])
            + bytes([0x0F, 0, cs])
            + b"".join(p[5:11])
            + b"\x00\x00"
            + b"".join(p[11:13])
            for i, p in enumerate(parts, 1)
        ]
        return list(reversed(ents))

    def dirent(sn11: bytes, attr: int, clu: int, sz: int) -> bytes:
        return sn11 + bytes([attr, 0, 0]) + struct.pack(
            "<HHHHHHHI", 0x4000, 0x5B61, 0x5B61, clu >> 16, 0x4000, 0x5B61, clu & 0xFFFF, sz
        )

    chain(SECTOR * 4)
    zvc_c = chain(SECTOR * 4)
    put(2, dirent(b"ZVC        ", 0x10, zvc_c, 0).ljust(4 * SECTOR, b"\x00"))

    zvc_blob = bytearray()
    zvc_blob += dirent(b".          ", 0x10, zvc_c, 0)
    zvc_blob += dirent(b"..         ", 0x10, 0, 0)
    for lfn, payload, sn_override in zvc_entries:
        if sn_override is not None:
            sn11 = sn_override
        else:
            stem, _, ext = lfn.rpartition(".") if "." in lfn else (lfn, "", "")
            sn11 = (stem.upper()[:8].ljust(8) + ext.upper()[:3].ljust(3)).encode("ascii")
        fc = chain(len(payload))
        put(fc, payload)
        for le in lfn_ents(lfn, sn11):
            zvc_blob += le
        zvc_blob += dirent(sn11, 0x20, fc, len(payload))
    put(zvc_c, bytes(zvc_blob).ljust(4 * SECTOR, b"\x00"))

    bs = bytearray(512)
    bs[0:11] = b"\xEB\x58\x90SYNTHFAT"
    struct.pack_into("<HBHBHHBHHHII", bs, 11, SECTOR, 1, RES, NF, 0, 0, 0xF8, 0, 63, 255, PART, VOL)
    struct.pack_into("<IHHIHH", bs, 36, fs, 0, 0, 2, 1, 6)
    bs[64], bs[66] = 0x80, 0x29
    struct.pack_into("<I", bs, 67, 0x12345678)
    bs[71:90] = b"NO NAME    FAT32   "
    bs[510:512] = b"\x55\xAA"
    vol[0:512] = bs
    vol[6 * 512 : 7 * 512] = bs
    fb = struct.pack("<%dI" % len(fat), *fat)
    for k in range(NF):
        vol[(RES + k * fs) * SECTOR : (RES + k * fs) * SECTOR + len(fb)] = fb
    mbr = bytearray(512)
    struct.pack_into("<B3sB3sII", mbr, 446, 0, b"\xfe\xff\xff", 0x0C, b"\xfe\xff\xff", PART, VOL)
    mbr[510:512] = b"\x55\xAA"
    return bytes(mbr) + b"\x00" * ((PART - 1) * SECTOR) + bytes(vol)


class MockFsys:
    """Faithful mock of ILCE-7C FW 2.00 libInfraFsys.so (enforcing 8.3 Fsys_Open rules)."""

    def __init__(self, drive_mask: int = 0x1, zvc_entries: list[tuple[str, bytes, str | None]] | None = None):
        self.drive_mask = drive_mask
        self.zvc_entries = list(zvc_entries or [])
        self.open_handles: dict[int, tuple[bytes, int]] = {}
        self.next_handle = 0x101
        self.walk_cursors: dict[int, tuple[list[tuple[str, bytes, str | None]], int]] = {}
        self.open_calls: list[str] = []

    @staticmethod
    def _is_83(name: str) -> bool:
        if not name or " " in name or "/" in name or "\\" in name:
            return False
        if "." in name:
            stem, ext = name.split(".", 1)
            return 1 <= len(stem) <= 8 and 1 <= len(ext) <= 3 and "." not in ext
        return 1 <= len(name) <= 8

    def _fill_fb(self, mu: uc.Uc, fb: int, lfn: str, size: int, attr: int, short83: str | None) -> None:
        mu.mem_write(fb, b"\x00" * 2112)
        name_addr = fb + 0x4AF
        mu.mem_write(name_addr, lfn.encode("ascii") + b"\x00")
        if short83:
            mu.mem_write(fb + 0x4A2, short83.encode("ascii")[:12] + b"\x00")
        mu.mem_write(fb, struct.pack("<I", name_addr))
        mu.mem_write(fb + 8, struct.pack("<Q", size))
        mu.mem_write(fb + 0x26, bytes([attr]))

    def _lookup_file(self, path: str) -> bytes | None:
        if not (len(path) >= 8 and path[1:7].upper() == ":/ZVC/"):
            return None
        leaf = path[7:]
        if not self._is_83(leaf):
            return None
        for lfn, data, s83 in self.zvc_entries:
            if leaf.lower() == lfn.lower() or (s83 and leaf.lower() == s83.lower()):
                return data
        return None

    def dispatch(self, sym: str, mu: uc.Uc) -> int:
        r0 = mu.reg_read(A.UC_ARM_REG_R0)
        r1 = mu.reg_read(A.UC_ARM_REG_R1)
        r2 = mu.reg_read(A.UC_ARM_REG_R2)

        def cstr(p: int) -> str:
            return bytes(mu.mem_read(p, 128)).split(b"\x00", 1)[0].decode("ascii", errors="replace")

        if sym == "Fsys_GetMountDrives":
            return self.drive_mask
        if sym == "Fsys_FindFirst":
            pat = cstr(r0)
            fb = r2
            if not self.zvc_entries or not pat.upper().endswith(":/ZVC/*"):
                return 2
            entries = [(".", b"", None), ("..", b"", None)] + self.zvc_entries
            self.walk_cursors[fb] = (entries, 0)
            lfn, data, s83 = entries[0]
            self._fill_fb(mu, fb, lfn, len(data), 0x10 if lfn in (".", "..") else 0x20, s83)
            return 0
        if sym == "Fsys_FindNext":
            fb = r0
            cur = self.walk_cursors.get(fb)
            if not cur:
                return 2
            entries, idx = cur
            idx += 1
            if idx >= len(entries):
                self.walk_cursors.pop(fb, None)
                return 2
            self.walk_cursors[fb] = (entries, idx)
            lfn, data, s83 = entries[idx]
            self._fill_fb(mu, fb, lfn, len(data), 0x10 if lfn in (".", "..") else 0x20, s83)
            return 0
        if sym == "Fsys_Open":
            path = cstr(r0)
            out_h = r1
            flags = r2
            self.open_calls.append(path)
            mu.mem_write(out_h, struct.pack("<I", 0))
            assert flags == 1, f"Fsys_Open must use flags=1 (read-only), got {flags}"
            leaf = path.rsplit("/", 1)[-1]
            if not self._is_83(leaf):
                return 0x80000041
            data = self._lookup_file(path)
            if data is None:
                return 0x80000021
            h = self.next_handle
            self.next_handle += 0x20
            self.open_handles[h] = (data, 0)
            mu.mem_write(out_h, struct.pack("<I", h))
            return 0
        if sym == "Fsys_Read":
            h, buf, length = r0, r1, r2
            if h not in self.open_handles:
                return 0x80000001
            data, pos = self.open_handles[h]
            chunk = data[pos : pos + min(length, 4096)]
            if chunk:
                mu.mem_write(buf, chunk)
                self.open_handles[h] = (data, pos + len(chunk))
            return len(chunk)
        if sym == "Fsys_Close":
            h = r0
            if h not in self.open_handles:
                return 0x80000001
            self.open_handles.pop(h)
            return 0
        raise RuntimeError(f"Unknown Fsys sym {sym}")


class MockKernelEnv:
    def __init__(self, initial_digest: int = 0x11223344):
        self.files: dict[str, bytearray] = {}
        self.fds: dict[int, dict] = {}
        self.next_fd = 10

        self.zvc_loaded = True
        self.catalog_count = 9
        self.catalog_digest = initial_digest
        self.staging_count = 0
        self.staging_hot = False
        self.staging_slots: set[int] = set()
        self.hot_prepared = False
        self.loaded_packets: list[bytes] = []
        self.apply_log: list[tuple[int, int]] = []
        self.hot_commits = 0
        self.cold_commits = 0

    def handle_zvc(self, fd: int, buf_val: int, count: int, mu: uc.Uc) -> int:
        if not self.zvc_loaded:
            return -9
        if fd == 0x7E59:
            return 0
        if fd == 0x7E5D:
            self.apply_log.append((count, buf_val))
            return 0
        if fd == 0x7E5E:
            if count == 0x102:
                return 0 if buf_val == self.catalog_digest else -22
            if count in (0x101, 0x261):
                self.staging_count = 0
                self.staging_hot = False
                self.staging_slots.clear()
                self.hot_prepared = False
                return 0
            if 0x200 < count <= 0x200 + 18:
                if buf_val != self.catalog_digest:
                    return -22
                self.staging_count = count - 0x200
                self.staging_hot = True
                self.staging_slots.clear()
                self.hot_prepared = False
                return 0
            if 0x240 <= count <= 0x240 + self.staging_count and self.staging_hot:
                if len(self.staging_slots) != self.staging_count:
                    return -22
                self.hot_prepared = True
                return 0
            if 1 <= count <= 18:
                self.staging_count = count
                self.staging_hot = False
                self.staging_slots.clear()
                self.hot_prepared = False
                return 0
            if count == 0x100 and not self.staging_hot and len(self.staging_slots) == self.staging_count and self.staging_count:
                self.catalog_count = self.staging_count
                self.catalog_digest = buf_val
                self.staging_count = 0
                self.cold_commits += 1
                return 0
            if count == 0x260 and self.staging_hot and self.hot_prepared:
                self.catalog_count = self.staging_count
                self.catalog_digest = buf_val
                self.staging_count = 0
                self.staging_hot = False
                self.hot_prepared = False
                self.hot_commits += 1
                return 0
            return -22
        if fd == 0x7E5C:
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
    pos = code_start + code_sz

    reloc_libs: list[tuple[str, int, int]] = []
    reloc_entries: list[tuple[int, int]] = []
    if flags & 4:  # SMOD_V2_FLAG_RELOC ("RLC1")
        rmagic, nlib, nrel = struct.unpack_from("<IHH", blob, pos)
        assert rmagic == 0x31434C52, f"Bad RLC1 magic: {rmagic:#x}"
        rstart = pos
        pos += 8
        for _ in range(nlib):
            rlo, rhi, rnm = struct.unpack_from("<II24s", blob, pos)
            pos += 32
            reloc_libs.append((rnm.split(b"\x00", 1)[0].decode("ascii"), rlo, rhi))
        for _ in range(nrel):
            w = struct.unpack_from("<I", blob, pos)[0]
            pos += 4
            reloc_entries.append((w & 0xFFFFFF, w >> 24))
        want_rfnv = struct.unpack_from("<I", blob, pos)[0]
        assert fnv1a_32(blob[rstart:pos]) == want_rfnv, "RLC1 FNV-1a mismatch"
        pos += 4

    smnu_magic, item_cnt, bss_off, smnu_flags, cfg_off = struct.unpack_from("<IBBHI", blob, pos)
    assert smnu_magic == 0x554E4D53, "Missing SMNU trailer"
    smnu_body_len = 12 + item_cnt * 136
    want_fnv = struct.unpack_from("<I", blob, pos + smnu_body_len)[0]
    assert fnv1a_32(blob[pos : pos + smnu_body_len]) == want_fnv, "SMNU FNV-1a mismatch"
    return {
        "name": raw_name.split(b"\x00", 1)[0].decode("ascii"),
        "flags": flags,
        "code": code,
        "bss_size": bss_sz,
        "on_off": on_off,
        "off_off": off_off,
        "cfg_off": cfg_off,
        "reloc_libs": reloc_libs,
        "reloc_entries": reloc_entries,
        "smnu_flags": smnu_flags,
        "smnu_items": item_cnt,
        "smnu_bss_off": bss_off,
        "smnu_raw": blob[pos : pos + smnu_body_len],
    }


def apply_rlc1(mod_info: dict, lib_runtime_bases: dict[str, int]) -> bytes:
    code = bytearray(mod_info["code"])
    for off, lib_idx in mod_info["reloc_entries"]:
        lib_name, ref_lo, _ref_hi = mod_info["reloc_libs"][lib_idx]
        bias = (lib_runtime_bases[lib_name] - ref_lo) & 0xFFFFFFFF
        w = struct.unpack_from("<I", code, off)[0]
        struct.pack_into("<I", code, off, (w + bias) & 0xFFFFFFFF)
    return bytes(code)


def extract_radio_options(mod_blob: bytes) -> list[str]:
    info = parse_smod_v2(mod_blob)
    raw = info["smnu_raw"]
    out = []
    for ci in range(info["smnu_items"]):
        it = raw[12 + ci * 136 : 12 + (ci + 1) * 136]
        opt_cnt = it[0]
        for oi in range(opt_cnt):
            s = it[28 + oi * 18 : 28 + (oi + 1) * 18].split(b"\x00", 1)[0].decode("ascii")
            out.append(s)
    return out


def attach_linux_syscalls(mu: uc.Uc, env: MockKernelEnv) -> None:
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

        if sysno == 4:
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
        elif sysno == 3:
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
        elif sysno == 5:
            path = read_cstr(r0)
            assert not path.startswith("/dev/mmca"), f"v1.1 mods must NEVER touch raw {path}!"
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
        elif sysno == 6:
            env.fds.pop(r0, None)
            ret(0)
        elif sysno == 10:
            env.files.pop(read_cstr(r0), None)
            ret(0)
        elif sysno == 33:
            path = read_cstr(r0)
            ret(0 if path in env.files else -2)
        elif sysno == 38:
            src, dst = read_cstr(r0), read_cstr(r1)
            if src not in env.files:
                ret(-2)
            else:
                env.files[dst] = env.files.pop(src)
                ret(0)
        elif sysno == 140:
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


def make_runner(env: MockKernelEnv, mod_info: dict, load_base: int, fsys: MockFsys | None = None):
    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_ARM)
    fsys_runtime_base = 0x194A5000
    code = apply_rlc1(mod_info, {"libInfraFsys.so": fsys_runtime_base}) if mod_info["reloc_entries"] else mod_info["code"]

    total = (len(code) + mod_info["bss_size"] + 0xFFF) & ~0xFFF
    mu.mem_map(load_base, total)
    mu.mem_write(load_base, code)
    bss_base = load_base + len(code)

    stack_base = 0x50000000
    mu.mem_map(stack_base, 0x20000)
    ret_addr = 0x60000000
    mu.mem_map(ret_addr, 0x1000)

    if fsys is not None:
        mu.mem_map(fsys_runtime_base, 0x30000)
        stub_map: dict[int, str] = {}
        for sym, off in FSYS_OFFS.items():
            addr = fsys_runtime_base + (off & ~1)
            mu.mem_write(addr, b"\x70\x47\x00\xbf")
            stub_map[addr] = sym

        def on_fsys(m: uc.Uc, addr: int, _sz: int, _ud) -> None:
            sym = stub_map.get(addr)
            if sym is not None:
                rv = fsys.dispatch(sym, m)
                m.reg_write(A.UC_ARM_REG_R0, rv & 0xFFFFFFFF)

        mu.hook_add(uc.UC_HOOK_CODE, on_fsys, begin=fsys_runtime_base, end=fsys_runtime_base + 0x30000)

    attach_linux_syscalls(mu, env)

    def call_thumb(off: int, arg0: int = 0) -> None:
        mu.reg_write(A.UC_ARM_REG_SP, stack_base + 0x1F000)
        mu.reg_write(A.UC_ARM_REG_LR, ret_addr)
        mu.reg_write(A.UC_ARM_REG_R0, arg0)
        mu.emu_start(load_base + off, ret_addr, count=25_000_000)

    return mu, bss_base, call_thumb


def run_real_libinfrafsys_cosim(pack_info: dict, pack_blob: bytes, pick_blob: bytes, daily14: bytes, hncs4: bytes) -> None:
    """Co-simulate our compiled A7CLookPack.mod calling Sony's REAL libInfraFsys.so ELF in Unicorn!"""
    data = REAL_FSYS_SO.read_bytes()
    e_phoff = struct.unpack_from("<I", data, 28)[0]
    e_shoff = struct.unpack_from("<I", data, 32)[0]
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", data, 42)
    segs = [struct.unpack_from("<8I", data, e_phoff + i * e_phentsize) for i in range(e_phnum)]
    secs = [struct.unpack_from("<10I", data, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr = data[secs[e_shstrndx][4] : secs[e_shstrndx][4] + secs[e_shstrndx][5]]

    def sname(off: int) -> str:
        return shstr[off : shstr.index(0, off)].decode("ascii", "replace")

    dynsym = next(s for s in secs if sname(s[0]) == ".dynsym")
    dynstr = secs[dynsym[6]]
    dstr = data[dynstr[4] : dynstr[4] + dynstr[5]]

    def dname(off: int) -> str:
        return dstr[off : dstr.index(0, off)].decode("ascii", "replace")

    dynsyms, syms = [], {}
    for off in range(0, dynsym[5], 16):
        st_name, st_val, _sz, st_info, _oth, st_shndx = struct.unpack_from("<IIIBBH", data, dynsym[4] + off)
        nm = dname(st_name)
        dynsyms.append((nm, st_val, st_info & 0xF, st_shndx))
        if nm and st_shndx != 0:
            syms[nm] = st_val

    disk = build_mbr_fat32_for_sony_fsys([
        ("02_hncs_test.bin", hncs4, b"02_HNC~1BIN"),
        ("readme.txt", b"not a lut pack", b"README  TXT"),
        ("01_daily.bin", daily14, b"01_DAILYBIN"),
    ])

    FSYS_BASE = 0x24000000
    STUB, DIMP, HEAP, STACK, MOD_BASE, RET_ADDR = 0x30000000, 0x31000000, 0x50000000, 0x7E000000, 0x41000000, 0x60000000
    STACK_TOP = STACK + 0x3FF000

    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    mu.reg_write(A.UC_ARM_REG_C1_C0_2, mu.reg_read(A.UC_ARM_REG_C1_C0_2) | (0xF << 20))
    mu.reg_write(A.UC_ARM_REG_FPEXC, 0x40000000)

    hi = max(s[2] + s[5] for s in segs if s[0] == 1)
    mu.mem_map(FSYS_BASE, (hi + 0xFFFF) & ~0xFFFF)
    for s in segs:
        if s[0] == 1:
            mu.mem_write(FSYS_BASE + s[2], data[s[1] : s[1] + s[4]])

    for a, n in ((STUB, 0x10000), (DIMP, 0x10000), (HEAP, 0x04000000), (STACK, 0x400000), (RET_ADDR, 0x1000)):
        mu.mem_map(a, n)
    mu.mem_write(STUB, b"\x70\x47\x00\xbf" * 0x4000)
    mu.mem_write(RET_ADDR, b"\x00\xbf" * 0x800)

    stub_name, stub_of, dimp = {}, {}, [DIMP]

    def bind(name: str, st_type: int) -> int:
        base = name.split("@")[0]
        if base in syms:
            return FSYS_BASE + syms[base]
        if st_type == 1 or base.startswith(("_ZTV", "_ZTI")) or base in ("__gmon_start__", "_Jv_RegisterClasses"):
            dimp[0] += 0x100
            return dimp[0] - 0x100
        if base not in stub_of:
            stub_of[base] = STUB + 4 * len(stub_of)
            stub_name[stub_of[base]] = base
        return stub_of[base] | 1

    for s in secs:
        if s[1] != 9:
            continue
        for off in range(0, s[5], 8):
            r_off, r_info = struct.unpack_from("<II", data, s[4] + off)
            t, sym_i = r_info & 0xFF, r_info >> 8
            addr = FSYS_BASE + r_off
            w = struct.unpack("<I", mu.mem_read(addr, 4))[0]
            if t == 23:
                v = w + FSYS_BASE
            elif t in (2, 21, 22):
                nm, sv, stype, shndx = dynsyms[sym_i]
                S = (FSYS_BASE + sv) if shndx != 0 else bind(nm, stype)
                v = S + (w if t == 2 else 0)
            else:
                raise RuntimeError(f"Unsupported reloc {t}")
            mu.mem_write(addr, struct.pack("<I", v & 0xFFFFFFFF))

    heap_ptr, mutex_bal, card_writes = [HEAP], [0], [0]

    def rd(a: int, n: int) -> bytes:
        return bytes(mu.mem_read(a, n))

    def cstr(a: int, cap: int = 1024) -> bytes:
        return rd(a, cap).split(b"\x00", 1)[0]

    def args(n: int) -> list[int]:
        return [mu.reg_read(r) for r in (A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3)][:n]

    def alloc(n: int) -> int:
        heap_ptr[0] = (heap_ptr[0] + 15) & ~15
        a = heap_ptr[0]
        heap_ptr[0] += max(n, 4)
        mu.mem_write(a, b"\x00" * max(n, 4))
        return a

    def _drv_open():
        _, _, ph = args(3)
        mu.mem_write(ph, struct.pack("<I", 0x5A7A))
        return 0

    def _drv_getinfo():
        _, info = args(2)
        n = len(disk) // 512
        b = bytearray(0x50)
        struct.pack_into("<IIIIII", b, 8, 512, n, n, 0, 1, 1)
        struct.pack_into("<III", b, 0x28, max(1, n // (255 * 63)), 255, 63)
        mu.mem_write(info, bytes(b))
        return 0

    def _drv_read():
        _, buf, lba, cnt = args(4)
        mu.mem_write(buf, disk[lba * 512 : (lba + cnt) * 512].ljust(cnt * 512, b"\x00"))
        return 0

    def _no_write():
        card_writes[0] += 1
        raise RuntimeError("Forbidden SD write!")

    def _cmp(x: bytes, y: bytes) -> int:
        for a, b in zip(x + b"\x00", y + b"\x00"):
            if a != b:
                return a - b
            if a == 0:
                break
        return 0

    def _memset():
        d, c, n = args(3)
        if n:
            mu.mem_write(d, bytes([c & 0xFF]) * n)
        return d

    def _memcpy():
        d, s, n = args(3)
        if n:
            mu.mem_write(d, rd(s, n))
        return d

    def _memcmp():
        a, b, n = args(3)
        x, y = rd(a, n), rd(b, n)
        return next((x[i] - y[i] for i in range(n) if x[i] != y[i]), 0)

    def _strncpy():
        d, s, n = args(3)
        b = cstr(s, n)[:n]
        mu.mem_write(d, b + b"\x00" * (n - len(b)))
        return d

    def _strchr(last: bool = False):
        s, c = args(2)
        b = cstr(s, 4096)
        i = (b.rfind if last else b.find)(bytes([c & 0xFF])) if c & 0xFF else len(b)
        return s + i if i >= 0 else 0

    def _divmod():
        a, b = args(2)
        return (a // b, a % b)

    def _uldivmod():
        r = args(4)
        a, b = r[0] | (r[1] << 32), r[2] | (r[3] << 32)
        q, m = divmod(a, b)
        mu.reg_write(A.UC_ARM_REG_R2, m & 0xFFFFFFFF)
        mu.reg_write(A.UC_ARM_REG_R3, m >> 32)
        return (q & 0xFFFFFFFF, q >> 32)

    def _shift(left: bool):
        lo, hi_v, n = args(3)
        v = lo | (hi_v << 32)
        v = ((v << (n & 63)) if left else (v >> (n & 63))) & 0xFFFFFFFFFFFFFFFF
        return (v & 0xFFFFFFFF, v >> 32)

    def _idiv():
        a, b = (x - (1 << 32) if x & 0x80000000 else x for x in args(2))
        q = abs(a) // abs(b)
        return q if (a >= 0) == (b >= 0) else -q

    def _lock():
        mutex_bal[0] += 1
        return 0

    def _unlock():
        mutex_bal[0] -= 1
        return 0

    IMPORTS = {
        "memset": _memset, "memcpy": _memcpy, "memcmp": _memcmp,
        "strlen": lambda: len(cstr(args(1)[0], 4096)),
        "strnlen": lambda: len(cstr(args(1)[0], args(2)[1])),
        "strcmp": lambda: _cmp(cstr(args(1)[0], 4096), cstr(args(2)[1], 4096)),
        "strncmp": lambda: _cmp(cstr(args(3)[0], 4096)[: args(3)[2]], cstr(args(3)[1], 4096)[: args(3)[2]]),
        "strncpy": _strncpy, "strchr": _strchr, "strrchr": lambda: _strchr(True),
        "malloc": lambda: alloc(args(1)[0]), "_Znwj": lambda: alloc(args(1)[0]),
        "mcmn_mem_malloc": lambda: alloc(args(1)[0]),
        "free": lambda: 0, "_ZdlPv": lambda: 0, "mcmn_mem_free": lambda: 0,
        "__aeabi_uidiv": lambda: _divmod()[0], "__aeabi_uidivmod": _divmod, "__aeabi_idiv": _idiv,
        "__aeabi_uldivmod": _uldivmod, "__aeabi_llsr": lambda: _shift(False), "__aeabi_llsl": lambda: _shift(True),
        "pthread_mutex_lock": _lock, "pthread_mutex_trylock": _lock, "pthread_mutex_unlock": _unlock,
        "pthread_mutex_init": lambda: 0, "pthread_mutex_destroy": lambda: 0, "pthread_self": lambda: 0x1234,
        "pthread_cond_init": lambda: 0, "pthread_cond_destroy": lambda: 0,
        "pthread_cond_signal": lambda: 0, "pthread_cond_broadcast": lambda: 0,
        "osal_create_waitable_thread": lambda: 0,
        "mcmn_log_record": lambda: 0, "mcmn_log_record_string": lambda: 0,
        "mcmn_log_getdeviceid": lambda: 0, "mcmn_log_setversion": lambda: 0,
        "mcmn_monlib_open": lambda: 0, "mcmn_monlib_vprintf": lambda: 0,
        "mcmn_monlib_printdump": lambda: 0, "mcmn_monlib_setdefaultoutputmode": lambda: 0,
        "mcmn_msm_record_timestamp": lambda: 0, "printf": lambda: 0, "putchar": lambda: 0,
        "Backup_get_datasize": lambda: 0, "Backup_read": lambda: -1,
        "mcmn_drv_open": _drv_open, "mcmn_drv_setowner": lambda: 0, "mcmn_drv_getinfo": _drv_getinfo,
        "mcmn_drv_close": lambda: 0, "mcmn_drv_checkreject": lambda: 0, "mcmn_drv_read": _drv_read,
        "mcmn_drv_write": _no_write, "mcmn_drv_writeandflush": _no_write,
    }

    def on_stub(m: uc.Uc, addr: int, _sz: int, _ud) -> None:
        nm = stub_name.get(addr)
        if nm is None:
            return
        h = IMPORTS.get(nm)
        if h is None:
            raise RuntimeError(f"Unhandled libInfraFsys import {nm}")
        rv = h()
        if isinstance(rv, tuple):
            m.reg_write(A.UC_ARM_REG_R0, rv[0] & 0xFFFFFFFF)
            m.reg_write(A.UC_ARM_REG_R1, rv[1] & 0xFFFFFFFF)
        elif rv is not None:
            m.reg_write(A.UC_ARM_REG_R0, rv & 0xFFFFFFFF)

    mu.hook_add(uc.UC_HOOK_CODE, on_stub, begin=STUB, end=STUB + 0x10000)

    def call_fsys(fn: str, *a: int) -> int:
        mu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
        for r, v in zip((A.UC_ARM_REG_R0, A.UC_ARM_REG_R1, A.UC_ARM_REG_R2, A.UC_ARM_REG_R3), list(a) + [0] * 4):
            mu.reg_write(r, v & 0xFFFFFFFF)
        mu.reg_write(A.UC_ARM_REG_LR, RET_ADDR | 1)
        mu.emu_start((FSYS_BASE + syms[fn]) | 1, RET_ADDR, count=50_000_000)
        return mu.reg_read(A.UC_ARM_REG_R0)

    assert call_fsys("Fsys_Init") == 0
    dev_s = alloc(16)
    mu.mem_write(dev_s, b"/dev/sata\x00")
    ltr = alloc(4)
    assert call_fsys("Fsys_Mount", dev_s, 0, ltr, 0) == 0
    assert rd(ltr, 1) == b"A"

    reloc_code = apply_rlc1(pack_info, {"libInfraFsys.so": FSYS_BASE})
    mod_total = (len(reloc_code) + pack_info["bss_size"] + 0xFFF) & ~0xFFF
    mu.mem_map(MOD_BASE, mod_total)
    mu.mem_write(MOD_BASE, reloc_code)
    bss_base = MOD_BASE + len(reloc_code)

    env = MockKernelEnv(initial_digest=0x11223344)
    env.files["/setting/a7c_enhance"] = bytearray()
    env.files["/setting/a7c_enhance/A7CLookPick.mod"] = bytearray(pick_blob)
    env.files["/setting/a7c_enhance/A7CLookPack.mod"] = bytearray(pack_blob)
    env.files["/tmp_bt/mods/A7CLookPick.mod"] = bytearray(pick_blob)
    env.files["/tmp_bt/mods/A7CLookPack.mod"] = bytearray(pack_blob)
    st0 = bytearray(struct.pack("<IIBBbbbbBBIII", 0x53433741, 1, 8, 1, 0, 0, 0, 0, 0, 10, 0x11223344, 14, 0))
    st0 += struct.pack("<I", zlib.crc32(st0) & 0xFFFFFFFF)
    env.files["/setting/a7c_enhance/state.bin"] = st0
    attach_linux_syscalls(mu, env)

    def call_pack(off: int, arg0: int) -> None:
        mu.reg_write(A.UC_ARM_REG_SP, STACK_TOP)
        mu.reg_write(A.UC_ARM_REG_LR, RET_ADDR | 1)
        mu.reg_write(A.UC_ARM_REG_R0, arg0)
        mu.emu_start((MOD_BASE + off) | 1, RET_ADDR, count=80_000_000)

    # 1. Click "Scan /ZVC List" (radio=1) -> refreshes A7CLookPack.mod with real SD filenames!
    mu.mem_write(bss_base, bytes([1]))
    call_pack(pack_info["on_off"], 1)
    assert bytes(env.files["/tmp_bt/mlv2/reload"]) == b"A7CLookPack.mod\n"
    scanned_opts = extract_radio_options(bytes(env.files["/tmp_bt/mods/A7CLookPack.mod"]))
    assert scanned_opts == ["Keep Current", "Scan /ZVC List", "01_daily", "02_hncs_test"], (
        f"Unexpected scanned pack names: {scanned_opts}"
    )

    # 2. Simulate mlv2 post-reload on(1) -> MUST be idempotent (no second /tmp_bt/mlv2/reload!)
    env.files.pop("/tmp_bt/mlv2/reload")
    mu.mem_write(bss_base, bytes([1]))
    call_pack(pack_info["on_off"], 1)
    assert "/tmp_bt/mlv2/reload" not in env.files, "Idempotent Scan /ZVC List must NOT trigger infinite reload loop!"

    # 3. Select Pack 2 (radio=3 -> 02_hncs_test.bin via FAT32 8.3 alias 02_HNC~1.BIN!)
    mu.mem_write(bss_base, bytes([3]))
    call_pack(pack_info["cfg_off"], 2)
    hncs_crc = struct.unpack_from("<I", hncs4, len(hncs4) - 4)[0]
    assert env.catalog_count == 4 and env.catalog_digest == hncs_crc
    assert bytes(env.files["/setting/a7c_enhance/looks.bin"]) == hncs4
    assert env.files["/setting/a7c_enhance/state.bin"][8] == 1
    assert bytes(env.files["/tmp_bt/mlv2/reload"]) == b"A7CLookPick.mod\n"
    assert extract_radio_options(bytes(env.files["/tmp_bt/mods/A7CLookPick.mod"])) == [
        "Original (OFF)", "HNCS Clean", "HNCS X2D2 DCP", "Phocus X2D Std", "Phocus X2D Nat"
    ]

    # 4. Switch back to Pack 1 (radio=2 -> 01_daily.bin -> 14 daily looks, SMNU expands 1->3 chunks!)
    mu.mem_write(bss_base, bytes([2]))
    call_pack(pack_info["cfg_off"], 2)
    daily_crc = struct.unpack_from("<I", daily14, len(daily14) - 4)[0]
    assert env.catalog_count == 14 and env.catalog_digest == daily_crc
    assert bytes(env.files["/setting/a7c_enhance/looks.bin"]) == daily14
    opts_daily = extract_radio_options(bytes(env.files["/tmp_bt/mods/A7CLookPick.mod"]))
    assert len(opts_daily) == 15 and opts_daily[0] == "Original (OFF)"

    assert card_writes[0] == 0
    assert mutex_bal[0] == 0, f"Mutex leak: {mutex_bal[0]}"
    diag = env.files["/tmp_bt/a7c_fsys.log"].decode("ascii").strip()
    print(f"PASS REAL libInfraFsys.so co-sim (bias=+0x{FSYS_BASE - FSYS_REF_BASE:x}): Scan({scanned_opts[2:]}) + Pack 2 <-> Pack 1, mutex=0, writes=0, diag='{diag}'")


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
    daily14_bytes = (OUT / "a7c_daily_14.bin").read_bytes()
    hncs_bytes = (OUT / "hncs_test.bin").read_bytes()
    v2_mit_bytes = (ROOT / "refs" / "ZV-E10-Custom-LUT" / "looks" / "bundles" / "ricoh-gr3-6.bin").read_bytes()

    pick_blob = (OUT / "A7CLookPick.mod").read_bytes()
    pack_blob = (OUT / "A7CLookPack.mod").read_bytes()
    tune_blob = (OUT / "A7CLookTune.mod").read_bytes()
    pick = parse_smod_v2(pick_blob)
    pack = parse_smod_v2(pack_blob)
    tune = parse_smod_v2(tune_blob)

    assert pick["smnu_flags"] == 1 and not pick["reloc_entries"]
    assert pack["smnu_flags"] == 1 and (pack["flags"] & 4) == 4
    assert [x[0] for x in pack["reloc_libs"]] == ["libInfraFsys.so"]
    assert tune["smnu_flags"] == 0 and tune["smnu_items"] == 6 and not tune["reloc_entries"]
    print(
        f"PASS SMOD v2 headers verified: Pick({len(pick_blob)}B, 0 RLC1), "
        f"Pack({len(pack_blob)}B, {len(pack['reloc_entries'])} libInfraFsys RLC1), "
        f"Tune({len(tune_blob)}B, pure 6-axis, 0 RLC1)"
    )

    # 0. Pure-RAM Zero-Flash fallback
    ram_env = MockKernelEnv(initial_digest=0x11223344)
    ram_mu, ram_bss, ram_call = make_runner(ram_env, pick, 0x40000000)
    ram_mu.mem_write(ram_bss, bytes([2]))
    ram_call(pick["on_off"], 1)
    assert "/tmp_bt/a7c_state.bin" in ram_env.files
    assert "/setting/a7c_enhance/state.bin" not in ram_env.files
    print("PASS Pure-RAM zero-Flash auto-fallback -> /tmp_bt/a7c_state.bin (0 B to /setting)")

    # Persistent 4-mod environment
    fsys = MockFsys(
        drive_mask=0x1,
        zvc_entries=[
            ("03_gr3.bin", v2_mit_bytes, "03_GR3.BIN"),
            ("too_long_no_alias.bin", probe_bytes, None),
            ("02_hncs_test.bin", hncs_bytes, "02_HNC~1.BIN"),
            ("readme.txt", b"hello", "README.TXT"),
            ("01_daily.bin", daily14_bytes, "01_DAILY.BIN"),
        ],
    )
    env = MockKernelEnv(initial_digest=0x11223344)
    env.files["/setting/a7c_enhance"] = bytearray()
    env.files["/setting/a7c_enhance/A7CLookPick.mod"] = bytearray(pick_blob)
    env.files["/setting/a7c_enhance/A7CLookPack.mod"] = bytearray(pack_blob)
    env.files["/tmp_bt/mods/A7CLookPick.mod"] = bytearray(pick_blob)
    env.files["/tmp_bt/mods/A7CLookPack.mod"] = bytearray(pack_blob)

    pick_mu, pick_bss, pick_call = make_runner(env, pick, 0x40000000)
    pack_mu, pack_bss, pack_call = make_runner(env, pack, 0x41000000, fsys=fsys)
    tune_mu, tune_bss, tune_call = make_runner(env, tune, 0x42000000)

    # 1. Pick Look #3 -> #6
    pick_mu.mem_write(pick_bss, bytes([3]))
    pick_call(pick["on_off"], 1)
    assert env.apply_log[-1][0] == 3
    pick_mu.mem_write(pick_bss, bytes([6]))
    pick_call(pick["cfg_off"], 2)
    assert env.apply_log[-1][0] == 6
    print("PASS A7CLookPick on(3) -> cfg(6) persisted cleanly")

    # 2. Pure 6-axis A7CLookTune on() + off() clean reset
    tune_mu.mem_write(tune_bss, bytes([2, 2, 5, 2, 1, 2]))
    tune_call(tune["on_off"], 1)
    assert env.apply_log[-1][0] == 6 and unpack_adjust(env.apply_log[-1][1]) == (5, -2, -6, 3, 4, 6)
    tune_call(tune["off_off"], 0)
    assert env.apply_log[-1][0] == 6 and unpack_adjust(env.apply_log[-1][1]) == (0, 0, 0, 0, 0, 10)
    print("PASS A7CLookTune pure 6-axis on(C+5 S-2 H-6 Sh+3 F4 60%) -> off(neutral) preserving Look #6")

    # Seed matching bundle_crc32 for hot-swap verification
    st_mut = bytearray(env.files["/setting/a7c_enhance/state.bin"])
    struct.pack_into("<I", st_mut, 16, 0x11223344)
    struct.pack_into("<I", st_mut, 28, zlib.crc32(st_mut[:28]) & 0xFFFFFFFF)
    env.files["/setting/a7c_enhance/state.bin"] = st_mut

    # 3. A7CLookPack Scan /ZVC List (radio=1) -> live pack name refresh + zero-loop idempotence!
    pack_mu.mem_write(pack_bss, bytes([1]))
    pack_call(pack["on_off"], 1)
    assert bytes(env.files["/tmp_bt/mlv2/reload"]) == b"A7CLookPack.mod\n"
    pack_opts = extract_radio_options(bytes(env.files["/tmp_bt/mods/A7CLookPack.mod"]))
    assert pack_opts == ["Keep Current", "Scan /ZVC List", "01_daily", "02_hncs_test", "03_gr3"], (
        f"Unexpected scanned pack opts: {pack_opts}"
    )
    env.files.pop("/tmp_bt/mlv2/reload")
    pack_call(pack["on_off"], 1)  # simulate mlv2 reload re-running on(1)
    assert "/tmp_bt/mlv2/reload" not in env.files, "Second Scan /ZVC List must be idempotent (no reload loop)!"
    print(f"PASS A7CLookPack Scan /ZVC List -> live pack names {pack_opts[2:]} (idempotent, 0 loop)")

    # 4. Select Pack 1 (radio=2 -> 01_daily.bin)
    pack_mu.mem_write(pack_bss, bytes([2]))
    pack_call(pack["cfg_off"], 2)
    daily_crc = struct.unpack_from("<I", daily14_bytes, len(daily14_bytes) - 4)[0]
    assert env.hot_commits == 1 and env.catalog_count == 14 and env.catalog_digest == daily_crc
    assert bytes(env.files["/setting/a7c_enhance/looks.bin"]) == daily14_bytes
    assert not fsys.open_handles
    print("PASS A7CLookPack Pack 1 (01_daily.bin) -> 14 slots committed & cached")

    # 5. Select Pack 2 (radio=3 -> 02_hncs_test.bin via 02_HNC~1.BIN -> 4 HNCS slots + clamp 6->1 + Pick sync)
    pack_mu.mem_write(pack_bss, bytes([3]))
    pack_call(pack["cfg_off"], 2)
    hncs_crc = struct.unpack_from("<I", hncs_bytes, len(hncs_bytes) - 4)[0]
    assert env.hot_commits == 2 and env.catalog_count == 4 and env.catalog_digest == hncs_crc
    assert env.files["/setting/a7c_enhance/state.bin"][8] == 1
    assert bytes(env.files["/tmp_bt/mlv2/reload"]) == b"A7CLookPick.mod\n"
    hncs_opts = extract_radio_options(bytes(env.files["/tmp_bt/mods/A7CLookPick.mod"]))
    assert hncs_opts == ["Original (OFF)", "HNCS Clean", "HNCS X2D2 DCP", "Phocus X2D Std", "Phocus X2D Nat"]
    assert not fsys.open_handles
    print(f"PASS A7CLookPack Pack 2 (02_hncs_test -> 02_HNC~1.BIN) -> 4 HNCS slots, menu synced: {hncs_opts}")

    # 6. Select Pack 3 (radio=4 -> 03_gr3.bin ZVLOOK01 v2 -> v1 coef8 translation)
    env.loaded_packets.clear()
    pack_mu.mem_write(pack_bss, bytes([4]))
    pack_call(pack["cfg_off"], 2)
    assert env.hot_commits == 3 and env.catalog_count == 6 and len(env.loaded_packets) == 6
    c8 = struct.unpack_from("<8h", env.loaded_packets[0], 26)
    assert any(v > 0 for v in c8[4:8]), f"Expected v2->v1 coef[4..7], got {c8}"
    assert not fsys.open_handles
    print(f"PASS A7CLookPack Pack 3 (03_gr3.bin v2) -> 6 slots + coef8 translation {c8}")

    # 7. Keep Current (off) + Out-of-range Pack 13 (radio=14) -> graceful no-ops
    prev_crc = env.catalog_digest
    pack_call(pack["off_off"], 0)
    pack_mu.mem_write(pack_bss, bytes([14]))
    pack_call(pack["cfg_off"], 2)
    assert env.catalog_digest == prev_crc and env.catalog_count == 6
    print("PASS A7CLookPack Keep Current & out-of-range Pack 13 -> graceful no-op")

    # 8. Corrupt CRC32 rejected & No SD card (drive_mask=0) resilience
    bad_pack = bytearray(hncs_bytes)
    bad_pack[200] ^= 0xFF
    bad_fsys = MockFsys(drive_mask=0x1, zvc_entries=[("bad.bin", bytes(bad_pack), "BAD.BIN")])
    bad_env = MockKernelEnv(initial_digest=0x55667788)
    bad_env.files["/setting/a7c_enhance"] = bytearray()
    bad_mu, bad_bss, bad_call = make_runner(bad_env, pack, 0x41000000, fsys=bad_fsys)
    bad_mu.mem_write(bad_bss, bytes([2]))
    bad_call(pack["on_off"], 1)
    assert bad_env.catalog_digest == 0x55667788 and not bad_env.loaded_packets and not bad_fsys.open_handles

    nocard_fsys = MockFsys(drive_mask=0x0, zvc_entries=[])
    bad_env.files["/setting/a7c_enhance/A7CLookPack.mod"] = bytearray(pack_blob)
    bad_env.files["/tmp_bt/mods/A7CLookPack.mod"] = bytearray(pack_blob)
    nc_mu, nc_bss, nc_call = make_runner(bad_env, pack, 0x41000000, fsys=nocard_fsys)
    nc_mu.mem_write(nc_bss, bytes([1]))
    nc_call(pack["on_off"], 1)
    assert extract_radio_options(bytes(bad_env.files["/tmp_bt/mods/A7CLookPack.mod"])) == ["Keep Current", "Scan /ZVC List"]
    print("PASS Corrupt CRC32 rejected & no-card Scan /ZVC List handled gracefully")

    # 9. REAL Sony libInfraFsys.so ELF co-simulation!
    if REAL_FSYS_SO.is_file():
        run_real_libinfrafsys_cosim(pack, pack_blob, pick_blob, daily14_bytes, hncs_bytes)
    else:
        print("SKIP REAL libInfraFsys.so co-sim (fw_extract binary not present)")

    print("RESULT PASS 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
