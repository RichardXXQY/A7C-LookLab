/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * Read-only SD card /ZVC/ .bin pack enumerator & reader via Sony's libInfraFsys.so.
 *
 * Why libInfraFsys.so instead of raw /dev/mmca1:
 *   On ILCE-7C (UHS-II), Sony's RTOS exclusively owns and power-gates the SD controller
 *   during Live View (mmc_hwip_system_off). Raw Linux block reads on /dev/mmca1 fail
 *   with Buffer I/O error. Calling Sony's read-only Fsys_* APIs inside im.elf safely
 *   wakes the controller through RTOS mutexes, supports FAT32 and exFAT (32-128+ GB),
 *   and never writes a single byte to the card.
 *
 * Verified ABI (ILCE-7C FW 2.00, libInfraFsys.so ref base 0x074a5000, docs/v1_1_infra_fsys_abi.md):
 *   - Fsys_GetMountDrives(): returns 26-bit mounted drive mask in r0 (bit 0='A', bit 1='B', ...)
 *   - Fsys_FindFirst(pattern, 0x80, fb[2112]): returns 0 on match, 2 on end/empty
 *       fb+0x000: const char *name (LFN on ILCE-7C Family B)
 *       fb+0x008: uint64_t size
 *       fb+0x026: uint8_t attr (0x10=dir)
 *       fb+0x4a2: char short_83[13] (FAT32 8.3 alias; empty on exFAT)
 *   - Fsys_FindNext(fb[2112]): returns 0 on next entry, 2 at end
 *   - Fsys_Open(path, &handle, 1): read-only open (enforces 8.3 path components!)
 *   - Fsys_Read(handle, buf, len): returns >0 bytes, 0 EOF, <0 error
 *   - Fsys_Close(handle): returns 0 on success
 */
#ifndef A7C_FSYS_RO_H
#define A7C_FSYS_RO_H

#include "a7c_zvc_abi.h"

#ifndef A7C_FSYS_REF_BASE
#define A7C_FSYS_REF_BASE          0x074a5000u
#endif
#define A7C_FSYS_GET_MOUNT_DRIVES  (A7C_FSYS_REF_BASE + 0x000188a1u)
#define A7C_FSYS_FIND_FIRST        (A7C_FSYS_REF_BASE + 0x00019d1du)
#define A7C_FSYS_FIND_NEXT         (A7C_FSYS_REF_BASE + 0x00019f09u)
#define A7C_FSYS_OPEN              (A7C_FSYS_REF_BASE + 0x0001e411u)
#define A7C_FSYS_READ              (A7C_FSYS_REF_BASE + 0x00018f1du)
#define A7C_FSYS_CLOSE             (A7C_FSYS_REF_BASE + 0x00018e55u)

#define A7C_FSYS_FIND_BUF_SIZE     2112u
#define A7C_FSYS_FIND_ATTR_ALL     0x80u
#define A7C_FSYS_OPEN_RDONLY       1u
#define A7C_FSYS_FB_SHORT83_OFF    0x4a2u
#define A7C_FSYS_MAX_PACKS         16u
#define A7C_FSYS_MAX_WALK_STEPS    256u

typedef uint32_t (*a7c_fsys_get_mount_drives_t)(void);
typedef uint32_t (*a7c_fsys_find_first_t)(const char *pattern, uint32_t attr_mask, uint8_t *fb);
typedef uint32_t (*a7c_fsys_find_next_t)(uint8_t *fb);
typedef uint32_t (*a7c_fsys_open_t)(const char *path, uint32_t *out_handle, uint32_t flags);
typedef int32_t  (*a7c_fsys_read_t)(uint32_t handle, void *buf, int32_t len);
typedef uint32_t (*a7c_fsys_close_t)(uint32_t handle);

/* Compile with +no-movt so each 32-bit Fsys reference address lives in a local Thumb
 * literal pool ($d word inside .text) and is relocated by mlv2 RLC1 at load time. */
#define A7C_FSYS_LOAD_FN(type_, ref_addr_) ((type_)(uintptr_t)(ref_addr_))

typedef struct {
    char sort_name[32];  /* lowercased display name for deterministic alphabetical sort */
    char open_name[16];  /* verified 8.3 filename (direct or FAT32 short alias) */
} A7cFsysPackEntry;

typedef struct {
    uint32_t drive_mask;
    uint32_t pack_count;
    uint32_t open_rc;
    int32_t  bytes_read;
    char     drive_letter;
    char     chosen_open[16];
} A7cFsysDiag;

static inline char a7c_to_lower(char c) {
    return (c >= 'A' && c <= 'Z') ? (char)(c + 32) : c;
}

