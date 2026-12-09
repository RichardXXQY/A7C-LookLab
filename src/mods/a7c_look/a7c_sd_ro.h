/* MIT License - Sony ILCE-7C FW 2.00 Enhancement Stack
 * Zero-mount, read-only FAT32 + exFAT block reader for /dev/mmca10p1 (or /dev/mmca10).
 * Designed specifically to avoid any Linux VFS mount() conflict with Sony RTOS FAT32 writes.
 *
 * Capabilities:
 *  - a7c_sd_check_root_flag(): checks if /A7C_OFF exists in root directory
 *  - a7c_sd_read_first_zvc():  reads the first valid *.bin bundle from /ZVC/
 */
#ifndef A7C_SD_RO_H
#define A7C_SD_RO_H

#include "a7c_zvc_abi.h"

#define A7C_SD_FS_NONE  0
#define A7C_SD_FS_FAT32 1
#define A7C_SD_FS_EXFAT 2

typedef struct {
    long     fd;
    int      fs_type;
    uint64_t part_off;        /* byte offset of volume start */
    uint32_t bps;             /* bytes per sector (512..4096) */
    uint32_t spc;             /* sectors per cluster */
    uint32_t cluster_bytes;
    uint64_t fat_off;         /* byte offset of FAT */
    uint64_t heap_off;        /* byte offset of cluster 2 */
    uint32_t root_cluster;
    uint32_t cluster_count;
} A7cSdVol;

/* Strictly 512-byte sector-aligned block reader (compatible with Sony mmca block driver). */
static inline long a7c_sd_pread(long fd, void *buf, uint32_t len, uint64_t off) {
    uint8_t sec[512];
    uint8_t *dst = (uint8_t *)buf;
    uint32_t rem = len;
    uint64_t cur = off;
    while (rem > 0u) {
        uint64_t sec_off = cur & ~511ull;
        uint32_t in_sec = (uint32_t)(cur & 511ull);
        uint32_t take = 512u - in_sec;
        if (take > rem) take = rem;

        uint64_t res = 0;
        long sr = a7c_sc5(A7C_NR_LLSEEK, fd, (long)(sec_off >> 32), (long)(sec_off & 0xFFFFFFFFu),
                          (long)&res, 0L /* SEEK_SET */);
        if (sr < 0) return sr;
        uint32_t got = 0;
        while (got < 512u) {
            long n = a7c_sc3(A7C_NR_READ, fd, (long)(sec + got), (long)(512u - got));
            if (n == -4) continue;
            if (n <= 0) return n < 0 ? n : -5;
            got += (uint32_t)n;
        }
        a7c_memcpy(dst, sec + in_sec, take);
        dst += take;
        cur += take;
        rem -= take;
    }
    return (long)len;
}

static inline uint8_t a7c_upcase(uint8_t c) {
    return (c >= 'a' && c <= 'z') ? (uint8_t)(c - 32u) : c;
}

