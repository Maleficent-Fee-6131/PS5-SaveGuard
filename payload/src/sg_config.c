/* Configuration (config.json) for SaveGuard Agent (MIT). */
#include "sg_config.h"
#include "sg_log.h"

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define CFG_PATH SG_DATA_DIR "/config.json"
#define CFG_MAX_BYTES (128 * 1024)
#define CFG_KEYS 22

typedef struct {
    char field[40];
    char reason[32];
    char message[180];
} cfg_issue;

static sg_config g_cfg;
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static int g_revision = 1;
static cfg_issue g_warn[32];
static int g_warn_count;
static char g_last_reload[32] = "";
static long long g_stamp_mtime = -1, g_stamp_size = -1;
static int g_stamp_valid;

static const char *KEY_LIST[CFG_KEYS] = {
    "config_version", "enabled", "language", "minimum_playtime_minutes",
    "backup_destination", "backup_destinations", "fallback_destination", "fallback_enabled",
    "backup_on_game_exit", "backup_on_game_switch", "backup_on_crash",
    "only_changed_saves", "max_versions", "keep_weekly_backup",
    "keep_monthly_backup", "compression", "verify_integrity",
    "notifications", "excluded_games", "logging", "update_url", "compat_sync_url",
};

static void set_defaults(sg_config *c) {
    memset(c, 0, sizeof *c);
    c->config_version = 1;
    c->enabled = 1;
    snprintf(c->language, sizeof c->language, "en");
    c->minimum_playtime_minutes = 10;
    snprintf(c->backup_destination, sizeof c->backup_destination, "m2");
    c->backup_destinations_count = 1;
    snprintf(c->backup_destinations[0], sizeof c->backup_destinations[0], "m2");
    snprintf(c->fallback_destination, sizeof c->fallback_destination, "usb");
    c->fallback_enabled = 0;
    c->backup_on_game_exit = 1;
    c->backup_on_game_switch = 1;
    c->backup_on_crash = 0;
    c->only_changed_saves = 1;
    c->max_versions = 5;
    c->keep_weekly_backup = 1;
    c->keep_monthly_backup = 1;
    c->compression = 1;
    c->verify_integrity = 1;
    snprintf(c->notifications, sizeof c->notifications, "all");
    c->excluded_count = 0;
    c->logging = 1;
    snprintf(c->update_url, sizeof c->update_url, "https://api.github.com/repos/Maleficent-Fee-6131/PS5-SaveGuard/releases/latest");
    snprintf(c->compat_sync_url, sizeof c->compat_sync_url, "https://saveguard-compat.maleficent-fee6131.workers.dev");
}

static int is_known_key(const char *k) {
    for (int i = 0; i < CFG_KEYS; i++)
        if (strcmp(KEY_LIST[i], k) == 0) return 1;
    return 0;
}

static void issue_set(cfg_issue *is, const char *field, const char *reason, const char *msg) {
    snprintf(is->field, sizeof is->field, "%s", field);
    snprintf(is->reason, sizeof is->reason, "%s", reason);
    snprintf(is->message, sizeof is->message, "%s", msg);
}

static int is_one_of(const char *s, const char *a, const char *b, const char *c, const char *d, const char *e) {
    if (!s) return 0;
    if (strcmp(s, a) == 0) return 1;
    if (b && strcmp(s, b) == 0) return 1;
    if (c && strcmp(s, c) == 0) return 1;
    if (d && strcmp(s, d) == 0) return 1;
    if (e && strcmp(s, e) == 0) return 1;
    return 0;
}

