/*
 * Network task of the standalone recorder: joins the strongest known Wi-Fi, otherwise the phone hotspot, and reaches
 * the NAS through Tailscale on either one (directly, at the provisioned address, only when Tailscale is not set up).
 * Then sends the archive sector by sector, takes the poll list and the settings, and posts the board status. Never
 * touches the CAN: it only reads the archive, under lock.
 */
#include <inttypes.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#include "archive.h"
#include "auto_mode_internal.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/task.h"
#include "medianav_link.h"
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

#define WIFI_TIMEOUT_MS 15000
#define NET_TICK_MS 1000u
#define SCAN_MAX_AP 32
#define NET_PRIORITY 4
#define TAILNET_TIMEOUT_MS 45000u
#define STATUS_PERIOD_MS 30000u  /* status to the NAS during a long connection */
#define LINK_MAX_FAILS 5u
#define HOTSPOT_RETRY_MS 120000u /* hotspot seen but unusable: do not block uploads over known networks */
#define ARCHIVE_HTTP_TIMEOUT_MS 20000
#define ARCHIVE_RETRY_MS 600000u /* archive refused by the NAS: no connection for it alone before this delay */
/* Through the tunnel: 64 KB per upload, so that a slow mobile link (3.2 KB/s at least) fits in
 * ARCHIVE_HTTP_TIMEOUT_MS. */
#define ARCHIVE_CHUNK_TAILNET 16u

static const char *s_base_url; /* NAS: its tailnet address while the tunnel is up, the provisioned one otherwise */
static EventGroupHandle_t s_wifi_events;
#define WIFI_GOT_IP BIT0
#define WIFI_FAILED BIT1

