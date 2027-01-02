/* PS5 SaveGuard Agent - common helpers (MIT). */
#include "sg_common.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* ------------------------------------------------------------------ */
/* Unicode-aware text limits                                           */
/* ------------------------------------------------------------------ */

static int sg_ascii_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\f' || c == '\v';
}

int sg_utf8_count_span(const char *s, size_t n) {
    int count = 0;
    for (size_t i = 0; i < n; i++)
        if (((unsigned char)s[i] & 0xC0) != 0x80) count++;
    return count;
}

static void sg_trim_span(const char *in, const char **start, size_t *len) {
    if (!in) in = "";
    const unsigned char *a = (const unsigned char *)in;
    const unsigned char *b = a + strlen(in);
    while (a < b && sg_ascii_space(*a)) a++;
    while (b > a && sg_ascii_space(b[-1])) b--;
    *start = (const char *)a;
    *len = (size_t)(b - a);
}

int sg_note_normalize(char *out, size_t cap, const char *in) {
    if (!out || cap == 0) return -1;
    const char *start = NULL;
    size_t len = 0;
    sg_trim_span(in, &start, &len);
    if (sg_utf8_count_span(start, len) > SG_NOTE_MAX_CHARS) return -1;
    if (len + 1 > cap) return -1;
    if (len) memcpy(out, start, len);
    out[len] = '\0';
    return 0;
}

int sg_sync_text_normalize(char *out, size_t cap, const char *in, int required, size_t max_bytes) {
    if (!out || cap == 0) return -1;
    const char *start = NULL;
    size_t len = 0;
    sg_trim_span(in, &start, &len);
    if (required && len == 0) return -1;
    if (len > max_bytes || len + 1 > cap) return -1;
    for (size_t i = 0; i < len; i++) {
        unsigned char c = (unsigned char)start[i];
        if (c < 0x20 || c == 0x7f) return -1;
    }
    if (len) memcpy(out, start, len);
    out[len] = '\0';
    return 0;
}

/* ------------------------------------------------------------------ */
/* string buffer                                                       */
/* ------------------------------------------------------------------ */

void sbuf_init(sbuf *b) {
    b->data = NULL;
    b->len = 0;
    b->cap = 0;
    b->failed = 0;
}

void sbuf_free(sbuf *b) {
    free(b->data);
    b->data = NULL;
    b->len = b->cap = 0;
    b->failed = 0;
}

int sbuf_reserve(sbuf *b, size_t extra) {
    if (b->failed) return -1;
    if (extra >= SIZE_MAX - b->len) { b->failed = 1; return -1; }
    size_t required = b->len + extra + 1;
    if (required <= b->cap) return 0;
    size_t ncap = b->cap ? b->cap : 256;
    while (ncap < required) ncap = ncap > SIZE_MAX / 2 ? required : ncap * 2;
    char *p = (char *)realloc(b->data, ncap);
    if (!p) { b->failed = 1; return -1; }
    b->data = p;
    b->cap = ncap;
    return 0;
}

int sbuf_append(sbuf *b, const char *data, size_t len) {
    if (sbuf_reserve(b, len) != 0) return -1;
    memcpy(b->data + b->len, data, len);
    b->len += len;
    b->data[b->len] = '\0';
    return 0;
}

int sbuf_puts(sbuf *b, const char *s) {
    return sbuf_append(b, s, strlen(s));
}

int sbuf_putc(sbuf *b, char c) {
    return sbuf_append(b, &c, 1);
}

int sbuf_printf(sbuf *b, const char *fmt, ...) {
    va_list ap, ap2;
    va_start(ap, fmt);
    va_copy(ap2, ap);
    int need = vsnprintf(NULL, 0, fmt, ap);
    va_end(ap);
    if (need < 0) {
        b->failed = 1;
        va_end(ap2);
        return -1;
    }
    if (sbuf_reserve(b, (size_t)need) != 0) {
        va_end(ap2);
        return -1;
    }
    vsnprintf(b->data + b->len, (size_t)need + 1, fmt, ap2);
    va_end(ap2);
    b->len += (size_t)need;
    return 0;
}

