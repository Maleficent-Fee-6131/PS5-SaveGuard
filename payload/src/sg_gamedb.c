/* Offline PS4/PS5 game database + compatibility helpers for SaveGuard Agent (MIT).
 *
 * The database is a read-only SQLite file built by tools/gamedb/build_gamedb.py and copied to
 * /data/PS5SaveGuard/gamedb/games.db. User compatibility test results live in a separate SQLite file
 * (compat.sqlite) that database updates never overwrite. All queries use prepared statements and
 * bounded buffers; when the database is missing or corrupted the agent stays fully functional and
 * reports available=false. */
#include "sg_gamedb.h"
#include "sg_json.h"

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <pthread.h>
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>

static sqlite3 *g_db = NULL;
static int g_state = 0; /* 0 = not tried, 1 = open, -1 = unavailable */
static char g_path[256] = "";
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;

static const char *COMPAT_SCHEMA =
    "CREATE TABLE IF NOT EXISTS save_compatibility ("
    " id INTEGER PRIMARY KEY,"
    " source_title_id TEXT NOT NULL,"
    " target_title_id TEXT NOT NULL,"
    " source_platform TEXT NOT NULL,"
    " target_platform TEXT NOT NULL,"
    " source_region TEXT,"
    " target_region TEXT,"
    " tested_game_version TEXT NOT NULL DEFAULT '',"
    " edition TEXT NOT NULL DEFAULT '',"
    " required_dlc TEXT NOT NULL DEFAULT '',"
    " status TEXT NOT NULL CHECK (status IN ('identical_version','confirmed','partial','unknown','incompatible','unsupported')),"
    " limitations TEXT NOT NULL DEFAULT '',"
    " source TEXT NOT NULL DEFAULT '',"
    " tested_at TEXT NOT NULL DEFAULT '',"
    " user_confirmed INTEGER NOT NULL DEFAULT 0,"
    " notes TEXT NOT NULL DEFAULT '',"
    " created_at TEXT NOT NULL,"
    " updated_at TEXT NOT NULL,"
    " UNIQUE (source_title_id, target_title_id, source_platform, target_platform, tested_game_version));"
    "CREATE INDEX IF NOT EXISTS idx_compat_source ON save_compatibility(source_title_id);"
    "CREATE INDEX IF NOT EXISTS idx_compat_target ON save_compatibility(target_title_id);";

static void copy_col(sqlite3_stmt *st, int col, char *out, size_t cap) {
    const unsigned char *s = sqlite3_column_text(st, col);
    if (!s) { if (cap) out[0] = 0; return; }
    snprintf(out, cap, "%s", (const char *)s);
}

static int db_open_locked(void) {
    if (g_state != 0) return g_state == 1 ? 0 : -1;
    static const char *paths[] = {SG_GAMEDB_PATH, SG_GAMEDB_ALT_PATH};
    for (size_t i = 0; i < sizeof paths / sizeof paths[0]; ++i) {
        struct stat st;
        if (stat(paths[i], &st) != 0 || !S_ISREG(st.st_mode)) continue;
        sqlite3 *db = NULL;
        if (sqlite3_open_v2(paths[i], &db, SQLITE_OPEN_READONLY, NULL) == SQLITE_OK && db) {
            sqlite3_busy_timeout(db, 1500);
            sqlite3_stmt *q = NULL;
            if (sqlite3_prepare_v2(db, "SELECT value FROM database_metadata WHERE key='db_version'", -1, &q, NULL) == SQLITE_OK && q) {
                int ok = sqlite3_step(q) == SQLITE_ROW;
                sqlite3_finalize(q);
                if (ok) {
                    g_db = db;
                    g_state = 1;
                    snprintf(g_path, sizeof g_path, "%s", paths[i]);
                    return 0;
                }
            }
            sqlite3_close(db);
        } else if (db) {
            sqlite3_close(db);
        }
    }
    g_state = -1;
    return -1;
}

void sg_gamedb_init(void) {
    pthread_mutex_lock(&g_lock);
    db_open_locked();
    int state = g_state;
    char path[256];
    snprintf(path, sizeof path, "%s", g_path);
    pthread_mutex_unlock(&g_lock);
    if (state == 1) SG_LOG("gamedb: opened %s", path);
    else SG_LOG("gamedb: unavailable (agent continues without game metadata)");
}

int sg_gamedb_reload(void) {
    pthread_mutex_lock(&g_lock);
    if (g_db) { sqlite3_close(g_db); g_db = NULL; }
    g_state = 0;
    g_path[0] = 0;
    int rc = db_open_locked();
    pthread_mutex_unlock(&g_lock);
    return rc;
}

int sg_gamedb_available(void) {
    pthread_mutex_lock(&g_lock);
    int ok = db_open_locked() == 0;
    pthread_mutex_unlock(&g_lock);
    return ok;
}

static void metadata_value(sqlite3 *db, const char *key, char *out, size_t cap) {
    out[0] = 0;
    sqlite3_stmt *q = NULL;
    if (sqlite3_prepare_v2(db, "SELECT value FROM database_metadata WHERE key=?", -1, &q, NULL) != SQLITE_OK || !q) return;
    sqlite3_bind_text(q, 1, key, -1, SQLITE_STATIC);
    if (sqlite3_step(q) == SQLITE_ROW) copy_col(q, 0, out, cap);
    sqlite3_finalize(q);
}

static long long scalar_ll(sqlite3 *db, const char *sql) {
    sqlite3_stmt *q = NULL;
    long long v = 0;
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK && q) {
        if (sqlite3_step(q) == SQLITE_ROW) v = sqlite3_column_int64(q, 0);
        sqlite3_finalize(q);
    }
    return v;
}

static int normalize_title(const char *in, char *out, size_t cap) {
    if (!in || !cap) return -1;
    while (*in && isspace((unsigned char)*in)) ++in;
    size_t n = strlen(in);
    while (n > 0 && isspace((unsigned char)in[n - 1])) --n;
    if (n == 0 || n >= cap) return -1;
    for (size_t i = 0; i < n; ++i) {
        unsigned char c = (unsigned char)in[i];
        if (!(isalnum(c) || c == '_' || c == '-')) return -1;
        out[i] = (char)toupper(c);
    }
    out[n] = 0;
    return 0;
}

