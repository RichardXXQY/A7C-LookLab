#!/usr/bin/env python3
"""Strictly read-only Sony ILCE-7C (FW 2.00) full eMMC backup & FW library extractor.

Zero writes to the camera! Uses only FileControl READ (0xFF01, cmd=2) plus a single
read-only `busybox cat /proc/cmdline` command for emulator metadata compatibility.

Outputs (all gitignored):
- fw_extract/ilce7c-fw200/   : Stock FW 2.00 binaries for offline Unicorn / Ghidra / offset work
- backups/ilce7c-fw200-<ts>/ : Two-pass verified raw eMMC dump compatible with qemu-a7c/a7c_extract.py
"""

from __future__ import annotations

import ctypes.util
import hashlib
import json
import os
import re
import struct
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR_USB_DIR = ROOT / "refs" / "sony-a7c-open-plugin" / "release" / "beta-stage1-ram" / "vendor_usb"

EXPECTED_VERSION = b"39119_05.2021111501"
FILE_CONTROL = 0xFF01
FILE_CONTROL_READ = 2

# Verified ILCE-7C FW 2.00 eMMC capacities (bytes) from /sys/class/block/nflasha*/size * 512
EMMC_REGIONS = [
    ("nflashaB0", 8192 * 512),         # 4,194,304 B (4 MiB)
    ("nflashaB1", 8192 * 512),         # 4,194,304 B (4 MiB)
    ("nflasha", 3817472 * 512),        # 1,954,545,664 B (1,864 MiB)
]

FW_EXTRACT_FILES = [
    "/version.txt",
    "/usr/bin/im.elf",
    "/usr/lib/viewUnified2.so",
    "/usr/lib/libObj.so",
    "/usr/lib/libtestcmd.so",
    "/usr/lib/CautionConfig.so",
    "/usr/lib/libInfraFsys.so",
    "/usr/lib/libmpr.so",
    "/lib/libc-2.11.2.so",
    "/lib/libdl-2.11.2.so",
    "/system/av-cam.bin",
]

PINNED_SHA256 = {
    "/usr/lib/viewUnified2.so": "1e524d4e",
    "/usr/lib/libObj.so": "ac07a5df",
    "/usr/bin/im.elf": "fca372d4",
    "/usr/lib/libtestcmd.so": "ebd2afaa",
}


def configure_libusb0() -> str:
    candidates = [
        os.environ.get("LIBUSB0_PATH"),
        r"C:\Windows\System32\libusb0.dll",
        r"C:\Windows\SysWOW64\libusb0.dll",
    ]
    lib0 = next((c for c in candidates if c and Path(c).is_file()), None)
    if lib0:
        orig_find = ctypes.util.find_library

        def _find(name: str):
            base = name.removesuffix(".dll")
            if base in ("usb-0.1", "libusb0", "usb"):
                return lib0
            return orig_find(name)

        ctypes.util.find_library = _find
        return f"libusb0 ({lib0})"
    return "system-default"


def read_filecontrol(camera, path: str, sink=None):
    name = path.encode("ascii")
    name += b"\x00" * (4 - len(name) % 4)
    payload = struct.pack("<HH", FILE_CONTROL_READ, len(name)) + name
    return camera.dev.sendSenserPacket(FILE_CONTROL, payload, sink)


def verify_version_twice(camera) -> str:
    vals = []
    for i in range(2):
        resp, data = read_filecontrol(camera, "/version.txt")
        if resp not in (0, 1) or not data:
            raise RuntimeError(f"Failed to read /version.txt pass {i + 1}: status={resp}")
        v = bytes(data).rstrip(b"\r\n\x00")
        if v != EXPECTED_VERSION:
            raise RuntimeError(f"FIRMWARE MISMATCH: expected {EXPECTED_VERSION!r}, got {v!r}")
        vals.append(v)
    if vals[0] != vals[1]:
        raise RuntimeError(f"/version.txt inconsistent: {vals!r}")
    return vals[0].decode("ascii")


