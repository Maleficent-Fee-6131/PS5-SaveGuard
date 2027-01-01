/* Save / app / volume / archive / restore operations for SaveGuard Agent (MIT). */
#include "sg_saves.h"
#include "sg_json.h"
#include "sg_title_db.h"
#include "sg_activity.h"
#include "sg_log.h"
#include "sg_sha256.h"
#include "sg_zip.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <unistd.h>
#include <zlib.h>

/* ------------------------------------------------------------------ */
/* small helpers                                                       */
/* ------------------------------------------------------------------ */

static void set_errkey(char *err_key, size_t cap, const char *key) {
    if (err_key && cap) snprintf(err_key, cap, "%s", key);
}

int sg_tmp_path(char *out, size_t cap, const char *prefix, const char *suffix) {
    static int seq = 0;
    int n = __sync_fetch_and_add(&seq, 1);
    sg_mkdir_p(SG_TMP_DIR, 0777);
    int rc = snprintf(out, cap, "%s/%s%lld_%d_%d%s", SG_TMP_DIR, prefix, (long long)sg_now_ts(), (int)getpid(), n, suffix);
    return (rc <= 0 || (size_t)rc >= cap) ? -1 : 0;
}

static char *read_text_file(const char *path, size_t max_bytes, size_t *out_len) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0 || (size_t)st.st_size > max_bytes) {
        close(fd);
        return NULL;
    }
    size_t n = (size_t)st.st_size;
    char *buf = (char *)malloc(n + 1);
    if (!buf) {
        close(fd);
        return NULL;
    }
    size_t off = 0;
    while (off < n) {
        ssize_t r = read(fd, buf + off, n - off);
        if (r < 0) {
            if (errno == EINTR) continue;
            free(buf);
            close(fd);
            return NULL;
        }
        if (r == 0) break;
        off += (size_t)r;
    }
    close(fd);
    buf[off] = '\0';
    if (out_len) *out_len = off;
    return buf;
}

static int tree_stats(const char *path, long long *size, long long *max_mtime, int *files) {
    struct stat st;
    if (lstat(path, &st) != 0) return -1;
    if (S_ISREG(st.st_mode)) {
        if (size) *size += (long long)st.st_size;
        if (files) (*files)++;
        if (max_mtime && (long long)st.st_mtime > *max_mtime) *max_mtime = (long long)st.st_mtime;
        return 0;
    }
    if (!S_ISDIR(st.st_mode)) return 0;
    DIR *d = opendir(path);
    if (!d) return -1;
    int rc = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char child[2048];
        if (snprintf(child, sizeof child, "%s/%s", path, de->d_name) >= (int)sizeof child) {
            rc = -1;
            continue;
        }
        if (tree_stats(child, size, max_mtime, files) != 0) rc = -1;
    }
    closedir(d);
    return rc;
}

static int copy_tree_to(const char *src, const char *dst, long long *bytes) {
    struct stat st;
    if (lstat(src, &st) != 0) return -1;
    if (S_ISDIR(st.st_mode)) {
        if (sg_mkdir_p(dst, 0755) != 0) return -1;
        DIR *d = opendir(src);
        if (!d) return -1;
        int rc = 0;
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
            char s[2048], t[2048];
            if (snprintf(s, sizeof s, "%s/%s", src, de->d_name) >= (int)sizeof s ||
                snprintf(t, sizeof t, "%s/%s", dst, de->d_name) >= (int)sizeof t) {
                rc = -1;
                continue;
            }
            if (copy_tree_to(s, t, bytes) != 0) rc = -1;
        }
        closedir(d);
        return rc;
    }
    if (S_ISREG(st.st_mode)) {
        long long n = 0;
        if (sg_copy_file(src, dst, 0644, &n) != 0) return -1;
        if (bytes) *bytes += n;
        return 0;
    }
    return 0; /* skip symlinks, sockets, ... */
}

static int count_files_recursive(const char *p) {
    struct stat st;
    if (lstat(p, &st) != 0) return 0;
    if (S_ISREG(st.st_mode)) return 1;
    if (!S_ISDIR(st.st_mode)) return 0;
    DIR *d = opendir(p);
    if (!d) return 0;
    int total = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char c[2048];
        if (snprintf(c, sizeof c, "%s/%s", p, de->d_name) < (int)sizeof c) total += count_files_recursive(c);
    }
    closedir(d);
    return total;
}

/* ------------------------------------------------------------------ */
/* apps                                                                */
/* ------------------------------------------------------------------ */

static sg_app g_apps[256];
static int g_app_count;
static time_t g_apps_ts;
static pthread_mutex_t g_apps_lock = PTHREAD_MUTEX_INITIALIZER;

