/* Event log (RAM ring + JSONL file) for SaveGuard Agent (MIT). */
#ifndef SG_LOG_H
#define SG_LOG_H

#include "sg_common.h"

void sg_log_init(void);
void sg_log_set_enabled(int enabled);
void sg_log_add(const char *level, const char *event, const char *message, const char *details_json);
int sg_logs_query_json(sbuf *out, const char *level, const char *since_iso, const char *event, int limit);

#define LOG_DEBUG(e, msg) sg_log_add("debug", e, msg, NULL)
#define LOG_INFO(e, msg) sg_log_add("info", e, msg, NULL)
#define LOG_WARN(e, msg) sg_log_add("warning", e, msg, NULL)
#define LOG_ERROR(e, msg) sg_log_add("error", e, msg, NULL)

#endif
