/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * Shared zero-libc helpers to extract real look names from a ZVLOOK01 bundle
 * and atomically rewrite any SMOD v2 radio-submenu mod's SMNU trailer (supporting
 * optional RLC1 relocation table before SMNU, 1..3 chunks = 2..15 radio items).
 *
 * Used by:
 *   - a7c_bootd_arm    : stages /tmp_bt/mods/A7CLookPick.mod with active look names & slot
 *   - A7CLookPack.mod  : updates /tmp_bt/mods/A7CLookPick.mod (real look names) and
 *                        /tmp_bt/mods/A7CLookPack.mod (real SD /ZVC/ pack names)
 */
#ifndef A7C_PICK_SYNC_H
#define A7C_PICK_SYNC_H

#include "a7c_zvc_abi.h"

#define A7C_PICK_SRC_FLASH  A7C_STATE_DIR "/A7CLookPick.mod"
#define A7C_PICK_DST_RAM    "/tmp_bt/mods/A7CLookPick.mod"
#define A7C_PICK_TMP_RAM    "/tmp_bt/mods/A7CLookPick.tmp"

#define A7C_PACK_SRC_FLASH  A7C_STATE_DIR "/A7CLookPack.mod"
#define A7C_PACK_DST_RAM    "/tmp_bt/mods/A7CLookPack.mod"
#define A7C_PACK_TMP_RAM    "/tmp_bt/mods/A7CLookPack.tmp"

#define A7C_MLV2_RELOAD_REQ "/tmp_bt/mlv2/reload"

static inline uint32_t a7c_fnv1a_32(const uint8_t *buf, uint32_t len) {
    uint32_t h = 0x811C9DC5u;
    for (uint32_t i = 0; i < len; i++) {
        h ^= buf[i];
        h *= 0x01000193u;
    }
    return h;
}

static inline void a7c_wr32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static inline uint32_t a7c_extract_bundle_look_names(const uint8_t *data, uint32_t size,
                                                     char out_names[14][18]) {
    uint32_t count = 0u, stride = 0u;
    if (a7c_bundle_validate(data, size, &count, &stride, 0) != 0) return 0u;
    if (count > 14u) count = 14u;
    for (uint32_t i = 0u; i < count; i++) {
        const uint8_t *rec = data + ZVC_BUNDLE_HDR + i * stride;
        const uint8_t *nm = rec + 32u; /* UTF-8/ASCII display name (64 B) */
        const uint8_t *lid = rec + 0u; /* ASCII look_id fallback (32 B) */
        const uint8_t *src = nm[0] ? nm : lid;
        uint32_t max_src = nm[0] ? 64u : 32u;
        uint32_t k = 0u;
        for (; k < 17u && k < max_src && src[k] != 0u; k++) {
            uint8_t ch = src[k];
            out_names[i][k] = (ch >= 0x20u && ch < 0x7Fu) ? (char)ch : '?';
        }
        out_names[i][k] = 0;
        if (k == 0u) {
            out_names[i][0] = 'L';
            out_names[i][1] = 'o';
            out_names[i][2] = 'o';
            out_names[i][3] = 'k';
            out_names[i][4] = ' ';
            out_names[i][5] = (char)('0' + ((i + 1u) >= 10u ? 1u : 0u));
            out_names[i][6] = (char)('0' + ((i + 1u) >= 10u ? (i + 1u - 10u) : (i + 1u)));
            out_names[i][7] = 0;
        }
    }
    return count;
}

/* Locate the SMNU trailer offset in an SMOD v2 buffer (handling optional RLC1 table).
 * Returns 1 and writes *out_smnu_off / *out_smnu_fnv on success, else 0. */
static inline int a7c_find_smod_smnu(const uint8_t *buf, uint32_t ulen,
                                     uint32_t *out_smnu_off, uint32_t *out_smnu_fnv) {
    if (ulen < 68u + 16u) return 0;
    if (a7c_rd32(buf + 0u) != 0x444F4D53u || a7c_rd32(buf + 4u) != 2u) return 0;
    uint32_t flags = a7c_rd32(buf + 8u);
    uint32_t code_sz = a7c_rd32(buf + 44u);
    uint32_t hook_cnt = a7c_rd32(buf + 64u);
    uint32_t off = 68u + hook_cnt * 40u + code_sz;
    if (flags & 4u) { /* SMOD_V2_FLAG_RELOC ("RLC1") */
        if (off + 12u > ulen || a7c_rd32(buf + off) != 0x31434C52u) return 0;
        uint32_t nlib = a7c_rd16(buf + off + 4u);
        uint32_t nrel = a7c_rd16(buf + off + 6u);
        off += 8u + nlib * 32u + nrel * 4u + 4u;
    }
    if ((flags & 32u) == 0u || off + 16u > ulen) return 0;
    if (a7c_rd32(buf + off) != 0x554E4D53u) return 0; /* "SMNU" */
    uint8_t item_cnt = buf[off + 4u];
    uint16_t smnu_flags = a7c_rd16(buf + off + 6u);
    uint32_t body_len = 12u + (uint32_t)item_cnt * 136u;
    if ((smnu_flags & 1u) == 0u || item_cnt == 0u || off + body_len + 4u > ulen) return 0;
    if (out_smnu_off) *out_smnu_off = off;
    if (out_smnu_fnv) *out_smnu_fnv = a7c_rd32(buf + off + body_len);
    return 1;
}

