/* Play activity watcher for SaveGuard Agent (MIT).
 *
 * Finds the game being played from the kernel process list:
 *   - sysctl(CTL_KERN, KERN_PROC, KERN_PROC_PROC) gives kinfo_proc records
 *     (CPU runtime, stopped state),
 *   - sceKernelGetAppInfo(pid, &info) gives the 9-character title id at offset 16
 *     of its 0x60-byte output struct.
 * The title whose CPU time grows most between two polls (at least ~2% of one core),
 * or the only newly appeared title, is treated as the game currently on screen.
 * A suspended game in the background does not grow and is not picked.
 *
 * The API exposes per-title cumulative seconds (persisted in
 * /data/PS5SaveGuard/activity.txt).  This is intentionally simple: the PC-side
 * SaveGuard monitor still measures each session itself and only uses these
 * counters as a cross-check.
 */
#include "sg_activity.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/user.h>
#include <unistd.h>

#define ACT_MAX 256
#define PROC_MAX 64
#define ACT_POLL_SEC 2
#define ACT_FILE SG_DATA_DIR "/activity.txt"
#define ACT_ACTIVE_PERMILLE 20

typedef struct {
    uint32_t app_id;
    uint32_t pad;
    uint64_t unknown1;
    char title_id[14];
    char unknown2[0x3c];
} sg_app_info_t;

_Static_assert(sizeof(sg_app_info_t) == 0x60, "sceKernelGetAppInfo struct size");
_Static_assert(__builtin_offsetof(sg_app_info_t, title_id) == 16, "title id offset");

extern int sceKernelGetAppInfo(pid_t pid, sg_app_info_t *info);

typedef struct {
    char title_id[16];
    uint64_t launches;
    uint64_t total_seconds;
    int64_t last_launch_ts;
    int64_t last_seen_ts;
    int64_t session_started_ts;
    int active;
} act_entry;

typedef struct {
    pid_t pid;
    char title_id[16];
    uint64_t runtime_us;
    int stopped;
} proc_item;

static act_entry g_entries[ACT_MAX];
static int g_count;
static char g_current[16];
static pid_t g_current_pid;
static int g_initialized;
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static int64_t g_last_mono_us;
static int64_t g_last_save_ts;
static int g_no_pick;
static int g_dirty;
static sg_activity_start_cb g_start_cb;
static sg_activity_end_cb g_end_cb;

void sg_activity_set_callbacks(sg_activity_start_cb on_start, sg_activity_end_cb on_end) {
    g_start_cb = on_start;
    g_end_cb = on_end;
}

static int list_title_procs(proc_item *out, int cap) {
    int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PROC, 0};
    size_t sz = 0;
    if (sysctl(mib, 4, NULL, &sz, NULL, 0) != 0 || sz == 0) return -1;
    sz += sz / 4;
    uint8_t *buf = (uint8_t *)malloc(sz);
    if (!buf) return -1;
    if (sysctl(mib, 4, buf, &sz, NULL, 0) != 0) {
        free(buf);
        return -1;
    }
    int n = 0;
    for (uint8_t *ptr = buf; ptr < buf + sz && n < cap;) {
        /* Firmware revisions can change the record tail. Only require the
         * fields consumed here, and skip this poll on truncated input so
         * an incomplete list cannot be mistaken for a game exit. */
        size_t remaining = sz - (size_t)(ptr - buf);
        int struct_size;
        _Static_assert(offsetof(struct kinfo_proc, ki_structsize) == 0, "record prefix");
        if (remaining < sizeof struct_size) { free(buf); return -1; }
        memcpy(&struct_size, ptr, sizeof struct_size);
#define FIELD_END(field) (offsetof(struct kinfo_proc, field) + sizeof(((struct kinfo_proc *)0)->field))
        if (struct_size <= 0 || (size_t)struct_size > remaining ||
            (size_t)struct_size < FIELD_END(ki_pid) ||
            (size_t)struct_size < FIELD_END(ki_runtime) ||
            (size_t)struct_size < FIELD_END(ki_stat)) { free(buf); return -1; }
#undef FIELD_END
        struct kinfo_proc record;
        memcpy(&record, ptr, (size_t)struct_size < sizeof record ? (size_t)struct_size : sizeof record);
        const struct kinfo_proc *ki = &record;
        sg_app_info_t info;
        memset(&info, 0, sizeof info);
        if (sceKernelGetAppInfo(ki->ki_pid, &info) == 0) {
            char tid[10];
            memcpy(tid, info.title_id, 9);
            tid[9] = '\0';
            if (sg_activity_title_trackable(tid)) {
                out[n].pid = ki->ki_pid;
                snprintf(out[n].title_id, sizeof out[n].title_id, "%s", tid);
                out[n].runtime_us = (uint64_t)ki->ki_runtime;
                out[n].stopped = (ki->ki_stat == SSTOP);
                n++;
            }
        }
        ptr += struct_size;
    }
    free(buf);
    return n;
}

