// Copyright (C) 2026 half144 and PS5 React contributors
// SPDX-License-Identifier: GPL-3.0-or-later
// Additional attribution term: see LICENSE-ATTRIBUTION.
//
// Replaces the app's own disk image, which the app cannot do: it runs from that image, and nothing of it
// runs after it closes. Like relauncher.elf, the engine sends this program to the payload loader
// (127.0.0.1:9021) and it outlives the app (SelfUpdate.arm in runtime/js/native.js).
//
// UPD2 requests run the verified release installer after the app closes: the installer updates GUI and
// background agent together. Old UPD1 image-only requests remain supported for rollback/recovery.
// Request lines: "UPD1" or "UPD2", the title ID, the control directory. Answers "ready" once the request is read,
// or "armed" when another updater already waits (one listens on 127.0.0.1:UPDATER_LOCK_PORT); nothing after.
//
// Once the title has closed, it reads <control>/apply.txt, which the app wrote:
//   UPD1, then version=, target= (the installed .exfat), staged= (the checked new image, on the same
//   filesystem), size= (its bytes) and relaunch= (1: open the app again now; 0: the gamer opens it).
//   UPD2, then version=, installer= (the verified full release installer under the control directory),
//   installer_size= (its bytes) and relaunch=. The updater stops the old agent, starts the installer via
//   the ELF loader, waits for the expected agent version, and opens the app again.
// Then:
//   1. It waits until ShadowMount+ (127.0.0.1:10101) has released the image (it does when a game closes),
//      asking it to unmount the title if it keeps it; an image still mounted, or no answer, changes nothing.
//   2. It renames the installed image to <target>.previous and the staged one to <target>, and asks
//      ShadowMount+ to scan (it notices the new size and time).
//   3. Once the title opens again it waits for <control>/booted.txt to name the new version, which the
//      new build writes as it starts. A build that closes before that, or never opens when relaunched,
//      is put back in staging and <target>.previous is restored.
// What it did goes to <control>/result.txt ("outcome=applied|rolledback|refused", "version=", "reason="),
// and every step to <control>/updater.log. A missing apply.txt when the title closes means the update was
// withdrawn: nothing is done.
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#ifndef UPDATER_HOST_TEST
#include <sys/sysctl.h>
#include <sys/user.h>
#endif
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define LOCK_PORT 34199
#define SHADOWMOUNT_PORT 10101
#define AGENT_PORT 8799
#define ELF_LOADER_PORT 9021
// How long ShadowMount+ may take to release the image once the title closed, then after an unmount.
#define RELEASE_WAIT_MS 30000
#define UNMOUNT_WAIT_MS 15000
// How long a relaunched build may take to open, then to report that it started, before it counts as broken.
#define OPEN_WAIT_MS 60000
#define BOOT_WAIT_MS 600000
#define POLL_MS 500
#define SETTLE_MS 1000
#define REPLY_MAX (1024 * 1024)
#define UPDATE_START_TOAST "SaveGuard Update in progress. This can take up to a minute. Please wait."
#define UPDATE_REOPEN_TOAST "Please wait 20 seconds, SaveGuard is updating and will open the app once it's finished."

#ifndef UPDATER_HOST_TEST
// Same PS5 system notification layout as the SaveGuard agent and installer.
typedef struct { char reserved[45]; char message[3075]; } UpdateNotice;
extern int sceKernelSendNotificationRequest(int, UpdateNotice*, size_t, int);
#endif

static void note(const char* format, ...);

static void show_console_notice(const char* text) {
#ifdef UPDATER_HOST_TEST
  note("system toast: %s", text);
#else
  UpdateNotice notice = {0};
  snprintf(notice.message, sizeof notice.message, "%s", text);
  if (sceKernelSendNotificationRequest(0, &notice, sizeof notice, 0) != 0)
    note("could not show the update notification");
#endif
}

