/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * A7CLookTune.mod (SMOD v2 8-row live 6-axis + SD /ZVC hot-import controller).
 *
 * Works natively inside Sony's Tab 7 ("Mods") menu with D-pad, Control Wheel,
 * Front/Rear dials, EVF and LCD. Every tweak takes effect in <1 ms via zvc_fl4.ko
 * and atomically persists to /setting/a7c_enhance/state.bin.
 *
 * BSS layout (__smod_bss, size = 45056 B):
 *   [0..7]     : mlv2 submenu option indices:
 *                  0 = Strength   (100%|80%|60%|40%|20%|10%)
 *                  1 = Contrast   (0|+2|+5|+9|-5|-2)
 *                  2 = Saturation (0|+2|+5|+9|-5|-2)
 *                  3 = Highlights (0|-3|-6|-9|+3|+6)
 *                  4 = Shadows    (0|+3|+6|+9|-3|-6)
 *                  5 = Fade       (0|2|4|6|8|9)
 *                  6 = SD /ZVC    (Keep|Reload /ZVC)
 *                  7 = Reset Tune (Keep|Reset to 0)
 *   [8]        : last observed sd_reload value (edge trigger)
 *   [9]        : last observed reset value (edge trigger)
 *   [16..45055]: 44 KiB scratch buffer for read-only SD /ZVC/ .bin hot-import
 */
#include "a7c_sd_ro.h"

extern volatile uint8_t __smod_bss[] __attribute__((visibility("hidden")));

#define TUNE_SCRATCH_OFF   16u
#define TUNE_SCRATCH_CAP   44032u

static uint8_t map_strength(uint8_t idx) {
    switch (idx) {
        case 0: return 10u;
        case 1: return 8u;
        case 2: return 6u;
        case 3: return 4u;
        case 4: return 2u;
        default: return 1u;
    }
}

static int8_t map_cs(uint8_t idx) {
    switch (idx) {
        case 1: return 2;
        case 2: return 5;
        case 3: return 9;
        case 4: return -5;
        case 5: return -2;
        default: return 0;
    }
}

static int8_t map_highlights(uint8_t idx) {
    switch (idx) {
        case 1: return -3;
        case 2: return -6;
        case 3: return -9;
        case 4: return 3;
        case 5: return 6;
        default: return 0;
    }
}

static int8_t map_shadows(uint8_t idx) {
    switch (idx) {
        case 1: return 3;
        case 2: return 6;
        case 3: return 9;
        case 4: return -3;
        case 5: return -6;
        default: return 0;
    }
}

static uint8_t map_fade(uint8_t idx) {
    switch (idx) {
        case 1: return 2u;
        case 2: return 4u;
        case 3: return 6u;
        case 4: return 8u;
        case 5: return 9u;
        default: return 0u;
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

static void apply_tune(int allow_triggers) {
    A7cEnhanceState st;
    a7c_state_load(a7c_active_state_path(), &st);

    uint8_t sd_val = __smod_bss[6];
    uint8_t rst_val = __smod_bss[7];

    A7cLookAdjust adj;
    if (allow_triggers && rst_val != __smod_bss[9] && rst_val == 1u) {
        adj = a7c_default_adjust();
    } else {
        adj.strength10 = map_strength(__smod_bss[0]);
        adj.contrast   = map_cs(__smod_bss[1]);
        adj.saturation = map_cs(__smod_bss[2]);
        adj.highlights = map_highlights(__smod_bss[3]);
        adj.shadows    = map_shadows(__smod_bss[4]);
        adj.fade       = map_fade(__smod_bss[5]);
    }
    __smod_bss[9] = rst_val;

    st.contrast   = adj.contrast;
    st.saturation = adj.saturation;
    st.highlights = adj.highlights;
    st.shadows    = adj.shadows;
    st.fade       = adj.fade;
    st.strength10 = adj.strength10;

    uint32_t slot = st.enabled ? (uint32_t)st.active_slot : 0u;

    /* Hot-import /ZVC/ .bin from SD card when user triggers row 6 ("Reload /ZVC") */
    if (allow_triggers && sd_val != __smod_bss[8] && sd_val == 1u) {
        uint8_t *scratch = (uint8_t *)(uintptr_t)(__smod_bss + TUNE_SCRATCH_OFF);
        int sz = a7c_sd_read_first_zvc(A7C_SD_DEV_PART, A7C_SD_DEV_RAW, scratch, TUNE_SCRATCH_CAP);
        if (sz > 0) {
            uint32_t new_cnt = 0, new_crc = 0;
            int urc = a7c_zvc_upload_bundle(scratch, (uint32_t)sz,
                                            1 /* hot_swap */, st.bundle_crc32,
                                            slot, adj, &new_cnt, &new_crc);
            if (urc == 0) {
                st.bundle_crc32 = new_crc;
                st.catalog_count = new_cnt;
                if (st.active_slot > new_cnt) {
                    st.active_slot = 0u;
                    st.enabled = 0u;
                }
                save_cached_bundle(scratch, (uint32_t)sz);
            }
        }
    }
    __smod_bss[8] = sd_val;

    a7c_zvc_apply(st.enabled ? (uint32_t)st.active_slot : 0u, adj);
    a7c_state_save(a7c_active_state_tmp(), a7c_active_state_path(), &st);
}

__attribute__((section(".text.arri_life"), used))
void a7clook_tune_on(int reason) {
    (void)reason;
    __smod_bss[8] = __smod_bss[6];
    __smod_bss[9] = __smod_bss[7];
    apply_tune(0);
}

__attribute__((used))
void a7clook_tune_off(int reason) {
    (void)reason;
    A7cEnhanceState st;
    a7c_state_load(a7c_active_state_path(), &st);
    A7cLookAdjust neutral = a7c_default_adjust();
    st.contrast = neutral.contrast;
    st.saturation = neutral.saturation;
    st.highlights = neutral.highlights;
    st.shadows = neutral.shadows;
    st.fade = neutral.fade;
    st.strength10 = neutral.strength10;
    a7c_zvc_apply(st.enabled ? (uint32_t)st.active_slot : 0u, neutral);
    a7c_state_save(a7c_active_state_tmp(), a7c_active_state_path(), &st);
}

__attribute__((used))
void a7clook_tune_cfg(int reason) {
    if (reason != 2) return;
    apply_tune(1);
}