static void act_close_current_locked(int64_t now, char *title_out, size_t cap, long long *secs_out, int adjust_gap_already) {
    (void)adjust_gap_already;
    if (title_out && cap) title_out[0] = '\0';
    if (secs_out) *secs_out = 0;
    if (!g_current[0]) return;
    if (title_out && cap) snprintf(title_out, cap, "%s", g_current);
    for (int i = 0; i < g_count; i++) {
        if (strcmp(g_entries[i].title_id, g_current) == 0) {
            if (g_entries[i].active) {
                long long secs = now > g_entries[i].session_started_ts ? (long long)(now - g_entries[i].session_started_ts) : 0;
                g_entries[i].total_seconds += (uint64_t)secs;
                g_entries[i].active = 0;
                g_entries[i].last_seen_ts = now;
                if (secs_out) *secs_out = secs;
                g_dirty = 1;
            }
            break;
        }
    }
    g_current[0] = '\0';
    g_current_pid = 0;
}

static act_entry *find_or_create_locked(const char *title) {
    if (!sg_activity_title_trackable(title)) return NULL;
    for (int i = 0; i < g_count; i++)
        if (strcmp(g_entries[i].title_id, title) == 0) return &g_entries[i];
    if (g_count >= ACT_MAX) return NULL;
    act_entry *e = &g_entries[g_count++];
    memset(e, 0, sizeof *e);
    snprintf(e->title_id, sizeof e->title_id, "%s", title);
    return e;
}

static void save_state_locked(void) {
    sbuf b;
    sbuf_init(&b);
    for (int i = 0; i < g_count; i++) {
        act_entry *e = &g_entries[i];
        if (!sg_activity_title_trackable(e->title_id)) continue;
        if (e->launches == 0 && e->total_seconds == 0) continue;
        sbuf_printf(&b, "%s %llu %llu %lld\n", e->title_id,
                    (unsigned long long)e->launches, (unsigned long long)e->total_seconds,
                    (long long)e->last_launch_ts);
    }
    sg_mkdir_p(SG_DATA_DIR, 0777);
    if (b.len) sg_write_file_atomic(ACT_FILE, b.data, b.len, 0644);
    sbuf_free(&b);
    g_dirty = 0;
}

static void load_state_locked(void) {
    FILE *f = fopen(ACT_FILE, "r");
    if (!f) return;
    char line[256];
    while (fgets(line, sizeof line, f) && g_count < ACT_MAX) {
        char tid[32];
        unsigned long long launches = 0, total = 0;
        long long last = 0;
        if (sscanf(line, "%31s %llu %llu %lld", tid, &launches, &total, &last) != 4) continue;
        if (!sg_activity_title_trackable(tid)) continue;
        act_entry *e = &g_entries[g_count++];
        memset(e, 0, sizeof *e);
        snprintf(e->title_id, sizeof e->title_id, "%s", tid);
        e->launches = launches;
        e->total_seconds = total;
        e->last_launch_ts = last;
        e->last_seen_ts = last;
    }
    fclose(f);
}

static int proc_seen_before(const proc_item *prev, int nprev, const proc_item *p) {
    for (int j = 0; j < nprev; j++)
        if (prev[j].pid == p->pid && strcmp(prev[j].title_id, p->title_id) == 0) return 1;
    return 0;
}

