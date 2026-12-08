#!/usr/bin/env python3
"""Run upstream test_mlv2_a7c_guard_unicorn.py against zig/musl mlv2_guard_arm.

Upstream's Unicorn syscall stub emulates glibc's read() (SYS_read = 3) and
musl's writev() (SYS_writev = 146), while zig/musl static binaries also use
SYS_readv (145) inside fread() and probe SYS_sched_getaffinity (242) at init.
This thin MIT wrapper translates SYS_readv into sequential SYS_read calls into
upstream's own syscall handler (without modifying refs/).
"""

from __future__ import annotations

import runpy
import struct
import sys
from pathlib import Path

import unicorn as uc
from unicorn import arm_const as A

ROOT = Path(__file__).resolve().parent.parent
UPSTREAM_TEST = (
    ROOT / "refs" / "bionz-x-research" / "tools" / "native_camera" / "mlv2" / "test_mlv2_a7c_guard_unicorn.py"
)


def _install_musl_syscall_shim() -> None:
    orig_hook_add = uc.Uc.hook_add

    def patched_hook_add(self, htype, callback, *args, **kwargs):
        if htype == uc.UC_HOOK_INTR:
            orig_cb = callback

            def wrapped_cb(mu, intno, user_data):
                sysno = mu.reg_read(A.UC_ARM_REG_R7)
                if sysno == 242:  # sched_getaffinity -> -ENOSYS
                    mu.reg_write(A.UC_ARM_REG_R0, (-38) & 0xFFFFFFFF)
                    return
                if sysno == 145:  # readv(fd, iov, iovcnt) -> loop SYS_read (3)
                    fd = mu.reg_read(A.UC_ARM_REG_R0)
                    iov_ptr = mu.reg_read(A.UC_ARM_REG_R1)
                    iov_cnt = mu.reg_read(A.UC_ARM_REG_R2)
                    total = 0
                    err = None
                    for i in range(iov_cnt):
                        base, length = struct.unpack("<II", mu.mem_read(iov_ptr + 8 * i, 8))
                        if length == 0:
                            continue
                        mu.reg_write(A.UC_ARM_REG_R7, 3)
                        mu.reg_write(A.UC_ARM_REG_R0, fd)
                        mu.reg_write(A.UC_ARM_REG_R1, base)
                        mu.reg_write(A.UC_ARM_REG_R2, length)
                        orig_cb(mu, intno, user_data)
                        rv = mu.reg_read(A.UC_ARM_REG_R0)
                        if rv >= 0xFFFFF000:
                            err = rv
                            break
                        total += rv
                        if rv < length:
                            break
                    mu.reg_write(A.UC_ARM_REG_R7, 145)
                    mu.reg_write(A.UC_ARM_REG_R1, iov_ptr)
                    mu.reg_write(A.UC_ARM_REG_R2, iov_cnt)
                    mu.reg_write(A.UC_ARM_REG_R0, err if (err is not None and total == 0) else total)
                    return
                orig_cb(mu, intno, user_data)

            return orig_hook_add(self, htype, wrapped_cb, *args, **kwargs)
        return orig_hook_add(self, htype, callback, *args, **kwargs)

    uc.Uc.hook_add = patched_hook_add


def main() -> int:
    _install_musl_syscall_shim()
    build_dir = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "out" / "mlv2_a7c_fw200")
    lib_dir = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "fw_extract" / "ilce7c-fw200" / "usr" / "lib")
    sys.argv = [str(UPSTREAM_TEST), build_dir, lib_dir, *sys.argv[3:]]
    runpy.run_path(str(UPSTREAM_TEST), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
