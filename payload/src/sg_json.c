/* Small JSON DOM parser (MIT) for SaveGuard Agent. */
#include "sg_json.h"

#include <ctype.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const char *p;
    char *err;
    size_t errsz;
    int depth;
} jparse;

static void jerr(jparse *ps, const char *msg) {
    if (ps->err && ps->errsz && ps->err[0] == '\0') snprintf(ps->err, ps->errsz, "%s", msg);
}

static void skip_ws(jparse *ps) {
    while (*ps->p == ' ' || *ps->p == '\t' || *ps->p == '\r' || *ps->p == '\n') ps->p++;
}

static jval *jalloc(jtype t) {
    jval *v = (jval *)calloc(1, sizeof(jval));
    if (v) v->t = t;
    return v;
}

static int hex4(const char *p, unsigned *out) {
    unsigned v = 0;
    for (int i = 0; i < 4; i++) {
        int c = (unsigned char)p[i];
        int h;
        if (c >= '0' && c <= '9') h = c - '0';
        else if (c >= 'a' && c <= 'f') h = c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') h = c - 'A' + 10;
        else return -1;
        v = (v << 4) | (unsigned)h;
    }
    *out = v;
    return 0;
}

static char *parse_string(jparse *ps) {
    if (*ps->p != '"') {
        jerr(ps, "expected string");
        return NULL;
    }
    ps->p++;
    sbuf b;
    sbuf_init(&b);
    while (*ps->p && *ps->p != '"') {
        unsigned char c = (unsigned char)*ps->p++;
        if (c == '\\') {
            char e = *ps->p++;
            if (!e) {
                jerr(ps, "unterminated escape");
                sbuf_free(&b);
                return NULL;
            }
            switch (e) {
            case '"': sbuf_putc(&b, '"'); break;
            case '\\': sbuf_putc(&b, '\\'); break;
            case '/': sbuf_putc(&b, '/'); break;
            case 'b': sbuf_putc(&b, '\b'); break;
            case 'f': sbuf_putc(&b, '\f'); break;
            case 'n': sbuf_putc(&b, '\n'); break;
            case 'r': sbuf_putc(&b, '\r'); break;
            case 't': sbuf_putc(&b, '\t'); break;
            case 'u': {
                unsigned cp = 0;
                if (hex4(ps->p, &cp) != 0) {
                    jerr(ps, "bad unicode escape");
                    sbuf_free(&b);
                    return NULL;
                }
                ps->p += 4;
                if (cp >= 0xD800 && cp <= 0xDBFF && ps->p[0] == '\\' && ps->p[1] == 'u') {
                    unsigned lo = 0;
                    if (hex4(ps->p + 2, &lo) == 0 && lo >= 0xDC00 && lo <= 0xDFFF) {
                        ps->p += 6;
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
                    }
                }
                if (cp < 0x80) sbuf_putc(&b, (char)cp);
                else if (cp < 0x800) {
                    sbuf_putc(&b, (char)(0xC0 | (cp >> 6)));
                    sbuf_putc(&b, (char)(0x80 | (cp & 0x3F)));
                } else if (cp < 0x10000) {
                    sbuf_putc(&b, (char)(0xE0 | (cp >> 12)));
                    sbuf_putc(&b, (char)(0x80 | ((cp >> 6) & 0x3F)));
                    sbuf_putc(&b, (char)(0x80 | (cp & 0x3F)));
                } else {
                    sbuf_putc(&b, (char)(0xF0 | (cp >> 18)));
                    sbuf_putc(&b, (char)(0x80 | ((cp >> 12) & 0x3F)));
                    sbuf_putc(&b, (char)(0x80 | ((cp >> 6) & 0x3F)));
                    sbuf_putc(&b, (char)(0x80 | (cp & 0x3F)));
                }
                break;
            }
            default:
                jerr(ps, "bad escape");
                sbuf_free(&b);
                return NULL;
            }
        } else if (c < 0x20) {
            jerr(ps, "control character in string");
            sbuf_free(&b);
            return NULL;
        } else {
            sbuf_putc(&b, (char)c);
        }
    }
    if (*ps->p != '"') {
        jerr(ps, "unterminated string");
        sbuf_free(&b);
        return NULL;
    }
    ps->p++;
    if (!b.data) {
        b.data = (char *)malloc(1);
        if (!b.data) return NULL;
        b.data[0] = '\0';
    }
    return b.data;
}

static jval *parse_value(jparse *ps);

