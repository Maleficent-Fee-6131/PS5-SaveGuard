/* Offline game database + regional compatibility helpers for SaveGuard Agent (MIT). */
#ifndef SG_GAMEDB_H
#define SG_GAMEDB_H

#include "sg_common.h"
#include "sg_json.h"

#define SG_GAMEDB_DIR "/data/PS5SaveGuard/gamedb"
#define SG_GAMEDB_PATH SG_GAMEDB_DIR "/games.db"
#define SG_GAMEDB_ALT_PATH SG_GAMEDB_DIR "/saveguard_gamedb.sqlite"
#define SG_GAMEDB_COMPAT_PATH SG_GAMEDB_DIR "/compat.sqlite"
#define SG_GAMEDB_UPDATE_PATH SG_GAMEDB_DIR "/games.db.new"
#define SG_GAMEDB_COVERS_DIR "/data/PS5SaveGuard/covers"

typedef struct {
    int game_id;
    int release_id;
    int primary;
    char title_id[32];
    char title_id_full[40];
    char platform[16];
    char region_raw[16];
    char region[16];
    char content_id[128];
    char publisher_id[24];
    char name[256];
    char edition[64];
    char kind[32];
    char game_key[64];
    char canonical_name[256];
} sg_db_release;

/* Open the read-only game database if present; safe to call at startup. */
void sg_gamedb_init(void);
/* Close and reopen the database (after replacing the file on disk). */
int sg_gamedb_reload(void);
int sg_gamedb_install_update_file(const char *new_path, sbuf *out, char *errdet, size_t errcap);
int sg_gamedb_available(void);

/* RPC JSON builders (return 0 on success, -1 when the database is unavailable). */
int sg_gamedb_info_json(sbuf *out);
int sg_gamedb_search_json(const char *query, const char *platform, const char *region,
                          const char *kind, int limit, int offset, sbuf *out);
int sg_gamedb_game_json(const char *title_id, sbuf *out);
int sg_gamedb_variants_json(const char *title_id, int limit, int offset, sbuf *out);
int sg_gamedb_check_reregion_json(const char *source_title_id, const char *target_title_id,
                                  const char *tested_game_version, sbuf *out);
/* Pair guard for native re-region: requires both releases in the DB, same canonical game and same
 * platform, and different Title IDs. Returns 1 when allowed, 0 otherwise with a short reason. */
int sg_gamedb_can_reregion(const char *source_title_id, const char *target_title_id,
                           char *reason, size_t reason_cap);
int sg_gamedb_set_compat(const char *source_title_id, const char *target_title_id, const char *status,
                         const char *tested_game_version, const char *edition, const char *required_dlc,
                         const char *limitations, const char *source, const char *tested_at,
                         int user_confirmed, const char *notes, sbuf *out);
int sg_gamedb_compat_list_json(const char *title_id, sbuf *out);
int sg_gamedb_compat_sync_export_json(long long after_id, sbuf *out);
int sg_gamedb_compat_sync_apply_json(long long revision, const jval *accepted, const jval *entries, sbuf *out);

/* Cover lookup: reads /data/PS5SaveGuard/covers/<title>.jpg|png first, then the DB blob
 * (better-quality cover for that title, then a canonical game cover, then the placeholder).
 * Returns 1 when an image was returned (malloc'd *data, caller frees), 0 when none. */
int sg_gamedb_cover(const char *title_id, unsigned char **data, unsigned int *len, char mime[24]);
int sg_gamedb_has_cover(const char *title_id);
int sg_gamedb_clear_cover_cache(sbuf *out);

/* Append extra fields (without closing brace) to a get_games entry object. */
void sg_gamedb_append_game_fields(sbuf *out, const char *title_id);

#endif
