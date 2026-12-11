/*
 * One boot of the board, through firmware/main unchanged: what app_main does in standalone mode (reset cause, OTA
 * state, CAN, settings, the recorder, sleep), then the replayed bus enters the TWAI driver, the recorder and the
 * archive task write the microSD, and sleep_mode.c puts the board to sleep when its core decides it. The boot ends
 * when the board sleeps with nothing left to wake it (exit 0), restarts (SIM_EXIT_RESTART) or loses its power
 * (SIM_EXIT_POWER_CUT); the test then starts the program again with the same state folder, as the next boot.
 *
 * With --nas, the board is provisioned at its first boot (tools/provision.py) and its network task, unchanged,
 * uploads the archive to the NAS code listening at that URL, over the simulated Wi-Fi and tunnel (sim_net.c). Without
 * it, nothing is provisioned: once asleep, the sectors are read back through the network side of the archive
 * (archive_read_chunk, archive_mark_sent), as the upload does, and each chunk is written to a file for the NAS code:
 * <card>-<first sector>.bin.
 *
 * Usage: sim_trip --replay FILE --state DIR [--out DIR] [--sd FILE] [--sd-mb N] [--flash FILE] [--time-ms UNIX_MS]
 *                 [--version V] [--power-cut AT_S:OFF_S]
 *                 [--nas URL --token TOKEN [--net SSID:PASS]... [--wifi SSID:PASS:RSSI:FROM_S:TO_S]...
 *                  [--nas-down FROM_S:TO_S]... [--cut NTH:BYTES] [--rate BYTES_PER_S] [--clock FILE]]
 * Times are seconds of world time (sim_kernel.h), the board's uptime until its first restart. --state: what outlives
 * a boot (sim_boot.c). Without --sd there is no card: the internal flash takes it (with --flash), or nothing records.
 * --time-ms: the time the network task would have received from the NAS at world time 0, known from boot (runs
 * without --nas). --version: of the image flashed before the first boot. --power-cut: power lost at the first storage
 * write from AT_S, back OFF_S later. --net: a network
 * provisioned on the board; --wifi: a network around it, visible from FROM_S to TO_S (TO_S "-": until the end).
 * --clock: a file where world time is written before each request, for the NAS's clock to follow (sim_nas_clock).
 * Prints one line of key=value counters per boot, and at the end of the last one the archive's part of the board
 * status.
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
#include "medianav_key.h"
#include "nvs.h"
#include "ota.h"
#include "reset_info.h"
#include "sim_hw.h"
#include "sim_kernel.h"
#include "sleep_mode.h"

#define STATUS_SIZE 1024
#define MAX_REPEAT 8
#define BOOT_MAX_US (6ull * 3600u * 1000000u) /* a boot that never sleeps is a fault */

typedef struct {
    const char *replay, *out, *sd, *flash, *nas, *token, *clock, *state, *version, *power_cut;
    uint32_t sd_mb;
    uint64_t time_ms;
    const char *net[MAX_REPEAT], *wifi[MAX_REPEAT], *down[MAX_REPEAT];
    size_t nnet, nwifi, ndown;
    const char *cut;
    uint32_t rate;
} args_t;

static args_t g_args;
static uint32_t g_chunks, g_sectors;

static void repeat(const char **list, size_t *n, const char *v)
{
    if (*n == MAX_REPEAT) {
        sim_fail("option repeated too often: %s", v);
    }
    list[(*n)++] = v;
}

static args_t parse_args(int argc, char **argv)
{
    args_t a = {.sd_mb = 64, .version = "sim"};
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
        } else if (strcmp(k, "--state") == 0) {
            a.state = v;
        } else if (strcmp(k, "--version") == 0) {
            a.version = v;
        } else if (strcmp(k, "--power-cut") == 0) {
            a.power_cut = v;
        } else if (strcmp(k, "--rate") == 0) {
            a.rate = (uint32_t)strtoul(v, NULL, 10);
        } else {
            sim_fail("unknown option %s", k);
        }
    }
    if (a.replay == NULL || a.state == NULL || (a.nas == NULL && a.out == NULL) || (a.nas != NULL && a.token == NULL)) {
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

/* What tools/provision.py writes to the "voiture" namespace, before the first boot. */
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
}

/* The world around the board at every boot: networks, NAS faults, power cut. */
static void world(const args_t *a)
{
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
    if (a->power_cut != NULL) {
        char at[24], off[24];
        if (sscanf(a->power_cut, "%23[^:]:%23s", at, off) != 2) {
            sim_fail("--power-cut %s: AT_S:OFF_S expected", a->power_cut);
        }
        sim_power_cut(seconds_ms(at), seconds_ms(off));
    }
}

/* A boot that never sleeps is a fault: an interrupt source due BOOT_MAX_US after the boot. */
static uint64_t awake_limit_next(void *ctx)
{
    (void)ctx;
    return sim_boot_world_us() + BOOT_MAX_US;
}

