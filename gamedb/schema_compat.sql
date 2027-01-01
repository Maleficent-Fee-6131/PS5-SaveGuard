-- Separate user compatibility database (compat.sqlite), never overwritten by gamedb updates.
CREATE TABLE IF NOT EXISTS save_compatibility (
    id INTEGER PRIMARY KEY,
    source_title_id TEXT NOT NULL,
    target_title_id TEXT NOT NULL,
    source_platform TEXT NOT NULL,
    target_platform TEXT NOT NULL,
    source_region TEXT,
    target_region TEXT,
    tested_game_version TEXT NOT NULL DEFAULT '',
    edition TEXT NOT NULL DEFAULT '',
    required_dlc TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('identical_version','confirmed','partial','unknown','incompatible','unsupported')),
    limitations TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    tested_at TEXT NOT NULL DEFAULT '',
    user_confirmed INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    sync_dirty INTEGER NOT NULL DEFAULT 1,
    sync_rev INTEGER NOT NULL DEFAULT 0,
    UNIQUE (source_title_id, target_title_id, source_platform, target_platform, tested_game_version)
);
CREATE INDEX IF NOT EXISTS idx_compat_source ON save_compatibility(source_title_id);
CREATE INDEX IF NOT EXISTS idx_compat_target ON save_compatibility(target_title_id);
CREATE TABLE IF NOT EXISTS compat_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL);