static int lookup_release_locked(sqlite3 *db, const char *title_in, sg_db_release *r) {
    memset(r, 0, sizeof *r);
    char full[40];
    if (normalize_title(title_in, full, sizeof full) != 0) return 0;
    char base[40];
    snprintf(base, sizeof base, "%s", full);
    char *us = strchr(base, '_');
    if (us) *us = 0;
    sqlite3_stmt *q = NULL;
    const char *sql =
        "SELECT r.id, r.game_id, r.title_id, r.title_id_full, r.platform, r.region_raw, r.region, r.content_id,"
        " r.publisher_id, r.name, COALESCE(e.name,''), r.kind, g.game_key, g.canonical_name, r.is_primary"
        " FROM game_releases r JOIN games g ON g.id=r.game_id LEFT JOIN game_editions e ON e.id=r.edition_id"
        " WHERE r.title_id_full=?1 OR r.title_id=?2"
        " ORDER BY CASE WHEN r.title_id_full=?1 THEN 0 ELSE 1 END, r.is_primary DESC, r.id LIMIT 1";
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) != SQLITE_OK || !q) return 0;
    sqlite3_bind_text(q, 1, full, -1, SQLITE_STATIC);
    sqlite3_bind_text(q, 2, base, -1, SQLITE_STATIC);
    int found = 0;
    if (sqlite3_step(q) == SQLITE_ROW) {
        found = 1;
        r->release_id = sqlite3_column_int(q, 0);
        r->game_id = sqlite3_column_int(q, 1);
        copy_col(q, 2, r->title_id, sizeof r->title_id);
        copy_col(q, 3, r->title_id_full, sizeof r->title_id_full);
        copy_col(q, 4, r->platform, sizeof r->platform);
        copy_col(q, 5, r->region_raw, sizeof r->region_raw);
        copy_col(q, 6, r->region, sizeof r->region);
        copy_col(q, 7, r->content_id, sizeof r->content_id);
        copy_col(q, 8, r->publisher_id, sizeof r->publisher_id);
        copy_col(q, 9, r->name, sizeof r->name);
        copy_col(q, 10, r->edition, sizeof r->edition);
        copy_col(q, 11, r->kind, sizeof r->kind);
        copy_col(q, 12, r->game_key, sizeof r->game_key);
        copy_col(q, 13, r->canonical_name, sizeof r->canonical_name);
        r->primary = sqlite3_column_int(q, 14);
    }
    sqlite3_finalize(q);
    return found;
}

