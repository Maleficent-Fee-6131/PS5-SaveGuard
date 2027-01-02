/* SaveGuard Engine on the PS5 (MIT): repository, jobs, backups, restore, verify, retention. */
#include "sg_engine.h"
#include "sg_firmware.h"
#include <ps5/kernel.h>
#include "sg_activity.h"
#include "sg_config.h"
#include "sg_log.h"
#include "sg_saves.h"
#include "sg_profiles.h"
#include "sg_sha256.h"
#include "sg_title_db.h"
#include "sg_gamedb.h"
#include "sg_zip.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/utsname.h>
#include <unistd.h>
#include <zlib.h>

/* Same PS5 system notification layout as installer/installer.c. */
typedef struct { char reserved[45]; char message[3075]; } BackupNotice;
extern int sceKernelSendNotificationRequest(int, BackupNotice *, size_t, int);

static void backup_notice(const char *text) {
    BackupNotice req = {0};
    snprintf(req.message, sizeof req.message, "%s", text);
    if (sceKernelSendNotificationRequest(0, &req, sizeof req, 0) != 0)
        sg_log_add("warning", "backup_notification_failed", text, "{}");
}

/* A replacement drive is useful but does not satisfy the original selection. */
static int all_requested_copied(const sg_config *cfg, const sg_meta *m) {
    int n = cfg->backup_destinations_count;
    for (int i = 0; i < (n ? n : 1); ++i) {
        const char *target = n ? cfg->backup_destinations[i] : cfg->backup_destination;
        if (!strcmp(target, "local")) continue;
        if (m->has_mirror && !strcmp(target, m->mirror_destination)) continue;
        int j = 0;
        while (j < m->extra_mirror_count && strcmp(target, m->extra_mirrors[j].destination)) ++j;
        if (j == m->extra_mirror_count) return 0;
    }
    return !m->mirror_error_count;
}

#define SG_BACKUPS_DIR SG_DATA_DIR "/backups"
#define SG_STATE_FILE SG_DATA_DIR "/state.json"
#define BACKUP_INDEX_INITIAL 64
#define MAX_JOBS 128
#define JOB_QUEUE 8
#define MAX_GAME_USERS 16

/* ------------------------------------------------------------------ */
/* error helpers                                                       */
/* ------------------------------------------------------------------ */

void sg_err_clear(sg_err *e) {
    if (!e) return;
    memset(e, 0, sizeof *e);
}

static void err_json_escape(char *dst, size_t cap, const char *src) {
    size_t o = 0;
    if (!cap) return;
    for (const unsigned char *p = (const unsigned char *)(src ? src : ""); *p && o + 2 < cap; p++) {
        unsigned char c = *p;
        if (c == '"' || c == '\\') {
            dst[o++] = '\\';
            dst[o++] = (char)c;
        } else if (c == '\n') {
            dst[o++] = '\\';
            dst[o++] = 'n';
        } else if (c == '\r') {
            dst[o++] = '\\';
            dst[o++] = 'r';
        } else if (c >= 0x20) {
            dst[o++] = (char)c;
        }
    }
    dst[o] = '\0';
}

void sg_err_set(sg_err *e, const char *code, const char *message_key, const char *message, const char *details_json) {
    if (!e) return;
    memset(e, 0, sizeof *e);
    snprintf(e->code, sizeof e->code, "%s", code ? code : "E099");
    snprintf(e->message_key, sizeof e->message_key, "%s", message_key ? message_key : "internal_error");
    snprintf(e->message, sizeof e->message, "%s", message ? message : "Internal error");
    if (details_json && details_json[0] == '{') snprintf(e->details, sizeof e->details, "%s", details_json);
}

static void err_simple(sg_err *e, const char *code, const char *key, const char *msg) {
    sg_err_set(e, code, key, msg, NULL);
}

static const char *code_msg(const char *code) {
    if (strcmp(code, "E001") == 0) return "Storage destination unavailable";
    if (strcmp(code, "E002") == 0) return "Insufficient storage space";
    if (strcmp(code, "E003") == 0) return "Save not found";
    if (strcmp(code, "E004") == 0) return "Game still running";
    if (strcmp(code, "E005") == 0) return "Integrity check failed";
    if (strcmp(code, "E006") == 0) return "Damaged backup";
    if (strcmp(code, "E007") == 0) return "User profile mismatch";
    if (strcmp(code, "E008") == 0) return "Invalid configuration";
    if (strcmp(code, "E009") == 0) return "Drive removed";
    if (strcmp(code, "E010") == 0) return "Service unavailable";
    if (strcmp(code, "E011") == 0) return "Operation already active";
    if (strcmp(code, "E012") == 0) return "Unsupported feature";
    if (strcmp(code, "E013") == 0) return "Access denied";
    if (strcmp(code, "E014") == 0) return "Operation not found";
    return "Internal error";
}

/* ------------------------------------------------------------------ */
/* repository state                                                    */
/* ------------------------------------------------------------------ */

static sg_meta *g_backups;
static int g_nbackups;
static int g_backups_cap;
static pthread_mutex_t g_meta_lock = PTHREAD_MUTEX_INITIALIZER;

/* Grow the in-memory backup index as needed; there is no fixed 1024-entry cap.
 * Caller holds g_meta_lock (or runs during single-threaded startup). */
static int backups_reserve_locked(int need) {
    if (need <= g_backups_cap) return 0;
    if (need < 0) return -1;
    int cap = g_backups_cap > 0 ? g_backups_cap : BACKUP_INDEX_INITIAL;
    while (cap < need) {
        if (cap > INT_MAX / 2) { cap = need; break; }
        cap *= 2;
    }
    if ((size_t)cap > SIZE_MAX / sizeof(sg_meta)) return -1;
    sg_meta *grown = (sg_meta *)realloc(g_backups, sizeof(sg_meta) * (size_t)cap);
    if (!grown) return -1;
    g_backups = grown;
    g_backups_cap = cap;
    return 0;
}

static int g_paused;
static int g_next_job_seq = 1;
static int g_next_backup_seq = 1;
static pthread_mutex_t g_state_lock = PTHREAD_MUTEX_INITIALIZER;
static long long g_started_ts;
static char g_started_iso[32];
static int g_started_iso_set;
static int g_compression_warned;

static void backup_paths(const char *id, char *dir, size_t dcap, char *zip, size_t zcap, char *meta, size_t mcap) {
    if (dir) snprintf(dir, dcap, SG_BACKUPS_DIR "/%s", id);
    if (zip) snprintf(zip, zcap, SG_BACKUPS_DIR "/%s/payload.zip", id);
    if (meta) snprintf(meta, mcap, SG_BACKUPS_DIR "/%s/meta.json", id);
}

static int backup_payload_exists(const char *id) {
    char zip[600];
    backup_paths(id, NULL, 0, zip, sizeof zip, NULL, 0);
    return sg_is_file(zip);
}

static char *read_file_text(const char *path, size_t max, size_t *len_out) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0 || (size_t)st.st_size > max) {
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

static int cmp_meta_desc(const sg_meta *a, const sg_meta *b) {
    int c = strcmp(a->created_at, b->created_at);
    if (c != 0) return c;
    c = strcmp(a->backup_id, b->backup_id);
    return c;
}

/* Write meta.json for a backup (at meta_path) and optionally update memory. Caller holds g_meta_lock
 * when updating memory; this function itself does not lock. */
static int meta_write_file_at(const char *path, const sg_meta *m) {
    sbuf b;
    sbuf_init(&b);
    sg_meta_json(&b, m);
    if (sbuf_putc(&b, '\n') != 0) {
        sbuf_free(&b);
        errno = ENOMEM;
        return -1;
    }
    int rc = sg_write_file_atomic(path, b.data, b.len, 0644);
    sbuf_free(&b);
    return rc;
}

static int meta_persist_locked(const sg_meta *m) {
    char mp[600];
    backup_paths(m->backup_id, NULL, 0, NULL, 0, mp, sizeof mp);
    return meta_write_file_at(mp, m);
}

static void meta_init_dirs(void) {
    sg_mkdir_p(SG_DATA_DIR, 0777);
    sg_mkdir_p(SG_BACKUPS_DIR, 0777);
    sg_mkdir_p(SG_TMP_DIR, 0777);
    sg_mkdir_p(SG_DATA_DIR "/logs", 0777);
}

static void state_save_locked(void) {
    char buf[256];
    int n = snprintf(buf, sizeof buf,
                     "{\n  \"schema_version\": 1,\n  \"paused\": %s,\n  \"next_job_seq\": %d,\n  \"next_backup_seq\": %d\n}\n",
                     g_paused ? "true" : "false", g_next_job_seq, g_next_backup_seq);
    if (n > 0) sg_write_file_atomic(SG_STATE_FILE, buf, (size_t)n, 0644);
}

static void state_load(void) {
    char *txt = read_file_text(SG_STATE_FILE, 64 * 1024, NULL);
    if (!txt) return;
    char perr[96];
    jval *doc = sg_json_parse(txt, perr, sizeof perr);
    free(txt);
    if (!doc || doc->t != JV_OBJ) {
        sg_json_free(doc);
        return;
    }
    const jval *p = sg_jget(doc, "paused");
    if (p && p->t == JV_BOOL) g_paused = p->u.b ? 1 : 0;
    const jval *nj = sg_jget(doc, "next_job_seq");
    if (nj && nj->t == JV_NUM && nj->u.num.is_int && nj->u.num.i >= 1) g_next_job_seq = (int)nj->u.num.i;
    const jval *nb = sg_jget(doc, "next_backup_seq");
    if (nb && nb->t == JV_NUM && nb->u.num.is_int && nb->u.num.i >= 1) g_next_backup_seq = (int)nb->u.num.i;
    sg_json_free(doc);
}

static void load_backups_from_disk(void) {
    g_nbackups = 0;
    DIR *d = opendir(SG_BACKUPS_DIR);
    if (!d) return;
    struct dirent *de;
    int maxseq = 0;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.') {
            /* leftover staging dir from an interrupted commit */
            if (strncmp(de->d_name, ".tmp_", 5) == 0) {
                char p[600];
                snprintf(p, sizeof p, SG_BACKUPS_DIR "/%s", de->d_name);
                sg_remove_tree(p);
            }
            continue;
        }
        if (strncmp(de->d_name, "backup_", 7) != 0) continue;
        if (backups_reserve_locked(g_nbackups + 1) != 0) {
            sg_log_add("error", "backup_index_memory", "Could not grow backup index in memory", NULL);
            break;
        }
        char mp[700];
        snprintf(mp, sizeof mp, SG_BACKUPS_DIR "/%s/meta.json", de->d_name);
        char *txt = read_file_text(mp, 128 * 1024, NULL);
        if (!txt) {
            LOG_WARN("backup_meta_unreadable", "Could not read backup metadata");
            continue;
        }
        char perr[96];
        jval *doc = sg_json_parse(txt, perr, sizeof perr);
        free(txt);
        sg_meta m;
        if (!doc || sg_meta_from_json(doc, &m) != 0) {
            sg_json_free(doc);
            LOG_WARN("backup_meta_unreadable", "Invalid backup metadata");
            continue;
        }
        sg_json_free(doc);
        snprintf(m.backup_id, sizeof m.backup_id, "%s", de->d_name);
        /* self-heal the metadata copy on the mirror drive if the archive is still there */
        if (m.has_mirror && m.mirror_metadata_path[0] && sg_is_file(m.mirror_path))
            sg_copy_file(mp, m.mirror_metadata_path, 0644, NULL);
        g_backups[g_nbackups++] = m;
        int seq = atoi(de->d_name + 7);
        if (seq > maxseq) maxseq = seq;
    }
    closedir(d);
    if (g_next_backup_seq < maxseq + 1) g_next_backup_seq = maxseq + 1;
}

static int meta_find_locked(const char *id) {
    for (int i = 0; i < g_nbackups; i++)
        if (strcmp(g_backups[i].backup_id, id) == 0) return i;
    return -1;
}

/* ------------------------------------------------------------------ */
/* jobs                                                                */
/* ------------------------------------------------------------------ */

typedef enum { JK_BACKUP = 1, JK_RESTORE = 2, JK_VERIFY = 3 } job_kind;
typedef enum { JS_IDLE = 0, JS_QUEUED, JS_RUNNING, JS_VERIFYING, JS_COMPLETED, JS_FAILED, JS_CANCELLED } op_state;

typedef struct {
    int used;
    int seq;
    job_kind kind;
    op_state state;
    char operation[12]; /* backup / restore / verify */
    double percent;
    long long processed;
    long long total;
    char game_name[256];
    char title_id[32];
    char backup_id[32];
    char user_id[24]; /* result user id (first user) */
    char stage[40];
    char message_key[56];
    char message[256];
    char error_code[8];
    char error_json[800];
    char result_json[1500];
    long long created_ts, started_ts, finished_ts, updated_ts;
    /* parameters */
    int auto_users;
    int only_changed;
    int notify;
    int target_count;
    char target_users[MAX_GAME_USERS][24];
    char save_title_id[32];
    char platform[8];
    char game_version[64];
    char backup_type[16];
    char trigger[24];
    char note[SG_NOTE_BUF];
    int session_minutes;
    int restore_uid_valid;
    uint32_t target_uid;
    char restore_user_token[24];
    long long session_seconds;
    char pgp_user[24];
} sg_job;

static sg_job g_jobs[MAX_JOBS];
static pthread_mutex_t g_jobs_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_jobs_cond = PTHREAD_COND_INITIALIZER;
static int g_job_queue[JOB_QUEUE];
static int g_qhead, g_qtail, g_qcount;
static int g_active_slot = -1;
#define AUTO_PENDING_MAX 8
static sg_job g_pending_auto[AUTO_PENDING_MAX];
static int g_pending_auto_n;
static int auto_backup_defer(const sg_job *tmpl);

static const char *op_state_str(op_state s) {
    switch (s) {
    case JS_QUEUED: return "queued";
    case JS_RUNNING: return "running";
    case JS_VERIFYING: return "verifying";
    case JS_COMPLETED: return "completed";
    case JS_FAILED: return "failed";
    case JS_CANCELLED: return "cancelled";
    default: return "queued";
    }
}

static int op_is_active(op_state s) { return s == JS_QUEUED || s == JS_RUNNING || s == JS_VERIFYING; }

/* Forward declarations for worker functions (defined in later sections). */
static int update_meta_copy(sg_meta *m);
static void run_backup_job(int slot);
static void run_restore_job(int slot);
static void run_verify_job(int slot);
static void job_id_of(const sg_job *j, char out[24]);

static void job_finish(int slot, int ok, const char *result_json, const sg_err *err) {
    long long now = sg_now_ts();
    char log_id[24] = "";
    pthread_mutex_lock(&g_jobs_lock);
    sg_job *j = &g_jobs[slot];
    job_id_of(j, log_id);
    if (ok) {
        j->state = JS_COMPLETED;
        j->percent = 100.0;
        if (j->total > 0) j->processed = j->total;
        j->error_code[0] = '\0';
        j->error_json[0] = '\0';
        if (result_json) snprintf(j->result_json, sizeof j->result_json, "%s", result_json);
        else snprintf(j->result_json, sizeof j->result_json, "null");
    } else {
        j->state = JS_FAILED;
        if (err) {
            snprintf(j->error_code, sizeof j->error_code, "%s", err->code);
            sbuf eb;
            sbuf_init(&eb);
            sbuf_puts(&eb, "{\"code\":");
            sbuf_append_json_string(&eb, err->code);
            sbuf_puts(&eb, ",\"message\":");
            sbuf_append_json_string(&eb, err->message);
            sbuf_puts(&eb, ",\"message_key\":");
            sbuf_append_json_string(&eb, err->message_key);
            if (err->details[0]) {
                sbuf_puts(&eb, ",\"details\":");
                sbuf_puts(&eb, err->details);
            }
            sbuf_putc(&eb, '}');
            snprintf(j->error_json, sizeof j->error_json, "%s", eb.data ? eb.data : "{}");
            sbuf_free(&eb);
        } else {
            snprintf(j->error_code, sizeof j->error_code, "E099");
            snprintf(j->error_json, sizeof j->error_json,
                     "{\"code\":\"E099\",\"message\":\"Internal error\",\"message_key\":\"internal_error\"}");
        }
        snprintf(j->result_json, sizeof j->result_json, "null");
    }
    j->finished_ts = now;
    j->updated_ts = now;
    if (g_active_slot == slot) g_active_slot = g_qcount ? g_job_queue[g_qhead] : -1;
    pthread_mutex_unlock(&g_jobs_lock);
    if (!ok && err) {
        char msg[400], det[600];
        snprintf(msg, sizeof msg, "Operation %s failed: %s %s", log_id, err->code, err->message);
        snprintf(det, sizeof det, "{\"operation_id\":\"%s\",\"error_code\":\"%s\"}", log_id, err->code);
        sg_log_add("warning", "operation_failed", msg, det);
    }
}

/* placeholder id counter used for logs; job id is built from seq */
static void job_id_of(const sg_job *j, char out[24]) { snprintf(out, 24, "job_%06d", j->seq); }

static int job_submit(const sg_job *tmpl, char out_id[24], sg_err *err) {
    if (tmpl->kind == JK_RESTORE && sg_is_file(SG_TMP_DIR "/restore.journal")) {
        sg_err_set(err, "E011", "restore_recovery_pending", "Restore recovery required", NULL);
        return -1;
    }
    pthread_mutex_lock(&g_jobs_lock);
    int automatic = tmpl->kind == JK_BACKUP && !strcmp(tmpl->backup_type, "automatic");
    if (!automatic && g_active_slot >= 0 && g_jobs[g_active_slot].used && op_is_active(g_jobs[g_active_slot].state)) {
        int active_seq = g_jobs[g_active_slot].seq;
        pthread_mutex_unlock(&g_jobs_lock);
        char det[160];
        snprintf(det, sizeof det, "{\"active_operation_id\":\"job_%06d\",\"active_operation\":\"%s\"}",
                 active_seq, tmpl->kind == JK_BACKUP ? "backup" : (tmpl->kind == JK_RESTORE ? "restore" : "verify"));
        sg_err_set(err, "E011", "operation_already_active", "Operation already active", det);
        return -1;
    }
    if (g_qcount >= JOB_QUEUE) {
        pthread_mutex_unlock(&g_jobs_lock);
        sg_err_set(err, "E011", "operation_already_active", "Operation already active", NULL);
        return -1;
    }
    int slot = -1;
    for (int i = 0; i < MAX_JOBS; i++) {
        if (!g_jobs[i].used) {
            slot = i;
            break;
        }
    }
    if (slot < 0) {
        long long oldest = 0;
        for (int i = 0; i < MAX_JOBS; i++) {
            if (i == g_active_slot) continue;
            if (!g_jobs[i].used || op_is_active(g_jobs[i].state)) continue;
            if (slot < 0 || g_jobs[i].finished_ts < oldest) {
                oldest = g_jobs[i].finished_ts;
                slot = i;
            }
        }
    }
    if (slot < 0) {
        pthread_mutex_unlock(&g_jobs_lock);
        sg_err_set(err, "E011", "operation_already_active", "Operation already active", NULL);
        return -1;
    }
    sg_job *j = &g_jobs[slot];
    memset(j, 0, sizeof *j);
    j->kind = tmpl->kind;
    j->used = 1;
    j->state = JS_QUEUED;
    snprintf(j->operation, sizeof j->operation, "%s",
             tmpl->kind == JK_BACKUP ? "backup" : (tmpl->kind == JK_RESTORE ? "restore" : "verify"));
    snprintf(j->game_name, sizeof j->game_name, "%s", tmpl->game_name);
    snprintf(j->title_id, sizeof j->title_id, "%s", tmpl->title_id);
    snprintf(j->backup_id, sizeof j->backup_id, "%s", tmpl->backup_id);
    snprintf(j->user_id, sizeof j->user_id, "%s", tmpl->user_id);
    snprintf(j->save_title_id, sizeof j->save_title_id, "%s", tmpl->save_title_id);
    snprintf(j->platform, sizeof j->platform, "%s", tmpl->platform);
    snprintf(j->game_version, sizeof j->game_version, "%s", tmpl->game_version);
    snprintf(j->backup_type, sizeof j->backup_type, "%s", tmpl->backup_type);
    snprintf(j->trigger, sizeof j->trigger, "%s", tmpl->trigger);
    snprintf(j->note, sizeof j->note, "%s", tmpl->note);
    j->session_minutes = tmpl->session_minutes;
    j->auto_users = tmpl->auto_users;
    j->only_changed = tmpl->only_changed;
    j->notify = tmpl->notify;
    j->target_count = tmpl->target_count;
    for (int i = 0; i < tmpl->target_count && i < MAX_GAME_USERS; i++)
        snprintf(j->target_users[i], sizeof j->target_users[i], "%s", tmpl->target_users[i]);
    j->restore_uid_valid = tmpl->restore_uid_valid;
    j->target_uid = tmpl->target_uid;
    snprintf(j->restore_user_token, sizeof j->restore_user_token, "%s", tmpl->restore_user_token);
    j->session_seconds = tmpl->session_seconds;
    j->total = tmpl->total;
    j->processed = 0;
    j->percent = 0.0;
    j->created_ts = sg_now_ts();
    j->updated_ts = j->created_ts;
    j->result_json[0] = '\0';
    snprintf(j->stage, sizeof j->stage, "queued");
    snprintf(j->message_key, sizeof j->message_key, "queued");
    pthread_mutex_lock(&g_state_lock);
    j->seq = g_next_job_seq++;
    state_save_locked();
    pthread_mutex_unlock(&g_state_lock);
    job_id_of(j, out_id);
    g_job_queue[g_qtail] = slot;
    g_qtail = (g_qtail + 1) % JOB_QUEUE;
    g_qcount++;
    if (g_active_slot < 0) g_active_slot = slot;
    pthread_cond_signal(&g_jobs_cond);
    pthread_mutex_unlock(&g_jobs_lock);
    return 0;
}

/* Persist an automatic-backup trigger that could not be queued because the job queue
 * was full or a restore recovery blocked submissions. Replaced per title/trigger. */
static int auto_backup_defer(const sg_job *tmpl) {
    pthread_mutex_lock(&g_jobs_lock);
    for (int i = 0; i < g_pending_auto_n; i++) {
        if (strcmp(g_pending_auto[i].title_id, tmpl->title_id) == 0 &&
            strcmp(g_pending_auto[i].trigger, tmpl->trigger) == 0) {
            g_pending_auto[i] = *tmpl;
            g_pending_auto[i].used = 0;
            pthread_mutex_unlock(&g_jobs_lock);
            return 1;
        }
    }
    if (g_pending_auto_n >= AUTO_PENDING_MAX) {
        pthread_mutex_unlock(&g_jobs_lock);
        return 0;
    }
    g_pending_auto[g_pending_auto_n] = *tmpl;
    g_pending_auto[g_pending_auto_n].used = 0;
    g_pending_auto_n++;
    pthread_mutex_unlock(&g_jobs_lock);
    return 1;
}

/* Retry deferred automatic backups in FIFO order whenever the worker is free. */
static void flush_deferred_auto(void) {
    for (;;) {
        sg_job tmpl;
        int have = 0;
        pthread_mutex_lock(&g_jobs_lock);
        if (g_pending_auto_n > 0) {
            tmpl = g_pending_auto[0];
            for (int i = 1; i < g_pending_auto_n; i++) g_pending_auto[i - 1] = g_pending_auto[i];
            g_pending_auto_n--;
            have = 1;
        }
        pthread_mutex_unlock(&g_jobs_lock);
        if (!have) break;
        sg_err err;
        sg_err_clear(&err);
        char op_id[24];
        if (job_submit(&tmpl, op_id, &err) == 0) {
            char det[360], msg[400];
            snprintf(det, sizeof det,
                     "{\"operation_id\":\"%s\",\"title_id\":\"%s\",\"trigger\":\"%s\",\"session_seconds\":%lld,\"deferred\":true}",
                     op_id, tmpl.title_id, tmpl.trigger, tmpl.session_seconds);
            snprintf(msg, sizeof msg, "Deferred automatic backup for %s queued", tmpl.game_name[0] ? tmpl.game_name : tmpl.title_id);
            sg_log_add("info", "auto_backup_queued", msg, det);
            continue;
        }
        if (strcmp(err.code, "E011") == 0) {
            /* Still busy or recovery pending: keep at the front and retry after the next job. */
            pthread_mutex_lock(&g_jobs_lock);
            if (g_pending_auto_n < AUTO_PENDING_MAX) {
                for (int i = g_pending_auto_n; i > 0; i--) g_pending_auto[i] = g_pending_auto[i - 1];
                g_pending_auto[0] = tmpl;
                g_pending_auto_n++;
            }
            pthread_mutex_unlock(&g_jobs_lock);
            break;
        }
        char det[260], msg[300];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"error_code\":\"%s\",\"deferred\":true}", tmpl.title_id, err.code);
        snprintf(msg, sizeof msg, "Deferred automatic backup for %s failed to start", tmpl.title_id);
        sg_log_add("error", "auto_backup_failed", msg, det);
    }
}