static jval *parse_number(jparse *ps) {
    const char *start = ps->p;
    if (*ps->p == '-') ps->p++;
    if (!isdigit((unsigned char)*ps->p)) {
        jerr(ps, "bad number");
        return NULL;
    }
    if (*ps->p == '0') ps->p++;
    else while (isdigit((unsigned char)*ps->p)) ps->p++;
    int is_float = 0;
    if (*ps->p == '.') {
        is_float = 1;
        ps->p++;
        if (!isdigit((unsigned char)*ps->p)) {
            jerr(ps, "bad number fraction");
            return NULL;
        }
        while (isdigit((unsigned char)*ps->p)) ps->p++;
    }
    if (*ps->p == 'e' || *ps->p == 'E') {
        is_float = 1;
        ps->p++;
        if (*ps->p == '+' || *ps->p == '-') ps->p++;
        if (!isdigit((unsigned char)*ps->p)) {
            jerr(ps, "bad number exponent");
            return NULL;
        }
        while (isdigit((unsigned char)*ps->p)) ps->p++;
    }
    size_t len = (size_t)(ps->p - start);
    if (len > 120) {
        jerr(ps, "number too long");
        return NULL;
    }
    char buf[128];
    memcpy(buf, start, len);
    buf[len] = '\0';
    jval *v = jalloc(JV_NUM);
    if (!v) return NULL;
    v->u.num.d = strtod(buf, NULL);
    if (!is_float) {
        errno = 0;
        char *end = NULL;
        long long iv = strtoll(buf, &end, 10);
        if (errno == 0 && end && *end == '\0') {
            v->u.num.i = iv;
            v->u.num.is_int = 1;
        } else {
            v->u.num.is_int = 0;
        }
    }
    return v;
}

static jval *parse_value(jparse *ps) {
    skip_ws(ps);
    if (++ps->depth > 40) {
        jerr(ps, "nesting too deep");
        return NULL;
    }
    jval *v = NULL;
    char c = *ps->p;
    if (c == '{') {
        ps->p++;
        v = jalloc(JV_OBJ);
        if (!v) return NULL;
        skip_ws(ps);
        if (*ps->p == '}') {
            ps->p++;
            ps->depth--;
            return v;
        }
        for (;;) {
            skip_ws(ps);
            char *key = parse_string(ps);
            if (!key) {
                sg_json_free(v);
                return NULL;
            }
            skip_ws(ps);
            if (*ps->p != ':') {
                free(key);
                jerr(ps, "expected ':'");
                sg_json_free(v);
                return NULL;
            }
            ps->p++;
            jval *val = parse_value(ps);
            if (!val) {
                free(key);
                sg_json_free(v);
                return NULL;
            }
            if (v->u.obj.n == v->u.obj.cap) {
                size_t ncap = v->u.obj.cap ? v->u.obj.cap * 2 : 8;
                char **nk = (char **)realloc(v->u.obj.keys, ncap * sizeof(char *));
                if (nk) v->u.obj.keys = nk;
                jval **nv = (jval **)realloc(v->u.obj.vals, ncap * sizeof(jval *));
                if (nv) v->u.obj.vals = nv;
                if (!nk || !nv) {
                    free(key);
                    sg_json_free(val);
                    sg_json_free(v);
                    return NULL;
                }
                v->u.obj.cap = ncap;
            }
            v->u.obj.keys[v->u.obj.n] = key;
            v->u.obj.vals[v->u.obj.n] = val;
            v->u.obj.n++;
            skip_ws(ps);
            if (*ps->p == ',') {
                ps->p++;
                continue;
            }
            if (*ps->p == '}') {
                ps->p++;
                break;
            }
            jerr(ps, "expected ',' or '}'");
            sg_json_free(v);
            return NULL;
        }
    } else if (c == '[') {
        ps->p++;
        v = jalloc(JV_ARR);
        if (!v) return NULL;
        skip_ws(ps);
        if (*ps->p == ']') {
            ps->p++;
            ps->depth--;
            return v;
        }
        for (;;) {
            jval *item = parse_value(ps);
            if (!item) {
                sg_json_free(v);
                return NULL;
            }
            if (v->u.arr.n == v->u.arr.cap) {
                size_t ncap = v->u.arr.cap ? v->u.arr.cap * 2 : 8;
                jval **ni = (jval **)realloc(v->u.arr.items, ncap * sizeof(jval *));
                if (!ni) {
                    sg_json_free(item);
                    sg_json_free(v);
                    return NULL;
                }
                v->u.arr.items = ni;
                v->u.arr.cap = ncap;
            }
            v->u.arr.items[v->u.arr.n++] = item;
            skip_ws(ps);
            if (*ps->p == ',') {
                ps->p++;
                continue;
            }
            if (*ps->p == ']') {
                ps->p++;
                break;
            }
            jerr(ps, "expected ',' or ']'");
            sg_json_free(v);
            return NULL;
        }
    } else if (c == '"') {
        char *s = parse_string(ps);
        if (!s) return NULL;
        v = jalloc(JV_STR);
        if (!v) {
            free(s);
            return NULL;
        }
        v->u.s = s;
    } else if (c == 't' && strncmp(ps->p, "true", 4) == 0) {
        ps->p += 4;
        v = jalloc(JV_BOOL);
        if (v) v->u.b = 1;
    } else if (c == 'f' && strncmp(ps->p, "false", 5) == 0) {
        ps->p += 5;
        v = jalloc(JV_BOOL);
        if (v) v->u.b = 0;
    } else if (c == 'n' && strncmp(ps->p, "null", 4) == 0) {
        ps->p += 4;
        v = jalloc(JV_NULL);
    } else if (c == '-' || isdigit((unsigned char)c)) {
        v = parse_number(ps);
    } else {
        jerr(ps, "unexpected character");
    }
    ps->depth--;
    return v;
}

