/*
 * Network task of the standalone recorder: joins the strongest visible network of its list (the known Wi-Fi networks
 * and the phone hotspot, treated alike) and reaches the NAS through Tailscale.
 * Then sends the archive sector by sector, takes the poll list and the settings, and posts the board status. Never
 * touches the CAN: it only reads the archive, under lock.
 */
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "archive.h"
#include "auto_mode_internal.h"
#include "cpu_load.h"
#include "esp_attr.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "medianav_key.h"
#include "nas_config.h"
#include "ota.h"
#include "poll_plan.h"
#include "psa/crypto.h"
#include "reset_info.h"
#include "sleep_mode.h"
#include "status_led.h"
#include "tailnet.h"
#include "tcarchive.h"
#include "tripcore.h"
#include "tripheap.h"

#define WIFI_TIMEOUT_MS 15000
#define NET_TICK_MS 1000u
#define SCAN_MAX_AP 32
#define NET_PRIORITY 4
#define TAILNET_TIMEOUT_MS 45000u
#define STATUS_PERIOD_MS 30000u  /* status to the NAS during a long connection */
#define LINK_MAX_FAILS 5u
#define SEND_PAUSE_MS 1000u /* nothing went out: pause before the next attempt */
#define ARCHIVE_HTTP_TIMEOUT_MS 20000
#define ARCHIVE_RETRY_MS 600000u /* archive refused by the NAS: no connection for it alone before this delay */
/* Through the tunnel: 64 KB per upload, so that a slow mobile link (3.2 KB/s at least) fits in
 * ARCHIVE_HTTP_TIMEOUT_MS. */
#define ARCHIVE_CHUNK_TAILNET 16u

static EventGroupHandle_t s_wifi_events;
#define WIFI_GOT_IP BIT0
#define WIFI_FAILED BIT1

/* Poll list in use, as the NAS knows it: network task only, after boot. */
static char s_plan_etag[TC_POLL_ETAG_SIZE];
static char s_plan_version[TC_POLL_VERSION_SIZE];
static bool s_plan_from_nas; /* list received from the NAS or confirmed by it (304) */

/* Internal RAM report (tripheap.h): network task only. Refused allocations: written by the allocator's callback, from
 * any task and possibly with the flash cache off, read by the network task. */
static th_t s_heap;
static const char *s_ssid = ""; /* network of the connection in progress (status field `ssid`) */
static bool s_status_posted;    /* a status reached the NAS since boot, whatever its answer; network task only */
static uint32_t s_refused, s_refused_size, s_refused_caps;
static const char *volatile s_refused_in;