/* Validate one field and write it into c on success. Returns 1 ok, 0 invalid. */
static int apply_field(sg_config *c, const char *key, const jval *v, cfg_issue *is) {
    if (strcmp(key, "config_version") == 0) {
        if (!v || v->t != JV_NUM || !v->u.num.is_int || v->u.num.i != 1) {
            issue_set(is, key, "unsupported_version", "config_version must be 1");
            return 0;
        }
        c->config_version = 1;
        return 1;
    }
    if (strcmp(key, "enabled") == 0 || strcmp(key, "fallback_enabled") == 0 ||
        strcmp(key, "backup_on_game_exit") == 0 || strcmp(key, "backup_on_game_switch") == 0 ||
        strcmp(key, "backup_on_crash") == 0 || strcmp(key, "only_changed_saves") == 0 ||
        strcmp(key, "keep_weekly_backup") == 0 || strcmp(key, "keep_monthly_backup") == 0 ||
        strcmp(key, "compression") == 0 || strcmp(key, "verify_integrity") == 0 ||
        strcmp(key, "logging") == 0) {
        if (!v || v->t != JV_BOOL) {
            issue_set(is, key, "not_a_boolean", "must be a boolean (true/false)");
            return 0;
        }
        int b = v->u.b ? 1 : 0;
        if (strcmp(key, "enabled") == 0) c->enabled = b;
        else if (strcmp(key, "fallback_enabled") == 0) c->fallback_enabled = b;
        else if (strcmp(key, "backup_on_game_exit") == 0) c->backup_on_game_exit = b;
        else if (strcmp(key, "backup_on_game_switch") == 0) c->backup_on_game_switch = b;
        else if (strcmp(key, "backup_on_crash") == 0) c->backup_on_crash = b;
        else if (strcmp(key, "only_changed_saves") == 0) c->only_changed_saves = b;
        else if (strcmp(key, "keep_weekly_backup") == 0) c->keep_weekly_backup = b;
        else if (strcmp(key, "keep_monthly_backup") == 0) c->keep_monthly_backup = b;
        else if (strcmp(key, "compression") == 0) c->compression = b;
        else if (strcmp(key, "verify_integrity") == 0) c->verify_integrity = b;
        else c->logging = b;
        return 1;
    }
    if (strcmp(key, "language") == 0) {
        const char *s = sg_jstr(v);
        if (!s || !is_one_of(s, "de", "en", NULL, NULL, NULL)) {
            issue_set(is, key, "not_allowed", "must be de or en");
            return 0;
        }
        snprintf(c->language, sizeof c->language, "%s", s);
        return 1;
    }
    if (strcmp(key, "minimum_playtime_minutes") == 0) {
        if (!v || v->t != JV_NUM || !v->u.num.is_int) {
            issue_set(is, key, "not_an_integer", "must be an integer");
            return 0;
        }
        if (v->u.num.i < 0 || v->u.num.i > 1440) {
            issue_set(is, key, "out_of_range", "must be between 0 and 1440 minutes");
            return 0;
        }
        c->minimum_playtime_minutes = (int)v->u.num.i;
        return 1;
    }
    if (strcmp(key, "max_versions") == 0) {
        if (!v || v->t != JV_NUM || !v->u.num.is_int) {
            issue_set(is, key, "not_an_integer", "must be an integer");
            return 0;
        }
        if (v->u.num.i < 1 || v->u.num.i > 50) {
            issue_set(is, key, "out_of_range", "must be between 1 and 50");
            return 0;
        }
        c->max_versions = (int)v->u.num.i;
        return 1;
    }
    if (strcmp(key, "backup_destination") == 0) {
        const char *s = sg_jstr(v);
        if (!s || !is_one_of(s, "m2", "usb", "internal", "local", NULL)) {
            issue_set(is, key, "not_allowed", "must be m2, usb, internal or local");
            return 0;
        }
        snprintf(c->backup_destination, sizeof c->backup_destination, "%s", s);
        return 1;
    }
    if (strcmp(key, "backup_destinations") == 0) {
        if (!v || v->t != JV_ARR || v->u.arr.n < 1 || v->u.arr.n > 4) {
            issue_set(is, key, "invalid_list", "backup_destinations must contain 1 to 4 destinations");
            return 0;
        }
        char list[4][16]; int count = 0, local_seen = 0;
        for (size_t i = 0; i < v->u.arr.n; i++) {
            const char *s = sg_jstr(v->u.arr.items[i]);
            if (!s || !is_one_of(s, "m2", "usb", "internal", "local", NULL)) {
                issue_set(is, key, "not_allowed", "destinations must be m2, usb, internal or local");
                return 0;
            }
            if (strcmp(s, "local") == 0) local_seen++;
            int dup = 0;
            for (int j = 0; j < count; j++) if (strcmp(list[j], s) == 0) dup = 1;
            if (!dup && count < 4) snprintf(list[count++], sizeof list[0], "%s", s);
        }
        if (local_seen && count > 1) {
            issue_set(is, key, "invalid_combination", "local storage cannot be combined with other destinations");
            return 0;
        }
        c->backup_destinations_count = count;
        for (int i = 0; i < count; i++) snprintf(c->backup_destinations[i], sizeof c->backup_destinations[i], "%s", list[i]);
        snprintf(c->backup_destination, sizeof c->backup_destination, "%s", list[0]);
        return 1;
    }
    if (strcmp(key, "fallback_destination") == 0) {
        const char *s = sg_jstr(v);
        if (!s || !is_one_of(s, "usb", "m2", "internal", "local", "none")) {
            issue_set(is, key, "not_allowed", "must be usb, m2, internal, local or none");
            return 0;
        }
        snprintf(c->fallback_destination, sizeof c->fallback_destination, "%s", s);
        return 1;
    }
    if (strcmp(key, "notifications") == 0) {
        const char *s = sg_jstr(v);
        if (!s || !is_one_of(s, "all", "errors", "none", NULL, NULL)) {
            issue_set(is, key, "not_allowed", "must be one of all, errors, none");
            return 0;
        }
        snprintf(c->notifications, sizeof c->notifications, "%s", s);
        return 1;
    }
    if (strcmp(key, "update_url") == 0 || strcmp(key, "compat_sync_url") == 0) {
        const char *s = sg_jstr(v);
        if (!s) {
            issue_set(is, key, "not_a_string", "must be a string");
            return 0;
        }
        size_t n = strlen(s);
        if (n > 380) {
            issue_set(is, key, "too_long", "must be at most 380 characters");
            return 0;
        }
        if (n > 0) {
            int ok = (strncmp(s, "https://", 8) == 0 || strncmp(s, "http://", 7) == 0);
            for (size_t i = 0; ok && i < n; i++)
                if ((unsigned char)s[i] <= 0x20 || (unsigned char)s[i] >= 0x7f) ok = 0;
            if (!ok) {
                issue_set(is, key, "invalid_url", "must be empty or an HTTP(S) URL without spaces");
                return 0;
            }
        }
        if (strcmp(key, "update_url") == 0) snprintf(c->update_url, sizeof c->update_url, "%s", s);
        else snprintf(c->compat_sync_url, sizeof c->compat_sync_url, "%s", s);
        return 1;
    }
    if (strcmp(key, "excluded_games") == 0) {
        if (!v || v->t != JV_ARR) {
            issue_set(is, key, "not_a_list", "must be a list of title IDs");
            return 0;
        }
        if (v->u.arr.n > 500) {
            issue_set(is, key, "too_many_items", "must contain at most 500 title IDs");
            return 0;
        }
        sg_config tmp = *c;
        tmp.excluded_count = 0;
        for (size_t i = 0; i < v->u.arr.n; i++) {
            const char *s = sg_jstr(v->u.arr.items[i]);
            if (!s || !sg_valid_title(s)) {
                issue_set(is, key, "invalid_title_id",
                          "each entry must be a title ID (letters, digits and underscores, up to 32 characters)");
                return 0;
            }
            char norm[40];
            size_t n = strlen(s);
            if (n >= sizeof norm) n = sizeof norm - 1;
            for (size_t j = 0; j < n; j++) norm[j] = (char)toupper((unsigned char)s[j]);
            norm[n] = '\0';
            int dup = 0;
            for (int j = 0; j < tmp.excluded_count; j++)
                if (strcmp(tmp.excluded_games[j], norm) == 0) dup = 1;
            if (!dup && tmp.excluded_count < SG_EXCLUDED_MAX)
                snprintf(tmp.excluded_games[tmp.excluded_count++], sizeof tmp.excluded_games[0], "%s", norm);
        }
        c->excluded_count = tmp.excluded_count;
        memcpy(c->excluded_games, tmp.excluded_games, sizeof c->excluded_games);
        return 1;
    }
    issue_set(is, key, "unknown_key", "unknown setting");
    return 0;
}