static inline int a7c_str_cmp_lower(const char *a, const char *b) {
    while (*a && *b) {
        char ca = a7c_to_lower(*a++);
        char cb = a7c_to_lower(*b++);
        if (ca != cb) return (int)(unsigned char)ca - (int)(unsigned char)cb;
    }
    return (int)(unsigned char)a7c_to_lower(*a) - (int)(unsigned char)a7c_to_lower(*b);
}

static inline int a7c_has_bin_ext(const char *name) {
    uint32_t n = 0u;
    while (name[n] && n < 255u) n++;
    if (n < 5u) return 0;
    return name[n - 4u] == '.' &&
           a7c_to_lower(name[n - 3u]) == 'b' &&
           a7c_to_lower(name[n - 2u]) == 'i' &&
           a7c_to_lower(name[n - 1u]) == 'n';
}

/* Matches Sony's fsys_CreatePathInfo 8.3 filename acceptance rules (verified on FW 2.00):
 * stem 1..8 printable ASCII chars (no space, dot, slash, backslash, colon, wildcard),
 * followed by ".bin" / ".BIN". */
static inline int a7c_is_valid_83_bin(const char *name) {
    if (!name || !name[0]) return 0;
    uint32_t stem = 0u;
    while (name[stem] && name[stem] != '.') {
        uint8_t c = (uint8_t)name[stem];
        if (c <= 0x20u || c >= 0x7Fu) return 0;
        if (c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' ||
            c == '"' || c == '<' || c == '>' || c == '|') return 0;
        stem++;
        if (stem > 8u) return 0;
    }
    if (stem == 0u || name[stem] != '.') return 0;
    return a7c_to_lower(name[stem + 1u]) == 'b' &&
           a7c_to_lower(name[stem + 2u]) == 'i' &&
           a7c_to_lower(name[stem + 3u]) == 'n' &&
           name[stem + 4u] == 0;
}

static inline void a7c_copy_lower(char *dst, uint32_t cap, const char *src) {
    uint32_t i = 0u;
    while (src[i] && i + 1u < cap) {
        dst[i] = a7c_to_lower(src[i]);
        i++;
    }
    dst[i] = 0;
}

static inline void a7c_copy_str(char *dst, uint32_t cap, const char *src) {
    uint32_t i = 0u;
    while (src[i] && i + 1u < cap) {
        dst[i] = src[i];
        i++;
    }
    dst[i] = 0;
}

/* Enumerate valid .bin packs in <drive>:/ZVC/ sorted alphabetically into packs[0..count-1].
 * Does not open any file (zero data read). Returns pack count (>= 0) or negative errno (-19 no card). */
static __attribute__((noinline)) int a7c_fsys_list_zvc_packs(uint32_t max_file_size,
                                         uint8_t *find_buf,
                                         A7cFsysPackEntry packs[A7C_FSYS_MAX_PACKS],
                                         A7cFsysDiag *diag) {
    a7c_fsys_get_mount_drives_t fn_drives = A7C_FSYS_LOAD_FN(a7c_fsys_get_mount_drives_t, A7C_FSYS_GET_MOUNT_DRIVES);
    a7c_fsys_find_first_t       fn_first  = A7C_FSYS_LOAD_FN(a7c_fsys_find_first_t, A7C_FSYS_FIND_FIRST);
    a7c_fsys_find_next_t        fn_next   = A7C_FSYS_LOAD_FN(a7c_fsys_find_next_t, A7C_FSYS_FIND_NEXT);

    if (diag) a7c_memset(diag, 0, sizeof(*diag));

    uint32_t mask = fn_drives();
    if (diag) diag->drive_mask = mask;
    if (mask == 0u) return -19; /* -ENODEV: no card mounted */

    uint32_t count = 0u;
    char found_drive = 0;

    for (uint32_t d = 0u; d < 26u; d++) {
        if ((mask & (1u << d)) == 0u) continue;
        char letter = (char)('A' + d);
        char pat[12];
        pat[0] = letter; pat[1] = ':'; pat[2] = '/';
        pat[3] = 'Z'; pat[4] = 'V'; pat[5] = 'C';
        pat[6] = '/'; pat[7] = '*'; pat[8] = 0;

        a7c_memset(find_buf, 0, A7C_FSYS_FIND_BUF_SIZE);
        uint32_t rc = fn_first(pat, A7C_FSYS_FIND_ATTR_ALL, find_buf);
        if (rc != 0u) continue;

        found_drive = letter;
        for (uint32_t step = 0u; step < A7C_FSYS_MAX_WALK_STEPS; step++) {
            const char *name = *(const char * const *)(const void *)find_buf;
            uint32_t sz_lo = a7c_rd32(find_buf + 8u);
            uint32_t sz_hi = a7c_rd32(find_buf + 12u);
            uint8_t attr = find_buf[0x26u];

            if (name && name[0] && name[0] != '.' && name[0] != '_' &&
                (attr & 0x10u) == 0u && sz_hi == 0u &&
                sz_lo >= (ZVC_BUNDLE_HDR + 4u) && sz_lo <= max_file_size &&
                a7c_has_bin_ext(name)) {

                const char *open_nm = 0;
                if (a7c_is_valid_83_bin(name)) {
                    open_nm = name;
                } else {
                    /* FAT32 8.3 short alias stored by libInfraFsys at fb + 0x4a2 */
                    const char *s83 = (const char *)(find_buf + A7C_FSYS_FB_SHORT83_OFF);
                    if (a7c_is_valid_83_bin(s83)) {
                        open_nm = s83;
                    }
                }

                if (open_nm) {
                    char sort_key[32];
                    a7c_copy_lower(sort_key, sizeof(sort_key), name);

                    /* Maintain sorted list of up to A7C_FSYS_MAX_PACKS packs */
                    uint32_t ins = count;
                    while (ins > 0u && a7c_str_cmp_lower(sort_key, packs[ins - 1u].sort_name) < 0) {
                        if (ins < A7C_FSYS_MAX_PACKS) {
                            a7c_memcpy(&packs[ins], &packs[ins - 1u], sizeof(packs[0]));
                        }
                        ins--;
                    }
                    if (ins < A7C_FSYS_MAX_PACKS) {
                        a7c_copy_str(packs[ins].sort_name, sizeof(packs[ins].sort_name), sort_key);
                        a7c_copy_str(packs[ins].open_name, sizeof(packs[ins].open_name), open_nm);
                        if (count < A7C_FSYS_MAX_PACKS) count++;
                    }
                }
            }

            if (fn_next(find_buf) != 0u) break;
        }
        if (count > 0u) break;
    }

    if (diag) {
        diag->drive_letter = found_drive;
        diag->pack_count = count;
    }
    return (int)count;
}