#ifdef UPDATER_HOST_TEST
// tools/test_updater.py runs this on the desktop: the title "runs" while <control>/test-running exists,
// a launch creates it and counts itself in <control>/test-launches, and the ports and waits come from the
// environment.
static const char* g_control_for_test;
static int env_int(const char* name, int fallback) {
  const char* value = getenv(name);
  return value && *value ? atoi(value) : fallback;
}
static int scaled(int ms) { return ms / env_int("UPDATER_TIME_SCALE", 1) + 1; }
static int lock_port(void) { return env_int("UPDATER_LOCK_PORT", LOCK_PORT); }
static int shadowmount_port(void) { return env_int("UPDATER_SM_PORT", SHADOWMOUNT_PORT); }
static int agent_port(void) { return env_int("UPDATER_AGENT_PORT", AGENT_PORT); }
static int loader_port(void) { return env_int("UPDATER_LOADER_PORT", ELF_LOADER_PORT); }
static int test_path(char* out, size_t size, const char* name) {
  return snprintf(out, size, "%s/%s", g_control_for_test, name) < (int)size;
}
static int title_running(const char* title) {
  (void)title;
  char path[1024];
  struct stat st;
  return test_path(path, sizeof path, "test-running") && stat(path, &st) == 0;
}
static int launch_title(const char* title) {
  (void)title;
  char path[1024];
  if (!test_path(path, sizeof path, "test-launches")) return -1;
  FILE* file = fopen(path, "a");
  if (file) { fputs("launch\n", file); fclose(file); }
  // <control>/test-no-start: the launched build never opens.
  if (test_path(path, sizeof path, "test-no-start") && access(path, F_OK) == 0) return 0;
  if (!test_path(path, sizeof path, "test-running")) return -1;
  file = fopen(path, "w");
  if (file) fclose(file);
  return 0;
}
#else
typedef struct {
  uint32_t size, user_id, app_opt;
  uint64_t crash_report;
  uint32_t check_flag;
} LncAppParam;

int sceUserServiceInitialize(void*);
int sceUserServiceGetForegroundUser(int*);
int sceLncUtilGetAppId(const char* title_id);
int sceLncUtilLaunchApp(const char* title_id, const char** argv, LncAppParam* param);

static int scaled(int ms) { return ms; }
static int lock_port(void) { return LOCK_PORT; }
static int shadowmount_port(void) { return SHADOWMOUNT_PORT; }
static int agent_port(void) { return AGENT_PORT; }
static int loader_port(void) { return ELF_LOADER_PORT; }
static int title_running(const char* title) { return sceLncUtilGetAppId(title) >= 0; }
static int launch_title(const char* title) {
  sceUserServiceInitialize(NULL);
  LncAppParam param = {sizeof param, 0, 0, 0, 0};
  sceUserServiceGetForegroundUser((int*)&param.user_id);
  return sceLncUtilLaunchApp(title, NULL, &param) < 0 ? -1 : 0;
}
#endif

static void sleep_ms(int ms) { usleep((useconds_t)scaled(ms) * 1000u); }

static char g_title[16], g_control[1024];

static int control_path(char* out, size_t size, const char* name) {
  return snprintf(out, size, "%s/%s", g_control, name) < (int)size;
}

__attribute__((format(printf, 1, 2))) static void note(const char* format, ...) {
  char path[1100], line[1600];
  if (!control_path(path, sizeof path, "updater.log")) return;
  va_list args;
  va_start(args, format);
  vsnprintf(line, sizeof line, format, args);
  va_end(args);
  FILE* file = fopen(path, "a");
  if (!file) return;
  fprintf(file, "[%ld] %s\n", (long)time(NULL), line);
  fclose(file);
}

static void say(const char* line) {
  size_t size = strlen(line);
  while (size) {
    ssize_t count = write(STDOUT_FILENO, line, size);
    if (count <= 0) return;
    line += count;
    size -= (size_t)count;
  }
}

static int read_line(int fd, char* line, size_t capacity) {
  size_t length = 0;
  for (;;) {
    char byte;
    if (read(fd, &byte, 1) != 1) return 0;
    if (byte == '\n') { line[length] = 0; return 1; }
    if (length + 1 >= capacity) return 0;
    line[length++] = byte;
  }
}

static int valid_title(const char* id) {
  if (strlen(id) != 9) return 0;
  for (int i = 0; i < 4; ++i) if (id[i] < 'A' || id[i] > 'Z') return 0;
  for (int i = 4; i < 9; ++i) if (id[i] < '0' || id[i] > '9') return 0;
  return 1;
}

// An absolute path without "..", line breaks or quotes (it goes into JSON as it is).
static int valid_path(const char* path) {
  if (path[0] != '/' || strstr(path, "/../") || strstr(path, "\"") || strstr(path, "\\")) return 0;
  size_t length = strlen(path);
  return length > 1 && length < 900 && !(length >= 3 && !strcmp(path + length - 3, "/.."));
}