static void copy_field(sg_config *dst, const sg_config *src, const char *key) {
    cfg_issue dummy;
    (void)dummy;
    if (strcmp(key, "enabled") == 0) dst->enabled = src->enabled;
    else if (strcmp(key, "language") == 0) memcpy(dst->language, src->language, sizeof dst->language);
    else if (strcmp(key, "minimum_playtime_minutes") == 0) dst->minimum_playtime_minutes = src->minimum_playtime_minutes;
    else if (strcmp(key, "backup_destination") == 0) memcpy(dst->backup_destination, src->backup_destination, sizeof dst->backup_destination);
    else if (strcmp(key, "backup_destinations") == 0) { dst->backup_destinations_count = src->backup_destinations_count; memcpy(dst->backup_destinations, src->backup_destinations, sizeof dst->backup_destinations); }
    else if (strcmp(key, "fallback_destination") == 0) memcpy(dst->fallback_destination, src->fallback_destination, sizeof dst->fallback_destination);
    else if (strcmp(key, "fallback_enabled") == 0) dst->fallback_enabled = src->fallback_enabled;
    else if (strcmp(key, "backup_on_game_exit") == 0) dst->backup_on_game_exit = src->backup_on_game_exit;
    else if (strcmp(key, "backup_on_game_switch") == 0) dst->backup_on_game_switch = src->backup_on_game_switch;
    else if (strcmp(key, "backup_on_crash") == 0) dst->backup_on_crash = src->backup_on_crash;
    else if (strcmp(key, "only_changed_saves") == 0) dst->only_changed_saves = src->only_changed_saves;
    else if (strcmp(key, "max_versions") == 0) dst->max_versions = src->max_versions;
    else if (strcmp(key, "keep_weekly_backup") == 0) dst->keep_weekly_backup = src->keep_weekly_backup;
    else if (strcmp(key, "keep_monthly_backup") == 0) dst->keep_monthly_backup = src->keep_monthly_backup;
    else if (strcmp(key, "compression") == 0) dst->compression = src->compression;
    else if (strcmp(key, "verify_integrity") == 0) dst->verify_integrity = src->verify_integrity;
    else if (strcmp(key, "notifications") == 0) memcpy(dst->notifications, src->notifications, sizeof dst->notifications);
    else if (strcmp(key, "excluded_games") == 0) {
        dst->excluded_count = src->excluded_count;
        memcpy(dst->excluded_games, src->excluded_games, sizeof dst->excluded_games);
    } else if (strcmp(key, "logging") == 0) dst->logging = src->logging;
    else if (strcmp(key, "update_url") == 0) memcpy(dst->update_url, src->update_url, sizeof dst->update_url);
    else if (strcmp(key, "compat_sync_url") == 0) memcpy(dst->compat_sync_url, src->compat_sync_url, sizeof dst->compat_sync_url);
    else if (strcmp(key, "config_version") == 0) dst->config_version = src->config_version;
}

