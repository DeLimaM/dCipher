/*
 * One boot of the board, through firmware/main unchanged: app_main (main.c) starts the recorder and the MediaNav key, or
 * the bridge when the previous boot restarted for it; then the replayed bus enters the TWAI driver, the recorder and the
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
 * Usage: sim_trip --replay FILE --state DIR [--out DIR] [--sd FILE] [--sd-mb N] [--sd-fail AT_S] [--flash FILE]
 *                 [--time-ms UNIX_MS]
 *                 [--version V] [--power-cut AT_S:OFF_S] [--battery AT_S:MV]... [--stall TASK:FROM_S:TO_S] [--tx-log FILE]
 *                 [--end AT_S] [--poll] [--ecu MUTE_FROM_S:MUTE_TO_S:PID] [--tx-refuse FROM_S:TO_S]
 *                 [--tx-lose FROM_S:TO_S] [--bus-errors FROM_S:TO_S]
 *                 [--stop-start hears|deaf]
 *                 [--head-unit ON_S:OFF_S... [--reads FILE] [--screen-log FILE] | --laptop IN_S:OUT_S[:WVALUE] [--serial FILE] [--slcan AT_S:LINE]...]
 *                 [--nas URL --token TOKEN [--net SSID:PASS]... [--wifi SSID:PASS:RSSI:FROM_S:TO_S]...
 *                  [--nas-down FROM_S:TO_S]... [--scan-fail FROM_S:TO_S]... [--cut NTH:BYTES] [--rate BYTES_PER_S]
 *                  [--clock FILE] [--old-nas] [--spoil-deflate]]
 * Times are seconds of world time (sim_kernel.h), the board's uptime until its first restart. --state: what outlives
 * a boot (sim_boot.c). Without --sd there is no card: the internal flash takes it (with --flash), or nothing records.
 * --sd-fail: the card fails for good from AT_S on.
 * --time-ms: the time the network task would have received from the NAS at world time 0, known from boot (runs
 * without --nas). --version: of the image flashed before the first boot. --power-cut: power lost at the first storage
 * write from AT_S, back OFF_S later. --net: a network
 * provisioned on the board; --wifi: a network around it, visible from FROM_S to TO_S (TO_S "-": until the end).
 * --clock: a file where world time is written before each request, for the NAS's clock to follow (sim_nas_clock).
 * --old-nas: the NAS does not offer compressed archive chunks (sim_http_no_deflate). --spoil-deflate: compressed
 * chunks reach it damaged (sim_http_spoil_deflate).
 *
 * The board's USB (sim_usb.c), one host per run: --head-unit ON_S:OFF_S, the head unit powered over that window, repeated in time order, its
 * reads of values.txt kept in --reads FILE, the log its program writes on the key taken from --screen-log FILE; or --laptop IN_S:OUT_S[:WVALUE], the laptop plugged in over that window,
 * asking the key for the bridge (wValue in hex, the right one by default), the lines --slcan AT_S:LINE sent on the
 * bridge and its answers kept in --serial FILE. --stall TASK:FROM_S:TO_S: that task gets no CPU over the window.
 * --battery AT_S:MV: the battery's voltage from AT_S on (12.6 V before the first step); repeated, in time order.
 * --tx-log FILE: frames the board transmits are accepted and kept there (sim_bus.c); without it, a transmission aborts.
 * --poll: with --nas, the board is provisioned to poll the engine computer during captures (POLL=1).
 * --ecu MUTE_FROM_S:MUTE_TO_S:PID: an engine computer answers the board's requests (sim_bus_ecu), but over that
 * window ("0:0": it always answers) and but OBD 01 PID (hex), which it does not support. --tx-refuse FROM_S:TO_S: the
 * CAN driver refuses transmissions over that window. --tx-lose: they lose the arbitration over it. --bus-errors: the
 * controller is error passive over it, or off the bus for good (TO_S "0"). --stop-start: the car's Stop & Start follows the presses of the
 * replay and of the board, or not the board's (sim_bus_stop_start).
 * --end AT_S: the board sleeps on until then (scheduled wake-ups included), instead of the run ending as soon as
 * nothing outside the board can wake it.
 *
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
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "key_bus.h"
#include "medianav_key.h"
#include "nvs.h"
#include "ota.h"
#include "reset_info.h"
#include "sim_hw.h"
#include "sim_kernel.h"
#include "sleep_mode.h"
#include "tripusb.h"

#define STATUS_SIZE 1024
#define MAX_REPEAT 8
#define BOOT_MAX_US (6ull * 3600u * 1000000u) /* a boot that never sleeps is a fault */

