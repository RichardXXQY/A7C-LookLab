/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * A7CLookPick.mod (SMOD v2 radio submenu with 1-tap auto-close).
 *
 * Works natively inside Sony's Tab 7 ("Mods") menu with D-pad, Control Wheel,
 * Front/Rear dials, Center OK, and both EVF and LCD.
 *
 * BSS layout (__smod_bss, size = 32 B):
 *   [0] : sub_vals[0] written by mlv2 core (0 = Original OFF, 1..14 = Look slot)
 */
#include "a7c_zvc_abi.h"

extern volatile uint8_t __smod_bss[] __attribute__((visibility("hidden")));

static void apply_selected_slot(uint8_t slot) {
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

    if (slot == 0u || slot > ZVC_MAX_SLOTS) {
        st.active_slot = 0u;
        st.enabled = 0u;
        a7c_zvc_apply(0u, adj);
    } else {
        st.active_slot = slot;
        st.enabled = 1u;
        a7c_zvc_apply((uint32_t)slot, adj);
    }
    a7c_state_save(a7c_active_state_tmp(), a7c_active_state_path(), &st);
}

__attribute__((section(".text.arri_life"), used))
void a7clook_pick_on(int reason) {
    (void)reason;
    uint8_t slot = __smod_bss[0];
    apply_selected_slot(slot);
}

__attribute__((used))
void a7clook_pick_off(int reason) {
    (void)reason;
    apply_selected_slot(0u);
}

__attribute__((used))
void a7clook_pick_cfg(int reason) {
    if (reason != 2) return;
    uint8_t slot = __smod_bss[0];
    apply_selected_slot(slot);
}
