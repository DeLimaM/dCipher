/*
 * Standalone recorder: the board, alone on the OBD port, is only a buffer towards the NAS. The whole bus, unfiltered,
 * goes into the archive (archive.h: the microSD, or the internal flash as a fallback), then to the NAS, from the oldest
 * sector to the newest, as soon as a link exists: a known network preferably, the phone hotspot otherwise. Power can
 * be cut at any time. The same frames, as received, go to the MediaNav key over ESP-NOW (medianav_link.h). Trips and
 * signals belong to the NAS, the live view to the key, never to the board: changing that logic does not require
 * flashing it.
 *
 * Safety, on top of the bridge guard (slcan_tx_allowed, applied to each frame by can_transmit):
 * - listen-only by default: the TWAI is opened without a TX pin; polling requires poll=1 in NVS;
 * - polling only with the engine running (condition supplied with the list), controller in error-active state;
 * - one request at a time, at least 50 ms apart, from the NAS list that tc_poll_plan_parse restricts to read-only
 *   services (OBD 01, UDS 22);
 * - a service refusal (NRC 0x11, sent when the ignition is turned off) stops everything until the next engine start;
 * - Wi-Fi never touches the CAN: it only reads the archive, under lock, sector by sector.
 */
#include "auto_mode.h"

#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "archive.h"
#include "auto_mode_internal.h"
#include "board.h"
#include "can_node.h"
#include "driver/usb_serial_jtag.h"
#include "esp_attr.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "medianav_link.h"
#include "poll_plan.h"
#include "psa/crypto.h"
#include "reset_info.h"
#include "status_led.h"
#include "tcarchive.h"
#include "tripcore.h"

#define BENCH_TRIP_MS 90000u
/* Above all MicroLink tasks (7 at most), two of which run on the same core: their cryptography would freeze the
 * recorder. */
#define LOGGER_PRIORITY 8
#define PARK_NET_TIMEOUT_MS 60000u /* sleep: an upload in progress has up to 60 s to finish */
#define PARK_ARCHIVE_TIMEOUT_MS 5000u

auto_config_t am_cfg;
static bool s_watch_host;
static bool s_host_armed;
/* Restart for a computer: RTC memory survives a software reset, not a power cut (arbitrary content on a cold boot,
 * hence the magic value). */
#define HOST_RESTART_MAGIC 0x484F5354u /* "HOST" */
static RTC_NOINIT_ATTR uint32_t s_host_restart;
atomic_bool am_park, am_net_parked;
static atomic_bool s_logger_parked;
atomic_bool am_settings_restart;
atomic_bool am_update_restart;
char am_settings_restart_etag[TCFG_ETAG_SIZE];
uint32_t am_boot_id;
volatile bool am_capturing;
atomic_bool am_capture_closed;
atomic_bool am_time_known;
uint64_t am_time_offset_ms;
atomic_uint am_capture_started_ms;
am_stats_t am_stats;
tc_poll_t am_poll;
tc_poll_plan_t am_plan_next;
atomic_bool am_plan_new;

uint64_t am_now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

void am_note_error(const char *msg)
{
    snprintf(am_stats.last_error, sizeof(am_stats.last_error), "%s", msg);
}

/* ------------------------------------------------------------ recording ---- */

typedef struct {
    tc_capture_t capture;
    ta_stream_t arc;
    bool arc_on;
    uint32_t sessions; /* captures opened since boot: the next one takes the following number */
    uint32_t session;  /* 0: no open capture */
    uint32_t epoch;    /* archive_epoch() at the start of the current chunk */
    uint64_t last_ms;  /* delays: counted between two records of the same chunk */
    bool anchor_written;
    uint32_t dropped_seen;
    bool bus_off_noted;
} logger_t;

static uint8_t capture_mode(void)
{
    return am_cfg.poll ? TC_MODE_POLL : TC_MODE_LISTEN;
}

static uint32_t delay_since(logger_t *l, uint64_t t)
{
    uint64_t d = t > l->last_ms ? t - l->last_ms : 0;
    l->last_ms = t;
    return d > UINT32_MAX ? UINT32_MAX : (uint32_t)d;
}

/* Start of the capture in the archive, or of a new chunk after a loss or a storage change: header, then the number
 * of lost records. Without a free buffer, the stream stays broken and the next record will try again. */
