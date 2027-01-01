/* Clean-room native PS5 save-services driver for SaveGuard Agent (MIT).
 *
 * Independent implementation from interface facts, public documentation and live probes on the
 * test console; no GPL project code is copied.
 *
 * Current scope (development milestone):
 *  - capability probe of console devices and libSceFsInternalForVsh symbols;
 *  - read-only image header inspection;
 *  - copy-only diagnostic: stage an image copy under /data/PS5SaveGuard/tmp/, temporarily elevate
 *    process credentials, mount the copy, read protected PS5PARAM SFO or in-PFS SFO, list files,
 *    unmount, restore credentials and remove staging.
 * No product save, original backup, savedata.db or compatibility DB is modified. Native re-region
 * remains disabled until the disposable-save install/rollback PoC succeeds. */
#include "sg_native.h"
#include "sg_gamedb.h"
#include "sg_json.h"
#include "sg_meta.h"
#include "sg_zip.h"
#include "sg_saves.h"
#include "sg_activity.h"
#include "sg_engine.h"

#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

#include <sqlite3.h>

#include <ps5/kernel.h>

#define SG_NATIVE_TEST_TMP "/data/PS5SaveGuard/tmp"
#define SG_NATIVE_MAX_COPY_BYTES (UINT64_C(1024) * 1024 * 1024)
#define SG_NATIVE_PS5PARAM_MAGIC UINT64_C(0x4D41524150355350)
#define SG_NATIVE_PS5PARAM_BLOB_BYTES 0x8000u
#define SG_NATIVE_MAX_FILES 64

typedef struct {
    uint8_t reserved;
    char *budgetid;
} sg_mount_opt;

typedef struct {
    uint8_t dummy;
} sg_umount_opt;

typedef int (*sg_init_mount_fn)(sg_mount_opt *);
typedef int (*sg_mount_fn)(sg_mount_opt *, const char *, const char *, uint8_t *);
typedef int (*sg_init_umount_fn)(sg_umount_opt *);
typedef int (*sg_umount_fn)(sg_umount_opt *, const char *, int, int);
typedef int (*sg_init_create_fn)(void *);
typedef int (*sg_ppr_create_fn)(void *, const char *, int, uint64_t);
typedef int (*sg_ufs_alloc_fn)(int, uint64_t, uint64_t, void *);

typedef struct {
    void *lib;
    int loaded;
    sg_init_mount_fn init_mount;
    sg_mount_fn mount;
    sg_init_umount_fn init_umount;
    sg_umount_fn umount;
    void *init_create;
    void *ppr_create;
    void *ufs_allocate;
    int init_mount_ok, mount_ok, init_umount_ok, umount_ok;
    int init_create_ok, ppr_create_ok, ufs_allocate_ok;
} sg_native_api;

typedef struct {
    const char *path;
    uint8_t *blob;
    uint32_t size;
    uint64_t *out;
} sg_pfs_param_arg;

typedef struct {
    uint64_t authid;
    uint8_t caps[16];
    uid_t euid;
    int euid_changed;
} sg_cred_save;

static pthread_mutex_t g_native_lock = PTHREAD_MUTEX_INITIALIZER;

typedef struct {
    int active;
    int percent;
    int step;
    int total;
    char stage[32];
} sg_progress_state;
static pthread_mutex_t g_progress_lock = PTHREAD_MUTEX_INITIALIZER;
static sg_progress_state g_progress = {0, 0, 0, 0, "idle"};

static void native_progress_set(int active, const char *stage, int percent, int step, int total) {
    pthread_mutex_lock(&g_progress_lock);
    g_progress.active = active;
    g_progress.percent = percent < 0 ? 0 : (percent > 100 ? 100 : percent);
    g_progress.step = step;
    g_progress.total = total;
    snprintf(g_progress.stage, sizeof(g_progress.stage), "%s", stage ? stage : "");
    pthread_mutex_unlock(&g_progress_lock);
}

void sg_native_progress_json(sbuf *out) {
    sg_progress_state p;
    pthread_mutex_lock(&g_progress_lock);
    p = g_progress;
    pthread_mutex_unlock(&g_progress_lock);
    sbuf_printf(out, "{\"active\":%s,\"percent\":%d,\"step\":%d,\"total\":%d,\"stage\":",
                p.active ? "true" : "false", p.percent, p.step, p.total);
    sbuf_append_json_string(out, p.stage);
    sbuf_putc(out, '}');
}
static sg_native_api g_api;
static int g_api_tried = 0;
static unsigned g_stage_seq = 0;

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

static uint16_t rd16(const uint8_t *p) {
    return (uint16_t)p[0] | (uint16_t)((uint16_t)p[1] << 8);
}

static uint32_t rd32(const uint8_t *p) {
    return (uint32_t)rd16(p) | ((uint32_t)rd16(p + 2) << 16);
}

static uint64_t rd64(const uint8_t *p) {
    return (uint64_t)rd32(p) | ((uint64_t)rd32(p + 4) << 32);
}

static int path_is_chr(const char *path) {
    struct stat st;
    return stat(path, &st) == 0 && S_ISCHR(st.st_mode);
}

static int valid_inspect_path(const char *path) {
    if (!path || !path[0] || strlen(path) >= 512) return 0;
    if (strstr(path, "..") || strchr(path, '\\')) return 0;
    if (strncmp(path, "/data/PS5SaveGuard/", 19) != 0 && strncmp(path, "/mnt/", 5) != 0)
        return 0;
    return 1;
}

static int valid_copy_test_path(const char *path) {
    if (!path || !path[0] || strlen(path) >= 512) return 0;
    if (strstr(path, "..") || strchr(path, '\\')) return 0;
    return strncmp(path, SG_NATIVE_TEST_TMP "/", sizeof(SG_NATIVE_TEST_TMP)) == 0;
}

static void native_api_ensure(void) {
    if (g_api_tried) return;
    g_api_tried = 1;
    memset(&g_api, 0, sizeof(g_api));
    g_api.lib = dlopen("libSceFsInternalForVsh.sprx", RTLD_LAZY);
    if (!g_api.lib) return;
    g_api.loaded = 1;
    g_api.init_mount = (sg_init_mount_fn)dlsym(g_api.lib, "sceFsInitMountSaveDataOpt");
    g_api.mount = (sg_mount_fn)dlsym(g_api.lib, "sceFsMountSaveData");
    g_api.init_umount = (sg_init_umount_fn)dlsym(g_api.lib, "sceFsInitUmountSaveDataOpt");
    g_api.umount = (sg_umount_fn)dlsym(g_api.lib, "sceFsUmountSaveData");
    g_api.init_create = dlsym(g_api.lib, "sceFsInitCreatePfsSaveDataOpt");
    g_api.ppr_create = dlsym(g_api.lib, "sceFsCreatePprPfsSaveDataImage");
    g_api.ufs_allocate = dlsym(g_api.lib, "sceFsUfsAllocateSaveData");
    g_api.init_mount_ok = g_api.init_mount != NULL;
    g_api.mount_ok = g_api.mount != NULL;
    g_api.init_umount_ok = g_api.init_umount != NULL;
    g_api.umount_ok = g_api.umount != NULL;
    g_api.init_create_ok = g_api.init_create != NULL;
    g_api.ppr_create_ok = g_api.ppr_create != NULL;
    g_api.ufs_allocate_ok = g_api.ufs_allocate != NULL;
}

static int native_mount_ready(void) {
    native_api_ensure();
    return g_api.loaded && g_api.init_mount_ok && g_api.mount_ok &&
           g_api.init_umount_ok && g_api.umount_ok;
}

static void cred_elevate(sg_cred_save *s) {
    memset(s, 0, sizeof(*s));
    s->authid = kernel_get_ucred_authid(getpid());
    kernel_get_ucred_caps(getpid(), s->caps);
    s->euid = geteuid();
    if (s->euid != 0) {
        if (seteuid(0) == 0) s->euid_changed = 1;
    }
    kernel_set_ucred_authid(getpid(), UINT64_C(0x4800000000000010));
    uint8_t caps[16];
    memcpy(caps, s->caps, sizeof(caps));
    caps[7] |= 0x40;
    kernel_set_ucred_caps(getpid(), caps);
}

static void cred_restore(const sg_cred_save *s) {
    kernel_set_ucred_caps(getpid(), s->caps);
    kernel_set_ucred_authid(getpid(), s->authid);
    if (s->euid_changed) (void)seteuid(s->euid);
}

/* Try native key unwrap; returns 1 only if a non-zero 32-byte candidate was produced. The key is
 * never logged and is wiped by the caller. On failure the caller uses a zeroed key, which the
 * live tests showed is sufficient for sceFsMountSaveData on the tested images. */
