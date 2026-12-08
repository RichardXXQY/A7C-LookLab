#!/usr/bin/env python3
"""Offline ELF32 symbol & byte-signature resolver for Sony ILCE-7C FW 2.00 extracted libraries.

Resolves exact runtime offsets and original machine-code prologues on our real
fw_extract/ilce7c-fw200/ binaries for:
  1. PerfFix (60fps UI boost, 7 hooks + WidgetSystem::sys_getInstance)
  2. ModsUI (InfraInput::SendAttachEvent + physical/dial/touch dispatch)
  3. ViewCreativeStyle (5 hooks for native dial/EVF LUT picker UI)
  4. MenuTouchFull (all 9 remaining doubtful sites in ilce7c-fw200-8260.json)
  5. libInfraFsys.so (SD card read APIs)
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FW_DIR = ROOT / "fw_extract" / "ilce7c-fw200"
PROFILE_PATH = ROOT / "refs" / "bionz-x-research" / "tools" / "fw_profiles" / "profiles" / "ilce7c-fw200-8260.json"
OUT_JSON = ROOT / "docs" / "a7c_fw200_symbols.json"


class Elf32Arm:
    """Minimal pure-Python ELF32 LE parser for .dynsym, .dynstr, and PT_LOAD VA->file mapping."""

    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        assert self.data[:4] == b"\x7fELF" and self.data[4] == 1 and self.data[5] == 1
        self.e_phoff, self.e_shoff = struct.unpack_from("<II", self.data, 28)
        self.e_phentsize, self.e_phnum, self.e_shentsize, self.e_shnum, self.e_shstrndx = struct.unpack_from(
            "<HHHHH", self.data, 42
        )
        self.loads = []
        for i in range(self.e_phnum):
            off = self.e_phoff + i * self.e_phentsize
            p_type, p_offset, p_vaddr, _, p_filesz, p_memsz, p_flags, _ = struct.unpack_from("<8I", self.data, off)
            if p_type == 1:
                self.loads.append((p_vaddr, p_offset, p_filesz, p_memsz, p_flags))

        self.sections = []
        for i in range(self.e_shnum):
            off = self.e_shoff + i * self.e_shentsize
            sh = struct.unpack_from("<10I", self.data, off)
            self.sections.append(sh)
        shstr_off = self.sections[self.e_shstrndx][4]
        self.sec_by_name = {}
        for sh in self.sections:
            end = self.data.index(b"\x00", shstr_off + sh[0])
            name = self.data[shstr_off + sh[0] : end].decode("ascii", errors="replace")
            self.sec_by_name[name] = sh

        self.dynsym: dict[str, tuple[int, int]] = {}
        self._load_dynsym()

    def _load_dynsym(self):
        if ".dynsym" not in self.sec_by_name or ".dynstr" not in self.sec_by_name:
            return
        ds = self.sec_by_name[".dynsym"]
        st = self.sec_by_name[".dynstr"]
        ds_off, ds_sz, ent_sz = ds[4], ds[5], ds[9] or 16
        st_off = st[4]
        for off in range(ds_off, ds_off + ds_sz, ent_sz):
            st_name, st_value, st_size, st_info, _, st_shndx = struct.unpack_from("<IIIBBH", self.data, off)
            if st_shndx == 0 or st_value == 0:
                continue
            end = self.data.index(b"\x00", st_off + st_name)
            name = self.data[st_off + st_name : end].decode("ascii", errors="replace")
            self.dynsym[name] = (st_value, st_size)

    def va_to_off(self, va: int) -> int | None:
        a = va & ~1
        for p_va, p_off, p_fsz, _, _ in self.loads:
            if p_va <= a < p_va + p_fsz:
                return p_off + (a - p_va)
        return None

    def read_va(self, va: int, n: int) -> bytes:
        off = self.va_to_off(va)
        return self.data[off : off + n] if off is not None else b""

    def find_symbols(self, substrings: list[str]) -> list[tuple[str, int, int]]:
        out = []
        for name, (va, sz) in self.dynsym.items():
            if all(s in name for s in substrings):
                out.append((name, va, sz))
        return sorted(out, key=lambda x: x[1])

    def find_pattern(self, hex_pat: str) -> list[int]:
        raw = bytes.fromhex(hex_pat)
        hits = []
        start = 0
        while True:
            idx = self.data.find(raw, start)
            if idx < 0:
                break
            # Convert file offset back to VA
            for p_va, p_off, p_fsz, _, p_flags in self.loads:
                if (p_flags & 1) and p_off <= idx < p_off + p_fsz:
                    hits.append(p_va + (idx - p_off))
                    break
            start = idx + 2
        return hits


def main() -> int:
    lib_obj = Elf32Arm(FW_DIR / "usr/lib/libObj.so")
    view2 = Elf32Arm(FW_DIR / "usr/lib/viewUnified2.so")
    caution = Elf32Arm(FW_DIR / "usr/lib/CautionConfig.so")
    fsys = Elf32Arm(FW_DIR / "usr/lib/libInfraFsys.so")

    result: dict = {
        "target": "ILCE-7C FW 2.00 (39119_05.2021111501)",
        "perf_fix": {},
        "mods_ui": {},
        "view_creative_style": {},
        "infra_fsys": {},
        "mtf_doubtful_audit": {},
    }

    # 1. PerfFix (7 hooks + WidgetSystem::sys_getInstance) in libObj.so
    pf_queries = {
        "WidgetSystem::sys_getInstance": ["WidgetSystem", "sys_getInstance"],
        "InputService::SetKeyRepeat": ["InputService", "SetKeyRepeat"],
        "WidgetCmnAnimate::startAnimate": ["WidgetCmnAnimate", "startAnimate"],
        "WidgetCmnAnimate::initAnimate": ["WidgetCmnAnimate", "initAnimate"],
        "GEN_FlexItemMove::requestAnimation": ["GEN_FlexItemMove", "requestAnimation"],
        "GEN_GridList::reqScrollTo": ["GEN_GridList", "reqScrollTo"],
        "GEN_GridList::setScrollAreaPos": ["GEN_GridList", "setScrollAreaPos"],
    }
    print("=== 1. PerfFix (60fps UI Boost) in ILCE-7C FW 2.00 libObj.so ===")
    for label, subs in pf_queries.items():
        hits = lib_obj.find_symbols(subs)
        entries = []
        for sym, va, sz in hits:
            pro = lib_obj.read_va(va, 16).hex()
            entries.append({"symbol": sym, "va": f"0x{va:08x}", "size": sz, "prologue16": pro})
            print(f"  {label:<36} -> 0x{va:08x} (sz={sz:4d}) [{pro[:24]}]  {sym}")
        result["perf_fix"][label] = entries

    # 2. ModsUI (InfraInput::SendAttachEvent unique 12-byte prologue + symbol)
    print("\n=== 2. ModsUI (InfraInput::SendAttachEvent) in libObj.so ===")
    send_syms = lib_obj.find_symbols(["InfraInput", "SendAttachEvent"])
    send_sig = lib_obj.find_pattern("b0b584b00d4604af1446096a")
    result["mods_ui"]["SendAttachEvent_syms"] = [
        {"symbol": s, "va": f"0x{v:08x}", "prologue16": lib_obj.read_va(v, 16).hex()} for s, v, _ in send_syms
    ]
    result["mods_ui"]["SendAttachEvent_sig_hits"] = [f"0x{v:08x}" for v in send_sig]
    print("  syms:", result["mods_ui"]["SendAttachEvent_syms"])
    print("  sig hits (b0b584b00d4604af1446096a):", result["mods_ui"]["SendAttachEvent_sig_hits"])

    # 3. ViewCreativeStyle hooks in viewUnified2.so
    print("\n=== 3. ViewCreativeStyle in viewUnified2.so ===")
    vcs_hits = view2.find_symbols(["ViewCreativeStyle"])
    for sym, va, sz in vcs_hits:
        if any(k in sym for k in ("Action", "OpenState", "Exit", "styleToMenuId", "UserIsBootEnable", "onEnter", "onExit", "onKey", "CreativeStyle")):
            pro = view2.read_va(va, 16).hex()
            result["view_creative_style"][sym] = {"va": f"0x{va:08x}", "size": sz, "prologue16": pro}
            print(f"  0x{va:08x} (sz={sz:4d}) [{pro[:24]}]  {sym}")

    # 4. libInfraFsys.so SD card read APIs
    print("\n=== 4. libInfraFsys.so SD card read APIs ===")
    for kw in ("Fsys_Open", "Fsys_Read", "Fsys_Close", "Fsys_FindFirst", "Fsys_FindNext", "Fsys_FindClose", "Fsys_GetMountDrives", "Fsys_Stat"):
        hits = fsys.find_symbols([kw])
        if hits:
            result["infra_fsys"][kw] = [{"symbol": s, "va": f"0x{v:08x}"} for s, v, _ in hits[:5]]
            print(f"  {kw:<20} -> {[(s, hex(v)) for s, v, _ in hits[:3]]}")

    # 5. Audit all doubtful sites in ilce7c-fw200-8260.json
    print("\n=== 5. Auditing doubtful MTF sites in ilce7c-fw200-8260.json ===")
    prof = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    for sname, sdata in prof["sites"].items():
        if sdata.get("needs_human") or sdata.get("confidence") == "doubtful":
            lib_name = sdata.get("lib")
            nm = sdata.get("methods", {}).get("name", {})
            cands = sdata.get("candidates", [])
            result["mtf_doubtful_audit"][sname] = {
                "lib": lib_name,
                "why": sdata.get("why"),
                "candidates": cands,
                "name_method": nm,
            }
            print(f"  {sname:<22} ({lib_name}) why={sdata.get('why')} cands={cands} name={nm.get('symbol')}->{nm.get('value')}")

    OUT_JSON.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"\n[DONE] Wrote resolved ILCE-7C FW 2.00 symbols to {OUT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