void sg_config_json(const sg_config *c, sbuf *out) {
    sbuf_puts(out, "{\n");
    sbuf_printf(out, "  \"config_version\": %d,\n", c->config_version);
    sbuf_printf(out, "  \"enabled\": %s,\n", c->enabled ? "true" : "false");
    sbuf_puts(out, "  \"language\": "); sbuf_append_json_string(out, c->language); sbuf_puts(out, ",\n");
    sbuf_printf(out, "  \"minimum_playtime_minutes\": %d,\n", c->minimum_playtime_minutes);
    sbuf_puts(out, "  \"backup_destination\": "); sbuf_append_json_string(out, c->backup_destination); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"backup_destinations\": [");
    for (int i = 0; i < c->backup_destinations_count; i++) { if (i) sbuf_puts(out, ", "); sbuf_append_json_string(out, c->backup_destinations[i]); }
    sbuf_puts(out, "],\n");
    sbuf_puts(out, "  \"fallback_destination\": "); sbuf_append_json_string(out, c->fallback_destination); sbuf_puts(out, ",\n");
    sbuf_printf(out, "  \"fallback_enabled\": %s,\n", c->fallback_enabled ? "true" : "false");
    sbuf_printf(out, "  \"backup_on_game_exit\": %s,\n", c->backup_on_game_exit ? "true" : "false");
    sbuf_printf(out, "  \"backup_on_game_switch\": %s,\n", c->backup_on_game_switch ? "true" : "false");
    sbuf_printf(out, "  \"backup_on_crash\": %s,\n", c->backup_on_crash ? "true" : "false");
    sbuf_printf(out, "  \"only_changed_saves\": %s,\n", c->only_changed_saves ? "true" : "false");
    sbuf_printf(out, "  \"max_versions\": %d,\n", c->max_versions);
    sbuf_printf(out, "  \"keep_weekly_backup\": %s,\n", c->keep_weekly_backup ? "true" : "false");
    sbuf_printf(out, "  \"keep_monthly_backup\": %s,\n", c->keep_monthly_backup ? "true" : "false");
    sbuf_printf(out, "  \"compression\": %s,\n", c->compression ? "true" : "false");
    sbuf_printf(out, "  \"verify_integrity\": %s,\n", c->verify_integrity ? "true" : "false");
    sbuf_puts(out, "  \"notifications\": "); sbuf_append_json_string(out, c->notifications); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"excluded_games\": [");
    for (int i = 0; i < c->excluded_count; i++) {
        if (i) sbuf_puts(out, ", ");
        sbuf_append_json_string(out, c->excluded_games[i]);
    }
    sbuf_puts(out, "],\n");
    sbuf_printf(out, "  \"logging\": %s,\n", c->logging ? "true" : "false");
    sbuf_puts(out, "  \"update_url\": "); sbuf_append_json_string(out, c->update_url); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"compat_sync_url\": "); sbuf_append_json_string(out, c->compat_sync_url); sbuf_puts(out, "\n");
    sbuf_puts(out, "}\n");
}