int sbuf_append_json_string(sbuf *b, const char *s) {
    if (sbuf_putc(b, '"') != 0) return -1;
    for (const unsigned char *p = (const unsigned char *)(s ? s : ""); *p; p++) {
        unsigned char c = *p;
        switch (c) {
        case '"': if (sbuf_puts(b, "\\\"") != 0) return -1; break;
        case '\\': if (sbuf_puts(b, "\\\\") != 0) return -1; break;
        case '\b': if (sbuf_puts(b, "\\b") != 0) return -1; break;
        case '\f': if (sbuf_puts(b, "\\f") != 0) return -1; break;
        case '\n': if (sbuf_puts(b, "\\n") != 0) return -1; break;
        case '\r': if (sbuf_puts(b, "\\r") != 0) return -1; break;
        case '\t': if (sbuf_puts(b, "\\t") != 0) return -1; break;
        default:
            if (c < 0x20) {
                if (sbuf_printf(b, "\\u%04x", c) != 0) return -1;
            } else {
                if (sbuf_putc(b, (char)c) != 0) return -1;
            }
        }
    }
    return sbuf_putc(b, '"');
}

/* ------------------------------------------------------------------ */
/* tiny JSON reader (for request bodies written by our own adapter)    */
/* ------------------------------------------------------------------ */

static const char *find_key_value(const char *json, const char *key) {
    char needle[128];
    int n = snprintf(needle, sizeof needle, "\"%s\"", key);
    if (n <= 0 || (size_t)n >= sizeof needle) return NULL;
    const char *p = json;
    while ((p = strstr(p, needle)) != NULL) {
        const char *q = p + n;
        while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
        if (*q == ':') {
            q++;
            while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
            return q;
        }
        p += n;
    }
    return NULL;
}

static int hexval(int c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

int sg_json_get_string(const char *json, const char *key, char *out, size_t cap) {
    if (!json || !key || !out || cap == 0) return -1;
    out[0] = '\0';
    const char *p = find_key_value(json, key);
    if (!p) return 0;
    if (*p != '"') return -1;
    p++;
    size_t o = 0;
    while (*p && *p != '"') {
        unsigned char c = (unsigned char)*p++;
        if (c == '\\') {
            char e = *p++;
            if (e == '\0') return -1;
            switch (e) {
            case '"': c = '"'; break;
            case '\\': c = '\\'; break;
            case '/': c = '/'; break;
            case 'b': c = '\b'; break;
            case 'f': c = '\f'; break;
            case 'n': c = '\n'; break;
            case 'r': c = '\r'; break;
            case 't': c = '\t'; break;
            case 'u': {
                int h0 = hexval(p[0]), h1 = hexval(p[1]), h2 = hexval(p[2]), h3 = hexval(p[3]);
                if (h0 < 0 || h1 < 0 || h2 < 0 || h3 < 0) return -1;
                unsigned cp = (unsigned)(h0 << 12 | h1 << 8 | h2 << 4 | h3);
                p += 4;
                if (cp < 0x80) {
                    c = (unsigned char)cp;
                } else {
                    /* request paths are ASCII; encode BMP as UTF-8 */
                    if (o + 3 >= cap) return -1;
                    if (cp < 0x800) {
                        out[o++] = (char)(0xC0 | (cp >> 6));
                        out[o++] = (char)(0x80 | (cp & 0x3F));
                    } else {
                        out[o++] = (char)(0xE0 | (cp >> 12));
                        out[o++] = (char)(0x80 | ((cp >> 6) & 0x3F));
                        out[o++] = (char)(0x80 | (cp & 0x3F));
                    }
                    continue;
                }
                break;
            }
            default: c = (unsigned char)e; break;
            }
        }
        if (o + 1 >= cap) return -1;
        out[o++] = (char)c;
    }
    if (*p != '"') return -1;
    out[o] = '\0';
    return 1;
}

int sg_json_get_u64(const char *json, const char *key, unsigned long long *out) {
    if (!json || !key || !out) return -1;
    const char *p = find_key_value(json, key);
    if (!p) return 0;
    if (!isdigit((unsigned char)*p)) return -1;
    errno = 0;
    char *end = NULL;
    unsigned long long v = strtoull(p, &end, 10);
    if (errno != 0 || end == p) return -1;
    *out = v;
    return 1;
}

/* ------------------------------------------------------------------ */
/* file system helpers                                                 */
/* ------------------------------------------------------------------ */

int sg_mkdir_p(const char *path, mode_t mode) {
    char buf[2048];
    size_t len = strlen(path);
    if (len == 0 || len >= sizeof buf) return -1;
    memcpy(buf, path, len + 1);
    while (len > 1 && buf[len - 1] == '/') buf[--len] = '\0';
    for (char *p = buf + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(buf, mode) != 0 && errno != EEXIST) return -1;
            *p = '/';
        }
    }
    if (mkdir(buf, mode) != 0 && errno != EEXIST) return -1;
    return sg_is_dir(buf) ? 0 : -1;
}

