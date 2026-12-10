#!/usr/bin/env python3
"""MIT License - Unified deployer, checker & uninstaller for Sony ILCE-7C FW 2.00 Enhancement Stack.

Modes:
  --mode check             Read-only camera status inspection (0 writes)
  --mode ram               Zero-Flash pure-RAM test strictly inside /tmp_bt (pull battery -> 100% stock)
  --mode install-sdboot    Persistent WBI-preserving SD-Boot install into /setting/a7c_enhance + /etc/ld.so.preload
                           (requires explicit --confirm-flash; NEVER touches WBI nflasha5, /usr, /system, or kernel)
  --mode uninstall-sdboot  Cleanly removes /etc/ld.so.preload and /setting/a7c_enhance back to 100% factory stock
"""

from __future__ import annotations

import argparse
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
OUT = ROOT / "out"
VENDOR_USB_DIR = ROOT / "refs" / "sony-a7c-open-plugin" / "release" / "beta-stage1-ram" / "vendor_usb"
KMOD_SRC = OUT / "zvc_fl4_cap32.ko"
EXPECTED_VERSION = b"39119_05.2021111501"
EXPECTED_KMOD_SHA256 = "deea00b5d04ae67fe379734910be9d1dbc686e09b5869223a4881b4479359826"
PRELOAD_LINE = b"/setting/a7c_enhance/a7c_preload.so\n"

FILE_CONTROL = 0xFF01
FILE_CONTROL_READ = 2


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


def drain_term(dev, sec: float = 0.6) -> None:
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


def load_verified_artifacts(bundle_path: Path, pick_mod_path: Path) -> dict[str, bytes]:
    paths = {
        "mlv2_guard_arm": OUT / "mlv2_a7c_fw200" / "mlv2_guard_arm",
        "mlv2.req": OUT / "mlv2_a7c_fw200" / "mlv2.req",
        "core.bin": OUT / "mlv2_a7c_fw200" / "core.bin",
        "PerfFix_a7c_fw200.mod": OUT / "PerfFix_a7c_fw200.mod",
        "A7CLookPick.mod": pick_mod_path,
        "A7CLookPack.mod": OUT / "A7CLookPack.mod",
        "A7CLookTune.mod": OUT / "A7CLookTune.mod",
        "a7c_preload.so": OUT / "boot" / "a7c_preload.so",
        "a7c_bootd_arm": OUT / "boot" / "a7c_bootd_arm",
        "looks.bin": bundle_path,
        "zvc_fl4.ko": KMOD_SRC,
    }
    blobs: dict[str, bytes] = {}
    for key, p in paths.items():
        if not p.is_file():
            raise FileNotFoundError(f"Missing required artifact {key}: {p}")
        blobs[key] = p.read_bytes()
    kmod_sha = hashlib.sha256(blobs["zvc_fl4.ko"]).hexdigest()
    if kmod_sha != EXPECTED_KMOD_SHA256:
        raise RuntimeError(f"zvc_fl4.ko SHA-256 mismatch: {kmod_sha} != {EXPECTED_KMOD_SHA256}")
    if b"libc.so" in blobs["a7c_preload.so"]:
        raise RuntimeError("Refusing to deploy a7c_preload.so with libc.so dependency")
    return blobs


def upload_verified(camera, dest: str, data: bytes, allowed_prefix: str) -> dict:
    if not dest.startswith(allowed_prefix):
        raise RuntimeError(f"Safety violation: dest {dest!r} outside allowed prefix {allowed_prefix!r}")
    camera.writeFile(dest, data)
    resp, rb = read_fc(camera, dest)
    if resp not in (0, 1) or bytes(rb) != data:
        raise RuntimeError(f"Byte-for-byte readback mismatch on {dest}")
    sha = hashlib.sha256(data).hexdigest()
    print(f"  [OK] {dest:<44} {len(data):>7} B  sha256={sha[:12]}...", flush=True)
    return {"dest": dest, "bytes": len(data), "sha256": sha}


