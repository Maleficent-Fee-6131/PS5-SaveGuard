// PS5 SaveGuard Installer (Phase 3)
//
// Runs once per start (manually from Payload Manager / ELF loader, or from the loader's autoload list):
//   * If /data/homebrew/PS5-SaveGuard.exfat and the agent ELF are present and valid, the installer is
//     skipped completely (no writes) and only the runtime is ensured (agent running).
//   * If the image or the agent is missing or damaged (bad exFAT structure, wrong size, checksum mismatch),
//     the installer unpacks the embedded assets (GUI image + agent), verifies SHA-256 and size, writes
//     atomically, records the installation manifest (/data/PS5SaveGuard/install.json) and removes only its
//     temporary files. After a fresh/repaired image it asks ShadowMount+ to scan once (register the title).
//   * Runtime: it only makes sure the AGENT is running (starts saveguard_agent.elf through the ELF loader on
//     127.0.0.1:9021 if 127.0.0.1:8799 does not answer). It never starts the GUI: the user opens
//     "PS5 SaveGuard" from the home screen. The installer exits after this check.
// User data (config.json, backups, agent token) is never touched.
//
// Build: installer/build_installer.py (defines SG_INSTALLER_VERSION and the embedded asset hashes).
// The installer is self-contained (GUI image + agent embedded, zlib-compressed) and links no network code.
#include <arpa/inet.h>
#include <zlib.h>
// Embedded zlib-compressed release assets (installer/build_installer.py).
extern const unsigned char sg_embedded_exfat_z[], sg_embedded_exfat_z_end[];
extern const unsigned char sg_embedded_agent_z[], sg_embedded_agent_z_end[];
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#include "sg_sha256.h"
#include "parse.h"

#ifndef SG_INSTALLER_VERSION
#define SG_INSTALLER_VERSION "0.0.0-dev"
#endif
#ifndef SG_EMBEDDED_EXFAT_SHA256
#define SG_EMBEDDED_EXFAT_SHA256 ""
#endif
#ifndef SG_EMBEDDED_AGENT_SHA256
#define SG_EMBEDDED_AGENT_SHA256 ""
#endif

#define DATA_DIR "/data/PS5SaveGuard"
#define LOG_PATH DATA_DIR "/installer.log"
#define MANIFEST_PATH DATA_DIR "/install.json"
#define MANIFEST_TMP DATA_DIR "/install.json.tmp"
#define AGENT_DIR DATA_DIR "/agent"
#define AGENT_PATH AGENT_DIR "/saveguard_agent.elf"
#define AGENT_TMP AGENT_DIR "/saveguard_agent.elf.download"
#define AGENT_SHA_PATH AGENT_DIR "/saveguard_agent.sha256"
#define APP_DIR "/data/homebrew"
#define APP_PATH APP_DIR "/PS5-SaveGuard.exfat"
#define APP_TMP APP_DIR "/PS5-SaveGuard.exfat.download"
#define BOOTED_PATH DATA_DIR "/update/booted.txt"
#define UPDATE_DIR DATA_DIR "/update"
#define UPDATE_REQUEST UPDATE_DIR "/install-request.txt"
#define UPDATE_RECEIPT UPDATE_DIR "/install-receipt.txt"
#define OFFER_FLAG DATA_DIR "/update/offer_update.flag"
#define ASSET_EXFAT "PS5-SaveGuard.exfat"
#define ASSET_AGENT "saveguard_agent.elf"
#define TITLE_ID "PPSA99187"
#define LOCK_PORT 34198
#define ELF_LOADER_PORT 9021
#define AGENT_PORT 8799
#define SHADOWMOUNT_PORT 10101

typedef struct {
    int ok;
    char version[64], exfat_sha[65], agent_sha[65];
    unsigned long long exfat_size, agent_size;
} Manifest;

// ---- system notification (best effort) ------------------------------------------

static void note(const char *fmt, ...);

typedef struct {
    char reserved[45];
    char message[3075];
} NotifyRequest;

extern int sceKernelSendNotificationRequest(int, NotifyRequest *, size_t, int);

static void notify_user(const char *text) {
    NotifyRequest *req = calloc(1, sizeof *req);
    if (!req) return;
    snprintf(req->message, sizeof req->message, "%s", text);
    int rc = sceKernelSendNotificationRequest(0, req, sizeof *req, 0);
    if (rc != 0) note("warning: system notification failed (%d)", rc);
    free(req);
}

// ---- logging ------------------------------------------------------------------

static void mkdir_p(const char *path) {
    char tmp[1024];
    snprintf(tmp, sizeof tmp, "%s", path);
    for (char *p = tmp + 1; *p; ++p) {
        if (*p != '/') continue;
        *p = 0;
        mkdir(tmp, 0777);
        *p = '/';
    }
    mkdir(tmp, 0777);
}

static void note(const char *fmt, ...) {
    char line[1400];
    va_list args;
    va_start(args, fmt);
    vsnprintf(line, sizeof line, fmt, args);
    va_end(args);
    struct stat st;
    if (stat(LOG_PATH, &st) == 0 && st.st_size > 128 * 1024) {
        char old[1100];
        snprintf(old, sizeof old, "%s.old", LOG_PATH);
        rename(LOG_PATH, old);
    }
    FILE *f = fopen(LOG_PATH, "a");
    if (!f) return;
    fprintf(f, "[%ld] %s\n", (long)time(NULL), line);
    fclose(f);
}