static int ends_with(const char* text, const char* suffix) {
  size_t a = strlen(text), b = strlen(suffix);
  return a >= b && !strcmp(text + a - b, suffix);
}

static int exists(const char* path) {
  struct stat st;
  return stat(path, &st) == 0;
}

// Writes a small file whole: to <path>.tmp, synced, then renamed over the path.
static int write_file(const char* path, const char* text) {
  char temporary[1100];
  if (snprintf(temporary, sizeof temporary, "%s.tmp", path) >= (int)sizeof temporary) return -1;
  int fd = open(temporary, O_WRONLY | O_CREAT | O_TRUNC, 0666);
  if (fd < 0) return -1;
  size_t size = strlen(text);
  int ok = write(fd, text, size) == (ssize_t)size && fsync(fd) == 0;
  close(fd);
  if (!ok || rename(temporary, path) != 0) { unlink(temporary); return -1; }
  return 0;
}

static void result(const char* outcome, const char* version, const char* reason) {
  char path[1100], text[1400];
  if (!control_path(path, sizeof path, "result.txt")) return;
  snprintf(text, sizeof text, "outcome=%s\nversion=%s\nreason=%s\n", outcome, version, reason);
  if (write_file(path, text) != 0) note("could not write result.txt: %s", strerror(errno));
  note("result: %s %s%s%s", outcome, version, *reason ? ": " : "", reason);
}

// Syncs the directory holding `path`, so a rename in it survives a power cut.
static void sync_parent(const char* path) {
  char parent[1024];
  snprintf(parent, sizeof parent, "%s", path);
  char* slash = strrchr(parent, '/');
  if (!slash) return;
  *(slash == parent ? slash + 1 : slash) = 0;
  int fd = open(parent, O_RDONLY | O_DIRECTORY);
  if (fd < 0) return;
  fsync(fd);
  close(fd);
}

// ---- ShadowMount+'s HTTP/JSON API: one POST per connection (docs/api.md upstream) ----

// The reply body of POST /api/v1/<route>, NUL-terminated in a malloc'd buffer; NULL when ShadowMount+
// cannot be reached, answers something that is not HTTP, or more than REPLY_MAX bytes. *status gets the
// HTTP status.
static char* shadow_post(const char* route, const char* body, int* status) {
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  if (fd < 0) return NULL;
  struct timeval timeout = {10, 0};
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
  setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
  struct sockaddr_in address;
  memset(&address, 0, sizeof address);
  address.sin_family = AF_INET;
  address.sin_port = htons((uint16_t)shadowmount_port());
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  if (connect(fd, (struct sockaddr*)&address, sizeof address) != 0) { close(fd); return NULL; }
  char request[1600];
  int length = snprintf(request, sizeof request,
                        "POST /api/v1/%s HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
                        "Content-Length: %zu\r\nConnection: close\r\n\r\n%s", route, strlen(body), body);
  if (length <= 0 || length >= (int)sizeof request || send(fd, request, (size_t)length, 0) != length) { close(fd); return NULL; }
  size_t capacity = 64 * 1024, used = 0;
  char* reply = malloc(capacity + 1);
  if (!reply) { close(fd); return NULL; }
  for (;;) {
    if (used == capacity) {
      if (capacity >= REPLY_MAX) { free(reply); close(fd); return NULL; }
      capacity *= 2;
      char* grown = realloc(reply, capacity + 1);
      if (!grown) { free(reply); close(fd); return NULL; }
      reply = grown;
    }
    ssize_t count = recv(fd, reply + used, capacity - used, 0);
    if (count < 0 && errno == EINTR) continue;
    if (count < 0) { free(reply); close(fd); return NULL; }
    if (count == 0) break;
    used += (size_t)count;
  }
  close(fd);
  reply[used] = 0;
  int code = 0;
  char* headers_end = strstr(reply, "\r\n\r\n");
  if (strncmp(reply, "HTTP/1.", 7) || sscanf(reply + 8, " %d", &code) != 1 || !headers_end) { free(reply); return NULL; }
  *status = code;
  memmove(reply, headers_end + 4, used - (size_t)(headers_end + 4 - reply) + 1);
  return reply;
}

// Removes the JSON escape of "/" ("\/"), so paths compare as written.
static void unescape_slashes(char* text) {
  char* out = text;
  for (char* in = text; *in; ++in) {
    if (in[0] == '\\' && in[1] == '/') continue;
    *out++ = *in;
  }
  *out = 0;
}

