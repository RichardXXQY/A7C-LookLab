#!/usr/bin/env python3
"""Offline read-only boot & WBI-resume chain auditor for Sony ILCE-7C FW 2.00 nflasha.raw.

Parses Sony 82461.00 partition table, FAT12/16 (/system, /setting, /etc, /log) and
ext2 (initrd.img, /, /usr) purely in Python without modifying the dump.
"""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIRS = sorted((ROOT / "backups").glob("ilce7c-fw200-*"))
if not BACKUP_DIRS:
    raise SystemExit("No backup directory found under backups/ilce7c-fw200-*")
DISK_PATH = BACKUP_DIRS[-1] / "partitions" / "nflasha.raw"
OUT_JSON = ROOT / "backups" / "step1_boot_chain_raw.json"


def sony_partitions(f) -> dict[int, tuple[int, int, int]]:
    f.seek(0)
    hdr = f.read(0x400)
    assert hdr.startswith(b"82461.00"), "Missing Sony 82461.00 partition table"
    parts = {}
    for i in range(48):
        start, size, flag, _ = struct.unpack_from("<IIII", hdr, 0x20 + 16 * i)
        if size:
            parts[i + 1] = (start, size, flag)
    return parts


class FatReader:
    """Minimal read-only FAT12/16 reader."""

    def __init__(self, f, base: int):
        self.f = f
        self.base = base
        b = self._read(0, 512)
        self.bps, self.spc, res, nfat, self.nroot = struct.unpack_from("<HBHBH", b, 11)
        tot16 = struct.unpack_from("<H", b, 19)[0]
        spf = struct.unpack_from("<H", b, 22)[0]
        tot = tot16 or struct.unpack_from("<I", b, 32)[0]
        self.fat_off = res * self.bps
        self.root_off = (res + nfat * spf) * self.bps
        self.data_off = self.root_off + ((self.nroot * 32 + self.bps - 1) // self.bps) * self.bps
        nclus = (tot - self.data_off // self.bps) // self.spc
        self.fat12 = nclus < 4085
        self.fat = self._read(self.fat_off, spf * self.bps)
        self.csz = self.spc * self.bps

    def _read(self, off: int, n: int) -> bytes:
        self.f.seek(self.base + off)
        return self.f.read(n)

    def _next(self, c: int) -> int:
        if self.fat12:
            v = struct.unpack_from("<H", self.fat, c + c // 2)[0]
            return (v >> 4) if (c & 1) else (v & 0xFFF)
        return struct.unpack_from("<H", self.fat, 2 * c)[0]

    def _read_chain(self, first_cluster: int, size: int | None = None) -> bytes:
        end = 0xFF8 if self.fat12 else 0xFFF8
        out = bytearray()
        c = first_cluster
        guard = 0
        while 2 <= c < end and guard < 100000:
            out.extend(self._read(self.data_off + (c - 2) * self.csz, self.csz))
            c = self._next(c)
            guard += 1
        return bytes(out[:size]) if size is not None else bytes(out)

    def _parse_dir(self, buf: bytes, prefix: str = "") -> list[dict]:
        items = []
        lfn_parts: list[str] = []
        for i in range(0, len(buf), 32):
            e = buf[i : i + 32]
            if len(e) < 32 or e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn_parts.clear()
                continue
            attr = e[11]
            if attr == 0x0F:
                raw = e[1:11] + e[14:26] + e[28:32]
                chars = []
                for j in range(0, len(raw), 2):
                    ch = struct.unpack_from("<H", raw, j)[0]
                    if ch in (0x0000, 0xFFFF):
                        break
                    chars.append(chr(ch))
                lfn_parts.insert(0, "".join(chars))
                continue
            if attr & 0x08:
                lfn_parts.clear()
                continue
            s_name = e[:8].decode("latin1").rstrip()
            s_ext = e[8:11].decode("latin1").rstrip()
            short = s_name + ("." + s_ext if s_ext else "")
            name = "".join(lfn_parts) if lfn_parts else short
            lfn_parts.clear()
            if name in (".", ".."):
                continue
            cluster = struct.unpack_from("<H", e, 26)[0]
            size = struct.unpack_from("<I", e, 28)[0]
            is_dir = bool(attr & 0x10)
            full = f"{prefix}/{name}"
            items.append({"path": full, "is_dir": is_dir, "size": size, "cluster": cluster})
            if is_dir and cluster >= 2:
                sub = self._read_chain(cluster)
                items.extend(self._parse_dir(sub, full))
        return items

    def list_all(self) -> list[dict]:
        return self._parse_dir(self._read(self.root_off, self.nroot * 32))

    def read_file(self, item: dict) -> bytes:
        return self._read_chain(item["cluster"], item["size"])


class Ext2Reader:
    """Minimal read-only ext2 reader working over a file slice or bytes buffer."""

    def __init__(self, f, base: int):
        self.f = f
        self.base = base
        sb = self._read(1024, 1024)
        magic = struct.unpack_from("<H", sb, 56)[0]
        assert magic == 0xEF53, f"Bad ext2 magic {magic:#x}"
        self.inodes_count, self.blocks_count = struct.unpack_from("<II", sb, 0)
        log_bs = struct.unpack_from("<I", sb, 24)[0]
        self.bs = 1024 << log_bs
        self.bpg, _, self.ipg = struct.unpack_from("<III", sb, 32)
        rev = struct.unpack_from("<I", sb, 76)[0]
        self.inode_size = struct.unpack_from("<H", sb, 88)[0] if rev >= 1 else 128
        gdt_off = 2048 if self.bs == 1024 else self.bs
        ngroups = (self.inodes_count + self.ipg - 1) // self.ipg
        gdt = self._read(gdt_off, ngroups * 32)
        self.inode_tables = [struct.unpack_from("<I", gdt, i * 32 + 8)[0] for i in range(ngroups)]

    def _read(self, off: int, n: int) -> bytes:
        self.f.seek(self.base + off)
        return self.f.read(n)

    def _read_block(self, blk: int) -> bytes:
        if blk == 0:
            return b"\x00" * self.bs
        return self._read(blk * self.bs, self.bs)

    def get_inode(self, ino: int) -> dict:
        grp = (ino - 1) // self.ipg
        idx = (ino - 1) % self.ipg
        off = self.inode_tables[grp] * self.bs + idx * self.inode_size
        raw = self._read(off, 128)
        mode, uid, size_lo = struct.unpack_from("<HHI", raw, 0)
        blocks = list(struct.unpack_from("<15I", raw, 40))
        return {"ino": ino, "mode": mode, "size": size_lo, "blocks": blocks, "raw": raw}

    def read_inode_data(self, inode: dict) -> bytes:
        size = inode["size"]
        if (inode["mode"] & 0xF000) == 0xA000 and size <= 60:
            return inode["raw"][40 : 40 + size]
        out = bytearray()
        ptrs_per_blk = self.bs // 4

        def emit_block(b: int):
            if len(out) < size:
                out.extend(self._read_block(b))

        def emit_ind(b: int, level: int):
            if b == 0 or len(out) >= size:
                return
            data = self._read_block(b)
            for i in range(ptrs_per_blk):
                if len(out) >= size:
                    break
                p = struct.unpack_from("<I", data, i * 4)[0]
                if level == 1:
                    emit_block(p)
                else:
                    emit_ind(p, level - 1)

        for i in range(12):
            emit_block(inode["blocks"][i])
        emit_ind(inode["blocks"][12], 1)
        emit_ind(inode["blocks"][13], 2)
        emit_ind(inode["blocks"][14], 3)
        return bytes(out[:size])

    def walk(self, ino: int = 2, prefix: str = "") -> list[dict]:
        inode = self.get_inode(ino)
        data = self.read_inode_data(inode)
        items = []
        off = 0
        while off + 8 <= len(data):
            e_ino, rec_len, name_len, ftype = struct.unpack_from("<IHBB", data, off)
            if rec_len == 0:
                break
            if e_ino != 0:
                name = data[off + 8 : off + 8 + name_len].decode("utf-8", errors="replace")
                if name not in (".", ".."):
                    full = f"{prefix}/{name}"
                    ci = self.get_inode(e_ino)
                    kind = ci["mode"] & 0xF000
                    is_dir = kind == 0x4000
                    is_link = kind == 0xA000
                    target = self.read_inode_data(ci).decode("utf-8", errors="replace") if is_link else None
                    items.append(
                        {
                            "path": full,
                            "ino": e_ino,
                            "size": ci["size"],
                            "mode": oct(ci["mode"]),
                            "is_dir": is_dir,
                            "symlink": target,
                        }
                    )
                    if is_dir:
                        items.extend(self.walk(e_ino, full))
            off += rec_len
        return items


class BytesFile:
    def __init__(self, b: bytes):
        self.b = b
        self.pos = 0

    def seek(self, p: int):
        self.pos = p

    def read(self, n: int) -> bytes:
        res = self.b[self.pos : self.pos + n]
        self.pos += len(res)
        return res


def extract_strings(blob: bytes, pattern: bytes) -> list[str]:
    hits = sorted(set(m.group(0).decode("ascii", errors="ignore") for m in re.finditer(pattern, blob)))
    return hits


def main() -> int:
    print(f"[audit] Reading {DISK_PATH}", flush=True)
    report: dict = {"disk": str(DISK_PATH), "partitions": {}, "scripts": {}, "binaries": {}, "strings": {}}

    with DISK_PATH.open("rb") as f:
        parts = sony_partitions(f)
        report["partitions"] = {f"nflasha{k}": {"start": s, "size": z} for k, (s, z, _) in sorted(parts.items())}

        # 1. Inspect FAT partitions: nflasha3 (/system), nflasha2 (/setting), nflasha10 (/etc,/tmp), nflasha11 (/log)
        for pno, pname in ((3, "system"), (2, "setting"), (10, "etc_tmp"), (11, "log")):
            if pno not in parts:
                continue
            try:
                fat = FatReader(f, parts[pno][0])
                items = fat.list_all()
                report[f"fat_{pname}"] = [{"path": x["path"], "size": x["size"], "dir": x["is_dir"]} for x in items]
                print(f"[FAT nflasha{pno} /{pname}] {len(items)} entries", flush=True)
                if pno == 3:
                    # Extract INITRD.IMG and VMLINUX.BIN in memory
                    for it in items:
                        if it["path"].upper() == "/INITRD.IMG":
                            initrd_bytes = fat.read_file(it)
                            ext_initrd = Ext2Reader(BytesFile(initrd_bytes), 0)
                            initrd_files = ext_initrd.walk()
                            report["initrd_files"] = initrd_files
                            print(f"[INITRD.IMG] {len(initrd_files)} entries", flush=True)
                            for x in initrd_files:
                                if not x["is_dir"] and not x["symlink"] and (
                                    x["path"].endswith(".sh") or x["path"] in ("/sbin/init", "/etc/fstab")
                                ):
                                    if x["path"].endswith(".sh") or x["size"] < 8192:
                                        data = ext_initrd.read_inode_data(ext_initrd.get_inode(x["ino"]))
                                        if x["path"].endswith(".sh"):
                                            report["scripts"][f"initrd:{x['path']}"] = data.decode("utf-8", errors="replace")
                        elif it["path"].upper() == "/VMLINUX.BIN":
                            vmlinux = fat.read_file(it)
                            print(f"[VMLINUX.BIN] {len(vmlinux)} B", flush=True)
                            # Search kernel for usermodehelper / hotplug / sbin / modprobe / wbi / warm strings
                            report["strings"]["vmlinux_sbin"] = extract_strings(
                                vmlinux, rb"/(?:sbin|bin|usr/bin|usr/sbin|etc|setting|system)/[A-Za-z0-9._/\-]{2,60}"
                            )
                            report["strings"]["vmlinux_warm"] = extract_strings(
                                vmlinux, rb"[A-Za-z0-9_.:/\- ]*(?:warm|wbi|WBI|ssboot|hotplug|uevent_helper)[A-Za-z0-9_.:/\- ]*"
                            )[:120]
            except Exception as exc:
                print(f"[WARN] FAT nflasha{pno} failed: {exc}", flush=True)

        # 2. Inspect ext2 nflasha7 (/) and nflasha15 (/usr)
        for pno, pname in ((7, "root"), (15, "usr")):
            ext = Ext2Reader(f, parts[pno][0])
            items = ext.walk()
            print(f"[EXT2 nflasha{pno} /{pname}] {len(items)} entries", flush=True)
            bins = [x for x in items if not x["is_dir"] and (
                "/bin/" in x["path"] or "/sbin/" in x["path"] or x["path"].endswith(".sh")
            )]
            report["binaries"][pname] = [{"path": x["path"], "size": x["size"], "symlink": x["symlink"]} for x in bins]

            # Dump ALL shell scripts (and small text config files)
            for x in items:
                if x["is_dir"] or x["symlink"]:
                    continue
                low = x["path"].lower()
                if low.endswith(".sh") or "hotplug" in low or "init" in low or "rc" in Path(low).name or "bt" in low:
                    if x["size"] <= 32768:
                        raw = ext.read_inode_data(ext.get_inode(x["ino"]))
                        if raw[:4] != b"\x7fELF" and b"\x00" not in raw[:64]:
                            report["scripts"][f"{pname}:{x['path']}"] = raw.decode("utf-8", errors="replace")

            # Scan key binaries in /usr/bin & /usr/lib for .sh / /bin/ / /sbin/ / /usr/bin/ exec strings!
            if pname == "usr":
                exec_hits = {}
                target_patterns = (".sh", "bootin", "launch_shell", "bt", "wifi", "net", "usb", "sd", "mmc", "hotplug")
                for x in items:
                    if x["is_dir"] or x["symlink"]:
                        continue
                    bn = Path(x["path"]).name
                    if x["path"].startswith("/bin/") or x["path"].startswith("/sbin/") or (
                        x["path"].startswith("/lib/") and any(k in bn.lower() for k in ("bt", "net", "sys", "fsys", "usb", "power", "upm", "exec", "launcher", "infra"))
                    ):
                        if 0 < x["size"] <= 8 * 1024 * 1024:
                            raw = ext.read_inode_data(ext.get_inode(x["ino"]))
                            if raw[:4] == b"\x7fELF":
                                hits = extract_strings(
                                    raw, rb"/(?:bin|sbin|usr/bin|usr/sbin|usr/local/bin|etc|tmp_bt|tmp_network)/[A-Za-z0-9._/\-]{2,64}"
                                )
                                sh_hits = [h for h in hits if h.endswith(".sh") or "/bin/" in h or "/sbin/" in h or "bsa" in h or "dhcp" in h or "wpa" in h or "start" in h]
                                if sh_hits:
                                    exec_hits[x["path"]] = sh_hits[:40]
                report["strings"]["usr_elf_exec_refs"] = exec_hits

    # Also scan extracted libObj.so and viewUnified2.so for .sh / /bin/ / /usr/bin/ exec references
    fw_dir = ROOT / "fw_extract" / "ilce7c-fw200"
    for rel in ("usr/bin/im.elf", "usr/lib/libObj.so", "usr/lib/viewUnified2.so", "usr/lib/libInfraFsys.so"):
        p = fw_dir / rel
        if p.is_file():
            raw = p.read_bytes()
            hits = extract_strings(raw, rb"/(?:bin|sbin|usr/bin|usr/sbin|etc|tmp_bt|tmp_network)/[A-Za-z0-9._/\-]{2,64}")
            report["strings"][rel] = [h for h in hits if h.endswith(".sh") or "/bin/" in h or "/sbin/" in h or "bsa" in h or "dhcp" in h or "hotplug" in h][:80]

    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[DONE] Saved audit JSON to {OUT_JSON}", flush=True)
    print(f"Found {len(report['scripts'])} shell scripts:", list(report["scripts"].keys()), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