static void job_set_progress(int slot, double percent, long long processed, long long total,
                             const char *stage, const char *message_key) {
    pthread_mutex_lock(&g_jobs_lock);
    sg_job *j = &g_jobs[slot];
    if (j->used && op_is_active(j->state)) {
        if (percent < 0) percent = 0;
        if (percent > 100) percent = 100;
        if (percent < j->percent) percent = j->percent;
        j->percent = percent;
        if (processed >= 0) j->processed = processed;
        if (total >= 0) j->total = total;
        if (stage) snprintf(j->stage, sizeof j->stage, "%s", stage);
        if (message_key) snprintf(j->message_key, sizeof j->message_key, "%s", message_key);
        j->updated_ts = sg_now_ts();
    }
    pthread_mutex_unlock(&g_jobs_lock);
}

static void job_set_running(int slot) {
    pthread_mutex_lock(&g_jobs_lock);
    sg_job *j = &g_jobs[slot];
    if (j->used) {
        j->state = JS_RUNNING;
        j->started_ts = sg_now_ts();
        j->updated_ts = j->started_ts;
        snprintf(j->stage, sizeof j->stage, "preparing");
    }
    pthread_mutex_unlock(&g_jobs_lock);
}

static pthread_mutex_t save_io = PTHREAD_MUTEX_INITIALIZER;
void sg_save_io_lock(void) { pthread_mutex_lock(&save_io); }
void sg_save_io_unlock(void) { pthread_mutex_unlock(&save_io); }

static void *job_worker(void *arg) {
    (void)arg;
    for (;;) {
        pthread_mutex_lock(&g_jobs_lock);
        while (g_qcount == 0) pthread_cond_wait(&g_jobs_cond, &g_jobs_lock);
        int slot = g_job_queue[g_qhead];
        g_qhead = (g_qhead + 1) % JOB_QUEUE;
        g_qcount--;
        job_kind kind = g_jobs[slot].kind;
        pthread_mutex_unlock(&g_jobs_lock);
        sg_save_io_lock();
        if (kind == JK_BACKUP) run_backup_job(slot);
        else if (kind == JK_RESTORE) run_restore_job(slot);
        else run_verify_job(slot);
        sg_save_io_unlock();
        flush_deferred_auto();
    }
    return NULL;
}

/* job JSON (caller must NOT hold g_jobs_lock if lock=1; use with lock) */
static void job_json_locked(sbuf *out, const sg_job *j) {
    char id[24];
    job_id_of(j, id);
    sbuf_puts(out, "{\"operation_id\":");
    sbuf_append_json_string(out, id);
    sbuf_puts(out, ",\"operation\":");
    sbuf_append_json_string(out, j->operation);
    sbuf_puts(out, ",\"state\":");
    sbuf_append_json_string(out, op_state_str(j->state));
    sbuf_printf(out, ",\"progress_percent\":%.2f,\"processed_bytes\":%lld,\"total_bytes\":%lld,\"game_name\":",
                j->percent, j->processed, j->total < 0 ? 0 : j->total);
    sbuf_append_json_string(out, j->game_name);
    sbuf_puts(out, ",\"error_code\":");
    if (j->error_code[0]) sbuf_append_json_string(out, j->error_code);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"error\":");
    if (j->state == JS_FAILED && j->error_json[0]) sbuf_puts(out, j->error_json);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"title_id\":");
    if (j->title_id[0]) sbuf_append_json_string(out, j->title_id);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"backup_id\":");
    if (j->backup_id[0]) sbuf_append_json_string(out, j->backup_id);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"user_id\":");
    if (j->user_id[0]) sbuf_append_json_string(out, j->user_id);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"stage\":");
    sbuf_append_json_string(out, j->stage);
    sbuf_puts(out, ",\"message_key\":");
    if (j->message_key[0]) sbuf_append_json_string(out, j->message_key);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"message\":");
    if (j->message[0]) sbuf_append_json_string(out, j->message);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"created_at\":");
    char ts[32];
    sg_iso_time(j->created_ts, ts);
    sbuf_append_json_string(out, ts);
    sbuf_puts(out, ",\"started_at\":");
    if (j->started_ts) { sg_iso_time(j->started_ts, ts); sbuf_append_json_string(out, ts); }
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"finished_at\":");
    if (j->finished_ts) { sg_iso_time(j->finished_ts, ts); sbuf_append_json_string(out, ts); }
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"updated_at\":");
    sg_iso_time(j->updated_ts, ts);
    sbuf_append_json_string(out, ts);
    sbuf_puts(out, ",\"result\":");
    if (j->state == JS_COMPLETED && j->result_json[0]) sbuf_puts(out, j->result_json);
    else sbuf_puts(out, "null");
    sbuf_putc(out, '}');
}

static int job_active_id(char *out_id, size_t cap) {
    pthread_mutex_lock(&g_jobs_lock);
    int active = g_active_slot >= 0 && g_jobs[g_active_slot].used && op_is_active(g_jobs[g_active_slot].state);
    if (active && out_id) {
        char id[24];
        job_id_of(&g_jobs[g_active_slot], id);
        snprintf(out_id, cap, "%s", id);
    }
    pthread_mutex_unlock(&g_jobs_lock);
    return active;
}

/* ------------------------------------------------------------------ */
/* destinations                                                        */
/* ------------------------------------------------------------------ */

static int pick_volume(const sg_volume *vols, int n, const char *dest, sg_volume *out) {
    int best = -1;
    if (strcmp(dest, "m2") == 0) {
        for (int i = 0; i < n; i++)
            if (strcmp(vols[i].kind, "ext") == 0 && vols[i].writable && !vols[i].is_placeholder) {
                if (strcmp(vols[i].path, "/mnt/ext1") == 0) { best = i; break; }
                if (best < 0) best = i;
            }
    } else if (strcmp(dest, "usb") == 0) {
        for (int i = 0; i < n; i++)
            if (strcmp(vols[i].kind, "usb") == 0 && vols[i].writable && !vols[i].is_placeholder) { best = i; break; }
    } else if (strcmp(dest, "internal") == 0) {
        for (int i = 0; i < n; i++)
            if (strcmp(vols[i].kind, "internal") == 0 && vols[i].writable) { best = i; break; }
    }
    if (best < 0) return 0;
    if (out) *out = vols[best];
    return 1;
}

/* Resolve the destination for a new backup. Returns 0 on success. */
static int dest_resolve(const sg_config *cfg, char dest_id[16], char mount[32], char fallback_from[16], sg_err *err) {
    dest_id[0] = mount[0] = fallback_from[0] = '\0';
    const char *targets[8];
    int nt = 0;
    if (cfg->backup_destinations_count > 0) {
        for (int i = 0; i < cfg->backup_destinations_count && nt < 8; i++) {
            const char *t = cfg->backup_destinations[i];
            if (strcmp(t, "local") == 0) {
                snprintf(dest_id, 16, "local");
                snprintf(mount, 32, "%s", SG_DATA_DIR);
                return 0;
            }
            int dup = 0;
            for (int j = 0; j < nt; j++) if (strcmp(targets[j], t) == 0) dup = 1;
            if (!dup) targets[nt++] = t;
        }
    } else if (strcmp(cfg->backup_destination, "local") == 0) {
        snprintf(dest_id, 16, "local");
        snprintf(mount, 32, "%s", SG_DATA_DIR);
        return 0;
    } else if (cfg->backup_destination[0]) {
        targets[nt++] = cfg->backup_destination;
    }
    sg_volume vols[24];
    int n = sg_scan_volumes(vols, 24);
    sg_volume v;
    for (int i = 0; i < nt; i++) {
        if (pick_volume(vols, n, targets[i], &v)) {
            snprintf(dest_id, 16, "%s", targets[i]);
            snprintf(mount, 32, "%s", v.path);
            return 0;
        }
    }
    const char *fb = cfg->fallback_destination;
    int fb_selected = 0;
    for (int i = 0; i < nt; i++) if (strcmp(targets[i], fb) == 0) fb_selected = 1;
    if (cfg->fallback_enabled && strcmp(fb, "none") != 0 && strcmp(fb, "local") != 0 && !fb_selected) {
        if (pick_volume(vols, n, fb, &v)) {
            snprintf(dest_id, 16, "%s", fb);
            snprintf(mount, 32, "%s", v.path);
            snprintf(fallback_from, 16, "%s", nt ? targets[0] : cfg->backup_destination);
            return 0;
        }
    }
    char det[256];
    snprintf(det, sizeof det, "{\"destination\":\"%s\"}", nt ? targets[0] : cfg->backup_destination);
    sg_err_set(err, "E001", "destination_unavailable", "Storage destination unavailable", det);
    return -1;
}

static int dest_crc32(const char *path, char out[9]);

static const char *dest_label(const char *d) {
    if (strcmp(d, "m2") == 0) return "M.2 SSD (console)";
    if (strcmp(d, "usb") == 0) return "USB drive";
    if (strcmp(d, "internal") == 0) return "Internal storage (console)";
    return "Local storage only";
}

/* ------------------------------------------------------------------ */
/* catalog / games                                                     */
/* ------------------------------------------------------------------ */

typedef struct {
    char title_id[32];
    char save_title_id[32];
    char name[256];
    char platform[8];
    char origin[16];
    int installed;
    char game_version[64];
    char concept_id[32];
    int is_game;
} sg_game_entry;

static int game_title_eq(const sg_game_entry *g, const char *title) {
    return strcmp(g->title_id, title) == 0;
}

static int add_game_entry(sg_game_entry **arr, int *n, int *cap, const sg_game_entry *e) {
    for (int i = 0; i < *n; i++)
        if (strcmp((*arr)[i].title_id, e->title_id) == 0) return 0;
    if (*n == *cap) {
        int ncap = *cap ? *cap * 2 : 32;
        sg_game_entry *na = (sg_game_entry *)realloc(*arr, sizeof(sg_game_entry) * (size_t)ncap);
        if (!na) return -1;
        *arr = na;
        *cap = ncap;
    }
    (*arr)[(*n)++] = *e;
    return 0;
}

static int cmp_game_name(const void *a, const void *b) {
    const sg_game_entry *x = (const sg_game_entry *)a, *y = (const sg_game_entry *)b;
    int c = strcasecmp(x->name, y->name);
    if (c) return c;
    return strcmp(x->title_id, y->title_id);
}

/* Build the game catalog: apps from /user/appmeta + save-only entries for saves not covered. */
static int build_games(sg_game_entry **out, int *count, sg_save **saves_out, int *saves_count) {
    sg_app *apps = NULL;
    int napps = 0;
    sg_get_apps(&apps, &napps);
    sg_save *saves = NULL;
    int nsaves = 0;
    sg_scan_saves(&saves, &nsaves);

    sg_game_entry *arr = NULL;
    int n = 0, cap = 0;
    for (int i = 0; i < napps; i++) {
        sg_game_entry e;
        memset(&e, 0, sizeof e);
        snprintf(e.title_id, sizeof e.title_id, "%s", apps[i].title_id);
        snprintf(e.save_title_id, sizeof e.save_title_id, "%s", apps[i].save_title_id);
        snprintf(e.name, sizeof e.name, "%s", apps[i].name);
        snprintf(e.platform, sizeof e.platform, "%s", apps[i].platform);
        snprintf(e.origin, sizeof e.origin, "agent");
        e.installed = 1;
        snprintf(e.game_version, sizeof e.game_version, "%s", apps[i].game_version);
        snprintf(e.concept_id, sizeof e.concept_id, "%s", apps[i].concept_id);
        e.is_game = apps[i].is_game;
        add_game_entry(&arr, &n, &cap, &e);
    }
    for (int i = 0; i < nsaves; i++) {
        int covered = 0;
        for (int j = 0; j < n; j++)
            if (strcmp(arr[j].save_title_id, saves[i].title_id) == 0) covered = 1;
        if (covered) continue;
        sg_game_entry e;
        memset(&e, 0, sizeof e);
        snprintf(e.title_id, sizeof e.title_id, "%s", saves[i].title_id);
        snprintf(e.save_title_id, sizeof e.save_title_id, "%s", saves[i].title_id);
        snprintf(e.platform, sizeof e.platform, "%s", saves[i].platform);
        snprintf(e.origin, sizeof e.origin, "save_only");
        e.installed = 0;
        snprintf(e.game_version, sizeof e.game_version, "unknown");
        e.is_game = 1;
        const sg_title_db_entry *dbe = sg_title_db_find(saves[i].title_id);
        int named = 0;
        if (dbe && dbe->name && dbe->name[0]) {
            snprintf(e.name, sizeof e.name, "%s", dbe->name);
            snprintf(e.concept_id, sizeof e.concept_id, "%s", dbe->concept_id ? dbe->concept_id : "");
            named = 1;
        }
        for (int j = 0; !named && j < napps; j++) {
            if (strcmp(apps[j].title_id, saves[i].title_id) == 0) {
                snprintf(e.name, sizeof e.name, "%s", apps[j].name);
                snprintf(e.concept_id, sizeof e.concept_id, "%s", apps[j].concept_id);
                named = 1;
                break;
            }
        }
        if (!named) snprintf(e.name, sizeof e.name, "Game %s", saves[i].title_id);
        e.is_game = (dbe && dbe->kind != 0) ? 0 : 1;
        add_game_entry(&arr, &n, &cap, &e);
    }
    if (n > 1) qsort(arr, (size_t)n, sizeof(sg_game_entry), cmp_game_name);
    sg_free_apps(apps);
    if (saves_out) *saves_out = saves;
    else sg_free_saves(saves);
    if (saves_count) *saves_count = nsaves;
    *out = arr;
    *count = n;
    return 0;
}

/* Find by title id, or by save title id when it maps to exactly one game. */
static int find_game(const sg_game_entry *games, int n, const char *title, sg_game_entry *out) {
    if (!title || !title[0]) return 0;
    for (int i = 0; i < n; i++) {
        if (strcmp(games[i].title_id, title) == 0) {
            if (out) *out = games[i];
            return 1;
        }
    }
    int found = -1;
    for (int i = 0; i < n; i++) {
        if (strcmp(games[i].save_title_id, title) == 0) {
            if (found >= 0) return 0;
            found = i;
        }
    }
    if (found < 0) return 0;
    if (out) *out = games[found];
    return 1;
}

static int game_name_for(const char *title, char *out, size_t cap) {
    sg_game_entry *games = NULL;
    int n = 0;
    build_games(&games, &n, NULL, NULL);
    sg_game_entry g;
    int ok = find_game(games, n, title, &g);
    snprintf(out, cap, "%s", ok ? g.name : title);
    free(games);
    return ok;
}

static int excluded_title(const sg_config *cfg, const char *title) {
    if (!title) return 0;
    for (int i = 0; i < cfg->excluded_count; i++)
        if (strcmp(cfg->excluded_games[i], title) == 0) return 1;
    return 0;
}

/* Copy effective meta state (payload missing -> missing) into out for API output. */
static void meta_api_json(sbuf *out, const sg_meta *m) {
    int exists = backup_payload_exists(m->backup_id);
    sg_meta mm = *m;
    char dn[256];
    if (sg_display_name(mm.title_id, mm.game_name, dn, sizeof dn) && dn[0])
        snprintf(mm.game_name, sizeof mm.game_name, "%s", dn);
    if (!exists) snprintf(mm.integrity_status, sizeof mm.integrity_status, "missing");
    sbuf tmp;
    sbuf_init(&tmp);
    sg_meta_json(&tmp, &mm);
    if (tmp.len > 0 && tmp.data[tmp.len - 1] == '}') tmp.data[--tmp.len] = '\0';
    char profile_name[64];
    if (sg_profile_name_for_key(m->user_id, profile_name, sizeof profile_name)) {
        sbuf_puts(&tmp, ",\n  \"user_name\": ");
        sbuf_append_json_string(&tmp, profile_name);
    } else {
        sbuf_puts(&tmp, ",\n  \"user_name\": null");
    }
    sbuf_printf(&tmp, ",\n  \"payload_available\": %s\n}", exists ? "true" : "false");
    if (tmp.failed) out->failed = 1;
    else sbuf_append(out, tmp.data, tmp.len);
    sbuf_free(&tmp);
}

static void icon_url_for(const char *title_id, char *out, size_t cap) {
    snprintf(out, cap, "/v1/icons/%s", title_id);
}

static void version_info_json(sbuf *out) {
    sbuf_puts(out, "{\"backend_name\":\"PS5 SaveGuard\",\"backend_version\":\"" SG_VERSION "\",\"api_version\":\"1.0\","
                   "\"api_protocol\":\"jsonrpc-2.0\",\"build_date\":\"2027-01-01\",\"config_schema_version\":1,"
                   "\"backup_schema_version\":1,\"python\":null,\"backend_mode\":\"console\",\"runtime\":\"ps5-agent\"}");
}

int sg_engine_version_json(sbuf *out) {
    version_info_json(out);
    return 0;
}

static long long file_size_ll(const char *path) {
    struct stat st;
    if (stat(path, &st) != 0) return 0;
    return (long long)st.st_size;
}

/* f_blocks/f_bfree count in f_frsize units (POSIX); f_bsize is only the preferred I/O size.
 * PS5 exFAT reports f_frsize = 2 * f_bsize, so multiplying by f_bsize halves the capacity. */
static unsigned long vfs_block_size(const struct statvfs *v) {
    return v->f_frsize ? (unsigned long)v->f_frsize : (unsigned long)v->f_bsize;
}
static long long vfs_total_bytes(const struct statvfs *v) {
    return (long long)v->f_blocks * (long long)vfs_block_size(v);
}
static long long vfs_free_bytes(const struct statvfs *v) {
    /* f_bavail is the space applications can actually use; reserved blocks are not "free". */
    return (long long)v->f_bavail * (long long)vfs_block_size(v);
}

static int dest_index(const char *d) {
    if (strcmp(d, "m2") == 0) return 0;
    if (strcmp(d, "usb") == 0) return 1;
    if (strcmp(d, "internal") == 0) return 2;
    if (strcmp(d, "local") == 0) return 3;
    return -1;
}

static int selected_destinations(const sg_config *cfg, const char **out, int max) {
    int n = 0;
    if (cfg->backup_destinations_count > 0) {
        for (int i = 0; i < cfg->backup_destinations_count && n < max; i++) {
            const char *t = cfg->backup_destinations[i];
            int dup = 0;
            for (int j = 0; j < n; j++) if (strcmp(out[j], t) == 0) dup = 1;
            if (!dup) out[n++] = t;
        }
    } else if (cfg->backup_destination[0]) {
        out[n++] = cfg->backup_destination;
    }
    return n;
}

static int destination_available(const sg_volume *vols, int nv, const char *dest) {
    if (strcmp(dest, "local") == 0) return 1;
    sg_volume v;
    return pick_volume(vols, nv, dest, &v);
}

static int mirror_path_on_destination(const sg_meta *m, int idx) {
    if (m->has_mirror && dest_index(m->mirror_destination) == idx) return 1;
    for (int i = 0; i < m->extra_mirror_count; i++)
        if (dest_index(m->extra_mirrors[i].destination) == idx) return 1;
    return 0;
}

static void active_counts(int *total, int *verified, int *unverified, int *corrupt, int *missing, int *protected_count, long long *bytes) {
    *total = *verified = *unverified = *corrupt = *missing = *protected_count = 0;
    *bytes = 0;
    pthread_mutex_lock(&g_meta_lock);
    for (int i = 0; i < g_nbackups; i++) {
        sg_meta *m = &g_backups[i];
        (*total)++;
        int exists = backup_payload_exists(m->backup_id);
        const char *st = m->integrity_status;
        if (!exists) (*missing)++;
        else if (strcmp(st, "verified") == 0) (*verified)++;
        else if (strcmp(st, "unverified") == 0) (*unverified)++;
        else if (strcmp(st, "corrupt") == 0) (*corrupt)++;
        else (*unverified)++;
        if (m->protected_) (*protected_count)++;
        *bytes += m->size_bytes;
    }
    pthread_mutex_unlock(&g_meta_lock);
}

static void op_summary_json(sbuf *out, int slot) {
    if (slot < 0) {
        sbuf_puts(out, "null");
        return;
    }
    pthread_mutex_lock(&g_jobs_lock);
    sg_job *j = &g_jobs[slot];
    char id[24];
    job_id_of(j, id);
    sbuf_puts(out, "{\"operation_id\":");
    sbuf_append_json_string(out, id);
    sbuf_puts(out, ",\"operation\":");
    sbuf_append_json_string(out, j->operation);
    sbuf_puts(out, ",\"state\":");
    sbuf_append_json_string(out, op_state_str(j->state));
    sbuf_printf(out, ",\"progress_percent\":%.2f,\"game_name\":", j->percent);
    sbuf_append_json_string(out, j->game_name);
    sbuf_puts(out, ",\"title_id\":");
    if (j->title_id[0]) sbuf_append_json_string(out, j->title_id); else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"backup_id\":");
    if (j->backup_id[0]) sbuf_append_json_string(out, j->backup_id); else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"error_code\":");
    if (j->error_code[0]) sbuf_append_json_string(out, j->error_code); else sbuf_puts(out, "null");
    sbuf_putc(out, '}');
    pthread_mutex_unlock(&g_jobs_lock);
}

static int current_session_json(sbuf *out);

