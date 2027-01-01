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
#include "board.h"
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "medianav_key.h"
#include "nas_config.h"
#include "ota.h"
#include "poll_plan.h"
#include "psa/crypto.h"
#include "reset_info.h"
#include "sleep_mode.h"
#include "machine.h"
#include "tcarchive.h"
#include "tripcore.h"
#include "tripheap.h"
#include "wake_log.h"

#define WIFI_TIMEOUT_MS 15000
#define NET_TICK_MS 1000u
#define SCAN_MAX_AP 32
#define NET_PRIORITY 4
/* Bytes. The compressor in ROM needs about 6.4 KB on top of the task's own frames: 5,584 in
 * tdefl_optimize_huffman_table alone. */
#define NET_STACK 12288
#define TAILNET_TIMEOUT_MS 45000u
#define STATUS_PERIOD_MS 30000u  /* status to the NAS during a long connection */
#define LINK_MAX_FAILS 5u
#define SEND_PAUSE_MS 1000u /* nothing went out: pause before the next attempt */
#define ARCHIVE_HTTP_TIMEOUT_MS 20000
#define ARCHIVE_RETRY_MS 600000u /* archive refused by the NAS: no connection for it alone before this delay */

/* Poll list in use, as the NAS names it: network task only, after boot. */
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

/* Networks to join (tcfg_link_list): network task only, after boot. */
static const auto_network_t *s_links[TN_MAX_LINKS];
static const char *s_ssids[TN_MAX_LINKS];
static size_t s_link_count;
static uint64_t s_retry_at[TN_MAX_LINKS]; /* each network set aside until then after a failed session (TN_RETRY_MS) */
/* A scan found a known network, set aside or not, since the last capture closed or since boot (tst_hold_between). */
static bool s_reached;
static size_t s_probe_cursor;

#define SCAN_NONE (-1)   /* the scan saw no known network that is not set aside */
#define SCAN_FAILED (-2) /* the scan itself failed: nothing is known about the networks in reach */

/* Index in s_links of the strongest visible network not set aside, SCAN_NONE if none, SCAN_FAILED if the scan
 * failed. */