static int write_config_file(const sg_config *c) {
    sbuf b;
    sbuf_init(&b);
    sg_config_json(c, &b);
    int rc = sg_write_file_atomic(CFG_PATH, b.data, b.len, 0644);
    sbuf_free(&b);
    return rc;
}

static void update_stamp(void) {
    struct stat st;
    if (stat(CFG_PATH, &st) == 0) {
        g_stamp_mtime = (long long)st.st_mtime;
        g_stamp_size = (long long)st.st_size;
        g_stamp_valid = 1;
    } else {
        g_stamp_valid = 0;
    }
}

static char *read_whole_file(const char *path, size_t max, size_t *len_out) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < 0 || (size_t)st.st_size > max) {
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
    if (len_out) *len_out = off;
    return buf;
}

static void warn_clear_locked(void) { g_warn_count = 0; }

static void warn_add_locked(const cfg_issue *is) {
    if (g_warn_count < (int)(sizeof(g_warn) / sizeof(g_warn[0]))) g_warn[g_warn_count++] = *is;
}

/* Load file into candidate. base != NULL means reload semantics: invalid fields keep base value. */
static int load_document(const char *text, sg_config *candidate, const sg_config *base, int add_warnings) {
    char perr[128];
    jval *doc = sg_json_parse(text, perr, sizeof perr);
    set_defaults(candidate);
    if (!doc) {
        cfg_issue is;
        char msg[180];
        snprintf(msg, sizeof msg, "Configuration file contains invalid JSON: %s", perr);
        issue_set(&is, "$", "invalid_json", msg);
        if (add_warnings) warn_add_locked(&is);
        return -1;
    }
    if (doc->t != JV_OBJ) {
        cfg_issue is;
        issue_set(&is, "$", "not_an_object", "Configuration must be a JSON object");
        if (add_warnings) warn_add_locked(&is);
        sg_json_free(doc);
        return -1;
    }
    int list_present = 0;
    for (size_t i = 0; i < doc->u.obj.n; i++) {
        const char *key = doc->u.obj.keys[i];
        const jval *v = doc->u.obj.vals[i];
        if (strcmp(key, "backup_destinations") == 0) list_present = 1;
        if (!is_known_key(key)) {
            if (add_warnings) {
                cfg_issue is;
                issue_set(&is, key, "unknown_key", "Unknown setting ignored");
                warn_add_locked(&is);
            }
            continue;
        }
        cfg_issue is;
        if (apply_field(candidate, key, v, &is)) continue;
        if (base) copy_field(candidate, base, key);
        if (add_warnings) warn_add_locked(&is);
    }
    if (list_present && candidate->backup_destinations_count > 0)
        snprintf(candidate->backup_destination, sizeof candidate->backup_destination, "%s", candidate->backup_destinations[0]);
    else {
        candidate->backup_destinations_count = 1;
        snprintf(candidate->backup_destinations[0], sizeof candidate->backup_destinations[0], "%s", candidate->backup_destination);
    }
    sg_json_free(doc);
    return 0;
}

