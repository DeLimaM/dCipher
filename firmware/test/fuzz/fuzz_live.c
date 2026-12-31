/* A decoding table damaged in every way, then frames through what was accepted of it. */
#include <stdlib.h>
#include <string.h>

#include "livecore.h"

enum { FRAME = 11 }; /* delay, identifier on two bytes, eight bytes of data */

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    static live_table_t table;
    static live_state_t state;
    char value[LIVE_VALUE_CHARS + 1], packet[LIVE_PACKET_MAX];
    unsigned line;
    const uint8_t *end = size ? memchr(data, 0, size) : NULL; /* the table, a zero, the frames */
    size_t len = end ? (size_t)(end - data) : size;
    char *text = malloc(len + 1);
    memcpy(text, data, len);
    bool accepted = live_table_parse(text, len, &table, &line);
    free(text);
    if (!accepted) {
        return 0;
    }
    live_reset(&state, &table);
    double ts = 1.0;
    for (const uint8_t *frame = data + len + 1; frame + FRAME <= data + size; frame += FRAME) {
        ts += frame[0] / 50.0;
        live_frame(&state, ts, (uint32_t)(frame[1] << 8 | frame[2]) & 0x7ff, frame + 3, frame[0] % 9);
    }
    for (unsigned output = 0; output < table.noutputs; output++) {
        live_format(&state, output, value);
    }
    live_packet(&state, 7, NULL, packet, sizeof packet);
    return 0;
}
