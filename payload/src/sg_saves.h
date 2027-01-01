/* Save / app / volume / archive / restore operations for SaveGuard Agent (MIT). */
#ifndef SG_SAVES_H
#define SG_SAVES_H

#include "sg_common.h"

typedef struct {
    char title_id[32];
    uint32_t uid;
    char user_key[24];
    char path[256];
    long long size;
    long long mtime;
    char kind[8];
    char platform[8];
} sg_save;

typedef struct {
    char title_id[32];
    char name[256];
    char platform[8];
    char game_version[64];
    char save_title_id[32];
    char concept_id[32];
    char content_id[96];
    int is_game; /* 1 = main game, 0 = app/media/add-on */
} sg_app;

typedef struct {
    char path[32];
    char kind[12];
    long long total_bytes;
    long long free_bytes;
    int writable;
    int is_placeholder;
} sg_volume;

/* Scanners (results are malloc'd, caller frees with sg_free_*). */
int sg_scan_saves(sg_save **out, int *count);
void sg_free_saves(sg_save *saves);
int sg_get_apps(sg_app **out, int *count);
void sg_free_apps(sg_app *apps);
int sg_scan_volumes(sg_volume *out, int max);

/* JSON builders for the API (return 0 on success). */
int sg_saves_json(sbuf *out);
int sg_apps_json(sbuf *out, const char *filter_title);
int sg_volumes_json(sbuf *out);

/* Path of the cover (icon0.png) for a title in /user/appmeta; 0 when found. */
int sg_icon_path(const char *title, char out[2048]);
/* Embedded cover icon (JPEG) for save-only titles from the title database; 1 when found. */
int sg_icon_embedded(const char *title, const unsigned char **data, unsigned int *len);
/* Human-readable display name: title database, app metadata, or sanitized fallback. */
int sg_display_name(const char *title_id, const char *fallback, char *out, size_t cap);

/* Create a ZIP of the raw save folder of title/uid in SG_TMP_DIR.
 * Error keys: "save_not_found", "game_running", "no_space", "zip_too_large", "io_error". */
int sg_archive_create(const char *title, uint32_t uid, char *path_out, size_t path_cap,
                      long long *size_out, char *err_key, size_t err_cap);

/* Restore archive_path (under SG_TMP_DIR or SG_DATA_DIR) into save_path (same profile only).
 * Error keys: "zip_invalid", "no_space", "game_running", "io_error", "bad_path", "archive_missing". */
int sg_restore_archive(const char *title, uint32_t uid, const char *save_path,
                       const char *archive_path, long long *files_out, long long *bytes_out,
                       char *err_key, size_t err_cap);

/* Called once at agent start: roll back an interrupted restore, then wipe SG_TMP_DIR. */
void sg_restore_recover(void);

/* File helpers for paths already validated with sg_path_under_sg / sg_path_is_tmp. */
int sg_fs_hash(const char *path, char crc_out[9], long long *size_out);
int sg_fs_stat(const char *path, int *exists, int *is_dir, long long *size_out, long long *mtime_out);
int sg_fs_mkdir(const char *path);

/* Unique path inside SG_TMP_DIR; returns 0 on success. */
int sg_tmp_path(char *out, size_t cap, const char *prefix, const char *suffix);

/* Content fingerprint of a save entry: sha256:<32 hex> over the sorted save tree
 * (relative path, size and file bytes). Used by only_changed_saves. */
void sg_fingerprint(const sg_save *s, char out[80]);

#endif