int sg_engine_status_json(sbuf *out) {
    sg_config cfg;
    sg_config_copy(&cfg);
    sg_volume vols[24];
    int nv = sg_scan_volumes(vols, 24);
    const char *sel[4];
    int ns = selected_destinations(&cfg, sel, 4);
    int active_sel[4], inactive_sel[4], na = 0, ni = 0;
    for (int i = 0; i < ns; i++) {
        if (destination_available(vols, nv, sel[i])) active_sel[na++] = i;
        else inactive_sel[ni++] = i;
    }
    const char *fb = cfg.fallback_destination;
    int fb_selected = 0;
    for (int i = 0; i < ns; i++) if (strcmp(sel[i], fb) == 0) fb_selected = 1;
    int fallback_active = ni > 0 && cfg.fallback_enabled && strcmp(fb, "none") != 0 && strcmp(fb, "local") != 0 &&
                          !fb_selected && destination_available(vols, nv, fb);
    int total, verified, unverified, corrupt, missing, protected_count;
    long long bytes;
    active_counts(&total, &verified, &unverified, &corrupt, &missing, &protected_count, &bytes);
    char last_at[32] = "";
    int titles_count = 0;
    pthread_mutex_lock(&g_meta_lock);
    for (int i = 0; i < g_nbackups; i++) {
        if (g_backups[i].created_at[0] && strcmp(g_backups[i].created_at, last_at) > 0)
            snprintf(last_at, sizeof last_at, "%s", g_backups[i].created_at);
    }
    for (int i = 0; i < g_nbackups; i++) {
        int seen = 0;
        for (int j = 0; j < i; j++)
            if (strcmp(g_backups[j].title_id, g_backups[i].title_id) == 0) { seen = 1; break; }
        if (!seen) titles_count++;
    }
    pthread_mutex_unlock(&g_meta_lock);
    long long now = sg_now_ts();
    if (!g_started_iso_set) {
        g_started_ts = now;
        sg_iso_time(now, g_started_iso);
        g_started_iso_set = 1;
    }
    const char *fw = NULL;
    (void)fw;
    int active_slot = -1, last_slot = -1, last_seq = -1;
    pthread_mutex_lock(&g_jobs_lock);
    for (int i = 0; i < MAX_JOBS; i++) {
        if (!g_jobs[i].used) continue;
        if (g_jobs[i].seq > last_seq) {
            last_seq = g_jobs[i].seq;
            last_slot = i;
        }
    }
    pthread_mutex_unlock(&g_jobs_lock);
    pthread_mutex_lock(&g_jobs_lock);
    if (g_active_slot >= 0 && g_jobs[g_active_slot].used) active_slot = g_active_slot;
    pthread_mutex_unlock(&g_jobs_lock);

    sbuf_puts(out, "{\"service\":{\"name\":\"PS5 SaveGuard\",\"backend_version\":\"" SG_VERSION "\",\"api_version\":\"1.0\",");
    sbuf_printf(out, "\"mode\":\"console\",\"state\":\"running\",\"paused\":%s,\"started_at\":", g_paused ? "true" : "false");
    sbuf_append_json_string(out, g_started_iso);
    sbuf_printf(out, ",\"uptime_seconds\":%lld,\"data_dir\":\"%s\"},", now - g_started_ts, SG_DATA_DIR);
    sbuf_printf(out, "\"config\":{\"revision\":%d,\"path\":\"%s/config.json\",\"warnings_count\":%d},",
                sg_config_revision(), SG_DATA_DIR, sg_config_warnings_count());
    char firmware[6];
    const char *support = sg_firmware_label(kernel_get_fw_version(), firmware);
    sbuf_puts(out, "\"console\":{\"connected\":true,\"adapter\":\"saveguard-agent\",\"adapter_version\":\"" SG_VERSION "\","
                   "\"engine_version\":\"" SG_VERSION "\",\"address\":null,\"console_name\":\"PS5\",\"firmware\":");
    if (firmware[0]) sbuf_append_json_string(out, firmware);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"firmware_support\":");
    sbuf_append_json_string(out, support);
    sbuf_puts(out, ",\"error\":null},\"automation\":{");
    sbuf_printf(out, "\"enabled\":%s,\"paused\":%s,\"minimum_playtime_minutes\":%d,\"backup_destination\":",
                cfg.enabled ? "true" : "false", g_paused ? "true" : "false", cfg.minimum_playtime_minutes);
    sbuf_append_json_string(out, cfg.backup_destination);
    sbuf_puts(out, ",\"backup_destinations\":[");
    for (int i = 0; i < ns; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, sel[i]); }
    sbuf_puts(out, "],\"active_destinations\":[");
    for (int i = 0; i < na; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, sel[active_sel[i]]); }
    sbuf_puts(out, "],\"inactive_destinations\":[");
    for (int i = 0; i < ni; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, sel[inactive_sel[i]]); }
    sbuf_printf(out, "],\"fallback_active\":%s,\"fallback_destination\":", fallback_active ? "true" : "false");
    sbuf_append_json_string(out, cfg.fallback_destination);
    sbuf_printf(out, ",\"fallback_enabled\":%s,\"current_session\":", cfg.fallback_enabled ? "true" : "false");
    current_session_json(out);
    sbuf_puts(out, ",\"poll_failures\":0,\"last_poll_error\":null},\"active_operation\":");
    op_summary_json(out, active_slot);
    sbuf_puts(out, ",\"last_operation\":");
    op_summary_json(out, last_slot);
    sbuf_printf(out, ",\"backups\":{\"counts\":{\"total\":%d,\"verified\":%d,\"unverified\":%d,\"corrupt\":%d,"
                     "\"missing\":%d,\"protected\":%d},\"total_bytes\":%lld,\"last_backup_at\":",
                total, verified, unverified, corrupt, missing, protected_count, bytes);
    if (last_at[0]) sbuf_append_json_string(out, last_at); else sbuf_puts(out, "null");
    sbuf_printf(out, ",\"titles_with_backups\":%d}}", titles_count);
    return 0;
}

int sg_engine_capabilities_json(sbuf *out) {
    sbuf_puts(out, "{\"api_version\":\"1.0\",\"api_protocol\":\"jsonrpc-2.0\",\"backend_mode\":\"console\",");
    sbuf_puts(out, "\"methods\":[\"get_status\",\"get_version\",\"get_capabilities\",\"get_config\",\"set_config\","
                   "\"get_games\",\"get_backups\",\"get_storage_info\",\"create_backup\",\"restore_backup\","
                   "\"repair_backup_mirrors\","
                   "\"delete_backup\",\"verify_backup\",\"protect_backup\",\"get_progress\",\"get_logs\","
                   "\"pause_service\",\"resume_service\",\"import_backups\","
                   "\"get_gamedb_info\",\"search_gamedb\",\"get_game_details\",\"get_game_variants\","
                   "\"check_reregion\",\"set_save_compatibility\",\"get_save_compatibilities\"," 
                   "\"export_save_compatibility_sync\",\"apply_save_compatibility_sync\","
                   "\"reload_gamedb\",\"install_gamedb_update\",\"clear_cover_cache\",\"get_native_info\",\"inspect_native_image\","
                   "\"inspect_native_save_copy\",\"patch_native_test_copy\",\"install_native_test_copy\","
                   "\"rollback_native_test_install\",\"native_reregion_backup\",\"rollback_native_reregion\","
                   "\"delete_save_data\",\"rollback_deleted_save\",\"get_native_reregion_progress\"],");
    sbuf_puts(out, "\"features\":{\"automatic_backup\":true,\"game_detection\":\"polling\","
                   "\"playtime_tracking\":\"console_process_watch\",\"backup_on_game_exit\":true,"
                   "\"backup_on_game_switch\":true,\"backup_on_crash\":false,\"only_changed_saves\":true,"
                   "\"change_detection\":\"save_content_sha256\",\"multi_profile\":true,"
                   "\"mirror_import\":true,\"batch_backup\":true,\"batch_restore\":true,"
                   "\"weekly_monthly_retention\":true,\"protect_backup\":true,\"verify_backup\":true,"
                   "\"restore_safety_backup\":true,\"restore_requires_verified_backup\":true,"
                   "\"destination_fallback\":true,\"compression_configurable\":false,"
                   "\"compression_effective\":\"ZIP (deflate) via the SaveGuard agent\","
                   "\"game_version\":\"best_effort\",\"covers\":true,\"progress_byte_exact\":false,"
                   "\"notifications_delivery\":\"system\",\"gamedb\":true,"
                   "\"gamedb_search\":true,\"gamedb_regions\":true,\"gamedb_compat_records\":true,"
                   "\"native_reregion\":true,\"native_reregion_overwrite\":true,\"compat_sync\":true,\"mirror_repair\":true},");
    sbuf_puts(out, "\"destinations\":[{\"id\":\"m2\",\"label\":\"M.2 SSD (console)\",\"console\":true},"
                   "{\"id\":\"usb\",\"label\":\"USB drive\",\"console\":true},"
                   "{\"id\":\"internal\",\"label\":\"Internal storage (console)\",\"console\":true},"
                   "{\"id\":\"local\",\"label\":\"Local storage only\",\"console\":false}],");
    sbuf_puts(out, "\"progress_states\":[\"queued\",\"running\",\"verifying\",\"completed\",\"failed\",\"cancelled\"],"
                   "\"backup_types\":[\"automatic\",\"manual\",\"pre_restore\"],"
                   "\"integrity_states\":[\"verified\",\"unverified\",\"corrupt\",\"missing\"],"
                   "\"config_languages\":[\"de\",\"en\"],\"message_languages\":[\"en\"],"
                   "\"config_fields\":[\"config_version\",\"enabled\",\"language\",\"minimum_playtime_minutes\","
                   "\"backup_destination\",\"backup_destinations\",\"fallback_destination\",\"fallback_enabled\",\"backup_on_game_exit\","
                   "\"backup_on_game_switch\",\"backup_on_crash\",\"only_changed_saves\",\"max_versions\","
                   "\"keep_weekly_backup\",\"keep_monthly_backup\",\"compression\",\"verify_integrity\","
                   "\"notifications\",\"excluded_games\",\"logging\",\"update_url\",\"compat_sync_url\"],");
    sbuf_puts(out, "\"covers_info\":{\"endpoint\":\"/v1/icons/{title_id}\",\"returns\":\"image/png (icon0.png from /user/appmeta)\","
                   "\"cache\":\"directly from /user/appmeta/<title_id>/icon0.png\"},\"mock_controls\":[]}");
    return 0;
}

int sg_engine_storage_json(sbuf *out) {
    sg_config cfg;
    sg_config_copy(&cfg);
    sg_volume vols[24];
    int nv = sg_scan_volumes(vols, 24);
    const char *sel[4];
    int ns = selected_destinations(&cfg, sel, 4);
    int active_sel[4], inactive_sel[4], na = 0, ni = 0;
    for (int i = 0; i < ns; i++) {
        if (destination_available(vols, nv, sel[i])) active_sel[na++] = i;
        else inactive_sel[ni++] = i;
    }
    const char *fb_dest = cfg.fallback_destination;
    int fb_selected = 0;
    for (int i = 0; i < ns; i++) if (strcmp(sel[i], fb_dest) == 0) fb_selected = 1;
    int fallback_ready = ni > 0 && cfg.fallback_enabled && strcmp(fb_dest, "none") != 0 && strcmp(fb_dest, "local") != 0 &&
                         !fb_selected && destination_available(vols, nv, fb_dest);
    struct statvfs vfs;
    long long ltotal = 0, lfree = 0;
    if (statvfs(SG_DATA_DIR, &vfs) == 0) {
        ltotal = vfs_total_bytes(&vfs);
        lfree = vfs_free_bytes(&vfs);
    }
    int total, verified, unverified, corrupt, missing, protected_count;
    long long backups_bytes;
    active_counts(&total, &verified, &unverified, &corrupt, &missing, &protected_count, &backups_bytes);

    sbuf_printf(out, "{\"local\":{\"path\":\"%s\",\"total_bytes\":%lld,\"free_bytes\":%lld,\"backups_bytes\":%lld,\"backups_count\":%d},",
                SG_DATA_DIR, ltotal, lfree, backups_bytes, total);
    sbuf_puts(out, "\"destinations\":{");
    const char *dest_ids[3] = {"m2", "usb", "internal"};
    for (int k = 0; k < 3; k++) {
        sg_volume v;
        int avail = pick_volume(vols, nv, dest_ids[k], &v);
        if (k) sbuf_putc(out, ',');
        sbuf_puts(out, "\"");
        sbuf_puts(out, dest_ids[k]);
        sbuf_puts(out, "\":{\"id\":\"");
        sbuf_puts(out, dest_ids[k]);
        sbuf_puts(out, "\",\"label\":");
        sbuf_append_json_string(out, dest_label(dest_ids[k]));
        sbuf_puts(out, ",\"kind\":\"console\",");
        if (avail) {
            sbuf_printf(out, "\"available\":true,\"mount\":\"%s\",\"fs_type\":\"%s\",\"total_bytes\":%lld,\"free_bytes\":%lld,\"writable\":true,\"reason\":null}",
                        v.path, strcmp(dest_ids[k], "m2") == 0 ? "bfs" : (strcmp(dest_ids[k], "usb") == 0 ? "exfat" : "nullfs"),
                        v.total_bytes, v.free_bytes);
        } else {
            sbuf_puts(out, "\"available\":false,\"mount\":null,\"fs_type\":null,\"total_bytes\":0,\"free_bytes\":0,\"writable\":false,\"reason\":\"not_connected\"}");
        }
    }
    sbuf_printf(out, ",\"local\":{\"id\":\"local\",\"label\":\"Local storage only\",\"kind\":\"local\",\"available\":true,"
                     "\"mount\":\"%s\",\"fs_type\":null,\"total_bytes\":%lld,\"free_bytes\":%lld,\"writable\":true,\"reason\":null}},",
                SG_DATA_DIR, ltotal, lfree);
    const char *active = na > 0 ? sel[active_sel[0]] : (fallback_ready ? fb_dest : NULL);
    int legacy_fallback_active = na == 0 && fallback_ready;
    sbuf_puts(out, "\"active_destination\":");
    if (active) sbuf_append_json_string(out, active); else sbuf_puts(out, "null");
    sbuf_printf(out, ",\"fallback_active\":%s,\"fallback_ready\":%s,\"preferred_destination\":",
                legacy_fallback_active ? "true" : "false", fallback_ready ? "true" : "false");
    sbuf_append_json_string(out, cfg.backup_destination);
    sbuf_puts(out, ",\"selected_destinations\":[");
    for (int i = 0; i < ns; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, sel[i]); }
    sbuf_puts(out, "],\"active_destinations\":[");
    for (int i = 0; i < na; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, sel[active_sel[i]]); }
    sbuf_puts(out, "],\"inactive_destinations\":[");
    for (int i = 0; i < ni; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, sel[inactive_sel[i]]); }
    sbuf_puts(out, "],\"fallback_destination\":");
    sbuf_append_json_string(out, cfg.fallback_destination);
    sbuf_printf(out, ",\"fallback_enabled\":%s,\"backups_by_destination\":{", cfg.fallback_enabled ? "true" : "false");
    const char *all_dest[4] = {"m2", "usb", "internal", "local"};
    int dcnt[4] = {0,0,0,0};
    long long dbytes[4] = {0,0,0,0};
    pthread_mutex_lock(&g_meta_lock);
    for (int i = 0; i < g_nbackups; i++) {
        int seen[4] = {0,0,0,0};
        int primary = dest_index(g_backups[i].destination);
        if (primary >= 0) seen[primary] = 1;
        for (int d = 0; d < 4; d++) if (mirror_path_on_destination(&g_backups[i], d)) seen[d] = 1;
        for (int d = 0; d < 4; d++) if (seen[d]) { dcnt[d]++; dbytes[d] += g_backups[i].size_bytes; }
    }
    pthread_mutex_unlock(&g_meta_lock);
    for (int d = 0; d < 4; d++) {
        if (d) sbuf_putc(out, ',');
        sbuf_printf(out, "\"%s\":{\"count\":%d,\"bytes\":%lld}", all_dest[d], dcnt[d], dbytes[d]);
    }
    sbuf_puts(out, "},\"all_volumes\":[");
    for (int i = 0; i < nv; i++) {
        if (i) sbuf_putc(out, ',');
        sbuf_puts(out, "{\"path\":");
        sbuf_append_json_string(out, vols[i].path);
        sbuf_puts(out, ",\"kind\":");
        sbuf_append_json_string(out, vols[i].kind);
        sbuf_printf(out, ",\"fs_type\":\"%s\",\"total_bytes\":%lld,\"free_bytes\":%lld,\"writable\":%s,\"is_placeholder\":%s}",
                    strcmp(vols[i].kind, "internal") == 0 ? "nullfs" : (strcmp(vols[i].kind, "usb") == 0 ? "exfat" : "bfs"),
                    vols[i].total_bytes, vols[i].free_bytes, vols[i].writable ? "true" : "false", vols[i].is_placeholder ? "true" : "false");
    }
    sbuf_puts(out, "],\"console_error\":null}");
    return 0;
}

/* Activity JSON parsed for play time lookup (returns total_seconds or 0). */
static long long play_seconds_of(const char *title_id, const char *save_title_id, long long *launches) {
    sbuf act;
    sbuf_init(&act);
    sg_activity_json(&act);
    long long total = 0;
    if (act.data) {
        char perr[64];
        jval *doc = sg_json_parse(act.data, perr, sizeof perr);
        const jval *titles = doc ? sg_jget(doc, "titles") : NULL;
        for (size_t i = 0; i < sg_jlen(titles); i++) {
            const jval *t = sg_jat(titles, i);
            const char *tid = sg_jstr(sg_jget(t, "title_id"));
            /* Shared save IDs do not prove that this particular release ran. */
            if (tid && strcmp(tid, title_id) == 0)
                *launches = sg_jint(sg_jget(t, "launches"), 0);
            if (tid && (strcmp(tid, title_id) == 0 || (save_title_id && strcmp(tid, save_title_id) == 0))) {
                total += sg_jint(sg_jget(t, "total_seconds"), 0);
            }
        }
        sg_json_free(doc);
    }
    sbuf_free(&act);
    return total;
}

static int cmp_game_save(const sg_save *s, const char *save_title) {
    return strcmp(s->title_id, save_title) == 0;
}

int sg_engine_games_json(sbuf *out) {
    sg_config cfg;
    sg_config_copy(&cfg);
    sg_game_entry *games = NULL;
    int ng = 0;
    sg_save *saves = NULL;
    int ns = 0;
    build_games(&games, &ng, &saves, &ns);

    /* snapshot backups */
    pthread_mutex_lock(&g_meta_lock);
    int nb = g_nbackups;
    sg_meta *bsnap = nb > 0 ? (sg_meta *)malloc(sizeof(sg_meta) * (size_t)nb) : NULL;
    if (bsnap) memcpy(bsnap, g_backups, sizeof(sg_meta) * (size_t)nb);
    pthread_mutex_unlock(&g_meta_lock);
    if (!bsnap) nb = 0;

    char current[16];
    sg_activity_current(current);

    sbuf_puts(out, "{\"games\":[");
    for (int gi = 0; gi < ng; gi++) {
        sg_game_entry *g = &games[gi];
        if (gi) sbuf_putc(out, ',');
        long long total_size = 0;
        int users_n = 0;
        int backup_count = 0;
        char last_at[32] = "";
        char last_id[32] = "";
        /* count distinct users and sizes */
        for (int si = 0; si < ns; si++) {
            if (!cmp_game_save(&saves[si], g->save_title_id)) continue;
            total_size += saves[si].size;
            int seen = 0;
            for (int sj = 0; sj < si; sj++)
                if (cmp_game_save(&saves[sj], g->save_title_id) && saves[sj].uid == saves[si].uid) seen = 1;
            if (!seen) users_n++;
        }
        for (int bi = 0; bi < nb; bi++) {
            if (strcmp(bsnap[bi].title_id, g->title_id) != 0) continue;
            backup_count++;
            if (bsnap[bi].created_at[0] && strcmp(bsnap[bi].created_at, last_at) > 0) {
                snprintf(last_at, sizeof last_at, "%s", bsnap[bi].created_at);
                snprintf(last_id, sizeof last_id, "%s", bsnap[bi].backup_id);
            }
        }
        int running = current[0] && (strcmp(current, g->title_id) == 0 || strcmp(current, g->save_title_id) == 0);
        int excluded = excluded_title(&cfg, g->title_id) || excluded_title(&cfg, g->save_title_id);
        char iconurl[96];
        icon_url_for(g->title_id, iconurl, sizeof iconurl);
        char iconp[256];
        int icon_avail = sg_icon_path(g->title_id, iconp) == 0 ||
                         sg_icon_embedded(g->title_id, NULL, NULL) != 0 ||
                         sg_gamedb_has_cover(g->title_id) || sg_gamedb_available();

        sbuf_puts(out, "{\"title_id\":");
        sbuf_append_json_string(out, g->title_id);
        sbuf_puts(out, ",\"name\":");
        sbuf_append_json_string(out, g->name);
        sbuf_puts(out, ",\"platform\":");
        sbuf_append_json_string(out, g->platform);
        sbuf_puts(out, ",\"origin\":");
        sbuf_append_json_string(out, g->origin);
        sbuf_printf(out, ",\"installed\":%s,\"is_game\":%s,\"concept_id\":", g->installed ? "true" : "false",
                    g->is_game ? "true" : "false");
        sbuf_append_json_string(out, g->concept_id);
        sbuf_puts(out, ",\"image_backed\":false,\"system\":false,\"save_title_id\":");
        sbuf_append_json_string(out, g->save_title_id);
        sbuf_printf(out, ",\"excluded\":%s,\"running\":%s,\"icon_url\":", excluded ? "true" : "false", running ? "true" : "false");
        sbuf_append_json_string(out, iconurl);
        sbuf_printf(out, ",\"icon_available\":%s,\"has_save\":%s,\"user_count\":%d,\"save_size_bytes\":%lld,\"users\":[",
                    icon_avail ? "true" : "false", users_n > 0 ? "true" : "false", users_n, total_size);
        int u_emitted = 0;
        for (int si = 0; si < ns; si++) {
            if (!cmp_game_save(&saves[si], g->save_title_id)) continue;
            int seen = 0;
            for (int sj = 0; sj < si; sj++)
                if (cmp_game_save(&saves[sj], g->save_title_id) && saves[sj].uid == saves[si].uid) seen = 1;
            if (seen) continue;
            sg_save *s = &saves[si];
            /* newest backup for this user */
            int ucount = 0;
            const sg_meta *ulast = NULL;
            for (int bi = 0; bi < nb; bi++) {
                if (strcmp(bsnap[bi].title_id, g->title_id) != 0 || strcmp(bsnap[bi].user_id, s->user_key) != 0) continue;
                ucount++;
                if (!ulast || cmp_meta_desc(&bsnap[bi], ulast) > 0) ulast = &bsnap[bi];
            }
            if (u_emitted++) sbuf_putc(out, ',');
            sbuf_puts(out, "{\"user_id\":");
            sbuf_append_json_string(out, s->user_key);
            char uname[64];
            if (sg_profile_name(s->uid, uname, sizeof uname)) {
                sbuf_puts(out, ",\"user_name\":");
                sbuf_append_json_string(out, uname);
            } else sbuf_puts(out, ",\"user_name\":null");
            sbuf_printf(out, ",\"ps5_user_id\":%u,\"save_path\":", s->uid);
            sbuf_append_json_string(out, s->path);
            sbuf_printf(out, ",\"save_size_bytes\":%lld,\"save_mtime\":%lld,\"platform\":", s->size, s->mtime);
            sbuf_append_json_string(out, s->platform);
            sbuf_puts(out, ",\"last_backup_id\":");
            if (ulast) sbuf_append_json_string(out, ulast->backup_id); else sbuf_puts(out, "null");
            sbuf_puts(out, ",\"last_backup_at\":");
            if (ulast) sbuf_append_json_string(out, ulast->created_at); else sbuf_puts(out, "null");
            sbuf_puts(out, ",\"last_backup_integrity\":");
            if (ulast) {
                if (!backup_payload_exists(ulast->backup_id)) sbuf_append_json_string(out, "missing");
                else sbuf_append_json_string(out, ulast->integrity_status);
            } else sbuf_puts(out, "null");
            sbuf_printf(out, ",\"backup_count\":%d}", ucount);
        }
        sbuf_puts(out, "],\"last_backup_at\":");
        if (last_at[0]) sbuf_append_json_string(out, last_at); else sbuf_puts(out, "null");
        sbuf_puts(out, ",\"last_backup_id\":");
        if (last_id[0]) sbuf_append_json_string(out, last_id); else sbuf_puts(out, "null");
        long long launches = 0;
        long long seconds = play_seconds_of(g->title_id, g->save_title_id, &launches);
        sbuf_printf(out, ",\"backup_count\":%d,\"total_play_seconds\":%lld,\"launches\":%lld",
                    backup_count, seconds, launches);
        sg_gamedb_append_game_fields(out, g->title_id);
        sbuf_putc(out, '}');
    }
    sbuf_puts(out, "],\"current_title_id\":");
    if (current[0]) sbuf_append_json_string(out, current); else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"users\":[");
    /* aggregate users across all saves */
    int uem = 0;
    for (int si = 0; si < ns; si++) {
        int seen = 0;
        for (int sj = 0; sj < si; sj++)
            if (saves[sj].uid == saves[si].uid) seen = 1;
        if (seen) continue;
        int gc = 0;
        for (int k = 0; k < ng; k++) {
            int has = 0;
            for (int sj = 0; sj < ns; sj++)
                if (saves[sj].uid == saves[si].uid && cmp_game_save(&saves[sj], games[k].save_title_id)) has = 1;
            if (has) gc++;
        }
        if (uem++) sbuf_putc(out, ',');
        sbuf_puts(out, "{\"user_id\":");
        sbuf_append_json_string(out, saves[si].user_key);
        char uname[64];
        if (sg_profile_name(saves[si].uid, uname, sizeof uname)) {
            sbuf_puts(out, ",\"user_name\":");
            sbuf_append_json_string(out, uname);
        } else sbuf_puts(out, ",\"user_name\":null");
        sbuf_printf(out, ",\"ps5_user_id\":%u,\"game_count\":%d}", saves[si].uid, gc);
    }
    char upd[32];
    sg_iso_time(sg_now_ts(), upd);
    sbuf_puts(out, "],\"updated_at\":");
    sbuf_append_json_string(out, upd);
    sbuf_putc(out, '}');

    free(bsnap);
    sg_free_saves(saves);
    free(games);
    return 0;
}

