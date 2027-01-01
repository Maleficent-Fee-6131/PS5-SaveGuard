/* Local PS5 profile display names for SaveGuard (MIT). */
#include "sg_profiles.h"

#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "sg_json.h"

extern int sceUserServiceInitialize(void *param);
extern int sceUserServiceGetUserName(int user_id, char *name, size_t size);

static pthread_once_t g_user_once = PTHREAD_ONCE_INIT;
static pthread_mutex_t g_user_lock = PTHREAD_MUTEX_INITIALIZER;

static void init_user_service(void) {
    sceUserServiceInitialize(NULL);
}

static void copy_utf8(char *out, size_t cap, const char *src) {
    if (!cap) return;
    size_t n = src ? strlen(src) : 0;
    if (n >= cap) {
        n = cap - 1;
        /* Do not cut a UTF-8 sequence in half. */
        while (n > 0 && ((unsigned char)src[n] & 0xC0) == 0x80) n--;
    }
    if (n) memcpy(out, src, n);
    out[n] = '\0';
}

static int read_cached_first_name(uint32_t uid, char *out, size_t cap) {
    char path[128];
    int n = snprintf(path, sizeof path, "/system_data/priv/cache/profile/0x%08X/online.json", uid);
    if (n <= 0 || (size_t)n >= sizeof path) return 0;
    int fd = open(path, O_RDONLY);
    if (fd < 0) return 0;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 65536) {
        close(fd);
        return 0;
    }
    size_t size = (size_t)st.st_size;
    char *text = malloc(size + 1);
    if (!text) { close(fd); return 0; }
    size_t used = 0;
    while (used < size) {
        ssize_t got = read(fd, text + used, size - used);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) break;
        used += (size_t)got;
    }
    close(fd);
    text[used] = '\0';
    if (used != size) { free(text); return 0; }
    char err[64];
    jval *doc = sg_json_parse(text, err, sizeof err);
    free(text);
    if (!doc) return 0;
    const char *first = sg_jstr(sg_jget(doc, "firstName"));
    int ok = first && first[0];
    if (ok) copy_utf8(out, cap, first);
    sg_json_free(doc);
    return ok && out[0] != '\0';
}

int sg_profile_name(uint32_t uid, char *out, size_t cap) {
    if (!out || cap == 0) return 0;
    out[0] = '\0';
    if (uid == 0) return 0;
    if (read_cached_first_name(uid, out, cap)) return 1;

    pthread_once(&g_user_once, init_user_service);
    pthread_mutex_lock(&g_user_lock);
    char name[64] = {0};
    int rc = sceUserServiceGetUserName((int)uid, name, sizeof name);
    pthread_mutex_unlock(&g_user_lock);
    if (rc != 0) return 0;
    name[sizeof name - 1] = '\0';
    size_t len = strlen(name);
    while (len > 0 && (name[len - 1] == ' ' || name[len - 1] == '\t' ||
                       name[len - 1] == '\r' || name[len - 1] == '\n')) name[--len] = '\0';
    if (!name[0]) return 0;
    copy_utf8(out, cap, name);
    return out[0] != '\0';
}

int sg_profile_name_for_key(const char *user_key, char *out, size_t cap) {
    if (out && cap) out[0] = '\0';
    if (!user_key || strncmp(user_key, "user_", 5) != 0 || strlen(user_key) != 13) return 0;
    uint32_t uid = 0;
    for (int i = 5; i < 13; i++) {
        char c = user_key[i];
        int d;
        if (c >= '0' && c <= '9') d = c - '0';
        else if (c >= 'a' && c <= 'f') d = c - 'a' + 10;
        else if (c >= 'A' && c <= 'F') d = c - 'A' + 10;
        else return 0;
        uid = (uid << 4) | (uint32_t)d;
    }
    return uid ? sg_profile_name(uid, out, cap) : 0;
}
