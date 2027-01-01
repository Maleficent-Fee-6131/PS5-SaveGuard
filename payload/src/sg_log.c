/* Event log (RAM ring + JSONL file) for SaveGuard Agent (MIT). */
#include "sg_log.h"

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define LOG_RING 400
#define LOG_FILE SG_DATA_DIR "/logs/saveguard.log"
#define LOG_FILE_OLD SG_DATA_DIR "/logs/saveguard.log.1"
#define LOG_MAX_FILE (2 * 1024 * 1024)

typedef struct {
    char ts[24];
    char level[8];
    char event[48];
    char message[640];
    char *details;
} log_entry;

static log_entry g_ring[LOG_RING];
static int g_head, g_count;
static int g_file_enabled = 1;
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;

void sg_log_init(void) {
    sg_mkdir_p(SG_DATA_DIR "/logs", 0777);
    sg_log_add("info", "service_started", "PS5 SaveGuard Agent started", NULL);
}

void sg_log_set_enabled(int enabled) {
    pthread_mutex_lock(&g_lock);
    g_file_enabled = enabled ? 1 : 0;
    pthread_mutex_unlock(&g_lock);
}

static int level_val(const char *l) {
    if (!l) return 20;
    if (strcmp(l, "debug") == 0) return 10;
    if (strcmp(l, "info") == 0) return 20;
    if (strcmp(l, "warning") == 0) return 30;
    if (strcmp(l, "error") == 0) return 40;
    return 0;
}

static const char *norm_level(const char *l) {
    if (l && strcmp(l, "debug") == 0) return "debug";
    if (l && strcmp(l, "warning") == 0) return "warning";
    if (l && strcmp(l, "error") == 0) return "error";
    return "info";
}

void sg_log_add(const char *level, const char *event, const char *message, const char *details_json) {
    log_entry e;
    memset(&e, 0, sizeof e);
    const char *lv = norm_level(level);
    sg_iso_time(sg_now_ts(), e.ts);
    snprintf(e.level, sizeof e.level, "%s", lv);
    snprintf(e.event, sizeof e.event, "%s", event ? event : "");
    snprintf(e.message, sizeof e.message, "%s", message ? message : "");
    if (details_json && details_json[0]) e.details = strdup(details_json);

    pthread_mutex_lock(&g_lock);
    int idx = (g_head + g_count) % LOG_RING;
    if (g_count == LOG_RING) {
        idx = g_head;
        free(g_ring[idx].details);
        g_ring[idx].details = NULL;
        g_head = (g_head + 1) % LOG_RING;
    } else {
        g_count++;
    }
    g_ring[idx] = e;

    if (g_file_enabled || level_val(lv) >= 30) {
        sg_mkdir_p(SG_DATA_DIR "/logs", 0777);
        struct stat st;
        if (stat(LOG_FILE, &st) == 0 && st.st_size > LOG_MAX_FILE) {
            unlink(LOG_FILE_OLD);
            rename(LOG_FILE, LOG_FILE_OLD);
        }
        FILE *f = fopen(LOG_FILE, "a");
        if (f) {
            sbuf line;
            sbuf_init(&line);
            sbuf_puts(&line, "{\"ts\":");
            sbuf_append_json_string(&line, e.ts);
            sbuf_puts(&line, ",\"level\":");
            sbuf_append_json_string(&line, e.level);
            sbuf_puts(&line, ",\"event\":");
            sbuf_append_json_string(&line, e.event);
            sbuf_puts(&line, ",\"message\":");
            sbuf_append_json_string(&line, e.message);
            if (e.details) {
                sbuf_puts(&line, ",\"details\":");
                sbuf_puts(&line, e.details);
            }
            sbuf_puts(&line, "}\n");
            fwrite(line.data, 1, line.len, f);
            sbuf_free(&line);
            fclose(f);
        }
    }
    pthread_mutex_unlock(&g_lock);
}

int sg_logs_query_json(sbuf *out, const char *level, const char *since_iso, const char *event, int limit) {
    int min_level = level ? level_val(level) : 0;
    if (min_level == 0) min_level = 0;
    if (limit < 1) limit = 1;
    if (limit > 500) limit = 500;
    if (sbuf_puts(out, "{\"logs\":[") != 0) return -1;
    pthread_mutex_lock(&g_lock);
    int emitted = 0;
    for (int i = g_count - 1; i >= 0 && emitted < limit; i--) {
        int idx = (g_head + i) % LOG_RING;
        log_entry *e = &g_ring[idx];
        if (level_val(e->level) < min_level) continue;
        if (since_iso && since_iso[0] && strcmp(e->ts, since_iso) < 0) continue;
        if (event && event[0] && strcmp(e->event, event) != 0) continue;
        if (emitted && sbuf_putc(out, ',') != 0) break;
        sbuf_printf(out, "{\"ts\":");
        sbuf_append_json_string(out, e->ts);
        sbuf_puts(out, ",\"level\":");
        sbuf_append_json_string(out, e->level);
        sbuf_puts(out, ",\"event\":");
        sbuf_append_json_string(out, e->event);
        sbuf_puts(out, ",\"message\":");
        sbuf_append_json_string(out, e->message);
        if (e->details) {
            sbuf_puts(out, ",\"details\":");
            sbuf_puts(out, e->details);
        }
        sbuf_putc(out, '}');
        emitted++;
    }
    pthread_mutex_unlock(&g_lock);
    sbuf_printf(out, "],\"count\":%d,\"limit\":%d}", emitted, limit);
    return 0;
}