/* Poll list in use, as the NAS knows it: network task only, after boot. */
static char s_plan_etag[TC_POLL_ETAG_SIZE];
static char s_plan_version[TC_POLL_VERSION_SIZE];
static bool s_plan_from_nas; /* list received from the NAS or confirmed by it (304) */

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
static bool s_tunnel_ready;  /* Tailscale built in and configured: every session goes through it */
static bool s_hotspot_ready; /* and a phone hotspot to join */
static uint64_t s_hotspot_retry_at;
static uint64_t s_known_retry_at; /* known networks set aside until then (TN_KNOWN_RETRY_MS) */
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
    *hotspot = tn_ap_visible(am_cfg.hotspot.ssid, aps, count);
    int best = tn_pick_network(known, am_cfg.net_count, aps, count);
    if (!*hotspot && am_cfg.hotspot.ssid[0] != '\0' && am_capturing) {
        /* An iPhone may only answer a probe request that names it. */
        wifi_scan_config_t directed = {.ssid = (uint8_t *)am_cfg.hotspot.ssid};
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
    bool ok = esp_http_client_open(c, (int)bytes) == ESP_OK &&
              esp_http_client_write(c, (const char *)s_arc_chunk, (int)bytes) == (int)bytes;
    int status = -1;
    if (ok && esp_http_client_fetch_headers(c) >= 0) {
        status = esp_http_client_get_status_code(c);
        esp_http_client_read(c, reply, sizeof(reply) - 1);
    }
    esp_http_client_close(c);
    esp_http_client_cleanup(c);
    if (status < 0) {
        am_stats.archive_fail++;
        am_note_error("archive: upload cut");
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
static bool archive_send(bool tunnel, uint32_t *sent)
{
    tn_ack_t ack = archive_step(tunnel ? ARCHIVE_CHUNK_TAILNET : ARCHIVE_CHUNK_SECTORS, sent);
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

/* Settings kept in NVS but not in use: over a known Wi-Fi, the board restarts to apply them, without waiting for the
 * end of the capture or of the upload (both resume after the restart). Over the hotspot, they wait for the next boot.
 * True if the restart is requested. */
static bool settings_restart_due(bool via_hotspot)
{
    switch (tcfg_restart_check(am_cfg.config_etag, s_config_stored, reset_info_settings_etag(), !via_hotspot)) {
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
    static char body[2432], archive[640], reset[256], ota[160], medianav[128], sleep[192];
    archive_status_json(archive, sizeof(archive));
    if (reset_info_json(reset, sizeof(reset)) == 0) {
        reset[0] = '\0';
    }
    if (ota_status_json(ota, sizeof(ota)) == 0) {
        ota[0] = '\0';
    }
    medianav_link_status_json(medianav, sizeof(medianav));
    sleep_mode_status_json(sleep, sizeof(sleep));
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
                     "%s%s%s%s%s,\"heap\":{\"internal_free\":%u,\"internal_min\":%u}"
                     ",\"rssi\":%d,\"time_known\":%s,\"last_error\":\"%s\"%s}",
                     FW_VERSION, s_plan_version, s_plan_etag, s_plan_from_nas ? "nas" : "firmware", am_cfg.config_etag,
                     s_config_stored, am_boot_id,
                     am_now_ms(), am_cfg.bench ? "bench" : am_cfg.poll ? "poll" : "listen", am_stats.frames,
                     am_stats.captures, am_stats.rx_dropped, am_stats.bus_off, am_poll.requests, am_poll.answers,
                     am_poll.timeouts, am_poll.refused, am_stats.archive_lost, am_stats.archive_ok, am_stats.archive_fail,
                     archive, reset, ota, medianav, sleep, (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                     (unsigned)heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL), rssi,
                     atomic_load(&am_time_known) ? "true" : "false", am_stats.last_error, progress);
    esp_http_client_handle_t c = client_for("/api/device", HTTP_METHOD_POST);
    if (c == NULL) {
        return;
    }
    esp_http_client_set_header(c, "Content-Type", "application/json");
    esp_http_client_set_post_field(c, body, n < (int)sizeof(body) ? n : (int)sizeof(body) - 1);
    if (esp_http_client_perform(c) == ESP_OK && esp_http_client_get_status_code(c) == 200) {
        ota_confirm(); /* the NAS accepted the token: this image works */
    }
    esp_http_client_cleanup(c);
}

/* ------------------------------------------------------------------------------------------- connection ---- */

/* While the link holds: the archive, from the oldest sector to the newest, then following the current capture.
 * True if the link did not fail. */
static bool drain(bool via_hotspot, bool tunnel, bool image_waiting)
{
    uint32_t fails = 0, done = 0, total = 0;
    uint64_t status_at = 0, known_checked_at = am_now_ms();
    while (!(xEventGroupGetBits(s_wifi_events) & WIFI_FAILED) && fails < LINK_MAX_FAILS && !atomic_load(&am_park)) {
        uint64_t t = am_now_ms();
        if (via_hotspot && tn_known_recheck_due(known_checked_at, t, t < s_known_retry_at, medianav_link_present())) {
            bool hotspot;
            int best = scan_best(s_known, &hotspot);
            known_checked_at = am_now_ms();
            if (best >= 0) { /* a known network always comes first: join it right away */
                s_switch_to_known = best;
                return true;
            }
        }
        uint32_t waiting = archive_waiting(t), sent = 0;
        bool ok = true;
        sleep_mode_hold(tn_hold_sleep(via_hotspot, image_waiting, waiting));
        if (waiting > 0) {
            total = done + waiting > total ? done + waiting : total;
            /* Nothing behind during a capture: live, not catching up. */
            bool behind = !am_capturing || waiting > ARCHIVE_CHUNK_SECTORS;
            status_led_net(behind ? TN_LED_SENDING : TN_LED_SYNCED);
            if (t - status_at >= STATUS_PERIOD_MS) {
                char progress[96];
                snprintf(progress, sizeof(progress),
                         ",\"state\":\"%s\",\"upload_done\":%" PRIu32 ",\"upload_total\":%" PRIu32,
                         behind ? "uploading" : "live", done, total);
                status_at = t;
                post_status(progress);
            }
            ok = archive_send(tunnel, &sent);
            done += sent;
        } else if (am_capturing) {
            status_led_net(TN_LED_SYNCED);
            if (t - status_at >= STATUS_PERIOD_MS) {
                status_at = t;
                post_status(",\"state\":\"live\"");
            }
        } else {
            status_led_net(TN_LED_SYNCED); /* without waiting for the end of the connection */
            post_status("");
            /* Nothing to send, no capture: a firmware image, over a known Wi-Fi only (the hotspot is metered). */
            if (!via_hotspot) {
                if (ota_check(client_for)) {
                    atomic_store(&am_update_restart, true);
                }
                post_status(""); /* the outcome of that check, without waiting for the next connection */
            }
            return true;
        }
        fails = ok ? 0 : fails + 1;
        if (!ok && tunnel) {
            tailnet_wake(am_cfg.ts_url); /* tunnel dropped: a plain connect() would return EHOSTUNREACH */
        }
        if (sent == 0 || archive_waiting(am_now_ms()) < ARCHIVE_CHUNK_TAILNET) {
            vTaskDelay(pdMS_TO_TICKS(TN_LIVE_PERIOD_MS)); /* up to date: let sectors pile up a little */
        }
    }
    if (fails >= LINK_MAX_FAILS) {
        am_note_error("upload interrupted");
        return false;
    }
    return true; /* link lost: normal when driving away, the archive waits for the next one */
}

/* One connection, to the known Wi-Fi or to the hotspot, then through Tailscale if it is set up. False if the network,
 * the tunnel or the NAS failed. */
static bool link_session(const auto_network_t *net, bool via_hotspot)
{
    bool tunnel = s_tunnel_ready;
    bool ok = wifi_connect(net);
    if (!ok) {
        am_note_error(via_hotspot ? "hotspot unreachable" : "Wi-Fi unreachable");
    }
    if (ok && tunnel) {
        ok = tailnet_start(am_cfg.ts_key, am_cfg.ts_url, TAILNET_TIMEOUT_MS);
        if (ok) {
            s_base_url = am_cfg.ts_url;
        } else {
            am_note_error(tailnet_error());
        }
    }
    if (ok && !(ok = sync_time())) {
        am_note_error("NAS unreachable");
    }
    if (ok) {
        fetch_plan();
        fetch_config();
        /* An image to install, over a known Wi-Fi only like the installation, holds sleep back while this link lasts;
         * so do the sectors left to send, over any link (tn_hold_sleep). */
        bool image_waiting = !via_hotspot && ota_peek(client_for);
        if (!settings_restart_due(via_hotspot)) {
            ok = drain(via_hotspot, tunnel, image_waiting);
        }
        sleep_mode_hold(false);
    }
    if (tunnel) {
        tailnet_stop();
        s_base_url = am_cfg.url;
    }
    esp_wifi_disconnect();
    return ok;
}

static void net_task(void *arg)
{
    (void)arg;
    wifi_init();
    medianav_link_start();
    for (size_t i = 0; i < am_cfg.net_count; i++) {
        s_known[i] = am_cfg.net[i].ssid;
    }
    tn_t net;
    tn_init(&net);
    bool status_due = true; /* one status after each boot, even without a capture */
    bool configured = am_cfg.net_count > 0 && am_cfg.url[0] != '\0';
    s_tunnel_ready = configured && tailnet_available() && am_cfg.ts_key[0] != '\0' && am_cfg.ts_url[0] != '\0';
    s_hotspot_ready = s_tunnel_ready && am_cfg.hotspot.ssid[0] != '\0';
    s_base_url = am_cfg.url;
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
        tn_inputs_t in = {
            .unsent = archive_waiting(t),
            .capturing = am_capturing,
            .time_known = atomic_load(&am_time_known),
            .status_due = status_due,
            .configured = configured,
            .hotspot_ready = s_hotspot_ready && t >= s_hotspot_retry_at,
            .known_set_aside = t < s_known_retry_at,
            .capture_elapsed_ms = (uint32_t)t - atomic_load(&am_capture_started_ms),
            .key_present = medianav_link_present(),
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
            tn_scan_done(&net, am_now_ms());
        }
        tn_link_t link = tn_choose_link(&in, hotspot, best);
        if (link == TN_LINK_NONE) {
            continue;
        }
        bool via_hotspot = link == TN_LINK_HOTSPOT;
        if (link_session(via_hotspot ? &am_cfg.hotspot : &am_cfg.net[best], via_hotspot)) {
            status_due = false;
        } else if (via_hotspot) {
            s_hotspot_retry_at = am_now_ms() + HOTSPOT_RETRY_MS;
        } else {
            s_known_retry_at = am_now_ms() + TN_KNOWN_RETRY_MS;
        }
    }
}

void auto_net_start(const tc_poll_plan_t *plan, bool plan_from_nas)
{
    s_plan_from_nas = plan_from_nas;
    snprintf(s_config_stored, sizeof(s_config_stored), "%s", am_cfg.config_etag);
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan->etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan->version);
    xTaskCreatePinnedToCore(net_task, "net", 8192, NULL, NET_PRIORITY, NULL, 0);
}
