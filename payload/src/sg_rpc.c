/* JSON-RPC 2.0 dispatch for the SaveGuard Agent (MIT). */
#include "sg_rpc.h"
#include "sg_engine.h"
#include "sg_config.h"
#include "sg_log.h"
#include "sg_json.h"
#include "sg_gamedb.h"
#include "sg_native.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ------------------------------------------------------------------ */
/* response helpers                                                    */
/* ------------------------------------------------------------------ */

static void rpc_error_num(sbuf *out, const char *id_json, int code, const char *message, const char *data_json) {
    sbuf_printf(out, "{\"jsonrpc\":\"2.0\",\"id\":%s,\"error\":{\"code\":%d,\"message\":", id_json ? id_json : "null", code);
    sbuf_append_json_string(out, message);
    if (data_json) {
        sbuf_puts(out, ",\"data\":");
        sbuf_puts(out, data_json);
    }
    sbuf_puts(out, "}}");
}

static void rpc_invalid_params(sbuf *out, const char *id_json, const char *msg) {
    sbuf data;
    sbuf_init(&data);
    sbuf_puts(&data, "{\"reason\":");
    sbuf_append_json_string(&data, msg);
    sbuf_putc(&data, '}');
    char full[400];
    snprintf(full, sizeof full, "Invalid parameters: %s", msg);
    rpc_error_num(out, id_json, -32602, full, data.data);
    sbuf_free(&data);
}

static void rpc_sg_error(sbuf *out, const char *id_json, const sg_err *e) {
    sbuf_puts(out, "{\"jsonrpc\":\"2.0\",\"id\":");
    sbuf_puts(out, id_json ? id_json : "null");
    sbuf_puts(out, ",\"error\":{\"code\":");
    sbuf_append_json_string(out, e->code);
    sbuf_puts(out, ",\"message\":");
    sbuf_append_json_string(out, e->message);
    sbuf_puts(out, ",\"message_key\":");
    sbuf_append_json_string(out, e->message_key);
    if (e->details[0]) {
        sbuf_puts(out, ",\"details\":");
        sbuf_puts(out, e->details);
    }
    sbuf_puts(out, "}}");
}

static void rpc_success(sbuf *out, const char *id_json, const sbuf *result) {
    sbuf_puts(out, "{\"jsonrpc\":\"2.0\",\"id\":");
    sbuf_puts(out, id_json ? id_json : "null");
    sbuf_puts(out, ",\"result\":");
    sbuf_append(out, result->data ? result->data : "null", result->data ? result->len : 4);
    sbuf_putc(out, '}');
}

/* ------------------------------------------------------------------ */
/* parameter helpers                                                   */
/* ------------------------------------------------------------------ */

static int p_unknown_key(const jval *params, const char *const *allowed, int nallowed, char *bad, size_t badcap) {
    if (!params || params->t != JV_OBJ) return 0;
    for (size_t i = 0; i < params->u.obj.n; i++) {
        int ok = 0;
        for (int k = 0; k < nallowed; k++)
            if (strcmp(params->u.obj.keys[i], allowed[k]) == 0) ok = 1;
        if (!ok) {
            snprintf(bad, badcap, "unknown parameter '%s'", params->u.obj.keys[i]);
            return 1;
        }
    }
    return 0;
}

static int p_valid_user_key(const char *s) {
    if (!s || strncmp(s, "user_", 5) != 0 || strlen(s) != 13) return 0;
    for (int i = 5; i < 13; i++)
        if (!isxdigit((unsigned char)s[i])) return 0;
    return 1;
}

static int p_opt_str(const jval *params, const char *key, char *out, size_t cap, char *err, size_t errcap, int *is_set) {
    const jval *v = sg_jget(params, key);
    if (is_set) *is_set = 0;
    if (!v || v->t == JV_NULL) return 0;
    if (v->t != JV_STR) {
        snprintf(err, errcap, "%s must be a string", key);
        return -1;
    }
    snprintf(out, cap, "%s", v->u.s);
    if (is_set) *is_set = 1;
    return 0;
}

/* ------------------------------------------------------------------ */
/* individual methods                                                  */
/* ------------------------------------------------------------------ */

static void do_get_config(sbuf *res) {
    sg_config cfg;
    sg_config_copy(&cfg);
    char last[32];
    sg_config_last_reload(last);
    sbuf_puts(res, "{\"config\":");
    sg_config_json(&cfg, res);
    sbuf_printf(res, ",\"revision\":%d,\"warnings\":", sg_config_revision());
    sg_config_warnings_json(res);
    sbuf_printf(res, ",\"path\":\"%s/config.json\",\"last_reload_at\":", SG_DATA_DIR);
    sbuf_append_json_string(res, last);
    sbuf_putc(res, '}');
}

