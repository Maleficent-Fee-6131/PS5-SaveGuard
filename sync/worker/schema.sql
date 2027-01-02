CREATE TABLE IF NOT EXISTS compat_reports (
  source_title_id TEXT NOT NULL,
  target_title_id TEXT NOT NULL,
  source_platform TEXT NOT NULL DEFAULT 'PS5',
  target_platform TEXT NOT NULL DEFAULT 'PS5',
  tested_game_version TEXT NOT NULL DEFAULT '',
  edition TEXT NOT NULL DEFAULT '',
  required_dlc TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('confirmed','incompatible')),
  tested_at TEXT NOT NULL DEFAULT '',
  revision INTEGER NOT NULL,
  PRIMARY KEY (source_title_id, target_title_id, source_platform, target_platform, tested_game_version)
);

CREATE INDEX IF NOT EXISTS idx_compat_reports_revision ON compat_reports(revision);

CREATE TABLE IF NOT EXISTS sync_meta (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  revision INTEGER NOT NULL DEFAULT 0
);

INSERT OR IGNORE INTO sync_meta (id, revision) VALUES (1, 0);

-- Only the public key and deletion revision survive moderation.
CREATE TABLE IF NOT EXISTS compat_deletions (
  source_title_id TEXT NOT NULL, target_title_id TEXT NOT NULL,
  source_platform TEXT NOT NULL, target_platform TEXT NOT NULL,
  tested_game_version TEXT NOT NULL, revision INTEGER NOT NULL,
  PRIMARY KEY (source_title_id,target_title_id,source_platform,target_platform,tested_game_version)
);

-- Durable per-client write rate limit (only a salted hash of the client address is stored).
CREATE TABLE IF NOT EXISTS sync_rate (
  bucket TEXT PRIMARY KEY,
  window_start INTEGER NOT NULL,
  count INTEGER NOT NULL
);