static void segment(logger_t *l, uint64_t t, uint32_t lost)
{
    uint8_t header[TC_HEADER_SIZE], rec[TC_RECORD_MAX];
    ta_stream_begin(&l->arc, l->session);
    l->epoch = archive_epoch();
    l->last_ms = t;
    l->anchor_written = false;
    tc_encode_header(header, capture_mode(), am_boot_id, l->session, t, FW_VERSION);
    bool ok = ta_stream_append(&l->arc, header, sizeof(header));
    if (ok && lost > 0) {
        ok = ta_stream_append(&l->arc, rec, tc_encode_event(rec, 0, TC_EV_ARCHIVE_GAP, (const uint8_t *)&lost, 4));
        if (ok) {
            am_stats.archive_lost += lost;
        }
    }
    if (!ok) {
        l->arc.dropped = lost; /* the failed attempt does not count as a lost frame */
    }
}

static bool ready(logger_t *l, uint64_t t)
{
    if (!l->arc_on || l->session == 0 || !archive_accepting()) {
        return false;
    }
    if (l->epoch != archive_epoch()) {
        segment(l, t, l->arc.broken ? l->arc.dropped : 0); /* the new storage does not have the start of the chunk */
    } else if (l->arc.broken) {
        segment(l, t, l->arc.dropped);
    }
    return !l->arc.broken;
}

static void record_frame(logger_t *l, const tc_frame_t *f, uint64_t t)
{
    uint8_t rec[TC_RECORD_MAX];
    if (ready(l, t)) {
        ta_stream_append(&l->arc, rec, tc_encode_frame(rec, delay_since(l, t), f));
    }
}

static void record_event(logger_t *l, uint64_t t, uint16_t type, const void *payload, uint8_t len)
{
    uint8_t rec[TC_RECORD_MAX];
    if (ready(l, t)) {
        ta_stream_append(&l->arc, rec, tc_encode_event(rec, delay_since(l, t), type, payload, len));
    }
}

static void record_dropped_signal(logger_t *l, uint64_t t, int index)
{
    const tc_poll_entry_t *e = &am_poll.plan.entries[index];
    uint8_t p[3] = {e->service, (uint8_t)(e->ident >> 8), (uint8_t)e->ident};
    record_event(l, t, TC_EV_SIGNAL_DROPPED, p, sizeof(p));
}

static void capture_begin(logger_t *l, uint64_t t)
{
    l->session = ++l->sessions;
    if (l->arc_on) {
        segment(l, t, 0);
    }
    l->dropped_seen = can_rx_dropped();
    l->bus_off_noted = false;
    tc_poll_reset(&am_poll, t);
    am_stats.captures++;
    atomic_store(&am_capture_started_ms, (uint32_t)t);
    am_capturing = true;
    status_led_capturing(true);
}

static void capture_end(logger_t *l)
{
    if (l->arc_on) {
        ta_stream_end(&l->arc); /* last sector handed to the writer task */
    }
    l->session = 0;
    am_capturing = false;
    status_led_capturing(false);
    atomic_store(&am_capture_closed, true);
}

/* Computer plugged in: the last sector goes into the archive, the bus is released, then the board restarts. app_main
 * then sees the computer and picks the bridge; if it does not see it, the mark forbids a second attempt. */
static void restart_for_host(logger_t *l)
{
    if (am_capturing) {
        capture_end(l);
    }
    archive_park(PARK_ARCHIVE_TIMEOUT_MS);
    can_close();
    s_host_restart = HOST_RESTART_MAGIC;
    esp_restart();
}

/* NAS settings or a firmware image received over a known Wi-Fi: same tidy stop as for a computer, capture included
 * (the NAS joins the two halves of a trip cut by a restart), then the next boot reads the settings from NVS or runs
 * the new image. */
static void restart_for_nas(logger_t *l)
{
    if (am_capturing) {
        capture_end(l);
    }
    archive_park(PARK_ARCHIVE_TIMEOUT_MS);
    if (!am_cfg.bench) {
        can_close();
    }
    if (atomic_load(&am_update_restart)) {
        reset_info_mark_update();
    } else {
        reset_info_mark_settings(am_settings_restart_etag);
    }
    esp_restart();
}

bool auto_host_restart_marked(void)
{
    bool marked = s_host_restart == HOST_RESTART_MAGIC;
    s_host_restart = 0;
    return marked;
}

