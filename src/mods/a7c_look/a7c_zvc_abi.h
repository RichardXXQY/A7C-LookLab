/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * Shared zero-libc ABI for zvc_fl4.ko control plane, ZVLOOK01 parsing,
 * and atomic persistent look state (/setting/a7c_enhance/state.bin).
 */
#ifndef A7C_ZVC_ABI_H
#define A7C_ZVC_ABI_H

#include <stdint.h>

/* ---- Paths (configurable for offline Unicorn harness) ---- */
#ifndef A7C_STATE_DIR
#define A7C_STATE_DIR       "/setting/a7c_enhance"
#endif
#ifndef A7C_RAM_STATE_PATH
#define A7C_RAM_STATE_PATH  "/tmp_bt/a7c_state.bin"
#endif
#ifndef A7C_RAM_STATE_TMP
#define A7C_RAM_STATE_TMP   "/tmp_bt/a7c_state.tmp"
#endif
#ifndef A7C_RAM_LOOKS_PATH
#define A7C_RAM_LOOKS_PATH  "/tmp_bt/a7c_looks.bin"
#endif
#ifndef A7C_RAM_LOOKS_TMP
#define A7C_RAM_LOOKS_TMP   "/tmp_bt/a7c_looks.tmp"
#endif
#ifndef A7C_STATE_PATH
#define A7C_STATE_PATH      A7C_STATE_DIR "/state.bin"
#endif
#ifndef A7C_STATE_TMP_PATH
#define A7C_STATE_TMP_PATH  A7C_STATE_DIR "/state.tmp"
#endif
#ifndef A7C_LOOKS_PATH
#define A7C_LOOKS_PATH      A7C_STATE_DIR "/looks.bin"
#endif
#ifndef A7C_DISABLE_PATH
#define A7C_DISABLE_PATH    A7C_STATE_DIR "/disable"
#endif
#ifndef A7C_GUARD_PATH
#define A7C_GUARD_PATH      A7C_STATE_DIR "/boot.guard"
#endif
#ifndef A7C_SD_DEV_PART
#define A7C_SD_DEV_PART     "/dev/mmca1"
#endif
#ifndef A7C_SD_DEV_RAW
#define A7C_SD_DEV_RAW      "/dev/mmca"
#endif

/* ---- ARM EABI raw syscalls (freestanding safe for both SMOD v2 and static tools) ---- */
static inline long a7c_sc0(long n) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = 0;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}
static inline long a7c_sc1(long n, long a) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}
static inline long a7c_sc2(long n, long a, long b) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1) : "memory", "cc");
    return r0;
}
static inline long a7c_sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory", "cc");
    return r0;
}
static inline long a7c_sc5(long n, long a, long b, long c, long d, long e) {
    register long r7 __asm__("r7") = n;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d;
    register long r4 __asm__("r4") = e;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4) : "memory", "cc");
    return r0;
}

#define A7C_NR_READ         3L
#define A7C_NR_WRITE        4L
#define A7C_NR_OPEN         5L
#define A7C_NR_CLOSE        6L
#define A7C_NR_UNLINK       10L
#define A7C_NR_ACCESS       33L
#define A7C_NR_RENAME       38L
#define A7C_NR_MKDIR        39L
#define A7C_NR_INIT_MODULE  128L
#define A7C_NR_LLSEEK       140L

#define A7C_O_RDONLY        0L
#define A7C_O_WRONLY        1L
#define A7C_O_CREAT         0100L
#define A7C_O_EXCL          0200L
#define A7C_O_TRUNC         01000L
#define A7C_O_NONBLOCK      04000L
#define A7C_O_LARGEFILE     0400000L /* ARM Linux 3.0.27: required for >= 2 GiB SD block devices */

/* ---- zvc_fl4.ko pseudo-FD control plane ---- */
#define ZVC_FD_SEL              0x7E57u
#define ZVC_FD_MASK             0x7E58u
#define ZVC_FD_STAT             0x7E59u
#define ZVC_FD_LOAD             0x7E5Cu
#define ZVC_FD_APPLY            0x7E5Du
#define ZVC_FD_CATALOG          0x7E5Eu

