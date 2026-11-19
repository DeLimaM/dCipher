/*
 * Standalone recorder: the board, alone on the OBD port, is only a buffer towards the NAS. The whole bus, unfiltered,
 * goes into the archive (archive.h: the microSD, or the internal flash as a fallback), then to the NAS, from the oldest
 * sector to the newest, as soon as a link exists: a known network preferably, the phone hotspot otherwise. Power can
 * be cut at any time. Trips, signals and live view belong to the NAS, never to the board: changing that logic does not
 * require flashing.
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
#include "board.h"
#include "can_node.h"
#include "driver/usb_serial_jtag.h"
#include "esp_attr.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_netif.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "nas_config.h"
#include "poll_plan.h"
#include "psa/crypto.h"
#include "reset_info.h"
#include "status_led.h"
#include "tailnet.h"
#include "tcarchive.h"
#include "tripcore.h"

#define WIFI_TIMEOUT_MS 15000
#define NET_TICK_MS 1000u
#define SCAN_MAX_AP 32
#define BENCH_TRIP_MS 90000u
/* Above all MicroLink tasks (7 at most), two of which run on the same core: their cryptography would freeze the
 * recorder. */
#define LOGGER_PRIORITY 8
#define TAILNET_TIMEOUT_MS 45000u
#define STATUS_PERIOD_MS 30000u  /* status to the NAS during a long connection */
#define LINK_MAX_FAILS 5u
#define HOTSPOT_RETRY_MS 120000u /* hotspot seen but unusable: do not block uploads over known networks */
#define PARK_NET_TIMEOUT_MS 60000u /* sleep: an upload in progress has up to 60 s to finish */
#define PARK_ARCHIVE_TIMEOUT_MS 5000u
#define ARCHIVE_HTTP_TIMEOUT_MS 20000
#define ARCHIVE_RETRY_MS 600000u /* archive refused by the NAS: no connection for it alone before this delay */
#define ARCHIVE_WRITE_SLICE 4096u
/* Over the hotspot: 64 KB per upload, so that a slow mobile link (3.2 KB/s at least) fits in
 * ARCHIVE_HTTP_TIMEOUT_MS. */
#define ARCHIVE_CHUNK_TAILNET 16u

static auto_config_t s_cfg;
static bool s_watch_host;
static bool s_host_armed;
/* Restart for a computer: RTC memory survives a software reset, not a power cut (arbitrary content on a cold boot,
 * hence the magic value). */
#define HOST_RESTART_MAGIC 0x484F5354u /* "HOST" */
static RTC_NOINIT_ATTR uint32_t s_host_restart;
/* Sleep (auto_mode_park): each task stops by itself at a safe point, outside the archive lock. */
static atomic_bool s_park, s_logger_parked, s_net_parked;
/* New NAS settings to apply: raised by the network task, the recorder restarts the board (restart_for_settings). */
static atomic_bool s_settings_restart;
static char s_settings_restart_etag[TCFG_ETAG_SIZE]; /* written before s_settings_restart is raised */
static uint32_t s_boot_id;
static volatile bool s_capturing;
static atomic_bool s_capture_closed;
static atomic_bool s_time_known;
static uint64_t s_time_offset_ms; /* written only once, before s_time_known */
static atomic_uint s_capture_started_ms;
static const char *s_base_url; /* NAS: local address, or on the tailnet while on the hotspot */
static EventGroupHandle_t s_wifi_events;
#define WIFI_GOT_IP BIT0
#define WIFI_FAILED BIT1

/* Counters sent to the NAS with the board status (no console on this setup). */
static struct {
    uint32_t frames, captures, rx_dropped, bus_off;
    uint32_t archive_lost, archive_ok, archive_fail; /* records lost for lack of a buffer, archive uploads */
    char last_error[64];
} s_stats;

/* Poll list: the boot one (NVS or compiled in), then those sent by the NAS. The network task drops one into
 * s_plan_next and raises s_plan_new; the recorder takes it between two requests and clears the flag.
 * s_plan_etag and s_plan_version are only used by the network task, after boot. */
static tc_poll_t s_poll; /* recorder only */
static tc_poll_plan_t s_plan_next;
static atomic_bool s_plan_new;
static char s_plan_etag[TC_POLL_ETAG_SIZE];
static char s_plan_version[TC_POLL_VERSION_SIZE];
static bool s_plan_from_nas; /* list received from the NAS or confirmed by it (304): network task, and boot */

static uint64_t now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

static void note_error(const char *msg)
{
    snprintf(s_stats.last_error, sizeof(s_stats.last_error), "%s", msg);
}

/* ------------------------------------------------------------ settings ---- */

static void read_str(nvs_handle_t h, const char *key, char *out, size_t size)
{
    size_t len = size;
    if (nvs_get_str(h, key, out, &len) != ESP_OK) {
        out[0] = '\0';
    }
}