typedef struct {
    const char *replay, *out, *sd, *flash, *nas, *token, *clock, *state, *version, *power_cut;
    const char *reads, *screen_log, *laptop, *serial, *stall, *tx_log, *sd_fail, *end, *ecu, *tx_refuse, *tx_lose, *bus_errors, *stop_start;
    const char *slcan[MAX_REPEAT], *battery[MAX_REPEAT], *head_unit[MAX_REPEAT];
    size_t nslcan, nbattery, nhead_unit;
    uint32_t sd_mb;
    uint64_t time_ms;
    const char *net[MAX_REPEAT], *wifi[MAX_REPEAT], *down[MAX_REPEAT], *scan_fail[MAX_REPEAT];
    size_t nnet, nwifi, ndown, nscan_fail;
    const char *cut;
    bool old_nas, spoil_deflate;
    uint32_t rate;
    bool poll;
} args_t;

void app_main(void); /* main.c */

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
    for (int i = 1; i < argc; i += 2) {
        if (strcmp(argv[i], "--poll") == 0 || strcmp(argv[i], "--old-nas") == 0 ||
            strcmp(argv[i], "--spoil-deflate") == 0) {
            a.poll = a.poll || strcmp(argv[i], "--poll") == 0;
            a.old_nas = a.old_nas || strcmp(argv[i], "--old-nas") == 0;
            a.spoil_deflate = a.spoil_deflate || strcmp(argv[i], "--spoil-deflate") == 0;
            i--; /* no value */
            continue;
        }
        if (i + 1 == argc) {
            sim_fail("%s: value expected", argv[i]);
        }
        const char *k = argv[i], *v = argv[i + 1];
        if (strcmp(k, "--replay") == 0) {
            a.replay = v;
        } else if (strcmp(k, "--out") == 0) {
            a.out = v;
        } else if (strcmp(k, "--ecu") == 0) {
            a.ecu = v;
        } else if (strcmp(k, "--tx-refuse") == 0) {
            a.tx_refuse = v;
        } else if (strcmp(k, "--tx-lose") == 0) {
            a.tx_lose = v;
        } else if (strcmp(k, "--bus-errors") == 0) {
            a.bus_errors = v;
        } else if (strcmp(k, "--stop-start") == 0) {
            a.stop_start = v;
        } else if (strcmp(k, "--sd") == 0) {
            a.sd = v;
        } else if (strcmp(k, "--sd-fail") == 0) {
            a.sd_fail = v;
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
        } else if (strcmp(k, "--scan-fail") == 0) {
            repeat(a.scan_fail, &a.nscan_fail, v);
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
        } else if (strcmp(k, "--head-unit") == 0) {
            repeat(a.head_unit, &a.nhead_unit, v);
        } else if (strcmp(k, "--reads") == 0) {
            a.reads = v;
        } else if (strcmp(k, "--screen-log") == 0) {
            a.screen_log = v;
        } else if (strcmp(k, "--laptop") == 0) {
            a.laptop = v;
        } else if (strcmp(k, "--serial") == 0) {
            a.serial = v;
        } else if (strcmp(k, "--slcan") == 0) {
            repeat(a.slcan, &a.nslcan, v);
        } else if (strcmp(k, "--battery") == 0) {
            repeat(a.battery, &a.nbattery, v);
        } else if (strcmp(k, "--stall") == 0) {
            a.stall = v;
        } else if (strcmp(k, "--end") == 0) {
            a.end = v;
        } else if (strcmp(k, "--tx-log") == 0) {
            a.tx_log = v;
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

/* The option `name`, a window FROM_S:TO_S, if it was given. */
static void over_window(const char *name, const char *value, void (*set)(uint64_t from_ms, uint64_t to_ms))
{
    char from[24], to[24];
    if (value == NULL) {
        return;
    }
    if (sscanf(value, "%23[^:]:%23s", from, to) != 2) {
        sim_fail("%s %s: FROM_S:TO_S expected", name, value);
    }
    set(seconds_ms(from), seconds_ms(to));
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
    if (a->poll) {
        nvs_set_u8(h, "poll", 1);
    }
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
    for (size_t i = 0; i < a->nscan_fail; i++) {
        char from[24], to[24];
        if (sscanf(a->scan_fail[i], "%23[^:]:%23s", from, to) != 2) {
            sim_fail("--scan-fail %s: FROM_S:TO_S expected", a->scan_fail[i]);
        }
        sim_scan_fail(seconds_ms(from), seconds_ms(to));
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
    if (a->old_nas) {
        sim_http_no_deflate();
    }
    if (a->spoil_deflate) {
        sim_http_spoil_deflate();
    }
    if (a->clock != NULL) {
        sim_nas_clock(a->clock);
    }
    for (size_t i = 0; i < a->nhead_unit; i++) {
        char on[24], off[24];
        if (sscanf(a->head_unit[i], "%23[^:]:%23s", on, off) != 2) {
            sim_fail("--head-unit %s: ON_S:OFF_S expected", a->head_unit[i]);
        }
        sim_head_unit(seconds_ms(on), seconds_ms(off), a->reads);
    }
    if (a->nhead_unit && a->screen_log != NULL) {
        sim_head_unit_log(a->screen_log);
    }
    if (a->laptop != NULL) {
        char in[24], out[24];
        unsigned value = TU_BRIDGE_VALUE;
        if (sscanf(a->laptop, "%23[^:]:%23[^:]:%x", in, out, &value) < 2) {
            sim_fail("--laptop %s: IN_S:OUT_S[:WVALUE] expected", a->laptop);
        }
        sim_laptop(seconds_ms(in), seconds_ms(out), (uint16_t)value, a->serial);
    }
    for (size_t i = 0; i < a->nslcan; i++) {
        char at[24];
        int used = 0;
        if (sscanf(a->slcan[i], "%23[^:]:%n", at, &used) != 1 || used == 0) {
            sim_fail("--slcan %s: AT_S:LINE expected", a->slcan[i]);
        }
        sim_laptop_send(seconds_ms(at), a->slcan[i] + used);
    }
    for (size_t i = 0; i < a->nbattery; i++) {
        char at[24];
        unsigned mv;
        if (sscanf(a->battery[i], "%23[^:]:%u", at, &mv) != 2) {
            sim_fail("--battery %s: AT_S:MV expected", a->battery[i]);
        }
        sim_battery_at(seconds_ms(at), mv);
    }
    if (a->stall != NULL) {
        char name[16], from[24], to[24];
        if (sscanf(a->stall, "%15[^:]:%23[^:]:%23s", name, from, to) != 3) {
            sim_fail("--stall %s: TASK:FROM_S:TO_S expected", a->stall);
        }
        sim_task_stall(name, seconds_ms(from) * 1000u, seconds_ms(to) * 1000u);
    }
    if (a->tx_log != NULL) {
        sim_bus_tx_log(a->tx_log);
    }
    if (a->ecu != NULL) {
        char from[24], to[24];
        unsigned pid;
        if (sscanf(a->ecu, "%23[^:]:%23[^:]:%x", from, to, &pid) != 3 || pid > 0xFF) {
            sim_fail("--ecu %s: MUTE_FROM_S:MUTE_TO_S:PID expected", a->ecu);
        }
        sim_bus_ecu(seconds_ms(from), seconds_ms(to), (uint8_t)pid);
    }
    if (a->stop_start != NULL) {
        bool deaf = strcmp(a->stop_start, "deaf") == 0;
        if (!deaf && strcmp(a->stop_start, "hears") != 0) {
            sim_fail("--stop-start %s: hears or deaf expected", a->stop_start);
        }
        sim_bus_stop_start(deaf);
    }
    over_window("--tx-refuse", a->tx_refuse, sim_bus_tx_refuse);
    over_window("--tx-lose", a->tx_lose, sim_bus_tx_lose);
    over_window("--bus-errors", a->bus_errors, sim_bus_errors);
    if (a->power_cut != NULL) {
        char at[24], off[24];
        if (sscanf(a->power_cut, "%23[^:]:%23s", at, off) != 2) {
            sim_fail("--power-cut %s: AT_S:OFF_S expected", a->power_cut);
        }
        sim_power_cut(seconds_ms(at), seconds_ms(off));
    }
    if (a->end != NULL) {
        sim_boot_end_at(seconds_ms(a->end));
    }
}

/* A boot that never sleeps is a fault: an interrupt source due BOOT_MAX_US after the boot, none once asleep. */
static uint64_t awake_limit_next(void *ctx)
{
    (void)ctx;
    if (sim_boot_stats().naps > 0) {
        return UINT64_MAX;
    }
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

static const char *wake_name(tn_wake_t w)
{
    return w == TN_WAKE_VOLTAGE ? "voltage" : w == TN_WAKE_BUS ? "bus" : w == TN_WAKE_SCHEDULED ? "scheduled" : "none";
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
    sim_usb_stats_t usb = sim_usb_stats();
    probe_link link;
    key_bus_snapshot(&link);
    probe_values values;
    key_bus_values(&values);
    sim_net_stats_t net = sim_net_stats();
    sim_boot_stats_t boot = sim_boot_stats();
    printf("end=%s boot=%" PRIu32 " world_ms=%" PRIu64 " boot_id=%" PRIu32 " version=%s slot=%u ota_state=%" PRIu32
           " warm=%d rollbacks=%" PRIu32 " installed=%" PRIu32 " images_refused=%" PRIu32 " confirmed=%" PRIu32
           " naps=%" PRIu32 " runs=%s frames_in=%zu delivered=%zu missed=%zu recorded=%" PRIu32 " captures=%" PRIu32
           " rx_dropped=%" PRIu32 " archive_lost=%" PRIu32 " sectors=%" PRIu32
           " chunks=%" PRIu32 " unsent=%s uploads_ok=%" PRIu32 " uploads_failed=%" PRIu32
           " time_known=%d time_offset_ms=%" PRIu64 " asleep_s=%.3f sim_s=%.3f switches=%" PRIu64
           " transceiver=%d wifi_stops=%" PRIu32 " scans=%" PRIu32 " scan_failures=%" PRIu32 " joins=%" PRIu32 " join_failures=%" PRIu32
           " drops=%" PRIu32 " tunnels=%" PRIu32 " requests=%" PRIu32 " refused=%" PRIu32 " cut=%" PRIu32
           " health=%" PRIu32 " archive=%" PRIu32 " poll=%" PRIu32 " config=%" PRIu32 " device=%" PRIu32
           " other=%" PRIu32 " archive_bytes=%" PRIu32 " archive_sectors=%" PRIu32 " last_error=\"%s\"",
           end, sim_boot_number(), sim_boot_world_us() / 1000u, am_boot_id, esp_app_get_description()->version,
           boot.running_slot, boot.otadata_state, boot.warm, boot.rollbacks, boot.installed, boot.refused,
           boot.confirmed, boot.naps, delivered, bus.frames, bus.delivered, bus.missed, am_stats.frames,
           am_stats.captures, am_stats.rx_dropped, am_stats.archive_lost, g_sectors, g_chunks, unsent,
           am_stats.archive_ok, am_stats.archive_fail, atomic_load(&am_time_known), am_time_offset_ms,
           (double)boot.asleep_us / 1e6, (double)sim_now_us() / 1e6, sim_switches(), fakes.transceiver,
           sim_wifi_stops(), net.scans, net.scan_failures, net.joins, net.join_failures, net.drops, net.tunnels, net.requests,
           net.refused, net.cut, net.health, net.archive, net.poll, net.config, net.device, net.other,
           net.archive_bytes, net.archive_sectors, am_stats.last_error);
    printf(" usb_key=%d bridge=%d key_packets=%" PRIu32 " key_lost_packets=%" PRIu32 " key_queue_full=%" PRIu32
           " key_frames=%" PRIu32 " key_records=%" PRIu32 " key_in_use=%d mounts=%" PRIu32 " disconnects=%" PRIu32
           " head_unit_reads=%" PRIu32 " vendor_acked=%" PRIu32 " vendor_stalled=%" PRIu32 " serial_in=%" PRIu32
           " serial_out=%" PRIu32 " transmitted=%zu tx_refused=%zu tx_lost=%zu ecu_answers=%zu first_scan_ms=%" PRIu64 " first_request_ms=%" PRIu64 " woken_by=%s battery_mv=%" PRIu32 "\n",
           fakes.usb_key, fakes.usb_bridge, link.packets, link.lost_packets, link.queue_full, values.frames,
           values.records, medianav_key_in_use(), usb.mounts, usb.disconnects, usb.head_unit_reads, usb.vendor_acked,
           usb.vendor_stalled, usb.serial_in, usb.serial_out, bus.transmitted, bus.refused, bus.lost, bus.answered, net.first_scan_ms, net.first_request_ms,
           wake_name(sleep_mode_wake()),
           sim_battery_mv());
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
        if (a->sd_fail != NULL) {
            sim_sd_fail_at(seconds_ms(a->sd_fail));
        }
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

    app_main();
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
