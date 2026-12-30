/*
 * Replays frames through the live decoding core, for tests/domain/test_livetable.py, which feeds the same frames to the
 * NAS decoder. Usage: livecore_replay <table file> < commands. Commands, one per line:
 *   f <ts as a hex float> <CAN id hex> <data hex>   one frame: prints "<name> <value as a hex float>" per signal
 *                                                   decoded, in order, then "."
 *   p <seq>                                         the packet for seq, then "."
 * Exit status 2 when the table is refused.
 */
#include "livecore.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static live_table_t table;
static live_state_t state;

int main(int argc, char **argv)
{
    if (argc != 2) {
        return 2;
    }
    FILE *f = fopen(argv[1], "rb");
    if (f == NULL) {
        return 2;
    }
    static char text[65536];
    size_t len = fread(text, 1, sizeof text, f);
    fclose(f);
    unsigned bad;
    if (!live_table_parse(text, len, &table, &bad)) {
        fprintf(stderr, "table refused at line %u\n", bad);
        return 2;
    }
    live_reset(&state, &table);
    char line[256];
    while (fgets(line, sizeof line, stdin) != NULL) {
        if (line[0] == 'f') {
            char *p;
            double ts = strtod(line + 2, &p);
            uint32_t id = (uint32_t)strtoul(p, &p, 16);
            while (*p == ' ') {
                p++;
            }
            uint8_t data[8];
            uint8_t dlc = 0;
            while (dlc < 8 && p[0] != '\n' && p[0] != '\0' && p[1] != '\0') {
                char hex[3] = {p[0], p[1], '\0'};
                data[dlc++] = (uint8_t)strtoul(hex, NULL, 16);
                p += 2;
            }
            live_frame(&state, ts, id, data, dlc);
            for (unsigned i = 0; i < state.nupdated; i++) {
                printf("%s %a\n", table.sig[state.updated[i]].name, state.value[state.updated[i]]);
            }
        } else if (line[0] == 'p') {
            static char packet[LIVE_PACKET_MAX];
            if (live_packet(&state, (uint32_t)strtoul(line + 2, NULL, 10), NULL, packet, sizeof packet) == 0) {
                printf("too long\n");
            } else {
                fputs(packet, stdout);
            }
        }
        printf(".\n");
    }
    return 0;
}
