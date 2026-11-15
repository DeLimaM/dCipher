/*
 * Enregistreur autonome : la carte, seule sur la prise OBD, n'est qu'un tampon vers le NAS. Tout le bus, sans filtre,
 * va dans l'archive (archive.h : la microSD, ou la flash interne à défaut), puis part au NAS, du plus ancien secteur au
 * plus récent, dès qu'un lien existe : un réseau connu de préférence, le partage de connexion à défaut. Le courant peut
 * être coupé à tout moment. Trajets, signaux et direct sont l'affaire du NAS, jamais de la carte : changer cette
 * logique ne demande pas de flasher.
 *
 * Sécurité, en plus de la garde du pont (slcan_tx_allowed, appliquée à chaque trame par can_transmit) :
 * - par défaut, écoute seule : le TWAI est ouvert sans broche TX ; interroger demande poll=1 en NVS ;
 * - on n'interroge que moteur tournant (condition fournie avec la liste), contrôleur en erreur active ;
 * - une requête à la fois, 50 ms au moins entre deux, d'après la liste du NAS que tc_poll_plan_parse borne à la
 *   lecture seule (OBD 01, UDS 22) ;
 * - un refus du service (NRC 0x11, renvoyé à la coupure du contact) arrête tout jusqu'au prochain démarrage du moteur ;
 * - le Wi-Fi ne touche jamais au CAN : il lit seulement l'archive, sous verrou, secteur par secteur.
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
/* Au-dessus de toutes les tâches de MicroLink (7 au plus), dont deux tournent sur le même cœur : leur cryptographie
 * figerait l'enregistreur. */
#define LOGGER_PRIORITY 8
#define TAILNET_TIMEOUT_MS 45000u
#define STATUS_PERIOD_MS 30000u  /* état au NAS pendant une connexion qui dure */
#define LINK_MAX_FAILS 5u
#define HOTSPOT_RETRY_MS 120000u /* partage vu mais inutilisable : ne pas bloquer l'envoi par les réseaux connus */
#define PARK_NET_TIMEOUT_MS 60000u /* veille : un envoi en cours a jusqu'à 60 s pour finir */
#define PARK_ARCHIVE_TIMEOUT_MS 5000u
#define ARCHIVE_HTTP_TIMEOUT_MS 20000
#define ARCHIVE_RETRY_MS 600000u /* archive refusée par le NAS : pas de connexion pour elle seule avant ce délai */
#define ARCHIVE_WRITE_SLICE 4096u
/* Par le partage : 64 Ko par envoi, qu'un lien mobile lent (3,2 Ko/s au moins) tienne dans ARCHIVE_HTTP_TIMEOUT_MS. */
#define ARCHIVE_CHUNK_TAILNET 16u

static auto_config_t s_cfg;
static bool s_watch_host;
static bool s_host_armed;
/* Redémarrage pour un ordinateur : la mémoire RTC survit au reset logiciel, pas à une coupure de courant (contenu
 * quelconque au démarrage à froid, d'où la valeur magique). */
#define HOST_RESTART_MAGIC 0x484F5354u /* « HOST » */
static RTC_NOINIT_ATTR uint32_t s_host_restart;
/* Veille (auto_mode_park) : chaque tâche s'arrête d'elle-même à un point sûr, hors verrou de l'archive. */
static atomic_bool s_park, s_logger_parked, s_net_parked;
static uint32_t s_boot_id;
static volatile bool s_capturing;
static atomic_bool s_capture_closed;
static atomic_bool s_time_known;
static uint64_t s_time_offset_ms; /* écrit une seule fois, avant s_time_known */
static atomic_uint s_capture_started_ms;
static const char *s_base_url; /* NAS : adresse locale, ou sur le tailnet pendant le partage de connexion */
static EventGroupHandle_t s_wifi_events;
#define WIFI_GOT_IP BIT0
#define WIFI_FAILED BIT1

/* Compteurs envoyés au NAS avec l'état de la carte (aucune console sur ce montage). */
static struct {
    uint32_t frames, captures, rx_dropped, bus_off;
    uint32_t archive_lost, archive_ok, archive_fail; /* enregistrements perdus faute de tampon, envois de l'archive */
    char last_error[64];
} s_stats;

