// Small JSON and hash helpers for the PS5 SaveGuard installer (pure C, host-testable).
#ifndef SG_INSTALLER_PARSE_H
#define SG_INSTALLER_PARSE_H

#include <stddef.h>

int is_hex64(const char *s);
int hex_equal(const char *a, const char *b);
int json_str_key(const char *json, const char *key, char *out, size_t outsz);
int json_ull_key(const char *json, const char *key, unsigned long long *out);

#endif