static int native_unwrap_key(const char *image, uint8_t key[32]) {
    memset(key, 0, 32);
    int fd = open(image, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return 0;
    uint8_t head[0x860];
    ssize_t got = pread(fd, head, sizeof(head), 0);
    close(fd);
    if (got != (ssize_t)sizeof(head) || memcmp(head + 0x800, "pfsSKKey", 8) != 0) return 0;
    uint8_t *buf = calloc(1, 0x100);
    if (!buf) return 0;
    memcpy(buf, head + 0x800, 0x60);
    int pfd = open("/dev/pfsmgr", O_RDWR);
    int ok = 0;
    if (pfd >= 0) {
        errno = 0;
        int r = ioctl(pfd, 0xc0845302, buf);
        close(pfd);
        if (r >= 0) {
            int nz = 0;
            for (int i = 0; i < 32; i++) if (buf[0x60 + i]) nz = 1;
            if (nz) {
                memcpy(key, buf + 0x60, 32);
                ok = 1;
            }
        }
    }
    memset(buf, 0, 0x100);
    free(buf);
    return ok;
}

/* Read the protected PS5PARAM blob (decrypted by the console). Returns 1 with a valid blob
 * (magic, SFO size/offset bounds checked), 0 if the device answered without a valid blob, or a
 * negative error code. */
static int native_read_param_blob(const char *image, uint8_t *blob, uint32_t blob_cap,
                                  uint32_t *sfo_size, uint32_t *sfo_off) {
    if (!blob || blob_cap < SG_NATIVE_PS5PARAM_BLOB_BYTES) return -1;
    int fd = open("/dev/pfsctldev", O_RDONLY);
    if (fd < 0) return -1;
    static const unsigned cmd_read[] = {0xC0189111u, 0xC0209116u};
    int result = -1;
    for (int i = 0; i < 2; i++) {
        memset(blob, 0, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        sg_pfs_param_arg arg;
        memset(&arg, 0, sizeof(arg));
        uint64_t out = 0;
        arg.path = image;
        arg.blob = blob;
        arg.size = SG_NATIVE_PS5PARAM_BLOB_BYTES;
        arg.out = &out;
        errno = 0;
        int r = ioctl(fd, cmd_read[i], &arg);
        if (r < 0) continue;
        if (rd64(blob) != SG_NATIVE_PS5PARAM_MAGIC) { result = 0; break; }
        uint32_t ver = rd32(blob + 8);
        uint32_t size = rd32(blob + 12);
        uint32_t off = rd32(blob + 16);
        if (ver != 0 || size < 20 || off < 20 || size > 0x8000 - 20 ||
            (uint64_t)off + size > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            result = -3;
            break;
        }
        if (sfo_size) *sfo_size = size;
        if (sfo_off) *sfo_off = off;
        result = 1;
        break;
    }
    close(fd);
    if (result != 1) memset(blob, 0, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    return result;
}

static int native_write_param_blob(const char *image, const uint8_t *blob) {
    int fd = open("/dev/pfsctldev", O_RDONLY);
    if (fd < 0) return -1;
    static const unsigned cmd_write[] = {0x80189112u, 0x80209118u};
    int result = -1;
    for (int i = 0; i < 2; i++) {
        sg_pfs_param_arg arg;
        memset(&arg, 0, sizeof(arg));
        uint64_t out = 0;
        arg.path = image;
        arg.blob = (uint8_t *)blob;
        arg.size = SG_NATIVE_PS5PARAM_BLOB_BYTES;
        arg.out = &out;
        errno = 0;
        int r = ioctl(fd, cmd_write[i], &arg);
        if (r >= 0) { result = 0; break; }
    }
    close(fd);
    return result;
}

/* Read the protected PS5PARAM blob and extract its SFO. Returns SFO size > 0, 0 if no blob,
 * negative on error. */
static int native_read_protected_sfo(const char *image, uint8_t *sfo, size_t sfo_cap) {
    uint8_t *blob = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    if (!blob) return -1;
    uint32_t size = 0, off = 0;
    int r = native_read_param_blob(image, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &size, &off);
    int result = r;
    if (r == 1) {
        if (size >= sfo_cap || (uint64_t)off + size > SG_NATIVE_PS5PARAM_BLOB_BYTES) result = -3;
        else { memcpy(sfo, blob + off, size); result = (int)size; }
    }
    memset(blob, 0, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    free(blob);
    return result;
}

/* Minimal bounds-checked PSF/SFO field accessors. */
static int sfo_lookup(const uint8_t *sfo, size_t len, const char *want, uint16_t *fmt_out,
                      uint32_t *used_out, uint32_t *max_out, const uint8_t **val_out) {
    if (!sfo || len < 20 || memcmp(sfo, "\0PSF", 4) != 0) return -1;
    uint32_t key_off = rd32(sfo + 8), data_off = rd32(sfo + 12), count = rd32(sfo + 16);
    if (count > 4096 || 20 + (uint64_t)count * 16 > len || key_off < 20 + count * 16 ||
        data_off < key_off || data_off > len) return -1;
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t *e = sfo + 20 + i * 16;
        uint16_t krel = rd16(e), fmt = rd16(e + 2);
        uint32_t used = rd32(e + 4), max = rd32(e + 8), drel = rd32(e + 12);
        uint32_t kpos = key_off + krel;
        if (kpos < key_off || kpos >= data_off || used > max) continue;
        const uint8_t *nul = memchr(sfo + kpos, 0, data_off - kpos);
        if (!nul) continue;
        size_t klen = (size_t)(nul - (sfo + kpos));
        if (klen != strlen(want) || memcmp(sfo + kpos, want, klen) != 0) continue;
        uint64_t voff = (uint64_t)data_off + drel;
        if (voff + used > len) return -1;
        *fmt_out = fmt; *used_out = used; *max_out = max; *val_out = sfo + voff;
        return 1;
    }
    return 0;
}

static int sfo_str(const uint8_t *sfo, size_t len, const char *key, char *out, size_t cap) {
    uint16_t fmt; uint32_t used, max; const uint8_t *val;
    if (cap) out[0] = 0;
    int rc = sfo_lookup(sfo, len, key, &fmt, &used, &max, &val);
    if (rc <= 0) return rc;
    if (fmt != 0x0204) return -1;
    size_t n = 0;
    while (n < used && n + 1 < cap && val[n]) { out[n] = (char)val[n]; n++; }
    if (cap) out[n] = 0;
    return 1;
}

static int sfo_u64(const uint8_t *sfo, size_t len, const char *key, uint64_t *out) {
    uint16_t fmt; uint32_t used, max; const uint8_t *val;
    int rc = sfo_lookup(sfo, len, key, &fmt, &used, &max, &val);
    if (rc <= 0) return rc;
    if ((fmt == 0x0404 || fmt == 0x0004) && used == 4) { *out = rd32(val); return 1; }
    if ((fmt == 0x0404 || fmt == 0x0004) && used == 8) { *out = rd64(val); return 1; }
    return -1;
}

static int valid_title_id(const char *t) {
    if (!t || strlen(t) != 9) return 0;
    if (memcmp(t, "PPSA", 4) != 0 && memcmp(t, "CUSA", 4) != 0) return 0;
    for (int i = 4; i < 9; i++) if (t[i] < '0' || t[i] > '9') return 0;
    return 1;
}

/* Replace every complete 9-byte source Title ID occurrence in an SFO buffer (length preserving)
 * and require the TITLE_ID field to read back as target. */
static int patch_sfo_title(uint8_t *sfo, size_t len, const char *source, const char *target,
                           int *count_out) {
    if (!valid_title_id(source) || !valid_title_id(target) || strcmp(source, target) == 0)
        return -1;
    int count = 0;
    for (size_t i = 0; i + 9 <= len; ) {
        if (memcmp(sfo + i, source, 9) == 0) {
            memcpy(sfo + i, target, 9);
            count++;
            i += 9;
        } else i++;
    }
    if (count == 0) return -1;
    char tid[32] = "";
    if (sfo_str(sfo, len, "TITLE_ID", tid, sizeof(tid)) != 1 || strcmp(tid, target) != 0) return -1;
    if (count_out) *count_out = count;
    return 0;
}

typedef struct {
    char title_id[32];
    char dir[256];
    char format[32];
    char main_title[256];
    char sub_title[256];
    char detail[512];
    uint64_t blocks;
    uint64_t system_blocks;
    uint64_t list_param;
} sg_sfo_meta;

static void sfo_meta_read(const uint8_t *sfo, size_t len, sg_sfo_meta *m) {
    memset(m, 0, sizeof(*m));
    (void)sfo_str(sfo, len, "TITLE_ID", m->title_id, sizeof(m->title_id));
    (void)sfo_str(sfo, len, "SAVEDATA_DIRECTORY", m->dir, sizeof(m->dir));
    (void)sfo_str(sfo, len, "FORMAT", m->format, sizeof(m->format));
    (void)sfo_str(sfo, len, "MAINTITLE", m->main_title, sizeof(m->main_title));
    (void)sfo_str(sfo, len, "SUBTITLE", m->sub_title, sizeof(m->sub_title));
    (void)sfo_str(sfo, len, "DETAIL", m->detail, sizeof(m->detail));
    (void)sfo_u64(sfo, len, "SAVEDATA_BLOCKS", &m->blocks);
    (void)sfo_u64(sfo, len, "SYSTEM_BLOCKS", &m->system_blocks);
    (void)sfo_u64(sfo, len, "SAVEDATA_LIST_PARAM", &m->list_param);
}

static int sfo_meta_preserved(const sg_sfo_meta *a, const sg_sfo_meta *b) {
    return strcmp(a->dir, b->dir) == 0 && strcmp(a->format, b->format) == 0 &&
           strcmp(a->main_title, b->main_title) == 0 && strcmp(a->sub_title, b->sub_title) == 0 &&
           strcmp(a->detail, b->detail) == 0 && a->blocks == b->blocks &&
           a->system_blocks == b->system_blocks && a->list_param == b->list_param;
}

static int read_mounted_sfo(const char *mnt, uint8_t *sfo, size_t cap) {
    char path[768];
    snprintf(path, sizeof(path), "%s/sce_sys/param.sfo", mnt);
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return -1;
    ssize_t n = read(fd, sfo, cap);
    close(fd);
    return n > 0 ? (int)n : -1;
}

static int write_mounted_sfo(const char *mnt, const uint8_t *sfo, size_t len) {
    char path[768];
    snprintf(path, sizeof(path), "%s/sce_sys/param.sfo", mnt);
    int fd = open(path, O_WRONLY | O_TRUNC);
    if (fd < 0) return -1;
    size_t off = 0;
    while (off < len) {
        ssize_t w = write(fd, sfo + off, len - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            close(fd);
            return -1;
        }
        off += (size_t)w;
    }
    if (fsync(fd) != 0) { close(fd); return -1; }
    return close(fd) == 0 ? 0 : -1;
}

static int native_mount_image(const char *image, const char *mnt) {
    uint8_t key[32];
    memset(key, 0, sizeof(key));
    (void)native_unwrap_key(image, key);
    sg_mount_opt mo;
    memset(&mo, 0, sizeof(mo));
    g_api.init_mount(&mo);
    mo.budgetid = "system";
    errno = 0;
    int h = g_api.mount(&mo, image, mnt, key);
    memset(key, 0, sizeof(key));
    return h;
}

static int native_unmount_mnt(const char *mnt) {
    sg_umount_opt uo;
    memset(&uo, 0, sizeof(uo));
    g_api.init_umount(&uo);
    errno = 0;
    return g_api.umount(&uo, mnt, 0, 0);
}

static void json_add_string_field(sbuf *out, const char *name, const char *value, int *first) {
    if (!*first) sbuf_putc(out, ',');
    *first = 0;
    sbuf_puts(out, "\"");
    sbuf_puts(out, name);
    sbuf_puts(out, "\":");
    sbuf_append_json_string(out, value ? value : "");
}

static void json_add_u64_field(sbuf *out, const char *name, uint64_t value, int *first) {
    if (!*first) sbuf_putc(out, ',');
    *first = 0;
    sbuf_printf(out, "\"%s\":%llu", name, (unsigned long long)value);
}

static void sfo_public_fields_json(sbuf *out, const uint8_t *sfo, size_t len) {
    if (!sfo || len < 20 || memcmp(sfo, "\0PSF", 4) != 0) { sbuf_puts(out, "{}"); return; }
    uint32_t key_off = rd32(sfo + 8), data_off = rd32(sfo + 12), count = rd32(sfo + 16);
    if (count > 4096 || 20 + (uint64_t)count * 16 > len || key_off < 20 + count * 16 ||
        data_off < key_off || data_off > len) { sbuf_puts(out, "{}"); return; }
    sbuf_putc(out, '{');
    int first = 1;
    for (uint32_t i = 0; i < count; i++) {
        const uint8_t *e = sfo + 20 + i * 16;
        uint16_t krel = rd16(e), fmt = rd16(e + 2);
        uint32_t used = rd32(e + 4), max = rd32(e + 8), drel = rd32(e + 12);
        uint32_t kpos = key_off + krel;
        if (kpos < key_off || kpos >= data_off || used > max) continue;
        const uint8_t *nul = memchr(sfo + kpos, 0, data_off - kpos);
        if (!nul) continue;
        size_t klen = (size_t)(nul - (sfo + kpos));
        if (klen == 0 || klen > 127) continue;
        char key[128];
        memcpy(key, sfo + kpos, klen); key[klen] = 0;
        if (strcmp(key, "ACCOUNT_ID") == 0 || strcmp(key, "PARAMS") == 0 ||
            strcmp(key, "LINEAGE_ID") == 0) continue;
        uint64_t voff = (uint64_t)data_off + drel;
        if (voff + used > len) continue;
        if (!first) sbuf_putc(out, ',');
        first = 0;
        sbuf_append_json_string(out, key);
        sbuf_putc(out, ':');
        const uint8_t *val = sfo + voff;
        if (fmt == 0x0204) {
            size_t n = used;
            if (n > 200) n = 200;
            char tmp[201];
            size_t j = 0;
            while (j < n && val[j]) { tmp[j] = (char)val[j]; j++; }
            tmp[j] = 0;
            sbuf_append_json_string(out, tmp);
        } else if ((fmt == 0x0404 || fmt == 0x0004) && (used == 4 || used == 8)) {
            sbuf_printf(out, "%llu", (unsigned long long)(used == 8 ? rd64(val) : rd32(val)));
        } else {
            char hex[130]; size_t n = used < 64 ? used : 64, p = 0;
            static const char digits[] = "0123456789abcdef";
            for (size_t j = 0; j < n && p + 2 < sizeof(hex); j++) {
                hex[p++] = digits[val[j] >> 4]; hex[p++] = digits[val[j] & 15];
            }
            hex[p] = 0;
            sbuf_putc(out, '"'); sbuf_puts(out, hex); sbuf_putc(out, '"');
        }
    }
    sbuf_putc(out, '}');
}

static void sfo_metadata_json(sbuf *out, const uint8_t *sfo, size_t len, const char *source) {
    char tid[64] = "", dir[256] = "", fmt[32] = "", main_title[256] = "", sub_title[256] = "",
         detail[512] = "";
    uint64_t blocks = 0, system_blocks = 0, list_param = 0;
    (void)sfo_str(sfo, len, "TITLE_ID", tid, sizeof(tid));
    (void)sfo_str(sfo, len, "SAVEDATA_DIRECTORY", dir, sizeof(dir));
    (void)sfo_str(sfo, len, "FORMAT", fmt, sizeof(fmt));
    (void)sfo_str(sfo, len, "MAINTITLE", main_title, sizeof(main_title));
    (void)sfo_str(sfo, len, "SUBTITLE", sub_title, sizeof(sub_title));
    (void)sfo_str(sfo, len, "DETAIL", detail, sizeof(detail));
    (void)sfo_u64(sfo, len, "SAVEDATA_BLOCKS", &blocks);
    (void)sfo_u64(sfo, len, "SYSTEM_BLOCKS", &system_blocks);
    (void)sfo_u64(sfo, len, "SAVEDATA_LIST_PARAM", &list_param);
    sbuf_puts(out, "\"metadata_source\":");
    sbuf_append_json_string(out, source);
    sbuf_puts(out, ",\"sfo\":{");
    int first = 1;
    json_add_string_field(out, "title_id", tid, &first);
    json_add_string_field(out, "savedata_directory", dir, &first);
    json_add_string_field(out, "format", fmt, &first);
    json_add_string_field(out, "main_title", main_title, &first);
    json_add_string_field(out, "sub_title", sub_title, &first);
    json_add_string_field(out, "detail", detail, &first);
    json_add_u64_field(out, "savedata_blocks", blocks, &first);
    json_add_u64_field(out, "system_blocks", system_blocks, &first);
    json_add_u64_field(out, "savedata_list_param", list_param, &first);
    sbuf_puts(out, ",\"fields\":");
    sfo_public_fields_json(out, sfo, len);
    sbuf_puts(out, "}");
}

typedef struct {
    int count;
} sg_list_ctx;

static void list_files_json(sbuf *out, const char *root, const char *rel, int depth, sg_list_ctx *ctx) {
    if (depth > 6 || ctx->count >= SG_NATIVE_MAX_FILES) return;
    char dirpath[768];
    if (rel && rel[0]) snprintf(dirpath, sizeof(dirpath), "%s/%s", root, rel);
    else snprintf(dirpath, sizeof(dirpath), "%s", root);
    DIR *d = opendir(dirpath);
    if (!d) return;
    struct dirent *e;
    while ((e = readdir(d)) != NULL && ctx->count < SG_NATIVE_MAX_FILES) {
        if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0) continue;
        char relchild[512], full[1024];
        if (rel && rel[0]) snprintf(relchild, sizeof(relchild), "%s/%s", rel, e->d_name);
        else snprintf(relchild, sizeof(relchild), "%s", e->d_name);
        snprintf(full, sizeof(full), "%s/%s", root, relchild);
        struct stat st;
        if (lstat(full, &st) != 0) continue;
        if (S_ISDIR(st.st_mode)) {
            list_files_json(out, root, relchild, depth + 1, ctx);
        } else if (S_ISREG(st.st_mode)) {
            if (ctx->count > 0) sbuf_putc(out, ',');
            sbuf_puts(out, "{\"path\":");
            sbuf_append_json_string(out, relchild);
            sbuf_printf(out, ",\"size\":%llu}", (unsigned long long)st.st_size);
            ctx->count++;
        }
    }
    closedir(d);
}

static int copy_regular_file(const char *src, const char *dst, uint64_t *size_out, char *err,
                             size_t errcap) {
    struct stat st;
    if (lstat(src, &st) != 0 || !S_ISREG(st.st_mode)) {
        snprintf(err, errcap, "source_not_regular_file");
        return -1;
    }
    if ((uint64_t)st.st_size < 0x40 || (uint64_t)st.st_size > SG_NATIVE_MAX_COPY_BYTES) {
        snprintf(err, errcap, "source_size_out_of_range");
        return -1;
    }
    int in = open(src, O_RDONLY | O_NOFOLLOW);
    if (in < 0) { snprintf(err, errcap, "source_open_failed:%d", errno); return -1; }
    int outfd = open(dst, O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (outfd < 0) {
        int e = errno;
        close(in);
        snprintf(err, errcap, "staging_create_failed:%d", e);
        return -1;
    }
    uint8_t *buf = malloc(1024 * 1024);
    int rc = 0;
    uint64_t total = 0;
    if (!buf) { rc = -1; snprintf(err, errcap, "out_of_memory"); }
    while (rc == 0) {
        ssize_t n = read(in, buf, 1024 * 1024);
        if (n < 0) {
            if (errno == EINTR) continue;
            rc = -1; snprintf(err, errcap, "source_read_failed:%d", errno); break;
        }
        if (n == 0) break;
        ssize_t off = 0;
        while (off < n) {
            ssize_t w = write(outfd, buf + off, (size_t)(n - off));
            if (w < 0) {
                if (errno == EINTR) continue;
                rc = -1; snprintf(err, errcap, "staging_write_failed:%d", errno); break;
            }
            off += w;
        }
        total += (uint64_t)n;
        if (total > SG_NATIVE_MAX_COPY_BYTES) { rc = -1; snprintf(err, errcap, "source_too_large"); break; }
    }
    free(buf);
    if (rc == 0 && fsync(outfd) != 0) { rc = -1; snprintf(err, errcap, "staging_fsync_failed:%d", errno); }
    if (close(outfd) != 0 && rc == 0) { rc = -1; snprintf(err, errcap, "staging_close_failed:%d", errno); }
    close(in);
    if (rc != 0) unlink(dst);
    else *size_out = total;
    return rc;
}

/* ------------------------------------------------------------------ */
/* public RPC JSON                                                     */
/* ------------------------------------------------------------------ */

void sg_native_info_json(sbuf *out) {
    static const char *const devices[] = {"/dev/pfsmgr", "/dev/pfsctldev", "/dev/sbl_srv"};
    int dev_ok[3];
    for (int i = 0; i < 3; i++) dev_ok[i] = path_is_chr(devices[i]);
    native_api_ensure();
    int all_symbols = g_api.init_mount_ok && g_api.mount_ok && g_api.init_umount_ok &&
                      g_api.umount_ok && g_api.init_create_ok && g_api.ppr_create_ok &&
                      g_api.ufs_allocate_ok;
    int available = dev_ok[0] && dev_ok[1] && dev_ok[2] && g_api.loaded && all_symbols;

    sbuf_puts(out, "{\"native_reregion_supported\":true,"
                   "\"stage\":\"product_beta_overwrite_snapshot\","
                   "\"implementation\":\"clean-room console services\",");
    sbuf_printf(out, "\"beta_available\":%s,", available ? "true" : "false");
    sbuf_puts(out, "\"devices\":{");
    for (int i = 0; i < 3; i++) {
        if (i) sbuf_putc(out, ',');
        sbuf_printf(out, "\"%s\":{\"present\":%s}", devices[i] + 5, dev_ok[i] ? "true" : "false");
    }
    sbuf_puts(out, "},\"library\":{\"name\":\"libSceFsInternalForVsh.sprx\",");
    sbuf_printf(out, "\"loaded\":%s,\"symbols\":{", g_api.loaded ? "true" : "false");
    sbuf_printf(out, "\"init_mount\":%s,\"mount\":%s,\"init_umount\":%s,\"umount\":%s,"
                     "\"ppr_create\":%s,\"init_create\":%s,\"ufs_allocate\":%s}},",
                g_api.init_mount_ok ? "true" : "false", g_api.mount_ok ? "true" : "false",
                g_api.init_umount_ok ? "true" : "false", g_api.umount_ok ? "true" : "false",
                g_api.ppr_create_ok ? "true" : "false", g_api.init_create_ok ? "true" : "false",
                g_api.ufs_allocate_ok ? "true" : "false");
    sbuf_puts(out, "\"overwrite_supported\":true,\"snapshot_rollback_supported\":true,"
                   "\"notes\":[\"no key extraction\",\"probe does not change credentials\","
                   "\"product flow: native_reregion_backup, optional overwrite with full snapshot\","
                   "\"rollback: rollback_native_reregion\",\"in-game confirmation is never automatic\"]}");
}

int sg_native_inspect_image_json(const char *path, sbuf *out) {
    if (!valid_inspect_path(path)) return -1;
    struct stat st;
    if (lstat(path, &st) != 0 || !S_ISREG(st.st_mode)) return -2;
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return -2;
    uint8_t head[4096];
    ssize_t got = read(fd, head, sizeof(head));
    close(fd);
    if (got < 0x40) return -3;

    uint64_t version = rd64(head);
    uint64_t build = rd64(head + 8);
    uint16_t mode_raw = rd16(head + 0x1c);
    uint32_t block_size = rd32(head + 0x20);
    uint32_t backup_headers = rd32(head + 0x24);
    uint64_t block_count = rd64(head + 0x38);
    int has_fs_ext = got >= 0x36c;
    uint32_t fs_ext = has_fs_ext ? rd32(head + 0x368) : 0;
    uint64_t logical = block_count * (uint64_t)block_size;
    int geom_ok = version == 2 && build == 20130315u &&
                  (block_size == 32768 || block_size == 65536) &&
                  block_count > 0 && logical >= (uint64_t)block_size * 2 &&
                  (!has_fs_ext || fs_ext < block_count);
    int key_magic = got >= 0x808 && memcmp(head + 0x800, "pfsSKKey", 8) == 0;
    int protected_nonzero = 0;
    if (got > 0xc00) {
        size_t end = (size_t)got < 0x1000 ? (size_t)got : 0x1000;
        for (size_t i = 0xc00; i < end; i++) {
            if (head[i]) { protected_nonzero = 1; break; }
        }
    }
    const char *platform = version == 2 ? "PS5" : version == 1 ? "PS4" : "unknown";

    sbuf_puts(out, "{\"ok\":true,\"path\":");
    sbuf_append_json_string(out, path);
    sbuf_printf(out, ",\"size\":%lld,\"version\":%llu,\"platform\":\"%s\",\"build\":%llu,"
                     "\"mode_raw\":%u,\"block_size\":%u,\"backup_header_count\":%u,"
                     "\"block_count\":%llu,\"logical_size\":%llu,\"has_fs_ext\":%s,"
                     "\"fs_ext\":%u,\"sealed_key_magic\":%s,\"protected_blob_nonzero\":%s,"
                     "\"geometry_valid\":%s}",
               (long long)st.st_size, (unsigned long long)version, platform,
               (unsigned long long)build, (unsigned)mode_raw, (unsigned)block_size,
               (unsigned)backup_headers, (unsigned long long)block_count,
               (unsigned long long)logical, has_fs_ext ? "true" : "false", (unsigned)fs_ext,
               key_magic ? "true" : "false", protected_nonzero ? "true" : "false",
               geom_ok ? "true" : "false");
    return 0;
}

int sg_native_inspect_save_copy_json(const char *path, sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_copy_test_path(path)) {
        snprintf(err, errcap, "path_must_be_below_%s", SG_NATIVE_TEST_TMP);
        return -1;
    }
    if (!native_mount_ready()) {
        snprintf(err, errcap, "native_mount_services_unavailable");
        return -2;
    }

    pthread_mutex_lock(&g_native_lock);
    int rc = 0;
    char stage[512] = "", mnt[512] = "";
    int mounted = 0;
    int creds_elevated = 0;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    uint8_t key[32];
    uint8_t sfo[0x8000];
    int sfo_len = 0;
    const char *meta_source = "";
    uint64_t stage_size = 0;
    sg_list_ctx list_ctx = {0};

    mkdir("/data/PS5SaveGuard", 0777);
    mkdir(SG_NATIVE_TEST_TMP, 0777);
    unsigned seq = ++g_stage_seq;
    snprintf(stage, sizeof(stage), "%s/native_stage_%d_%u.img", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    snprintf(mnt, sizeof(mnt), "%s/native_mnt_%d_%u", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    unlink(stage);

    if (copy_regular_file(path, stage, &stage_size, err, errcap) != 0) { rc = -3; goto cleanup; }

    cred_elevate(&cred);
    creds_elevated = 1;

    /* Read protected PS5PARAM SFO before mounting (works on modern CoW saves). */
    sfo_len = native_read_protected_sfo(stage, sfo, sizeof(sfo));
    if (sfo_len > 0) meta_source = "protected_ps5param";

    if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
        snprintf(err, errcap, "mount_dir_failed:%d", errno);
        rc = -4; goto cleanup;
    }
    sg_umount_opt stale;
    memset(&stale, 0, sizeof(stale));
    g_api.init_umount(&stale);
    (void)g_api.umount(&stale, mnt, 0, 0); /* clear a stale mount at our private path only */

    memset(key, 0, sizeof(key));
    (void)native_unwrap_key(stage, key);
    sg_mount_opt mo;
    memset(&mo, 0, sizeof(mo));
    g_api.init_mount(&mo);
    mo.budgetid = "system";
    errno = 0;
    int h = g_api.mount(&mo, stage, mnt, key);
    memset(key, 0, sizeof(key));
    if (h < 0) {
        snprintf(err, errcap, "mount_failed:0x%x(errno=%d)", (unsigned)h, errno);
        rc = -4; goto cleanup;
    }
    mounted = 1;

    if (meta_source[0] == 0) {
        char sfopath[768];
        snprintf(sfopath, sizeof(sfopath), "%s/sce_sys/param.sfo", mnt);
        int sfd = open(sfopath, O_RDONLY | O_NOFOLLOW);
        if (sfd < 0) {
            snprintf(err, errcap, "sfo_open_failed:%d", errno);
            rc = -5; goto unmount_and_cleanup;
        }
        ssize_t n = read(sfd, sfo, sizeof(sfo));
        close(sfd);
        if (n < 20) {
            snprintf(err, errcap, "sfo_read_failed:%d", (int)n);
            rc = -5; goto unmount_and_cleanup;
        }
        sfo_len = (int)n;
        meta_source = "mounted_sce_sys";
    }

    sbuf_puts(out, "{\"ok\":true,\"copy_only\":true,\"source_modified\":false,"
                   "\"staging_copy_removed\":true,\"image_size\":");
    sbuf_printf(out, "%llu,", (unsigned long long)stage_size);
    sfo_metadata_json(out, sfo, (size_t)sfo_len, meta_source);
    sbuf_puts(out, ",\"files\":[");
    list_files_json(out, mnt, "", 0, &list_ctx);
    sbuf_printf(out, "],\"file_count\":%d,\"files_truncated\":%s}",
                list_ctx.count, list_ctx.count >= SG_NATIVE_MAX_FILES ? "true" : "false");

unmount_and_cleanup:
    if (mounted) {
        sg_umount_opt uo;
        memset(&uo, 0, sizeof(uo));
        g_api.init_umount(&uo);
        errno = 0;
        int ur = g_api.umount(&uo, mnt, 0, 0);
        if (ur < 0) {
            if (rc == 0) {
                snprintf(err, errcap, "unmount_failed:0x%x(errno=%d)", (unsigned)ur, errno);
                rc = -6;
            }
            /* Leave staging file untouched if unmount failed; do not unlink under a live mount. */
            mounted = 0;
            goto cleanup_creds;
        }
        mounted = 0;
    }
    if (mnt[0]) rmdir(mnt);
    if (stage[0]) unlink(stage);

cleanup:
    if (rc != 0 && stage[0] && !mounted) unlink(stage);
    if (rc != 0 && mnt[0] && !mounted) rmdir(mnt);
cleanup_creds:
    if (creds_elevated) cred_restore(&cred);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

int sg_native_patch_test_copy_json(const char *path, const char *target_title_id, sbuf *out,
                                   char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_copy_test_path(path)) {
        snprintf(err, errcap, "path_must_be_below_%s", SG_NATIVE_TEST_TMP);
        return -1;
    }
    if (!valid_title_id(target_title_id)) {
        snprintf(err, errcap, "invalid_target_title_id");
        return -1;
    }
    if (!native_mount_ready()) {
        snprintf(err, errcap, "native_mount_services_unavailable");
        return -2;
    }

    pthread_mutex_lock(&g_native_lock);
    int rc = 0;
    char stage[512] = "", mnt[512] = "";
    int mounted = 0, creds_elevated = 0;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    uint8_t *blob = NULL, *sfo_before = NULL, *sfo_after = NULL;
    uint64_t stage_size = 0;
    int before_len = 0, after_len = 0, occurrences = 0, has_blob = 0;
    uint32_t blob_size = 0, blob_off = 0;
    const char *meta_source = "", *finalize_path = "";
    sg_sfo_meta before, after;
    memset(&before, 0, sizeof(before));
    memset(&after, 0, sizeof(after));

    blob = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    sfo_before = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    sfo_after = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    if (!blob || !sfo_before || !sfo_after) {
        snprintf(err, errcap, "out_of_memory");
        rc = -8; goto cleanup_creds;
    }

    mkdir("/data/PS5SaveGuard", 0777);
    mkdir(SG_NATIVE_TEST_TMP, 0777);
    unsigned seq = ++g_stage_seq;
    snprintf(stage, sizeof(stage), "%s/native_patch_stage_%d_%u.img", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    snprintf(mnt, sizeof(mnt), "%s/native_patch_mnt_%d_%u", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    unlink(stage);

    if (copy_regular_file(path, stage, &stage_size, err, errcap) != 0) { rc = -3; goto cleanup_creds; }

    cred_elevate(&cred);
    creds_elevated = 1;

    /* Decide path: protected PS5PARAM blob (CoW/modern) or in-PFS physical SFO. */
    has_blob = native_read_param_blob(stage, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &blob_size, &blob_off);
    if (has_blob == 1) {
        if (blob_size < 20 || blob_off < 20 || (uint64_t)blob_off + blob_size > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            snprintf(err, errcap, "protected_blob_invalid_bounds");
            rc = -5; goto cleanup;
        }
        memcpy(sfo_before, blob + blob_off, blob_size);
        before_len = (int)blob_size;
        meta_source = "protected_ps5param";
        finalize_path = "protected_ps5param_write";
    } else {
        /* No readable protected blob (physical-SFO save; pfsctldev may reject this image):
         * fall back to the real SFO inside the PFS and let validation reject zero placeholders. */
        if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "mount_dir_failed:%d", errno);
            rc = -4; goto cleanup;
        }
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "mount_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        before_len = read_mounted_sfo(mnt, sfo_before, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        if (before_len <= 0) {
            snprintf(err, errcap, "mounted_sfo_read_failed");
            rc = -5; goto cleanup;
        }
        meta_source = "mounted_sce_sys";
        finalize_path = "mounted_sce_sys_write_unmount";
    }
    sfo_meta_read(sfo_before, (size_t)before_len, &before);
    if (!valid_title_id(before.title_id)) {
        snprintf(err, errcap, "source_title_id_missing_or_invalid");
        rc = -5; goto cleanup;
    }
    if (strcmp(before.title_id, target_title_id) == 0) {
        snprintf(err, errcap, "source_and_target_title_id_identical");
        rc = -7; goto cleanup;
    }
    {
        char why[80] = "";
        if (!sg_gamedb_can_reregion(before.title_id, target_title_id, why, sizeof(why))) {
            snprintf(err, errcap, "reregion_pair_rejected:%s", why[0] ? why : "unknown");
            rc = -7; goto cleanup;
        }
    }

    memcpy(sfo_after, sfo_before, (size_t)before_len);
    if (patch_sfo_title(sfo_after, (size_t)before_len, before.title_id, target_title_id, &occurrences) != 0) {
        snprintf(err, errcap, "sfo_title_patch_failed");
        rc = -5; goto cleanup;
    }

    if (has_blob == 1) {
        /* Blob write must happen unmounted; then mount/unmount proves image integrity. */
        memcpy(blob + blob_off, sfo_after, (size_t)before_len);
        if (native_write_param_blob(stage, blob) != 0) {
            snprintf(err, errcap, "protected_blob_write_failed");
            rc = -5; goto cleanup;
        }
        if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "mount_dir_failed:%d", errno);
            rc = -4; goto cleanup;
        }
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "mount_after_patch_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_patch_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
        rmdir(mnt);
        uint32_t vsz = 0, voff = 0;
        int vr = native_read_param_blob(stage, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &vsz, &voff);
        if (vr != 1 || vsz < 20 || (uint64_t)voff + vsz > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            snprintf(err, errcap, "protected_blob_readback_failed:%d", vr);
            rc = -5; goto cleanup;
        }
        memcpy(sfo_after, blob + voff, vsz);
        after_len = (int)vsz;
    } else {
        /* Update the mounted in-PFS SFO, unmount to finalize, remount and read back. */
        if (write_mounted_sfo(mnt, sfo_after, (size_t)before_len) != 0) {
            snprintf(err, errcap, "mounted_sfo_write_failed:%d", errno);
            rc = -5; goto cleanup;
        }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_patch_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "remount_after_patch_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        after_len = read_mounted_sfo(mnt, sfo_after, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        if (after_len <= 0) {
            snprintf(err, errcap, "mounted_sfo_readback_failed");
            rc = -5; goto cleanup;
        }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_readback_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
    }

    sfo_meta_read(sfo_after, (size_t)after_len, &after);
    if (strcmp(after.title_id, target_title_id) != 0) {
        snprintf(err, errcap, "verification_title_id_mismatch");
        rc = -5; goto cleanup;
    }
    if (!sfo_meta_preserved(&before, &after)) {
        snprintf(err, errcap, "verification_metadata_changed_unexpectedly");
        rc = -5; goto cleanup;
    }

    {
        int first = 1;
        sbuf_puts(out, "{\"ok\":true,\"copy_only\":true,\"source_modified\":false,"
                       "\"staging_copy_removed\":true,\"image_size\":");
        sbuf_printf(out, "%llu,\"title_id_before\":", (unsigned long long)stage_size);
        sbuf_append_json_string(out, before.title_id);
        sbuf_puts(out, ",\"target_title_id\":");
        sbuf_append_json_string(out, target_title_id);
        sbuf_printf(out, ",\"occurrences_patched\":%d,\"metadata_source\":", occurrences);
        sbuf_append_json_string(out, meta_source);
        sbuf_puts(out, ",\"finalize_path\":");
        sbuf_append_json_string(out, finalize_path);
        sbuf_puts(out, ",\"verification\":{\"remounted\":true,\"title_id_matches\":true,"
                       "\"metadata_preserved\":true,\"unmount_ok\":true},\"sfo_before\":{");
        json_add_string_field(out, "title_id", before.title_id, &first);
        json_add_string_field(out, "savedata_directory", before.dir, &first);
        json_add_string_field(out, "format", before.format, &first);
        json_add_string_field(out, "main_title", before.main_title, &first);
        json_add_u64_field(out, "savedata_blocks", before.blocks, &first);
        json_add_u64_field(out, "system_blocks", before.system_blocks, &first);
        sbuf_puts(out, "},\"sfo_after\":{");
        first = 1;
        json_add_string_field(out, "title_id", after.title_id, &first);
        json_add_string_field(out, "savedata_directory", after.dir, &first);
        json_add_string_field(out, "format", after.format, &first);
        json_add_string_field(out, "main_title", after.main_title, &first);
        json_add_u64_field(out, "savedata_blocks", after.blocks, &first);
        json_add_u64_field(out, "system_blocks", after.system_blocks, &first);
        sbuf_puts(out, "}}");
    }

