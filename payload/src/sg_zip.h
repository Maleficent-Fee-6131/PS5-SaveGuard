/* Minimal ZIP (deflate/store) writer + reader for SaveGuard Agent (MIT). */
#ifndef SG_ZIP_H
#define SG_ZIP_H

#include <stddef.h>
#include <sys/types.h>

/* Create dest_zip from src_dir. Entry names are root_name + "/" + relative path.
 * Uses deflate (method 8) and streams files (data descriptors).  Classic ZIP only
 * (no ZIP64): archives/entries must stay below 4 GiB.
 * Returns 0 on success, -1 on failure with errno set (ENOSPC, EFBIG, EIO, ...). */
int sg_zip_create(const char *src_dir, const char *root_name, const char *dest_zip,
                  const char *comment, long long *out_entries, long long *out_bytes,
                  long long *out_uncompressed);

/* Extract zip_path into dest_dir (which must exist or be creatable). Entry names are
 * validated (relative, no "..", no absolute paths, no duplicate ".." tricks).
 * Supports stored and deflate entries, classic ZIP only.
 * comment_out receives the archive comment (may be empty).
 * Returns 0 on success, -1 on failure (errno set; EINVAL for malformed/unsupported zip). */
int sg_zip_extract(const char *zip_path, const char *dest_dir,
                   char *comment_out, size_t comment_cap,
                   long long *out_files, long long *out_bytes);

/* Read and decompress every entry, verifying sizes and CRC32 without writing files.
 * Returns 0 when the archive is intact, -1 otherwise (errno EINVAL/EIO/EFBIG/ENOMEM). */
int sg_zip_test(const char *zip_path);

#endif