/* Read a specific enumerated pack (pack_idx, 0-based) into out_buf[out_cap]. */
static __attribute__((noinline)) int a7c_fsys_read_zvc_pack(uint32_t pack_idx,
                                         uint8_t *out_buf, uint32_t out_cap,
                                         uint8_t *find_buf,
                                         A7cFsysPackEntry packs[A7C_FSYS_MAX_PACKS],
                                         A7cFsysDiag *diag) {
    a7c_fsys_open_t  fn_open  = A7C_FSYS_LOAD_FN(a7c_fsys_open_t, A7C_FSYS_OPEN);
    a7c_fsys_read_t  fn_read  = A7C_FSYS_LOAD_FN(a7c_fsys_read_t, A7C_FSYS_READ);
    a7c_fsys_close_t fn_close = A7C_FSYS_LOAD_FN(a7c_fsys_close_t, A7C_FSYS_CLOSE);

    int lrc = a7c_fsys_list_zvc_packs(out_cap, find_buf, packs, diag);
    if (lrc < 0) return lrc;
    uint32_t count = (uint32_t)lrc;
    char found_drive = diag ? diag->drive_letter : 'A';
    if (count == 0u || pack_idx >= count || !found_drive) return -2; /* -ENOENT */

    const char *chosen = packs[pack_idx].open_name;
    if (diag) a7c_copy_str(diag->chosen_open, sizeof(diag->chosen_open), chosen);

    char full_path[32];
    full_path[0] = found_drive;
    full_path[1] = ':';
    full_path[2] = '/';
    full_path[3] = 'Z';
    full_path[4] = 'V';
    full_path[5] = 'C';
    full_path[6] = '/';
    a7c_copy_str(full_path + 7u, sizeof(full_path) - 7u, chosen);

    uint32_t handle = 0u;
    uint32_t orc = fn_open(full_path, &handle, A7C_FSYS_OPEN_RDONLY);
    if (diag) diag->open_rc = orc;
    if (orc != 0u) return -5;

    uint32_t got = 0u;
    int read_err = 0;
    while (got < out_cap) {
        int32_t r = fn_read(handle, out_buf + got, (int32_t)(out_cap - got));
        if (r == 0) break;
        if (r < 0) {
            read_err = 1;
            break;
        }
        got += (uint32_t)r;
    }
    fn_close(handle);

    if (read_err || got < (ZVC_BUNDLE_HDR + 4u)) {
        if (diag) diag->bytes_read = -5;
        return -5;
    }
    if (diag) diag->bytes_read = (int32_t)got;
    return (int)got;
}

#endif /* A7C_FSYS_RO_H */
