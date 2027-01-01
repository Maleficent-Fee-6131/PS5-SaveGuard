/* Backup metadata (meta.json) for SaveGuard Agent (MIT). */
#include "sg_meta.h"

#include <stdio.h>
#include <string.h>

void sg_meta_json(sbuf *out, const sg_meta *m) {
    sbuf_puts(out, "{\n");
    sbuf_printf(out, "  \"schema_version\": %d,\n", m->schema_version ? m->schema_version : 1);
    sbuf_puts(out, "  \"backup_id\": "); sbuf_append_json_string(out, m->backup_id); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"title_id\": "); sbuf_append_json_string(out, m->title_id); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"save_title_id\": "); sbuf_append_json_string(out, m->save_title_id[0] ? m->save_title_id : m->title_id); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"game_name\": "); sbuf_append_json_string(out, m->game_name); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"platform\": "); sbuf_append_json_string(out, m->platform); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"user_id\": "); sbuf_append_json_string(out, m->user_id); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"game_version\": "); sbuf_append_json_string(out, m->game_version[0] ? m->game_version : "unknown"); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"created_at\": "); sbuf_append_json_string(out, m->created_at); sbuf_puts(out, ",\n");
    sbuf_printf(out, "  \"session_minutes\": %d,\n", m->session_minutes);
    sbuf_printf(out, "  \"size_bytes\": %lld,\n", m->size_bytes);
    sbuf_puts(out, "  \"destination\": "); sbuf_append_json_string(out, m->destination); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"backup_type\": "); sbuf_append_json_string(out, m->backup_type); sbuf_puts(out, ",\n");
    sbuf_printf(out, "  \"protected\": %s,\n", m->protected_ ? "true" : "false");
    sbuf_printf(out, "  \"compressed\": %s,\n", m->compressed ? "true" : "false");
    sbuf_puts(out, "  \"integrity_status\": "); sbuf_append_json_string(out, m->integrity_status); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"checksum\": "); sbuf_append_json_string(out, m->checksum); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"icon\": ");
    if (m->icon[0]) sbuf_append_json_string(out, m->icon);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\n");
    sbuf_printf(out, "  \"size_uncompressed_bytes\": %lld,\n", m->size_uncompressed_bytes);
    sbuf_printf(out, "  \"archive_entries\": %lld,\n", m->archive_entries);
    sbuf_puts(out, "  \"source_fingerprint\": "); sbuf_append_json_string(out, m->source_fingerprint); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"trigger\": "); sbuf_append_json_string(out, m->trigger); sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"note\": ");
    if (m->note[0]) sbuf_append_json_string(out, m->note);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"mirror\": ");
    if (m->has_mirror) {
        sbuf_puts(out, "{\"destination\": "); sbuf_append_json_string(out, m->mirror_destination);
        sbuf_puts(out, ", \"mount\": "); sbuf_append_json_string(out, m->mirror_mount);
        sbuf_puts(out, ", \"path\": "); sbuf_append_json_string(out, m->mirror_path);
        sbuf_puts(out, ", \"metadata_path\": "); sbuf_append_json_string(out, m->mirror_metadata_path);
        sbuf_puts(out, ", \"crc32\": "); sbuf_append_json_string(out, m->mirror_crc32);
        sbuf_printf(out, ", \"verified\": %s", m->mirror_verified ? "true" : "false");
        if (m->mirror_fallback_from[0]) { sbuf_puts(out, ", \"fallback_from\": "); sbuf_append_json_string(out, m->mirror_fallback_from); }
        sbuf_putc(out, '}');
    } else {
        sbuf_puts(out, "null");
    }
    sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"extra_mirrors\": [");
    for (int i = 0; i < m->extra_mirror_count && i < 4; i++) {
        if (i) sbuf_puts(out, ", ");
        sbuf_puts(out, "{\"destination\": "); sbuf_append_json_string(out, m->extra_mirrors[i].destination);
        sbuf_puts(out, ", \"mount\": "); sbuf_append_json_string(out, m->extra_mirrors[i].mount);
        sbuf_puts(out, ", \"path\": "); sbuf_append_json_string(out, m->extra_mirrors[i].path);
        sbuf_puts(out, ", \"metadata_path\": "); sbuf_append_json_string(out, m->extra_mirrors[i].metadata_path);
        sbuf_puts(out, ", \"crc32\": "); sbuf_append_json_string(out, m->extra_mirrors[i].crc32);
        sbuf_printf(out, ", \"verified\": %s", m->extra_mirrors[i].verified ? "true" : "false");
        if (m->extra_mirrors[i].fallback_from[0]) { sbuf_puts(out, ", \"fallback_from\": "); sbuf_append_json_string(out, m->extra_mirrors[i].fallback_from); }
        sbuf_putc(out, '}');
    }
    sbuf_puts(out, "],\n");
    sbuf_puts(out, "  \"mirror_errors\": [");
    for (int i = 0; i < m->mirror_error_count && i < 4; i++) {
        if (i) sbuf_puts(out, ", ");
        sbuf_puts(out, "{\"destination\": "); sbuf_append_json_string(out, m->mirror_error_destination[i]);
        sbuf_puts(out, ", \"error_code\": "); sbuf_append_json_string(out, m->mirror_error_code[i]); sbuf_putc(out, '}');
    }
    sbuf_puts(out, "],\n");
    sbuf_puts(out, "  \"last_verified_at\": ");
    if (m->last_verified_at[0]) sbuf_append_json_string(out, m->last_verified_at);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\n");
    sbuf_puts(out, "  \"restored_at\": ");
    if (m->restored_at[0]) sbuf_append_json_string(out, m->restored_at);
    else sbuf_puts(out, "null");
    sbuf_puts(out, ",\n");
    sbuf_printf(out, "  \"restored_count\": %d,\n", m->restored_count);
    sbuf_puts(out, "  \"created_by\": "); sbuf_append_json_string(out, m->created_by); sbuf_puts(out, "\n");
    sbuf_puts(out, "}");
}

