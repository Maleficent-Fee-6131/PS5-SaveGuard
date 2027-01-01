/* PS5 SaveGuard Agent: HTTP server + startup (MIT).
 *
 * One self-contained payload for the PS5:
 *   - JSON-RPC 2.0 API on 0.0.0.0:8799 (POST /rpc)
 *   - GET /health, GET /, GET /v1/icons/{title_id}
 *   - POST /api/pair (only from 127.0.0.1): store a token so LAN clients may connect
 * Every RPC and icon request from a non-loopback address needs X-SaveGuard-Token once a token is set.
 */
#include "sg_common.h"
#include "sg_config.h"
#include "sg_log.h"
#include "sg_engine.h"
#include "sg_activity.h"
#include "sg_saves.h"
#include "sg_gamedb.h"
#include "sg_json.h"
#include "sg_rpc.h"

#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <ps5/kernel.h>
#include <netinet/in.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

static pthread_mutex_t g_token_lock = PTHREAD_MUTEX_INITIALIZER;
static char g_token[128];
static volatile int g_restart_requested = 0;
static int g_listen_fd = -1;

static void token_load(void) {
    char *txt = NULL;
    FILE *f = fopen(SG_TOKEN_FILE, "r");
    if (!f) return;
    char buf[256];
    size_t n = fread(buf, 1, sizeof buf - 1, f);
    fclose(f);
    buf[n] = '\0';
    (void)txt;
    size_t len = strlen(buf);
    while (len > 0 && (buf[len - 1] == '\n' || buf[len - 1] == '\r' || buf[len - 1] == ' ' || buf[len - 1] == '\t')) buf[--len] = '\0';
    pthread_mutex_lock(&g_token_lock);
    snprintf(g_token, sizeof g_token, "%s", len >= 16 && len <= 64 ? buf : "");
    pthread_mutex_unlock(&g_token_lock);
}

static int token_configured(void) {
    pthread_mutex_lock(&g_token_lock);
    int c = g_token[0] != '\0';
    pthread_mutex_unlock(&g_token_lock);
    return c;
}

static int token_matches(const char *provided) {
    pthread_mutex_lock(&g_token_lock);
    int ok = g_token[0] && provided && sg_const_time_eq(g_token, provided);
    pthread_mutex_unlock(&g_token_lock);
    return ok;
}

static int token_valid_chars(const char *t) {
    size_t n = t ? strlen(t) : 0;
    if (n < 16 || n > 64) return 0;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)t[i];
        if (!(isalnum(c) || c == '_' || c == '-')) return 0;
    }
    return 1;
}

/* ------------------------------------------------------------------ */
/* HTTP helpers                                                        */
/* ------------------------------------------------------------------ */

static int send_all(int fd, const void *data, size_t len) {
    const char *p = (const char *)data;
    while (len > 0) {
        ssize_t n = send(fd, p, len, 0);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        p += n;
        len -= (size_t)n;
    }
    return 0;
}

static const char *status_text(int status) {
    switch (status) {
    case 200: return "OK";
    case 204: return "No Content";
    case 400: return "Bad Request";
    case 401: return "Unauthorized";
    case 403: return "Forbidden";
    case 404: return "Not Found";
    case 405: return "Method Not Allowed";
    case 409: return "Conflict";
    case 411: return "Length Required";
    case 413: return "Payload Too Large";
    case 500: return "Internal Server Error";
    default: return "OK";
    }
}

static void http_send(int fd, int status, const char *content_type, const void *body, size_t len) {
    char hdr[512];
    int n = snprintf(hdr, sizeof hdr,
                     "HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %zu\r\n"
                     "Cache-Control: no-store\r\nConnection: close\r\n\r\n",
                     status, status_text(status), content_type, len);
    if (n > 0) send_all(fd, hdr, (size_t)n);
    if (len) send_all(fd, body, len);
}

static void http_send_json(int fd, int status, const char *json) {
    http_send(fd, status, "application/json; charset=utf-8", json, strlen(json));
}