static void log_warnings(void) {
    for (int i = 0; i < g_warn_count; i++) {
        char msg[256];
        snprintf(msg, sizeof msg, "Configuration: %s: %s", g_warn[i].field, g_warn[i].message);
        sg_log_add("warning", "config_load_warnings", msg, NULL);
    }
}

void sg_config_init(void) {
    sg_mkdir_p(SG_DATA_DIR, 0777);
    pthread_mutex_lock(&g_lock);
    set_defaults(&g_cfg);
    g_revision = 1;
    warn_clear_locked();
    struct stat st;
    if (stat(CFG_PATH, &st) != 0) {
        write_config_file(&g_cfg);
        update_stamp();
    } else {
        size_t len = 0;
        char *text = read_whole_file(CFG_PATH, CFG_MAX_BYTES, &len);
        if (!text) {
            cfg_issue is;
            issue_set(&is, "$", "cannot_read", "Could not read configuration file");
            warn_add_locked(&is);
        } else {
            sg_config cand;
            load_document(text, &cand, NULL, 1);
            g_cfg = cand;
            free(text);
        }
        update_stamp();
    }
    sg_iso_time(sg_now_ts(), g_last_reload);
    sg_log_set_enabled(g_cfg.logging);
    log_warnings();
    pthread_mutex_unlock(&g_lock);
}

void sg_config_copy(sg_config *out) {
    pthread_mutex_lock(&g_lock);
    *out = g_cfg;
    pthread_mutex_unlock(&g_lock);
}

int sg_config_revision(void) {
    pthread_mutex_lock(&g_lock);
    int r = g_revision;
    pthread_mutex_unlock(&g_lock);
    return r;
}

int sg_config_warnings_count(void) {
    pthread_mutex_lock(&g_lock);
    int n = g_warn_count;
    pthread_mutex_unlock(&g_lock);
    return n;
}

void sg_config_last_reload(char out[32]) {
    pthread_mutex_lock(&g_lock);
    snprintf(out, 32, "%s", g_last_reload);
    pthread_mutex_unlock(&g_lock);
}

void sg_config_warnings_json(sbuf *out) {
    pthread_mutex_lock(&g_lock);
    sbuf_putc(out, '[');
    for (int i = 0; i < g_warn_count; i++) {
        if (i) sbuf_putc(out, ',');
        sbuf_puts(out, "{\"field\":");
        sbuf_append_json_string(out, g_warn[i].field);
        sbuf_puts(out, ",\"reason\":");
        sbuf_append_json_string(out, g_warn[i].reason);
        sbuf_puts(out, ",\"message\":");
        sbuf_append_json_string(out, g_warn[i].message);
        sbuf_putc(out, '}');
    }
    sbuf_putc(out, ']');
    pthread_mutex_unlock(&g_lock);
}