static inline int a7c_sd_parse_vbr(A7cSdVol *v, uint64_t part_off) {
    uint8_t sec[512];
    if (a7c_sd_pread(v->fd, sec, 512u, part_off) != 512L) return 0;
    if (sec[510] != 0x55u || sec[511] != 0xAAu) return 0;

    /* Check exFAT: "EXFAT   " at offset 3 */
    const char exf[8] = {'E','X','F','A','T',' ',' ',' '};
    int is_exfat = 1;
    for (int i = 0; i < 8; i++) if (sec[3 + i] != (uint8_t)exf[i]) is_exfat = 0;
    if (is_exfat) {
        uint8_t bps_shift = sec[108];
        uint8_t spc_shift = sec[109];
        if (bps_shift < 9u || bps_shift > 12u || spc_shift > 16u) return 0;
        uint32_t bps = 1u << bps_shift;
        uint32_t spc = 1u << spc_shift;
        uint32_t fat_sec = a7c_rd32(sec + 80);
        uint32_t heap_sec = a7c_rd32(sec + 88);
        uint32_t ccount = a7c_rd32(sec + 92);
        uint32_t root_c = a7c_rd32(sec + 96);
        if (root_c < 2u || ccount < 2u) return 0;
        v->fs_type = A7C_SD_FS_EXFAT;
        v->part_off = part_off;
        v->bps = bps;
        v->spc = spc;
        v->cluster_bytes = bps * spc;
        v->fat_off = part_off + (uint64_t)fat_sec * bps;
        v->heap_off = part_off + (uint64_t)heap_sec * bps;
        v->root_cluster = root_c;
        v->cluster_count = ccount;
        return 1;
    }

    /* Check FAT32 */
    uint32_t bps = a7c_rd16(sec + 11);
    uint32_t spc = sec[13];
    uint32_t rsvd = a7c_rd16(sec + 14);
    uint32_t nfats = sec[16];
    uint32_t root_ent = a7c_rd16(sec + 17);
    uint32_t fat16_sz = a7c_rd16(sec + 22);
    uint32_t fat32_sz = a7c_rd32(sec + 36);
    uint32_t root_c = a7c_rd32(sec + 44);
    uint32_t tot_sec = a7c_rd16(sec + 19);
    if (!tot_sec) tot_sec = a7c_rd32(sec + 32);
    if ((bps == 512u || bps == 1024u || bps == 2048u || bps == 4096u) &&
        spc != 0u && (spc & (spc - 1u)) == 0u &&
        nfats >= 1u && root_ent == 0u && fat16_sz == 0u && fat32_sz > 0u && root_c >= 2u) {
        uint32_t data_sec = rsvd + nfats * fat32_sz;
        if (tot_sec <= data_sec) return 0;
        v->fs_type = A7C_SD_FS_FAT32;
        v->part_off = part_off;
        v->bps = bps;
        v->spc = spc;
        v->cluster_bytes = bps * spc;
        v->fat_off = part_off + (uint64_t)rsvd * bps;
        v->heap_off = part_off + (uint64_t)data_sec * bps;
        v->root_cluster = root_c;
        uint32_t spc_shift = 0u;
        while ((1u << spc_shift) < spc) spc_shift++;
        v->cluster_count = (tot_sec - data_sec) >> spc_shift;
        return 1;
    }
    return 0;
}

static inline int a7c_sd_try_part_node(A7cSdVol *v, const char *path) {
    if (!path) return 0;
    long fd = a7c_sc3(A7C_NR_OPEN, (long)path, A7C_O_RDONLY | A7C_O_LARGEFILE | A7C_O_NONBLOCK, 0);
    if (fd < 0) return 0;
    v->fd = fd;
    if (a7c_sd_parse_vbr(v, 0ull)) return 1;
    a7c_sc1(A7C_NR_CLOSE, fd);
    v->fd = -1;
    return 0;
}

static inline int a7c_sd_open(A7cSdVol *v, const char *dev_part, const char *dev_raw) {
    (void)dev_raw;
    a7c_memset(v, 0, sizeof(*v));
    v->fd = -1;
    /* Sony BIONZ X real partition nodes only: /dev/mmca1 (250:11) and /dev/mmcb1 (250:31).
     * Never open whole-disk /dev/mmca (250:10): triggers mmc_hwip_system_off I/O error on ILCE-7C. */
    if (a7c_sd_try_part_node(v, dev_part)) return 1;
    if (a7c_sd_try_part_node(v, "/dev/mmcb1")) return 1;
    return 0;
}

static inline void a7c_sd_close(A7cSdVol *v) {
    if (v->fd >= 0) {
        a7c_sc1(A7C_NR_CLOSE, v->fd);
        v->fd = -1;
    }
}