static void http_send_unauthorized(int fd) {
    static const char *body =
        "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":\"E013\",\"message\":\"Access denied\","
        "\"message_key\":\"access_denied\",\"details\":{\"reason\":\"unauthorized\"}}}";
    char hdr[512];
    size_t len = strlen(body);
    int n = snprintf(hdr, sizeof hdr,
                     "HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json; charset=utf-8\r\n"
                     "Content-Length: %zu\r\nCache-Control: no-store\r\nConnection: close\r\n"
                     "WWW-Authenticate: Bearer\r\n\r\n", len);
    if (n > 0) send_all(fd, hdr, (size_t)n);
    send_all(fd, body, len);
}

typedef struct {
    char method[16];
    char target[2048];
    char path[1024];
    char query[1024];
    char token[160];
    long long content_length;
    char *pre_body;
    size_t pre_len;
} http_req;

static int parse_headers(const char *buf, size_t hdr_len, http_req *r) {
    memset(r, 0, sizeof *r);
    r->content_length = -1;
    const char *line_end = strstr(buf, "\r\n");
    if (!line_end) return -1;
    char line[2304];
    size_t ll = (size_t)(line_end - buf);
    if (ll >= sizeof line) return -1;
    memcpy(line, buf, ll);
    line[ll] = '\0';
    char *sp1 = strchr(line, ' ');
    if (!sp1) return -1;
    *sp1 = '\0';
    snprintf(r->method, sizeof r->method, "%s", line);
    char *target = sp1 + 1;
    char *sp2 = strchr(target, ' ');
    if (sp2) *sp2 = '\0';
    snprintf(r->target, sizeof r->target, "%s", target);
    char *q = strchr(r->target, '?');
    if (q) {
        size_t pl = (size_t)(q - r->target);
        if (pl >= sizeof r->path) pl = sizeof r->path - 1;
        memcpy(r->path, r->target, pl);
        r->path[pl] = '\0';
        snprintf(r->query, sizeof r->query, "%s", q + 1);
    } else {
        snprintf(r->path, sizeof r->path, "%s", r->target);
    }
    const char *p = line_end + 2;
    const char *end = buf + hdr_len;
    while (p < end) {
        const char *eol = strstr(p, "\r\n");
        if (!eol) break;
        size_t len = (size_t)(eol - p);
        if (len == 0) break;
        if (len < 2000) {
            char h[2004];
            memcpy(h, p, len);
            h[len] = '\0';
            char *colon = strchr(h, ':');
            if (colon) {
                *colon = '\0';
                char *val = colon + 1;
                while (*val == ' ' || *val == '\t') val++;
                if (strcasecmp(h, "Content-Length") == 0) {
                    r->content_length = strtoll(val, NULL, 10);
                } else if (strcasecmp(h, "X-SaveGuard-Token") == 0) {
                    snprintf(r->token, sizeof r->token, "%s", val);
                } else if (strcasecmp(h, "Authorization") == 0) {
                    if (strncasecmp(val, "Bearer ", 7) == 0) snprintf(r->token, sizeof r->token, "%s", val + 7);
                }
            }
        }
        p = eol + 2;
    }
    return 0;
}

static char *read_body(int fd, http_req *r, size_t max_len, size_t *out_len) {
    if (r->content_length < 0) {
        *out_len = 0;
        return NULL;
    }
    if ((unsigned long long)r->content_length > (unsigned long long)max_len) return NULL;
    size_t total = (size_t)r->content_length;
    char *buf = (char *)malloc(total + 1);
    if (!buf) return NULL;
    size_t got = 0;
    if (r->pre_len > 0) {
        size_t take = r->pre_len < total ? r->pre_len : total;
        memcpy(buf, r->pre_body, take);
        got = take;
    }
    while (got < total) {
        ssize_t n = recv(fd, buf + got, total - got, 0);
        if (n < 0) {
            if (errno == EINTR) continue;
            free(buf);
            return NULL;
        }
        if (n == 0) break;
        got += (size_t)n;
    }
    buf[got] = '\0';
    if (got != total) {
        free(buf);
        return NULL;
    }
    *out_len = total;
    return buf;
}