// The value after a JSON key at `at` (which points at its opening quote): past the key, the colon and any
// spaces around it; NULL when `at` is not a key.
static const char* value_after(const char* at, const char* key) {
  size_t length = strlen(key);
  if (at[0] != '"' || strncmp(at + 1, key, length) || at[length + 1] != '"') return NULL;
  at += length + 2;
  while (*at == ' ' || *at == '\t' || *at == '\r' || *at == '\n') ++at;
  if (*at++ != ':') return NULL;
  while (*at == ' ' || *at == '\t' || *at == '\r' || *at == '\n') ++at;
  return at;
}

// Whether the flat object between `start` and `end` has `key` set to true.
static int flag_set(const char* start, const char* end, const char* key) {
  for (const char* at = start; at < end; ++at) {
    const char* value = value_after(at, key);
    if (value && value < end && !strncmp(value, "true", 4)) return 1;
  }
  return 0;
}

// Whether ShadowMount+ has `image` mounted: 1 yes, 0 no (or it does not know the image), -1 no answer.
// Image items are flat objects with "path" and "mounted" among their fields.
static int image_mounted(const char* image) {
  int status = 0;
  char* reply = shadow_post("images", "{}", &status);
  if (!reply) return -1;
  if (status != 200 || !strchr(reply, '{')) { free(reply); return -1; }
  unescape_slashes(reply);
  size_t length = strlen(image);
  int mounted = 0;
  for (const char* at = strstr(reply, "\"path\""); at; at = strstr(at + 1, "\"path\"")) {
    const char* value = value_after(at, "path");
    if (!value || *value != '"' || strncmp(value + 1, image, length) || value[length + 1] != '"') continue;
    const char* start = at;
    while (start > reply && *start != '{') --start;
    const char* end = strchr(value, '}');
    if (!end) break;
    if (flag_set(start, end, "mounted")) mounted = 1;
  }
  free(reply);
  return mounted;
}

static void shadow_ask(const char* route, const char* body) {
  int status = 0;
  char* reply = shadow_post(route, body, &status);
  note("ShadowMount+ %s: %s", route, reply ? (status == 200 ? "accepted" : "refused") : "no answer");
  free(reply);
}

// Waits until ShadowMount+ no longer has `image` mounted; asks it to unmount the title once if it keeps
// it. 0 once released; otherwise the reason it is not.
static const char* wait_released(const char* image) {
  int state = -1;
  for (int waited = 0; waited < RELEASE_WAIT_MS; waited += POLL_MS) {
    if ((state = image_mounted(image)) == 0) return NULL;
    sleep_ms(POLL_MS);
  }
  if (state == -1) return "ShadowMount+ did not answer, so the image could not be checked";
  char body[64];
  snprintf(body, sizeof body, "{\"title_id\":\"%s\"}", g_title);
  shadow_ask("games/unmount", body);
  for (int waited = 0; waited < UNMOUNT_WAIT_MS; waited += POLL_MS) {
    if ((state = image_mounted(image)) == 0) return NULL;
    sleep_ms(POLL_MS);
  }
  return state == -1 ? "ShadowMount+ did not answer, so the image could not be checked"
                     : "ShadowMount+ keeps the image mounted (persistent image mounts?)";
}

// ---- the request ----

typedef struct {
  char version[64], target[1024], staged[1024], previous[1100];
  char installer[1024];
  long long size, installer_size;
  int relaunch, installer_mode;
} Apply;

static int connect_local(int port, int timeout_ms, int receive_ms) {
  int fd = socket(AF_INET, SOCK_STREAM, 0);
  if (fd < 0) return -1;
  struct timeval timeout = {timeout_ms / 1000, (timeout_ms % 1000) * 1000};
  setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
  struct timeval receive = {receive_ms / 1000, (receive_ms % 1000) * 1000};
  setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &receive, sizeof receive);
  struct sockaddr_in address;
  memset(&address, 0, sizeof address);
  address.sin_family = AF_INET;
  address.sin_port = htons((uint16_t)port);
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  if (connect(fd, (struct sockaddr*)&address, sizeof address) != 0) { close(fd); return -1; }
  return fd;
}