/* Last settings received from the NAS, on top of the bootstrap: extra networks, hotspot and Tailscale, polling off. */
static void apply_nas_config(auto_config_t *cfg)
{
    static tcfg_t nas;
    if (!nas_config_load(&nas)) {
        return;
    }
    cfg->net_count = tcfg_merge_networks(cfg->net, cfg->net_count, nas.net, nas.net_count);
    if (nas.has_hotspot) {
        cfg->hotspot = nas.hotspot;
        snprintf(cfg->ts_url, sizeof(cfg->ts_url), "%s", nas.ts_url);
        snprintf(cfg->ts_key, sizeof(cfg->ts_key), "%s", nas.ts_key);
    }
    cfg->poll = tcfg_poll_allowed(cfg->poll, nas.poll);
    snprintf(cfg->config_etag, sizeof(cfg->config_etag), "%s", nas.etag);
}

void auto_config_load(auto_config_t *cfg)
{
    memset(cfg, 0, sizeof(*cfg));
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    nvs_handle_t h;
    if (nvs_open("voiture", NVS_READONLY, &h) != ESP_OK) {
        return; /* not set yet: records, does not upload, does not transmit */
    }
    for (size_t i = 0; i < TN_MAX_NETWORKS; i++) {
        char ssid_key[8] = "ssid", pass_key[8] = "pass"; /* the first network keeps the original keys */
        if (i > 0) {
            snprintf(ssid_key, sizeof(ssid_key), "ssid%u", (unsigned)i);
            snprintf(pass_key, sizeof(pass_key), "pass%u", (unsigned)i);
        }
        auto_network_t *net = &cfg->net[cfg->net_count];
        read_str(h, ssid_key, net->ssid, sizeof(net->ssid));
        read_str(h, pass_key, net->pass, sizeof(net->pass));
        if (net->ssid[0] != '\0') {
            cfg->net_count++;
        }
    }
    read_str(h, "url", cfg->url, sizeof(cfg->url));
    read_str(h, "token", cfg->token, sizeof(cfg->token));
    read_str(h, "hs_ssid", cfg->hotspot.ssid, sizeof(cfg->hotspot.ssid));
    read_str(h, "hs_pass", cfg->hotspot.pass, sizeof(cfg->hotspot.pass));
    read_str(h, "ts_key", cfg->ts_key, sizeof(cfg->ts_key));
    read_str(h, "ts_url", cfg->ts_url, sizeof(cfg->ts_url));
    uint8_t v = 0;
    cfg->poll = nvs_get_u8(h, "poll", &v) == ESP_OK && v == 1;
    v = 0;
    cfg->bench = nvs_get_u8(h, "bench", &v) == ESP_OK && v == 1;
    nvs_close(h);
    apply_nas_config(cfg);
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
    return s_cfg.poll ? TC_MODE_POLL : TC_MODE_LISTEN;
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
    tc_encode_header(header, capture_mode(), s_boot_id, l->session, t, FW_VERSION);
    bool ok = ta_stream_append(&l->arc, header, sizeof(header));
    if (ok && lost > 0) {
        ok = ta_stream_append(&l->arc, rec, tc_encode_event(rec, 0, TC_EV_ARCHIVE_GAP, (const uint8_t *)&lost, 4));
        if (ok) {
            s_stats.archive_lost += lost;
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
    const tc_poll_entry_t *e = &s_poll.plan.entries[index];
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
    tc_poll_reset(&s_poll, t);
    s_stats.captures++;
    atomic_store(&s_capture_started_ms, (uint32_t)t);
    s_capturing = true;
    status_led_capturing(true);
}

static void capture_end(logger_t *l)
{
    if (l->arc_on) {
        ta_stream_end(&l->arc); /* last sector handed to the writer task */
    }
    l->session = 0;
    s_capturing = false;
    status_led_capturing(false);
    atomic_store(&s_capture_closed, true);
}

/* Computer plugged in: the last sector goes into the archive, the bus is released, then the board restarts. app_main
 * then sees the computer and picks the bridge; if it does not see it, the mark forbids a second attempt. */
static void restart_for_host(logger_t *l)
{
    if (s_capturing) {
        capture_end(l);
    }
    archive_park(PARK_ARCHIVE_TIMEOUT_MS);
    can_close();
    s_host_restart = HOST_RESTART_MAGIC;
    esp_restart();
}

/* NAS settings received over a known Wi-Fi: same tidy stop as for a computer, capture included (the NAS joins the two
 * halves of a trip cut by a restart), then the next boot reads them from NVS. */
static void restart_for_settings(logger_t *l)
{
    if (s_capturing) {
        capture_end(l);
    }
    archive_park(PARK_ARCHIVE_TIMEOUT_MS);
    if (!s_cfg.bench) {
        can_close();
    }
    reset_info_mark_settings(s_settings_restart_etag);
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
    if (!atomic_load(&s_plan_new) || s_poll.outstanding >= 0) {
        return;
    }
    tc_poll_init(&s_poll, &s_plan_next);
    atomic_store(&s_plan_new, false);
    tc_poll_reset(&s_poll, t);
    tc_capture_set_engine(&l->capture, &s_poll.plan.engine);
}

static void handle_frame(logger_t *l, const tc_frame_t *f, uint64_t t)
{
    s_stats.frames++;
    if (tc_capture_frame(&l->capture, f, t) == TC_CAPTURE_STARTED) {
        capture_begin(l, t);
    }
    if (tc_capture_take_engine_restart(&l->capture)) {
        tc_poll_reset(&s_poll, t);
    }
    if (s_cfg.poll) {
        int dropped;
        tc_poll_response(&s_poll, f, t, &dropped);
        if (dropped >= 0) {
            record_dropped_signal(l, t, dropped);
        }
    }
    record_frame(l, f, t);
}

static void poll_step(logger_t *l, uint64_t t)
{
    take_new_plan(l, t);
    if (!s_cfg.poll || s_cfg.bench || !l->capture.capturing || !l->capture.running) {
        return;
    }
    if (can_bus_off()) {
        if (!l->bus_off_noted) {
            l->bus_off_noted = true;
            s_stats.bus_off++;
            record_event(l, t, TC_EV_BUS_OFF, NULL, 0); /* no transmission at all until restart */
        }
        return;
    }
    if (!can_error_active()) {
        return; /* errors on the bus: stay silent, keep listening */
    }
    tc_frame_t req;
    int dropped;
    if (tc_poll_next(&s_poll, t, &req, &dropped)) {
        slcan_frame_t f = {.id = req.id, .dlc = req.dlc};
        memcpy(f.data, req.data, sizeof(f.data));
        if (!can_transmit(&f)) {
            note_error("requête non émise");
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
    if (l->capture.capturing && !l->anchor_written && atomic_load(&s_time_known) && ready(l, t)) {
        l->anchor_written =
            ta_stream_append(&l->arc, rec, tc_encode_time_anchor(rec, delay_since(l, t), t + s_time_offset_ms));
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
            s_stats.rx_dropped += n;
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
    tc_capture_set_engine(&l.capture, &s_poll.plan.engine);
    l.arc_on = archive_stream_init(&l.arc);
    if (!l.arc_on) {
        note_error("archive indisponible");
    }
    uint64_t bench_start = now_ms() + 1000; /* before Wi-Fi, like an engine already running */
    if (!s_cfg.bench && !can_open(s_cfg.poll ? SLCAN_MODE_NORMAL : SLCAN_MODE_LISTEN_ONLY)) {
        note_error("ouverture du CAN impossible");
    }
    rx_item_t item;
    for (;;) {
        uint64_t t;
        if (s_cfg.bench) {
            tc_frame_t f;
            vTaskDelay(1);
            t = now_ms();
            if (bench_frame(bench_start, t, &f)) {
                handle_frame(&l, &f, t);
            }
        } else if (xQueueReceive(can_rx_queue(), &item, pdMS_TO_TICKS(5)) == pdTRUE) {
            t = now_ms();
            if (!item.frame.ext && !item.frame.rtr) {
                tc_frame_t f = {.id = item.frame.id, .dlc = item.frame.dlc};
                memcpy(f.data, item.frame.data, sizeof(f.data));
                handle_frame(&l, &f, t);
            }
        }
        t = now_ms();
        poll_step(&l, t);
        housekeeping(&l, t);
        if (tn_host_switch_due(&host, usb_serial_jtag_is_connected(), t)) {
            restart_for_host(&l);
        }
        if (atomic_load(&s_settings_restart) && !atomic_load(&s_park)) {
            restart_for_settings(&l); /* going to sleep instead: the wake-up restarts the board anyway */
        }
        if (atomic_load(&s_park)) {
            if (s_capturing) {
                capture_end(&l); /* last sector handed back: nothing lost */
            }
            if (!s_cfg.bench) {
                can_close();
            }
            atomic_store(&s_logger_parked, true);
            vTaskSuspend(NULL);
        }
    }
}

/* -------------------------------------------------------------- Wi-Fi ---- */

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    (void)arg;
    (void)data;
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupSetBits(s_wifi_events, WIFI_FAILED);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(s_wifi_events, WIFI_GOT_IP);
    }
}

static void wifi_init(void)
{
    s_wifi_events = xEventGroupCreate();
    esp_netif_init();
    esp_event_loop_create_default();
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    esp_wifi_init(&init);
    esp_wifi_set_storage(WIFI_STORAGE_RAM);
    esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, wifi_event, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL);
    esp_wifi_set_mode(WIFI_MODE_STA);
    esp_wifi_start();
}

static const char *s_known[TN_MAX_NETWORKS];
static bool s_hotspot_ready;
static uint64_t s_hotspot_retry_at;
static int s_switch_to_known = -1; /* seen while connected to the hotspot: join without waiting */

/* Index of the strongest known network, -1 if none is visible. Also tells whether the hotspot is there. */
static int scan_best(const char *const *known, bool *hotspot)
{
    static wifi_ap_record_t records[SCAN_MAX_AP];
    static tn_ap_t aps[SCAN_MAX_AP];
    wifi_scan_config_t scan = {.show_hidden = false};
    uint16_t count = SCAN_MAX_AP;
    *hotspot = false;
    if (esp_wifi_scan_start(&scan, true) != ESP_OK || esp_wifi_scan_get_ap_records(&count, records) != ESP_OK) {
        return -1;
    }
    for (uint16_t i = 0; i < count; i++) {
        memcpy(aps[i].ssid, records[i].ssid, TN_SSID_SIZE);
        aps[i].ssid[TN_SSID_SIZE - 1] = '\0';
        aps[i].rssi = records[i].rssi;
    }
    *hotspot = tn_ap_visible(s_cfg.hotspot.ssid, aps, count);
    int best = tn_pick_network(known, s_cfg.net_count, aps, count);
    if (!*hotspot && s_cfg.hotspot.ssid[0] != '\0' && s_capturing) {
        /* An iPhone may only answer a probe request that names it. */
        wifi_scan_config_t directed = {.ssid = (uint8_t *)s_cfg.hotspot.ssid};
        uint16_t found = 0;
        if (esp_wifi_scan_start(&directed, true) == ESP_OK && esp_wifi_scan_get_ap_num(&found) == ESP_OK) {
            *hotspot = found > 0;
        }
        esp_wifi_clear_ap_list();
    }
    return best;
}

static bool wifi_connect(const auto_network_t *net)
{
    wifi_config_t wc = {0};
    /* Wi-Fi fields without a mandatory terminating zero: bounded copy, no snprintf. */
    memcpy(wc.sta.ssid, net->ssid, strnlen(net->ssid, sizeof(wc.sta.ssid)));
    memcpy(wc.sta.password, net->pass, strnlen(net->pass, sizeof(wc.sta.password)));
    xEventGroupClearBits(s_wifi_events, WIFI_GOT_IP | WIFI_FAILED);
    esp_wifi_set_config(WIFI_IF_STA, &wc);
    if (esp_wifi_connect() != ESP_OK) {
        return false;
    }
    EventBits_t bits =
        xEventGroupWaitBits(s_wifi_events, WIFI_GOT_IP | WIFI_FAILED, pdFALSE, pdFALSE, pdMS_TO_TICKS(WIFI_TIMEOUT_MS));
    return (bits & WIFI_GOT_IP) != 0;
}


/* -------------------------------------------------------------- HTTP ---- */

static esp_http_client_handle_t client_for(const char *path, esp_http_client_method_t method)
{
    char url[256];
    snprintf(url, sizeof(url), "%s%s", s_base_url, path);
    esp_http_client_config_t hc = {.url = url, .method = method, .timeout_ms = 15000};
    esp_http_client_handle_t c = esp_http_client_init(&hc);
    if (c != NULL) {
        char auth[100];
        snprintf(auth, sizeof(auth), "Bearer %s", s_cfg.token);
        esp_http_client_set_header(c, "Authorization", auth);
    }
    return c;
}

/* Checks that the NAS answers, and takes the time from it once per boot. */
static bool sync_time(void)
{
    char reply[160] = {0};
    esp_http_client_handle_t c = client_for("/api/health", HTTP_METHOD_GET);
    if (c == NULL) {
        return false;
    }
    bool ok = esp_http_client_open(c, 0) == ESP_OK && esp_http_client_fetch_headers(c) >= 0 &&
              esp_http_client_get_status_code(c) == 200;
    uint64_t unix_ms;
    if (ok && esp_http_client_read(c, reply, sizeof(reply) - 1) > 0 && tn_parse_now_ms(reply, &unix_ms) &&
        !atomic_load(&s_time_known)) {
        s_time_offset_ms = unix_ms - now_ms();
        atomic_store(&s_time_known, true);
    }
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    return ok;
}


/* ---------------------------------------------------------------------------------------- archive upload ---- */

static uint8_t *s_arc_chunk; /* ARCHIVE_CHUNK_SECTORS sectors in PSRAM, network task only */
static uint64_t s_arc_retry_at;

/* Sectors to send now: 0 if the archive was refused recently. */
static uint32_t archive_waiting(uint64_t t)
{
    return s_arc_chunk != NULL && t >= s_arc_retry_at ? archive_unsent() : 0;
}

/*
 * One chunk of the archive: the raw sectors, in order, which the NAS checks one by one. It returns the hash of what
 * it received and the number of the next expected sector: the board marks them sent only after seeing them.
 * TN_ACK_REFUSED: the NAS answered without accepting, the link is not at fault. *sent: confirmed sectors.
 */
static tn_ack_t archive_step(uint32_t max_sectors, uint32_t *sent)
{
    *sent = 0;
    uint32_t card = 0, first = 0;
    uint32_t n = archive_read_chunk(s_arc_chunk, max_sectors, &card, &first);
    if (n == 0) {
        return TN_ACK_OK;
    }
    size_t bytes = (size_t)n * TA_SECTOR_SIZE;
    uint8_t digest[32];
    size_t digest_len;
    if (psa_hash_compute(PSA_ALG_SHA_256, s_arc_chunk, bytes, digest, sizeof(digest), &digest_len) != PSA_SUCCESS) {
        return TN_ACK_ERROR;
    }
    char hex[65], path[256], reply[256] = {0};
    for (int i = 0; i < 32; i++) {
        snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    }
    snprintf(path, sizeof(path),
             "/api/archive?card=%08" PRIx32 "&first=%" PRIu32 "&count=%" PRIu32 "&sha256=%s&boot=%" PRIu32
             "&uptime_ms=%" PRIu64,
             card, first, n, hex, s_boot_id, now_ms());
    esp_http_client_handle_t c = client_for(path, HTTP_METHOD_PUT);
    if (c == NULL) {
        return TN_ACK_ERROR;
    }
    esp_http_client_set_timeout_ms(c, ARCHIVE_HTTP_TIMEOUT_MS);
    bool ok = esp_http_client_open(c, (int)bytes) == ESP_OK;
    for (size_t off = 0; ok && off < bytes; off += ARCHIVE_WRITE_SLICE) {
        int len = (int)(bytes - off < ARCHIVE_WRITE_SLICE ? bytes - off : ARCHIVE_WRITE_SLICE);
        ok = esp_http_client_write(c, (const char *)s_arc_chunk + off, len) == len;
    }
    int status = -1;
    if (ok && esp_http_client_fetch_headers(c) >= 0) {
        status = esp_http_client_get_status_code(c);
        esp_http_client_read(c, reply, sizeof(reply) - 1);
    }
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    if (status < 0) {
        s_stats.archive_fail++;
        note_error("archive : envoi coupé");
        return TN_ACK_ERROR;
    }
    if (!tn_parse_archive_ack(status, reply, hex, first + n)) {
        s_stats.archive_fail++;
        note_error("archive refusée par le NAS");
        return TN_ACK_REFUSED;
    }
    if (!archive_mark_sent(card, first + n)) {
        note_error("archive : envoi non noté"); /* sent again later, the NAS will recognise what it already has */
    }
    s_stats.archive_ok++;
    *sent = n;
    return TN_ACK_OK;
}

/* True if the link held. A refusal from the NAS postpones the archive without counting as a link failure. */
static bool archive_send(bool via_tailnet, uint32_t *sent)
{
    tn_ack_t ack = archive_step(via_tailnet ? ARCHIVE_CHUNK_TAILNET : ARCHIVE_CHUNK_SECTORS, sent);
    if (ack == TN_ACK_REFUSED) {
        s_arc_retry_at = now_ms() + ARCHIVE_RETRY_MS;
    }
    return ack != TN_ACK_ERROR;
}

/* ------------------------------------------------------------------------------------------- poll list ---- */

static char s_plan_text[TC_POLL_PLAN_MAX_TEXT + 1]; /* network task only */

/* NAS list, if it changed: kept in NVS, then handed to the recorder. A NAS that does not serve one (old, or list
 * refused) leaves the board on its own. */
static void fetch_plan(void)
{
    if (atomic_load(&s_plan_new)) {
        return; /* the previous one has not been taken yet: try again on the next connection */
    }
    esp_http_client_handle_t c = client_for("/api/poll?format=text", HTTP_METHOD_GET);
    if (c == NULL) {
        return;
    }
    char etag[TC_POLL_ETAG_SIZE + 2];
    snprintf(etag, sizeof(etag), "\"%s\"", s_plan_etag);
    esp_http_client_set_header(c, "If-None-Match", etag);
    int len = 0;
    bool ok = esp_http_client_open(c, 0) == ESP_OK;
    int64_t length = ok ? esp_http_client_fetch_headers(c) : -1;
    int status = ok ? esp_http_client_get_status_code(c) : -1;
    if (status == 200 && length > 0 && length <= (int64_t)TC_POLL_PLAN_MAX_TEXT) {
        while (len < length) {
            int got = esp_http_client_read(c, s_plan_text + len, (int)length - len);
            if (got <= 0) {
                break;
            }
            len += got;
        }
    }
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    if (status < 0) {
        return;
    }
    if (status == 304) {
        s_plan_from_nas = true; /* the list in use is the NAS one, even if compiled into the firmware */
        return;
    }
    tc_poll_plan_t plan;
    if (status != 200 || len != length || !tc_poll_plan_parse(s_plan_text, (size_t)len, &plan)) {
        note_error("liste d'interrogation refusée");
        return;
    }
    if (strcmp(plan.etag, s_plan_etag) == 0) {
        s_plan_from_nas = true;
        return;
    }
    if (!poll_plan_save(s_plan_text, (size_t)len)) {
        note_error("liste d'interrogation non gardée"); /* served anyway until the next boot */
    }
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan.etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan.version);
    s_plan_from_nas = true;
    s_plan_next = plan;
    atomic_store(&s_plan_new, true);
}

/* -------------------------------------------------------------------------------------------- settings ---- */

static char s_config_text[TCFG_MAX_TEXT + 1]; /* network task only */
static char s_config_stored[TCFG_ETAG_SIZE];  /* settings kept in NVS, applied at the next boot */

/* NAS settings, if they changed: kept in NVS for the next boot (settings_restart_due decides whether it comes right
 * away). A NAS without settings (404) or with refused ones leaves the board as it is. */
static void fetch_config(void)
{
    esp_http_client_handle_t c = client_for("/api/config?format=text", HTTP_METHOD_GET);
    if (c == NULL) {
        return;
    }
    char etag[TCFG_ETAG_SIZE + 2];
    snprintf(etag, sizeof(etag), "\"%s\"", s_config_stored);
    esp_http_client_set_header(c, "If-None-Match", etag);
    int len = 0;
    bool ok = esp_http_client_open(c, 0) == ESP_OK;
    int64_t length = ok ? esp_http_client_fetch_headers(c) : -1;
    int status = ok ? esp_http_client_get_status_code(c) : -1;
    if (status == 200 && length > 0 && length <= (int64_t)TCFG_MAX_TEXT) {
        while (len < length) {
            int got = esp_http_client_read(c, s_config_text + len, (int)length - len);
            if (got <= 0) {
                break;
            }
            len += got;
        }
    }
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    if (status != 200) {
        return; /* 304: unchanged; 404: no settings on the NAS; otherwise, try again on the next connection */
    }
    static tcfg_t cfg;
    if (len != length || !tcfg_parse(s_config_text, (size_t)len, &cfg)) {
        note_error("réglages du NAS refusés");
        return;
    }
    if (strcmp(cfg.etag, s_config_stored) == 0) {
        return;
    }
    if (!nas_config_save(s_config_text, (size_t)len)) {
        note_error("réglages du NAS non gardés");
        return;
    }
    snprintf(s_config_stored, sizeof(s_config_stored), "%s", cfg.etag);
}

/* Settings kept in NVS but not in use: over a known Wi-Fi, the board restarts to apply them, without waiting for the
 * end of the capture or of the upload (both resume after the restart). Over the hotspot, they wait for the next boot.
 * True if the restart is requested. */
static bool settings_restart_due(bool via_tailnet)
{
    switch (tcfg_restart_check(s_cfg.config_etag, s_config_stored, reset_info_settings_etag(), !via_tailnet)) {
    case TCFG_RESTART_NOW:
        snprintf(s_settings_restart_etag, sizeof(s_settings_restart_etag), "%s", s_config_stored);
        atomic_store(&s_settings_restart, true);
        return true;
    case TCFG_RESTART_STUCK:
        note_error("réglages du NAS non appliqués");
        return false;
    default:
        return false;
    }
}

/* --------------------------------------------------------------------------------------------- status ---- */

/* `progress`: JSON fields of the upload in progress (see boardstatus.py), empty otherwise. Network task only. */
static void post_status(const char *progress)
{
    static char body[2048], archive[640], reset[256];
    archive_status_json(archive, sizeof(archive));
    if (reset_info_json(reset, sizeof(reset)) == 0) {
        reset[0] = '\0';
    }
    int rssi = 0;
    esp_wifi_sta_get_rssi(&rssi);
    int n = snprintf(body, sizeof(body),
                     "{\"firmware\":\"%s\",\"defs\":\"%s\",\"plan\":{\"etag\":\"%s\",\"source\":\"%s\"},"
                     "\"config\":{\"applied\":\"%s\",\"stored\":\"%s\"},\"boot\":%" PRIu32
                     ",\"uptime_ms\":%" PRIu64 ",\"mode\":\"%s\",\"frames\":%" PRIu32 ",\"captures\":%" PRIu32
                     ",\"rx_dropped\":%" PRIu32 ",\"bus_off\":%" PRIu32 ",\"poll\":{\"requests\":%" PRIu32
                     ",\"answers\":%" PRIu32 ",\"timeouts\":%" PRIu32 ",\"refused\":%" PRIu32
                     "},\"archive_lost\":%" PRIu32 ",\"archive_uploads_ok\":%" PRIu32
                     ",\"archive_uploads_failed\":%" PRIu32
                     "%s%s,\"rssi\":%d,\"time_known\":%s,\"last_error\":\"%s\"%s}",
                     FW_VERSION, s_plan_version, s_plan_etag, s_plan_from_nas ? "nas" : "firmware", s_cfg.config_etag,
                     s_config_stored, s_boot_id,
                     now_ms(), s_cfg.bench ? "bench" : s_cfg.poll ? "poll" : "listen", s_stats.frames,
                     s_stats.captures, s_stats.rx_dropped, s_stats.bus_off, s_poll.requests, s_poll.answers,
                     s_poll.timeouts, s_poll.refused, s_stats.archive_lost, s_stats.archive_ok, s_stats.archive_fail,
                     archive, reset, rssi, atomic_load(&s_time_known) ? "true" : "false", s_stats.last_error, progress);
    esp_http_client_handle_t c = client_for("/api/device", HTTP_METHOD_POST);
    if (c == NULL) {
        return;
    }
    esp_http_client_set_header(c, "Content-Type", "application/json");
    esp_http_client_set_post_field(c, body, n < (int)sizeof(body) ? n : (int)sizeof(body) - 1);
    esp_http_client_perform(c);
    esp_http_client_cleanup(c);
}

/* ------------------------------------------------------------------------------------------- connection ---- */

/* While the link holds: the archive, from the oldest sector to the newest, then following the current capture.
 * True if the link did not fail. */
static bool drain(bool via_tailnet)
{
    uint32_t fails = 0, done = 0, total = 0;
    uint64_t status_at = 0, known_checked_at = now_ms();
    while (!(xEventGroupGetBits(s_wifi_events) & WIFI_FAILED) && fails < LINK_MAX_FAILS && !atomic_load(&s_park)) {
        uint64_t t = now_ms();
        if (via_tailnet && tn_known_recheck_due(known_checked_at, t)) {
            bool hotspot;
            int best = scan_best(s_known, &hotspot);
            known_checked_at = now_ms();
            if (best >= 0) { /* a known network always comes first: join it right away */
                s_switch_to_known = best;
                return true;
            }
        }
        uint32_t waiting = archive_waiting(t), sent = 0;
        bool ok = true;
        if (waiting > 0) {
            total = done + waiting > total ? done + waiting : total;
            /* Nothing behind during a capture: live, not catching up. */
            bool behind = !s_capturing || waiting > ARCHIVE_CHUNK_SECTORS;
            status_led_net(behind ? TN_LED_SENDING : TN_LED_SYNCED);
            if (t - status_at >= STATUS_PERIOD_MS) {
                char progress[96];
                snprintf(progress, sizeof(progress),
                         ",\"state\":\"%s\",\"upload_done\":%" PRIu32 ",\"upload_total\":%" PRIu32,
                         behind ? "uploading" : "live", done, total);
                status_at = t;
                post_status(progress);
            }
            ok = archive_send(via_tailnet, &sent);
            done += sent;
        } else if (s_capturing) {
            status_led_net(TN_LED_SYNCED);
            if (t - status_at >= STATUS_PERIOD_MS) {
                status_at = t;
                post_status(",\"state\":\"live\"");
            }
        } else {
            status_led_net(TN_LED_SYNCED); /* without waiting for the end of the connection */
            post_status("");
            return true;
        }
        fails = ok ? 0 : fails + 1;
        if (!ok && via_tailnet) {
            tailnet_wake(s_cfg.ts_url); /* tunnel dropped: a plain connect() would return EHOSTUNREACH */
        }
        if (sent == 0 || archive_waiting(now_ms()) < ARCHIVE_CHUNK_TAILNET) {
            vTaskDelay(pdMS_TO_TICKS(TN_LIVE_PERIOD_MS)); /* up to date: let sectors pile up a little */
        }
    }
    if (fails >= LINK_MAX_FAILS) {
        note_error("envoi interrompu");
        return false;
    }
    return true; /* link lost: normal when driving away, the archive waits for the next one */
}

/* One connection, to the known Wi-Fi or to the hotspot (then through Tailscale). False if the network or the NAS
 * failed. */
static bool link_session(const auto_network_t *net, bool via_tailnet)
{
    bool ok = wifi_connect(net);
    if (!ok) {
        note_error(via_tailnet ? "partage de connexion injoignable" : "Wi-Fi injoignable");
    }
    if (ok && via_tailnet) {
        ok = tailnet_start(s_cfg.ts_key, s_cfg.ts_url, TAILNET_TIMEOUT_MS);
        if (ok) {
            s_base_url = s_cfg.ts_url;
        } else {
            note_error(tailnet_error());
        }
    }
    if (ok && !(ok = sync_time())) {
        note_error("NAS injoignable");
    }
    if (ok) {
        fetch_plan();
        fetch_config();
        if (!settings_restart_due(via_tailnet)) {
            ok = drain(via_tailnet);
        }
    }
    if (via_tailnet) {
        tailnet_stop();
        s_base_url = s_cfg.url;
    }
    esp_wifi_disconnect();
    return ok;
}

static void net_task(void *arg)
{
    (void)arg;
    wifi_init();
    for (size_t i = 0; i < s_cfg.net_count; i++) {
        s_known[i] = s_cfg.net[i].ssid;
    }
    tn_t net;
    tn_init(&net);
    bool status_due = true; /* one status after each boot, even without a capture */
    bool configured = s_cfg.net_count > 0 && s_cfg.url[0] != '\0';
    s_hotspot_ready = configured && tailnet_available() && s_cfg.hotspot.ssid[0] != '\0' && s_cfg.ts_key[0] != '\0' &&
                      s_cfg.ts_url[0] != '\0';
    s_base_url = s_cfg.url;
    s_arc_chunk = heap_caps_malloc((size_t)ARCHIVE_CHUNK_SECTORS * TA_SECTOR_SIZE, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (s_arc_chunk == NULL) {
        note_error("pas de mémoire pour l'envoi");
    }
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(NET_TICK_MS));
        if (atomic_load(&s_park)) {
            esp_wifi_stop();
            atomic_store(&s_net_parked, true);
            vTaskSuspend(NULL);
        }
        if (atomic_load(&s_settings_restart)) {
            continue; /* the recorder restarts the board */
        }
        uint64_t t = now_ms();
        if (atomic_exchange(&s_capture_closed, false)) {
            tn_scan_request(&net);
        }
        status_led_fault(!archive_accepting());
        tn_inputs_t in = {
            .unsent = archive_waiting(t),
            .capturing = s_capturing,
            .time_known = atomic_load(&s_time_known),
            .status_due = status_due,
            .configured = configured,
            .hotspot_ready = s_hotspot_ready && t >= s_hotspot_retry_at,
            .capture_elapsed_ms = (uint32_t)t - atomic_load(&s_capture_started_ms),
        };
        status_led_net(configured && in.unsent > 0 ? TN_LED_WAITING : TN_LED_SYNCED);
        bool hotspot = false;
        int best = s_switch_to_known;
        s_switch_to_known = -1;
        if (best < 0) {
            if (!tn_scan_due(&net, &in, t)) {
                continue;
            }
            best = scan_best(s_known, &hotspot);
            tn_scan_done(&net, now_ms());
        }
        tn_link_t link = tn_choose_link(&in, hotspot, best);
        if (link == TN_LINK_NONE) {
            continue;
        }
        bool via_hotspot = link == TN_LINK_HOTSPOT;
        if (link_session(via_hotspot ? &s_cfg.hotspot : &s_cfg.net[best], via_hotspot)) {
            status_due = false;
        } else if (via_hotspot) {
            s_hotspot_retry_at = now_ms() + HOTSPOT_RETRY_MS;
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
    atomic_store(&s_park, true);
    wait_parked(&s_logger_parked, 2000);
    archive_park(PARK_ARCHIVE_TIMEOUT_MS); /* last sectors of the capture on the board */
    status_led_park();
    wait_parked(&s_net_parked, PARK_NET_TIMEOUT_MS);
    esp_wifi_stop(); /* even if the upload did not finish: it resumes on the next wake-up */
}

void auto_mode_start(const auto_config_t *cfg, bool watch_host, bool host_armed)
{
    s_cfg = *cfg;
    s_watch_host = watch_host;
    s_host_armed = host_armed;
    s_boot_id = esp_random();
    psa_crypto_init();
    status_led_start(false);
    tc_poll_plan_t plan;
    s_plan_from_nas = poll_plan_load(&plan);
    snprintf(s_config_stored, sizeof(s_config_stored), "%s", s_cfg.config_etag);
    tc_poll_init(&s_poll, &plan);
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan.etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan.version);
    archive_start();
    status_led_fault(!archive_accepting());
    xTaskCreatePinnedToCore(logger_task, "logger", 6144, NULL, LOGGER_PRIORITY, NULL, 1);
    xTaskCreatePinnedToCore(net_task, "net", 8192, NULL, 4, NULL, 0);
}