static inline uint32_t a7c_sd_next_cluster(const A7cSdVol *v, uint32_t c, int no_fat_chain) {
    if (c < 2u || c >= v->cluster_count + 2u) return 0u;
    if (no_fat_chain) return c + 1u;
    uint8_t raw[4];
    if (a7c_sd_pread(v->fd, raw, 4u, v->fat_off + (uint64_t)c * 4ull) != 4L) return 0u;
    uint32_t nxt = a7c_rd32(raw);
    if (v->fs_type == A7C_SD_FS_FAT32) {
        nxt &= 0x0FFFFFFFu;
        return (nxt >= 2u && nxt < 0x0FFFFFF8u) ? nxt : 0u;
    }
    return (nxt >= 2u && nxt < 0xFFFFFFF8u) ? nxt : 0u;
}

static inline uint64_t a7c_sd_cluster_off(const A7cSdVol *v, uint32_t c) {
    return v->heap_off + (uint64_t)(c - 2u) * (uint64_t)v->cluster_bytes;
}

static inline int a7c_sd_read_chain(const A7cSdVol *v, uint32_t start_c, uint32_t file_size,
                                    int no_fat_chain, uint8_t *out, uint32_t max_len) {
    if (file_size == 0u || file_size > max_len || start_c < 2u) return -22;
    uint32_t rem = file_size;
    uint32_t c = start_c;
    uint32_t pos = 0u;
    uint32_t guard = 0u;
    while (rem > 0u && c >= 2u && guard++ < 4096u) {
        uint32_t chunk = rem < v->cluster_bytes ? rem : v->cluster_bytes;
        long r = a7c_sd_pread(v->fd, out + pos, chunk, a7c_sd_cluster_off(v, c));
        if (r != (long)chunk) return -5;
        pos += chunk;
        rem -= chunk;
        if (rem > 0u) c = a7c_sd_next_cluster(v, c, no_fat_chain);
    }
    return rem == 0u ? (int)file_size : -5;
}

/* Match 8.3 FAT entry name against ASCII target (e.g. "A7C_OFF" or "ZVC") */
static inline int a7c_fat83_eq(const uint8_t e11[11], const char *name) {
    uint8_t want[11];
    for (int i = 0; i < 11; i++) want[i] = ' ';
    int wi = 0, i = 0;
    while (name[i] && name[i] != '.' && wi < 8) want[wi++] = a7c_upcase((uint8_t)name[i++]);
    if (name[i] == '.') {
        i++;
        wi = 8;
        while (name[i] && wi < 11) want[wi++] = a7c_upcase((uint8_t)name[i++]);
    }
    for (int k = 0; k < 11; k++) {
        if (a7c_upcase(e11[k]) != want[k]) return 0;
    }
    return 1;
}

static inline int a7c_str_ends_bin_ci(const char *name, uint32_t len) {
    if (len < 5u) return 0;
    return name[len - 4] == '.' &&
           a7c_upcase((uint8_t)name[len - 3]) == 'B' &&
           a7c_upcase((uint8_t)name[len - 2]) == 'I' &&
           a7c_upcase((uint8_t)name[len - 1]) == 'N';
}

typedef struct {
    int      found;
    int      is_dir;
    int      no_fat_chain;
    uint32_t first_cluster;
    uint32_t file_size;
} A7cSdDirent;