/* New list dropped by the network task: taken between two requests, never with a response pending. */
static void take_new_plan(logger_t *l, uint64_t t)
{
    if (!atomic_load(&am_plan_new) || am_poll.outstanding >= 0) {
        return;
    }
    tc_poll_init(&am_poll, &am_plan_next);
    atomic_store(&am_plan_new, false);
    tc_poll_reset(&am_poll, t);
    tc_capture_set_engine(&l->capture, &am_poll.plan.engine);
}

static void handle_frame(logger_t *l, const tc_frame_t *f, uint64_t t)
{
    am_stats.frames++;
    medianav_link_frame(f, t); /* the whole bus, as received: before anything else touches the frame's timing */
    if (tc_capture_frame(&l->capture, f, t) == TC_CAPTURE_STARTED) {
        capture_begin(l, t);
    }
    if (tc_capture_take_engine_restart(&l->capture)) {
        tc_poll_reset(&am_poll, t);
    }
    if (am_cfg.poll) {
        int dropped;
        tc_poll_response(&am_poll, f, t, &dropped);
        if (dropped >= 0) {
            record_dropped_signal(l, t, dropped);
        }
    }
    record_frame(l, f, t);
}

static void poll_step(logger_t *l, uint64_t t)
{
    take_new_plan(l, t);
    if (!am_cfg.poll || am_cfg.bench || !l->capture.capturing || !l->capture.running) {
        return;
    }
    if (can_bus_off()) {
        if (!l->bus_off_noted) {
            l->bus_off_noted = true;
            am_stats.bus_off++;
            record_event(l, t, TC_EV_BUS_OFF, NULL, 0); /* no transmission at all until restart */
        }
        return;
    }
    if (!can_error_active()) {
        return; /* errors on the bus: stay silent, keep listening */
    }
    tc_frame_t req;
    int dropped;
    if (tc_poll_next(&am_poll, t, &req, &dropped)) {
        slcan_frame_t f = {.id = req.id, .dlc = req.dlc};
        memcpy(f.data, req.data, sizeof(f.data));
        if (!can_transmit(&f)) {
            am_note_error("request not sent");
        }
    }
    if (dropped >= 0) {
        record_dropped_signal(l, t, dropped);
    }
    can_retry_pending();
}

/* The board has no clock: once the NAS has given the time, each capture chunk keeps track of it. */
static void write_time_anchor(logger_t *l, uint64_t t)
{
    uint8_t rec[TC_RECORD_MAX];
    if (l->capture.capturing && !l->anchor_written && atomic_load(&am_time_known) && ready(l, t)) {
        l->anchor_written =
            ta_stream_append(&l->arc, rec, tc_encode_time_anchor(rec, delay_since(l, t), t + am_time_offset_ms));
    }
}

static void housekeeping(logger_t *l, uint64_t t)
{
    write_time_anchor(l, t);
    if (l->capture.capturing) {
        uint32_t dropped = can_rx_dropped();
        if (dropped != l->dropped_seen) {
            uint32_t n = dropped - l->dropped_seen;
            l->dropped_seen = dropped;
            am_stats.rx_dropped += n;
            record_event(l, t, TC_EV_RX_OVERRUN, &n, sizeof(n));
        }
    }
    if (tc_capture_tick(&l->capture, t) == TC_CAPTURE_ENDED) {
        capture_end(l);
    }
}

/* Bench: 90 s of bus made up here, without ever opening the CAN. */
static bool bench_frame(uint64_t start, uint64_t t, tc_frame_t *f)
{
    static uint64_t next;
    if (t < start || t > start + BENCH_TRIP_MS || t < next) {
        return false;
    }
    next = t + 10;
    uint32_t phase = (uint32_t)((t - start) / 10) % 5;
    uint32_t rpm = 800 + (uint32_t)((t - start) % 20000) / 10;
    memset(f, 0, sizeof(*f));
    if (phase == 0) {
        *f = (tc_frame_t){.id = 0x186, .dlc = 8, .data = {(uint8_t)((rpm * 8) >> 8), (uint8_t)(rpm * 8)}};
    } else if (phase == 1) {
        uint32_t kmh = (uint32_t)((t - start) / 1000) * 100;
        *f = (tc_frame_t){.id = 0x354, .dlc = 2, .data = {(uint8_t)(kmh >> 8), (uint8_t)kmh}};
    } else if (phase == 2) {
        *f = (tc_frame_t){.id = 0x66A, .dlc = 8, .data = {5, 0xFE, 0, (uint8_t)((t - start) / 200)}};
    } else if (phase == 3) { /* vehicle minute counter: fixed value, known to the test */
        *f = (tc_frame_t){.id = 0x350, .dlc = 8, .data = {0xC7, 0x53, 0xAF, (uint8_t)((t - start) / 60000)}};
    } else { /* odometer: 122,173.20 km */
        *f = (tc_frame_t){.id = 0x5D7, .dlc = 8, .data = {0, 0, 0x0B, 0xA6, 0xBE, 0x80}};
    }
    return true;
}

