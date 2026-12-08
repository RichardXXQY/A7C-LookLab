/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * Zero-libc /etc/ld.so.preload trigger (a7c_preload.so).
 *
 * Preserves Sony WBI (~1s instant-on) untouched: matches only /usr/bin/bsa_server
 * (the sole automatic execve() during WBI resume and cold boot with Bluetooth ON),
 * checks /setting/a7c_enhance/disable in 1 syscall, then double-forks a7c_bootd_arm
 * without blocking bsa_server.
 */
#include <stdint.h>

#define TARGET_EXE    "/usr/bin/bsa_server"
#define DISABLE_FLAG  "/setting/a7c_enhance/disable"
#define BOOT_DAEMON   "/setting/a7c_enhance/a7c_bootd_arm"

static inline long sc0(long n) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = 0;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}
static inline long sc1(long n, long a) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7) : "memory", "cc");
    return r0;
}
static inline long sc2(long n, long a, long b) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1) : "memory", "cc");
    return r0;
}
static inline long sc3(long n, long a, long b, long c) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2) : "memory", "cc");
    return r0;
}
static inline long sc4(long n, long a, long b, long c, long d) {
    register long r7 __asm__("r7") = n, r0 __asm__("r0") = a, r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c, r3 __asm__("r3") = d;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3) : "memory", "cc");
    return r0;
}

static int eq_bytes(const char *a, const char *b, long n) {
    for (long i = 0; i < n; i++) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

__attribute__((constructor))
static void a7c_preload_init(void) {
    char exe[64];
    long n = sc3(85 /* SYS_readlink */, (long)"/proc/self/exe", (long)exe, (long)sizeof(exe));
    if (n != (long)(sizeof(TARGET_EXE) - 1) || !eq_bytes(exe, TARGET_EXE, n))
        return;
    if (sc0(199 /* SYS_getuid32 */) != 0)
        return;
    if (sc2(33 /* SYS_access */, (long)DISABLE_FLAG, 0 /* F_OK */) == 0)
        return;
    if (sc2(33 /* SYS_access */, (long)BOOT_DAEMON, 1 /* X_OK */) != 0)
        return;

    long pid = sc0(2 /* SYS_fork */);
    if (pid < 0) return;
    if (pid > 0) {
        while (sc4(114 /* SYS_wait4 */, pid, 0, 0, 0) == -4 /* -EINTR */) {}
        return;
    }
    if (sc0(2 /* SYS_fork */) != 0)
        sc1(1 /* SYS_exit */, 0);
    if (sc0(66 /* SYS_setsid */) < 0)
        sc1(1 /* SYS_exit */, 1);
    for (long fd = 0; fd < 64; fd++)
        sc1(6 /* SYS_close */, fd);
    if (sc3(5 /* SYS_open */, (long)"/dev/null", 0, 0) == 0 &&
        sc3(5 /* SYS_open */, (long)"/dev/null", 1, 0) == 1) {
        sc2(63 /* SYS_dup2 */, 1, 2);
    }
    const char *argv[2] = { BOOT_DAEMON, 0 };
    const char *envp[2] = { "PATH=/usr/bin:/bin:/sbin:/usr/sbin", 0 };
    sc3(11 /* SYS_execve */, (long)BOOT_DAEMON, (long)argv, (long)envp);
    sc1(1 /* SYS_exit */, 127);
}