/* Scan a FAT32 directory cluster chain for either an exact name or first *.bin file. */
static inline int a7c_fat32_scan_dir(const A7cSdVol *v, uint32_t dir_c,
                                     const char *exact_name, int find_bin,
                                     A7cSdDirent *out) {
    a7c_memset(out, 0, sizeof(*out));
    uint8_t sec[512];
    uint32_t c = dir_c;
    uint32_t guard = 0u;
    while (c >= 2u && guard++ < 256u) {
        uint64_t base = a7c_sd_cluster_off(v, c);
        uint32_t nsec = v->cluster_bytes / 512u;
        for (uint32_t s = 0; s < nsec; s++) {
            if (a7c_sd_pread(v->fd, sec, 512u, base + (uint64_t)s * 512ull) != 512L) return 0;
            for (uint32_t off = 0; off < 512u; off += 32u) {
                const uint8_t *e = sec + off;
                if (e[0] == 0x00u) return 0;
                if (e[0] == 0xE5u) continue;
                uint8_t attr = e[11];
                if ((attr & 0x0Fu) == 0x0Fu || (attr & 0x08u)) continue; /* LFN / volume label */
                uint32_t clus = ((uint32_t)a7c_rd16(e + 20) << 16) | (uint32_t)a7c_rd16(e + 26);
                uint32_t fsz = a7c_rd32(e + 28);
                int is_dir = (attr & 0x10u) != 0;
                if (exact_name) {
                    if (a7c_fat83_eq(e, exact_name)) {
                        out->found = 1;
                        out->is_dir = is_dir;
                        out->first_cluster = clus;
                        out->file_size = fsz;
                        return 1;
                    }
                } else if (find_bin && !is_dir) {
                    if (e[0] != '.' && e[0] != '_' &&
                        a7c_upcase(e[8]) == 'B' && a7c_upcase(e[9]) == 'I' && a7c_upcase(e[10]) == 'N' &&
                        fsz >= ZVC_BUNDLE_HDR + ZVC_REC_V1 + 4u && fsz <= ZVC_BUNDLE_MAX) {
                        out->found = 1;
                        out->is_dir = 0;
                        out->first_cluster = clus;
                        out->file_size = fsz;
                        return 1;
                    }
                }
            }
        }
        c = a7c_sd_next_cluster(v, c, 0);
    }
    return 0;
}

/* Scan an exFAT directory cluster chain for an exact ASCII name or first *.bin file. */
static inline int a7c_exfat_scan_dir(const A7cSdVol *v, uint32_t dir_c, int dir_nfc,
                                     const char *exact_name, int find_bin,
                                     A7cSdDirent *out) {
    a7c_memset(out, 0, sizeof(*out));
    uint8_t sec[512];
    uint32_t c = dir_c;
    uint32_t guard = 0u;
    int state = 0; /* 0=idle, 1=got 0x85, 2=got 0xC0 */
    int cur_is_dir = 0, cur_nfc = 0;
    uint32_t cur_clus = 0, cur_size = 0, want_len = 0, got_len = 0;
    char name_buf[64];

    while (c >= 2u && guard++ < 256u) {
        uint64_t base = a7c_sd_cluster_off(v, c);
        uint32_t nsec = v->cluster_bytes / 512u;
        for (uint32_t s = 0; s < nsec; s++) {
            if (a7c_sd_pread(v->fd, sec, 512u, base + (uint64_t)s * 512ull) != 512L) return 0;
            for (uint32_t off = 0; off < 512u; off += 32u) {
                const uint8_t *e = sec + off;
                uint8_t et = e[0];
                if (et == 0x00u) return 0;
                if (et == 0x85u) {
                    cur_is_dir = (a7c_rd16(e + 4) & 0x10u) != 0;
                    state = 1;
                    got_len = 0;
                } else if (et == 0xC0u && state == 1) {
                    cur_nfc = (e[1] & 0x02u) != 0;
                    want_len = e[3];
                    cur_clus = a7c_rd32(e + 20);
                    cur_size = a7c_rd32(e + 24);
                    state = 2;
                    got_len = 0;
                } else if (et == 0xC1u && state == 2) {
                    for (uint32_t k = 0; k < 15u && got_len < want_len; k++) {
                        uint16_t ch = a7c_rd16(e + 2u + k * 2u);
                        if (got_len < sizeof(name_buf) - 1u) {
                            name_buf[got_len] = (ch < 128u) ? (char)ch : '?';
                        }
                        got_len++;
                    }
                    if (got_len >= want_len) {
                        uint32_t clen = want_len < sizeof(name_buf) - 1u ? want_len : sizeof(name_buf) - 1u;
                        name_buf[clen] = 0;
                        state = 0;
                        if (exact_name) {
                            uint32_t ti = 0;
                            int eq = 1;
                            while (exact_name[ti] && ti < clen) {
                                if (a7c_upcase((uint8_t)exact_name[ti]) != a7c_upcase((uint8_t)name_buf[ti])) {
                                    eq = 0;
                                    break;
                                }
                                ti++;
                            }
                            if (eq && exact_name[ti] == 0 && ti == clen) {
                                out->found = 1;
                                out->is_dir = cur_is_dir;
                                out->no_fat_chain = cur_nfc;
                                out->first_cluster = cur_clus;
                                out->file_size = cur_size;
                                return 1;
                            }
                        } else if (find_bin && !cur_is_dir) {
                            if (name_buf[0] != '.' && name_buf[0] != '_' &&
                                a7c_str_ends_bin_ci(name_buf, clen) &&
                                cur_size >= ZVC_BUNDLE_HDR + ZVC_REC_V1 + 4u &&
                                cur_size <= ZVC_BUNDLE_MAX) {
                                out->found = 1;
                                out->is_dir = 0;
                                out->no_fat_chain = cur_nfc;
                                out->first_cluster = cur_clus;
                                out->file_size = cur_size;
                                return 1;
                            }
                        }
                    }
                } else {
                    state = 0;
                }
            }
        }
        c = a7c_sd_next_cluster(v, c, dir_nfc);
    }
    return 0;
}

