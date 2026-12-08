"""LUT/DCP I/O, ZVLOOK01 v1/v2 binary packer/inspector, and paired Lightroom DCP exporter (MIT)."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
import numpy as np
from scipy.interpolate import CubicSpline

from .bionz_x_model import (
    CHROMA_IDENTITY,
    GRID_PERM_LOGICAL_TO_PHYSICAL,
    STOCK_GAMMA96,
    pack_grid_logical,
    unpack_grid_to_logical,
)
from .color_math import (
    M_PROPHOTO_LIN_TO_SRGB_LIN,
    M_SRGB_LIN_TO_PROPHOTO_LIN,
    convert_space,
    linear_to_srgb,
    srgb_to_linear,
)

# ---------------------------------------------------------------------------
# .cube 3D LUT Parser & Trilinear Evaluator
# ---------------------------------------------------------------------------

@dataclass
class CubeLUT:
    title: str
    size: int
    domain_min: np.ndarray  # (3,)
    domain_max: np.ndarray  # (3,)
    table: np.ndarray       # (N, N, N, 3) indexed [r, g, b]

    def evaluate(self, rgb: np.ndarray) -> np.ndarray:
        x = np.asarray(rgb, dtype=np.float64)
        u = (x - self.domain_min) / np.maximum(self.domain_max - self.domain_min, 1e-12)
        u = np.clip(u, 0.0, 1.0) * (self.size - 1)
        lo = np.minimum(np.floor(u).astype(np.int32), self.size - 2)
        f = u - lo
        r0, g0, b0 = lo[:, 0], lo[:, 1], lo[:, 2]
        fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]
        t = self.table
        c00 = t[r0, g0, b0] * (1.0 - fr) + t[r0 + 1, g0, b0] * fr
        c10 = t[r0, g0 + 1, b0] * (1.0 - fr) + t[r0 + 1, g0 + 1, b0] * fr
        c01 = t[r0, g0, b0 + 1] * (1.0 - fr) + t[r0 + 1, g0, b0 + 1] * fr
        c11 = t[r0, g0 + 1, b0 + 1] * (1.0 - fr) + t[r0 + 1, g0 + 1, b0 + 1] * fr
        c0 = c00 * (1.0 - fg) + c10 * fg
        c1 = c01 * (1.0 - fg) + c11 * fg
        return c0 * (1.0 - fb) + c1 * fb


def load_cube(path: Path) -> CubeLUT:
    title = path.stem
    size = 0
    dmin = np.array([0.0, 0.0, 0.0], dtype=np.float64)
    dmax = np.array([1.0, 1.0, 1.0], dtype=np.float64)
    rows: list[tuple[float, float, float]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        up = line.upper()
        if up.startswith("TITLE"):
            title = line.split(None, 1)[1].strip().strip('"')
        elif up.startswith("LUT_3D_SIZE"):
            size = int(line.split()[1])
        elif up.startswith("DOMAIN_MIN"):
            dmin = np.array([float(v) for v in line.split()[1:4]], dtype=np.float64)
        elif up.startswith("DOMAIN_MAX"):
            dmax = np.array([float(v) for v in line.split()[1:4]], dtype=np.float64)
        elif up.startswith(("LUT_1D_SIZE", "LUT_1D_INPUT_RANGE", "LUT_3D_INPUT_RANGE")):
            continue
        else:
            parts = line.split()
            if len(parts) >= 3:
                rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
    if size <= 1 or len(rows) != size**3:
        raise ValueError(f"Invalid 3D .cube {path}: size={size}, rows={len(rows)}")
    # Standard .cube order: R fastest, then G, then B -> reshape (B, G, R, 3) then transpose to (R, G, B, 3)
    arr = np.asarray(rows, dtype=np.float64).reshape(size, size, size, 3)
    table = np.transpose(arr, (2, 1, 0, 3)).copy()
    return CubeLUT(title=title, size=size, domain_min=dmin, domain_max=dmax, table=table)


def eval_cube_in_srgb(
    cube: CubeLUT,
    srgb: np.ndarray,
    in_space: str = "srgb",
    out_space: str = "srgb",
    ev_shift: float = 0.0,
) -> np.ndarray:
    """Evaluate a .cube LUT (with optional Log/P3 space conversion and linear EV trim) on sRGB inputs."""
    x = np.asarray(srgb, dtype=np.float64)
    if abs(ev_shift) > 1e-6:
        lin = srgb_to_linear(x) * (2.0**ev_shift)
        x = linear_to_srgb(np.clip(lin, 0.0, 1.0))
    lut_in = convert_space(x, "srgb", in_space)
    lut_out = cube.evaluate(lut_in)
    return convert_space(np.clip(lut_out, 0.0, 1.0), out_space, "srgb")


# ---------------------------------------------------------------------------
# Offline Adobe .dcp Parser & Evaluator (LookTable + ProfileToneCurve)
# ---------------------------------------------------------------------------

TIFF_TYPES = {
    1: ("B", 1),
    2: ("s", 1),
    3: ("H", 2),
    4: ("I", 4),
    5: ("II", 8),
    7: ("B", 1),
    9: ("i", 4),
    10: ("ii", 8),
    11: ("f", 4),
    12: ("d", 8),
}


def read_dcp_tags(path: Path) -> dict[int, tuple[int, int, bytes]]:
    data = path.read_bytes()
    if data[:2] != b"II" or struct.unpack_from("<H", data, 2)[0] not in (42, 0x4352):
        raise ValueError(f"Unsupported DCP/TIFF header in {path}")
    ifd_off = struct.unpack_from("<I", data, 4)[0]
    n = struct.unpack_from("<H", data, ifd_off)[0]
    tags: dict[int, tuple[int, int, bytes]] = {}
    for i in range(n):
        tag, typ, cnt, val_off = struct.unpack_from("<HHII", data, ifd_off + 2 + i * 12)
        _, unit = TIFF_TYPES.get(typ, ("B", 1))
        total = cnt * unit
        if total <= 4:
            raw = data[ifd_off + 10 + i * 12 : ifd_off + 10 + i * 12 + total]
        else:
            raw = data[val_off : val_off + total]
        tags[tag] = (typ, cnt, raw)
    return tags


def _rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    df = mx - mn
    h = np.zeros_like(mx)
    m = df > 1e-12
    mr = m & (mx == r)
    mg = m & (mx == g) & ~mr
    mb = m & ~mr & ~mg
    h[mr] = ((g[mr] - b[mr]) / df[mr]) % 6.0
    h[mg] = ((b[mg] - r[mg]) / df[mg]) + 2.0
    h[mb] = ((r[mb] - g[mb]) / df[mb]) + 4.0
    h /= 6.0
    s = np.where(mx > 1e-12, df / np.maximum(mx, 1e-12), 0.0)
    return np.stack([h % 1.0, np.clip(s, 0.0, 1.0), np.clip(mx, 0.0, 1.0)], axis=-1)


def _hsv_to_rgb(hsv: np.ndarray) -> np.ndarray:
    h = (hsv[:, 0] % 1.0) * 6.0
    s = np.clip(hsv[:, 1], 0.0, 1.0)
    v = np.maximum(hsv[:, 2], 0.0)
    i = np.floor(h).astype(np.int32) % 6
    f = h - np.floor(h)
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))
    out = np.zeros_like(hsv)
    for k, (a, b, c) in enumerate([(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)]):
        mask = i == k
        out[mask, 0] = a[mask]
        out[mask, 1] = b[mask]
        out[mask, 2] = c[mask]
    return out


def _apply_adobe_tone_curve(rgb: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Adobe hue-preserving min/max channel interpolation for ProfileToneCurve."""
    cs = CubicSpline(pts[:, 0], pts[:, 1], bc_type="natural")
    x = np.clip(rgb, 0.0, 1.0)
    lo = np.min(x, axis=1, keepdims=True)
    hi = np.max(x, axis=1, keepdims=True)
    lo_t = np.clip(cs(lo), 0.0, 1.0)
    hi_t = np.clip(cs(hi), 0.0, 1.0)
    span = hi - lo
    t = np.where(span > 1e-9, (x - lo) / np.maximum(span, 1e-9), 0.0)
    return np.clip(lo_t + t * (hi_t - lo_t), 0.0, 1.0)


