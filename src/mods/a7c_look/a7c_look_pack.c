/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * A7CLookPack.mod (SMOD v2 radio-list SD /ZVC/ multi-pack switcher via libInfraFsys.so).
 *
 * Radio menu items (up to 15 choices = 16 rows including "< Back"):
 *   0      : Keep Current    (turns mod OFF without changing active look/pack)
 *   1      : Scan /ZVC List  (read-only SD scan -> refreshes pack names live, 0 flash writes)
 *   2..14  : Pack 01..13     (up to 13 packs x 14 looks = 182 looks; hot-swaps zvc_fl4.ko,
 *                             atomically caches looks.bin, refreshes A7CLookPick.mod names)
 *
 * BSS layout (__smod_bss, size = 49152 B = 48 KiB):
 *   [0]           : sub_vals[0] written by mlv2 core (0=Keep, 1=Scan, 2..14=Pack 01..13)
 *   [16..44047]   : 44 KiB scratch buffer (ZVLOOK01 bundle / SMNU rewrite)
 *   [44048..46159]: 2,112 B 8-byte-aligned Fsys_FindFirst/FindNext buffer
 *   [46160..46927]: 16-entry sorted SD /ZVC/ .bin pack table (768 B)
 */
#include "a7c_fsys_ro.h"
#include "a7c_pick_sync.h"

extern volatile uint8_t __smod_bss[] __attribute__((visibility("hidden")));

#define PACK_SCRATCH_OFF   16u
#define PACK_SCRATCH_CAP   44032u
#define PACK_FINDBUF_OFF   44048u
#define PACK_TABLE_OFF     46160u
#define PACK_MAX_SLOTS     13u
#define A7C_FSYS_LOG_PATH  "/tmp_bt/a7c_fsys.log"

static uint32_t fmt_hex(char *dst, uint32_t v) {
    for (int i = 7; i >= 0; i--) {
        uint32_t nib = (v >> (uint32_t)(i * 4)) & 0xFu;
        *dst++ = (char)(nib < 10u ? ('0' + nib) : ('a' + (nib - 10u)));
    }
    return 8u;
}

static void write_pack_diag(char mode, uint32_t idx, const A7cFsysDiag *d,
                            int urc, uint32_t new_cnt, int sync_rc) {
    char buf[128];
    uint32_t p = 0u;
    buf[p++] = mode; buf[p++] = '=';
    buf[p++] = (char)(idx < 10u ? ('0' + idx) : ('a' + (idx - 10u)));
    buf[p++] = ' '; buf[p++] = 'm'; buf[p++] = '='; p += fmt_hex(buf + p, d->drive_mask);
    buf[p++] = ' '; buf[p++] = 'n'; buf[p++] = '='; p += fmt_hex(buf + p, d->pack_count);
    buf[p++] = ' '; buf[p++] = 'o'; buf[p++] = '='; p += fmt_hex(buf + p, d->open_rc);
    buf[p++] = ' '; buf[p++] = 'b'; buf[p++] = '='; p += fmt_hex(buf + p, (uint32_t)d->bytes_read);
    buf[p++] = ' '; buf[p++] = 'u'; buf[p++] = '='; p += fmt_hex(buf + p, (uint32_t)urc);
    buf[p++] = ' '; buf[p++] = 'c'; buf[p++] = '='; p += fmt_hex(buf + p, new_cnt);
    buf[p++] = ' '; buf[p++] = 's'; buf[p++] = '='; p += fmt_hex(buf + p, (uint32_t)sync_rc);
    buf[p++] = ' '; buf[p++] = 'f'; buf[p++] = '=';
    for (uint32_t k = 0u; k < 15u && d->chosen_open[k] && p + 2u < sizeof(buf); k++) {
        buf[p++] = d->chosen_open[k];
    }
    buf[p++] = '\n';

    long fd = a7c_sc3(A7C_NR_OPEN, (long)A7C_FSYS_LOG_PATH,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd >= 0) {
        a7c_sc3(A7C_NR_WRITE, fd, (long)buf, (long)p);
        a7c_sc1(A7C_NR_CLOSE, fd);
    }
}

