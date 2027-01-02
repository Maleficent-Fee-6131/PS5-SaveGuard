/* Play activity watcher for SaveGuard Agent (MIT). */
#ifndef SG_ACTIVITY_H
#define SG_ACTIVITY_H

#include "sg_common.h"
#include <string.h>

/* The GUI is installed under SaveGuard's own application title. It can use
 * CPU like any foreground app, so it is never a game session. */
#define SG_ACTIVITY_SELF_TITLE_ID "PPSA99187"

static inline int sg_activity_title_trackable(const char *s) {
    if (!s) return 0;
    for (int i = 0; i < 4; i++)
        if (s[i] < 'A' || s[i] > 'Z') return 0;
    for (int i = 4; i < 9; i++)
        if (s[i] < '0' || s[i] > '9') return 0;
    if (s[9] != '\0') return 0;
    return strncmp(s, "NPXS", 4) != 0 && strcmp(s, SG_ACTIVITY_SELF_TITLE_ID) != 0;
}

typedef void (*sg_activity_start_cb)(const char *title_id);
typedef void (*sg_activity_end_cb)(const char *title_id, long long session_seconds, const char *reason);

/* Loads persisted totals, starts the background watcher thread. */
void sg_activity_start(void);

/* Callbacks are invoked from the watcher thread (reason: "exit" or "switch"). */
void sg_activity_set_callbacks(sg_activity_start_cb on_start, sg_activity_end_cb on_end);

/* JSON object: {"now_ts":..,"current_title":"..","titles":[...]} */
int sg_activity_json(sbuf *out);

/* Currently running game (empty string when none). */
void sg_activity_current(char out[16]);

/* True when the given title is the title currently being played. */
int sg_activity_is_running(const char *title);

#endif
