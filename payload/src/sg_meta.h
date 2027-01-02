/* Backup metadata (meta.json) for SaveGuard Agent (MIT). */
#ifndef SG_META_H
#define SG_META_H

#include "sg_common.h"
#include "sg_json.h"

typedef struct {
    int schema_version;
    char backup_id[32];
    char title_id[32];
    char save_title_id[32];
    char game_name[256];
    char platform[8];
    char user_id[24];
    char game_version[64];
    char created_at[32];
    int session_minutes;
    long long size_bytes;
    char destination[16];
    char backup_type[16];
    int protected_;
    int compressed;
    char integrity_status[16];
    char checksum[80];
    char icon[32];
    long long size_uncompressed_bytes;
    long long archive_entries;
    char source_fingerprint[80];
    char trigger[24];
    char note[SG_NOTE_BUF];
    char last_verified_at[32];
    char restored_at[32];
    int restored_count;
    char created_by[64];
    int has_mirror;
    char mirror_destination[16];
    char mirror_mount[64];
    char mirror_path[512];
    char mirror_metadata_path[512];
    char mirror_crc32[16];
    int mirror_verified;
    char mirror_fallback_from[16];
    int extra_mirror_count;
    struct {
        char destination[16];
        char mount[64];
        char path[512];
        char metadata_path[512];
        char crc32[16];
        int verified;
        char fallback_from[16];
    } extra_mirrors[4];
    int mirror_error_count;
    char mirror_error_destination[4][16];
    char mirror_error_code[4][16];
} sg_meta;

void sg_meta_json(sbuf *out, const sg_meta *m);
int sg_meta_from_json(const jval *obj, sg_meta *m);

#endif
