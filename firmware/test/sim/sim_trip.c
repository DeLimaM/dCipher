/*
 * A trip through the recorder of firmware/main, unchanged: the replayed bus enters the TWAI driver, the recorder and
 * the archive task write the microSD, and the board goes to sleep when the sleep core decides it (tripsleep.h, fed as
 * sleep_mode.c feeds it: bus activity every 3 s, the network task's hold).
 *
 * With --nas, the board is provisioned (tools/provision.py) and its network task, unchanged, uploads the archive to
 * the NAS code listening at that URL, over the simulated Wi-Fi and tunnel (sim_net.c). Without it, nothing is
 * provisioned: after sleep, the sectors are read back through the network side of the archive (archive_read_chunk,
 * archive_mark_sent), as the upload does, and each chunk is written to a file for the NAS code:
 * <card>-<first sector>.bin.
 *
 * Usage: sim_trip --replay FILE [--out DIR] [--sd FILE] [--sd-mb N] [--flash FILE] [--time-ms UNIX_MS]
 *                 [--nas URL --token TOKEN [--net SSID:PASS]... [--wifi SSID:PASS:RSSI:FROM_S:TO_S]...
 *                  [--nas-down FROM_S:TO_S]... [--cut NTH:BYTES] [--rate BYTES_PER_S] [--clock FILE]]
 * Without --sd there is no card: the internal flash takes it (with --flash), or nothing records. --time-ms: the time
 * the network task would have received from the NAS, known from boot (runs without --nas). --net: a network
 * provisioned on the board; --wifi: a network around it, visible from FROM_S to TO_S seconds of uptime (TO_S "-": until
 * the end). --clock: a file where the board's uptime is written before each request, for the NAS's clock to follow
 * (sim_nas_clock). Prints one line of key=value counters, then the archive's part of the board status.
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
#include "nvs.h"
#include "sim_hw.h"
#include "sim_kernel.h"
#include "tripsleep.h"

#define STATUS_SIZE 1024
#define MAX_REPEAT 8
#define PARKED_MV 12600u                 /* battery of a parked car */
#define RUN_MAX_MS (6ull * 3600u * 1000u) /* a run that never sleeps is a fault */

typedef struct {
    const char *replay, *out, *sd, *flash, *nas, *token, *clock;
    uint32_t sd_mb;
    uint64_t time_ms;
    const char *net[MAX_REPEAT], *wifi[MAX_REPEAT], *down[MAX_REPEAT];
    size_t nnet, nwifi, ndown;
    const char *cut;
    uint32_t rate;
} args_t;

static void repeat(const char **list, size_t *n, const char *v)
{
    if (*n == MAX_REPEAT) {
        sim_fail("option repeated too often: %s", v);
    }
    list[(*n)++] = v;
}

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
        } else if (strcmp(k, "--nas") == 0) {
            a.nas = v;
        } else if (strcmp(k, "--token") == 0) {
            a.token = v;
        } else if (strcmp(k, "--net") == 0) {
            repeat(a.net, &a.nnet, v);
        } else if (strcmp(k, "--wifi") == 0) {
            repeat(a.wifi, &a.nwifi, v);
        } else if (strcmp(k, "--nas-down") == 0) {
            repeat(a.down, &a.ndown, v);
        } else if (strcmp(k, "--cut") == 0) {
            a.cut = v;
        } else if (strcmp(k, "--clock") == 0) {
            a.clock = v;
        } else if (strcmp(k, "--rate") == 0) {
            a.rate = (uint32_t)strtoul(v, NULL, 10);
        } else {
            sim_fail("unknown option %s", k);
        }
    }
    if (a.replay == NULL || (a.nas == NULL && a.out == NULL) || (a.nas != NULL && a.token == NULL)) {
        sim_fail("usage: sim_trip --replay FILE [--out DIR] [--nas URL --token TOKEN ...] (see sim_trip.c)");
    }
    return a;
}

/* "SSID:PASS" into its two fields. */
static void split_net(const char *v, char *ssid, size_t ssid_size, char *pass, size_t pass_size)
{
    const char *colon = strchr(v, ':');
    if (colon == NULL || (size_t)(colon - v) >= ssid_size || strlen(colon + 1) >= pass_size) {
        sim_fail("network %s: SSID:PASS expected", v);
    }
    snprintf(ssid, ssid_size, "%.*s", (int)(colon - v), v);
    snprintf(pass, pass_size, "%s", colon + 1);
}

static uint64_t seconds_ms(const char *v)
{
    return strcmp(v, "-") == 0 ? UINT64_MAX : (uint64_t)(strtod(v, NULL) * 1000.0);
}

