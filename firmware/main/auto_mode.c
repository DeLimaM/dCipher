/*
 * Standalone recorder: the board, alone on the OBD port, is only a buffer towards the NAS. The whole bus, unfiltered,
 * goes into the archive (archive.h: the microSD, or the internal flash as a fallback), then to the NAS, from the oldest
 * sector to the newest, as soon as a link exists: the strongest visible network, phone hotspot included. Power can
 * be cut at any time. The same frames, as received, go to the MediaNav key the board serves on its USB
 * (medianav_key.h), which decodes them for the dashboard. Trips and signals belong to the NAS, never to the board:
 * changing them does not require updating it; the dashboard's values do (an update over the air).
 *
 * Safety, on top of the bridge guard (slcan_tx_allowed, applied to each frame by can_transmit):
 * - listen-only by default: the TWAI is opened without a TX pin; polling requires poll=1 in NVS;
 * - polling only with the engine running (condition supplied with the list), controller in error-active state;
 * - one request at a time, at least 50 ms apart, from the NAS list that tc_poll_plan_parse restricts to read-only
 *   services (OBD 01, UDS 22);
 * - a service refusal (NRC 0x11, sent when the ignition is turned off) stops everything until the next engine start;
 * - one press of the Stop & Start button per ignition cycle (stopstart.h), under the same conditions as polling, with
 *   its own guard (board_can_press_stopstart);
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
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "medianav_key.h"
#include "poll_plan.h"
#include "psa/crypto.h"
#include "reset_info.h"
#include "machine.h"
#include "stopstart.h"
#include "tcarchive.h"
#include "tripcore.h"
#include "tripusb.h"
#include "wake_log.h"

/* Above all MicroLink tasks (7 at most), two of which run on the same core: their cryptography would freeze the
 * recorder. */
#define LOGGER_PRIORITY 8
#define PARK_NET_TIMEOUT_MS 60000u /* sleep: an upload in progress has up to 60 s to finish */
#define PARK_ARCHIVE_TIMEOUT_MS 5000u

auto_config_t am_cfg;
/* Restart for the bridge (TU_BRIDGE_MARK): RTC memory survives a software reset, not a power cut. */
static RTC_NOINIT_ATTR uint32_t s_bridge_mark;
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
am_stats_t am_stats;
tc_poll_t am_poll;
tc_poll_plan_t am_plan_next;
atomic_bool am_plan_new;