/* Liste d'interrogation : celle du démarrage (NVS ou compilée), puis celles que le NAS envoie. La tâche réseau en
 * dépose une dans s_plan_next et lève s_plan_new ; l'enregistreur la prend entre deux requêtes et baisse le drapeau.
 * s_plan_etag et s_plan_version ne servent qu'à la tâche réseau, après le démarrage. */
static tc_poll_t s_poll; /* enregistreur seulement */
static tc_poll_plan_t s_plan_next;
static atomic_bool s_plan_new;
static char s_plan_etag[TC_POLL_ETAG_SIZE];
static char s_plan_version[TC_POLL_VERSION_SIZE];
static bool s_plan_from_nas; /* liste reçue du NAS ou confirmée par lui (304) : tâche réseau, et le démarrage */

static uint64_t now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

static void note_error(const char *msg)
{
    snprintf(s_stats.last_error, sizeof(s_stats.last_error), "%s", msg);
}

/* ------------------------------------------------------------ réglages ---- */

static void read_str(nvs_handle_t h, const char *key, char *out, size_t size)
{
    size_t len = size;
    if (nvs_get_str(h, key, out, &len) != ESP_OK) {
        out[0] = '\0';
    }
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
        return; /* pas encore réglée : enregistre, n'envoie pas, n'émet pas */
    }
    for (size_t i = 0; i < TN_MAX_NETWORKS; i++) {
        char ssid_key[8] = "ssid", pass_key[8] = "pass"; /* le premier réseau garde les clés d'origine */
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
}


/* ------------------------------------------------------- enregistrement ---- */

typedef struct {
    tc_capture_t capture;
    ta_stream_t arc;
    bool arc_on;
    uint32_t sessions; /* captures ouvertes depuis le démarrage : la suivante prend le numéro d'après */
    uint32_t session;  /* 0 : pas de capture ouverte */
    uint32_t epoch;    /* archive_epoch() au début du morceau en cours */
    uint64_t last_ms;  /* délais : comptés entre deux enregistrements du même morceau */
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

/* Début de la capture dans l'archive, ou d'un morceau neuf après une perte ou un changement de stockage : en-tête, puis
 * le nombre d'enregistrements perdus. Sans tampon libre, le flux reste cassé et l'on réessaiera au prochain
 * enregistrement. */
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
        l->arc.dropped = lost; /* l'essai raté ne compte pas comme une perte de trame */
    }
}

static bool ready(logger_t *l, uint64_t t)
{
    if (!l->arc_on || l->session == 0 || !archive_accepting()) {
        return false;
    }
    if (l->epoch != archive_epoch()) {
        segment(l, t, l->arc.broken ? l->arc.dropped : 0); /* le nouveau stockage n'a pas le début du morceau */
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
        ta_stream_end(&l->arc); /* dernier secteur rendu à la tâche d'écriture */
    }
    l->session = 0;
    s_capturing = false;
    status_led_capturing(false);
    atomic_store(&s_capture_closed, true);
}

/* Ordinateur branché : le dernier secteur part dans l'archive, le bus est relâché, puis la carte redémarre. app_main
 * voit alors l'ordinateur et choisit le pont ; s'il ne le voit pas, la marque interdit une seconde tentative. */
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

bool auto_host_restart_marked(void)
{
    bool marked = s_host_restart == HOST_RESTART_MAGIC;
    s_host_restart = 0;
    return marked;
}

