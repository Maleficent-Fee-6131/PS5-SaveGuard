/* PS5 SaveGuard Agent - common helpers (MIT). */
#ifndef SG_COMMON_H
#define SG_COMMON_H

#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <time.h>

#ifndef SG_VERSION
#define SG_VERSION "0.0.0-dev"
#endif
#define SG_API_VERSION "1.0"
#define SG_AGENT_PORT 8799
#ifndef SG_DATA_DIR
#define SG_DATA_DIR "/data/PS5SaveGuard"
#endif
#define SG_TMP_DIR "/data/PS5SaveGuard/tmp"
#define SG_TOKEN_FILE "/data/PS5SaveGuard/agent_token.txt"
#ifndef SG_NOTE_MAX_CHARS
#define SG_NOTE_MAX_CHARS 300
#endif
/* 300 UTF-8 code points can take up to 1200 bytes plus the terminator. */
#define SG_NOTE_BUF 1216

extern int klog_printf(const char *fmt, ...);
#define SG_LOG(...) klog_printf("[SG] " __VA_ARGS__)

/* ---- string buffer ---- */
typedef struct {
    char *data;
    size_t len;
    size_t cap;
    int failed; /* A partial serialization must never replace persisted state. */
} sbuf;

void sbuf_init(sbuf *b);
void sbuf_free(sbuf *b);
int sbuf_reserve(sbuf *b, size_t extra);
int sbuf_append(sbuf *b, const char *data, size_t len);
int sbuf_puts(sbuf *b, const char *s);
int sbuf_putc(sbuf *b, char c);
int sbuf_printf(sbuf *b, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
int sbuf_append_json_string(sbuf *b, const char *s);

/* ---- tiny JSON reader for request bodies controlled by the SaveGuard adapter ---- */
int sg_json_get_string(const char *json, const char *key, char *out, size_t cap);
int sg_json_get_u64(const char *json, const char *key, unsigned long long *out);

/* ---- file system helpers ---- */
int sg_mkdir_p(const char *path, mode_t mode);
int sg_is_dir(const char *path);
int sg_is_file(const char *path);
int sg_copy_file(const char *src, const char *dst, mode_t mode, long long *bytes_out);
int sg_remove_tree(const char *path);
int sg_clear_dir(const char *path);
long long sg_path_size(const char *path);
int sg_fsync_dir(const char *dir);
int sg_write_file_atomic(const char *path, const void *data, size_t len, mode_t mode);

/* ---- validation ---- */
int sg_safe_component(const char *s);
int sg_valid_title(const char *s);
int sg_valid_user_hex(const char *s);
int sg_path_has_dotdot(const char *path);
int sg_path_under_sg(const char *path);
int sg_path_is_tmp(const char *path);
int sg_valid_save_path(const char *path, uint32_t uid, const char *title, int *is_ps4_out);
void sg_format_user(char out[9], uint32_t uid);

/* ---- Unicode-aware text limits and sync normalization ---- */
int sg_utf8_count_span(const char *s, size_t n);
/* Trim ASCII whitespace and enforce at most SG_NOTE_MAX_CHARS Unicode code points.
 * Returns 0 on success, -1 when too long or the buffer is too small. */
int sg_note_normalize(char *out, size_t cap, const char *in);
/* Trim ASCII whitespace, reject control characters and enforce a UTF-8 byte limit. */
int sg_sync_text_normalize(char *out, size_t cap, const char *in, int required, size_t max_bytes);

/* ---- misc ---- */
int64_t sg_now_ts(void);
int64_t sg_mono_us(void);
int sg_const_time_eq(const char *a, const char *b);
void sg_iso_time(int64_t t, char out[32]);
int64_t sg_parse_iso(const char *s);

#endif