// ---- small helpers ------------------------------------------------------------

static int read_file(const char *path, char **out, size_t max, size_t *len_out) {
    *out = NULL;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0 || (size_t)st.st_size > max) {
        close(fd);
        return -1;
    }
    size_t n = (size_t)st.st_size;
    char *buf = malloc(n + 1);
    if (!buf) { close(fd); return -1; }
    size_t off = 0;
    while (off < n) {
        ssize_t r = read(fd, buf + off, n - off);
        if (r <= 0) break;
        off += (size_t)r;
    }
    close(fd);
    if (off != n) { free(buf); return -1; }
    buf[n] = 0;
    *out = buf;
    if (len_out) *len_out = n;
    return 0;
}

static int write_atomic(const char *path, const char *data, size_t len, const char *tmp_path) {
    char tmp[1100];
    if (tmp_path) snprintf(tmp, sizeof tmp, "%s", tmp_path);
    else snprintf(tmp, sizeof tmp, "%s.tmp", path);
    int fd = open(tmp, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) return -1;
    size_t off = 0;
    int ok = 1;
    while (off < len) {
        ssize_t w = write(fd, data + off, len - off);
        if (w <= 0) { ok = 0; break; }
        off += (size_t)w;
    }
    if (ok && fsync(fd) != 0) ok = 0;
    if (close(fd) != 0) ok = 0;
    if (!ok || rename(tmp, path) != 0) { unlink(tmp); return -1; }
    return 0;
}

static uint16_t rd16_le(const uint8_t *p) { return (uint16_t)(p[0] | ((uint16_t)p[1] << 8)); }
static uint32_t rd32(const uint8_t *p) { return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24); }
static uint64_t rd64(const uint8_t *p) { return (uint64_t)rd32(p) | ((uint64_t)rd32(p + 4) << 32); }

// ---- configuration / manifest --------------------------------------------------

static void read_manifest(Manifest *m) {
    memset(m, 0, sizeof *m);
    char *t = NULL;
    if (read_file(MANIFEST_PATH, &t, 64 * 1024, NULL) != 0) return;
    char sha[65];
    unsigned long long sz = 0;
    if (json_str_key(t, "exfat_sha256", sha, sizeof sha) && is_hex64(sha) &&
        json_ull_key(t, "exfat_size", &sz) && sz > 0) {
        snprintf(m->exfat_sha, sizeof m->exfat_sha, "%s", sha);
        m->exfat_size = sz;
        json_str_key(t, "version", m->version, sizeof m->version);
        m->ok = 1;
    }
    free(t);
}

static void write_manifest(const char *version, const char *exfat_sha, unsigned long long exfat_size,
                           const char *agent_sha, unsigned long long agent_size) {
    char text[512];
    snprintf(text, sizeof text,
             "{\"version\":\"%s\",\"exfat_sha256\":\"%s\",\"exfat_size\":%llu,\"agent_sha256\":\"%s\",\"agent_size\":%llu}\n",
             version, exfat_sha, exfat_size, agent_sha, agent_size);
    if (write_atomic(MANIFEST_PATH, text, strlen(text), MANIFEST_TMP) != 0)
        note("warning: could not write %s: %s", MANIFEST_PATH, strerror(errno));
}

static void read_agent_expected(char out[65]) {
    out[0] = 0;
    char *t = NULL;
    if (read_file(AGENT_SHA_PATH, &t, 256, NULL) == 0) {
        char *p = t;
        while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') ++p;
        char line[80];
        size_t i = 0;
        while (*p && *p != '\n' && *p != '\r' && i + 1 < sizeof line) line[i++] = *p++;
        line[i] = 0;
        if (is_hex64(line)) {
            for (i = 0; i < 64; ++i) if (line[i] >= 'A' && line[i] <= 'F') line[i] += 'a' - 'A';
            snprintf(out, 65, "%s", line);
        }
        free(t);
    }
    if (!out[0] && is_hex64(SG_EMBEDDED_AGENT_SHA256)) snprintf(out, 65, "%s", SG_EMBEDDED_AGENT_SHA256);
}

// ---- release source ------------------------------------------------------------

static int file_sha256(const char *path, char out[65]) {
    return sg_sha256_file(path, out) == 0 && is_hex64(out) ? 0 : -1;
}

// ---- exFAT validation ----------------------------------------------------------

static int read_exact(int fd, void *buf, size_t n, off_t off) {
    size_t got = 0;
    while (got < n) {
        ssize_t r = pread(fd, (char *)buf + got, n - got, off + (off_t)got);
        if (r <= 0) return -1;
        got += (size_t)r;
    }
    return 0;
}