static int qsort_meta_desc(const void *a, const void *b) {
    return -cmp_meta_desc((const sg_meta *)a, (const sg_meta *)b);
}

int sg_engine_backups_json(const char *title_id, const char *user_id, const char *integrity,
                           int protected_filter, const char *destination, const char *backup_type,
                           int limit, int offset, sbuf *out) {
    if (limit < 1) limit = 1;
    if (limit > 1000) limit = 1000;
    if (offset < 0) offset = 0;
    pthread_mutex_lock(&g_meta_lock);
    sg_meta *arr = g_nbackups > 0 ? (sg_meta *)malloc(sizeof(sg_meta) * (size_t)g_nbackups) : NULL;
    if (g_nbackups && !arr) {
        pthread_mutex_unlock(&g_meta_lock);
        return -1;
    }
    int n = 0;
    if (arr) {
        for (int i = 0; i < g_nbackups; i++) {
            sg_meta *m = &g_backups[i];
            if (title_id && title_id[0] && strcmp(m->title_id, title_id) != 0 &&
                strcmp(m->save_title_id, title_id) != 0) continue;
            if (user_id && user_id[0] && strcmp(m->user_id, user_id) != 0) continue;
            if (destination && destination[0] && strcmp(m->destination, destination) != 0) continue;
            if (backup_type && backup_type[0] && strcmp(m->backup_type, backup_type) != 0) continue;
            if (protected_filter >= 0 && (m->protected_ ? 1 : 0) != protected_filter) continue;
            if (integrity && integrity[0]) {
                int exists = backup_payload_exists(m->backup_id);
                const char *eff = exists ? m->integrity_status : "missing";
                if (strcmp(eff, integrity) != 0) continue;
            }
            arr[n++] = *m;
        }
    }
    pthread_mutex_unlock(&g_meta_lock);
    if (n > 1) qsort(arr, (size_t)n, sizeof(sg_meta), qsort_meta_desc);
    int total = n;
    sbuf_puts(out, "{\"backups\":[");
    int emitted = 0;
    for (int i = offset; i < n && emitted < limit; i++) {
        if (emitted) sbuf_putc(out, ',');
        meta_api_json(out, &arr[i]);
        emitted++;
    }
    sbuf_printf(out, "],\"total\":%d,\"offset\":%d,\"limit\":%d}", total, offset, limit);
    free(arr);
    return out->failed ? -1 : 0;
}

int sg_engine_progress_json(const char *operation_id, int limit, sbuf *out, sg_err *err) {
    if (limit < 1) limit = 1;
    if (limit > 100) limit = 100;
    if (operation_id && operation_id[0]) {
        pthread_mutex_lock(&g_jobs_lock);
        int found = -1;
        for (int i = 0; i < MAX_JOBS; i++) {
            if (!g_jobs[i].used) continue;
            char id[24];
            job_id_of(&g_jobs[i], id);
            if (strcmp(id, operation_id) == 0) { found = i; break; }
        }
        if (found < 0) {
            pthread_mutex_unlock(&g_jobs_lock);
            char det[128];
            snprintf(det, sizeof det, "{\"operation_id\":\"%s\"}", operation_id);
            sg_err_set(err, "E014", "operation_not_found", "Operation not found", det);
            return -1;
        }
        sbuf_puts(out, "{\"operation\":");
        job_json_locked(out, &g_jobs[found]);
        sbuf_puts(out, ",\"operations\":[");
        job_json_locked(out, &g_jobs[found]);
        sbuf_puts(out, "],\"active_operation_id\":");
        if (g_active_slot >= 0 && g_jobs[g_active_slot].used && op_is_active(g_jobs[g_active_slot].state)) {
            char aid[24];
            job_id_of(&g_jobs[g_active_slot], aid);
            sbuf_append_json_string(out, aid);
        } else sbuf_puts(out, "null");
        sbuf_putc(out, '}');
        pthread_mutex_unlock(&g_jobs_lock);
        return 0;
    }
    pthread_mutex_lock(&g_jobs_lock);
    int order[MAX_JOBS], oc = 0;
    for (int i = 0; i < MAX_JOBS; i++)
        if (g_jobs[i].used) order[oc++] = i;
    /* sort by seq descending (insertion) */
    for (int i = 1; i < oc; i++) {
        int key = order[i], j = i - 1;
        while (j >= 0 && g_jobs[order[j]].seq < g_jobs[key].seq) {
            order[j + 1] = order[j];
            j--;
        }
        order[j + 1] = key;
    }
    sbuf_puts(out, "{\"operation\":");
    if (g_active_slot >= 0 && g_jobs[g_active_slot].used && op_is_active(g_jobs[g_active_slot].state))
        job_json_locked(out, &g_jobs[g_active_slot]);
    else
        sbuf_puts(out, "null");
    sbuf_puts(out, ",\"operations\":[");
    for (int i = 0; i < oc && i < limit; i++) {
        if (i) sbuf_putc(out, ',');
        job_json_locked(out, &g_jobs[order[i]]);
    }
    sbuf_puts(out, "],\"active_operation_id\":");
    if (g_active_slot >= 0 && g_jobs[g_active_slot].used && op_is_active(g_jobs[g_active_slot].state)) {
        char aid[24];
        job_id_of(&g_jobs[g_active_slot], aid);
        sbuf_append_json_string(out, aid);
    } else sbuf_puts(out, "null");
    sbuf_putc(out, '}');
    pthread_mutex_unlock(&g_jobs_lock);
    return 0;
}

int sg_engine_set_paused(int paused, sbuf *out) {
    pthread_mutex_lock(&g_state_lock);
    int changed = (g_paused != (paused ? 1 : 0));
    g_paused = paused ? 1 : 0;
    state_save_locked();
    pthread_mutex_unlock(&g_state_lock);
    if (paused) sg_log_add("info", "service_paused", "Automatic backups paused", NULL);
    else sg_log_add("info", "service_resumed", "Automatic backups resumed", NULL);
    sbuf_printf(out, "{\"paused\":%s,\"changed\":%s}", paused ? "true" : "false", changed ? "true" : "false");
    return 0;
}

/* ------------------------------------------------------------------ */
/* session state (for get_status.automation.current_session)           */
/* ------------------------------------------------------------------ */

static pthread_mutex_t g_session_lock = PTHREAD_MUTEX_INITIALIZER;
static int g_session_active;
static char g_session_title[16];
static long long g_session_started_ts;

static int current_session_json(sbuf *out) {
    pthread_mutex_lock(&g_session_lock);
    if (!g_session_active) {
        pthread_mutex_unlock(&g_session_lock);
        sbuf_puts(out, "null");
        return 0;
    }
    char name[256];
    game_name_for(g_session_title, name, sizeof name);
    char started[32];
    sg_iso_time(g_session_started_ts, started);
    long long elapsed = sg_now_ts() - g_session_started_ts;
    if (elapsed < 0) elapsed = 0;
    sbuf_puts(out, "{\"title_id\":");
    sbuf_append_json_string(out, g_session_title);
    sbuf_puts(out, ",\"game_name\":");
    sbuf_append_json_string(out, name);
    sbuf_puts(out, ",\"started_at\":");
    sbuf_append_json_string(out, started);
    sbuf_printf(out, ",\"elapsed_seconds\":%lld,\"console_lost\":false}", elapsed);
    pthread_mutex_unlock(&g_session_lock);
    return 0;
}

/* ------------------------------------------------------------------ */
/* progress context for per-user backup phases                         */
/* ------------------------------------------------------------------ */

typedef struct {
    int slot;
    double base;
    double span;
    int index;
    int nusers;
} prog_ctx;

static void pc_emit_user(const prog_ctx *pc, double userfrac, const char *stage, const char *key) {
    double n = pc->nusers > 0 ? (double)pc->nusers : 1.0;
    double overall = pc->base + ((pc->index + userfrac) / n) * pc->span;
    if (overall > 100.0) overall = 100.0;
    pthread_mutex_lock(&g_jobs_lock);
    long long total = 0;
    if (g_jobs[pc->slot].used) total = g_jobs[pc->slot].total;
    pthread_mutex_unlock(&g_jobs_lock);
    long long processed = total > 0 ? (long long)(total * overall / 100.0) : 0;
    job_set_progress(pc->slot, overall, processed, total, stage, key);
}

/* ------------------------------------------------------------------ */
/* hashing / crc helpers                                               */
/* ------------------------------------------------------------------ */

static int crc32_file_hex(const char *path, char out[9], long long *size_out) {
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
    snprintf(out, 9, "%08x", (unsigned)(crc & 0xffffffffu));
    if (size_out) *size_out = total;
    return 0;
}

static void errno_to_sg(sg_err *err, int e, const char *what) {
    char msg[300], det[160];
    snprintf(det, sizeof det, "{\"error\":\"%s\"}", what ? what : "io_error");
    if (e == ENOSPC) {
        sg_err_set(err, "E002", "insufficient_space", "Insufficient storage space", det);
    } else if (e == ENOENT || e == ENODEV || e == ENXIO || e == EROFS) {
        snprintf(msg, sizeof msg, "Drive removed");
        sg_err_set(err, "E009", "medium_removed", msg, det);
    } else {
        snprintf(msg, sizeof msg, "Internal error (%s: %s)", what ? what : "io", strerror(e));
        sg_err_set(err, "E099", "internal_error", msg, det);
    }
}

/* ------------------------------------------------------------------ */
/* mirroring                                                           */
/* ------------------------------------------------------------------ */

static int find_volume_by_mount(const char *mount, sg_volume *out) {
    sg_volume vols[24];
    int n = sg_scan_volumes(vols, 24);
    for (int i = 0; i < n; i++) {
        if (strcmp(vols[i].path, mount) == 0) {
            if (out) *out = vols[i];
            return 1;
        }
    }
    return 0;
}

static void meta_add_mirror(sg_meta *meta, const char *dest, const char *mount, const char *path,
                             const char *jpath, const char *crc, int verified, const char *fallback_from) {
    if (!meta->has_mirror) {
        meta->has_mirror = 1;
        snprintf(meta->mirror_destination, sizeof meta->mirror_destination, "%s", dest);
        snprintf(meta->mirror_mount, sizeof meta->mirror_mount, "%s", mount);
        snprintf(meta->mirror_path, sizeof meta->mirror_path, "%s", path);
        snprintf(meta->mirror_metadata_path, sizeof meta->mirror_metadata_path, "%s", jpath);
        snprintf(meta->mirror_crc32, sizeof meta->mirror_crc32, "%s", crc);
        meta->mirror_verified = verified;
        snprintf(meta->mirror_fallback_from, sizeof meta->mirror_fallback_from, "%s", fallback_from ? fallback_from : "");
    } else if (meta->extra_mirror_count < 4) {
        int k = meta->extra_mirror_count++;
        snprintf(meta->extra_mirrors[k].destination, sizeof meta->extra_mirrors[k].destination, "%s", dest);
        snprintf(meta->extra_mirrors[k].mount, sizeof meta->extra_mirrors[k].mount, "%s", mount);
        snprintf(meta->extra_mirrors[k].path, sizeof meta->extra_mirrors[k].path, "%s", path);
        snprintf(meta->extra_mirrors[k].metadata_path, sizeof meta->extra_mirrors[k].metadata_path, "%s", jpath);
        snprintf(meta->extra_mirrors[k].crc32, sizeof meta->extra_mirrors[k].crc32, "%s", crc);
        meta->extra_mirrors[k].verified = verified;
        snprintf(meta->extra_mirrors[k].fallback_from, sizeof meta->extra_mirrors[k].fallback_from, "%s", fallback_from ? fallback_from : "");
    }
}

static void meta_add_mirror_error(sg_meta *meta, const char *dest, const char *code) {
    if (meta->mirror_error_count >= 4) return;
    int k = meta->mirror_error_count++;
    snprintf(meta->mirror_error_destination[k], sizeof meta->mirror_error_destination[k], "%s", dest && dest[0] ? dest : "unknown");
    snprintf(meta->mirror_error_code[k], sizeof meta->mirror_error_code[k], "%s", code && code[0] ? code : "E099");
}

static void meta_unlink_mirrors(const sg_meta *meta) {
    if (meta->has_mirror) {
        if (meta->mirror_path[0]) unlink(meta->mirror_path);
        if (meta->mirror_metadata_path[0]) unlink(meta->mirror_metadata_path);
    }
    for (int i = 0; i < meta->extra_mirror_count; i++) {
        if (meta->extra_mirrors[i].path[0]) unlink(meta->extra_mirrors[i].path);
        if (meta->extra_mirrors[i].metadata_path[0]) unlink(meta->extra_mirrors[i].metadata_path);
    }
}

/* Copy payload to the chosen console volume and verify it.
 * PC uses fractions 0.68..0.95 of the user's progress. */
static int mirror_to_volume(const char *payload_path, const sg_game_entry *game, const char *user_key,
                            const char *backup_id, const sg_config *cfg, const char *local_crc,
                            const sg_volume *vol, const char *dest_id, const prog_ctx *pc,
                            sg_meta *meta, sg_err *err, const char *fallback_from) {
    long long size = file_size_ll(payload_path);
    struct statvfs vfs;
    long long freeb = 0;
    if (statvfs(vol->path, &vfs) == 0) freeb = vfs_free_bytes(&vfs);
    if (freeb > 0 && size > freeb) {
        char det[200];
        snprintf(det, sizeof det, "{\"destination\":\"%s\",\"mount\":\"%s\",\"required_bytes\":%lld,\"free_bytes\":%lld}",
                 dest_id, vol->path, size, freeb);
        sg_err_set(err, "E002", "insufficient_space", "Insufficient storage space", det);
        return -1;
    }
    char folder[512], zippath[700], jsonpath[700];
    snprintf(folder, sizeof folder, "%s/PS5SaveGuard/%s/%s", vol->path, game->title_id, user_key);
    snprintf(zippath, sizeof zippath, "%s/%s.zip", folder, backup_id);
    snprintf(jsonpath, sizeof jsonpath, "%s/%s.json", folder, backup_id);
    pc_emit_user(pc, 0.70, "mirror_uploading", "mirror_uploading");
    if (sg_mkdir_p(folder, 0777) != 0) {
        errno_to_sg(err, errno, "mkdir_mirror");
        return -1;
    }
    pc_emit_user(pc, 0.74, "mirror_uploading", "mirror_uploading");
    long long copied = 0;
    if (sg_copy_file(payload_path, zippath, 0644, &copied) != 0) {
        int e = errno;
        unlink(zippath);
        errno_to_sg(err, e, "mirror_copy");
        return -1;
    }
    pc_emit_user(pc, 0.92, "mirror_verifying", "mirror_verifying");
    int verified = 0;
    if (cfg->verify_integrity) {
        char rcrc[9] = "";
        if (crc32_file_hex(zippath, rcrc, NULL) != 0 || strcasecmp(rcrc, local_crc) != 0) {
            unlink(zippath);
            char det[256];
            snprintf(det, sizeof det,
                     "{\"backup_id\":\"%s\",\"reason\":\"mirror_checksum_mismatch\",\"local_crc32\":\"%s\",\"remote_crc32\":\"%s\"}",
                     backup_id, local_crc, rcrc);
            sg_err_set(err, "E005", "mirror_checksum_mismatch", "Integrity check failed", det);
            return -1;
        }
        verified = 1;
    }
    meta_add_mirror(meta, dest_id, vol->path, zippath, jsonpath, local_crc, verified, fallback_from);
    pc_emit_user(pc, 0.96, "mirror_done", "mirror_done");
    return 0;
}

static int err_fallback_eligible(const sg_err *e) {
    return strcmp(e->code, "E001") == 0 || strcmp(e->code, "E002") == 0 || strcmp(e->code, "E009") == 0;
}

/* Mirror the payload to every configured destination with optional fallback.
 * Returns 0 when every intended target succeeded, 1 when the local backup exists but
 * at least one target failed (partial), and never removes the local backup. */
static int mirror_with_fallback(const char *payload_path, const sg_game_entry *game, const char *user_key,
                                const char *backup_id, const sg_config *cfg, const char *local_crc,
                                const char *dest_id0, const char *mount0, const char *fallback_from0,
                                const prog_ctx *pc, char final_dest[16], sg_meta *meta, sg_err *err) {
    (void)dest_id0; (void)mount0; (void)fallback_from0;
    meta->has_mirror = 0;
    meta->extra_mirror_count = 0;
    meta->mirror_error_count = 0;
    snprintf(final_dest, 16, "%s", "local");
    const char *targets[8];
    int nt = 0, fb_selected = 0;
    if (cfg->backup_destinations_count > 0) {
        for (int i = 0; i < cfg->backup_destinations_count && nt < 8; i++) {
            const char *t = cfg->backup_destinations[i];
            if (strcmp(t, "local") == 0) continue;
            targets[nt++] = t;
        }
    } else if (strcmp(cfg->backup_destination, "local") != 0) {
        targets[nt++] = cfg->backup_destination;
    }
    for (int i = 0; i < nt; i++) if (strcmp(targets[i], cfg->fallback_destination) == 0) fb_selected = 1;
    if (nt == 0) {
        pc_emit_user(pc, 0.96, "mirror_skipped", "local_only");
        return 0;
    }
    sg_volume vols[24];
    int nv = sg_scan_volumes(vols, 24);
    int copies = 0, failures = 0, fb_tried = 0;
    sg_err first_err, last_err;
    sg_err_clear(&first_err); sg_err_clear(&last_err);
    double nusers = pc->nusers > 0 ? (double)pc->nusers : 1.0;
    for (int i = 0; i < nt; i++) {
        const char *target = targets[i];
        /* Map the single-target mirror progress (0.70..0.96 of this user phase)
         * into a non-overlapping slice for each intended destination. */
        double f0 = 0.70 + 0.26 * ((double)i / (double)nt);
        double f1 = 0.70 + 0.26 * ((double)(i + 1) / (double)nt);
        double start = pc->base + ((pc->index + f0) / nusers) * pc->span;
        double end = pc->base + ((pc->index + f1) / nusers) * pc->span;
        prog_ctx mpc = *pc;
        mpc.nusers = 1;
        mpc.index = 0;
        mpc.span = (end - start) / 0.26;
        mpc.base = start - 0.70 * mpc.span;
        sg_err e;
        sg_err_clear(&e);
        sg_volume vol;
        int ok = 0;
        if (pick_volume(vols, nv, target, &vol)) {
            if (mirror_to_volume(payload_path, game, user_key, backup_id, cfg, local_crc, &vol, target, &mpc, meta, &e, NULL) == 0) {
                ok = 1;
                if (copies == 0) snprintf(final_dest, 16, "%s", target);
                copies++;
            }
        } else {
            sg_err_set(&e, "E001", "destination_unavailable", "Storage destination unavailable", NULL);
        }
        const char *fb = cfg->fallback_destination;
        if (!ok && cfg->fallback_enabled && strcmp(fb, "none") != 0 && strcmp(fb, "local") != 0 &&
            strcmp(fb, target) != 0 && !fb_selected && !fb_tried && err_fallback_eligible(&e)) {
            sg_volume fbvol;
            if (pick_volume(vols, nv, fb, &fbvol)) {
                fb_tried = 1;
                sg_err second;
                sg_err_clear(&second);
                char det[240];
                snprintf(det, sizeof det, "{\"failed_destination\":\"%s\",\"fallback_destination\":\"%s\",\"error_code\":\"%s\"}",
                         target, fb, e.code);
                sg_log_add("warning", "destination_fallback", "Destination failed, using fallback", det);
                pc_emit_user(&mpc, 0.70, "mirror_fallback", "destination_fallback");
                if (mirror_to_volume(payload_path, game, user_key, backup_id, cfg, local_crc, &fbvol, fb, &mpc, meta, &second, target) == 0) {
                    /* The fallback copy is kept and marked separately. The intended target still
                     * failed and is reported in failed_targets; partial stays true until every
                     * requested target has a verified copy. */
                    if (copies == 0) snprintf(final_dest, 16, "%s", fb);
                    copies++;
                    snprintf(det, sizeof det, "{\"failed_destination\":\"%s\",\"fallback_destination\":\"%s\",\"error_code\":\"%s\",\"fallback_ok\":true}", target, fb, e.code);
                    sg_log_add("info", "destination_fallback_ok", "Fallback copy created for failed destination", det);
                } else {
                    char sdet[240];
                    snprintf(sdet, sizeof sdet, "{\"failed_destination\":\"%s\",\"fallback_destination\":\"%s\",\"error_code\":\"%s\"}", target, fb, second.code);
                    sg_log_add("warning", "destination_fallback_failed", "Fallback copy failed too", sdet);
                }
            }
        }
        if (!ok) {
            failures++;
            if (!first_err.code[0]) first_err = e;
            last_err = e;
            meta_add_mirror_error(meta, target, e.code);
            char det[240], msg[240];
            snprintf(det, sizeof det, "{\"destination\":\"%s\",\"error_code\":\"%s\"}", target, e.code);
            snprintf(msg, sizeof msg, "Could not copy backup %s to %s", backup_id, target);
            sg_log_add("warning", "backup_target_failed", msg, det);
        }
    }
    if (copies == 0 && failures > 0) {
        *err = last_err.code[0] ? last_err : first_err;
        return -1;
    }
    return failures > 0 ? 1 : 0;
}

/* ------------------------------------------------------------------ */
/* retention                                                           */
/* ------------------------------------------------------------------ */

static void period_keys(const char *created_at, char week[16], char month[16]) {
    time_t t = (time_t)sg_parse_iso(created_at);
    struct tm tmv;
    if (gmtime_r(&t, &tmv) == NULL) {
        snprintf(week, 16, "?");
        snprintf(month, 16, "?");
        return;
    }
    strftime(week, 16, "%G-W%V", &tmv);
    strftime(month, 16, "%Y-%m", &tmv);
}

static int meta_is_complete_backup(const sg_meta *m) {
    if (m->mirror_error_count || (m->has_mirror && !m->mirror_verified)) return 0;
    for (int i = 0; i < m->extra_mirror_count; i++)
        if (!m->extra_mirrors[i].verified) return 0;
    return backup_payload_exists(m->backup_id);
}

static int meta_is_newest_in_period_locked(const sg_meta *cand, int use_week) {
    char cw[16], cm[16];
    period_keys(cand->created_at, cw, cm);
    for (int j = 0; j < g_nbackups; j++) {
        sg_meta *o = &g_backups[j];
        if (o == cand) continue;
        if (strcmp(o->title_id, cand->title_id) != 0 || strcmp(o->user_id, cand->user_id) != 0) continue;
        if (strcmp(o->integrity_status, "verified") != 0 || !meta_is_complete_backup(o)) continue;
        char ow[16], om[16];
        period_keys(o->created_at, ow, om);
        int same = use_week ? (strcmp(ow, cw) == 0) : (strcmp(om, cm) == 0);
        if (same && cmp_meta_desc(o, cand) > 0) return 0;
    }
    return 1;
}

/* A partial backup (failed intended target, even with a fallback copy) is never used as
 * a replacement for the newest complete version and never consumed as retention quota. */