def eval_dcp_in_srgb(dcp_path: Path, srgb: np.ndarray, ev_shift: float = 0.0) -> np.ndarray:
    """Evaluate Adobe DCP LookTable (50981/50982) + ProfileToneCurve (50940) on sRGB inputs."""
    tags = read_dcp_tags(dcp_path)
    lin_srgb = srgb_to_linear(srgb) * (2.0**ev_shift)
    prophoto = np.clip(lin_srgb @ M_SRGB_LIN_TO_PROPHOTO_LIN.T, 0.0, 1.0)

    # Apply ProfileLookTable if present
    if 50981 in tags and 50982 in tags:
        hd, sd, vd = struct.unpack("<3I", tags[50981][2][:12])
        tbl = np.frombuffer(tags[50982][2], dtype="<f4").reshape(vd, hd, sd, 3)
        enc = struct.unpack("<I", tags[51108][2][:4])[0] if 51108 in tags else 0
        work = linear_to_srgb(prophoto) if enc == 1 else prophoto
        hsv = _rgb_to_hsv(work)
        h_pos = hsv[:, 0] * hd
        s_pos = hsv[:, 1] * max(sd - 1, 1)
        v_pos = hsv[:, 2] * max(vd - 1, 1)
        h0 = np.floor(h_pos).astype(np.int32) % hd
        h1 = (h0 + 1) % hd
        s0 = np.minimum(np.floor(s_pos).astype(np.int32), max(sd - 2, 0))
        s1 = np.minimum(s0 + 1, sd - 1)
        v0 = np.minimum(np.floor(v_pos).astype(np.int32), max(vd - 2, 0))
        v1 = np.minimum(v0 + 1, vd - 1)
        fh = (h_pos - np.floor(h_pos))[:, None]
        fs = (s_pos - s0)[:, None]
        fv = (v_pos - v0)[:, None]
        c00 = tbl[v0, h0, s0] * (1.0 - fs) + tbl[v0, h0, s1] * fs
        c10 = tbl[v0, h1, s0] * (1.0 - fs) + tbl[v0, h1, s1] * fs
        c01 = tbl[v1, h0, s0] * (1.0 - fs) + tbl[v1, h0, s1] * fs
        c11 = tbl[v1, h1, s0] * (1.0 - fs) + tbl[v1, h1, s1] * fs
        c0 = c00 * (1.0 - fh) + c10 * fh
        c1 = c01 * (1.0 - fh) + c11 * fh
        delta = c0 * (1.0 - fv) + c1 * fv
        hsv[:, 0] = (hsv[:, 0] + delta[:, 0] / 360.0) % 1.0
        hsv[:, 1] = np.clip(hsv[:, 1] * delta[:, 1], 0.0, 1.0)
        hsv[:, 2] = np.clip(hsv[:, 2] * delta[:, 2], 0.0, 1.0)
        work = _hsv_to_rgb(hsv)
        prophoto = srgb_to_linear(work) if enc == 1 else work

    # Apply ProfileToneCurve if present
    if 50940 in tags:
        pts = np.frombuffer(tags[50940][2], dtype="<f4").reshape(-1, 2).astype(np.float64)
        if len(pts) >= 2:
            prophoto = _apply_adobe_tone_curve(prophoto, pts)

    out_lin = np.clip(prophoto @ M_PROPHOTO_LIN_TO_SRGB_LIN.T, 0.0, 1.0)
    return linear_to_srgb(out_lin)