#define ZVC_CATALOG_COMMIT      0x100u
#define ZVC_CATALOG_ABORT       0x101u
#define ZVC_CATALOG_MATCH       0x102u
#define ZVC_CATALOG_EMPTY       0x103u
#define ZVC_CATALOG_HOT_BEGIN   0x200u
#define ZVC_CATALOG_HOT_SELECT  0x240u
#define ZVC_CATALOG_HOT_COMMIT  0x260u
#define ZVC_CATALOG_HOT_ABORT   0x261u

#define ZVC_MAX_SLOTS           18u
#define ZVC_BUNDLE_HDR          20u
#define ZVC_REC_V1              2156u
#define ZVC_REC_V2              2204u
#define ZVC_BUNDLE_MAX          (ZVC_BUNDLE_HDR + ZVC_MAX_SLOTS * ZVC_REC_V2 + 4u)

typedef struct {
    uint32_t slot_idx;
    uint32_t grid_enabled;
    int16_t  matrix[9];
    int16_t  coef[8];
    uint16_t pad0;
    uint32_t gamma96[96];
    uint32_t grid1620[405];
} A7cLookSlotPacket;

_Static_assert(sizeof(A7cLookSlotPacket) == 2048u, "A7cLookSlotPacket must be 2048 B");

typedef struct {
    int8_t  contrast;    /* -9..+9 */
    int8_t  saturation;  /* -9..+9 */
    int8_t  highlights;  /* -9..+9 */
    int8_t  shadows;     /* -9..+9 */
    uint8_t fade;        /* 0..9 */
    uint8_t strength10;  /* 1..10 */
} A7cLookAdjust;

/* ---- Persistent state file (/setting/a7c_enhance/state.bin) ---- */
#define A7C_STATE_MAGIC     0x53433741u /* "A7CS" */
#define A7C_STATE_VERSION   1u

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint8_t  active_slot;    /* 0 = OFF, 1..18 = active look slot */
    uint8_t  enabled;        /* 0 = OFF, 1 = ON */
    int8_t   contrast;
    int8_t   saturation;
    int8_t   highlights;
    int8_t   shadows;
    uint8_t  fade;
    uint8_t  strength10;
    uint32_t bundle_crc32;   /* CRC32 of active ZVLOOK01 bundle */
    uint32_t catalog_count;  /* slot count in active bundle */
    uint32_t reserved;
    uint32_t state_crc32;    /* CRC32 of bytes [0..27] */
} A7cEnhanceState;

_Static_assert(sizeof(A7cEnhanceState) == 32u, "A7cEnhanceState must be 32 B");

/* ---- Freestanding utility helpers ---- */
static inline void a7c_memcpy(void *dst, const void *src, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    const uint8_t *s = (const uint8_t *)src;
    for (uint32_t i = 0; i < n; i++) d[i] = s[i];
}

static inline void a7c_memset(void *dst, uint8_t val, uint32_t n) {
    uint8_t *d = (uint8_t *)dst;
    for (uint32_t i = 0; i < n; i++) d[i] = val;
}

static inline uint16_t a7c_rd16(const uint8_t *p) {
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static inline uint32_t a7c_rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline uint32_t a7c_crc32(const uint8_t *buf, uint32_t len) {
    uint32_t c = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < len; i++) {
        c ^= buf[i];
        for (int b = 0; b < 8; b++) {
            uint32_t mask = (uint32_t)-(int32_t)(c & 1u);
            c = (c >> 1) ^ (0xEDB88320u & mask);
        }
    }
    return ~c;
}

static inline A7cLookAdjust a7c_default_adjust(void) {
    A7cLookAdjust a = {0, 0, 0, 0, 0, 10};
    return a;
}

static inline int a7c_adjust_valid(A7cLookAdjust a) {
    return a.contrast >= -9 && a.contrast <= 9 &&
           a.saturation >= -9 && a.saturation <= 9 &&
           a.highlights >= -9 && a.highlights <= 9 &&
           a.shadows >= -9 && a.shadows <= 9 &&
           a.fade <= 9 && a.strength10 >= 1 && a.strength10 <= 10;
}