jval *sg_json_parse(const char *text, char *err, size_t errsz) {
    if (err && errsz) err[0] = '\0';
    jparse ps;
    memset(&ps, 0, sizeof ps);
    ps.p = text ? text : "";
    ps.err = err;
    ps.errsz = errsz;
    jval *v = parse_value(&ps);
    if (!v) return NULL;
    skip_ws(&ps);
    if (*ps.p != '\0') {
        jerr(&ps, "trailing characters");
        sg_json_free(v);
        return NULL;
    }
    return v;
}

void sg_json_free(jval *v) {
    if (!v) return;
    if (v->t == JV_STR) free(v->u.s);
    else if (v->t == JV_ARR) {
        for (size_t i = 0; i < v->u.arr.n; i++) sg_json_free(v->u.arr.items[i]);
        free(v->u.arr.items);
    } else if (v->t == JV_OBJ) {
        for (size_t i = 0; i < v->u.obj.n; i++) {
            free(v->u.obj.keys[i]);
            sg_json_free(v->u.obj.vals[i]);
        }
        free(v->u.obj.keys);
        free(v->u.obj.vals);
    }
    free(v);
}

jval *sg_jget(const jval *obj, const char *key) {
    if (!obj || obj->t != JV_OBJ || !key) return NULL;
    for (size_t i = 0; i < obj->u.obj.n; i++)
        if (strcmp(obj->u.obj.keys[i], key) == 0) return obj->u.obj.vals[i];
    return NULL;
}

int sg_jis_null(const jval *v) { return !v || v->t == JV_NULL; }

const char *sg_jstr(const jval *v) { return (v && v->t == JV_STR) ? v->u.s : NULL; }

long long sg_jint(const jval *v, long long def) {
    if (!v || v->t != JV_NUM) return def;
    if (v->u.num.is_int) return v->u.num.i;
    return (long long)v->u.num.d;
}

int sg_jbool(const jval *v, int def) {
    if (!v || v->t != JV_BOOL) return def;
    return v->u.b;
}

size_t sg_jlen(const jval *arr) { return (arr && arr->t == JV_ARR) ? arr->u.arr.n : 0; }
jval *sg_jat(const jval *arr, size_t i) { return (arr && arr->t == JV_ARR && i < arr->u.arr.n) ? arr->u.arr.items[i] : NULL; }
const char *sg_jkey(const jval *obj, size_t i) { return (obj && obj->t == JV_OBJ && i < obj->u.obj.n) ? obj->u.obj.keys[i] : NULL; }
jval *sg_jval(const jval *obj, size_t i) { return (obj && obj->t == JV_OBJ && i < obj->u.obj.n) ? obj->u.obj.vals[i] : NULL; }

int sg_jdump(sbuf *out, const jval *v) {
    if (!v) return sbuf_puts(out, "null");
    switch (v->t) {
    case JV_NULL: return sbuf_puts(out, "null");
    case JV_BOOL: return sbuf_puts(out, v->u.b ? "true" : "false");
    case JV_NUM: {
        if (v->u.num.is_int) return sbuf_printf(out, "%lld", v->u.num.i);
        char buf[64];
        snprintf(buf, sizeof buf, "%.17g", v->u.num.d);
        return sbuf_puts(out, buf);
    }
    case JV_STR: return sbuf_append_json_string(out, v->u.s);
    case JV_ARR:
        if (sbuf_putc(out, '[') != 0) return -1;
        for (size_t i = 0; i < v->u.arr.n; i++) {
            if (i && sbuf_putc(out, ',') != 0) return -1;
            if (sg_jdump(out, v->u.arr.items[i]) != 0) return -1;
        }
        return sbuf_putc(out, ']');
    case JV_OBJ:
        if (sbuf_putc(out, '{') != 0) return -1;
        for (size_t i = 0; i < v->u.obj.n; i++) {
            if (i && sbuf_putc(out, ',') != 0) return -1;
            if (sbuf_append_json_string(out, v->u.obj.keys[i]) != 0) return -1;
            if (sbuf_putc(out, ':') != 0) return -1;
            if (sg_jdump(out, v->u.obj.vals[i]) != 0) return -1;
        }
        return sbuf_putc(out, '}');
    }
    return -1;
}