int sg_is_dir(const char *path) {
    struct stat st;
    return path && stat(path, &st) == 0 && S_ISDIR(st.st_mode);
}

int sg_is_file(const char *path) {
    struct stat st;
    return path && stat(path, &st) == 0 && S_ISREG(st.st_mode);
}

static int write_all(int fd, const void *data, size_t len) {
    const char *p = (const char *)data;
    while (len > 0) {
        ssize_t w = write(fd, p, len);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) return -1;
        p += w;
        len -= (size_t)w;
    }
    return 0;
}

int sg_copy_file(const char *src, const char *dst, mode_t mode, long long *bytes_out) {
    int in = open(src, O_RDONLY);
    if (in < 0) return -1;
    struct stat st;
    if (fstat(in, &st) != 0 || !S_ISREG(st.st_mode)) {
        close(in);
        errno = EINVAL;
        return -1;
    }
    int out = open(dst, O_WRONLY | O_CREAT | O_TRUNC, mode ? mode : 0644);
    if (out < 0) {
        int e = errno;
        close(in);
        errno = e;
        return -1;
    }
    const size_t bufsz = 256 * 1024;
    char *buf = (char *)malloc(bufsz);
    if (!buf) {
        close(in);
        close(out);
        errno = ENOMEM;
        return -1;
    }
    long long total = 0;
    int rc = 0;
    for (;;) {
        ssize_t n = read(in, buf, bufsz);
        if (n < 0) {
            if (errno == EINTR) continue;
            rc = -1;
            break;
        }
        if (n == 0) break;
        if (write_all(out, buf, (size_t)n) != 0) {
            rc = -1;
            break;
        }
        total += n;
    }
    if (rc == 0 && fsync(out) != 0) rc = -1;
    int saved = errno;
    free(buf);
    close(in);
    close(out);
    if (rc != 0) {
        unlink(dst);
        errno = saved;
        return -1;
    }
    if (bytes_out) *bytes_out = total;
    return 0;
}

int sg_remove_tree(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0) return errno == ENOENT ? 0 : -1;
    if (S_ISDIR(st.st_mode)) {
        DIR *d = opendir(path);
        if (!d) return -1;
        struct dirent *de;
        int rc = 0;
        while ((de = readdir(d)) != NULL) {
            if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
            char child[2048];
            if (snprintf(child, sizeof child, "%s/%s", path, de->d_name) >= (int)sizeof child) {
                rc = -1;
                continue;
            }
            if (sg_remove_tree(child) != 0) rc = -1;
        }
        closedir(d);
        if (rmdir(path) != 0 && errno != ENOENT) rc = -1;
        return rc;
    }
    if (unlink(path) != 0 && errno != ENOENT) return -1;
    return 0;
}