uint64_t am_now_ms(void)
{
    return board_now_ms();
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
    ss_t stopstart;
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

/* A request removed, paused, resumed, refused by the CAN driver or sent again: dated in the capture. */
static void record_poll_note(logger_t *l, uint64_t t, const tc_poll_note_t *note)
{
    uint16_t type;
    uint8_t payload[TC_POLL_NOTE_EVENT_MAX];
    uint8_t len = tc_poll_note_event(&am_poll, note, &type, payload);
    if (len > 0) {
        record_event(l, t, type, payload, len);
    }
}

/* One thing the head unit did with the key, or a piece of its program's log; they wait in the key while nothing is
 * being recorded. */
static void record_screen(logger_t *l, uint64_t t)
{
    uint16_t type;
    uint8_t payload[TC_EVENT_MAX], len;
    if (l->capture.capturing && ready(l, t) && medianav_key_event(&type, payload, &len)) {
        record_event(l, t, type, payload, len);
    }
}

static void capture_begin(logger_t *l, uint64_t t)
{
    l->session = ++l->sessions;
    if (l->arc_on) {
        segment(l, t, 0);
    }
    l->dropped_seen = board_can_rx_dropped();
    l->bus_off_noted = false;
    tc_poll_reset(&am_poll, t);
    am_stats.captures++;
    am_capturing = true;
    machine_capturing(true);
}

static void capture_end(logger_t *l)
{
    if (l->arc_on) {
        ta_stream_end(&l->arc); /* last sector handed to the writer task */
    }
    l->session = 0;
    am_capturing = false;
    machine_capturing(false);
    atomic_store(&am_capture_closed, true);
}

/* The laptop asked for the bridge: the last sector goes into the archive, the bus is released, then the board restarts
 * into the bridge for one boot. */
static void restart_for_bridge(logger_t *l)
{
    if (am_capturing) {
        capture_end(l);
    }
    archive_park(PARK_ARCHIVE_TIMEOUT_MS);
    board_can_close();
    s_bridge_mark = TU_BRIDGE_MARK;
    board_restart();
}

/* NAS settings or a firmware image received, outside a capture: the archive and the bus put away, then the next boot
 * reads the settings from NVS or runs the new image. */
static void restart_for_nas(void)
{
    archive_park(PARK_ARCHIVE_TIMEOUT_MS);
    board_can_close();
    if (atomic_load(&am_update_restart)) {
        reset_info_mark_update();
    } else {
        reset_info_mark_settings(am_settings_restart_etag);
    }
    board_restart();
}

uint32_t auto_bridge_mark_take(void)
{
    uint32_t mark = s_bridge_mark;
    s_bridge_mark = 0;
    return mark;
}

/* New list dropped by the network task: taken between two requests, never with a response pending. */
static void take_new_plan(logger_t *l, uint64_t t)
{
    if (!atomic_load(&am_plan_new) || am_poll.outstanding >= 0) {
        return;
    }
    tc_poll_set_plan(&am_poll, &am_plan_next); /* the status counters go on */
    atomic_store(&am_plan_new, false);
    tc_poll_reset(&am_poll, t);
    tc_capture_set_engine(&l->capture, &am_poll.plan.engine);
}

static void handle_frame(logger_t *l, const tc_frame_t *f, uint64_t t)
{
    am_stats.frames++;
    medianav_key_frame(f, t); /* the whole bus, as received: before anything else touches the frame's timing */
    if (tc_capture_frame(&l->capture, f, t) == TC_CAPTURE_STARTED) {
        capture_begin(l, t);
    }
    if (tc_capture_take_engine_restart(&l->capture)) {
        tc_poll_reset(&am_poll, t);
    }
    if (am_cfg.poll) {
        tc_poll_note_t note;
        tc_poll_response(&am_poll, f, t, &note);
        record_poll_note(l, t, &note);
    }
    ss_frame(&l->stopstart, f, t);
    record_frame(l, f, t);
}

static void record_stop_start(logger_t *l, uint64_t t, ss_note_t note)
{
    if (note != SS_NOTE_NONE) {
        uint8_t payload = (uint8_t)note;
        record_event(l, t, TC_EV_STOP_START, &payload, 1);
    }
}

/* Called where a request may be sent: engine running, no error on the bus. */
static void stop_start_step(logger_t *l, uint64_t t)
{
    tc_frame_t press;
    if (ss_press_due(&l->stopstart, t, &press)) {
        record_stop_start(l, t, ss_sent(&l->stopstart, board_can_press_stopstart(&press, &l->stopstart.button), t));
    }
    record_stop_start(l, t, ss_answer(&l->stopstart, t));
}

static void poll_step(logger_t *l, uint64_t t)
{
    take_new_plan(l, t);
    if (!am_cfg.poll || !l->capture.capturing || !l->capture.running) {
        return;
    }
    if (board_can_bus_off()) {
        if (!l->bus_off_noted) {
            l->bus_off_noted = true;
            am_stats.bus_off++;
            record_event(l, t, TC_EV_BUS_OFF, NULL, 0); /* no transmission at all until restart */
        }
        return;
    }
    if (!board_can_error_active()) {
        return; /* errors on the bus: stay silent, keep listening */
    }
    stop_start_step(l, t);
    tc_frame_t req;
    tc_poll_note_t note;
    if (tc_poll_next(&am_poll, t, &req, &note)) {
        record_poll_note(l, t, &note); /* the previous request, left without an answer */
        slcan_frame_t f = {.id = req.id, .dlc = req.dlc};
        memcpy(f.data, req.data, sizeof(f.data));
        bool sent = board_can_transmit(&f);
        if (!sent) {
            am_note_error("request not sent");
        }
        tc_poll_sent(&am_poll, sent, t, &note);
    }
    record_poll_note(l, t, &note);
    board_can_retry_pending();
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
        uint32_t dropped = board_can_rx_dropped();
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

static void logger_task(void *arg)
{
    (void)arg;
    static logger_t l;
    tc_capture_init(&l.capture);
    tc_capture_set_engine(&l.capture, &am_poll.plan.engine);
    ss_init(&l.stopstart, am_cfg.stopstart);
    l.arc_on = archive_stream_init(&l.arc);
    if (!l.arc_on) {
        am_note_error("archive unavailable");
    }
    if (!board_can_open(am_cfg.poll ? SLCAN_MODE_NORMAL : SLCAN_MODE_LISTEN_ONLY)) {
        am_note_error("cannot open the CAN");
    }
    board_can_rx_t item;
    for (;;) {
        uint64_t t;
        if (xQueueReceive(board_can_rx_queue(), &item, pdMS_TO_TICKS(5)) == pdTRUE) {
            t = am_now_ms();
            if (!item.frame.ext && !item.frame.rtr) {
                tc_frame_t f = {.id = item.frame.id, .dlc = item.frame.dlc};
                memcpy(f.data, item.frame.data, sizeof(f.data));
                handle_frame(&l, &f, t);
            }
        }
        t = am_now_ms();
        medianav_key_tick(t);
        poll_step(&l, t);
        record_screen(&l, t);
        housekeeping(&l, t);
        if (medianav_key_bridge_requested()) {
            restart_for_bridge(&l);
        }
        if (tn_restart_now(atomic_load(&am_settings_restart) || atomic_load(&am_update_restart), atomic_load(&am_park),
                           am_capturing)) {
            restart_for_nas();
        }
        if (atomic_load(&am_park)) {
            if (am_capturing) {
                capture_end(&l); /* last sector handed back: nothing lost */
            }
            board_can_close();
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
    machine_park();
    wait_parked(&am_net_parked, PARK_NET_TIMEOUT_MS);
    board_wifi_stop(); /* even if the upload did not finish: it resumes on the next wake-up */
    medianav_key_park();
}

void auto_mode_start(const auto_config_t *cfg)
{
    am_cfg = *cfg;
    am_boot_id = board_random();
    wake_log_open(am_boot_id, reset_info_name()); /* before the network task, which reports it */
    medianav_key_start(); /* first: the head unit sees the key as early as possible */
    psa_crypto_init();
    machine_start(false);
    tc_poll_plan_t plan;
    bool plan_from_nas = poll_plan_load(&plan);
    tc_poll_init(&am_poll, &plan);
    archive_start();
    machine_fault(!archive_accepting());
    xTaskCreatePinnedToCore(logger_task, "logger", 6144, NULL, LOGGER_PRIORITY, NULL, 1);
    auto_net_start(&plan, plan_from_nas);
}