# ---------------------------------------------------------------------------
# ZVLOOK01 v1 & v2 Binary Bundle Packer / Inspector
# ---------------------------------------------------------------------------

MAGIC = b"ZVLOOK01"
REC_SIZE_V1 = 2156
REC_SIZE_V2 = 2204


@dataclass
class LookSlot:
    look_id: str
    name: str
    matrix9: list[int]          # 9 int16 in [-4096, 4096]
    coef8: list[int]            # 8 int16 (v1)
    gamma96: list[int]          # 96 uint32 in [0, 1023], monotonic
    grid405_phys: list[int]     # 405 uint32 in firmware physical order
    grid_enabled: bool = True
    coef24_deltas: list[int] | None = None  # optional 16 extra int16 for v2


def validate_slot(slot: LookSlot) -> None:
    if len(slot.matrix9) != 9 or any(not (-4096 <= int(v) <= 4096) for v in slot.matrix9):
        raise ValueError(f"{slot.look_id}: matrix9 out of range")
    if len(slot.coef8) != 8:
        raise ValueError(f"{slot.look_id}: coef8 must have 8 entries")
    for i in range(4):
        if not (-256 <= int(slot.coef8[i]) <= 255):
            raise ValueError(f"{slot.look_id}: coef[{i}]={slot.coef8[i]} out of [-256, 255]")
    for i in range(4, 8):
        if not (0 <= int(slot.coef8[i]) <= 255):
            raise ValueError(f"{slot.look_id}: coef[{i}]={slot.coef8[i]} out of [0, 255]")
    if len(slot.gamma96) != 96:
        raise ValueError(f"{slot.look_id}: gamma96 must have 96 entries")
    prev = 0
    for idx, g in enumerate(slot.gamma96):
        gi = int(g)
        if not (0 <= gi <= 1023) or gi < prev:
            raise ValueError(f"{slot.look_id}: gamma96[{idx}]={gi} non-monotonic or out of [0,1023]")
        prev = gi
    if len(slot.grid405_phys) != 405:
        raise ValueError(f"{slot.look_id}: grid405 must have 405 entries")