static int url_decode(const char *in, char *out, size_t cap) {
    size_t o = 0;
    for (const char *p = in; *p; p++) {
        int c = (unsigned char)*p;
        if (c == '%' && p[1] && p[2]) {
            int h1 = p[1], h2 = p[2];
            int a = h1 >= '0' && h1 <= '9' ? h1 - '0' : (h1 >= 'a' && h1 <= 'f' ? h1 - 'a' + 10 : (h1 >= 'A' && h1 <= 'F' ? h1 - 'A' + 10 : -1));
            int b = h2 >= '0' && h2 <= '9' ? h2 - '0' : (h2 >= 'a' && h2 <= 'f' ? h2 - 'a' + 10 : (h2 >= 'A' && h2 <= 'F' ? h2 - 'A' + 10 : -1));
            if (a >= 0 && b >= 0) {
                c = (a << 4) | b;
                p += 2;
            }
        } else if (c == '+') {
            c = ' ';
        }
        if (o + 1 >= cap) return -1;
        out[o++] = (char)c;
    }
    out[o] = '\0';
    return 0;
}

static int query_param(const char *query, const char *name, char *out, size_t cap) {
    size_t nlen = strlen(name);
    const char *p = query;
    out[0] = '\0';
    while (p && *p) {
        const char *amp = strchr(p, '&');
        size_t len = amp ? (size_t)(amp - p) : strlen(p);
        if (len > nlen && strncmp(p, name, nlen) == 0 && p[nlen] == '=') {
            char raw[1024];
            size_t vlen = len - nlen - 1;
            if (vlen >= sizeof raw) vlen = sizeof raw - 1;
            memcpy(raw, p + nlen + 1, vlen);
            raw[vlen] = '\0';
            return url_decode(raw, out, cap);
        }
        p = amp ? amp + 1 : NULL;
    }
    return 0;
}

static void send_iso_now_health(int fd) {
    char ts[32];
    sg_iso_time(sg_now_ts(), ts);
    char body[300];
    snprintf(body, sizeof body,
             "{\"ok\":true,\"service\":\"PS5 SaveGuard\",\"version\":\"" SG_VERSION "\",\"api_version\":\"1.0\","
             "\"mode\":\"console\",\"pid\":%d,\"time\":\"%s\"}", (int)getpid(), ts);
    http_send_json(fd, 200, body);
}