/* Copy text while dropping bidi/format control characters and trimming spaces. */
static void copy_display_text(char *dst, size_t cap, const char *src) {
    if (!dst || cap == 0) return;
    dst[0] = '\0';
    if (!src) return;
    size_t o = 0;
    const unsigned char *p = (const unsigned char *)src;
    while (*p && o + 1 < cap) {
        unsigned cp = 0;
        int adv = 1;
        if (*p < 0x80) cp = *p;
        else if ((*p & 0xE0) == 0xC0 && p[1]) { cp = ((unsigned)(*p & 0x1F) << 6) | (unsigned)(p[1] & 0x3F); adv = 2; }
        else if ((*p & 0xF0) == 0xE0 && p[1] && p[2]) { cp = ((unsigned)(*p & 0x0F) << 12) | ((unsigned)(p[1] & 0x3F) << 6) | (unsigned)(p[2] & 0x3F); adv = 3; }
        else if ((*p & 0xF8) == 0xF0 && p[1] && p[2] && p[3]) { cp = ((unsigned)(*p & 0x07) << 18) | ((unsigned)(p[1] & 0x3F) << 12) | ((unsigned)(p[2] & 0x3F) << 6) | (unsigned)(p[3] & 0x3F); adv = 4; }
        else { p++; continue; }
        int drop = (cp == 0x200E || cp == 0x200F || cp == 0x061C || cp == 0xFEFF || cp < 0x20 ||
                    (cp >= 0x202A && cp <= 0x202E) || (cp >= 0x2066 && cp <= 0x2069));
        if (!drop) {
            for (int k = 0; k < adv && o + 1 < cap; k++) dst[o++] = (char)p[k];
        }
        p += adv;
    }
    dst[o] = '\0';
    size_t start = 0;
    while (dst[start] == ' ' || dst[start] == '\t') start++;
    size_t end = strlen(dst);
    while (end > start && (dst[end - 1] == ' ' || dst[end - 1] == '\t')) end--;
    if (start > 0) memmove(dst, dst + start, end - start);
    dst[end - start] = '\0';
}

static const char *j_str_at(const jval *obj, const char *key) {
    if (!obj || obj->t != JV_OBJ) return NULL;
    return sg_jstr(sg_jget(obj, key));
}

/* Pick the localized game name: defaultLanguage, then en-US, then first available. */
static void pick_app_name(const jval *doc, char *out, size_t cap, const char *fallback) {
    out[0] = '\0';
    const jval *lp = sg_jget(doc, "localizedParameters");
    if (lp && lp->t == JV_OBJ) {
        const char *def = j_str_at(lp, "defaultLanguage");
        const char *cands[3];
        cands[0] = (def && def[0]) ? def : "en-US";
        cands[1] = "en-US";
        cands[2] = "en-GB";
        for (int c = 0; c < 3 && !out[0]; c++) {
            const jval *loc = sg_jget(lp, cands[c]);
            const char *nm = j_str_at(loc, "titleName");
            if (nm && nm[0]) copy_display_text(out, cap, nm);
        }
        for (size_t i = 0; i < lp->u.obj.n && !out[0]; i++) {
            const char *nm = j_str_at(lp->u.obj.vals[i], "titleName");
            if (nm && nm[0]) copy_display_text(out, cap, nm);
        }
    }
    if (!out[0]) {
        const char *nm = j_str_at(doc, "titleName");
        if (nm && nm[0]) copy_display_text(out, cap, nm);
    }
    if (!out[0]) copy_display_text(out, cap, fallback);
}

static void apps_scan_locked(void) {
    g_app_count = 0;
    DIR *d = opendir("/user/appmeta");
    if (d) {
        struct dirent *de;
        while ((de = readdir(d)) != NULL && g_app_count < (int)(sizeof(g_apps) / sizeof(g_apps[0]))) {
            if (de->d_name[0] == '.') continue;
            if (!sg_valid_title(de->d_name)) continue;
            char ppath[512];
            snprintf(ppath, sizeof ppath, "/user/appmeta/%s/param.json", de->d_name);
            char *txt = read_text_file(ppath, 512 * 1024, NULL);
            jval *doc = NULL;
            if (txt) {
                char perr[96];
                doc = sg_json_parse(txt, perr, sizeof perr);
                free(txt);
            }
            char tid[64] = "";
            if (doc && doc->t == JV_OBJ) {
                const char *t = j_str_at(doc, "titleId");
                if (t && sg_valid_title(t)) snprintf(tid, sizeof tid, "%s", t);
            }
            if (!tid[0]) snprintf(tid, sizeof tid, "%s", de->d_name);
            /* one entry per title */
            int dup = 0;
            for (int i = 0; i < g_app_count; i++)
                if (strcmp(g_apps[i].title_id, tid) == 0) dup = 1;
            if (dup) {
                sg_json_free(doc);
                continue;
            }
            sg_app a;
            memset(&a, 0, sizeof a);
            snprintf(a.title_id, sizeof a.title_id, "%s", tid);
            snprintf(a.name, sizeof a.name, "%s", tid);
            snprintf(a.platform, sizeof a.platform, "%s", strncmp(tid, "CUSA", 4) == 0 ? "PS4" : "PS5");
            snprintf(a.game_version, sizeof a.game_version, "unknown");
            snprintf(a.save_title_id, sizeof a.save_title_id, "%s", tid);
            a.is_game = 1;
            if (doc && doc->t == JV_OBJ) {
                const char *ver = j_str_at(doc, "contentVersion");
                if (ver && ver[0]) snprintf(a.game_version, sizeof a.game_version, "%s", ver);
                const char *sharing = j_str_at(doc, "titleIdForSharing");
                if (sharing && sg_valid_title(sharing))
                    snprintf(a.save_title_id, sizeof a.save_title_id, "%s", sharing);
                const char *concept = j_str_at(doc, "conceptId");
                if (concept && concept[0] && strlen(concept) < sizeof a.concept_id)
                    snprintf(a.concept_id, sizeof a.concept_id, "%s", concept);
                const char *cid = j_str_at(doc, "contentId");
                if (cid && cid[0]) snprintf(a.content_id, sizeof a.content_id, "%s", cid);
                const jval *catv = sg_jget(doc, "applicationCategoryType");
                const jval *badv = sg_jget(doc, "contentBadgeType");
                int cat = catv ? (int)sg_jint(catv, 0) : 0;
                int badge = badv ? (int)sg_jint(badv, 1) : 1;
                /* applicationCategoryType 0 = native game; badge 2 = other application */
                a.is_game = (cat == 0 && badge != 2) ? 1 : 0;
                pick_app_name(doc, a.name, sizeof a.name, tid);
            } else {
                copy_display_text(a.name, sizeof a.name, tid);
            }
            sg_json_free(doc);
            g_apps[g_app_count++] = a;
        }
        closedir(d);
    }
    g_apps_ts = time(NULL);
}