int sg_config_reload_if_changed(void) {
    pthread_mutex_lock(&g_lock);
    struct stat st;
    if (stat(CFG_PATH, &st) != 0) {
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    long long mt = (long long)st.st_mtime, sz = (long long)st.st_size;
    if (g_stamp_valid && mt == g_stamp_mtime && sz == g_stamp_size) {
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    g_stamp_mtime = mt;
    g_stamp_size = sz;
    g_stamp_valid = 1;
    size_t len = 0;
    char *text = read_whole_file(CFG_PATH, CFG_MAX_BYTES, &len);
    if (!text) {
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    sg_config old = g_cfg, cand;
    warn_clear_locked();
    int rc = load_document(text, &cand, &old, 1);
    free(text);
    sg_iso_time(sg_now_ts(), g_last_reload);
    if (rc != 0) {
        sg_log_add("warning", "config_reload_failed",
                   "Invalid configuration file, keeping last valid settings", NULL);
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    int changed = memcmp(&old, &cand, sizeof old) != 0;
    g_cfg = cand;
    if (changed) g_revision++;
    sg_log_set_enabled(g_cfg.logging);
    if (changed || g_warn_count > 0)
        sg_log_add("info", "config_reloaded",
                   changed ? "Configuration reloaded (changed)" : "Configuration reloaded",
                   NULL);
    for (int i = 0; i < g_warn_count; i++) {
        char msg[256];
        snprintf(msg, sizeof msg, "Configuration: %s: %s", g_warn[i].field, g_warn[i].message);
        sg_log_add("warning", "config_value_ignored", msg, NULL);
    }
    pthread_mutex_unlock(&g_lock);
    return changed;
}

int sg_config_apply(const jval *source, int full, sbuf *errors_json) {
    if (!source || source->t != JV_OBJ) {
        if (errors_json) sbuf_puts(errors_json, "[{\"field\":\"$\",\"reason\":\"not_an_object\",\"message\":\"Configuration must be a JSON object\"}]");
        return -1;
    }
    pthread_mutex_lock(&g_lock);
    sg_config cand;
    if (full) set_defaults(&cand);
    else cand = g_cfg;
    int issues = 0, list_present = 0, dest_present = 0;
    for (size_t i = 0; i < source->u.obj.n; i++) {
        if (strcmp(source->u.obj.keys[i], "backup_destinations") == 0) list_present = 1;
        if (strcmp(source->u.obj.keys[i], "backup_destination") == 0) dest_present = 1;
    }
    sbuf errs;
    sbuf_init(&errs);
    sbuf_putc(&errs, '[');
    for (size_t i = 0; i < source->u.obj.n; i++) {
        const char *key = source->u.obj.keys[i];
        const jval *v = source->u.obj.vals[i];
        cfg_issue is;
        if (!is_known_key(key)) {
            issue_set(&is, key, "unknown_key", "Unknown setting");
        } else if (apply_field(&cand, key, v, &is)) {
            continue;
        }
        if (issues) sbuf_putc(&errs, ',');
        sbuf_puts(&errs, "{\"field\":");
        sbuf_append_json_string(&errs, is.field);
        sbuf_puts(&errs, ",\"reason\":");
        sbuf_append_json_string(&errs, is.reason);
        sbuf_puts(&errs, ",\"message\":");
        sbuf_append_json_string(&errs, is.message);
        sbuf_putc(&errs, '}');
        issues++;
    }
    sbuf_putc(&errs, ']');
    if (issues) {
        if (errors_json) sbuf_append(errors_json, errs.data, errs.len);
        sbuf_free(&errs);
        pthread_mutex_unlock(&g_lock);
        return -1;
    }
    sbuf_free(&errs);
    if (list_present && cand.backup_destinations_count > 0)
        snprintf(cand.backup_destination, sizeof cand.backup_destination, "%s", cand.backup_destinations[0]);
    else if (dest_present) {
        cand.backup_destinations_count = 1;
        snprintf(cand.backup_destinations[0], sizeof cand.backup_destinations[0], "%s", cand.backup_destination);
    }
    if (write_config_file(&cand) != 0) {
        pthread_mutex_unlock(&g_lock);
        return -2;
    }
    g_cfg = cand;
    warn_clear_locked();
    g_revision++;
    update_stamp();
    sg_iso_time(sg_now_ts(), g_last_reload);
    sg_log_set_enabled(g_cfg.logging);
    sg_log_add("info", "config_updated", "Configuration changed via API", NULL);
    pthread_mutex_unlock(&g_lock);
    return 0;
}