static int release_has_cover(sqlite3 *db, const sg_db_release *r) {
    sqlite3_stmt *q = NULL;
    int has = 0;
    if (sqlite3_prepare_v2(db, "SELECT 1 FROM game_covers WHERE is_placeholder=0 AND (title_id=?1 OR game_id=?2) LIMIT 1", -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_text(q, 1, r->title_id, -1, SQLITE_STATIC);
        sqlite3_bind_int(q, 2, r->game_id);
        has = sqlite3_step(q) == SQLITE_ROW;
        sqlite3_finalize(q);
    }
    return has;
}

static int variant_count(sqlite3 *db, int game_id) {
    sqlite3_stmt *q = NULL;
    int n = 0;
    if (sqlite3_prepare_v2(db, "SELECT COUNT(*) FROM game_releases WHERE game_id=?", -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_int(q, 1, game_id);
        if (sqlite3_step(q) == SQLITE_ROW) n = sqlite3_column_int(q, 0);
        sqlite3_finalize(q);
    }
    return n;
}

static void append_release_json(sbuf *out, sqlite3 *db, const sg_db_release *r) {
    sbuf_puts(out, "{\"release_id\":");
    sbuf_printf(out, "%d,\"game_id\":%d,\"game_key\":", r->release_id, r->game_id);
    sbuf_append_json_string(out, r->game_key);
    sbuf_puts(out, ",\"title_id\":");
    sbuf_append_json_string(out, r->title_id);
    sbuf_puts(out, ",\"title_id_full\":");
    sbuf_append_json_string(out, r->title_id_full);
    sbuf_puts(out, ",\"name\":");
    sbuf_append_json_string(out, r->name);
    sbuf_puts(out, ",\"canonical_name\":");
    sbuf_append_json_string(out, r->canonical_name);
    sbuf_puts(out, ",\"platform\":");
    sbuf_append_json_string(out, r->platform);
    sbuf_puts(out, ",\"region\":");
    sbuf_append_json_string(out, r->region);
    sbuf_puts(out, ",\"region_raw\":");
    sbuf_append_json_string(out, r->region_raw);
    sbuf_puts(out, ",\"content_id\":");
    sbuf_append_json_string(out, r->content_id);
    sbuf_puts(out, ",\"publisher_id\":");
    sbuf_append_json_string(out, r->publisher_id);
    sbuf_puts(out, ",\"edition\":");
    sbuf_append_json_string(out, r->edition);
    sbuf_puts(out, ",\"kind\":");
    sbuf_append_json_string(out, r->kind);
    sbuf_puts(out, ",\"content_kind\":");
    sbuf_append_json_string(out, r->kind);
    sbuf_printf(out, ",\"primary\":%s,\"has_cover\":%s,\"icon_url\":", r->primary ? "true" : "false",
                release_has_cover(db, r) ? "true" : "false");
    char url[80];
    snprintf(url, sizeof url, "/v1/icons/%s", r->title_id);
    sbuf_append_json_string(out, url);
    sbuf_putc(out, '}');
}

static void cover_cache_info(long long *files, long long *bytes) {
    *files = 0; *bytes = 0;
    DIR *d = opendir(SG_GAMEDB_COVERS_DIR);
    if (!d) return;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.') continue;
        char p[512];
        snprintf(p, sizeof p, "%s/%s", SG_GAMEDB_COVERS_DIR, de->d_name);
        struct stat st;
        if (stat(p, &st) == 0 && S_ISREG(st.st_mode)) { (*files)++; *bytes += (long long)st.st_size; }
    }
    closedir(d);
}

int sg_gamedb_info_json(sbuf *out) {
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    if (!db) {
        pthread_mutex_unlock(&g_lock);
        sbuf_puts(out, "{\"available\":false,\"reason\":\"database_missing_or_invalid\",\"path\":\"");
        sbuf_append_json_string(out, SG_GAMEDB_PATH);
        sbuf_puts(out, "\",\"reregion\":{\"native_transfer_supported\":true,\"reason_key\":\"game_database_unavailable\",\"documentation\":\"docs/native-reregion-feasibility.md\"}}");
        return 0;
    }
    char db_version[64], schema[32], generated[64], source_name[128], source_license[32], source_entries[32];
    metadata_value(db, "db_version", db_version, sizeof db_version);
    metadata_value(db, "schema_version", schema, sizeof schema);
    metadata_value(db, "generated_at", generated, sizeof generated);
    metadata_value(db, "source_name", source_name, sizeof source_name);
    metadata_value(db, "source_license", source_license, sizeof source_license);
    metadata_value(db, "source_entries", source_entries, sizeof source_entries);
    struct stat st; long long db_size = 0;
    if (stat(g_path, &st) == 0) db_size = (long long)st.st_size;
    long long cfiles = 0, cbytes = 0;
    cover_cache_info(&cfiles, &cbytes);
    struct stat cst;
    long long compat_entries = 0;
    if (stat(SG_GAMEDB_COMPAT_PATH, &cst) == 0) {
        sqlite3 *cdb = NULL;
        if (sqlite3_open_v2(SG_GAMEDB_COMPAT_PATH, &cdb, SQLITE_OPEN_READONLY, NULL) == SQLITE_OK && cdb) {
            compat_entries = scalar_ll(cdb, "SELECT COUNT(*) FROM save_compatibility");
            sqlite3_close(cdb);
        }
    }
    sbuf_puts(out, "{\"available\":true,\"path\":");
    sbuf_append_json_string(out, g_path);
    sbuf_puts(out, ",\"db_version\":");
    sbuf_append_json_string(out, db_version);
    sbuf_puts(out, ",\"schema_version\":");
    sbuf_append_json_string(out, schema);
    sbuf_puts(out, ",\"generated_at\":");
    sbuf_append_json_string(out, generated);
    sbuf_puts(out, ",\"source\":{\"name\":");
    sbuf_append_json_string(out, source_name);
    sbuf_puts(out, ",\"license\":");
    sbuf_append_json_string(out, source_license);
    sbuf_puts(out, ",\"entries\":");
    sbuf_append_json_string(out, source_entries);
    sbuf_printf(out, "},\"database_size_bytes\":%lld,\"counts\":{\"games\":%lld,\"releases\":%lld,\"titles\":%lld,\"aliases\":%lld,\"covers\":%lld,\"editions\":%lld}",
                db_size, scalar_ll(db, "SELECT COUNT(*) FROM games"), scalar_ll(db, "SELECT COUNT(*) FROM game_releases"),
                scalar_ll(db, "SELECT COUNT(*) FROM game_titles"), scalar_ll(db, "SELECT COUNT(*) FROM game_aliases"),
                scalar_ll(db, "SELECT COUNT(*) FROM game_covers WHERE is_placeholder=0"),
                scalar_ll(db, "SELECT COUNT(*) FROM game_editions"));
    sbuf_puts(out, ",\"platforms\":{");
    sqlite3_stmt *q = NULL;
    if (sqlite3_prepare_v2(db, "SELECT platform,COUNT(*) FROM game_releases GROUP BY platform ORDER BY platform", -1, &q, NULL) == SQLITE_OK && q) {
        int first = 1;
        while (sqlite3_step(q) == SQLITE_ROW) {
            if (!first) sbuf_putc(out, ','); first = 0;
            char k[32]; copy_col(q, 0, k, sizeof k);
            sbuf_append_json_string(out, k);
            sbuf_printf(out, ":%d", sqlite3_column_int(q, 1));
        }
        sqlite3_finalize(q);
    }
    sbuf_puts(out, "},\"regions\":{");
    if (sqlite3_prepare_v2(db, "SELECT region,COUNT(*) FROM game_releases GROUP BY region ORDER BY region", -1, &q, NULL) == SQLITE_OK && q) {
        int first = 1;
        while (sqlite3_step(q) == SQLITE_ROW) {
            if (!first) sbuf_putc(out, ','); first = 0;
            char k[32]; copy_col(q, 0, k, sizeof k);
            sbuf_append_json_string(out, k);
            sbuf_printf(out, ":%d", sqlite3_column_int(q, 1));
        }
        sqlite3_finalize(q);
    }
    pthread_mutex_unlock(&g_lock);
    sbuf_printf(out, "},\"cover_cache\":{\"dir\":");
    sbuf_append_json_string(out, SG_GAMEDB_COVERS_DIR);
    sbuf_printf(out, ",\"files\":%lld,\"bytes\":%lld},\"compat\":{\"path\":", cfiles, cbytes);
    sbuf_append_json_string(out, SG_GAMEDB_COMPAT_PATH);
    sbuf_printf(out, ",\"entries\":%lld},\"reregion\":{\"native_transfer_supported\":true,\"platforms\":[\"PS5\"],\"beta\":true,\"overwrite_supported\":true,\"confirmation_required\":true,\"documentation\":\"docs/native-reregion-feasibility.md\"}}", compat_entries);
    return 0;
}

static void normalized_query(const char *in, char *out, size_t cap) {
    size_t o = 0;
    int pending_space = 0;
    for (const char *p = in ? in : ""; *p && o + 1 < cap; ++p) {
        unsigned char c = (unsigned char)*p;
        if (isalnum(c)) {
            if (pending_space && o + 1 < cap) { out[o++] = ' '; pending_space = 0; }
            if (o + 1 < cap) out[o++] = (char)tolower(c);
        } else {
            pending_space = o > 0;
        }
    }
    out[o] = 0;
}

static const char *SEARCH_WHERE =
    " WHERE (?1='' OR g.normalized_name LIKE '%'||?1||'%'"
    "        OR r.normalized_name LIKE '%'||?1||'%'"
    "        OR r.title_id LIKE '%'||?2||'%'"
    "        OR r.content_id LIKE '%'||?2||'%'"
    "        OR EXISTS (SELECT 1 FROM game_aliases a WHERE a.game_id=g.id AND a.normalized_alias LIKE '%'||?1||'%')"
    "        OR EXISTS (SELECT 1 FROM game_titles t WHERE t.game_id=g.id AND t.normalized_title LIKE '%'||?1||'%'))"
    "   AND (?3='' OR r.platform=?3) AND (?4='' OR r.region=?4) AND (?5='' OR r.kind=?5)";

static void bind_search(sqlite3_stmt *st, const char *nq, const char *raw, const char *platform, const char *region, const char *kind) {
    sqlite3_bind_text(st, 1, nq, -1, SQLITE_STATIC);
    sqlite3_bind_text(st, 2, raw, -1, SQLITE_STATIC);
    sqlite3_bind_text(st, 3, platform, -1, SQLITE_STATIC);
    sqlite3_bind_text(st, 4, region, -1, SQLITE_STATIC);
    sqlite3_bind_text(st, 5, kind, -1, SQLITE_STATIC);
}

int sg_gamedb_search_json(const char *query, const char *platform, const char *region, const char *kind,
                          int limit, int offset, sbuf *out) {
    if (limit < 1) limit = 1;
    if (limit > 100) limit = 100;
    if (offset < 0) offset = 0;
    char nq[128], raw[64];
    normalized_query(query, nq, sizeof nq);
    snprintf(raw, sizeof raw, "%s", query ? query : "");
    for (char *p = raw; *p; ++p) *p = (char)toupper((unsigned char)*p);
    char plat[16] = "", reg[16] = "", knd[32] = "";
    if (platform) { snprintf(plat, sizeof plat, "%s", platform); for (char *p = plat; *p; ++p) *p = (char)toupper((unsigned char)*p); }
    if (region) { snprintf(reg, sizeof reg, "%s", region); for (char *p = reg; *p; ++p) *p = (char)toupper((unsigned char)*p); }
    if (kind) snprintf(knd, sizeof knd, "%s", kind);
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    if (!db) {
        pthread_mutex_unlock(&g_lock);
        sbuf_puts(out, "{\"available\":false,\"total\":0,\"limit\":");
        sbuf_printf(out, "%d,\"offset\":%d,\"releases\":[]}", limit, offset);
        return 0;
    }
    sbuf_puts(out, "{\"available\":true,\"query\":");
    sbuf_append_json_string(out, query ? query : "");
    sbuf_printf(out, ",\"total\":");
    sqlite3_stmt *q = NULL;
    char csql[2048];
    snprintf(csql, sizeof csql, "SELECT COUNT(*) FROM game_releases r JOIN games g ON g.id=r.game_id%s", SEARCH_WHERE);
    long long total = 0;
    if (sqlite3_prepare_v2(db, csql, -1, &q, NULL) == SQLITE_OK && q) {
        bind_search(q, nq, raw, plat, reg, knd);
        if (sqlite3_step(q) == SQLITE_ROW) total = sqlite3_column_int64(q, 0);
        sqlite3_finalize(q);
    }
    sbuf_printf(out, "%lld,\"limit\":%d,\"offset\":%d,\"releases\":[", total, limit, offset);
    snprintf(csql, sizeof csql,
             "SELECT r.id, r.game_id, r.title_id, r.title_id_full, r.platform, r.region_raw, r.region, r.content_id,"
             " r.publisher_id, r.name, COALESCE(e.name,''), r.kind, g.game_key, g.canonical_name, r.is_primary"
             " FROM game_releases r JOIN games g ON g.id=r.game_id LEFT JOIN game_editions e ON e.id=r.edition_id%s"
             " ORDER BY CASE WHEN r.normalized_name=?1 THEN 0 ELSE 1 END, g.normalized_name, r.platform, r.region,"
             " r.title_id_full LIMIT ?6 OFFSET ?7", SEARCH_WHERE);
    int first = 1;
    if (sqlite3_prepare_v2(db, csql, -1, &q, NULL) == SQLITE_OK && q) {
        bind_search(q, nq, raw, plat, reg, knd);
        sqlite3_bind_int(q, 6, limit);
        sqlite3_bind_int(q, 7, offset);
        while (sqlite3_step(q) == SQLITE_ROW) {
            sg_db_release r;
            memset(&r, 0, sizeof r);
            r.release_id = sqlite3_column_int(q, 0); r.game_id = sqlite3_column_int(q, 1);
            copy_col(q, 2, r.title_id, sizeof r.title_id); copy_col(q, 3, r.title_id_full, sizeof r.title_id_full);
            copy_col(q, 4, r.platform, sizeof r.platform); copy_col(q, 5, r.region_raw, sizeof r.region_raw);
            copy_col(q, 6, r.region, sizeof r.region); copy_col(q, 7, r.content_id, sizeof r.content_id);
            copy_col(q, 8, r.publisher_id, sizeof r.publisher_id); copy_col(q, 9, r.name, sizeof r.name);
            copy_col(q, 10, r.edition, sizeof r.edition); copy_col(q, 11, r.kind, sizeof r.kind);
            copy_col(q, 12, r.game_key, sizeof r.game_key); copy_col(q, 13, r.canonical_name, sizeof r.canonical_name);
            r.primary = sqlite3_column_int(q, 14);
            if (!first) sbuf_putc(out, ',');
            first = 0;
            append_release_json(out, db, &r);
        }
        sqlite3_finalize(q);
    }
    pthread_mutex_unlock(&g_lock);
    sbuf_puts(out, "]}");
    return 0;
}

static void append_variants_locked(sbuf *out, sqlite3 *db, int game_id, int limit, int offset) {
    sbuf_puts(out, "[");
    sqlite3_stmt *q = NULL;
    const char *sql =
        "SELECT r.id, r.game_id, r.title_id, r.title_id_full, r.platform, r.region_raw, r.region, r.content_id,"
        " r.publisher_id, r.name, COALESCE(e.name,''), r.kind, g.game_key, g.canonical_name, r.is_primary"
        " FROM game_releases r JOIN games g ON g.id=r.game_id LEFT JOIN game_editions e ON e.id=r.edition_id"
        " WHERE r.game_id=?1 ORDER BY r.platform, r.region, r.title_id_full LIMIT ?2 OFFSET ?3";
    int first = 1;
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_int(q, 1, game_id);
        sqlite3_bind_int(q, 2, limit);
        sqlite3_bind_int(q, 3, offset);
        while (sqlite3_step(q) == SQLITE_ROW) {
            sg_db_release r;
            memset(&r, 0, sizeof r);
            r.release_id = sqlite3_column_int(q, 0); r.game_id = sqlite3_column_int(q, 1);
            copy_col(q, 2, r.title_id, sizeof r.title_id); copy_col(q, 3, r.title_id_full, sizeof r.title_id_full);
            copy_col(q, 4, r.platform, sizeof r.platform); copy_col(q, 5, r.region_raw, sizeof r.region_raw);
            copy_col(q, 6, r.region, sizeof r.region); copy_col(q, 7, r.content_id, sizeof r.content_id);
            copy_col(q, 8, r.publisher_id, sizeof r.publisher_id); copy_col(q, 9, r.name, sizeof r.name);
            copy_col(q, 10, r.edition, sizeof r.edition); copy_col(q, 11, r.kind, sizeof r.kind);
            copy_col(q, 12, r.game_key, sizeof r.game_key); copy_col(q, 13, r.canonical_name, sizeof r.canonical_name);
            r.primary = sqlite3_column_int(q, 14);
            if (!first) sbuf_putc(out, ',');
            first = 0;
            append_release_json(out, db, &r);
        }
        sqlite3_finalize(q);
    }
    sbuf_putc(out, ']');
}