int sg_get_apps(sg_app **out, int *count) {
    pthread_mutex_lock(&g_apps_lock);
    if (g_apps_ts == 0 || time(NULL) - g_apps_ts > 60) apps_scan_locked();
    int n = g_app_count;
    sg_app *copy = NULL;
    if (n > 0) {
        copy = (sg_app *)malloc(sizeof(sg_app) * (size_t)n);
        if (copy) memcpy(copy, g_apps, sizeof(sg_app) * (size_t)n);
        else n = 0;
    }
    pthread_mutex_unlock(&g_apps_lock);
    *out = copy;
    *count = n;
    return 0;
}

void sg_free_apps(sg_app *apps) { free(apps); }

int sg_display_name(const char *title_id, const char *fallback, char *out, size_t cap) {
    if (!out || cap == 0) return 0;
    out[0] = '\0';
    if (title_id && title_id[0]) {
        const sg_title_db_entry *e = sg_title_db_find(title_id);
        if (e && e->name && e->name[0]) {
            copy_display_text(out, cap, e->name);
            if (out[0]) return 1;
        }
        sg_app *apps = NULL;
        int n = 0;
        sg_get_apps(&apps, &n);
        for (int i = 0; i < n; i++) {
            if (strcmp(apps[i].title_id, title_id) == 0 && apps[i].name[0]) {
                copy_display_text(out, cap, apps[i].name);
                break;
            }
        }
        sg_free_apps(apps);
        if (out[0]) return 1;
    }
    if (fallback && fallback[0]) copy_display_text(out, cap, fallback);
    else snprintf(out, cap, "%s", title_id ? title_id : "");
    return out[0] ? 1 : 0;
}

int sg_icon_embedded(const char *title, const unsigned char **data, unsigned int *len) {
    const sg_title_db_entry *e = sg_title_db_find(title);
    if (!e || !e->icon_jpeg || e->icon_len == 0) return 0;
    if (data) *data = e->icon_jpeg;
    if (len) *len = e->icon_len;
    return 1;
}

/* ------------------------------------------------------------------ */
/* saves                                                               */
/* ------------------------------------------------------------------ */

static int save_cmp(const void *a, const void *b) {
    const sg_save *x = (const sg_save *)a, *y = (const sg_save *)b;
    int c = strcmp(x->title_id, y->title_id);
    if (c) return c;
    if (x->uid < y->uid) return -1;
    if (x->uid > y->uid) return 1;
    return 0;
}