static void do_set_config(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    char bad[160];
    static const char *const allowed[] = {"config", "patch"};
    if (p_unknown_key(params, allowed, 2, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    const jval *cfgv = sg_jget(params, "config");
    const jval *patchv = sg_jget(params, "patch");
    int has_cfg = cfgv && cfgv->t != JV_NULL;
    int has_patch = patchv && patchv->t != JV_NULL;
    if (has_cfg == has_patch) {
        rpc_invalid_params(resp, id_json, "Specify exactly one of config and patch");
        return;
    }
    const jval *src = has_cfg ? cfgv : patchv;
    if (src->t != JV_OBJ) {
        rpc_invalid_params(resp, id_json, has_cfg ? "config must be a JSON object" : "patch must be a JSON object");
        return;
    }
    sbuf errors;
    sbuf_init(&errors);
    int rc = sg_config_apply(src, has_cfg ? 1 : 0, &errors);
    if (rc == -1) {
        sg_err e;
        char det[1200];
        snprintf(det, sizeof det, "{\"errors\":%s}", errors.data ? errors.data : "[]");
        sg_err_set(&e, "E008", "config_invalid", "Invalid configuration", det);
        rpc_sg_error(resp, id_json, &e);
        sbuf_free(&errors);
        return;
    }
    sbuf_free(&errors);
    if (rc == -2) {
        sg_err e;
        sg_err_set(&e, "E099", "config_save_failed", "Could not save configuration", NULL);
        rpc_sg_error(resp, id_json, &e);
        return;
    }
    sg_config cfg;
    sg_config_copy(&cfg);
    sbuf_puts(res, "{\"config\":");
    sg_config_json(&cfg, res);
    sbuf_printf(res, ",\"revision\":%d,\"warnings\":[],\"path\":\"%s/config.json\"}", sg_config_revision(), SG_DATA_DIR);
}

static void do_get_backups(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"title_id", "user_id", "integrity_status", "protected", "destination",
                                          "backup_type", "limit", "offset"};
    char bad[160], err[200] = "";
    if (p_unknown_key(params, allowed, 8, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    char title[64] = "", user[32] = "", integ[32] = "", dest[32] = "", btype[32] = "";
    int prot = -1, limit = 200, offset = 0;
    int is_set = 0;
    if (p_opt_str(params, "title_id", title, sizeof title, err, sizeof err, &is_set) != 0) goto invalid;
    if (p_opt_str(params, "user_id", user, sizeof user, err, sizeof err, &is_set) != 0) goto invalid;
    if (user[0] && !p_valid_user_key(user)) {
        snprintf(err, sizeof err, "user_id must follow the pattern user_xxxxxxxx");
        goto invalid;
    }
    if (p_opt_str(params, "integrity_status", integ, sizeof integ, err, sizeof err, &is_set) != 0) goto invalid;
    if (integ[0] && strcmp(integ, "verified") != 0 && strcmp(integ, "unverified") != 0 &&
        strcmp(integ, "corrupt") != 0 && strcmp(integ, "missing") != 0) {
        snprintf(err, sizeof err, "integrity_status must be verified, unverified, corrupt or missing");
        goto invalid;
    }
    if (p_opt_str(params, "destination", dest, sizeof dest, err, sizeof err, &is_set) != 0) goto invalid;
    if (dest[0] && strcmp(dest, "m2") != 0 && strcmp(dest, "usb") != 0 && strcmp(dest, "internal") != 0 && strcmp(dest, "local") != 0) {
        snprintf(err, sizeof err, "destination must be m2, usb, internal or local");
        goto invalid;
    }
    if (p_opt_str(params, "backup_type", btype, sizeof btype, err, sizeof err, &is_set) != 0) goto invalid;
    if (btype[0] && strcmp(btype, "automatic") != 0 && strcmp(btype, "manual") != 0 && strcmp(btype, "pre_restore") != 0) {
        snprintf(err, sizeof err, "backup_type must be automatic, manual or pre_restore");
        goto invalid;
    }
    {
        const jval *pv = sg_jget(params, "protected");
        if (pv && pv->t != JV_NULL) {
            if (pv->t != JV_BOOL) {
                snprintf(err, sizeof err, "protected must be true or false");
                goto invalid;
            }
            prot = pv->u.b ? 1 : 0;
        }
        const jval *lv = sg_jget(params, "limit");
        if (lv && lv->t != JV_NULL) {
            if (lv->t != JV_NUM || !lv->u.num.is_int || lv->u.num.i < 1 || lv->u.num.i > 1000) {
                snprintf(err, sizeof err, "limit must be an integer from 1 to 1000");
                goto invalid;
            }
            limit = (int)lv->u.num.i;
        }
        const jval *ov = sg_jget(params, "offset");
        if (ov && ov->t != JV_NULL) {
            if (ov->t != JV_NUM || !ov->u.num.is_int || ov->u.num.i < 0) {
                snprintf(err, sizeof err, "offset must be an integer >= 0");
                goto invalid;
            }
            offset = (int)ov->u.num.i;
        }
    }
    if (title[0]) {
        for (char *p = title; *p; p++) *p = (char)toupper((unsigned char)*p);
    }
    if (sg_engine_backups_json(title, user, integ, prot, dest, btype, limit, offset, res) != 0)
        rpc_error_num(resp, id_json, -32603, "Internal error", "{\"reason\":\"backup_list_unavailable\"}");
    return;
invalid:
    rpc_invalid_params(resp, id_json, err);
}

static void do_create_backup(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"title_id", "user_id", "user_ids", "note", "notify"};
    char bad[160], err[200] = "";
    if (p_unknown_key(params, allowed, 5, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    const jval *tv = sg_jget(params, "title_id");
    if (!tv || tv->t != JV_STR || !tv->u.s[0]) {
        rpc_invalid_params(resp, id_json, "title_id must be a non-empty string");
        return;
    }
    char user[32] = "", note[SG_NOTE_BUF] = "";
    int has_user = 0, has_note = 0;
    if (p_opt_str(params, "user_id", user, sizeof user, err, sizeof err, &has_user) != 0) goto invalid;
    if (has_user && !p_valid_user_key(user)) {
        snprintf(err, sizeof err, "user_id must follow the pattern user_xxxxxxxx");
        goto invalid;
    }
    {
        const jval *nv = sg_jget(params, "note");
        if (nv && nv->t != JV_NULL) {
            if (nv->t != JV_STR || !nv->u.s) {
                snprintf(err, sizeof err, "note must be a string");
                goto invalid;
            }
            if (sg_note_normalize(note, sizeof note, nv->u.s) != 0) {
                snprintf(err, sizeof err, "note must be at most 300 characters");
                goto invalid;
            }
            has_note = 1;
        }
    }
    const jval *uids = sg_jget(params, "user_ids");
    if (uids && uids->t == JV_NULL) uids = NULL;
    if (uids) {
        if (uids->t != JV_ARR || uids->u.arr.n == 0) {
            snprintf(err, sizeof err, "user_ids must be a non-empty list of strings");
            goto invalid;
        }
        for (size_t i = 0; i < uids->u.arr.n; i++) {
            const char *u = sg_jstr(uids->u.arr.items[i]);
            if (!u || !p_valid_user_key(u)) {
                snprintf(err, sizeof err, "each entry in user_ids must follow the pattern user_xxxxxxxx");
                goto invalid;
            }
        }
    }
    if (has_user && uids) {
        snprintf(err, sizeof err, "user_id and user_ids are mutually exclusive");
        goto invalid;
    }
    int notify = 1;
    const jval *nv = sg_jget(params, "notify");
    if (nv && nv->t != JV_NULL) {
        if (nv->t != JV_BOOL) {
            snprintf(err, sizeof err, "notify must be true or false");
            goto invalid;
        }
        notify = nv->u.b ? 1 : 0;
    }
    {
        sg_err e;
        sg_err_clear(&e);
        sbuf_puts(res, "");
        if (sg_engine_create_backup(tv->u.s, has_user ? user : NULL, uids, has_note ? note : NULL, notify, res, &e) != 0) {
            rpc_sg_error(resp, id_json, &e);
            return;
        }
    }
    return;
invalid:
    rpc_invalid_params(resp, id_json, err);
}

static void do_restore_backup(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"backup_id", "user_id"};
    char bad[160], err[200] = "", user[32] = "";
    if (p_unknown_key(params, allowed, 2, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    const jval *bv = sg_jget(params, "backup_id");
    if (!bv || bv->t != JV_STR || !bv->u.s[0]) {
        rpc_invalid_params(resp, id_json, "backup_id must be a non-empty string");
        return;
    }
    int has_user = 0;
    if (p_opt_str(params, "user_id", user, sizeof user, err, sizeof err, &has_user) != 0) goto invalid;
    if (has_user && !p_valid_user_key(user)) {
        snprintf(err, sizeof err, "user_id must follow the pattern user_xxxxxxxx");
        goto invalid;
    }
    {
        sg_err e;
        sg_err_clear(&e);
        if (sg_engine_restore_backup(bv->u.s, has_user ? user : NULL, res, &e) != 0) {
            rpc_sg_error(resp, id_json, &e);
            return;
        }
    }
    return;
invalid:
    rpc_invalid_params(resp, id_json, err);
}

static void do_simple_backup_id(const char *method, const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    char bad[160];
    static const char *const allowed[] = {"backup_id"};
    if (p_unknown_key(params, allowed, 1, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    const jval *bv = sg_jget(params, "backup_id");
    if (!bv || bv->t != JV_STR || !bv->u.s[0]) {
        rpc_invalid_params(resp, id_json, "backup_id must be a non-empty string");
        return;
    }
    sg_err e;
    sg_err_clear(&e);
    int rc;
    if (strcmp(method, "delete_backup") == 0) rc = sg_engine_delete_backup(bv->u.s, res, &e);
    else if (strcmp(method, "verify_backup") == 0) rc = sg_engine_verify_backup(bv->u.s, res, &e);
    else if (strcmp(method, "repair_backup_mirrors") == 0) rc = sg_engine_repair_mirrors(bv->u.s, res, &e);
    else rc = -1;
    if (rc != 0) rpc_sg_error(resp, id_json, &e);
}

static void do_protect_backup(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"backup_id", "protected"};
    char bad[160];
    if (p_unknown_key(params, allowed, 2, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    const jval *bv = sg_jget(params, "backup_id");
    const jval *pv = sg_jget(params, "protected");
    if (!bv || bv->t != JV_STR || !bv->u.s[0]) {
        rpc_invalid_params(resp, id_json, "backup_id must be a non-empty string");
        return;
    }
    if (!pv || pv->t != JV_BOOL) {
        rpc_invalid_params(resp, id_json, "protected must be true or false");
        return;
    }
    sg_err e;
    sg_err_clear(&e);
    if (sg_engine_protect_backup(bv->u.s, pv->u.b ? 1 : 0, res, &e) != 0) rpc_sg_error(resp, id_json, &e);
}

static void do_get_progress(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"operation_id", "limit"};
    char bad[160], err[200] = "", opid[64] = "";
    if (p_unknown_key(params, allowed, 2, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    int has_op = 0, limit = 20;
    if (p_opt_str(params, "operation_id", opid, sizeof opid, err, sizeof err, &has_op) != 0) {
        rpc_invalid_params(resp, id_json, err);
        return;
    }
    const jval *lv = sg_jget(params, "limit");
    if (lv && lv->t != JV_NULL) {
        if (lv->t != JV_NUM || !lv->u.num.is_int || lv->u.num.i < 1 || lv->u.num.i > 100) {
            rpc_invalid_params(resp, id_json, "limit must be an integer from 1 to 100");
            return;
        }
        limit = (int)lv->u.num.i;
    }
    sg_err e;
    sg_err_clear(&e);
    if (sg_engine_progress_json(has_op ? opid : NULL, limit, res, &e) != 0) rpc_sg_error(resp, id_json, &e);
}

static void do_get_logs(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"level", "since", "limit", "event"};
    char bad[160], err[200] = "", level[16] = "", since_iso[32] = "", event[64] = "";
    if (p_unknown_key(params, allowed, 4, bad, sizeof bad)) {
        rpc_invalid_params(resp, id_json, bad);
        return;
    }
    int is_set = 0, limit = 100;
    if (p_opt_str(params, "level", level, sizeof level, err, sizeof err, &is_set) != 0) goto invalid;
    if (level[0]) {
        for (char *p = level; *p; p++) *p = (char)tolower((unsigned char)*p);
        if (strcmp(level, "debug") != 0 && strcmp(level, "info") != 0 && strcmp(level, "warning") != 0 && strcmp(level, "error") != 0) {
            snprintf(err, sizeof err, "level must be debug, info, warning or error");
            goto invalid;
        }
    }
    if (p_opt_str(params, "event", event, sizeof event, err, sizeof err, &is_set) != 0) goto invalid;
    const jval *sv = sg_jget(params, "since");
    if (sv && sv->t != JV_NULL) {
        if (sv->t == JV_NUM) {
            sg_iso_time((int64_t)sv->u.num.d, since_iso);
        } else if (sv->t == JV_STR) {
            snprintf(since_iso, sizeof since_iso, "%s", sv->u.s);
        } else {
            snprintf(err, sizeof err, "since must be an ISO timestamp or Unix time");
            goto invalid;
        }
    }
    const jval *lv = sg_jget(params, "limit");
    if (lv && lv->t != JV_NULL) {
        if (lv->t != JV_NUM || !lv->u.num.is_int || lv->u.num.i < 1 || lv->u.num.i > 500) {
            snprintf(err, sizeof err, "limit must be an integer from 1 to 500");
            goto invalid;
        }
        limit = (int)lv->u.num.i;
    }
    if (sg_logs_query_json(res, level[0] ? level : NULL, since_iso[0] ? since_iso : NULL, event[0] ? event : NULL, limit) != 0) {
        rpc_invalid_params(resp, id_json, "Could not retrieve logs");
    }
    return;
invalid:
    rpc_invalid_params(resp, id_json, err);
}


/* ------------------------------------------------------------------ */
/* game database / compatibility methods                               */
/* ------------------------------------------------------------------ */

static int r_opt_int(const jval *params, const char *key, int def, int min, int max, int *out, char *bad, size_t badcap) {
    const jval *v = sg_jget(params, key);
    if (!v || v->t == JV_NULL) { *out = def; return 0; }
    if (v->t != JV_NUM || !v->u.num.is_int) { snprintf(bad, badcap, "%s must be an integer", key); return -1; }
    long long n = sg_jint(v, def);
    if (n < min || n > max) { snprintf(bad, badcap, "%s must be between %d and %d", key, min, max); return -1; }
    *out = (int)n;
    return 0;
}

static int r_req_str(const jval *params, const char *key, char *out, size_t cap, char *bad, size_t badcap) {
    const jval *v = sg_jget(params, key);
    if (!v || v->t != JV_STR || !v->u.s[0]) { snprintf(bad, badcap, "%s must be a non-empty string", key); return -1; }
    if (strlen(v->u.s) >= cap) { snprintf(bad, badcap, "%s is too long", key); return -1; }
    snprintf(out, cap, "%s", v->u.s);
    return 0;
}

static void do_gamedb_info(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    char bad[160];
    if (p_unknown_key(params, NULL, 0, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    sg_gamedb_info_json(res);
}

static void do_gamedb_search(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"query", "platform", "region", "kind", "limit", "offset"};
    char bad[160], query[160] = "", platform[16] = "", region[16] = "", kind[32] = "";
    if (p_unknown_key(params, allowed, 6, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (p_opt_str(params, "query", query, sizeof query, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "platform", platform, sizeof platform, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "region", region, sizeof region, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "kind", kind, sizeof kind, bad, sizeof bad, NULL) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    if (platform[0] && strcmp(platform, "PS4") && strcmp(platform, "PS5") && strcmp(platform, "OTHER")) {
        rpc_invalid_params(resp, id_json, "platform must be PS4, PS5 or OTHER"); return;
    }
    if (region[0] && strcmp(region, "US") && strcmp(region, "EU") && strcmp(region, "JP") && strcmp(region, "AS") &&
        strcmp(region, "KR") && strcmp(region, "INT") && strcmp(region, "UNK")) {
        rpc_invalid_params(resp, id_json, "unknown region code"); return;
    }
    if (kind[0] && strcmp(kind, "game") && strcmp(kind, "dlc_or_addon") && strcmp(kind, "app_or_media")) {
        rpc_invalid_params(resp, id_json, "kind must be game, dlc_or_addon or app_or_media"); return;
    }
    int limit = 25, offset = 0;
    if (r_opt_int(params, "limit", 25, 1, 100, &limit, bad, sizeof bad) != 0 ||
        r_opt_int(params, "offset", 0, 0, 1000000, &offset, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    sg_gamedb_search_json(query, platform, region, kind, limit, offset, res);
}

static void do_gamedb_game(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"title_id"};
    char bad[160], title[40];
    if (p_unknown_key(params, allowed, 1, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "title_id", title, sizeof title, bad, sizeof bad) != 0 || !sg_valid_title(title)) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "title_id is invalid"); return;
    }
    sg_gamedb_game_json(title, res);
}

static void do_gamedb_variants(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"title_id", "limit", "offset"};
    char bad[160], title[40];
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "title_id", title, sizeof title, bad, sizeof bad) != 0 || !sg_valid_title(title)) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "title_id is invalid"); return;
    }
    int limit = 100, offset = 0;
    if (r_opt_int(params, "limit", 100, 1, 100, &limit, bad, sizeof bad) != 0 ||
        r_opt_int(params, "offset", 0, 0, 1000000, &offset, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    sg_gamedb_variants_json(title, limit, offset, res);
}

static void do_check_reregion(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"source_title_id", "target_title_id", "tested_game_version"};
    char bad[160], src[40], dst[40], ver[80] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "source_title_id", src, sizeof src, bad, sizeof bad) != 0 || !sg_valid_title(src) ||
        r_req_str(params, "target_title_id", dst, sizeof dst, bad, sizeof bad) != 0 || !sg_valid_title(dst)) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "invalid title_id"); return;
    }
    if (p_opt_str(params, "tested_game_version", ver, sizeof ver, bad, sizeof bad, NULL) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    sg_gamedb_check_reregion_json(src, dst, ver[0] ? ver : NULL, res);
}

static void do_set_compat(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"source_title_id", "target_title_id", "status", "tested_game_version",
        "edition", "required_dlc", "limitations", "source", "tested_at", "user_confirmed", "notes"};
    char bad[160], src[40], dst[40], status[32], ver[80] = "", edition[80] = "", dlc[256] = "", limits[512] = "",
         source[256] = "", tested_at[40] = "", notes[512] = "";
    if (p_unknown_key(params, allowed, 11, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "source_title_id", src, sizeof src, bad, sizeof bad) != 0 || !sg_valid_title(src) ||
        r_req_str(params, "target_title_id", dst, sizeof dst, bad, sizeof bad) != 0 || !sg_valid_title(dst) ||
        r_req_str(params, "status", status, sizeof status, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "invalid parameters"); return;
    }
    if (p_opt_str(params, "tested_game_version", ver, sizeof ver, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "edition", edition, sizeof edition, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "required_dlc", dlc, sizeof dlc, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "limitations", limits, sizeof limits, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "source", source, sizeof source, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "tested_at", tested_at, sizeof tested_at, bad, sizeof bad, NULL) != 0 ||
        p_opt_str(params, "notes", notes, sizeof notes, bad, sizeof bad, NULL) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    int confirmed = 0;
    const jval *uv = sg_jget(params, "user_confirmed");
    if (uv && uv->t != JV_NULL) {
        if (uv->t != JV_BOOL) { rpc_invalid_params(resp, id_json, "user_confirmed must be true or false"); return; }
        confirmed = uv->u.b;
    }
    int rc = sg_gamedb_set_compat(src, dst, status, ver, edition, dlc, limits, source, tested_at, confirmed, notes, res);
    if (rc == -1) { rpc_invalid_params(resp, id_json, "invalid compatibility status"); return; }
    if (rc == -2) { rpc_invalid_params(resp, id_json, "source_title_id or target_title_id not found in game database"); return; }
    if (rc != 0) {
        rpc_error_num(resp, id_json, -32603, "Internal error", "{\"reason\":\"compatibility_database_unavailable\"}");
        return;
    }
}

static void do_compat_list(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"title_id"};
    char bad[160], title[40] = "";
    if (p_unknown_key(params, allowed, 1, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (p_opt_str(params, "title_id", title, sizeof title, bad, sizeof bad, NULL) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    sg_gamedb_compat_list_json(title, res);
}

static void do_gamedb_install_update(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    char bad[160], det[160] = "";
    if (p_unknown_key(params, NULL, 0, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (sg_gamedb_install_update_file(SG_GAMEDB_UPDATE_PATH, res, det, sizeof det) != 0) {
        const char *why = det[0] ? det : "gamedb_update_failed";
        char data[256], logdet[300];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", why);
        snprintf(logdet, sizeof logdet, "{\"reason\":\"%s\",\"staging_path\":\"%s\"}", why, SG_GAMEDB_UPDATE_PATH);
        sg_log_add("error", "gamedb_update_failed", "Game database update failed; old database kept", logdet);
        rpc_error_num(resp, id_json, -32603, "Game database update failed", data);
    } else {
        sg_log_add("info", "gamedb_updated", "Game database update installed and reloaded", NULL);
    }
}

static void do_compat_sync_export(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"after_id"};
    char bad[160];
    int after_id = 0;
    if (p_unknown_key(params, allowed, 1, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_opt_int(params, "after_id", 0, 0, 2147483647, &after_id, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    sg_gamedb_compat_sync_export_json(after_id, res);
}

static void do_compat_sync_apply(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"revision", "accepted", "entries"};
    char bad[160];
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    const jval *rv = sg_jget(params, "revision");
    const jval *accepted = sg_jget(params, "accepted");
    const jval *entries = sg_jget(params, "entries");
    if (!rv || rv->t != JV_NUM || !rv->u.num.is_int || rv->u.num.i < 0) {
        rpc_invalid_params(resp, id_json, "revision must be a non-negative integer"); return;
    }
    if (!accepted || accepted->t != JV_ARR || !entries || entries->t != JV_ARR) {
        rpc_invalid_params(resp, id_json, "accepted and entries must be arrays"); return;
    }
    int rc = sg_gamedb_compat_sync_apply_json(rv->u.num.i, accepted, entries, res);
    if (rc == -1) { rpc_invalid_params(resp, id_json, "invalid or too many sync entries"); return; }
    if (rc != 0) {
        rpc_error_num(resp, id_json, -32603, "Internal error", "{\"reason\":\"compatibility_sync_failed\"}");
        return;
    }
}

static void do_native_inspect_save_copy(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"path"};
    char bad[160], path[512], err[192] = "";
    if (p_unknown_key(params, allowed, 1, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "path", path, sizeof path, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "path is required"); return;
    }
    int rc = sg_native_inspect_save_copy_json(path, res, err, sizeof err);
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid path"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_copy_diagnostic_failed");
        rpc_error_num(resp, id_json, -32603, "Native save copy diagnostic failed", data);
        return;
    }
}

static void do_native_patch_test_copy(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"path", "target_title_id"};
    char bad[160], path[512], target[40], err[192] = "";
    if (p_unknown_key(params, allowed, 2, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "path", path, sizeof path, bad, sizeof bad) != 0 ||
        r_req_str(params, "target_title_id", target, sizeof target, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "path and target_title_id are required"); return;
    }
    int rc = sg_native_patch_test_copy_json(path, target, res, err, sizeof err);
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_patch_test_failed");
        rpc_error_num(resp, id_json, -32603, "Native patch test failed", data);
        return;
    }
}

static void do_native_install_test_copy(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"path", "target_title_id", "user_id"};
    char bad[160], path[512], target[40], user[40], err[192] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "path", path, sizeof path, bad, sizeof bad) != 0 ||
        r_req_str(params, "target_title_id", target, sizeof target, bad, sizeof bad) != 0 ||
        r_req_str(params, "user_id", user, sizeof user, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "path, target_title_id and user_id are required"); return;
    }
    int rc = sg_native_install_test_copy_json(path, target, user, res, err, sizeof err);
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_install_test_failed");
        rpc_error_num(resp, id_json, -32603, "Native install test failed", data);
        return;
    }
}