int sg_gamedb_variants_json(const char *title_id, int limit, int offset, sbuf *out) {
    if (limit < 1) limit = 1;
    if (limit > 100) limit = 100;
    if (offset < 0) offset = 0;
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    sg_db_release r;
    if (!db || !lookup_release_locked(db, title_id, &r)) {
        pthread_mutex_unlock(&g_lock);
        sbuf_puts(out, "{\"available\":");
        sbuf_puts(out, db ? "true" : "false");
        sbuf_puts(out, ",\"found\":false,\"title_id\":");
        sbuf_append_json_string(out, title_id ? title_id : "");
        sbuf_puts(out, ",\"variants\":[]}");
        return 0;
    }
    sbuf_puts(out, "{\"available\":true,\"found\":true,\"game_id\":");
    sbuf_printf(out, "%d,\"game_key\":", r.game_id);
    sbuf_append_json_string(out, r.game_key);
    sbuf_puts(out, ",\"canonical_name\":");
    sbuf_append_json_string(out, r.canonical_name);
    sbuf_printf(out, ",\"total\":%d,\"variants\":", variant_count(db, r.game_id));
    append_variants_locked(out, db, r.game_id, limit, offset);
    sbuf_putc(out, '}');
    pthread_mutex_unlock(&g_lock);
    return 0;
}

