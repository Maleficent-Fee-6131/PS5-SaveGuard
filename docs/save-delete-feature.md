# Save Deletion from the Spiele Menu (31.12.2026)

## Backend

New methods in the single agent ELF (`payload/src/sg_native.c`, `sg_rpc.c`):

- `delete_save_data(title_id, user_id, platform?)` – platform `PS5` (default) or `PS4`.
  - refuses if the title is currently running (`target_game_running`);
  - detects the user's save dir `/user/home/<uid>/savedata[_prospero]/<title_id>` and the user
    DB `/system_data/savedata[_prospero]/<uid>/db/user/savedata.db`;
  - refuses `save_not_found` when neither dir nor DB exists;
  - creates a persistent snapshot `/data/PS5SaveGuard/reregion_safety/delete_<title>_<uid>_<pid>_<seq>/`
    containing `savedata.db.bak`, `target_files/` (full recursive save dir copy) and `manifest.json`
    (`kind:"save_delete_snapshot"`, platform, target, user, timestamps, `target_dir_existed`,
    `db_existed`);
  - deletes the title's `savedata` rows in a transaction, then removes the save directory;
  - on any failure after the snapshot point automatically restores rows + files;
  - returns `snapshot_dir`, `safety_db_backup`, `rows_deleted`, `files_snapshotted`,
    `target_dir_existed`, `db_existed`, `rollback_method:"rollback_deleted_save"`.
- `rollback_deleted_save(snapshot_dir, target_title_id, user_id)` – validates the delete manifest
  and restores the original `savedata` rows/IDs + complete target directory from the snapshot.

## GUI (build_gui_fix7.py)

- Existing Spiele tab detail gains a **Spielstand löschen** button when the selected game has a
  save, is not running, and the backend advertises `delete_save_data`.
- The selected profile is deleted; with "Alle Profile" selected, each profile in `game.users` is
  deleted sequentially.
- Confirmation dialog explains permanent deletion + prior snapshot creation, shows game/profile
  count, and offers Abbrechen / Endgültig löschen.
- Progress/result message includes deleted profile count and snapshot path; after success the
  Spiele list refreshes.
- All new labels translated into de/en/fr/es/it/pt/nl/pl/tr/ru.

## Live test (FW 14.42)

- Backend delete/rollback tested on DIRT5 US save (`PPSA01552`, user 1b651ec6): delete 4.8 s,
  `rows_deleted:1`, `files_snapshotted:1`, snapshot
  `/data/PS5SaveGuard/reregion_safety/delete_PPSA01552_1b651ec6_109_1`; rollback 4.5 s,
  `rows_restored:1`, `files_restored:1`.
- Final build: GUI SHA-256 `eefc064e4ff32d00bcca1d7b4a671ae2a3473f1bd2c3e7059b5cfae5e1e26803`
  (CRC32 `a155556e`, eboot `6e73ac64…`), agent 5,081,792 B SHA-256 `fc5a9c40…`,
  installer 14,959,856 B SHA-256 `1d35b0d9…`; installed on console, app running.
- Remaining acceptance test (user, via GUI controller): delete NFS Unbound US save in Spiele →
  open Re-Region → port EU save (`backup_000193`) → launch NFS Unbound and confirm save loads.