/* What tools/provision.py writes to the "voiture" namespace, and the world around the board. */
static void provision(const args_t *a)
{
    nvs_handle_t h;
    if (nvs_open("voiture", NVS_READWRITE, &h) != ESP_OK) {
        sim_fail("NVS not writable");
    }
    for (size_t i = 0; i < a->nnet; i++) {
        char ssid[33], pass[65], ssid_key[8] = "ssid", pass_key[8] = "pass";
        split_net(a->net[i], ssid, sizeof(ssid), pass, sizeof(pass));
        if (i > 0) {
            snprintf(ssid_key, sizeof(ssid_key), "ssid%u", (unsigned)i);
            snprintf(pass_key, sizeof(pass_key), "pass%u", (unsigned)i);
        }
        nvs_set_str(h, ssid_key, ssid);
        nvs_set_str(h, pass_key, pass);
    }
    nvs_set_str(h, "token", a->token);
    nvs_set_str(h, "ts_key", "tskey-auth-sim");
    nvs_set_str(h, "ts_url", a->nas);
    nvs_commit(h);
    nvs_close(h);
    for (size_t i = 0; i < a->nwifi; i++) {
        char ssid[33], pass[65], from[24], to[24];
        int rssi;
        if (sscanf(a->wifi[i], "%32[^:]:%64[^:]:%d:%23[^:]:%23s", ssid, pass, &rssi, from, to) != 5) {
            sim_fail("--wifi %s: SSID:PASS:RSSI:FROM_S:TO_S expected", a->wifi[i]);
        }
        sim_wifi_add(ssid, pass, (int8_t)rssi, seconds_ms(from), seconds_ms(to));
    }
    for (size_t i = 0; i < a->ndown; i++) {
        char from[24], to[24];
        if (sscanf(a->down[i], "%23[^:]:%23s", from, to) != 2) {
            sim_fail("--nas-down %s: FROM_S:TO_S expected", a->down[i]);
        }
        sim_nas_down(seconds_ms(from), seconds_ms(to));
    }
    unsigned nth, bytes;
    if (a->cut != NULL) {
        if (sscanf(a->cut, "%u:%u", &nth, &bytes) != 2) {
            sim_fail("--cut %s: NTH:BYTES expected", a->cut);
        }
        sim_http_cut(nth, bytes);
    }
    if (a->rate != 0) {
        sim_link_rate(a->rate);
    }
    if (a->clock != NULL) {
        sim_nas_clock(a->clock);
    }
}

/* sleep_mode.c's awake loop: until the sleep core decides to sleep. */
static void wait_for_sleep(void)
{
    ts_t ts;
    ts_init(&ts);
    uint32_t rx_seen = 0;
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(TS_READ_PERIOD_MS));
        uint32_t rx = can_rx_count();
        bool bus = rx != rx_seen;
        rx_seen = rx;
        ts_hold(&ts, sim_fakes_stats().sleep_hold);
        uint64_t t = sim_now_us() / 1000u;
        if (ts_step(&ts, PARKED_MV, bus, false, t) == TS_ENTER_SLEEP) {
            return;
        }
        if (t > RUN_MAX_MS) {
            sim_fail("still awake after %llu ms", (unsigned long long)RUN_MAX_MS);
        }
    }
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
    if (a.nas != NULL) {
        provision(&a);
    }

    /* app_main, standalone mode: what main.c does before handing over to the recorder. */
    can_init();
    auto_config_t cfg;
    auto_config_load(&cfg);
    auto_mode_start(&cfg);
    wait_for_sleep();
    uint64_t asleep_ms = sim_now_us() / 1000u;
    auto_mode_park();

    uint32_t chunks = 0, sectors = 0;
    if (a.nas == NULL) {
        sectors = drain(a.out, &chunks);
        if (archive_unsent() != 0) {
            sim_fail("%" PRIu32 " sectors still unsent after the drain", archive_unsent());
        }
    }
    static char status[STATUS_SIZE];
    archive_status_json(status, sizeof(status));
    sim_bus_stats_t bus = sim_bus_stats();
    sim_fakes_stats_t fakes = sim_fakes_stats();
    sim_net_stats_t net = sim_net_stats();
    printf("frames_in=%zu delivered=%zu missed=%zu recorded=%" PRIu32 " captures=%" PRIu32 " rx_dropped=%" PRIu32
           " archive_lost=%" PRIu32 " key_frames=%" PRIu32 " sectors=%" PRIu32 " chunks=%" PRIu32 " unsent=%" PRIu32
           " uploads_ok=%" PRIu32 " uploads_failed=%" PRIu32 " time_known=%d time_offset_ms=%" PRIu64
           " asleep_s=%.3f sim_s=%.3f switches=%" PRIu64 " transceiver=%d wifi_stops=%" PRIu32 " ota_confirms=%" PRIu32
           " scans=%" PRIu32 " joins=%" PRIu32 " join_failures=%" PRIu32 " drops=%" PRIu32 " tunnels=%" PRIu32
           " requests=%" PRIu32 " refused=%" PRIu32 " cut=%" PRIu32 " health=%" PRIu32 " archive=%" PRIu32
           " poll=%" PRIu32 " config=%" PRIu32 " device=%" PRIu32 " other=%" PRIu32 " archive_bytes=%" PRIu32
           " last_error=\"%s\"\n",
           bus.frames, bus.delivered, bus.missed, am_stats.frames, am_stats.captures, am_stats.rx_dropped,
           am_stats.archive_lost, fakes.key_frames, sectors, chunks, archive_unsent(), am_stats.archive_ok,
           am_stats.archive_fail, atomic_load(&am_time_known), am_time_offset_ms, (double)asleep_ms / 1e3,
           (double)sim_now_us() / 1e6, sim_switches(), fakes.transceiver, sim_wifi_stops(), fakes.ota_confirms,
           net.scans, net.joins, net.join_failures, net.drops, net.tunnels, net.requests, net.refused, net.cut,
           net.health, net.archive, net.poll, net.config, net.device, net.other, net.archive_bytes,
           am_stats.last_error);
    printf("status=%s\n", status + 1);
    fflush(stdout);
    exit(0); /* the firmware's tasks stay suspended: nothing to join */
}