static void prune_group(const char *title_id, const char *user_id, const sg_config *cfg) {
    pthread_mutex_lock(&g_meta_lock);
    int *idx = g_nbackups > 0 ? (int *)malloc(sizeof(int) * (size_t)g_nbackups) : NULL;
    if (!idx) {
        pthread_mutex_unlock(&g_meta_lock);
        return;
    }
    int nv = 0;
    for (int i = 0; i < g_nbackups; i++) {
        if (strcmp(g_backups[i].title_id, title_id) == 0 && strcmp(g_backups[i].user_id, user_id) == 0 &&
            strcmp(g_backups[i].integrity_status, "verified") == 0 && meta_is_complete_backup(&g_backups[i]))
            idx[nv++] = i;
    }
    if (nv <= 1) {
        free(idx);
        pthread_mutex_unlock(&g_meta_lock);
        return;
    }
    /* sort group indices by created_at/backup_id descending (insertion) */
    for (int a = 1; a < nv; a++) {
        int key = idx[a], b = a - 1;
        while (b >= 0 && cmp_meta_desc(&g_backups[idx[b]], &g_backups[key]) < 0) {
            idx[b + 1] = idx[b];
            b--;
        }
        idx[b + 1] = key;
    }
    char *keep = (char *)calloc((size_t)nv, 1);
    if (!keep) {
        free(idx);
        pthread_mutex_unlock(&g_meta_lock);
        return;
    }
    keep[0] = 1; /* never remove the newest working backup */
    int maxv = cfg->max_versions < 1 ? 1 : cfg->max_versions;
    for (int k = 0; k < nv && k < maxv; k++) keep[k] = 1;
    int nrem = 0;
    char (*rem_ids)[32] = (char (*)[32])calloc((size_t)nv, 32);
    if (!rem_ids) {
        free(keep);
        free(idx);
        pthread_mutex_unlock(&g_meta_lock);
        return;
    }
    for (int k = 0; k < nv; k++) {
        if (keep[k]) continue;
        sg_meta *m = &g_backups[idx[k]];
        if (m->protected_) continue;
        if (cfg->keep_weekly_backup && meta_is_newest_in_period_locked(m, 1)) continue;
        if (cfg->keep_monthly_backup && meta_is_newest_in_period_locked(m, 0)) continue;
        snprintf(rem_ids[nrem++], 32, "%s", m->backup_id);
    }
    /* delete mirror copies + repository folders */
    int succeeded = 0;
    for (int r = 0; r < nrem; r++) {
        int gi = meta_find_locked(rem_ids[r]);
        if (gi < 0) continue;
        sg_meta *m = &g_backups[gi];
        char dir[600];
        backup_paths(rem_ids[r], dir, sizeof dir, NULL, 0, NULL, 0);
        if (sg_remove_tree(dir) != 0) {
            char det[96];
            snprintf(det, sizeof det, "{\"backup_id\":\"%s\"}", rem_ids[r]);
            sg_log_add("warning", "retention_delete_failed", "Could not remove old backup", det);
            continue;
        }
        if (succeeded != r) memcpy(rem_ids[succeeded], rem_ids[r], sizeof rem_ids[r]);
        succeeded++;
        {
            const char *paths[10]; int pn = 0;
            if (m->has_mirror) { paths[pn++] = m->mirror_path; paths[pn++] = m->mirror_metadata_path; }
            for (int x = 0; x < m->extra_mirror_count; x++) { paths[pn++] = m->extra_mirrors[x].path; paths[pn++] = m->extra_mirrors[x].metadata_path; }
            for (int p = 0; p < pn; p++) {
                const char *path = paths[p];
                if (path[0] && unlink(path) != 0 && errno != ENOENT) {
                    char det[600], msg[700];
                    snprintf(msg, sizeof msg, "Could not remove console copy (%s)", path);
                    snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"path\":\"%s\"}", rem_ids[r], path);
                    sg_log_add("warning", "mirror_delete_failed", msg, det);
                }
            }
        }
    }
    nrem = succeeded;
    /* compact g_backups */
    int outi = 0;
    for (int i = 0; i < g_nbackups; i++) {
        int removed = 0;
        for (int r = 0; r < nrem; r++)
            if (strcmp(g_backups[i].backup_id, rem_ids[r]) == 0) removed = 1;
        if (!removed) {
            if (outi != i) g_backups[outi] = g_backups[i];
            outi++;
        }
    }
    g_nbackups = outi;
    if (nrem > 0) {
        sbuf det;
        sbuf_init(&det);
        sbuf_puts(&det, "{\"title_id\":");
        sbuf_append_json_string(&det, title_id);
        sbuf_puts(&det, ",\"user_id\":");
        sbuf_append_json_string(&det, user_id);
        sbuf_puts(&det, ",\"removed\":[");
        for (int r = 0; r < nrem; r++) {
            if (r) sbuf_putc(&det, ',');
            sbuf_append_json_string(&det, rem_ids[r]);
        }
        sbuf_printf(&det, "],\"kept\":%d}", nv - nrem);
        sg_log_add("info", "retention_pruned", "Old backups removed", det.data);
        sbuf_free(&det);
    }
    free(rem_ids);
    free(keep);
    free(idx);
    pthread_mutex_unlock(&g_meta_lock);
}

/* ------------------------------------------------------------------ */
/* backup of one user                                                  */
/* ------------------------------------------------------------------ */

static int backup_one(int slot, const sg_game_entry *game, const char *user_key, uint32_t uid,
                      const sg_save *save, const sg_config *cfg, const char *backup_type, const char *trigger,
                      int session_minutes, const char *note, const prog_ctx *pc,
                      sg_meta *out_meta, sg_err *err) {
    (void)slot;
    (void)uid;
    pthread_mutex_lock(&g_meta_lock);
    int reserve_rc = backups_reserve_locked(g_nbackups + 1);
    pthread_mutex_unlock(&g_meta_lock);
    if (reserve_rc != 0) {
        sg_err_set(err, "E099", "backup_index_memory", "Not enough memory for backup index", NULL);
        return -1;
    }
    if (sg_activity_is_running(game->title_id) ||
        (strcmp(game->save_title_id, game->title_id) != 0 && sg_activity_is_running(game->save_title_id))) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"game_running\"}", game->title_id);
        sg_err_set(err, "E004", "game_running", "Game still running", det);
        return -1;
    }
    pc_emit_user(pc, 0.02, "checking_destination", "checking_destination");
    char dest_id[16], mount[32], fallback_from[16];
    if (dest_resolve(cfg, dest_id, mount, fallback_from, err) != 0) return -1;

    char backup_id[32];
    pthread_mutex_lock(&g_state_lock);
    snprintf(backup_id, sizeof backup_id, "backup_%06d", g_next_backup_seq++);
    state_save_locked();
    pthread_mutex_unlock(&g_state_lock);

    char staging[600], payload[700], smeta[700];
    snprintf(staging, sizeof staging, SG_BACKUPS_DIR "/.tmp_%s_%d", backup_id, (int)getpid());
    if (sg_mkdir_p(staging, 0700) != 0) {
        errno_to_sg(err, errno, "staging");
        return -1;
    }
    snprintf(payload, sizeof payload, "%s/payload.zip", staging);
    snprintf(smeta, sizeof smeta, "%s/meta.json", staging);

    sg_meta meta;
    memset(&meta, 0, sizeof meta);
    int rc = 0, committed = 0, partial = 0;
    char local_crc[9] = "";
    char comment[256];
    snprintf(comment, sizeof comment,
             "{\"ps5saveguard\":\"save-backup\",\"schema\":1,\"title_id\":\"%s\",\"user\":\"%s\"}",
             game->title_id, user_key);
    long long entries = 0, zbytes = 0, uncomp = 0;
    pc_emit_user(pc, 0.05, "archive_creating", "creating_archive");
    if (sg_zip_create(save->path, game->title_id, payload, comment, &entries, &zbytes, &uncomp) != 0) {
        int e = errno;
        if (e == ENOSPC) errno_to_sg(err, ENOSPC, "archive");
        else if (e == EFBIG) sg_err_set(err, "E099", "zip_too_large", "Save too large for archive format", NULL);
        else errno_to_sg(err, e, "archive");
        rc = -1;
        goto cleanup;
    }
    (void)zbytes;
    pc_emit_user(pc, 0.58, "archive_copying", "copying_archive");
    pc_emit_user(pc, 0.62, "verifying_local", "verifying_local");
    if (cfg->verify_integrity) {
        if (sg_zip_test(payload) != 0) {
            sg_err_set(err, "E005", "archive_corrupt", "New backup is damaged", NULL);
            rc = -1;
            goto cleanup;
        }
    }
    char checksum[65];
    if (sg_sha256_file(payload, checksum) != 0) {
        errno_to_sg(err, errno, "sha256");
        rc = -1;
        goto cleanup;
    }
    if (crc32_file_hex(payload, local_crc, NULL) != 0) {
        errno_to_sg(err, errno, "crc32");
        rc = -1;
        goto cleanup;
    }
    pc_emit_user(pc, 0.66, "verifying_local", "verifying_local");

    char icon_name[32] = "";
    char icon_src[512];
    if (sg_icon_path(game->title_id, icon_src) == 0) {
        char icon_dst[700];
        snprintf(icon_dst, sizeof icon_dst, "%s/icon0.png", staging);
        if (sg_copy_file(icon_src, icon_dst, 0644, NULL) == 0) snprintf(icon_name, sizeof icon_name, "icon0.png");
    }

    snprintf(meta.backup_id, sizeof meta.backup_id, "%s", backup_id);
    meta.schema_version = 1;
    snprintf(meta.title_id, sizeof meta.title_id, "%s", game->title_id);
    snprintf(meta.save_title_id, sizeof meta.save_title_id, "%s", game->save_title_id);
    snprintf(meta.game_name, sizeof meta.game_name, "%s", game->name);
    snprintf(meta.platform, sizeof meta.platform, "%s", game->platform[0] ? game->platform : "PS5");
    snprintf(meta.user_id, sizeof meta.user_id, "%s", user_key);
    snprintf(meta.game_version, sizeof meta.game_version, "%s", game->game_version[0] ? game->game_version : "unknown");
    sg_iso_time(sg_now_ts(), meta.created_at);
    meta.session_minutes = session_minutes;
    meta.size_bytes = file_size_ll(payload);
    snprintf(meta.backup_type, sizeof meta.backup_type, "%s", backup_type);
    meta.protected_ = 0;
    meta.compressed = 1;
    snprintf(meta.integrity_status, sizeof meta.integrity_status, "%s", cfg->verify_integrity ? "verified" : "unverified");
    snprintf(meta.checksum, sizeof meta.checksum, "%s", checksum);
    snprintf(meta.icon, sizeof meta.icon, "%s", icon_name);
    meta.size_uncompressed_bytes = uncomp;
    meta.archive_entries = entries;
    sg_fingerprint(save, meta.source_fingerprint);
    snprintf(meta.trigger, sizeof meta.trigger, "%s", trigger);
    if (note && note[0]) snprintf(meta.note, sizeof meta.note, "%s", note);
    if (cfg->verify_integrity) sg_iso_time(sg_now_ts(), meta.last_verified_at);
    snprintf(meta.created_by, sizeof meta.created_by, "PS5 SaveGuard Agent " SG_VERSION);

    /* mirror + fallback */
    char final_dest[16] = "";
    {
        int mrc = mirror_with_fallback(payload, game, user_key, backup_id, cfg, local_crc, dest_id, mount, fallback_from,
                                       pc, final_dest, &meta, err);
        if (mrc < 0) { rc = -1; goto cleanup; }
        partial = mrc > 0;
    }
    snprintf(meta.destination, sizeof meta.destination, "%s", final_dest);
    pc_emit_user(pc, 0.97, "finalizing", "finalizing");
    if (meta_write_file_at(smeta, &meta) != 0) {
        errno_to_sg(err, errno, "meta_write");
        rc = -1;
        goto cleanup;
    }
    char final_dir[600];
    backup_paths(backup_id, final_dir, sizeof final_dir, NULL, 0, NULL, 0);
    if (rename(staging, final_dir) != 0) {
        errno_to_sg(err, errno, "commit");
        rc = -1;
        goto cleanup;
    }
    committed = 1;

    /* remember in memory */
    pthread_mutex_lock(&g_meta_lock);
    if (backups_reserve_locked(g_nbackups + 1) == 0)
        g_backups[g_nbackups++] = meta;
    else
        sg_log_add("error", "backup_index_memory", "Backup index could not grow in memory; backup exists only on the drive", NULL);
    pthread_mutex_unlock(&g_meta_lock);

    /* metadata copy next to the mirror archive (non fatal). The staging folder was
     * renamed to backups/<id>, so use the committed meta.json as the source. */
    if (meta.has_mirror || meta.extra_mirror_count) {
        char final_meta[700];
        backup_paths(backup_id, NULL, 0, NULL, 0, final_meta, sizeof final_meta);
        const char *mpaths[5];
        const char *mdests[5];
        int mn = 0;
        if (meta.has_mirror) { mpaths[mn] = meta.mirror_metadata_path; mdests[mn] = meta.mirror_destination; mn++; }
        for (int i = 0; i < meta.extra_mirror_count && mn < 5; i++) {
            mpaths[mn] = meta.extra_mirrors[i].metadata_path;
            mdests[mn] = meta.extra_mirrors[i].destination;
            mn++;
        }
        int metadata_failed = 0;
        for (int i = 0; i < mn; i++) {
            if (mpaths[i][0] && sg_copy_file(final_meta, mpaths[i], 0644, NULL) != 0) {
                int me = errno;
                char det[900];
                snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"destination\":\"%s\",\"error\":\"%s\"}", backup_id, mdests[i], strerror(me));
                sg_log_add("warning", "mirror_metadata_upload_failed", "Could not copy metadata file to drive", det);
                if (i == 0) meta.mirror_verified = 0;
                else meta.extra_mirrors[i - 1].verified = 0;
                meta_add_mirror_error(&meta, mdests[i], me == ENOSPC ? "E002" : "E009");
                metadata_failed = 1;
            }
        }
        if (metadata_failed) {
            partial = 1;
            update_meta_copy(&meta);
        }
    }
    {
        char det[600], msg[500];
        snprintf(det, sizeof det,
                 "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"destination\":\"%s\","
                 "\"backup_type\":\"%s\",\"trigger\":\"%s\",\"size_bytes\":%lld,\"integrity_status\":\"%s\","
                 "\"session_minutes\":%d,\"partial\":%s,\"failed_targets\":%d}",
                 backup_id, meta.title_id, meta.user_id, meta.destination, meta.backup_type, meta.trigger,
                 meta.size_bytes, meta.integrity_status, meta.session_minutes, partial ? "true" : "false", meta.mirror_error_count);
        snprintf(msg, sizeof msg, "Created backup %s for %s (%s), %lld bytes on %s",
                 backup_id, meta.game_name, meta.user_id, meta.size_bytes, meta.destination);
        sg_log_add("info", "backup_completed", msg, det);
    }
    /* A pre_restore safety backup must never trigger retention: it is created in the
     * middle of a restore and could otherwise prune the very backup being restored. */
    if (cfg->verify_integrity && !partial && strcmp(meta.backup_type, "pre_restore") != 0)
        prune_group(meta.title_id, meta.user_id, cfg);
    pc_emit_user(pc, 0.99, "finalizing", "finalizing");
    if (out_meta) *out_meta = meta;
    return partial ? 1 : 0;

cleanup:
    if (committed) return partial ? 1 : 0;
    meta_unlink_mirrors(&meta);
    sg_remove_tree(staging);
    return rc;
}

/* ------------------------------------------------------------------ */
/* helpers for jobs                                                    */
/* ------------------------------------------------------------------ */

static int find_save_entry(const sg_save *saves, int n, const char *save_title, const char *user_key, sg_save *out) {
    for (int i = 0; i < n; i++) {
        if (strcmp(saves[i].title_id, save_title) == 0 && strcmp(saves[i].user_key, user_key) == 0) {
            if (out) *out = saves[i];
            return 1;
        }
    }
    return 0;
}

static void append_json_str_item(sbuf *arr, int *count, const char *s) {
    if (*count) sbuf_putc(arr, ',');
    sbuf_append_json_string(arr, s);
    (*count)++;
}

static uint32_t uid_from_user_key(const char *user_key) {
    if (!user_key || strncmp(user_key, "user_", 5) != 0) return 0;
    return (uint32_t)strtoul(user_key + 5, NULL, 16);
}

static int update_meta_copy(sg_meta *m) {
    pthread_mutex_lock(&g_meta_lock);
    int idx = meta_find_locked(m->backup_id);
    if (idx >= 0) {
        /* Jobs hold snapshots across I/O. Only protect_backup owns this field. */
        m->protected_ = g_backups[idx].protected_;
        if (meta_persist_locked(m) == 0) g_backups[idx] = *m;
        else {
            sg_log_add("warning", "metadata_write_failed", "Could not save backup metadata", NULL);
            idx = -1;
        }
    }
    pthread_mutex_unlock(&g_meta_lock);
    return idx >= 0 ? 0 : -1;
}

/* ------------------------------------------------------------------ */
/* mirror import (e.g. repository lost after a factory reset)          */
/* ------------------------------------------------------------------ */

static int valid_backup_id_name(const char *s) {
    if (!s || strncmp(s, "backup_", 7) != 0) return 0;
    const char *p = s + 7;
    if (!*p) return 0;
    size_t n = 0;
    for (; *p; p++, n++) {
        if (!isdigit((unsigned char)*p) || n >= 9) return 0;
    }
    return 1;
}

static const char *volume_dest_id(const sg_volume *v) {
    if (strcmp(v->kind, "ext") == 0) return "m2";
    if (strcmp(v->kind, "usb") == 0) return "usb";
    if (strcmp(v->kind, "internal") == 0) return "internal";
    return v->kind;
}

/* Import one <id>.json + <id>.zip pair from a mirror folder into the repository.
 * Caller holds g_meta_lock (or runs before the job worker starts). */
static int import_one_mirror(const char *vol_path, const char *dest_id, const char *title_dir,
                             const char *user_dir, const char *json_name,
                             sbuf *imported_ids, int *imported_count) {
    size_t jl = strlen(json_name);
    if (jl < 12 || strcmp(json_name + jl - 5, ".json") != 0) return 0;
    char id[32];
    size_t idl = jl - 5;
    if (idl >= sizeof id) return 0;
    memcpy(id, json_name, idl);
    id[idl] = '\0';
    if (!valid_backup_id_name(id)) return 0;
    int existing = meta_find_locked(id);
    if (existing >= 0 && backup_payload_exists(id)) return 0;
    if (existing < 0 && backups_reserve_locked(g_nbackups + 1) != 0) {
        sg_log_add("error", "backup_index_memory", "Could not grow backup index during import", NULL);
        return 0;
    }
    char jsonpath[900], zippath[900], finaldir[700];
    snprintf(jsonpath, sizeof jsonpath, "%s/PS5SaveGuard/%s/%s/%s", vol_path, title_dir, user_dir, json_name);
    snprintf(zippath, sizeof zippath, "%s/PS5SaveGuard/%s/%s/%s.zip", vol_path, title_dir, user_dir, id);
    backup_paths(id, finaldir, sizeof finaldir, NULL, 0, NULL, 0);
    if ((existing < 0 && sg_is_dir(finaldir)) || !sg_is_file(zippath)) return 0;
    long long zsize = file_size_ll(zippath);
    if (zsize <= 0) return 0;
    char *txt = read_file_text(jsonpath, 128 * 1024, NULL);
    if (!txt) return 0;
    char perr[96];
    jval *doc = sg_json_parse(txt, perr, sizeof perr);
    free(txt);
    sg_meta m;
    if (!doc || sg_meta_from_json(doc, &m) != 0) {
        sg_json_free(doc);
        return 0;
    }
    sg_json_free(doc);
    if (!sg_valid_title(m.title_id)) {
        if (!sg_valid_title(title_dir)) return 0;
        snprintf(m.title_id, sizeof m.title_id, "%s", title_dir);
    }
    if (strncmp(m.user_id, "user_", 5) != 0 || !sg_valid_user_hex(m.user_id + 5)) {
        if (strncmp(user_dir, "user_", 5) != 0 || !sg_valid_user_hex(user_dir + 5)) return 0;
        snprintf(m.user_id, sizeof m.user_id, "%s", user_dir);
    }
    if (!sg_valid_title(m.save_title_id)) snprintf(m.save_title_id, sizeof m.save_title_id, "%s", m.title_id);
    snprintf(m.backup_id, sizeof m.backup_id, "%s", id);
    if (strcmp(m.integrity_status, "verified") != 0)
        snprintf(m.integrity_status, sizeof m.integrity_status, "unverified");
    char staging[700], szip[800], smeta[800];
    snprintf(staging, sizeof staging, SG_BACKUPS_DIR "/.tmp_import_%s", id);
    sg_remove_tree(staging);
    if (sg_mkdir_p(staging, 0700) != 0) return 0;
    snprintf(szip, sizeof szip, "%s/payload.zip", staging);
    snprintf(smeta, sizeof smeta, "%s/meta.json", staging);
    if (sg_copy_file(zippath, szip, 0644, NULL) != 0) { sg_remove_tree(staging); return 0; }
    char local_crc[9] = "";
    if (file_size_ll(szip) != zsize || crc32_file_hex(szip, local_crc, NULL) != 0) {
        sg_remove_tree(staging);
        return 0;
    }
    char sha[65];
    if (strcmp(m.title_id, title_dir) || strcmp(m.user_id, user_dir) ||
        sg_sha256_file(szip, sha) != 0 || strcasecmp(sha, m.checksum) || sg_zip_test(szip) != 0) {
        sg_log_add("warning", "import_verification_failed", "External backup failed validation", NULL);
        sg_remove_tree(staging);
        return 0;
    }
    if (existing >= 0) {
        sg_meta *old = &g_backups[existing];
        char local[700];
        backup_paths(id, NULL, 0, local, sizeof local, NULL, 0);
        if (strcasecmp(old->checksum, sha) || strcmp(old->title_id, m.title_id) ||
            strcmp(old->user_id, m.user_id) || link(szip, local) != 0) {
            sg_remove_tree(staging);
            return 0;
        }
        sg_remove_tree(staging);
        goto imported;
    }
    m.size_bytes = zsize;
    snprintf(m.integrity_status, sizeof m.integrity_status, "verified");
    sg_iso_time(sg_now_ts(), m.last_verified_at);
    m.schema_version = m.schema_version ? m.schema_version : 1;
    m.has_mirror = 1;
    snprintf(m.mirror_destination, sizeof m.mirror_destination, "%s", dest_id);
    snprintf(m.mirror_mount, sizeof m.mirror_mount, "%s", vol_path);
    snprintf(m.mirror_path, sizeof m.mirror_path, "%s", zippath);
    snprintf(m.mirror_metadata_path, sizeof m.mirror_metadata_path, "%s", jsonpath);
    snprintf(m.mirror_crc32, sizeof m.mirror_crc32, "%s", local_crc);
    m.mirror_verified = strcmp(m.integrity_status, "verified") == 0 ? 1 : 0;
    m.extra_mirror_count = 0;
    if (meta_write_file_at(smeta, &m) != 0) { sg_remove_tree(staging); return 0; }
    if (rename(staging, finaldir) != 0) { sg_remove_tree(staging); return 0; }
    g_backups[g_nbackups++] = m;
    int seq = atoi(id + 7);
    if (seq >= g_next_backup_seq) g_next_backup_seq = seq + 1;
imported:
    if (imported_ids) {
        if (imported_count && *imported_count) sbuf_putc(imported_ids, ',');
        sbuf_append_json_string(imported_ids, id);
    }
    if (imported_count) (*imported_count)++;
    {
        char det[700], msg[500];
        snprintf(det, sizeof det,
                 "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"source\":\"%s\",\"mount\":\"%s\"}",
                 id, m.title_id, m.user_id, dest_id, vol_path);
        snprintf(msg, sizeof msg, "Imported backup %s for %s (%s) from %s", id, m.game_name,
                 m.user_id, dest_id);
        sg_log_add("info", "backup_imported", msg, det);
    }
    return 1;
}