// Checks the exFAT boot sector, that the file size equals the volume length and that the root directory
// holds eboot.bin and sce_sys. Returns 0 when the image is structurally complete.
static int validate_exfat_structure(const char *path, unsigned long long *size_out, char *why, size_t whysz) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) { snprintf(why, whysz, "not readable: %s", strerror(errno)); return -1; }
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) { snprintf(why, whysz, "not a regular file"); close(fd); return -1; }
    unsigned long long fsize = (unsigned long long)st.st_size;
    if (fsize < 4096) { snprintf(why, whysz, "file too small (%llu bytes)", fsize); close(fd); return -1; }
    uint8_t bs[512];
    if (read_exact(fd, bs, sizeof bs, 0) != 0) { snprintf(why, whysz, "cannot read boot sector"); close(fd); return -1; }
    if (memcmp(bs + 3, "EXFAT   ", 8) != 0) { snprintf(why, whysz, "not an exFAT image"); close(fd); return -1; }
    if (bs[510] != 0x55 || bs[511] != 0xAA) { snprintf(why, whysz, "exFAT boot signature missing"); close(fd); return -1; }
    unsigned bps_shift = bs[108], spc_shift = bs[109];
    if (bps_shift < 9 || bps_shift > 12 || spc_shift > 25 - bps_shift) { snprintf(why, whysz, "invalid sector/cluster shift"); close(fd); return -1; }
    unsigned long long bps = 1ULL << bps_shift;
    unsigned long long cluster_size = bps << spc_shift;
    unsigned long long vol_len = rd64(bs + 72);
    uint32_t fat_off = rd32(bs + 80), fat_len = rd32(bs + 84), heap_off = rd32(bs + 88), cluster_count = rd32(bs + 92), root_cluster = rd32(bs + 96);
    if (vol_len == 0 || vol_len >= (1ULL << 52)) { snprintf(why, whysz, "invalid volume length"); close(fd); return -1; }
    unsigned long long expect = vol_len * bps;
    if (expect != fsize) {
        snprintf(why, whysz, "size %llu does not match exFAT volume length %llu (incomplete or damaged image)", fsize, expect);
        close(fd); return -1;
    }
    if (fat_len == 0 || fat_off == 0 || heap_off < fat_off + fat_len || cluster_count == 0 || root_cluster < 2 || root_cluster - 2 >= cluster_count) {
        snprintf(why, whysz, "invalid exFAT layout fields"); close(fd); return -1;
    }
    unsigned long long root_off = (unsigned long long)heap_off * bps + (unsigned long long)(root_cluster - 2) * cluster_size;
    if (cluster_size > 1024 * 1024 || root_off + cluster_size > fsize) { snprintf(why, whysz, "root directory out of range"); close(fd); return -1; }
    uint8_t *root = malloc((size_t)cluster_size);
    if (!root) { snprintf(why, whysz, "out of memory"); close(fd); return -1; }
    if (read_exact(fd, root, (size_t)cluster_size, (off_t)root_off) != 0) {
        snprintf(why, whysz, "cannot read root directory"); free(root); close(fd); return -1;
    }
    int has_eboot = 0, has_sce = 0;
    size_t i = 0;
    while (i + 32 <= cluster_size) {
        uint8_t *e = root + i;
        if (e[0] == 0) break;
        if (e[0] != 0x85) { i += 32; continue; }
        unsigned secs = e[1];
        if (secs < 2 || i + 32 * (1 + secs) > cluster_size) break;
        uint8_t *stream = root + i + 32;
        unsigned attr = (unsigned)rd16_le(e + 4);
        if (stream[0] == 0xC0) { // exFAT stream extension entry
            unsigned chars = stream[3];
            char name[256];
            unsigned k = 0, o = 0;
            for (unsigned s = 0; s < secs - 1 && o < chars && k + 32 <= (secs - 1) * 32; ++s, k += 32) {
                uint8_t *ne = root + i + 64 + k;
                if ((ne[0] & 0xE0) != 0xC0) break;
                for (int c = 0; c < 15 && o < chars; ++c, ++o) {
                    uint16_t ch = (uint16_t)(ne[2 + c * 2] | (ne[2 + c * 2 + 1] << 8));
                    if (!ch) break;
                    if (o + 1 < sizeof name) name[o] = ch < 128 ? (char)ch : '?';
                }
            }
            if (o >= sizeof name) o = sizeof name - 1;
            name[o] = 0;
            if (!strcasecmp(name, "eboot.bin") && !(attr & 0x10)) has_eboot = 1;
            if (!strcasecmp(name, "sce_sys") && (attr & 0x10)) has_sce = 1;
        }
        i += 32 * (1 + secs);
    }
    free(root);
    close(fd);
    if (!has_eboot || !has_sce) {
        snprintf(why, whysz, "root directory is missing %s (incomplete image)", !has_eboot ? "eboot.bin" : "sce_sys");
        return -1;
    }
    if (size_out) *size_out = fsize;
    return 0;
}

// ---- sockets: health check, ELF loader, ShadowMount+ ---------------------------

static int connect_loopback(int port, int timeout_ms, char *err, size_t errsz) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) { snprintf(err, errsz, "socket failed"); return -1; }
    struct timeval tv = {timeout_ms / 1000, (timeout_ms % 1000) * 1000};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)port);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (connect(fd, (struct sockaddr *)&a, sizeof a) != 0) {
        snprintf(err, errsz, "connect 127.0.0.1:%d failed: %s", port, strerror(errno));
        close(fd);
        return -1;
    }
    return fd;
}

static int send_all(int fd, const void *data, size_t n) {
    const char *p = (const char *)data;
    while (n) {
        ssize_t w = send(fd, p, n, 0);
        if (w <= 0) return -1;
        p += w; n -= (size_t)w;
    }
    return 0;
}

