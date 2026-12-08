/* PerfFix (ILCE-7C FW 2.00 port) — SMOD v2 RAM-only 60fps UI & menu boost.
 *
 * Adapted from ivica00/bionz-x-research (MIT License) for Sony ILCE-7C FW 2.00
 * (39119_05.2021111501, libObj.so SHA-256 ac07a5dfb140381b..., ref base 0x06015000).
 */
.syntax unified
.thumb
.section .text

.balign 4
.global pf_get_widget_system
.hidden pf_get_widget_system
.thumb_func
pf_get_widget_system:
    ldr r3, .Lws_get_inst
    bx r3
.align 2
.Lws_get_inst:
    .word 0x06631a71

.balign 4
.global pf_orig_set_key_repeat
.hidden pf_orig_set_key_repeat
.thumb_func
pf_orig_set_key_repeat:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    sub sp, #8
    add r7, sp, #8
    mov r6, r0
    mov r8, r1
    ldr.w pc, [pc, #0]
    .word 0x0640507d

.balign 4
.global pf_orig_start_animate
.hidden pf_orig_start_animate
.thumb_func
pf_orig_start_animate:
    stmdb sp!, {r4, r5, r6, r7, r8, lr}
    add.w r5, r0, #364
    add r7, sp, #0
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word 0x0641cde1

.balign 4
.global pf_orig_init_animate
.hidden pf_orig_init_animate
.thumb_func
pf_orig_init_animate:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    add.w r8, r0, #364
    mov r4, r0
    add r7, sp, #0
    ldr.w pc, [pc, #0]
    .word 0x0641d113

.balign 4
.global pf_orig_flex_req_anim
.hidden pf_orig_flex_req_anim
.thumb_func
pf_orig_flex_req_anim:
    push {r4, r5, r6, r7, lr}
    sub sp, #12
    add r7, sp, #0
    str.w r3, [r0, #768]
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word 0x06451cd9

.balign 4
.global pf_orig_grid_scroll_dir
.hidden pf_orig_grid_scroll_dir
.thumb_func
pf_orig_grid_scroll_dir:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    mov sl, r3
    ldr.w r3, [r0, #412]
    add r7, sp, #0
    ldr.w pc, [pc, #0]
    .word 0x0641d847

.balign 4
.global pf_orig_grid_set_area_pos
.hidden pf_orig_grid_set_area_pos
.thumb_func
pf_orig_grid_set_area_pos:
    stmdb sp!, {r4, r5, r6, r7, r8, lr}
    mov r4, r0
    add r7, sp, #0
    mov r5, r1
    mov r8, r2
    ldr.w pc, [pc, #0]
    .word 0x0641e2cd

.balign 4
.global pf_orig_grid_scroll_iib
.hidden pf_orig_grid_scroll_iib
.thumb_func
pf_orig_grid_scroll_iib:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    sub sp, #8
    add r7, sp, #8
    mov r4, r0
    mov r5, r2
    ldr.w pc, [pc, #0]
    .word 0x0641fb2b

.section .note.GNU-stack,"",%progbits