int sg_clear_dir(const char *path) {
    DIR *d = opendir(path);
    if (!d) return errno == ENOENT ? 0 : -1;
    struct dirent *de;
    int rc = 0;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char child[2048];
        if (snprintf(child, sizeof child, "%s/%s", path, de->d_name) >= (int)sizeof child) {
            rc = -1;
            continue;
        }
        if (sg_remove_tree(child) != 0) rc = -1;
    }
    closedir(d);
    return rc;
}

static int size_recursive(const char *path, long long *total) {
    struct stat st;
    if (lstat(path, &st) != 0) return -1;
    if (S_ISREG(st.st_mode)) {
        *total += (long long)st.st_size;
        return 0;
    }
    if (!S_ISDIR(st.st_mode)) return 0;
    DIR *d = opendir(path);
    if (!d) return -1;
    struct dirent *de;
    int rc = 0;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char child[2048];
        if (snprintf(child, sizeof child, "%s/%s", path, de->d_name) >= (int)sizeof child) {
            rc = -1;
            continue;
        }
        if (size_recursive(child, total) != 0) rc = -1;
    }
    closedir(d);
    return rc;
}

long long sg_path_size(const char *path) {
    long long total = 0;
    if (size_recursive(path, &total) != 0) return -1;
    return total;
}

int sg_fsync_dir(const char *dir) {
    int fd = open(dir, O_RDONLY);
    if (fd < 0) return -1;
    int rc = fsync(fd);
    close(fd);
    return rc;
}

int sg_write_file_atomic(const char *path, const void *data, size_t len, mode_t mode) {
    char tmp[2048];
    if (snprintf(tmp, sizeof tmp, "%s.sg_tmp_%d", path, (int)getpid()) >= (int)sizeof tmp) return -1;
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, mode ? mode : 0644);
    if (fd < 0) return -1;
    int rc = write_all(fd, data, len);
    if (rc == 0) rc = fsync(fd);
    close(fd);
    if (rc == 0) rc = rename(tmp, path);
    if (rc != 0) unlink(tmp);
    return rc;
}

/* ------------------------------------------------------------------ */
/* validation                                                          */
/* ------------------------------------------------------------------ */

int sg_safe_component(const char *s) {
    if (!s) return 0;
    size_t n = strlen(s);
    if (n == 0 || n > 64) return 0;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        if (!(isalnum(c) || c == '_' || c == '-')) return 0;
    }
    return 1;
}

int sg_valid_title(const char *s) {
    if (!s) return 0;
    size_t n = strlen(s);
    if (n == 0 || n > 32) return 0;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        if (!(isalnum(c) || c == '_' || c == '-')) return 0;
    }
    return 1;
}

int sg_valid_user_hex(const char *s) {
    if (!s) return 0;
    for (int i = 0; i < 8; i++)
        if (hexval((unsigned char)s[i]) < 0) return 0;
    return s[8] == '\0';
}

int sg_path_has_dotdot(const char *path) {
    const char *p = path;
    while (*p) {
        const char *slash = strchr(p, '/');
        size_t len = slash ? (size_t)(slash - p) : strlen(p);
        if (len == 2 && p[0] == '.' && p[1] == '.') return 1;
        if (!slash) break;
        p = slash + 1;
    }
    return 0;
}

static int under_root(const char *path, const char *root) {
    size_t n = strlen(root);
    if (strncmp(path, root, n) != 0) return 0;
    return path[n] == '/' || path[n] == '\0';
}

int sg_path_under_sg(const char *path) {
    if (!path || path[0] != '/' || strlen(path) >= 1024) return 0;
    if (sg_path_has_dotdot(path)) return 0;
    if (under_root(path, SG_DATA_DIR)) return 1;
    char root[64];
    for (int i = 0; i < 16; i++) {
        snprintf(root, sizeof root, "/mnt/ext%d/PS5SaveGuard", i);
        if (under_root(path, root)) return 1;
        snprintf(root, sizeof root, "/mnt/usb%d/PS5SaveGuard", i);
        if (under_root(path, root)) return 1;
    }
    return 0;
}