int sg_scan_saves(sg_save **out, int *count) {
    *out = NULL;
    *count = 0;
    int cap = 0, n = 0;
    sg_save *arr = NULL;
    DIR *home = opendir("/user/home");
    if (!home) return 0;
    struct dirent *ude;
    while ((ude = readdir(home)) != NULL) {
        const char *user = ude->d_name;
        if (!sg_valid_user_hex(user)) continue;
        uint32_t uid = (uint32_t)strtoul(user, NULL, 16);
        char ukey[24];
        snprintf(ukey, sizeof ukey, "user_%08x", uid);
        static const char *kinds[2][3] = {
            {"savedata_prospero", "ps5", "PS5"},
            {"savedata", "ps4", "PS4"},
        };
        for (int k = 0; k < 2; k++) {
            char kdir[512];
            snprintf(kdir, sizeof kdir, "/user/home/%s/%s", user, kinds[k][0]);
            DIR *kd = opendir(kdir);
            if (!kd) continue;
            struct dirent *tde;
            while ((tde = readdir(kd)) != NULL) {
                const char *title = tde->d_name;
                if (title[0] == '.') continue;
                if (strncmp(title, "sce_backup", 10) == 0) continue;
                if (!sg_valid_title(title)) continue;
                char full[1024];
                if (snprintf(full, sizeof full, "%s/%s", kdir, title) >= (int)sizeof full) continue;
                struct stat dst;
                if (stat(full, &dst) != 0 || !S_ISDIR(dst.st_mode)) continue;
                long long size = 0, mt = 0;
                tree_stats(full, &size, &mt, NULL);
                if (mt == 0) mt = (long long)dst.st_mtime;
                if (n == cap) {
                    int ncap = cap ? cap * 2 : 64;
                    sg_save *na = (sg_save *)realloc(arr, sizeof(sg_save) * (size_t)ncap);
                    if (!na) {
                        closedir(kd);
                        closedir(home);
                        free(arr);
                        return -1;
                    }
                    arr = na;
                    cap = ncap;
                }
                sg_save *s = &arr[n++];
                memset(s, 0, sizeof *s);
                snprintf(s->title_id, sizeof s->title_id, "%s", title);
                s->uid = uid;
                snprintf(s->user_key, sizeof s->user_key, "%s", ukey);
                snprintf(s->path, sizeof s->path, "%s", full);
                s->size = size;
                s->mtime = mt;
                snprintf(s->kind, sizeof s->kind, "%s", kinds[k][1]);
                snprintf(s->platform, sizeof s->platform, "%s", kinds[k][2]);
            }
            closedir(kd);
        }
    }
    closedir(home);
    if (n > 1) qsort(arr, (size_t)n, sizeof(sg_save), save_cmp);
    *out = arr;
    *count = n;
    return 0;
}

void sg_free_saves(sg_save *saves) { free(saves); }

static int fp_name_cmp(const void *a, const void *b) {
    return strcmp(*(char *const *)a, *(char *const *)b);
}

/* Hash the save tree by content: sorted relative paths, sizes and file bytes.
 * Content-based on purpose: PS5 games can rewrite save images without updating
 * the file mtime (observed on hardware), which made an mtime/size-only fingerprint
 * skip a real save change. */
static int fp_hash_tree(sg_sha256_ctx *ctx, const char *root, const char *rel) {
    char full[2048];
    int fl;
    if (rel[0]) fl = snprintf(full, sizeof full, "%s/%s", root, rel);
    else fl = snprintf(full, sizeof full, "%s", root);
    if (fl <= 0 || (size_t)fl >= sizeof full) return -1;
    struct stat st;
    if (lstat(full, &st) != 0) return -1;
    if (S_ISREG(st.st_mode)) {
        char hdr[1700];
        int hl = snprintf(hdr, sizeof hdr, "F\n%s\n%lld\n", rel, (long long)st.st_size);
        if (hl <= 0 || (size_t)hl >= sizeof hdr) return -1;
        sg_sha256_update(ctx, (const uint8_t *)hdr, (size_t)hl);
        int fd = open(full, O_RDONLY);
        if (fd < 0) return -1;
        unsigned char *buf = (unsigned char *)malloc(65536);
        if (!buf) {
            close(fd);
            return -1;
        }
        int rc = 0;
        for (;;) {
            ssize_t n = read(fd, buf, 65536);
            if (n < 0) {
                if (errno == EINTR) continue;
                rc = -1;
                break;
            }
            if (n == 0) break;
            sg_sha256_update(ctx, buf, (size_t)n);
        }
        free(buf);
        close(fd);
        return rc;
    }
    if (S_ISDIR(st.st_mode)) {
        DIR *d = opendir(full);
        if (!d) return -1;
        char **names = NULL;
        size_t n = 0, cap = 0;
        struct dirent *de;
        int rc = 0;
        while ((de = readdir(d)) != NULL) {
            if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
            if (n == cap) {
                size_t ncap = cap ? cap * 2 : 16;
                char **nn = (char **)realloc(names, ncap * sizeof(char *));
                if (!nn) {
                    rc = -1;
                    break;
                }
                names = nn;
                cap = ncap;
            }
            size_t nl = strlen(de->d_name) + 1;
            char *cp = (char *)malloc(nl);
            if (!cp) {
                rc = -1;
                break;
            }
            memcpy(cp, de->d_name, nl);
            names[n++] = cp;
        }
        closedir(d);
        if (rc == 0 && n > 1) qsort(names, n, sizeof(char *), fp_name_cmp);
        for (size_t i = 0; rc == 0 && i < n; i++) {
            char child[1600];
            int cl;
            if (rel[0]) cl = snprintf(child, sizeof child, "%s/%s", rel, names[i]);
            else cl = snprintf(child, sizeof child, "%s", names[i]);
            if (cl <= 0 || (size_t)cl >= sizeof child) rc = -1;
            else rc = fp_hash_tree(ctx, root, child);
        }
        for (size_t i = 0; i < n; i++) free(names[i]);
        free(names);
        return rc;
    }
    return 0; /* ignore symlinks/special files like the archive code does */
}

