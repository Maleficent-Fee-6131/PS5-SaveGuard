// Small JSON and hash helpers for the PS5 SaveGuard installer (host-testable, no platform dependencies).
#include "parse.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int is_hex64(const char *s) {
    if (!s || strlen(s) != 64) return 0;
    for (int i = 0; i < 64; ++i) {
        char c = s[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return 0;
    }
    return 1;
}

int hex_equal(const char *a, const char *b) {
    if (!is_hex64(a) || !is_hex64(b)) return 0;
    for (int i = 0; i < 64; ++i) if (a[i] != b[i]) return 0;
    return 1;
}

static const char *skip_ws(const char *p) {
    while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') ++p;
    return p;
}

// Value after the first "key" in [from, end), or NULL. The value points at the first non-space character.
static const char *find_key_range(const char *from, const char *end, const char *key) {
    char pat[96];
    snprintf(pat, sizeof pat, "\"%s\"", key);
    size_t plen = strlen(pat);
    for (const char *p = from; p && p < end; ) {
        const char *hit = strstr(p, pat);
        if (!hit || hit + plen > end) return NULL;
        const char *v = skip_ws(hit + plen);
        if (v < end && *v == ':') return skip_ws(v + 1);
        p = hit + plen;
    }
    return NULL;
}

// Parses a JSON string at *pp (must point at '"') and advances *pp past the closing quote.
static int parse_string(const char **pp, char *out, size_t outsz) {
    const char *p = *pp;
    if (!p || *p != '"') return 0;
    ++p;
    size_t o = 0;
    while (*p && *p != '"') {
        char c = *p++;
        if (c == '\\') {
            char e = *p++;
            if (!e) return 0;
            if (e == 'n') c = '\n';
            else if (e == 't') c = '\t';
            else if (e == 'r') c = '\r';
            else if (e == 'u') {
                for (int i = 0; i < 4 && *p; ++i) ++p;
                c = '?';
            } else c = e;
        }
        if (out && o + 1 < outsz) out[o++] = c;
    }
    if (*p != '"') return 0;
    if (out && outsz) out[o] = 0;
    *pp = p + 1;
    return 1;
}

static int json_str_in(const char *from, const char *end, const char *key, char *out, size_t outsz) {
    const char *v = find_key_range(from, end, key);
    if (!v || v >= end) return 0;
    return parse_string(&v, out, outsz);
}

static int json_ull_in(const char *from, const char *end, const char *key, unsigned long long *out) {
    const char *v = find_key_range(from, end, key);
    if (!v || v >= end || *v < '0' || *v > '9') return 0;
    *out = strtoull(v, NULL, 10);
    return 1;
}

int json_str_key(const char *json, const char *key, char *out, size_t outsz) {
    return json_str_in(json, json + strlen(json), key, out, outsz);
}

int json_ull_key(const char *json, const char *key, unsigned long long *out) {
    return json_ull_in(json, json + strlen(json), key, out);
}
