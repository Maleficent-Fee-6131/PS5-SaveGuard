// Host test for the installer's pure JSON and hash helpers (parse.c).
// Build + run: tests/test_installer_parse.py (MSVC cl on Windows) or cc installer/host_test.c installer/parse.c.
#include "parse.h"

#include <stdio.h>
#include <string.h>

static int failures = 0;

#define CHECK(cond) do { if (!(cond)) { printf("FAIL line %d: %s\n", __LINE__, #cond); ++failures; } } while (0)

int main(void) {
    const char hex[] = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    char out[80] = "";
    unsigned long long n = 0;

    // 1) SHA-256 helpers
    CHECK(is_hex64(hex));
    CHECK(!is_hex64("0123456789abcdef"));
    CHECK(!is_hex64("0123456789ABCDEF0123456789abcdef0123456789abcdef0123456789abcdef"));
    CHECK(!is_hex64("g123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"));
    CHECK(!is_hex64(NULL));
    CHECK(hex_equal(hex, hex));
    CHECK(!hex_equal(hex, "1123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"));
    CHECK(!hex_equal(hex, "short"));

    // 2) install.json fields
    const char *manifest =
        "{\"version\":\"0.7.0\",\"exfat_sha256\":\"" "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" "\","
        "\"exfat_size\":67108864,\"agent_sha256\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\","
        "\"agent_size\":1212408}\n";
    CHECK(json_str_key(manifest, "version", out, sizeof out) && strcmp(out, "0.7.0") == 0);
    CHECK(json_str_key(manifest, "exfat_sha256", out, sizeof out) && strcmp(out, hex) == 0);
    CHECK(json_str_key(manifest, "agent_sha256", out, sizeof out) && strcmp(out, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa") == 0);
    CHECK(json_ull_key(manifest, "exfat_size", &n) && n == 67108864ULL);
    CHECK(json_ull_key(manifest, "agent_size", &n) && n == 1212408ULL);
    CHECK(!json_str_key(manifest, "missing", out, sizeof out));
    CHECK(!json_ull_key(manifest, "missing", &n));
    CHECK(!json_ull_key(manifest, "version", &n));

    // 3) Escaped strings and truncated output buffers
    CHECK(json_str_key("{\"a\":\"x\\\"y\"}", "a", out, sizeof out) && strcmp(out, "x\"y") == 0);
    char small[4] = "zzz";
    CHECK(json_str_key("{\"a\":\"abcdef\"}", "a", small, sizeof small) && strcmp(small, "abc") == 0);

    // 4) /health version and pid parsing used by the installer runtime check
    const char *health = "{\"ok\":true,\"service\":\"PS5 SaveGuard\",\"version\":\"0.10.1\",\"api_version\":\"1.0\",\"mode\":\"console\",\"pid\":4242,\"time\":\"2027-01-01T00:00:00Z\"}";
    CHECK(json_str_key(health, "version", out, sizeof out) && strcmp(out, "0.10.1") == 0);
    CHECK(json_ull_key(health, "pid", &n) && n == 4242ULL);
    CHECK(!json_str_key("{\"ok\":true}", "version", out, sizeof out));

    if (failures) {
        printf("%d installer parse test(s) failed\n", failures);
        return 1;
    }
    printf("installer parse tests OK\n");
    return 0;
}