cleanup:
    if (mounted) {
        int ur = native_unmount_mnt(mnt);
        if (ur < 0) {
            if (rc == 0) {
                snprintf(err, errcap, "unmount_failed:0x%x(errno=%d)", (unsigned)ur, errno);
                rc = -6;
            }
            /* Do not unlink staging under a still-live mount. */
            mounted = 0;
            goto cleanup_creds;
        }
        mounted = 0;
    }
    if (rc == 0) {
        if (mnt[0]) rmdir(mnt);
        if (stage[0]) unlink(stage);
    } else {
        if (mnt[0]) rmdir(mnt);
        if (stage[0]) unlink(stage);
    }
cleanup_creds:
    if (creds_elevated) cred_restore(&cred);
    if (blob) { memset(blob, 0, SG_NATIVE_PS5PARAM_BLOB_BYTES); free(blob); }
    if (sfo_before) free(sfo_before);
    if (sfo_after) free(sfo_after);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

/* ------------------------------------------------------------------ */
/* disposable-save install / rollback PoC                              */
/* ------------------------------------------------------------------ */

static int normalize_user_hex(const char *in, char out[16], uint32_t *uid_num) {
    if (!in) return -1;
    const char *s = in;
    if (strncmp(s, "user_", 5) == 0) s += 5;
    if (strlen(s) != 8) return -1;
    for (int i = 0; i < 8; i++) {
        char c = s[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')))
            return -1;
    }
    for (int i = 0; i < 8; i++) {
        char c = s[i];
        if (c >= 'A' && c <= 'F') c = (char)(c - 'A' + 'a');
        out[i] = c;
    }
    out[8] = 0;
    *uid_num = (uint32_t)strtoul(out, NULL, 16);
    return 0;
}

static int safe_dir_name(const char *s) {
    if (!s || !s[0] || strlen(s) >= 200) return 0;
    if (strcmp(s, ".") == 0 || strcmp(s, "..") == 0) return 0;
    for (const char *p = s; *p; p++) {
        unsigned char c = (unsigned char)*p;
        if (c < 0x20 || c == '/' || c == '\\' || c == ':' || c == '*' || c == '?' ||
            c == '"' || c == '<' || c == '>' || c == '|') return 0;
    }
    return 1;
}

static void iso_time_now(char out[32]) {
    time_t now = time(NULL);
    struct tm *tm = gmtime(&now);
    if (!tm) { snprintf(out, 32, "1970-01-01T00:00:00.00Z"); return; }
    strftime(out, 32, "%Y-%m-%dT%H:%M:%S.00Z", tm);
}

static void ensure_parent_dirs(const char *path) {
    char tmp[768];
    snprintf(tmp, sizeof(tmp), "%s", path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p != '/') continue;
        *p = 0;
        (void)mkdir(tmp, 0777);
        *p = '/';
    }
}