static int agent_health_details(char *version, size_t vsz, int *pid_out) {
    if (version && vsz) version[0] = 0;
    if (pid_out) *pid_out = -1;
    char err[64];
    int fd = connect_loopback(AGENT_PORT, 2000, err, sizeof err);
    if (fd < 0) return 0;
    const char *req = "GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
    if (send_all(fd, req, strlen(req)) != 0) { close(fd); return 0; }
    char buf[2048];
    size_t used = 0;
    for (;;) {
        ssize_t r = recv(fd, buf + used, sizeof buf - 1 - used, 0);
        if (r <= 0) break;
        used += (size_t)r;
        buf[used] = 0;
        if (used >= sizeof buf - 1 || strstr(buf, "\"time\":")) break;
    }
    close(fd);
    buf[used] = 0;
    int status = 0;
    if (sscanf(buf, "HTTP/%*s %d", &status) != 1 || status != 200) return 0;
    char *body = strstr(buf, "\r\n\r\n");
    if (!body || !strstr(body, "\"ok\":true") || !strstr(body, "\"service\":\"PS5 SaveGuard\"")) return 0;
    if (version && vsz) json_str_key(body, "version", version, vsz);
    if (pid_out) {
        unsigned long long pid = 0;
        if (json_ull_key(body, "pid", &pid) && pid > 0 && pid <= 0x7fffffffULL) *pid_out = (int)pid;
    }
    return 1;
}

static int agent_healthy(void) {
    return agent_health_details(NULL, 0, NULL);
}

/* Ask a SaveGuard agent that supports the loopback-only endpoint to exit cleanly after
 * answering. Old agents return 404/405: the installer then reports a required restart
 * instead of claiming the old process was replaced. */
static int request_agent_restart(int *status_out) {
    if (status_out) *status_out = 0;
    char err[64];
    int fd = connect_loopback(AGENT_PORT, 2000, err, sizeof err);
    if (fd < 0) return 0;
    const char *req = "POST /agent/restart HTTP/1.0\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
    if (send_all(fd, req, strlen(req)) != 0) { close(fd); return 0; }
    char buf[1024];
    size_t used = 0;
    for (;;) {
        ssize_t r = recv(fd, buf + used, sizeof buf - 1 - used, 0);
        if (r <= 0) break;
        used += (size_t)r;
        buf[used] = 0;
        if (used >= sizeof buf - 1) break;
    }
    close(fd);
    buf[used] = 0;
    int code = 0;
    if (sscanf(buf, "HTTP/%*s %d", &code) != 1) return 0;
    if (status_out) *status_out = code;
    return code == 200 && strstr(buf, "\"restarting\":true");
}

static int send_elf_to_loader(const char *path, char *err, size_t errsz) {
    int file = open(path, O_RDONLY);
    if (file < 0) { snprintf(err, errsz, "cannot open %s: %s", path, strerror(errno)); return -1; }
    int fd = connect_loopback(ELF_LOADER_PORT, 5000, err, errsz);
    if (fd < 0) { close(file); return -1; }
    char buf[65536];
    int ok = 1;
    for (;;) {
        ssize_t r = read(file, buf, sizeof buf);
        if (r == 0) break;
        if (r < 0) { ok = 0; break; }
        if (send_all(fd, buf, (size_t)r) != 0) { ok = 0; break; }
    }
    close(file);
    shutdown(fd, SHUT_WR);
    struct timeval tv = {0, 300000};
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    char tmp[64];
    (void)recv(fd, tmp, sizeof tmp, 0);
    close(fd);
    if (!ok) { snprintf(err, errsz, "sending %s to the ELF loader failed", path); return -1; }
    return 0;
}

static int wait_agent(int attempts) {
    for (int i = 0; i < attempts; ++i) {
        if (agent_healthy()) return 1;
        usleep(500 * 1000);
    }
    return 0;
}