static inline uint32_t a7c_pack_adjust(A7cLookAdjust a) {
    if (!a7c_adjust_valid(a)) a = a7c_default_adjust();
    return (uint32_t)(a.contrast + 9) |
           ((uint32_t)(a.saturation + 9) << 5) |
           ((uint32_t)(a.highlights + 9) << 10) |
           ((uint32_t)(a.shadows + 9) << 15) |
           ((uint32_t)a.fade << 20) |
           ((uint32_t)a.strength10 << 24);
}

static inline long a7c_zvc_apply(uint32_t slot, A7cLookAdjust adj) {
    uint32_t packed = a7c_pack_adjust(adj);
    return a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_APPLY, (long)(uintptr_t)packed, (long)slot);
}

static inline long a7c_zvc_stat(void) {
    return a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_STAT, 0L, 0L);
}

/* ---- Persistent state load / atomic save ---- */
static inline void a7c_state_init_default(A7cEnhanceState *st) {
    a7c_memset(st, 0, sizeof(*st));
    st->magic = A7C_STATE_MAGIC;
    st->version = A7C_STATE_VERSION;
    st->active_slot = 0u;
    st->enabled = 0u;
    st->strength10 = 10u;
    st->state_crc32 = a7c_crc32((const uint8_t *)st, sizeof(*st) - 4u);
}

static inline int a7c_state_validate(const A7cEnhanceState *st) {
    if (st->magic != A7C_STATE_MAGIC || st->version != A7C_STATE_VERSION) return 0;
    if (st->active_slot > ZVC_MAX_SLOTS || st->enabled > 1u) return 0;
    A7cLookAdjust a = {st->contrast, st->saturation, st->highlights,
                       st->shadows, st->fade, st->strength10};
    if (!a7c_adjust_valid(a)) return 0;
    uint32_t want = a7c_crc32((const uint8_t *)st, sizeof(*st) - 4u);
    return want == st->state_crc32;
}