void sg_fingerprint(const sg_save *s, char out[80]) {
    sg_sha256_ctx ctx;
    sg_sha256_init(&ctx);
    const char *tag = "SGSAVE-FP-V2\n";
    sg_sha256_update(&ctx, (const uint8_t *)tag, strlen(tag));
    if (fp_hash_tree(&ctx, s->path, "") != 0) {
        /* Unreadable tree: fall back to metadata, never report a false "unchanged". */
        sg_sha256_init(&ctx);
        char fb[512];
        int n = snprintf(fb, sizeof fb, "META\n%s\n%lld\n%lld\n", s->path, s->size, s->mtime);
        if (n > 0 && (size_t)n < sizeof fb) sg_sha256_update(&ctx, (const uint8_t *)fb, (size_t)n);
    }
    uint8_t hash[32];
    sg_sha256_final(&ctx, hash);
    char hex[65];
    sg_sha256_hex(hash, hex);
    snprintf(out, 80, "sha256:%.32s", hex);
}

/* ------------------------------------------------------------------ */
/* volumes                                                             */
/* ------------------------------------------------------------------ */

static void add_volume(sg_volume *out, int *n, int max, const char *path, const char *kind) {
    if (*n >= max) return;
    struct statvfs v;
    if (statvfs(path, &v) != 0) return;
    /* f_blocks/f_bavail count filesystem fragments in f_frsize units (not f_bsize). */
    unsigned long block = v.f_frsize ? (unsigned long)v.f_frsize : (unsigned long)v.f_bsize;
    long long total = (long long)v.f_blocks * (long long)block;
    long long freeb = (long long)v.f_bavail * (long long)block;
    sg_volume *vol = &out[(*n)++];
    memset(vol, 0, sizeof *vol);
    snprintf(vol->path, sizeof vol->path, "%s", path);
    snprintf(vol->kind, sizeof vol->kind, "%s", kind);
    vol->total_bytes = total;
    vol->free_bytes = freeb;
    /* access(W_OK) returns false on the PS5 even for mounts the elevated payload can write;
     * a mount that reports a real size is treated as writable (writes are checked for real
     * when mkdir/copy runs and mapped to E001/E009/E002 then). */
    vol->is_placeholder = (strcmp(kind, "internal") != 0 && total < (256LL * 1024 * 1024)) ? 1 : 0;
    vol->writable = vol->is_placeholder ? 0 : 1;
}

int sg_scan_volumes(sg_volume *out, int max) {
    int n = 0;
    add_volume(out, &n, max, "/data", "internal");
    char path[32];
    for (int i = 0; i < 8; i++) {
        snprintf(path, sizeof path, "/mnt/ext%d", i);
        add_volume(out, &n, max, path, "ext");
    }
    for (int i = 0; i < 8; i++) {
        snprintf(path, sizeof path, "/mnt/usb%d", i);
        add_volume(out, &n, max, path, "usb");
    }
    return n;
}

/* ------------------------------------------------------------------ */
/* JSON builders                                                       */
/* ------------------------------------------------------------------ */

int sg_saves_json(sbuf *out) {
    sg_save *saves = NULL;
    int n = 0;
    if (sg_scan_saves(&saves, &n) != 0) return -1;
    sbuf_puts(out, "{\"saves\":[");
    for (int i = 0; i < n; i++) {
        sg_save *s = &saves[i];
        if (i) sbuf_putc(out, ',');
        if (sbuf_puts(out, "{\"title_id\":") != 0 || sbuf_append_json_string(out, s->title_id) != 0 ||
            sbuf_printf(out, ",\"user_id\":%u,\"user_key\":", (unsigned)s->uid) != 0 ||
            sbuf_append_json_string(out, s->user_key) != 0 || sbuf_puts(out, ",\"path\":") != 0 ||
            sbuf_append_json_string(out, s->path) != 0 ||
            sbuf_printf(out, ",\"size\":%lld,\"mtime\":%lld,\"kind\":", s->size, s->mtime) != 0 ||
            sbuf_append_json_string(out, s->kind) != 0 || sbuf_puts(out, ",\"platform\":") != 0 ||
            sbuf_append_json_string(out, s->platform) != 0 || sbuf_putc(out, '}') != 0) {
            sbuf_free(out);
            sg_free_saves(saves);
            return -1;
        }
    }
    sbuf_puts(out, "]}");
    sg_free_saves(saves);
    return 0;
}

int sg_apps_json(sbuf *out, const char *filter_title) {
    sg_app *apps = NULL;
    int n = 0;
    sg_get_apps(&apps, &n);
    sbuf_puts(out, "{\"apps\":[");
    int emitted = 0;
    for (int i = 0; i < n; i++) {
        sg_app *a = &apps[i];
        if (filter_title && filter_title[0] && strcmp(a->title_id, filter_title) != 0) continue;
        if (emitted++) sbuf_putc(out, ',');
        sbuf_puts(out, "{\"title_id\":");
        sbuf_append_json_string(out, a->title_id);
        sbuf_puts(out, ",\"name\":");
        sbuf_append_json_string(out, a->name);
        sbuf_puts(out, ",\"platform\":");
        sbuf_append_json_string(out, a->platform);
        sbuf_puts(out, ",\"origin\":\"agent\",\"image_backed\":false,\"system\":false,\"save_title_id\":");
        sbuf_append_json_string(out, a->save_title_id);
        sbuf_puts(out, ",\"installed\":true,\"game_version\":");
        sbuf_append_json_string(out, a->game_version);
        sbuf_putc(out, '}');
    }
    sbuf_puts(out, "]}");
    sg_free_apps(apps);
    return 0;
}