def main() -> int:
    ap = argparse.ArgumentParser(description="Deploy / verify / uninstall a7c_Enhance on Sony ILCE-7C FW 2.00")
    ap.add_argument("--mode", choices=["check", "ram", "install-sdboot", "update-bootd", "uninstall-sdboot"], required=True)
    ap.add_argument("--bundle", type=Path, default=OUT / "a7c_daily_14.bin")
    ap.add_argument("--pick-mod", type=Path, default=OUT / "A7CLookPick.mod")
    ap.add_argument("--confirm-flash", action="store_true", help="Required for install-sdboot/update-bootd")
    args = ap.parse_args()

    if args.mode in ("install-sdboot", "update-bootd") and not args.confirm_flash:
        print(f"Refusing {args.mode} without --confirm-flash.", file=sys.stderr)
        return 2

    blobs = load_verified_artifacts(args.bundle, args.pick_mod) if args.mode in ("ram", "install-sdboot", "update-bootd") else {}
    if str(VENDOR_USB_DIR) not in sys.path:
        sys.path.insert(0, str(VENDOR_USB_DIR))
    warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"pmca\..*")
    from pmca.commands.usb import senserShellCommand
    import zve10_senser

    backend = configure_libusb0()
    print(f"[a7c_enhance] Mode={args.mode} | USB backend={backend}", flush=True)
    record: dict = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "mode": args.mode}
    entered = False

    def _on_camera(camera):
        nonlocal entered
        entered = True
        try:
            camera.dev.driver.backend.dev.default_timeout = 90000
        except AttributeError:
            pass

        # Double-verify exact ILCE-7C FW 2.00 identity
        for i in range(2):
            resp, data = read_fc(camera, "/version.txt")
            if resp not in (0, 1) or bytes(data).rstrip(b"\r\n\x00") != EXPECTED_VERSION:
                raise RuntimeError(f"Firmware mismatch on pass {i + 1}: {data!r}")
        print("[a7c_enhance] Verified /version.txt == 39119_05.2021111501 (x2)", flush=True)

        enabled = False
        try:
            camera.setTerminalEnable(True)
            enabled = True
            time.sleep(0.8)
            drain_term(camera.dev, 0.7)

            mounts = run_sh(camera.dev, "mounts", "busybox cat /proc/mounts")
            mods = run_sh(camera.dev, "modules", "busybox cat /proc/modules")
            im_res = run_sh(camera.dev, "im_pid", "pidof im.elf")
            preload_res = run_sh(camera.dev, "preload", "busybox cat /etc/ld.so.preload 2>/dev/null || echo __ABSENT__")
            setting_res = run_sh(camera.dev, "setting_ls", "busybox ls -la /setting/a7c_enhance 2>/dev/null || echo __ABSENT__")
            bootlog_res = run_sh(camera.dev, "boot_log", "busybox cat /tmp_bt/a7c_boot.log 2>/dev/null || echo __ABSENT__")
            guardlog_res = run_sh(camera.dev, "guard_log", "busybox cat /tmp_bt/a7c_guard.log 2>/dev/null || echo __ABSENT__")
            df_res = run_sh(camera.dev, "df_setting", "busybox df -k /setting")

            pids = [p for p in im_res["output"].split() if p.isdigit()]
            tmp_bt_rw = bool(re.search(r"\s/tmp_bt\s+tmpfs\s+rw[, ]", mounts["output"]))
            zvc_loaded = bool(re.search(r"^zvc_fl4\s", mods["output"], re.M))
            preload_txt = preload_res["output"].strip()

            record["env"] = {
                "im_pids": pids,
                "tmp_bt_rw": tmp_bt_rw,
                "zvc_loaded": zvc_loaded,
                "ld_so_preload": preload_txt,
                "setting_dir": setting_res["output"].strip(),
                "boot_log": bootlog_res["output"].strip(),
                "guard_log": guardlog_res["output"].strip(),
                "df_setting": df_res["output"].strip(),
            }

            if args.mode == "check":
                print(json.dumps(record["env"], indent=2, ensure_ascii=False))
                record["completed"] = True
                return

            if args.mode == "ram":
                if not tmp_bt_rw:
                    raise RuntimeError("/tmp_bt is not mounted rw tmpfs (enable Bluetooth, disable Airplane Mode)")
                if len(pids) != 1:
                    raise RuntimeError(f"Expected single im.elf PID, got {pids}")
                if zvc_loaded:
                    raise RuntimeError("zvc_fl4 is already loaded in RAM. Pull battery >=30s for a clean RAM test!")
                if "__ABSENT__" not in preload_txt:
                    raise RuntimeError(f"/etc/ld.so.preload is non-empty ({preload_txt!r}); uninstall or clean first.")

                mk = run_sh(camera.dev, "mkdir_ram", "busybox mkdir -p /tmp_bt/mlv2 /tmp_bt/mods")
                if mk["exit_code"] != 0:
                    raise RuntimeError(f"mkdir /tmp_bt failed: {mk}")

                ram_plan = [
                    ("/tmp_bt/mlv2_guard_arm", blobs["mlv2_guard_arm"]),
                    ("/tmp_bt/mlv2.req", blobs["mlv2.req"]),
                    ("/tmp_bt/mlv2/core.bin", blobs["core.bin"]),
                    ("/tmp_bt/mods/PerfFix_a7c_fw200.mod", blobs["PerfFix_a7c_fw200.mod"]),
                    ("/tmp_bt/mods/A7CLookPick.mod", blobs["A7CLookPick.mod"]),
                    ("/tmp_bt/mods/A7CLookPack.mod", blobs["A7CLookPack.mod"]),
                    ("/tmp_bt/mods/A7CLookTune.mod", blobs["A7CLookTune.mod"]),
                    ("/tmp_bt/a7c_bootd_arm", blobs["a7c_bootd_arm"]),
                    ("/tmp_bt/a7c_daily_14.bin", blobs["looks.bin"]),
                    ("/tmp_bt/zvc_fl4.ko", blobs["zvc_fl4.ko"]),
                ]
                print("[a7c_enhance] Uploading 10 payloads strictly into /tmp_bt (0 B flash writes):", flush=True)
                record["uploads"] = [upload_verified(camera, d, b, "/tmp_bt/") for d, b in ram_plan]

                ch = run_sh(camera.dev, "chmod_ram", "busybox chmod 700 /tmp_bt/mlv2_guard_arm /tmp_bt/a7c_bootd_arm")
                if ch["exit_code"] != 0:
                    raise RuntimeError(f"chmod failed: {ch}")

                ins = run_sh(camera.dev, "insmod", "insmod /tmp_bt/zvc_fl4.ko 2>&1; rc=$?; echo INSMOD_RC=$rc")
                record["insmod"] = ins
                if "INSMOD_RC=0" not in ins["output"]:
                    raise RuntimeError(f"insmod zvc_fl4.ko failed: {ins}")
                print("[a7c_enhance] zvc_fl4.ko loaded cleanly.", flush=True)

                ld = run_sh(camera.dev, "load_bundle", "/tmp_bt/a7c_bootd_arm --load-bundle /tmp_bt/a7c_daily_14.bin")
                record["load_bundle"] = ld
                if ld["exit_code"] != 0 or "A7C_LOAD=OK" not in ld["output"]:
                    raise RuntimeError(f"Bundle upload failed: {ld}")
                print("[a7c_enhance] 14-look MIT daily bundle uploaded to zvc_fl4.ko (A7C_LOAD=OK).", flush=True)

                chk = run_sh(camera.dev, "guard_check", "/tmp_bt/mlv2_guard_arm check /tmp_bt/mlv2.req")
                record["guard_check"] = chk
                if chk["exit_code"] != 0 or "STATE hooks=stock v1_build=-1 shim=zero" not in chk["output"]:
                    raise RuntimeError(f"Unexpected mlv2_guard_arm check state: {chk}")

                time.sleep(0.5)
                inst = run_sh(
                    camera.dev,
                    "guard_install",
                    "/tmp_bt/mlv2_guard_arm install /tmp_bt/mlv2.req > /tmp_bt/mlv2_install.log 2>&1; "
                    "rc=$?; busybox cat /tmp_bt/mlv2_install.log; echo INSTALL_RC=$rc",
                    timeout=90.0,
                )
                record["guard_install"] = inst
                print("[a7c_enhance] mlv2_guard_arm install:\n" + inst["output"].strip(), flush=True)
                if "INSTALL_RC=0" not in inst["output"] or "MLV2_RESULT=0" not in inst["output"]:
                    raise RuntimeError(f"mlv2_guard_arm install failed: {inst}")

                after = run_sh(camera.dev, "im_pid_after", "pidof im.elf")
                if [p for p in after["output"].split() if p.isdigit()] != pids:
                    raise RuntimeError(f"im.elf PID changed during install: {after}")
                record["completed"] = True
                print(f"[PASS] Pure-RAM MIT stack active! im.elf PID={pids[0]} alive. Unplug USB & test Tab 7 Mods!", flush=True)
                return

            if args.mode == "install-sdboot":
                if "__ABSENT__" not in preload_txt and preload_txt != PRELOAD_LINE.decode().strip():
                    raise RuntimeError(f"Conflicting /etc/ld.so.preload detected: {preload_txt!r}. Refusing to overwrite!")

                mk = run_sh(camera.dev, "mkdir_set", "busybox mkdir -p /setting/a7c_enhance")
                if mk["exit_code"] != 0:
                    raise RuntimeError(f"mkdir /setting/a7c_enhance failed: {mk}")

                sdboot_plan = [
                    ("/setting/a7c_enhance/a7c_preload.so", blobs["a7c_preload.so"]),
                    ("/setting/a7c_enhance/a7c_bootd_arm", blobs["a7c_bootd_arm"]),
                    ("/setting/a7c_enhance/mlv2_guard_arm", blobs["mlv2_guard_arm"]),
                    ("/setting/a7c_enhance/mlv2.req", blobs["mlv2.req"]),
                    ("/setting/a7c_enhance/core.bin", blobs["core.bin"]),
                    ("/setting/a7c_enhance/PerfFix_a7c_fw200.mod", blobs["PerfFix_a7c_fw200.mod"]),
                    ("/setting/a7c_enhance/A7CLookPick.mod", blobs["A7CLookPick.mod"]),
                    ("/setting/a7c_enhance/A7CLookPack.mod", blobs["A7CLookPack.mod"]),
                    ("/setting/a7c_enhance/A7CLookTune.mod", blobs["A7CLookTune.mod"]),
                    ("/setting/a7c_enhance/looks.bin", blobs["looks.bin"]),
                    ("/setting/a7c_enhance/zvc_fl4.ko", blobs["zvc_fl4.ko"]),
                ]
                print("[a7c_enhance] Installing WBI-preserving SD-Boot stack into /setting/a7c_enhance:", flush=True)
                record["uploads"] = [upload_verified(camera, d, b, "/setting/a7c_enhance/") for d, b in sdboot_plan]

                ch = run_sh(
                    camera.dev,
                    "chmod_set",
                    "busybox chmod 755 /setting/a7c_enhance/a7c_preload.so /setting/a7c_enhance/a7c_bootd_arm "
                    "/setting/a7c_enhance/mlv2_guard_arm; busybox rm -f /setting/a7c_enhance/boot.guard "
                    "/setting/a7c_enhance/disable; sync",
                )
                if ch["exit_code"] != 0:
                    raise RuntimeError(f"chmod/sync failed: {ch}")

                # Enable /etc/ld.so.preload LAST after every binary is verified and synced
                upload_verified(camera, "/etc/ld.so.preload", PRELOAD_LINE, "/etc/ld.so.preload")
                run_sh(camera.dev, "sync_final", "sync")
                record["completed"] = True
                print("[PASS] WBI-preserving SD-Boot installed! WBI (nflasha5) untouched. Reboot & verify!", flush=True)
                return

            if args.mode == "update-bootd":
                print("[a7c_enhance] Updating core.bin + zvc_fl4.ko + a7c_bootd_arm + A7CLookPack/Tune (preload & looks untouched):", flush=True)
                record["uploads"] = [
                    upload_verified(camera, "/setting/a7c_enhance/core.bin", blobs["core.bin"], "/setting/a7c_enhance/"),
                    upload_verified(camera, "/setting/a7c_enhance/zvc_fl4.ko", blobs["zvc_fl4.ko"], "/setting/a7c_enhance/"),
                    upload_verified(camera, "/setting/a7c_enhance/a7c_bootd_arm", blobs["a7c_bootd_arm"], "/setting/a7c_enhance/"),
                    upload_verified(camera, "/setting/a7c_enhance/A7CLookPack.mod", blobs["A7CLookPack.mod"], "/setting/a7c_enhance/"),
                    upload_verified(camera, "/setting/a7c_enhance/A7CLookTune.mod", blobs["A7CLookTune.mod"], "/setting/a7c_enhance/"),
                ]
                ch = run_sh(
                    camera.dev,
                    "chmod_bootd",
                    "busybox chmod 755 /setting/a7c_enhance/a7c_bootd_arm; busybox rm -f /setting/a7c_enhance/boot.guard; sync",
                )
                if ch["exit_code"] != 0:
                    raise RuntimeError(f"chmod/sync failed: {ch}")
                record["completed"] = True
                print("[PASS] core.bin + zvc_fl4.ko + a7c_bootd_arm + A7CLookPack/Tune updated & synced! Unplug, pull battery >=30s, reboot & check Mods menu!", flush=True)
                return

            if args.mode == "uninstall-sdboot":
                rm = run_sh(
                    camera.dev,
                    "uninstall",
                    "busybox rm -f /etc/ld.so.preload; sync; busybox rm -rf /setting/a7c_enhance; sync; "
                    "test ! -e /etc/ld.so.preload && test ! -e /setting/a7c_enhance && echo CLEAN_OK",
                )
                record["uninstall"] = rm
                if rm["exit_code"] != 0 or "CLEAN_OK" not in rm["output"]:
                    raise RuntimeError(f"Uninstall check failed: {rm}")
                record["completed"] = True
                print("[PASS] Uninstalled cleanly. Pull battery >=30s to return to 100% stock RAM state.", flush=True)
                return
        finally:
            if enabled:
                try:
                    camera.setTerminalEnable(False)
                except Exception:
                    pass

    if os.name == "nt":
        zve10_senser.install("length")
    senserShellCommand(driverName="libusb", complete=_on_camera)

    log_path = ROOT / "backups" / f"deploy_{args.mode}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[a7c_enhance] Audit log saved to {log_path}", flush=True)
    return 0 if entered and record.get("completed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
