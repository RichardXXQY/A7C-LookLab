#!/usr/bin/env python3
"""Pure-RAM (/tmp_bt ONLY, zero flash writes) deployer for v0.3 re-calibrated LookPicker.mod.

Uploads beta pure-RAM loader + zvc_fl4.ko + MenuTouchFull.mod + v0.3 LookPicker.mod
strictly into /tmp_bt (tmpfs), skips legacy zvc_ctl so v0.3 LookPicker.mod loads its
own a7C-calibrated 18-look catalog into zvc_fl4.ko.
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
BETA_DIR = ROOT / "refs" / "sony-a7c-open-plugin" / "release" / "beta-stage1-ram"
V03_DIR = ROOT / "refs" / "sony-a7c-open-plugin" / "release" / "v0.3-sd-boot"
VENDOR_USB_DIR = BETA_DIR / "vendor_usb"
LOG_PATH = ROOT / "backups" / "ram_v03_looks_deploy.json"

EXPECTED_VERSION = b"39119_05.2021111501"
FILE_CONTROL = 0xFF01
FILE_CONTROL_READ = 2

PAYLOADS = [
    (BETA_DIR / "payloads/01_loader/mlv2_guard_compact.elf", "/tmp_bt/mlv2_guard"),
    (BETA_DIR / "payloads/01_loader/mlv2.req", "/tmp_bt/mlv2.req"),
    (BETA_DIR / "payloads/01_loader/core.bin", "/tmp_bt/mlv2/core.bin"),
    (BETA_DIR / "payloads/02_mods/MenuTouchFull.mod", "/tmp_bt/mods/MenuTouchFull.mod"),
    (V03_DIR / "sd_card_files/mods/LookPicker.mod", "/tmp_bt/mods/LookPicker.mod"),
    (BETA_DIR / "payloads/03_lut_kernel/zvc_fl4.ko", "/tmp_bt/zvc_fl4.ko"),
]


def fnv1a_32(data: bytes) -> int:
    h = 0x811C9DC5
    for b in data:
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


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


def read_fc(camera, path: str):
    name = path.encode("ascii")
    name += b"\x00" * (4 - len(name) % 4)
    payload = struct.pack("<HH", FILE_CONTROL_READ, len(name)) + name
    return camera.dev.sendSenserPacket(FILE_CONTROL, payload, None)


def drain_term(dev, sec: float = 0.6):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        if not dev.readTerminal():
            time.sleep(0.02)


def run_sh(dev, tag: str, cmd: str, timeout: float = 45.0) -> dict:
    nonce = f"{tag}_{time.monotonic_ns()}"
    b_tok = f"__B_{nonce}__"
    e_tok = f"__E_{nonce}__"
    dev.writeTerminal(f'echo ""; echo "{b_tok}"; {cmd}; rc=$?; echo ""; echo "{e_tok}:$rc"\n'.encode("ascii"))
    raw = bytearray()
    b_re = re.compile(rb"(?:^|\n)" + re.escape(b_tok.encode()) + rb"\r?\n")
    e_re = re.compile(rb"(?:^|\n)" + re.escape(e_tok.encode()) + rb":(\d+)\r?(?:\n|$)")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        chunk = dev.readTerminal()
        if chunk:
            raw.extend(chunk)
        else:
            time.sleep(0.02)
        mb = b_re.search(bytes(raw))
        if mb:
            me = e_re.search(bytes(raw), mb.end())
            if me:
                out = bytes(raw[mb.end() : me.start()]).decode("utf-8", errors="replace").replace("\r\n", "\n")
                return {"tag": tag, "exit_code": int(me.group(1)), "output": out}
    raise TimeoutError(f"Shell timeout on {tag}")


def main() -> int:
    if str(VENDOR_USB_DIR) not in sys.path:
        sys.path.insert(0, str(VENDOR_USB_DIR))
    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"pmca\..*")
    from pmca.commands.usb import senserShellCommand
    import zve10_senser

    files = [(src, dest, src.read_bytes()) for src, dest in PAYLOADS]
    lp_sha = hashlib.sha256(files[4][2]).hexdigest()
    assert lp_sha.startswith("632d42c519ba"), f"Unexpected v0.3 LookPicker.mod SHA256: {lp_sha}"
    print(f"[ram-v03] Verified local v0.3 LookPicker.mod sha256={lp_sha[:16]}... ({len(files[4][2])} B)", flush=True)

    backend = configure_libusb0()
    print(f"[ram-v03] USB backend: {backend}", flush=True)
    record: dict = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "lookpicker_v03_sha256": lp_sha}
    entered = False

    def _on_camera(camera):
        nonlocal entered
        entered = True
        try:
            camera.dev.driver.backend.dev.default_timeout = 90000
        except AttributeError:
            pass

        # Double verify firmware
        for i in range(2):
            resp, data = read_fc(camera, "/version.txt")
            if resp not in (0, 1) or bytes(data).rstrip(b"\r\n\x00") != EXPECTED_VERSION:
                raise RuntimeError(f"Firmware mismatch on pass {i + 1}: {data!r}")
        print("[ram-v03] /version.txt verified twice == 39119_05.2021111501", flush=True)

        enabled = False
        try:
            camera.setTerminalEnable(True)
            enabled = True
            time.sleep(0.8)
            drain_term(camera.dev, 0.7)

            mounts = run_sh(camera.dev, "mounts", "busybox cat /proc/mounts")
            if not re.search(r"\s/tmp_bt\s+tmpfs\s+rw[, ]", mounts["output"]):
                raise RuntimeError("/tmp_bt is not mounted rw tmpfs (check Bluetooth ON)")

            mods = run_sh(camera.dev, "mods", "busybox cat /proc/modules")
            if re.search(r"^zvc_fl4\s", mods["output"], re.M):
                raise RuntimeError(
                    "zvc_fl4 is STILL loaded in kernel memory! Please pull battery for >=30s to clear old catalog."
                )

            im_pid_res = run_sh(camera.dev, "im_pid", "pidof im.elf")
            pids = [p for p in im_pid_res["output"].split() if p.isdigit()]
            if len(pids) != 1:
                raise RuntimeError(f"Unexpected im.elf pid: {im_pid_res}")
            im_pid = pids[0]
            record["im_pid_before"] = im_pid
            print(f"[ram-v03] Clean cold-boot verified: zvc_fl4 absent, /tmp_bt tmpfs ready, im.elf PID={im_pid}", flush=True)

            mk = run_sh(camera.dev, "mkdir", "busybox mkdir -p /tmp_bt/mlv2 /tmp_bt/mods")
            if mk["exit_code"] != 0:
                raise RuntimeError(f"mkdir failed: {mk}")

            record["uploads"] = []
            for _, dest, data in files:
                assert dest.startswith("/tmp_bt/"), f"Forbidden non-RAM dest: {dest}"
                camera.writeFile(dest, data)
                resp, rb = read_fc(camera, dest)
                if resp not in (0, 1) or bytes(rb) != data:
                    raise RuntimeError(f"Readback mismatch for {dest}")
                sha = hashlib.sha256(data).hexdigest()
                record["uploads"].append({"dest": dest, "bytes": len(data), "sha256": sha})
                print(f"[ram-v03] Uploaded {dest} ({len(data)} B) SHA256 OK", flush=True)

            ch = run_sh(camera.dev, "chmod", "busybox chmod 700 /tmp_bt/mlv2_guard")
            if ch["exit_code"] != 0:
                raise RuntimeError(f"chmod failed: {ch}")

            fnv_lp = run_sh(camera.dev, "fnv_lp", "/tmp_bt/mlv2_guard fnv /tmp_bt/mods/LookPicker.mod")
            exp_lp = f"FNV size={len(files[4][2])} fnv={fnv1a_32(files[4][2]):08x}"
            if fnv_lp["exit_code"] != 0 or exp_lp not in fnv_lp["output"]:
                raise RuntimeError(f"LookPicker.mod FNV check failed: {fnv_lp}")
            print(f"[ram-v03] v0.3 LookPicker.mod on-camera FNV PASS ({exp_lp})", flush=True)

            ins = run_sh(
                camera.dev,
                "insmod",
                "insmod /tmp_bt/zvc_fl4.ko 2>&1; rc=$?; echo INSMOD_RC=$rc; grep '^zvc_fl4 ' /proc/modules || true",
            )
            record["insmod"] = ins
            if "INSMOD_RC=0" not in ins["output"] or "zvc_fl4" not in ins["output"]:
                raise RuntimeError(f"insmod failed: {ins}")
            print("[ram-v03] zvc_fl4.ko loaded fresh (empty catalog -> ready for v0.3 LookPicker.mod!)", flush=True)

            chk = run_sh(camera.dev, "guard_check", "/tmp_bt/mlv2_guard check /tmp_bt/mlv2.req")
            record["guard_check"] = chk
            if chk["exit_code"] != 0 or "STATE hooks=stock v1_build=-1 shim=zero" not in chk["output"]:
                raise RuntimeError(f"guard check unexpected state: {chk}")

            time.sleep(0.8)
            inst = run_sh(
                camera.dev,
                "guard_install",
                "/tmp_bt/mlv2_guard install /tmp_bt/mlv2.req > /tmp_bt/mlv2_install.log 2>&1; "
                "rc=$?; busybox cat /tmp_bt/mlv2_install.log; echo INSTALL_RC=$rc",
                timeout=90.0,
            )
            record["guard_install"] = inst
            print("[ram-v03] mlv2_guard install:\n" + inst["output"].strip(), flush=True)
            if "INSTALL_RC=0" not in inst["output"] or "MLV2_RESULT=0" not in inst["output"]:
                raise RuntimeError(f"guard install failed: {inst}")

            after = run_sh(camera.dev, "im_pid_after", "pidof im.elf")
            if [p for p in after["output"].split() if p.isdigit()] != [im_pid]:
                raise RuntimeError(f"im.elf PID changed: {after}")
            record["completed"] = True
            print(f"[PASS] Pure-RAM v0.3 LookPicker.mod deploy complete! im.elf PID={im_pid} alive.", flush=True)
        finally:
            if enabled:
                try:
                    camera.setTerminalEnable(False)
                except Exception:
                    pass

    if os.name == "nt":
        zve10_senser.install("length")
    senserShellCommand(driverName="libusb", complete=_on_camera)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if entered and record.get("completed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
