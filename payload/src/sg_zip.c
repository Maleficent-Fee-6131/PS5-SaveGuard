/* Minimal ZIP (deflate/store) writer + reader for SaveGuard Agent (MIT). */
#include "sg_zip.h"
#include "sg_common.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <zlib.h>

#define ZIP_LOCAL_SIG 0x04034b50u
#define ZIP_CENTRAL_SIG 0x02014b50u
#define ZIP_EOCD_SIG 0x06054b50u
#define ZIP_DD_SIG 0x08074b50u
#define ZIP_FLAG_DD 0x0008u
#define ZIP_FLAG_UTF8 0x0800u
#define ZIP_LIMIT 0xFFFFFF00ull

static void put16(unsigned char *p, uint16_t v) {
    p[0] = (unsigned char)(v & 0xff);
    p[1] = (unsigned char)(v >> 8);
}

static void put32(unsigned char *p, uint32_t v) {
    p[0] = (unsigned char)(v & 0xff);
    p[1] = (unsigned char)((v >> 8) & 0xff);
    p[2] = (unsigned char)((v >> 16) & 0xff);
    p[3] = (unsigned char)((v >> 24) & 0xff);
}

static uint16_t get16(const unsigned char *p) {
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t get32(const unsigned char *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static int write_all_fd(int fd, const void *data, size_t len) {
    const char *p = (const char *)data;
    while (len > 0) {
        ssize_t w = write(fd, p, len);
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (w == 0) {
            errno = EIO;
            return -1;
        }
        p += w;
        len -= (size_t)w;
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* writer                                                              */
/* ------------------------------------------------------------------ */

typedef struct {
    char *name;
    uint16_t flags, method, dostime, dosdate;
    uint32_t crc;
    uint64_t comp, uncomp;
    uint64_t local_off;
} zip_rec;

typedef struct {
    int fd;
    zip_rec *recs;
    size_t nrecs, cap;
    uint64_t entries;
    uint64_t bytes_total;
    uint64_t uncomp_total;
} zip_writer;

static int writer_add_rec(zip_writer *w, const zip_rec *r) {
    if (w->nrecs == w->cap) {
        size_t ncap = w->cap ? w->cap * 2 : 64;
        zip_rec *p = (zip_rec *)realloc(w->recs, ncap * sizeof(*p));
        if (!p) {
            errno = ENOMEM;
            return -1;
        }
        w->recs = p;
        w->cap = ncap;
    }
    w->recs[w->nrecs++] = *r;
    return 0;
}

static void dos_datetime(time_t t, uint16_t *dtime, uint16_t *ddate) {
    struct tm tmv;
    memset(&tmv, 0, sizeof tmv);
    if (t != (time_t)-1 && localtime_r(&t, &tmv) != NULL) {
        int year = tmv.tm_year + 1900;
        if (year < 1980) year = 1980;
        if (year > 2107) year = 2107;
        *dtime = (uint16_t)((tmv.tm_hour << 11) | (tmv.tm_min << 5) | (tmv.tm_sec / 2));
        *ddate = (uint16_t)(((year - 1980) << 9) | ((tmv.tm_mon + 1) << 5) | tmv.tm_mday);
    } else {
        *dtime = 0;
        *ddate = (uint16_t)((1 << 5) | 1);
    }
}

static int zip_add_file(zip_writer *w, const char *full, const char *rel, const struct stat *st) {
    size_t namelen = strlen(rel);
    if (namelen == 0 || namelen > 512) {
        errno = ENAMETOOLONG;
        return -1;
    }
    if (w->entries + 1 > 65000u) {
        errno = EFBIG;
        return -1;
    }
    int in = open(full, O_RDONLY);
    if (in < 0) return -1;

    off_t local_off = lseek(w->fd, 0, SEEK_CUR);
    if (local_off < 0 || (uint64_t)local_off + namelen + 64 >= ZIP_LIMIT) {
        close(in);
        errno = EFBIG;
        return -1;
    }
    uint16_t dtime, ddate;
    dos_datetime(st->st_mtime, &dtime, &ddate);
    unsigned char lh[30];
    memset(lh, 0, sizeof lh);
    put32(lh + 0, ZIP_LOCAL_SIG);
    put16(lh + 4, 20);                       /* version needed */
    put16(lh + 6, (uint16_t)(ZIP_FLAG_DD | ZIP_FLAG_UTF8));
    put16(lh + 8, 8);                        /* deflate */
    put16(lh + 10, dtime);
    put16(lh + 12, ddate);
    put16(lh + 26, (uint16_t)namelen);
    if (write_all_fd(w->fd, lh, sizeof lh) != 0 || write_all_fd(w->fd, rel, namelen) != 0) {
        int e = errno;
        close(in);
        errno = e;
        return -1;
    }

    z_stream zs;
    memset(&zs, 0, sizeof zs);
    if (deflateInit2(&zs, Z_DEFAULT_COMPRESSION, Z_DEFLATED, -MAX_WBITS, 8, Z_DEFAULT_STRATEGY) != Z_OK) {
        close(in);
        errno = EIO;
        return -1;
    }
    const size_t in_cap = 64 * 1024, out_cap = 64 * 1024;
    unsigned char *inbuf = (unsigned char *)malloc(in_cap);
    unsigned char *outbuf = (unsigned char *)malloc(out_cap);
    if (!inbuf || !outbuf) {
        free(inbuf);
        free(outbuf);
        close(in);
        deflateEnd(&zs);
        errno = ENOMEM;
        return -1;
    }
    uLong crc = crc32(0L, Z_NULL, 0);
    uint64_t uncomp = 0;
    int rc = 0;
    for (;;) {
        ssize_t n = read(in, inbuf, in_cap);
        if (n < 0) {
            if (errno == EINTR) continue;
            rc = -1;
            break;
        }
        if (n == 0) break;
        crc = crc32(crc, inbuf, (uInt)n);
        uncomp += (uint64_t)n;
        if (uncomp >= ZIP_LIMIT) {
            errno = EFBIG;
            rc = -1;
            break;
        }
        zs.next_in = inbuf;
        zs.avail_in = (uInt)n;
        int flush = Z_NO_FLUSH;
        while (zs.avail_in > 0) {
            zs.next_out = outbuf;
            zs.avail_out = (uInt)out_cap;
            int zr = deflate(&zs, flush);
            if (zr == Z_STREAM_ERROR) {
                rc = -1;
                break;
            }
            size_t have = out_cap - zs.avail_out;
            if (have && write_all_fd(w->fd, outbuf, have) != 0) {
                rc = -1;
                break;
            }
        }
        if (rc != 0) break;
    }
    if (rc == 0) {
        zs.next_in = NULL;
        zs.avail_in = 0;
        int zr;
        do {
            zs.next_out = outbuf;
            zs.avail_out = (uInt)out_cap;
            zr = deflate(&zs, Z_FINISH);
            if (zr == Z_STREAM_ERROR) {
                rc = -1;
                break;
            }
            size_t have = out_cap - zs.avail_out;
            if (have && write_all_fd(w->fd, outbuf, have) != 0) {
                rc = -1;
                break;
            }
        } while (zr != Z_STREAM_END);
    }
    uint64_t comp = (uint64_t)zs.total_out;
    int saved = errno;
    deflateEnd(&zs);
    free(inbuf);
    free(outbuf);
    close(in);
    if (rc != 0) {
        errno = saved ? saved : EIO;
        return -1;
    }
    if (comp >= ZIP_LIMIT) {
        errno = EFBIG;
        return -1;
    }
    unsigned char dd[16];
    put32(dd + 0, ZIP_DD_SIG);
    put32(dd + 4, (uint32_t)crc);
    put32(dd + 8, (uint32_t)comp);
    put32(dd + 12, (uint32_t)uncomp);
    if (write_all_fd(w->fd, dd, sizeof dd) != 0) return -1;

    zip_rec r;
    memset(&r, 0, sizeof r);
    r.name = (char *)malloc(namelen + 1);
    if (!r.name) {
        errno = ENOMEM;
        return -1;
    }
    memcpy(r.name, rel, namelen + 1);
    r.flags = (uint16_t)(ZIP_FLAG_DD | ZIP_FLAG_UTF8);
    r.method = 8;
    r.dostime = dtime;
    r.dosdate = ddate;
    r.crc = (uint32_t)crc;
    r.comp = comp;
    r.uncomp = uncomp;
    r.local_off = (uint64_t)local_off;
    if (writer_add_rec(w, &r) != 0) {
        free(r.name);
        return -1;
    }
    w->entries++;
    w->bytes_total += comp;
    w->uncomp_total += uncomp;
    return 0;
}

static int zip_walk(zip_writer *w, const char *dir, const char *relprefix) {
    DIR *d = opendir(dir);
    if (!d) return -1;
    struct dirent *de;
    int rc = 0;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, ".") == 0 || strcmp(de->d_name, "..") == 0) continue;
        char full[2048], rel[1024];
        if (snprintf(full, sizeof full, "%s/%s", dir, de->d_name) >= (int)sizeof full) {
            rc = -1;
            errno = ENAMETOOLONG;
            continue;
        }
        if (relprefix[0])
            snprintf(rel, sizeof rel, "%s/%s", relprefix, de->d_name);
        else
            snprintf(rel, sizeof rel, "%s", de->d_name);
        struct stat st;
        if (lstat(full, &st) != 0) {
            rc = -1;
            continue;
        }
        if (S_ISDIR(st.st_mode)) {
            if (zip_walk(w, full, rel) != 0) rc = -1;
        } else if (S_ISREG(st.st_mode)) {
            if (zip_add_file(w, full, rel, &st) != 0) rc = -1;
        }
    }
    closedir(d);
    return rc;
}

int sg_zip_create(const char *src_dir, const char *root_name, const char *dest_zip,
                  const char *comment, long long *out_entries, long long *out_bytes,
                  long long *out_uncompressed) {
    if (!src_dir || !root_name || !dest_zip || !sg_safe_component(root_name)) {
        errno = EINVAL;
        return -1;
    }
    zip_writer w;
    memset(&w, 0, sizeof w);
    w.fd = open(dest_zip, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (w.fd < 0) return -1;
    int rc = zip_walk(&w, src_dir, root_name);
    if (rc != 0 && errno == 0) errno = EIO;

    uint64_t cd_off = 0, cd_size = 0;
    if (rc == 0) {
        off_t off = lseek(w.fd, 0, SEEK_CUR);
        if (off < 0 || (uint64_t)off + 128 >= ZIP_LIMIT) {
            rc = -1;
            errno = EFBIG;
        } else {
            cd_off = (uint64_t)off;
            for (size_t i = 0; i < w.nrecs; i++) {
                zip_rec *r = &w.recs[i];
                size_t nl = strlen(r->name);
                unsigned char ch[46];
                memset(ch, 0, sizeof ch);
                put32(ch + 0, ZIP_CENTRAL_SIG);
                put16(ch + 4, 0x031E); /* made by: unix, 3.0 */
                put16(ch + 6, 20);
                put16(ch + 8, r->flags);
                put16(ch + 10, r->method);
                put16(ch + 12, r->dostime);
                put16(ch + 14, r->dosdate);
                put32(ch + 16, r->crc);
                put32(ch + 20, (uint32_t)r->comp);
                put32(ch + 24, (uint32_t)r->uncomp);
                put16(ch + 28, (uint16_t)nl);
                put16(ch + 30, 0); /* extra */
                put16(ch + 32, 0); /* comment */
                put16(ch + 34, 0); /* disk */
                put16(ch + 36, 0); /* internal attrs */
                put32(ch + 38, (uint32_t)(0100644u << 16)); /* external attrs: regular file 0644 */
                put32(ch + 42, (uint32_t)r->local_off);
                if (write_all_fd(w.fd, ch, sizeof ch) != 0 || write_all_fd(w.fd, r->name, nl) != 0) {
                    rc = -1;
                    break;
                }
                cd_size += sizeof ch + nl;
            }
        }
    }
    if (rc == 0) {
        if (cd_off + cd_size >= ZIP_LIMIT || w.entries > 0xFFFFu) {
            rc = -1;
            errno = EFBIG;
        } else {
            const char *cmt = comment ? comment : "";
            size_t clen = strlen(cmt);
            if (clen > 0xFFFF) clen = 0xFFFF;
            unsigned char eo[22];
            memset(eo, 0, sizeof eo);
            put32(eo + 0, ZIP_EOCD_SIG);
            put16(eo + 4, 0);
            put16(eo + 6, 0);
            put16(eo + 8, (uint16_t)w.entries);
            put16(eo + 10, (uint16_t)w.entries);
            put32(eo + 12, (uint32_t)cd_size);
            put32(eo + 16, (uint32_t)cd_off);
            put16(eo + 20, (uint16_t)clen);
            if (write_all_fd(w.fd, eo, sizeof eo) != 0 || (clen && write_all_fd(w.fd, cmt, clen) != 0)) {
                rc = -1;
            }
        }
    }
    if (rc == 0 && fsync(w.fd) != 0) rc = -1;
    int saved = errno;
    close(w.fd);
    for (size_t i = 0; i < w.nrecs; i++) free(w.recs[i].name);
    free(w.recs);
    if (rc != 0) {
        unlink(dest_zip);
        errno = saved ? saved : EIO;
        return -1;
    }
    if (out_entries) *out_entries = (long long)w.entries;
    if (out_bytes) *out_bytes = (long long)(cd_off + cd_size + 22 + (comment ? strlen(comment) : 0));
    if (out_uncompressed) *out_uncompressed = (long long)w.uncomp_total;
    return 0;
}

/* ------------------------------------------------------------------ */
/* reader                                                              */
/* ------------------------------------------------------------------ */

typedef struct {
    char *name;
    uint16_t flags, method;
    uint32_t crc;
    uint64_t comp, uncomp, local_off;
} zip_entry;

typedef struct {
    zip_entry *e;
    size_t n;
    char comment[512];
    uint64_t archive_size;
} zip_list;

static int name_is_safe(const char *name) {
    size_t len = strlen(name);
    if (len == 0 || len > 1024) return 0;
    if (name[0] == '/') return 0;
    const char *p = name;
    while (*p) {
        const char *slash = strchr(p, '/');
        size_t clen = slash ? (size_t)(slash - p) : strlen(p);
        if (clen == 0) return 0; /* empty component (// or trailing handled below) */
        if (clen == 1 && p[0] == '.') return 0;
        if (clen == 2 && p[0] == '.' && p[1] == '.') return 0;
        if (!slash) break;
        p = slash + 1;
    }
    return 1;
}

static void zip_list_free(zip_list *zl) {
    for (size_t i = 0; i < zl->n; i++) free(zl->e[i].name);
    free(zl->e);
    zl->e = NULL;
    zl->n = 0;
}

static int zip_parse_central(const char *zip_path, zip_list *zl, int *out_fd, uint64_t *out_cd_off, uint64_t *out_cd_size) {
    int fd = open(zip_path, O_RDONLY);
    if (fd < 0) return -1;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode)) {
        close(fd);
        errno = EINVAL;
        return -1;
    }
    uint64_t fsize = (uint64_t)st.st_size;
    if (fsize < 22) {
        close(fd);
        errno = EINVAL;
        return -1;
    }
    size_t tail = fsize < 65557 ? (size_t)fsize : 65557;
    unsigned char *buf = (unsigned char *)malloc(tail);
    if (!buf) {
        close(fd);
        errno = ENOMEM;
        return -1;
    }
    if (pread(fd, buf, tail, (off_t)(fsize - tail)) != (ssize_t)tail) {
        free(buf);
        close(fd);
        errno = EIO;
        return -1;
    }
    ssize_t eocd = -1;
    for (ssize_t i = (ssize_t)tail - 22; i >= 0; i--) {
        if (get32(buf + i) == ZIP_EOCD_SIG) {
            uint16_t clen = get16(buf + i + 20);
            if ((uint64_t)i + 22 + clen == tail) {
                eocd = i;
                break;
            }
        }
    }
    if (eocd < 0) {
        free(buf);
        close(fd);
        errno = EINVAL;
        return -1;
    }
    uint16_t disk = get16(buf + eocd + 4), cd_disk = get16(buf + eocd + 6);
    uint16_t n_disk = get16(buf + eocd + 8), n_total = get16(buf + eocd + 10);
    uint32_t cd_size32 = get32(buf + eocd + 12), cd_off32 = get32(buf + eocd + 16);
    uint16_t clen = get16(buf + eocd + 20);
    if (disk != 0 || cd_disk != 0 || n_disk != n_total || n_total == 0xFFFF || cd_size32 == 0xFFFFFFFFu || cd_off32 == 0xFFFFFFFFu) {
        free(buf);
        close(fd);
        errno = EINVAL; /* multi-disk or ZIP64 unsupported */
        return -1;
    }
    if (clen > 0) {
        size_t cpy = clen < sizeof(zl->comment) - 1 ? clen : sizeof(zl->comment) - 1;
        memcpy(zl->comment, buf + eocd + 22, cpy);
        zl->comment[cpy] = '\0';
    }
    free(buf);
    uint64_t cd_size = cd_size32, cd_off = cd_off32;
    if (cd_off + cd_size > fsize || n_total > 65000) {
        close(fd);
        errno = EINVAL;
        return -1;
    }
    unsigned char *cd = (unsigned char *)malloc((size_t)cd_size + 1);
    if (!cd) {
        close(fd);
        errno = ENOMEM;
        return -1;
    }
    if (pread(fd, cd, (size_t)cd_size, (off_t)cd_off) != (ssize_t)cd_size) {
        free(cd);
        close(fd);
        errno = EIO;
        return -1;
    }
    zl->e = (zip_entry *)calloc(n_total ? n_total : 1, sizeof(zip_entry));
    if (!zl->e) {
        free(cd);
        close(fd);
        errno = ENOMEM;
        return -1;
    }
    size_t pos = 0;
    int rc = 0;
    for (unsigned i = 0; i < n_total; i++) {
        if (pos + 46 > cd_size || get32(cd + pos) != ZIP_CENTRAL_SIG) {
            rc = -1;
            break;
        }
        const unsigned char *c = cd + pos;
        zip_entry e;
        memset(&e, 0, sizeof e);
        e.flags = get16(c + 8);
        e.method = get16(c + 10);
        e.crc = get32(c + 16);
        uint32_t comp32 = get32(c + 20), uncomp32 = get32(c + 24);
        if (comp32 == 0xFFFFFFFFu || uncomp32 == 0xFFFFFFFFu || get32(c + 42) == 0xFFFFFFFFu || e.comp == 0xFFFF) {
            rc = -1; /* ZIP64 entry unsupported */
            break;
        }
        e.comp = comp32;
        e.uncomp = uncomp32;
        e.local_off = get32(c + 42);
        uint16_t nl = get16(c + 28), el = get16(c + 30), cl = get16(c + 32);
        if (pos + 46 + (size_t)nl + el + cl > cd_size || nl == 0 || nl > 1024) {
            rc = -1;
            break;
        }
        e.name = (char *)malloc((size_t)nl + 1);
        if (!e.name) {
            rc = -1;
            errno = ENOMEM;
            break;
        }
        memcpy(e.name, c + 46, nl);
        e.name[nl] = '\0';
        pos += 46 + (size_t)nl + el + cl;
        if (e.flags & 0x0001u) { /* encrypted */
            free(e.name);
            rc = -1;
            errno = EINVAL;
            break;
        }
        if (e.method != 0 && e.method != 8) {
            free(e.name);
            rc = -1;
            errno = EINVAL;
            break;
        }
        int is_dir = 0;
        size_t l = strlen(e.name);
        if (l > 0 && e.name[l - 1] == '/') {
            is_dir = 1;
            e.name[l - 1] = '\0';
        }
        if (!name_is_safe(e.name)) {
            free(e.name);
            rc = -1;
            errno = EINVAL;
            break;
        }
        if (is_dir) {
            /* directory entry: validate only; directories are created from file paths */
            free(e.name);
            continue;
        }
        zl->e[zl->n++] = e;
    }
    free(cd);
    if (rc != 0) {
        zip_list_free(zl);
        close(fd);
        if (errno == 0) errno = EINVAL;
        return -1;
    }
    zl->archive_size = fsize;
    *out_fd = fd;
    *out_cd_off = cd_off;
    *out_cd_size = cd_size;
    return 0;
}

