/* Host test for the activity filter and callbacks. No console access. */
#include <assert.h>
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../payload/src/sg_activity.c"

int klog_printf(const char *fmt, ...) { (void)fmt; return 0; }

typedef struct { pid_t pid; const char *title; uint64_t runtime; int stopped; } fake_proc;
static fake_proc fake_procs[8];
static int fake_count;

int sysctl(int *name, unsigned int namelen, void *oldp, size_t *oldlenp, const void *newp, size_t newlen) {
    (void)name; (void)namelen; (void)newp; (void)newlen;
    size_t bytes = (size_t)fake_count * sizeof(struct kinfo_proc);
    if (!oldp) { *oldlenp = bytes; return 0; }
    if (*oldlenp < bytes) { errno = ENOMEM; return -1; }
    struct kinfo_proc *out = (struct kinfo_proc *)oldp;
    for (int i = 0; i < fake_count; i++) {
        memset(&out[i], 0, sizeof out[i]);
        out[i].ki_structsize = (int)sizeof out[i];
        out[i].ki_pid = fake_procs[i].pid;
        out[i].ki_runtime = fake_procs[i].runtime;
        out[i].ki_stat = fake_procs[i].stopped ? SSTOP : 1;
    }
    *oldlenp = bytes;
    return 0;
}

int sceKernelGetAppInfo(pid_t pid, sg_app_info_t *info) {
    for (int i = 0; i < fake_count; i++) {
        if (fake_procs[i].pid == pid) {
            memset(info, 0, sizeof *info);
            memcpy(info->title_id, fake_procs[i].title, 9);
            return 0;
        }
    }
    return -1;
}

static int starts, ends;
static char last_start[16], last_end[16], last_reason[16];
static long long last_secs;
static void on_start(const char *title) { starts++; snprintf(last_start, sizeof last_start, "%s", title); }
static void on_end(const char *title, long long secs, const char *reason) {
    ends++; snprintf(last_end, sizeof last_end, "%s", title); snprintf(last_reason, sizeof last_reason, "%s", reason);
    last_secs = secs;
}

static void set_procs(const char *first, uint64_t first_us, const char *second, uint64_t second_us) {
    fake_count = 0;
    if (first) fake_procs[fake_count++] = (fake_proc){1001, first, first_us, 0};
    if (second) fake_procs[fake_count++] = (fake_proc){1002, second, second_us, 0};
}

