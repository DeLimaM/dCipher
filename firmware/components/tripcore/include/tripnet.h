/*
 * Décisions réseau de l'enregistreur autonome, en C pur (testé sur l'hôte) : quel Wi-Fi rejoindre, quand chercher,
 * quoi afficher sur la LED, lecture de l'heure donnée par le NAS.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TN_MAX_NETWORKS 4u
#define TN_SSID_SIZE 33u
#define TN_SCAN_INTERVAL_MS 30000u
#define TN_SEEN_VALID_MS 45000u /* un réseau connu vu il y a moins que ça : la voiture est à portée */
#define TN_MIN_TIME_MS 1577836800000ull /* 2020 : en dessous, l'heure reçue n'a pas de sens */

typedef struct {
    char ssid[TN_SSID_SIZE];
    int rssi;
} tn_ap_t;

/* Indice du réseau connu au meilleur signal, -1 si aucun n'est visible. */
int tn_pick_network(const char *const *known, size_t known_count, const tn_ap_t *aps, size_t ap_count);

typedef struct {
    uint32_t pending;
    bool in_trip;
    bool time_known;
    bool status_due;
    bool configured;
} tn_inputs_t;

typedef struct {
    bool scanned;
    uint64_t last_scan_ms;
} tn_t;

void tn_init(tn_t *n);
/* Y a-t-il une raison de se connecter : trajets à envoyer, état à donner, heure à obtenir ? */
bool tn_wants_connection(const tn_inputs_t *in);
/* Pendant un trajet on cherche toujours : voir le Wi-Fi connu raccourcit la fin du trajet. */
bool tn_scan_due(const tn_t *n, const tn_inputs_t *in, uint64_t now_ms);
void tn_scan_done(tn_t *n, uint64_t now_ms);
/* Un trajet vient de se fermer : on cherche tout de suite, le contact peut être coupé d'un instant à l'autre. */
void tn_scan_request(tn_t *n);

bool tn_parse_now_ms(const char *json, uint64_t *out);

typedef enum { TN_LED_OFF, TN_LED_SEARCH, TN_LED_UPLOAD, TN_LED_DONE, TN_LED_FAILED } tn_led_t;

bool tn_led_on(tn_led_t pattern, uint32_t elapsed_ms);
/* Les motifs de fin (fait, échec) ne s'interrompent pas : false tant qu'ils se jouent. */
bool tn_led_finished(tn_led_t pattern, uint32_t elapsed_ms);
