#ifndef SG_FIRMWARE_H
#define SG_FIRMWARE_H

#include <stdint.h>
#include <stdio.h>

/* The SDK reports packed decimal major/minor in the upper two bytes.
 * The low bytes distinguish builds of the same public release. */
static inline const char *sg_firmware_label(uint32_t version, char text[6]) {
    unsigned release = version >> 16;
    text[0] = '\0';
    if (!release) return "unknown";
    for (unsigned shift = 0; shift < 16; shift += 4)
        if (((release >> shift) & 15) > 9) return "unknown";
    snprintf(text, 6, "%x.%02x", release >> 8, release & 255);
    switch (release) {
        case 0x1442: return "tested";
        case 0x1360: case 0x1400: case 0x1410: case 0x1420:
        case 0x1422: case 0x1423: case 0x1440:
            return "should work but untested";
        default: return "unverified";
    }
}
#endif