static int save_cached_bundle(const uint8_t *buf, uint32_t size) {
    const char *tmp = a7c_active_looks_tmp();
    const char *dst = a7c_active_looks_path();
    long fd = a7c_sc3(A7C_NR_OPEN, (long)tmp, A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return -1;
    uint32_t sent = 0;
    while (sent < size) {
        long n = a7c_sc3(A7C_NR_WRITE, fd, (long)(buf + sent), (long)(size - sent));
        if (n == -4) continue;
        if (n <= 0) {
            a7c_sc1(A7C_NR_CLOSE, fd);
            a7c_sc1(A7C_NR_UNLINK, (long)tmp);
            return -2;
        }
        sent += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    if (a7c_sc2(A7C_NR_RENAME, (long)tmp, (long)dst) < 0) {
        a7c_sc1(A7C_NR_UNLINK, (long)tmp);
        return -3;
    }
    return 0;
}

static void format_pack_label(char dst[18], const char *sort_name) {
    uint32_t len = 0u;
    while (sort_name[len] && len < 31u) len++;
    /* Strip trailing ".bin" for cleaner menu labels */
    if (len > 4u && sort_name[len - 4u] == '.') len -= 4u;
    if (len > 17u) len = 17u;
    for (uint32_t i = 0u; i < len; i++) {
        uint8_t c = (uint8_t)sort_name[i];
        dst[i] = (c >= 0x20u && c < 0x7Fu) ? (char)c : '?';
    }
    dst[len] = 0;
}

static void init_fixed_pack_labels(char labels[15][18]) {
    a7c_memset(labels, 0, 15u * 18u);
    /* Build fixed labels on stack so .rodata has zero space-aligned words in RLC1 ranges */
    labels[0][0] = 'K'; labels[0][1] = 'e'; labels[0][2] = 'e'; labels[0][3] = 'p';
    labels[0][4] = ' '; labels[0][5] = 'C'; labels[0][6] = 'u'; labels[0][7] = 'r';
    labels[0][8] = 'r'; labels[0][9] = 'e'; labels[0][10] = 'n'; labels[0][11] = 't';
    labels[1][0] = 'S'; labels[1][1] = 'c'; labels[1][2] = 'a'; labels[1][3] = 'n';
    labels[1][4] = ' '; labels[1][5] = '/'; labels[1][6] = 'Z'; labels[1][7] = 'V';
    labels[1][8] = 'C'; labels[1][9] = ' '; labels[1][10] = 'L'; labels[1][11] = 'i';
    labels[1][12] = 's'; labels[1][13] = 't';
}

static void format_reboot_pack_label(char dst[18], const char *sort_name) {
    char clean[18];
    format_pack_label(clean, sort_name);
    dst[0] = 'R'; dst[1] = 'e'; dst[2] = 'b'; dst[3] = 'o';
    dst[4] = 'o'; dst[5] = 't'; dst[6] = '-'; dst[7] = '>';
    uint32_t k = 0u;
    while (clean[k] && (8u + k) < 17u) {
        dst[8u + k] = clean[k];
        k++;
    }
    dst[8u + k] = 0;
}

static void handle_scan_list(void) {
    uint8_t *scratch = (uint8_t *)(uintptr_t)(__smod_bss + PACK_SCRATCH_OFF);
    uint8_t *find_buf = (uint8_t *)(uintptr_t)(__smod_bss + PACK_FINDBUF_OFF);
    A7cFsysPackEntry *packs = (A7cFsysPackEntry *)(uintptr_t)(__smod_bss + PACK_TABLE_OFF);
    A7cFsysDiag diag;

    int lrc = a7c_fsys_list_zvc_packs(PACK_SCRATCH_CAP, find_buf, packs, &diag);
    uint32_t shown = (lrc > 0) ? (uint32_t)lrc : 0u;
    if (shown > PACK_MAX_SLOTS) shown = PACK_MAX_SLOTS;

    char labels[15][18];
    init_fixed_pack_labels(labels);

    for (uint32_t i = 0u; i < shown; i++) {
        format_pack_label(labels[2u + i], packs[i].sort_name);
    }

    const char *src_pack = (a7c_has_persistent_dir() &&
                            a7c_sc2(A7C_NR_ACCESS, (long)A7C_PACK_SRC_FLASH, 4L) == 0)
                               ? A7C_PACK_SRC_FLASH
                               : A7C_PACK_DST_RAM;
    int changed = 0;
    int sync_rc = a7c_sync_radio_mod(src_pack, A7C_PACK_TMP_RAM, A7C_PACK_DST_RAM,
                                     labels, 2u + shown, 1u, 0 /* set_auto_on */,
                                     1 /* skip_if_unchanged -> prevents reload loop! */,
                                     &changed, scratch, PACK_SCRATCH_CAP);
    if (sync_rc == 0 && changed) {
        a7c_request_mlv2_reload_pack();
    }
    write_pack_diag('s', shown, &diag, changed, shown, sync_rc);
}

static void handle_load_pack(uint32_t pack_idx) {
    uint8_t *scratch = (uint8_t *)(uintptr_t)(__smod_bss + PACK_SCRATCH_OFF);
    uint8_t *find_buf = (uint8_t *)(uintptr_t)(__smod_bss + PACK_FINDBUF_OFF);
    A7cFsysPackEntry *packs = (A7cFsysPackEntry *)(uintptr_t)(__smod_bss + PACK_TABLE_OFF);
    A7cFsysDiag diag;

    A7cEnhanceState st;
    a7c_state_load(a7c_active_state_path(), &st);
    A7cLookAdjust adj = {
        st.contrast, st.saturation, st.highlights,
        st.shadows, st.fade, st.strength10
    };
    if (!a7c_adjust_valid(adj)) {
        adj = a7c_default_adjust();
        st.contrast = adj.contrast;
        st.saturation = adj.saturation;
        st.highlights = adj.highlights;
        st.shadows = adj.shadows;
        st.fade = adj.fade;
        st.strength10 = adj.strength10;
    }

    uint32_t slot = st.enabled ? (uint32_t)st.active_slot : 0u;
    int urc = -1;
    uint32_t new_cnt = 0u, new_crc = 0u;
    int sync_rc = -1;

    int sz = a7c_fsys_read_zvc_pack(pack_idx, scratch, PACK_SCRATCH_CAP, find_buf, packs, &diag);
    if (sz > 0) {
        urc = a7c_zvc_upload_bundle(scratch, (uint32_t)sz,
                                    1 /* hot_swap */, st.bundle_crc32,
                                    slot, adj, &new_cnt, &new_crc);
        if (urc != 0) {
            int cold_rc = a7c_zvc_upload_bundle(scratch, (uint32_t)sz,
                                                0 /* cold load */, 0u,
                                                slot, adj, &new_cnt, &new_crc);
            if (cold_rc == 0) {
                urc = 0;
            } else if (cold_rc != -16) {
                /* Preserve original hot_swap error (e.g. -28 ENOSPC) when cold load returns -EBUSY */
                urc = cold_rc;
            }
        }
        if (urc == 0) {
            char look_names[14][18];
            uint32_t name_cnt = a7c_extract_bundle_look_names(scratch, (uint32_t)sz, look_names);
            st.bundle_crc32 = new_crc;
            st.catalog_count = new_cnt;
            if (st.enabled) {
                if (st.active_slot == 0u || st.active_slot > new_cnt) {
                    st.active_slot = (new_cnt > 0u) ? 1u : 0u;
                    if (new_cnt == 0u) st.enabled = 0u;
                }
            } else if (st.active_slot > new_cnt) {
                st.active_slot = 0u;
            }
            save_cached_bundle(scratch, (uint32_t)sz);
            a7c_zvc_apply(st.enabled ? (uint32_t)st.active_slot : 0u, adj);
            a7c_state_save(a7c_active_state_tmp(), a7c_active_state_path(), &st);

            if (name_cnt > 0u) {
                const char *src_pick = (a7c_has_persistent_dir() &&
                                        a7c_sc2(A7C_NR_ACCESS, (long)A7C_PICK_SRC_FLASH, 4L) == 0)
                                           ? A7C_PICK_SRC_FLASH
                                           : A7C_PICK_DST_RAM;
                sync_rc = a7c_sync_look_pick_mod(src_pick, A7C_PICK_TMP_RAM, A7C_PICK_DST_RAM,
                                                 look_names, name_cnt,
                                                 st.enabled ? st.active_slot : 0u,
                                                 0 /* set_auto_on */,
                                                 scratch, PACK_SCRATCH_CAP);
                if (sync_rc == 0) {
                    a7c_request_mlv2_reload_pick();
                }
            }
        } else if (urc == -28 /* -ENOSPC: per-boot hot_grid_banks cap reached */) {
            /* Stage chosen pack to persistent looks.bin so next reboot activates it cleanly,
             * without desyncing live state.bin / A7CLookPick.mod, and show Reboot-> label. */
            if (save_cached_bundle(scratch, (uint32_t)sz) == 0) {
                uint32_t shown = diag.pack_count;
                if (shown > PACK_MAX_SLOTS) shown = PACK_MAX_SLOTS;
                if (pack_idx < shown) {
                    char labels[15][18];
                    init_fixed_pack_labels(labels);
                    for (uint32_t i = 0u; i < shown; i++) {
                        if (i == pack_idx) {
                            format_reboot_pack_label(labels[2u + i], packs[i].sort_name);
                        } else {
                            format_pack_label(labels[2u + i], packs[i].sort_name);
                        }
                    }
                    const char *src_pack = (a7c_has_persistent_dir() &&
                                            a7c_sc2(A7C_NR_ACCESS, (long)A7C_PACK_SRC_FLASH, 4L) == 0)
                                               ? A7C_PACK_SRC_FLASH
                                               : A7C_PACK_DST_RAM;
                    int changed = 0;
                    sync_rc = a7c_sync_radio_mod(src_pack, A7C_PACK_TMP_RAM, A7C_PACK_DST_RAM,
                                                 labels, 2u + shown, (uint8_t)(2u + pack_idx), 0,
                                                 1 /* skip_if_unchanged */, &changed,
                                                 scratch, PACK_SCRATCH_CAP);
                    if (sync_rc == 0 && changed) {
                        a7c_request_mlv2_reload_pack();
                    }
                }
            }
        }
    }
    write_pack_diag('p', pack_idx + 1u, &diag, urc, new_cnt, sync_rc);
}

static void handle_selection(uint8_t sel) {
    if (sel == 1u) {
        handle_scan_list();
    } else if (sel >= 2u && sel < 2u + PACK_MAX_SLOTS) {
        handle_load_pack((uint32_t)(sel - 2u));
    }
}

__attribute__((section(".text.arri_life"), used))
void a7clook_pack_on(int reason) {
    (void)reason;
    handle_selection(__smod_bss[0]);
}

__attribute__((used))
void a7clook_pack_off(int reason) {
    (void)reason;
    /* Keep Current: intentionally leave active look & pack unchanged */
}

__attribute__((used))
void a7clook_pack_cfg(int reason) {
    if (reason != 2) return;
    handle_selection(__smod_bss[0]);
}