static void mget_str(const jval *obj, const char *key, char *out, size_t cap) {
    const char *s = sg_jstr(sg_jget(obj, key));
    snprintf(out, cap, "%s", s ? s : "");
}

int sg_meta_from_json(const jval *obj, sg_meta *m) {
    if (!obj || obj->t != JV_OBJ) return -1;
    memset(m, 0, sizeof *m);
    m->schema_version = (int)sg_jint(sg_jget(obj, "schema_version"), 1);
    mget_str(obj, "backup_id", m->backup_id, sizeof m->backup_id);
    mget_str(obj, "title_id", m->title_id, sizeof m->title_id);
    mget_str(obj, "save_title_id", m->save_title_id, sizeof m->save_title_id);
    if (!m->save_title_id[0]) snprintf(m->save_title_id, sizeof m->save_title_id, "%s", m->title_id);
    mget_str(obj, "game_name", m->game_name, sizeof m->game_name);
    mget_str(obj, "platform", m->platform, sizeof m->platform);
    mget_str(obj, "user_id", m->user_id, sizeof m->user_id);
    mget_str(obj, "game_version", m->game_version, sizeof m->game_version);
    if (!m->game_version[0]) snprintf(m->game_version, sizeof m->game_version, "unknown");
    mget_str(obj, "created_at", m->created_at, sizeof m->created_at);
    m->session_minutes = (int)sg_jint(sg_jget(obj, "session_minutes"), 0);
    m->size_bytes = sg_jint(sg_jget(obj, "size_bytes"), 0);
    mget_str(obj, "destination", m->destination, sizeof m->destination);
    mget_str(obj, "backup_type", m->backup_type, sizeof m->backup_type);
    m->protected_ = sg_jbool(sg_jget(obj, "protected"), 0);
    m->compressed = sg_jbool(sg_jget(obj, "compressed"), 1);
    mget_str(obj, "integrity_status", m->integrity_status, sizeof m->integrity_status);
    if (!m->integrity_status[0]) snprintf(m->integrity_status, sizeof m->integrity_status, "unverified");
    mget_str(obj, "checksum", m->checksum, sizeof m->checksum);
    mget_str(obj, "icon", m->icon, sizeof m->icon);
    m->size_uncompressed_bytes = sg_jint(sg_jget(obj, "size_uncompressed_bytes"), 0);
    m->archive_entries = sg_jint(sg_jget(obj, "archive_entries"), 0);
    mget_str(obj, "source_fingerprint", m->source_fingerprint, sizeof m->source_fingerprint);
    mget_str(obj, "trigger", m->trigger, sizeof m->trigger);
    mget_str(obj, "note", m->note, sizeof m->note);
    mget_str(obj, "last_verified_at", m->last_verified_at, sizeof m->last_verified_at);
    mget_str(obj, "restored_at", m->restored_at, sizeof m->restored_at);
    m->restored_count = (int)sg_jint(sg_jget(obj, "restored_count"), 0);
    mget_str(obj, "created_by", m->created_by, sizeof m->created_by);
    const jval *mir = sg_jget(obj, "mirror");
    if (mir && mir->t == JV_OBJ) {
        m->has_mirror = 1;
        mget_str(mir, "destination", m->mirror_destination, sizeof m->mirror_destination);
        mget_str(mir, "mount", m->mirror_mount, sizeof m->mirror_mount);
        mget_str(mir, "path", m->mirror_path, sizeof m->mirror_path);
        mget_str(mir, "metadata_path", m->mirror_metadata_path, sizeof m->mirror_metadata_path);
        mget_str(mir, "crc32", m->mirror_crc32, sizeof m->mirror_crc32);
        m->mirror_verified = sg_jbool(sg_jget(mir, "verified"), 0);
        mget_str(mir, "fallback_from", m->mirror_fallback_from, sizeof m->mirror_fallback_from);
    }
    const jval *xmir = sg_jget(obj, "extra_mirrors");
    if (xmir && xmir->t == JV_ARR) {
        for (size_t i = 0; i < sg_jlen(xmir) && m->extra_mirror_count < 4; i++) {
            const jval *x = sg_jat(xmir, i);
            if (!x || x->t != JV_OBJ) continue;
            int k = m->extra_mirror_count++;
            mget_str(x, "destination", m->extra_mirrors[k].destination, sizeof m->extra_mirrors[k].destination);
            mget_str(x, "mount", m->extra_mirrors[k].mount, sizeof m->extra_mirrors[k].mount);
            mget_str(x, "path", m->extra_mirrors[k].path, sizeof m->extra_mirrors[k].path);
            mget_str(x, "metadata_path", m->extra_mirrors[k].metadata_path, sizeof m->extra_mirrors[k].metadata_path);
            mget_str(x, "crc32", m->extra_mirrors[k].crc32, sizeof m->extra_mirrors[k].crc32);
            m->extra_mirrors[k].verified = sg_jbool(sg_jget(x, "verified"), 0);
            mget_str(x, "fallback_from", m->extra_mirrors[k].fallback_from, sizeof m->extra_mirrors[k].fallback_from);
        }
    }
    const jval *merr = sg_jget(obj, "mirror_errors");
    if (merr && merr->t == JV_ARR) {
        for (size_t i = 0; i < sg_jlen(merr) && m->mirror_error_count < 4; i++) {
            const jval *x = sg_jat(merr, i);
            if (!x || x->t != JV_OBJ) continue;
            int k = m->mirror_error_count++;
            mget_str(x, "destination", m->mirror_error_destination[k], sizeof m->mirror_error_destination[k]);
            mget_str(x, "error_code", m->mirror_error_code[k], sizeof m->mirror_error_code[k]);
        }
    }
    return m->backup_id[0] ? 0 : -1;
}