/* Liste neuve déposée par la tâche réseau : prise entre deux requêtes, jamais avec une réponse en attente. */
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
            record_event(l, t, TC_EV_BUS_OFF, NULL, 0); /* plus aucune émission jusqu'au redémarrage */
        }
        return;
    }
    if (!can_error_active()) {
        return; /* erreurs sur le bus : on se tait, on écoute toujours */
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

/* La carte n'a pas d'horloge : dès que le NAS a donné l'heure, chaque morceau de capture en garde la trace. */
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

/* Banc : 90 s de bus fabriquées ici, sans jamais ouvrir le CAN. */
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
    } else if (phase == 3) { /* compteur de minutes du véhicule : valeur fixe, connue de l'essai */
        *f = (tc_frame_t){.id = 0x350, .dlc = 8, .data = {0xC7, 0x53, 0xAF, (uint8_t)((t - start) / 60000)}};
    } else { /* totalisateur : 122 173,20 km */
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
    uint64_t bench_start = now_ms() + 1000; /* avant le Wi-Fi, comme un moteur déjà tournant */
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
        if (atomic_load(&s_park)) {
            if (s_capturing) {
                capture_end(&l); /* dernier secteur rendu : rien de perdu */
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
static int s_switch_to_known = -1; /* vu pendant une connexion au partage : à rejoindre sans attendre */

/* Indice du réseau connu le plus fort, -1 si aucun n'est visible. Dit aussi si le partage de connexion est là. */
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
        /* Un iPhone peut ne répondre qu'à une demande qui le nomme. */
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
    /* Champs Wi-Fi sans zéro final obligatoire : copie bornée, pas de snprintf. */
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

/* Vérifie que le NAS répond, et lui prend l'heure une fois par démarrage. */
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


/* ------------------------------------------------------------------------------------ envoi de l'archive ---- */

static uint8_t *s_arc_chunk; /* ARCHIVE_CHUNK_SECTORS secteurs en PSRAM, tâche réseau seulement */
static uint64_t s_arc_retry_at;

/* Secteurs à envoyer maintenant : 0 si l'archive a été refusée il y a peu. */
static uint32_t archive_waiting(uint64_t t)
{
    return s_arc_chunk != NULL && t >= s_arc_retry_at ? archive_unsent() : 0;
}

/*
 * Un morceau de l'archive : les secteurs bruts, dans l'ordre, que le NAS contrôle un à un. Il renvoie l'empreinte de
 * ce qu'il a reçu et le numéro du prochain secteur attendu : la carte ne marque envoyé qu'après les avoir vus.
 * TN_ACK_REFUSED : le NAS a répondu sans accepter, le lien n'y est pour rien. *sent : secteurs confirmés.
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
        note_error("archive : envoi non noté"); /* renvoyé plus tard, le NAS reconnaîtra ce qu'il a déjà */
    }
    s_stats.archive_ok++;
    *sent = n;
    return TN_ACK_OK;
}

/* Vrai si le lien a tenu. Un refus du NAS repousse l'archive sans compter comme une panne du lien. */
static bool archive_send(bool via_tailnet, uint32_t *sent)
{
    tn_ack_t ack = archive_step(via_tailnet ? ARCHIVE_CHUNK_TAILNET : ARCHIVE_CHUNK_SECTORS, sent);
    if (ack == TN_ACK_REFUSED) {
        s_arc_retry_at = now_ms() + ARCHIVE_RETRY_MS;
    }
    return ack != TN_ACK_ERROR;
}

/* ------------------------------------------------------------------------------- liste d'interrogation ---- */

static char s_plan_text[TC_POLL_PLAN_MAX_TEXT + 1]; /* tâche réseau seulement */

/* Liste du NAS, si elle a changé : gardée en NVS, puis remise à l'enregistreur. Un NAS qui n'en sert pas (ancien, ou
 * liste refusée) laisse la carte sur la sienne. */
static void fetch_plan(void)
{
    if (atomic_load(&s_plan_new)) {
        return; /* la précédente n'est pas encore prise : on reviendra à la connexion suivante */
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
        s_plan_from_nas = true; /* la liste en service est celle du NAS, même compilée dans le firmware */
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
        note_error("liste d'interrogation non gardée"); /* servie quand même jusqu'au prochain démarrage */
    }
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan.etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan.version);
    s_plan_from_nas = true;
    s_plan_next = plan;
    atomic_store(&s_plan_new, true);
}

/* --------------------------------------------------------------------------------------------- état ---- */