static inline int a7c_state_load(const char *path, A7cEnhanceState *out) {
    long fd = a7c_sc3(A7C_NR_OPEN, (long)path, A7C_O_RDONLY, 0);
    if (fd < 0) {
        a7c_state_init_default(out);
        return 0;
    }
    uint8_t buf[sizeof(A7cEnhanceState)];
    uint32_t got = 0;
    while (got < sizeof(buf)) {
        long n = a7c_sc3(A7C_NR_READ, fd, (long)(buf + got), (long)(sizeof(buf) - got));
        if (n == -4) continue;
        if (n <= 0) break;
        got += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    if (got != sizeof(buf)) {
        a7c_state_init_default(out);
        return 0;
    }
    a7c_memcpy(out, buf, sizeof(buf));
    if (!a7c_state_validate(out)) {
        a7c_state_init_default(out);
        return 0;
    }
    return 1;
}

static inline int a7c_state_save(const char *tmp_path, const char *final_path, A7cEnhanceState *st) {
    st->magic = A7C_STATE_MAGIC;
    st->version = A7C_STATE_VERSION;
    st->state_crc32 = a7c_crc32((const uint8_t *)st, sizeof(*st) - 4u);
    long fd = a7c_sc3(A7C_NR_OPEN, (long)tmp_path, A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return -1;
    const uint8_t *p = (const uint8_t *)st;
    uint32_t sent = 0;
    while (sent < sizeof(*st)) {
        long n = a7c_sc3(A7C_NR_WRITE, fd, (long)(p + sent), (long)(sizeof(*st) - sent));
        if (n == -4) continue;
        if (n <= 0) {
            a7c_sc1(A7C_NR_CLOSE, fd);
            a7c_sc1(A7C_NR_UNLINK, (long)tmp_path);
            return -2;
        }
        sent += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    if (a7c_sc2(A7C_NR_RENAME, (long)tmp_path, (long)final_path) < 0) {
        a7c_sc1(A7C_NR_UNLINK, (long)tmp_path);
        return -3;
    }
    return 0;
}

/* ---- ZVLOOK01 v1/v2 bundle validation & zvc_fl4.ko upload ---- */
static inline int a7c_bundle_validate(const uint8_t *data, uint32_t size,
                                      uint32_t *out_count, uint32_t *out_stride,
                                      uint32_t *out_digest) {
    if (size < ZVC_BUNDLE_HDR + 4u || size > ZVC_BUNDLE_MAX) return -22;
    const char magic[8] = {'Z','V','L','O','O','K','0','1'};
    for (int i = 0; i < 8; i++) {
        if (data[i] != (uint8_t)magic[i]) return -22;
    }
    uint32_t ver = a7c_rd32(data + 8);
    uint32_t count = a7c_rd32(data + 12);
    uint32_t stride = a7c_rd32(data + 16);
    if (count == 0u || count > ZVC_MAX_SLOTS) return -22;
    if (!((ver == 1u && stride == ZVC_REC_V1) || (ver == 2u && stride == ZVC_REC_V2))) return -22;
    if (size != ZVC_BUNDLE_HDR + count * stride + 4u) return -22;

    uint32_t file_crc = a7c_rd32(data + size - 4u);
    if (a7c_crc32(data, size - 4u) != file_crc) return -74; /* EBADMSG */

    for (uint32_t i = 0; i < count; i++) {
        const uint8_t *e = data + ZVC_BUNDLE_HDR + i * stride;
        uint32_t rcrc = a7c_rd32(e + stride - 4u);
        if (a7c_crc32(e, stride - 4u) != rcrc) return -74;
        /* Basic sanity checks on matrix & monotonic gamma96 */
        for (uint32_t m = 0; m < 9u; m++) {
            int16_t mv = (int16_t)a7c_rd16(e + 112u + m * 2u);
            if (mv < -4096 || mv > 4096) return -22;
        }
        uint32_t prev_g = 0u;
        for (uint32_t g = 0; g < 96u; g++) {
            uint32_t gv = a7c_rd32(e + 148u + g * 4u);
            if (gv > 1023u || gv < prev_g) return -22;
            prev_g = gv;
        }
    }
    if (out_count) *out_count = count;
    if (out_stride) *out_stride = stride;
    if (out_digest) *out_digest = file_crc;
    return 0;
}

static inline int a7c_has_persistent_dir(void) {
    return a7c_sc2(A7C_NR_ACCESS, (long)A7C_STATE_DIR, 0L) == 0;
}

static inline const char *a7c_active_state_path(void) {
    return a7c_has_persistent_dir() ? A7C_STATE_PATH : A7C_RAM_STATE_PATH;
}

static inline const char *a7c_active_state_tmp(void) {
    return a7c_has_persistent_dir() ? A7C_STATE_TMP_PATH : A7C_RAM_STATE_TMP;
}

static inline const char *a7c_active_looks_path(void) {
    return a7c_has_persistent_dir() ? A7C_LOOKS_PATH : A7C_RAM_LOOKS_PATH;
}

static inline const char *a7c_active_looks_tmp(void) {
    return a7c_has_persistent_dir() ? (A7C_STATE_DIR "/looks.tmp") : A7C_RAM_LOOKS_TMP;
}

static inline void a7c_bundle_decode_slot(const uint8_t *rec, uint32_t stride,
                                          uint32_t slot_idx, A7cLookSlotPacket *pkt) {
    a7c_memset(pkt, 0, sizeof(*pkt));
    pkt->slot_idx = slot_idx;
    pkt->grid_enabled = a7c_rd32(rec + 100u) & 1u;
    a7c_memcpy(pkt->matrix, rec + 112u, sizeof(pkt->matrix));
    a7c_memcpy(pkt->coef, rec + 132u, sizeof(pkt->coef));
    if (stride == ZVC_REC_V2) {
        int all_zero = 1;
        for (int i = 0; i < 8; i++) {
            if (pkt->coef[i] != 0) { all_zero = 0; break; }
        }
        if (all_zero) {
            int gsum = 0;
            int raw_g[4];
            for (int i = 0; i < 4; i++) {
                int v = (int)(int16_t)a7c_rd16(rec + 2152u + (uint32_t)i * 2u) - 32;
                if (v < -256) v = -256;
                if (v > 255) v = 255;
                pkt->coef[i] = (int16_t)v;
            }
            for (int i = 0; i < 4; i++) {
                int v = (int)(int16_t)a7c_rd16(rec + 2152u + (uint32_t)(i + 4) * 2u) + 128;
                if (v < 0) v = 0;
                if (v > 255) v = 255;
                raw_g[i] = v;
                gsum += v;
            }
            /* Compensate ZV-E10 (~0.67x) -> ILCE-7C chroma response (0 stays exact B&W, Q7 scale). */
            int q7 = (gsum > 0 && gsum < 360) ? 189 : (gsum >= 360 ? 154 : 128);
            for (int i = 0; i < 4; i++) {
                int v = (raw_g[i] * q7 + 64) >> 7;
                if (v > 235) v = 235;
                pkt->coef[i + 4] = (int16_t)v;
            }
        }
    }
    pkt->pad0 = 0u;
    a7c_memcpy(pkt->gamma96, rec + 148u, sizeof(pkt->gamma96));
    a7c_memcpy(pkt->grid1620, rec + 532u, sizeof(pkt->grid1620));
}

static inline int a7c_zvc_upload_bundle(const uint8_t *data, uint32_t size,
                                        int hot_swap, uint32_t old_digest,
                                        uint32_t active_slot, A7cLookAdjust adj,
                                        uint32_t *out_count, uint32_t *out_digest) {
    uint32_t count = 0, stride = 0, digest = 0;
    int rc = a7c_bundle_validate(data, size, &count, &stride, &digest);
    if (rc < 0) return rc;

    if (out_count) *out_count = count;
    if (out_digest) *out_digest = digest;

    /* If kernel already holds this exact bundle digest, avoid redundant upload. */
    if (a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG, (long)(uintptr_t)digest,
                (long)ZVC_CATALOG_MATCH) == 0) {
        return 0;
    }

    long begin_rc;
    if (hot_swap) {
        begin_rc = a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG,
                           (long)(uintptr_t)old_digest,
                           (long)(ZVC_CATALOG_HOT_BEGIN + count));
    } else {
        begin_rc = a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG, 0L, (long)count);
    }
    if (begin_rc < 0) return (int)begin_rc;

    A7cLookSlotPacket pkt;
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t *rec = data + ZVC_BUNDLE_HDR + i * stride;
        a7c_bundle_decode_slot(rec, stride, i, &pkt);
        long lrc = a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_LOAD,
                           (long)&pkt, (long)sizeof(pkt));
        if (lrc < 0) {
            a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG, 0L,
                    (long)(hot_swap ? ZVC_CATALOG_HOT_ABORT : ZVC_CATALOG_ABORT));
            return (int)lrc;
        }
    }

    if (hot_swap) {
        if (active_slot > count) active_slot = 0u;
        uint32_t packed = a7c_pack_adjust(adj);
        long sel_rc = a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG,
                              (long)(uintptr_t)packed,
                              (long)(ZVC_CATALOG_HOT_SELECT + active_slot));
        if (sel_rc < 0) {
            a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG, 0L, (long)ZVC_CATALOG_HOT_ABORT);
            return (int)sel_rc;
        }
        long com_rc = a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG,
                              (long)(uintptr_t)digest, (long)ZVC_CATALOG_HOT_COMMIT);
        if (com_rc < 0) {
            a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG, 0L, (long)ZVC_CATALOG_HOT_ABORT);
            return (int)com_rc;
        }
        return 0;
    }

    long com_rc = a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG,
                          (long)(uintptr_t)digest, (long)ZVC_CATALOG_COMMIT);
    if (com_rc < 0) {
        a7c_sc3(A7C_NR_WRITE, (long)ZVC_FD_CATALOG, 0L, (long)ZVC_CATALOG_ABORT);
        return (int)com_rc;
    }
    return 0;
}

#endif /* A7C_ZVC_ABI_H */
