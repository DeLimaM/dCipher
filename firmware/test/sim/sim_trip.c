/*
 * A trip through the recorder of firmware/main, unchanged: the replayed bus enters the TWAI driver, the recorder and
 * the archive task write the microSD, then the board goes to sleep as sleep_mode.c asks (auto_mode_park). The
 * sectors are read back through the network side of the archive (archive_read_chunk, archive_mark_sent), as the
 * upload does, and each chunk is written to a file for the NAS code: <card>-<first sector>.bin.
 *
 * Usage: sim_trip --replay FILE --out DIR [--sd FILE] [--sd-mb N] [--flash FILE] [--time-ms UNIX_MS]
 * Without --sd there is no card: the internal flash takes it (with --flash), or nothing records. --time-ms: the time
 * the network task would have received from the NAS, known from boot. Prints one line of key=value counters.
 */
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "archive.h"
#include "auto_mode.h"
#include "auto_mode_internal.h"
#include "can_node.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sim_hw.h"
#include "sim_kernel.h"

#define STATUS_SIZE 1024

typedef struct {
    const char *replay, *out, *sd, *flash;
    uint32_t sd_mb;
    uint64_t time_ms;
} args_t;

static args_t parse_args(int argc, char **argv)
{
    args_t a = {.sd_mb = 64};
    for (int i = 1; i + 1 < argc; i += 2) {
        const char *k = argv[i], *v = argv[i + 1];
        if (strcmp(k, "--replay") == 0) {
            a.replay = v;
        } else if (strcmp(k, "--out") == 0) {
            a.out = v;
        } else if (strcmp(k, "--sd") == 0) {
            a.sd = v;
        } else if (strcmp(k, "--sd-mb") == 0) {
            a.sd_mb = (uint32_t)strtoul(v, NULL, 10);
        } else if (strcmp(k, "--flash") == 0) {
            a.flash = v;
        } else if (strcmp(k, "--time-ms") == 0) {
            a.time_ms = strtoull(v, NULL, 10);
        } else {
            sim_fail("unknown option %s", k);
        }
    }
    if (a.replay == NULL || a.out == NULL) {
        sim_fail("usage: sim_trip --replay FILE --out DIR [--sd FILE] [--sd-mb N] [--flash FILE] [--time-ms MS]");
    }
    return a;
}

/* What the upload does, without HTTP: every unsent sector, chunk by chunk, then confirmed. */
static uint32_t drain(const char *out, uint32_t *chunks)
{
    static uint8_t buf[ARCHIVE_CHUNK_SECTORS * TA_SECTOR_SIZE];
    uint32_t total = 0, card, first, n;
    while ((n = archive_read_chunk(buf, ARCHIVE_CHUNK_SECTORS, &card, &first)) > 0) {
        char path[4096];
        snprintf(path, sizeof(path), "%s/%08" PRIx32 "-%010" PRIu32 ".bin", out, card, first);
        FILE *fp = fopen(path, "wb");
        if (fp == NULL || fwrite(buf, TA_SECTOR_SIZE, n, fp) != n || fclose(fp) != 0) {
            sim_fail("cannot write %s", path);
        }
        if (!archive_mark_sent(card, first + n)) {
            sim_fail("archive_mark_sent refused %" PRIu32, first + n);
        }
        total += n;
        (*chunks)++;
    }
    return total;
}

int main(int argc, char **argv)
{
    args_t a = parse_args(argc, argv);
    sim_kernel_init();
    if (a.sd != NULL) {
        sim_sd_insert(a.sd, a.sd_mb);
    }
    if (a.flash != NULL) {
        sim_flash_attach(a.flash);
    }
    sim_bus_load(a.replay);
    if (a.time_ms != 0) {
        am_time_offset_ms = a.time_ms;
        atomic_store(&am_time_known, true);
    }

    /* app_main, standalone mode: what main.c does before handing over to the recorder. */
    can_init();
    auto_config_t cfg = {0}; /* poll off: listen-only */
    auto_mode_start(&cfg);

    while (!sim_bus_done() || am_capturing) {
        vTaskDelay(pdMS_TO_TICKS(1000));
    }
    auto_mode_park();

    uint32_t chunks = 0;
    uint32_t sectors = drain(a.out, &chunks);
    if (archive_unsent() != 0) {
        sim_fail("%" PRIu32 " sectors still unsent after the drain", archive_unsent());
    }
    static char status[STATUS_SIZE];
    archive_status_json(status, sizeof(status));
    sim_bus_stats_t bus = sim_bus_stats();
    sim_fakes_stats_t fakes = sim_fakes_stats();
    printf("frames_in=%zu delivered=%zu missed=%zu recorded=%" PRIu32 " captures=%" PRIu32 " rx_dropped=%" PRIu32
           " archive_lost=%" PRIu32 " key_frames=%" PRIu32 " sectors=%" PRIu32 " chunks=%" PRIu32
           " sim_s=%.3f switches=%" PRIu64 " transceiver=%d wifi_stops=%" PRIu32 " last_error=\"%s\"\n",
           bus.frames, bus.delivered, bus.missed, am_stats.frames, am_stats.captures, am_stats.rx_dropped,
           am_stats.archive_lost, fakes.key_frames, sectors, chunks, (double)sim_now_us() / 1e6, sim_switches(),
           fakes.transceiver, sim_wifi_stops(), am_stats.last_error);
    printf("status=%s\n", status + 1);
    fflush(stdout);
    exit(0); /* the firmware's tasks stay suspended: nothing to join */
}