static IRAM_ATTR void on_alloc_failed(size_t size, uint32_t caps, const char *function_name)
{
    s_refused_size = (uint32_t)size;
    s_refused_caps = caps;
    s_refused_in = function_name;
    __atomic_fetch_add(&s_refused, 1u, __ATOMIC_RELAXED);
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

/* Networks to join (tcfg_link_list): network task only, after boot. */
static const auto_network_t *s_links[TN_MAX_LINKS];
static const char *s_ssids[TN_MAX_LINKS];
static size_t s_link_count;
static uint64_t s_retry_at[TN_MAX_LINKS]; /* each network set aside until then after a failed session (TN_RETRY_MS) */
/* The last scan that worked: when, and whether it found a known network, set aside or not (tn_hold_between). A
 * failed scan changes neither: it says nothing about the networks in reach. */
static bool s_seen;
static uint64_t s_seen_scan_ms;
static size_t s_probe_cursor;

/* Index in s_links of the strongest visible network not set aside, -1 if none. */
static int scan_best(const bool *aside)
{
    static wifi_ap_record_t records[SCAN_MAX_AP];
    static tn_ap_t aps[SCAN_MAX_AP];
    wifi_scan_config_t scan = {.show_hidden = false};
    uint16_t count = SCAN_MAX_AP;
    if (esp_wifi_scan_start(&scan, true) != ESP_OK || esp_wifi_scan_get_ap_records(&count, records) != ESP_OK) {
        return -1;
    }
    s_seen_scan_ms = am_now_ms();
    for (uint16_t i = 0; i < count; i++) {
        memcpy(aps[i].ssid, records[i].ssid, TN_SSID_SIZE);
        aps[i].ssid[TN_SSID_SIZE - 1] = '\0';
        aps[i].rssi = records[i].rssi;
    }
    int best = tn_pick_network(s_ssids, s_link_count, aps, count, aside);
    s_seen = best >= 0 || tn_pick_network(s_ssids, s_link_count, aps, count, NULL) >= 0;
    int probe = -1;
    if (best < 0) {
        probe = tn_probe_next(s_ssids, s_link_count, aps, count, aside, &s_probe_cursor);
    }
    if (probe >= 0) {
        /* An iPhone may only answer a probe request that names it. */
        wifi_scan_config_t directed = {.ssid = (uint8_t *)s_ssids[probe]};
        uint16_t found = 0;
        if (esp_wifi_scan_start(&directed, true) == ESP_OK && esp_wifi_scan_get_ap_num(&found) == ESP_OK &&
            found > 0) {
            best = probe;
            s_seen = true;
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

/* The network rule (tn_net_allowed) applied to the board as it is now. */
static bool net_allowed_now(void)
{
    tn_inputs_t in = {.capturing = am_capturing, .key_in_use = medianav_key_in_use()};
    return tn_net_allowed(&in);
}

static bool s_gate_refused; /* client_for refused a request since the flag was last cleared; network task only */

/* Every HTTP request to the NAS goes through here: none once a capture has started (tn_net_allowed). NULL as for a
 * client that could not be made, with s_gate_refused set so that the caller does not count it as a failure. */
static esp_http_client_handle_t client_for(const char *path, esp_http_client_method_t method)
{
    if (!net_allowed_now()) {
        s_gate_refused = true;
        return NULL;
    }
    char url[256];
    snprintf(url, sizeof(url), "%s%s", am_cfg.ts_url, path);
    esp_http_client_config_t hc = {.url = url, .method = method, .timeout_ms = 15000};
    esp_http_client_handle_t c = esp_http_client_init(&hc);
    if (c != NULL) {
        char auth[100];
        snprintf(auth, sizeof(auth), "Bearer %s", am_cfg.token);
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
        !atomic_load(&am_time_known)) {
        am_time_offset_ms = unix_ms - am_now_ms();
        atomic_store(&am_time_known, true);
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
             card, first, n, hex, am_boot_id, am_now_ms());
    esp_http_client_handle_t c = client_for(path, HTTP_METHOD_PUT);
    if (c == NULL) {
        return TN_ACK_ERROR;
    }
    esp_http_client_set_timeout_ms(c, ARCHIVE_HTTP_TIMEOUT_MS);
    /* The body in one write: within one send(), lwIP refills the TCP send buffer at every acknowledgement, while
     * before each write esp_transport waits on select(), which reports the socket writable only once half the buffer
     * is free. A send() cut by the socket timeout returns what it queued, and esp_http_client_write carries on. */
    /* Which step failed tells the network from the NAS: no connection, a body cut on the way, or a NAS that took the
     * body and never answered. */
    const char *failed = NULL;
    int status = -1;
    if (esp_http_client_open(c, (int)bytes) != ESP_OK) {
        failed = "archive: NAS not reached";
    } else if (esp_http_client_write(c, (const char *)s_arc_chunk, (int)bytes) != (int)bytes) {
        failed = "archive: upload cut";
    } else if (esp_http_client_fetch_headers(c) < 0) {
        failed = "archive: no answer from the NAS";
    } else {
        status = esp_http_client_get_status_code(c);
        esp_http_client_read(c, reply, sizeof(reply) - 1);
    }
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    if (failed != NULL) {
        am_stats.archive_fail++;
        am_note_error(failed);
        return TN_ACK_ERROR;
    }
    if (!tn_parse_archive_ack(status, reply, hex, first + n)) {
        am_stats.archive_fail++;
        am_note_error("archive refused by the NAS");
        return TN_ACK_REFUSED;
    }
    ota_confirm(); /* the NAS accepted the token and the sectors: this image works */
    if (!archive_mark_sent(card, first + n)) {
        am_note_error("archive: upload not recorded"); /* sent again later, the NAS will recognise what it already has */
    }
    am_stats.archive_ok++;
    *sent = n;
    return TN_ACK_OK;
}

/* True if the link held. A refusal from the NAS postpones the archive without counting as a link failure. */
static bool archive_send(uint32_t *sent)
{
    tn_ack_t ack = archive_step(ARCHIVE_CHUNK_TAILNET, sent);
    if (ack == TN_ACK_REFUSED) {
        s_arc_retry_at = am_now_ms() + ARCHIVE_RETRY_MS;
    }
    return ack != TN_ACK_ERROR;
}

/* ------------------------------------------------------------------------------------------- poll list ---- */

static char s_plan_text[TC_POLL_PLAN_MAX_TEXT + 1]; /* network task only */

/* NAS list, if it changed: kept in NVS, then handed to the recorder. A NAS that does not serve one (old, or list
 * refused) leaves the board on its own. */
static void fetch_plan(void)
{
    if (atomic_load(&am_plan_new)) {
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
        am_note_error("polling list refused");
        return;
    }
    if (strcmp(plan.etag, s_plan_etag) == 0) {
        s_plan_from_nas = true;
        return;
    }
    if (!poll_plan_save(s_plan_text, (size_t)len)) {
        am_note_error("polling list not stored"); /* served anyway until the next boot */
    }
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan.etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan.version);
    s_plan_from_nas = true;
    am_plan_next = plan;
    atomic_store(&am_plan_new, true);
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
    if (status == 200 || status == 304) {
        ota_confirm(); /* the NAS accepted the token: this image works */
    }
    if (status != 200) {
        return; /* 304: unchanged; 404: no settings on the NAS; otherwise, try again on the next connection */
    }
    static tcfg_t cfg;
    if (len != length || !tcfg_parse(s_config_text, (size_t)len, &cfg)) {
        am_note_error("NAS settings refused");
        return;
    }
    if (strcmp(cfg.etag, s_config_stored) == 0) {
        return;
    }
    if (!nas_config_save(s_config_text, (size_t)len)) {
        am_note_error("NAS settings not stored");
        return;
    }
    snprintf(s_config_stored, sizeof(s_config_stored), "%s", cfg.etag);
}

/* Settings kept in NVS but not in use: the board restarts to apply them, without waiting for the end of the upload
 * (it resumes after the restart); the recorder holds the restart while a capture runs. True if the restart is
 * requested. */
static bool settings_restart_due(void)
{
    switch (tcfg_restart_check(am_cfg.config_etag, s_config_stored, reset_info_settings_etag())) {
    case TCFG_RESTART_NOW:
        snprintf(am_settings_restart_etag, sizeof(am_settings_restart_etag), "%s", s_config_stored);
        atomic_store(&am_settings_restart, true);
        return true;
    case TCFG_RESTART_STUCK:
        am_note_error("NAS settings not applied");
        return false;
    default:
        return false;
    }
}

/* --------------------------------------------------------------------------------------------- status ---- */

/* `progress`: JSON fields of the upload in progress (see boardstatus.py), empty otherwise. Network task only. */
static void post_status(const char *progress)
{
    /* In PSRAM: only this task touches them, never with the flash cache off. */
    static EXT_RAM_BSS_ATTR char body[3776], archive[640], reset[256], ota[160], key[448], sleep[192], heap[256],
        cpu[512], ssid[TN_SSID_JSON_SIZE];
    archive_status_json(archive, sizeof(archive));
    if (reset_info_json(reset, sizeof(reset)) == 0) {
        reset[0] = '\0';
    }
    if (ota_status_json(ota, sizeof(ota)) == 0) {
        ota[0] = '\0';
    }
    medianav_key_status_json(key, sizeof(key));
    sleep_mode_status_json(sleep, sizeof(sleep));
    th_sample_t mem = {
        .free = (uint32_t)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
        .reported_min = (uint32_t)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
        .largest = (uint32_t)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL),
        .refused = __atomic_load_n(&s_refused, __ATOMIC_RELAXED),
        .refused_size = s_refused_size,
        .refused_caps = s_refused_caps,
        .refused_in = s_refused_in,
    };
    th_json(heap, sizeof(heap), &s_heap, &mem);
    cpu_load_status_json(cpu, sizeof(cpu));
    tn_ssid_json(ssid, sizeof(ssid), s_ssid);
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
                     "%s%s%s%s%s%s%s"
                     ",\"rssi\":%d,\"ssid\":%s,\"relay\":%u,\"time_known\":%s,\"last_error\":\"%s\"%s}",
                     FW_VERSION, s_plan_version, s_plan_etag, s_plan_from_nas ? "nas" : "firmware", am_cfg.config_etag,
                     s_config_stored, am_boot_id,
                     am_now_ms(), am_cfg.poll ? "poll" : "listen", am_stats.frames,
                     am_stats.captures, am_stats.rx_dropped, am_stats.bus_off, am_poll.requests, am_poll.answers,
                     am_poll.timeouts, am_poll.refused, am_stats.archive_lost, am_stats.archive_ok, am_stats.archive_fail,
                     archive, reset, ota, key, sleep, heap, cpu, rssi, ssid, (unsigned)tailnet_relay(),
                     atomic_load(&am_time_known) ? "true" : "false", am_stats.last_error, progress);
    esp_http_client_handle_t c = client_for("/api/device", HTTP_METHOD_POST);
    if (c == NULL) {
        return;
    }
    esp_http_client_set_header(c, "Content-Type", "application/json");
    esp_http_client_set_post_field(c, body, n < (int)sizeof(body) ? n : (int)sizeof(body) - 1);
    if (esp_http_client_perform(c) == ESP_OK) {
        s_status_posted = true;
        if (esp_http_client_get_status_code(c) == 200) {
            ota_confirm(); /* the NAS accepted the token: this image works */
        }
    }
    esp_http_client_cleanup(c);
}

/* ------------------------------------------------------------------------------------------- connection ---- */

/* While the link holds and no capture runs: the archive, from the oldest sector to the newest. True if the link did
 * not fail. */
static bool drain(bool image_waiting)
{
    uint32_t fails = 0, done = 0, total = 0;
    uint64_t status_at = 0;
    while (!(xEventGroupGetBits(s_wifi_events) & WIFI_FAILED) && fails < LINK_MAX_FAILS && !atomic_load(&am_park) &&
           net_allowed_now()) {
        uint64_t t = am_now_ms();
        uint32_t waiting = archive_waiting(t), sent = 0;
        bool ok = true;
        sleep_mode_hold(tn_hold_sleep(image_waiting, waiting));
        if (waiting > 0) {
            total = done + waiting > total ? done + waiting : total;
            status_led_net(TN_LED_SENDING);
            if (t - status_at >= STATUS_PERIOD_MS) {
                char progress[96];
                snprintf(progress, sizeof(progress),
                         ",\"state\":\"uploading\",\"upload_done\":%" PRIu32 ",\"upload_total\":%" PRIu32, done,
                         total);
                status_at = t;
                post_status(progress);
            }
            if (!net_allowed_now()) {
                break; /* a capture started during the status */
            }
            s_gate_refused = false;
            ok = archive_send(&sent);
            done += sent;
        } else {
            status_led_net(TN_LED_SYNCED); /* without waiting for the end of the connection */
            post_status("");
            /* Nothing to send, no capture: a firmware image. */
            if (net_allowed_now() && ota_check(client_for, net_allowed_now)) {
                atomic_store(&am_update_restart, true);
            }
            if (net_allowed_now()) {
                post_status(""); /* the outcome of that check, without waiting for the next connection */
            }
            return true;
        }
        if (!ok && s_gate_refused) {
            break; /* a capture started: not a link failure */
        }
        fails = ok ? 0 : fails + 1;
        if (!ok) {
            tailnet_wake(am_cfg.ts_url); /* tunnel dropped: a plain connect() would return EHOSTUNREACH */
        }
        if (sent == 0) {
            vTaskDelay(pdMS_TO_TICKS(SEND_PAUSE_MS));
        }
    }
    if (fails >= LINK_MAX_FAILS) {
        am_note_error("upload interrupted");
        return false;
    }
    return true; /* link lost or a capture started: the archive waits for the next link */
}

/* One connection, to a network of the list, then through Tailscale. False if the network, the tunnel or the NAS
 * failed. */
static bool link_session(const auto_network_t *net)
{
    /* Internal RAM watched over the whole connection, from the Wi-Fi association to the disconnection. */
    th_link_start(&s_heap, (uint32_t)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    heap_caps_monitor_local_minimum_free_size_start();
    s_ssid = net->ssid;
    cpu_load_set_link(true);
    /* Each step only if no capture started during the one before: a capture stops the session, not as a failure. */
    bool ok = wifi_connect(net);
    if (!ok) {
        am_note_error("Wi-Fi unreachable");
    }
    if (ok && net_allowed_now() && !(ok = tailnet_start(am_cfg.ts_key, am_cfg.ts_url, TAILNET_TIMEOUT_MS))) {
        am_note_error(tailnet_error());
    }
    s_gate_refused = false;
    if (ok && net_allowed_now() && !sync_time()) {
        ok = s_gate_refused; /* a capture started: not a failure */
        if (!ok) {
            am_note_error("NAS unreachable");
        }
    }
    if (ok && net_allowed_now()) {
        fetch_plan();
        fetch_config();
        /* An image to install holds sleep back while this link lasts, as do sectors left to send (tn_hold_sleep). */
        bool image_waiting = ota_peek(client_for);
        if (!settings_restart_due()) {
            ok = drain(image_waiting);
        }
    }
    /* The hold is not released here: the network task sets it again at its next tick (tn_hold_between), and a
     * release in between would let the board sleep before a second attempt. */
    tailnet_stop();
    esp_wifi_disconnect();
    th_link_end(&s_heap, (uint32_t)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL));
    heap_caps_monitor_local_minimum_free_size_stop();
    cpu_load_set_link(false);
    return ok;
}

static void net_task(void *arg)
{
    (void)arg;
    wifi_init();
    tn_t net;
    tn_init(&net);
    bool status_due = true; /* one status after each boot, even without a capture */
    bool configured = am_cfg.net_count > 0 && am_cfg.ts_key[0] != '\0' && am_cfg.ts_url[0] != '\0';
    s_link_count = tcfg_link_list(am_cfg.net, am_cfg.net_count, &am_cfg.hotspot, s_links);
    for (size_t i = 0; i < s_link_count; i++) {
        s_ssids[i] = s_links[i]->ssid;
    }
    s_arc_chunk = heap_caps_malloc((size_t)ARCHIVE_CHUNK_SECTORS * TA_SECTOR_SIZE, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (s_arc_chunk == NULL) {
        am_note_error("no memory for the upload");
    }
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(NET_TICK_MS));
        if (atomic_load(&am_park)) {
            esp_wifi_stop();
            atomic_store(&am_net_parked, true);
            vTaskSuspend(NULL);
        }
        if (atomic_load(&am_settings_restart) || atomic_load(&am_update_restart)) {
            continue; /* the recorder restarts the board */
        }
        uint64_t t = am_now_ms();
        if (atomic_exchange(&am_capture_closed, false)) {
            tn_scan_request(&net);
        }
        status_led_fault(!archive_accepting());
        uint32_t unsent = archive_waiting(t);
        sleep_mode_hold(tn_hold_between(unsent, s_seen, s_retry_at, s_link_count, s_seen_scan_ms));
        tn_inputs_t in = {
            .unsent = unsent,
            .capturing = am_capturing,
            .time_known = atomic_load(&am_time_known),
            .status_due = status_due,
            .configured = configured,
            .key_in_use = medianav_key_in_use(),
        };
        status_led_net(configured && in.unsent > 0 ? TN_LED_WAITING : TN_LED_SYNCED);
        if (!tn_scan_due(&net, &in, t)) {
            continue;
        }
        bool aside[TN_MAX_LINKS];
        for (size_t i = 0; i < s_link_count; i++) {
            aside[i] = t < s_retry_at[i];
        }
        cpu_load_set_link(true); /* the scan is network activity too; link_session clears it */
        int best = scan_best(aside);
        tn_scan_done(&net, am_now_ms());
        if (best < 0 || !net_allowed_now()) { /* or a capture started during the scan */
            cpu_load_set_link(false);
            continue;
        }
        /* Held from the start of the session, as during the upload (drain): association and tunnel setup take up to
         * a minute, and the hold between sessions may already have been released for a network that a scan only
         * finds when probed. */
        sleep_mode_hold(tn_hold_sleep(false, archive_waiting(am_now_ms())));
        if (link_session(s_links[best])) {
            status_due = tn_status_still_due(status_due, s_status_posted);
        } else {
            s_retry_at[best] = am_now_ms() + TN_RETRY_MS;
        }
    }
}

void auto_net_start(const tc_poll_plan_t *plan, bool plan_from_nas)
{
    s_plan_from_nas = plan_from_nas;
    snprintf(s_config_stored, sizeof(s_config_stored), "%s", am_cfg.config_etag);
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan->etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan->version);
    th_init(&s_heap);
    heap_caps_register_failed_alloc_callback(on_alloc_failed);
    xTaskCreatePinnedToCore(net_task, "net", 8192, NULL, NET_PRIORITY, NULL, 0);
}