static int scan_best(const bool *aside)
{
    static tn_ap_t aps[SCAN_MAX_AP];
    int found = board_wifi_scan(aps, SCAN_MAX_AP);
    if (found < 0) {
        return SCAN_FAILED;
    }
    size_t count = (size_t)found;
    int best = tn_pick_network(s_ssids, s_link_count, aps, count, aside);
    s_reached = s_reached || best >= 0 || tn_pick_network(s_ssids, s_link_count, aps, count, NULL) >= 0;
    int probe = SCAN_NONE;
    if (best < 0) {
        probe = tn_probe_next(s_ssids, s_link_count, aps, count, aside, &s_probe_cursor);
    }
    if (probe >= 0) {
        /* An iPhone may only answer a probe request that names it. */
        if (board_wifi_probe(s_ssids[probe])) {
            best = probe;
            s_reached = true;
        }
    }
    return best;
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
static board_http_t *client_for(const char *path, board_http_method_t method)
{
    if (!net_allowed_now()) {
        s_gate_refused = true;
        return NULL;
    }
    char url[256];
    snprintf(url, sizeof(url), "%s%s", am_cfg.ts_url, path);
    return board_http_new(url, method, am_cfg.token);
}

static bool s_nas_deflate; /* the NAS takes compressed archive chunks (its health reply of this session) */

/* Checks that the NAS answers, and takes the time from it once per boot. */
static bool sync_time(void)
{
    char reply[256] = {0};
    board_http_t *c = client_for("/api/health", BOARD_HTTP_GET);
    if (c == NULL) {
        return false;
    }
    bool ok = board_http_get_ok(c, reply, sizeof(reply));
    s_nas_deflate = ok && tn_parse_deflate(reply);
    uint64_t unix_ms;
    if (ok && reply[0] != '\0' && tn_parse_now_ms(reply, &unix_ms) && !atomic_load(&am_time_known)) {
        am_time_offset_ms = unix_ms - am_now_ms();
        atomic_store(&am_time_known, true);
    }
    return ok;
}


/* ---------------------------------------------------------------------------------------- archive upload ---- */

static uint8_t *s_arc_chunk;  /* ARCHIVE_CHUNK_SECTORS sectors in PSRAM, network task only */
static uint8_t *s_arc_packed; /* the same compressed, as large: NULL if no room, the chunk then goes raw */
static bool s_arc_plain;      /* the NAS refused a compressed chunk: raw ones until the next boot */
static bool s_arc_was_packed; /* the last chunk went compressed */
static uint64_t s_arc_retry_at;
/* Since boot, for the status: bytes read from the archive and put on the link, time spent compressing and sending. */
static uint64_t s_up_raw, s_up_sent, s_up_deflate_ms, s_up_put_ms;

/* "upload" field of the status, with a leading comma. `stack_free`: the network task's lowest free stack since boot,
 * compression included. */
static void upload_json(char *out, size_t size)
{
    unsigned stack_free = (unsigned)uxTaskGetStackHighWaterMark(NULL);
    snprintf(out, size,
             ",\"upload\":{\"raw_kb\":%" PRIu64 ",\"sent_kb\":%" PRIu64 ",\"deflate_ms\":%" PRIu64
             ",\"put_ms\":%" PRIu64 ",\"plain\":%s,\"stack_free\":%u}",
             s_up_raw / 1024u, s_up_sent / 1024u, s_up_deflate_ms, s_up_put_ms,
             s_nas_deflate && s_arc_packed != NULL && !s_arc_plain ? "false" : "true", stack_free);
}

/* Sectors to send now: 0 if the archive was refused recently. */
static uint32_t archive_waiting(uint64_t t)
{
    return s_arc_chunk != NULL && t >= s_arc_retry_at ? archive_unsent() : 0;
}

/*
 * One chunk of the archive: the sectors, in order, compressed on the way (`enc=deflate`) unless that does not shrink
 * them; the NAS checks them one by one. It returns the hash of the sectors and the number of the next expected one:
 * the board marks them sent only after seeing them.
 * TN_ACK_REFUSED: the NAS answered without accepting, the link is not at fault. *sent: confirmed sectors.
 */
static tn_ack_t archive_step(uint32_t *sent)
{
    *sent = 0;
    uint32_t card = 0, first = 0;
    uint32_t n = archive_read_chunk(s_arc_chunk, ARCHIVE_CHUNK_SECTORS, &card, &first);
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
    const uint8_t *body = s_arc_chunk;
    size_t body_len = bytes;
    if (s_arc_packed != NULL && s_nas_deflate && !s_arc_plain) {
        uint64_t t0 = am_now_ms();
        size_t packed = board_deflate(s_arc_chunk, bytes, s_arc_packed, bytes);
        s_up_deflate_ms += am_now_ms() - t0;
        if (packed > 0) {
            body = s_arc_packed;
            body_len = packed;
        }
    }
    snprintf(path, sizeof(path),
             "/api/archive?card=%08" PRIx32 "&first=%" PRIu32 "&count=%" PRIu32 "&sha256=%s&boot=%" PRIu32
             "&uptime_ms=%" PRIu64 "%s",
             card, first, n, hex, am_boot_id, am_now_ms(), body != s_arc_chunk ? "&enc=deflate" : "");
    s_arc_was_packed = body != s_arc_chunk;
    board_http_t *c = client_for(path, BOARD_HTTP_PUT);
    if (c == NULL) {
        return TN_ACK_ERROR;
    }
    board_http_set_timeout(c, ARCHIVE_HTTP_TIMEOUT_MS);
    uint64_t t0 = am_now_ms();
    int status = board_http_put(c, body, body_len, reply, sizeof(reply));
    s_up_put_ms += am_now_ms() - t0;
    /* Which step failed: no connection, a body cut while queued, or no answer once the body was queued (the link or
     * the NAS). */
    const char *failed = status == BOARD_HTTP_NOT_REACHED ? "archive: NAS not reached"
                         : status == BOARD_HTTP_BODY_CUT  ? "archive: upload cut"
                         : status == BOARD_HTTP_NO_ANSWER ? "archive: no answer after upload"
                                                          : NULL;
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
    s_up_raw += bytes;
    s_up_sent += body_len;
    *sent = n;
    return TN_ACK_OK;
}

/* True if the link held. A refusal from the NAS postpones the archive without counting as a link failure. */
static bool archive_send(uint32_t *sent)
{
    tn_ack_t ack = archive_step(sent);
    if (ack == TN_ACK_REFUSED && s_arc_was_packed) {
        s_arc_plain = true; /* compressed chunks refused: the same sectors raw right away, and until the next boot */
        am_note_error("compressed archive refused by the NAS");
    } else if (ack == TN_ACK_REFUSED) {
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
    board_http_t *c = client_for("/api/poll?format=text", BOARD_HTTP_GET);
    if (c == NULL) {
        return;
    }
    char etag[TC_POLL_ETAG_SIZE + 2];
    snprintf(etag, sizeof(etag), "\"%s\"", s_plan_etag);
    board_http_set_header(c, "If-None-Match", etag);
    int len;
    int status = board_http_get_text(c, s_plan_text, TC_POLL_PLAN_MAX_TEXT, &len);
    if (status < 0) {
        return;
    }
    if (status == 304) {
        s_plan_from_nas = true; /* the list in use is the NAS one, even if compiled into the firmware */
        return;
    }
    tc_poll_plan_t plan;
    if (status != 200 || len < 0 || !tc_poll_plan_parse(s_plan_text, (size_t)len, &plan)) {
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
    board_http_t *c = client_for("/api/config?format=text", BOARD_HTTP_GET);
    if (c == NULL) {
        return;
    }
    char etag[TCFG_ETAG_SIZE + 2];
    snprintf(etag, sizeof(etag), "\"%s\"", s_config_stored);
    board_http_set_header(c, "If-None-Match", etag);
    int len;
    int status = board_http_get_text(c, s_config_text, TCFG_MAX_TEXT, &len);
    if (status == 200 || status == 304) {
        ota_confirm(); /* the NAS accepted the token: this image works */
    }
    if (status != 200) {
        return; /* 304: unchanged; 404: no settings on the NAS; otherwise, try again on the next connection */
    }
    static tcfg_t cfg;
    if (len < 0 || !tcfg_parse(s_config_text, (size_t)len, &cfg)) {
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

/* `progress`: JSON fields of the upload in progress (see domain/board/status.py), empty otherwise. Network task only. */
static void post_status(const char *progress)
{
    /* In PSRAM: only this task touches them, never with the flash cache off. */
    static EXT_RAM_BSS_ATTR char body[6144], reply[128], archive[640], reset[256], ota[160], key[448], sleep[192], heap[256],
        cpu[512], ssid[TN_SSID_JSON_SIZE], upload[160];
    archive_status_json(archive, sizeof(archive));
    upload_json(upload, sizeof(upload));
    if (reset_info_json(reset, sizeof(reset)) == 0) {
        reset[0] = '\0';
    }
    if (ota_status_json(ota, sizeof(ota)) == 0) {
        ota[0] = '\0';
    }
    medianav_key_status_json(key, sizeof(key));
    sleep_mode_status_json(sleep, sizeof(sleep));
    board_ram_t ram = board_ram_internal();
    th_sample_t mem = {
        .free = ram.free,
        .reported_min = ram.min,
        .largest = ram.largest,
        .refused = __atomic_load_n(&s_refused, __ATOMIC_RELAXED),
        .refused_size = s_refused_size,
        .refused_caps = s_refused_caps,
        .refused_in = s_refused_in,
    };
    th_json(heap, sizeof(heap), &s_heap, &mem);
    cpu_load_status_json(cpu, sizeof(cpu));
    tn_ssid_json(ssid, sizeof(ssid), s_ssid);
    wake_log_awake(am_stats.captures, am_now_ms());
    int rssi = board_wifi_rssi();
    int n = snprintf(body, sizeof(body),
                     "{\"firmware\":\"%s\",\"defs\":\"%s\",\"plan\":{\"etag\":\"%s\",\"source\":\"%s\"},"
                     "\"config\":{\"applied\":\"%s\",\"stored\":\"%s\"},\"boot\":%" PRIu32
                     ",\"uptime_ms\":%" PRIu64 ",\"mode\":\"%s\",\"phase\":\"%s\",\"frames\":%" PRIu32 ",\"captures\":%" PRIu32
                     ",\"rx_dropped\":%" PRIu32 ",\"bus_off\":%" PRIu32 ",\"poll\":{\"requests\":%" PRIu32
                     ",\"answers\":%" PRIu32 ",\"timeouts\":%" PRIu32 ",\"refused\":%" PRIu32
                     ",\"unsent\":%" PRIu32 ",\"pauses\":%" PRIu32 "},\"archive_lost\":%" PRIu32 ",\"archive_uploads_ok\":%" PRIu32
                     ",\"archive_uploads_failed\":%" PRIu32
                     "%s%s%s%s%s%s%s%s"
                     ",\"rssi\":%d,\"ssid\":%s,\"relay\":%u,\"time_known\":%s,\"last_error\":\"%s\"%s",
                     FW_VERSION, s_plan_version, s_plan_etag, s_plan_from_nas ? "nas" : "firmware", am_cfg.config_etag,
                     s_config_stored, am_boot_id,
                     am_now_ms(), am_cfg.poll ? "poll" : "listen", tst_name(machine_state()), am_stats.frames,
                     am_stats.captures, am_stats.rx_dropped, am_stats.bus_off, am_poll.requests, am_poll.answers,
                     am_poll.timeouts, am_poll.refused, am_poll.unsent, am_poll.pauses, am_stats.archive_lost, am_stats.archive_ok, am_stats.archive_fail,
                     archive, upload, reset, ota, key, sleep, heap, cpu, rssi, ssid, (unsigned)board_tunnel_relay(),
                     atomic_load(&am_time_known) ? "true" : "false", am_stats.last_error, progress);
    if (n < 0 || (size_t)n >= sizeof(body) - 1) {
        am_note_error("status too long");
        return;
    }
    /* The wake-up records last, in the room left before the closing brace: as many as fit, the next status carries
     * the others. */
    size_t len = (size_t)n + wake_log_json(body + n, sizeof(body) - (size_t)n - 1);
    body[len++] = '}';
    body[len] = '\0';
    board_http_t *c = client_for("/api/device", BOARD_HTTP_POST);
    if (c == NULL) {
        return;
    }
    reply[0] = '\0';
    int status = board_http_post(c, "application/json", body, len, reply, sizeof(reply));
    if (status != BOARD_HTTP_NOT_REACHED) {
        s_status_posted = true;
        if (status == 200) {
            ota_confirm(); /* the NAS accepted the token: this image works */
            wake_log_ack(reply);
        }
    }
}

/* ------------------------------------------------------------------------------------------- connection ---- */

/* While the link holds and no capture runs: the archive, from the oldest sector to the newest. True if the link did
 * not fail. */
static bool drain(bool image_waiting)
{
    uint32_t fails = 0, done = 0, total = 0;
    uint64_t status_at = 0;
    while (!board_wifi_lost() && fails < LINK_MAX_FAILS && !atomic_load(&am_park) &&
           net_allowed_now()) {
        uint64_t t = am_now_ms();
        uint32_t waiting = archive_waiting(t), sent = 0;
        bool ok = true;
        sleep_mode_hold(tst_hold_session(image_waiting, waiting));
        if (waiting > 0) {
            total = done + waiting > total ? done + waiting : total;
            machine_net(TN_LED_SENDING);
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
            machine_net(TN_LED_SYNCED); /* without waiting for the end of the connection */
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
            board_tunnel_wake(am_cfg.ts_url); /* tunnel dropped: a plain connect() would return EHOSTUNREACH */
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

/* One connection, to a network of the list, then through Tailscale: TW_NET_OK, or the step that failed (network,
 * tunnel, NAS, upload). A capture that stops the session is not a failure. */
static tw_net_t link_session(const auto_network_t *net)
{
    /* Internal RAM watched over the whole connection, from the Wi-Fi association to the disconnection. */
    th_link_start(&s_heap, board_ram_internal().min);
    board_ram_watch(true);
    s_ssid = net->ssid;
    cpu_load_set_link(true);
    /* Each step only if no capture started during the one before: a capture stops the session, not as a failure. */
    tw_net_t outcome = TW_NET_OK;
    if (!board_wifi_connect(net->ssid, net->pass, WIFI_TIMEOUT_MS)) {
        outcome = TW_NET_WIFI_FAILED;
        am_note_error("Wi-Fi unreachable");
    }
    if (outcome == TW_NET_OK && net_allowed_now() &&
        !board_tunnel_start(am_cfg.ts_key, am_cfg.ts_url, TAILNET_TIMEOUT_MS)) {
        outcome = TW_NET_TUNNEL_FAILED;
        am_note_error(board_tunnel_error());
    }
    s_gate_refused = false;
    if (outcome == TW_NET_OK && net_allowed_now() && !sync_time() && !s_gate_refused) { /* refused: a capture */
        outcome = TW_NET_NAS_FAILED;
        am_note_error("NAS unreachable");
    }
    if (outcome == TW_NET_OK && net_allowed_now()) {
        fetch_plan();
        fetch_config();
        /* An image to install holds sleep back while this link lasts, as do sectors left to send (tst_hold_session). */
        bool image_waiting = ota_peek(client_for);
        if (!settings_restart_due() && !drain(image_waiting)) {
            outcome = TW_NET_UPLOAD_FAILED;
        }
    }
    /* The hold is not released here: the network task sets it again at its next tick (tst_hold_between), and a
     * release in between would let the board sleep before a second attempt. */
    board_tunnel_stop();
    board_wifi_disconnect();
    th_link_end(&s_heap, board_ram_internal().min);
    board_ram_watch(false);
    cpu_load_set_link(false);
    return outcome;
}

/* A pass of the network task is over (`over`: a scan found no network, or a session ended), unless a restart waits
 * (new settings, new image): the scheduled wake-up may go back to sleep (tst_step). */
static void pass_done(bool over)
{
    if (over && !atomic_load(&am_settings_restart) && !atomic_load(&am_update_restart)) {
        sleep_mode_net_done(true);
    }
}

static void net_task(void *arg)
{
    (void)arg;
    board_wifi_start();
    tn_t net;
    tn_init(&net);
    bool status_due = true; /* one status after each boot, even without a capture */
    bool configured = am_cfg.net_count > 0 && am_cfg.ts_key[0] != '\0' && am_cfg.ts_url[0] != '\0';
    s_link_count = tcfg_link_list(am_cfg.net, am_cfg.net_count, &am_cfg.hotspot, s_links);
    for (size_t i = 0; i < s_link_count; i++) {
        s_ssids[i] = s_links[i]->ssid;
    }
    s_arc_chunk = board_psram_alloc((size_t)ARCHIVE_CHUNK_SECTORS * TA_SECTOR_SIZE);
    if (s_arc_chunk == NULL) {
        am_note_error("no memory for the upload");
    }
    s_arc_packed = board_psram_alloc((size_t)ARCHIVE_CHUNK_SECTORS * TA_SECTOR_SIZE); /* NULL: raw chunks */
    if (!configured) {
        wake_log_net(TW_NET_NOT_CONFIGURED);
        sleep_mode_net_done(true); /* no network to join: nothing for a scheduled wake-up to do */
    }
    for (;;) {
        vTaskDelay(pdMS_TO_TICKS(NET_TICK_MS));
        if (atomic_load(&am_park)) {
            board_wifi_stop();
            atomic_store(&am_net_parked, true);
            vTaskSuspend(NULL);
        }
        if (atomic_load(&am_settings_restart) || atomic_load(&am_update_restart)) {
            continue; /* the recorder restarts the board; the hold left by the last session stays until then */
        }
        uint64_t t = am_now_ms();
        if (atomic_exchange(&am_capture_closed, false)) {
            wake_log_awake(am_stats.captures, t); /* even if no status follows: the trip may end away from home */
            tn_scan_request(&net);
            s_reached = false; /* a new stop: networks found before it prove nothing about this one */
        }
        machine_fault(!archive_accepting());
        uint32_t unsent = archive_waiting(t);
        sleep_mode_hold(tst_hold_between(unsent, s_reached));
        tn_inputs_t in = {
            .unsent = unsent,
            .capturing = am_capturing,
            .time_known = atomic_load(&am_time_known),
            .status_due = status_due,
            .configured = configured,
            .key_in_use = medianav_key_in_use(),
        };
        machine_net(configured && in.unsent > 0 ? TN_LED_WAITING : TN_LED_SYNCED);
        if (!tn_scan_due(&net, &in, t)) {
            continue;
        }
        sleep_mode_net_done(false); /* a new pass: a scheduled wake-up waits for its end */
        bool aside[TN_MAX_LINKS];
        for (size_t i = 0; i < s_link_count; i++) {
            aside[i] = t < s_retry_at[i];
        }
        cpu_load_set_link(true); /* the scan is network activity too; link_session clears it */
        int best = scan_best(aside);
        tn_scan_done(&net, am_now_ms());
        if (best < 0 || !net_allowed_now()) { /* or a capture started during the scan */
            cpu_load_set_link(false);
            if (best < 0) {
                wake_log_net(best == SCAN_NONE ? TW_NET_NO_NETWORK : TW_NET_SCAN_FAILED);
            }
            /* A failed scan shows nothing about the networks in reach: the next one comes after TN_SCAN_INTERVAL_MS
             * (the status is still due), and the bus-silence rule bounds the wake-up if none succeeds. */
            pass_done(best == SCAN_NONE);
            continue;
        }
        /* Held from the start of the session, as during the upload (drain): association and tunnel setup take up to
         * a minute. */
        sleep_mode_hold(tst_hold_session(false, archive_waiting(am_now_ms())));
        tw_net_t outcome = link_session(s_links[best]);
        wake_log_net(outcome);
        bool ok = outcome == TW_NET_OK;
        machine_send_failed(!ok);
        if (ok) {
            status_due = tn_status_still_due(status_due, s_status_posted);
        } else {
            s_retry_at[best] = am_now_ms() + TN_RETRY_MS;
        }
        pass_done(true);
    }
}

void auto_net_start(const tc_poll_plan_t *plan, bool plan_from_nas)
{
    s_plan_from_nas = plan_from_nas;
    snprintf(s_config_stored, sizeof(s_config_stored), "%s", am_cfg.config_etag);
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan->etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan->version);
    th_init(&s_heap);
    board_ram_on_refused(on_alloc_failed);
    xTaskCreatePinnedToCore(net_task, "net", NET_STACK, NULL, NET_PRIORITY, NULL, 0);
}
