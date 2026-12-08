#!/usr/bin/env python3
"""Strictly read-only Sony ILCE-7C (FW 2.00) environment & baseline inspector.

Zero writes to camera flash, eMMC, or RAM. Uses only FileControl READ (0xFF01)
and strictly read-only shell commands via Sony USB Service Mode (Senser).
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
OUT_PATH = ROOT / "backups" / "camera_env_report.json"

FILE_CONTROL = 0xFF01
FILE_CONTROL_READ = 2
TERMINAL_OUTPUT_LIMIT = 2 * 1024 * 1024

# Pinned FW 2.00 hashes from refs/bionz-x-research/tools/native_camera/mlv2/a7c_layout.py
PINNED_FW200_SHA256 = {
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


def read_filecontrol(camera, path: str):
    name = path.encode("ascii")
    name += b"\x00" * (4 - len(name) % 4)
    payload = struct.pack("<HH", FILE_CONTROL_READ, len(name)) + name
    return camera.dev.sendSenserPacket(FILE_CONTROL, payload, None)


def drain_terminal(dev, seconds: float = 0.6) -> bytes:
    deadline = time.monotonic() + seconds
    buf = bytearray()
    while time.monotonic() < deadline:
        chunk = dev.readTerminal()
        if chunk:
            buf.extend(chunk)
        else:
            time.sleep(0.02)
    return bytes(buf)


def run_readonly_cmd(dev, tag: str, cmd: str, timeout: float = 15.0) -> dict:
    nonce = f"{tag}_{time.monotonic_ns()}"
    begin_tok = f"__INSP_B_{nonce}__"
    done_tok = f"__INSP_E_{nonce}__"
    framed = f'echo ""; echo "{begin_tok}"; {cmd}; rc=$?; echo ""; echo "{done_tok}:$rc"\n'
    dev.writeTerminal(framed.encode("ascii"))
    deadline = time.monotonic() + timeout
    raw = bytearray()
    begin_re = re.compile(rb"(?:^|\n)" + re.escape(begin_tok.encode("ascii")) + rb"\r?\n")
    done_re = re.compile(rb"(?:^|\n)" + re.escape(done_tok.encode("ascii")) + rb":(\d+)\r?(?:\n|$)")
    while time.monotonic() < deadline:
        chunk = dev.readTerminal()
        if chunk:
            raw.extend(chunk)
        else:
            time.sleep(0.02)
        if len(raw) > TERMINAL_OUTPUT_LIMIT:
            return {"tag": tag, "cmd": cmd, "error": "output limit exceeded", "raw_len": len(raw)}
        m_begin = begin_re.search(bytes(raw))
        if m_begin:
            m_end = done_re.search(bytes(raw), m_begin.end())
            if m_end:
                body = bytes(raw[m_begin.end() : m_end.start()]).decode("utf-8", errors="replace")
                return {
                    "tag": tag,
                    "cmd": cmd,
                    "exit_code": int(m_end.group(1)),
                    "output": body.replace("\r\n", "\n").strip(),
                }
    return {
        "tag": tag,
        "cmd": cmd,
        "error": "timeout",
        "partial": bytes(raw).decode("utf-8", errors="replace")[-1000:],
    }


def save_report(report: dict) -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> int:
    if str(VENDOR_USB_DIR) not in sys.path:
        sys.path.insert(0, str(VENDOR_USB_DIR))
    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"pmca\..*")
    from pmca.commands.usb import senserShellCommand
    import zve10_senser

    backend = configure_libusb0()
    print(f"[a7c-inspect] USB backend: {backend}", flush=True)

    report: dict = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "usb_backend": backend,
        "filecontrol": {},
        "shell": {},
        "lib_hashes": {},
    }
    entered = False

    def _on_camera(camera):
        nonlocal entered
        entered = True
        try:
            camera.dev.driver.backend.dev.default_timeout = 30000
        except AttributeError:
            pass

        # 1. FileControl READ probes (no shell needed, zero side effects)
        for p in ("/version.txt", "/etc/ld.so.preload", "/proc/version"):
            try:
                resp, data = read_filecontrol(camera, p)
                if resp in (0, 1) and data is not None:
                    text = bytes(data).rstrip(b"\x00").decode("utf-8", errors="replace")
                    report["filecontrol"][p] = {"status": resp, "size": len(data), "text": text}
                    print(f"[FC] {p}: status={resp} len={len(data)} -> {text.strip()[:100]}", flush=True)
                else:
                    report["filecontrol"][p] = {"status": resp, "size": 0, "text": None}
                    print(f"[FC] {p}: status={resp} (absent/unreadable)", flush=True)
            except Exception as exc:
                report["filecontrol"][p] = {"error": str(exc)}
                print(f"[FC] {p}: ERROR {exc}", flush=True)
            save_report(report)

        # 2. Hash check key FW 2.00 libraries via FileControl READ (fast, reliable!)
        for lib_path, expected_prefix in PINNED_FW200_SHA256.items():
            try:
                t0 = time.monotonic()
                resp, data = read_filecontrol(camera, lib_path)
                dt = time.monotonic() - t0
                if resp in (0, 1) and data:
                    sha = hashlib.sha256(data).hexdigest()
                    matched = sha.startswith(expected_prefix)
                    report["lib_hashes"][lib_path] = {
                        "size": len(data),
                        "sha256": sha,
                        "expected_prefix": expected_prefix,
                        "matched": matched,
                        "elapsed_s": round(dt, 2),
                    }
                    print(
                        f"[HASH] {lib_path}: {len(data)} B sha256={sha[:16]}... "
                        f"match={matched} ({dt:.2f}s)",
                        flush=True,
                    )
                else:
                    report["lib_hashes"][lib_path] = {"status": resp}
            except Exception as exc:
                report["lib_hashes"][lib_path] = {"error": str(exc)}
                print(f"[HASH] {lib_path}: ERROR {exc}", flush=True)
            save_report(report)

        # 3. Read-only shell probes
        enabled = False
        try:
            camera.setTerminalEnable(True)
            enabled = True
            time.sleep(0.8)
            drain_terminal(camera.dev, 0.7)

            probes = [
                ("proc_version", "busybox cat /proc/version"),
                ("proc_mounts", "busybox cat /proc/mounts"),
                ("proc_meminfo", "busybox head -n 12 /proc/meminfo"),
                ("proc_partitions", "busybox cat /proc/partitions"),
                ("block_sizes", "for d in /sys/class/block/nflasha*; do echo $(basename $d) size=$(cat $d/size 2>/dev/null) ro=$(cat $d/ro 2>/dev/null) start=$(cat $d/start 2>/dev/null); done"),
                ("etc_setting", "ls -la /etc/ld.so.preload /setting/zvc /setting/a7c_boot /tmp_bt /tmp_network 2>&1"),
                ("im_and_bt", "echo im=$(pidof im.elf) bsa=$(pidof bsa_server); busybox cat /proc/uptime"),
                ("modules", "busybox cat /proc/modules"),
            ]
            for tag, cmd in probes:
                res = run_readonly_cmd(camera.dev, tag, cmd, timeout=15.0)
                report["shell"][tag] = res
                save_report(report)
                status = f"rc={res.get('exit_code')}" if "exit_code" in res else f"ERR={res.get('error')}"
                print(f"[SH] {tag}: {status}", flush=True)
                time.sleep(0.15)
        finally:
            if enabled:
                try:
                    camera.setTerminalEnable(False)
                except Exception:
                    pass

    if os.name == "nt":
        zve10_senser.install("length")
    senserShellCommand(driverName="libusb", complete=_on_camera)
    save_report(report)

    if not entered:
        print("[ERROR] Camera not found.", file=sys.stderr)
        return 2
    print(f"[DONE] Saved full read-only report to {OUT_PATH}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