/* Read existing dst_path's SMNU FNV-1a checksum (0 if missing/invalid). */
static inline uint32_t a7c_read_existing_smnu_fnv(const char *path, uint8_t *work_buf, uint32_t work_cap) {
    long fd = a7c_sc3(A7C_NR_OPEN, (long)path, A7C_O_RDONLY, 0);
    if (fd < 0) return 0u;
    uint32_t ulen = 0u;
    while (ulen < work_cap) {
        long n = a7c_sc3(A7C_NR_READ, fd, (long)(work_buf + ulen), (long)(work_cap - ulen));
        if (n == -4) continue;
        if (n <= 0) break;
        ulen += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    uint32_t fnv = 0u;
    return a7c_find_smod_smnu(work_buf, ulen, 0, &fnv) ? fnv : 0u;
}

/* General SMOD v2 radio-submenu synchronizer:
 *   - Reads template from src_path into work_buf[work_cap]
 *   - Rewrites SMNU with radio_labels[0..radio_count-1] (2..15 items -> 1..3 chunks)
 *   - Sets default_val = active_val and optional SMOD_V2_FLAG_AUTO_ON
 *   - If out_changed != 0, skips writing when existing dst_path already has the exact same SMNU FNV-1a
 *     (critical for idempotent self-reload of A7CLookPack.mod with zero reload loop!).
 */
static inline int a7c_sync_radio_mod(const char *src_path, const char *tmp_path,
                                     const char *dst_path,
                                     const char radio_labels[15][18], uint32_t radio_count,
                                     uint8_t active_val, int set_auto_on,
                                     int skip_if_unchanged, int *out_changed,
                                     uint8_t *work_buf, uint32_t work_cap) {
    if (out_changed) *out_changed = 0;

    uint32_t prev_fnv = 0u;
    if (skip_if_unchanged && dst_path) {
        prev_fnv = a7c_read_existing_smnu_fnv(dst_path, work_buf, work_cap);
    }

    long fd = a7c_sc3(A7C_NR_OPEN, (long)src_path, A7C_O_RDONLY, 0);
    if (fd < 0) return -2;
    uint32_t ulen = 0u;
    while (ulen < work_cap) {
        long n = a7c_sc3(A7C_NR_READ, fd, (long)(work_buf + ulen), (long)(work_cap - ulen));
        if (n == -4) continue;
        if (n <= 0) break;
        ulen += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);

    uint32_t smnu_off = 0u;
    uint32_t new_fnv = 0u;
    if (a7c_find_smod_smnu(work_buf, ulen, &smnu_off, &new_fnv)) {
        uint32_t flags = a7c_rd32(work_buf + 8u);
        uint8_t item_cnt = work_buf[smnu_off + 4u];
        uint32_t body_len = 12u + (uint32_t)item_cnt * 136u;
        uint32_t total_radio = 0u;
        int patched = 0;

        if (radio_count >= 2u) {
            if (radio_count > 15u) radio_count = 15u;
            uint32_t new_chunks = (radio_count <= 6u) ? 1u : (radio_count <= 12u ? 2u : 3u);
            uint32_t new_body_len = 12u + new_chunks * 136u;
            if (smnu_off + new_body_len + 4u <= work_cap) {
                for (uint32_t ci = 0u; ci < new_chunks; ci++) {
                    uint32_t c_start = ci * 6u;
                    uint32_t rem = radio_count - c_start;
                    uint32_t c_opts = rem > 6u ? 6u : rem;
                    uint8_t *it = work_buf + smnu_off + 12u + ci * 136u;
                    a7c_memset(it, 0, 136u);
                    it[0] = (uint8_t)c_opts;
                    it[1] = 0u;
                    it[4] = 'L'; it[5] = 'i'; it[6] = 's'; it[7] = 't';
                    it[8] = ' '; it[9] = (char)('1' + ci);
                    for (uint32_t oi = 0u; oi < c_opts; oi++) {
                        const char *lbl = radio_labels[c_start + oi];
                        uint8_t *dst_opt = it + 28u + oi * 18u;
                        for (uint32_t k = 0u; k < 17u && lbl[k]; k++) dst_opt[k] = (uint8_t)lbl[k];
                    }
                }
                work_buf[smnu_off + 4u] = (uint8_t)new_chunks;
                body_len = new_body_len;
                ulen = smnu_off + body_len + 4u;
                total_radio = radio_count;
                patched = 1;
            }
        }

        if (!patched) {
            for (uint32_t i = 0u; i < item_cnt; i++) {
                const uint8_t *it = work_buf + smnu_off + 12u + i * 136u;
                if (it[2] == 0u) total_radio += it[0];
            }
        }
        if (active_val > 0u && active_val < total_radio) {
            if (set_auto_on) {
                a7c_wr32(work_buf + 8u, flags | 8u); /* SMOD_V2_FLAG_AUTO_ON */
            } else {
                a7c_wr32(work_buf + 8u, flags & ~8u);
            }
            work_buf[smnu_off + 12u + 1u] = active_val;
            patched = 1;
        } else if (!set_auto_on && (flags & 8u)) {
            a7c_wr32(work_buf + 8u, flags & ~8u);
            work_buf[smnu_off + 12u + 1u] = 0u;
            patched = 1;
        }
        if (patched) {
            new_fnv = a7c_fnv1a_32(work_buf + smnu_off, body_len);
            a7c_wr32(work_buf + smnu_off + body_len, new_fnv);
        }
    }

    if (skip_if_unchanged && prev_fnv != 0u && new_fnv == prev_fnv) {
        if (out_changed) *out_changed = 0;
        return 0;
    }

    const char *wpath = tmp_path ? tmp_path : dst_path;
    long wfd = a7c_sc3(A7C_NR_OPEN, (long)wpath,
                       A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (wfd < 0) return -5;
    uint32_t sent = 0u;
    while (sent < ulen) {
        long n = a7c_sc3(A7C_NR_WRITE, wfd, (long)(work_buf + sent), (long)(ulen - sent));
        if (n == -4) continue;
        if (n <= 0) {
            a7c_sc1(A7C_NR_CLOSE, wfd);
            if (tmp_path) a7c_sc1(A7C_NR_UNLINK, (long)tmp_path);
            return -5;
        }
        sent += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, wfd);
    if (tmp_path) {
        if (a7c_sc2(A7C_NR_RENAME, (long)tmp_path, (long)dst_path) < 0) {
            a7c_sc1(A7C_NR_UNLINK, (long)tmp_path);
            return -5;
        }
    }
    if (out_changed) *out_changed = 1;
    return 0;
}

/* Convenience wrapper for A7CLookPick.mod ("Original (OFF)" + 1..14 real look names). */
static inline int a7c_sync_look_pick_mod(const char *src_path, const char *tmp_path,
                                         const char *dst_path,
                                         const char names[14][18], uint32_t name_count,
                                         uint8_t active_slot, int set_auto_on,
                                         uint8_t *work_buf, uint32_t work_cap) {
    char labels[15][18];
    uint32_t total = 0u;
    if (name_count > 0u) {
        if (name_count > 14u) name_count = 14u;
        a7c_memset(labels, 0, sizeof(labels));
        labels[0][0] = 'O'; labels[0][1] = 'r'; labels[0][2] = 'i'; labels[0][3] = 'g';
        labels[0][4] = 'i'; labels[0][5] = 'n'; labels[0][6] = 'a'; labels[0][7] = 'l';
        labels[0][8] = ' '; labels[0][9] = '('; labels[0][10] = 'O'; labels[0][11] = 'F';
        labels[0][12] = 'F'; labels[0][13] = ')'; labels[0][14] = 0;
        for (uint32_t i = 0u; i < name_count; i++) {
            for (uint32_t k = 0u; k < 17u && names[i][k]; k++) labels[1u + i][k] = names[i][k];
        }
        total = 1u + name_count;
    }
    return a7c_sync_radio_mod(src_path, tmp_path, dst_path,
                              labels, total, active_slot, set_auto_on,
                              0 /* always write */, 0, work_buf, work_cap);
}

static inline void a7c_request_mlv2_reload_pick(void) {
    long fd = a7c_sc3(A7C_NR_OPEN, (long)A7C_MLV2_RELOAD_REQ,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return;
    char req[16];
    req[0] = 'A'; req[1] = '7'; req[2] = 'C'; req[3] = 'L';
    req[4] = 'o'; req[5] = 'o'; req[6] = 'k'; req[7] = 'P';
    req[8] = 'i'; req[9] = 'c'; req[10] = 'k'; req[11] = '.';
    req[12] = 'm'; req[13] = 'o'; req[14] = 'd'; req[15] = '\n';
    a7c_sc3(A7C_NR_WRITE, fd, (long)req, 16L);
    a7c_sc1(A7C_NR_CLOSE, fd);
}

static inline void a7c_request_mlv2_reload_pack(void) {
    long fd = a7c_sc3(A7C_NR_OPEN, (long)A7C_MLV2_RELOAD_REQ,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return;
    char req[16];
    req[0] = 'A'; req[1] = '7'; req[2] = 'C'; req[3] = 'L';
    req[4] = 'o'; req[5] = 'o'; req[6] = 'k'; req[7] = 'P';
    req[8] = 'a'; req[9] = 'c'; req[10] = 'k'; req[11] = '.';
    req[12] = 'm'; req[13] = 'o'; req[14] = 'd'; req[15] = '\n';
    a7c_sc3(A7C_NR_WRITE, fd, (long)req, 16L);
    a7c_sc1(A7C_NR_CLOSE, fd);
}

#endif /* A7C_PICK_SYNC_H */