/* Scan all mounted volumes for mirrors under <mount>/PS5SaveGuard/<title>/<user>/<id>.json */
static int import_mirrors_locked(sbuf *imported_ids, int *imported_count) {
    int added = 0;
    sg_volume vols[24];
    int n = sg_scan_volumes(vols, 24);
    for (int vi = 0; vi < n; vi++) {
        if (vols[vi].is_placeholder) continue;
        char root[300];
        snprintf(root, sizeof root, "%s/PS5SaveGuard", vols[vi].path);
        DIR *dt = opendir(root);
        if (!dt) continue;
        const char *dest_id = volume_dest_id(&vols[vi]);
        struct dirent *te;
        while ((te = readdir(dt)) != NULL) {
            if (te->d_name[0] == '.' || strcmp(te->d_name, "backups") == 0 ||
                strcmp(te->d_name, "logs") == 0 || strcmp(te->d_name, "tmp") == 0) continue;
            if (!sg_valid_title(te->d_name)) continue;
            char tdir[600];
            snprintf(tdir, sizeof tdir, "%s/%s", root, te->d_name);
            DIR *du = opendir(tdir);
            if (!du) continue;
            struct dirent *ue;
            while ((ue = readdir(du)) != NULL) {
                if (strncmp(ue->d_name, "user_", 5) != 0 || !sg_valid_user_hex(ue->d_name + 5)) continue;
                char udir[800];
                snprintf(udir, sizeof udir, "%s/%s", tdir, ue->d_name);
                DIR *df = opendir(udir);
                if (!df) continue;
                struct dirent *fe;
                while ((fe = readdir(df)) != NULL) {
                    if (strncmp(fe->d_name, "backup_", 7) != 0) continue;
                    added += import_one_mirror(vols[vi].path, dest_id, te->d_name, ue->d_name, fe->d_name,
                                               imported_ids, imported_count);
                }
                closedir(df);
            }
            closedir(du);
        }
        closedir(dt);
    }
    return added;
}

int sg_engine_import_backups(sbuf *out, sg_err *err) {
    char active[24];
    if (job_active_id(active, sizeof active)) {
        sg_err_set(err, "E011", "operation_in_progress", "Another operation is active", NULL);
        return -1;
    }
    sbuf ids;
    sbuf_init(&ids);
    int count = 0;
    pthread_mutex_lock(&g_meta_lock);
    int added = import_mirrors_locked(&ids, &count);
    if (added > 0) state_save_locked();
    pthread_mutex_unlock(&g_meta_lock);
    if (out) {
        sbuf_puts(out, "{\"imported\":");
        sbuf_printf(out, "%d", added);
        sbuf_puts(out, ",\"backup_ids\":[");
        if (ids.data) sbuf_puts(out, ids.data);
        sbuf_puts(out, "]}");
    }
    sbuf_free(&ids);
    return 0;
}

/* ------------------------------------------------------------------ */
/* worker: backup                                                      */
/* ------------------------------------------------------------------ */

static void run_backup_job(int slot) {
    job_set_running(slot);
    sg_config cfg;
    sg_config_copy(&cfg);
    if (!cfg.compression && !g_compression_warned) {
        g_compression_warned = 1;
        sg_log_add("info", "compression_setting_ignored",
                   "compression=false is unsupported. Archives always use ZIP compression.", NULL);
    }
    char title_in[64] = "", backup_type[16] = "", trigger[24] = "", note[SG_NOTE_BUF] = "";
    char tusers[MAX_GAME_USERS][24];
    int tcount = 0, only_changed = 0, auto_users = 0, session_minutes = 0, notify = 1;
    pthread_mutex_lock(&g_jobs_lock);
    {
        sg_job *j = &g_jobs[slot];
        snprintf(title_in, sizeof title_in, "%s", j->title_id);
        snprintf(backup_type, sizeof backup_type, "%s", j->backup_type);
        snprintf(trigger, sizeof trigger, "%s", j->trigger);
        snprintf(note, sizeof note, "%s", j->note);
        tcount = j->target_count;
        for (int i = 0; i < tcount && i < MAX_GAME_USERS; i++) snprintf(tusers[i], sizeof tusers[i], "%s", j->target_users[i]);
        only_changed = j->only_changed;
        auto_users = j->auto_users;
        session_minutes = j->session_minutes;
        notify = j->notify;
    }
    pthread_mutex_unlock(&g_jobs_lock);

    int notify_errors = notify && strcmp(cfg.notifications, "none");
    notify = notify && !strcmp(cfg.notifications, "all");
    sg_err err;
    sg_err_clear(&err);
    sg_game_entry *games = NULL;
    int ng = 0;
    sg_save *saves = NULL;
    int ns = 0;
    build_games(&games, &ng, &saves, &ns);
    sg_game_entry game;
    if (!find_game(games, ng, title_in, &game)) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"game_not_found\"}", title_in);
        sg_err_set(&err, "E003", "save_not_found", "Save not found", det);
        goto fail;
    }
    char users[MAX_GAME_USERS][24];
    int nu = 0;
    if (!auto_users && tcount > 0) {
        for (int i = 0; i < tcount && nu < MAX_GAME_USERS; i++)
            snprintf(users[nu++], sizeof users[0], "%s", tusers[i]);
    } else {
        for (int i = 0; i < ns && nu < MAX_GAME_USERS; i++) {
            if (strcmp(saves[i].title_id, game.save_title_id) != 0) continue;
            int dup = 0;
            for (int k = 0; k < nu; k++)
                if (strcmp(users[k], saves[i].user_key) == 0) dup = 1;
            if (!dup) snprintf(users[nu++], sizeof users[0], "%s", saves[i].user_key);
        }
    }
    if (nu == 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"no_save\"}", game.title_id);
        sg_err_set(&err, "E003", "save_not_found", "Save not found", det);
        goto fail;
    }
    long long total = 0;
    for (int i = 0; i < nu; i++) {
        sg_save sv;
        if (find_save_entry(saves, ns, game.save_title_id, users[i], &sv)) total += sv.size;
    }
    job_set_progress(slot, 2.0, 0, total, "preparing", "preparing_backup");

    sbuf skipped;
    sbuf_init(&skipped);
    sbuf_putc(&skipped, '[');
    int nskip = 0;
    int made_n = 0, partial_any = 0, complete_notice = 1;
    char made_ids[MAX_GAME_USERS][32];
    char made_users[MAX_GAME_USERS][24];
    int made_partial[MAX_GAME_USERS];
    char made_fail_dest[MAX_GAME_USERS][4][16];
    char made_fail_code[MAX_GAME_USERS][4][16];
    int made_fail_n[MAX_GAME_USERS];
    char made_mirror_dest[MAX_GAME_USERS][5][16];
    int made_mirror_n[MAX_GAME_USERS];

    for (int i = 0; i < nu; i++) {
        sg_save sv;
        if (!find_save_entry(saves, ns, game.save_title_id, users[i], &sv)) {
            if (only_changed) {
                if (nskip++) sbuf_putc(&skipped, ',');
                sbuf_printf(&skipped, "{\"user_id\":\"%s\",\"reason\":\"no_save\"}", users[i]);
                char det[300], msg[300];
                snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"user_id\":\"%s\",\"reason\":\"no_save\"}", game.title_id, users[i]);
                snprintf(msg, sizeof msg, "Skipped backup for %s: no save for %s", game.name, users[i]);
                sg_log_add("info", "backup_skipped", msg, det);
                continue;
            }
            char det[160];
            snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"user_id\":\"%s\",\"reason\":\"no_save\"}", game.title_id, users[i]);
            sg_err_set(&err, "E003", "save_not_found", "Save not found", det);
            sbuf_free(&skipped);
            goto fail;
        }
        char fp[80];
        sg_fingerprint(&sv, fp);
        if (only_changed) {
            char dup_id[32] = "";
            pthread_mutex_lock(&g_meta_lock);
            for (int b = 0; b < g_nbackups; b++) {
                sg_meta *mb = &g_backups[b];
                if (strcmp(mb->title_id, game.title_id) != 0 || strcmp(mb->user_id, users[i]) != 0)
                    continue;
                if (strcmp(mb->integrity_status, "verified") != 0 ||
                    !meta_is_complete_backup(mb) || !all_requested_copied(&cfg, mb)) continue;
                if (strcmp(mb->source_fingerprint, fp) != 0) continue;
                if (!backup_payload_exists(mb->backup_id)) continue;
                snprintf(dup_id, sizeof dup_id, "%s", mb->backup_id);
                break;
            }
            pthread_mutex_unlock(&g_meta_lock);
            if (dup_id[0]) {
                if (nskip++) sbuf_putc(&skipped, ',');
                sbuf_printf(&skipped, "{\"user_id\":\"%s\",\"reason\":\"unchanged\",\"fingerprint\":\"%s\",\"same_as\":\"%s\"}",
                            users[i], fp, dup_id);
                char det[500], msg[400];
                snprintf(det, sizeof det,
                         "{\"title_id\":\"%s\",\"user_id\":\"%s\",\"identical_to\":\"%s\"}", game.title_id, users[i], dup_id);
                snprintf(msg, sizeof msg, "Skipped backup for %s (%s): save unchanged", game.name, users[i]);
                sg_log_add("info", "backup_skipped_unchanged", msg, det);
                continue;
            }
        }
        prog_ctx pc;
        pc.slot = slot;
        pc.base = 3.0;
        pc.span = 95.0;
        pc.index = i;
        pc.nusers = nu;
        sg_meta m;
        if (notify && !made_n) backup_notice("Savefile backup in progress");
        int brc = backup_one(slot, &game, users[i], sv.uid, &sv, &cfg, backup_type, trigger, session_minutes, note, &pc, &m, &err);
        if (brc < 0) {
            sbuf_free(&skipped);
            goto fail;
        }
        snprintf(made_ids[made_n], sizeof made_ids[0], "%s", m.backup_id);
        snprintf(made_users[made_n], sizeof made_users[0], "%s", users[i]);
        if (brc || !all_requested_copied(&cfg, &m)) complete_notice = 0;
        made_partial[made_n] = brc > 0 ? 1 : 0;
        if (brc > 0) partial_any = 1;
        made_mirror_n[made_n] = 0;
        if (m.has_mirror && made_mirror_n[made_n] < 5)
            snprintf(made_mirror_dest[made_n][made_mirror_n[made_n]++], 16, "%s", m.mirror_destination);
        for (int x = 0; x < m.extra_mirror_count && made_mirror_n[made_n] < 5; x++)
            snprintf(made_mirror_dest[made_n][made_mirror_n[made_n]++], 16, "%s", m.extra_mirrors[x].destination);
        made_fail_n[made_n] = m.mirror_error_count > 4 ? 4 : m.mirror_error_count;
        for (int x = 0; x < made_fail_n[made_n]; x++) {
            snprintf(made_fail_dest[made_n][x], 16, "%s", m.mirror_error_destination[x]);
            snprintf(made_fail_code[made_n][x], 16, "%s", m.mirror_error_code[x]);
        }
        made_n++;
    }
    sbuf_putc(&skipped, ']');
    if (made_n == 0) {
        sbuf res;
        sbuf_init(&res);
        sbuf_puts(&res, "{\"skipped\":");
        sbuf_puts(&res, skipped.data ? skipped.data : "[]");
        sbuf_puts(&res, ",\"backup_ids\":[]}");
        char det[400], msg[400];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"trigger\":\"%s\"}", game.title_id, trigger);
        snprintf(msg, sizeof msg, "No new backup for %s: save unchanged", game.name);
        sg_log_add("info", "auto_backup_completed", msg, det);
        sbuf_free(&skipped);
        sg_free_saves(saves);
        free(games);
        job_finish(slot, 1, res.data, NULL);
        sbuf_free(&res);
        return;
    }
    sbuf res;
    sbuf_init(&res);
    sbuf_puts(&res, "{\"backup_ids\":[");
    for (int i = 0; i < made_n; i++) {
        if (i) sbuf_putc(&res, ',');
        sbuf_append_json_string(&res, made_ids[i]);
    }
    sbuf_printf(&res, "],\"partial\":%s,\"backups\":[", partial_any ? "true" : "false");
    for (int i = 0; i < made_n; i++) {
        if (i) sbuf_putc(&res, ',');
        sbuf_puts(&res, "{\"backup_id\":");
        sbuf_append_json_string(&res, made_ids[i]);
        sbuf_puts(&res, ",\"user_id\":");
        sbuf_append_json_string(&res, made_users[i]);
        sbuf_puts(&res, ",\"title_id\":");
        sbuf_append_json_string(&res, game.title_id);
        sbuf_printf(&res, ",\"partial\":%s,\"mirrors\":[", made_partial[i] ? "true" : "false");
        for (int x = 0; x < made_mirror_n[i]; x++) {
            if (x) sbuf_putc(&res, ',');
            sbuf_append_json_string(&res, made_mirror_dest[i][x]);
        }
        sbuf_puts(&res, "],\"failed_targets\":[");
        for (int x = 0; x < made_fail_n[i]; x++) {
            if (x) sbuf_putc(&res, ',');
            sbuf_puts(&res, "{\"destination\":");
            sbuf_append_json_string(&res, made_fail_dest[i][x]);
            sbuf_puts(&res, ",\"error_code\":");
            sbuf_append_json_string(&res, made_fail_code[i][x]);
            sbuf_putc(&res, '}');
        }
        sbuf_puts(&res, "]}");
    }
    sbuf_puts(&res, "],\"skipped\":");
    sbuf_puts(&res, skipped.data ? skipped.data : "[]");
    sbuf_putc(&res, '}');
    sbuf_free(&skipped);
    sg_free_saves(saves);
    free(games);
    job_finish(slot, 1, res.data, NULL);
    if (notify && complete_notice) backup_notice("Savefile backup complete");
    else if (notify_errors && !complete_notice) backup_notice("Savefile backup incomplete");
    sbuf_free(&res);
    return;

fail:
    sg_free_saves(saves);
    free(games);
    if (notify_errors) backup_notice("Savefile backup failed");
    job_finish(slot, 0, NULL, &err);
}

/* ------------------------------------------------------------------ */
/* worker: verify                                                      */
/* ------------------------------------------------------------------ */