int sg_volumes_json(sbuf *out) {
    sg_volume vols[24];
    int n = sg_scan_volumes(vols, 24);
    sbuf_puts(out, "{\"volumes\":[");
    for (int i = 0; i < n; i++) {
        sg_volume *v = &vols[i];
        if (i) sbuf_putc(out, ',');
        sbuf_puts(out, "{\"path\":");
        sbuf_append_json_string(out, v->path);
        sbuf_puts(out, ",\"kind\":");
        sbuf_append_json_string(out, v->kind);
        sbuf_puts(out, ",\"fs_type\":");
        sbuf_append_json_string(out, strcmp(v->kind, "internal") == 0 ? "nullfs" : (strcmp(v->kind, "usb") == 0 ? "exfat" : "bfs"));
        sbuf_printf(out, ",\"total_bytes\":%lld,\"free_bytes\":%lld,\"writable\":%s,\"is_placeholder\":%s}",
                    v->total_bytes, v->free_bytes, v->writable ? "true" : "false", v->is_placeholder ? "true" : "false");
    }
    sbuf_puts(out, "]}");
    return 0;
}

int sg_icon_path(const char *title, char out[2048]) {
    if (!sg_valid_title(title)) return -1;
    snprintf(out, 2048, "/user/appmeta/%s/icon0.png", title);
    return sg_is_file(out) ? 0 : -1;
}

/* ------------------------------------------------------------------ */
/* archive creation                                                    */
/* ------------------------------------------------------------------ */

int sg_archive_create(const char *title, uint32_t uid, char *path_out, size_t path_cap,
                      long long *size_out, char *err_key, size_t err_cap) {
    set_errkey(err_key, err_cap, "io_error");
    if (!sg_valid_title(title)) {
        set_errkey(err_key, err_cap, "save_not_found");
        return -1;
    }
    if (sg_activity_is_running(title)) {
        set_errkey(err_key, err_cap, "game_running");
        return -1;
    }
    char userhex[9];
    sg_format_user(userhex, uid);
    char ps5dir[512], ps4dir[512];
    snprintf(ps5dir, sizeof ps5dir, "/user/home/%s/savedata_prospero/%s", userhex, title);
    snprintf(ps4dir, sizeof ps4dir, "/user/home/%s/savedata/%s", userhex, title);
    const char *savedir = sg_is_dir(ps5dir) ? ps5dir : (sg_is_dir(ps4dir) ? ps4dir : NULL);
    if (!savedir) {
        set_errkey(err_key, err_cap, "save_not_found");
        return -1;
    }
    sg_mkdir_p(SG_TMP_DIR, 0777);
    char path[1024];
    if (sg_tmp_path(path, sizeof path, "arc_", ".zip") != 0) return -1;
    char comment[256];
    snprintf(comment, sizeof comment,
             "{\"ps5saveguard\":\"save-backup\",\"schema\":1,\"title_id\":\"%s\",\"user\":\"%s\"}",
             title, userhex);
    long long entries = 0, bytes = 0, uncomp = 0;
    if (sg_zip_create(savedir, title, path, comment, &entries, &bytes, &uncomp) != 0) {
        int e = errno;
        unlink(path);
        if (e == ENOSPC) set_errkey(err_key, err_cap, "no_space");
        else if (e == EFBIG) set_errkey(err_key, err_cap, "zip_too_large");
        else set_errkey(err_key, err_cap, "io_error");
        return -1;
    }
    struct stat st;
    if (stat(path, &st) != 0) {
        unlink(path);
        return -1;
    }
    snprintf(path_out, path_cap, "%s", path);
    if (size_out) *size_out = (long long)st.st_size;
    (void)entries;
    (void)bytes;
    (void)uncomp;
    return 0;
}

/* ------------------------------------------------------------------ */
/* restore                                                             */
/* ------------------------------------------------------------------ */

#define JOURNAL_PATH SG_TMP_DIR "/restore.journal"

static int targets_running(const char *save_title, const char *game_title) {
    if (sg_activity_is_running(save_title)) return 1;
    if (game_title && game_title[0] && strcmp(game_title, save_title) != 0 && sg_activity_is_running(game_title)) return 1;
    return 0;
}

/* Re-add the sdimg_ prefix for bare top-level files in archives created by PS5Upload
 * (PS4-format images had the prefix stripped there). */