static void awake_limit_fire(void *ctx, uint64_t now_us)
{
    (void)ctx;
    if (now_us < awake_limit_next(NULL)) {
        return; /* another source's interrupt */
    }
    sim_fail("still awake %llu s after the boot", (unsigned long long)(BOOT_MAX_US / 1000000u));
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

/* The counters of this boot. `end`: "asleep" (the run is over: the archive's status follows), "restart" or
 * "power_cut" (the archive may be in the middle of a write: its lock is not taken). */
static void report(const char *end)
{
    bool last = strcmp(end, "asleep") == 0;
    char unsent[16] = "-";
    if (last) {
        snprintf(unsent, sizeof(unsent), "%" PRIu32, archive_unsent());
    }
    static char delivered[4096];
    sim_bus_delivered(delivered, sizeof(delivered));
    sim_bus_stats_t bus = sim_bus_stats();
    sim_fakes_stats_t fakes = sim_fakes_stats();
    sim_net_stats_t net = sim_net_stats();
    sim_boot_stats_t boot = sim_boot_stats();
    printf("end=%s boot=%" PRIu32 " world_ms=%" PRIu64 " boot_id=%" PRIu32 " version=%s slot=%u ota_state=%" PRIu32
           " warm=%d rollbacks=%" PRIu32 " installed=%" PRIu32 " images_refused=%" PRIu32 " confirmed=%" PRIu32
           " naps=%" PRIu32 " runs=%s frames_in=%zu delivered=%zu missed=%zu recorded=%" PRIu32 " captures=%" PRIu32
           " rx_dropped=%" PRIu32 " archive_lost=%" PRIu32 " key_frames=%" PRIu32 " sectors=%" PRIu32
           " chunks=%" PRIu32 " unsent=%s uploads_ok=%" PRIu32 " uploads_failed=%" PRIu32
           " time_known=%d time_offset_ms=%" PRIu64 " asleep_s=%.3f sim_s=%.3f switches=%" PRIu64
           " transceiver=%d wifi_stops=%" PRIu32 " scans=%" PRIu32 " joins=%" PRIu32 " join_failures=%" PRIu32
           " drops=%" PRIu32 " tunnels=%" PRIu32 " requests=%" PRIu32 " refused=%" PRIu32 " cut=%" PRIu32
           " health=%" PRIu32 " archive=%" PRIu32 " poll=%" PRIu32 " config=%" PRIu32 " device=%" PRIu32
           " other=%" PRIu32 " archive_bytes=%" PRIu32 " last_error=\"%s\"\n",
           end, sim_boot_number(), sim_boot_world_us() / 1000u, am_boot_id, esp_app_get_description()->version,
           boot.running_slot, boot.otadata_state, boot.warm, boot.rollbacks, boot.installed, boot.refused,
           boot.confirmed, boot.naps, delivered, bus.frames, bus.delivered, bus.missed, am_stats.frames,
           am_stats.captures, am_stats.rx_dropped, am_stats.archive_lost, fakes.key_frames, g_sectors, g_chunks, unsent,
           am_stats.archive_ok, am_stats.archive_fail, atomic_load(&am_time_known), am_time_offset_ms,
           (double)boot.asleep_us / 1e6, (double)sim_now_us() / 1e6, sim_switches(), fakes.transceiver,
           sim_wifi_stops(), net.scans, net.joins, net.join_failures, net.drops, net.tunnels, net.requests,
           net.refused, net.cut, net.health, net.archive, net.poll, net.config, net.device, net.other,
           net.archive_bytes, am_stats.last_error);
    if (last) {
        static char status[STATUS_SIZE];
        archive_status_json(status, sizeof(status));
        printf("status=%s\n", status + 1);
    }
    fflush(stdout);
}

int main(int argc, char **argv)
{
    g_args = parse_args(argc, argv);
    const args_t *a = &g_args;
    sim_boot_begin(a->state, a->version);
    sim_kernel_init_at(sim_boot_world_us());
    sim_kernel_add_irq(&(sim_irq_t){.next_us = awake_limit_next, .fire = awake_limit_fire});
    if (a->sd != NULL) {
        sim_sd_insert(a->sd, a->sd_mb);
    }
    if (a->flash != NULL) {
        sim_flash_attach(a->flash);
    }
    sim_bus_load(a->replay);
    if (a->time_ms != 0) {
        am_time_offset_ms = a->time_ms + sim_boot_world_us() / 1000u;
        atomic_store(&am_time_known, true);
    }
    if (a->nas != NULL && sim_boot_number() == 0) {
        provision(a);
    }
    world(a);
    sim_boot_on_exit(report);

    /* app_main, standalone mode (main.c), from the reset cause to sleep. */
    reset_info_start();
    ota_start();
    can_init();
    auto_config_t cfg;
    auto_config_load(&cfg);
    auto_mode_start(&cfg);
    sleep_mode_start(auto_mode_park, medianav_key_in_use);
    sim_boot_wait_end();

    if (a->nas == NULL) {
        g_sectors = drain(a->out, &g_chunks);
        if (archive_unsent() != 0) {
            sim_fail("%" PRIu32 " sectors still unsent after the drain", archive_unsent());
        }
    }
    report("asleep");
    exit(0); /* the firmware's tasks stay suspended: nothing to join */
}