def capture_proc_cmdline(camera) -> str:
    enabled = False
    try:
        camera.setTerminalEnable(True)
        enabled = True
        time.sleep(0.7)
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline:
            if not camera.dev.readTerminal():
                time.sleep(0.02)
        nonce = f"cmd_{time.monotonic_ns()}"
        b_tok = f"__B_{nonce}__"
        e_tok = f"__E_{nonce}__"
        framed = f'echo ""; echo "{b_tok}"; busybox cat /proc/cmdline; rc=$?; echo ""; echo "{e_tok}:$rc"\n'
        camera.dev.writeTerminal(framed.encode("ascii"))
        raw = bytearray()
        b_re = re.compile(rb"(?:^|\n)" + re.escape(b_tok.encode()) + rb"\r?\n")
        e_re = re.compile(rb"(?:^|\n)" + re.escape(e_tok.encode()) + rb":(\d+)\r?(?:\n|$)")
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            chunk = camera.dev.readTerminal()
            if chunk:
                raw.extend(chunk)
            else:
                time.sleep(0.02)
            mb = b_re.search(bytes(raw))
            if mb:
                me = e_re.search(bytes(raw), mb.end())
                if me:
                    return bytes(raw[mb.end() : me.start()]).decode("utf-8", errors="replace").strip()
        return ""
    finally:
        if enabled:
            try:
                camera.setTerminalEnable(False)
            except Exception:
                pass


class StreamingSink:
    """Streams USB FileControl READ bytes to disk (optional) with whole-file & 1 MiB chunk SHA-256."""

    def __init__(self, label: str, expected: int, file_obj=None):
        self.label = label
        self.expected = expected
        self.file = file_obj
        self.size = 0
        self.sha = hashlib.sha256()
        self.pending = bytearray()
        self.chunks: list[str] = []
        self.started = time.monotonic()
        self.last_report = self.started

    def write(self, data: bytes) -> None:
        if self.size + len(data) > self.expected:
            raise RuntimeError(f"{self.label}: response exceeded expected {self.expected} B")
        if self.file is not None:
            self.file.write(data)
        self.sha.update(data)
        self.size += len(data)
        self.pending.extend(data)
        while len(self.pending) >= 1048576:
            self.chunks.append(hashlib.sha256(self.pending[:1048576]).hexdigest())
            del self.pending[:1048576]
        now = time.monotonic()
        if now - self.last_report >= 10.0:
            mb = self.size / 1048576
            tot = self.expected / 1048576
            rate = mb / max(now - self.started, 1e-6)
            pct = (self.size * 100.0) / self.expected
            print(f"[PROGRESS] {self.label}: {mb:.1f}/{tot:.1f} MiB ({pct:.1f}%) @ {rate:.1f} MiB/s", flush=True)
            self.last_report = now

    def finalize(self) -> tuple[str, list[str], float]:
        if self.pending:
            self.chunks.append(hashlib.sha256(self.pending).hexdigest())
            self.pending.clear()
        return self.sha.hexdigest(), self.chunks, time.monotonic() - self.started


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sony_partitions(disk_path: Path) -> dict[int, tuple[int, int, int]]:
    with disk_path.open("rb") as f:
        hdr = f.read(0x400)
    if not hdr.startswith(b"82461.00"):
        return {}
    parts = {}
    for i in range(48):
        start, size, flag, _ = struct.unpack_from("<IIII", hdr, 0x20 + 16 * i)
        if size:
            parts[i + 1] = (start, size, flag)
    return parts


def slice_partition(disk_path: Path, start: int, size: int, dest: Path) -> str:
    h = hashlib.sha256()
    with disk_path.open("rb") as src, dest.open("wb") as dst:
        src.seek(start)
        rem = size
        while rem > 0:
            buf = src.read(min(rem, 4 * 1048576))
            if not buf:
                raise RuntimeError(f"Unexpected EOF slicing {dest.name}")
            dst.write(buf)
            h.update(buf)
            rem -= len(buf)
        dst.flush()
        os.fsync(dst.fileno())
    return h.hexdigest()