static int ps5upload_restore_prepare(const char *title_dir) {
    DIR *d = opendir(title_dir);
    if (!d) return -1;
    int rc = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char full[2048];
        if (snprintf(full, sizeof full, "%s/%s", title_dir, de->d_name) >= (int)sizeof full) continue;
        struct stat st;
        if (lstat(full, &st) != 0 || !S_ISREG(st.st_mode)) continue;
        const char *name = de->d_name;
        size_t nl = strlen(name);
        if (strncmp(name, "sdimg_", 6) == 0) continue;
        if (nl > 4 && strcmp(name + nl - 4, ".bin") == 0) continue;
        char newname[2300], newfull[2400];
        snprintf(newname, sizeof newname, "sdimg_%s", name);
        snprintf(newfull, sizeof newfull, "%s/%s", title_dir, newname);
        struct stat nst;
        if (lstat(newfull, &nst) == 0) {
            rc = -1; /* both names present: refuse, would clobber */
            break;
        }
        if (rename(full, newfull) != 0) {
            rc = -1;
            break;
        }
    }
    closedir(d);
    return rc;
}

static void rollback_copy(const char *rollback_dir, const char *target) {
    if (sg_clear_dir(target) != 0 || copy_tree_to(rollback_dir, target, NULL) != 0) {
        LOG_ERROR("restore_rollback_failed", "Rollback failed; journal and old files retained for recovery");
        return;
    }
    sync();
    if (unlink(JOURNAL_PATH) == 0) sg_remove_tree(rollback_dir);
}

int sg_restore_archive(const char *title, uint32_t uid, const char *save_path,
                       const char *archive_path, long long *files_out, long long *bytes_out,
                       char *err_key, size_t err_cap) {
    set_errkey(err_key, err_cap, "io_error");
    if (sg_is_file(JOURNAL_PATH)) {
        set_errkey(err_key, err_cap, "restore_recovery_pending");
        return -1;
    }
    int is_ps4 = 0;
    if (!sg_valid_title(title) || !save_path || !sg_valid_save_path(save_path, uid, title, &is_ps4)) {
        set_errkey(err_key, err_cap, "bad_path");
        return -1;
    }
    if (!archive_path || sg_path_has_dotdot(archive_path) ||
        !(sg_path_is_tmp(archive_path) ||
          (strncmp(archive_path, SG_DATA_DIR "/backups/", strlen(SG_DATA_DIR "/backups/")) == 0))) {
        set_errkey(err_key, err_cap, "bad_path");
        return -1;
    }
    if (targets_running(title, NULL)) {
        set_errkey(err_key, err_cap, "game_running");
        return -1;
    }
    if (!sg_is_file(archive_path)) {
        set_errkey(err_key, err_cap, "archive_missing");
        return -1;
    }
    sg_mkdir_p(SG_TMP_DIR, 0777);
    char staging[512], rollback[512], journal_tmp[600];
    if (sg_tmp_path(staging, sizeof staging, "stage_", "") != 0 ||
        sg_tmp_path(rollback, sizeof rollback, "rollback_", "") != 0) {
        return -1;
    }
    if (sg_mkdir_p(staging, 0700) != 0) return -1;
    char title_dir[700];
    snprintf(title_dir, sizeof title_dir, "%s/%s", staging, title);
    long long xfiles = 0, xbytes = 0;
    char comment[512] = "";
    if (sg_zip_extract(archive_path, staging, comment, sizeof comment, &xfiles, &xbytes) != 0) {
        int e = errno;
        if (e == ENOSPC) set_errkey(err_key, err_cap, "no_space");
        else set_errkey(err_key, err_cap, "zip_invalid");
        sg_remove_tree(staging);
        return -1;
    }
    if (!sg_is_dir(title_dir)) {
        set_errkey(err_key, err_cap, "zip_invalid");
        sg_remove_tree(staging);
        return -1;
    }
    if (strstr(comment, "\"ps5upload\"")) {
        if (ps5upload_restore_prepare(title_dir) != 0) {
            set_errkey(err_key, err_cap, "zip_invalid");
            sg_remove_tree(staging);
            return -1;
        }
    }
    int files = count_files_recursive(title_dir);
    if (files <= 0) {
        set_errkey(err_key, err_cap, "zip_invalid");
        sg_remove_tree(staging);
        return -1;
    }

    int target_existed = sg_is_dir(save_path);
    if (!target_existed) {
        if (sg_mkdir_p(save_path, 0777) != 0) {
            set_errkey(err_key, err_cap, "io_error");
            sg_remove_tree(staging);
            return -1;
        }
    }
    if (sg_mkdir_p(rollback, 0700) != 0) {
        sg_remove_tree(staging);
        return -1;
    }
    if (target_existed) {
        long long rbbytes = 0;
        if (copy_tree_to(save_path, rollback, &rbbytes) != 0) {
            int e = errno;
            set_errkey(err_key, err_cap, e == ENOSPC ? "no_space" : "io_error");
            sg_remove_tree(staging);
            sg_remove_tree(rollback);
            return -1;
        }
    }
    /* journal so a crash / power loss mid-restore can be rolled back at next start */
    int jl = snprintf(journal_tmp, sizeof journal_tmp, "%s\n%s\n", save_path, rollback);
    if (jl <= 0 || sg_write_file_atomic(JOURNAL_PATH, journal_tmp, (size_t)jl, 0644) != 0) {
        set_errkey(err_key, err_cap, "io_error");
        sg_remove_tree(staging);
        sg_remove_tree(rollback);
        return -1;
    }
    if (sg_clear_dir(save_path) != 0) {
        rollback_copy(rollback, save_path);
        sg_remove_tree(staging);
        if (sg_is_file(JOURNAL_PATH)) set_errkey(err_key, err_cap, "restore_recovery_pending");
        return -1;
    }
    long long installed = 0;
    if (copy_tree_to(title_dir, save_path, &installed) != 0) {
        int e = errno;
        rollback_copy(rollback, save_path);
        sg_remove_tree(staging);
        set_errkey(err_key, err_cap, sg_is_file(JOURNAL_PATH) ? "restore_recovery_pending" :
                   (e == ENOSPC ? "no_space" : "io_error"));
        return -1;
    }
    sync();
    if (unlink(JOURNAL_PATH) != 0) {
        rollback_copy(rollback, save_path);
        sg_remove_tree(staging);
        return -1;
    }
    sg_remove_tree(staging);
    sg_remove_tree(rollback);
    sync();
    set_errkey(err_key, err_cap, "");
    if (files_out) *files_out = files;
    if (bytes_out) *bytes_out = installed;
    return 0;
}