static int extract_entry(int zip_fd, const zip_entry *e, const char *dest_dir, uint64_t *bytes_out) {
    if (e->uncomp > ZIP_LIMIT || e->comp > ZIP_LIMIT) {
        errno = EFBIG;
        return -1;
    }
    unsigned char lh[30];
    if (pread(zip_fd, lh, sizeof lh, (off_t)e->local_off) != (ssize_t)sizeof lh || get32(lh) != ZIP_LOCAL_SIG) {
        errno = EINVAL;
        return -1;
    }
    uint16_t nl = get16(lh + 26), el = get16(lh + 28);
    uint64_t data_off = e->local_off + 30 + nl + el;
    if (data_off + e->comp > UINT64_MAX / 2) {
        errno = EINVAL;
        return -1;
    }
    char outpath[2048];
    if (snprintf(outpath, sizeof outpath, "%s/%s", dest_dir, e->name) >= (int)sizeof outpath) {
        errno = ENAMETOOLONG;
        return -1;
    }
    /* create parent directories */
    char parent[2048];
    snprintf(parent, sizeof parent, "%s", outpath);
    char *slash = strrchr(parent, '/');
    if (slash) {
        *slash = '\0';
        if (sg_mkdir_p(parent, 0755) != 0) return -1;
    }
    int out = open(outpath, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (out < 0) return -1;

    const size_t chunk = 64 * 1024;
    unsigned char *inbuf = (unsigned char *)malloc(chunk);
    unsigned char *outbuf = (unsigned char *)malloc(chunk);
    if (!inbuf || !outbuf) {
        free(inbuf);
        free(outbuf);
        close(out);
        errno = ENOMEM;
        return -1;
    }
    int rc = 0;
    uLong crc = crc32(0L, Z_NULL, 0);
    uint64_t written = 0, consumed = 0;
    if (e->method == 0) {
        if (e->comp != e->uncomp) rc = -1;
        while (rc == 0 && consumed < e->comp) {
            size_t want = (size_t)((e->comp - consumed) < chunk ? (e->comp - consumed) : chunk);
            ssize_t n = pread(zip_fd, inbuf, want, (off_t)(data_off + consumed));
            if (n <= 0) {
                rc = -1;
                break;
            }
            crc = crc32(crc, inbuf, (uInt)n);
            if (write_all_fd(out, inbuf, (size_t)n) != 0) {
                rc = -1;
                break;
            }
            consumed += (uint64_t)n;
            written += (uint64_t)n;
        }
    } else {
        z_stream zs;
        memset(&zs, 0, sizeof zs);
        if (inflateInit2(&zs, -MAX_WBITS) != Z_OK) {
            rc = -1;
        } else {
            int done = 0;
            while (rc == 0 && !done) {
                if (zs.avail_in == 0 && consumed < e->comp) {
                    size_t want = (size_t)((e->comp - consumed) < chunk ? (e->comp - consumed) : chunk);
                    ssize_t n = pread(zip_fd, inbuf, want, (off_t)(data_off + consumed));
                    if (n <= 0) {
                        rc = -1;
                        break;
                    }
                    consumed += (uint64_t)n;
                    zs.next_in = inbuf;
                    zs.avail_in = (uInt)n;
                }
                zs.next_out = outbuf;
                zs.avail_out = (uInt)chunk;
                int zr = inflate(&zs, Z_NO_FLUSH);
                size_t have = chunk - zs.avail_out;
                if (have) {
                    crc = crc32(crc, outbuf, (uInt)have);
                    if (write_all_fd(out, outbuf, have) != 0) {
                        rc = -1;
                        break;
                    }
                    written += have;
                    if (written > e->uncomp) {
                        rc = -1;
                        break;
                    }
                }
                if (zr == Z_STREAM_END) {
                    done = 1;
                } else if (zr != Z_OK) {
                    rc = -1;
                    break;
                } else if (zs.avail_in == 0 && consumed >= e->comp && have == 0) {
                    rc = -1; /* truncated stream */
                    break;
                }
            }
            inflateEnd(&zs);
        }
    }
    free(inbuf);
    free(outbuf);
    if (rc == 0 && (written != e->uncomp || (uint32_t)crc != e->crc || consumed != e->comp)) rc = -1;
    if (rc == 0 && fsync(out) != 0) rc = -1;
    int saved = errno;
    close(out);
    if (rc != 0) {
        unlink(outpath);
        errno = saved ? saved : EINVAL;
        return -1;
    }
    if (bytes_out) *bytes_out += written;
    return 0;
}

static int test_entry(int zip_fd, const zip_entry *e) {
    if (e->uncomp > ZIP_LIMIT || e->comp > ZIP_LIMIT) {
        errno = EFBIG;
        return -1;
    }
    unsigned char lh[30];
    if (pread(zip_fd, lh, sizeof lh, (off_t)e->local_off) != (ssize_t)sizeof lh || get32(lh) != ZIP_LOCAL_SIG) {
        errno = EINVAL;
        return -1;
    }
    uint16_t nl = get16(lh + 26), el = get16(lh + 28);
    uint64_t data_off = e->local_off + 30 + nl + el;
    const size_t chunk = 64 * 1024;
    unsigned char *inbuf = (unsigned char *)malloc(chunk);
    unsigned char *outbuf = (unsigned char *)malloc(chunk);
    if (!inbuf || !outbuf) {
        free(inbuf);
        free(outbuf);
        errno = ENOMEM;
        return -1;
    }
    int rc = 0;
    uLong crc = crc32(0L, Z_NULL, 0);
    uint64_t produced = 0, consumed = 0;
    if (e->method == 0) {
        if (e->comp != e->uncomp) rc = -1;
        while (rc == 0 && consumed < e->comp) {
            size_t want = (size_t)((e->comp - consumed) < chunk ? (e->comp - consumed) : chunk);
            ssize_t n = pread(zip_fd, inbuf, want, (off_t)(data_off + consumed));
            if (n <= 0) {
                rc = -1;
                break;
            }
            crc = crc32(crc, inbuf, (uInt)n);
            consumed += (uint64_t)n;
            produced += (uint64_t)n;
        }
    } else {
        z_stream zs;
        memset(&zs, 0, sizeof zs);
        if (inflateInit2(&zs, -MAX_WBITS) != Z_OK) rc = -1;
        else {
            int done = 0;
            while (rc == 0 && !done) {
                if (zs.avail_in == 0 && consumed < e->comp) {
                    size_t want = (size_t)((e->comp - consumed) < chunk ? (e->comp - consumed) : chunk);
                    ssize_t n = pread(zip_fd, inbuf, want, (off_t)(data_off + consumed));
                    if (n <= 0) {
                        rc = -1;
                        break;
                    }
                    consumed += (uint64_t)n;
                    zs.next_in = inbuf;
                    zs.avail_in = (uInt)n;
                }
                zs.next_out = outbuf;
                zs.avail_out = (uInt)chunk;
                int zr = inflate(&zs, Z_NO_FLUSH);
                size_t have = chunk - zs.avail_out;
                if (have) {
                    crc = crc32(crc, outbuf, (uInt)have);
                    produced += have;
                    if (produced > e->uncomp) {
                        rc = -1;
                        break;
                    }
                }
                if (zr == Z_STREAM_END) done = 1;
                else if (zr != Z_OK) {
                    rc = -1;
                    break;
                } else if (zs.avail_in == 0 && consumed >= e->comp && have == 0) {
                    rc = -1;
                    break;
                }
            }
            inflateEnd(&zs);
        }
    }
    free(inbuf);
    free(outbuf);
    if (rc == 0 && (produced != e->uncomp || (uint32_t)crc != e->crc || consumed != e->comp)) rc = -1;
    if (rc != 0 && errno == 0) errno = EINVAL;
    return rc;
}

int sg_zip_test(const char *zip_path) {
    zip_list zl;
    memset(&zl, 0, sizeof zl);
    int fd = -1;
    uint64_t cd_off = 0, cd_size = 0;
    if (zip_parse_central(zip_path, &zl, &fd, &cd_off, &cd_size) != 0) {
        zip_list_free(&zl);
        return -1;
    }
    int rc = 0;
    for (size_t i = 0; i < zl.n; i++) {
        if (test_entry(fd, &zl.e[i]) != 0) {
            rc = -1;
            break;
        }
    }
    int saved = errno;
    close(fd);
    zip_list_free(&zl);
    if (rc != 0) {
        errno = saved ? saved : EINVAL;
        return -1;
    }
    return 0;
}

int sg_zip_extract(const char *zip_path, const char *dest_dir,
                   char *comment_out, size_t comment_cap,
                   long long *out_files, long long *out_bytes) {
    zip_list zl;
    memset(&zl, 0, sizeof zl);
    int fd = -1;
    uint64_t cd_off = 0, cd_size = 0;
    if (zip_parse_central(zip_path, &zl, &fd, &cd_off, &cd_size) != 0) {
        zip_list_free(&zl);
        return -1;
    }
    if (comment_out && comment_cap) {
        snprintf(comment_out, comment_cap, "%s", zl.comment);
    }
    int rc = 0;
    uint64_t bytes = 0;
    size_t files = 0;
    for (size_t i = 0; i < zl.n; i++) {
        if (extract_entry(fd, &zl.e[i], dest_dir, &bytes) != 0) {
            rc = -1;
            break;
        }
        files++;
    }
    int saved = errno;
    close(fd);
    zip_list_free(&zl);
    if (rc != 0) {
        errno = saved ? saved : EIO;
        return -1;
    }
    if (out_files) *out_files = (long long)files;
    if (out_bytes) *out_bytes = (long long)bytes;
    return 0;
}