int sg_native_install_test_copy_json(const char *path, const char *target_title_id,
                                     const char *user_id, sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_copy_test_path(path)) {
        snprintf(err, errcap, "path_must_be_below_%s", SG_NATIVE_TEST_TMP);
        return -1;
    }
    if (!valid_title_id(target_title_id)) {
        snprintf(err, errcap, "invalid_target_title_id");
        return -1;
    }
    char uidhex[16] = "";
    uint32_t uid_num = 0;
    if (normalize_user_hex(user_id, uidhex, &uid_num) != 0) {
        snprintf(err, errcap, "invalid_user_id");
        return -1;
    }
    if (!native_mount_ready()) {
        snprintf(err, errcap, "native_mount_services_unavailable");
        return -2;
    }

    pthread_mutex_lock(&g_native_lock);
    int rc = 0;
    char stage[512] = "", mnt[512] = "", backup_dir[512] = "", backup_db[600] = "";
    char target_dir[600] = "", target_file[800] = "", db_path[512] = "";
    int mounted = 0, creds_elevated = 0, target_dir_created = 0;
    int file_copied = 0, row_inserted = 0, db_open = 0, in_tx = 0, backup_created = 0;
    sqlite3 *db = NULL;
    sqlite3_stmt *st = NULL;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    uint8_t *blob = NULL, *sfo_before = NULL, *sfo_after = NULL;
    uint64_t stage_size = 0, blocks = 0, size_kib = 0, free_blocks = 0, system_blocks = 0;
    uint64_t vfs_free = 0, vfs_blocks = 0;
    int before_len = 0, after_len = 0, occurrences = 0, has_blob = 0;
    uint32_t blob_size = 0, blob_off = 0;
    const char *meta_source = "", *finalize_path = "";
    sg_sfo_meta before, after;
    memset(&before, 0, sizeof(before));
    memset(&after, 0, sizeof(after));
    int64_t account_id = 0, row_id = 0;

    blob = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    sfo_before = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    sfo_after = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    if (!blob || !sfo_before || !sfo_after) {
        snprintf(err, errcap, "out_of_memory");
        rc = -8; goto cleanup_creds;
    }

    mkdir("/data/PS5SaveGuard", 0777);
    mkdir(SG_NATIVE_TEST_TMP, 0777);
    unsigned seq = ++g_stage_seq;
    snprintf(stage, sizeof(stage), "%s/native_install_stage_%d_%u.img", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    snprintf(mnt, sizeof(mnt), "%s/native_install_mnt_%d_%u", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    snprintf(backup_dir, sizeof(backup_dir), "%s/native_install_backup_%d_%u", SG_NATIVE_TEST_TMP, (int)getpid(), seq);
    snprintf(backup_db, sizeof(backup_db), "%s/savedata.db.bak", backup_dir);
    snprintf(target_dir, sizeof(target_dir), "/user/home/%s/savedata_prospero/%s", uidhex, target_title_id);
    snprintf(db_path, sizeof(db_path), "/system_data/savedata_prospero/%s/db/user/savedata.db", uidhex);
    unlink(stage);

    if (copy_regular_file(path, stage, &stage_size, err, errcap) != 0) { rc = -3; goto cleanup_creds; }

    cred_elevate(&cred);
    creds_elevated = 1;

    /* 1. Read metadata, validate pair and patch a copy. */
    has_blob = native_read_param_blob(stage, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &blob_size, &blob_off);
    if (has_blob == 1) {
        if (blob_size < 20 || blob_off < 20 || (uint64_t)blob_off + blob_size > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            snprintf(err, errcap, "protected_blob_invalid_bounds");
            rc = -5; goto cleanup;
        }
        memcpy(sfo_before, blob + blob_off, blob_size);
        before_len = (int)blob_size;
        meta_source = "protected_ps5param";
        finalize_path = "protected_ps5param_write";
    } else {
        if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "mount_dir_failed:%d", errno);
            rc = -4; goto cleanup;
        }
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "mount_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        before_len = read_mounted_sfo(mnt, sfo_before, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        if (before_len <= 0) {
            snprintf(err, errcap, "mounted_sfo_read_failed");
            rc = -5; goto cleanup;
        }
        meta_source = "mounted_sce_sys";
        finalize_path = "mounted_sce_sys_write_unmount";
    }
    sfo_meta_read(sfo_before, (size_t)before_len, &before);
    if (!valid_title_id(before.title_id) || !safe_dir_name(before.dir)) {
        snprintf(err, errcap, "source_title_or_directory_invalid");
        rc = -5; goto cleanup;
    }
    if (strcmp(before.title_id, target_title_id) == 0) {
        snprintf(err, errcap, "source_and_target_title_id_identical");
        rc = -7; goto cleanup;
    }
    {
        char why[80] = "";
        if (!sg_gamedb_can_reregion(before.title_id, target_title_id, why, sizeof(why))) {
            snprintf(err, errcap, "reregion_pair_rejected:%s", why[0] ? why : "unknown");
            rc = -7; goto cleanup;
        }
    }
    memcpy(sfo_after, sfo_before, (size_t)before_len);
    if (patch_sfo_title(sfo_after, (size_t)before_len, before.title_id, target_title_id, &occurrences) != 0) {
        snprintf(err, errcap, "sfo_title_patch_failed");
        rc = -5; goto cleanup;
    }

    /* 2. Finalize and verify on the staged copy. */
    if (has_blob == 1) {
        memcpy(blob + blob_off, sfo_after, (size_t)before_len);
        if (native_write_param_blob(stage, blob) != 0) {
            snprintf(err, errcap, "protected_blob_write_failed");
            rc = -5; goto cleanup;
        }
        if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "mount_dir_failed:%d", errno);
            rc = -4; goto cleanup;
        }
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "mount_after_patch_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        struct statvfs vfs;
        if (statvfs(mnt, &vfs) == 0) { vfs_free = vfs.f_bfree; vfs_blocks = vfs.f_blocks; }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_patch_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
        rmdir(mnt);
        uint32_t vsz = 0, voff = 0;
        int vr = native_read_param_blob(stage, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &vsz, &voff);
        if (vr != 1 || vsz < 20 || (uint64_t)voff + vsz > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            snprintf(err, errcap, "protected_blob_readback_failed:%d", vr);
            rc = -5; goto cleanup;
        }
        memcpy(sfo_after, blob + voff, vsz);
        after_len = (int)vsz;
    } else {
        if (write_mounted_sfo(mnt, sfo_after, (size_t)before_len) != 0) {
            snprintf(err, errcap, "mounted_sfo_write_failed:%d", errno);
            rc = -5; goto cleanup;
        }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_patch_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "remount_after_patch_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        struct statvfs vfs;
        if (statvfs(mnt, &vfs) == 0) { vfs_free = vfs.f_bfree; vfs_blocks = vfs.f_blocks; }
        after_len = read_mounted_sfo(mnt, sfo_after, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        if (after_len <= 0) {
            snprintf(err, errcap, "mounted_sfo_readback_failed");
            rc = -5; goto cleanup;
        }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_readback_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
    }
    sfo_meta_read(sfo_after, (size_t)after_len, &after);
    if (strcmp(after.title_id, target_title_id) != 0 || !sfo_meta_preserved(&before, &after)) {
        snprintf(err, errcap, "verification_failed");
        rc = -5; goto cleanup;
    }

    /* 3. Geometry and DB metadata for the installed row. */
    {
        int ifd = open(stage, O_RDONLY | O_NOFOLLOW);
        uint8_t head[4096];
        if (ifd < 0 || read(ifd, head, sizeof(head)) < 0x36c) {
            if (ifd >= 0) close(ifd);
            snprintf(err, errcap, "final_image_header_unreadable");
            rc = -5; goto cleanup;
        }
        close(ifd);
        uint32_t block_size = rd32(head + 0x20);
        uint64_t block_count = rd64(head + 0x38);
        uint32_t fs_ext = rd32(head + 0x368);
        if (block_size < 32768 || block_size > 65536 || block_count == 0 || fs_ext >= block_count) {
            snprintf(err, errcap, "final_image_geometry_invalid");
            rc = -5; goto cleanup;
        }
        blocks = block_count;
        system_blocks = fs_ext;
        size_kib = block_count * (uint64_t)block_size / 1024;
        free_blocks = (vfs_free <= blocks) ? vfs_free : blocks;
    }

    /* 4. Refuse to overwrite any existing target save file or DB row. */
    snprintf(target_file, sizeof(target_file), "%s/sdimg_%s", target_dir, after.dir);
    struct stat tst;
    if (lstat(target_file, &tst) == 0) {
        snprintf(err, errcap, "target_save_file_already_exists");
        rc = -7; goto cleanup;
    }
    if (lstat(db_path, &tst) != 0 || !S_ISREG(tst.st_mode)) {
        snprintf(err, errcap, "target_savedata_db_missing");
        rc = -5; goto cleanup;
    }
    if (lstat(target_dir, &tst) != 0) target_dir_created = 1;

    /* 5. Back up the target savedata.db before any write. */
    if (mkdir(backup_dir, 0700) != 0) {
        snprintf(err, errcap, "backup_dir_create_failed:%d", errno);
        rc = -8; goto cleanup;
    }
    uint64_t backup_size = 0;
    if (copy_regular_file(db_path, backup_db, &backup_size, err, errcap) != 0) {
        snprintf(err, errcap, "savedata_db_backup_failed");
        rc = -8; goto cleanup;
    }
    backup_created = 1;

    /* 6. Open DB transaction; check row, resolve account id. */
    if (sqlite3_open_v2(db_path, &db, SQLITE_OPEN_READWRITE, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_open_failed");
        rc = -5; goto cleanup;
    }
    db_open = 1;
    sqlite3_busy_timeout(db, 4000);
    if (sqlite3_exec(db, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_begin_failed");
        rc = -5; goto cleanup;
    }
    in_tx = 1;
    if (sqlite3_prepare_v2(db, "SELECT 1 FROM savedata WHERE title_id=?1 AND dir_name=?2 LIMIT 1", -1, &st, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_prepare_failed");
        rc = -5; goto cleanup;
    }
    sqlite3_bind_text(st, 1, target_title_id, -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(st, 2, after.dir, -1, SQLITE_TRANSIENT);
    int row_exists = (sqlite3_step(st) == SQLITE_ROW);
    sqlite3_finalize(st); st = NULL;
    if (row_exists) {
        snprintf(err, errcap, "target_save_db_row_already_exists");
        rc = -7; goto cleanup;
    }
    if (sqlite3_prepare_v2(db, "SELECT account_id FROM savedata WHERE user_id=?1 AND account_id IS NOT NULL LIMIT 1", -1, &st, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_account_query_failed");
        rc = -5; goto cleanup;
    }
    sqlite3_bind_int64(st, 1, (sqlite3_int64)uid_num);
    if (sqlite3_step(st) == SQLITE_ROW) account_id = sqlite3_column_int64(st, 0);
    sqlite3_finalize(st); st = NULL;
    if (account_id == 0) {
        if (sqlite3_prepare_v2(db, "SELECT account_id FROM savedata WHERE account_id IS NOT NULL LIMIT 1", -1, &st, NULL) == SQLITE_OK) {
            if (sqlite3_step(st) == SQLITE_ROW) account_id = sqlite3_column_int64(st, 0);
        }
        sqlite3_finalize(st); st = NULL;
    }
    if (account_id == 0) {
        snprintf(err, errcap, "account_id_unavailable");
        rc = -5; goto cleanup;
    }

    /* 7. Create target dirs and copy the finalized image. */
    ensure_parent_dirs(target_dir);
    if (mkdir(target_dir, 0777) != 0 && errno != EEXIST) {
        snprintf(err, errcap, "target_dir_create_failed:%d", errno);
        rc = -5; goto cleanup;
    }
    uint64_t copied_size = 0;
    if (copy_regular_file(stage, target_file, &copied_size, err, errcap) != 0) {
        snprintf(err, errcap, "target_image_copy_failed");
        rc = -5; goto cleanup;
    }
    file_copied = 1;
    (void)chmod(target_file, 0644);

    /* 8. Insert savedata row inside the open transaction. */
    {
        char mtime[32];
        iso_time_now(mtime);
        static const char *const ins =
            "INSERT INTO savedata (title_id,dir_name,main_title,sub_title,detail,tmp_dir_name,"
            "is_broken,user_param,blocks,free_blocks,size_kib,mtime,fake_broken,account_id,user_id,"
            "faked_owner,cloud_icon_url,cloud_revision,game_title_id,system_blocks) "
            "VALUES (?1,?2,?3,?4,?5,'',0,?6,?7,?8,?9,?10,0,?11,?12,0,'',0,?13,?14)";
        if (sqlite3_prepare_v2(db, ins, -1, &st, NULL) != SQLITE_OK) {
            snprintf(err, errcap, "savedata_db_insert_prepare_failed");
            rc = -5; goto cleanup;
        }
        sqlite3_bind_text(st, 1, target_title_id, -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(st, 2, after.dir, -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(st, 3, after.main_title, -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(st, 4, after.sub_title, -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(st, 5, after.detail, -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(st, 6, (sqlite3_int64)after.list_param);
        sqlite3_bind_int64(st, 7, (sqlite3_int64)blocks);
        sqlite3_bind_int64(st, 8, (sqlite3_int64)free_blocks);
        sqlite3_bind_int64(st, 9, (sqlite3_int64)size_kib);
        sqlite3_bind_text(st, 10, mtime, -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(st, 11, (sqlite3_int64)account_id);
        sqlite3_bind_int64(st, 12, (sqlite3_int64)uid_num);
        sqlite3_bind_text(st, 13, target_title_id, -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(st, 14, (sqlite3_int64)system_blocks);
        if (sqlite3_step(st) != SQLITE_DONE) {
            snprintf(err, errcap, "savedata_db_insert_failed:%d", sqlite3_extended_errcode(db));
            rc = -5; goto cleanup;
        }
        sqlite3_finalize(st); st = NULL;
        row_inserted = 1;
    }
    if (sqlite3_exec(db, "COMMIT", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_commit_failed");
        rc = -5; goto cleanup;
    }
    in_tx = 0;
    row_id = sqlite3_last_insert_rowid(db);
    sqlite3_close(db); db = NULL; db_open = 0;

    {
        int first = 1;
        sbuf_puts(out, "{\"ok\":true,\"installed\":true,\"disposable_test\":true,");
        sbuf_puts(out, "\"target_title_id\":");
        sbuf_append_json_string(out, target_title_id);
        sbuf_puts(out, ",\"user_id\":");
        sbuf_append_json_string(out, uidhex);
        sbuf_puts(out, ",\"dir_name\":");
        sbuf_append_json_string(out, after.dir);
        sbuf_puts(out, ",\"image_path\":");
        sbuf_append_json_string(out, target_file);
        sbuf_printf(out, ",\"row_id\":%lld,\"row_inserted\":true,\"file_installed\":true,"
                         "\"source_modified\":false,\"target_overwritten\":false,"
                         "\"title_id_before\":", (long long)row_id);
        sbuf_append_json_string(out, before.title_id);
        sbuf_printf(out, ",\"occurrences_patched\":%d,\"blocks\":%llu,\"free_blocks\":%llu,"
                         "\"size_kib\":%llu,\"system_blocks\":%llu,"
                         "\"vfs_blocks\":%llu,\"vfs_free\":%llu,"
                         "\"metadata_source\":", occurrences,
                    (unsigned long long)blocks, (unsigned long long)free_blocks,
                    (unsigned long long)size_kib, (unsigned long long)system_blocks,
                    (unsigned long long)vfs_blocks, (unsigned long long)vfs_free);
        sbuf_append_json_string(out, meta_source);
        sbuf_puts(out, ",\"finalize_path\":");
        sbuf_append_json_string(out, finalize_path);
        sbuf_puts(out, ",\"db_backup_path\":");
        sbuf_append_json_string(out, backup_db);
        sbuf_printf(out, ",\"db_backup_bytes\":%llu,\"target_dir_created\":%s,"
                         "\"rollback_hint\":{\"method\":\"rollback_native_test_install\",\"user_id\":\"%s\","
                         "\"target_title_id\":\"%s\",\"dir_name\":",
                    (unsigned long long)backup_size, target_dir_created ? "true" : "false",
                    uidhex, target_title_id);
        sbuf_append_json_string(out, after.dir);
        sbuf_puts(out, "}}");
    }

cleanup:
    if (mounted) {
        if (native_unmount_mnt(mnt) < 0) {
            /* Keep staging file under a live mount; report failure. */
            if (rc == 0) { snprintf(err, errcap, "unmount_failed"); rc = -6; }
            mounted = 0;
            goto cleanup_creds;
        }
        mounted = 0;
    }
    if (rc != 0) {
        if (st) { sqlite3_finalize(st); st = NULL; }
        if (db_open && db) {
            if (in_tx) (void)sqlite3_exec(db, "ROLLBACK", NULL, NULL, NULL);
            sqlite3_close(db); db = NULL; db_open = 0;
        }
        if (file_copied && target_file[0]) unlink(target_file);
        if (target_dir_created && target_dir[0]) rmdir(target_dir);
        if (backup_created && backup_dir[0]) {
            unlink(backup_db);
            rmdir(backup_dir);
        }
    }
    if (mnt[0]) rmdir(mnt);
    if (stage[0]) unlink(stage);
cleanup_creds:
    if (st) sqlite3_finalize(st);
    if (db) sqlite3_close(db);
    if (creds_elevated) cred_restore(&cred);
    if (blob) { memset(blob, 0, SG_NATIVE_PS5PARAM_BLOB_BYTES); free(blob); }
    if (sfo_before) free(sfo_before);
    if (sfo_after) free(sfo_after);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

int sg_native_rollback_test_install_json(const char *target_title_id, const char *user_id,
                                         const char *dir_name, sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_title_id(target_title_id) || !safe_dir_name(dir_name)) {
        snprintf(err, errcap, "invalid_target_or_dir_name");
        return -1;
    }
    char uidhex[16] = "";
    uint32_t uid_num = 0;
    if (normalize_user_hex(user_id, uidhex, &uid_num) != 0) {
        snprintf(err, errcap, "invalid_user_id");
        return -1;
    }
    pthread_mutex_lock(&g_native_lock);
    int rc = 0, creds_elevated = 0, db_open = 0, in_tx = 0, stmt_ok = 0;
    char db_path[512] = "", target_dir[600] = "", target_file[800] = "";
    sqlite3 *db = NULL;
    sqlite3_stmt *st = NULL;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    int row_deleted = 0, file_removed = 0, dir_removed = 0;

    snprintf(db_path, sizeof(db_path), "/system_data/savedata_prospero/%s/db/user/savedata.db", uidhex);
    snprintf(target_dir, sizeof(target_dir), "/user/home/%s/savedata_prospero/%s", uidhex, target_title_id);
    snprintf(target_file, sizeof(target_file), "%s/sdimg_%s", target_dir, dir_name);

    cred_elevate(&cred);
    creds_elevated = 1;

    if (sqlite3_open_v2(db_path, &db, SQLITE_OPEN_READWRITE, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_open_failed");
        rc = -5; goto cleanup;
    }
    db_open = 1;
    sqlite3_busy_timeout(db, 4000);
    if (sqlite3_exec(db, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_begin_failed");
        rc = -5; goto cleanup;
    }
    in_tx = 1;
    if (sqlite3_prepare_v2(db, "DELETE FROM savedata WHERE title_id=?1 AND dir_name=?2", -1, &st, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_delete_prepare_failed");
        rc = -5; goto cleanup;
    }
    stmt_ok = 1;
    sqlite3_bind_text(st, 1, target_title_id, -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(st, 2, dir_name, -1, SQLITE_TRANSIENT);
    if (sqlite3_step(st) != SQLITE_DONE) {
        snprintf(err, errcap, "savedata_db_delete_failed");
        rc = -5; goto cleanup;
    }
    row_deleted = sqlite3_changes(db);
    sqlite3_finalize(st); st = NULL; stmt_ok = 0;
    if (sqlite3_exec(db, "COMMIT", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_commit_failed");
        rc = -5; goto cleanup;
    }
    in_tx = 0;
    sqlite3_close(db); db = NULL; db_open = 0;

    if (unlink(target_file) == 0) file_removed = 1;
    if (rmdir(target_dir) == 0) dir_removed = 1;

    sbuf_puts(out, "{\"ok\":true,\"target_title_id\":");
    sbuf_append_json_string(out, target_title_id);
    sbuf_printf(out, ",\"row_deleted\":%d,\"file_removed\":%s,\"dir_removed\":%s}",
                row_deleted, file_removed ? "true" : "false", dir_removed ? "true" : "false");

cleanup:
    if (stmt_ok && st) sqlite3_finalize(st);
    if (db_open && db) {
        if (in_tx) (void)sqlite3_exec(db, "ROLLBACK", NULL, NULL, NULL);
        sqlite3_close(db);
    }
    if (creds_elevated) cred_restore(&cred);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

/* ------------------------------------------------------------------ */
/* product-level native re-region from a SaveGuard backup (no overwrite yet) */
/* ------------------------------------------------------------------ */

typedef struct {
    char image_path[768];
    char dir_name[256];
    char source_title_id[32];
    char main_title[256];
    char sub_title[256];
    char detail[512];
    uint64_t list_param;
    uint64_t blocks, free_blocks, size_kib, system_blocks;
    int occurrences;
    int64_t row_id;
    const char *metadata_source;
    const char *finalize_path;
} sg_native_slot;

/* Patch/finalize/verify an extracted image copy in place. Caller must have elevated credentials
 * and owns a private mount point path (must not exist or be empty). Leaves the image finalized
 * and unmounted on success. */
static int native_process_image_copy(const char *stage, const char *mnt, const char *target,
                                     sg_native_slot *slot, int *mount_stuck, char *err,
                                     size_t errcap) {
    if (mount_stuck) *mount_stuck = 0;
    memset(slot, 0, sizeof(*slot));
    uint8_t *blob = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    uint8_t *sfo_before = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    uint8_t *sfo_after = calloc(1, SG_NATIVE_PS5PARAM_BLOB_BYTES);
    if (!blob || !sfo_before || !sfo_after) {
        snprintf(err, errcap, "out_of_memory");
        if (blob) free(blob);
        if (sfo_before) free(sfo_before);
        if (sfo_after) free(sfo_after);
        return -8;
    }
    int rc = 0, mounted = 0;
    int before_len = 0, after_len = 0, occurrences = 0, has_blob = 0;
    uint32_t blob_size = 0, blob_off = 0;
    const char *meta_source = "", *finalize_path = "";
    sg_sfo_meta before, after;
    memset(&before, 0, sizeof(before));
    memset(&after, 0, sizeof(after));
    uint64_t vfs_free = 0, vfs_blocks = 0;

    has_blob = native_read_param_blob(stage, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &blob_size, &blob_off);
    if (has_blob == 1) {
        if (blob_size < 20 || blob_off < 20 || (uint64_t)blob_off + blob_size > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            snprintf(err, errcap, "protected_blob_invalid_bounds");
            rc = -5; goto cleanup;
        }
        memcpy(sfo_before, blob + blob_off, blob_size);
        before_len = (int)blob_size;
        meta_source = "protected_ps5param";
        finalize_path = "protected_ps5param_write";
    } else {
        if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "mount_dir_failed:%d", errno);
            rc = -4; goto cleanup;
        }
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "mount_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        before_len = read_mounted_sfo(mnt, sfo_before, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        if (before_len <= 0) {
            snprintf(err, errcap, "mounted_sfo_read_failed");
            rc = -5; goto cleanup;
        }
        meta_source = "mounted_sce_sys";
        finalize_path = "mounted_sce_sys_write_unmount";
    }
    sfo_meta_read(sfo_before, (size_t)before_len, &before);
    if (!valid_title_id(before.title_id) || !safe_dir_name(before.dir)) {
        snprintf(err, errcap, "source_title_or_directory_invalid");
        rc = -5; goto cleanup;
    }
    if (strcmp(before.title_id, target) == 0) {
        snprintf(err, errcap, "source_and_target_title_id_identical");
        rc = -7; goto cleanup;
    }
    {
        char why[80] = "";
        if (!sg_gamedb_can_reregion(before.title_id, target, why, sizeof(why))) {
            snprintf(err, errcap, "reregion_pair_rejected:%s", why[0] ? why : "unknown");
            rc = -7; goto cleanup;
        }
    }
    memcpy(sfo_after, sfo_before, (size_t)before_len);
    if (patch_sfo_title(sfo_after, (size_t)before_len, before.title_id, target, &occurrences) != 0) {
        snprintf(err, errcap, "sfo_title_patch_failed");
        rc = -5; goto cleanup;
    }

    if (has_blob == 1) {
        memcpy(blob + blob_off, sfo_after, (size_t)before_len);
        if (native_write_param_blob(stage, blob) != 0) {
            snprintf(err, errcap, "protected_blob_write_failed");
            rc = -5; goto cleanup;
        }
        if (mkdir(mnt, 0700) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "mount_dir_failed:%d", errno);
            rc = -4; goto cleanup;
        }
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "mount_after_patch_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        struct statvfs vfs;
        if (statvfs(mnt, &vfs) == 0) { vfs_free = vfs.f_bfree; vfs_blocks = vfs.f_blocks; }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_patch_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
        rmdir(mnt);
        uint32_t vsz = 0, voff = 0;
        int vr = native_read_param_blob(stage, blob, SG_NATIVE_PS5PARAM_BLOB_BYTES, &vsz, &voff);
        if (vr != 1 || vsz < 20 || (uint64_t)voff + vsz > SG_NATIVE_PS5PARAM_BLOB_BYTES) {
            snprintf(err, errcap, "protected_blob_readback_failed:%d", vr);
            rc = -5; goto cleanup;
        }
        memcpy(sfo_after, blob + voff, vsz);
        after_len = (int)vsz;
    } else {
        if (write_mounted_sfo(mnt, sfo_after, (size_t)before_len) != 0) {
            snprintf(err, errcap, "mounted_sfo_write_failed:%d", errno);
            rc = -5; goto cleanup;
        }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_patch_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
        int h = native_mount_image(stage, mnt);
        if (h < 0) {
            snprintf(err, errcap, "remount_after_patch_failed:0x%x(errno=%d)", (unsigned)h, errno);
            rc = -4; goto cleanup;
        }
        mounted = 1;
        struct statvfs vfs;
        if (statvfs(mnt, &vfs) == 0) { vfs_free = vfs.f_bfree; vfs_blocks = vfs.f_blocks; }
        after_len = read_mounted_sfo(mnt, sfo_after, SG_NATIVE_PS5PARAM_BLOB_BYTES);
        if (after_len <= 0) {
            snprintf(err, errcap, "mounted_sfo_readback_failed");
            rc = -5; goto cleanup;
        }
        if (native_unmount_mnt(mnt) < 0) {
            snprintf(err, errcap, "unmount_after_readback_failed");
            rc = -6; goto cleanup;
        }
        mounted = 0;
    }
    sfo_meta_read(sfo_after, (size_t)after_len, &after);
    if (strcmp(after.title_id, target) != 0 || !sfo_meta_preserved(&before, &after)) {
        snprintf(err, errcap, "verification_failed");
        rc = -5; goto cleanup;
    }

    {
        int ifd = open(stage, O_RDONLY | O_NOFOLLOW);
        uint8_t head[4096];
        if (ifd < 0 || read(ifd, head, sizeof(head)) < 0x36c) {
            if (ifd >= 0) close(ifd);
            snprintf(err, errcap, "final_image_header_unreadable");
            rc = -5; goto cleanup;
        }
        close(ifd);
        uint32_t block_size = rd32(head + 0x20);
        uint64_t block_count = rd64(head + 0x38);
        uint32_t fs_ext = rd32(head + 0x368);
        if (block_size < 32768 || block_size > 65536 || block_count == 0 || fs_ext >= block_count) {
            snprintf(err, errcap, "final_image_geometry_invalid");
            rc = -5; goto cleanup;
        }
        slot->blocks = block_count;
        slot->system_blocks = fs_ext;
        slot->size_kib = block_count * (uint64_t)block_size / 1024;
        slot->free_blocks = (vfs_free <= slot->blocks) ? vfs_free : slot->blocks;
    }
    snprintf(slot->image_path, sizeof(slot->image_path), "%s", stage);
    snprintf(slot->dir_name, sizeof(slot->dir_name), "%s", after.dir);
    snprintf(slot->source_title_id, sizeof(slot->source_title_id), "%s", before.title_id);
    snprintf(slot->main_title, sizeof(slot->main_title), "%s", after.main_title);
    snprintf(slot->sub_title, sizeof(slot->sub_title), "%s", after.sub_title);
    snprintf(slot->detail, sizeof(slot->detail), "%s", after.detail);
    slot->list_param = after.list_param;
    slot->occurrences = occurrences;
    slot->metadata_source = meta_source;
    slot->finalize_path = finalize_path;

cleanup:
    if (mounted) {
        if (native_unmount_mnt(mnt) == 0) {
            mounted = 0;
            rmdir(mnt);
            if (mount_stuck) *mount_stuck = 0;
        } else {
            if (mount_stuck) *mount_stuck = 1;
            if (rc == 0) { snprintf(err, errcap, "unmount_failed"); rc = -6; }
        }
    } else if (mnt[0]) {
        rmdir(mnt);
    }
    if (blob) { memset(blob, 0, SG_NATIVE_PS5PARAM_BLOB_BYTES); free(blob); }
    free(sfo_before);
    free(sfo_after);
    return rc;
}

static int read_text_small(const char *path, char **out, size_t *out_len) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 131072) {
        close(fd); return -1;
    }
    char *buf = malloc((size_t)st.st_size + 1);
    if (!buf) { close(fd); return -1; }
    size_t off = 0;
    while (off < (size_t)st.st_size) {
        ssize_t n = read(fd, buf + off, (size_t)st.st_size - off);
        if (n < 0) { if (errno == EINTR) continue; free(buf); close(fd); return -1; }
        if (n == 0) break;
        off += (size_t)n;
    }
    close(fd);
    if (off != (size_t)st.st_size) { free(buf); return -1; }
    buf[off] = 0;
    *out = buf;
    if (out_len) *out_len = off;
    return 0;
}

static int slot_name_cmp(const void *a, const void *b) {
    return strcmp((const char *)a, (const char *)b);
}

/* ---- overwrite snapshot helpers ------------------------------------------- */

typedef struct {
    int target_dir_existed;
} sg_snapshot_manifest;

static int copy_tree_count(const char *src, const char *dst, int *count, int depth,
                           char *err, size_t errcap) {
    if (depth > 8) { snprintf(err, errcap, "snapshot_tree_too_deep"); return -1; }
    struct stat st;
    if (lstat(src, &st) != 0 || !S_ISDIR(st.st_mode)) {
        snprintf(err, errcap, "snapshot_source_not_directory");
        return -1;
    }
    if (mkdir(dst, 0700) != 0 && errno != EEXIST) {
        snprintf(err, errcap, "snapshot_dir_create_failed:%d", errno);
        return -1;
    }
    DIR *d = opendir(src);
    if (!d) { snprintf(err, errcap, "snapshot_dir_open_failed:%d", errno); return -1; }
    int rc = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char sp[1200], dp[1200];
        if (snprintf(sp, sizeof(sp), "%s/%s", src, de->d_name) >= (int)sizeof(sp) ||
            snprintf(dp, sizeof(dp), "%s/%s", dst, de->d_name) >= (int)sizeof(dp)) {
            snprintf(err, errcap, "snapshot_path_too_long");
            rc = -1; break;
        }
        struct stat cst;
        if (lstat(sp, &cst) != 0) {
            snprintf(err, errcap, "snapshot_source_stat_failed:%d", errno);
            rc = -1; break;
        }
        if (S_ISDIR(cst.st_mode)) {
            if (copy_tree_count(sp, dp, count, depth + 1, err, errcap) != 0) { rc = -1; break; }
        } else if (S_ISREG(cst.st_mode)) {
            if (sg_copy_file(sp, dp, 0644, NULL) != 0) {
                snprintf(err, errcap, "snapshot_file_copy_failed:%d", errno);
                rc = -1; break;
            }
            (*count)++;
        }
    }
    closedir(d);
    return rc;
}

static int write_snapshot_manifest(const char *dir, const char *backup_id, const char *target,
                                   const char *uidhex, int target_dir_existed, const char *created_at,
                                   char *err, size_t errcap) {
    char path[700], js[768];
    snprintf(path, sizeof(path), "%s/manifest.json", dir);
    snprintf(js, sizeof(js),
             "{\"schema\":1,\"kind\":\"native_reregion_snapshot\",\"target_title_id\":\"%s\","
             "\"user_id\":\"%s\",\"backup_id\":\"%s\",\"created_at\":\"%s\","
             "\"target_dir_existed\":%s}\n",
             target, uidhex, backup_id, created_at, target_dir_existed ? "true" : "false");
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (fd < 0) { snprintf(err, errcap, "snapshot_manifest_create_failed:%d", errno); return -1; }
    size_t len = strlen(js), off = 0;
    int rc = 0;
    while (off < len) {
        ssize_t w = write(fd, js + off, len - off);
        if (w < 0) { if (errno == EINTR) continue; rc = -1; break; }
        off += (size_t)w;
    }
    if (rc == 0 && fsync(fd) != 0) rc = -1;
    int saved = errno;
    close(fd);
    if (rc != 0) { unlink(path); snprintf(err, errcap, "snapshot_manifest_write_failed:%d", saved); }
    return rc;
}

static int read_snapshot_manifest(const char *snap_dir, const char *target, const char *uidhex,
                                  sg_snapshot_manifest *out, char *err, size_t errcap) {
    memset(out, 0, sizeof(*out));
    char path[700];
    snprintf(path, sizeof(path), "%s/manifest.json", snap_dir);
    char *txt = NULL;
    if (read_text_small(path, &txt, NULL) != 0) {
        snprintf(err, errcap, "snapshot_manifest_unreadable");
        return -1;
    }
    char jerr[128] = "";
    jval *root = sg_json_parse(txt, jerr, sizeof(jerr));
    free(txt);
    if (!root) { snprintf(err, errcap, "snapshot_manifest_invalid"); return -1; }
    const char *kind = sg_jstr(sg_jget(root, "kind"));
    const char *t = sg_jstr(sg_jget(root, "target_title_id"));
    const char *u = sg_jstr(sg_jget(root, "user_id"));
    if (!kind || strcmp(kind, "native_reregion_snapshot") != 0 ||
        !t || strcmp(t, target) != 0 || !u || strcmp(u, uidhex) != 0) {
        sg_json_free(root);
        snprintf(err, errcap, "snapshot_manifest_mismatch");
        return -1;
    }
    out->target_dir_existed = sg_jbool(sg_jget(root, "target_dir_existed"), 0);
    sg_json_free(root);
    return 0;
}

static int restore_savedata_rows(const char *snap_db, const char *db_path, const char *target_title_id,
                                 int *deleted, int *inserted, char *err, size_t errcap) {
    *deleted = 0; *inserted = 0;
    sqlite3 *cur = NULL, *snap = NULL;
    sqlite3_stmt *del = NULL, *sel = NULL, *ins = NULL, *chk = NULL;
    int rc = 0, in_tx = 0;
    if (sqlite3_open_v2(db_path, &cur, SQLITE_OPEN_READWRITE, NULL) != SQLITE_OK || !cur) {
        snprintf(err, errcap, "savedata_db_open_failed");
        rc = -5; goto done;
    }
    sqlite3_busy_timeout(cur, 4000);
    if (sqlite3_open_v2(snap_db, &snap, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK || !snap) {
        snprintf(err, errcap, "snapshot_db_open_failed");
        rc = -5; goto done;
    }
    if (sqlite3_exec(cur, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_begin_failed");
        rc = -5; goto done;
    }
    in_tx = 1;
    if (sqlite3_prepare_v2(cur, "DELETE FROM savedata WHERE title_id=?1", -1, &del, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_delete_prepare_failed");
        rc = -5; goto done;
    }
    sqlite3_bind_text(del, 1, target_title_id, -1, SQLITE_TRANSIENT);
    if (sqlite3_step(del) != SQLITE_DONE) {
        snprintf(err, errcap, "savedata_db_delete_failed");
        rc = -5; goto done;
    }
    *deleted = sqlite3_changes(cur);
    sqlite3_finalize(del); del = NULL;

    static const char *const sel_sql =
        "SELECT id,title_id,dir_name,main_title,sub_title,detail,tmp_dir_name,is_broken,user_param,"
        "blocks,free_blocks,size_kib,mtime,fake_broken,account_id,user_id,faked_owner,cloud_icon_url,"
        "cloud_revision,game_title_id,system_blocks,convert_performance,account_id_in_usb_path"
        " FROM savedata WHERE title_id=?1 ORDER BY id";
    static const char *const ins_sql =
        "INSERT INTO savedata (id,title_id,dir_name,main_title,sub_title,detail,tmp_dir_name,is_broken,"
        "user_param,blocks,free_blocks,size_kib,mtime,fake_broken,account_id,user_id,faked_owner,"
        "cloud_icon_url,cloud_revision,game_title_id,system_blocks,convert_performance,"
        "account_id_in_usb_path) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16,?17,"
        "?18,?19,?20,?21,?22,?23)";
    if (sqlite3_prepare_v2(snap, sel_sql, -1, &sel, NULL) != SQLITE_OK ||
        sqlite3_prepare_v2(cur, ins_sql, -1, &ins, NULL) != SQLITE_OK ||
        sqlite3_prepare_v2(cur, "SELECT title_id FROM savedata WHERE id=?1", -1, &chk, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "snapshot_db_prepare_failed");
        rc = -5; goto done;
    }
    sqlite3_bind_text(sel, 1, target_title_id, -1, SQLITE_TRANSIENT);
    int step;
    while ((step = sqlite3_step(sel)) == SQLITE_ROW) {
        sqlite3_int64 id = sqlite3_column_int64(sel, 0);
        sqlite3_reset(chk);
        sqlite3_clear_bindings(chk);
        sqlite3_bind_int64(chk, 1, id);
        if (sqlite3_step(chk) == SQLITE_ROW) {
            snprintf(err, errcap, "snapshot_row_id_conflict:%lld", (long long)id);
            rc = -5; goto done;
        }
        sqlite3_reset(ins);
        sqlite3_clear_bindings(ins);
        for (int i = 0; i < 23; i++) {
            int p = i + 1;
            if (sqlite3_column_type(sel, i) == SQLITE_NULL) {
                sqlite3_bind_null(ins, p);
            } else if (i == 0 || i == 7 || i == 8 || i == 9 || i == 10 || i == 11 || i == 13 ||
                       i == 14 || i == 15 || i == 16 || i == 18 || i == 20 || i == 21) {
                sqlite3_bind_int64(ins, p, sqlite3_column_int64(sel, i));
            } else {
                sqlite3_bind_text(ins, p, (const char *)sqlite3_column_text(sel, i), -1, SQLITE_TRANSIENT);
            }
        }
        if (sqlite3_step(ins) != SQLITE_DONE) {
            snprintf(err, errcap, "snapshot_row_insert_failed:%d", sqlite3_extended_errcode(cur));
            rc = -5; goto done;
        }
        (*inserted)++;
    }
    if (step != SQLITE_DONE) {
        snprintf(err, errcap, "snapshot_row_read_failed");
        rc = -5; goto done;
    }
    if (sqlite3_exec(cur, "COMMIT", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_commit_failed");
        rc = -5; goto done;
    }
    in_tx = 0;

done:
    if (del) sqlite3_finalize(del);
    if (sel) sqlite3_finalize(sel);
    if (ins) sqlite3_finalize(ins);
    if (chk) sqlite3_finalize(chk);
    if (cur) {
        if (in_tx) (void)sqlite3_exec(cur, "ROLLBACK", NULL, NULL, NULL);
        sqlite3_close(cur);
    }
    if (snap) sqlite3_close(snap);
    return rc;
}

/* Restore target save rows and target directory from a snapshot. Caller holds g_native_lock and
 * elevated credentials. */
static int snapshot_restore_locked(const char *snap_dir, const char *uidhex, const char *target,
                                   const sg_snapshot_manifest *mf, int *rows_deleted,
                                   int *rows_restored, int *files_restored, char *err, size_t errcap) {
    char snap_db[700], db_path[512], target_dir[600], snap_files[700];
    snprintf(snap_db, sizeof(snap_db), "%s/savedata.db.bak", snap_dir);
    snprintf(db_path, sizeof(db_path), "/system_data/savedata_prospero/%s/db/user/savedata.db", uidhex);
    snprintf(target_dir, sizeof(target_dir), "/user/home/%s/savedata_prospero/%s", uidhex, target);
    snprintf(snap_files, sizeof(snap_files), "%s/target_files", snap_dir);
    *rows_deleted = 0; *rows_restored = 0; *files_restored = 0;
    if (restore_savedata_rows(snap_db, db_path, target, rows_deleted, rows_restored, err, errcap) != 0)
        return -1;
    if (sg_remove_tree(target_dir) != 0) {
        snprintf(err, errcap, "snapshot_target_dir_remove_failed:%d", errno);
        return -1;
    }
    int fcount = 0;
    if (mf->target_dir_existed) {
        if (mkdir(target_dir, 0777) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "snapshot_target_dir_create_failed:%d", errno);
            return -1;
        }
        if (!sg_is_dir(snap_files)) {
            snprintf(err, errcap, "snapshot_target_files_missing");
            return -1;
        }
        if (copy_tree_count(snap_files, target_dir, &fcount, 0, err, errcap) != 0) return -1;
        (void)chmod(target_dir, 0777);
    }
    *files_restored = fcount;
    return 0;
}

static int count_target_rows(const char *db_path, const char *target, int *count, char *err, size_t errcap) {
    *count = 0;
    sqlite3 *db = NULL;
    if (sqlite3_open_v2(db_path, &db, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK || !db) {
        if (db) sqlite3_close(db);
        snprintf(err, errcap, "savedata_db_open_failed");
        return -1;
    }
    sqlite3_busy_timeout(db, 4000);
    sqlite3_stmt *q = NULL;
    int rc = 0;
    if (sqlite3_prepare_v2(db, "SELECT COUNT(*) FROM savedata WHERE title_id=?1", -1, &q, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_prepare_failed");
        rc = -1;
    } else {
        sqlite3_bind_text(q, 1, target, -1, SQLITE_TRANSIENT);
        if (sqlite3_step(q) == SQLITE_ROW) *count = sqlite3_column_int(q, 0);
        else { snprintf(err, errcap, "savedata_db_query_failed"); rc = -1; }
    }
    if (q) sqlite3_finalize(q);
    sqlite3_close(db);
    return rc;
}

int sg_native_reregion_backup_json(const char *backup_id, const char *target_title_id, int overwrite,
                                   sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!backup_id || !sg_safe_component(backup_id) || strlen(backup_id) >= 32) {
        snprintf(err, errcap, "invalid_backup_id");
        return -1;
    }
    if (!valid_title_id(target_title_id)) {
        snprintf(err, errcap, "invalid_target_title_id");
        return -1;
    }
    if (!native_mount_ready()) {
        snprintf(err, errcap, "native_mount_services_unavailable");
        return -2;
    }

    char meta_path[512], zip_path[512];
    snprintf(meta_path, sizeof(meta_path), "/data/PS5SaveGuard/backups/%s/meta.json", backup_id);
    snprintf(zip_path, sizeof(zip_path), "/data/PS5SaveGuard/backups/%s/payload.zip", backup_id);

    /* Read and validate backup metadata outside the native lock. */
    char *meta_text = NULL;
    if (read_text_small(meta_path, &meta_text, NULL) != 0) {
        snprintf(err, errcap, "backup_meta_unreadable");
        return -3;
    }
    char jerr[128] = "";
    jval *meta_root = sg_json_parse(meta_text, jerr, sizeof(jerr));
    free(meta_text);
    if (!meta_root) {
        snprintf(err, errcap, "backup_meta_invalid");
        return -3;
    }
    sg_meta meta;
    memset(&meta, 0, sizeof(meta));
    if (sg_meta_from_json(meta_root, &meta) != 0) {
        sg_json_free(meta_root);
        snprintf(err, errcap, "backup_meta_invalid");
        return -3;
    }
    sg_json_free(meta_root);
    if (strcmp(meta.platform, "PS5") != 0) {
        snprintf(err, errcap, "only_ps5_backups_supported");
        return -1;
    }
    if (strcmp(meta.integrity_status, "verified") != 0) {
        snprintf(err, errcap, "backup_not_verified:%s", meta.integrity_status[0] ? meta.integrity_status : "unknown");
        return -3;
    }
    char uidhex[16] = "";
    uint32_t uid_num = 0;
    if (normalize_user_hex(meta.user_id, uidhex, &uid_num) != 0) {
        snprintf(err, errcap, "backup_user_id_invalid");
        return -3;
    }
    if (!sg_is_file(zip_path)) {
        snprintf(err, errcap, "backup_zip_missing");
        return -3;
    }
    if (sg_activity_is_running(target_title_id)) {
        snprintf(err, errcap, "target_game_running");
        return -7;
    }

    pthread_mutex_lock(&g_native_lock);
    native_progress_set(1, "prepare", 2, 0, 0);
    int rc = 0, creds_elevated = 0, stage_created = 0, target_dir_created = 0;
    int file_copied_count = 0, db_open = 0, in_tx = 0, mount_stuck = 0;
    int safety_created = 0, snapshot_created = 0, target_dir_existed = 0;
    int existing_rows = 0, overwrite_needed = 0, target_modified = 0;
    int old_rows_removed = 0, old_files_snapshotted = 0, tmp_files_count = 0;
    unsigned tmp_token = 0;
    char stage_root[512] = "", target_dir[600] = "", db_path[512] = "", safety_dir[512] = "";
    char safety_db[600] = "", target_file[800] = "", tmp_target_file[900] = "";
    char src_dir[700] = "";
    char names[32][128];
    int primary_count = 0, mirror_count = 0, installed_count = 0;
    sg_native_slot slots[32];
    memset(slots, 0, sizeof(slots));
    sg_snapshot_manifest snap_manifest;
    memset(&snap_manifest, 0, sizeof(snap_manifest));
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    sqlite3 *db = NULL;
    sqlite3_stmt *st = NULL;
    int64_t account_id = 0;
    uint64_t backup_size = 0;

    native_progress_set(1, "extract", 5, 0, 0);
    if (sg_zip_test(zip_path) != 0) {
        snprintf(err, errcap, "backup_zip_invalid");
        rc = -3; goto cleanup_creds;
    }
    if (sg_tmp_path(stage_root, sizeof(stage_root), "reregion_", "") != 0 ||
        sg_mkdir_p(stage_root, 0700) != 0) {
        snprintf(err, errcap, "staging_create_failed");
        rc = -8; goto cleanup_creds;
    }
    stage_created = 1;
    {
        long long xfiles = 0, xbytes = 0;
        char comment[512] = "";
        if (sg_zip_extract(zip_path, stage_root, comment, sizeof(comment), &xfiles, &xbytes) != 0) {
            snprintf(err, errcap, "backup_extract_failed");
            rc = -3; goto cleanup_creds;
        }
    }
    native_progress_set(1, "extract", 10, 0, 0);
    snprintf(src_dir, sizeof(src_dir), "%s/%s", stage_root, meta.title_id[0] ? meta.title_id : meta.save_title_id);
    if (!sg_is_dir(src_dir) && meta.save_title_id[0] && strcmp(meta.title_id, meta.save_title_id) != 0)
        snprintf(src_dir, sizeof(src_dir), "%s/%s", stage_root, meta.save_title_id);
    if (!sg_is_dir(src_dir)) {
        snprintf(err, errcap, "backup_save_directory_missing");
        rc = -3; goto cleanup_creds;
    }
    {
        DIR *d = opendir(src_dir);
        if (!d) { snprintf(err, errcap, "backup_save_directory_unreadable"); rc = -3; goto cleanup_creds; }
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (strncmp(de->d_name, "sdimg_", 6) != 0) continue;
            char full[1024];
            snprintf(full, sizeof(full), "%s/%s", src_dir, de->d_name);
            struct stat stt;
            if (lstat(full, &stt) != 0 || !S_ISREG(stt.st_mode)) continue;
            if (strncmp(de->d_name, "sdimg_sce_bu_", 13) == 0) { mirror_count++; continue; }
            if (primary_count >= 32) { closedir(d); snprintf(err, errcap, "too_many_save_slots"); rc = -3; goto cleanup_creds; }
            snprintf(names[primary_count], sizeof(names[primary_count]), "%s", de->d_name);
            primary_count++;
        }
        closedir(d);
    }
    if (primary_count == 0) {
        snprintf(err, errcap, "backup_has_no_primary_save_image");
        rc = -3; goto cleanup_creds;
    }
    qsort(names, (size_t)primary_count, sizeof(names[0]), slot_name_cmp);
    snprintf(target_dir, sizeof(target_dir), "/user/home/%s/savedata_prospero/%s", uidhex, target_title_id);
    snprintf(db_path, sizeof(db_path), "/system_data/savedata_prospero/%s/db/user/savedata.db", uidhex);

    cred_elevate(&cred);
    creds_elevated = 1;

    /* Existing target saves require explicit overwrite and a full snapshot. */
    {
        struct stat tst;
        if (lstat(target_dir, &tst) == 0) {
            if (!S_ISDIR(tst.st_mode)) {
                snprintf(err, errcap, "target_save_path_not_directory");
                rc = -7; goto cleanup;
            }
            target_dir_existed = 1;
        }
        if (lstat(db_path, &tst) != 0 || !S_ISREG(tst.st_mode)) {
            snprintf(err, errcap, "target_savedata_db_missing");
            rc = -5; goto cleanup;
        }
        if (count_target_rows(db_path, target_title_id, &existing_rows, err, errcap) != 0) {
            rc = -5; goto cleanup;
        }
        overwrite_needed = target_dir_existed || existing_rows > 0;
        if (overwrite_needed && !overwrite) {
            if (target_dir_existed)
                snprintf(err, errcap, "target_save_exists:overwrite_required");
            else
                snprintf(err, errcap, "target_save_db_row_exists:overwrite_required");
            rc = -7; goto cleanup;
        }
    }

    /* Process all primary images on copies before touching the target. */
    for (int i = 0; i < primary_count; i++) {
        char img_path[1024], mnt[512];
        native_progress_set(1, "patch", 12 + (i * 43) / primary_count, i + 1, primary_count);
        snprintf(img_path, sizeof(img_path), "%s/%s", src_dir, names[i]);
        snprintf(mnt, sizeof(mnt), "%s/native_reregion_mnt_%d_%u_%d", SG_NATIVE_TEST_TMP,
                 (int)getpid(), ++g_stage_seq, i);
        rc = native_process_image_copy(img_path, mnt, target_title_id, &slots[i], &mount_stuck, err, errcap);
        if (rc != 0) goto cleanup;
        for (int j = 0; j < i; j++) {
            if (strcmp(slots[j].dir_name, slots[i].dir_name) == 0) {
                snprintf(err, errcap, "duplicate_save_directory_in_backup:%s", slots[i].dir_name);
                rc = -3; goto cleanup;
            }
        }
    }

    /* Open DB, verify target rows absent, resolve account id. */
    if (sqlite3_open_v2(db_path, &db, SQLITE_OPEN_READWRITE, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_open_failed");
        rc = -5; goto cleanup;
    }
    db_open = 1;
    sqlite3_busy_timeout(db, 4000);
    if (sqlite3_exec(db, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_begin_failed");
        rc = -5; goto cleanup;
    }
    in_tx = 1;
    if (sqlite3_prepare_v2(db, "SELECT 1 FROM savedata WHERE title_id=?1 LIMIT 1", -1, &st, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_prepare_failed");
        rc = -5; goto cleanup;
    }
    sqlite3_bind_text(st, 1, target_title_id, -1, SQLITE_TRANSIENT);
    int row_exists = (sqlite3_step(st) == SQLITE_ROW);
    sqlite3_finalize(st); st = NULL;
    if (row_exists && !overwrite) {
        snprintf(err, errcap, "target_save_db_row_exists:overwrite_required");
        rc = -7; goto cleanup;
    }
    if (sqlite3_prepare_v2(db, "SELECT account_id FROM savedata WHERE user_id=?1 AND account_id IS NOT NULL LIMIT 1", -1, &st, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_account_query_failed");
        rc = -5; goto cleanup;
    }
    sqlite3_bind_int64(st, 1, (sqlite3_int64)uid_num);
    if (sqlite3_step(st) == SQLITE_ROW) account_id = sqlite3_column_int64(st, 0);
    sqlite3_finalize(st); st = NULL;
    if (account_id == 0) {
        if (sqlite3_prepare_v2(db, "SELECT account_id FROM savedata WHERE account_id IS NOT NULL LIMIT 1", -1, &st, NULL) == SQLITE_OK) {
            if (sqlite3_step(st) == SQLITE_ROW) account_id = sqlite3_column_int64(st, 0);
        }
        sqlite3_finalize(st); st = NULL;
    }
    if (account_id == 0) {
        snprintf(err, errcap, "account_id_unavailable");
        rc = -5; goto cleanup;
    }

    native_progress_set(1, "snapshot", 58, primary_count, primary_count);
    /* Persistent safety snapshot: full savedata.db + existing target files + manifest. */
    snprintf(safety_dir, sizeof(safety_dir), "/data/PS5SaveGuard/reregion_safety/%s_%d_%u",
             target_title_id, (int)getpid(), ++g_stage_seq);
    snprintf(safety_db, sizeof(safety_db), "%s/savedata.db.bak", safety_dir);
    ensure_parent_dirs(safety_dir);
    if (mkdir("/data/PS5SaveGuard/reregion_safety", 0777) != 0 && errno != EEXIST) {
        snprintf(err, errcap, "safety_dir_create_failed:%d", errno);
        rc = -8; goto cleanup;
    }
    if (mkdir(safety_dir, 0700) != 0) {
        snprintf(err, errcap, "safety_dir_create_failed:%d", errno);
        rc = -8; goto cleanup;
    }
    safety_created = 1;
    if (copy_regular_file(db_path, safety_db, &backup_size, err, errcap) != 0) {
        snprintf(err, errcap, "savedata_db_backup_failed");
        rc = -8; goto cleanup;
    }
    snap_manifest.target_dir_existed = target_dir_existed;
    if (target_dir_existed) {
        char snap_files[700];
        snprintf(snap_files, sizeof(snap_files), "%s/target_files", safety_dir);
        if (copy_tree_count(target_dir, snap_files, &old_files_snapshotted, 0, err, errcap) != 0) {
            rc = -8; goto cleanup;
        }
    }
    {
        char created_at[32];
        iso_time_now(created_at);
        if (write_snapshot_manifest(safety_dir, backup_id, target_title_id, uidhex,
                                    target_dir_existed, created_at, err, errcap) != 0) {
            rc = -8; goto cleanup;
        }
    }
    snapshot_created = 1;

    native_progress_set(1, "install", 72, 0, primary_count);
    /* Create target dir if absent, and stage all new images as temp files next to the finals. */
    ensure_parent_dirs(target_dir);
    if (!target_dir_existed) {
        if (mkdir(target_dir, 0777) != 0) {
            snprintf(err, errcap, "target_dir_create_failed:%d", errno);
            rc = -5; goto cleanup;
        }
        target_dir_created = 1;
    }
    tmp_token = ++g_stage_seq;
    for (int i = 0; i < primary_count; i++) {
        snprintf(tmp_target_file, sizeof(tmp_target_file), "%s/.sg_new_%u_sdimg_%s",
                 target_dir, tmp_token, slots[i].dir_name);
        uint64_t csize = 0;
        if (copy_regular_file(slots[i].image_path, tmp_target_file, &csize, err, errcap) != 0) {
            char cerr[96];
            snprintf(cerr, sizeof(cerr), "%s", err);
            snprintf(err, errcap, "target_image_copy_failed:%s:%s", slots[i].dir_name, cerr);
            rc = -5; goto cleanup;
        }
        (void)chmod(tmp_target_file, 0644);
        tmp_files_count++;
    }

    /* Replace existing target rows inside the same transaction when overwriting. */
    if (overwrite) {
        if (sqlite3_prepare_v2(db, "DELETE FROM savedata WHERE title_id=?1", -1, &st, NULL) != SQLITE_OK) {
            snprintf(err, errcap, "savedata_db_delete_prepare_failed");
            rc = -5; goto cleanup;
        }
        sqlite3_bind_text(st, 1, target_title_id, -1, SQLITE_TRANSIENT);
        if (sqlite3_step(st) != SQLITE_DONE) {
            snprintf(err, errcap, "savedata_db_delete_failed");
            sqlite3_finalize(st); st = NULL;
            rc = -5; goto cleanup;
        }
        old_rows_removed = sqlite3_changes(db);
        sqlite3_finalize(st); st = NULL;
    }

    native_progress_set(1, "install", 84, 0, primary_count);
    /* Insert all savedata rows inside the open transaction. */
    {
        char mtime[32];
        iso_time_now(mtime);
        static const char *const ins =
            "INSERT INTO savedata (title_id,dir_name,main_title,sub_title,detail,tmp_dir_name,"
            "is_broken,user_param,blocks,free_blocks,size_kib,mtime,fake_broken,account_id,user_id,"
            "faked_owner,cloud_icon_url,cloud_revision,game_title_id,system_blocks) "
            "VALUES (?1,?2,?3,?4,?5,'',0,?6,?7,?8,?9,?10,0,?11,?12,0,'',0,?13,?14)";
        for (int i = 0; i < primary_count; i++) {
            if (sqlite3_prepare_v2(db, ins, -1, &st, NULL) != SQLITE_OK) {
                snprintf(err, errcap, "savedata_db_insert_prepare_failed");
                rc = -5; goto cleanup;
            }
            sqlite3_bind_text(st, 1, target_title_id, -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(st, 2, slots[i].dir_name, -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(st, 3, slots[i].main_title, -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(st, 4, slots[i].sub_title, -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(st, 5, slots[i].detail, -1, SQLITE_TRANSIENT);
            sqlite3_bind_int64(st, 6, (sqlite3_int64)slots[i].list_param);
            sqlite3_bind_int64(st, 7, (sqlite3_int64)slots[i].blocks);
            sqlite3_bind_int64(st, 8, (sqlite3_int64)slots[i].free_blocks);
            sqlite3_bind_int64(st, 9, (sqlite3_int64)slots[i].size_kib);
            sqlite3_bind_text(st, 10, mtime, -1, SQLITE_TRANSIENT);
            sqlite3_bind_int64(st, 11, (sqlite3_int64)account_id);
            sqlite3_bind_int64(st, 12, (sqlite3_int64)uid_num);
            sqlite3_bind_text(st, 13, target_title_id, -1, SQLITE_TRANSIENT);
            sqlite3_bind_int64(st, 14, (sqlite3_int64)slots[i].system_blocks);
            if (sqlite3_step(st) != SQLITE_DONE) {
                snprintf(err, errcap, "savedata_db_insert_failed:%d", sqlite3_extended_errcode(db));
                sqlite3_finalize(st); st = NULL;
                rc = -5; goto cleanup;
            }
            sqlite3_finalize(st); st = NULL;
            slots[i].row_id = sqlite3_last_insert_rowid(db);
            installed_count++;
        }
    }
    if (sqlite3_exec(db, "COMMIT", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_commit_failed");
        rc = -5; goto cleanup;
    }
    in_tx = 0;
    sqlite3_close(db); db = NULL; db_open = 0;

    native_progress_set(1, "finalize", 94, primary_count, primary_count);
    /* Commit point passed: rename new images into place and remove stale old files. Any failure
     * from here on restores the snapshot in cleanup. */
    target_modified = 1;
    for (int i = 0; i < primary_count; i++) {
        char final_path[900];
        snprintf(final_path, sizeof(final_path), "%s/sdimg_%s", target_dir, slots[i].dir_name);
        snprintf(tmp_target_file, sizeof(tmp_target_file), "%s/.sg_new_%u_sdimg_%s",
                 target_dir, tmp_token, slots[i].dir_name);
        if (rename(tmp_target_file, final_path) != 0) {
            snprintf(err, errcap, "target_image_finalize_failed:%s:%d", slots[i].dir_name, errno);
            rc = -5; goto cleanup;
        }
        (void)chmod(final_path, 0644);
    }
    {
        DIR *d = opendir(target_dir);
        if (!d) {
            snprintf(err, errcap, "target_dir_finalize_unreadable:%d", errno);
            rc = -5; goto cleanup;
        }
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
            int keep = 0;
            char want[300];
            for (int i = 0; i < primary_count; i++) {
                snprintf(want, sizeof(want), "sdimg_%s", slots[i].dir_name);
                if (strcmp(de->d_name, want) == 0) { keep = 1; break; }
            }
            if (keep) continue;
            char stale[1200];
            snprintf(stale, sizeof(stale), "%s/%s", target_dir, de->d_name);
            if (sg_remove_tree(stale) != 0) {
                snprintf(err, errcap, "target_stale_file_remove_failed:%s", de->d_name);
                closedir(d);
                rc = -5; goto cleanup;
            }
        }
        closedir(d);
    }

    native_progress_set(0, "done", 100, primary_count, primary_count);
    /* Success JSON. */
    sbuf_puts(out, "{\"ok\":true,\"native_reregion\":true,\"backup_id\":");
    sbuf_append_json_string(out, backup_id);
    sbuf_puts(out, ",\"target_title_id\":");
    sbuf_append_json_string(out, target_title_id);
    sbuf_puts(out, ",\"user_id\":");
    sbuf_append_json_string(out, uidhex);
    sbuf_puts(out, ",\"target_dir\":");
    sbuf_append_json_string(out, target_dir);
    sbuf_printf(out, ",\"slots_installed\":%d,\"slots_total\":%d,\"mirrors_skipped\":%d,"
                     "\"source_backup_modified\":false,\"target_overwritten\":%s,"
                     "\"snapshot_dir\":",
                installed_count, primary_count, mirror_count, overwrite_needed ? "true" : "false");
    sbuf_append_json_string(out, safety_dir);
    sbuf_puts(out, ",\"safety_db_backup\":");
    sbuf_append_json_string(out, safety_db);
    sbuf_printf(out, ",\"safety_db_backup_bytes\":%llu,\"old_rows_removed\":%d,"
                     "\"old_files_snapshotted\":%d,\"rollback_method\":\"rollback_native_reregion\","
                     "\"compatibility_status\":\"technically_installed_unconfirmed\","
                     "\"in_game_confirmed\":false,\"slots\":[",
                (unsigned long long)backup_size, old_rows_removed, old_files_snapshotted);
    for (int i = 0; i < primary_count; i++) {
        if (i) sbuf_putc(out, ',');
        sbuf_puts(out, "{\"dir_name\":");
        sbuf_append_json_string(out, slots[i].dir_name);
        sbuf_puts(out, ",\"source_title_id\":");
        sbuf_append_json_string(out, slots[i].source_title_id);
        sbuf_printf(out, ",\"occurrences_patched\":%d,\"blocks\":%llu,\"free_blocks\":%llu,"
                         "\"size_kib\":%llu,\"system_blocks\":%llu,\"row_id\":%lld,"
                         "\"metadata_source\":", slots[i].occurrences,
                    (unsigned long long)slots[i].blocks, (unsigned long long)slots[i].free_blocks,
                    (unsigned long long)slots[i].size_kib, (unsigned long long)slots[i].system_blocks,
                    (long long)slots[i].row_id);
        sbuf_append_json_string(out, slots[i].metadata_source);
        sbuf_puts(out, ",\"finalize_path\":");
        sbuf_append_json_string(out, slots[i].finalize_path);
        sbuf_puts(out, "}");
    }
    sbuf_puts(out, "]}");

cleanup:
    if (rc != 0) native_progress_set(0, "error", 0, 0, 0);
    if (mount_stuck) {
        /* Never delete staging while a mount could still reference it. */
        snprintf(err, errcap, "native_mount_stuck");
        rc = -6;
        goto cleanup_creds;
    }
    if (rc != 0) {
        if (st) { sqlite3_finalize(st); st = NULL; }
        if (db_open && db) {
            if (in_tx) (void)sqlite3_exec(db, "ROLLBACK", NULL, NULL, NULL);
            sqlite3_close(db); db = NULL; db_open = 0;
        }
        if (snapshot_created && target_modified) {
            int rd = 0, ri = 0, fi = 0;
            char rerr[128] = "", origerr[128];
            snprintf(origerr, sizeof(origerr), "%s", err);
            if (snapshot_restore_locked(safety_dir, uidhex, target_title_id, &snap_manifest,
                                        &rd, &ri, &fi, rerr, sizeof(rerr)) != 0) {
                snprintf(err, errcap, "%s;snapshot_restore_failed:%s", origerr,
                         rerr[0] ? rerr : "unknown");
            } else {
                snprintf(err, errcap, "%s;snapshot_restored", origerr);
            }
        } else {
            if (tmp_files_count > 0 && tmp_token > 0) {
                for (int i = 0; i < tmp_files_count && i < primary_count; i++) {
                    snprintf(tmp_target_file, sizeof(tmp_target_file), "%s/.sg_new_%u_sdimg_%s",
                             target_dir, tmp_token, slots[i].dir_name);
                    unlink(tmp_target_file);
                }
            }
            for (int i = 0; i < file_copied_count && i < primary_count; i++) {
                snprintf(target_file, sizeof(target_file), "%s/sdimg_%s", target_dir, slots[i].dir_name);
                unlink(target_file);
            }
            if (target_dir_created && target_dir[0]) rmdir(target_dir);
            if (safety_created && safety_dir[0]) sg_remove_tree(safety_dir);
        }
    }
cleanup_creds:
    if (st) sqlite3_finalize(st);
    if (db) sqlite3_close(db);
    if (stage_created && stage_root[0] && !mount_stuck) sg_remove_tree(stage_root);
    if (creds_elevated) cred_restore(&cred);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

static int valid_snapshot_dir_path(const char *p) {
    static const char *const prefix = "/data/PS5SaveGuard/reregion_safety/";
    if (!p || strncmp(p, prefix, strlen(prefix)) != 0) return 0;
    size_t len = strlen(p);
    if (len <= strlen(prefix) || len >= 500) return 0;
    const char *rel = p + strlen(prefix);
    if (!rel[0] || strchr(rel, '/') || strstr(rel, "..")) return 0;
    for (const char *q = rel; *q; q++) {
        unsigned char c = (unsigned char)*q;
        if (c == '\\' || c < 0x20 || c == ':') return 0;
    }
    return 1;
}

int sg_native_rollback_reregion_json(const char *snapshot_dir, const char *target_title_id,
                                     const char *user_id, sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_title_id(target_title_id)) {
        snprintf(err, errcap, "invalid_target_title_id");
        return -1;
    }
    char uidhex[16] = "";
    uint32_t uid_num = 0;
    if (normalize_user_hex(user_id, uidhex, &uid_num) != 0) {
        snprintf(err, errcap, "invalid_user_id");
        return -1;
    }
    if (!valid_snapshot_dir_path(snapshot_dir)) {
        snprintf(err, errcap, "invalid_snapshot_dir");
        return -1;
    }
    sg_snapshot_manifest mf;
    if (read_snapshot_manifest(snapshot_dir, target_title_id, uidhex, &mf, err, errcap) != 0) {
        return -3;
    }
    int rc = 0, creds_elevated = 0;
    int rows_deleted = 0, rows_restored = 0, files_restored = 0;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    pthread_mutex_lock(&g_native_lock);
    cred_elevate(&cred);
    creds_elevated = 1;
    if (sg_activity_is_running(target_title_id) || sg_engine_operation_active() ||
        sg_is_file(SG_TMP_DIR "/restore.journal")) {
        snprintf(err, errcap, "target_or_service_busy");
        rc = -5;
        goto cleanup;
    }
    if (snapshot_restore_locked(snapshot_dir, uidhex, target_title_id, &mf, &rows_deleted,
                                &rows_restored, &files_restored, err, errcap) != 0) {
        rc = -5;
        goto cleanup;
    }
    sbuf_puts(out, "{\"ok\":true,\"restored\":true,\"target_title_id\":");
    sbuf_append_json_string(out, target_title_id);
    sbuf_puts(out, ",\"user_id\":");
    sbuf_append_json_string(out, uidhex);
    sbuf_puts(out, ",\"snapshot_dir\":");
    sbuf_append_json_string(out, snapshot_dir);
    sbuf_printf(out, ",\"rows_deleted\":%d,\"rows_restored\":%d,\"files_restored\":%d,"
                     "\"target_dir_existed\":%s,\"snapshot_kept\":true}",
                rows_deleted, rows_restored, files_restored,
                mf.target_dir_existed ? "true" : "false");
cleanup:
    if (creds_elevated) cred_restore(&cred);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

/* ------------------------------------------------------------------ */
/* safe save deletion with persistent snapshot + rollback             */
/* ------------------------------------------------------------------ */

typedef struct {
    int target_dir_existed;
    int db_existed;
    char platform[8];
} sg_delete_manifest;

static void save_paths_for(const char *uidhex, const char *platform, const char *title,
                           char *target_dir, size_t tcap, char *db_path, size_t dcap) {
    int ps5 = platform && strcmp(platform, "PS5") == 0;
    const char *kind = ps5 ? "savedata_prospero" : "savedata";
    if (target_dir && tcap) snprintf(target_dir, tcap, "/user/home/%s/%s/%s", uidhex, kind, title);
    if (db_path && dcap) snprintf(db_path, dcap, "/system_data/%s/%s/db/user/savedata.db", kind, uidhex);
}

static int write_delete_manifest(const char *dir, const char *title, const char *uidhex,
                                 const char *platform, int dir_existed, int db_existed,
                                 const char *created_at, char *err, size_t errcap) {
    char path[700], js[768];
    snprintf(path, sizeof(path), "%s/manifest.json", dir);
    snprintf(js, sizeof(js),
             "{\"schema\":1,\"kind\":\"save_delete_snapshot\",\"target_title_id\":\"%s\","
             "\"user_id\":\"%s\",\"platform\":\"%s\",\"created_at\":\"%s\","
             "\"target_dir_existed\":%s,\"db_existed\":%s}\n",
             title, uidhex, platform, created_at, dir_existed ? "true" : "false",
             db_existed ? "true" : "false");
    int fd = open(path, O_CREAT | O_EXCL | O_WRONLY, 0600);
    if (fd < 0) { snprintf(err, errcap, "delete_manifest_create_failed:%d", errno); return -1; }
    size_t len = strlen(js), off = 0;
    int rc = 0;
    while (off < len) {
        ssize_t w = write(fd, js + off, len - off);
        if (w < 0) { if (errno == EINTR) continue; rc = -1; break; }
        off += (size_t)w;
    }
    if (rc == 0 && fsync(fd) != 0) rc = -1;
    int saved = errno;
    close(fd);
    if (rc != 0) { unlink(path); snprintf(err, errcap, "delete_manifest_write_failed:%d", saved); }
    return rc;
}

static int read_delete_manifest(const char *snap_dir, const char *target, const char *uidhex,
                                sg_delete_manifest *out, char *err, size_t errcap) {
    memset(out, 0, sizeof(*out));
    char path[700];
    snprintf(path, sizeof(path), "%s/manifest.json", snap_dir);
    char *txt = NULL;
    if (read_text_small(path, &txt, NULL) != 0) {
        snprintf(err, errcap, "delete_manifest_unreadable");
        return -1;
    }
    char jerr[128] = "";
    jval *root = sg_json_parse(txt, jerr, sizeof(jerr));
    free(txt);
    if (!root) { snprintf(err, errcap, "delete_manifest_invalid"); return -1; }
    const char *kind = sg_jstr(sg_jget(root, "kind"));
    const char *t = sg_jstr(sg_jget(root, "target_title_id"));
    const char *u = sg_jstr(sg_jget(root, "user_id"));
    const char *p = sg_jstr(sg_jget(root, "platform"));
    if (!kind || strcmp(kind, "save_delete_snapshot") != 0 || !t || strcmp(t, target) != 0 ||
        !u || strcmp(u, uidhex) != 0 || !p || (strcmp(p, "PS5") != 0 && strcmp(p, "PS4") != 0)) {
        sg_json_free(root);
        snprintf(err, errcap, "delete_manifest_mismatch");
        return -1;
    }
    snprintf(out->platform, sizeof(out->platform), "%s", p);
    out->target_dir_existed = sg_jbool(sg_jget(root, "target_dir_existed"), 0);
    out->db_existed = sg_jbool(sg_jget(root, "db_existed"), 0);
    sg_json_free(root);
    return 0;
}

static int delete_savedata_rows_for_title(const char *db_path, const char *title, int *deleted,
                                          char *err, size_t errcap) {
    *deleted = 0;
    if (!sg_is_file(db_path)) return 0;
    sqlite3 *db = NULL;
    if (sqlite3_open_v2(db_path, &db, SQLITE_OPEN_READWRITE, NULL) != SQLITE_OK || !db) {
        if (db) sqlite3_close(db);
        snprintf(err, errcap, "savedata_db_open_failed");
        return -1;
    }
    sqlite3_busy_timeout(db, 4000);
    int rc = 0, in_tx = 0;
    sqlite3_stmt *st = NULL;
    if (sqlite3_exec(db, "BEGIN IMMEDIATE", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_begin_failed");
        rc = -1; goto done;
    }
    in_tx = 1;
    if (sqlite3_prepare_v2(db, "DELETE FROM savedata WHERE title_id=?1", -1, &st, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_delete_prepare_failed");
        rc = -1; goto done;
    }
    sqlite3_bind_text(st, 1, title, -1, SQLITE_TRANSIENT);
    if (sqlite3_step(st) != SQLITE_DONE) {
        snprintf(err, errcap, "savedata_db_delete_failed");
        rc = -1; goto done;
    }
    *deleted = sqlite3_changes(db);
    sqlite3_finalize(st); st = NULL;
    if (sqlite3_exec(db, "COMMIT", NULL, NULL, NULL) != SQLITE_OK) {
        snprintf(err, errcap, "savedata_db_commit_failed");
        rc = -1; goto done;
    }
    in_tx = 0;
done:
    if (st) sqlite3_finalize(st);
    if (in_tx) (void)sqlite3_exec(db, "ROLLBACK", NULL, NULL, NULL);
    sqlite3_close(db);
    return rc;
}

/* Restore rows/files for a delete snapshot. Caller holds lock + elevated creds. */
static int delete_snapshot_restore_locked(const char *snap_dir, const char *uidhex, const char *title,
                                          const sg_delete_manifest *mf, int *rows_deleted,
                                          int *rows_restored, int *files_restored, char *err, size_t errcap) {
    char snap_db[700], target_dir[600], db_path[512], snap_files[700];
    snprintf(snap_db, sizeof(snap_db), "%s/savedata.db.bak", snap_dir);
    snprintf(snap_files, sizeof(snap_files), "%s/target_files", snap_dir);
    save_paths_for(uidhex, mf->platform, title, target_dir, sizeof(target_dir), db_path, sizeof(db_path));
    *rows_deleted = 0; *rows_restored = 0; *files_restored = 0;
    if (mf->db_existed) {
        if (restore_savedata_rows(snap_db, db_path, title, rows_deleted, rows_restored, err, errcap) != 0)
            return -1;
    } else {
        if (delete_savedata_rows_for_title(db_path, title, rows_deleted, err, errcap) != 0) return -1;
    }
    if (sg_remove_tree(target_dir) != 0) {
        snprintf(err, errcap, "delete_target_dir_remove_failed:%d", errno);
        return -1;
    }
    int fcount = 0;
    if (mf->target_dir_existed) {
        if (mkdir(target_dir, 0777) != 0 && errno != EEXIST) {
            snprintf(err, errcap, "delete_target_dir_create_failed:%d", errno);
            return -1;
        }
        if (!sg_is_dir(snap_files)) {
            snprintf(err, errcap, "delete_snapshot_files_missing");
            return -1;
        }
        if (copy_tree_count(snap_files, target_dir, &fcount, 0, err, errcap) != 0) return -1;
        (void)chmod(target_dir, 0777);
    }
    *files_restored = fcount;
    return 0;
}

int sg_native_delete_save_json(const char *title_id, const char *user_id, const char *platform,
                               sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_title_id(title_id)) { snprintf(err, errcap, "invalid_title_id"); return -1; }
    char uidhex[16] = "";
    uint32_t uid_num = 0;
    if (normalize_user_hex(user_id, uidhex, &uid_num) != 0) {
        snprintf(err, errcap, "invalid_user_id");
        return -1;
    }
    const char *plat = (platform && platform[0]) ? platform : "PS5";
    if (strcmp(plat, "PS5") != 0 && strcmp(plat, "PS4") != 0) {
        snprintf(err, errcap, "invalid_platform");
        return -1;
    }
    if (sg_activity_is_running(title_id)) {
        snprintf(err, errcap, "target_game_running");
        return -7;
    }
    pthread_mutex_lock(&g_native_lock);
    int rc = 0, creds_elevated = 0, safety_created = 0, changed = 0;
    char target_dir[600] = "", db_path[512] = "", safety_dir[560] = "", safety_db[640] = "", snap_files[640] = "";
    int target_dir_existed = 0, db_existed = 0, rows_deleted = 0, files_snapshotted = 0;
    uint64_t backup_size = 0;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    cred_elevate(&cred);
    creds_elevated = 1;
    save_paths_for(uidhex, plat, title_id, target_dir, sizeof(target_dir), db_path, sizeof(db_path));
    struct stat tst;
    if (lstat(target_dir, &tst) == 0 && S_ISDIR(tst.st_mode)) target_dir_existed = 1;
    db_existed = sg_is_file(db_path);
    if (!target_dir_existed && !db_existed) {
        snprintf(err, errcap, "save_not_found");
        rc = -3;
        goto cleanup;
    }
    snprintf(safety_dir, sizeof(safety_dir), "/data/PS5SaveGuard/reregion_safety/delete_%s_%s_%d_%u",
             title_id, uidhex, (int)getpid(), ++g_stage_seq);
    snprintf(safety_db, sizeof(safety_db), "%s/savedata.db.bak", safety_dir);
    snprintf(snap_files, sizeof(snap_files), "%s/target_files", safety_dir);
    ensure_parent_dirs(safety_dir);
    if (mkdir("/data/PS5SaveGuard/reregion_safety", 0777) != 0 && errno != EEXIST) {
        snprintf(err, errcap, "safety_dir_create_failed:%d", errno);
        rc = -8; goto cleanup;
    }
    if (mkdir(safety_dir, 0700) != 0) {
        snprintf(err, errcap, "safety_dir_create_failed:%d", errno);
        rc = -8; goto cleanup;
    }
    safety_created = 1;
    if (db_existed) {
        if (copy_regular_file(db_path, safety_db, &backup_size, err, errcap) != 0) {
            snprintf(err, errcap, "savedata_db_backup_failed");
            rc = -8; goto cleanup;
        }
    }
    if (target_dir_existed) {
        if (copy_tree_count(target_dir, snap_files, &files_snapshotted, 0, err, errcap) != 0) {
            rc = -8; goto cleanup;
        }
    }
    {
        char created_at[32];
        iso_time_now(created_at);
        if (write_delete_manifest(safety_dir, title_id, uidhex, plat, target_dir_existed, db_existed,
                                  created_at, err, errcap) != 0) {
            rc = -8; goto cleanup;
        }
    }
    changed = 1;
    if (delete_savedata_rows_for_title(db_path, title_id, &rows_deleted, err, errcap) != 0) {
        rc = -5; goto cleanup;
    }
    if (target_dir_existed && sg_remove_tree(target_dir) != 0) {
        snprintf(err, errcap, "delete_target_dir_remove_failed:%d", errno);
        rc = -5; goto cleanup;
    }
    sbuf_puts(out, "{\"ok\":true,\"deleted\":true,\"title_id\":");
    sbuf_append_json_string(out, title_id);
    sbuf_puts(out, ",\"user_id\":");
    sbuf_append_json_string(out, uidhex);
    sbuf_puts(out, ",\"platform\":");
    sbuf_append_json_string(out, plat);
    sbuf_puts(out, ",\"snapshot_dir\":");
    sbuf_append_json_string(out, safety_dir);
    sbuf_puts(out, ",\"safety_db_backup\":");
    sbuf_append_json_string(out, safety_db);
    sbuf_printf(out, ",\"safety_db_backup_bytes\":%llu,\"target_dir_existed\":%s,"
                     "\"db_existed\":%s,\"rows_deleted\":%d,\"files_snapshotted\":%d,"
                     "\"rollback_method\":\"rollback_deleted_save\"}",
                (unsigned long long)backup_size, target_dir_existed ? "true" : "false",
                db_existed ? "true" : "false", rows_deleted, files_snapshotted);
cleanup:
    if (rc != 0 && safety_created) {
        if (changed) {
            sg_delete_manifest mf;
            memset(&mf, 0, sizeof(mf));
            snprintf(mf.platform, sizeof(mf.platform), "%s", plat);
            mf.target_dir_existed = target_dir_existed;
            mf.db_existed = db_existed;
            char rerr[128] = "", origerr[160];
            int rd = 0, rr = 0, rf = 0;
            snprintf(origerr, sizeof(origerr), "%s", err);
            if (delete_snapshot_restore_locked(safety_dir, uidhex, title_id, &mf, &rd, &rr, &rf,
                                               rerr, sizeof(rerr)) == 0)
                snprintf(err, errcap, "%s;snapshot_restored", origerr);
            else
                snprintf(err, errcap, "%s;snapshot_restore_failed:%s", origerr,
                         rerr[0] ? rerr : "unknown");
        } else {
            sg_remove_tree(safety_dir);
        }
    }
    if (creds_elevated) cred_restore(&cred);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}

int sg_native_rollback_deleted_save_json(const char *snapshot_dir, const char *target_title_id,
                                         const char *user_id, sbuf *out, char *err, size_t errcap) {
    if (err && errcap) err[0] = 0;
    if (!valid_title_id(target_title_id)) { snprintf(err, errcap, "invalid_target_title_id"); return -1; }
    char uidhex[16] = "";
    uint32_t uid_num = 0;
    if (normalize_user_hex(user_id, uidhex, &uid_num) != 0) {
        snprintf(err, errcap, "invalid_user_id");
        return -1;
    }
    if (!valid_snapshot_dir_path(snapshot_dir)) {
        snprintf(err, errcap, "invalid_snapshot_dir");
        return -1;
    }
    sg_delete_manifest mf;
    if (read_delete_manifest(snapshot_dir, target_title_id, uidhex, &mf, err, errcap) != 0)
        return -3;
    int rc = 0, creds_elevated = 0;
    int rows_deleted = 0, rows_restored = 0, files_restored = 0;
    sg_cred_save cred;
    memset(&cred, 0, sizeof(cred));
    pthread_mutex_lock(&g_native_lock);
    cred_elevate(&cred);
    creds_elevated = 1;
    if (sg_activity_is_running(target_title_id) || sg_engine_operation_active() ||
        sg_is_file(SG_TMP_DIR "/restore.journal")) {
        snprintf(err, errcap, "target_or_service_busy");
        rc = -5;
        goto cleanup;
    }
    if (delete_snapshot_restore_locked(snapshot_dir, uidhex, target_title_id, &mf, &rows_deleted,
                                       &rows_restored, &files_restored, err, errcap) != 0) {
        rc = -5;
        goto cleanup;
    }
    sbuf_puts(out, "{\"ok\":true,\"restored\":true,\"title_id\":");
    sbuf_append_json_string(out, target_title_id);
    sbuf_puts(out, ",\"user_id\":");
    sbuf_append_json_string(out, uidhex);
    sbuf_puts(out, ",\"platform\":");
    sbuf_append_json_string(out, mf.platform);
    sbuf_puts(out, ",\"snapshot_dir\":");
    sbuf_append_json_string(out, snapshot_dir);
    sbuf_printf(out, ",\"rows_deleted\":%d,\"rows_restored\":%d,\"files_restored\":%d,"
                     "\"target_dir_existed\":%s,\"snapshot_kept\":true}",
                rows_deleted, rows_restored, files_restored,
                mf.target_dir_existed ? "true" : "false");
cleanup:
    if (creds_elevated) cred_restore(&cred);
    pthread_mutex_unlock(&g_native_lock);
    return rc;
}
