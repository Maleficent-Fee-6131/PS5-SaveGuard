/* Configuration (config.json) for SaveGuard Agent (MIT). */
#ifndef SG_CONFIG_H
#define SG_CONFIG_H

#include "sg_common.h"
#include "sg_json.h"

#define SG_EXCLUDED_MAX 128

typedef struct {
    int config_version;
    int enabled;
    char language[8];
    int minimum_playtime_minutes;
    char backup_destination[16];
    char backup_destinations[4][16];
    int backup_destinations_count;
    char fallback_destination[16];
    int fallback_enabled;
    int backup_on_game_exit;
    int backup_on_game_switch;
    int backup_on_crash;
    int only_changed_saves;
    int max_versions;
    int keep_weekly_backup;
    int keep_monthly_backup;
    int compression;
    int verify_integrity;
    char notifications[16];
    char excluded_games[SG_EXCLUDED_MAX][40];
    int excluded_count;
    int logging;
    char update_url[400];
    char compat_sync_url[400];
} sg_config;

void sg_config_init(void);
void sg_config_copy(sg_config *out);
void sg_config_json(const sg_config *c, sbuf *out);
int sg_config_revision(void);
int sg_config_warnings_count(void);
void sg_config_warnings_json(sbuf *out);
void sg_config_last_reload(char out[32]);
int sg_config_reload_if_changed(void);

/* Apply a strict patch (full=0) or a complete configuration (full=1).
 * Returns 0 on success; -1 on validation errors (JSON array of
 * {field, reason, message} written to errors_json); -2 on I/O error. */
int sg_config_apply(const jval *source, int full, sbuf *errors_json);

#endif
