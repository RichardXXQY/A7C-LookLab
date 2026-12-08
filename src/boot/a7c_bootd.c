/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * Fast native static ARMv7 boot daemon (a7c_bootd_arm).
 *
 * Execution sequence (target <200ms look restore, <500ms total):
 *   1. Check /setting/a7c_enhance/disable (immediate bypass)
 *   2. Acquire single-boot lock /tmp_bt/a7c_boot.lock (idempotent across WBI)
 *   3. Check & arm 2-strike /setting/a7c_enhance/boot.guard (anti-bootloop)
 *   4. Read-only FAT32/exFAT check on /dev/mmca10p1 for /A7C_OFF kill-switch
 *   5. Load zvc_fl4.ko via SYS_init_module (skipped if already active)
 *   6. Load ZVLOOK01 bundle (/ZVC/ .bin on SD if valid, else cached looks.bin)
 *      and immediately restore last active look + 6-axis adjust from state.bin
 *   7. Stage mlv2 core.bin + MIT mods into /tmp_bt and invoke mlv2_guard_arm
 *   8. Clear boot.guard strikes -> 0 and exit cleanly (0% background footprint)
 */
#include <stdint.h>
#include "../mods/a7c_look/a7c_sd_ro.h"

#define A7C_GUARD_MAGIC     0x47433741u /* "A7CG" */
#define A7C_GUARD_MAX       2u

#define A7C_LOCK_PATH       "/tmp_bt/a7c_boot.lock"
#define A7C_KMOD_PATH       A7C_STATE_DIR "/zvc_fl4.ko"
#define A7C_MLV2_GUARD      A7C_STATE_DIR "/mlv2_guard_arm"
#define A7C_MLV2_REQ        A7C_STATE_DIR "/mlv2.req"
#define A7C_CORE_SRC        A7C_STATE_DIR "/core.bin"

#define A7C_STAGE_MLV2      "/tmp_bt/mlv2"
#define A7C_STAGE_MODS      "/tmp_bt/mods"
#define A7C_BOOT_LOG        "/tmp_bt/a7c_boot.log"
#define A7C_GUARD_LOG       "/tmp_bt/a7c_guard.log"

#define A7C_O_APPEND        02000L
#define A7C_NR_FORK         2L
#define A7C_NR_EXECVE       11L
#define A7C_NR_DUP2         63L
#define A7C_NR_WAIT4        114L
#define A7C_NR_NANOSLEEP    162L
#define A7C_NR_EXIT         1L

static void sleep_ms(uint32_t ms) {
    struct { long sec; long nsec; } ts;
    ts.sec = (long)(ms / 1000u);
    ts.nsec = (long)((ms % 1000u) * 1000000u);
    a7c_sc2(A7C_NR_NANOSLEEP, (long)&ts, 0L);
}

static uint8_t g_file_buf[65536];

typedef struct {
    uint32_t magic;
    uint32_t strikes;
    uint32_t crc32;
} A7cBootGuard;

_Static_assert(sizeof(A7cBootGuard) == 12u, "A7cBootGuard size");

static void log_str(const char *s) {
    uint32_t n = 0;
    while (s[n]) n++;
    a7c_sc3(A7C_NR_WRITE, 1L, (long)s, (long)n);
    long fd = a7c_sc3(A7C_NR_OPEN, (long)A7C_BOOT_LOG,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_APPEND, 0644);
    if (fd >= 0) {
        a7c_sc3(A7C_NR_WRITE, fd, (long)s, (long)n);
        a7c_sc1(A7C_NR_CLOSE, fd);
    }
}

static int str_eq(const char *a, const char *b) {
    while (*a && *b) {
        if (*a++ != *b++) return 0;
    }
    return *a == 0 && *b == 0;
}