static void handle_icon(int fd, const char *title_in) {
    char title[64];
    size_t n = strlen(title_in);
    if (n >= sizeof title) {
        http_send_json(fd, 400, "{\"error\":\"invalid_title_id\"}");
        return;
    }
    for (size_t i = 0; i < n; i++) title[i] = (char)toupper((unsigned char)title_in[i]);
    title[n] = '\0';
    if (!sg_valid_title(title)) {
        http_send_json(fd, 400, "{\"error\":\"invalid_title_id\"}");
        return;
    }
    char path[512];
    const unsigned char *emb = NULL;
    unsigned int emb_len = 0;
    if (sg_icon_path(title, path) != 0) {
        unsigned char *db_img = NULL;
        unsigned int db_len = 0;
        char db_mime[24] = "";
        if (sg_gamedb_cover(title, &db_img, &db_len, db_mime)) {
            char hdr[512];
            int hn = snprintf(hdr, sizeof hdr,
                              "HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %u\r\n"
                              "Cache-Control: public, max-age=3600\r\nConnection: close\r\n\r\n",
                              db_mime[0] ? db_mime : "image/jpeg", db_len);
            if (hn > 0) send_all(fd, hdr, (size_t)hn);
            send_all(fd, (const char *)db_img, db_len);
            free(db_img);
            return;
        }
        if (!sg_icon_embedded(title, &emb, &emb_len)) {
            char body[256];
            snprintf(body, sizeof body, "{\"error\":\"icon_not_found\",\"title_id\":\"%s\"}", title);
            http_send_json(fd, 404, body);
            return;
        }
        char hdr[512];
        int hn = snprintf(hdr, sizeof hdr,
                          "HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n"
                          "Cache-Control: public, max-age=3600\r\nConnection: close\r\n\r\n", emb_len);
        if (hn > 0) send_all(fd, hdr, (size_t)hn);
        send_all(fd, (const char *)emb, emb_len);
        return;
    }
    int f = open(path, O_RDONLY);
    if (f < 0) {
        http_send_json(fd, 404, "{\"error\":\"icon_not_found\"}");
        return;
    }
    struct stat st;
    if (fstat(f, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0 || st.st_size > 16 * 1024 * 1024) {
        close(f);
        http_send_json(fd, 404, "{\"error\":\"icon_not_found\"}");
        return;
    }
    size_t sz = (size_t)st.st_size;
    char *buf = (char *)malloc(sz ? sz : 1);
    if (!buf) {
        close(f);
        http_send_json(fd, 500, "{\"error\":\"out_of_memory\"}");
        return;
    }
    size_t got = 0;
    while (got < sz) {
        ssize_t r = read(f, buf + got, sz - got);
        if (r < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (r == 0) break;
        got += (size_t)r;
    }
    close(f);
    char hdr[512];
    int hn = snprintf(hdr, sizeof hdr,
                      "HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: %zu\r\n"
                      "Cache-Control: public, max-age=3600\r\nConnection: close\r\n\r\n", got);
    if (hn > 0) send_all(fd, hdr, (size_t)hn);
    send_all(fd, buf, got);
    free(buf);
}

static void handle_pair(int fd, http_req *r, int peer_loopback, const char *body, size_t blen) {
    (void)r;
    char perr[96];
    jval *doc = sg_json_parse(body ? body : "", perr, sizeof perr);
    const char *tok = doc ? sg_jstr(sg_jget(doc, "token")) : NULL;
    if (!tok || !token_valid_chars(tok)) {
        sg_json_free(doc);
        http_send_json(fd, 400, "{\"ok\":false,\"error\":\"invalid_token\",\"message\":\"Token must contain 16-64 characters (A-Z, a-z, 0-9, _, -)\"}");
        return;
    }
    char chosen[128];
    snprintf(chosen, sizeof chosen, "%s", tok);
    sg_json_free(doc);
    (void)blen;
    pthread_mutex_lock(&g_token_lock);
    /* Loopback (the GUI on the PS5 itself) may set or change the token at any time.
     * A LAN client may only pair while no token exists yet (trust on first use);
     * afterwards it must present the matching token. */
    if (!peer_loopback && g_token[0] && strcmp(g_token, chosen) != 0) {
        pthread_mutex_unlock(&g_token_lock);
        http_send_json(fd, 409, "{\"ok\":false,\"error\":\"already_paired\"}");
        return;
    }
    sg_mkdir_p(SG_DATA_DIR, 0777);
    int rc = sg_write_file_atomic(SG_TOKEN_FILE, chosen, strlen(chosen), 0600);
    if (rc == 0) snprintf(g_token, sizeof g_token, "%s", chosen);
    pthread_mutex_unlock(&g_token_lock);
    if (rc != 0) {
        http_send_json(fd, 500, "{\"ok\":false,\"error\":\"token_write_failed\"}");
        return;
    }
    sg_log_add("info", "agent_paired", "LAN access token set", NULL);
    http_send_json(fd, 200, "{\"ok\":true,\"paired\":true}");
}

static void *connection_thread(void *arg) {
    int fd = (int)(intptr_t)arg;
    struct timeval tv;
    tv.tv_sec = 120;
    tv.tv_usec = 0;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);

    struct sockaddr_in peer;
    socklen_t plen = sizeof peer;
    int peer_loopback = 0;
    if (getpeername(fd, (struct sockaddr *)&peer, &plen) == 0 && peer.sin_family == AF_INET) {
        uint32_t a = ntohl(peer.sin_addr.s_addr);
        peer_loopback = ((a >> 24) == 127);
    }

    char hdrbuf[8192];
    size_t hlen = 0;
    char *hdr_end = NULL;
    while (hlen < sizeof hdrbuf - 1) {
        ssize_t n = recv(fd, hdrbuf + hlen, sizeof hdrbuf - 1 - hlen, 0);
        if (n < 0) {
            if (errno == EINTR) continue;
            goto out;
        }
        if (n == 0) break;
        hlen += (size_t)n;
        hdrbuf[hlen] = '\0';
        hdr_end = strstr(hdrbuf, "\r\n\r\n");
        if (hdr_end) break;
    }
    if (!hdr_end) {
        http_send_json(fd, 400, "{\"error\":\"bad_request\"}");
        goto out;
    }
    size_t header_len = (size_t)(hdr_end - hdrbuf) + 4;
    http_req r;
    if (parse_headers(hdrbuf, header_len, &r) != 0) {
        http_send_json(fd, 400, "{\"error\":\"bad_request\"}");
        goto out;
    }
    r.pre_body = hdrbuf + header_len;
    r.pre_len = hlen - header_len;

    if (strcmp(r.path, "/health") == 0 && strcmp(r.method, "GET") == 0) {
        send_iso_now_health(fd);
        goto out;
    }
    if (strcmp(r.path, "/agent/restart") == 0) {
        if (strcmp(r.method, "POST") != 0 || !peer_loopback) {
            http_send_json(fd, strcmp(r.method, "POST") != 0 ? 405 : 403, "{\"ok\":false,\"error\":\"forbidden\"}");
            goto out;
        }
        if (sg_engine_operation_active()) {
            http_send_json(fd, 409, "{\"ok\":false,\"error\":\"operation_active\"}");
            goto out;
        }
        sg_log_add("info", "agent_restart_requested", "Controlled agent restart requested by loopback installer", NULL);
        http_send_json(fd, 200, "{\"ok\":true,\"restarting\":true}");
        g_restart_requested = 1;
        usleep(150 * 1000);
        if (g_listen_fd >= 0) shutdown(g_listen_fd, SHUT_RDWR);
        goto out;
    }

    if (strcmp(r.path, "/api/pair") == 0) {
        if (strcmp(r.method, "POST") != 0) {
            http_send_json(fd, 405, "{\"error\":\"method_not_allowed\"}");
            goto out;
        }
        if (r.content_length < 0 || r.content_length > 1024) {
            http_send_json(fd, 411, "{\"ok\":false,\"error\":\"length_required\"}");
            goto out;
        }
        size_t blen = 0;
        char *body = read_body(fd, &r, 1024, &blen);
        handle_pair(fd, &r, peer_loopback, body ? body : "", blen);
        free(body);
        goto out;
    }

    if (strcmp(r.path, "/rpc") == 0 && strcmp(r.method, "POST") == 0) {
        if (r.content_length < 0 || r.content_length > 2 * 1024 * 1024) {
            http_send_json(fd, 413, "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":-32600,\"message\":\"Request too large or invalid Content-Length\"}}");
            goto out;
        }
        size_t blen = 0;
        char *body = read_body(fd, &r, 2 * 1024 * 1024, &blen);
        if (!body) {
            http_send_json(fd, 400, "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":-32700,\"message\":\"Parse error\"}}");
            goto out;
        }
        if (!peer_loopback) {
            if (!token_configured() || !token_matches(r.token)) {
                free(body);
                if (!token_configured()) {
                    http_send_json(fd, 403,
                        "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":\"E013\",\"message\":\"Access denied\","
                        "\"message_key\":\"access_denied\",\"details\":{\"reason\":\"token_not_configured\"}}}");
                } else {
                    http_send_unauthorized(fd);
                }
                goto out;
            }
        }
        sbuf resp;
        sbuf_init(&resp);
        int status = 200;
        sg_rpc_handle(body, blen, &resp, &status);
        free(body);
        http_send(fd, status, "application/json; charset=utf-8", resp.data ? resp.data : "{}", resp.len);
        sbuf_free(&resp);
        goto out;
    }

    if (!peer_loopback) {
        if (!token_configured() || !token_matches(r.token)) {
            if (!token_configured()) {
                http_send_json(fd, 403,
                    "{\"jsonrpc\":\"2.0\",\"id\":null,\"error\":{\"code\":\"E013\",\"message\":\"Access denied\","
                    "\"message_key\":\"access_denied\",\"details\":{\"reason\":\"token_not_configured\"}}}");
            } else {
                http_send_unauthorized(fd);
            }
            goto out;
        }
    }

    if (strcmp(r.path, "/") == 0 && strcmp(r.method, "GET") == 0) {
        http_send_json(fd, 200,
            "{\"name\":\"PS5 SaveGuard\",\"version\":\"" SG_VERSION "\",\"api_version\":\"1.0\",\"mode\":\"console\","
            "\"rpc\":\"POST /rpc\",\"health\":\"GET /health\",\"icons\":\"GET /v1/icons/{title_id}\"}");
        goto out;
    }
    if (strncmp(r.path, "/v1/icons/", 10) == 0 && strcmp(r.method, "GET") == 0) {
        handle_icon(fd, r.path + 10);
        goto out;
    }
    if (strcmp(r.path, "/rpc") == 0) {
        http_send_json(fd, 405, "{\"error\":\"method_not_allowed\"}");
        goto out;
    }
    http_send_json(fd, 404, "{\"error\":\"not_found\"}");

out:
    close(fd);
    return NULL;
}

int main(void) {
    signal(SIGPIPE, SIG_IGN);
    kernel_set_ucred_authid(-1, 0x4800000000000006ULL);
    sg_mkdir_p(SG_DATA_DIR, 0777);
    sg_mkdir_p(SG_TMP_DIR, 0777);
    sg_log_init();
    sg_config_init();
    sg_engine_init();
    token_load();
    sg_activity_set_callbacks(sg_engine_on_session_start, sg_engine_on_session_end);
    sg_activity_start();

    int srv = socket(AF_INET, SOCK_STREAM, 0);
    if (srv < 0) {
        SG_LOG("socket() failed: %s\n", strerror(errno));
        sg_log_add("error", "agent_start_failed", "Could not create socket", NULL);
        return 1;
    }
    int one = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    struct sockaddr_in sa;
    memset(&sa, 0, sizeof sa);
    sa.sin_family = AF_INET;
    sa.sin_port = htons(SG_AGENT_PORT);
    sa.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(srv, (struct sockaddr *)&sa, sizeof sa) != 0) {
        SG_LOG("bind(%d) failed: %s\n", SG_AGENT_PORT, strerror(errno));
        char det[160], msg[200];
        snprintf(det, sizeof det, "{\"port\":%d,\"error\":\"%s\"}", SG_AGENT_PORT, strerror(errno));
        snprintf(msg, sizeof msg, "Could not bind port %d: %s", SG_AGENT_PORT, strerror(errno));
        sg_log_add("error", "agent_start_failed", msg, det);
        close(srv);
        return 1;
    }
    if (listen(srv, 16) != 0) {
        SG_LOG("listen failed: %s\n", strerror(errno));
        close(srv);
        return 1;
    }
    g_listen_fd = srv;
    {
        char det[200], msg[220];
        snprintf(det, sizeof det, "{\"port\":%d,\"version\":\"" SG_VERSION "\"}", SG_AGENT_PORT);
        snprintf(msg, sizeof msg, "SaveGuard Agent listening on port %d", SG_AGENT_PORT);
        sg_log_add("info", "agent_listening", msg, det);
    }
    SG_LOG("PS5 SaveGuard Agent " SG_VERSION " listening on 0.0.0.0:%d\n", SG_AGENT_PORT);

    for (;;) {
        struct sockaddr_in cli;
        socklen_t clen = sizeof cli;
        int cfd = accept(srv, (struct sockaddr *)&cli, &clen);
        if (g_restart_requested) break;
        if (cfd < 0) {
            if (errno == EINTR) continue;
            SG_LOG("accept failed: %s\n", strerror(errno));
            sleep(1);
            continue;
        }
        pthread_t th;
        pthread_attr_t attr;
        pthread_attr_init(&attr);
        pthread_attr_setstacksize(&attr, 512 * 1024);
        pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        if (pthread_create(&th, &attr, connection_thread, (void *)(intptr_t)cfd) != 0) {
            close(cfd);
        }
        pthread_attr_destroy(&attr);
    }
    g_listen_fd = -1;
    close(srv);
    return 0;
}