static void logger_task(void *arg)
{
    (void)arg;
    static logger_t l;
    static tn_host_t host;
    tn_host_init(&host, s_watch_host, s_host_armed);
    tc_capture_init(&l.capture);
    tc_capture_set_engine(&l.capture, &am_poll.plan.engine);
    l.arc_on = archive_stream_init(&l.arc);
    if (!l.arc_on) {
        am_note_error("archive unavailable");
    }
    uint64_t bench_start = am_now_ms() + 1000; /* before Wi-Fi, like an engine already running */
    if (!am_cfg.bench && !can_open(am_cfg.poll ? SLCAN_MODE_NORMAL : SLCAN_MODE_LISTEN_ONLY)) {
        am_note_error("cannot open the CAN");
    }
    rx_item_t item;
    for (;;) {
        uint64_t t;
        if (am_cfg.bench) {
            tc_frame_t f;
            vTaskDelay(1);
            t = am_now_ms();
            if (bench_frame(bench_start, t, &f)) {
                handle_frame(&l, &f, t);
            }
        } else if (xQueueReceive(can_rx_queue(), &item, pdMS_TO_TICKS(5)) == pdTRUE) {
            t = am_now_ms();
            if (!item.frame.ext && !item.frame.rtr) {
                tc_frame_t f = {.id = item.frame.id, .dlc = item.frame.dlc};
                memcpy(f.data, item.frame.data, sizeof(f.data));
                handle_frame(&l, &f, t);
            }
        }
        t = am_now_ms();
        medianav_link_tick(t);
        poll_step(&l, t);
        housekeeping(&l, t);
        if (tn_host_switch_due(&host, usb_serial_jtag_is_connected(), t)) {
            restart_for_host(&l);
        }
        if ((atomic_load(&am_settings_restart) || atomic_load(&am_update_restart)) && !atomic_load(&am_park)) {
            restart_for_nas(&l); /* going to sleep instead: the wake-up restarts the board anyway */
        }
        if (atomic_load(&am_park)) {
            if (am_capturing) {
                capture_end(&l); /* last sector handed back: nothing lost */
            }
            if (!am_cfg.bench) {
                can_close();
            }
            atomic_store(&s_logger_parked, true);
            vTaskSuspend(NULL);
        }
    }
}

static void wait_parked(atomic_bool *flag, uint32_t timeout_ms)
{
    for (uint32_t waited = 0; !atomic_load(flag) && waited < timeout_ms; waited += 50) {
        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

void auto_mode_park(void)
{
    atomic_store(&am_park, true);
    wait_parked(&s_logger_parked, 2000);
    archive_park(PARK_ARCHIVE_TIMEOUT_MS); /* last sectors of the capture on the board */
    status_led_park();
    wait_parked(&am_net_parked, PARK_NET_TIMEOUT_MS);
    esp_wifi_stop(); /* even if the upload did not finish: it resumes on the next wake-up */
}

void auto_mode_start(const auto_config_t *cfg, bool watch_host, bool host_armed)
{
    am_cfg = *cfg;
    s_watch_host = watch_host;
    s_host_armed = host_armed;
    am_boot_id = esp_random();
    psa_crypto_init();
    status_led_start(false);
    tc_poll_plan_t plan;
    bool plan_from_nas = poll_plan_load(&plan);
    tc_poll_init(&am_poll, &plan);
    archive_start();
    status_led_fault(!archive_accepting());
    xTaskCreatePinnedToCore(logger_task, "logger", 6144, NULL, LOGGER_PRIORITY, NULL, 1);
    auto_net_start(&plan, plan_from_nas);
}