static void do_native_rollback_test_install(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"target_title_id", "user_id", "dir_name"};
    char bad[160], target[40], user[40], dir[256], err[192] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "target_title_id", target, sizeof target, bad, sizeof bad) != 0 ||
        r_req_str(params, "user_id", user, sizeof user, bad, sizeof bad) != 0 ||
        r_req_str(params, "dir_name", dir, sizeof dir, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "target_title_id, user_id and dir_name are required"); return;
    }
    int rc = sg_native_rollback_test_install_json(target, user, dir, res, err, sizeof err);
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_rollback_test_failed");
        rpc_error_num(resp, id_json, -32603, "Native rollback test failed", data);
        return;
    }
}

static void do_native_reregion_backup(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"backup_id", "target_title_id", "overwrite"};
    char bad[160], backup[64], target[40], err[192] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "backup_id", backup, sizeof backup, bad, sizeof bad) != 0 ||
        r_req_str(params, "target_title_id", target, sizeof target, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "backup_id and target_title_id are required"); return;
    }
    int overwrite = 0;
    jval *ov = sg_jget(params, "overwrite");
    if (ov) {
        if (ov->t != JV_BOOL) { rpc_invalid_params(resp, id_json, "overwrite must be a boolean"); return; }
        overwrite = ov->u.b ? 1 : 0;
    }
    int rc = sg_native_reregion_backup_json(backup, target, overwrite, res, err, sizeof err);
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_reregion_backup_failed");
        rpc_error_num(resp, id_json, -32603, "Native re-region from backup failed", data);
        return;
    }
}

