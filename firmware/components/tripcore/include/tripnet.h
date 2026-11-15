/*
 * Décisions réseau de l'enregistreur autonome, en C pur (compilé aussi sur l'hôte) : quel Wi-Fi rejoindre, quand
 * chercher, quoi afficher sur la LED, lecture de l'heure donnée par le NAS.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TN_MAX_NETWORKS 4u
#define TN_SSID_SIZE 33u
#define TN_SCAN_INTERVAL_MS 30000u
#define TN_SCAN_FAST_MS 5000u    /* capture qui commence : le partage de connexion n'est visible que brièvement */
#define TN_SCAN_TRIP_MS 15000u   /* ensuite, pour un partage lancé en route */
#define TN_FAST_WINDOW_MS 180000u
#define TN_LIVE_PERIOD_MS 1000u
#define TN_MIN_TIME_MS 1577836800000ull /* 2020 : en dessous, l'heure reçue n'a pas de sens */

typedef struct {
    char ssid[TN_SSID_SIZE];
    int rssi;
} tn_ap_t;

/* Indice du réseau connu au meilleur signal, -1 si aucun n'est visible. */
int tn_pick_network(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count);

typedef struct {
    uint32_t unsent; /* secteurs de l'archive pas encore confirmés par le NAS (0 aussi s'il les a refusés il y a peu) */
    bool capturing;
    bool time_known;
    bool status_due;
    bool configured;
    bool hotspot_ready;          /* partage de connexion et Tailscale réglés */
    uint32_t capture_elapsed_ms; /* depuis le début de la capture ouverte */
} tn_inputs_t;

typedef struct {
    bool scanned;
    uint64_t last_scan_ms;
} tn_t;

void tn_init(tn_t *n);
/* Y a-t-il une raison de se connecter : capture en cours, secteurs à envoyer, état à donner, heure à obtenir ? */
bool tn_wants_connection(const tn_inputs_t *in);
bool tn_scan_due(const tn_t *n, const tn_inputs_t *in, uint64_t now_ms);
/* Délai entre deux recherches : court au début d'une capture si le partage de connexion est réglé. */
uint32_t tn_scan_interval(const tn_inputs_t *in);
/* Connecté au partage de connexion : est-il temps de chercher un réseau connu, qui le remplacerait ? */
bool tn_known_recheck_due(uint64_t last_scan_ms, uint64_t now_ms);
void tn_scan_done(tn_t *n, uint64_t now_ms);
/* Une capture vient de se fermer : on cherche tout de suite, le contact peut être coupé d'un instant à l'autre. */
void tn_scan_request(tn_t *n);

bool tn_ap_visible(const char *ssid, const tn_ap_t *aps, size_t ap_count);

typedef enum { TN_LINK_NONE, TN_LINK_KNOWN, TN_LINK_HOTSPOT } tn_link_t;
/* Un réseau connu passe toujours avant le partage de connexion. Les deux envoient la même chose : l'archive du bus
 * entier, du plus ancien secteur au plus récent. */
tn_link_t tn_choose_link(const tn_inputs_t *in, bool hotspot_seen, int best_known);

bool tn_parse_now_ms(const char *json, uint64_t *out);

#define TN_CRASH_REASON_SIZE 96u
#define TN_CRASH_DEPTH 8u
/* Plantage gardé à travers le redémarrage (reset_info.c) : cause donnée par ESP-IDF, adresses de la pile d'appels. */
typedef struct {
    char reason[TN_CRASH_REASON_SIZE];
    uint32_t pcs[TN_CRASH_DEPTH];
    uint8_t depth;
} tn_crash_t;

/* Nom court d'une raison d'esp_reset_reason() (rang dans esp_reset_reason_t) ; « sleep » pour le réveil de veille,
 * qui passe par esp_restart(). */
const char *tn_reset_name(int reason, bool woke_from_sleep);
/* Champs JSON de l'état sur le démarrage en cours : « ,"reset":"<nom>" », puis « ,"crash":{…} » si un plantage l'a
 * causé (`crash` non nul). Les guillemets et les caractères de contrôle de la cause sont remplacés. 0 si `size` ne
 * suffit pas. */