static int send_all(int fd, const void* data, size_t length) {
  const char* at = data;
  while (length) {
    ssize_t sent = send(fd, at, length, 0);
    if (sent <= 0) return -1;
    at += sent;
    length -= (size_t)sent;
  }
  return 0;
}

// Reads GET /health from SaveGuard's loopback API. Returns 1 and the version/pid when reachable.
static int health_info(char version[64], int* pid) {
  if (version) version[0] = 0;
  if (pid) *pid = -1;
  int fd = connect_local(agent_port(), 1500, 2500);
  if (fd < 0) return 0;
  const char* request = "GET /health HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
  if (send_all(fd, request, strlen(request)) != 0) { close(fd); return 0; }
  char buffer[4096];
  size_t used = 0;
  for (;;) {
    ssize_t got = recv(fd, buffer + used, sizeof buffer - 1 - used, 0);
    if (got <= 0) break;
    used += (size_t)got;
    buffer[used] = 0;
    if (strstr(buffer, "\"time\":") || used >= sizeof buffer - 1) break;
  }
  close(fd);
  buffer[used] = 0;
  if (!strstr(buffer, "\"ok\":true")) return 0;
  const char* body = strstr(buffer, "\r\n\r\n");
  body = body ? body + 4 : buffer;
  if (version) {
    const char* key = strstr(body, "\"version\"");
    const char* colon = key ? strchr(key, ':') : NULL;
    const char* quote = colon ? strchr(colon, '"') : NULL;
    if (quote) {
      const char* end = strchr(quote + 1, '"');
      if (end && (size_t)(end - quote - 1) < 64) {
        memcpy(version, quote + 1, (size_t)(end - quote - 1));
        version[end - quote - 1] = 0;
      }
    }
  }
  if (pid) {
    const char* key = strstr(body, "\"pid\"");
    const char* colon = key ? strchr(key, ':') : NULL;
    if (colon) {
      long value = strtol(colon + 1, NULL, 10);
      if (value > 0 && value <= 0x7fffffffL) *pid = (int)value;
    }
  }
  return 1;
}

// Asks an agent that supports the loopback-only restart endpoint to exit cleanly.
static int request_agent_restart(void) {
  int fd = connect_local(agent_port(), 1500, 2000);
  if (fd < 0) return 0;
  const char* request = "POST /agent/restart HTTP/1.0\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
  if (send_all(fd, request, strlen(request)) != 0) { close(fd); return 0; }
  char buffer[512];
  size_t used = 0;
  for (;;) {
    ssize_t got = recv(fd, buffer + used, sizeof buffer - 1 - used, 0);
    if (got <= 0) break;
    used += (size_t)got;
    buffer[used] = 0;
    if (used >= sizeof buffer - 1) break;
  }
  close(fd);
  buffer[used] = 0;
  int code = 0;
  return sscanf(buffer, "HTTP/%*s %d", &code) == 1 && code == 200 && strstr(buffer, "\"restarting\":true");
}

// PS5 agents before 0.10.0 omit pid from /health. They were loaded by elfldr with
// the generic process name "payload.elf". Only use this fallback when exactly one
// other payload.elf exists besides this updater; otherwise refuse to guess.
static int find_legacy_agent_pid(void) {
#ifdef UPDATER_HOST_TEST
  const char* configured = getenv("UPDATER_LEGACY_PID");
  long pid = configured && *configured ? strtol(configured, NULL, 10) : -1;
  return pid > 1 && pid <= 0x7fffffffL ? (int)pid : -1;
#else
  int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PROC, 0};
  size_t length = 0;
  if (sysctl(mib, 4, NULL, &length, NULL, 0) != 0 || length < sizeof(struct kinfo_proc)) return -1;
  size_t capacity = length + length / 4 + 1024;
  unsigned char* rows = malloc(capacity);
  if (!rows) return -1;
  if (sysctl(mib, 4, rows, &length, NULL, 0) != 0) { free(rows); return -1; }
  int self = (int)getpid(), found = -1, matches = 0;
  for (size_t at = 0; at + sizeof(int) <= length;) {
    int record_size = 0;
    memcpy(&record_size, rows + at, sizeof record_size);
    if (record_size < 448 || at + (size_t)record_size > length) break;
    int pid = 0;
    memcpy(&pid, rows + at + 72, sizeof pid);
    char name[32] = {0};
    size_t room = (size_t)record_size - 447;
    if (room > sizeof name - 1) room = sizeof name - 1;
    memcpy(name, rows + at + 447, room);
    at += (size_t)record_size;
    if (pid <= 1 || pid == self || strcmp(name, "payload.elf") != 0) continue;
    found = pid;
    matches++;
  }
  free(rows);
  return matches == 1 ? found : -1;