int sg_gamedb_game_json(const char *title_id, sbuf *out) {
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    sg_db_release r;
    if (!db || !lookup_release_locked(db, title_id, &r)) {
        pthread_mutex_unlock(&g_lock);
        sbuf_puts(out, "{\"available\":");
        sbuf_puts(out, db ? "true" : "false");
        sbuf_puts(out, ",\"found\":false,\"title_id\":");
        sbuf_append_json_string(out, title_id ? title_id : "");
        sbuf_putc(out, '}');
        return 0;
    }
    sbuf_puts(out, "{\"available\":true,\"found\":true,\"release\":");
    append_release_json(out, db, &r);
    sbuf_puts(out, ",\"game\":{\"id\":");
    sbuf_printf(out, "%d,\"key\":", r.game_id);
    sbuf_append_json_string(out, r.game_key);
    sbuf_puts(out, ",\"canonical_name\":");
    sbuf_append_json_string(out, r.canonical_name);
    sbuf_printf(out, ",\"release_count\":%d,\"titles\":[", variant_count(db, r.game_id));
    sqlite3_stmt *q = NULL;
    int first = 1;
    if (sqlite3_prepare_v2(db, "SELECT title,normalized_title,title_type,language FROM game_titles WHERE game_id=? ORDER BY title_type,id LIMIT 50", -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_int(q, 1, r.game_id);
        while (sqlite3_step(q) == SQLITE_ROW) {
            if (!first) sbuf_putc(out, ','); first = 0;
            char t[256], nt[256], ty[32], lang[16];
            copy_col(q, 0, t, sizeof t); copy_col(q, 1, nt, sizeof nt); copy_col(q, 2, ty, sizeof ty); copy_col(q, 3, lang, sizeof lang);
            sbuf_puts(out, "{\"title\":"); sbuf_append_json_string(out, t);
            sbuf_puts(out, ",\"normalized\":"); sbuf_append_json_string(out, nt);
            sbuf_puts(out, ",\"type\":"); sbuf_append_json_string(out, ty);
            sbuf_puts(out, ",\"language\":"); sbuf_append_json_string(out, lang); sbuf_putc(out, '}');
        }
        sqlite3_finalize(q);
    }
    sbuf_puts(out, "]},\"variants\":");
    append_variants_locked(out, db, r.game_id, 100, 0);
    pthread_mutex_unlock(&g_lock);
    sbuf_putc(out, '}');
    return 0;
}

/* ---- compatibility database ------------------------------------------------ */

static int compat_open(int rw, sqlite3 **out) {
    *out = NULL;
    int flags = rw ? SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE : SQLITE_OPEN_READONLY;
    if (rw) sg_mkdir_p(SG_GAMEDB_DIR, 0777);
    if (!rw) {
        struct stat st;
        if (stat(SG_GAMEDB_COMPAT_PATH, &st) != 0) return -1;
    }
    sqlite3 *db = NULL;
    if (sqlite3_open_v2(SG_GAMEDB_COMPAT_PATH, &db, flags, NULL) != SQLITE_OK || !db) {
        if (db) sqlite3_close(db);
        return -1;
    }
    sqlite3_busy_timeout(db, 1500);
    if (rw) {
        char *err = NULL;
        if (sqlite3_exec(db, COMPAT_SCHEMA, NULL, NULL, &err) != SQLITE_OK) {
            if (err) sqlite3_free(err);
            sqlite3_close(db);
            return -1;
        }
    }
    *out = db;
    return 0;
}

typedef struct {
    int found;
    char status[32], source[256], limitations[512], tested_version[80], edition[80], required_dlc[256], tested_at[32], notes[512];
} compat_row;

static int compat_lookup(const char *src, const char *dst, const char *splat, const char *tplat, const char *version, compat_row *row) {
    memset(row, 0, sizeof *row);
    sqlite3 *db = NULL;
    if (compat_open(0, &db) != 0) return 0;
    sqlite3_stmt *q = NULL;
    const char *sql =
        "SELECT status,source,limitations,tested_game_version,edition,required_dlc,tested_at,notes FROM save_compatibility"
        " WHERE source_title_id=?1 AND target_title_id=?2 AND source_platform=?3 AND target_platform=?4"
        " AND (tested_game_version=?5 OR tested_game_version='')"
        " ORDER BY CASE WHEN tested_game_version=?5 THEN 0 ELSE 1 END, updated_at DESC LIMIT 1";
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_text(q, 1, src, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 2, dst, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 3, splat, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 4, tplat, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 5, version ? version : "", -1, SQLITE_STATIC);
        if (sqlite3_step(q) == SQLITE_ROW) {
            row->found = 1;
            copy_col(q, 0, row->status, sizeof row->status);
            copy_col(q, 1, row->source, sizeof row->source);
            copy_col(q, 2, row->limitations, sizeof row->limitations);
            copy_col(q, 3, row->tested_version, sizeof row->tested_version);
            copy_col(q, 4, row->edition, sizeof row->edition);
            copy_col(q, 5, row->required_dlc, sizeof row->required_dlc);
            copy_col(q, 6, row->tested_at, sizeof row->tested_at);
            copy_col(q, 7, row->notes, sizeof row->notes);
        }
        sqlite3_finalize(q);
    }
    sqlite3_close(db);
    return row->found;
}

static int compat_pair_blocked(const char *src, const char *dst, const char *splat, const char *tplat,
                               char *status_out, size_t status_cap) {
    if (status_out && status_cap) status_out[0] = 0;
    sqlite3 *db = NULL;
    if (compat_open(0, &db) != 0) return 0;
    sqlite3_stmt *q = NULL;
    int blocked = 0;
    const char *sql = "SELECT status FROM save_compatibility WHERE source_title_id=?1 AND target_title_id=?2"
                      " AND source_platform=?3 AND target_platform=?4 ORDER BY updated_at DESC, id DESC LIMIT 1";
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_text(q, 1, src, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 2, dst, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 3, splat, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 4, tplat, -1, SQLITE_STATIC);
        if (sqlite3_step(q) == SQLITE_ROW) {
            char st[32];
            copy_col(q, 0, st, sizeof st);
            if (status_out && status_cap) snprintf(status_out, status_cap, "%s", st);
            if (strcmp(st, "incompatible") == 0 || strcmp(st, "unsupported") == 0) blocked = 1;
        }
        sqlite3_finalize(q);
    }
    sqlite3_close(db);
    return blocked;
}

static void append_release_brief(sbuf *out, const sg_db_release *r) {
    sbuf_puts(out, "{\"title_id\":");
    sbuf_append_json_string(out, r->title_id);
    sbuf_puts(out, ",\"title_id_full\":");
    sbuf_append_json_string(out, r->title_id_full);
    sbuf_puts(out, ",\"name\":");
    sbuf_append_json_string(out, r->name);
    sbuf_puts(out, ",\"canonical_name\":");
    sbuf_append_json_string(out, r->canonical_name);
    sbuf_puts(out, ",\"game_id\":");
    sbuf_printf(out, "%d,\"game_key\":", r->game_id);
    sbuf_append_json_string(out, r->game_key);
    sbuf_puts(out, ",\"platform\":");
    sbuf_append_json_string(out, r->platform);
    sbuf_puts(out, ",\"region\":");
    sbuf_append_json_string(out, r->region);
    sbuf_puts(out, ",\"region_raw\":");
    sbuf_append_json_string(out, r->region_raw);
    sbuf_puts(out, ",\"content_id\":");
    sbuf_append_json_string(out, r->content_id);
    sbuf_puts(out, ",\"edition\":");
    sbuf_append_json_string(out, r->edition);
    sbuf_puts(out, ",\"kind\":");
    sbuf_append_json_string(out, r->kind);
    sbuf_putc(out, '}');
}

static void append_reregion_reason(sbuf *out, int native_pair_supported, const char *block_reason_key) {
    const char *rkey = (block_reason_key && block_reason_key[0]) ? block_reason_key : "not_a_native_reregion_candidate";
    if (native_pair_supported) {
        sbuf_puts(out, ",\"transfer_supported\":true,\"native_transfer\":{\"supported\":true,"
                       "\"reason_key\":\"native_reregion_available\",\"beta\":true,"
                       "\"explanation\":\"PS5 backups of the same canonical game in another region can be re-regioned on the console through PS5 save services. Overwrites require explicit overwrite:true and create a full savedata.db + target-file snapshot; in-game acceptance is never marked automatically.\"},"
                       "\"overwrite\":{\"supported\":true,\"requires_explicit_overwrite\":true,\"creates_snapshot\":true,"
                       "\"rollback_method\":\"rollback_native_reregion\"},"
                       "\"actions\":[{\"id\":\"native_reregion_backup\",\"available\":true,"
                       "\"requires\":[\"backup_id\",\"target_title_id\"]},"
                       "{\"id\":\"restore_directly\",\"available\":false,\"reason_key\":\"region_mismatch\"},"
                       "{\"id\":\"validate_compatibility\",\"available\":true,\"reason_key\":\"in_game_confirmation_required\"}],"
                       "\"documentation\":\"docs/native-reregion-feasibility.md\"");
    } else {
        sbuf_puts(out, ",\"transfer_supported\":false,\"native_transfer\":{\"supported\":false,\"reason_key\":");
        sbuf_append_json_string(out, rkey);
        sbuf_puts(out, ",\"explanation\":\"Native re-region is available only for PS5 backups of the same canonical game with a different regional Title ID that are not marked incompatible/unsupported. PS4 saves, different games, same-title cases and blocked compatibility pairs are not native re-region candidates.\"},"
                       "\"actions\":[{\"id\":\"save_as_new_backup\",\"available\":false,\"reason_key\":");
        sbuf_append_json_string(out, rkey);
        sbuf_puts(out, "},{\"id\":\"restore_directly\",\"available\":false,\"reason_key\":");
        sbuf_append_json_string(out, rkey);
        sbuf_puts(out, "},{\"id\":\"validate_compatibility\",\"available\":false,\"reason_key\":\"not_applicable\"}],"
                       "\"documentation\":\"docs/re-region-research.md\"");
    }
}

