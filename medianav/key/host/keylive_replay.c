/*
 * The whole path of the live values on the laptop: frames through the WiCAN's sender (buslink), the radio, the key's
 * receiver and its decoding into records (keylive). For medianav/tests/test_medianav_keylive.py, which decodes the
 * frames the key received with the NAS decoder and compares. Usage: keylive_replay <table file> < commands.
 * Commands, one per line, times in ms of the WiCAN's uptime (the key's clock runs with it):
 *   f <ms> <CAN id hex> <data hex>   a frame from the bus
 *   t <ms>                           the WiCAN's tick, then the key's record: "r <line>" for each line before END
 *   x                                the radio loses the next packet
 *   b <boot> <ms>                    the WiCAN starts again
 * After each command: "d <boot> <first> <count>" for each packet of frames the key decoded, then ".".
 * Exit status 2 when the table is refused.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "buslink.h"
#include "keylive.h"

#define CHANNEL 11

static live_table_t table;
static live_state_t state;
static bl_tx_t tx;
static bl_rx_t rx;
static keylive_t live;
static unsigned drop;

/* What the WiCAN sends now, received by the key at once. */
static void radio(uint32_t ms)
{
    static uint8_t buf[BL_PACKET_MAX];
    size_t n;
    while ((n = bl_tx_take(&tx, ms, CHANNEL, buf)) > 0) {
        bl_tx_result(&tx, true, ms);
        if (drop > 0) {
            drop--;
            continue;
        }
        bl_header_t h;
        if (bl_rx_packet(&rx, buf, n, ms, false, &h)) {
            keylive_packet(&live, &h, ms);
            if (h.count > 0)
                printf("d %lu %lu %u\n", (unsigned long)h.boot, (unsigned long)h.first, h.count);
        }
    }
}

static void record(uint32_t ms)
{
    static uint8_t out[RECORD_SIZE + 1];
    if (keylive_record(&live, ms, rx.lost_packets, out) == 0)
        return;
    out[RECORD_SIZE] = 0;
    for (char *line = (char *)out; strncmp(line, "END ", 4) != 0;) {
        char *end = strchr(line, '\n');
        printf("r %.*s\n", (int)(end - line), line);
        line = end + 1;
    }
}

int main(int argc, char **argv)
{
    if (argc != 2)
        return 2;
    FILE *f = fopen(argv[1], "rb");
    if (f == NULL)
        return 2;
    static char text[65536];
    size_t len = fread(text, 1, sizeof text, f);
    fclose(f);
    if (!live_table_parse(text, len, &table, NULL))
        return 2;
    bl_tx_init(&tx, 1, 0);
    bl_rx_init(&rx);
    keylive_init(&live, &table, &state, 0);
    char line[128];
    while (fgets(line, sizeof line, stdin)) {
        unsigned long ms = 0, boot = 0;
        unsigned id = 0;
        char hex[17] = "";
        if (sscanf(line, "f %lu %x %16s", &ms, &id, hex) >= 2) {
            bl_frame_t fr = {.id = (uint16_t)id, .dlc = (uint8_t)(strlen(hex) / 2)};
            for (unsigned i = 0; i < fr.dlc; i++)
                sscanf(hex + 2 * i, "%2hhx", &fr.data[i]);
            bl_tx_frame(&tx, &fr, (uint32_t)ms);
            radio((uint32_t)ms);
        } else if (sscanf(line, "t %lu", &ms) == 1) {
            bl_tx_tick(&tx, (uint32_t)ms);
            radio((uint32_t)ms);
            record((uint32_t)ms);
        } else if (line[0] == 'x') {
            drop++;
        } else if (sscanf(line, "b %lu %lu", &boot, &ms) == 2) {
            bl_tx_init(&tx, (uint32_t)boot, (uint32_t)ms);
        }
        printf(".\n");
        fflush(stdout);
    }
    return 0;
}