// POST /api/v1/<route> to ShadowMount+ on loopback; returns the response body (malloc'd, NUL-terminated) after
// the HTTP headers, or NULL when ShadowMount+ cannot be reached.
static char *shadow_post(const char *route, const char *body, int *status) {
    char err[64];
    int fd = connect_loopback(SHADOWMOUNT_PORT, 5000, err, sizeof err);
    if (fd < 0) return NULL;
    char req[2048];
    int n = snprintf(req, sizeof req, "POST /api/v1/%s HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                     "Content-Length: %zu\r\nConnection: close\r\n\r\n%s", route, strlen(body), body);
    if (n <= 0 || n >= (int)sizeof req || send_all(fd, req, (size_t)n) != 0) { close(fd); return NULL; }
    size_t cap = 64 * 1024, used = 0;
    char *reply = malloc(cap + 1);
    if (!reply) { close(fd); return NULL; }
    for (;;) {
        if (used == cap) {
            if (cap >= 2 * 1024 * 1024) { free(reply); close(fd); return NULL; }
            cap *= 2;
            char *grown = realloc(reply, cap + 1);
            if (!grown) { free(reply); close(fd); return NULL; }
            reply = grown;
        }
        ssize_t r = recv(fd, reply + used, cap - used, 0);
        if (r < 0 && errno == EINTR) continue;
        if (r < 0) { free(reply); close(fd); return NULL; }
        if (r == 0) break;
        used += (size_t)r;
    }
    close(fd);
    reply[used] = 0;
    int code = 0;
    char *sep = strstr(reply, "\r\n\r\n");
    if (strncmp(reply, "HTTP/1.", 7) || sscanf(reply + 8, " %d", &code) != 1 || !sep) { free(reply); return NULL; }
    if (status) *status = code;
    memmove(reply, sep + 4, used - (size_t)(sep + 4 - reply) + 1);
    for (char *p = reply; *p; ++p) if (p[0] == '\\' && p[1] == '/') memmove(p, p + 1, strlen(p));
    return reply;
}

static int shadow_scan(void) {
    int status = 0;
    char *reply = shadow_post("scan", "{\"force\":true}", &status);
    note("ShadowMount+ scan: %s", reply ? (status == 200 ? "accepted" : "refused") : "no answer");
    free(reply);
    return reply != NULL && status == 200;
}

// ShadowMount+ keeps the previously opened image mounted until it is released.  Ask it to
// unmount our title and wait until /images no longer reports APP_PATH mounted, otherwise the
// replaced file would still launch the old build after a manual installer upgrade.
static int shadow_mounted(void) {
    int status = 0;
    char *reply = shadow_post("images", "{}", &status);
    if (!reply) return -1;
    int mounted = -1;
    if (status == 200 && strstr(reply, "\"images\"") && strchr(reply, ']')) {
        mounted = 0;
        size_t n = strlen(APP_PATH);
        for (char *at = strstr(reply, "\"path\""); at; at = strstr(at + 1, "\"path\"")) {
            char *colon = strchr(at, ':');
            if (!colon) break;
            char *q = colon + 1;
            while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') ++q;
            if (*q != '"' || strncmp(q + 1, APP_PATH, n) || q[1 + n] != '"') continue;
            mounted = -1;
            char *start = at;
            while (start > reply && *start != '{') --start;
            char *end = strchr(q, '}');
            if (!end) break;
            for (char *m = strstr(start, "\"mounted\""); m && m < end; m = strstr(m + 1, "\"mounted\"")) {
                char *mc = strchr(m, ':');
                if (!mc || mc > end) continue;
                char *v = mc + 1;
                while (*v == ' ' || *v == '\t' || *v == '\r' || *v == '\n') ++v;
                if (!strncmp(v, "true", 4)) mounted = 1;
                else if (!strncmp(v, "false", 5)) mounted = 0;
            }
        }
    }
    free(reply);
    return mounted;
}

static int shadow_release(void) {
    int status = 0;
    char *reply = shadow_post("games/unmount", "{\"title_id\":\"" TITLE_ID "\"}", &status);
    note("ShadowMount+ games/unmount: %s", reply ? (status == 200 ? "accepted" : "refused") : "no answer");
    free(reply);
    for (int i = 0; i < 40; ++i) {
        int mounted = shadow_mounted();
        if (mounted == 0) {
            note("ShadowMount+ released %s", APP_PATH);
            return 0;
        }
        usleep(250 * 1000);
    }
    note("error: could not confirm release of %s; leaving installation unchanged", APP_PATH);
    return -1;
}

// ---- main -----------------------------------------------------------------------

static int lock_instance(void) {
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons((uint16_t)LOCK_PORT);
    a.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(fd, (struct sockaddr *)&a, sizeof a) != 0 || listen(fd, 1) != 0) { close(fd); return -1; }
    return fd;
}

static void cleanup_tmp(void) {
    static const char *temps[] = {APP_TMP, AGENT_TMP, MANIFEST_TMP,
                                  APP_DIR "/PS5-SaveGuard.exfat.part", AGENT_DIR "/saveguard_agent.elf.part"};
    for (size_t i = 0; i < sizeof temps / sizeof temps[0]; ++i) unlink(temps[i]);
}

static void parse_semver3(const char *s, int v[3]) {
    v[0] = v[1] = v[2] = 0;
    while (*s && (*s < '0' || *s > '9')) ++s;
    sscanf(s, "%d.%d.%d", &v[0], &v[1], &v[2]);
}

static int version_newer(const char *a, const char *b) {
    int va[3], vb[3];
    parse_semver3(a, va);
    parse_semver3(b, vb);
    for (int i = 0; i < 3; ++i) if (va[i] != vb[i]) return va[i] > vb[i];
    return 0;
}

static int inflate_embedded(const unsigned char *src, size_t srclen, const char *dest, unsigned long long want_size,
                            char *err, size_t errsz) {
    z_stream zs;
    memset(&zs, 0, sizeof zs);
    if (inflateInit(&zs) != Z_OK) { snprintf(err, errsz, "zlib init failed"); return -1; }
    zs.next_in = (Bytef *)src;
    zs.avail_in = (uInt)srclen;
    FILE *f = fopen(dest, "wb");
    if (!f) { snprintf(err, errsz, "cannot create %s: %s", dest, strerror(errno)); inflateEnd(&zs); return -1; }
    unsigned char *out = malloc(262144);
    if (!out) { fclose(f); unlink(dest); inflateEnd(&zs); snprintf(err, errsz, "out of memory"); return -1; }
    int ret = Z_OK;
    unsigned long long total = 0;
    while (ret != Z_STREAM_END) {
        zs.next_out = out;
        zs.avail_out = 262144;
        ret = inflate(&zs, Z_NO_FLUSH);
        if (ret != Z_OK && ret != Z_STREAM_END) break;
        size_t have = 262144 - zs.avail_out;
        if (have && fwrite(out, 1, have, f) != have) { ret = Z_ERRNO; break; }
        total += have;
        if (total > want_size) { ret = Z_DATA_ERROR; break; }
    }
    free(out);
    inflateEnd(&zs);
    int ok = ret == Z_STREAM_END && total == want_size && fflush(f) == 0;
    if (ok && fsync(fileno(f)) != 0) ok = 0;
    if (fclose(f) != 0) ok = 0;
    if (!ok) {
        snprintf(err, errsz, "embedded data could not be unpacked (%d, %llu of %llu bytes)", ret, total, want_size);
        unlink(dest);
        return -1;
    }
    return 0;
}