size_t tn_reset_json(char *out, size_t size, const char *reset, const tn_crash_t *crash);

typedef enum { TN_ACK_ERROR, TN_ACK_OK, TN_ACK_REFUSED } tn_ack_t;
/* Accusé d'un morceau d'archive (PUT /api/archive) : statut 200, la même empreinte, et le NAS a tout jusqu'à `upto`. */
bool tn_parse_archive_ack(int http_status, const char *json, const char *sha256, uint32_t upto);

typedef enum { TN_LED_OFF, TN_LED_SEARCH, TN_LED_UPLOAD, TN_LED_DONE, TN_LED_FAILED, TN_LED_LIVE } tn_led_t;

bool tn_led_on(tn_led_t pattern, uint32_t elapsed_ms);
/* Les motifs de fin (fait, échec) ne s'interrompent pas : false tant qu'ils se jouent. */
bool tn_led_finished(tn_led_t pattern, uint32_t elapsed_ms);

/* LED d'état : ce que fait la carte, d'un coup d'œil. Sur une LED RGB (WiCAN Pro) :
 *   éteinte                 veille (ou carte non alimentée)
 *   bleu, éclat / 2 s       pont slcan (ordinateur branché), canal fermé
 *   bleu fixe               pont slcan, canal ouvert
 *   vert, éclat / 2 s       enregistreur éveillé, bus muet
 *   vert fixe               capture en cours, gardée dans l'archive
 *   cyan fixe               capture en cours, archive envoyée au fil de l'eau (rien en retard)
 *   jaune, clignote lent    cherche un réseau, des secteurs attendent
 *   jaune, clignote vite    connexion, envoi des secteurs en retard
 *   blanc fixe 5 s          envoi terminé
 *   rouge, 3 impulsions     envoi échoué
 *   rouge, éclat ou fixe    archive indisponible (ni microSD, ni flash interne) : rien ne s'enregistre
 * Éclat = carte éveillée au repos, fixe = au travail. Sur une LED d'une seule couleur (Waveshare, rgb = false) : les
 * motifs réseau seuls (tn_led_on). */
typedef struct {
    uint8_t r, g, b;
} tn_rgb_t;

typedef struct {
    bool bridge;    /* pont slcan ; sinon enregistreur autonome */
    bool can_open;  /* pont : canal ouvert */
    bool capturing; /* enregistreur : capture en cours */
    bool fault;     /* enregistreur : archive indisponible */
    tn_led_t net;   /* enregistreur : motif réseau en cours, et son âge */
    uint32_t net_elapsed_ms;
} tn_status_t;

/* Couleur à afficher maintenant ; now_ms cadence l'éclat de repos. */
tn_rgb_t tn_led_rgb(const tn_status_t *s, uint32_t now_ms, bool rgb);

/* Ordinateur branché pendant l'enregistrement autonome (trames SOF de l'USB) : présent sans interruption pendant
 * TN_HOST_CONFIRM_MS, la carte redémarre pour lui laisser le pont slcan. Le WiCAN, alimenté par l'OBD seul, démarre
 * presque toujours avant que l'ordinateur soit branché. Un chargeur USB n'envoie pas de SOF : aucun effet. */
#define TN_HOST_CONFIRM_MS 1000u
/* Après un redémarrage pour un ordinateur que le pont n'a pas retrouvé : l'ordinateur doit d'abord être absent aussi
 * longtemps (débranché) avant qu'un nouveau branchement compte, pour ne jamais redémarrer en boucle. */
#define TN_HOST_REARM_MS 5000u

typedef struct {
    bool enabled;
    bool armed;
    bool present;
    bool absent;
    uint64_t since_ms;
} tn_host_t;

/* enabled : false en mode banc (il force l'enregistreur même branché). armed : false après un redémarrage pour un
 * ordinateur que le pont n'a pas retrouvé (TN_HOST_REARM_MS). */
void tn_host_init(tn_host_t *h, bool enabled, bool armed);
bool tn_host_switch_due(tn_host_t *h, bool connected, uint64_t now_ms);