static int pick_played(const proc_item *now, int n, const proc_item *prev, int nprev, uint64_t interval_us) {
    uint64_t min_delta = (interval_us / 1000u) * ACT_ACTIVE_PERMILLE;
    int best = -1, fresh = -1, nfresh = 0;
    uint64_t best_delta = 0;
    for (int i = 0; i < n; i++) {
        if (now[i].stopped) continue;
        int j;
        for (j = 0; j < nprev; j++)
            if (prev[j].pid == now[i].pid && strcmp(prev[j].title_id, now[i].title_id) == 0) break;
        if (j == nprev) {
            fresh = i;
            nfresh++;
            continue;
        }
        if (now[i].runtime_us < prev[j].runtime_us) continue;
        uint64_t d = now[i].runtime_us - prev[j].runtime_us;
        if (d >= min_delta && (best < 0 || d > best_delta)) {
            best = i;
            best_delta = d;
        }
    }
    if (best >= 0) return best;
    return nfresh == 1 ? fresh : -1;
}

static void act_detect(void) {
    proc_item now[PROC_MAX], prev[PROC_MAX];
    static proc_item s_prev[PROC_MAX];
    static int s_nprev;
    static int s_have_prev;
    static int64_t s_prev_mono;

    int n = list_title_procs(now, PROC_MAX);
    if (n < 0) return;
    int64_t mono = sg_mono_us();
    int64_t wall = sg_now_ts();
    uint64_t interval = s_prev_mono > 0 && mono > s_prev_mono ? (uint64_t)(mono - s_prev_mono) : 0;
    int pick = interval > 0 ? pick_played(now, n, s_prev, s_nprev, interval)
                            : (n == 1 && !now[0].stopped ? 0 : -1);
    memcpy(prev, s_prev, sizeof(prev));
    int nprev = s_nprev;
    (void)prev;
    memcpy(s_prev, now, sizeof(now[0]) * (size_t)n);
    s_nprev = n;
    s_prev_mono = mono;
    int had_prev = s_have_prev;
    s_have_prev = 1;

    char ev_title[16] = "", ev_start[16] = "";
    long long ev_secs = 0;
    const char *ev_reason = NULL;

    pthread_mutex_lock(&g_lock);
    if (!g_initialized) {
        load_state_locked();
        g_initialized = 1;
    }
    /* A long gap (sleep, stall) was not play time: bank up to the last poll and
     * restart the running session's clock from now. */
    if (g_current[0] && g_last_mono_us > 0 && mono - g_last_mono_us > (int64_t)ACT_POLL_SEC * 4 * 1000000) {
        for (int i = 0; i < g_count; i++) {
            if (strcmp(g_entries[i].title_id, g_current) == 0 && g_entries[i].active) {
                if (g_entries[i].last_seen_ts > g_entries[i].session_started_ts)
                    g_entries[i].total_seconds += (uint64_t)(g_entries[i].last_seen_ts - g_entries[i].session_started_ts);
                g_entries[i].session_started_ts = wall;
                g_entries[i].last_seen_ts = wall;
                g_dirty = 1;
                break;
            }
        }
    }
    g_last_mono_us = mono;

    if (pick < 0) {
        if (g_current[0]) {
            int still_present = 0;
            for (int i = 0; i < n; i++)
                if (!now[i].stopped && strcmp(now[i].title_id, g_current) == 0) { still_present = 1; break; }
            /* A still-running game can briefly use less CPU than the activity
             * threshold. Keep the session over one quiet poll, but end it
             * after two consecutive quiet polls or when it disappears/stops. */
            if (still_present && g_no_pick == 0) {
                g_no_pick = 1;
            } else {
                g_no_pick = 0;
                act_close_current_locked(wall, ev_title, sizeof ev_title, &ev_secs, 1);
                ev_reason = "exit";
            }
        }
    } else {
        g_no_pick = 0;
        const char *title = now[pick].title_id;
        pid_t pid = now[pick].pid;
        if (g_current[0] && strcmp(g_current, title) == 0 && g_current_pid == pid) {
            for (int i = 0; i < g_count; i++) {
                if (strcmp(g_entries[i].title_id, title) == 0) {
                    g_entries[i].last_seen_ts = wall;
                    break;
                }
            }
        } else {
            if (g_current[0]) {
                act_close_current_locked(wall, ev_title, sizeof ev_title, &ev_secs, 1);
                ev_reason = "switch";
            }
            act_entry *e = find_or_create_locked(title);
            if (e) {
                int seen = had_prev && proc_seen_before(prev, nprev, &now[pick]);
                snprintf(g_current, sizeof g_current, "%s", title);
                g_current_pid = pid;
                e->active = 1;
                e->session_started_ts = wall;
                e->last_seen_ts = wall;
                if (!seen) {
                    e->launches++;
                    e->last_launch_ts = wall;
                }
                snprintf(ev_start, sizeof ev_start, "%s", title);
                g_dirty = 1;
            }
        }
    }
    if (g_dirty && (wall - g_last_save_ts >= 30 || wall - g_last_save_ts < 0)) {
        save_state_locked();
        g_last_save_ts = wall;
    }
    pthread_mutex_unlock(&g_lock);

    if (ev_title[0] && g_end_cb) g_end_cb(ev_title, ev_secs, ev_reason ? ev_reason : "exit");
    if (ev_start[0] && g_start_cb) g_start_cb(ev_start);
}

