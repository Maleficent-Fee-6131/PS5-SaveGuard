/* Local PS5 profile display names for SaveGuard (MIT). */
#ifndef SG_PROFILES_H
#define SG_PROFILES_H

#include <stddef.h>
#include <stdint.h>

/* Look up the local profile name for a PS5 user ID (the 32-bit value in
 * /user/home/<uid>). Reads the display name from the profile cache's
 * online.json "firstName", which is what the PS5 home screen shows, and
 * falls back to sceUserServiceGetUserName. Returns 1 when a non-empty name
 * was found, 0 otherwise (out is set to "" on failure). */
int sg_profile_name(uint32_t uid, char *out, size_t cap);

/* Same for a SaveGuard key "user_xxxxxxxx". Returns 1 on success. */
int sg_profile_name_for_key(const char *user_key, char *out, size_t cap);

#endif