int sg_path_is_tmp(const char *path) {
    if (!path || sg_path_has_dotdot(path)) return 0;
    size_t n = strlen(SG_TMP_DIR);
    if (strncmp(path, SG_TMP_DIR, n) != 0) return 0;
    return path[n] == '/' && path[n + 1] != '\0' && strlen(path) < 1024;
}

void sg_format_user(char out[9], uint32_t uid) {
    snprintf(out, 9, "%08x", (unsigned)uid);
}

int sg_valid_save_path(const char *path, uint32_t uid, const char *title, int *is_ps4_out) {
    if (!path || !title || !sg_valid_title(title)) return 0;
    char prefix[64];
    char userhex[9];
    sg_format_user(userhex, uid);
    int n = snprintf(prefix, sizeof prefix, "/user/home/%s/", userhex);
    if (n <= 0 || (size_t)n >= sizeof prefix) return 0;
    if (strncmp(path, prefix, (size_t)n) != 0) return 0;
    const char *rest = path + n;
    int is_ps4 = 0;
    if (strncmp(rest, "savedata_prospero/", 18) == 0) {
        rest += 18;
        is_ps4 = 0;
    } else if (strncmp(rest, "savedata/", 9) == 0) {
        rest += 9;
        is_ps4 = 1;
    } else {
        return 0;
    }
    if (strchr(rest, '/') != NULL) return 0;
    if (strcmp(rest, title) != 0) return 0;
    if (strlen(path) >= 512) return 0;
    if (is_ps4_out) *is_ps4_out = is_ps4;
    return 1;
}

/* ------------------------------------------------------------------ */
/* misc                                                                */
/* ------------------------------------------------------------------ */

int64_t sg_now_ts(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_REALTIME, &ts) != 0) return (int64_t)time(NULL);
    return (int64_t)ts.tv_sec;
}

int64_t sg_mono_us(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    return (int64_t)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

void sg_iso_time(int64_t t, char out[32]) {
    time_t tt = (time_t)t;
    struct tm tmv;
    if (gmtime_r(&tt, &tmv) == NULL) {
        snprintf(out, 32, "1970-01-01T00:00:00Z");
        return;
    }
    snprintf(out, 32, "%04d-%02d-%02dT%02d:%02d:%02dZ", tmv.tm_year + 1900, tmv.tm_mon + 1,
             tmv.tm_mday, tmv.tm_hour, tmv.tm_min, tmv.tm_sec);
}

int64_t sg_parse_iso(const char *s) {
    int y = 0, mo = 0, d = 0, h = 0, mi = 0, se = 0;
    if (!s || sscanf(s, "%4d-%2d-%2dT%2d:%2d:%2d", &y, &mo, &d, &h, &mi, &se) != 6) return 0;
    if (mo < 1 || mo > 12 || d < 1 || d > 31) return 0;
    /* days from civil (Howard Hinnant) */
    int yy = y - (mo <= 2);
    int era = (yy >= 0 ? yy : yy - 399) / 400;
    unsigned yoe = (unsigned)(yy - era * 400);
    unsigned doy = (153u * (unsigned)(mo + (mo > 2 ? -3 : 9)) + 2u) / 5u + (unsigned)d - 1u;
    unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    long long days = (long long)era * 146097 + (long long)doe - 719468;
    return (int64_t)days * 86400 + h * 3600 + mi * 60 + se;
}

int sg_const_time_eq(const char *a, const char *b) {
    if (!a || !b) return 0;
    size_t la = strlen(a), lb = strlen(b);
    unsigned char diff = (unsigned char)(la != lb);
    size_t n = la > lb ? la : lb;
    for (size_t i = 0; i < n; i++) {
        unsigned char ca = i < la ? (unsigned char)a[i] : 0;
        unsigned char cb = i < lb ? (unsigned char)b[i] : 0;
        diff |= (unsigned char)(ca ^ cb);
    }
    return diff == 0;
}
