# `libInfraFsys.so` Read-Only C ABI (ILCE-7C FW 2.00)

> **Clean-Room Verification Status**: Verified offline via Unicorn ARMv7 Thumb-2 execution of the user's extracted `fw_extract/ilce7c-fw200/usr/lib/libInfraFsys.so` (`427,984 B`, SHA-256 `cd5da9bd1698ff052b0fc721fa8740485a7db7852826aa7f6af14062ba880d9a`) against a synthetic FAT32 SD card image.

---

## 1. Reference Layout & Relocated Symbols

From [reference_layout_ilce7c_fw200.txt](../src/mods/reference_layout_ilce7c_fw200.txt) (`/proc/162/maps` on live `im.elf`):
- **Reference load base**: `0x074a5000` (`074a5000-0750b000 r-xp /usr/lib/libInfraFsys.so`)
- **Relocation mechanism**: `mlv2` SMOD v2 `RLC1` table (`SMOD_V2_FLAG_RELOC = 4`) maps literal-pool addresses inside `[0x074a5000, 0x07516000)` to `libInfraFsys.so` and applies `runtime_base - 0x074a5000` at mod load time.

| Exported Symbol | ELF VA (Thumb) | Reference Addr (`+0x074a5000`) | Prologue Identity (FNV-1a) | Verified Role |
|---|---:|---:|---|---|
| `Fsys_GetMountDrives` | `0x000188a1` | `0x074bd8a1` | 6B `0x21047c12` | Returns mounted drive bitmask in `r0` (`bit 0 = 'A'`, `bit 1 = 'B'`, ...) |
| `Fsys_FindFirst` | `0x00019d1d` | `0x074bed1d` | 6B `0xebef8ecc` | Starts directory walk using caller-provided `2112 B` find buffer |
| `Fsys_FindNext` | `0x00019f09` | `0x074bef09` | 6B `0x44f97f31` | Advances walk in `find_buf`; returns `0x2` at end |
| `Fsys_Open` | `0x0001e411` | `0x074c3411` | 6B `0xff2623dd` | Opens an 8.3-compatible path read-only (`flags = 1`) |
| `Fsys_Read` | `0x00018f1d` | `0x074bdf1d` | 6B `0x99be8b36` | Reads bytes from open handle; returns `>0` bytes, `0` EOF, `<0` error |
| `Fsys_Close` | `0x00018e55` | `0x074bde55` | 8B `0xa0fd0e8c` | Closes handle returned by `Fsys_Open` |
| `Fsys_Stat` | `0x0001ae99` | `0x074bfe99` | 6B `0x536e3b2c` | Fills 32-byte stat struct (`+0x00` u64 size, `+0x1e` attr) |

---

## 2. Verified C Prototypes & Calling Conventions

```c
/* Returns 26-bit mounted drive mask directly in r0: bit 0 = 'A', bit 1 = 'B', ... (0 = none). */
typedef uint32_t (*fsys_get_mount_drives_t)(void);

/* Walk entries matching pattern (e.g. "A:/ZVC/*") with attr_mask = 0x80u.
 * find_buf must be >= 2112 bytes, 8-byte aligned. No FindClose exists or is required.
 * Returns 0 on match, 2 (FSYS_NO_ENTRY) if none, 0x8000xxxx on error. */
typedef uint32_t (*fsys_find_first_t)(const char *pattern, uint32_t attr_mask, uint8_t *find_buf);
typedef uint32_t (*fsys_find_next_t)(uint8_t *find_buf);

/* Open path read-only with flags = 1u (bit 0). Writes handle to *out_handle on success (rc == 0).
 * Returns 0 on success, 0x80000041 on invalid/non-8.3 filename, 0x80000031 if unmounted. */
typedef uint32_t (*fsys_open_t)(const char *path, uint32_t *out_handle, uint32_t flags);

/* Read up to len bytes. Returns >0 bytes read, 0 on EOF, <0 (0x8000xxxx) on error. */
typedef int32_t  (*fsys_read_t)(uint32_t handle, void *buf, int32_t len);

/* Close handle. Returns 0 on success. Always called whenever Fsys_Open succeeded. */
typedef uint32_t (*fsys_close_t)(uint32_t handle);
```

### `find_buf` (`uint8_t fb[2112]`) Verified Offsets (ILCE-7C FW 2.00, Family B)
- `+0x000` (`const char *`): Pointer inside `fb` (`+0x4af` / `1199`) to the entry's **LFN (long filename)** C-string (e.g. `"02_hncs_test.bin"` or `"02_hncs.bin"`).
- `+0x008` (`uint64_t`): Little-endian file size (`size_lo` at `+0x08`, `size_hi` at `+0x0c`).
- `+0x026` (`uint8_t`): FAT attribute byte (`0x10` = directory, `0x20` = archive/file).
- `+0x4a2` (`char[13]`): FAT32 **8.3 short alias** C-string (e.g. `"02_HNC~1.BIN"`, NUL-terminated). Empty on exFAT volumes without 8.3 aliases.

---

## 3. Critical 8.3 Path Contract (`fsys_CreatePathInfo`)

Executing `fsys_CreatePathInfo` directly on ILCE-7C FW 2.00 `libInfraFsys.so` proved:
- `Fsys_Open` validates every path component via `fsys_CreatePathInfo` **strictly enforcing 8.3 filename lengths** (stem `1..8` printable ASCII chars without spaces, optional `.ext` of `1..3` chars; case-insensitive, underscores/hyphens allowed):
  - Accepted (`r0 = 1`): `A:/ZVC/01_DAILY.BIN`, `A:/ZVC/01_daily.bin`, `A:/ZVC/02_hncs.bin`, `A:/ZVC/hncs_v1.bin`, `A:/ZVC/02_HNC~1.BIN`, `A:/ZVC/A-B_1.BIN`
  - Rejected (`r0 = 0`, `Fsys_Open` returns `0x80000041`): `A:/ZVC/hncs_test.bin` (9.3), `A:/ZVC/01_daily14.bin` (10.3), `A:/ZVC/my pack.bin` (contains space)
- **Engineering consequence for `A7CLookTune.mod`**:
  1. On **FAT32** SD cards, if `*(const char **)fb` is not 8.3, `a7c_fsys_ro.h` automatically opens the file using its FAT32 8.3 short alias at `fb + 0x4a2` while still sorting by display name.
  2. On **exFAT** SD cards (64 GB / 128 GB, which store no 8.3 aliases), pack filenames placed in `/ZVC/` **must use 8.3 names** (≤ 8 chars before `.bin`, no spaces), e.g.:
     - `/ZVC/01_daily.bin`
     - `/ZVC/02_hncs.bin`
     - `/ZVC/03_film.bin`
  3. Any non-8.3 `.bin` file on exFAT (without a valid 8.3 alias) is skipped during pack indexing so it cannot silently occupy a `Pack 1..5` slot and fail with `0x80000041`.

---

## 4. Safety & Concurrency Guarantees Verified in Unicorn
- **Zero card writes**: `mcmn_drv_write` / `mcmn_drv_writeandflush` are never invoked.
- **Mutex balance**: Every `pthread_mutex_lock` acquired inside `Fsys_GetMountDrives`, `Fsys_FindFirst`, `Fsys_FindNext`, `Fsys_Open`, `Fsys_Read`, `Fsys_Close` is unlocked before returning (`balance == 0`).
- **No handle leaks**: `Fsys_FindFirst` / `Fsys_FindNext` keep all state inside the caller's `2112 B` buffer; `Fsys_Close` is called unconditionally on every successful `Fsys_Open`.