int sg_gamedb_can_reregion(const char *source_title_id, const char *target_title_id,
                           char *reason, size_t reason_cap) {
    if (reason && reason_cap) reason[0] = 0;
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    if (!db) {
        if (reason) snprintf(reason, reason_cap, "game_database_unavailable");
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    sg_db_release src, dst;
    int have_src = lookup_release_locked(db, source_title_id, &src);
    int have_dst = lookup_release_locked(db, target_title_id, &dst);
    int ok = 0;
    if (!have_src) { if (reason) snprintf(reason, reason_cap, "source_not_in_database"); }
    else if (!have_dst) { if (reason) snprintf(reason, reason_cap, "target_not_in_database"); }
    else if (strcmp(src.title_id, dst.title_id) == 0) { if (reason) snprintf(reason, reason_cap, "same_title_id"); }
    else if (src.game_id != dst.game_id) { if (reason) snprintf(reason, reason_cap, "different_game"); }
    else if (strcmp(src.platform, dst.platform) != 0) { if (reason) snprintf(reason, reason_cap, "platform_mismatch"); }
    else if (strcmp(src.platform, "PS5") != 0) { if (reason) snprintf(reason, reason_cap, "only_ps5_saves_supported"); }
    else {
        char cstat[32] = "";
        if (compat_pair_blocked(src.title_id, dst.title_id, src.platform, dst.platform,
                                cstat, sizeof(cstat))) {
            if (reason) snprintf(reason, reason_cap, "compatibility_%s", cstat);
        } else {
            ok = 1;
            if (reason) snprintf(reason, reason_cap, "ok");
        }
    }
    pthread_mutex_unlock(&g_lock);
    return ok;
}

int sg_gamedb_check_reregion_json(const char *source_title_id, const char *target_title_id,
                                  const char *tested_game_version, sbuf *out) {
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    sg_db_release src, dst;
    int found_src = db && lookup_release_locked(db, source_title_id, &src);
    int found_dst = db && lookup_release_locked(db, target_title_id, &dst);
    sbuf_puts(out, "{\"available\":");
    sbuf_puts(out, db ? "true" : "false");
    sbuf_puts(out, ",\"source\":");
    if (found_src) append_release_brief(out, &src); else sbuf_puts(out, "null");
    sbuf_puts(out, ",\"target\":");
    if (found_dst) append_release_brief(out, &dst); else sbuf_puts(out, "null");
    if (!found_src || !found_dst) {
        sbuf_puts(out, ",\"status\":\"unknown\",\"reason_key\":\"title_not_in_database\"");
        append_reregion_reason(out, 0, NULL);
        sbuf_putc(out, '}');
        pthread_mutex_unlock(&g_lock);
        return 0;
    }
    int same_title = strcmp(src.title_id, dst.title_id) == 0;
    int same_game = src.game_id == dst.game_id;
    int same_platform = strcmp(src.platform, dst.platform) == 0;
    compat_row row;
    int has_row = compat_lookup(src.title_id, dst.title_id, src.platform, dst.platform, tested_game_version, &row);
    const char *status = "unknown";
    const char *reason = "no_verified_compatibility_test";
    const char *source = "none";
    if (same_title) { status = "identical_version"; reason = "same_title_id"; source = "rule"; }
    else if (!same_game) { status = "incompatible"; reason = "different_game"; source = "rule"; }
    else if (!same_platform) { status = "unsupported"; reason = "platform_mismatch"; source = "rule"; }
    else if (has_row) { status = row.status; reason = "stored_compatibility_row"; source = row.source[0] ? row.source : "compat_db"; }
    sbuf_puts(out, ",\"same_title\":");
    sbuf_puts(out, same_title ? "true" : "false");
    sbuf_puts(out, ",\"same_game\":");
    sbuf_puts(out, same_game ? "true" : "false");
    sbuf_puts(out, ",\"same_platform\":");
    sbuf_puts(out, same_platform ? "true" : "false");
    sbuf_puts(out, ",\"status\":");
    sbuf_append_json_string(out, status);
    sbuf_puts(out, ",\"reason_key\":");
    sbuf_append_json_string(out, reason);
    sbuf_puts(out, ",\"status_source\":");
    sbuf_append_json_string(out, source);
    if (has_row) {
        sbuf_puts(out, ",\"compatibility_record\":{\"status\":");
        sbuf_append_json_string(out, row.status);
        sbuf_puts(out, ",\"source\":"); sbuf_append_json_string(out, row.source);
        sbuf_puts(out, ",\"limitations\":"); sbuf_append_json_string(out, row.limitations);
        sbuf_puts(out, ",\"tested_game_version\":"); sbuf_append_json_string(out, row.tested_version);
        sbuf_puts(out, ",\"tested_at\":"); sbuf_append_json_string(out, row.tested_at);
        sbuf_putc(out, '}');
    }
    int compat_blocked = !same_title && same_game && same_platform &&
                         (strcmp(status, "incompatible") == 0 || strcmp(status, "unsupported") == 0);
    int native_pair_supported = !same_title && same_game && same_platform &&
                                strcmp(src.platform, "PS5") == 0 && !compat_blocked;
    const char *block_reason = NULL;
    if (compat_blocked) {
        block_reason = strcmp(status, "incompatible") == 0 ? "compatibility_incompatible"
                                                            : "compatibility_unsupported";
    }
    append_reregion_reason(out, native_pair_supported, block_reason);
    sbuf_putc(out, '}');
    pthread_mutex_unlock(&g_lock);
    return 0;
}

static int valid_compat_status(const char *s) {
    static const char *const ok[] = {"identical_version", "confirmed", "partial", "unknown", "incompatible", "unsupported"};
    for (size_t i = 0; i < sizeof ok / sizeof ok[0]; ++i) if (s && strcmp(s, ok[i]) == 0) return 1;
    return 0;
}

int sg_gamedb_set_compat(const char *source_title_id, const char *target_title_id, const char *status,
                         const char *tested_game_version, const char *edition, const char *required_dlc,
                         const char *limitations, const char *source, const char *tested_at,
                         int user_confirmed, const char *notes, sbuf *out) {
    if (!valid_compat_status(status)) return -1;
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() != 0) { pthread_mutex_unlock(&g_lock); return -1; }
    db = g_db;
    sg_db_release src, dst;
    if (!lookup_release_locked(db, source_title_id, &src) || !lookup_release_locked(db, target_title_id, &dst)) {
        pthread_mutex_unlock(&g_lock);
        return -2;
    }
    char now[32]; sg_iso_time(sg_now_ts(), now);
    sqlite3 *cdb = NULL;
    pthread_mutex_unlock(&g_lock);
    if (compat_open(1, &cdb) != 0) return -3;
    sqlite3_stmt *q = NULL;
    const char *sql =
        "INSERT INTO save_compatibility(source_title_id,target_title_id,source_platform,target_platform,source_region,target_region,"
        " tested_game_version,edition,required_dlc,status,limitations,source,tested_at,user_confirmed,notes,created_at,updated_at)"
        " VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16,?16)"
        " ON CONFLICT(source_title_id,target_title_id,source_platform,target_platform,tested_game_version) DO UPDATE SET"
        " source_region=excluded.source_region,target_region=excluded.target_region,edition=excluded.edition,"
        " required_dlc=excluded.required_dlc,status=excluded.status,limitations=excluded.limitations,"
        " source=excluded.source,tested_at=excluded.tested_at,user_confirmed=excluded.user_confirmed,notes=excluded.notes,"
        " updated_at=excluded.updated_at";
    int rc = -4;
    if (sqlite3_prepare_v2(cdb, sql, -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_text(q, 1, src.title_id, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 2, dst.title_id, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 3, src.platform, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 4, dst.platform, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 5, src.region, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 6, dst.region, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 7, tested_game_version ? tested_game_version : "", -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 8, edition ? edition : "", -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 9, required_dlc ? required_dlc : "", -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 10, status, -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 11, limitations ? limitations : "", -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 12, source ? source : "", -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 13, tested_at ? tested_at : now, -1, SQLITE_STATIC);
        sqlite3_bind_int(q, 14, user_confirmed ? 1 : 0);
        sqlite3_bind_text(q, 15, notes ? notes : "", -1, SQLITE_STATIC);
        sqlite3_bind_text(q, 16, now, -1, SQLITE_STATIC);
        if (sqlite3_step(q) == SQLITE_DONE) rc = 0;
        sqlite3_finalize(q);
    }
    sqlite3_close(cdb);
    if (rc != 0) return -4;
    sbuf_puts(out, "{\"ok\":true,\"source_title_id\":");
    sbuf_append_json_string(out, src.title_id);
    sbuf_puts(out, ",\"target_title_id\":");
    sbuf_append_json_string(out, dst.title_id);
    sbuf_puts(out, ",\"source_platform\":");
    sbuf_append_json_string(out, src.platform);
    sbuf_puts(out, ",\"target_platform\":");
    sbuf_append_json_string(out, dst.platform);
    sbuf_puts(out, ",\"source_region\":");
    sbuf_append_json_string(out, src.region);
    sbuf_puts(out, ",\"target_region\":");
    sbuf_append_json_string(out, dst.region);
    sbuf_puts(out, ",\"status\":");
    sbuf_append_json_string(out, status);
    sbuf_puts(out, ",\"user_confirmed\":");
    sbuf_puts(out, user_confirmed ? "true" : "false");
    sbuf_puts(out, ",\"updated_at\":");
    sbuf_append_json_string(out, now);
    sbuf_putc(out, '}');
    return 0;
}

int sg_gamedb_compat_list_json(const char *title_id, sbuf *out) {
    sqlite3 *db = NULL;
    if (compat_open(0, &db) != 0) {
        sbuf_puts(out, "{\"available\":true,\"entries\":[]}");
        return 0;
    }
    char filter[40] = "";
    if (title_id && title_id[0]) {
        if (normalize_title(title_id, filter, sizeof filter) != 0) filter[0] = 0;
        char *us = strchr(filter, '_'); if (us) *us = 0;
    }
    sqlite3_stmt *q = NULL;
    const char *sql =
        "SELECT source_title_id,target_title_id,source_platform,target_platform,source_region,target_region,"
        " tested_game_version,edition,required_dlc,status,limitations,source,tested_at,user_confirmed,notes,created_at,updated_at"
        " FROM save_compatibility WHERE (?1='' OR source_title_id=?1 OR target_title_id=?1) ORDER BY updated_at DESC, id DESC LIMIT 500";
    sbuf_puts(out, "{\"available\":true,\"entries\":[");
    int first = 1;
    if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK && q) {
        sqlite3_bind_text(q, 1, filter, -1, SQLITE_STATIC);
        while (sqlite3_step(q) == SQLITE_ROW) {
            if (!first) sbuf_putc(out, ','); first = 0;
            static const char *const cols[] = {"source_title_id", "target_title_id", "source_platform", "target_platform",
                "source_region", "target_region", "tested_game_version", "edition", "required_dlc", "status",
                "limitations", "source", "tested_at", "notes", "created_at", "updated_at"};
            sbuf_putc(out, '{');
            for (int i = 0; i < 13; ++i) {
                char v[512];
                if (i > 0) sbuf_putc(out, ',');
                sbuf_putc(out, '"');
                sbuf_puts(out, cols[i]); sbuf_puts(out, "\":");
                copy_col(q, i, v, sizeof v); sbuf_append_json_string(out, v);
            }
            sbuf_puts(out, ",\"user_confirmed\":");
            sbuf_puts(out, sqlite3_column_int(q, 13) ? "true" : "false");
            sbuf_puts(out, ",\"notes\":");
            char note[512]; copy_col(q, 14, note, sizeof note); sbuf_append_json_string(out, note);
            sbuf_puts(out, ",\"created_at\":");
            char ca[64]; copy_col(q, 15, ca, sizeof ca); sbuf_append_json_string(out, ca);
            sbuf_puts(out, ",\"updated_at\":");
            char ua[64]; copy_col(q, 16, ua, sizeof ua); sbuf_append_json_string(out, ua);
            sbuf_putc(out, '}');
        }
        sqlite3_finalize(q);
    }
    sqlite3_close(db);
    sbuf_puts(out, "]}");
    return 0;
}

