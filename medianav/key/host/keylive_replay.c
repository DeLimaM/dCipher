/*
 * The whole path of the live values on the laptop: frames through the recorder's sender (buslink), the key's queue
 * and receiver and its decoding into records (keylive). For medianav/tests/test_medianav_keylive.py, which decodes the
 * frames the key received with the NAS decoder and compares. Usage: keylive_replay <table file> < commands.
 * Commands, one per line, times in ms of the board's uptime:
 *   f <ms> <CAN id hex> <data hex>   a frame from the bus
 *   t <ms>                           the WiCAN's tick, then the key's record: "r <line>" for each line before END
 *   x                                the key's queue is full for the next packet
 * After each command: "d <first> <count>" for each packet of frames the key decoded, then ".".
 * Exit status 2 when the table is refused.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "buslink.h"
#include "keylive.h"

static live_table_t table;
static live_state_t state;
static bl_tx_t tx;
static bl_rx_t rx;
static keylive_t live;
static unsigned drop;

/* The packet the recorder hands over now, received by the key at once. */
static void deliver(uint32_t ms)
{
    static uint8_t buf[BL_PACKET_MAX];
    size_t n = bl_tx_take(&tx, buf);
    if (n == 0)
        return;
    if (drop > 0) {
        drop--;
        return;
    }
    bl_header_t h;
    if (bl_rx_packet(&rx, buf, n, ms, &h)) {
        keylive_packet(&live, &h);
        printf("d %lu %u\n", (unsigned long)h.first, h.count);
    }
}

static void record(uint32_t ms)
{
    static uint8_t out[RECORD_SIZE + 1];
    static const keylive_board board = {
        .cpu_known = {true, true}, .cpu_percent = {41, 63}, .ram_min = 90112, .firmware = "replay"};
    if (keylive_record(&live, ms, &board, out) == 0)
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
    bl_tx_init(&tx, 0);
    bl_rx_init(&rx);
    keylive_init(&live, &table, &state, 0);
    char line[128];
    while (fgets(line, sizeof line, stdin)) {
        unsigned long ms = 0;
        unsigned id = 0;
        char hex[17] = "";
        if (sscanf(line, "f %lu %x %16s", &ms, &id, hex) >= 2) {
            bl_frame_t fr = {.id = (uint16_t)id, .dlc = (uint8_t)(strlen(hex) / 2)};
            for (unsigned i = 0; i < fr.dlc; i++)
                sscanf(hex + 2 * i, "%2hhx", &fr.data[i]);
            bl_tx_frame(&tx, &fr, (uint32_t)ms);
            deliver((uint32_t)ms);
        } else if (sscanf(line, "t %lu", &ms) == 1) {
            bl_tx_tick(&tx, (uint32_t)ms);
            deliver((uint32_t)ms);
            record((uint32_t)ms);
        } else if (line[0] == 'x') {
            drop++;
        }
        printf(".\n");
        fflush(stdout);
    }
    return 0;
}