static int read_entire_file(const char *path, uint8_t *buf, uint32_t max_len) {
    long fd = a7c_sc3(A7C_NR_OPEN, (long)path, A7C_O_RDONLY, 0);
    if (fd < 0) return (int)fd;
    uint32_t got = 0;
    while (got < max_len) {
        long n = a7c_sc3(A7C_NR_READ, fd, (long)(buf + got), (long)(max_len - got));
        if (n == -4) continue;
        if (n <= 0) break;
        got += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    return (int)got;
}

static int write_file_atomic(const char *tmp_path, const char *final_path,
                             const uint8_t *buf, uint32_t len) {
    long fd = a7c_sc3(A7C_NR_OPEN, (long)tmp_path,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return (int)fd;
    uint32_t sent = 0;
    while (sent < len) {
        long n = a7c_sc3(A7C_NR_WRITE, fd, (long)(buf + sent), (long)(len - sent));
        if (n == -4) continue;
        if (n <= 0) {
            a7c_sc1(A7C_NR_CLOSE, fd);
            a7c_sc1(A7C_NR_UNLINK, (long)tmp_path);
            return -5;
        }
        sent += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    if (a7c_sc2(A7C_NR_RENAME, (long)tmp_path, (long)final_path) < 0) {
        a7c_sc1(A7C_NR_UNLINK, (long)tmp_path);
        return -5;
    }
    return 0;
}

static int copy_file(const char *src, const char *dst) {
    int sz = read_entire_file(src, g_file_buf, sizeof(g_file_buf));
    if (sz <= 0) return -2;
    long fd = a7c_sc3(A7C_NR_OPEN, (long)dst,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return (int)fd;
    uint32_t sent = 0;
    while (sent < (uint32_t)sz) {
        long n = a7c_sc3(A7C_NR_WRITE, fd, (long)(g_file_buf + sent), (long)((uint32_t)sz - sent));
        if (n == -4) continue;
        if (n <= 0) {
            a7c_sc1(A7C_NR_CLOSE, fd);
            return -5;
        }
        sent += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    return 0;
}

static uint32_t fnv1a_32(const uint8_t *buf, uint32_t len) {
    uint32_t h = 0x811C9DC5u;
    for (uint32_t i = 0; i < len; i++) {
        h ^= buf[i];
        h *= 0x01000193u;
    }
    return h;
}

static void wr32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

/* Copy A7CLookPick.mod to /tmp_bt/mods/ and, if a look was restored on boot,
 * patch ONLY the RAM copy's SMNU default_val + SMOD_V2_FLAG_AUTO_ON so mlv2 UI
 * immediately shows the active look name ("ON") and allows 1-click return to Original. */
static int stage_look_pick_mod(const char *src, const char *dst, uint8_t active_slot) {
    int sz = read_entire_file(src, g_file_buf, sizeof(g_file_buf));
    if (sz <= 0) return -2;
    uint32_t ulen = (uint32_t)sz;
    if (active_slot > 0u && ulen >= 68u + 16u &&
        a7c_rd32(g_file_buf + 0u) == 0x444F4D53u && /* "SMOD" */
        a7c_rd32(g_file_buf + 4u) == 2u) {
        uint32_t flags = a7c_rd32(g_file_buf + 8u);
        uint32_t code_sz = a7c_rd32(g_file_buf + 44u);
        uint32_t hook_cnt = a7c_rd32(g_file_buf + 64u);
        uint32_t smnu_off = 68u + hook_cnt * 40u + code_sz;
        if ((flags & 32u) && smnu_off + 16u <= ulen &&
            a7c_rd32(g_file_buf + smnu_off) == 0x554E4D53u) { /* "SMNU" */
            uint8_t item_cnt = g_file_buf[smnu_off + 4u];
            uint16_t smnu_flags = a7c_rd16(g_file_buf + smnu_off + 6u);
            uint32_t body_len = 12u + (uint32_t)item_cnt * 136u;
            if ((smnu_flags & 1u) && item_cnt >= 1u && smnu_off + body_len + 4u <= ulen) {
                uint32_t radio_cnt = 0u;
                for (uint32_t i = 0; i < item_cnt; i++) {
                    const uint8_t *it = g_file_buf + smnu_off + 12u + i * 136u;
                    if (it[2] == 0u) radio_cnt += it[0];
                }
                if (active_slot < radio_cnt) {
                    wr32(g_file_buf + 8u, flags | 8u); /* SMOD_V2_FLAG_AUTO_ON */
                    g_file_buf[smnu_off + 12u + 1u] = active_slot;
                    uint32_t h = fnv1a_32(g_file_buf + smnu_off, body_len);
                    wr32(g_file_buf + smnu_off + body_len, h);
                }
            }
        }
    }
    long fd = a7c_sc3(A7C_NR_OPEN, (long)dst,
                      A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
    if (fd < 0) return (int)fd;
    uint32_t sent = 0;
    while (sent < ulen) {
        long n = a7c_sc3(A7C_NR_WRITE, fd, (long)(g_file_buf + sent), (long)(ulen - sent));
        if (n == -4) continue;
        if (n <= 0) {
            a7c_sc1(A7C_NR_CLOSE, fd);
            return -5;
        }
        sent += (uint32_t)n;
    }
    a7c_sc1(A7C_NR_CLOSE, fd);
    return 0;
}

static uint32_t guard_read_strikes(void) {
    A7cBootGuard g;
    int sz = read_entire_file(A7C_GUARD_PATH, (uint8_t *)&g, sizeof(g));
    if (sz != (int)sizeof(g) || g.magic != A7C_GUARD_MAGIC) return 0u;
    if (a7c_crc32((const uint8_t *)&g, 8u) != g.crc32) return 0u;
    return g.strikes;
}

static void guard_write_strikes(uint32_t strikes) {
    A7cBootGuard g;
    g.magic = A7C_GUARD_MAGIC;
    g.strikes = strikes;
    g.crc32 = a7c_crc32((const uint8_t *)&g, 8u);
    write_file_atomic(A7C_STATE_DIR "/boot.guard.tmp", A7C_GUARD_PATH,
                      (const uint8_t *)&g, sizeof(g));
}

static int run_mlv2_guard_once(void) {
    long pid = a7c_sc0(A7C_NR_FORK);
    if (pid < 0) return -1;
    if (pid == 0) {
        long lfd = a7c_sc3(A7C_NR_OPEN, (long)A7C_GUARD_LOG,
                           A7C_O_WRONLY | A7C_O_CREAT | A7C_O_TRUNC, 0644);
        if (lfd >= 0) {
            a7c_sc2(A7C_NR_DUP2, lfd, 1L);
            a7c_sc2(A7C_NR_DUP2, lfd, 2L);
            if (lfd > 2) a7c_sc1(A7C_NR_CLOSE, lfd);
        }
        const char *argv[4] = { A7C_MLV2_GUARD, "install", A7C_MLV2_REQ, 0 };
        const char *envp[2] = { "PATH=/usr/bin:/bin:/sbin:/usr/sbin", 0 };
        a7c_sc3(A7C_NR_EXECVE, (long)A7C_MLV2_GUARD, (long)argv, (long)envp);
        a7c_sc1(A7C_NR_EXIT, 127);
    }
    int status = 0;
    while (a7c_sc5(A7C_NR_WAIT4, pid, (long)&status, 0, 0, 0) == -4) {}
    return status == 0 ? 0 : -1;
}

static int run_mlv2_guard_install(void) {
    if (a7c_sc2(A7C_NR_ACCESS, (long)A7C_MLV2_GUARD, 1L /* X_OK */) != 0)
        return 0;
    if (a7c_sc2(A7C_NR_ACCESS, (long)A7C_MLV2_REQ, 4L /* R_OK */) != 0)
        return 0;
    /* Try immediately (0 ms delay on WBI resume); retry briefly on cold boot if im.elf is still mapping libs. */
    for (int attempt = 0; attempt < 20; attempt++) {
        if (run_mlv2_guard_once() == 0)
            return 0;
        sleep_ms(200u);
    }
    return -1;
}

int main(int argc, char **argv) {
    /* Pure-RAM helper mode: a7c_bootd_arm --load-bundle <path> (zero flash writes) */
    if (argc >= 3 && str_eq(argv[1], "--load-bundle")) {
        int bsz = read_entire_file(argv[2], g_file_buf, sizeof(g_file_buf));
        if (bsz <= 0) {
            log_str("A7C_LOAD=READ_ERR\n");
            return 2;
        }
        uint32_t cnt = 0, crc = 0;
        A7cLookAdjust adj = a7c_default_adjust();
        int urc = a7c_zvc_upload_bundle(g_file_buf, (uint32_t)bsz,
                                        0, 0u, 0u, adj, &cnt, &crc);
        if (urc != 0) {
            log_str("A7C_LOAD=UPLOAD_ERR\n");
            return 3;
        }
        A7cEnhanceState st;
        a7c_state_init_default(&st);
        st.bundle_crc32 = crc;
        st.catalog_count = cnt;
        a7c_state_save(a7c_active_state_tmp(), a7c_active_state_path(), &st);
        log_str("A7C_LOAD=OK\n");
        return 0;
    }

    /* 1. Flash disable flag */
    if (a7c_sc2(A7C_NR_ACCESS, (long)A7C_DISABLE_PATH, 0L) == 0) {
        log_str("A7C_BOOT=DISABLED\n");
        return 0;
    }

    /* 2. Wait briefly for /tmp_bt on cold boot (0 ms on WBI resume), then acquire single-boot lock */
    for (int w = 0; w < 30; w++) {
        long lfd = a7c_sc3(A7C_NR_OPEN, (long)A7C_LOCK_PATH,
                           A7C_O_WRONLY | A7C_O_CREAT | A7C_O_EXCL, 0600);
        if (lfd >= 0) {
            a7c_sc1(A7C_NR_CLOSE, lfd);
            break;
        }
        if (lfd == -17 /* -EEXIST */) {
            log_str("A7C_BOOT=ALREADY_RAN\n");
            return 0;
        }
        sleep_ms(100u);
    }

    /* 3. Anti-bootloop 2-strike boot.guard */
    uint32_t strikes = guard_read_strikes();
    if (strikes >= A7C_GUARD_MAX) {
        log_str("A7C_BOOT=GUARD_TRIPPED\n");
        return 0;
    }
    guard_write_strikes(strikes + 1u);

    /* 4. Read-only SD card /A7C_OFF hardware kill-switch */
    if (a7c_sd_has_kill_switch(A7C_SD_DEV_PART, A7C_SD_DEV_RAW)) {
        guard_write_strikes(0u);
        log_str("A7C_BOOT=SD_OFF\n");
        return 0;
    }

    /* 5. Load zvc_fl4.ko via SYS_init_module (idempotent if already active) */
    int zvc_ready = (a7c_zvc_stat() == 0);
    if (!zvc_ready) {
        int ksz = read_entire_file(A7C_KMOD_PATH, g_file_buf, sizeof(g_file_buf));
        if (ksz > 0) {
            long mrc = a7c_sc3(A7C_NR_INIT_MODULE, (long)g_file_buf, (long)ksz, (long)"");
            if (mrc == 0 || mrc == -17 /* -EEXIST */) {
                zvc_ready = 1;
            }
        }
    }

    /* 6. Upload ZVLOOK01 bundle & immediately restore last active look + 6-axis */
    uint8_t restored_slot = 0u;
    if (zvc_ready) {
        A7cEnhanceState st;
        a7c_state_load(A7C_STATE_PATH, &st);

        int bsz = a7c_sd_read_first_zvc(A7C_SD_DEV_PART, A7C_SD_DEV_RAW,
                                        g_file_buf, sizeof(g_file_buf));
        int from_sd = 0;
        if (bsz > 0 && a7c_bundle_validate(g_file_buf, (uint32_t)bsz, 0, 0, 0) == 0) {
            from_sd = 1;
        } else {
            bsz = read_entire_file(A7C_LOOKS_PATH, g_file_buf, sizeof(g_file_buf));
        }

        if (bsz > 0) {
            uint32_t cnt = 0, crc = 0;
            A7cLookAdjust adj = {
                st.contrast, st.saturation, st.highlights,
                st.shadows, st.fade, st.strength10
            };
            if (!a7c_adjust_valid(adj)) adj = a7c_default_adjust();

            int urc = a7c_zvc_upload_bundle(g_file_buf, (uint32_t)bsz,
                                            0 /* cold load */, 0u,
                                            st.active_slot, adj, &cnt, &crc);
            if (urc == 0) {
                if (from_sd && crc != st.bundle_crc32) {
                    write_file_atomic(A7C_STATE_DIR "/looks.tmp", A7C_LOOKS_PATH,
                                      g_file_buf, (uint32_t)bsz);
                }
                if (st.active_slot > cnt) {
                    st.active_slot = 0u;
                    st.enabled = 0u;
                }
                st.bundle_crc32 = crc;
                st.catalog_count = cnt;
                uint32_t apply_slot = st.enabled ? (uint32_t)st.active_slot : 0u;
                restored_slot = (uint8_t)apply_slot;
                a7c_zvc_apply(apply_slot, adj);
                a7c_state_save(A7C_STATE_TMP_PATH, A7C_STATE_PATH, &st);
                log_str("A7C_LOOK=RESTORED\n");
            } else {
                log_str("A7C_LOOK=BUNDLE_ERR\n");
            }
        }
    }

    /* 7. Stage MIT mlv2 core + mods into /tmp_bt and invoke mlv2_guard_arm */
    a7c_sc2(A7C_NR_MKDIR, (long)A7C_STAGE_MLV2, 0700);
    a7c_sc2(A7C_NR_MKDIR, (long)A7C_STAGE_MODS, 0700);
    copy_file(A7C_CORE_SRC, A7C_STAGE_MLV2 "/core.bin");
    copy_file(A7C_STATE_DIR "/PerfFix_a7c_fw200.mod", A7C_STAGE_MODS "/PerfFix_a7c_fw200.mod");
    stage_look_pick_mod(A7C_STATE_DIR "/A7CLookPick.mod", A7C_STAGE_MODS "/A7CLookPick.mod", restored_slot);
    copy_file(A7C_STATE_DIR "/A7CLookTune.mod", A7C_STAGE_MODS "/A7CLookTune.mod");
    run_mlv2_guard_install();

    /* 8. Disarm boot.guard (clean boot complete!) */
    guard_write_strikes(0u);
    log_str("A7C_BOOT=OK\n");
    return 0;
}