/* ---- covers ---------------------------------------------------------------- */

static int read_small_file(const char *path, unsigned char **data, unsigned int *len) {
    struct stat st;
    if (stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 4 * 1024 * 1024) return 0;
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    unsigned char *buf = (unsigned char *)malloc((size_t)st.st_size);
    if (!buf) { fclose(f); return 0; }
    size_t n = fread(buf, 1, (size_t)st.st_size, f);
    fclose(f);
    if (n != (size_t)st.st_size) { free(buf); return 0; }
    *data = buf; *len = (unsigned int)n;
    return 1;
}

int sg_gamedb_cover(const char *title_id, unsigned char **data, unsigned int *len, char mime[24]) {
    *data = NULL; *len = 0; if (mime) mime[0] = 0;
    char title[40];
    if (normalize_title(title_id, title, sizeof title) != 0) return 0;
    char *us = strchr(title, '_'); if (us) *us = 0;
    char path[512];
    snprintf(path, sizeof path, "%s/%s.jpg", SG_GAMEDB_COVERS_DIR, title);
    if (read_small_file(path, data, len)) { if (mime) snprintf(mime, 24, "image/jpeg"); return 1; }
    snprintf(path, sizeof path, "%s/%s.png", SG_GAMEDB_COVERS_DIR, title);
    if (read_small_file(path, data, len)) { if (mime) snprintf(mime, 24, "image/png"); return 1; }
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    if (db) {
        sqlite3_stmt *q = NULL;
        const char *sql =
            "SELECT mime,data,size FROM game_covers WHERE is_placeholder=0 AND title_id=?1 ORDER BY id LIMIT 1";
        if (sqlite3_prepare_v2(db, sql, -1, &q, NULL) == SQLITE_OK && q) {
            sqlite3_bind_text(q, 1, title, -1, SQLITE_STATIC);
            if (sqlite3_step(q) == SQLITE_ROW) {
                const void *blob = sqlite3_column_blob(q, 1);
                int n = sqlite3_column_bytes(q, 1);
                if (blob && n > 0 && n <= 4 * 1024 * 1024) {
                    unsigned char *buf = (unsigned char *)malloc((size_t)n);
                    if (buf) {
                        memcpy(buf, blob, (size_t)n);
                        *data = buf; *len = (unsigned int)n;
                        if (mime) { copy_col(q, 0, mime, 24); if (!mime[0]) snprintf(mime, 24, "image/jpeg"); }
                        sqlite3_finalize(q);
                        pthread_mutex_unlock(&g_lock);
                        return 1;
                    }
                }
            }
            sqlite3_finalize(q);
        }
        /* canonical cover of the same game, then placeholder */
        sg_db_release r;
        if (lookup_release_locked(db, title, &r)) {
            if (sqlite3_prepare_v2(db, "SELECT mime,data FROM game_covers WHERE is_placeholder=0 AND game_id=?1 ORDER BY id LIMIT 1", -1, &q, NULL) == SQLITE_OK && q) {
                sqlite3_bind_int(q, 1, r.game_id);
                if (sqlite3_step(q) == SQLITE_ROW) {
                    const void *blob = sqlite3_column_blob(q, 1);
                    int n = sqlite3_column_bytes(q, 1);
                    if (blob && n > 0 && n <= 4 * 1024 * 1024) {
                        unsigned char *buf = (unsigned char *)malloc((size_t)n);
                        if (buf) {
                            memcpy(buf, blob, (size_t)n);
                            *data = buf; *len = (unsigned int)n;
                            if (mime) { copy_col(q, 0, mime, 24); if (!mime[0]) snprintf(mime, 24, "image/jpeg"); }
                            sqlite3_finalize(q);
                            pthread_mutex_unlock(&g_lock);
                            return 1;
                        }
                    }
                }
                sqlite3_finalize(q);
            }
        }
        if (sqlite3_prepare_v2(db, "SELECT mime,data FROM game_covers WHERE is_placeholder=1 ORDER BY id LIMIT 1", -1, &q, NULL) == SQLITE_OK && q) {
            if (sqlite3_step(q) == SQLITE_ROW) {
                const void *blob = sqlite3_column_blob(q, 1);
                int n = sqlite3_column_bytes(q, 1);
                if (blob && n > 0 && n <= 4 * 1024 * 1024) {
                    unsigned char *buf = (unsigned char *)malloc((size_t)n);
                    if (buf) {
                        memcpy(buf, blob, (size_t)n);
                        *data = buf; *len = (unsigned int)n;
                        if (mime) { copy_col(q, 0, mime, 24); if (!mime[0]) snprintf(mime, 24, "image/png"); }
                        sqlite3_finalize(q);
                        pthread_mutex_unlock(&g_lock);
                        return 1;
                    }
                }
            }
            sqlite3_finalize(q);
        }
    }
    pthread_mutex_unlock(&g_lock);
    return 0;
}