def main() -> int:
    if str(VENDOR_USB_DIR) not in sys.path:
        sys.path.insert(0, str(VENDOR_USB_DIR))
    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"pmca\..*")
    from pmca.commands.usb import senserShellCommand
    import zve10_senser

    backend = configure_libusb0()
    ts = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = ROOT / "backups" / f"ilce7c-fw200-{ts}"
    pdir = backup_dir / "partitions"
    mdir = backup_dir / "metadata"
    fw_dir = ROOT / "fw_extract" / "ilce7c-fw200"

    pdir.mkdir(parents=True, exist_ok=True)
    mdir.mkdir(parents=True, exist_ok=True)
    fw_dir.mkdir(parents=True, exist_ok=True)

    print(f"[a7c-backup] USB backend: {backend}", flush=True)
    print(f"[a7c-backup] Backup dir : {backup_dir}", flush=True)
    print(f"[a7c-backup] FW extract : {fw_dir}", flush=True)

    manifest: dict = {
        "model": "ILCE-7C",
        "timestamp": ts,
        "scope": "Strictly read-only FileControl READ two-pass eMMC backup + FW 2.00 library extraction",
        "partitions": [],
        "two_pass_verification": {},
        "fw_extract": {},
        "completed": False,
    }

    def save_manifest():
        (backup_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    entered = False

    def _on_camera(camera):
        nonlocal entered
        entered = True
        try:
            camera.dev.driver.backend.dev.default_timeout = 90000
        except AttributeError:
            pass

        ver = verify_version_twice(camera)
        manifest["version_txt"] = ver
        save_manifest()
        print(f"[OK] /version.txt verified twice == {ver}", flush=True)

        # Capture /proc/cmdline for qemu-a7c metadata
        cmdline = capture_proc_cmdline(camera)
        if cmdline:
            (mdir / "proc_cmdline").write_text(cmdline + "\n", encoding="utf-8")
            manifest["proc_cmdline"] = cmdline
            print(f"[META] /proc/cmdline captured ({len(cmdline)} B)", flush=True)
        else:
            print("[WARN] /proc/cmdline empty (non-fatal)", flush=True)
        save_manifest()

        # Phase A: Extract FW 2.00 development binaries + private Backup.bin
        print("\n=== Phase A: Extracting FW 2.00 development libraries ===", flush=True)
        for cam_path in FW_EXTRACT_FILES:
            t0 = time.monotonic()
            resp, data = read_filecontrol(camera, cam_path)
            dt = time.monotonic() - t0
            if resp not in (0, 1) or data is None:
                raise RuntimeError(f"Failed reading {cam_path}: status={resp}")
            rel = cam_path.lstrip("/")
            dst = fw_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()
            pinned = PINNED_SHA256.get(cam_path)
            if pinned and not sha.startswith(pinned):
                raise RuntimeError(f"SHA-256 mismatch for {cam_path}: got {sha}, expected {pinned}*")
            manifest["fw_extract"][cam_path] = {
                "size": len(data),
                "sha256": sha,
                "seconds": round(dt, 2),
                "pinned_ok": bool(pinned and sha.startswith(pinned)) if pinned else None,
            }
            print(f"[FW] {cam_path:<28} {len(data):>10} B  sha256={sha[:16]}... ({dt:.2f}s)", flush=True)
        (fw_dir / "manifest.json").write_text(
            json.dumps(manifest["fw_extract"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

        # Save private /setting/Backup.bin into backups metadata (NOT fw_extract)
        resp, bdata = read_filecontrol(camera, "/setting/Backup.bin")
        if resp in (0, 1) and bdata:
            bpath = mdir / "Backup.bin"
            bpath.write_bytes(bdata)
            bsha = hashlib.sha256(bdata).hexdigest()
            manifest["backup_bin"] = {"size": len(bdata), "sha256": bsha}
            print(f"[META] /setting/Backup.bin   {len(bdata):>10} B  sha256={bsha[:16]}...", flush=True)
        save_manifest()

        # Phase B: Two-pass raw eMMC backup
        print("\n=== Phase B: Two-pass raw eMMC backup (read-only) ===", flush=True)
        sha_lines = []
        for name, expected in EMMC_REGIONS:
            dev_path = f"/dev/{name}"
            dest = pdir / f"{name}.raw"
            partial = pdir / f"{name}.raw.part"

            # Pass 1: stream to disk + fsync + independent host-disk reread verify
            print(f"\n[EMMC] {name} Pass 1/2 (writing {expected / 1048576:.1f} MiB)...", flush=True)
            with partial.open("wb") as handle:
                sink1 = StreamingSink(f"{name}#1", expected, handle)
                resp1, _ = read_filecontrol(camera, dev_path, sink1)
                if resp1 not in (0, 1) or sink1.size != expected:
                    raise RuntimeError(f"{name} pass 1 failed: status={resp1} bytes={sink1.size}/{expected}")
                handle.flush()
                os.fsync(handle.fileno())
            sha1, chunks1, dt1 = sink1.finalize()
            reread_sha = sha256_file(partial)
            if reread_sha != sha1:
                raise RuntimeError(f"{name} host disk reread SHA-256 mismatch!")
            partial.rename(dest)
            rate1 = (expected / 1048576) / max(dt1, 1e-6)
            print(
                f"[EMMC] {name} Pass 1 OK: {expected} B in {dt1:.1f}s ({rate1:.1f} MiB/s) sha256={sha1[:16]}...",
                flush=True,
            )

            # Pass 2: stream verify against Pass 1 (whole-file + 1 MiB chunks)
            print(f"[EMMC] {name} Pass 2/2 (streaming verify)...", flush=True)
            sink2 = StreamingSink(f"{name}#2", expected, None)
            resp2, _ = read_filecontrol(camera, dev_path, sink2)
            if resp2 not in (0, 1) or sink2.size != expected:
                raise RuntimeError(f"{name} pass 2 failed: status={resp2} bytes={sink2.size}/{expected}")
            sha2, chunks2, dt2 = sink2.finalize()
            rate2 = (expected / 1048576) / max(dt2, 1e-6)
            diff_chunks = [i for i, (a, b) in enumerate(zip(chunks1, chunks2)) if a != b]

            if name in ("nflashaB0", "nflashaB1") and diff_chunks:
                raise RuntimeError(f"CRITICAL: {name} differed between Pass 1 and Pass 2! chunks={diff_chunks}")

            print(
                f"[EMMC] {name} Pass 2 OK: {dt2:.1f}s ({rate2:.1f} MiB/s) "
                f"exact_match={sha1 == sha2} diff_1MiB_chunks={diff_chunks}",
                flush=True,
            )

            manifest["partitions"].append(
                {
                    "name": name,
                    "file": f"partitions/{name}.raw",
                    "size": expected,
                    "sha256": sha1,
                }
            )
            manifest["two_pass_verification"][name] = {
                "pass1_sha256": sha1,
                "pass2_sha256": sha2,
                "host_reread_verified": True,
                "exact_match": sha1 == sha2,
                "diff_1MiB_chunks": diff_chunks,
                "pass1_seconds": round(dt1, 2),
                "pass2_seconds": round(dt2, 2),
            }
            sha_lines.append(f"{sha1}  partitions/{name}.raw")
            save_manifest()

        # Phase C: Offline partition table check + slice nflasha5.raw (WBI) for qemu-a7c compatibility
        print("\n=== Phase C: Verifying Sony 82461.00 partition table & slicing nflasha5.raw ===", flush=True)
        disk_path = pdir / "nflasha.raw"
        parts = parse_sony_partitions(disk_path)
        if not parts or 5 not in parts:
            raise RuntimeError("Sony 82461.00 partition table missing or nflasha5 not found in nflasha.raw!")
        manifest["sony_partition_table"] = {
            f"nflasha{k}": {"start": s, "size": z, "flag": fl} for k, (s, z, fl) in sorted(parts.items())
        }
        p5_start, p5_size, _ = parts[5]
        p5_path = pdir / "nflasha5.raw"
        p5_sha = slice_partition(disk_path, p5_start, p5_size, p5_path)
        manifest["partitions"].append(
            {"name": "nflasha5", "file": "partitions/nflasha5.raw", "size": p5_size, "sha256": p5_sha}
        )
        sha_lines.append(f"{p5_sha}  partitions/nflasha5.raw")
        print(f"[SLICE] nflasha5.raw (WBI) @ 0x{p5_start:x} + {p5_size} B sha256={p5_sha[:16]}...", flush=True)

        # Map any Pass 1 vs Pass 2 nflasha diffs to partition names
        diffs = manifest["two_pass_verification"]["nflasha"]["diff_1MiB_chunks"]
        if diffs:
            mapped = []
            for idx in diffs:
                c0, c1 = idx * 1048576, (idx + 1) * 1048576
                owners = [
                    f"nflasha{k}" for k, (s, z, _) in sorted(parts.items()) if max(c0, s) < min(c1, s + z)
                ]
                mapped.append({"chunk_1MiB": idx, "partitions": owners or ["unpartitioned"]})
            manifest["two_pass_verification"]["nflasha"]["diff_partition_map"] = mapped
            print(f"[INFO] Live RW diffs between passes: {mapped}", flush=True)

        (backup_dir / "SHA256SUMS").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
        manifest["completed"] = True
        save_manifest()
        print("\n[SUCCESS] Full two-pass read-only backup & FW 2.00 library extraction complete!", flush=True)

    if os.name == "nt":
        zve10_senser.install("length")
    senserShellCommand(driverName="libusb", complete=_on_camera)

    if not entered:
        print("[ERROR] Camera not found.", file=sys.stderr)
        return 2
    return 0 if manifest["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