def _encode_fixed_utf8(text: str, length: int) -> bytes:
    raw = text.encode("utf-8")[: length - 1]
    while raw and (raw[-1] & 0xC0) == 0x80:
        raw = raw[:-1]
    return raw.ljust(length, b"\x00")


def pack_zvlook_bundle(slots: list[LookSlot], version: int = 1) -> bytes:
    if not (1 <= len(slots) <= 18):
        raise ValueError(f"Bundle must have 1..18 slots, got {len(slots)}")
    if version not in (1, 2):
        raise ValueError(f"Unsupported ZVLOOK01 version {version}")
    rec_size = REC_SIZE_V1 if version == 1 else REC_SIZE_V2
    buf = bytearray()
    buf.extend(struct.pack("<8sIII", MAGIC, version, len(slots), rec_size))
    for s in slots:
        validate_slot(s)
        flags = (1 if s.grid_enabled else 0) | (2 if version == 2 else 0)
        head = (
            _encode_fixed_utf8(s.look_id, 32)
            + _encode_fixed_utf8(s.name, 64)
            + struct.pack("<IIII", 1, flags, 0, 0xA00)
        )
        grid_masked = [int(v) & 0x007F7F7F for v in s.grid405_phys]
        v1_body = (
            struct.pack("<9hh8h", *[int(x) for x in s.matrix9], 0, *[int(x) for x in s.coef8])
            + struct.pack("<96I", *[int(x) for x in s.gamma96])
            + struct.pack("<405I", *grid_masked)
        )
        if version == 1:
            body = v1_body
        else:
            deltas = s.coef24_deltas if (s.coef24_deltas and len(s.coef24_deltas) == 16) else [0] * 16
            coef24 = [int(x) for x in s.coef8] + [int(x) for x in deltas]
            body = v1_body + struct.pack("<24h", *coef24)
        rec = head + body
        rec_crc = zlib.crc32(rec) & 0xFFFFFFFF
        rec_full = rec + struct.pack("<I", rec_crc)
        assert len(rec_full) == rec_size, f"Internal pack size error: {len(rec_full)} != {rec_size}"
        buf.extend(rec_full)
    file_crc = zlib.crc32(buf) & 0xFFFFFFFF
    buf.extend(struct.pack("<I", file_crc))
    return bytes(buf)


