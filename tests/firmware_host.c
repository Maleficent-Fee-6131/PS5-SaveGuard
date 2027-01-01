/* Host-only test: no SDK required, no console operations. */
#include <assert.h>
#include <string.h>
#include "../payload/src/sg_firmware.h"

int main(void) {
    char text[6];
    const unsigned versions[] = {0x1360,0x1400,0x1410,0x1420,0x1422,0x1423,0x1440};
    const char *names[] = {"13.60","14.00","14.10","14.20","14.22","14.23","14.40"};
    for (unsigned i = 0; i < sizeof versions / sizeof *versions; ++i) {
        assert(!strcmp(sg_firmware_label((versions[i] << 16) | 0x1234, text), "should work but untested"));
        assert(!strcmp(text, names[i]));
    }
    assert(!strcmp(sg_firmware_label(0x14420000, text), "tested"));
    assert(!strcmp(text, "14.42"));
    assert(!strcmp(sg_firmware_label(0x13590000, text), "unverified"));
    assert(!strcmp(sg_firmware_label(0x14430000, text), "unverified"));
    assert(!strcmp(sg_firmware_label(0x14010000, text), "unverified"));
    assert(!strcmp(sg_firmware_label(0xffffffff, text), "unknown") && !text[0]);
    assert(!strcmp(sg_firmware_label(0, text), "unknown") && !text[0]);
    return 0;
}
