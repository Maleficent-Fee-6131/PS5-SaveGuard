/* Small JSON DOM parser (MIT) for SaveGuard Agent. */
#ifndef SG_JSON_H
#define SG_JSON_H

#include "sg_common.h"

typedef enum { JV_NULL, JV_BOOL, JV_NUM, JV_STR, JV_ARR, JV_OBJ } jtype;

typedef struct jval jval;
struct jval {
    jtype t;
    union {
        int b;
        struct {
            double d;
            long long i;
            int is_int;
        } num;
        char *s;
        struct {
            jval **items;
            size_t n, cap;
        } arr;
        struct {
            char **keys;
            jval **vals;
            size_t n, cap;
        } obj;
    } u;
};

/* Parse a complete JSON text. Returns NULL on error and fills err. */
jval *sg_json_parse(const char *text, char *err, size_t errsz);
void sg_json_free(jval *v);

jval *sg_jget(const jval *obj, const char *key);
int sg_jis_null(const jval *v);
const char *sg_jstr(const jval *v);
long long sg_jint(const jval *v, long long def);
int sg_jbool(const jval *v, int def);
size_t sg_jlen(const jval *arr);
jval *sg_jat(const jval *arr, size_t i);
const char *sg_jkey(const jval *obj, size_t i);
jval *sg_jval(const jval *obj, size_t i);

/* Dump a value compactly (used for echoing JSON-RPC ids and log details). */
int sg_jdump(sbuf *out, const jval *v);

#endif