#endif
}

// Ensures no old agent owns the service port before the installer starts the new one.
static const char* stop_old_agent(void) {
  char version[64];
  int pid = -1;
  if (!health_info(version, &pid)) return NULL; // nothing running: the installer may start the agent
  note("stopping running agent %s (pid %d) for the installer", version, pid);
  if (request_agent_restart()) {
    for (int waited = 0; waited < 10000; waited += POLL_MS) {
      if (!health_info(NULL, NULL)) return NULL;
      sleep_ms(POLL_MS);
    }
  }
  // Agents before 0.10.0 have no restart endpoint and no pid in /health.
  if (pid <= 0) {
    pid = find_legacy_agent_pid();
    if (pid <= 0)
      return "the running legacy agent could not be uniquely identified; close SaveGuard and restart the console to finish";
    note("legacy agent has no pid in /health; found unique payload pid %d", pid);
  }
  note("agent has no restart endpoint; stopping pid %d", pid);
  if (kill(pid, SIGTERM) != 0) return "the running old agent could not be stopped";
  for (int waited = 0; waited < 5000; waited += POLL_MS) {
    if (!health_info(NULL, NULL)) return NULL;
    sleep_ms(POLL_MS);
  }
  note("old agent did not exit after SIGTERM; sending SIGKILL");
  if (kill(pid, SIGKILL) != 0) return "the running old agent could not be stopped";
  for (int waited = 0; waited < 5000; waited += POLL_MS) {
    if (!health_info(NULL, NULL)) return NULL;
    sleep_ms(POLL_MS);
  }
  return "the running old agent is still answering";
}

static int send_elf_to_loader(const char* path) {
  int file = open(path, O_RDONLY);
  if (file < 0) return -1;
  int fd = connect_local(loader_port(), 5000, 2000);
  if (fd < 0) { close(file); return -1; }
  char buffer[65536];
  int ok = 1;
  for (;;) {
    ssize_t got = read(file, buffer, sizeof buffer);
    if (got == 0) break;
    if (got < 0 || send_all(fd, buffer, (size_t)got) != 0) { ok = 0; break; }
  }
  close(file);
  shutdown(fd, SHUT_WR);
  char reply[64];
  (void)recv(fd, reply, sizeof reply, 0);
  close(fd);
  return ok ? 0 : -1;
}

static int wait_agent_version(const char* version) {
  for (int waited = 0; waited < 120000; waited += POLL_MS) {
    char current[64];
    if (health_info(current, NULL) && !strcmp(current, version)) return 1;
    sleep_ms(POLL_MS);
  }
  return 0;
}

static int value_of(const char* line, const char* key, char* out, size_t size) {
  size_t length = strlen(key);
  if (strncmp(line, key, length) || line[length] != '=') return 0;
  return snprintf(out, size, "%s", line + length + 1) < (int)size;
}

// 1 when apply.txt is there and well formed; 0 when it is gone (withdrawn); -1 when it is not usable.
static int read_apply(Apply* apply) {
  char path[1100];
  if (!control_path(path, sizeof path, "apply.txt")) return -1;
  int fd = open(path, O_RDONLY);
  if (fd < 0) return errno == ENOENT ? 0 : -1;
  memset(apply, 0, sizeof *apply);
  apply->size = -1;
  apply->installer_size = -1;
  char line[1100], number[32] = "", installer_number[32] = "", relaunch[8] = "";
  int first = read_line(fd, line, sizeof line);
  int ok = first && (!strcmp(line, "UPD1") || !strcmp(line, "UPD2"));
  apply->installer_mode = ok && !strcmp(line, "UPD2");
  while (ok && read_line(fd, line, sizeof line)) {
    value_of(line, "version", apply->version, sizeof apply->version);
    value_of(line, "target", apply->target, sizeof apply->target);
    value_of(line, "staged", apply->staged, sizeof apply->staged);
    value_of(line, "size", number, sizeof number);
    value_of(line, "installer", apply->installer, sizeof apply->installer);
    value_of(line, "installer_size", installer_number, sizeof installer_number);
    value_of(line, "relaunch", relaunch, sizeof relaunch);
  }
  close(fd);
  if (!ok) return -1;
  apply->size = *number ? atoll(number) : -1;
  apply->installer_size = *installer_number ? atoll(installer_number) : -1;
  apply->relaunch = !strcmp(relaunch, "1");
  if (apply->installer_mode) {
    // Full update: the downloaded official installer replaces GUI and agent together.
    if (!*apply->version || !valid_path(apply->installer) || !ends_with(apply->installer, ".elf") ||
        apply->installer_size <= 0 || strncmp(apply->installer, g_control, strlen(g_control)) ||
        apply->installer[strlen(g_control)] != '/') return -1;
    return 1;
  }
  snprintf(apply->previous, sizeof apply->previous, "%s.previous", apply->target);
  return *apply->version && valid_path(apply->target) && valid_path(apply->staged) && apply->size > 0 &&
         ends_with(apply->target, ".exfat") && !ends_with(apply->staged, ".exfat") ? 1 : -1;
}

