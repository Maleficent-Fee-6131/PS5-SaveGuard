/* Clean-room native PS5 save services for SaveGuard Agent (MIT).
 *
 * Interface facts and byte layouts were established from public documentation and live probes on
 * the test console; no GPL implementation code is copied. Native re-region/install is NOT active
 * in this milestone: capability discovery, read-only image header inspection and a copy-only
 * mount/read diagnostic are exposed. */
#ifndef SG_NATIVE_H
#define SG_NATIVE_H

#include "sg_common.h"

/* Probe devices/symbols without changing process credentials or touching save data. */
void sg_native_info_json(sbuf *out);

/* Latest/current progress of native_reregion_backup (thread-safe snapshot for GUI polling). */
void sg_native_progress_json(sbuf *out);

/* Read-only inspection of an image file below /data/PS5SaveGuard or /mnt/.
 * Returns 0 on success, -1 invalid path, -2 unreadable file, -3 unsupported/short image. */
int sg_native_inspect_image_json(const char *path, sbuf *out);

/* Development diagnostic: copy an image below /data/PS5SaveGuard/tmp/ to a private staging file,
 * mount the copy read/write, read PFS/PS5PARAM metadata and list files, then unmount and remove the
 * staging copy. The source file is never mounted or modified. No save database is touched.
 * Returns 0 on success and fills out with JSON; otherwise returns negative and writes a short
 * reason into err. */
int sg_native_inspect_save_copy_json(const char *path, sbuf *out, char *err, size_t errcap);

/* Development diagnostic (copy-only): patch the Title ID in a temporary image copy below
 * /data/PS5SaveGuard/tmp/ (protected PS5PARAM SFO on CoW saves, mounted sce_sys/param.sfo on
 * physical saves), finalize/unmount, remount and verify that the Title ID changed while all other
 * metadata stayed intact. Source image and save DB are untouched; staging is removed. */
int sg_native_patch_test_copy_json(const char *path, const char *target_title_id, sbuf *out,
                                   char *err, size_t errcap);

/* Disposable-save install PoC: patch/finalize a temporary copy, then install it under the target
 * Title ID for the given local user (image + savedata.db row + DB backup). Refuses if the target
 * save file or DB row already exists. Source image and original target data stay untouched. */
int sg_native_install_test_copy_json(const char *path, const char *target_title_id,
                                     const char *user_id, sbuf *out, char *err, size_t errcap);

/* Remove a save installed by the disposable PoC: delete its savedata.db row and target image file
 * (and empty target directory). Only touches the exact (target title, dir_name) given. */
int sg_native_rollback_test_install_json(const char *target_title_id, const char *user_id,
                                         const char *dir_name, sbuf *out, char *err, size_t errcap);

/* Product-level re-region from a real SaveGuard backup:
 * verify/extract backup, patch/finalize every primary sdimg slot on copies, install all slots
 * under target_title_id for the backup's local user, and insert savedata.db rows in one
 * transaction. Existing target saves are refused unless overwrite != 0; with overwrite a full
 * DB + target-file snapshot is created under /data/PS5SaveGuard/reregion_safety/ first.
 * Source backup is never modified; in-game acceptance is never marked automatically. */
int sg_native_reregion_backup_json(const char *backup_id, const char *target_title_id, int overwrite,
                                   sbuf *out, char *err, size_t errcap);

/* Restore the exact target save rows and target directory files captured before an overwrite
 * install. snapshot_dir must be below /data/PS5SaveGuard/reregion_safety/ and its manifest must
 * match target_title_id and user_id. The snapshot directory itself is kept for audit. */
int sg_native_rollback_reregion_json(const char *snapshot_dir, const char *target_title_id,
                                     const char *user_id, sbuf *out, char *err, size_t errcap);

/* Safely delete one user's on-console save for a title (platform "PS5" or "PS4"): first copies the
 * complete save directory and the user's savedata.db into a persistent delete snapshot under
 * /data/PS5SaveGuard/reregion_safety/, then removes the savedata rows and save directory.
 * Refuses if the game is currently running. Rollback via sg_native_rollback_deleted_save_json. */
int sg_native_delete_save_json(const char *title_id, const char *user_id, const char *platform,
                               sbuf *out, char *err, size_t errcap);

/* Restore a save deleted by sg_native_delete_save_json from its persistent snapshot. */
int sg_native_rollback_deleted_save_json(const char *snapshot_dir, const char *target_title_id,
                                         const char *user_id, sbuf *out, char *err, size_t errcap);

#endif