static int install_embedded(const char *dest_tmp, const char *dest_final, int is_exfat, const char *want_sha,
                            unsigned long long want_size, char *err, size_t errsz) {
    const unsigned char *src = is_exfat ? sg_embedded_exfat_z : sg_embedded_agent_z;
    const unsigned char *src_end = is_exfat ? sg_embedded_exfat_z_end : sg_embedded_agent_z_end;
    if (inflate_embedded(src, (size_t)(src_end - src), dest_tmp, want_size, err, errsz) != 0) return -1;
    char sha[65] = "";
    if (file_sha256(dest_tmp, sha) != 0) { snprintf(err, errsz, "cannot hash unpacked file"); unlink(dest_tmp); return -1; }
    if (!hex_equal(sha, want_sha)) {
        snprintf(err, errsz, "SHA-256 mismatch: got %s, expected %s", sha, want_sha);
        unlink(dest_tmp);
        return -1;
    }
    if (rename(dest_tmp, dest_final) != 0) { snprintf(err, errsz, "rename failed: %s", strerror(errno)); unlink(dest_tmp); return -1; }
    return 0;
}

int main(void) {
    signal(SIGPIPE, SIG_IGN);
    mkdir_p(DATA_DIR);
    mkdir_p(AGENT_DIR);
    mkdir_p(APP_DIR);
    int lock = lock_instance();
    if (lock < 0) { note("another installer instance is already running"); return 0; }
    note("installer %s start (embedded assets)", SG_INSTALLER_VERSION);

    Manifest manifest;
    read_manifest(&manifest);
    // A newer installer upgrades an older installation (manifest version) to its embedded assets.
    int embedded_newer = manifest.ok && version_newer(SG_INSTALLER_VERSION, manifest.version);
    if (embedded_newer) note("installed version %s is older than installer %s: upgrading embedded assets", manifest.version, SG_INSTALLER_VERSION);
    char agent_expected[65];
    read_agent_expected(agent_expected);
    int same_version = manifest.ok && !strcmp(SG_INSTALLER_VERSION, manifest.version);
    // At the same version the installer's own agent is authoritative. A GUI-only legacy
    // update can leave a valid old agent beside the newer image and a matching manifest.
    char *request = NULL;
    int updating = read_file(UPDATE_REQUEST, &request, 128, NULL) == 0 &&
                   !strcmp(request, SG_INSTALLER_VERSION);
    free(request);
    if (updating && manifest.ok && version_newer(manifest.version, SG_INSTALLER_VERSION)) {
        note("refusing update over newer installation");
        close(lock);
        return 1;
    }
    if ((updating || embedded_newer || same_version) && is_hex64(SG_EMBEDDED_AGENT_SHA256)) snprintf(agent_expected, sizeof agent_expected, "%s", SG_EMBEDDED_AGENT_SHA256);

    // ---- validate the installed image ------------------------------------------
    int exfat_ok = 0;
    char exfat_why[200] = "";
    char exfat_sha[65] = "";
    unsigned long long exfat_size = 0;
    int exfat_manifest_refresh = 0;
    char final_version[64] = "";
    if (manifest.ok) snprintf(final_version, sizeof final_version, "%s", manifest.version);

    struct stat st;
    if (stat(APP_PATH, &st) != 0) {
        snprintf(exfat_why, sizeof exfat_why, "missing (%s)", strerror(errno));
    } else if (validate_exfat_structure(APP_PATH, &exfat_size, exfat_why, sizeof exfat_why) != 0) {
        // exfat_why set by the validator
    } else if (file_sha256(APP_PATH, exfat_sha) != 0) {
        snprintf(exfat_why, sizeof exfat_why, "cannot hash image");
    } else if (is_hex64(SG_EMBEDDED_EXFAT_SHA256) && hex_equal(exfat_sha, SG_EMBEDDED_EXFAT_SHA256)) {
        exfat_ok = 1;
        exfat_manifest_refresh = 1;
        snprintf(final_version, sizeof final_version, "%s", SG_INSTALLER_VERSION);
    } else if (updating) {
        snprintf(exfat_why, sizeof exfat_why, "different from requested installer image");
    } else if (manifest.ok && hex_equal(exfat_sha, manifest.exfat_sha) && !embedded_newer) {
        exfat_ok = 1;
    } else if (!manifest.ok) {
        // Valid SaveGuard image from before this manifest existed (e.g. installed by an older GUI): accept it
        // once and record it so later corruption is detected.
        exfat_ok = 1;
        exfat_manifest_refresh = 1;
        char *booted = NULL;
        if (read_file(BOOTED_PATH, &booted, 128, NULL) == 0) {
            char *p = booted;
            while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') ++p;
            size_t n = strcspn(p, "\r\n");
            if (n > 0 && n < sizeof final_version) { memcpy(final_version, p, n); final_version[n] = 0; }
            free(booted);
        }
        if (!final_version[0]) snprintf(final_version, sizeof final_version, "existing");
        note("existing valid image has no manifest entry; recorded as version %s", final_version);
    } else if (embedded_newer) {
        snprintf(exfat_why, sizeof exfat_why, "outdated (installed %s, installer %s)", manifest.version, SG_INSTALLER_VERSION);
    } else {
        snprintf(exfat_why, sizeof exfat_why, "checksum mismatch (manifest %s, found %s) - damaged or changed outside the installer", manifest.exfat_sha, exfat_sha);
    }

    // ---- validate the installed agent -------------------------------------------
    int agent_ok = 0;
    char agent_why[160] = "";
    char agent_sha[65] = "";
    if (stat(AGENT_PATH, &st) != 0) {
        snprintf(agent_why, sizeof agent_why, "missing");
    } else if (!S_ISREG(st.st_mode) || st.st_size < 4096) {
        snprintf(agent_why, sizeof agent_why, "incomplete file (%lld bytes)", (long long)st.st_size);
    } else {
        int fd = open(AGENT_PATH, O_RDONLY);
        uint8_t magic[4] = {0};
        if (fd < 0 || read_exact(fd, magic, 4, 0) != 0 || memcmp(magic, "\x7f" "ELF", 4) != 0) {
            snprintf(agent_why, sizeof agent_why, "not an ELF payload");
        } else if (file_sha256(AGENT_PATH, agent_sha) != 0) {
            snprintf(agent_why, sizeof agent_why, "cannot hash agent");
        } else if (!agent_expected[0]) {
            snprintf(agent_why, sizeof agent_why, "no expected SHA-256");
        } else if (!hex_equal(agent_sha, agent_expected)) {
            snprintf(agent_why, sizeof agent_why, "SHA-256 mismatch (expected %s)", agent_expected);
        } else {
            agent_ok = 1;
        }
        if (fd >= 0) close(fd);
    }

    if (exfat_ok && agent_ok) {
        note("valid installation found (exfat %s, %llu bytes; agent %s): installer skipped", exfat_sha, exfat_size, agent_sha);
        if (exfat_manifest_refresh || !manifest.ok)
            write_manifest(final_version, exfat_sha, exfat_size, agent_sha, (unsigned long long)st.st_size);
        if (!is_hex64(agent_expected) || !hex_equal(agent_expected, agent_sha)) {
            char line[80];
            snprintf(line, sizeof line, "%s\n", agent_sha);
            write_atomic(AGENT_SHA_PATH, line, strlen(line), NULL);
        }
    } else {
        note("installation needed: exfat=%s; agent=%s", exfat_ok ? "ok" : exfat_why, agent_ok ? "ok" : agent_why);
        char err[400] = "";
        if (!is_hex64(SG_EMBEDDED_EXFAT_SHA256) || !is_hex64(SG_EMBEDDED_AGENT_SHA256) ||
            (unsigned long long)SG_EMBEDDED_EXFAT_SIZE == 0 || (unsigned long long)SG_EMBEDDED_AGENT_SIZE == 0) {
            note("error: installer has no embedded assets");
            cleanup_tmp();
            note("installer %s failed", SG_INSTALLER_VERSION);
            close(lock);
            return 1;
        }
        const char *src_version = SG_INSTALLER_VERSION;
        const char *src_exfat_sha = SG_EMBEDDED_EXFAT_SHA256;
        const char *src_agent_sha = SG_EMBEDDED_AGENT_SHA256;
        const unsigned long long src_exfat_size = (unsigned long long)SG_EMBEDDED_EXFAT_SIZE;
        const unsigned long long src_agent_size = (unsigned long long)SG_EMBEDDED_AGENT_SIZE;
        note("source version %s (exfat %llu bytes sha256 %s, agent %llu bytes sha256 %s)", src_version, src_exfat_size, src_exfat_sha,
             src_agent_size, src_agent_sha);
        notify_user("PS5 SaveGuard is being installed. Please wait while ShadowMount+ makes the app available. This can take up to a minute.");
        note("system notification shown: waiting for ShadowMount+");
        int failed = 0;
        int exfat_changed = 0;
        if (!exfat_ok) {
            if (access(APP_PATH, F_OK) == 0 && shadow_release() != 0) {
                notify_user("SaveGuard update blocked. Close SaveGuard and restart ShadowMount+.");
                return 1;
            }
            note("installing %s (embedded)", ASSET_EXFAT);
            if (install_embedded(APP_TMP, APP_PATH, 1, src_exfat_sha, src_exfat_size, err, sizeof err) != 0) {
                note("error: installing %s failed: %s", ASSET_EXFAT, err);
                failed = 1;
            } else {
                exfat_ok = 1;
                exfat_changed = 1;
                snprintf(exfat_sha, sizeof exfat_sha, "%s", src_exfat_sha);
                exfat_size = src_exfat_size;
                snprintf(final_version, sizeof final_version, "%s", src_version);
                note("installed %s (%llu bytes, SHA-256 %s)", APP_PATH, exfat_size, exfat_sha);
            }
        }
        if (!failed && !agent_ok) {
            if (!is_hex64(src_agent_sha) || src_agent_size == 0) {
                note("error: the installer has no %s asset", ASSET_AGENT);
                failed = 1;
            } else {
                note("installing %s (embedded)", ASSET_AGENT);
                if (install_embedded(AGENT_TMP, AGENT_PATH, 0, src_agent_sha, src_agent_size, err, sizeof err) != 0) {
                    note("error: installing %s failed: %s", ASSET_AGENT, err);
                    failed = 1;
                } else {
                    struct stat ast;
                    if (stat(AGENT_PATH, &ast) != 0) { close(lock); return 1; }
                    agent_ok = 1;
                    snprintf(agent_sha, sizeof agent_sha, "%s", src_agent_sha);
                    st = ast;
                    char line[80];
                    snprintf(line, sizeof line, "%s\n", agent_sha);
                    write_atomic(AGENT_SHA_PATH, line, strlen(line), NULL);
                    note("installed %s (%llu bytes, SHA-256 %s)", AGENT_PATH, (unsigned long long)ast.st_size, agent_sha);
                }
            }
        }
        cleanup_tmp();
        if (failed) {
            note("installer %s failed", SG_INSTALLER_VERSION);
            close(lock);
            return 1;
        }
        write_manifest(final_version[0] ? final_version : "installed", exfat_sha, exfat_size, agent_sha, (unsigned long long)st.st_size);
        note("installation complete: version %s, temporary files removed", final_version);
        if (exfat_changed) {
            // First open of the freshly installed GUI: let it offer an available update directly.
            mkdir_p(UPDATE_DIR);
            if (write_atomic(OFFER_FLAG, "1\n", 2, NULL) == 0) note("first GUI start will offer an available update (offer_update.flag set)");
            else note("warning: could not write %s: %s", OFFER_FLAG, strerror(errno));
            shadow_scan();
        }
    }

    // The 0.9.1 autoloader relies on both the manifest and the separate agent digest.
    // Never ask for a reboot if either could still restore obsolete assets.
    if (updating) {
        Manifest saved;
        read_manifest(&saved);
        char line[80];
        snprintf(line, sizeof line, "%s\n", agent_sha);
        if (!saved.ok || strcmp(saved.version, SG_INSTALLER_VERSION) ||
            saved.exfat_size != exfat_size || !hex_equal(saved.exfat_sha, SG_EMBEDDED_EXFAT_SHA256) ||
            !hex_equal(agent_sha, SG_EMBEDDED_AGENT_SHA256) ||
            write_atomic(AGENT_SHA_PATH, line, strlen(line), NULL) != 0) {
            note("cannot confirm installed files for autoload");
            close(lock);
            return 1;
        }
    }
    // ---- runtime: agent only -----------------------------------------------------
    // The GUI is never started automatically: the user opens "PS5 SaveGuard" from the home screen.
    // After a fresh/reparied image ShadowMount+ was only asked to scan so the title is registered.
    char running_version[64] = "";
    int running_pid = -1;
    int agent_running = agent_health_details(running_version, sizeof running_version, &running_pid);
    if (agent_running && strcmp(running_version, SG_INSTALLER_VERSION) == 0) {
        note("running agent version %s already matches installed version %s (pid %d)", running_version, SG_INSTALLER_VERSION, running_pid);
    } else {
        if (agent_running) {
            note("running agent version %s differs from installed version %s (pid %d); requesting controlled restart",
                 running_version[0] ? running_version : "unknown", SG_INSTALLER_VERSION, running_pid);
            int status = 0;
            int ok_restart = request_agent_restart(&status);
            if (ok_restart) {
                int stopped = 0;
                for (int i = 0; i < 50; i++) { if (!agent_healthy()) { stopped = 1; break; } usleep(100 * 1000); }
                if (!stopped) {
                    note("warning: agent %s accepted restart but did not stop; new agent not launched", running_version);
                } else {
                    char err[160] = "";
                    if (send_elf_to_loader(AGENT_PATH, err, sizeof err) != 0) note("warning: %s", err);
                    if (!wait_agent(40)) note("warning: restarted agent did not answer on 127.0.0.1:%d", AGENT_PORT);
                    else {
                        char now_version[64] = "";
                        int now_pid = -1;
                        if (agent_health_details(now_version, sizeof now_version, &now_pid) && strcmp(now_version, SG_INSTALLER_VERSION) == 0)
                            note("agent restarted: running version %s matches installed version %s (pid %d)", now_version, SG_INSTALLER_VERSION, now_pid);
                        else
                            note("warning: restarted agent reports version %s, expected %s", now_version[0] ? now_version : "unknown", SG_INSTALLER_VERSION);
                    }
                }
            } else {
                note("warning: running agent %s does not support controlled restart (HTTP %d); restart the console or the payload loader so version %s becomes active",
                     running_version[0] ? running_version : "unknown", status, SG_INSTALLER_VERSION);
            }
        } else {
            char err[160] = "";
            note("agent is not running; starting %s through the ELF loader on 127.0.0.1:%d", AGENT_PATH, ELF_LOADER_PORT);
            if (send_elf_to_loader(AGENT_PATH, err, sizeof err) != 0) note("warning: %s", err);
            if (wait_agent(30)) note("agent is reachable on 127.0.0.1:%d", AGENT_PORT);
            else note("warning: agent did not answer on 127.0.0.1:%d", AGENT_PORT);
        }
    }
    if (updating) {
        char now[64] = "";
        int live = agent_health_details(now, sizeof now, NULL);
        const char *state = live && !strcmp(now, SG_INSTALLER_VERSION) ? "running" :
            live && *now && !strcmp(now, running_version) ? "reboot" : "failed";
        char receipt[100];
        snprintf(receipt, sizeof receipt, "%s:%s", state, SG_INSTALLER_VERSION);
        if (write_atomic(UPDATE_RECEIPT, receipt, strlen(receipt), NULL) != 0)
            note("could not write installer receipt");
    }
    note("app is not started automatically; open PS5 SaveGuard from the home screen");

    note("installer %s done", SG_INSTALLER_VERSION);
    close(lock);
    return 0;
}