static void forget_apply(void) {
  char path[1100];
  if (control_path(path, sizeof path, "apply.txt")) unlink(path);
}

// Why the staged image cannot replace the target, or NULL when it can: both there, the staged one of the
// size the app checked, and both on one filesystem (so the swap is two renames, never a copy).
static const char* unusable(const Apply* apply) {
  struct stat staged, target, folder;
  if (stat(apply->staged, &staged) != 0) return "the staged image is gone";
  if (!S_ISREG(staged.st_mode) || (long long)staged.st_size != apply->size) return "the staged image is not the size that was checked";
  if (stat(apply->target, &target) != 0 || !S_ISREG(target.st_mode)) return "the installed image is not where ShadowMount+ said";
  char parent[1024];
  snprintf(parent, sizeof parent, "%s", apply->target);
  *strrchr(parent, '/') = 0;
  if (stat(*parent ? parent : "/", &folder) != 0 || folder.st_dev != staged.st_dev) return "the staged image is on another drive";
  return NULL;
}

static int booted_as(const char* version) {
  char path[1100], text[80] = "";
  if (!control_path(path, sizeof path, "booted.txt")) return 0;
  int fd = open(path, O_RDONLY);
  if (fd < 0) return 0;
  ssize_t count = read(fd, text, sizeof text - 1);
  close(fd);
  if (count <= 0) return 0;
  text[count] = 0;
  text[strcspn(text, "\r\n")] = 0;
  return !strcmp(text, version);
}

static void relaunch_if(const Apply* apply) {
  if (!apply->relaunch) return;
  sleep_ms(SETTLE_MS);
  // SaveGuard: ShadowMount+ scans asynchronously, so a swapped image can take a few seconds to be
  // registered again. A single launch one second after the scan is refused; retry for up to ~40 s.
  for (int attempt = 0; attempt < 20; ++attempt) {
    if (title_running(g_title) || launch_title(g_title) == 0) {
      note("opened the app again");
      return;
    }
    sleep_ms(2000);
  }
  note("could not open the app again");
}

// Puts the old image back: the new one goes back to staging, so a later try needs no download.
static void roll_back(const Apply* apply, const char* why) {
  note("rolling back: %s", why);
  const char* busy = wait_released(apply->target);
  if (busy) {
    result("failed", apply->version, busy);
    return;
  }
  if (rename(apply->target, apply->staged) != 0 || rename(apply->previous, apply->target) != 0) {
    char reason[300];
    snprintf(reason, sizeof reason, "%s; putting the old image back failed: %s", why, strerror(errno));
    result("failed", apply->version, reason);
    return;
  }
  sync_parent(apply->target);
  shadow_ask("scan", "{\"force\":true}");
  result("rolledback", apply->version, why);
  relaunch_if(apply);
}