static void run_verify_job(int slot) {
    job_set_running(slot);
    char backup_id[32] = "";
    pthread_mutex_lock(&g_jobs_lock);
    snprintf(backup_id, sizeof backup_id, "%s", g_jobs[slot].backup_id);
    pthread_mutex_unlock(&g_jobs_lock);
    sg_err err;
    sg_err_clear(&err);
    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    sg_meta meta;
    if (gi >= 0) meta = g_backups[gi];
    pthread_mutex_unlock(&g_meta_lock);
    if (gi < 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(&err, "E006", "backup_not_found", "Damaged backup", det);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    long long total = meta.size_bytes;
    char payload[700];
    backup_paths(backup_id, NULL, 0, payload, sizeof payload, NULL, 0);
    job_set_progress(slot, 10.0, 0, total, "hashing", "verifying_local");
    if (!sg_is_file(payload)) {
        snprintf(meta.integrity_status, sizeof meta.integrity_status, "missing");
        update_meta_copy(&meta);
        char det[200];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"error_code\":\"E006\"}", backup_id);
        sg_log_add("error", "verify_failed", "Integrity check failed: missing local backup", det);
        char edet[160];
        snprintf(edet, sizeof edet, "{\"backup_id\":\"%s\",\"reason\":\"payload_missing\"}", backup_id);
        sg_err_set(&err, "E006", "backup_payload_missing", "Damaged backup", edet);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    job_set_progress(slot, 48.0, total * 48 / 100, total, "checking_archive", "verifying_archive");
    char actual[65] = "";
    if (sg_sha256_file(payload, actual) != 0) {
        errno_to_sg(&err, errno, "sha256");
        job_finish(slot, 0, NULL, &err);
        return;
    }
    if (!meta.checksum[0] || strcasecmp(actual, meta.checksum) != 0) {
        snprintf(meta.integrity_status, sizeof meta.integrity_status, "corrupt");
        update_meta_copy(&meta);
        char det[500];
        snprintf(det, sizeof det,
                 "{\"backup_id\":\"%s\",\"error_code\":\"E005\",\"expected\":\"%s\",\"actual\":\"%s\"}",
                 backup_id, meta.checksum, actual);
        sg_log_add("error", "verify_failed", "Integrity check failed: checksum mismatch", det);
        char edet[500];
        snprintf(edet, sizeof edet,
                 "{\"backup_id\":\"%s\",\"expected_checksum\":\"%s\",\"actual_checksum\":\"%s\"}",
                 backup_id, meta.checksum, actual);
        sg_err_set(&err, "E005", "checksum_mismatch", "Integrity check failed", edet);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    job_set_progress(slot, 70.0, total * 70 / 100, total, "checking_archive", "verifying_archive");
    if (sg_zip_test(payload) != 0) {
        snprintf(meta.integrity_status, sizeof meta.integrity_status, "corrupt");
        update_meta_copy(&meta);
        char det[260];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"error_code\":\"E005\",\"archive_error\":\"zip_invalid\"}", backup_id);
        sg_log_add("error", "verify_failed", "Integrity check failed: damaged archive", det);
        char edet[200];
        snprintf(edet, sizeof edet, "{\"backup_id\":\"%s\",\"archive_error\":\"zip_invalid\"}", backup_id);
        sg_err_set(&err, "E005", "archive_corrupt", "Integrity check failed", edet);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    job_set_progress(slot, 78.0, total * 78 / 100, total, "archive_ok", "archive_ok");

    const char *mirror_status = "none";
    int mirror_ok_state = -2; /* -2 none, -1 unavailable, 0 missing/damaged copy, 1 true */
    int any_mirror = 0, any_checked = 0, any_unavailable = 0, any_missing = 0;
    sbuf warnings;
    sbuf_init(&warnings);
    sbuf_putc(&warnings, '[');
    int nwarn = 0;
    sbuf mres;
    sbuf_init(&mres);
    sbuf_putc(&mres, '[');
    int mfirst = 1;
    char local_crc[9] = "";
    int local_ok = crc32_file_hex(payload, local_crc, NULL) == 0;
    sg_volume vols[24];
    int nv = sg_scan_volumes(vols, 24);
    for (int mi = -1; mi < meta.extra_mirror_count; mi++) {
        const char *mpath = mi < 0 ? meta.mirror_path : meta.extra_mirrors[mi].path;
        if (!mpath[0]) continue;
        if (mi < 0 && !meta.has_mirror) continue;
        const char *mdest = mi < 0 ? meta.mirror_destination : meta.extra_mirrors[mi].destination;
        const char *mmount = mi < 0 ? meta.mirror_mount : meta.extra_mirrors[mi].mount;
        if (!any_mirror) job_set_progress(slot, 82.0, total * 82 / 100, total, "verifying_mirror", "verifying_mirror");
        any_mirror = 1;
        if (!mfirst) sbuf_putc(&mres, ',');
        mfirst = 0;
        sbuf_puts(&mres, "{\"destination\":");
        sbuf_append_json_string(&mres, mdest[0] ? mdest : "unknown");

        /* Distinguish an unplugged drive from a missing/corrupt copy on a present drive. */
        sg_volume mv;
        int vol_ok = pick_volume(vols, nv, mdest, &mv);
        char eff[760] = "";
        if (vol_ok) {
            size_t ml = strlen(mmount);
            if (ml > 0 && strncmp(mpath, mmount, ml) == 0 && (mpath[ml] == '/' || mpath[ml] == '\0')) {
                snprintf(eff, sizeof eff, "%s%s", mv.path, mpath + ml);
            } else {
                snprintf(eff, sizeof eff, "%s", mpath);
            }
        }
        struct stat mst;
        int exists = vol_ok && eff[0] && stat(eff, &mst) == 0;
        if (!vol_ok) {
            any_unavailable = 1;
            sbuf_puts(&mres, ",\"status\":\"unavailable\"}");
            char wmsg[360];
            snprintf(wmsg, sizeof wmsg, "Cannot verify console copy on %s: drive unavailable", mdest[0] ? mdest : "unknown");
            append_json_str_item(&warnings, &nwarn, wmsg);
            continue;
        }
        if (!exists) {
            any_missing = 1;
            if (mi < 0) meta.mirror_verified = 0;
            else meta.extra_mirrors[mi].verified = 0;
            sbuf_puts(&mres, ",\"status\":\"missing\"}");
            char wmsg[360];
            snprintf(wmsg, sizeof wmsg, "Console copy missing on %s (%s)", mdest[0] ? mdest : "unknown", eff);
            append_json_str_item(&warnings, &nwarn, wmsg);
            char det[800];
            snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"destination\":\"%s\",\"path\":\"%s\",\"reason\":\"copy_missing\"}",
                     backup_id, mdest[0] ? mdest : "unknown", eff);
            sg_log_add("warning", "mirror_copy_missing", "Backup copy is missing on the connected drive", det);
            continue;
        }
        char remote_crc[9] = "";
        int remote_ok = local_ok && crc32_file_hex(eff, remote_crc, NULL) == 0;
        if (!remote_ok) {
            any_unavailable = 1;
            sbuf_puts(&mres, ",\"status\":\"unavailable\"}");
            char wmsg[360];
            snprintf(wmsg, sizeof wmsg, "Cannot verify console copy on %s: %s", mdest[0] ? mdest : "unknown", strerror(errno ? errno : EIO));
            append_json_str_item(&warnings, &nwarn, wmsg);
        } else if (strcasecmp(local_crc, remote_crc) != 0) {
            if (mi < 0) meta.mirror_verified = 0;
            else meta.extra_mirrors[mi].verified = 0;
            update_meta_copy(&meta);
            char det[500];
            snprintf(det, sizeof det,
                     "{\"backup_id\":\"%s\",\"error_code\":\"E005\",\"reason\":\"mirror_checksum_mismatch\",\"destination\":\"%s\"}",
                     backup_id, mdest[0] ? mdest : "unknown");
            sg_log_add("error", "verify_failed",
                       "Integrity check failed: damaged copy on drive", det);
            char edet[600];
            snprintf(edet, sizeof edet,
                     "{\"backup_id\":\"%s\",\"reason\":\"mirror_checksum_mismatch\",\"destination\":\"%s\",\"local_crc32\":\"%s\",\"remote_crc32\":\"%s\"}",
                     backup_id, mdest[0] ? mdest : "unknown", local_crc, remote_crc);
            sg_err_set(&err, "E005", "mirror_checksum_mismatch", "Integrity check failed", edet);
            sbuf_free(&warnings);
            sbuf_free(&mres);
            job_finish(slot, 0, NULL, &err);
            return;
        } else {
            any_checked = 1;
            if (mi < 0) {
                meta.mirror_verified = 1;
                snprintf(meta.mirror_crc32, sizeof meta.mirror_crc32, "%s", local_crc);
            } else {
                meta.extra_mirrors[mi].verified = 1;
                snprintf(meta.extra_mirrors[mi].crc32, sizeof meta.extra_mirrors[mi].crc32, "%s", local_crc);
            }
            sbuf_puts(&mres, ",\"status\":\"verified\"}");
        }
    }
    sbuf_putc(&mres, ']');
    if (any_mirror) {
        if (any_missing) { mirror_status = "missing"; mirror_ok_state = 0; }
        else if (any_unavailable) { mirror_status = "unavailable"; mirror_ok_state = -1; }
        else if (any_checked) { mirror_status = "verified"; mirror_ok_state = 1; }
    }
    sbuf_putc(&warnings, ']');
    snprintf(meta.integrity_status, sizeof meta.integrity_status, "verified");
    sg_iso_time(sg_now_ts(), meta.last_verified_at);
    if (update_meta_copy(&meta) != 0) {
        sbuf_free(&mres);
        sbuf_free(&warnings);
        sg_err_set(&err, "E099", "internal_error", "Could not save verification metadata", NULL);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    {
        char det[1200];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"mirror_status\":\"%s\",\"mirrors\":%s,\"warnings\":%s}",
                 backup_id, mirror_status, mres.data ? mres.data : "[]", warnings.data ? warnings.data : "[]");
        sg_log_add("info", "verify_completed", "Integrity check passed", det);
    }
    if (meta_is_complete_backup(&meta)) {
        sg_config cfg;
        sg_config_copy(&cfg);
        prune_group(meta.title_id, meta.user_id, &cfg);
    }
    sbuf res;
    sbuf_init(&res);
    sbuf_puts(&res, "{\"backup_id\":");
    sbuf_append_json_string(&res, backup_id);
    sbuf_puts(&res, ",\"checksum_ok\":true,\"archive_ok\":true,\"mirror_ok\":");
    if (mirror_ok_state == 1) sbuf_puts(&res, "true");
    else if (mirror_ok_state == 0) sbuf_puts(&res, "false");
    else sbuf_puts(&res, "null");
    sbuf_puts(&res, ",\"mirror_status\":");
    sbuf_append_json_string(&res, mirror_status);
    sbuf_puts(&res, ",\"mirrors\":");
    sbuf_puts(&res, mres.data ? mres.data : "[]");
    sbuf_printf(&res, ",\"integrity_status\":\"verified\",\"repair_available\":%s,\"warnings\":", any_missing ? "true" : "false");
    sbuf_puts(&res, warnings.data ? warnings.data : "[]");
    sbuf_putc(&res, '}');
    sbuf_free(&mres);
    sbuf_free(&warnings);
    job_finish(slot, 1, res.data, NULL);
    sbuf_free(&res);
}

/* ------------------------------------------------------------------ */
/* worker: restore                                                     */
/* ------------------------------------------------------------------ */

static void restore_key_to_err(const char *key, sg_err *err) {
    if (strcmp(key, "zip_invalid") == 0)
        sg_err_set(err, "E005", "archive_corrupt", "Backup is damaged", NULL);
    else if (strcmp(key, "no_space") == 0)
        sg_err_set(err, "E002", "insufficient_space", "Insufficient storage space", NULL);
    else if (strcmp(key, "game_running") == 0)
        sg_err_set(err, "E004", "game_running", "Game still running", NULL);
    else if (strcmp(key, "archive_missing") == 0)
        sg_err_set(err, "E006", "backup_payload_missing", "Damaged backup", NULL);
    else if (strcmp(key, "bad_path") == 0)
        sg_err_set(err, "E099", "bad_path", "Invalid restore path", NULL);
    else
        sg_err_set(err, "E099", "internal_error", "Internal restore error", NULL);
}

static void run_restore_job(int slot) {
    job_set_running(slot);
    char backup_id[32] = "", user_key[24] = "";
    int uid_valid = 0;
    uint32_t target_uid = 0;
    pthread_mutex_lock(&g_jobs_lock);
    {
        sg_job *j = &g_jobs[slot];
        snprintf(backup_id, sizeof backup_id, "%s", j->backup_id);
        snprintf(user_key, sizeof user_key, "%s", j->restore_user_token);
        uid_valid = j->restore_uid_valid;
        target_uid = j->target_uid;
    }
    pthread_mutex_unlock(&g_jobs_lock);
    sg_err err;
    sg_err_clear(&err);

    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    sg_meta meta;
    if (gi >= 0) meta = g_backups[gi];
    pthread_mutex_unlock(&g_meta_lock);
    if (gi < 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(&err, "E006", "backup_not_found", "Damaged backup", det);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    if (!user_key[0]) snprintf(user_key, sizeof user_key, "%s", meta.user_id);
    if (!uid_valid) {
        target_uid = uid_from_user_key(user_key);
        uid_valid = 1;
    }
    const char *title_id = meta.title_id;
    const char *save_title = meta.save_title_id[0] ? meta.save_title_id : meta.title_id;
    long long total = meta.size_bytes;
    if (sg_activity_is_running(title_id) || (strcmp(save_title, title_id) != 0 && sg_activity_is_running(save_title))) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"backup_id\":\"%s\"}", title_id, backup_id);
        sg_err_set(&err, "E004", "game_running", "Game still running", det);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    char payload[700];
    backup_paths(backup_id, NULL, 0, payload, sizeof payload, NULL, 0);
    if (!sg_is_file(payload)) {
        sg_err_set(&err, "E006", "backup_payload_missing", "Damaged backup", NULL);
        job_finish(slot, 0, NULL, &err);
        return;
    }

    /* current save of the target profile (if any) */
    sg_save *saves = NULL;
    int ns = 0;
    sg_scan_saves(&saves, &ns);
    sg_save cur;
    int has_cur = find_save_entry(saves, ns, save_title, user_key, &cur);
    char save_path[300];
    if (has_cur) snprintf(save_path, sizeof save_path, "%s", cur.path);
    else if (strcmp(meta.platform, "PS4") == 0)
        snprintf(save_path, sizeof save_path, "/user/home/%08x/savedata/%s", (unsigned)target_uid, save_title);
    else
        snprintf(save_path, sizeof save_path, "/user/home/%08x/savedata_prospero/%s", (unsigned)target_uid, save_title);

    job_set_progress(slot, 8.0, 0, total, "verifying_archive", "verifying_archive");
    char actual[65] = "";
    if (sg_sha256_file(payload, actual) != 0) {
        errno_to_sg(&err, errno, "sha256");
        sg_free_saves(saves);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    if (!meta.checksum[0] || strcasecmp(actual, meta.checksum) != 0) {
        snprintf(meta.integrity_status, sizeof meta.integrity_status, "corrupt");
        update_meta_copy(&meta);
        char det[300];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"error_code\":\"E005\",\"reason\":\"checksum_mismatch\"}", backup_id);
        sg_log_add("error", "restore_failed", "Restore failed: damaged backup", det);
        sg_err_set(&err, "E005", "checksum_mismatch", "Integrity check failed", NULL);
        sg_free_saves(saves);
        job_finish(slot, 0, NULL, &err);
        return;
    }

    char safety_id[32] = "";
    if (has_cur) {
        char det[300];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\"}", backup_id, title_id, user_key);
        sg_log_add("info", "restore_safety_backup_started", "Extra backup before restore", det);
        sg_game_entry game;
        memset(&game, 0, sizeof game);
        snprintf(game.title_id, sizeof game.title_id, "%s", title_id);
        snprintf(game.save_title_id, sizeof game.save_title_id, "%s", save_title);
        snprintf(game.name, sizeof game.name, "%s", meta.game_name);
        snprintf(game.platform, sizeof game.platform, "%s", meta.platform);
        snprintf(game.game_version, sizeof game.game_version, "%s", meta.game_version[0] ? meta.game_version : "unknown");
        prog_ctx pc;
        pc.slot = slot;
        pc.base = 12.0;
        pc.span = 30.0;
        pc.index = 0;
        pc.nusers = 1;
        char note[300];
        snprintf(note, sizeof note, "Automatic backup before restoring %s", backup_id);
        sg_config cfg;
        sg_config_copy(&cfg);
        sg_meta sm;
        cfg.verify_integrity = 1;
        int show = !strcmp(cfg.notifications, "all");
        if (show) backup_notice("Savefile backup in progress");
        int safety_rc = backup_one(slot, &game, user_key, target_uid, &cur, &cfg, "pre_restore", "pre_restore", 0, note, &pc, &sm, &err);
        if (!safety_rc && all_requested_copied(&cfg, &sm)) {
            if (show) backup_notice("Savefile backup complete");
        } else if (strcmp(cfg.notifications, "none"))
            backup_notice(safety_rc < 0 ? "Savefile backup failed" : "Savefile backup incomplete");
        if (safety_rc > 0) {
            char sdet[500];
            snprintf(sdet, sizeof sdet, "{\"backup_id\":\"%s\",\"safety_backup_id\":\"%s\",\"failed_targets\":%d}",
                     backup_id, sm.backup_id, sm.mirror_error_count);
            sg_log_add("warning", "restore_safety_backup_partial",
                       "Restore continues with the verified local safety copy; some mirror targets failed", sdet);
        }
        if (safety_rc < 0) {
            char det2[400];
            snprintf(det2, sizeof det2,
                     "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"error_code\":\"%s\",\"safety_backup_id\":null}",
                     backup_id, title_id, user_key, err.code);
            sg_log_add("error", "restore_failed", "Restore canceled because the current save could not be backed up", det2);
            sg_free_saves(saves);
            job_finish(slot, 0, NULL, &err);
            return;
        }
        snprintf(safety_id, sizeof safety_id, "%s", sm.backup_id);
    } else {
        char det[300];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\"}", backup_id, title_id, user_key);
        sg_log_add("info", "restore_no_current_save",
                   "No existing save; no safety copy will be made", det);
    }
    sg_free_saves(saves);

    if (sg_activity_is_running(title_id) || (strcmp(save_title, title_id) != 0 && sg_activity_is_running(save_title))) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"backup_id\":\"%s\"}", title_id, backup_id);
        sg_err_set(&err, "E004", "game_running", "Game still running", det);
        char det2[400];
        snprintf(det2, sizeof det2,
                 "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"error_code\":\"E004\",\"safety_backup_id\":\"%s\"}",
                 backup_id, title_id, user_key, safety_id);
        sg_log_add("error", "restore_failed", "Restore failed: game still running", det2);
        job_finish(slot, 0, NULL, &err);
        return;
    }

    job_set_progress(slot, 45.0, total * 45 / 100, total, "restoring", "restoring");
    {
        char det[300];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"safety_backup_id\":%s%s%s}",
                 backup_id, title_id, user_key, safety_id[0] ? "\"" : "", safety_id[0] ? safety_id : "null", safety_id[0] ? "\"" : "");
        sg_log_add("info", "restore_started", "Restoring save", det);
    }
    long long files = 0, bytes = 0;
    char errkey[64] = "";
    int rr = sg_restore_archive(save_title, target_uid, save_path, payload, &files, &bytes, errkey, sizeof errkey);
    if (rr != 0) {
        restore_key_to_err(errkey, &err);
        char det[500];
        snprintf(det, sizeof det,
                 "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"error_code\":\"%s\",\"safety_backup_id\":%s%s%s}",
                 backup_id, title_id, user_key, err.code, safety_id[0] ? "\"" : "", safety_id[0] ? safety_id : "null",
                 safety_id[0] ? "\"" : "");
        char msg[400];
        snprintf(msg, sizeof msg, "Restore of %s failed: %s %s", backup_id, err.code, err.message);
        sg_log_add("error", "restore_failed", msg, det);
        job_finish(slot, 0, NULL, &err);
        return;
    }
    job_set_progress(slot, 90.0, total * 90 / 100, total, "post_restore", "post_restore_verify");
    sg_iso_time(sg_now_ts(), meta.restored_at);
    meta.restored_count = (meta.restored_count < 0 ? 0 : meta.restored_count) + 1;
    /* Restore has committed. A metadata warning must not suggest repeating it. */
    int metadata_saved = update_meta_copy(&meta) == 0;
    job_set_progress(slot, 97.0, total * 97 / 100, total, "finalizing", "finalizing");
    {
        char det[400];
        snprintf(det, sizeof det,
                 "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\",\"safety_backup_id\":%s%s%s}",
                 backup_id, title_id, user_key, safety_id[0] ? "\"" : "", safety_id[0] ? safety_id : "null",
                 safety_id[0] ? "\"" : "");
        sg_log_add("info", "restore_completed", "Save restored successfully", det);
    }
    sbuf res;
    sbuf_init(&res);
    sbuf_puts(&res, "{\"backup_id\":");
    sbuf_append_json_string(&res, backup_id);
    sbuf_puts(&res, ",\"title_id\":");
    sbuf_append_json_string(&res, title_id);
    sbuf_puts(&res, ",\"user_id\":");
    sbuf_append_json_string(&res, user_key);
    sbuf_puts(&res, ",\"save_path\":");
    sbuf_append_json_string(&res, save_path);
    if (!metadata_saved) sbuf_puts(&res, ",\"warnings\":[\"restore_metadata_not_saved\"]");
    sbuf_puts(&res, ",\"restored\":true,\"safety_backup_id\":");
    if (safety_id[0]) sbuf_append_json_string(&res, safety_id);
    else sbuf_puts(&res, "null");
    sbuf_putc(&res, '}');
    job_finish(slot, 1, res.data, NULL);
    sbuf_free(&res);
}

/* ------------------------------------------------------------------ */
/* API actions                                                         */
/* ------------------------------------------------------------------ */

static int key_in_list(char keys[MAX_GAME_USERS][24], int n, const char *key) {
    for (int i = 0; i < n; i++)
        if (strcmp(keys[i], key) == 0) return 1;
    return 0;
}

static void normalize_title(const char *in, char out[64]) {
    size_t n = in ? strlen(in) : 0;
    if (n >= 64) n = 63;
    for (size_t i = 0; i < n; i++) out[i] = (char)toupper((unsigned char)in[i]);
    out[n] = '\0';
}

int sg_engine_create_backup(const char *title_id_in, const char *user_id,
                            const jval *user_ids_array, const char *note_in,
                            int notify, sbuf *out, sg_err *err) {
    char title[64];
    normalize_title(title_id_in, title);
    if (!sg_valid_title(title)) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"invalid_title_id\"}", title);
        sg_err_set(err, "E003", "save_not_found", "Save not found", det);
        return -1;
    }
    char note[SG_NOTE_BUF];
    if (sg_note_normalize(note, sizeof note, note_in ? note_in : "") != 0) {
        sg_err_set(err, "E099", "note_too_long", "Note too long", "{\"max_length\":300}");
        return -1;
    }
    sg_game_entry *games = NULL;
    int ng = 0;
    sg_save *saves = NULL;
    int ns = 0;
    build_games(&games, &ng, &saves, &ns);
    sg_game_entry game;
    if (!find_game(games, ng, title, &game)) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"game_not_found\"}", title);
        sg_err_set(err, "E003", "save_not_found", "Save not found", det);
        free(games);
        sg_free_saves(saves);
        return -1;
    }
    char all_users[MAX_GAME_USERS][24];
    int nu = 0;
    for (int i = 0; i < ns && nu < MAX_GAME_USERS; i++) {
        if (strcmp(saves[i].title_id, game.save_title_id) != 0) continue;
        if (!key_in_list(all_users, nu, saves[i].user_key))
            snprintf(all_users[nu++], sizeof all_users[0], "%s", saves[i].user_key);
    }
    if (nu == 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"no_save\"}", game.title_id);
        sg_err_set(err, "E003", "save_not_found", "Save not found", det);
        free(games);
        sg_free_saves(saves);
        return -1;
    }
    char req_users[MAX_GAME_USERS][24];
    int nr = 0;
    if (user_id && user_id[0]) {
        if (!key_in_list(all_users, nu, user_id)) {
            char det[200];
            snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"user_id\":\"%s\",\"reason\":\"user_has_no_save\"}", game.title_id, user_id);
            sg_err_set(err, "E003", "save_not_found", "Save not found", det);
            free(games);
            sg_free_saves(saves);
            return -1;
        }
        snprintf(req_users[0], sizeof req_users[0], "%s", user_id);
        nr = 1;
    } else if (user_ids_array && user_ids_array->t == JV_ARR) {
        for (size_t i = 0; i < user_ids_array->u.arr.n; i++) {
            const char *u = sg_jstr(user_ids_array->u.arr.items[i]);
            if (!u || !key_in_list(all_users, nu, u)) {
                char det[220];
                snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"user_id\":\"%s\",\"reason\":\"user_has_no_save\"}",
                         game.title_id, u ? u : "");
                sg_err_set(err, "E003", "save_not_found", "Save not found", det);
                free(games);
                sg_free_saves(saves);
                return -1;
            }
            if (!key_in_list(req_users, nr, u) && nr < MAX_GAME_USERS)
                snprintf(req_users[nr++], sizeof req_users[0], "%s", u);
        }
        if (nr == 0) {
            sg_err_set(err, "E003", "save_not_found", "Save not found", NULL);
            free(games);
            sg_free_saves(saves);
            return -1;
        }
    } else {
        for (int i = 0; i < nu; i++) snprintf(req_users[nr++], sizeof req_users[0], "%s", all_users[i]);
    }
    long long total = 0;
    for (int i = 0; i < nr; i++) {
        sg_save sv;
        if (find_save_entry(saves, ns, game.save_title_id, req_users[i], &sv)) total += sv.size;
    }
    sg_job tmpl;
    memset(&tmpl, 0, sizeof tmpl);
    tmpl.kind = JK_BACKUP;
    tmpl.auto_users = 0;
    tmpl.only_changed = 0;
    tmpl.notify = notify;
    tmpl.target_count = nr;
    for (int i = 0; i < nr; i++) snprintf(tmpl.target_users[i], sizeof tmpl.target_users[i], "%s", req_users[i]);
    tmpl.total = total;
    snprintf(tmpl.title_id, sizeof tmpl.title_id, "%s", game.title_id);
    snprintf(tmpl.save_title_id, sizeof tmpl.save_title_id, "%s", game.save_title_id);
    snprintf(tmpl.game_name, sizeof tmpl.game_name, "%s", game.name);
    snprintf(tmpl.platform, sizeof tmpl.platform, "%s", game.platform);
    snprintf(tmpl.game_version, sizeof tmpl.game_version, "%s", game.game_version);
    snprintf(tmpl.backup_type, sizeof tmpl.backup_type, "manual");
    snprintf(tmpl.trigger, sizeof tmpl.trigger, "manual");
    snprintf(tmpl.note, sizeof tmpl.note, "%s", note);
    tmpl.session_minutes = 0;
    char op_id[24];
    if (job_submit(&tmpl, op_id, err) != 0) {
        free(games);
        sg_free_saves(saves);
        return -1;
    }
    {
        sbuf det;
        sbuf_init(&det);
        sbuf_puts(&det, "{\"operation_id\":");
        sbuf_append_json_string(&det, op_id);
        sbuf_puts(&det, ",\"title_id\":");
        sbuf_append_json_string(&det, game.title_id);
        sbuf_printf(&det, ",\"backup_type\":\"manual\",\"notify\":%s,\"users\":[", notify ? "true" : "false");
        for (int i = 0; i < nr; i++) {
            if (i) sbuf_putc(&det, ',');
            sbuf_append_json_string(&det, req_users[i]);
        }
        sbuf_puts(&det, "]}");
        char msg[300];
        snprintf(msg, sizeof msg, "Manual backup for %s (%s) queued", game.name, game.title_id);
        sg_log_add("info", "backup_queued", msg, det.data);
        sbuf_free(&det);
    }
    sbuf_puts(out, "{\"operation_id\":");
    sbuf_append_json_string(out, op_id);
    sbuf_puts(out, ",\"state\":\"queued\",\"title_id\":");
    sbuf_append_json_string(out, game.title_id);
    sbuf_puts(out, ",\"users\":[");
    for (int i = 0; i < nr; i++) {
        if (i) sbuf_putc(out, ',');
        sbuf_append_json_string(out, req_users[i]);
    }
    sbuf_puts(out, "]}");
    free(games);
    sg_free_saves(saves);
    return 0;
}

int sg_engine_restore_backup(const char *backup_id, const char *user_id, sbuf *out, sg_err *err) {
    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    sg_meta meta;
    if (gi >= 0) meta = g_backups[gi];
    pthread_mutex_unlock(&g_meta_lock);
    if (gi < 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(err, "E006", "backup_not_found", "Damaged backup", det);
        return -1;
    }
    const char *target = (user_id && user_id[0]) ? user_id : meta.user_id;
    if (strcmp(target, meta.user_id) != 0) {
        char det[260];
        snprintf(det, sizeof det, "{\"backup_user_id\":\"%s\",\"target_user_id\":\"%s\"}", meta.user_id, target);
        sg_err_set(err, "E007", "user_profile_mismatch", "User profile mismatch", det);
        return -1;
    }
    if (strcmp(meta.integrity_status, "verified") != 0) {
        char det[200];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"integrity_status\":\"%s\"}", backup_id, meta.integrity_status);
        sg_err_set(err, "E005", "backup_not_verified", "Integrity check failed", det);
        return -1;
    }
    if (!backup_payload_exists(backup_id)) {
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\"}", backup_id);
        sg_err_set(err, "E006", "backup_payload_missing", "Damaged backup", det);
        return -1;
    }
    if (sg_activity_is_running(meta.title_id) ||
        (strcmp(meta.save_title_id, meta.title_id) != 0 && sg_activity_is_running(meta.save_title_id))) {
        char det[200];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"backup_id\":\"%s\"}", meta.title_id, backup_id);
        sg_err_set(err, "E004", "game_running", "Game still running", det);
        return -1;
    }
    uint32_t uid = uid_from_user_key(target);
    sg_job tmpl;
    memset(&tmpl, 0, sizeof tmpl);
    tmpl.kind = JK_RESTORE;
    snprintf(tmpl.backup_id, sizeof tmpl.backup_id, "%s", backup_id);
    snprintf(tmpl.title_id, sizeof tmpl.title_id, "%s", meta.title_id);
    snprintf(tmpl.game_name, sizeof tmpl.game_name, "%s", meta.game_name);
    snprintf(tmpl.user_id, sizeof tmpl.user_id, "%s", target);
    snprintf(tmpl.save_title_id, sizeof tmpl.save_title_id, "%s", meta.save_title_id);
    snprintf(tmpl.platform, sizeof tmpl.platform, "%s", meta.platform);
    tmpl.restore_uid_valid = 1;
    tmpl.target_uid = uid;
    snprintf(tmpl.restore_user_token, sizeof tmpl.restore_user_token, "%s", target);
    tmpl.total = meta.size_bytes;
    char op_id[24];
    if (job_submit(&tmpl, op_id, err) != 0) return -1;
    {
        char det[260];
        snprintf(det, sizeof det, "{\"operation_id\":\"%s\",\"backup_id\":\"%s\",\"user_id\":\"%s\"}", op_id, backup_id, target);
        sg_log_add("info", "restore_queued", "Restore queued", det);
    }
    sbuf_puts(out, "{\"operation_id\":");
    sbuf_append_json_string(out, op_id);
    sbuf_puts(out, ",\"state\":\"queued\",\"backup_id\":");
    sbuf_append_json_string(out, backup_id);
    sbuf_puts(out, ",\"user_id\":");
    sbuf_append_json_string(out, target);
    sbuf_putc(out, '}');
    return 0;
}

int sg_engine_verify_backup(const char *backup_id, sbuf *out, sg_err *err) {
    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    sg_meta meta;
    if (gi >= 0) meta = g_backups[gi];
    pthread_mutex_unlock(&g_meta_lock);
    if (gi < 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(err, "E006", "backup_not_found", "Damaged backup", det);
        return -1;
    }
    sg_job tmpl;
    memset(&tmpl, 0, sizeof tmpl);
    tmpl.kind = JK_VERIFY;
    snprintf(tmpl.backup_id, sizeof tmpl.backup_id, "%s", backup_id);
    snprintf(tmpl.title_id, sizeof tmpl.title_id, "%s", meta.title_id);
    snprintf(tmpl.game_name, sizeof tmpl.game_name, "%s", meta.game_name);
    snprintf(tmpl.user_id, sizeof tmpl.user_id, "%s", meta.user_id);
    tmpl.total = meta.size_bytes;
    char op_id[24];
    if (job_submit(&tmpl, op_id, err) != 0) return -1;
    {
        char det[200];
        snprintf(det, sizeof det, "{\"operation_id\":\"%s\",\"backup_id\":\"%s\"}", op_id, backup_id);
        sg_log_add("info", "verify_queued", "Integrity check queued", det);
    }
    sbuf_puts(out, "{\"operation_id\":");
    sbuf_append_json_string(out, op_id);
    sbuf_puts(out, ",\"state\":\"queued\",\"backup_id\":");
    sbuf_append_json_string(out, backup_id);
    sbuf_putc(out, '}');
    return 0;
}

static void mirror_effective_path(const char *stored, const char *mount, const char *actual, char *out, size_t cap) {
    size_t ml = mount ? strlen(mount) : 0;
    if (ml > 0 && strncmp(stored, mount, ml) == 0 && (stored[ml] == '/' || stored[ml] == '\0')) {
        snprintf(out, cap, "%s%s", actual, stored + ml);
    } else {
        snprintf(out, cap, "%s", stored);
    }
}

static int repair_make_parent(const char *path) {
    char dir[760];
    snprintf(dir, sizeof dir, "%s", path);
    char *slash = strrchr(dir, '/');
    if (!slash) return -1;
    *slash = '\0';
    return sg_mkdir_p(dir, 0777);
}

/* Recreate missing/damaged copies of a verified local backup on their recorded targets.
 * Never touches the local payload or compat.sqlite; writes via a temporary file and verifies CRC32. */
