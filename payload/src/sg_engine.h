/* SaveGuard Engine on the PS5: repository, jobs, backups, restore, verify, retention (MIT). */
#ifndef SG_ENGINE_H
#define SG_ENGINE_H

#include "sg_common.h"
#include "sg_meta.h"
#include "sg_json.h"

typedef struct {
    char code[8];
    char message_key[64];
    char message[300];
    char details[1024]; /* JSON object text including braces, or "" */
    int http_status;
} sg_err;

void sg_err_clear(sg_err *e);
void sg_err_set(sg_err *e, const char *code, const char *message_key, const char *message, const char *details_json);

/* Lifecycle: call after sg_config_init / sg_log_init. Starts the job worker thread. */
void sg_engine_init(void);

/* Automatic backup hooks called by the activity watcher. */
void sg_engine_on_session_start(const char *title_id);
void sg_engine_on_session_end(const char *title_id, long long session_seconds, const char *reason);

/* RPC result builders / actions. Return 0 on success, -1 with err set. */
int sg_engine_status_json(sbuf *out);
int sg_engine_version_json(sbuf *out);
int sg_engine_capabilities_json(sbuf *out);
int sg_engine_storage_json(sbuf *out);
int sg_engine_games_json(sbuf *out);
int sg_engine_backups_json(const char *title_id, const char *user_id, const char *integrity,
                           int protected_filter, const char *destination, const char *backup_type,
                           int limit, int offset, sbuf *out);

int sg_engine_create_backup(const char *title_id, const char *user_id,
                            const jval *user_ids_array, const char *note,
                            int notify, sbuf *out, sg_err *err);
int sg_engine_restore_backup(const char *backup_id, const char *user_id, sbuf *out, sg_err *err);
int sg_engine_verify_backup(const char *backup_id, sbuf *out, sg_err *err);
int sg_engine_delete_backup(const char *backup_id, sbuf *out, sg_err *err);
int sg_engine_repair_mirrors(const char *backup_id, sbuf *out, sg_err *err);
int sg_engine_operation_active(void);
void sg_save_io_lock(void);
void sg_save_io_unlock(void);
int sg_engine_protect_backup(const char *backup_id, int protected_flag, sbuf *out, sg_err *err);
int sg_engine_progress_json(const char *operation_id, int limit, sbuf *out, sg_err *err);
int sg_engine_set_paused(int paused, sbuf *out);
int sg_engine_import_backups(sbuf *out, sg_err *err);

#endif