static int update(void) {
  note("armed for %s", g_title);
  show_console_notice(UPDATE_START_TOAST);
  // 0. The app closes.
  while (title_running(g_title)) {
    char path[1100];
    if (control_path(path, sizeof path, "apply.txt") && !exists(path)) {
      note("the update was withdrawn while the app ran");
      return 0;
    }
    sleep_ms(POLL_MS);
  }
  sleep_ms(SETTLE_MS);
  Apply apply;
  int request = read_apply(&apply);
  if (request == 0) {
    note("the app closed and there is nothing to apply");
    return 0;
  }
  forget_apply();
  if (request < 0) {
    result("refused", "", "apply.txt is not a request this updater understands");
    return 1;
  }
  if (apply.installer_mode) {
    struct stat installer;
    const char* problem = NULL;
    if (stat(apply.installer, &installer) != 0 || !S_ISREG(installer.st_mode) ||
        (long long)installer.st_size != apply.installer_size)
      problem = "the staged installer is missing or has the wrong size";
    note("full update %s with installer %s", apply.version, apply.installer);
    if (!problem) problem = stop_old_agent();
    if (!problem && send_elf_to_loader(apply.installer) != 0)
      problem = "the installer could not be sent to the ELF loader";
    if (!problem) {
      unlink(apply.installer);
      if (!wait_agent_version(apply.version))
        problem = "the installer did not start the expected agent version";
    }
    if (problem) {
      result("failed", apply.version, problem);
      relaunch_if(&apply);
      return 1;
    }
    // The new agent is running. Tell the player before waiting to reopen the GUI.
    show_console_notice(UPDATE_REOPEN_TOAST);
    result("applied", apply.version, "");
    note("update finished; waiting 20 seconds before reopening the app");
    sleep_ms(20000);
    relaunch_if(&apply);
    return 0;
  }
  note("applying %s: %s -> %s", apply.version, apply.staged, apply.target);
  const char* problem = unusable(&apply);
  // 1. ShadowMount+ releases the image.
  if (!problem) problem = wait_released(apply.target);
  if (problem) {
    result("refused", apply.version, problem);
    relaunch_if(&apply);
    return 1;
  }
  // 2. The swap.
  unlink(apply.previous);
  if (rename(apply.target, apply.previous) != 0) {
    char reason[200];
    snprintf(reason, sizeof reason, "the installed image could not be renamed: %s", strerror(errno));
    result("refused", apply.version, reason);
    relaunch_if(&apply);
    return 1;
  }
  if (rename(apply.staged, apply.target) != 0) {
    char reason[200];
    snprintf(reason, sizeof reason, "the new image could not be put in place: %s", strerror(errno));
    rename(apply.previous, apply.target);
    sync_parent(apply.target);
    result("refused", apply.version, reason);
    relaunch_if(&apply);
    return 1;
  }
  sync_parent(apply.target);
  note("swapped in %s", apply.version);
  shadow_ask("scan", "{\"force\":true}");
  char booted[1100];
  if (control_path(booted, sizeof booted, "booted.txt")) unlink(booted);
  result("swapped", apply.version, "");
  // 3. The new build reports that it started.
  relaunch_if(&apply);
  int waited = 0;
  while (!title_running(g_title)) {
    if (apply.relaunch && waited >= OPEN_WAIT_MS) {
      roll_back(&apply, "the new version did not open");
      return 1;
    }
    sleep_ms(POLL_MS);
    waited += POLL_MS;
  }
  for (waited = 0; waited < BOOT_WAIT_MS; waited += POLL_MS) {
    if (booted_as(apply.version)) {
      unlink(apply.previous);
      result("applied", apply.version, "");
      return 0;
    }
    if (!title_running(g_title)) {
      roll_back(&apply, "the new version closed before it finished starting");
      return 1;
    }
    sleep_ms(POLL_MS);
  }
  // Still open, never said so: the old image stays as <target>.previous for a manual return.
  result("applied", apply.version, "the new version did not confirm that it started");
  return 0;
}

int main(void) {
  // The app's end of the connection goes away with it.
  signal(SIGPIPE, SIG_IGN);
  char magic[8];
  if (!read_line(STDIN_FILENO, magic, sizeof magic) || (strcmp(magic, "UPD1") && strcmp(magic, "UPD2")) ||
      !read_line(STDIN_FILENO, g_title, sizeof g_title) || !valid_title(g_title) ||
      !read_line(STDIN_FILENO, g_control, sizeof g_control) || !valid_path(g_control))
    return 1;
#ifdef UPDATER_HOST_TEST
  g_control_for_test = g_control;
#endif
  // One updater waits at a time: the first to listen on the lock port.
  int lock = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in address;
  memset(&address, 0, sizeof address);
  address.sin_family = AF_INET;
  address.sin_port = htons((uint16_t)lock_port());
  address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
  if (lock < 0 || bind(lock, (struct sockaddr*)&address, sizeof address) != 0 || listen(lock, 1) != 0) {
    say("armed\n");
    return 0;
  }
  say("ready\n");
  return update();
}