static inline int a7c_sd_scan_dir(const A7cSdVol *v, uint32_t dir_c, int dir_nfc,
                                  const char *exact_name, int find_bin, A7cSdDirent *out) {
    if (v->fs_type == A7C_SD_FS_FAT32)
        return a7c_fat32_scan_dir(v, dir_c, exact_name, find_bin, out);
    if (v->fs_type == A7C_SD_FS_EXFAT)
        return a7c_exfat_scan_dir(v, dir_c, dir_nfc, exact_name, find_bin, out);
    return 0;
}

/* Returns 1 if /A7C_OFF exists in root directory of SD card, 0 otherwise. */
static inline int a7c_sd_has_kill_switch(const char *dev_part, const char *dev_raw) {
    A7cSdVol v;
    if (!a7c_sd_open(&v, dev_part, dev_raw)) return 0;
    A7cSdDirent de;
    int hit = a7c_sd_scan_dir(&v, v.root_cluster, 0, "A7C_OFF", 0, &de);
    a7c_sd_close(&v);
    return hit ? 1 : 0;
}

/* Reads first valid ZVLOOK01 .bin from /ZVC/ on SD card into out_buf. Returns bytes read or <0. */
static inline int a7c_sd_read_first_zvc(const char *dev_part, const char *dev_raw,
                                        uint8_t *out_buf, uint32_t max_len) {
    A7cSdVol v;
    if (!a7c_sd_open(&v, dev_part, dev_raw)) return -2;
    A7cSdDirent zvc_dir;
    if (!a7c_sd_scan_dir(&v, v.root_cluster, 0, "ZVC", 0, &zvc_dir) || !zvc_dir.is_dir) {
        a7c_sd_close(&v);
        return -2;
    }
    A7cSdDirent bin_ent;
    if (!a7c_sd_scan_dir(&v, zvc_dir.first_cluster, zvc_dir.no_fat_chain, 0, 1, &bin_ent)) {
        a7c_sd_close(&v);
        return -2;
    }
    int r = a7c_sd_read_chain(&v, bin_ent.first_cluster, bin_ent.file_size,
                              bin_ent.no_fat_chain, out_buf, max_len);
    a7c_sd_close(&v);
    return r;
}

#endif /* A7C_SD_RO_H */