static void do_native_rollback_reregion(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"snapshot_dir", "target_title_id", "user_id"};
    char bad[160], snapshot[512], target[40], user[40], err[192] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "snapshot_dir", snapshot, sizeof snapshot, bad, sizeof bad) != 0 ||
        r_req_str(params, "target_title_id", target, sizeof target, bad, sizeof bad) != 0 ||
        r_req_str(params, "user_id", user, sizeof user, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "snapshot_dir, target_title_id and user_id are required"); return;
    }
    sg_save_io_lock();
    int rc = sg_native_rollback_reregion_json(snapshot, target, user, res, err, sizeof err);
    sg_save_io_unlock();
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_rollback_reregion_failed");
        rpc_error_num(resp, id_json, -32603, "Native re-region rollback failed", data);
        return;
    }
}

static void do_native_delete_save(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"title_id", "user_id", "platform"};
    char bad[160], title[40], user[40], platform[8] = "PS5", err[192] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "title_id", title, sizeof title, bad, sizeof bad) != 0 ||
        r_req_str(params, "user_id", user, sizeof user, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "title_id and user_id are required"); return;
    }
    if (p_opt_str(params, "platform", platform, sizeof platform, bad, sizeof bad, NULL) != 0) {
        rpc_invalid_params(resp, id_json, bad); return;
    }
    int rc = sg_native_delete_save_json(title, user, platform, res, err, sizeof err);
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_delete_save_failed");
        rpc_error_num(resp, id_json, -32603, "Native save deletion failed", data);
        return;
    }
}