int main(void) {
    assert(sg_activity_title_trackable("PPSA10001"));
    assert(sg_activity_title_trackable("CUSA10001"));
    assert(!sg_activity_title_trackable(SG_ACTIVITY_SELF_TITLE_ID));
    assert(!sg_activity_title_trackable("NPXS40087"));
    assert(!sg_activity_title_trackable("PPSA1000"));
    assert(!sg_activity_title_trackable("ppsa10001"));
    assert(!sg_activity_title_trackable("PPSA10001x"));
    assert(!sg_activity_title_trackable(NULL));

    proc_item items[4];
    set_procs("PPSA99187", 99, "PPSA10001", 10);
    fake_procs[fake_count++] = (fake_proc){1003, "NPXS40087", 99, 0};
    assert(list_title_procs(items, 4) == 1);
    assert(!strcmp(items[0].title_id, "PPSA10001"));
    set_procs("PPSA99187", 99, NULL, 0);
    assert(list_title_procs(items, 4) == 0);

    g_count = 0;
    assert(find_or_create_locked("PPSA99187") == NULL);
    assert(g_count == 0);
    assert(find_or_create_locked("PPSA10001") != NULL);
    assert(g_count == 1);

    sg_mkdir_p(SG_DATA_DIR, 0777);
    FILE *f = fopen(ACT_FILE, "w");
    assert(f != NULL);
    fputs("PPSA99187 9 120 1700000000\nPPSA10001 2 40 1700000001\nNPXS40087 4 30 1700000002\n", f);
    fclose(f);
    g_count = 0;
    load_state_locked();
    assert(g_count == 1 && !strcmp(g_entries[0].title_id, "PPSA10001"));

    /* Also guard against a legacy entry that reaches memory by another route. */
    g_count = 2;
    memset(g_entries, 0, sizeof g_entries);
    snprintf(g_entries[0].title_id, sizeof g_entries[0].title_id, "PPSA99187");
    g_entries[0].launches = 9; g_entries[0].total_seconds = 120;
    snprintf(g_entries[1].title_id, sizeof g_entries[1].title_id, "PPSA10001");
    g_entries[1].launches = 2; g_entries[1].total_seconds = 40;
    sbuf out;
    sbuf_init(&out);
    assert(sg_activity_json(&out) == 0);
    assert(!strstr(out.data, "PPSA99187") && strstr(out.data, "PPSA10001"));
    sbuf_free(&out);
    save_state_locked();
    f = fopen(ACT_FILE, "r");
    assert(f != NULL);
    char saved[256] = {0};
    assert(fread(saved, 1, sizeof saved - 1, f) > 0);
    fclose(f);
    assert(!strstr(saved, "PPSA99187") && strstr(saved, "PPSA10001"));

    /* Real watcher callbacks: own GUI plus a game does not create a session,
     * and closing the game ends the real session. */
    memset(g_entries, 0, sizeof g_entries);
    g_count = 0;
    g_current[0] = '\0';
    g_no_pick = 0;
    g_initialized = 1;
    sg_activity_set_callbacks(on_start, on_end);
    set_procs("PPSA10001", 1000000, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 0 && !strcmp(last_start, "PPSA10001"));
    set_procs("PPSA10001", 3000000, "PPSA99187", 9000000);
    act_detect();
    assert(starts == 1 && ends == 0 && !strcmp(g_current, "PPSA10001"));
    set_procs("PPSA99187", 10000000, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 1 && !strcmp(last_end, "PPSA10001") && !strcmp(last_reason, "exit"));
    assert(last_secs >= 0);
    set_procs("PPSA99187", 20000000, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 1 && !g_current[0]);

    /* One low-CPU poll of a still-running game is not an exit. Resume keeps
     * the same session; two consecutive quiet polls close it. */
    starts = ends = 0;
    g_current[0] = '\0';
    set_procs("PPSA10001", 5000000, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 0);
    usleep(3000);
    set_procs("PPSA10001", 5000001, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 0 && g_no_pick == 1 && !strcmp(g_current, "PPSA10001"));
    usleep(3000);
    set_procs("PPSA10001", 7000000, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 0 && g_no_pick == 0 && !strcmp(g_current, "PPSA10001"));
    usleep(3000);
    set_procs("PPSA10001", 7000001, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 0 && g_no_pick == 1);
    usleep(3000);
    set_procs("PPSA10001", 7000002, NULL, 0);
    act_detect();
    assert(starts == 1 && ends == 1 && !strcmp(last_end, "PPSA10001") && !g_current[0]);

    /* Same title restarted with a new PID is a new session. A stopped game
     * ends and starts again when it resumes. */
    starts = ends = 0;
    set_procs("PPSA10001", 9000000, NULL, 0);
    fake_procs[0].pid = 2001;
    act_detect();
    assert(starts == 1 && ends == 0);
    usleep(3000);
    set_procs("PPSA10001", 10000000, NULL, 0);
    fake_procs[0].pid = 2002;
    act_detect();
    assert(starts == 2 && ends == 1 && !strcmp(last_reason, "switch"));
    fake_procs[0].stopped = 1;
    usleep(3000);
    act_detect();
    assert(starts == 2 && ends == 2 && !strcmp(last_reason, "exit"));
    usleep(3000);
    fake_procs[0].stopped = 0;
    fake_procs[0].runtime += 1000000;
    act_detect();
    assert(starts == 3 && ends == 2 && !strcmp(last_start, "PPSA10001"));

    puts("activity host tests OK");
    return 0;
}