int sg_gamedb_has_cover(const char *title_id) {
    char title[40];
    if (normalize_title(title_id, title, sizeof title) != 0) return 0;
    char *us = strchr(title, '_'); if (us) *us = 0;
    char path[512];
    snprintf(path, sizeof path, "%s/%s.jpg", SG_GAMEDB_COVERS_DIR, title);
    struct stat st;
    if (stat(path, &st) == 0 && S_ISREG(st.st_mode)) return 1;
    snprintf(path, sizeof path, "%s/%s.png", SG_GAMEDB_COVERS_DIR, title);
    if (stat(path, &st) == 0 && S_ISREG(st.st_mode)) return 1;
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    int has = 0;
    if (db_open_locked() == 0) db = g_db;
    if (db) {
        sqlite3_stmt *q = NULL;
        if (sqlite3_prepare_v2(db, "SELECT 1 FROM game_covers WHERE is_placeholder=0 AND title_id=?1 LIMIT 1", -1, &q, NULL) == SQLITE_OK && q) {
            sqlite3_bind_text(q, 1, title, -1, SQLITE_STATIC);
            has = sqlite3_step(q) == SQLITE_ROW;
            sqlite3_finalize(q);
        }
    }
    pthread_mutex_unlock(&g_lock);
    return has;
}

int sg_gamedb_clear_cover_cache(sbuf *out) {
    long long removed = 0, bytes = 0, kept = 0;
    DIR *d = opendir(SG_GAMEDB_COVERS_DIR);
    if (d) {
        struct dirent *de;
        while ((de = readdir(d)) != NULL) {
            if (de->d_name[0] == '.') continue;
            char p[512];
            snprintf(p, sizeof p, "%s/%s", SG_GAMEDB_COVERS_DIR, de->d_name);
            struct stat st;
            if (stat(p, &st) != 0 || !S_ISREG(st.st_mode)) continue;
            if (unlink(p) == 0) { removed++; bytes += (long long)st.st_size; } else kept++;
        }
        closedir(d);
    }
    sbuf_printf(out, "{\"ok\":true,\"removed_files\":%lld,\"removed_bytes\":%lld,\"failed\":%lld}", removed, bytes, kept);
    return 0;
}

/* ---- get_games enrichment -------------------------------------------------- */

void sg_gamedb_append_game_fields(sbuf *out, const char *title_id) {
    pthread_mutex_lock(&g_lock);
    sqlite3 *db = NULL;
    if (db_open_locked() == 0) db = g_db;
    sg_db_release r;
    if (!db || !lookup_release_locked(db, title_id, &r)) {
        pthread_mutex_unlock(&g_lock);
        sbuf_puts(out, ",\"db_in_database\":false");
        return;
    }
    int variants = variant_count(db, r.game_id);
    int cover = release_has_cover(db, &r);
    pthread_mutex_unlock(&g_lock);
    sbuf_puts(out, ",\"db_in_database\":true,\"db_game_id\":");
    sbuf_printf(out, "%d,\"db_game_key\":", r.game_id);
    sbuf_append_json_string(out, r.game_key);
    sbuf_puts(out, ",\"db_canonical_name\":");
    sbuf_append_json_string(out, r.canonical_name);
    sbuf_puts(out, ",\"db_region\":");
    sbuf_append_json_string(out, r.region);
    sbuf_puts(out, ",\"db_region_raw\":");
    sbuf_append_json_string(out, r.region_raw);
    sbuf_puts(out, ",\"db_content_id\":");
    sbuf_append_json_string(out, r.content_id);
    sbuf_puts(out, ",\"db_edition\":");
    sbuf_append_json_string(out, r.edition);
    sbuf_puts(out, ",\"db_kind\":");
    sbuf_append_json_string(out, r.kind);
    sbuf_printf(out, ",\"db_variant_count\":%d,\"db_cover\":%s", variants, cover ? "true" : "false");
}