static void do_native_rollback_deleted_save(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"snapshot_dir", "target_title_id", "user_id"};
    char bad[160], snapshot[512], target[40], user[40], err[192] = "";
    if (p_unknown_key(params, allowed, 3, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "snapshot_dir", snapshot, sizeof snapshot, bad, sizeof bad) != 0 ||
        r_req_str(params, "target_title_id", target, sizeof target, bad, sizeof bad) != 0 ||
        r_req_str(params, "user_id", user, sizeof user, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "snapshot_dir, target_title_id and user_id are required"); return;
    }
    sg_save_io_lock();
    int rc = sg_native_rollback_deleted_save_json(snapshot, target, user, res, err, sizeof err);
    sg_save_io_unlock();
    if (rc == -1) { rpc_invalid_params(resp, id_json, err[0] ? err : "invalid parameters"); return; }
    if (rc != 0) {
        char data[256];
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", err[0] ? err : "native_rollback_deleted_save_failed");
        rpc_error_num(resp, id_json, -32603, "Native deleted-save rollback failed", data);
        return;
    }
}

static void do_native_progress(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {NULL};
    char bad[160];
    if (p_unknown_key(params, allowed, 0, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    sg_native_progress_json(res);
}

static void do_native_info(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {NULL};
    char bad[160];
    if (p_unknown_key(params, allowed, 0, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    sg_native_info_json(res);
}

static void do_native_inspect(const jval *params, sbuf *res, sbuf *resp, const char *id_json) {
    static const char *const allowed[] = {"path"};
    char bad[160], path[512];
    if (p_unknown_key(params, allowed, 1, bad, sizeof bad)) { rpc_invalid_params(resp, id_json, bad); return; }
    if (r_req_str(params, "path", path, sizeof path, bad, sizeof bad) != 0) {
        rpc_invalid_params(resp, id_json, bad[0] ? bad : "path is required"); return;
    }
    int rc = sg_native_inspect_image_json(path, res);
    if (rc == -1) { rpc_invalid_params(resp, id_json, "path must be below /data/PS5SaveGuard/ or /mnt/ and contain no .. or backslash"); return; }
    if (rc == -2) { rpc_error_num(resp, id_json, -32603, "Image unreadable", "{\"reason\":\"image_unreadable\"}"); return; }
    if (rc == -3) { rpc_error_num(resp, id_json, -32603, "Unsupported image", "{\"reason\":\"image_too_short\"}"); return; }
}

/* ------------------------------------------------------------------ */
/* dispatch                                                            */
/* ------------------------------------------------------------------ */

static const char *const EMPTY_KEYS[] = {NULL};

void sg_rpc_handle(const char *request, size_t len, sbuf *response, int *http_status) {
    *http_status = 200;
    (void)len;
    char perr[128] = "";
    jval *req = sg_json_parse(request ? request : "", perr, sizeof perr);
    if (!req) {
        char data[256], msg[256];
        snprintf(msg, sizeof msg, "Parse error");
        snprintf(data, sizeof data, "{\"reason\":\"%s\"}", perr);
        rpc_error_num(response, "null", -32700, msg, data);
        *http_status = 400;
        return;
    }
    if (req->t != JV_OBJ) {
        rpc_error_num(response, "null", -32600, "Invalid Request", "{\"reason\":\"request_must_be_object\"}");
        sg_json_free(req);
        return;
    }
    sbuf id_json;
    sbuf_init(&id_json);
    const jval *idv = sg_jget(req, "id");
    if (idv) sg_jdump(&id_json, idv);
    else sbuf_puts(&id_json, "null");
    const char *id_s = id_json.data ? id_json.data : "null";

    const jval *ver = sg_jget(req, "jsonrpc");
    if (ver && !(ver->t == JV_STR && strcmp(ver->u.s, "2.0") == 0)) {
        rpc_error_num(response, id_s, -32600, "Invalid Request", "{\"reason\":\"jsonrpc_must_be_2.0\"}");
        goto done;
    }
    const jval *mv = sg_jget(req, "method");
    if (!mv || mv->t != JV_STR || !mv->u.s[0]) {
        rpc_error_num(response, id_s, -32600, "Invalid Request", "{\"reason\":\"method_missing\"}");
        goto done;
    }
    const char *method = mv->u.s;
    static jval empty_obj;
    memset(&empty_obj, 0, sizeof empty_obj);
    empty_obj.t = JV_OBJ;
    const jval *params = sg_jget(req, "params");
    if (!params || params->t == JV_NULL) params = &empty_obj;
    if (params->t != JV_OBJ) {
        rpc_error_num(response, id_s, -32602, "Invalid params", "{\"reason\":\"params_must_be_object\"}");
        goto done;
    }

    sg_config_reload_if_changed();

    sbuf res;
    sbuf_init(&res);
    char bad[160];
    sg_err e;
    sg_err_clear(&e);

    if (strcmp(method, "get_status") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_engine_status_json(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "get_version") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_engine_version_json(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "get_capabilities") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_engine_capabilities_json(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "get_games") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_engine_games_json(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "get_storage_info") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_engine_storage_json(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "get_config") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        do_get_config(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "set_config") == 0) {
        do_set_config(params, &res, response, id_s);
    } else if (strcmp(method, "get_backups") == 0) {
        do_get_backups(params, &res, response, id_s);
    } else if (strcmp(method, "create_backup") == 0) {
        do_create_backup(params, &res, response, id_s);
    } else if (strcmp(method, "restore_backup") == 0) {
        do_restore_backup(params, &res, response, id_s);
    } else if (strcmp(method, "delete_backup") == 0 || strcmp(method, "verify_backup") == 0 || strcmp(method, "repair_backup_mirrors") == 0) {
        do_simple_backup_id(method, params, &res, response, id_s);
    } else if (strcmp(method, "protect_backup") == 0) {
        do_protect_backup(params, &res, response, id_s);
    } else if (strcmp(method, "get_progress") == 0) {
        do_get_progress(params, &res, response, id_s);
    } else if (strcmp(method, "get_logs") == 0) {
        do_get_logs(params, &res, response, id_s);
    } else if (strcmp(method, "pause_service") == 0 || strcmp(method, "resume_service") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_engine_set_paused(strcmp(method, "pause_service") == 0 ? 1 : 0, &res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "import_backups") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        if (sg_engine_import_backups(&res, &e) != 0) { rpc_sg_error(response, id_s, &e); goto finish; }
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "get_native_info") == 0) {
        do_native_info(params, &res, response, id_s);
    } else if (strcmp(method, "inspect_native_image") == 0) {
        do_native_inspect(params, &res, response, id_s);
    } else if (strcmp(method, "inspect_native_save_copy") == 0) {
        do_native_inspect_save_copy(params, &res, response, id_s);
    } else if (strcmp(method, "patch_native_test_copy") == 0) {
        do_native_patch_test_copy(params, &res, response, id_s);
    } else if (strcmp(method, "install_native_test_copy") == 0) {
        do_native_install_test_copy(params, &res, response, id_s);
    } else if (strcmp(method, "rollback_native_test_install") == 0) {
        do_native_rollback_test_install(params, &res, response, id_s);
    } else if (strcmp(method, "native_reregion_backup") == 0) {
        do_native_reregion_backup(params, &res, response, id_s);
    } else if (strcmp(method, "rollback_native_reregion") == 0) {
        do_native_rollback_reregion(params, &res, response, id_s);
    } else if (strcmp(method, "delete_save_data") == 0) {
        do_native_delete_save(params, &res, response, id_s);
    } else if (strcmp(method, "rollback_deleted_save") == 0) {
        do_native_rollback_deleted_save(params, &res, response, id_s);
    } else if (strcmp(method, "get_native_reregion_progress") == 0) {
        do_native_progress(params, &res, response, id_s);
    } else if (strcmp(method, "get_gamedb_info") == 0) {
        do_gamedb_info(params, &res, response, id_s);
    } else if (strcmp(method, "search_gamedb") == 0) {
        do_gamedb_search(params, &res, response, id_s);
    } else if (strcmp(method, "get_game_details") == 0) {
        do_gamedb_game(params, &res, response, id_s);
    } else if (strcmp(method, "get_game_variants") == 0) {
        do_gamedb_variants(params, &res, response, id_s);
    } else if (strcmp(method, "check_reregion") == 0) {
        do_check_reregion(params, &res, response, id_s);
    } else if (strcmp(method, "set_save_compatibility") == 0) {
        do_set_compat(params, &res, response, id_s);
    } else if (strcmp(method, "get_save_compatibilities") == 0) {
        do_compat_list(params, &res, response, id_s);
    } else if (strcmp(method, "install_gamedb_update") == 0) {
        do_gamedb_install_update(params, &res, response, id_s);
    } else if (strcmp(method, "export_save_compatibility_sync") == 0) {
        do_compat_sync_export(params, &res, response, id_s);
    } else if (strcmp(method, "apply_save_compatibility_sync") == 0) {
        do_compat_sync_apply(params, &res, response, id_s);
    } else if (strcmp(method, "reload_gamedb") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        if (sg_gamedb_reload() != 0) {
            rpc_error_num(response, id_s, -32603, "Game database unavailable", "{\"reason\":\"database_missing_or_invalid\"}");
            goto finish;
        }
        sg_gamedb_info_json(&res);
        rpc_success(response, id_s, &res);
    } else if (strcmp(method, "clear_cover_cache") == 0) {
        if (p_unknown_key(params, EMPTY_KEYS, 0, bad, sizeof bad)) { rpc_invalid_params(response, id_s, bad); goto finish; }
        sg_gamedb_clear_cover_cache(&res);
        rpc_success(response, id_s, &res);
    } else {
        char data[300];
        snprintf(data, sizeof data, "{\"method\":\"%s\"}", method);
        rpc_error_num(response, id_s, -32601, "Method not found", data);
    }
finish:
    if (response->len == 0) rpc_success(response, id_s, &res);
    sbuf_free(&res);
done:
    sbuf_free(&id_json);
    sg_json_free(req);
}
