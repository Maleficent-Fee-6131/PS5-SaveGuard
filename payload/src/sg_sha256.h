/* SHA-256 (MIT) for SaveGuard Agent. */
#ifndef SG_SHA256_H
#define SG_SHA256_H

#include <stddef.h>
#include <stdint.h>

typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t data[64];
    size_t datalen;
} sg_sha256_ctx;

void sg_sha256_init(sg_sha256_ctx *ctx);
void sg_sha256_update(sg_sha256_ctx *ctx, const uint8_t *data, size_t len);
void sg_sha256_final(sg_sha256_ctx *ctx, uint8_t hash[32]);
void sg_sha256_hex(const uint8_t hash[32], char out[65]);
int sg_sha256_file(const char *path, char out_hex[65]);
int sg_sha256_buffer_hex(const void *data, size_t len, char out_hex[65]);

#endif