/* `progress` : champs JSON de l'envoi en cours (voir boardstatus.py), vide sinon. Tâche réseau seulement. */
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
                     "{\"firmware\":\"%s\",\"defs\":\"%s\",\"plan\":{\"etag\":\"%s\",\"source\":\"%s\"},\"boot\":%" PRIu32
                     ",\"uptime_ms\":%" PRIu64 ",\"mode\":\"%s\",\"frames\":%" PRIu32 ",\"captures\":%" PRIu32
                     ",\"rx_dropped\":%" PRIu32 ",\"bus_off\":%" PRIu32 ",\"poll\":{\"requests\":%" PRIu32
                     ",\"answers\":%" PRIu32 ",\"timeouts\":%" PRIu32 ",\"refused\":%" PRIu32
                     "},\"archive_lost\":%" PRIu32 ",\"archive_uploads_ok\":%" PRIu32
                     ",\"archive_uploads_failed\":%" PRIu32
                     "%s%s,\"rssi\":%d,\"time_known\":%s,\"last_error\":\"%s\"%s}",
                     FW_VERSION, s_plan_version, s_plan_etag, s_plan_from_nas ? "nas" : "firmware", s_boot_id,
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

/* ------------------------------------------------------------------------------------------- connexion ---- */

/* Tant que le lien tient : l'archive, du plus ancien secteur au plus récent, puis au fil de la capture en cours.
 * Vrai si le lien n'a pas failli. */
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
            if (best >= 0) { /* un réseau connu passe toujours avant : on le rejoint tout de suite */
                s_switch_to_known = best;
                return true;
            }
        }
        uint32_t waiting = archive_waiting(t), sent = 0;
        bool ok = true;
        if (waiting > 0) {
            total = done + waiting > total ? done + waiting : total;
            /* Rien en retard pendant une capture : le direct, pas un rattrapage. */
            bool behind = !s_capturing || waiting > ARCHIVE_CHUNK_SECTORS;
            status_led_net(behind ? TN_LED_UPLOAD : TN_LED_LIVE);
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
            status_led_net(TN_LED_LIVE);
            if (t - status_at >= STATUS_PERIOD_MS) {
                status_at = t;
                post_status(",\"state\":\"live\"");
            }
        } else {
            post_status("");
            return true;
        }
        fails = ok ? 0 : fails + 1;
        if (!ok && via_tailnet) {
            tailnet_wake(s_cfg.ts_url); /* tunnel retombé : un simple connect() rendrait EHOSTUNREACH */
        }
        if (sent == 0 || archive_waiting(now_ms()) < ARCHIVE_CHUNK_TAILNET) {
            vTaskDelay(pdMS_TO_TICKS(TN_LIVE_PERIOD_MS)); /* à jour : on laisse les secteurs s'accumuler un peu */
        }
    }
    if (fails >= LINK_MAX_FAILS) {
        note_error("envoi interrompu");
        return false;
    }
    return true; /* lien perdu : normal en s'éloignant, l'archive attend le suivant */
}

/* Une connexion, au Wi-Fi connu ou au partage (alors par Tailscale). Faux si le réseau ou le NAS a manqué. */
static bool link_session(const auto_network_t *net, bool via_tailnet)
{
    bool visible = via_tailnet || archive_waiting(now_ms()) > 0;
    if (visible) {
        status_led_net(TN_LED_UPLOAD);
    }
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
        ok = drain(via_tailnet);
    }
    if (via_tailnet) {
        tailnet_stop();
        s_base_url = s_cfg.url;
    }
    esp_wifi_disconnect();
    if (visible) {
        status_led_net(ok ? TN_LED_DONE : TN_LED_FAILED);
    } else {
        status_led_net(TN_LED_OFF);
    }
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
    bool status_due = true; /* un état après chaque démarrage, même sans capture */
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
        status_led_net_idle(configured && in.unsent > 0);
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
    archive_park(PARK_ARCHIVE_TIMEOUT_MS); /* derniers secteurs de la capture sur la carte */
    status_led_park();
    wait_parked(&s_net_parked, PARK_NET_TIMEOUT_MS);
    esp_wifi_stop(); /* même si l'envoi n'a pas fini : il reprendra au prochain réveil */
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
    tc_poll_init(&s_poll, &plan);
    snprintf(s_plan_etag, sizeof(s_plan_etag), "%s", plan.etag);
    snprintf(s_plan_version, sizeof(s_plan_version), "%s", plan.version);
    archive_start();
    status_led_fault(!archive_accepting());
    xTaskCreatePinnedToCore(logger_task, "logger", 6144, NULL, LOGGER_PRIORITY, NULL, 1);
    xTaskCreatePinnedToCore(net_task, "net", 8192, NULL, 4, NULL, 0);
}