static void *act_thread(void *arg) {
    (void)arg;
    sg_mkdir_p(SG_DATA_DIR, 0777);
    for (;;) {
        act_detect();
        sleep(ACT_POLL_SEC);
    }
    return NULL;
}

void sg_activity_start(void) {
    pthread_t th;
    if (pthread_create(&th, NULL, act_thread, NULL) == 0) {
        pthread_detach(th);
    } else {
        SG_LOG("activity: pthread_create failed (%d)\n", errno);
    }
}

int sg_activity_json(sbuf *out) {
    int64_t now = sg_now_ts();
    pthread_mutex_lock(&g_lock);
    char current[16];
    snprintf(current, sizeof current, "%s", g_current);
    if (sbuf_printf(out, "{\"now_ts\":%lld,\"current_title\":", (long long)now) != 0 ||
        sbuf_append_json_string(out, current) != 0 || sbuf_puts(out, ",\"titles\":[") != 0) {
        pthread_mutex_unlock(&g_lock);
        return -1;
    }
    int first = 1;
    for (int i = 0; i < g_count; i++) {
        act_entry *e = &g_entries[i];
        if (!sg_activity_title_trackable(e->title_id)) continue;
        uint64_t total = e->total_seconds;
        int active = e->active && strcmp(e->title_id, current) == 0;
        if (e->active && now > e->session_started_ts) total += (uint64_t)(now - e->session_started_ts);
        if (e->launches == 0 && total == 0 && !active) continue;
        if (!first && sbuf_putc(out, ',') != 0) {
            pthread_mutex_unlock(&g_lock);
            return -1;
        }
        first = 0;
        if (sbuf_puts(out, "{\"title_id\":") != 0 || sbuf_append_json_string(out, e->title_id) != 0 ||
            sbuf_puts(out, ",\"name\":") != 0 || sbuf_append_json_string(out, "") != 0 ||
            sbuf_printf(out, ",\"total_seconds\":%llu,\"session_active\":%s,\"launches\":%llu,"
                             "\"last_launch_ts\":%lld,\"last_seen_ts\":%lld}",
                        (unsigned long long)total, active ? "true" : "false",
                        (unsigned long long)e->launches, (long long)e->last_launch_ts,
                        (long long)e->last_seen_ts) != 0) {
            pthread_mutex_unlock(&g_lock);
            return -1;
        }
    }
    if (sbuf_puts(out, "]}") != 0) {
        pthread_mutex_unlock(&g_lock);
        return -1;
    }
    pthread_mutex_unlock(&g_lock);
    return 0;
}

void sg_activity_current(char out[16]) {
    pthread_mutex_lock(&g_lock);
    snprintf(out, 16, "%s", g_current);
    pthread_mutex_unlock(&g_lock);
}

int sg_activity_is_running(const char *title) {
    if (!title || !title[0]) return 0;
    char cur[16];
    sg_activity_current(cur);
    return cur[0] && strcmp(cur, title) == 0;
}