int sg_engine_repair_mirrors(const char *backup_id, sbuf *out, sg_err *err) {
    char active_id[24] = "";
    if (job_active_id(active_id, sizeof active_id)) {
        char det[160];
        snprintf(det, sizeof det, "{\"active_operation_id\":\"%s\"}", active_id);
        sg_err_set(err, "E011", "operation_already_active", "Operation already active", det);
        return -1;
    }
    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    sg_meta meta;
    if (gi >= 0) meta = g_backups[gi];
    pthread_mutex_unlock(&g_meta_lock);
    if (gi < 0) {
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(err, "E006", "backup_not_found", "Damaged backup", det);
        return -1;
    }
    char payload[700];
    backup_paths(backup_id, NULL, 0, payload, sizeof payload, NULL, 0);
    if (!sg_is_file(payload)) {
        char det[180];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"payload_missing\"}", backup_id);
        sg_err_set(err, "E006", "backup_payload_missing", "Damaged backup", det);
        return -1;
    }
    char actual[65] = "";
    if (!meta.checksum[0] || sg_sha256_file(payload, actual) != 0 || strcasecmp(actual, meta.checksum) != 0) {
        char det[260];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"source_checksum_invalid\"}", backup_id);
        sg_err_set(err, "E005", "checksum_mismatch", "Integrity check failed", det);
        return -1;
    }
    char local_crc[9] = "";
    if (crc32_file_hex(payload, local_crc, NULL) != 0) {
        errno_to_sg(err, errno, "crc32");
        return -1;
    }
    sg_volume vols[24];
    int nv = sg_scan_volumes(vols, 24);
    const char *repaired[8], *already[8], *failed_dest[8], *failed_code[8];
    int nr = 0, na = 0, nf = 0;
    sbuf warnings;
    sbuf_init(&warnings);
    sbuf_putc(&warnings, '[');
    int nwarn = 0;
    /* A failed first copy has no mirror record yet. Reconstruct only canonical
     * destinations on connected drives, then use the same staged repair path. */
    for (int i = 0; i < meta.mirror_error_count; i++) {
        const char *dest = meta.mirror_error_destination[i];
        if (strcmp(dest, "m2") && strcmp(dest, "usb") && strcmp(dest, "internal")) continue;
        if (mirror_path_on_destination(&meta, dest_index(dest))) continue;
        sg_volume vol;
        if (!pick_volume(vols, nv, dest, &vol)) {
            failed_dest[nf] = dest;
            failed_code[nf++] = "E001";
            continue;
        }
        char path[512], json[512];
        snprintf(path, sizeof path, "%s/PS5SaveGuard/%s/%s/%s.zip", vol.path, meta.title_id, meta.user_id, backup_id);
        snprintf(json, sizeof json, "%s/PS5SaveGuard/%s/%s/%s.json", vol.path, meta.title_id, meta.user_id, backup_id);
        meta_add_mirror(&meta, dest, vol.path, path, json, local_crc, 0, NULL);
    }
    for (int mi = -1; mi < meta.extra_mirror_count; mi++) {
        if (mi < 0 && !meta.has_mirror) continue;
        const char *store_path = mi < 0 ? meta.mirror_path : meta.extra_mirrors[mi].path;
        const char *store_json = mi < 0 ? meta.mirror_metadata_path : meta.extra_mirrors[mi].metadata_path;
        const char *mdest = mi < 0 ? meta.mirror_destination : meta.extra_mirrors[mi].destination;
        const char *mmount = mi < 0 ? meta.mirror_mount : meta.extra_mirrors[mi].mount;
        if (!store_path[0] || !mdest[0]) continue;
        sg_volume mv;
        const char *code = NULL;
        if (!pick_volume(vols, nv, mdest, &mv)) {
            code = "E001";
        } else {
            char eff[760], effj[760], tmp[800];
            mirror_effective_path(store_path, mmount, mv.path, eff, sizeof eff);
            mirror_effective_path(store_json, mmount, mv.path, effj, sizeof effj);
            snprintf(tmp, sizeof tmp, "%s.sg_repair_tmp", eff);
            struct stat st;
            char have_crc[9] = "";
            int present_ok = stat(eff, &st) == 0 && crc32_file_hex(eff, have_crc, NULL) == 0 && strcasecmp(have_crc, local_crc) == 0;
            if (present_ok) {
                if (na < 8) already[na++] = mdest;
            } else {
                unlink(tmp);
                int ok = 0, copy_errno = 0;
                if (repair_make_parent(eff) != 0) copy_errno = errno ? errno : EIO;
                else if (sg_copy_file(payload, tmp, 0644, NULL) != 0) copy_errno = errno ? errno : EIO;
                else {
                    char tcrc[9] = "";
                    if (crc32_file_hex(tmp, tcrc, NULL) != 0 || strcasecmp(tcrc, local_crc) != 0) {
                        unlink(tmp);
                        code = "E005";
                    } else if (rename(tmp, eff) != 0) {
                        copy_errno = errno ? errno : EIO;
                        unlink(tmp);
                    } else {
                        ok = 1;
                    }
                }
                if (!ok && !code) {
                    code = copy_errno == ENOSPC ? "E002" : (copy_errno == EROFS || copy_errno == ENOENT || copy_errno == ENODEV || copy_errno == ENOTDIR ? "E009" : "E099");
                } else if (ok) {
                    if (nr < 8) repaired[nr++] = mdest;
                }
            }
            if (!code) {
                if (mi < 0) {
                    meta.mirror_verified = 1;
                    snprintf(meta.mirror_crc32, sizeof meta.mirror_crc32, "%s", local_crc);
                    snprintf(meta.mirror_mount, sizeof meta.mirror_mount, "%s", mv.path);
                    snprintf(meta.mirror_path, sizeof meta.mirror_path, "%s", eff);
                    snprintf(meta.mirror_metadata_path, sizeof meta.mirror_metadata_path, "%s", effj);
                } else {
                    meta.extra_mirrors[mi].verified = 1;
                    snprintf(meta.extra_mirrors[mi].crc32, sizeof meta.extra_mirrors[mi].crc32, "%s", local_crc);
                    snprintf(meta.extra_mirrors[mi].mount, sizeof meta.extra_mirrors[mi].mount, "%s", mv.path);
                    snprintf(meta.extra_mirrors[mi].path, sizeof meta.extra_mirrors[mi].path, "%s", eff);
                    snprintf(meta.extra_mirrors[mi].metadata_path, sizeof meta.extra_mirrors[mi].metadata_path, "%s", effj);
                }
            }
        }
        if (code) {
            if (nf < 8) { failed_dest[nf] = mdest; failed_code[nf] = code; nf++; }
            char msg[360];
            snprintf(msg, sizeof msg, "Could not repair console copy on %s (%s)", mdest, code);
            append_json_str_item(&warnings, &nwarn, msg);
        }
    }
    /* Keep failed_dest pointers stable when compacting the error list. */
    char pending[8][16];
    for (int i = 0; i < nf; i++) {
        snprintf(pending[i], sizeof pending[i], "%s", failed_dest[i]);
        failed_dest[i] = pending[i];
    }
    int left = 0;
    for (int i = 0; i < meta.mirror_error_count; i++) {
        const char *dest = meta.mirror_error_destination[i];
        int fixed = 0;
        for (int k = 0; k < nr; k++) if (!strcmp(repaired[k], dest)) fixed = 1;
        for (int k = 0; k < na; k++) if (!strcmp(already[k], dest)) fixed = 1;
        if (fixed) continue;
        if (left != i) {
            memcpy(meta.mirror_error_destination[left], dest, sizeof meta.mirror_error_destination[left]);
            memcpy(meta.mirror_error_code[left], meta.mirror_error_code[i], sizeof meta.mirror_error_code[left]);
        }
        left++;
    }
    meta.mirror_error_count = left;
    if (update_meta_copy(&meta) != 0) {
        sbuf_free(&warnings);
        sg_err_set(err, "E099", "internal_error", "Could not save mirror metadata", NULL);
        return -1;
    }
    /* Refresh metadata files next to every reachable copy after the local meta was rewritten.
     * A metadata failure makes the result partial instead of claiming the copy is fully repaired. */
    int meta_failed = 0;
    if (nr > 0 || na > 0) {
        char local_meta[700];
        backup_paths(backup_id, NULL, 0, NULL, 0, local_meta, sizeof local_meta);
        for (int mi = -1; mi < meta.extra_mirror_count; mi++) {
            if (mi < 0 && !meta.has_mirror) continue;
            const char *dest = mi < 0 ? meta.mirror_destination : meta.extra_mirrors[mi].destination;
            const char *jpath = mi < 0 ? meta.mirror_metadata_path : meta.extra_mirrors[mi].metadata_path;
            int touched = 0;
            for (int k = 0; k < nr; k++) if (strcmp(repaired[k], dest) == 0) touched = 1;
            for (int k = 0; k < na; k++) if (strcmp(already[k], dest) == 0) touched = 1;
            if (!touched || !jpath[0]) continue;
            if (sg_copy_file(local_meta, jpath, 0644, NULL) != 0) {
                char wmsg[360];
                snprintf(wmsg, sizeof wmsg, "Could not update metadata on %s (%s)", dest, strerror(errno));
                append_json_str_item(&warnings, &nwarn, wmsg);
                if (nf < 8) { failed_dest[nf] = dest; failed_code[nf] = "E099"; nf++; }
                if (mi < 0) meta.mirror_verified = 0; else meta.extra_mirrors[mi].verified = 0;
                meta_failed = 1;
            }
        }
    }
    if (meta_failed && update_meta_copy(&meta) != 0)
        append_json_str_item(&warnings, &nwarn, "Could not save mirror metadata");
    sbuf_putc(&warnings, ']');
    {
        char det[700], msg[300];
        snprintf(msg, sizeof msg, "Backup copies repaired for %s", backup_id);
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"repaired\":%d,\"already_ok\":%d,\"failed\":%d}", backup_id, nr, na, nf);
        sbuf_puts(out, "{\"backup_id\":");
        sbuf_append_json_string(out, backup_id);
        sbuf_printf(out, ",\"ok\":%s,\"repaired_count\":%d,\"repaired\":[", !nf && !left ? "true" : "false", nr);
        for (int i = 0; i < nr; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, repaired[i]); }
        sbuf_puts(out, "],\"already_ok\":[");
        for (int i = 0; i < na; i++) { if (i) sbuf_putc(out, ','); sbuf_append_json_string(out, already[i]); }
        sbuf_puts(out, "],\"failed\":[");
        for (int i = 0; i < nf; i++) {
            if (i) sbuf_putc(out, ',');
            sbuf_puts(out, "{\"destination\":"); sbuf_append_json_string(out, failed_dest[i]);
            sbuf_puts(out, ",\"error_code\":"); sbuf_append_json_string(out, failed_code[i]); sbuf_putc(out, '}');
        }
        sbuf_puts(out, "],\"warnings\":");
        sbuf_puts(out, warnings.data ? warnings.data : "[]");
        sbuf_putc(out, '}');
        sg_log_add(nf ? "warning" : "info", nf ? "mirror_repair_failed" : "mirror_repaired", msg, det);
    }
    sbuf_free(&warnings);
    return 0;
}

int sg_engine_operation_active(void) {
    char active_id[24] = "";
    return job_active_id(active_id, sizeof active_id);
}

int sg_engine_delete_backup(const char *backup_id, sbuf *out, sg_err *err) {
    sg_meta meta;
    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    if (gi < 0) {
        pthread_mutex_unlock(&g_meta_lock);
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(err, "E006", "backup_not_found", "Damaged backup", det);
        return -1;
    }
    meta = g_backups[gi];
    if (meta.protected_) {
        pthread_mutex_unlock(&g_meta_lock);
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"protected\"}", backup_id);
        sg_err_set(err, "E013", "backup_protected", "Access denied", det);
        return -1;
    }
    char active_id[24] = "";
    if (job_active_id(active_id, sizeof active_id)) {
        pthread_mutex_unlock(&g_meta_lock);
        char det[160];
        snprintf(det, sizeof det, "{\"active_operation_id\":\"%s\"}", active_id);
        sg_err_set(err, "E011", "operation_already_active", "Operation already active", det);
        return -1;
    }
    char dir[600];
    backup_paths(backup_id, dir, sizeof dir, NULL, 0, NULL, 0);
    if (sg_remove_tree(dir) != 0) {
        pthread_mutex_unlock(&g_meta_lock);
        sg_err_set(err, "E099", "internal_error", "Could not remove backup", NULL);
        return -1;
    }
    sbuf warnings;
    sbuf_init(&warnings);
    sbuf_putc(&warnings, '[');
    int nwarn = 0;
    {
        const char *paths[10]; int pn = 0;
        if (meta.has_mirror) { paths[pn++] = meta.mirror_path; paths[pn++] = meta.mirror_metadata_path; }
        for (int x = 0; x < meta.extra_mirror_count; x++) { paths[pn++] = meta.extra_mirrors[x].path; paths[pn++] = meta.extra_mirrors[x].metadata_path; }
        for (int p = 0; p < pn; p++) {
            const char *path = paths[p];
            if (!path[0]) continue;
            if (unlink(path) != 0 && errno != ENOENT) {
                char wmsg[700], det[900], elog[260];
                snprintf(wmsg, sizeof wmsg, "Could not remove console copy (%s): %s", path, strerror(errno));
                append_json_str_item(&warnings, &nwarn, wmsg);
                snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"path\":\"%s\"}", backup_id, path);
                snprintf(elog, sizeof elog, "Could not remove console copy (%s)", path);
                sg_log_add("warning", "mirror_delete_failed", elog, det);
            }
        }
    }
    for (int i = gi; i < g_nbackups - 1; i++) g_backups[i] = g_backups[i + 1];
    g_nbackups--;
    pthread_mutex_unlock(&g_meta_lock);
    sbuf_putc(&warnings, ']');
    {
        char det[260];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"title_id\":\"%s\",\"user_id\":\"%s\"}",
                 backup_id, meta.title_id, meta.user_id);
        sg_log_add("info", "backup_deleted", "Backup deleted", det);
    }
    sbuf_puts(out, "{\"backup_id\":");
    sbuf_append_json_string(out, backup_id);
    sbuf_puts(out, ",\"deleted\":true,\"warnings\":");
    sbuf_puts(out, warnings.data ? warnings.data : "[]");
    sbuf_putc(out, '}');
    sbuf_free(&warnings);
    return 0;
}

int sg_engine_protect_backup(const char *backup_id, int protected_flag, sbuf *out, sg_err *err) {
    pthread_mutex_lock(&g_meta_lock);
    int gi = meta_find_locked(backup_id);
    if (gi < 0) {
        pthread_mutex_unlock(&g_meta_lock);
        char det[160];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"reason\":\"not_found\"}", backup_id);
        sg_err_set(err, "E006", "backup_not_found", "Damaged backup", det);
        return -1;
    }
    sg_meta m = g_backups[gi];
    m.protected_ = protected_flag ? 1 : 0;
    if (meta_persist_locked(&m) != 0) {
        pthread_mutex_unlock(&g_meta_lock);
        sg_err_set(err, "E099", "internal_error", "Could not save metadata", NULL);
        return -1;
    }
    g_backups[gi] = m;
    pthread_mutex_unlock(&g_meta_lock);
    {
        char det[200];
        snprintf(det, sizeof det, "{\"backup_id\":\"%s\",\"protected\":%s}", backup_id, protected_flag ? "true" : "false");
        sg_log_add("info", "backup_protection_changed", "Deletion protection changed", det);
    }
    meta_api_json(out, &m);
    return 0;
}

/* ------------------------------------------------------------------ */
/* automatic sessions                                                  */
/* ------------------------------------------------------------------ */

void sg_engine_on_session_start(const char *title_id) {
    char name[256];
    game_name_for(title_id, name, sizeof name);
    pthread_mutex_lock(&g_session_lock);
    g_session_active = 1;
    snprintf(g_session_title, sizeof g_session_title, "%s", title_id);
    g_session_started_ts = sg_now_ts();
    pthread_mutex_unlock(&g_session_lock);
    char det[400];
    snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"name\":\"%s\"}", title_id, name);
    char msg[400];
    snprintf(msg, sizeof msg, "Game started: %s (%s)", name, title_id);
    sg_log_add("info", "game_started", msg, det);
}

void sg_engine_on_session_end(const char *title_id_in, long long session_seconds, const char *reason) {
    char title_id[64];
    normalize_title(title_id_in, title_id);
    const char *reason_s = reason && reason[0] ? reason : "exit";
    int minutes = (int)((session_seconds + 30) / 60);
    if (minutes < 0) minutes = 0;
    pthread_mutex_lock(&g_session_lock);
    g_session_active = 0;
    g_session_title[0] = '\0';
    pthread_mutex_unlock(&g_session_lock);
    {
        char det[400], msg[400];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"%s\",\"session_seconds\":%lld,\"session_minutes\":%d}",
                 title_id, reason_s, session_seconds, minutes);
        snprintf(msg, sizeof msg, "Game ended: %s after %lld s (%s)", title_id, session_seconds, reason_s);
        sg_log_add("info", "game_ended", msg, det);
    }
    sg_config cfg;
    sg_config_copy(&cfg);
    if (!cfg.enabled) {
        char det[200];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"disabled\"}", title_id);
        sg_log_add("info", "auto_backup_skipped", "Automatic backup skipped because the service is disabled", det);
        return;
    }
    if (g_paused) {
        char det[200];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"paused\"}", title_id);
        sg_log_add("info", "auto_backup_skipped", "Automatic backup skipped while paused", det);
        return;
    }
    const char *gate_name = "backup_on_game_exit";
    int gate = cfg.backup_on_game_exit;
    if (strcmp(reason_s, "switch") == 0) {
        gate_name = "backup_on_game_switch";
        gate = cfg.backup_on_game_switch;
    } else if (strcmp(reason_s, "crash") == 0) {
        gate_name = "backup_on_crash";
        gate = cfg.backup_on_crash;
    }
    if (!gate) {
        char det[300];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"rule_disabled\",\"setting\":\"%s\"}", title_id, gate_name);
        sg_log_add("info", "auto_backup_skipped", "Automatic backup skipped because the rule is disabled", det);
        return;
    }
    if (excluded_title(&cfg, title_id)) {
        char det[220];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"excluded\"}", title_id);
        sg_log_add("info", "auto_backup_skipped", "Automatic backup skipped for excluded game", det);
        return;
    }
    long long min_seconds = (long long)cfg.minimum_playtime_minutes * 60;
    if (session_seconds < min_seconds) {
        char det[260], msg[300];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"session_seconds\":%lld,\"minimum_seconds\":%lld}",
                 title_id, session_seconds, min_seconds);
        snprintf(msg, sizeof msg, "Skipped automatic backup for %s: played %lld s, minimum %lld s",
                 title_id, session_seconds, min_seconds);
        sg_log_add("info", "playtime_below_minimum", msg, det);
        return;
    }
    sg_game_entry *games = NULL;
    int ng = 0;
    sg_save *saves = NULL;
    int ns = 0;
    build_games(&games, &ng, &saves, &ns);
    sg_game_entry game;
    if (!find_game(games, ng, title_id, &game)) {
        sg_log_add("warning", "auto_backup_failed", "Game missing from automatic backup catalog", NULL);
        free(games);
        sg_free_saves(saves);
        return;
    }
    if (excluded_title(&cfg, game.title_id) || excluded_title(&cfg, game.save_title_id)) {
        char det[220];
        snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"excluded\"}", game.title_id);
        sg_log_add("info", "auto_backup_skipped", "Automatic backup skipped for excluded game", det);
        free(games);
        sg_free_saves(saves);
        return;
    }
    sg_job tmpl;
    memset(&tmpl, 0, sizeof tmpl);
    tmpl.kind = JK_BACKUP;
    tmpl.auto_users = 1;
    tmpl.only_changed = cfg.only_changed_saves;
    tmpl.notify = 1;
    tmpl.target_count = 0;
    tmpl.session_minutes = minutes;
    tmpl.session_seconds = session_seconds;
    snprintf(tmpl.title_id, sizeof tmpl.title_id, "%s", game.title_id);
    snprintf(tmpl.save_title_id, sizeof tmpl.save_title_id, "%s", game.save_title_id);
    snprintf(tmpl.game_name, sizeof tmpl.game_name, "%s", game.name);
    snprintf(tmpl.platform, sizeof tmpl.platform, "%s", game.platform);
    snprintf(tmpl.game_version, sizeof tmpl.game_version, "%s", game.game_version);
    snprintf(tmpl.backup_type, sizeof tmpl.backup_type, "automatic");
    snprintf(tmpl.trigger, sizeof tmpl.trigger, "%s",
             strcmp(reason_s, "switch") == 0 ? "game_switch" : (strcmp(reason_s, "crash") == 0 ? "game_crash" : "game_exit"));
    sg_err err;
    sg_err_clear(&err);
    char op_id[24];
    char trigger_s[24];
    snprintf(trigger_s, sizeof trigger_s, "%s", tmpl.trigger);
    if (job_submit(&tmpl, op_id, &err) != 0) {
        if (strcmp(err.code, "E011") == 0) {
            if (auto_backup_defer(&tmpl)) {
                char det[260];
                snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"busy\",\"deferred\":true}", game.title_id);
                char msg[300];
                snprintf(msg, sizeof msg, "Deferred automatic backup for %s until the worker is free", game.name);
                sg_log_add("warning", "auto_backup_deferred", msg, det);
            } else {
                char det[240];
                snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"reason\":\"deferred_queue_full\"}", game.title_id);
                char msg[300];
                snprintf(msg, sizeof msg, "Skipped automatic backup for %s: deferred queue full", game.name);
                sg_log_add("warning", "auto_backup_skipped_busy", msg, det);
            }
        } else {
            char det[260];
            snprintf(det, sizeof det, "{\"title_id\":\"%s\",\"error_code\":\"%s\"}", game.title_id, err.code);
            sg_log_add("error", "auto_backup_failed", "Could not start automatic backup", det);
        }
    } else {
        char det[320], msg[400];
        snprintf(det, sizeof det, "{\"operation_id\":\"%s\",\"title_id\":\"%s\",\"trigger\":\"%s\",\"session_seconds\":%lld}",
                 op_id, game.title_id, trigger_s, session_seconds);
        snprintf(msg, sizeof msg, "Automatic backup for %s after %s", game.name, reason_s);
        sg_log_add("info", "auto_backup_queued", msg, det);
    }
    free(games);
    sg_free_saves(saves);
}

/* ------------------------------------------------------------------ */
/* init                                                                */
/* ------------------------------------------------------------------ */

void sg_engine_init(void) {
    meta_init_dirs();
    sg_gamedb_init();
    sg_restore_recover();
    state_load();
    load_backups_from_disk();
    if (import_mirrors_locked(NULL, NULL) > 0) state_save_locked();
    {
        const char *probes[4] = {"/data", "/mnt/ext1", "/mnt/usb0", "/mnt/ext0"};
        for (int i = 0; i < 4; i++) {
            struct statvfs vfs;
            errno = 0;
            int rc = statvfs(probes[i], &vfs);
            int e = errno;
            char det[400];
            long long tot = rc == 0 ? vfs_total_bytes(&vfs) : -1;
            long long fre = rc == 0 ? vfs_free_bytes(&vfs) : -1;
            snprintf(det, sizeof det,
                     "{\"path\":\"%s\",\"rc\":%d,\"errno\":%d,\"total\":%lld,\"free\":%lld,\"bsize\":%lu}",
                     probes[i], rc, e, tot, fre, rc == 0 ? (unsigned long)vfs.f_bsize : 0UL);
            sg_log_add("debug", "volume_probe", "Startup drive check", det);
        }
    }
    g_started_ts = sg_now_ts();
    sg_iso_time(g_started_ts, g_started_iso);
    g_started_iso_set = 1;
    pthread_t th;
    if (pthread_create(&th, NULL, job_worker, NULL) == 0) pthread_detach(th);
    else sg_log_add("error", "worker_start_failed", "Could not start worker thread", NULL);
}
