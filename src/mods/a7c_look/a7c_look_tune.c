/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * A7CLookTune.mod (SMOD v2 pure 6-axis real-time look tuner).
 *
 * Works natively inside Sony's Tab 7 ("Mods") menu with D-pad, Control Wheel,
 * Front/Rear dials, EVF and LCD. Every tweak takes effect in <1 ms via zvc_fl4.ko
 * and atomically persists to /setting/a7c_enhance/state.bin.
 * Switching Mod Status -> OFF resets all 6 axes cleanly to neutral (0,0,0,0,0,100%).
 *
 * BSS layout (__smod_bss, size = 32 B):
 *   [0..5] : mlv2 submenu option indices:
 *              0 = Strength   (100%|80%|60%|40%|20%|10%)
 *              1 = Contrast   (0|+2|+5|+9|-5|-2)
 *              2 = Saturation (0|+2|+5|+9|-5|-2)
 *              3 = Highlights (0|-3|-6|-9|+3|+6)
 *              4 = Shadows    (0|+3|+6|+9|-3|-6)
 *              5 = Fade       (0|2|4|6|8|9)
 */
#include "a7c_zvc_abi.h"

extern volatile uint8_t __smod_bss[] __attribute__((visibility("hidden")));

static uint8_t map_strength(uint8_t idx) {
    return (idx < 5u) ? (uint8_t)(10u - (idx << 1)) : 1u;
}

static int8_t map_cs(uint8_t idx) {
    if (idx == 1u) return 2;
    if (idx == 2u) return 5;
    if (idx == 3u) return 9;
    if (idx == 4u) return -5;
    if (idx == 5u) return -2;
    return 0;
}

static int8_t map_highlights(uint8_t idx) {
    if (idx >= 1u && idx <= 3u) return (int8_t)(-(int)(idx * 3u));
    if (idx == 4u) return 3;
    if (idx == 5u) return 6;
    return 0;
}

static int8_t map_shadows(uint8_t idx) {
    if (idx >= 1u && idx <= 3u) return (int8_t)(idx * 3u);
    if (idx == 4u) return -3;
    if (idx == 5u) return -6;
    return 0;
}

static uint8_t map_fade(uint8_t idx) {
    return (idx < 5u) ? (uint8_t)(idx << 1) : 9u;
}

static void apply_tune(void) {
    A7cEnhanceState st;
    a7c_state_load(a7c_active_state_path(), &st);

    A7cLookAdjust adj;
    adj.strength10 = map_strength(__smod_bss[0]);
    adj.contrast   = map_cs(__smod_bss[1]);
    adj.saturation = map_cs(__smod_bss[2]);
    adj.highlights = map_highlights(__smod_bss[3]);
    adj.shadows    = map_shadows(__smod_bss[4]);
    adj.fade       = map_fade(__smod_bss[5]);

    st.contrast   = adj.contrast;
    st.saturation = adj.saturation;
    st.highlights = adj.highlights;
    st.shadows    = adj.shadows;
    st.fade       = adj.fade;
    st.strength10 = adj.strength10;

    a7c_zvc_apply(st.enabled ? (uint32_t)st.active_slot : 0u, adj);
    a7c_state_save(a7c_active_state_tmp(), a7c_active_state_path(), &st);
}

__attribute__((section(".text.arri_life"), used))
void a7clook_tune_on(int reason) {
    (void)reason;
    apply_tune();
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
    apply_tune();
}