void sg_restore_recover(void) {
    sg_mkdir_p(SG_TMP_DIR, 0777);
    char *j = read_text_file(JOURNAL_PATH, 4096, NULL);
    if (!j && sg_is_file(JOURNAL_PATH)) return;
    if (j) {
        char target[1024] = "", rollback[1024] = "";
        char *nl = strchr(j, '\n');
        if (nl) {
            *nl = '\0';
            snprintf(target, sizeof target, "%s", j);
            char *nl2 = strchr(nl + 1, '\n');
            if (nl2) *nl2 = '\0';
            snprintf(rollback, sizeof rollback, "%s", nl + 1);
        }
        free(j);
        int ok = 0;
        if (strncmp(target, "/user/home/", 11) == 0 && !sg_path_has_dotdot(target) &&
            strncmp(rollback, SG_TMP_DIR "/rollback_", strlen(SG_TMP_DIR "/rollback_")) == 0 &&
            sg_is_dir(rollback)) {
            LOG_WARN("restore_recovery", "Interrupted restore detected, rolling back");
            if (sg_clear_dir(target) == 0 && copy_tree_to(rollback, target, NULL) == 0) {
                sync();
                if (unlink(JOURNAL_PATH) != 0) return;
                ok = 1;
                LOG_INFO("restore_recovered", "Interrupted restore rolled back");
            } else {
                LOG_ERROR("restore_recovery_failed", "Rollback failed after interrupted restore. Keeping /data/PS5SaveGuard/tmp");
            }
        }
        if (!ok) return; /* keep tmp data for manual recovery */
    }
    /* fresh start: nothing in tmp belongs to a running operation */
    DIR *d = opendir(SG_TMP_DIR);
    if (d) {
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
            char p[2048];
            if (snprintf(p, sizeof p, "%s/%s", SG_TMP_DIR, de->d_name) < (int)sizeof p) sg_remove_tree(p);
        }
        closedir(d);
    }
}

/* ------------------------------------------------------------------ */
/* file helpers                                                        */
/* ------------------------------------------------------------------ */

int sg_fs_hash(const char *path, char crc_out[9], long long *size_out) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    const size_t bufsz = 256 * 1024;
    unsigned char *buf = (unsigned char *)malloc(bufsz);
    if (!buf) {
        close(fd);
        errno = ENOMEM;
        return -1;
    }
    uLong crc = crc32(0L, Z_NULL, 0);
    long long total = 0;
    for (;;) {
        ssize_t n = read(fd, buf, bufsz);
        if (n < 0) {
            if (errno == EINTR) continue;
            free(buf);
            close(fd);
            return -1;
        }
        if (n == 0) break;
        crc = crc32(crc, buf, (uInt)n);
        total += n;
    }
    free(buf);
    close(fd);
    snprintf(crc_out, 9, "%08x", (unsigned)(crc & 0xffffffffu));
    if (size_out) *size_out = total;
    return 0;
}

int sg_fs_stat(const char *path, int *exists, int *is_dir, long long *size_out, long long *mtime_out) {
    struct stat st;
    if (lstat(path, &st) != 0) {
        if (errno == ENOENT || errno == ENOTDIR) {
            *exists = 0;
            return 0;
        }
        return -1;
    }
    *exists = 1;
    if (is_dir) *is_dir = S_ISDIR(st.st_mode) ? 1 : 0;
    if (size_out) *size_out = (long long)st.st_size;
    if (mtime_out) *mtime_out = (long long)st.st_mtime;
    return 0;
}

int sg_fs_mkdir(const char *path) {
    return sg_mkdir_p(path, 0777);
}