def inspect_zvlook_bundle(data: bytes) -> dict:
    if len(data) < 24 or data[:8] != MAGIC:
        raise ValueError("Not a ZVLOOK01 bundle")
    version, count, rec_size = struct.unpack_from("<III", data, 8)
    expected_len = 20 + count * rec_size + 4
    if len(data) != expected_len:
        raise ValueError(f"Bundle length mismatch: {len(data)} != {expected_len}")
    file_crc_stored = struct.unpack_from("<I", data, len(data) - 4)[0]
    file_crc_calc = zlib.crc32(data[:-4]) & 0xFFFFFFFF
    if file_crc_stored != file_crc_calc:
        raise ValueError(f"Bundle CRC mismatch: stored={file_crc_stored:#010x} calc={file_crc_calc:#010x}")

    # Content fingerprint excluding per-record trailing CRC32s
    fp = zlib.crc32(data[:20])
    slots = []
    off = 20
    for i in range(count):
        rec = data[off : off + rec_size]
        off += rec_size
        rcrc_stored = struct.unpack_from("<I", rec, rec_size - 4)[0]
        rcrc_calc = zlib.crc32(rec[:-4]) & 0xFFFFFFFF
        if rcrc_stored != rcrc_calc:
            raise ValueError(f"Record {i} CRC mismatch")
        fp = zlib.crc32(rec[:-4], fp)
        look_id = rec[:32].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        name = rec[32:96].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        rev, flags, _, marker = struct.unpack_from("<IIII", rec, 96)
        slots.append({"index": i + 1, "id": look_id, "name": name, "flags": flags, "grid_enabled": bool(flags & 1)})
    return {
        "version": version,
        "count": count,
        "rec_size": rec_size,
        "file_crc32": f"0x{file_crc_stored:08x}",
        "content_fingerprint": f"0x{fp & 0xFFFFFFFF:08x}",
        "slots": slots,
    }


# ---------------------------------------------------------------------------
# Paired Lightroom .dcp Exporter (Clean-Room MIT)
# ---------------------------------------------------------------------------

CALIBRATION_KEEP_TAGS = {
    50721, 50722, 50723, 50724, 50725, 50726, 50727,  # ColorMatrix1/2, CameraCalibration1/2, ReductionMatrix1/2, AnalogBalance
    50778, 50779,                                     # CalibrationIlluminant1/2
    50931, 50932,                                     # UniqueCameraModel, LocalizedCameraModel
    50933, 50934, 50935, 50936,                       # HueSatMapDims, HueSatMapData1/2, ProfileName
    50964, 50965,                                     # ForwardMatrix1/2
    50941, 50942, 51043,                              # EmbedPolicy, Copyright, HueSatMapEncoding
}


def export_paired_dcp(
    base_dcp_path: Path,
    target_eval_srgb,
    out_dcp_path: Path,
    profile_name: str,
    hsv_dims: tuple[int, int, int] = (36, 32, 32),
) -> dict:
    """Export a paired Adobe .dcp (ProfileToneCurve + ProfileLookTableData) preserving camera calibration tags."""
    src_tags = read_dcp_tags(base_dcp_path)
    out_tags: dict[int, tuple[int, int, bytes]] = {
        t: v for t, v in src_tags.items() if t in CALIBRATION_KEEP_TAGS
    }

    # 1. ProfileName (50936) & Copyright (50942)
    pname_bytes = profile_name.encode("utf-8") + b"\x00"
    out_tags[50936] = (2, len(pname_bytes), pname_bytes)
    copy_bytes = b"Generated by a7c-colorlab (MIT)\x00"
    out_tags[50942] = (2, len(copy_bytes), copy_bytes)

    # 2. Neutral-axis ProfileToneCurve (50940, 65 knots in linear ProPhoto)
    t_lin = np.linspace(0.0, 1.0, 65, dtype=np.float64)
    neutral_srgb = linear_to_srgb(np.stack([t_lin, t_lin, t_lin], axis=-1))
    tgt_neutral = srgb_to_linear(target_eval_srgb(neutral_srgb)).mean(axis=1)
    tgt_neutral = np.maximum.accumulate(np.clip(tgt_neutral, 0.0, 1.0))
    pts = np.stack([t_lin, tgt_neutral], axis=-1).astype("<f4")
    out_tags[50940] = (11, pts.size, pts.tobytes())

    # 3. ProfileLookTableDims (50981), Data (50982), Encoding=sRGB (51108)
    hd, sd, vd = hsv_dims
    h_vals = np.arange(hd, dtype=np.float64) / hd
    s_vals = np.linspace(0.0, 1.0, sd, dtype=np.float64)
    v_vals = np.linspace(0.0, 1.0, vd, dtype=np.float64)
    vv, hh, ss = np.meshgrid(v_vals, h_vals, s_vals, indexing="ij")
    grid_hsv = np.stack([hh.ravel(), ss.ravel(), vv.ravel()], axis=-1)
    in_work = _hsv_to_rgb(grid_hsv)
    in_lin_pp = srgb_to_linear(in_work)
    in_srgb = linear_to_srgb(np.clip(in_lin_pp @ M_PROPHOTO_LIN_TO_SRGB_LIN.T, 0.0, 1.0))
    tgt_srgb = target_eval_srgb(in_srgb)
    tgt_lin_pp = np.clip(srgb_to_linear(tgt_srgb) @ M_SRGB_LIN_TO_PROPHOTO_LIN.T, 0.0, 1.0)
    # Invert tone curve approximately so LookTable + ToneCurve reproduces target
    inv_y = np.interp(tgt_lin_pp, tgt_neutral, t_lin)
    tgt_hsv = _rgb_to_hsv(linear_to_srgb(inv_y))

    dh = ((tgt_hsv[:, 0] - grid_hsv[:, 0] + 0.5) % 1.0 - 0.5) * 360.0
    ds = np.where(grid_hsv[:, 1] > 1e-4, tgt_hsv[:, 1] / np.maximum(grid_hsv[:, 1], 1e-4), 1.0)
    dv = np.where(grid_hsv[:, 2] > 1e-4, tgt_hsv[:, 2] / np.maximum(grid_hsv[:, 2], 1e-4), 1.0)
    ds = np.clip(ds, 0.0, 4.0)
    dv = np.clip(dv, 0.0, 4.0)
    table = np.stack([dh, ds, dv], axis=-1).astype("<f4").reshape(vd, hd, sd, 3)

    out_tags[50981] = (4, 3, struct.pack("<3I", hd, sd, vd))
    out_tags[50982] = (11, table.size, table.tobytes())
    out_tags[51108] = (4, 1, struct.pack("<I", 1))

    # Serialize valid Adobe DCP (TIFF magic 0x4352)
    sorted_tags = sorted(out_tags.items())
    header = struct.pack("<2sHI", b"II", 0x4352, 8)
    ifd_size = 2 + len(sorted_tags) * 12 + 4
    data_off = 8 + ifd_size
    ifd_entries = bytearray()
    blob = bytearray()
    for tag, (typ, cnt, raw) in sorted_tags:
        if len(raw) <= 4:
            val_bytes = raw.ljust(4, b"\x00")
            ifd_entries.extend(struct.pack("<HHI4s", tag, typ, cnt, val_bytes))
        else:
            if data_off % 2:
                blob.append(0)
                data_off += 1
            ifd_entries.extend(struct.pack("<HHII", tag, typ, cnt, data_off))
            blob.extend(raw)
            data_off += len(raw)
    dcp_bytes = header + struct.pack("<H", len(sorted_tags)) + bytes(ifd_entries) + struct.pack("<I", 0) + bytes(blob)
    out_dcp_path.parent.mkdir(parents=True, exist_ok=True)
    out_dcp_path.write_bytes(dcp_bytes)
    return {"path": str(out_dcp_path), "bytes": len(dcp_bytes), "hsv_dims": list(hsv_dims)}
